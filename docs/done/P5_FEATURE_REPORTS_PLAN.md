# P5 Feature Reports & Shadow Observability Plan

**Status:** built and on main (2026-11-12).
**As built (wave 1):** U0's migration kept the planned name `2027_02_31_p5_shadow_observability.sql`. U1 needed no change to `evolution_run.py`/`focus_run.py` (`run_season` already returns `counts`); its helper merges a trade-request tick with `(COALESCE(summary->'ticks','{}'::jsonb)) || (EXCLUDED.summary->'ticks')`. U2 writes `tree_provenance` in `active` only and `tree_shadow` in `shadow`, defines `edge_kind` as `HC->COORD` (a head coach's protégé, reviewed or simulated) or `SHARED_STAFF`, and leaves a coordinator `staff_moves` row without an `inputs` column when it has nothing to report. U3 records All-Pro in `award_ballot_shadows` as one row per `"<level>:<slot>"` (62 a season), leaves `differs` NULL when `awards` has no baseline row, records no scouting shadow in a dry run, and takes `MU_MEDIA_VOTERS=off` as a kill switch for the shadow step only. Its `step_media_voters` runs in `run_weekly_engines`, so the real franchise's Week 22 `bye_run` path records the awards at the Week 23 postgame ingest instead. Orchestrator fix after the merge: `pipeline/weekly_capture.py`'s `psycopg.connect` catch went back to `Exception` once `step_media_voters` was added to the two tests that patch a fixed step list (`803c3f99`). All six decisions answered by JR 2026-11-12 (D1–D4 A, D5/D6 approved, §8). §0–§7 written by `gemini-4-hydrogen-high` (`p5-reports-plan`); finished and re-checked against `main` at `eefe570d` by `claude-opus-5-5` (`p5-reports-plan-2`), 2026-11-12.
**As built (wave 2):** U4's `relationships` trust metrics are `NOT_MEASURED` in shadow unless the switchboard carries a numeric trust config (evidence-only shadow); its `evolution`/`focus_refresh` read the summary row first, then the run tables in active, then the `.md`, and refuse to guess between several universes or files. U5 records `contracts_ambition` and `contracts_relationships` from the single `feature='contracts'` league-office receipt (they differ only in the framing metric), and because no external FA/holdout band is wired a numeric `ctx["targets"]` band still prints `NOT_MEASURED` rather than a fabricated PASS. U6 derives the GM tier from the filed GM `staff_contracts.annual_salary` band (no tier column exists), keys `scout_director_shadows` by `draft_season IN (season, season+1)`, and reports two §2.2 sources as missing rather than reading them: the `hiring_<season>.json` sidecar was never written (U2 wrote `tree_<season>.json` only) and `_hire_gm`'s `owner_shadow` is still in-memory only, so the GM-search tier/appeal flip reads `NOT_MEASURED` — open for the auditor, not fixed here.
**As built (wave 3):** U7's `overall` is `FAIL > INCOMPLETE > COMPLETE` with `off` sections reported and never failing; an all-`off` season is `INCOMPLETE`; a section whose only gap is a D1–D4 `not scorable in P5` band does not make the verdict incomplete; a reader `PASS` without a passing metric is downgraded to `INCOMPLETE`. The report also prints a per-feature mode map and off/shadow/active counts for P5-14. `feature_targets.json` is committed policy (D1–D4 `not_scorable_p5`, optional bands `null`), and `.gitignore` gained the `!data/tuning/` / `data/tuning/*` / `!data/tuning/feature_targets.json` trio so it stays tracked and visible.
**As built (wave 4):** U8's `feature_report` sits below `decision_report` with the same fail-soft shape, `run()` calls it after the decision report inside the same `do_report` guard (so `--no-decisions` keeps the feature report), and `--feature-targets` defaults to the committed `data/tuning/feature_targets.json`. Orchestrator fix after the merge (`ea4aef7d`): `tests/test_season_loop.py`'s decision-failure test now stubs `feature_report` too, so it never reaches a real connection and the conftest guard stays armed.
**Post-audit fixes (2026-11-13, `fix-p5-report-findings`; `data/audit_reports/audit-cp/p5-feature-reports-fbcaa09.md` F1–F8):** U3's All-Pro rows are keyed per selection (`<level>:<slot>:<n>`, 62 a season, `differs` by set membership), `refresh_shadow_baselines` fills a baseline stored after the step and `step_media_voters` uses a savepoint per scope; U1 and U4 agree on `{status, counts}` (the reader unwraps both shapes); U2 persists `{evaluated, flip}` on every evaluated shadow row/hire, and `gm_rollover.write_hiring_sidecar` files the GM search's tier and `owner_shadow` in `hiring_<season>.json` (the sidecar the wave-2 note above says was never written); every zero-evidence section is INCOMPLETE, and `_gm_tier_mix` reads a 0 or out-of-band salary as UNKNOWN; `season_loop.feature_report` labels only target-file errors. The two contract families now name the shared `feature='contracts'` receipt in their own `shared_receipt` metric.
**Follow-up to:** [`docs/reference/P5_REPORT_READINESS.md`](../reference/P5_REPORT_READINESS.md) (revised on `main` through `2bd62b58` after `audit-6` M-0925 & `audit-8` M-0928).

---

## 0. Survey

This survey verifies the current codebase state against `docs/reference/P5_REPORT_READINESS.md`, `engines/tuning/*`, `personality/*`, `engines/*`, `pipeline/*`, `newsroom/*`, `db/init_db.sql`, and `data/history/.cache/`:

1. **Report infrastructure today (0 / 20 features covered):**
   - `personality/features.py:60-63` defines **20** switchboard features in canonical activation order: `('producers', 'relationships', 'profiles', 'evolution', 'focus_refresh', 'contracts_ambition', 'contracts_relationships', 'development_learning', 'trade_requests', 'retirement', 'development_opportunity', 'coach_loop', 'player_loop', 'owner_patience', 'owner_hiring', 'coaching_tree_hiring', 'owner_spending', 'owner_meddling', 'scout_directors', 'media_voters')`.
   - `engines/tuning/season_loop.py:474-485` currently runs only `report()` (`season_<S>.md/.json`, league box-score stats) and `decision_fn` / `decision_report()` (`decisions_<S>.md/.json` via `engines/tuning/decision_compare.py`). Nothing in `engines/tuning/` reads `personality_feature_modes`, `league_office_runs.summary->'personality'`, `progression_events.metadata`, `agent_loop_decisions`, `owner_cash_ledgers`, `owner_decisions`, or `verify_output/` personality artifacts.
   - Counts carried from the readiness inventory (`P5_REPORT_READINESS.md` §1, as corrected at `2bd62b58`): **12** features have DB-recorded evidence nothing reads (that list includes `coaching_tree_hiring`, but only its hires are stored: the mentor edge and `tree_shadow` are lost today, which U2 fixes; `audit-q3` M-0952 F4); **3** (`evolution`, `focus_refresh`, `trade_requests`) keep their shadow evidence only in a file; **3** (`focus_refresh`, `coaching_tree_hiring`, `scout_directors`) have no defined comparator and no measurable signal today. Of the §7.2 comparators, **3** exist and are scored (`retirement` A2, `owner_patience` A3, `development_opportunity` A6/A7 as a proxy), and **two of those three score the league, not the feature** (A2, A3; §3.5 there); **6** do not exist anywhere (D1–D4 below).
   - `engines/tuning/decision_compare.py:18-55, 916-1335` establishes the exact pattern to mirror: read-only Postgres connection (`connect_read_only`), deterministic extractors, explicit `PASS`/`FAIL`/`NOT_MEASURED`/`INCOMPLETE`/`REPORT_ONLY` verdicts, zero silent passes, and fail-soft hook in `season_loop.py:365-391`.

