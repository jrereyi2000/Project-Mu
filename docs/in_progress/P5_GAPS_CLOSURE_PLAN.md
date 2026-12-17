# P5 gaps closure (T-36, JR 2026-12-16: "Close all gaps now")

**Label:** `p5-gaps-closure` (`deepseek-v4.1-flash`, builder). **Scope:** T-36 / `docs/reference/P5_REPORT_READINESS.md` §4.
Offline only: no PC, no Madden, no canonical/live database writes, no paid API.

## 0. What is already on main (verified 2026-12-17)

The P5 feature-report spine and shadow observability from `docs/done/P5_FEATURE_REPORTS_PLAN.md` (U0–U8, plus the
December follow-ups `bc89f89f`, `70f0d505`, `935c9377`, `2eb73524`) are already implemented:

- `engines/tuning/feature_compare.py` writes `features_<season>.md/.json` for all 20 `FEATURES` with explicit
  `OFF` / `NOT_MEASURED` / `INCOMPLETE` / `REPORT_ONLY` verdicts and the P5-14 readiness line.
- `engines/tuning/feature_readers_{core,office,owners}.py` read all 20 features, including the three file-only
  shadow steps (`personality_shadow_summaries` rows written after rollback, with `.md`/JSON file fallbacks).
- `media_voters` has a ballot-only shadow path (`award_ballot_shadows`, Week 19/22 in `run_weekly_engines`);
  `scout_directors` records counterfactual `scout_director_shadows` diffs without touching the live boards/reports.
- D1–D4 are recorded as JR's 2026-11-12 option A `not_scorable_p5` in `data/tuning/feature_targets.json`; the
  readers emit `NOT_MEASURED: not scorable in P5 (D<n>)` while still reporting their Mu-side telemetry.
- `tests/test_feature_compare.py`, `tests/test_feature_readers_*.py`,
  `tests/test_p5_11_shadow_observability.py`, `tests/test_p5_shadow_migration.py`,
  `tests/test_owner_tree_shadow_persistence.py`, `tests/test_watch_save_shadow_summaries.py`,
  `tests/test_season_loop_features.py` pass offline.

## 1. Gaps still open on main before this batch

1. **`staff_moves` tree-edge/mentor provenance and `tree_shadow` are only inside `inputs` JSONB.** T-36 /
   `P5_REPORT_READINESS` §4 item 8 asks for an explicit `staff_moves` column (and the handoff asks for a new
   migration + ledger sync). Nothing indexes or directly exposes the mentor edge or the persisted shadow record.
2. **`MU_NO_LLM=1` is checked only when an LLM wrapper is constructed.** A caller-supplied callable (or an LLM
   object created before the env changed) can still be invoked by `agent_loops.base.decide` / `gm_llm.call`.
   Separately, the `coach_loop`/`player_loop` readers do not tell "0 model-backed decisions because the model half
   was disabled" apart from "0 model calls in a measured season": `coach_loop` only marks `marquee_per_week`
   NOT_MEASURED, and `player_loop` has no model-half metric at all.
3. **T-36 closure status is stale in the tradeoff register / readiness doc** (written before the 20/20 spine and
   shadow observability landed).

## 2. Changes in this batch

1. **Migration `db/migrations/2027_03_10_staff_moves_tree_provenance.sql`** — additive
   `ALTER TABLE staff_moves ADD COLUMN IF NOT EXISTS` for `tree_edge JSONB` (the full provenance record),
   `mentor_coach TEXT`, `mentor_id TEXT`, `edge_kind VARCHAR(16)`, `tree_bonus NUMERIC(6,3)` and
   `tree_shadow JSONB`; mirrored at the end of `staff_moves` in `db/init_db.sql`; ledger block regenerated with
   `python3 -m db.migrate sync-init-db`. No existing migration file is edited.
2. **Writers/readers:** `engines/coaching_carousel.py` writes the new columns on `HIRED` rows (only when the
   migrated columns exist; `inputs` JSONB stays written for compatibility) and
   `engines/tuning/feature_readers_owners.read_coaching_tree_hiring` prefers the columns and falls back to the
   legacy `inputs` keys, exposing a `tree_storage` provenance metric.
