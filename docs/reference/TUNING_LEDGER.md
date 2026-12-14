# Tuning ledger

The frozen constants, their values, versions and the receipt that justifies each (CLOSE_OUT_CHECKLIST **P6-03**).
Nothing in here is retuned mid-run: a change after 2026 week 1 needs a version bump, a reason and a note that the
live run's history breaks (CLOSE_OUT_CHECKLIST §0).

**Populated for P6-03 (2026-12-07 `builder-155`, hardened & expanded 2026-12-08 `builder-158` / `builder-162`; trade-pacing tuning target added 2026-12-12 `builder-216`, M-4718; offseason generation constants added 2026-12-13 `builder-221`, M-4773/M-4772 F3; post-freeze fatigue rotation `fatrot-1` added 2026-12-14 `builder-231`, M-4911/M-4912):** **2,530** declared constants across **15** versions exported in
[`data/tuning/frozen.json`](../../data/tuning/frozen.json) (`schema: mu-tuning-ledger-v1`) from the **PROTORUNC**
clearances, **P4-06/P4-07** (`Mu_MuSupersimP4Final.fbmod`, all 2,184 `ebx-set` recipe constants), **P3-02/P3-04a** progression `AGE_BAND_OFFSET`, **P3-08/M-3766** trade pacing, **RETIRE_ACTIVE_PLAN** (including `signed_max_age`),
**P5-12** free-agency facility sensitivities (including `VET_AGE`, `EGO_ROOM_WORST`), **P7-01** roster limits, **P1-09/P1-10/P8-10** budgets, the **`genscale-1`** offseason generation constants (`A4_OFFSEASON_GENERATION.md`), and the **`fatrot-1`** supersim fatigue rotation pair (`HBSubstitutionFatigueThreshold` 0.4, `MultiplierRb` 2.3; `FATIGUE_ROTATION_PROBE.md`).
**P6-05 was declared 2026-12-13** (see the declaration subsection below): the **14** P6-05 versions are frozen by JR with no constant changed — the 13 P6-05 declarations, plus `genscale-1` by JR follow-up declaration the same day — and **`fatrot-1` was frozen by JR on 2026-12-14** (M-4911), a new post-freeze version adding the two accepted P7 rows (15 declarations in all; `p4-final` and the 14 P6-05 versions untouched).

## The ledger's machinery (`db/migrations/2027_03_01_tuning_ledger.sql`)

`data/tuning/frozen.json` (and this document) are the **authoritative committed record** of the 2,530 constants
and their committed receipts (`data/tuning/seasons/PROTORUNC/clearances/*.json`, `features_2026.md`, `decisions_2026.md`,
`season_2026.md`, `docs/reference/A4_OFFSEASON_GENERATION.md`, `docs/reference/FATIGUE_ROTATION_PROBE.md`, and `data/mod_builds/mu_supersim_p4_final/recipe.json`). The relational tables `tuning_ledger` and
`tuning_ledger_freezes` (`db/migrations/2027_03_01_tuning_ledger.sql`, mirrored in `db/init_db.sql`) are scratch-only
on writes by design (`madden_mu2026` and `madden_test` do not carry them); they are populated in `mu_scratch_*`
databases to validate types, run `show`/`diff` comparisons, and verify deterministic round-trip export.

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
python3 -m tools.tuning_ledger populate [--from-json PATH | --from-clearances DIR | --canonical] \
        [--recipe PATH] [--no-recipe-check] [--replace] [--set-by WHO]
python3 -m tools.tuning_ledger export [--out PATH] [--from-clearances DIR | --canonical] \
        [--recipe PATH] [--no-recipe-check] [--set-by WHO] [--include-db-meta]