2. **Evidence recording & shadow rollback gaps verified in code:**
   - **Recorded cleanly in Postgres (`off` / `shadow` / `active`):**
     - `producers`: `relationship_producer_runs`, `relationship_pending_events`, `relationship_roster_observations` (`engines/relationship_producers/run.py:340-437`, `db/init_db.sql:3028-3064`).
     - `relationships`: `persona_relationship_events` + `persona_relationship_batches` (`db/init_db.sql:3445-3476`), evaluable via `personality/relationships.py:183-236` (`project_relationships`) and `_trust` (`:329-375`).
     - `profiles`: `persona_core_profiles`, `persona_lifecycle_people`, `persona_lifecycle_bindings` (`db/init_db.sql:3235-3353`).
     - `development_learning`: `progression_events.metadata->'personality_development_v1'` (`engines/progression_checkpoint.py:54, 129-146` — key is `pdev.POLICY_SCHEMA = "personality_development_v1"`, not `"personality"`; `:115-123` flags `SHADOW_CAPS_NOT_CONFIGURED` and stores uncapped `shadow_effect` when `limit_config` is empty).
     - `development_opportunity`, `retirement`, `contracts_ambition`, `contracts_relationships`, `owner_spending`, `owner_meddling` (LO signings): `_dual` and `record(...)` receipts in `league_office_runs.summary->'personality'` (`pipeline/league_office_personality.py:379-398, 488-720`; `pipeline/league_office.py:2696-2698`). **Crucial finding:** `contract_policy_decisions` (`engines/personality_contract_store.py:120-135`) is written only by interactive UI offers (`server/franchise_api.py:1319`), never by CPU `season_loop`; a season's contract evidence is the `_dual` receipts (`pipeline/league_office_personality.py:383-398`) that `personality_report()` (`:357-363`) rolls into `counts` + `receipts` and `pipeline/league_office.py:2696-2698` stores in `league_office_runs.summary->'personality'`. That is a committed row per league-office run, so it is readable later; it is not a per-season row.
     - `development_opportunity` realized snaps: `season_stat_general.downs_played` (`pipeline/load_save.py:305-318`, team side-of-ball denominator in `engines/compensatory_picks_run.py:135-160`) + `depth_charts` + `players.age`.
     - `coach_loop` & `player_loop`: `agent_loop_decisions` (`engines/agent_loops/base.py:32-39, 262-355`; `db/init_db.sql:3573-3595`), plus `league_office_runs.summary->'personality'` `_counter_chooser` outcomes (`pipeline/league_office_personality.py:416-420`).
     - `owner_spending` cash/cap: `owner_cash_ledgers` (`db/init_db.sql:2137-2150`), `facility_upgrades` (`:2170`), `team_cap_seasons` (`engines/report_card_run.py:252, 275`).
   - **Rolled back in shadow to file-only `.md` or `.json` artifacts (`watch_save.py`)** — with `contracts_*` (above), these are the four features whose shadow evidence is not a per-season DB row (`P5_REPORT_READINESS.md` §3.7). Files under `verify_output/` are git-ignored, overwritten each season and invisible to a report run on another machine, which is why §2.2a gives the three rollback steps one summary row per season:
     - `evolution`: `pipeline/watch_save.py:859-864` calls `conn.rollback()` after `dry_run=True` and writes only `verify_output/personality_evolution/evolution_<universe>_<season>.md` (`personality/evolution_run.py:36`); `persona_evolution_runs`/`candidates` stay empty in shadow.
     - `focus_refresh`: `pipeline/watch_save.py:948-953` calls `conn.rollback()` after `dry_run=True` and writes only `verify_output/personality_focus/focus_<universe>_<season>.md` (`personality/focus_run.py:38`); `persona_focus_runs` stays empty in shadow.
     - `trade_requests`: `pipeline/watch_save.py:1166-1177` rolls back Postgres and writes `verify_output/personality_trade_requests/shadow_<uid>_<season>_<tick>.json`; `player_trade_request_decisions` (`engines/player_trade_request_store.py:187-188`) explicitly refuses `SHADOW`.
   - **Computed in memory only in shadow & discarded (`weekly_capture.py`):**
     - `owner_patience`: `engines/coach_hot_seat.py:373-406` and `engines/gm_rollover.py:414-431` compute `rep["owner_shadow"]` in memory, and `pipeline/weekly_capture.py:614, 648` drops the dict after logging; `coach_hot_seat.inputs` and `gm_team_seasons.hot_seat_inputs` do not record it.
     - `owner_hiring`, `owner_meddling` (carousel), `coaching_tree_hiring`: `engines/coaching_carousel.py:940-1065, 1210` and `engines/gm_rollover.py:320-358` populate `report["owner_shadow"]` / `report["tree_shadow"]` in memory only (`weekly_capture.py:648` discards them), and `staff_moves` (`db/init_db.sql:2082-2099`) stores neither mentor-edge provenance on hires (`:1133-1137, 1219-1221`) nor `owner_shadow`/`tree_shadow` inside its existing `inputs JSONB` column. (`owner_decisions` at `coaching_carousel.py:1050` is intentionally active-only so shadow never burns `vetoes_used`.)
   - **Active-only today (blocked for shadow P5-11):**
     - `media_voters`: `newsroom/award_ballots.py:303-310` (`decide_awards`, `decide_all_pro`) returns `None` unless `mode == "active"`; `newsroom/swarm_dispatcher.py:1480-1507` runs ballots only inside article generation (`Week 19` All-Pro, `Week 22` Awards), which `season_loop.py` disables with `--no-articles`; and `store_results`/`store_all_pro` (`award_ballots.py:186-229`) delete and overwrite live `awards` rows. Meanwhile `swarm_dispatcher.py:1987, 2002` already guards ballot reads with `feature_mode(cur) == "active"`.
     - `scout_directors`: `weekly_capture.py:517-569, 712, 756` **does** run `step_scouting_season` and `step_scouting` on `watch_save` ingests (`season_loop.py:293, 323`), and `scouting_engine.directors_for` (`:643-658`) + `director_signals` (`:719`) **do** run in `shadow` (provided `persona_lifecycle_batches` has a `staff:scout` receipt per `reviewed_scout_context` at `:479-515`). However, `scouting_engine.default_extras` (`:718, 727-728, 745-746`) sets `active = out.get("directors_mode") == "active"` and withholds `extra_bias` and director report rows unless `active`, recording nothing counterfactual in `shadow`.
     - What shadow already records: `default_extras` writes `scout_directors={"mode", "directors", "board_bias": False}` into the step's `params` (`scouting_engine.py:720-724`), which `scout_runs.params` stores (`:415`) — a director count, no diff.
     - Live checkout: `p8-08-rootcause`'s `scouting_engine.py` edit is committed (`7d8c244f`) and its claim released (M-0932, M-0936); the file is clean on `main`. Latest migration is `db/migrations/2027_02_30_fact_gate.sql`.

3. **Target dataset gaps verified (`data/tuning/decision_targets.json`, `data/history/.cache/`, `TUNING_ACCEPTANCE_THRESHOLDS.md`):**
   - `data/tuning/decision_targets.json` contains **7** keys (`career_length`, `retirement_age`, `coach_changes`, `trades`, `team_movement`, `draft_by_round`, `rookie_usage`) backing `A1`–`A7`.
   - `data/history/.cache/` holds nflverse `players`, `rosters_1999..2025`, `draft_picks`, `games`, `trades`, `standings`, `stats_player_*`, `stats_team_reg_*`. It has **no** contracts, GM/coordinator tenures, holdout/trade-request logs, or club cash/facility ledgers. `engines/nfl_mirror/contracts.py:3` confirms nflverse hosts OTC `historical_contracts.parquet` (contract `years`, `apy`, `value`, `guaranteed`, `team`, `year_signed` — still no FA wave, counter, or cut-vs-sign breakdown). `TUNING_ACCEPTANCE_THRESHOLDS.md:250-290` already deferred GM/coordinator changes & holdouts/public trade requests (§4) and rejected FA dollars/season in favor of `A5` `team_movement` (§5).

4. **Checklist inaccuracies identified in `docs/CLOSE_OUT_CHECKLIST.md:361-377`:**
   - No `P5-00` gate row exists yet to enforce reporting readiness before tuning a feature.
   - `P5-07` (`trade_requests` + `retirement`) and `P5-10` (owner family) risk misreading `A2` (`retirement_age`) and `A3` (`coach_changes`) as feature measurements; `A2`/`A3` are league health gates (which shadow returns baseline for by definition), not feature-diff measurements.

---

## 1. Scope

### In
- **Reporting spine:** `engines/tuning/feature_compare.py` (generating `features_<season>.md` + `features_<season>.json` across all 20 `FEATURES` with explicit `OFF — not measured: ...` or `NOT_MEASURED: <reason>` per unmeasured feature/metric, zero silent passes, and P5-14 `all-features-shadow` switchboard readiness summary) + `engines/tuning/season_loop.py` integration (`feature_report`, `feature_fn`, `--no-features`, `--feature-targets`).
- **Evidence persistence & readers for recorded features (no engine-decision behavior change in `shadow`):**
  - One compact **summary row per feature-season** in a new additive table `personality_shadow_summaries` for the three rollback steps (`evolution`, `focus_refresh`, `trade_requests`), written after the rollback so no decision state persists (§2.2a). `contracts_*` needs no new writer: its receipts already sit in a committed `league_office_runs` row and the reader rolls them up per season.
  - Zero-DDL JSONB shadow persistence in existing columns for `coach_hot_seat.inputs` (`owner_patience`), `gm_team_seasons.hot_seat_inputs` (`owner_patience`), and `staff_moves.inputs` (`owner_hiring`, `owner_meddling` carousel, plus `coaching_tree_hiring` mentor-edge provenance & `tree_shadow`).
  - Three cleanly split read-only extractor modules covering all 20 features (`feature_readers_core.py`, `feature_readers_office.py`, `feature_readers_owners.py`) reading DB tables, `league_office_runs.summary->'personality'`, `progression_events.metadata->'personality_development_v1'`, `agent_loop_decisions`, `season_stat_general.downs_played`, `owner_cash_ledgers`/`team_cap_seasons`, and shadow JSON receipts.
