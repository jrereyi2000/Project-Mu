# Project Mu: Repository Hygiene Cleanup Plan

**Status:** built and on main (2026-12-16) — Q1–Q4 and Q6–Q7 as recommended; Q5 answered CONSERVATIVE on 2026-12-16 and U14 executed. Waves 0–1 and Wave 2's U11–U14 are built on main.

**As built:** Wave 0 U1–U5 landed `26f04b41`, `a1474bbd`, `64a26b98`, `3ef5236f`, `238abc43`. Deviations: U3 moved a few additional shared helpers (`step_engines`, `step_scouting`, `step_season_archive`, `step_gm_hot_seat`, `step_coach_hot_seat`, `step_inbox`, `step_media_voters`, `media_voters_due`, `trade_request_signals`, `record_gm_week_run`, `league_state`, `load_status`, `_regclass`, `log`, `notify`, constants) and added a `_CompatModule` monkeypatch bridge in `weekly_capture.py` until U8; `weekly_engines` keeps CLI `--mode`/`--no-articles`/`--gm-next-stage`/`--week` plus compatibility flags. U5 also removed the untombstoned dead `upsert_season_stats` (its only caller was dead `pipeline/main.py`, and its `PlayerStat` annotation was the only use of `ocr_extractor`) and emptied `pipeline/__init__.py` rather than deleting it. U4 left `pipeline.load_capture` untouched for U8. Wave 1 U6–U10 landed `cc8ddfab`, `5d7a93b4`, `777919e7`, `0f28f27f`, `44b99d67` (spec pass `3d4539e6`). Deviations: U6/U7 also deleted leftover dead test files `tests/test_extract.py`, `tests/test_extract_contracts.py`, `tests/test_extract_draft_results.py`, `tests/test_extract_transactions.py` (purely testing deleted OCR shims); U7 trimmed `tests/test_injuries.py` to the active fantasy-injury tests; U8 repointed the 12 lazy `load_capture` DSN imports in `pipeline/weekly_engines.py` to `load_save`, dropped the old `load_capture.class_personality`/`load_prospects` CSV-path tests, pruned capture segments in `test_rookie_season_stamp.py`, and changed `test_p5_11_shadow_observability.py`'s line-1 plan path; U9 also fixed `tests/test_teleport_draft.py`'s `split_name` import (the only non-teleport caller of deleted `pipeline.teleport`) and added node_modules/commentary symlinks only locally to run tests; U10 dropped `deepseek-claude` from `tools/spawn_agent.sh`/tests per Q6 and reported remaining shared-file refs (`CLAUDE.md`/`AGENTS.md`/`GEMINI.md`, `PROJECT_SPEC.md`, docs) for the Wave 2 orchestrator pass.  Wave 2 U11–U13 landed `1f076e50` (U13), `bd5a4110` (U11), `a8aeb643` (U12), with spec pass `acb9cc8f` and the Q6 agent-files commit `06ec7b4d`. Deviations: U11 removed `backup_latest.sql` and `NOTES.md`, rewrote README for PC/WSL2, added root `/*.sql`, `/*.mov` and `.claude/settings.local.json` gitignore rules, and pruned `redis`/`streamlit`/`streamlink`/`ortools`/`pyobjc-*` from requirements (the shared venv's `pip check` still reports its pre-existing easyocr/rapidocr `opencv-python-headless` mismatch); U12 removed the 13 dead helpers, deleted `pipeline/teleport_draft.py` and the completed one-off tools/tests (keeping audit harnesses and `a7_*`), and trimmed `test_builder_119_fixes.py`/`test_m3757_fixes.py` accordingly; U13 moved the three shelved/superseded plans to `docs/_archive/`, deleted `WAKEUPS.md`/`USAGE_GUIDE.md`, and kept the PDFs, model specs, other reference docs, fixtures and `static/players/`. U14 executed on 2026-12-16 under Q5 conservative and landed `23041093`: deleted the 8 obsolete `.py` migration scripts, dropped the dead `history_*`/`player_career_totals` tables and their indexes from `db/init_db.sql` (all `.sql` migration history and `schema_migrations` ledger rows kept intact), updated the 5 stale `docs/in_progress/` comments in `init_db.sql`, added the `init_db.sql` checks to `tests/test_init_db_schema.py`, and updated `PROJECT_SPEC.md`. Follow-up for audit-cp M-5181 F1 (JR option (a), 2026-12-16): `2027_03_09_drop_obsolete_history_staging.sql` drops the same 6 dead tables and 2 named indexes on databases migrated before U14 so fresh-build parity is restored; `db/migrate.py`, `PROJECT_SPEC.md`, `docs/CLOSE_OUT_CHECKLIST.md`, `tests/test_migrate.py` and `tests/test_init_db_schema.py` were updated accordingly.
**Builds on:** `PROJECT_SPEC.md`, [`AUDIT_LEDGER.md`](../../AUDIT_LEDGER.md), [`REPO_HYGIENE_AUDIT.md`](../reference/REPO_HYGIENE_AUDIT.md).

**Goal:** Remove four generations of accumulated dead code (v0 stream/Streamlit/Redis, v1 PS5/OCR capture, dropped v2-teleport/mu-history, cancelled V3 dossier pilot), repair literal corruption and drift in `PROJECT_SPEC.md`, clear 60 actionable stale `docs/in_progress/` / `docs/not_started/` path references without breaking active runtime code or the migration ledger, and eliminate heavy tracked bloat before the canonical run.

**Delivers:**
- `engines/tuning/nflverse_sources.py` — active tuning subset (`CACHE_DIR`, `NFLVERSE`, `_get`, `sum_career`) decoupled from obsolete `engines/history_backfill/sources.py`
- `tools/madden_pilot/attribute_digits.json` + standalone `load_templates()` in `tools/madden_pilot/header_band.py` — decoupled from obsolete `pipeline/attribute_reader.py`
- `pipeline/weekly_engines.py` — active post-save engine & article orchestration (`run_weekly_engines`, `run_offseason_start_engines`, `step_*`, `WeekStopped`, `CAPTURES`, `capture_done`, `extract_done`, `folder_mode`) decoupled from `pipeline/weekly_capture.py`
- Consolidated `DSN` & `team_line_totals()` in `pipeline/load_save.py`, decoupling 8 active `engines/` modules from `pipeline/load_capture.py`
- Cleaned `db/db_handler.py` without `redis`, `self.redis_client`, `pipeline.ocr_extractor`, or `@tombstone` methods
- Clean removal of Tier 1–5 dead modules, `tools/dossier_*` cancelled pilot, repaired `PROJECT_SPEC.md`, swept stale references, and JR-approved Wave 2 size/tool/doc/migration cleanups

---

## 0. Survey (code facts that set the scope)

| # | Fact (`file:line`) | Consequence |
|---|---|---|
| S1 | `engines/tuning/decision_targets.py:51` and `engines/tuning/targets.py:40` import `CACHE_DIR`, `NFLVERSE`, `_get`, `sum_career` from `engines/history_backfill/sources.py`. `ortools` is only imported by `engines/history_backfill/team_arc.py:56`. | Wave 0 (`U1`) must extract those helpers into `engines/tuning/nflverse_sources.py` before Wave 1 deletes `engines/history_backfill/`. |
| S2 | `tools/madden_pilot/header_band.py:97-106` imports `load_templates` from `pipeline/attribute_reader.py` to load `pipeline/attribute_digits.json`. | Wave 0 (`U2`) must relocate `attribute_digits.json` and `load_templates` to `tools/madden_pilot/` before deleting `pipeline/attribute_reader.py` + `tests/fixtures/attributes/` (`1.43 MB`). |
| S3 | `pipeline/watch_save.py:87-94`, `server/debug_api.py:34-49,75,856`, and 20 test files (18 importing + `test_watch_save.py` mocks + `test_debug_api.py` argv) still reference `pipeline/weekly_capture.py` (`1,460L`). | Wave 0 (`U3`) must extract `pipeline/weekly_engines.py` (with CLI entrypoint for `JOB_KINDS`) before Wave 1 (`U8`) deletes `pipeline/weekly_capture.py`. |
| S4 | 8 active `engines/*` files import `DSN` from `pipeline/load_capture.py` even though `pipeline/load_save.py:99` already defines `DSN`; `pipeline/load_save.py:92,1220` imports `team_line_totals` from `pipeline/load_capture.py:1139`. | Wave 0 (`U4`) consolidates `team_line_totals` and `DSN` into `pipeline/load_save.py` before deleting `pipeline/load_capture.py`. |
| S5 | `db/db_handler.py:4,7-8,13-15,48-438` opens `self.redis_client` on every instantiation and imports `pipeline.ocr_extractor`, though active callers only use `.db_conn_info` or `.get_current_league_state()`. | Wave 0 (`U5`) strips Redis, `ocr_extractor`, `pipeline/tombstone.py`, `tests/test_db.py`, and the Redis skip block in `tests/test_records_engine.py`. |
| S6 | `pipeline/capture_matching.py`, `pipeline/money.py`, `pipeline/transactions_parse.py` are actively imported by `engines/front_office.py`, `pipeline/load_save.py`, `pipeline/load_transactions.py`, `pipeline/draft_results.py`, and tests; `data/history/rosters_2026.csv` is read by `engines/nfl_history/link.py:36`, `nfl_careers_through_2025.csv` by `engines/tuning/progression_{fit,long}.py`. | Keep all three pipeline helper modules and 6 of 7 `data/history/` CSVs (only `data/history/start_2026.csv` is unused). Update `AUDIT_LEDGER.md`. |
| S7 | `pipeline/teleport_draft.py` (`341L`) has 0 production callers (`pipeline/teleport.py:282,298` and `tests/test_teleport_draft.py` only); Draft Class import is now `DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md` + `draft_tables.mjs` / `draft_class_fit.py`. | Flagged in §8 Q2 (`teleport_draft.py` archive/delete vs backup hold). |
| S8 | `docs/in_progress/` / `docs/not_started/` regex hits 100 locations: 31 inside `db/migrations/*.sql` (`db/migrate.py:347-350` hashes `.sql` files and marks edited comments `applied (comment changed)`), 9 intentional test fixtures in `tools/commit_paths.py:24` & `tests/test_commit_paths.py`, and 60 actionable stale paths. | Exclude `db/migrations/*.sql` and commit-paths test fixtures completely from Wave 1 stale-ref rewrites (`U10`). |
| S9 | `PROJECT_SPEC.md:1045` is cut off mid-word (`**back in in_progre`) with its remainder spliced onto `PROJECT_SPEC.md:953`; lines `:25`, `:204`, `:938`, `:1148`, `:1177-1238`, `:1978-2027`, `:2266`, `:3195` contain false/stale claims and layout omits newly added active files. | Orchestrator repairs `PROJECT_SPEC.md` and syncs layout alongside Wave 1/Wave 2 merges (`§7`). |
| S10 | Tracked root holds `backup_latest.sql` (`73.10 MB`), `madden_capture.py` (`208 KB`), `extract.py` (`61 KB`), `NOTES.md`, `README.md`, and 3 identical `18,155 B` copies of `CLAUDE.md`/`AGENTS.md`/`GEMINI.md`. Working tree has dirty `MuPhone`, `DYNAMIC_PRESENTATION_*`, `.claude/settings.local.json`, `CAREER-*`, `load_draft.mov`. | Protect all dirty/untracked user files untouched; route `backup_latest.sql`, doc/tool archives, `.sql` squash, and binary reductions through §8 JR decisions for Wave 2. |

---

## 1. Scope

**In:**
- **Wave 0 (`U1`–`U5`):** Extract/consolidate active helpers out of dead v1/backfill modules (`nflverse_sources.py`, `tools/madden_pilot/attribute_digits.json` + `header_band.py`, `pipeline/weekly_engines.py`, `pipeline/load_save.py`, `db/db_handler.py`) without breaking active engines or tests.
- **Wave 1 (`U6`–`U10` + orchestrator spec pass):** Delete verified dead leaves from `AUDIT_LEDGER` Tiers 1, 2, 4, 5 and cancelled V3 dossier pilot (`P8-05`); finish migrating active test suites off `weekly_capture`/`load_capture`; update all 60 non-SQL stale `docs/in_progress/` / `docs/not_started/` paths and stale `teleport_appearance.py` / `deepseek-claude` references; repair `PROJECT_SPEC.md`.
- **Wave 2 (`U11`–`U14`, gated on §8 JR decisions):** Root bloat (`backup_latest.sql`, `NOTES.md`, `README.md`), `.gitignore` & `requirements.txt`/`.env.example` hardening, 13 dead single-occurrence helpers + `teleport_draft.py`, `tools/` Category B/C/D archiving/pruning, orphaned docs/PDFs/`docs/models/`, fixture/portrait PNG optimization, and optional pre-canonical `db/migrations/` + `history_*` schema squash.

**Out (non-goals):**
- **No git history rewriting** (`git filter-repo` / `BFG`): normal `git rm` commits preserve recoverability via `git log --diff-filter=D` and avoid force-pushing across clones/worktrees. (History purge is a separate manual decision if ever desired.)
- **No edits inside existing `db/migrations/*.sql` comment lines** (unless JR approves a coordinated Wave 2 Q5 migration squash updating `init_db.sql` and live `schema_migrations` tables together).
- **No deletion of `data/draft/classes/`**, **no deletion of the 6 active `data/history/*.csv` files**, and **zero changes to pre-existing dirty/untracked local files** (`MuPhone`, `DYNAMIC_PRESENTATION_{HANDOFF,RESEARCH}.md`, `.claude/settings.local.json`, `CAREER-*`, `load_draft.mov`, `college_women_profiles*.json`, `AGENT_BOARD_ONBOARDING.md`, `tools/mmc_harness/*/dynamic_presentation_*`).
- **No live Madden PC runs** (all verification runs offline).

---

## 2. Design

### 2.1 Recovery & Safety Policy
Every removal happens via normal Git commits (no history rewrite). Any deleted module or doc stays recoverable via `git log -n 1 -- <path>` and `git show <sha>^:<path>`. Wave 0 always lands and passes offline tests **before** Wave 1 deletes any file that Wave 0 replaced.

### 2.2 `engines/tuning/nflverse_sources.py` (`U1`)
Create `engines/tuning/nflverse_sources.py` containing only the active nflverse fetch/sum API extracted from `engines/history_backfill/sources.py`:
- `OUT_DIR` -> `os.path.join(os.path.dirname(__file__), "..", "..", "data", "history")`
- `CACHE_DIR` -> `os.path.join(OUT_DIR, ".cache")`
- `NFLVERSE` = `"https://github.com/nflverse/nflverse-data/releases/download"`
- `_get(url, cache_name, refresh=False) -> str`
- `CAREER_COLUMNS`, `FG_RANGES`, `CAREER_FIELDS`, `_num`, `sum_career(stat_rows) -> dict` (preserving exact existing return keys and rounding semantics from `engines/history_backfill/sources.py:255-275`).
- Repoint `engines/tuning/decision_targets.py:51` (`from engines.tuning.nflverse_sources import CACHE_DIR as HISTORY_CACHE_DIR, NFLVERSE, _get`) and `engines/tuning/targets.py:40` (`from engines.tuning.nflverse_sources import NFLVERSE, _get, sum_career`).

### 2.3 Pilot Numeral Templates (`U2`)
- Move `pipeline/attribute_digits.json` -> `tools/madden_pilot/attribute_digits.json` (retain JSON schema `{"size": [h, w], "digits": {...}}`).
- Replace `from pipeline.attribute_reader import load_templates` inside `tools/madden_pilot/header_band.py:97-106` with a local `load_templates(path=TEMPLATES_PATH)` helper reading `tools/madden_pilot/attribute_digits.json`.

### 2.4 `pipeline/weekly_engines.py` & `#debug` CLI Decoupling (`U3`, `U8`)
- Extract all live post-save / newsroom / engine runner functions and state helpers from `pipeline/weekly_capture.py` into `pipeline/weekly_engines.py`:
  - `run_offseason_start_engines`, `run_weekly_engines`, `step_articles`, `step_preseason_engines`, `step_rookie_headshots`, `WeekStopped`, `step_gm`, `step_street_fa`, `step_season_ledger`, `step_gm_rollover`, `step_scouting_season`, `CAPTURES`, `capture_done`, `extract_done`, `folder_mode`, plus `if __name__ == "__main__":` CLI accepting the exact active `--mode` / `--no-articles` / `--gm-next-stage` / `--week` arguments required by `server/debug_api.py:JOB_KINDS`.
- `server/debug_api.py`: keep `JOB_KINDS` keys unchanged so `Mu_Network/src/DebugPage.tsx` continues working without API breakage; change line 75 import to `pipeline.weekly_engines` and line 856 subprocess module from `"pipeline.weekly_capture"` to `"pipeline.weekly_engines"` (dropping obsolete PS5 scan-only modes if confirmed unused — wait: keep CLI arg compatibility in `U3` so `JOB_KINDS` validation stays intact unless Q3 drops obsolete `#debug` scan buttons).
- **Two-phase safety bridge:** During Wave 0 (`U3`), `pipeline/weekly_capture.py` keeps re-exporting all moved symbols from `pipeline.weekly_engines` so unmigrated test files continue passing. In Wave 1 (`U8`, after `U3`, `U4`, `U7` merge), migrate the active test suites (`test_watch_save*.py`, `test_media_guard.py`, `test_gm_*.py`, `test_free_agency_resolution.py`, `test_p5_11_shadow_observability.py`, `test_personality_*.py`, `test_scout*.py`, `test_scouting*.py`) to import `pipeline.weekly_engines`, then delete `pipeline/weekly_capture.py` and the purely-v1 capture OCR tests (`test_weekly_capture*.py`).

### 2.5 `pipeline/load_save.py` Consolidation (`U4`, `U8`)
- Move `TEAM_LINE_SUMS` and `team_line_totals(cur, game_id, team_id)` from `pipeline/load_capture.py:1139-1143` into `pipeline/load_save.py` (which already defines `DSN` at line 99).
- Repoint the 8 active `engines/` modules (`dev_quality.py:321`, `draft_room.py:673`, `fo_quality.py:269`, `fo_standing.py:135`, `engines/inbox/__main__.py:46`, `engines/inbox/scan.py:187`, `scouting_engine.py:986`, `scouting_reports.py:631`) from `pipeline.load_capture` to `from pipeline.load_save import DSN`.
- Repoint the 3 active tests that monkeypatch `load_capture.DSN` (`tests/test_p5_11_shadow_observability.py`, `tests/test_scout_directors_e2e_pg.py`, `tests/test_coaching_carousel_db.py`) to `pipeline.load_save` inside `U4`. (Wait: ensure zero overlap with `U8` in Wave 1 by leaving `weekly_capture` updates on those 3 files in `U8`, which runs in Wave 1 after Wave 0 `U4` completes.)
- In Wave 1 (`U8`), inspect `tests/test_personality_draft_lifecycle.py` (which calls `load_capture.class_personality` / `CLASS_ENTRY_SCHEMA`), `tests/test_rookie_season_stamp.py` (`ROSTER_TEAMS_MIN..MAX`), `tests/test_season_name_slips.py`, and `tests/test_load_capture*.py`: delete v1 capture tests (`test_load_capture*.py`, `test_season_name_slips.py`), relocate any active save-path constants (e.g., `ROSTER_TEAMS_MIN`/`MAX` if still tested), and delete `pipeline/load_capture.py`.

### 2.6 `db/db_handler.py` Tier 3 Cleanup (`U5`)
- Remove `import redis`, `from pipeline.ocr_extractor import ...`, `from pipeline.tombstone import ...`, `self.redis_url`, `self.redis_client`, and the 7 `@tombstone` methods (`create_active_game`, `update_game_meta`, `upsert_schedule`, `upsert_roster`, `upsert_team_stats`, `upsert_player_stats`, `emit_game_completed`). Keep `__init__(self, db_conn_info: str = None)` (optionally accepting ignored legacy `redis_url: str = None` only if any caller passes it — zero non-test callers pass `redis_url`), `_get_or_create_team`, and `get_current_league_state` (update docstring citing `load_capture.py` -> `load_save.py`).
- Delete `pipeline/tombstone.py` and `tests/test_db.py`; remove the `redis` skip block (`tests/test_records_engine.py:407-480`). Leave `pipeline/__init__.py` empty or delete only after verifying `pytest` package discovery still resolves all `pipeline.*` imports cleanly.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Removing `pipeline/weekly_capture.py` or `pipeline/load_capture.py` in Wave 1 misses an unindexed dynamic import or breaks active tests (`test_personality_draft_lifecycle.py`, `test_rookie_season_stamp.py`). | Run full non-integration `pytest -m "not integration"` and grep `weekly_capture\|load_capture` across repo before final deletion in `U8`. | Restore needed helper cleanly into `pipeline/load_save.py` or `pipeline/weekly_engines.py` before deleting the legacy file. |
| R2 | Deleting `tests/test_db.py` or `tests/test_madden_capture*.py` / `tests/test_teleport*.py` accidentally drops coverage of an active save-path invariant hidden in a legacy file. | `U7`, `U8`, `U9` review non-OCR test functions (`test_injuries.py`, `test_personality_draft_lifecycle.py`, `test_rookie_season_stamp.py`) line-by-line before deletion. | Split/migrate any save-path assertions to `tests/test_load_save.py` or `tests/test_injuries.py` (retaining active cases). |
| R3 | Editing `db/migrations/*.sql` comment lines corrupts `db/migrate.py` SHA-256 tracking (`applied (comment changed)`), or deleting `2026_*.sql` marks active DB rows `"unknown"`. | Hard scope ban in `U10`: never touch `db/migrations/*.sql`. Wave 2 `U14` only runs if JR approves coordinated Q5 squash + DB `schema_migrations` cleanup. | Revert any `.sql` edit cleanly with `git checkout` or run `sync-init-db` per Q5. |
| R4 | Deleting `tools/repair_double_draft.py`, `tools/repair_redraft_facts.py`, or `tools/build_coach_donor_library.py` breaks `tests/test_builder_119_fixes.py`, `tests/test_m3757_fixes.py`, or `tests/test_coach_headshots.py`. | Gate Category B/C/D `tools/` cleanup behind Q3 in Wave 2 (`U12`) and pair any deletion with test separation/updates. | Archive to `tools/_archive/` instead of deleting (Q3 Option A). |
| R5 | Removing `AGENTS.md` / `GEMINI.md` duplicates or symlinking them breaks a local tool/sandbox harness expecting regular files. | Gate symlink deduplication in Wave 2 Q6; keep shared file updates orchestrator-only. | Keep synchronized regular files or add a tiny CI drift check instead of symlinks. |
| R6 | `pipeline/__init__.py` removal interferes with editable tooling / `pkgutil` discovery. | Run `pytest -m "not integration"` + `python3 -m tools.mu_coord --help` in `U5`. | Keep an empty `pipeline/__init__.py` (0 bytes) instead of removing it. |

**Spike first:** None before Wave 0 (`U1`–`U5` are pure additive extractions / isolated `db_handler.py` cleanup). Run baseline `pytest -m "not integration"` right before Wave 0 starts to record pre-cleanup baseline counts.

---

## 4. Tests (synthetic, no live DB)

- `tests/test_nflverse_sources.py` (`U1`, new) → validates `CACHE_DIR`, `_get`, and `sum_career` parity after decoupling `engines/tuning/{decision_targets,targets}.py`
- `tests/test_header_band_templates.py` (`U2`, new) → validates `tools/madden_pilot/header_band.py:templates()` loads `tools/madden_pilot/attribute_digits.json` without `pipeline.attribute_reader`
- `tests/test_debug_api.py`, `tests/test_watch_save.py`, `tests/test_watch_save_mirror.py` (`U3`/`U8`) → validates `#debug` `JOB_KINDS`, `watch_save` post-save orchestration, and extracted `pipeline.weekly_engines`
- `tests/test_load_save.py`, `tests/test_coaching_carousel_db.py`, `tests/test_p5_11_shadow_observability.py`, `tests/test_scout_directors_e2e_pg.py`, `tests/test_scouting_v210_wiring.py`, `tests/test_gm_rollover.py`, `tests/test_gm_trade_engine.py`, `tests/test_free_agency_resolution.py`, `tests/test_media_guard.py`, `tests/test_personality_staff_lifecycle.py`, `tests/test_personality_trade_request_wiring.py` (`U4`/`U8`) → validates `pipeline.load_save.{DSN,team_line_totals}` and `pipeline.weekly_engines` across all active engine tests
- `tests/test_records_engine.py`, `tests/test_coordinators.py`, `tests/test_newsroom_injuries.py`, `tests/test_personality_inventory.py` (`U5`) → validates `DatabaseHandler` without Redis or `pipeline.ocr_extractor`
- `tests/test_capture_matching.py`, `tests/test_money.py`, `tests/test_trade_moves.py`, `tests/test_load_transactions.py` (`U7`) → validates retained shared helpers after OCR/v1 shim deletion
- `tests/test_commit_paths.py`, `tests/test_spawn_agent.py` (`U10` / `U11`) → ensures commit-paths test fixtures remain intact and CLI agent spawner stays valid
- `node --test pipeline/save_reader/test/*.test.mjs` (`U9`) → validates `save_reader` after `visual_edits.mjs` & `visual_edits.test.mjs` deletion

Run Python checks with: `pytest -m "not integration"`. Run JS checks with: `node --test pipeline/save_reader/test/*.test.mjs`. *(PostgreSQL integration tests run against `madden_test` only.)*

---

## 5. Work breakdown

Shared files (**orchestrator only**, never owned by a unit): `PROJECT_SPEC.md`, `docs/not_started/REPO_HYGIENE_PLAN.md`, `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`.

*(Zero same-wave file overlap across all units. Where a later wave refines a file touched in an earlier wave, `Depends on` enforces strict sequential ordering.)*

### Wave 0 — Decouple Active Code from Obsolete Targets

#### U1: Decouple tuning targets from `engines/history_backfill/sources.py`
- **Owns:** `engines/tuning/nflverse_sources.py` (new), `engines/tuning/decision_targets.py`, `engines/tuning/targets.py`, `tests/test_nflverse_sources.py` (new)
- **Reads:** `engines/history_backfill/sources.py`, `engines/tuning/decision_targets.py:1-60`, `engines/tuning/targets.py:1-50`
- **Depends on:** none
- **Done when:** Neither `engines/tuning/decision_targets.py` nor `engines/tuning/targets.py` imports from `engines.history_backfill`; `nflverse_sources.py` exports `CACHE_DIR`, `NFLVERSE`, `_get`, `sum_career`.
- **Verify:** `pytest -m "not integration" tests/test_nflverse_sources.py tests/test_decision_targets.py tests/test_tuning.py` exits 0.

#### U2: Decouple `header_band.py` from `pipeline/attribute_reader.py`
- **Owns:** `tools/madden_pilot/attribute_digits.json` (new, copied from `pipeline/attribute_digits.json`), `tools/madden_pilot/header_band.py`, `tests/test_header_band_templates.py` (new)
- **Reads:** `pipeline/attribute_reader.py:170-180`, `tools/madden_pilot/header_band.py:90-110`
- **Depends on:** none
- **Done when:** `header_band.templates()` loads `tools/madden_pilot/attribute_digits.json` directly with zero import from `pipeline.attribute_reader`.
- **Verify:** `pytest -m "not integration" tests/test_header_band_templates.py tests/test_madden_pilot_jobs.py` exits 0.

#### U3: Extract `pipeline/weekly_engines.py` and repoint `watch_save.py` & `debug_api.py`
- **Owns:** `pipeline/weekly_engines.py` (new), `pipeline/watch_save.py`, `server/debug_api.py`, `tests/test_debug_api.py`, `pipeline/weekly_capture.py` (Wave 0 compatibility re-exports only)
- **Reads:** `pipeline/weekly_capture.py`, `pipeline/watch_save.py:75-115`, `server/debug_api.py:1-95,820-905`
- **Depends on:** none
- **Done when:** `watch_save.py` imports exclusively from `pipeline.weekly_engines`, `debug_api.py` invokes `pipeline.weekly_engines`, and `weekly_capture.py` delegates live symbols cleanly while `U8` awaits Wave 1 test migration.
- **Verify:** `pytest -m "not integration" tests/test_debug_api.py tests/test_watch_save.py tests/test_watch_save_mirror.py` exits 0.

#### U4: Consolidate `team_line_totals` & `DSN` in `pipeline/load_save.py`
- **Owns:** `pipeline/load_save.py`, `engines/dev_quality.py`, `engines/draft_room.py`, `engines/fo_quality.py`, `engines/fo_standing.py`, `engines/inbox/__main__.py`, `engines/inbox/scan.py`, `engines/scouting_engine.py`, `engines/scouting_reports.py`, `tests/test_coaching_carousel_db.py`, `tests/test_p5_11_shadow_observability.py`, `tests/test_scout_directors_e2e_pg.py`
- **Reads:** `pipeline/load_save.py:85-130,1215-1230`, `pipeline/load_capture.py:1130-1150`
- **Depends on:** none
- **Done when:** No production `engines/` or `pipeline/load_save.py` module imports from `pipeline.load_capture`, and the 3 `DSN`-monkeypatching tests patch `pipeline.load_save.DSN`.
- **Verify:** `pytest -m "not integration" tests/test_load_save.py tests/test_coaching_carousel_db.py tests/test_p5_11_shadow_observability.py` exits 0 *(plus check `test_scout_directors_e2e_pg.py` non-PG imports/syntax)*.

#### U5: Remove Redis, `ocr_extractor`, and `@tombstone` methods from `db/db_handler.py`
- **Owns:** `db/db_handler.py`, `pipeline/tombstone.py` (delete), `pipeline/__init__.py` (check/empty or delete), `tests/test_db.py` (delete), `tests/test_records_engine.py`
- **Reads:** `db/db_handler.py`, `tests/test_records_engine.py:400-485`
- **Depends on:** none
- **Done when:** `DatabaseHandler()` no longer imports `redis` or `pipeline.ocr_extractor` or connects to Redis at init; all 7 `@tombstone` methods, `pipeline/tombstone.py`, and `tests/test_db.py` are deleted; `test_records_engine.py` has no `redis` dependency.
- **Verify:** `pytest -m "not integration" tests/test_records_engine.py tests/test_coordinators.py tests/test_newsroom_injuries.py tests/test_personality_inventory.py` exits 0.

### Wave 1 — Dead Leaf Removal & Stale-Reference Sweep

#### U6: Delete Tier 1 & Tier 2 v0/debug dead leaves
- **Owns (all deleted):** `dashboards/__init__.py`, `dashboards/admin_dashboard.py`, `dashboards/espn_dashboard.py`, `pipeline/main.py`, `pipeline/ingest_stream.py`, `pipeline/sort_video.py`, `pipeline/batch_historical.py`, `pipeline/batch_menus.py`, `pipeline/template_classifier.py`, `pipeline/roster_scanner.py`, `pipeline/schedule_scanner.py`, `pipeline/heal_roster.py`, `pipeline/templates/` (all 10 `.png` files), `tools/vision_cells.py`, `tools/vision_dump.py`, `tools/debug/` (all 5 `.py` files)
- **Reads:** [`AUDIT_LEDGER.md`](../../AUDIT_LEDGER.md) Tiers 1–2
- **Depends on:** none
- **Done when:** All 19 code files and 10 template PNGs are deleted with zero remaining imports anywhere in the repo.
- **Verify:** Full `pytest -m "not integration"` exits 0 and `rg`/Python import scan finds zero callers.

#### U7: Delete Tier 4 OCR shim leaves & v1 OCR tests
- **Owns:**
  - Delete: `madden_capture.py`, `extract.py`, `pipeline/ocr_extractor.py`, `pipeline/resolve_player.py`, `pipeline/ir_returns.py`, `pipeline/extract_draft_results.py`, `pipeline/extract_prospects_ocr.py`, `pipeline/extract_team_overalls_ocr.py`, `pipeline/extract_transactions_ocr.py`, `pipeline/extract_injuries_ocr.py`, `tools/check_capture_load.py`, `tools/rebuild_backfill.py`, `tests/test_madden_capture.py`, `tests/test_madden_capture_contracts.py`, `tests/test_extract_prospects_ocr.py`, `tests/test_ir_returns.py`, `tests/test_pipeline_upgrades.py`, `tests/test_team_overalls.py`, `tests/test_injuries.py` (delete v1 capture-only tests or delete file if 100% v1 OCR/capture — check before deleting!)
  - Edit comments only: `pipeline/capture_matching.py`, `pipeline/transactions_parse.py` (update docstrings mentioning `madden_capture` only; code unchanged)
- **Reads:** `tests/test_injuries.py`, `pipeline/capture_matching.py:255-260`, `pipeline/transactions_parse.py:1-35`
- **Depends on:** `U5` (so `db_handler.py` no longer imports `pipeline.ocr_extractor`)
- **Done when:** All v1 OCR extractor/capture leaves are deleted while `capture_matching.py`, `money.py`, `transactions_parse.py`, and their active tests remain green. (Note: `U8` depends on `U7` so `tests/test_injuries.py` & `tests/test_team_overalls.py` capture/weekly_capture/load_capture drops stay cleanly separated from active engine-test migration.)
- **Verify:** `pytest -m "not integration" tests/test_capture_matching.py tests/test_money.py tests/test_trade_moves.py tests/test_load_transactions.py` exits 0.

#### U8: Retire `pipeline/weekly_capture.py` & `pipeline/load_capture.py` + migrate engine tests
- **Owns:**
  - Delete: `pipeline/weekly_capture.py`, `pipeline/load_capture.py`, `tests/test_weekly_capture.py`, `tests/test_weekly_capture_contracts.py`, `tests/test_weekly_capture_gm_receipt.py`, `tests/test_weekly_capture_inbox.py`, `tests/test_weekly_capture_transactions.py`, `tests/test_load_capture.py`, `tests/test_load_capture_contracts.py`, `tests/test_season_name_slips.py`
  - Repoint off `weekly_capture`/`load_capture` to `pipeline.weekly_engines`/`pipeline.load_save`: `tests/test_free_agency_resolution.py`, `tests/test_gm_rollover.py`, `tests/test_gm_trade_engine.py`, `tests/test_media_guard.py`, `tests/test_p5_11_shadow_observability.py`, `tests/test_personality_staff_lifecycle.py`, `tests/test_personality_trade_request_wiring.py`, `tests/test_scout_directors_e2e_pg.py`, `tests/test_scouting_feedback.py`, `tests/test_scouting_v210_wiring.py`, `tests/test_watch_save.py`, `tests/test_watch_save_mirror.py`, `tests/test_personality_draft_lifecycle.py` (migrate save/draft_board assertions; drop `load_capture.class_personality` calls), `tests/test_rookie_season_stamp.py` (relocate `ROSTER_TEAMS_MIN..MAX` or prune capture-only tests)
- **Reads:** `tests/test_personality_draft_lifecycle.py`, `tests/test_rookie_season_stamp.py`, `tests/test_season_name_slips.py`, plus `U3`/`U4` outputs
- **Depends on:** `U3`, `U4`, `U7` (no parallel overlap with `U10` — note `U8` also cleans line-1 stale plan docstring in `tests/test_p5_11_shadow_observability.py`)
- **Done when:** Zero files repo-wide import `pipeline.weekly_capture` or `pipeline.load_capture`, and every active engine/watch_save test passes.
- **Verify:** `pytest -m "not integration" tests/test_free_agency_resolution.py tests/test_gm_rollover.py tests/test_gm_trade_engine.py tests/test_media_guard.py tests/test_watch_save.py tests/test_watch_save_mirror.py tests/test_scouting_v210_wiring.py` exits 0.

#### U9: Delete Tier 5 (`v2-teleport`, `mu-history`) & cancelled V3 dossier pilot leaves
- **Owns (all deleted):**
  - Teleport leaves: `pipeline/teleport.py`, `pipeline/teleport_contracts.py`, `pipeline/teleport_appearance.py`, `pipeline/character_visuals.py`, `pipeline/load_attributes.py`, `pipeline/attribute_reader.py`, `pipeline/attribute_digits.json` (original, now moved in `U2`), `pipeline/save_reader/visual_edits.mjs`, `pipeline/save_reader/test/visual_edits.test.mjs`, `tests/test_teleport.py`, `tests/test_teleport_contracts.py`, `tests/test_teleport_appearance.py`, `tests/test_teleport_release.py`, `tests/test_attribute_reader.py`, `tests/test_load_attributes.py`, `tests/fixtures/attributes/` (3 PNG/JSON files, `1.43 MB`)
  - History backfill leaves: `engines/history_backfill/` (all 11 modules), `pipeline/load_career_totals.py`, `data/history/start_2026.csv`, `tests/test_history_career.py`, `tests/test_history_player_lines.py`, `tests/test_history_sources.py`, `tests/test_history_team_arc.py`
  - Cancelled V3 dossier pilot (`P8-05`): `tools/dossier_ab_compare.py`, `tools/dossier_cards.py`, `tools/dossier_offline_eval.py`, `tools/dossier_pilot.py`, `tests/test_dossier_cards.py`, `tests/test_dossier_pilot.py`
- **Reads:** `AUDIT_LEDGER.md` §3b; `tools/madden_pilot/header_band.py` (confirm relocated digits path)
- **Depends on:** `U1`, `U2`
- **Done when:** All Tier 5 leaves (`teleport_draft.py` aside per Q2) and cancelled V3 dossier pilot files are removed; active Draft Central `prospect_dossier` endpoints and `tests/test_db_tools_dossier_facts.py` stay untouched and green; `save_reader` tests pass.
- **Verify:** `pytest -m "not integration"` and `node --test pipeline/save_reader/test/*.test.mjs` both exit 0.

#### U10: Sweep stale `docs/in_progress/` / `docs/not_started/`, `teleport_appearance.py`, and `deepseek-claude` references
- **Owns:**
  - Root/config: `.env.example` (line 44 `AGENT_COORDINATION_V2_PLAN` -> `done`), `AUDIT_LEDGER.md` (lines 21, 64 `V3_STUDIO_PLAN` -> `done`; also update §3b notes on resolved `seed_clean_db.py`, `capture_matching.py`/`money.py`/`transactions_parse.py`, and removed files)
  - Data/UI/CSS/Pipeline: `data/draft/classes/README.md:32`, `data/tuning/feature_targets.json:4`, `Mu_Network/src/components/personality/personality.css:1`, `pipeline/save_reader/staff.mjs:2`
  - Docs: `docs/done/MADDEN_STATS_INGEST_HANDOFF.md:22`, `docs/done/OPENCODE_GO_PIPELINE_PLAN.md:41`, `docs/done/P5_FEATURE_REPORTS_PLAN.md:303,389`, `docs/done/PILOT_STEP_ADVANCE_PLAN.md:277`, `docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md:242,252`, `docs/reference/{CLOSE_OUT_STATUS.md:802, COACH_DONOR_PHOTOS.md:3, MADDEN_COACH_RECORDS.md:3, GEMINI_4_HYDROGEN_EVALUATION.md:204, TUNING_LEAGUE.md:23}`
  - Engines/Headshots/Newsroom: `engines/{coach_hot_seat.py:427, coaching_carousel.py:59,862,1116, gm_rollover.py:451}`, `engines/tuning/{feature_readers_owners.py:3, rotation_probe.py:4}`, `headshots/facescan/{__init__.py, base_heads.py, cohort.py, match.py}` (`CYBERFACE_TIER_T_PLAN` -> `done`, plus remove stale `teleport_appearance.py` line citations), `newsroom/config/{focus_templates, persona_traits, slider_leans}.json:2`, `newsroom/fact_gate.py:17`, `newsroom/tool_loop/{go_allowance.py:3, openai_loop.py:9}`, `newsroom/{media_guard.py:35, weekly_run.py:7}` (stale `pipeline.main` comments)
  - Tools/Tests: `tools/{draft_class_store.py:2, go_usage.py:2, personality_inventory.py:26, rotation_space.py:4, ui_layout_check.mjs:5,947,1021}`, `tools/madden_pilot/{catalog.json:4, jobs.py:1902}`, `tools/voice_cast/__init__.py:1`, `tools/mmc_harness/README.md:77`, `tools/spawn_agent.sh` & `tests/test_spawn_agent.py` (drop expired `deepseek-claude` fallback if approved or keep deprecation note cleanly), `tests/{test_feature_readers_owners.py:1, test_go_usage.py:3, test_owner_tree_shadow_persistence.py:1, test_p5_shadow_migration.py:1, test_personality_inventory_arrivals.py:1, test_voice_cast_cast.py:1}`
  - *(Explicitly EXCLUDED: all `db/migrations/*.sql`, `tools/commit_paths.py`, `tests/test_commit_paths.py`, `db/init_db.sql` [deferred to `U14`], `tests/test_p5_11_shadow_observability.py` [handled in `U8`], `PROJECT_SPEC.md`/`CLAUDE.md`/`AGENTS.md`/`GEMINI.md` [orchestrator], and dirty `DYNAMIC_PRESENTATION_RESEARCH.md`.)*
- **Reads:** [`REPO_HYGIENE_AUDIT.md`](../reference/REPO_HYGIENE_AUDIT.md) §3
- **Depends on:** none (can run in parallel with `U6`–`U9`; zero shared files!)
- **Done when:** Zero actionable `docs/in_progress/` or `pipeline/teleport_appearance.py` stale citations remain outside `db/migrations/*.sql`, `tools/commit_paths.py`, `tests/test_commit_paths.py`, and shared orchestrator files.
- **Verify:** Scan script reports 0 unexcluded hits; `pytest -m "not integration" tests/test_commit_paths.py tests/test_spawn_agent.py tests/test_go_usage.py` exits 0.

### Wave 2 — Heavy Bloat, One-Offs, Orphaned Docs & Migration Hygiene (Gated on §8 JR Decisions)

#### U11: Root bloat removal, `.gitignore` & dependency pruning *(Q1, Q6, Q7)*
- **Owns:** `backup_latest.sql` (delete per Q1), `NOTES.md`, `README.md` (rewrite/delete per Q1), `.gitignore` (add root `/*.sql`, `/*.mov`, `.claude/settings.local.json`), `requirements.txt` (drop `redis`, `streamlit`, `streamlink`, `ortools`, optional `pyobjc-*`), `.env.example` (`Depends on: U10` — drop `REDIS_URL`, `CHIAKI_HOST*`)
- **Depends on:** `U6`, `U7`, `U9`, `U10` + JR Q1/Q6/Q7
- **Done when:** Root tracked bloat removed, `.gitignore` ignores root SQL/MOV dumps, obsolete pip deps pruned cleanly.
- **Verify:** Fresh `pip check` / offline `pytest -m "not integration"` exits 0.

#### U12: Dead single-occurrence helpers, `teleport_draft.py`, & `tools/` Category B/C/D archiving/pruning *(Q2, Q3)*
- **Owns:** 13 single-occurrence dead helpers (`db/migrate.py:201`, `engines/compensatory_picks_engine.py:319`, `engines/gm_personas.py:298`, `engines/gm_rationale.py:363`, `engines/gm_trade_engine.py:2507`, `engines/player_trade_requests.py:355`, `engines/progression.py:2167`, `headshots/local/donors.py:147`, `headshots/portrait_converter/dds.py:223`, `newsroom/fact_gate.py:318`, `newsroom/run_context.py:90`, `newsroom/social_writer.py:720`, `personality/coaching_trees.py:54`), optionally `pipeline/teleport_draft.py` + `tests/test_teleport_draft.py` (Q2), `db/run_sql.py`, `engines/backfill_team_stats.py`, `headshots/gen.py`, `tests/a5_mover_table.py`, and Category B/C/D `tools/` files (move to `tools/_archive/` or delete alongside regression test adjustments in `tests/test_{builder_119_fixes,m3757_fixes,coach_headshots,repair_double_draft,trade_flow_measure,retirement_g4_fixture,retirement_stage_census,latency_spike,save_write_logger,franchise_mod_inventory}.py` per Q3)
- **Depends on:** `U9` + JR Q2/Q3
- **Done when:** JR-approved dead helpers, `teleport_draft.py`, and one-off tools are archived/pruned cleanly with no broken test imports.
- **Verify:** `pytest -m "not integration"` exits 0.

#### U13: Orphaned docs & binary fixture optimization *(Q4, Q7)*
- **Owns:** `docs/{WAKEUPS,USAGE_GUIDE,OPEN_MODEL_RESEARCH,NARRATIVE_COHESIVENESS_REVIEW,MMC_MOD_SURVEY}.md`, `docs/reference/{Gemini_Conversation,Gemini_NFL-Finances-and-Contender-Dynamics_20261031-1900}.pdf`, 5 orphaned `docs/models/*.md` (`Game of The Week Evaluation Model.md`, `Seasons Played Algorithm.md`, `base_market_gravity.md`, `nfl_team_watchability_index.md`, `unified_nfl_excitement_watchability_and_popularity_specification.md`), shelved/superseded `docs/not_started/{A7_ROOKIE_USAGE_PLAN,DYNAMIC_PRESENTATION_MOD_PLAN,UNBLOCKED_PC_CONTROL_PLAN}.md` (moved to `docs/done/` or `docs/_archive/` or deleted per Q4), plus any JR-approved `tests/fixtures/` PNG compression / `static/players/` purge (Q7)
- **Depends on:** `U10` + JR Q4/Q7
- **Done when:** Unindexed/superseded docs and binary bloat reflect JR's Q4/Q7 choices.
- **Verify:** Link scan + `pytest -m "not integration"` exit 0.

#### U14: Coordinated `db/migrations/` & `history_*` schema squash *(Q5)*
- **Owns:** `db/init_db.sql` (`Depends on: U10` — update lines `1760,1834,1852,2281,4151` `in_progress` -> `done`, drop `player_career_totals` & `history_{team_arc,player_lines,player_rows}` tables, update `schema_migrations` seed lines `4360-4455`), `db/migrations/{2026_10_24_player_id_keys,2026_10_27_name_casing,2026_11_21_rename_colliding_players,2026_11_22_rename_colliding_prospects,migrate_db,migrate_player_stats,migrate_season_stats,migrate_super_bowl_week}.py`, and optionally squashed `2026_*.sql` files (Q5) + `db/seed_clean_db.py` (prune redundant post-2026 record-book calls if `2026_10_28`/`2026_11_15` `.sql` move into seed)
- **Depends on:** `U9`, `U10` + JR Q5
- **Done when:** `db/init_db.sql` builds a clean fresh DB with zero `history_*` / `player_career_totals` dead tables, zero orphaned `.py` migrations, and zero `"unknown"` / `"applied (comment changed)"` status warnings in `python3 -m db.migrate status`.
- **Verify:** Clean DB init + `python3 -m db.migrate status` + `pytest -m "not integration"` exit 0.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| **0** | `U1`, `U2`, `U3`, `U4`, `U5` | Baseline `pytest` check | All 5 units decouple active code from obsolete files across completely disjoint files (`U1` tuning, `U2` pilot, `U3` watch_save/debug_api, `U4` engines/`load_save`, `U5` `db_handler`). |
| **1** | `U6`, `U7`, `U8`, `U9`, `U10` + **Orchestrator** (`PROJECT_SPEC.md`, `CLAUDE.md`/`AGENTS.md`/`GEMINI.md`) | `U6`: none; `U7`: `U5`; `U8`: `U3`, `U4`, `U7`; `U9`: `U1`, `U2`; `U10`: none | Leaf deletions & stale-reference sweep; note `U7` merges before `U8` (or sequentially within Wave 1), all other pairs touch zero overlapping files. |
| **2** | `U11`, `U12`, `U13`, `U14` + **Orchestrator** (`PROJECT_SPEC.md`, `CLAUDE.md`/`AGENTS.md`/`GEMINI.md` per Q6) | Wave 1 + **JR answers Q1–Q7** | Disjoint heavy/archive/schema cleanups gated on JR's retention preferences (`Q1`–`Q7`). |

**Same-Wave File Ownership Check (zero collisions per wave):**
- **Wave 0 (`U1..U5`):** `U1` (`engines/tuning/*`, `tests/test_nflverse_sources.py`) · `U2` (`tools/madden_pilot/*`, `tests/test_header_band_templates.py`) · `U3` (`pipeline/weekly_engines.py`, `pipeline/watch_save.py`, `server/debug_api.py`, `tests/test_debug_api.py`, `pipeline/weekly_capture.py`) · `U4` (`pipeline/load_save.py`, 8 `engines/*.py`, `tests/test_{coaching_carousel_db,p5_11_shadow_observability,scout_directors_e2e_pg}.py`) · `U5` (`db/db_handler.py`, `pipeline/{tombstone,__init__}.py`, `tests/test_{db,records_engine}.py`). Zero overlap.
- **Wave 1 (`U6..U10`):** `U6` (`dashboards/*`, Tier 1 `pipeline/*`, `pipeline/templates/*`, `tools/vision_*`, `tools/debug/*`) · `U7` (OCR shims + OCR tests + `pipeline/{capture_matching,transactions_parse}.py`) · `U8` (`pipeline/{weekly,load}_capture.py` + 13 retained engine tests + `test_{weekly,load}_capture*` + `test_season_name_slips.py`, sequential after `U7`) · `U9` (`pipeline/teleport*`, `character_visuals.py`, `load_{attributes,career_totals}.py`, `attribute_{reader.py,digits.json}`, `save_reader/visual_edits*`, `engines/history_backfill/*`, `data/history/start_2026.csv`, `tools/dossier_*`, matching tests + `tests/fixtures/attributes/*`) · `U10` (60 stale plan/comment paths excluding `U8`'s `test_p5_11_shadow_observability.py`, `U14`'s `db/init_db.sql`, `db/migrations/*.sql`, commit-paths fixtures, and orchestrator shared files). Zero overlap.
- **Wave 2 (`U11..U14`):** `U11` (root `backup_latest.sql`/`NOTES.md`/`README.md`, `.gitignore`, `requirements.txt`, `.env.example` after `U10`) · `U12` (13 helpers, `teleport_draft.py`, Category B/C/D `tools/`) · `U13` (orphaned `docs/` + fixtures/cutouts) · `U14` (`db/init_db.sql` after `U10`, `db/migrations/*`, `db/seed_clean_db.py`). Zero overlap.

---

## 7. Spec changes when built

Apply all edits to [`PROJECT_SPEC.md`](../../PROJECT_SPEC.md) through `python3 -m tools.commit_paths` during the Orchestrator passes after Wave 1 and Wave 2:
1. **Repair corruption (`HIGH`):** Restore truncated `PROJECT_SPEC.md:1045` (`docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md`) and strip its spliced fragment off `PROJECT_SPEC.md:953` (`docs/done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md`).
2. **Fix false/stale prose (`HIGH`):**
   - `:25` — clarify `AGENTS.md` and `GEMINI.md` status (mirrors or relative symlinks per Q6, not "symlink" while regular files exist).
   - `:204` — update `pipeline/save_reader/` description from `"not wired into the pipeline yet"` to live integration with `pipeline/watch_save.py`, `pipeline/load_save.py`, and `pipeline/league_office.py`.
   - `:938` — remove stale trailing clause `"Remains in in_progress/ until MU_COORD_PROJECTION_MODE=render..."` on `docs/done/AGENT_COORDINATION_V2_PLAN.md`.
   - `:1148` — update `"Research follows docs/not_started/DYNAMIC_PRESENTATION_MOD_PLAN.md"` to point to `docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md`.
   - `:223, :2266, :3195` — update stale `docs/in_progress/{SAVE_CAPACITY_PRUNE_PLAN,ARTICLE_FACT_GATE_PLAN}.md` to `docs/done/`.
3. **Retire dead v0/v1/backfill documentation (`MEDIUM`):**
   - `:1177` — remove `./db/restore_db.sh backup_latest.sql` (Point to `db/init_db.sql` + `db/seed_clean_db.py`) and remove dead macOS/Linux `--ignore` test flags once `test_pipeline_upgrades.py` / `test_team_overalls.py` are deleted.
   - `:1184, :2710` — remove `pipeline.main` CLI documentation.
   - `:1193` — remove `pipeline.teleport` documentation (and `teleport_draft` if deleted in Q2).
   - `:1226-1229, :1978-2027` — remove `history_backfill` / `load_career_totals` / `history_*` & `player_career_totals` schema docs (Q5); document `engines/tuning/nflverse_sources.py`.
   - `:1232, :1234-1238` — replace `weekly_capture.py` / `load_capture.py` / `madden_capture.py` / `extract.py` / `resolve_player.py` sections with `pipeline/weekly_engines.py` and `pipeline/load_save.py`.
4. **Update Repository Layout:**
   - **Add active missing paths:** `.gitmodules`, `engines/tuning/nflverse_sources.py`, `pipeline/weekly_engines.py`, `tools/madden_pilot/attribute_digits.json`, `tools/madden_pilot/header_band.py`, `tools/appearance_packets.py`, `tools/appearance_viewer.py`, `tools/offseason_check/` (6 files), `data/draft/classes/CAREERDRAFT-CFB2027..2029` + `.manifest.json`, `pipeline/save_reader/package-lock.json` & all 24 remaining `test/*.test.mjs` files, `tools/phone_sim/test/` (8 files), `tools/mmc_harness/recipes/dynamic_presentation_*_probe.json` (4 files), `docs/models/*.md` (retained subset), `docs/reference/REPO_HYGIENE_AUDIT.md`.
   - **Remove deleted paths:** Tier 1 (`dashboards/`, v0 `pipeline/*`, `pipeline/templates/`), Tier 2 (`tools/debug/`, `tools/vision_*`), Tier 3 (`pipeline/tombstone.py`, `tests/test_db.py`), Tier 4 (`madden_capture.py`, `extract.py`, `pipeline/{weekly,load}_capture.py`, OCR shims, `tools/{check_capture_load,rebuild_backfill}.py`), Tier 5 (`pipeline/teleport*`, `character_visuals.py`, `load_{attributes,career_totals}.py`, `attribute_{reader.py,digits.json}`, `save_reader/visual_edits*`, `engines/history_backfill/`, `data/history/start_2026.csv`), cancelled `tools/dossier_*`, and Wave 2 removals per JR answers.

---

## 8. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| **Q1** | **Root DB dump & legacy docs (`73.10 MB`):** Delete `backup_latest.sql`, `NOTES.md`, and rewrite/delete macOS/chiaki-era `README.md` (and ignore `/*.sql`, `/*.mov`, `.claude/settings.local.json` in `.gitignore`)? | **Yes — delete `backup_latest.sql` & `NOTES.md`, rewrite minimal `README.md` for PC/WSL, add gitignore rules** (still recoverable in git history; `db/init_db.sql` + `seed_clean_db.py` build clean DBs). |
| **Q2** | **Hidden-obsolete `pipeline/teleport_draft.py` + `tests/test_teleport_draft.py`:** `AUDIT_LEDGER.md` kept this as backup, but `DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md` superseded it (`0` active callers). Delete now or keep? | **Delete** `pipeline/teleport_draft.py` + `tests/test_teleport_draft.py` with Wave 2 `U12` (recoverable from git history if ever needed). |
| **Q3** | **`tools/` Category B/C/D scripts (`repair_*`, `build_coach_donor_library.py`, `trade_flow_measure.py`, `retirement_*`, `latency_spike.py`, `a7_snap_baseline.py`, `rookie_usage_diagnosis.py`, etc.):** Keep in place, move to `tools/_archive/`, or delete along with their regression tests? | **Keep active/audit-gate harnesses (`latency_spike`, `retirement_*`, `trade_flow_measure`, `franchise_mod_inventory`, `save_write_logger`, `build_coach_donor_library`, `mmc_harness` probes); archive or delete completed one-offs (`apply_review_decisions`, `build_reviewer_html`, `repair_*`, `rehearse_*`, `db/run_sql.py`, `engines/backfill_team_stats.py`, `headshots/gen.py`) and hold `a7_*` until `A7_ROOKIE_USAGE_PLAN` resumes or is closed.** |
| **Q4** | **Orphaned & shelved `docs/` (`WAKEUPS.md` `111 KB`, `USAGE_GUIDE.md`, `OPEN_MODEL_RESEARCH.md`, `NARRATIVE_COHESIVENESS_REVIEW.md`, `MMC_MOD_SURVEY.md`, 2 PDFs in `docs/reference/`, 5 unreferenced `docs/models/*.md`, and shelved/superseded `docs/not_started/{A7_ROOKIE_USAGE_PLAN,UNBLOCKED_PC_CONTROL_PLAN,DYNAMIC_PRESENTATION_MOD_PLAN}.md`):** Delete, archive to `docs/_archive/`, or leave reference docs untouched? | **Move superseded `DYNAMIC_PRESENTATION_MOD_PLAN.md` + shelved `A7` / tabled `UNBLOCKED_PC_CONTROL_PLAN` to `docs/_archive/` (or `docs/done/` for superseded); delete raw capture dump `docs/WAKEUPS.md` & macOS `docs/USAGE_GUIDE.md`; confirm whether the 2 reference PDFs and 5 extra `docs/models/` specs have value as historical design records before deleting.** |
| **Q5** | **Migration history (`154 .sql` + `10 .py`):** Delete only the 4 `2026_*` `.py` data scripts + 4 `migrate_*.py` files + dead `history_*`/`player_career_totals` tables from `init_db.sql`, OR also squash all pre-canonical `2026_*.sql` data-fix migrations + prune `schema_migrations` across active DBs? | **Conservative first:** delete the 8 obsolete `.py` migration scripts (not in `schema_migrations`) and drop `player_career_totals`/`history_*` tables + rows from `db/init_db.sql` + clean `seed_clean_db.py`, while keeping existing `.sql` history intact unless you want a full pre-canonical squash (`db/migrate.py` marks missing `.sql` files `"unknown"` until live DBs are resynced). |
| **Q6** | **`CLAUDE.md` / `AGENTS.md` / `GEMINI.md` triplication (`3 × 18,155 B`) & expired `deepseek-claude` fallback:** Replace `AGENTS.md` and `GEMINI.md` with tracked relative symlinks to `CLAUDE.md` (matching `PROJECT_SPEC.md:25`) and drop `deepseek-claude` from `tools/spawn_agent.sh` & `CLAUDE.md`? | **Yes — convert `AGENTS.md` & `GEMINI.md` to relative symlinks -> `CLAUDE.md`, update the `# Project Mu — Claude Instructions` title generically if desired, and drop expired `deepseek-claude` fallback.** |
| **Q7** | **Binary asset weight (`tests/fixtures/` `121 MB` + `static/players/` `82 MB`):** (a) Shrink/losslessly compress `tests/fixtures/` PNGs (`pilot_lv` `59 MB`, `pilot_playeredit` `12 MB`, `pregame_ready` `12 MB`, etc.) or leave untouched? (b) Purge stale Oct-29 `static/players/*.webp` cutouts (`82 MB`, keyed by older IDs) ahead of canonical portrait generation or keep fallback cutouts? | **(a) Leave live pilot PNG fixtures intact unless clone size is a problem** (only `tests/fixtures/attributes/` `1.43 MB` deletes unconditionally in `U9`); **(b) Keep `static/players/` only if fallback silhouettes aren't preferred, or clean before canonical Season 1 headshot batch.** |

**JR's decision, 2026-12-16 (recorded by `orchestrator-19`, `muse-ember-1.1-free`):** **approved as recommended for Q1, Q2, Q3, Q4, Q6 and Q7. Q5 is HELD for now.** Waves 0 and 1 and Wave 2's U11, U12 and U13 are approved to execute (U11 does not touch dependency pruning tied to Q5; U14 — `db/migrations` & `history_*` schema squash — is NOT started until JR answers Q5). For Q4: superseded/shelved plans archived, `WAKEUPS.md` & `USAGE_GUIDE.md` deleted, the 2 reference PDFs and 5 model specs kept for now (JR can prune later via follow-up). For Q7: pilot PNG fixtures left intact; `static/players/` kept for now. Recovery policy §2.1 applies: normal git commits only, no history rewrite.

**JR's Q5 decision, 2026-12-16 (conservative, conveyed to `u14-migrations` via `orchestrator-19`):** delete the 8 obsolete `.py` migration scripts (the 4 `2026_*` data scripts — `2026_10_24_player_id_keys.py`, `2026_10_27_name_casing.py`, `2026_11_21_rename_colliding_players.py`, `2026_11_22_rename_colliding_prospects.py` — and `migrate_db.py`, `migrate_player_stats.py`, `migrate_season_stats.py`, `migrate_super_bowl_week.py`; none is in `schema_migrations`), and drop the dead `player_career_totals` / `history_*` staging tables (and indexes) from `db/init_db.sql` plus clean `db/seed_clean_db.py` as needed. **Do not squash any `2026_*.sql` migration files and do not prune `schema_migrations` on live databases:** all `.sql` history stays intact, the four kept schema-migration files stay recorded in the fresh-DB ledger block (so `python3 -m db.migrate status` stays clean and `apply` is a no-op), and only the dead `CREATE TABLE`/`CREATE INDEX` statements were removed from `db/init_db.sql`. U14 executed on main 2026-12-16 (`tests/test_init_db_schema.py` exempts the intentionally dropped objects and asserts they and the 8 `.py` scripts are absent). **Follow-up (JR option (a), audit-cp M-5181 F1, 2026-12-16):** a new SQL migration, `2027_03_09_drop_obsolete_history_staging.sql`, drops the 6 dead tables and 2 named indexes on databases migrated before U14 (without editing any existing migration file or hash), restoring fresh-build parity; `db/init_db.sql`'s generated ledger block records it via `sync-init-db`.

## 9. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 0 | unit/u1-nflverse | .claude/worktrees/U1 | merged | 26f04b41 |
| U2 | 0 | unit/u2-header-band | .claude/worktrees/U2 | merged | a1474bbd |
| U3 | 0 | unit/u3-weekly-engines | .claude/worktrees/U3 | merged | 64a26b98 |
| U4 | 0 | unit/u4-load-save | .claude/worktrees/U4 | merged | 3ef5236f |
| U5 | 0 | unit/u5-db-handler | .claude/worktrees/U5 | merged | 238abc43 |
| U6 | 1 | unit/u6-tier12 | .claude/worktrees/U6 | merged | 44b99d67 |
| U7 | 1 | unit/u7-ocr | .claude/worktrees/U7 | merged | cc8ddfab |
| U8 | 1 | unit/u8-retire-capture | .claude/worktrees/U8 | merged | 777919e7 |
| U9 | 1 | unit/u9-teleport | .claude/worktrees/U9 | merged | 0f28f27f |
| U10 | 1 | unit/u10-stale-refs | .claude/worktrees/U10 | merged | 5d7a93b4 |
| U11 | 2 | unit/u11-root-bloat | .claude/worktrees/U11 | merged | bd5a4110 |
| U12 | 2 | unit/u12-dead-tools | .claude/worktrees/U12 | merged | a8aeb643 |
| U13 | 2 | unit/u13-docs | .claude/worktrees/U13 | merged | 1f076e50 |
| U14 | 2 | main (direct) | | done (Q5 conservative, 2026-12-16; parity drop 2027_03_09) | 23041093 |