3. **Safe `MU_NO_LLM` handling:** `engines/agent_loops/base.model_choice` and `engines/gm_llm.call` refuse any
   callable while `MU_NO_LLM` is on (policy fallback, no API call). `feature_readers_office` adds explicit
   `model_decisions`, `model_share` and `llm_half` metrics to `coach_loop` and `player_loop`; zero model-backed
   decisions yields `NOT_MEASURED` on all three (with the `0` / `0.0` values kept as telemetry), never a silent
   zero, while model-backed decisions are `REPORT_ONLY`. No paid API is called by any reader/test.
4. **Tests (`tests/test_p5_gaps_closure.py` + targeted updates):** migration text/ledger/mirror checks; carousel
   column persistence and legacy fallback; reader column precedence; shared schema-qualified `staff_moves` column
   probe (`table_schema = current_schema()`); `MU_NO_LLM` no-call enforcement for `agent_loops.base`/`gm_llm`;
   `model_decisions`/`model_share`/`llm_half` statuses in both loops. The existing shadow records, file-only
   evidence, and D1–D4 `not scorable in P5` / `REPORT_ONLY` markers are verified by the pre-existing
   `tests/test_feature_compare.py`, `tests/test_p5_11_shadow_observability.py`,
   `tests/test_p5_shadow_migration.py`, `tests/test_feature_readers_owners.py` and
   `tests/test_watch_save_shadow_summaries.py`; this batch ran those tests and did not add new assertions for
   them.
5. **Docs:** `PROJECT_SPEC.md` (staff_moves columns, P5 readers/shadow entry, MU_NO_LLM seam),
   `docs/reference/P5_REPORT_READINESS.md` and `docs/reference/TRADEOFF_REGISTER.md` T-36 closure status.
   External real-NFL datasets (D1–D4) stay with `t35-data-gaps` / JR data decisions; no T-35 files are touched.

## 3. Residual

No code/schema gap remains for the buildable T-36 items. D1–D4 remain data-source questions (JR option A records
them `not scorable in P5`; T-35 is separately sourcing proxies). Any real-NFL comparator band remains a JR/data
decision, not a silent pass.

## 4. Verification (2026-12-17)

- Targeted P5/agent-loop/migration suite: 308 passed, 9 deselected (13 warnings), including
  `tests/test_p5_gaps_closure.py`, `tests/test_owner_tree_shadow_persistence.py`,
  `tests/test_feature_readers_{core,office,owners}.py`, `tests/test_feature_compare.py`,
  `tests/test_p5_11_shadow_observability.py`, `tests/test_p5_shadow_migration.py`,
  `tests/test_watch_save_shadow_summaries.py`, `tests/test_season_loop_features.py`,
  `tests/test_agent_loops_{base,coach,player}.py`, `tests/test_migrate.py`, `tests/test_init_db_schema.py`.
- Broader offline suite over P5/feature/owner/coach/agent-loop/watch-save/season-loop/migrate/franchise/training
  modules: **1,255 passed, 10 skipped, 35 deselected** (16.63 s).
- Scratch PostgreSQL `mu_scratch_p5_gaps_closure_test`: `db/init_db.sql` loaded cleanly and showed all six
  `staff_moves` columns; `2027_03_10_staff_moves_tree_provenance.sql` re-applied idempotently (`EXIT:0`); database
  dropped. No live/canonical DB was written.
- Commits (main): `10cb094a` (docs/register/spec), `67014342` (migration/schema/code/tests/plan), `b2a2a2b`
  (verification note); trailer `Model: deepseek-v4.1-flash` on all three.

## 5. Audit follow-up (M-5383 F1-F4, 2026-12-17)

- **F1:** `_llm_half_metrics` now marks `model_decisions` and `model_share` `NOT_MEASURED` whenever there are zero
  model-backed decisions (matching `llm_half` and PROJECT_SPEC), keeping `0` / `0.0` as telemetry and
  `REPORT_ONLY` when model-backed decisions exist; tests assert both statuses in both loops.
- **F2:** the carousel and reader share one `staff_moves` column probe with
  `table_schema = current_schema()`, so a same-named table in another schema cannot make the INSERT FAIL; a test
  asserts the qualified SQL and the reader delegation, and the migration/ledger checksum and idempotent re-apply
  were re-checked on a dropped `mu_scratch_fix_p5_gaps_test` database.
- **F3:** the Repository Layout tree now lists `tests/test_p5_gaps_closure.py` and this plan.
- **F4:** §2.4 above now attributes shadow/file/D1–D4 coverage to the pre-existing tests (not this batch), and
  the readiness doc/spec say the same. `10cb094a`'s commit message/order stays as history; this plan is the
  corrected closure record.