- **P5-11 shadow-observability design changes (guarded & reversible):**
  - Additive migration `db/migrations/2027_02_31_p5_shadow_observability.sql` (`award_ballot_shadows`, `scout_director_shadows`) + `db/init_db.sql`.
  - Ballot-only shadow path for `media_voters` running at Week 19 (`ALL_PRO`) and Week 22 (`AWARDS`) even with `--no-articles`, storing ballots in `award_ballots` and winners in `award_ballot_shadows` without touching `awards`.
  - Shadow board/report counterfactual diff recording for `scout_directors` in `engines/scouting_engine.py` into `scout_director_shadows` without altering `scout_team_boards` or `scout_reports`.
- **Target decisions & proposals:** explicit options + recommendations for the four missing targets (`D1` FA band, `D2` holdout/trade-request band, `D3` hire quality, `D4` cash-to-cap) and `data/tuning/feature_targets.json` config, plus **proposals only** (no edits) for `docs/CLOSE_OUT_CHECKLIST.md` (`P5-00`, `P5-07`, `P5-10`).

### Out
- Building code, running migrations, running `season_loop` on the PC/Madden, writing to any tuning DB, or running live LLM calls during `/propose`.
- Editing shared files directly (`docs/CLOSE_OUT_CHECKLIST.md`, `PROJECT_SPEC.md`, `CLAUDE.md`).
- Changing any active personality formula/weight (`personality_development`, `owner_policy`, `contracts_engine`, `free_agency_engine`, `player_trade_requests`).
- Curation of new external datasets that do not exist in `nflverse` (`D2` holdouts/requests, `D3` hire quality, `D4` cash-to-cap) — recorded honestly as `"not scorable in P5"` unless JR chooses an explicit override in §8.
- Multi-season `P6` clearance automation (covered after `P5-14`).

---

## 2. Design

### 2.1 Spine: `engines/tuning/feature_compare.py` + `engines/tuning/season_loop.py`

1. **`engines/tuning/feature_compare.py`:**
   - Mirrors `engines/tuning/decision_compare.py:1-138, 1252-1335`:
     - Status constants: `PASS`, `FAIL`, `REPORT_ONLY`, `NOT_MEASURED`, `OFF`, `INCOMPLETE`.
     - Dataclasses: `FeatureMetric(key, label, value, target, status, note)` and `FeatureSection(feature, mode, version, shadow_since, status, metrics, reasons, sources)` and `FeatureReport(season, db_name, league_id, all_shadow_ready, sections, generated_at)`.
     - **`extract(cur, season, *, targets=None, outputs_root=None)`**:
       1. Resolves `league_id` from `league_state` (nullable if table missing) and calls `personality.features.snapshot(cur, league_id)` (`personality/features.py:255`). Builds the P5-14 `all_shadow_ready` audit (`{f: mode}` over `personality.features.FEATURES`, counting `off` vs `shadow` vs `active`).
       2. Loops over all **20** entries in `personality.features.FEATURES` in canonical order:
          - If `mode == "off"`: appends `FeatureSection(feature=f, mode="off", status=OFF, reasons=[f"not measured: feature mode is 'off' in personality_feature_modes"])`. Never silently drops a feature row or marks it passing.
          - If `mode in ("shadow", "active")`: dispatches to the dedicated reader (`feature_readers_core`, `feature_readers_office`, `feature_readers_owners`). If required tables, ticks, receipts, or targets are absent, sets status `INCOMPLETE` or `NOT_MEASURED` with an explicit `"not measured: <reason>"` string. Target-gated checks (`PASS`/`FAIL`) run only where an approved target exists in `data/tuning/feature_targets.json` or `decision_targets.json`; policy/counterfactual telemetry uses `REPORT_ONLY` with hard invariant checks (e.g., leak caps, rejected producer count `== 0`, veto cap compliance).
     - **Overall verdict (`report.overall`)**: `FAIL` if any feature metric `FAIL`s an invariant/gate; `INCOMPLETE` if any `shadow`/`active` feature has `INCOMPLETE` / `NOT_MEASURED` evidence (unless explicitly tagged `"not scorable in P5"` per approved target policy); `COMPLETE` if all enabled features have complete evidence and 0 failures.
     - **`format_report(report) -> str`** & **`run(dsn, season, *, targets_path=None, out_dir=None, outputs_root=None, connect=None, write=True) -> dict`**:
       - Uses `connect_read_only(dsn)` (`autocommit=True`, `default_transaction_read_only=on`).
       - Writes `<out_dir>/features_<season>.md` and `<out_dir>/features_<season>.json` beside `decisions_<season>.md` in `data/tuning/seasons/<run>/`.
       - CLI: `python3 -m engines.tuning.feature_compare --dsn DSN --season 2026 [--targets PATH] [--out-dir DIR] [--outputs-root DIR] [--no-write] [--json]`.

2. **`engines/tuning/season_loop.py`:**
   - Add `feature_report(run, season, out_dir, *, targets_path=None, outputs_root=None, connect=None)` immediately below `decision_report` (`:365-391`), using identical fail-soft error handling (`psycopg.Error`, `FileNotFoundError`, `ValueError` → `{"skipped": ...}` without failing a finished season).
   - Extend `run(..., feature_fn=None, feature_targets=None)` (`:396-488`): call `feature_fn(name, season, run_dir, targets_path=feature_targets)` right after `decision_fn`, storing `out["feature_report"]` in `run.json`.
   - Extend `main(...)` (`:491-542`) with `--no-features` and `--feature-targets` (wiring `feature_fn=None if args.no_features else feature_report`).

---

### 2.2a Shadow summary rows for the rollback steps (`personality_shadow_summaries`)