python3 -m tools.tuning_ledger show  [--constant NAME] [--version V1] [--json]
python3 -m tools.tuning_ledger diff  V1 V2 [--json]
python3 -m tools.tuning_ledger freeze --version V [--report PATH] [--run LABEL] [--note TEXT] [--replace]
```

- `add` validates the value against the declaration, refuses a duplicate pair without `--replace`, and prints the
  row and its receipt.
- `populate` records a full batch (by default from `data/tuning/frozen.json`, or built from `--from-clearances`) into
  a `mu_scratch_*` database, validating every constant against `DECLARED`, and **then re-instates the snapshot's
  freeze declarations** (`restore_freezes`, `frozen_by` included), so a rebuild keeps P6-05 instead of dropping it:
  `populate` → `export` is byte-identical to the committed file (M-4772 F1/F2). A snapshot may only **re-state** a
  frozen version — its constants must already be stored at the same value — so a rebuild can never edit one, and
  `add --replace` on a frozen version is refused immediately after `populate`.
- `export` dumps `tuning_ledger` + `tuning_ledger_freezes` from `--dsn`, or builds `mu-tuning-ledger-v1` offline
  with `--canonical` / `--from-clearances` (failing closed unless `features_2026.md` SHA-256, all 20 clearance config
  SHA-256s/counts, and `mu_supersim_p4_final/recipe.json` verify; pass `--recipe PATH` or `--no-recipe-check` to override
  the recipe check, recorded in `sources.p4_supersim.recipe_verified`). The offline build carries the **committed**
  freeze declarations from `data/tuning/frozen.json`, because the declaration is part of the committed record.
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
   or add the entry to `_register_defaults()`.
2. Record it under the version the run produced, with the report and run label that justify it:
   `add --constant NAME --value ... --version <V> --report <path> --run <label>`.
3. Re-export `data/tuning/frozen.json` and add its human-readable entry to this document.
4. At P6-05, freezing is **per version**: freeze every active version in `data/tuning/frozen.json` (14 P6-05
   versions: `protorunc-1`, `p4-final`, `p5-12`, `p3-04a`, `m-3766`, `m-4718`, `p4-05`, `p7-01`, `signed_ovr_75`, `v3`, `v1`, `p8-10`, `p1-10`, `genscale-1`; a post-freeze version such as `fatrot-1` is recorded and frozen the
   same way by JR) via `freeze --version <V>` and cite `diff <previous> <V>` (or the `frozen.json` release snapshot)
   in the declaration. A rebuild restores those declarations by itself (`populate`), so the manual `freeze` calls are
   only needed for a version JR declares after this record was written; remember to add its rows to
   `canonical_entries` so offline `export --canonical` stays byte-identical.

### P6-05 freeze declaration (2026-12-13)

Declared by JR on 2026-12-13 after the P6-04 RPLY dress-rehearsal window (2026–2028;
`data/tuning/seasons/RPLY/decisions_2028.md` is the cited report) and the long-horizon fit
(`LONG_HORIZON_PROGRESSION_FIT_PLAN`, Run B verdict: **keep incumbent constants** — no constant
changed; the exported `frozen.json` constants are byte-identical to the pre-freeze record, only
`freezes` is populated). All 13 versions above plus `genscale-1` (frozen by JR follow-up declaration 2026-12-13, same run label, report_path `docs/reference/P6_05_FREEZE_DECLARATION.md`) are frozen (`frozen_by: JR`, run label `P6-05`), 14 declarations in all;
a change to any of them now needs a new version with its own receipt (S16). Recorded exceptions in the
freeze notes: A5 is **FAILED_SHORT** (accepted by JR, M-4764 — 2027→2028 pair 14.1% on an
expiring-cohort shrink; revisit only if a longer window sustains the mean below ~19.9%), and
A4.in_season is **PASS (accepted exception, M-4449)** with the 2028 week-6 shortfall still listed; the
A4.offseason reference row (12 executed against 45–84, measured on the old engine) is an **accepted exception,
not a pass** — JR accepted scratch replay evidence instead of a new walk (M-4752), and the constants behind the
replay are recorded under `genscale-1`.
**The reasoning, the gate table and the long-fit figures are in
[`P6_05_FREEZE_DECLARATION.md`](P6_05_FREEZE_DECLARATION.md)**, because the reports it cites are git-ignored.
The scratch ledger used for the declaration (`mu_scratch_p605_freeze`) is reproducible from this file via
`populate` alone: since `builder-221` (M-4773) `populate` restores the 14 declarations itself, and — since the
2026-12-14 `fatrot-1` update — 15 declarations (including `fatrot-1`), with `populate` → `export` byte-identical
to the 2,530-constant `frozen.json`.

### Post-freeze version `fatrot-1` (2026-12-14, M-4911/M-4912)

JR accepted P7 of the supersim fatigue rotation probe on 2026-12-14 (M-4911): `HBSubstitutionFatigueThreshold` 0.4
and `MultiplierRb` 2.3. Recorded by `builder-231` in `mu_scratch_fatrot231` (migrated, populated from the
2,528/14 snapshot, two `add`s, `freeze --set-by JR`, `export`, scratch DB dropped), frozen by JR with receipt
[`FATIGUE_ROTATION_PROBE.md`](FATIGUE_ROTATION_PROBE.md), run label `fatigue-rotation-1`. `p4-final` and the 14
P6-05 versions are byte-identical; the snapshot is now **2,530 constants across 15 versions** with **15
declarations**.

| Constant | `p4-final` | `fatrot-1` | Type / unit / scope / season | Report | Run label |
|---|---:|---:|---|---|---|
| `supersim_fatigue.HBSubstitutionFatigueThreshold` | 0.5 | **0.4** | `float` / null / `supersim` / 2026 | `docs/reference/FATIGUE_ROTATION_PROBE.md` | `fatigue-rotation-1` |
| `supersim_fatigue.MultiplierRb` | 2.1 | **2.3** | `float` / null / `supersim` / 2026 | `docs/reference/FATIGUE_ROTATION_PROBE.md` | `fatigue-rotation-1` |

`diff p4-final fatrot-1` shows these two rows as `changed` (and the other 2,182 `p4-final` rows as `removed`
because `fatrot-1` is a two-row overlay version). `canonical_entries` carries the two rows so offline
`export --canonical` still equals the committed file. The accepted values ship as the 13-op overlay
`Mu_FatigueRotation1.fbmod` in `Mu Tune`; `Mu Base` is JR's own step after a short A4/A7 window.

---

## Summary of the recorded domains (2,530 constants)

| Domain / Scope | Version | Count | Report / Receipt | Run Label |
|---|---|---:|---|---|
| Trade flow (`TALK_STALL`) | `v3` | 1 | `docs/reference/TUNING_LEDGER.md` | `p3-08-remeasure` |
| Trade pacing (`IN_SEASON_TARGET`, `MAX_NEW_PER_WEEK`, `MAX_OPEN`, `IN_SEASON_MAX_OPEN`) | `m-3766` | 4 | `data/tuning/seasons/PROTORUNC/decisions_2026.md` | `CAREER-TUNE-PROTORUNC` |
| Trade pacing (`IN_SEASON_TUNE_TARGET`, tuning databases only) | `m-4718` | 1 | `docs/reference/A4_OFFSEASON_GENERATION.md` / ART-0012 | `builder-216` |
| Trade pacing (`MAX_BLOCKBUSTERS`) | `v1` | 1 | `docs/reference/TUNING_LEDGER.md` | `2026-10-20-spotrac` |
| Supersim (`Mu_MuSupersimP4Final.fbmod`, 12 primary + 2,172 Sabos `base_ops` in `recipe.json`) | `p4-final` | 2,184 | `docs/reference/P4_06_SUPERSIM_TUNE.md` (§10) & `recipe.json` | `mu-base-verify` |
| Supersim loop (`NOISE_FLOOR`, `GAIN`) | `p4-05` | 2 | `docs/reference/P4_05_NOISE_FLOOR.md` / `P4_06_SUPERSIM_TUNE.md` | `p4-05-noise-floor-2` / `p4-06-tune` |
| Progression (`AGE_BAND_OFFSET[0..5]`, 2035→2036 Madden backtest) | `p3-04a` | 6 | `docs/reference/PROGRESSION_FIT_2026-11-12.md` (§9) | `2035-2036-backtest` |
| Personality clearances (all 20 features) | `protorunc-1` | 291 | `data/tuning/seasons/PROTORUNC/features_2026.md` (`sha256: 7e79cbb4…`) | `CAREER-TUNE-PROTORUNC` |
| Retirement policy versions + `RETIRE_ACTIVE` positional floors | `protorunc-1` | 16 | `docs/done/RETIRE_ACTIVE_PLAN.md` | `CAREER-TUNE-PROTORUNC` |
| Retirement `Signed`/`Expiring` guards (`signed_ovr_min`, `signed_max_age`) | `signed_ovr_75` | 2 | `docs/done/RETIRE_ACTIVE_PLAN.md` (`cf1debc4`) | `CAREER-TUNE-PROTORUNC` |
| Free agency facility sensitivities (`P5-12`, including `VET_AGE`, `EGO_ROOM_WORST`) | `p5-12` | 8 | `docs/CLOSE_OUT_CHECKLIST.md` (`53a627d2`) | `M-3902` |
| Active & offseason roster limits (`P7-01`) | `p7-01` | 2 | `docs/CLOSE_OUT_CHECKLIST.md` | `CAREER-MUBASE` |
| Operational budgets (`INBOX_LLM_BUDGET_S`, `BASE_PATIENCE`) | `p8-10`, `p1-10` | 2 | `P8_PAGE_CHECKS_2026-11-12.md`, `P1_LATENCY_AND_INBOX_GATE.md` | `p8-09-presser`, `p1-10` |
| Offseason generation, tuning databases only (`OFFSEASON_TUNE_RANGE[0..1]`, `_MAX_NEW`, `_MAX_OPEN`, `OFFSEASON_PASSES`, `_THETA_SCALE`, `draft_room.{MAX,TUNE_MAX}_DRAFT_DAY_PROPOSALS`) — **frozen by JR follow-up declaration 2026-12-13** | `genscale-1` | 8 | `docs/reference/A4_OFFSEASON_GENERATION.md` (§3/§5/§7) | `M-4773` |
| Supersim fatigue rotation (`Mu_FatigueRotation1.fbmod`: `HBSubstitutionFatigueThreshold` 0.4, `MultiplierRb` 2.3) — **post-freeze, frozen by JR 2026-12-14 (M-4911)** | `fatrot-1` | 2 | `docs/reference/FATIGUE_ROTATION_PROBE.md` | `fatigue-rotation-1` |

**Progression (`engines/progression.py`, P3-02 / P3-04a):** `AGE_BAND_OFFSET[0..5]` (`-0.86, -0.76, -0.65, -0.28, -0.19, -0.19`) from the 2035→2036 Madden backtest is recorded under `p3-04a` (`PROGRESSION_FIT_2026-11-12.md` §9: no cross-seed constant recommendation survived across seeds 0–2, so baseline holds).

---

## P4 Supersim — `Mu_MuSupersimP4Final.fbmod` (`p4-final`)

Receipt: [`docs/reference/P4_06_SUPERSIM_TUNE.md`](P4_06_SUPERSIM_TUNE.md) §10 (`d48-supersim-fumble-probe` **0.1707**, σ 0.0055; verified on `Mu Base` via `mu-base-verify` at **0.1730**, σ 0.0114; verified in `PROTORUNC` `data/tuning/seasons/PROTORUNC/season_2026.md` at **0.163**, 247/398 inside band, 0 stats > 2 widths).

| Constant | Type / Unit | Value | Version | Sabos / Vanilla | Receipt |
|---|---|---:|---|---|---|
| `supersim_pass_play.throwto_weight_playbook_odds` | `int` · weight | `40` | `p4-final` | 0 / 85 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_pass_play.throwto_weight_matchup_odds` | `int` · weight | `60` | `p4-final` | 100 / 15 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_pass_play.short_pass_yardage` | `float` · yards | `4.5` | `p4-final` | 3 / 5 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_pass_play.openreceiver_maxinitialyac_distance` | `float` · yards | `5.5` | `p4-final` | 4 / 7 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_receiver_routes.rb_flat_left.y` | `float` · yards | `-1` | `p4-final` | -4 / 1 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_receiver_routes.rb_flat_right.y` | `float` · yards | `-1` | `p4-final` | -4 / 1 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_receiver_routes.rb_angle.y` | `float` · yards | `0` | `p4-final` | -4 / 3 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_receiver_routes.swing_left.y` | `float` · yards | `-1` | `p4-final` | -4 / 1 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_receiver_routes.swing_right.y` | `float` · yards | `-1` | `p4-final` | -4 / 1 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_fumble_offenserecover_chance.max_player1` | `int` · percent | `55` | `p4-final` | 82 / 55 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_fumble_offenserecover_chance.min_player1` | `int` · percent | `45` | `p4-final` | 82 / 45 | `P4_06_SUPERSIM_TUNE.md` §10 (`mu-base-verify`) |
| `supersim_receiver_routes.max_route_distance_variance_percent` | `int` · percent | `60` | `p4-final` | 60 / 0 | `P4_06_SUPERSIM_TUNE.md` §10 (`M-3187`/`M-3196`, clean in `Mu Base`) |
| Remaining 2,172 Sabos `base_op` constants (`data/mod_builds/mu_supersim_p4_final/recipe.json`) | `int` / `float` | full values in `data/tuning/frozen.json` | `p4-final` | — | `recipe.json` (`sha256: 6f0c9d46…`) |
| `supersim_loop.NOISE_FLOOR` | `float` · score | `0.03` | `p4-05` | — | `P4_05_NOISE_FLOOR.md` (`p4-05-noise-floor-2`) |
| `supersim_loop.GAIN` | `float` · share | `0.02` | `p4-05` | — | `P4_06_SUPERSIM_TUNE.md` (`p4-06-tune`) |

### Progression (`p3-04a`, 6 constants)

| Constant | Type / Unit | Value | Version | Receipt |
|---|---|---:|---|---|
| `progression.AGE_BAND_OFFSET[0]` (`<=23`) | `float` · ovr | `-0.86` | `p3-04a` | `PROGRESSION_FIT_2026-11-12.md` §9 (`2035-2036-backtest`) |
| `progression.AGE_BAND_OFFSET[1]` (`24-26`) | `float` · ovr | `-0.76` | `p3-04a` | `PROGRESSION_FIT_2026-11-12.md` §9 (`2035-2036-backtest`) |
| `progression.AGE_BAND_OFFSET[2]` (`27-29`) | `float` · ovr | `-0.65` | `p3-04a` | `PROGRESSION_FIT_2026-11-12.md` §9 (`2035-2036-backtest`) |
| `progression.AGE_BAND_OFFSET[3]` (`30-31`) | `float` · ovr | `-0.28` | `p3-04a` | `PROGRESSION_FIT_2026-11-12.md` §9 (`2035-2036-backtest`) |
| `progression.AGE_BAND_OFFSET[4]` (`32-33`) | `float` · ovr | `-0.19` | `p3-04a` | `PROGRESSION_FIT_2026-11-12.md` §9 (`2035-2036-backtest`) |
| `progression.AGE_BAND_OFFSET[5]` (`34+`) | `float` · ovr | `-0.19` | `p3-04a` | `PROGRESSION_FIT_2026-11-12.md` §9 (`2035-2036-backtest`) |

---

## P5 PROTORUNC Clearances (`protorunc-1`)

All 20 features in `data/tuning/seasons/PROTORUNC/clearances/*.json` (schema `personality-feature-clearance-v1`,
`version = protorunc-1`, `source_db = madden_tune_protorunc`, `source_label = CAREER-TUNE-PROTORUNC`,
`source_league_id = 1287775425`, season `2026` tick `1` → season `2027` tick `1`), verified against:
- `data/tuning/seasons/PROTORUNC/features_2026.md` (`sha256: 7e79cbb404fe55443e5f37564c699563c3216fdb21384ff4a7c6f65f94065183`, verdict **`COMPLETE`**: 5 PASS, 0 FAIL, 15 REPORT_ONLY, 0 INCOMPLETE, 0 OFF)
- `data/tuning/seasons/PROTORUNC/decisions_2026.md` (0 FAIL; `A3.between_seasons = 6`, `A4.in_season = 16`)
- `data/tuning/seasons/PROTORUNC/season_2026.md` (`score = 0.163`, 247/398 inside band)

### Enable-flagged features (`*.enabled = true`, 13 features)

`producers`, `profiles`, `evolution`, `focus_refresh`, `coach_loop`, `player_loop`, `owner_patience`,
`owner_hiring`, `coaching_tree_hiring`, `owner_spending`, `owner_meddling`, `scout_directors`, `media_voters`
(13 `bool` entries, `value = true`, `version = protorunc-1`).

### `contracts_ambition` & `contracts_relationships` (`protorunc-1`, 9 constants each)

| Constant suffix | Type / Unit | Value |
|---|---|---:|
| `aggregate_cap` | `float` · utility | `0.08` |
| `coefficient` | `float` · weight | `0.1` |
| `contender_floor` | `float` · score | `0.7` |
| `grudge_penalty` | `float` · utility | `0.03` |
| `home_bonus` | `float` · utility | `0.01` |
| `attachment_bonus.{none,weak,established,strong}` | `float` · utility | `0` / `0.015` / `0.035` / `0.055` |

### `development_learning` (`protorunc-1`, 11 constants)

| Constant | Type / Unit | Value |
|---|---|---:|
| `development_learning.max_annual_abs_points` | `float` · points | `6` |
| `development_learning.max_annual_ovr_difference` | `float` · ovr | `1.5` |
| `development_learning.max_per_rating_annual_difference` | `float` · points | `2` |
| `development_learning.max_relative_change` | `float` · share | `0.35` |
| `development_learning.weights.{drive,film,technical_preparation,teaching}` | `float` · weight | `0.15` |
| `development_learning.weights.{coasting,qb_teaching,mentor}` | `float` · weight | `-0.2` / `0.2` / `0.1` |

### `development_opportunity` (`protorunc-1`, 6 constants)

| Constant | Type / Unit | Value |
|---|---|---:|
| `development_opportunity.close_score_window` | `float` · ovr | `5` |
| `development_opportunity.max_depth_score_shift` | `float` · ovr | `2` |
| `development_opportunity.max_scheme_score_shift` | `float` · ovr | `2` |
| `development_opportunity.weights.{youth_developer,team_vision,scheme_tendency}` | `float` · weight | `0.5` / `0.3` / `0.2` |

### `trade_requests` (`protorunc-1`, 7 constants)

| Constant | Type / Unit | Value |
|---|---|---:|
| `trade_requests.baseline_probability` | `float` · probability | `0.08` |
| `trade_requests.higher_probability` | `float` · probability | `0.14` |
| `trade_requests.lower_probability` | `float` · probability | `0.04` |
| `trade_requests.role_observations` | `int` · ticks | `4` |
| `trade_requests.breach_observations` | `int` · ticks | `2` |
| `trade_requests.repair_observations` | `int` · ticks | `2` |
| `trade_requests.reactivity_rule` | `enum` | `trait-v1` |

### `relationships` (`protorunc-1`, 47 constants)

| Group | Constants | Values |
|---|---|---|
| Trust cap & decay | `cap`, `positive_half_life_ticks` | `0.8`, `32` |
| Breach floor | `breach_floor.material`, `breach_floor.minor` | `-0.25`, `-0.05` |
| Repair steps | `repair_step.{acknowledgment,commitment_met,reconciliation,restitution}` | `0`, `0.5`, `1`, `0.5` |
| Trust deltas (23 codes) | `interaction.{positive,negative,mixed}.{routine,meaningful}`, `promise.{kept,broken}`, `treatment.{consultation,dismissal,disrespect,recognition,support}.{positive,mixed,negative}` | full table in `data/tuning/frozen.json` |
| Attachment tiers (9) | `weak` `(1, 0, 16)`, `established` `(3, 1, 48)`, `strong` `(6, 2, 96)` (`min_affirmative`, `min_connections`, `min_tenure_ticks`) | — |
| Reactions (7) | `sustained_role_windows = 2`; `severity.{eager,encouraged,frustrated,mixed,neutral,uncertain}` | `0.5`, `0.5`, `0.6`, `0.4`, `0`, `0.4` |

---

## Retirement & `RETIRE_ACTIVE` (`PROTORUNC` + `docs/done/RETIRE_ACTIVE_PLAN.md`)

Receipts: `data/tuning/seasons/PROTORUNC/clearances/retirement.json` (`protorunc-1`), `docs/done/RETIRE_ACTIVE_PLAN.md` (`cf1debc4`, `a99ad4df`, `a7fddab5`): **236** combined counterfactual retirements in the 180–260 band.

| Constant / Group | Version | Value | Receipt |
|---|---|---|---|
| `retirement.policy_version` | `protorunc-1` | `p3-05-calibrated-v1` | `RETIRE_ACTIVE_PLAN.md` / `engines/retirement_policy.py` |
| `retirement.policy.*` (87 constants: `min_review_age=24`, `established_seasons=6`, `seed_version=1`, `review_only=false`, `term_bound=2`, `term_weights={ability:1.2, health:1, contract:0.8, no_offer:0.9}`, `modifier_bound=0.6`, `modifier_coefficients={legacy_builder:-0.35, ring_chaser:-0.3, attachment:-0.25}`, `attachment_tiers=['EARNED','DEEP']`, 9×5 curve knots, 27 `position_groups`) | `protorunc-1` | full values in `data/tuning/frozen.json` | `PROTORUNC/clearances/retirement.json` |
| `retirement.active_policy_version` | `protorunc-1` | `p3-05-retire-active-v3` | `RETIRE_ACTIVE_PLAN.md` / `engines/retirement_policy.py` |
| `retirement.active_policy.*` (102 constants: `min_review_age=24`, `established_seasons=6`, `seed_version=1`, `review_only=false`, `term_bound=3`, `term_weights={ability:2.5, health:1, contract:1.2, no_offer:0.8}`, `modifier_bound=0.6`, `modifier_coefficients={legacy_builder:-0.35, ring_chaser:-0.3, attachment:-0.25}`, `attachment_tiers=['EARNED','DEEP']`, 9×5 curve knots, 42 `position_groups`) | `protorunc-1` | full values in `data/tuning/frozen.json` | `PROTORUNC/clearances/retirement.json` |
| `retirement.active_guards.signed_ovr_min` | `signed_ovr_75` | `75` (`int` · ovr; `Signed`/`Expiring` age `< 35` protected) | `RETIRE_ACTIVE_PLAN.md` (`cf1debc4`) |
| `retirement.active_guards.signed_max_age` | `signed_ovr_75` | `35` (`int` · years; exclusive upper age bound `< 35`) | `RETIRE_ACTIVE_PLAN.md` (`cf1debc4`) |
| `retirement.active_guards.position_floor[QB..LS]` (14 slots) | `protorunc-1` | `QB=1, RB=1, WR=3, TE=1, OT=2, IOL=3, EDGE=2, DT=2, LB=2, CB=3, S=2, K=1, P=1, LS=1` (`IR` excluded) | `RETIRE_ACTIVE_PLAN.md` (`a99ad4df`) |

---

## Free agency, roster limits, and operational budgets

| Constant | Type / Unit | Value | Version | Receipt |
|---|---|---:|---|---|
| `free_agency.family_travel_weight` | `float` · weight | `0.25` | `p5-12` | `docs/CLOSE_OUT_CHECKLIST.md` (`M-3902` / `53a627d2`) |
| `free_agency.ego_facility_penalty` | `float` · utility | `0.05` | `p5-12` | `docs/CLOSE_OUT_CHECKLIST.md` (`M-3902` / `53a627d2`) |
| `free_agency.high_ego_threshold` | `int` · score | `85` | `p5-12` | `docs/CLOSE_OUT_CHECKLIST.md` (`M-3902` / `53a627d2`) |
| `free_agency.facility_refusal_band` | `enum` · grade | `F` | `p5-12` | `docs/CLOSE_OUT_CHECKLIST.md` (`M-3902` / `53a627d2`) |
| `free_agency.org_contention_weight` | `float` · weight | `0.7` | `p5-12` | `engines/free_agency_engine.py` (`M-3902`) |
| `free_agency.org_facility_weight` | `float` · weight | `0.3` | `p5-12` | `engines/free_agency_engine.py` (`M-3902`) |
| `free_agency.vet_age` | `int` · years | `30` | `p5-12` | `engines/free_agency_engine.py` (`VET_AGE`, `M-3902`) |
| `free_agency.ego_room_worst` | `enum` · grade | `D+` | `p5-12` | `engines/free_agency_engine.py` (`EGO_ROOM_WORST`, `M-3902`) |
| `transactions.roster_limit` | `int` · players | `65` | `p7-01` | `docs/CLOSE_OUT_CHECKLIST.md` (`CAREER-MUBASE`) |
| `transactions.offseason_roster_limit` | `int` · players | `80` | `p7-01` | `docs/CLOSE_OUT_CHECKLIST.md` (`CAREER-MUBASE`) |
| `inbox.INBOX_LLM_BUDGET_S` | `float` · seconds | `10` | `p8-10` | `docs/reference/P8_PAGE_CHECKS_2026-11-12.md` (`dc961851`) |
| `press.BASE_PATIENCE` | `int` · questions | `14` | `p1-10` | `docs/reference/P1_LATENCY_AND_INBOX_GATE.md` (`p1-10`) |

---

## Offseason generation (`genscale-1`, tuning databases only; recorded 2026-12-13, M-4773/M-4772 F3)

The constants behind the A4.offseason tuning. Every one is read behind `gm_trade_engine.is_tuning_cur` (or
`draft_room.draft_day_cap`), so a live database keeps the parent's behaviour — the live counterparts are named in
each note. Recorded at the values main ships; the receipt is
[`A4_OFFSEASON_GENERATION.md`](A4_OFFSEASON_GENERATION.md) §3/§5/§7. **`genscale-1` was frozen by JR follow-up declaration on 2026-12-13** (values unchanged).

| Constant | Type / Unit | Value | Engine |
|---|---|---:|---|
| `OFFSEASON_TUNE_RANGE[0]` | `int` · trades | `95` | `engines/gm_trade_engine.py` (`OFFSEASON_TUNE_RANGE`, §5.8) |
| `OFFSEASON_TUNE_RANGE[1]` | `int` · trades | `110` | the same target's upper bound |
| `OFFSEASON_TUNE_MAX_NEW` | `int` · proposals | `12` | new proposals a tuning pass (live: the in-season 6) |
| `OFFSEASON_TUNE_MAX_OPEN` | `int` · proposals | `24` | concurrent open offseason proposals (live: 9) |
| `OFFSEASON_PASSES` | `int` · passes | `6` | engine runs a stage on a tuning database (live: 1) |
| `OFFSEASON_TUNE_THETA_SCALE` | `float` · scale | `0.0` | acceptance-widening scale; `0.0` is the parent bar (§5.7) |
| `draft_room.MAX_DRAFT_DAY_PROPOSALS` | `int` · proposals | `3` | live draft-day proposals a draft (Q8) |
| `draft_room.TUNE_MAX_DRAFT_DAY_PROPOSALS` | `int` · proposals | `16` | tuning draft-day proposals a draft (§5.8; was 10) |

Not declared here and unchanged: `trade_value.PRIOR_PICK_OVR` / `PRIOR_PICK_HIT_SHARE` and the construction pool
constants (`CONSTRUCT_SALARY_POOL` 10, `CONSTRUCT_VALUE_POOL` 6, `CONSTRUCT_COMBOS` 3, `PER_CORE_KEEP` 4) — the
report's §7 lists them as candidates for their own batch, not as part of this record.

---

## Trade flow — `TALK_STALL` & pacing (`engines/gm_trade_engine.py`)

| Constant | Version | Value | Date | Source | State |
|---|---|---:|---|---|---|
| `TALK_STALL` | v1 | 0.25 | 2026-10-20 | assumed ("share of CPU-to-CPU talks that break down", an estimate) | superseded |
| `TALK_STALL` | v2 | 0.64 | 2026-11-12 | P3-08 replay, 2036 weeks 4–8 on one physical layout of a fresh clone of `madden_2036` | superseded; its receipt did not reproduce (M-0962) |
| **`TALK_STALL`** | **v3** | **0.6** | **2026-11-13** | the re-measured replay below (15 STALLED of 25 talks), row-order independent | **current** (JR's call, 2026-11-13) |
| `IN_SEASON_TARGET` | `m-3766` | 30 | 2026-12-05 | JR M-3766 (1.5× 20 → 30, `fce58549`); PROTORUNC `A4.in_season = 16` (5–21 band); **live value** | **current** |
| `IN_SEASON_TUNE_TARGET` | `m-4718` | 20 | 2026-12-12 | JR M-4718 N1 ruling (M-4720), tuning databases (`madden_tune_*`) only; ART-0012: 16 seeds max 23, `A4.in_season` 3–25 / mean ≤ 21 | **current** |
| `MAX_NEW_PER_WEEK` | `m-3766` | 6 | 2026-12-05 | JR M-3766 (4 → 6, `fce58549`) | **current** |
| `MAX_OPEN` | `m-3766` | 9 | 2026-12-05 | JR M-3766 (6 → 9, `fce58549`) | **current** |
| `IN_SEASON_MAX_OPEN` | `m-3766` | 24 | 2026-12-05 | JR M-3766 (16 → 24, `fce58549`) | **current** |
| `MAX_BLOCKBUSTERS` | `v1` | 2 | 2026-10-20 | `engines/gm_trade_engine.py` seasonal blockbuster cap | **current** |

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
  *(Later bumped 2026-12-05 by JR M-3766 / `fce58549` to `30 / 6 / 24` with `MAX_OPEN = 9`; `PROTORUNC` `decisions_2026.md` measured `A4.in_season = 16` in the 5–21 band — see the Trade flow table above.)*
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