- **Why:** `evolution`, `focus_refresh` and `trade_requests` roll back in shadow (`pipeline/watch_save.py:859-860`, `:948-949`, `:1166-1169`) and leave only files under `verify_output/` (git-ignored, overwritten per season, not visible from another machine). A report must be able to read a season later, from the tuning DB alone.
- **Table** (additive, in U0's migration): `personality_shadow_summaries(feature TEXT, universe_id TEXT, season INT, mode TEXT, summary JSONB NOT NULL, report_path TEXT, schema_version INT NOT NULL DEFAULT 1, updated_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY (feature, universe_id, season))`.
- **What goes in `summary`:** counts only, never decisions to replay — evolution `report["counts"]` (`checked`, `candidates`, `applied`/would-apply, `drawn_out`, `blocked`), focus `report["counts"]` (`checked`, `kept`, `replaced`, `jr_stale`), trade requests a `ticks` map `{tick: counts}` merged on each tick (`ON CONFLICT … DO UPDATE SET summary = jsonb_set(...)`) so the season keeps one row.
- **Writer:** new helper `personality/shadow_summary.py` (`record(conn, feature, universe_id, season, mode, summary, report_path=None)`), called by `watch_save.py` **after** `conn.rollback()` in its own short transaction, skipped silently when the table is not migrated (`_regclass`), and never fatal to the ingest (same `except` shape as `:1179`). In `active` it writes the same counts, so a report reads one shape in both modes.
- **Unchanged:** the `.md` reports and the per-tick trade JSON stay as they are (operators read them); the reader prefers the row and falls back to the files.
- **Rollback:** delete the three helper calls; `DROP TABLE personality_shadow_summaries`. No other table reads it.

### 2.2 Readers & Shadow Persistence over Existing Evidence

| Feature | Primary Source(s) | Extracted Signals & Invariants | Shadow Gap Addressed |
|---|---|---|---|
| `producers` | `relationship_producer_runs`, `relationship_pending_events`, `relationship_roster_observations` | Tick coverage (`1..max_tick` vs `games` + offseason), `FAILED` count (`== 0`), summed `appended`/`duplicates`/`held`/`rejected`/`dropped`, `PENDING` count & `DROPPED` reasons | None (DB persisted) |
| `relationships` | `persona_relationship_events`, `persona_lifecycle_universes`, `personality.relationships.project_relationships` | Active personas with season events, event `kind`/`source_kind` mix, projected end-of-season `_trust` quantiles (`min/p10/med/p75/p90/max`), `% capped at ±cap`, negative/positive shares | None (DB persisted) |
| `profiles` | `persona_core_profiles`, `persona_lifecycle_people`, `persona_lifecycle_bindings`, `players`, `coaches` | Seeded profile counts by `persona_type`, unbound roster count/ratio, trait-count distribution | None (DB persisted) |
| `evolution` | DB `persona_evolution_runs` / `persona_evolution_candidates`; shadow: `personality_shadow_summaries` row, `.md` fallback | Candidates evaluated, `applied` / would-apply rate, max changes/persona (`<= 1`), `drawn_out`/`blocked` breakdown, slider steps vs trait adds | **U1:** summary row in `personality_shadow_summaries` (§2.2a); `.md` fallback |
| `focus_refresh` | DB `persona_focus_runs` / `persona_focus`; shadow: `personality_shadow_summaries` row, `.md` fallback | Checked personas, `kept` / `refreshed` / `jr_stale`, `want` vs `fear` slot counts, `stale_causes` concentration | **U1:** summary row in `personality_shadow_summaries` (§2.2a); `.md` fallback |
| `contracts_ambition`, `contracts_relationships` | `league_office_runs.summary->'personality'` (`feature='contracts'`), `contract_policy_decisions` (if UI present), `contract_offers` | Season roll-up of the per-run `counts`/`receipts` (no new writer), evaluation count across `resign` / `free_agency:<w>` / `udfa`, counterfactual `ACCEPT`/`COUNTER`/`REJECT` flip rate, utility delta distribution, UI receipt count (if any). Target per **D1**. | Read `league_office_runs.summary` primarily; don't require `contract_policy_decisions` for CPU seasons |
| `development_learning` | `progression_events.metadata->'personality_development_v1'` | Events with block, nonzero `shadow_effect` (or `attributed_effect` in active), per-rating shift distribution (`min/med/p90/max`), `cap_reasons` (`SHADOW_CAPS_NOT_CONFIGURED` vs active cap hits), `mentor.status` | Read exact `personality_development_v1` JSONB key (`progression_checkpoint.py:54`) |
| `trade_requests` | `player_trade_request_decisions`/`requests`/`actions` (active) OR `verify_output/personality_trade_requests/shadow_*_<S>_*.json` (shadow) | Evaluated players, `outcome` mix (`REQUEST`/`NO_REQUEST`/`DEFERRED`/`INELIGIBLE`), qualified causes (`LOST_ROLE`/`BROKEN_PROMISE`/`TREATMENT`), active episodes & public shares. Target per **D2**. | **U1:** per-season row with a `ticks` map (§2.2a); per-tick JSON fallback (latest tick per player-season) |
| `retirement` | `league_office_runs.summary->'personality'` (`feature='retirement'`, `player:<pgid>`) + `player_retirements` | Evaluated retirees, keep/retire flip count (`baseline[0] != adjusted['keep']`), `blocked` reason count, flip age breakdown (**never** uses A2 as feature signal) | Stops P5-07 misreading A2 |
| `development_opportunity` | `league_office_runs.summary->'personality'` (`chart:<team_id>`) + `season_stat_general.downs_played`, `depth_charts`, `players.age` | Counterfactual close-call `SWAP` flips in LO receipts + realized snap share (`downs_played / team_side_max`) by cohort (`age <= 24` youth vs `25..29` vs `age >= 30` veteran, starter vs backup) | Combines shadow counterfactual + realized snaps |
| `coach_loop` | `agent_loop_decisions` (`persona_type = 'coach'`) | Counts by `kind` (`CHART`, `PROMISE`, `PROMISE_REVIEW`, `INBOX_REPLY`), `choice_source` (`POLICY`/`MODEL`/`MODEL_REJECTED`), override rate (`chosen_key != policy_key`), `SWAP` rate on close calls, weekly `MARQUEE_PER_WEEK <= 4` invariant | None (DB persisted) |
| `player_loop` | `agent_loop_decisions` (`persona_type = 'player'`) + `league_office_runs.summary->'personality'` (`_counter_chooser`) | Counts by `kind` (`CONTRACT`/`LEAK`/`INBOX_REPLY`), action mix (`ACCEPT`/`COUNTER_MIN`/`ASK`/`HARD`/`REJECT`/`LEAK_AND_COUNTER`), `LEAK` cap invariant (`<= 1/player/season`, `<= 3/week`), counterfactual acceptance/counter flip diff (verifying acceptance bar unchanged). Links **D2**. | Cross-joins `league_office_runs` for acceptance invariance proof |
| `owner_patience` | `coach_hot_seat` (`inputs->'owner_shadow'`), `gm_team_seasons` (`hot_seat_inputs->'owner_shadow'`), `coach_tenures` | Teams evaluated, HC & GM shadow firing flip counts (`fired != owner_fired`), tenure length quantiles (**never** uses A3 as feature signal) | **U2:** store `inputs['owner_shadow']` & `hot_seat_inputs['owner_shadow']` (0 DDL) |
| `owner_hiring` | `staff_moves` (`HC`/`OC`/`DC`/`GM`), `gm_team_seasons`, `staff_moves.inputs->'owner_shadow'`, `hiring_<S>.json` sidecar | Hires by role & `source`, retread/first-timer share, GM tier mix, `owner_shadow` candidate/tier/order flip rate. Target per **D3**. | **U2:** store `owner_shadow` in `staff_moves.inputs` + sidecar |
| `coaching_tree_hiring` | `staff_moves` (`inputs->'tree_provenance'`, `inputs->'tree_shadow'`), `tree_<S>.json` sidecar | Tree-connected hires share, mentor-edge breakdown (`HC->COORD`, `SHARED_STAFF`), `REHIRED` protege count, `tree_shadow` pick flip rate | **U2:** store `tree_provenance` & `tree_shadow` in `staff_moves.inputs` |
| `owner_spending` | `owner_cash_ledgers`, `facility_upgrades`, `team_cap_seasons`, `league_office_runs.summary->'personality'` (`owner_spending`) | Team cash utilization (`(staff_payroll+opex_committed+capex_spent+dead_buyouts)/total_cash_budget`), reserve ratio, facility CapEx orders by `wealth_band`, `owner_spending` FA bid nudges. Target per **D4**. | None (DB persisted) |
| `owner_meddling` | `league_office_runs.summary->'personality'` (`owner_meddling`), `staff_moves.inputs->'owner_shadow'`, `owner_decisions` | Shadow vs active `APPROVE`/`VETO`/`PUSH` counts across signings & HC hires; invariant check that `shadow` writes `0` rows to `owner_decisions` and `active` stays `<= 1 veto/team/season` | **U2** (carousel) + LO receipts |

*(Sidecar root parameter `outputs_root` defaults to `os.path.join(ROOT, "verify_output")` and is injectable in tests and CLI `--outputs-root`.)*

---

### 2.3 Design Changes Prerequisite for P5-11 & Coaching Tree

Because `media_voters`, `scout_directors`, and `coaching_tree_hiring` either suppress shadow computation (`media_voters`, `scout_directors`) or drop provenance (`coaching_tree_hiring`), three scoped design changes are required:

1. **`media_voters` — Ballot-Only Shadow Path (`award_ballot_shadows`)**
   - **Problem today:** `newsroom/award_ballots.py:303-310` and `swarm_dispatcher.py:1480-1507` run ballots only when `mode == "active"` and only inside LLM article generation (which `season_loop.py` disables with `--no-articles`), while `store_results`/`store_all_pro` (`award_ballots.py:186-229`) overwrite `awards`.
   - **Smallest reversible design:**
     - Split pure ballot+tally computation (`compute_awards`, `compute_all_pro`) from `awards` table writes in `newsroom/award_ballots.py`.
     - Add `run_ballot_shadow(cur, season, scope)` in `newsroom/award_ballots.py`: when `feature_mode(cur) == "shadow"`, writes individual voter ballots to existing `award_ballots` (safe: `swarm_dispatcher.py:1987, 2002` checks `feature_mode == "active"` before reading `award_ballots`) and stores consensus winners + tally summary into new additive table **`award_ballot_shadows`** (`season, scope ('AWARDS'|'ALL_PRO'), award_key, winner_id, winner_name, team_id, position, points, votes, baseline_winner_id, differs, tally JSONB, ballot_version, created_at`; PK `(season, scope, award_key)`). Never touches `awards`.
     - Wire idempotent call `step_media_voters(season, week)` in `pipeline/weekly_capture.py` inside `run_weekly_engines` (triggered once `week >= 19` for `ALL_PRO` and `week >= 22` or offseason stop for `AWARDS`, skipped cleanly if `mode == 'off'` or already recorded for `(season, scope)`). Zero LLM calls, compatible with `--no-articles`.
   - **Risk & rollback:** Risk is accidentally running `DELETE FROM awards` in `shadow` or `swarm_dispatcher` reading shadow `award_ballots` early. Guarded by explicit `if mode == "active"` check around `store_results`/`store_all_pro` and existing `swarm_dispatcher.py:1987, 2002` `active` guards; rollback is dropping `step_media_voters` call + `DROP TABLE award_ballot_shadows` (leaving `awards` untouched).

2. **`scout_directors` — Non-Invasive Shadow Diff Recording (`scout_director_shadows`)**
   - **Problem today:** `season_loop` already triggers `weekly_capture.step_scouting` (`:712`), and `directors_for` (`scouting_engine.py:649-654`) + `director_signals` (`:719`) already execute in `shadow`, yet `default_extras` (`:718, 727, 745-746`) skips `extra_bias` and team report computation unless `active`.
   - **Smallest reversible design:**
     - In `engines/scouting_engine.py` `default_extras`, when `directors_mode == "shadow"` and `directors` is populated: keep live `out["boards"]` (`scout_team_boards`) and `out["reports"]` (`scout_reports`) **100% neutral** (identical to today's `directors=None` write), compute counterfactual director-leaned top-100 board (`sb.board(..., extra_bias=...)`) and director report grade deltas (`sd.board_bias`) on copies, and record compact per-team per-step diff summaries (`max_abs_rank_shift`, `mean_abs_rank_shift`, `top_32_turnover`, `top_100_turnover`, `report_grade_shifts` count & max/mean `|bias|`, `lens`) into new additive table **`scout_director_shadows`** (PK `(draft_season, step, team_id)`). Note: requires `persona_lifecycle_batches` `staff:scout` receipt per `reviewed_scout_context` (`:479-515`); if absent, records explicit `"not measured: no staff:scout lifecycle receipt"` in `features_<S>.md`.
   - **Risk & rollback:** Risk is polluting Draft Room (`scout_team_boards`), `scouting_reports.rewrite` (`scout_reports`), or CPU draft picks (`--calibrate`) with leaned grades in shadow. Writing counterfactual diffs only to `scout_director_shadows` makes board/draft/LLM leakage impossible; rollback is ignoring/dropping `scout_director_shadows`.

3. **`coaching_tree_hiring` — Hire Provenance & Shadow Recording (0-DDL JSONB)**
   - **Problem today:** `engines/coaching_carousel.py:947-961, 1205-1215` computes `candidate_term` / `follow_candidates` and puts counterfactual flips into in-memory `report["tree_shadow"]`, while `_move` (`:1133-1137, 1219-1221`) writes `staff_moves` without recording which mentor/tree edge produced the bonus or `REHIRED` bond.
   - **Smallest reversible design:**
     - Populate `inputs JSONB` (already present on `staff_moves` since `2026_12_24_staff_moves_inputs.sql`, `db/init_db.sql:2098`) on every carousel `HIRED` move (`HC`, `OC`, `DC`) with `tree_provenance: {mentor_coach, mentor_id, edge_kind, tree_bonus, followed_from_hc}` (when a tree edge contributed) and `tree_shadow: {picked, tree_pick, edge}` (when `coaching_tree_hiring == 'shadow'` and pick differed), plus emit `verify_output/personality_owners/tree_<season>.json` for cycle-wide totals. Zero schema change, zero effect on active hire ranking.
   - **Risk & rollback:** Risk is breaking any reader of `staff_moves.inputs` expecting only `{opening_rank, openings, appeal, parts}`. Existing readers checked in `coaching_carousel.py` / `decision_compare.py` access specific keys with JSONB `->>` / `.get()`, so additive sub-keys are non-breaking; rollback removes only those sub-keys.

---

### 2.4 Missing Targets & Curatability Assessment (Decisions for JR)

| Decision | Feature(s) & Checklist | Can it be curated from `nflverse` today? | Options | Recommendation |
|---|---|---|---|---|
| **D1: FA band** | `contracts_ambition`, `contracts_relationships` (**P5-05**) | **Partially:** nflverse does **not** track FA waves, counter rounds, or FA vs extension/cut-sign splits. `engines/nfl_mirror/contracts.py:3` confirms OTC `historical_contracts.parquet` exists upstream (un-cached today) for signed contract `years`/`apy`/`guaranteed`. Meanwhile `TUNING_ACCEPTANCE_THRESHOLDS.md §5` (`:263-273`) already **rejected** raw FA dollars/season and selected **A5 (`team_movement`)**. | **A:** Record external FA dollars/counter targets as **`"not scorable in P5"`**; pair **A5** (`team_movement` 0.179–0.265) as league-health check with counterfactual acceptance/APY-delta sanity telemetry in `features_<S>.md`.<br>**B:** Fetch OTC `historical_contracts.parquet` via `nflverse` to curate signed APY-by-position-tier & term distribution (`2015–2025`) as a coarse shape band (still no counter/wave band). | **Option A** (do not invent an FA-dollars gate §5 already rejected; report counterfactual contract shifts cleanly alongside A5). Choose B only if you want OTC term/APY quantiles added to `decision_targets.json`. |
| **D2: Holdout / trade-request band** | `trade_requests`, `player_loop` leak rate (**P5-07**, **P5-09**) | **No.** `nflverse` `trades.csv` contains executed trades only (`A4`), zero holdouts, trade requests, or media leaks. Already in `TUNING_ACCEPTANCE_THRESHOLDS.md §4` (`:254`). | **A:** Record external band as **`"not scorable in P5"`**; score **policy cap compliance** (`LEAK <= 1/player/season`, `<= 3/week`, `REQUEST` eligible bounds, `REQUEST` count <= `A4` sanity check) and report causes/counts.<br>**B:** Supply JR-authored numeric sanity band (e.g., `1–8` requests/season, `<= 2` leaks/week). | **Option A** (honest `"not scorable in P5"` for external band + strict internal cap checks so P5-07/P5-09 aren't blocked or guessed on vibes). |
| **D3: Hire quality** | `owner_hiring`, `coaching_tree_hiring` (**P5-10**) | **No.** `nflverse` `games.csv` gives HC changes (`A3`) only; no GM/OC/DC tenures, candidate pools, or hire-quality ratings. Already deferred (`TUNING_ACCEPTANCE_THRESHOLDS.md §4:253`, `decision_compare.py:108-109`). | **A:** Record `"hire quality"` as **`"not scorable in P5"`**; use **A3** strictly as non-regression health check and evaluate `owner_hiring`/`coaching_tree_hiring` on shadow counterfactual flip rate, mentor-edge share, retread/promotion mix.<br>**B:** Manually curate 2015–2025 GM & OC/DC turnover counts (still measures turnover count, not hire quality). | **Option A** (`"not scorable in P5"` for hire quality; counterfactual flip & mix telemetry only). |
| **D4: Cash-to-cap** | `owner_spending` (**P5-10**) | **No.** NFL clubs do not publish owner off-cap cash budgets, staff payrolls, or facility CapEx in `nflverse`. | **A:** Record external cash-to-cap target as **`"not scorable in P5"`**; verify **ledger solvency & style differentiation** (`AGGRESSIVE` / `BALANCED` / `FRUGAL` CapEx & FA bid nudge differences across `owner_cash_ledgers` + `team_cap_seasons`).<br>**B:** Hand-curate Spotrac/Forbes club cash estimates outside `nflverse`. | **Option A** (`"not scorable in P5"` + structural cash/capex/style differentiation telemetry). |

---

### 2.5 Proposed `docs/CLOSE_OUT_CHECKLIST.md` Updates (**Proposals Only — Do Not Edit Here**)

Per shared-file constraints, this plan **proposes** (and does not edit) three updates in `docs/CLOSE_OUT_CHECKLIST.md §7.3`:

1. **Add `P5-00` before `P5-01` (refined from `docs/reference/P5_REPORT_READINESS.md` §5):**
   > `| ☐ | **P5-00** | **Feature reports ready before tuning.** Run \`python3 -m engines.tuning.feature_compare --dsn <tuning DB> --season S\` (wired into \`season_loop.py\` beside \`decision_report\`) to write \`data/tuning/seasons/<run>/features_<season>.md\` and \`.json\`. Every feature in \`personality.features.FEATURES\` (all 20) renders explicitly: features in \`off\` print \`OFF — not measured\`; shadowed/active features print their signal metrics plus either an approved target check or explicit \`NOT_MEASURED: <reason>\` / \`"not scorable in P5"\` tag. A feature without its report (or missing \`P5-11\` shadow observability) cannot be started. **Done when:** \`features_<season>.md\` covers all 20 features cleanly and passes synthetic report-spine checks. | M |`

2. **Clarify `P5-07` (`trade_requests` + `retirement`) — stop treating `A2` as `retirement`'s feature measurement:**
   - Replace `"Tune trade_requests + retirement against their bands."` with:
     `Tune trade_requests + retirement: inspect retirement counterfactual keep/retire flips from league_office_runs.summary->'personality' and trade_requests shadow JSON receipts (A2 retirement_age remains a baseline health gate, not the retirement feature diff; trade_requests external band is "not scorable in P5" per D2 unless set).`

3. **Clarify `P5-10` (owner family) — stop treating `A3` as `owner_patience` / `owner_hiring`'s feature measurement:**
   - Append to `P5-10`:
     `(Measure owner_patience from coach_hot_seat/gm_team_seasons owner_shadow + tenure duration, coaching_tree_hiring from staff_moves mentor provenance + tree_shadow, owner_spending from owner_cash_ledgers/team_cap_seasons/LO receipts, and owner_meddling from owner_decisions/LO receipts; A3 coach_changes is a health gate only, never the owner feature measurement.)`

---

## 3. Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| **Shadow leakage into live gameplay/LLM/UI (`media_voters`, `scout_directors`)** | Medium–High: writing `awards` or `scout_team_boards`/`scout_reports` in `shadow` could alter Draft Room UI, draft picks, or article checks. | `media_voters` in `shadow` writes ONLY `award_ballots` (already guarded by `feature_mode == "active"` in `swarm_dispatcher.py:1987, 2002`) + new `award_ballot_shadows`, never touching `awards`. `scout_directors` in `shadow` writes ONLY `scout_director_shadows`, leaving `scout_team_boards` and `scout_reports` byte-for-byte identical to `directors=None`. |
| **Shared files with live sessions** | Low: `scouting_engine.py` was edited by `p8-08-rootcause` (committed `7d8c244f`, released M-0936); `pipeline/weekly_capture.py`, `pipeline/watch_save.py` and `db/init_db.sql` are hot files. | No open claim covers any §5 path as of M-0950 (checked 2026-11-12). Each unit re-reads the board and posts a CLAIM before its first edit; a unit whose file is claimed waits rather than merging over it. |
| **Shadow summary row read as decision state** | Low: a later engine could start reading `personality_shadow_summaries` as if it were applied state. | The table holds counts only, carries `mode`, and the helper's docstring and the spec say report-only; no engine imports `personality/shadow_summary.py` except `watch_save.py`. |
| **Missing `staff:scout` lifecycle batch on fresh tuning DBs** | Medium: `scouting_engine.reviewed_scout_context` (`:479-515`) returns `None` without a `staff:scout` receipt in `persona_lifecycle_batches`, leaving `scout_director_shadows` empty. | `feature_readers_owners.py` detects `directors_mode` vs `scout_director_shadows` count and emits explicit `INCOMPLETE — not measured: 0 scout_director_shadows rows (check persona_lifecycle_batches staff:scout receipt)` rather than silent pass. |
| **Shadow runs rolling back DB state before `feature_compare.py` runs** | Medium: `evolution`, `focus_refresh`, and `trade_requests` roll back DB changes in `shadow`. | `U1` writes one `personality_shadow_summaries` row per feature-season after the rollback (§2.2a); `contracts_*` is rolled up from committed `league_office_runs` rows; `feature_compare.py` reads those first and falls back to the `.md`/JSON files, with `--outputs-root` for isolated tests. |
| **`development_learning` caps unset in shadow** | Low: `progression_checkpoint.py:115-123` records `SHADOW_CAPS_NOT_CONFIGURED` and uncapped `shadow_effect` if `limit_config` isn't passed. | `feature_readers_office.py` explicitly surfaces `SHADOW_CAPS_NOT_CONFIGURED` count alongside `shadow_effect` quantiles so reviewers know caps weren't active yet. |

---

## 4. Tests

All tests run offline under `pytest -m "not integration"` using fake cursors, temporary `outputs_root` directories, and fixture snapshots (no live Postgres, no PC, no Madden, no network, no LLM calls).

- **`tests/test_p5_shadow_migration.py` (`U0`):** the migration applies to an empty schema text-parse check, `db/init_db.sql` carries the same three tables, and the ledger row is present (fake cursor; no database).
- **`tests/test_watch_save_shadow_summaries.py` (`U1`):**
  1. `step_personality_evolution` in `mode="shadow"` rolls back, keeps the `.md`, and then writes one `personality_shadow_summaries` row (`feature='evolution'`) with the report counts; no `persona_evolution_*` insert survives.
  2. `step_focus_refresh` in `mode="shadow"`: same shape (`checked`, `kept`, `replaced`, `jr_stale`).
  3. `step_trade_requests` in `mode="shadow"` over two ticks leaves one row whose `ticks` map has both ticks; the per-tick JSON is still written; `player_trade_request_*` stays empty.
  4. An unmigrated table (`_regclass` false) or a helper error never fails the ingest; re-running a season overwrites its row.
- **`tests/test_owner_tree_shadow_persistence.py` (`U2`):**
  1. `coaching_carousel.hiring_cycle` stores `tree_provenance` on `HC`/`OC`/`DC` `staff_moves.inputs` when `coaching_tree_hiring` is `active`, and `tree_shadow` when `shadow`, without altering pick choice.
  2. `coaching_carousel` in `owner_hiring`/`owner_meddling == 'shadow'` writes `owner_shadow` in `staff_moves.inputs` and writes **0** rows to `owner_decisions`.
  3. `coach_hot_seat.run` and `gm_rollover.hot_seat_only` persist `owner_shadow` into `coach_hot_seat.inputs` and `gm_team_seasons.hot_seat_inputs` in `shadow` without changing `fired`.
- **`tests/test_p5_11_shadow_observability.py` (`U3`):**
  1. `award_ballots.run_ballot_shadow` in `mode="shadow"` computes All-Pro (Week 19) & 6 AP Awards (Week 22), writes `award_ballots` + `award_ballot_shadows` (including `differs` vs baseline `awards`), and makes **0** `DELETE`/`INSERT` calls on `awards`.
  2. `weekly_capture.run_weekly_engines` triggers `step_media_voters` idempotently at Week 19 / Week 22 even under `--no-articles`.
  3. `scouting_engine.default_extras` in `directors_mode="shadow"` keeps `out["boards"]` and `out["reports"]` byte-for-byte equal to `directors=None`, while persisting counterfactual rank/grade shifts into `scout_director_shadows`.
- **`tests/test_feature_readers_core.py` (`U4`):**
  1. `producers` flags `FAILED > 0` or missing regular-season ticks; passes completeness when ticks/observations match and `rejected == 0`.
  2. `relationships` projects `persona_relationship_events` via `project_relationships` and computes `_trust` quantiles & `±cap` share accurately.
  3. `profiles`, `evolution` (DB + `.json`/`.md` fallback), and `focus_refresh` (DB + `.json`/`.md` fallback) produce complete structured sections or explicit `INCOMPLETE` when empty.
- **`tests/test_feature_readers_office.py` (`U5`):**
  1. `contracts_ambition`/`contracts_relationships` reads `league_office_runs.summary->'personality'` counterfactual flips (plus optional `contract_policy_decisions`) and tags external band per D1.
  2. `development_learning` aggregates `metadata->'personality_development_v1'` (`shadow_effect`, `SHADOW_CAPS_NOT_CONFIGURED`).
  3. `trade_requests` reads `verify_output/personality_trade_requests/shadow_*_<S>_*.json` cleanly when DB tables are empty; `retirement` diffs `baseline` vs `adjusted` without touching A2; `development_opportunity` computes youth/vet snap share from `season_stat_general.downs_played`; `coach_loop`/`player_loop` assert `MARQUEE_PER_WEEK <= 4`, `LEAK <= 1/player/season & <= 3/week`, and counter acceptance invariance.
- **`tests/test_feature_readers_owners.py` (`U6`):**
  1. `owner_patience`, `owner_hiring`, `coaching_tree_hiring`, `owner_spending`, `owner_meddling` read shadow JSONB diffs, cash/cap ledgers, and verify `0` `owner_decisions` rows in `shadow`.
  2. `scout_directors` and `media_voters` read `scout_director_shadows` and `award_ballot_shadows` (or active tables) and emit explicit `INCOMPLETE` when shadow rows are absent.
- **`tests/test_feature_compare.py` (`U7`):**
  1. Iterates all 20 `FEATURES`; `off` features always emit `OFF — not measured`; missing evidence/targets never produce a silent pass (`INCOMPLETE`/`NOT_MEASURED`).
  2. P5-14 check reports `all_shadow_ready=True` only when all 20 features are `shadow`/`active`.
  3. Writes deterministic `features_<S>.md` and `features_<S>.json` via `connect_read_only` and handles CLI args (`--no-write`, `--json`, `--outputs-root`).
- **`tests/test_season_loop_features.py` (`U8`):**
  1. `season_loop.run` invokes `feature_fn` after `decision_fn`, records `out["feature_report"]`, and writes `features_<S>.md/.json` beside `decisions_<S>.md`.
  2. `--no-features` disables it cleanly; DB/target errors return `{"skipped": ...}` without failing the season run.

---

## 5. Work Breakdown

| Unit | Owns (exclusive paths) | Depends On | Verify Command |
|---|---|---|---|
| **U0** | `db/migrations/2027_02_31_p5_shadow_observability.sql` (`personality_shadow_summaries`, `award_ballot_shadows`, `scout_director_shadows`; the next free migration name at build time), `db/init_db.sql`, `tests/test_p5_shadow_migration.py` | DDL fixed in §2.2a/§2.3; drops a table if JR rejects D5 or D6 | `pytest -m "not integration" tests/test_p5_shadow_migration.py` |
| **U1** | `pipeline/watch_save.py`, `personality/shadow_summary.py` (new), `personality/evolution_run.py`, `personality/focus_run.py`, `tests/test_watch_save_shadow_summaries.py` | — (U0's DDL by spec; tests use fake cursors) | `pytest -m "not integration" tests/test_watch_save_shadow_summaries.py` |
| **U2** | `engines/coaching_carousel.py`, `engines/coach_hot_seat.py`, `engines/gm_rollover.py`, `tests/test_owner_tree_shadow_persistence.py` | — | `pytest -m "not integration" tests/test_owner_tree_shadow_persistence.py` |
| **U3** | `newsroom/award_ballots.py`, `pipeline/weekly_capture.py`, `engines/scouting_engine.py`, `tests/test_p5_11_shadow_observability.py` | **D5, D6** (U0's DDL by spec) | `pytest -m "not integration" tests/test_p5_11_shadow_observability.py tests/test_award_ballots.py tests/test_scouting_engine.py` |
| **U4** | `engines/tuning/feature_readers_core.py`, `tests/test_feature_readers_core.py` | U0, U1 (summary-row shape, §2.2a) | `pytest -m "not integration" tests/test_feature_readers_core.py` |
| **U5** | `engines/tuning/feature_readers_office.py`, `tests/test_feature_readers_office.py` | U1 (trade-request row), **D1, D2** | `pytest -m "not integration" tests/test_feature_readers_office.py` |
| **U6** | `engines/tuning/feature_readers_owners.py`, `tests/test_feature_readers_owners.py` | U0, U2, U3, **D3, D4** | `pytest -m "not integration" tests/test_feature_readers_owners.py` |
| **U7** | `engines/tuning/feature_compare.py`, `data/tuning/feature_targets.json`, `tests/test_feature_compare.py` | U4, U5, U6, **D1–D4** | `pytest -m "not integration" tests/test_feature_compare.py` |
| **U8** | `engines/tuning/season_loop.py`, `tests/test_season_loop_features.py` | U7 | `pytest -m "not integration" tests/test_season_loop_features.py tests/test_season_loop.py` |

**Done when** (every unit: its §4 tests exist, fail on the parent where they test new behaviour, and its Verify command passes; no unit edits `PROJECT_SPEC.md`):
- **U0:** the migration and `db/init_db.sql` define `personality_shadow_summaries`, `award_ballot_shadows`, `scout_director_shadows` exactly as §2.2a/§2.3, additive only (no `DROP`/`ALTER` of existing tables), with the ledger row.
- **U1:** shadow `evolution`/`focus_refresh`/`trade_requests` each leave one summary row per season after the rollback; `.md`/JSON outputs unchanged; an unmigrated DB or helper error never fails the ingest.
- **U2:** `owner_shadow`, `tree_provenance`, `tree_shadow` persist in the existing JSONB columns; hire and firing choices byte-identical to the parent in every mode; 0 `owner_decisions` rows in shadow.
- **U3:** shadow ballots make 0 writes to `awards`; shadow scouting leaves `scout_team_boards`/`scout_reports` equal to `directors=None`; diffs land in the two new tables.
- **U4–U6:** each of their features yields a complete section or an explicit `INCOMPLETE`/`NOT_MEASURED: <reason>`; D1–D4 sections carry `not scorable in P5 (D<n>)`.
- **U7:** `features_<S>.md/.json` list all 20 features in `FEATURES` order, `off` → `OFF — not measured`, no silent pass, P5-14 readiness line present.
- **U8:** `season_loop` writes `features_<S>.*` beside `decisions_<S>.*`, `--no-features` works, a report error never fails a finished season.

*(If JR chooses Option B in **D1** to curate OTC `historical_contracts.parquet`, add a small follow-up/Wave-2 unit **U5b** owning `engines/tuning/decision_targets.py` + `data/tuning/decision_targets.json` + OTC test fixture, keeping file ownership disjoint from `U1–U8`.)*

### File Ownership Check (sorted by path — 0 duplicates)

| File | Owner |
|---|---|
| `data/tuning/feature_targets.json` | U7 |
| `db/init_db.sql` | U0 |
| `db/migrations/2027_02_31_p5_shadow_observability.sql` | U0 |
| `engines/coach_hot_seat.py` | U2 |
| `engines/coaching_carousel.py` | U2 |
| `engines/gm_rollover.py` | U2 |
| `engines/scouting_engine.py` | U3 |
| `engines/tuning/feature_compare.py` | U7 |
| `engines/tuning/feature_readers_core.py` | U4 |
| `engines/tuning/feature_readers_office.py` | U5 |
| `engines/tuning/feature_readers_owners.py` | U6 |
| `engines/tuning/season_loop.py` | U8 |
| `newsroom/award_ballots.py` | U3 |
| `personality/evolution_run.py` | U1 |
| `personality/focus_run.py` | U1 |
| `personality/shadow_summary.py` | U1 |
| `pipeline/watch_save.py` | U1 |
| `pipeline/weekly_capture.py` | U3 |
| `tests/test_feature_compare.py` | U7 |
| `tests/test_feature_readers_core.py` | U4 |
| `tests/test_feature_readers_office.py` | U5 |
| `tests/test_feature_readers_owners.py` | U6 |
| `tests/test_owner_tree_shadow_persistence.py` | U2 |
| `tests/test_p5_11_shadow_observability.py` | U3 |
| `tests/test_p5_shadow_migration.py` | U0 |
| `tests/test_season_loop_features.py` | U8 |
| `tests/test_watch_save_shadow_summaries.py` | U1 |

*(Shared docs — `PROJECT_SPEC.md`, `docs/CLOSE_OUT_CHECKLIST.md`, `docs/reference/P5_REPORT_READINESS.md`, `docs/not_started/P5_FEATURE_REPORTS_PLAN.md` — are intentionally excluded from unit ownership and updated only via explicit non-overlapping hunks at close-out.)*

---

## 6. Waves

- **Wave 1 (Parallel, 4 units):** `U0`, `U1`, `U2`, `U3` — the one additive migration, the shadow summary rows, owner/tree JSONB provenance, and the P5-11 hooks. The DDL is fixed in this plan, so U1/U3 code against it with fake cursors and merge after U0. *(U3 needs D5/D6; if JR rejects one, U3 drops that half and U0 drops that table.)*
- **Wave 2 (Parallel, 3 units):** `U4`, `U5`, `U6` — all 20 feature extractors split cleanly across 3 modules (`core`, `office`, `owners`). *(Note: `U4` and `U5` depend only on Wave 1 schema/summary-row specs and D1/D2; `U6` uses Wave 1 `U2`/`U3` tables/columns and D3/D4.)*
- **Wave 3 (Sequential, 1 unit):** `U7` — `feature_compare.py` spine, Markdown/JSON renderer, P5-14 coverage gate, and `data/tuning/feature_targets.json`.
- **Wave 4 (Sequential, 1 unit):** `U8` — `season_loop.py` `feature_report` integration & end-to-end offline tests, followed by close-out updates to `PROJECT_SPEC.md` and the proposed `docs/CLOSE_OUT_CHECKLIST.md` rows (`P5-00`, `P5-07`, `P5-10`).

---

## 7. Spec Changes (applied at close-out, never inside parallel build units)

1. **`PROJECT_SPEC.md`**:
   - Add `engines/tuning/feature_compare.py`, `engines/tuning/feature_readers_{core,office,owners}.py`, `personality/shadow_summary.py`, `data/tuning/feature_targets.json`, and `db/migrations/2027_02_31_p5_shadow_observability.sql` (`personality_shadow_summaries`, `award_ballot_shadows`, `scout_director_shadows`) to the Repository Layout and Tuning section.
   - Document `features_<season>.md/.json` generation alongside `decisions_<season>.md` in `engines/tuning/season_loop.py`, the P5-11 shadow paths (`media_voters` Week 19/22 ballot-only shadow, `scout_directors` `scout_director_shadows`), `staff_moves.inputs` tree provenance, and the `not scorable in P5` / `A2`/`A3` health-gate distinction.
2. **`docs/reference/P5_REPORT_READINESS.md`**: Update §1–§2 feature coverage from `0 / 20` to `20 / 20` with module/CLI links as Wave 2–4 land.
3. **`docs/CLOSE_OUT_CHECKLIST.md` (§2.5 proposals)**: Add `P5-00`, clarify `P5-07` (`retirement` receipt diff vs `A2`), and clarify `P5-10` (owner/tree signals vs `A3`) once approved.

---

## 8. Decisions for JR

Everything else is settled from the code. **All six are answered (JR, 2026-11-12): D1–D4 option A ("not scorable in P5"), D5 and D6 approved.** D1–D4 are the missing §7.2 targets: each can be recorded as **"not scorable in P5"**, which is an honest verdict the report prints (`NOT_MEASURED: not scorable in P5 (D<n>)`), not a block — the feature still gets its counterfactual telemetry and its hard cap checks, and P5 proceeds. D5–D6 approve the two shadow-observability changes P5-11 needs. The shadow summary rows (§2.2a) are part of the design, not a decision; if JR objects, U1 falls back to JSON files beside the `.md` reports and U0 drops the table.

### D1 — FA band (`contracts_ambition`, `contracts_relationships`; P5-05)
- **JR's answer (2026-11-12): option A — recorded as "not scorable in P5".**
- **Question:** what does P5-05 tune the contract features against?
- **Options:** **A** — no external FA band: record it "not scorable in P5"; A5 `team_movement` (17.9–26.5%) stays the league-health gate, and the report prints the counterfactual ACCEPT/COUNTER/REJECT flip rate and the utility/APY deltas from the league office receipts. **B** — U5b fetches OTC `historical_contracts.parquet` and curates signed APY-by-position-tier and term quantiles (2015–2025) into `decision_targets.json`; still no FA-wave or counter-round band.
- **Unblocks:** U5's contract section and P5-05's row (A: at once; B: after U5b).
- **Evidence:** `TUNING_ACCEPTANCE_THRESHOLDS.md:276-282` already rejects FA dollars/season as a gate and names team movement instead; `engines/nfl_mirror/contracts.py:3` (OTC data exists upstream, not cached); receipts at `pipeline/league_office_personality.py:383-398, 494-510`; `contract_policy_decisions` is UI-only (`server/franchise_api.py:1319`).
- **Recommendation:** **A** — do not re-open a gate the thresholds doc rejected; add B later only if the contract shapes look wrong on inspection.
- **Smallest reversible first step:** a `"D1": "not_scorable_p5"` entry in `data/tuning/feature_targets.json` (U7); B is a later additive key.

### D2 — Holdout / trade-request band (`trade_requests`, `player_loop` leaks; P5-07, P5-09)
- **JR's answer (2026-11-12): option A — recorded as "not scorable in P5".**
- **Question:** is there a numeric band for trade requests and leaks, or only the policy caps?
- **Options:** **A** — "not scorable in P5" for the external band; score the caps that exist in code (`LEAK <= 1/player/season`, `<= 3/week`, `REQUEST` eligibility) and print request/leak counts and causes. **B** — a JR-authored sanity band (e.g. 1–8 public requests per season, at most 2 leaks a week), recorded as JR's judgment, not data.
- **Unblocks:** U5's `trade_requests`/`player_loop` sections; P5-07 and P5-09.
- **Evidence:** `TUNING_ACCEPTANCE_THRESHOLDS.md:258` (holdouts/public requests: "reported events only; a small curated table"); nflverse `trades` holds executed trades only (A4); shadow evidence is a rollback + per-tick JSON (`pipeline/watch_save.py:1166-1177`) and the store refuses SHADOW (`engines/player_trade_request_store.py:187-188`).
- **Recommendation:** **A** — cap checks are hard and real; a guessed band would be tuned to.
- **Smallest reversible first step:** `"D2": "not_scorable_p5"` in `feature_targets.json`; B adds a `{min, max}` pair later without code changes.

### D3 — Hire quality (`owner_hiring`, `coaching_tree_hiring`; P5-10)
- **JR's answer (2026-11-12): option A — recorded as "not scorable in P5".**
- **Question:** is hire quality scored in P5?
- **Options:** **A** — "not scorable in P5"; A3 `coach_changes` stays a league-health gate only, and the report prints the shadow pick/tier flip rate, retread/first-timer mix and mentor-edge share. **B** — hand-curate 2015–2025 GM and OC/DC change counts (measures turnover, still not quality).
- **Unblocks:** U6's owner-hiring and tree sections; P5-10's hiring half.
- **Evidence:** `TUNING_ACCEPTANCE_THRESHOLDS.md:254-255` and `engines/tuning/decision_compare.py:107-110` (`NOT_YET_COMPUTABLE`: GM and coordinator changes); shadow picks are in memory only today (`engines/coaching_carousel.py:940-1065`, `engines/gm_rollover.py:320-358`), which U2 fixes.
- **Recommendation:** **A**.
- **Smallest reversible first step:** `"D3": "not_scorable_p5"`; B, if wanted, is a follow-up data file plus one key.

### D4 — Cash-to-cap (`owner_spending`; P5-10)
- **JR's answer (2026-11-12): option A — recorded as "not scorable in P5".**
- **Question:** is owner spending scored against an external cash target?
- **Options:** **A** — "not scorable in P5"; check ledger solvency, reserve ratio, and that `AGGRESSIVE`/`BALANCED`/`FRUGAL` owners differ in CapEx and FA bid nudges. **B** — hand-curate Spotrac/Forbes club estimates (no open dataset; not in nflverse).
- **Unblocks:** U6's `owner_spending` section; P5-10's spending half.
- **Evidence:** `owner_cash_ledgers` (`db/init_db.sql:2137`), `facility_upgrades`, `team_cap_seasons`; nflverse has no club cash or facility data (§0 item 3).
- **Recommendation:** **A**.
- **Smallest reversible first step:** `"D4": "not_scorable_p5"`.

### D5 — `media_voters` ballot-only shadow (U3; P5-11)
- **JR's answer (2026-11-12): approved, option A.**
- **Question:** may a shadow season run the ballots (no LLM, no `awards` write) so `media_voters` can be observed at all?
- **Options:** **A** — approve §2.3 item 1: `step_media_voters` in `run_weekly_engines` at week 19 (All-Pro) and week 22 (awards), ballots into `award_ballots`, winners and the baseline diff into `award_ballot_shadows`, `awards` untouched. **B** — leave it active-only; `media_voters` prints `NOT_MEASURED: not observable in shadow` and P5-11 can only be tuned by turning it on.
- **Unblocks:** U3's ballot half, U6's `media_voters` section, P5-11 half, and P5-14 (all features shadowing).
- **Evidence:** ballots run only when `active` (`newsroom/award_ballots.py:303-310`) and only inside article generation (`newsroom/swarm_dispatcher.py:1480-1507`), which a tuning season skips; `store_results`/`store_all_pro` delete and rewrite `awards` (`award_ballots.py:186-229`); readers of `award_ballots` are already guarded by `feature_mode(cur) == "active"` (`swarm_dispatcher.py:1987, 2002`).
- **Recommendation:** **A**.
- **Smallest reversible first step:** the pure `compute_*` split in `award_ballots.py` with a test that shadow makes zero `awards` writes; the weekly hook and table follow, and rollback is removing the hook and dropping `award_ballot_shadows`.

### D6 — `scout_directors` shadow diff recording (U3; P5-11)
- **JR's answer (2026-11-12): approved, option A.**
- **Question:** may shadow compute the director-leaned board and report grades on copies and store only the difference?
- **Options:** **A** — approve §2.3 item 2: in `default_extras`, when `directors_mode == "shadow"`, keep `scout_team_boards`/`scout_reports` byte-for-byte neutral, compute the leaned board and report deltas on copies, and write per-team, per-step diff summaries (rank shift max/mean, top-32/top-100 turnover, report grade-shift count and max/mean bias, lens) to `scout_director_shadows`. **B** — leave it; shadow keeps recording only the director count in `scout_runs.params`, and `scout_directors` prints `NOT_MEASURED: not observable in shadow`.
- **Unblocks:** U3's scouting half, U6's `scout_directors` section, the other P5-11 half, and P5-14.
- **Evidence:** scouting runs every week (`pipeline/weekly_capture.py:712`); directors are created in shadow (`engines/scouting_engine.py:643-658`); the lean and private report rows are active-only (`:718-746`, `active = out.get("directors_mode") == "active"` at `:718`); shadow records only `{"mode", "directors", "board_bias": False}` in `params` (`:720-724`, stored at `:415`). A fresh tuning DB without a reviewed `staff:scout` lifecycle receipt creates no directors, which the report states rather than passes.
- **Recommendation:** **A** — the boards the Draft Room, the CPU draft and the report rewrite read never change.
- **Smallest reversible first step:** compute the leaned board on a copy and assert, in a test, that `out["boards"]`/`out["reports"]` equal the `directors=None` result; the insert into `scout_director_shadows` is the second step, and rollback is removing that branch and dropping the table.

### Ownership and claims check (2026-11-12, board through M-0950)
- §5's 27 paths are owned by exactly one unit each (table above); shared docs (`PROJECT_SPEC.md`, `docs/CLOSE_OUT_CHECKLIST.md`, `docs/reference/P5_REPORT_READINESS.md`) belong to no unit and are edited by hunk at close-out only.
- No open CLAIM on the board names any §5 path. `engines/scouting_engine.py` was `p8-08-rootcause`'s (released M-0936, committed `7d8c244f`); `engines/tuning/decision_compare.py`/`decision_targets.py` (touched only by the optional U5b) were `p3-decision-fit`'s P3-06a claim, since released. Each unit re-checks the board and posts its own CLAIM before its first edit.
- Proposed checklist rows (P5-00, P5-07, P5-10) are in §2.5; `docs/CLOSE_OUT_CHECKLIST.md` is not edited by this plan.

**To build:** D1–D6 are answered; run `/execute-plan docs/not_started/P5_FEATURE_REPORTS_PLAN.md`. Nothing here needs the PC; the first season that exercises it is P5-02's.

---

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U0 | 1 | `p5-u0` | `/tmp/opencode/p5-u0` | merged | `ac220452` |
| U1 | 1 | `p5-u1` | `/tmp/opencode/p5-u1` | merged | `1a750613` |
| U2 | 1 | `p5-u2` | `/tmp/opencode/p5-u2` | merged; `offseason_check` e2e 40 PASS / 5 INFO, timelines 39 PASS | `e3da948a` |
| U3 | 1 | `p5-u3` | `/tmp/opencode/p5-u3` | merged | `1449eb7d` |
| U4 | 2 | `p5-u4` | `/tmp/opencode/p5-u4` | merged | `ca589330` |
| U5 | 2 | `p5-u5` | `/tmp/opencode/p5-u5` | merged | `2b9dd5e9` |
| U6 | 2 | `p5-u6` | `/tmp/opencode/p5-u6` | merged | `957aac1b` |
| U7 | 3 | `p5-u7` | `/tmp/opencode/p5-u7` | merged | `0fae752d` |
| U8 | 4 | `p5-u8` | `/tmp/opencode/p5-u8` | merged | `6094d6af` |
