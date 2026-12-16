# Project Mu — Post-Hygiene Test-Suite Relevance Audit

**Date:** 2026-12-16
**Baseline:** committed `main` at `3c26c90b` (after `REPO_HYGIENE_PLAN` waves 0–1, Wave 2 U11–U13 and the Q5-conservative U14 follow-up `23041093`; later concurrent commits through `3c26c90b` touched tests only by growing `tests/test_trained_model_pilot.py` from 7 to 14 tests; see §1)
**Auditor:** `test-suite-audit` (`deepseek-v4.1-flash`, OpenCode / OpenCode Go)
**Mode:** Read-only audit. No test, production, fixture or code file was edited, deleted or moved; no PC, Madden, save or database was touched. The only files this session wrote in the repo are this report and the companion plan [`TEST_SUITE_PRUNE_PLAN.md`](../done/TEST_SUITE_PRUNE_PLAN.md), plus their layout lines in `PROJECT_SPEC.md` (landed together after execute-hygiene finished).

**Execution update (2026-12-16, `execute-test-prune`):** JR approved the prune plan on 2026-12-16 (D1=A, D2=yes, D3=U6+U7, D4=yes; D5 left to the separate `retire-gemini-api` session; frontend harness deferred). Waves 0–2 and the approved D4 follow-ups are built and on main; the plan now lives at [`TEST_SUITE_PRUNE_PLAN.md`](../done/TEST_SUITE_PRUNE_PLAN.md). Result: deleted the 4 dead `tests/fixtures/team_salary/` files and zero-test `tests/test_dedupe.py`; fixed stale docstrings/refs; split `tests/test_coordinators.py` to 9 active tests (5 scheme-inheritance unit + 4 schema-constraint integration with synthetic rows), pruned the 6 old-universe/seeder tests and deleted `engines/coordinator_seeder.py` (D1=A); merged the 3 back-recovery repro files into `tests/test_madden_pilot_back_recovery.py` (34 tests preserved); consolidated the Muse/OpenCode launcher tests into `tests/test_session_launcher_contract.py` + script-specific cases (28 tests preserved). D4 added direct tests for `pipeline/madden_player_edit.py`, `pipeline/save_reader/contract_edits.mjs`, `engines/popularity_engine.py` (+22 Python, +9 Node), fixed the 4 pre-existing red pilot tests (including a minimal `_load_franchise` named-save verification fix in `tools/madden_pilot/jobs.py`), and expanded `tests/test_seed_verify.py` to 46 offline + 9 real-PG integration tests (DSN refusals, SQL guards, read-only scratch-DB fixture and per-section row mutations; all 18 single-guard mutants killed offline; the real-PG tests skip here because Postgres is down and await an auditor rerun with PG up). Collection: 12,326 at this audit's baseline → **12,694** now (prune −6 collected tests; D4 +68; concurrent feature/portrait commits +306). No PC/Madden/save/DB writes or migrations. Residual follow-up noted for a later builder: `tools/seed_verify.py::database_name('postgresql://u@h')` (URI with no path) returns `'u@h'` rather than `None`, so that one no-dbname URI form is not refused before connect.

---

## Executive Summary

Project Mu's test suite is **healthy and overwhelmingly current** after the repository hygiene cleanup:

- **549 tracked test files** — **519** Python `tests/test_*.py` files and **30** JavaScript `*.test.mjs` files (24 under `pipeline/save_reader/test/` and 6 under `tools/phone_sim/test/`). One Python `test_*.py` file (`tests/test_dedupe.py`) is not a test at all and collects **0** tests.
- **213,859 LOC** of Python tests + **6,288 LOC** of JS tests = **220,147 LOC**. Python defines **11,101** AST test functions; pytest collects **12,326** tests (**11,887** non-integration + **439** integration; parameterisation accounts for the +1,225). The 30 JS files contain **190** `test(...)` cases.
- **363 tracked fixture files**, **114.41 MB** (dominated by pilot frame PNGs kept by JR's Q7 decision). Only **one** fixture directory is referenced nowhere: `tests/fixtures/team_salary/` (4 files, 27,899 B).
- **Classification (file-level):** **439 ACTIVE-CORE** (10,717 tests, 185,780 LOC), **37 ACTIVE-AUX** (687 tests, 11,069 LOC), **36 INFRA/GUARD** (826 tests, 15,630 LOC), **5 DUPLICATE-OVER-TESTED** (81 tests, 947 LOC), **2 SUSPECT-PAST** (15 collected tests, 433 LOC; one mixed file + one 0-test legacy script), **0 UNCLEAR**. See §5.
- **Past-version behaviour is effectively gone from the offline suite.** Zero of the **11,887 non-integration** tests assert old-universe or retired-version behaviour. The two SUSPECT-PAST files are:
  1. `tests/test_coordinators.py` — a **mixed** file: 9 active scheme/schema tests remain useful, while **6 integration tests** pin the dropped 2026–2036 coordinator lore / the zero-production-caller `engines/coordinator_seeder.py` baseline (lines 254–363). Those 6 are integration tests and skip when Postgres is unavailable.
  2. `tests/test_dedupe.py` — a leftover **v0/v1 OpenCV video-frame dedupe script** (`cv2.VideoCapture`, `data/frames/test_output_frames`, `--file <MP4>`), 70 LOC, **0 collected tests**, imported nowhere, last touched in the initial commit (`8d0b8161`).
- **Redundancy is narrow, not systemic.** Only **5 files / 81 tests** meet the DUPLICATE-OVER-TESTED bar, chiefly near-identical sibling suites (`test_muse_session.py` ↔ `test_opencode_session.py`: 0.73 token Jaccard, 11 shared test names, 3 byte-identical test bodies) and two feature-wiring suites (`test_focus_refresh_wiring.py` ↔ `test_personality_evolution_wiring.py`: 0.54 Jaccard, 4 identical test names). No broad prune is justified. The report also notes maintenance hotspots (largest file `tests/test_madden_pilot_jobs.py`: 441 tests / 6,369 LOC; pilot/mod domain 74 files / 2,674 tests / 44,507 LOC ≈ 1.7× its ~26.2K production LOC), but they are active safety coverage, not dead weight.
- **Prune proposal justified but tightly scoped:** delete 1 dead fixture directory + 1 zero-test legacy script; split/retire 6 old-universe integration tests and decide the `coordinator_seeder` question with JR; apply small docstring/spec corrections; optional consolidation of duplicate/near-duplicate suites. Full proposal and Decisions-for-JR table: [`docs/done/TEST_SUITE_PRUNE_PLAN.md`](../done/TEST_SUITE_PRUNE_PLAN.md).
- **Known red baseline and gaps:** the hygiene final verification on `1d1e6369` ran `4 failed, 11757 passed, 118 skipped, 439 deselected`; the 4 failures are pre-existing (`test_madden_pilot_playeredit.py` ×2, `test_madden_pilot_rosterlist.py`, `test_madden_pilot_sim_end.py`). Known coverage weaknesses (12 production Python files with no direct test reference, `pipeline/save_reader/contract_edits.mjs` direct gap, `newsroom/tool_loop/router.py` + `gemini_loop.py` now test-only after dossier cleanup, no frontend unit-test harness, and `tests/test_seed_verify.py`'s mock-only SQL guards already filed as audit-c1 M-5147 F1) are listed in §6.6.

**Bottom line:** the post-hygiene suite tests live current behaviour. The remaining prune is small and surgical; the higher-value work is fixing the four red baseline tests, closing the few real coverage gaps, and resolving the `coordinator_seeder` old-lore question.

---

## 1. Hygiene Completion Verification (before re-baselining)

`REPO_HYGIENE_PLAN` execution by `execute-hygiene` finished before this audit re-baselined:

- **Board:** `execute-hygiene` posted its review HANDOFF **M-5160** and **SIGN-OFF M-5161** (2026-12-16T09:55Z): landed `ae2b5dc1..1d1e6369`; plan moved to `docs/done/REPO_HYGIENE_PLAN.md`; listener stopped; claims released.
- **Plan/doc state:** `docs/done/REPO_HYGIENE_PLAN.md` exists and is marked `Status: built and on main (2026-12-16)`. Its Wave 2 build log lists U11 `bd5a4110`, U12 `a8aeb643`, U13 `1f076e50`; U14 was subsequently executed directly under JR's Q5 conservative decision at `23041093` (`repo-hygiene(u14): execute Q5 conservative migration cleanup (M-5159)` — deletes 8 obsolete `.py` migration scripts, drops dead `player_career_totals`/`history_*` tables from `db/init_db.sql`, extends `tests/test_init_db_schema.py`), and the plan now records **U14 done**.
- **Git log:** Wave 0–1 merges `26f04b41`, `a1474bbd`, `64a26b98`, `3ef5236f`, `238abc43`, `cc8ddfab`, `5d7a93b4`, `777919e7`, `0f28f27f`, `44b99d67`; Wave 2 `1f076e50`, `bd5a4110`, `a8aeb643`, spec pass `acb9cc8f`, AGENTS/GEMINI Q6 commit `06ec7b4d`; plan-done `1d1e6369`; U14 `23041093`.
- **Worktrees/branches:** `git worktree list` shows only main plus another session's audit worktree; hygiene worktrees U11–U13 are gone.
- **Concurrent work around the baseline:** after hygiene, other sessions landed unrelated work. `7c3b261c` added `tools/training/` + `tests/test_trained_model_pilot.py` (trained-model pilot Phase 0; included in inventory, classified ACTIVE-AUX); `2af74011` was spec-layout docs; `63cf2637` touched `tools/training/colab_package.py` only; `39dfc113` approved/moved the portrait plan docs; `64d11907` was dynamic-presentation plan docs; `2ad2c32e` and `3c26c90b` grew the training pipeline and its test file from 7 to 14 tests. This report's baseline is the **committed tree** at `3c26c90b`: that committed test growth is included; **uncommitted** working-tree edits from other active sessions (`tests/test_mmc_harness.py`, `tests/test_mmc_harness_presentation.py`, `tests/test_mod_packs.py`, plus untracked docs/scripts) and any later session commits are **excluded**. All counts were re-collected on the committed baseline before landing (§2). After this cutoff, concurrent feature-plan work continued on main (e.g. `f9398021` merged U4 portrait batch, adding `tests/test_portrait_batch.py`); those are new feature-plan tests outside this post-hygiene audit slice.

---

## 2. Inventory (post-cleanup main, committed baseline `3c26c90b`)

### 2.1 Test roots and counts

| Root | Files | Test definitions / cases | Collected / executed form | LOC | Notes |
|---|---:|---:|---|---:|---|
| `tests/test_*.py` | **519** | **11,101** AST `test_*` functions | **12,326** pytest items: **11,887** non-integration + **439** integration | **213,859** | 518 real test modules + `tests/test_dedupe.py` (0 tests) |
| `pipeline/save_reader/test/*.test.mjs` | **24** | **158** `test(...)` cases | `node --test` (`package.json`: `node --test test/*.test.mjs`) | 4,745 | 18 production `.mjs` modules |
| `tools/phone_sim/test/*.test.mjs` | **6** | **32** `test(...)` cases | `node --test` (`package.json`: `node --test test/*.test.mjs`) | 1,543 | 8 production `.mjs` modules (plus 2 helper `.mjs`) |
| **Total** | **549** | **11,101 py functions + 190 JS cases** | **12,326 py items + JS suite** | **220,147** | No other test roots exist |
| `Mu_Network` | 0 | 0 | no test script / no vitest / no testing-library | — | Only Python **source-text guards** (`test_ui_type_scale.py`, press UI guards); no component/browser test harness (§6.6) |
| `tests/fixtures/` | 363 files | — | fixture data | **114.41 MB** | Big pilot PNG frame sets; JR Q7 kept them intact |

Notes: `tests/a5_mover_table.py` was removed by U12 with the other completed one-offs. `tests/__init__.py` and `tests/conftest.py` are infrastructure, not test files. Helper modules inside JS test dirs (`tools/phone_sim/test/helpers/*.mjs`) are not counted as test files.

### 2.2 Markers, skips and external dependencies

- **Integration marker:** 439 tests across **69 files**. **18 files (151 tests)** are *all-integration* (zero non-integration tests): `test_advanced_metrics_coverage.py`, `test_builder_188_fixes.py`, `test_builder_192_fixes.py`, `test_coaching_carousel_db.py`, `test_conftest_clone_pg.py`, `test_facility_score_scale.py`, `test_napper_api.py`, `test_napper_draft.py`, `test_napper_draft_alignment.py`, `test_napper_e2e.py`, `test_newsroom_injuries.py`, `test_personality_core_store.py`, `test_press_archive_pg.py`, `test_progression_reporting_integration.py`, `test_progression_scenarios.py`, `test_progression_shape.py`, `test_search_and_player_stats.py`, `test_trade_replay_order.py`.
- **Skip/skipif guards:** **89 files** (3,329 collected tests reside in files containing at least one skip/skipif/xfail construct; **0 `xfail`**). Conditions fall into overlapping groups: scratch/DSN env (`53` files), Postgres/madden-db availability (`48`), real save/corpus/file presence (`79`), git binary (`1`). Representative examples: `tests/test_progression_shape.py:28-44` (`mu_scratch_*` only), `tests/test_personality_core_store.py:33` (skips `madden_2036` etc.), `tests/test_press_archive_pg.py` (real PG), `tests/test_madden_pilot_jobs.py` / `tests/test_madden_pilot_playeredit.py` (skipif when git-ignored `data/pilot_runs` absent), `tests/test_nfl_mirror_diff.py`, `tests/test_tuning_ledger.py` (`MU_TUNING_LEDGER_TEST_DSN`).
- **No slow marker:** `pytest.ini` defines only `integration`; no `@pytest.mark.slow`. Runtime is governed by the integration split and skip guards, not a slow group.
- **No live PC/Madden tests in the suite.** The pilot suite is offline/synthetic with scripted fake drivers (`tests/test_madden_pilot_*.py`); `tests/conftest.py:637` (`no_live_madden_from_tests`) and the process/DB firewalls block live Madden launches.
- **Database isolation:** `tests/conftest.py:1-21,135-215,637` enforces a live-DB firewall: unit tests cannot open real PG connections unless against an explicit `mu_scratch_*` / `TEST_DATABASE_URL`; integration tests use the isolated `madden_test` clone (never live `madden`); two conftest test files cover the clone/provisioning guards.

### 2.3 Baseline run / runtime

- **Collection is cheap:** `pytest --collect-only -q` → **12,326 tests in ~4.5 s**; `-m "not integration"` → **11,887/12,326 in ~4.1 s**.
- **Hygiene final verification on `1d1e6369`:** `4 failed, 11757 passed, 118 skipped, 439 deselected` — the 4 failures are pre-existing (`tests/test_madden_pilot_playeredit.py` ×2, `tests/test_madden_pilot_rosterlist.py`, `tests/test_madden_pilot_sim_end.py`; unchanged from the pre-hygiene baseline's 4 failed / 12,136 passed / 144 skipped / 452 deselected). U14 subsequently added 1 non-integration test in `tests/test_init_db_schema.py`; concurrent training commits `2ad2c32e` and `3c26c90b` grew `tests/test_trained_model_pilot.py` from 7 to 14 tests before the cutoff (collected count 12,326 includes both increases).
- **Full-suite runtime was not measured to completion under a 240 s timeout guard:** an attempted full `-m "not integration"` run on the shared box reached ~43% before `timeout 240` killed it (exit 124), under concurrent full-suite runs from other sessions. Collection timings above are the reliable cheap metric; no suite-timeout change is proposed.

### 2.4 Fixtures (`tests/fixtures/`, 363 files, 114.41 MB)

| Fixture | Files | Size | Used by |
|---|---:|---:|---|
| `pilot_lv/` | 162 | 62.07 MB | 8 pilot/header-band test files, names mostly dynamic/parametrised |
| `pilot_playeredit/` | 60 | 12.53 MB | `test_madden_pilot_playeredit.py`, catalog coverage/roster tools |
| `pregame_ready/` | 11 | 12.24 MB | `test_madden_pilot_nav.py` (test_readiness, selection cases) |
| `visual_mod_check/` | 22 | 9.27 MB | `test_visual_mod_check_round2.py`, `test_madden_pilot_saves.py`, steer wiring |
| `main_menu_cards/` | 15 | 7.86 MB | `test_madden_pilot_vision.py` |
| `quit_confirm/` | 7 | 4.27 MB | `test_madden_pilot_nav.py`, `test_madden_pilot_vision.py` |
| `pilot_card/` | 4 | 3.20 MB | `test_madden_pilot_primetime_card.py` |
| `pilot_franchise_list/` | 2 | 1.39 MB | `test_madden_pilot_jobs.py` |
| `pilot_unknowns/` | 18 | 0.72 MB | `test_madden_pilot_catalog_coverage.py` |
| `pilot_advance_locked/` | 19 | 0.21 MB | catalog coverage/jobs |
| remaining directories/files | ~43 | ~0.4 MB | contract policy, dynamic presentation, press corpus, scouting/draft fixtures, salary/facescan, etc. |

- **Dead fixture directory:** `tests/fixtures/team_salary/` — 4 files (`hub_team_salary_highlighted.json` 4,663 B, `left_edge.json` 7,180 B, `right_edge.json` 8,913 B, `saints_after_l2.json` 7,143 B; **27,899 B total**). No test, production module or doc references any of the four basenames. Last touched by old team-mgmt commits (`e82f54e7`, `a2f29686`); fixture dates Oct 29. It is safe to delete (git-recoverable). No other fixture directory is wholly unreferenced.
- **Large pilot fixtures:** kept intact by JR's **Q7** decision (REPO_HYGIENE_PLAN §8 Q7). Dynamic naming (`f"pregame_ready_{name}"`, `hub_week_2digit_{value}`, `RAIL_SEQUENCE` rows) means filename-level grep alone is not a reliable dead-frame test; no frame-level deletion is proposed here.

---

## 3. Method and Caveats

**Commands used:** `git ls-files`, `git log/merge-base` checks for hygiene completion; `.venv/bin/python -m pytest --collect-only -q` and `-m "not integration"`; an AST scan of every tracked `tests/test_*.py` (imports, `test_*` definitions, strings/path references, skip tokens); a fixture-reference scan across tests and production; `rg`/`git grep` for stale deleted-module names, old-universe names, and production importers; LOC and ratio counts; JS file scan of `from …` imports and `test(` occurrences.

**Per-test-file mapping:** each Python test file was mapped by its production imports/targets (and manual mapping for script/guard tests that import no package), then grouped into 11 workflow domains (Appendix A). JS tests are mapped in Appendix B. For rows where no target module resolves, the workflow is named manually (e.g. shell launchers, `Mu_Network` source guards).

**Classification definitions (one primary class per test file):**
- **ACTIVE-CORE** — protects current runtime/workflow code on the canonical path or a current feature-gated subsystem (pipeline/league office, engines, newsroom/press/social, personality/inbox, progression/tuning, pilot, headshots/portraits, server APIs, mod/presentation build tooling).
- **ACTIVE-AUX** — real tests, but peripheral/auxiliary or not on a live production caller: evaluation/model-comparison tools, research/verification harnesses, built-but-unwired or awaiting-audit scaffolds (voice cast, trained-model training pipeline, player-trade-request system, career-earnings, retirement preview/runbook tools, demo tools, standalone checkers).
- **INFRA/GUARD** — repository/agent/test infrastructure and source-text/config guards whose subject is tooling or invariants rather than a runtime product module: `mu_coord`/board/commit paths/spawn/opencode/muse/usage/context/agy/claude launchers, `conftest` clone/provisioning, DB bootstrap/migration/seed/seed-verify, shared `offseason_check`, and UI/config source guards.
- **DUPLICATE-OVER-TESTED** — evidenced near-duplicate or over-parameterised test suites (§5.4). Not automatically delete; consolidate or trim only where coverage-equivalent.
- **SUSPECT-PAST** — tests of old-universe data, superseded/retired behaviour, or a leftover script from a dropped generation (§5.5).
- **UNCLEAR** — none required this class.

**Caveats:**
1. Classification is at **file** level; mixed files are noted explicitly (`tests/test_coordinators.py`).
2. Counts are from the **committed main baseline** `3c26c90b`; committed training-pilot changes through that SHA are included (14 tests), while current **uncommitted** edits from other active sessions (`tests/test_mmc_harness.py`, `tests/test_mmc_harness_presentation.py`, `tests/test_mod_packs.py`, and untracked docs/scripts) were excluded by using `HEAD` content for the affected files; no other session's work was modified. Any post-audit commits by concurrent sessions are out of scope.
3. Exact LOC counts use `\n` count + 1; Python AST function count is pre-parameterisation; pytest collected count is post-parameterisation.
4. Classification rules are heuristic; borderline dormant-feature files are placed ACTIVE-AUX when they are built but have no live caller, ACTIVE-CORE when wired into a current workflow even if switchboard-off by default (e.g. personality features, retirement window, agent loops).
5. No full-suite timing claim is made: the 240 s attempt did not complete under concurrent load (§2.3).

---

## 4. Per-Workflow Mapping Summary

| # | Workflow domain | Files | Collected | Non-int | Integration | LOC | Classes |
|---:|---|---:|---:|---:|---:|---:|---|
| 1 | Save I/O, load & league office | 32 | 966 | 860 | 106 | 19,141 | CORE 31, DUP 1 |
| 2 | Madden pilot, mods & presentation | 74 | 2,674 | 2,674 | 0 | 44,507 | CORE 74 |
| 3 | Franchise engines (GM/draft/scouting/contracts/coaching/records/history/analytics/retirement) | 117 | 2,037 | 1,974 | 63 | 33,280 | CORE 116, SUSPECT 1 |
| 4 | Personality, inbox & relationships | 76 | 1,613 | 1,582 | 31 | 24,556 | CORE 74, DUP 2 |
| 5 | Newsroom, press & social | 54 | 1,343 | 1,320 | 23 | 23,007 | CORE 54 |
| 6 | Progression & tuning | 39 | 1,028 | 937 | 91 | 21,103 | CORE 39 |
| 7 | Headshots, portraits & likeness | 20 | 559 | 559 | 0 | 10,231 | CORE 20 |
| 8 | Server APIs & UI | 31 | 565 | 457 | 108 | 10,706 | CORE 31 |
| 9 | Agent, DB & test infrastructure | 38 | 854 | 840 | 14 | 16,189 | INFRA 36, DUP 2 |
| 10 | Research, evaluation & auxiliary tools | 37 | 687 | 684 | 3 | 11,069 | AUX 37 |
| 11 | Legacy / other | 1 | 0 | 0 | 0 | 70 | SUSPECT 1 |
| — | **Totals** | **519** | **12,326** | **11,887** | **439** | **213,859** | — |

Representative mappings (full per-file table in Appendix A):
- **Save I/O / league office:** `test_league_office.py` (147) protects `pipeline/league_office.py` + engines; `test_load_save.py` (81, 33 integration) protects `pipeline/load_save.py`; `test_watch_save.py` (171, 8 integration) protects `pipeline/watch_save.py`/`weekly_engines.py`; `test_decision_compare.py` (126, 31 integration) protects `engines/tuning/decision_compare.py`; `test_league_office_mirror.py` (61, 9 integration) protects `pipeline/league_office_mirror.py`/`nfl_mirror` wiring.
- **Madden pilot/mods/presentation:** `test_madden_pilot_jobs.py` (441 tests / 6,369 LOC) covers `tools/madden_pilot/jobs.py`; `test_madden_pilot_playeredit.py` (134), `test_madden_pilot_win.py` (126), `test_madden_pilot_lv_fixes.py` (112), `test_madden_pilot_nav.py` (99), `step_advance` (96), `splash` (64), `spike` (63), `visual_mod_check_round2` (74), `mod_check` (65), `mod_builder` (56), `mmc_harness` trio, `presentation_*`, `fbmod_inspect` — all current pilot/mod/presentation surfaces.
- **Franchise engines:** `test_gm_trade_engine.py` (118), `test_gm_talks.py` (52), `test_gm_negotiation.py` (42), `test_transactions_engine.py` (54), `test_free_agency_engine.py` (39), `test_depth_chart_engine.py` (32), `test_compensatory_picks_engine.py` (32), `test_scouting_*`, `test_draft_*`, `test_nfl_history_*`, `test_nfl_mirror_*`, retirement/contracts/coach/cap/owner/report-card suites.
- **Personality/inbox:** 76 files, ~1,613 tests: `test_inbox_*`, `test_personality_*`, `test_focus*`, `test_relationship*`, `test_coaching_tree*`, `test_agent_loops_*`, contract-policy suites.
- **Newsroom/press/social:** `test_press_facts.py` (136 / 2,650 LOC), `test_press_agents.py` (87), `test_social_desk.py` (74), `test_social_publish.py` (47), `test_weekly_run.py` (46), `test_fact_gate.py` (53), `test_social_writer.py` (38), `test_media_guard.py` (41), press API/archive/approval and award/ballot suites.
- **Progression/tuning:** `test_decision_compare.py` (126), `test_tuning_loop.py` (104), `test_season_loop.py` (91), `test_tuning_ledger.py` (57), `test_progression_long.py` (49), progression state/policy/report/writer/save/window suites.
- **Server APIs/UI:** all 31 files with `server.*` or API tests: `test_franchise_api.py` (66), `test_press_api.py`/archive, `test_debug_api.py` (28), `test_inbox_api.py` (32), `test_history_api.py` (41, 12 integration), `test_front_office_api.py`, Napper API/e2e/draft, `test_search_and_player_stats.py` (7 integration), staff/report-card APIs.

---

## 5. Classification Results

### 5.1 Counts

| Class | Files | Collected | In % of tests | LOC | Non-int | Integration |
|---|---:|---:|---:|---:|---:|---:|
| ACTIVE-CORE | **439** | **10,717** | 87.0% | 185,780 | 10,305 | 412 |
| ACTIVE-AUX | **37** | **687** | 5.6% | 11,069 | 684 | 3 |
| INFRA/GUARD | **36** | **826** | 6.7% | 15,630 | 812 | 14 |
| DUPLICATE-OVER-TESTED | **5** | **81** | 0.7% | 947 | 81 | 0 |
| SUSPECT-PAST | **2** | **15** | 0.1% | 433 | 5 | 10 |
| UNCLEAR | **0** | **0** | 0% | 0 | 0 | 0 |
| **Total** | **519** | **12,326** | 100% | **213,859** | **11,887** | **439** |

*SUSPECT-PAST caveat:* the 15 collected tests in `tests/test_coordinators.py` include **9 active** tests (5 pure scheme/staff-matchup tests + 4 active schema-constraint integration tests) and **6 suspect** old-lore/seeder integration tests. `tests/test_dedupe.py` contributes 0 collected tests. Thus only **6 integration tests** (all skipped without Postgres) are genuinely past-version in behaviour; **0 non-integration tests** test past behaviour.

### 5.2 ACTIVE-CORE (439 files, 10,717 tests, 185,780 LOC)

Everything current: save reader/writer JS + Python loaders, watch/league-office, all product engines, newsroom/press/social, personality/inbox/relationships/focus/evolution/agent loops (feature-gated but wired), progression/tuning (including the P6 tuning ledger), Madden pilot/mod/presentation tooling, headshots/facescan/portraits/likeness, servers and API routes, and product UI source guards. No action.

Indicative test-to-production ratios by workflow cluster (test files mapped by target patterns; LOC includes mock/setup boilerplate):

| Cluster | Test files | Collected | Test LOC | Prod LOC | Ratio (test/prod LOC) |
|---|---:|---:|---:|---:|---:|
| Madden pilot / mods / presentation | 61 | 2,529 | 41,642 | 26,211 | 1.59× |
| Personality/inbox/relationships (broad cluster) | 54 | 1,160 | 17,294 | 10,948 | 1.58× |
| League office / load / watch | 15 | 724 | 13,892 | 11,317 | 1.23× |
| Newsroom/press/social | 59 | 1,361 | 22,670 | 34,144 | 0.66× |
| Headshots/portraits/facescan | 23 | 644 | 11,688 | 15,433 | 0.76× |
| Progression/tuning | 31 | 889 | 17,997 | 18,927 | 0.95× |
| GM/trade/FA engines | 15 | 428 | 7,022 | 6,447 | 1.09× |
| `mu_coord`/agent board | 11 | 358 | 7,942 | 9,138 | 0.87× |

No cluster is grossly over-tested relative to its production code; pilot and personality are the heaviest (~1.6×) and are the primary maintenance hotspots because of a few very large test files (§6.4).

### 5.3 ACTIVE-AUX (37 files, 687 tests, 11,069 LOC)

Real tests of real tools, but peripheral to the live canonical runtime or without a live production caller. **Keep** unless JR decides a built-but-unwired subsystem should be removed; they are not past-version behaviour.

| Group | Files | Collected | LOC | Notes |
|---|---:|---:|---:|---|
| Voice cast scaffolding (`tools/voice_cast`) | 7 | 217 | 3,313 | `VOICE_CAST_SCAFFOLDING_PLAN` built 2026-11-19 awaiting audit; weekly/league-office scheduling hook is a follow-up; 3.3K test LOC vs 4.8K prod |
| Trained-model pilot (`tools/training` + `test_trained_model_pilot.py`) | 1 | 14 | 889 | Phase 0/1 experiment (JR-approved 2026-12-16); advisory-only; current experiment, peripheral to runtime |
| Player trade-request system | 4 | 108 | 1,565 | `PERSONALITY_TRADE_REQUESTS_PLAN` built 2026-11-06, **no live caller**; requests/store/preview/wiring |
| Career earnings | 1 | 14 | 137 | `engines/career_earnings.py`; spec: no engine calls the module yet |
| Built-but-unwired retirement tools | 3 | 24 | 304 | `test_retirement_g4_fixture`, `test_retirement_preview`, `test_retirement_stage_census` (policy/window/edits/store engines themselves are ACTIVE-CORE, wired into league office under G4/RETIRE_ACTIVE) |
| Evaluation/comparison/measurement tools | 13 | 224 | 3,426 | `llm_compare` 37, `social_quality_report` 42, `social_model_compare_*` 31, `press_corpus` 26, `rotation_space` 30, `rotation_measure` 12, `article_model_compare` 13, `latency_spike` 6, `article_factcheck` 3, `trade_flow_measure`/`trade_replay_order` 4, `progression_state_check` 20, etc. |
| Verification harnesses / demos / authoring | 7 | 83 | 1,314 | `primetime_merge_check` 30, `p8_scratch_franchise` 10, `franchise_repack_spike` 9, `franchise_mod_inventory` 8, `personality_development_demo` 15, `personality_contract_demo` 7, `save_write_logger` 4 |
| Character-sheet authoring tool | 1 | 3 | 121 | `tools/character_sheets.py`; content-authoring utility (move to ACTIVE-CORE if JR considers the portrait/authoring pipeline core) |
| **Total** | **37** | **687** | **11,069** | |

Appendix A.10 is authoritative for the exact 37 files. They are real, passing tests of real tools; **keep** unless JR decides a built-but-unwired subsystem should be removed. None is past-version behaviour. `test_seed_verify.py` is INFRA/GUARD, not AUX (below).

### 5.4 DUPLICATE-OVER-TESTED (5 files, 81 tests, 947 LOC)

Narrow, evidence-based cluster. None is dead; recommend consolidation/trim only where equivalence is proved.

1. **`tests/test_muse_session.py` (14 tests) + `tests/test_opencode_session.py` (14 tests)** — near-identical sibling script suites:
   - token Jaccard **0.73**, 11 shared test names across the two files (e.g. `test_refuses_outside_a_git_checkout`, `test_exports_the_route_markers_and_the_default_model`, `test_prints_no_secret`, `test_scrubs_mu_coord_jr_token`);
   - **3 byte-identical test bodies** (after name normalisation): `test_refuses_outside_a_git_checkout` (`test_muse_session.py:111` ↔ `test_opencode_session.py:90`), `test_refuses_a_checkout_without_the_opencode_config` (`:123` ↔ `:102`), `test_passes_the_remaining_arguments_through_unchanged` (`:243` ↔ `:225`);
   - every flagged case is a shared launcher-contract invariant; keeping one parametrised shared contract suite plus script-specific tests would preserve coverage while removing copy drift. `test_opencode_session.py` has script-specific free-tier/session tests (`:174-210`) and `test_muse_session.py` has Ember override/session-only tests (`:150-214`), which should stay.
2. **`tests/test_focus_refresh_wiring.py` (10 tests) + `tests/test_personality_evolution_wiring.py` (12 tests)** — two watch-step wiring suites with near-identical boilerplate (token Jaccard **0.54**, 4 identical test names: `test_off_by_default_and_with_the_kill_switch` at `:47`/`:85`, `test_runs_only_at_offseason_start` `:59`/`:95`, `test_a_failure_is_recorded_and_never_raised` `:125`/`:139`, plus shared skipped/e2e structure). They protect different features (focus refresh vs evolution); a shared fixture/helper or one parametrised wiring contract would cut duplication without dropping behaviour. Low priority.
3. **`tests/test_money.py` (4 functions → 31 collected tests, 43 LOC for a 47-line `pipeline/money.py`)** — parameterisation inflation: 15 parse cases (`:7-23`), 7 blank (`:26`), 8 junk (`:31`), 4 precision (`:38`). The cases cover distinct input shapes, so this is **over-parameterised rather than redundant**; optional trim of overlapping junk/blank/parse cases to ~15–20 cases is safe, but savings are tiny. Listed to be transparent; no urgency.

**Exact duplicate bodies are rare in this repo:** a whole-suite body hash found only the 3 pairs above (all muse/opencode). Near-duplicate names elsewhere are mostly distinct per-module contract tests.

### 5.5 SUSPECT-PAST (2 files, 15 collected, 433 LOC; mixed file explained)

1. **`tests/test_coordinators.py`** (15 tests, 363 LOC, 10 integration) — **mixed**:
   - **Active / keep (9 tests):** 5 unit tests for scheme inheritance and `staff_matchup` (`tests/test_coordinators.py:33-133`, protecting `engines/coach_profile.py`); 4 schema-constraint integration tests (`:146-249`, testing columns/constraints/cascade on live tables — they currently use an old coach row/team for setup, and should be rewritten against a synthetic/current-season fixture).
   - **Old-universe / seeder (6 integration tests, suspect):** `test_seeder_all_33_coaches_slants` (`:254`, asserts old baseline names/anchors), `test_carolina_narrative_continuity` (`:274`, 2030 Canales / 2035 Whitfield Panthers lore), `test_chicago_narrative_continuity` (`:296`, 2027 Brown / 2030 Whitfield / 2035 Vance Bears lore), `test_every_active_team_has_full_staff` (`:324`, season 2035 staff), `test_procedural_fallback_deterministic` (`:339`, old seeder's procedural name generator), `test_seeder_idempotency` (`:348`, re-runs the seeder against the DB and must roll back; a repair migration had to undo a real run, `db/migrations/2026_12_14_coordinator_tenure_repair.sql` comment).
   - **Production implication:** `engines/coordinator_seeder.py` has **zero production importers** (only itself, `tests/test_coordinators.py`, and prose in `PROJECT_SPEC.md:1787,1794`). It seeds the old-universe 2026 baseline staff, and its upsert resets `end_season`/slants (the reason the repair migration exists). It is a candidate for retirement alongside those 6 tests — **Decisions for JR D1** in the prune plan; `engines/coach_profile.py` stays active.
2. **`tests/test_dedupe.py`** (0 collected tests, 70 LOC) — not a pytest test: a standalone `cv2.VideoCapture` video-frame dedupe script (`run_dedupe_test`, `data/frames/test_output_frames`, CLI `--file` MP4), leftover from v0/v1 Twitch/PS5 capture generations. It imports nowhere else, has no `test_*` functions (so pytest collects 0 from it), and dates to the initial commit `8d0b8161`. Safe delete.

**Avoided false positives (deliberately NOT classified SUSPECT-PAST):**
- `tests/test_nfl_history_*.py` and `tests/test_nfl_mirror_*.py` protect the active real-NFL history/mirror ingest (explicit exclusion in the brief).
- `tests/test_capture_matching.py`, `tests/test_money.py`, `tests/test_transactions_parse.py` protect retained active shared helpers (`pipeline/capture_matching.py`, `money.py`, `transactions_parse.py`).
- `tests/test_madden_pilot_*` OCR/header-band/selection tests protect the active pilot (`tools/madden_pilot/`); they are the bulk of ACTIVE-CORE.
- `tests/test_db_tools_dossier_facts.py` protects active Draft Central/Dossier facts, not the deleted cancelled V3 pilot tooling.
- `tests/test_seed_clean_db.py` (asserts the old universe's `BOOK` rows are dropped) tests current clean-seed behaviour, not old-universe behaviour; `tests/test_header_band_templates.py` and `tests/test_nflverse_sources.py` contain decoupling guards that mention deleted modules (`pipeline.attribute_reader`, `engines.history_backfill`) on purpose to assert they are *not* imported; `tests/test_spawn_agent.py:147-151` asserts the expired `deepseek-claude` route is rejected. These strings are guards/tests of removal, not past-version tests.
- Old-universe names in strings (42 files containing `Whitfield`/`2036`/`madden_2036` etc.) are overwhelmingly cosmetic synthetic fixture names or read-only-archive inputs (`test_award_winners.py`, `test_press_room.py`, `test_agent_memory.py`, `test_llm_compare.py`, `test_progression_shape.py` against a scratch copy of `madden_2036`). They do not assert the dropped universe as current.
- `tests/test_teleport_draft.py` (the one expected past-version test) is **gone**, deleted by U12 `a8aeb643`; `tests/test_m3757_fixes.py`, `tests/test_repair_double_draft.py`, `tests/a5_mover_table.py` likewise gone; `test_builder_119_fixes.py` was trimmed to active tests.

### 5.6 UNCLEAR (0)

No file was left unclassified. The domain "Legacy / other" contains only `tests/test_dedupe.py` (SUSPECT-PAST). `tests/test_dedupe.py` and the mixed `tests/test_coordinators.py` are explicitly explained above.

---

## 6. Detailed Findings

### 6.1 Stale names, docstrings and assertions referencing deleted modules

Pytest collection is clean (no imports of deleted modules in any collected test). Remaining stale references are prose/temp names only:

| Location | Evidence | Recommendation |
|---|---|---|
| `tests/test_coach_hot_seat.py:426` | docstring says `coach_hot_seat.run, called by weekly_capture.step_coach_hot_seat` | Reword to `pipeline.weekly_engines.step_coach_hot_seat` |
| `tests/test_free_agency_resolution.py:558` | docstring `weekly_capture.step_street_fa` | Reword `weekly_engines.step_street_fa` |
| `tests/test_gm_rollover.py:317` | docstring `weekly_capture.step_gm(next_stage=True)` | Reword `weekly_engines.step_gm` |
| `tests/test_gm_trade_engine.py:1757` | docstring `weekly_capture.step_gm(next_stage=True)` | Reword |
| `tests/test_personality_staff_lifecycle.py:396` | docstring `weekly_capture creates carousel personas` | Reword |
| `tests/test_media_guard.py:789,812` | temp log path named `weekly_capture.log` | Cosmetic; optional rename (e.g. `weekly_engines.log`) |
| `tests/test_repro_back_recovery_d86652f.py:1` | docstring `Copy into tests/ to run. Both are expected to FAIL at d86652fa.` | Stale; now a permanent suite file that should pass; reword to state pinned regression |
| `PROJECT_SPEC.md:1799` | still names `tests/test_ir_returns.py` (deleted by U7) as a test | One-line spec repair |
| `tests/test_header_band_templates.py:30,61,64`; `tests/test_nflverse_sources.py:84`; `tests/test_spawn_agent.py:147-148` | mention deleted modules/routes to assert absence/rejection | Keep (intentional guards) |

No test file references a missing docs path except synthetic temp paths inside test-generated repos (`test_commit_paths.py`, `test_mu_coord_*`, etc. — expected fixtures).

### 6.2 Tests requiring DB / PC / Madden / external corpora

- **No test touches a live PC or launches Madden from the suite.** Pilot tests use fake drivers/scripted frames/fixtures; conftest blocks live process probes (`tests/conftest.py:637` `no_live_madden_from_tests`). Live PC validation is a manual `/madden`/`/steer` runbook activity, not part of pytest.
- **Non-integration unit tests cannot open real Postgres** (`tests/conftest.py:135-215`): `LiveDatabaseAccessForbiddenError` is a `BaseException` so application `except Exception` cannot swallow it; unit tests must target explicit `mu_scratch_*` / env DSNs. **Integration tests (439) require the isolated `madden_test` database** (cloned from a real franchise DB; tests skip when Postgres is unavailable — `tests/conftest.py:1-21,373-420,552-557`).
- **All-integration files (18 / 151 tests)** are skipped wholesale without PG: see §2.2 list. These are the main practical coverage gap on a box without Postgres: historical/napper/facility/progression integration branches are not exercised in a default offline run.
- **Scratch/DSN-gated files (53)** skip unless `mu_scratch_*` / `MU_*_TEST_DSN` / `TEST_DATABASE_URL` are provided (e.g. `tests/test_progression_shape.py`, `tests/test_tuning_ledger.py`, `tests/test_contract_policy_store.py`, `tests/test_retirement_store.py`, `tests/test_personality_*_store.py`, `tests/test_progression_state.py`).
- **Real-save/corpus-gated files (79)**: examples include `tests/test_madden_pilot_jobs.py`, `tests/test_madden_pilot_playeredit.py`, `tests/test_madden_pilot_catalog_coverage.py`, `tests/test_madden_pilot_saves.py`, `tests/test_season_loop.py` (skipif `data/pilot_runs` / `verify_output` absent), and tests that skip if a `CAREER-*` scratch save is missing. Those are expected to skip on a clean checkout (`data/` is git-ignored).
- **No `xfail` markers and no `slow` marker.** Overall hygiene run at `1d1e6369`: `118 skipped` of 11,879+ tests, `439 deselected` integration, `4 failed` pre-existing baseline failures.
- **Known baseline failures (pre-existing, not caused by hygiene):** `tests/test_madden_pilot_playeredit.py` (2), `tests/test_madden_pilot_rosterlist.py` (1), `tests/test_madden_pilot_sim_end.py` (1), recorded in `docs/done/REPO_HYGIENE_PLAN.md` §9 final verification. They are core pilot tests (included in ACTIVE-CORE); the next builder should resolve or explicitly quarantine them.

### 6.3 Dead fixtures / large assets

- **`tests/fixtures/team_salary/`** — 4 unreferenced JSON fixtures (27,899 B) described in §2.4. Only wholly dead fixture directory found. Propose delete (prune plan U1).
- **Pilot PNG fixtures** are large by design (114.41 MB total tracked `tests/fixtures/`; `pilot_lv` 62.07 MB / 162 files, `pilot_playeredit` 12.53 MB / 60, `pregame_ready` 12.24 MB / 11, `visual_mod_check` 9.27 MB / 22, `main_menu_cards` 7.86 MB / 15). JR's Q7 kept pilot PNGs intact; this audit does not propose deletion or compression without new direction. No other unreferenced directories were found; `pilot_lv` dynamic names are exercised by loops (`tests/test_madden_pilot_lv_fixes.py:710`, `tests/test_madden_pilot_playeredit.py:489`), so a filename-only scan would misclassify them as dead.

### 6.4 Redundancy, maintenance hotspots and mock-heavy tests

- **Largest files** (collected tests / LOC): `test_madden_pilot_jobs.py` 441 / 6,369; `test_watch_save.py` 171 / 2,860; `test_likeness.py` 151 / 1,192; `test_league_office.py` 147 / 3,185; `test_press_facts.py` 136 / 2,650; `test_madden_pilot_playeredit.py` 134 / 1,465; `test_decision_compare.py` 126 / 4,126; `test_madden_pilot_win.py` 126 / 1,636; `test_gm_trade_engine.py` 118 / 2,152; `test_madden_pilot_lv_fixes.py` 112 / 1,734; `test_tuning_loop.py` 104 / 1,889; `test_madden_pilot_nav.py` 99 / 1,330; `test_madden_pilot_step_advance.py` 96 / 1,742; `test_season_loop.py` 91 / 2,028. These are large because the protected features are large or have many safety edge cases; none is marked DUPLICATE solely for size.
- **Mock-heavy files** (MagicMock/mock.Mock/monkeypatch mentions): `test_madden_pilot_jobs.py` (338 mentions), `test_madden_pilot_win.py` (244), `test_gm_trade_engine.py` (162), `test_madden_pilot_splash.py` (111), `test_context_check.py` (97), `test_owner_tree_shadow_persistence.py` (96), `test_madden_pilot_agent_serve.py` (92), `test_watch_save_mirror.py` (90). Fakes are generally necessary (Windows subprocess/DB/LLM boundaries), and assertions are mostly behavioural; the exception flagged by audit-c1 is `tests/test_seed_verify.py` (see §6.6).
- **Regression-fix fragmentation:** 15 `test_builder_*` files (`test_builder_{118,119,120,121,183,186,188,190,192,228,229,230,233,234,237}*.py`) plus 4 back-recovery files (`test_madden_pilot_back_recovery.py`, `test_madden_pilot_back_recovery_repro.py`, `test_repro_back_recovery_bbe6039.py`, `test_repro_back_recovery_d86652f.py`: 34 tests total) and other fix-specific files. These are valuable regression pins, not duplicates, but they are maintenance-fragmented: optional merge of the 3 repro/back-recovery extras into the main back-recovery file (no test loss) is in the prune plan's optional wave.
- **Exact duplicate test bodies:** only 3 (inside the muse/opencode pair). No other exact duplicates; overlap is mostly distinct case tables.

### 6.5 Old-universe / superseded workflow checks (summary of what remains)

| Item | Status | Evidence |
|---|---|---|
| Old teleport/PS5 capture/OCR/backfill/dossier tests | Removed by U6–U12; none collected | pytest collection clean; `rg` finds no imports of `pipeline.teleport*`, `ocr_extractor`, `history_backfill`, `dossier_*` in tests |
| `tests/test_coordinators.py` old lore | **Remains (6 integration tests)** | `:254-363` (Whitfield/Canales/Chicago lore, seeder) |
| `engines/coordinator_seeder.py` | No production importers; potential dead code | `rg coordinator_seeder` → only itself, test, spec/migration prose; plan D1 |
| `tests/test_dedupe.py` | Leftover v0/v1 script, 0 tests | `tests/test_dedupe.py:1-70` (`cv2`, `data/frames/test_output_frames`) |
| `newsroom/tool_loop/router.py` + `gemini_loop.py` | **Observation (not classified past-version yet):** production importers are only `newsroom/tool_loop/__init__.py`; `NEWSROOM_PARALLELIZATION_PLAN.md` says the older `gemini_loop`/router path was used only by the offline `tools/dossier_ab_compare.py`, which U9 deleted. Tests still cover the router/Gemini loop in `test_openai_tool_loop.py` (63 tests). | `newsroom/tool_loop/__init__.py:9-21`; `router.py` 152L; `gemini_loop.py` 193L; `docs/done/NEWSROOM_PARALLELIZATION_PLAN.md:6`; spec §7.12 `PROJECT_SPEC.md:3415-3416` still documents it as active — verify whether to keep/wire/retire separately; not a test-prune candidate yet |
| `test_seed_clean_db.py`, `test_header_band_templates.py`, `test_nflverse_sources.py`, `test_spawn_agent.py` | Active or intentional guard tests | §5.5 false-positive notes |

### 6.6 Coverage gaps (active production paths)

A reference scan of all tracked production `.py` files found **12 files with no test file mentioning their stem at all**:

| Uncovered production file | LOC | Triage |
|---|---:|---|
| `tools/rookie_usage_diagnosis.py` | 974 | Held with `A7` plan (Q3); no test; runbook/manual tool |
| `tools/a7_snap_baseline.py` | 850 | Held with `A7` (Q3); no test |
| `tools/headshot_bucket_ui.py` | 493 | Authoring utility; no test |
| `tools/verify_newsroom.py` | 445 | Manual verification harness; no test |
| `tools/headshot_batch_codex.py` / `tools/headshot_rehair_codex.py` | 318 / 298 | One-off generation helpers; no test |
| `headshots/audit_roster_portraits.py` | 279 | Audit utility; no test |
| `tools/appearance_packets.py` / `tools/appearance_viewer.py` | 258 / 212 | Appearance authoring/viewer tools; no direct test |
| `headshots/local/build_donor_library.py` | 256 | Donor tool (mirror of tested `tools/build_coach_donor_library.py`? no direct test) |
| `pipeline/madden_player_edit.py` | 247 | Shared save-edit helpers used by progression/save_tryouts/nfl_mirror; exercised indirectly, **no direct unit test** |
| `tools/persona_side_by_side.py` | 138 | Persona comparison utility; no test |

Additional gaps not caught by that simple scan:
- **Indirect-only coverage:** `pipeline/save_reader/contract_edits.mjs` (76 LOC) has no direct `.test.mjs`; it is imported by `save_writer.mjs:84` and exercised through write/sign/trade tests. All other 17 `save_reader/*.mjs` and all 8 `tools/phone_sim/lib/*.mjs` are directly referenced by tests.
- **Frontend `Mu_Network`:** no test framework (its `package.json` has no test script; no vitest/testing-library), only Python source-text guards (`tests/test_ui_type_scale.py`, `tests/test_press_archive_ui.py`, `tests/test_press_history_entry.py`, `tests/test_press_panel_note.py`). UI behaviour is protected by type/build + source text guards + backend API tests, not component/browser tests.
- **Dormant/untested production surface:** `newsroom/tool_loop/router.py` + `gemini_loop.py` (above) are tested but have no live non-test importer; decide keep/wire/retire.
- **Known false-assurance gap:** `tests/test_seed_verify.py` (INFRA/GUARD) has 9 tests whose fake cursor answers by SQL comment and ignores queries; audit-c1 **M-5147 F1 MED** found 12/18 single-guard mutants survive. Needs real-PG rolled-back test + row-mutation failure tests (already with next builder).
- **Conditional integration coverage:** the 18 all-integration files skip on boxes without PG; progression/league-office/napper integration paths therefore have no offline unit alternative (they largely use unit twins elsewhere, but not all).

### 6.7 Stale/other risks

- **Spec drift:** `PROJECT_SPEC.md:1799` still names deleted `tests/test_ir_returns.py`; spec §3.3a continues to describe `coordinator_seeder` baseline/slant seeding and old continuity lore as current (`PROJECT_SPEC.md:1787,1794`), which is stale if D1 retires the seeder.
- **Test-suite size/coverage balance:** 87% of collected tests are ACTIVE-CORE; the suite's weight is in `tests/test_madden_pilot_*` (2,674 tests across 74 files in the pilot/mod domain, plus related files in other domains). Keep safety coverage; split/merge only for maintainability.
- **Dirty working tree from other sessions:** baseline counts include the committed trained-model test growth (7→14 tests); current uncommitted edits in `tests/test_mmc_harness.py`, `tests/test_mmc_harness_presentation.py`, `tests/test_mod_packs.py` (+5 test functions in the working tree) and untracked docs are excluded. None changes the conclusions.

---

## 7. Recommendations

1. **Prune only the proven small set** — see [`docs/done/TEST_SUITE_PRUNE_PLAN.md`](../done/TEST_SUITE_PRUNE_PLAN.md):
   - delete `tests/fixtures/team_salary/` (27,899 B dead fixtures) and `tests/test_dedupe.py` (70-LOC v0/v1 leftover, 0 tests);
   - split `tests/test_coordinators.py`: keep/rewrite 9 active tests, retire 6 old-universe/seeder integration tests, and decide with JR whether `engines/coordinator_seeder.py` is retired (D1);
   - fix 7 stale `weekly_capture` mentions + 1 stale repro docstring + `PROJECT_SPEC.md:1799` (docs-only);
   - optional: consolidate the two launcher suites and the two feature-wiring suites; merge 3 back-recovery repro files into the main back-recovery file (no coverage loss).
2. **Fix the four pre-existing failures** in the pilot suite first (`test_madden_pilot_playeredit.py` ×2, `test_madden_pilot_rosterlist.py`, `test_madden_pilot_sim_end.py`); they are not caused by hygiene and remain red on main.
3. **Coverage follow-ups (not part of pruning):** add direct tests for `pipeline/madden_player_edit.py`, `pipeline/save_reader/contract_edits.mjs`, `engines/popularity_engine.py`; fix `tests/test_seed_verify.py` per audit-c1 M-5147 F1; decide whether to add a minimal frontend component-test harness or keep source guards; decide keep/wire/retire for `newsroom/tool_loop/router.py` + `gemini_loop.py`.
4. **Do not mass-delete tests.** The hygiene pass already removed the broad dead layers; the remaining suite has no large past-version block. Further pruning should be JR-decided item by item like the hygiene audit.

---

## Appendix A — Full Python Test-File Mapping (519 files, grouped by workflow)

Layout: `file | classification | collected tests | LOC | primary production target(s) / workflow`. Class labels: ACTIVE-CORE, ACTIVE-AUX, INFRA/GUARD, DUPLICATE-OVER-TESTED, SUSPECT-PAST. Tests = pytest collected items (post-parameterisation). Targets list the test's imported production modules (most specific first) or the manually identified script/workflow for script-only/guard tests.


### A.1 Save I/O, load & league office (32 files, 966 collected tests, 19,141 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_watch_save.py` | ACTIVE-CORE | 171 | 2860 | pipeline.watch_save, db.franchises, personality.core, personality.store (+13) |
| `tests/test_league_office.py` | ACTIVE-CORE | 147 | 3185 | pipeline.league_office, engines.gm_talks, pipeline.load_save, engines.progression (+7) |
| `tests/test_load_save.py` | ACTIVE-CORE | 81 | 1529 | pipeline.load_save, pipeline.league_office |
| `tests/test_league_office_mirror.py` | ACTIVE-CORE | 61 | 1776 | pipeline.league_office, pipeline.league_office_mirror, engines.nfl_mirror.diff, engines.nfl_mirror.store (+4) |
| `tests/test_nfl_mirror_diff.py` | ACTIVE-CORE | 52 | 732 | engines.nfl_mirror.diff, pipeline.league_office, engines.contracts_engine, engines.nfl_history.link (+3) |
| `tests/test_watch_save_mirror.py` | ACTIVE-CORE | 50 | 899 | pipeline.watch_save, pipeline.load_save, pipeline.weekly_engines, engines.nfl_mirror.__main__ (+1) |
| `tests/test_league_office_engine_trades_stage.py` | ACTIVE-CORE | 37 | 265 | pipeline.league_office, engines.gm_trade_engine |
| `tests/test_league_office_tryouts.py` | ACTIVE-CORE | 33 | 667 | pipeline.league_office, pipeline.save_tryouts, tools.position_tryouts, pipeline.scouting_tryouts |
| `tests/test_money.py` | DUPLICATE-OVER-TESTED | 31 | 43 | pipeline.money |
| `tests/test_league_office_personality.py` | ACTIVE-CORE | 30 | 681 | pipeline.league_office, pipeline.league_office_personality, engines.form_engine, engines.owner_policy (+10) |
| `tests/test_draft_results.py` | ACTIVE-CORE | 29 | 535 | pipeline.draft_results |
| `tests/test_capture_matching.py` | ACTIVE-CORE | 27 | 213 | pipeline.capture_matching |
| `tests/test_load_transactions.py` | ACTIVE-CORE | 26 | 298 | pipeline.load_transactions, pipeline.money |
| `tests/test_stat_counter_views.py` | ACTIVE-CORE | 25 | 614 | db.migrate, pipeline.load_save, engines.advanced_metrics |
| `tests/test_advanced_metrics_coverage.py` | ACTIVE-CORE | 21 | 884 | engines.advanced_metrics, pipeline.load_save |
| `tests/test_transactions_parse.py` | ACTIVE-CORE | 19 | 176 | pipeline.transactions_parse |
| `tests/test_m3757_fixes.py` | ACTIVE-CORE | 16 | 337 | pipeline.load_save, pipeline.league_office |
| `tests/test_coach_link.py` | ACTIVE-CORE | 15 | 334 | pipeline.coach_link, engines.staff_contracts_run |
| `tests/test_drift_check.py` | ACTIVE-CORE | 15 | 224 | pipeline.drift_check, pipeline.load_save |
| `tests/test_league_office_staff.py` | ACTIVE-CORE | 11 | 289 | pipeline.league_office, engines.coach_save_sync |
| `tests/test_rookie_season_stamp.py` | ACTIVE-CORE | 10 | 505 | pipeline.load_save, engines.rookie_rule, engines.trade_value, engines.season_state (+2) |
| `tests/test_weekly_freeze.py` | ACTIVE-CORE | 10 | 155 | pipeline.weekly_freeze |
| `tests/test_load_retirements.py` | ACTIVE-CORE | 8 | 195 | pipeline.load_save |
| `tests/test_builder_234_tryouts_pg.py` | ACTIVE-CORE | 7 | 506 | pipeline.load_save, engines.prospect_ids, engines.scouting_read, pipeline.save_tryouts (+8) |
| `tests/test_gm_offseason_stage_wiring.py` | ACTIVE-CORE | 7 | 103 | pipeline.league_office, engines.gm_trade_engine |
| `tests/test_trade_moves.py` | ACTIVE-CORE | 7 | 141 | pipeline.trade_moves, pipeline.transactions_parse |
| `tests/test_prune_capacity.py` | ACTIVE-CORE | 6 | 170 | pipeline/save_reader/prune_capacity.mjs |
| `tests/test_open_negotiation_trade.py` | ACTIVE-CORE | 5 | 232 | pipeline.load_save, engines.trade_value, engines.gm_direction, pipeline.league_office (+1) |
| `tests/test_snapshot_players.py` | ACTIVE-CORE | 4 | 68 | pipeline.snapshot_players |
| `tests/test_gm_offseason_stage_run.py` | ACTIVE-CORE | 3 | 231 | engines.gm_llm, pipeline.league_office, engines.gm_trade_engine |
| `tests/test_league_office_resign_roster_limit.py` | ACTIVE-CORE | 1 | 150 | pipeline.league_office |
| `tests/test_league_office_udfa_roster_limit.py` | ACTIVE-CORE | 1 | 144 | pipeline.league_office |

### A.2 Madden pilot, mods & presentation (74 files, 2674 collected tests, 44,507 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_madden_pilot_jobs.py` | ACTIVE-CORE | 441 | 6369 | tools.madden_pilot.jobs, pipeline.notify, pipeline.mod_packs, tools.madden_pilot.screens (+4) |
| `tests/test_madden_pilot_playeredit.py` | ACTIVE-CORE | 134 | 1465 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__ (+3) |
| `tests/test_madden_pilot_win.py` | ACTIVE-CORE | 126 | 1636 | tools/madden_pilot/win.py, win_agent.py |
| `tests/test_madden_pilot_lv_fixes.py` | ACTIVE-CORE | 112 | 1734 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__ (+2) |
| `tests/test_madden_pilot_nav.py` | ACTIVE-CORE | 99 | 1330 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate (+1) |
| `tests/test_madden_pilot_step_advance.py` | ACTIVE-CORE | 96 | 1742 | tools.madden_pilot.step_advance, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate (+1) |
| `tests/test_visual_mod_check_round2.py` | ACTIVE-CORE | 74 | 1189 | pipeline.notify, pipeline.mod_packs, tools.madden_pilot.win, tools.mod_check.runner (+5) |
| `tests/test_mod_check.py` | ACTIVE-CORE | 65 | 1035 | pipeline.notify, tools.madden_pilot.win, tools.mod_check.runner, tools.mod_check.__main__ (+2) |
| `tests/test_madden_pilot_splash.py` | ACTIVE-CORE | 64 | 1180 | pipeline.notify, tools.madden_pilot.win, tools.madden_pilot.jobs, tools.madden_pilot.__main__ |
| `tests/test_madden_pilot_spike.py` | ACTIVE-CORE | 63 | 991 | tools.madden_pilot.spike, tools.madden_pilot.vision, tools.madden_pilot.screens, tools.madden_pilot.__main__ (+1) |
| `tests/test_mod_builder.py` | ACTIVE-CORE | 56 | 851 | tools.fbmod_inspect, tools.mod_builder.recipe, tools.mod_builder.harness, tools.mod_builder.install (+5) |
| `tests/test_madden_pilot_catalog_coverage.py` | ACTIVE-CORE | 53 | 750 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate (+1) |
| `tests/test_madden_pilot_preflight.py` | ACTIVE-CORE | 51 | 784 | pipeline.notify, tools.madden_failures, tools.madden_pilot.jobs, tools.madden_pilot.screens (+2) |
| `tests/test_mmc_harness.py` | ACTIVE-CORE | 51 | 955 | tools.mod_builder.harness |
| `tests/test_madden_pilot_rosterlist.py` | ACTIVE-CORE | 49 | 625 | pipeline.notify, tools.madden_failures, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_madden_pilot_saves.py` | ACTIVE-CORE | 47 | 892 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__ (+1) |
| `tests/test_madden_pilot_catch_up.py` | ACTIVE-CORE | 43 | 582 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.__main__, tools.madden_pilot.navigate |
| `tests/test_madden_pilot_sim.py` | ACTIVE-CORE | 42 | 336 | tools.madden_pilot.sim, tools.madden_pilot.screens |
| `tests/test_madden_pilot_save_sha.py` | ACTIVE-CORE | 39 | 825 | pipeline.notify, tools.facescan_build, tools.madden_failures, pipeline.league_office (+7) |
| `tests/test_madden_pilot_launch_route.py` | ACTIVE-CORE | 38 | 653 | pipeline.notify, pipeline.mod_packs, tools.madden_pilot.jobs, tools.madden_pilot.__main__ |
| `tests/test_madden_failures.py` | ACTIVE-CORE | 37 | 681 | tools.madden_failures |
| `tests/test_madden_pilot_cpu_ocr.py` | ACTIVE-CORE | 36 | 500 | tools.madden_pilot.cpu_ocr, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_madden_pilot_agent_serve.py` | ACTIVE-CORE | 35 | 1070 | tools/madden_pilot/win_agent.py |
| `tests/test_presentation_build.py` | ACTIVE-CORE | 35 | 869 | tools.presentation_builder.build, tools.fbmod_inspect, tools.mod_builder.harness, tools.mod_builder.install (+3) |
| `tests/test_madden_pilot_classify_gaps.py` | ACTIVE-CORE | 33 | 365 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate (+1) |
| `tests/test_madden_pilot_vision.py` | ACTIVE-CORE | 33 | 1285 | tools.madden_pilot.vision, tools.madden_pilot.screens, tools.madden_pilot.navigate, tools.madden_pilot.vision_bench |
| `tests/test_gpu_queue.py` | ACTIVE-CORE | 32 | 769 | pipeline.gpu_queue.cli, pipeline.gpu_queue.process_check |
| `tests/test_madden_pilot_click.py` | ACTIVE-CORE | 31 | 486 | tools/madden_pilot/win.py |
| `tests/test_madden_pilot_clock_ocr.py` | ACTIVE-CORE | 31 | 439 | tools.madden_pilot.jobs, tools.madden_pilot.screens |
| `tests/test_madden_pilot_step_jobs.py` | ACTIVE-CORE | 29 | 584 | tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__, tools.madden_pilot.navigate (+1) |
| `tests/test_process_check.py` | ACTIVE-CORE | 29 | 202 | pipeline.gpu_queue.process_check |
| `tests/test_mmc_harness_boxed.py` | ACTIVE-CORE | 26 | 379 | tools.mmc_harness.boxed_values |
| `tests/test_mod_check_capture.py` | ACTIVE-CORE | 25 | 394 | tools.mod_check.runner, tools.mod_check.__main__, tools.mod_check.segments |
| `tests/test_madden_pilot_primetime_card.py` | ACTIVE-CORE | 24 | 331 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__ (+2) |
| `tests/test_madden_pilot_steer_wiring.py` | ACTIVE-CORE | 24 | 497 | tools.madden_pilot.jobs, tools.madden_pilot.capture, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_madden_pilot_unknowns.py` | ACTIVE-CORE | 24 | 483 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_mmc_harness_presentation.py` | ACTIVE-CORE | 24 | 745 | tools/mmc_harness/ (presentation probe) |
| `tests/test_madden_pilot_ocr_fold.py` | ACTIVE-CORE | 23 | 257 | tools.madden_pilot.screens |
| `tests/test_mod_packs.py` | ACTIVE-CORE | 22 | 274 | pipeline.mod_packs, tools.madden_pilot.jobs |
| `tests/test_madden_pilot_hash_first.py` | ACTIVE-CORE | 19 | 366 | pipeline.notify, tools.madden_pilot.win, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_presentation_manifest.py` | ACTIVE-CORE | 19 | 726 | tools.presentation_builder |
| `tests/test_presentation_preflight.py` | ACTIVE-CORE | 19 | 434 | tools.presentation_builder.preflight, tools.fbmod_inspect, tools.mod_builder.harness |
| `tests/test_madden_pilot_back_recovery.py` | ACTIVE-CORE | 18 | 335 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_madden_pilot_capture.py` | ACTIVE-CORE | 17 | 214 | tools.madden_pilot.capture, tools.madden_pilot.win, tools.madden_pilot.spike |
| `tests/test_madden_pilot_assets.py` | ACTIVE-CORE | 16 | 195 | tools.madden_pilot.assets, tools.madden_pilot.checks.asset_probe |
| `tests/test_madden_pilot_offline_modals.py` | ACTIVE-CORE | 16 | 297 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__ (+2) |
| `tests/test_madden_pilot_seat.py` | ACTIVE-CORE | 16 | 340 | tools.madden_pilot.win, tools.madden_pilot.jobs |
| `tests/test_pilot_draft_class.py` | ACTIVE-CORE | 16 | 511 | tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__, tools.madden_pilot.navigate |
| `tests/test_fbmod_inspect.py` | ACTIVE-CORE | 15 | 260 | tools.fbmod_inspect, tools.fbmod_conflicts, headshots.portrait_converter.dds |
| `tests/test_madden_pilot_cover.py` | ACTIVE-CORE | 14 | 242 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__ (+2) |
| `tests/test_madden_pilot_f6_quit.py` | ACTIVE-CORE | 14 | 371 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__ (+1) |
| `tests/test_pilot_caller_compat.py` | ACTIVE-CORE | 14 | 407 | tools.mod_builder, tools.mod_check.runner, tools.madden_pilot.jobs, engines.tuning.season_loop (+4) |
| `tests/test_builder_229_load_regression.py` | ACTIVE-CORE | 13 | 246 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_game_launch.py` | ACTIVE-CORE | 13 | 172 | pipeline.game_launch, pipeline.mod_packs, pipeline.gpu_queue.process_check |
| `tests/test_builder_237_dim_header.py` | ACTIVE-CORE | 12 | 287 | tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.header_band |
| `tests/test_madden_pilot_corpus.py` | ACTIVE-CORE | 11 | 315 | tools.madden_pilot.corpus |
| `tests/test_mmc_harness_clone.py` | ACTIVE-CORE | 11 | 189 | tools/mmc_harness/ (packaging probe) |
| `tests/test_madden_pilot_machine.py` | ACTIVE-CORE | 10 | 162 | pipeline.notify, tools.madden_pilot.win, tools.madden_pilot.jobs, tools.madden_pilot.screens (+2) |
| `tests/test_pc2_runbook_receipt.py` | ACTIVE-CORE | 10 | 175 | tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_apt_ast.py` | ACTIVE-CORE | 8 | 126 | tools.mod_builder.apt_ast |
| `tests/test_coach_portrait_pack.py` | ACTIVE-CORE | 8 | 147 | tools.coach_portrait_pack |
| `tests/test_madden_pilot_back_recovery_repro.py` | ACTIVE-CORE | 8 | 120 | tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_builder_230_rail_clip.py` | ACTIVE-CORE | 7 | 152 | pipeline.notify, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_madden_pilot_sim_end.py` | ACTIVE-CORE | 7 | 295 | tools.madden_pilot.jobs |
| `tests/test_builder_233_header_year_crop.py` | ACTIVE-CORE | 6 | 110 | tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.header_band |
| `tests/test_madden_pilot_draft_card_exit.py` | ACTIVE-CORE | 6 | 46 | tools/madden_pilot/jobs.py |
| `tests/test_madden_pilot_framediff.py` | ACTIVE-CORE | 6 | 72 | tools.madden_pilot.framediff |
| `tests/test_builder_228_fixes.py` | ACTIVE-CORE | 5 | 82 | tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.header_band |
| `tests/test_repro_back_recovery_bbe6039.py` | ACTIVE-CORE | 5 | 101 | tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate |
| `tests/test_header_band_templates.py` | ACTIVE-CORE | 4 | 68 | tools.madden_pilot.header_band |
| `tests/test_ingame_resume.py` | ACTIVE-CORE | 4 | 110 | pipeline.ingame_resume |
| `tests/test_madden_pilot_f6_timeout.py` | ACTIVE-CORE | 4 | 197 | pipeline.notify, tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.__main__ (+1) |
| `tests/test_madden_pilot_offline_skip.py` | ACTIVE-CORE | 4 | 63 | tools.madden_pilot.jobs |
| `tests/test_repro_back_recovery_d86652f.py` | ACTIVE-CORE | 3 | 40 | tools.madden_pilot.jobs, tools.madden_pilot.screens, tools.madden_pilot.navigate |

### A.3 Franchise engines (117 files, 2037 collected tests, 33,280 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_gm_trade_engine.py` | ACTIVE-CORE | 118 | 2152 | engines.gm_trade_engine, engines.gm_talks, engines.trade_value, engines.gm_direction (+5) |
| `tests/test_nfl_mirror_injuries.py` | ACTIVE-CORE | 55 | 269 | engines.nfl_mirror.injuries, engines.nfl_mirror.depth, engines.depth_chart_engine, engines.nfl_mirror.real_state |
| `tests/test_transactions_engine.py` | ACTIVE-CORE | 54 | 1274 | engines.transactions_engine, engines.trade_value, engines.gm_direction, engines.contracts_engine (+4) |
| `tests/test_gm_talks.py` | ACTIVE-CORE | 52 | 1049 | engines.gm_talks, engines.gm_writer, engines.gm_negotiation, engines.gm_trade_engine |
| `tests/test_coach_madden_profile.py` | ACTIVE-CORE | 49 | 286 | engines.coach_madden_profile |
| `tests/test_staff_contracts_run.py` | ACTIVE-CORE | 44 | 597 | engines.staff_contracts_run, engines.gm_rollover, engines.coach_hot_seat, engines.staff_contracts_engine |
| `tests/test_gm_negotiation.py` | ACTIVE-CORE | 42 | 785 | engines.gm_negotiation, engines.gm_talks, engines.front_office, engines.gm_rationale (+2) |
| `tests/test_free_agency_engine.py` | ACTIVE-CORE | 39 | 658 | engines.free_agency_engine, engines.trade_value, engines.contracts_engine, engines.report_card_engine (+1) |
| `tests/test_nfl_mirror_real_state.py` | ACTIVE-CORE | 37 | 234 | engines.nfl_mirror.real_state, engines.nfl_mirror.fetch |
| `tests/test_contracts_engine.py` | ACTIVE-CORE | 33 | 274 | engines.contracts_engine |
| `tests/test_gm_writer.py` | ACTIVE-CORE | 33 | 344 | engines.gm_writer, engines.spoken, engines.gm_talks |
| `tests/test_retirement_policy.py` | ACTIVE-CORE | 33 | 700 | engines.retirement_policy, personality.features, tools.retirement_replay |
| `tests/test_advanced_metrics.py` | ACTIVE-CORE | 32 | 739 | engines.advanced_metrics |
| `tests/test_compensatory_picks_engine.py` | ACTIVE-CORE | 32 | 227 | engines.compensatory_picks_engine |
| `tests/test_depth_chart_engine.py` | ACTIVE-CORE | 32 | 534 | engines.depth_chart_engine |
| `tests/test_draft_class_store.py` | ACTIVE-CORE | 32 | 468 | tools.draft_class_store, pipeline.load_save |
| `tests/test_free_agency_resolution.py` | ACTIVE-CORE | 30 | 2522 | server.api, server.inbox_api, pipeline.load_save, engines.inbox.store (+7) |
| `tests/test_gm_rollover.py` | ACTIVE-CORE | 29 | 514 | engines.gm_rollover, engines.gm_voices, engines.fo_standing, engines.gm_personas (+6) |
| `tests/test_nfl_mirror_staff.py` | ACTIVE-CORE | 28 | 673 | engines.nfl_mirror.staff, engines.coach_save_sync |
| `tests/test_trade_value.py` | ACTIVE-CORE | 28 | 361 | engines.trade_value, engines.cap_history, engines.contracts_engine |
| `tests/test_scouting_interviews.py` | ACTIVE-CORE | 26 | 560 | engines.scouting_interviews, engines.scouting_value |
| `tests/test_nfl_mirror_store.py` | ACTIVE-CORE | 25 | 275 | engines.nfl_mirror.store |
| `tests/test_report_card_engine.py` | ACTIVE-CORE | 24 | 207 | engines.report_card_engine |
| `tests/test_gm_rationale.py` | ACTIVE-CORE | 23 | 273 | engines.gm_rationale, engines.gm_talks, engines.gm_trade_engine |
| `tests/test_nfl_mirror_create.py` | ACTIVE-CORE | 23 | 331 | engines.nfl_mirror.create, engines.nfl_mirror.ea_ratings, engines.nfl_mirror.real_state |
| `tests/test_career_decision_state.py` | ACTIVE-CORE | 22 | 182 | engines.career_decision_state |
| `tests/test_commentary_names.py` | ACTIVE-CORE | 22 | 401 | pipeline.commentary_names, server.api, server.napper_api |
| `tests/test_retirement_store.py` | ACTIVE-CORE | 22 | 504 | engines.retirement_store, engines.retirement_policy, engines.career_decision_state |
| `tests/test_napper_waiver_engine.py` | ACTIVE-CORE | 21 | 185 | engines.napper_waiver_engine |
| `tests/test_nfl_history_cli.py` | ACTIVE-CORE | 21 | 118 | engines.nfl_history.check, engines.nfl_history.store, engines.nfl_history.__main__ |
| `tests/test_retirement_edits.py` | ACTIVE-CORE | 21 | 409 | pipeline.retirement_edits, pipeline.league_office |
| `tests/test_retirement_window.py` | ACTIVE-CORE | 21 | 218 | pipeline.retirement_window, pipeline.retirement_edits |
| `tests/test_staff_contracts.py` | ACTIVE-CORE | 21 | 210 | engines.report_card_engine, engines.staff_contracts_engine |
| `tests/test_gm_trade_shapes.py` | ACTIVE-CORE | 20 | 295 | engines.gm_trade_engine |
| `tests/test_gm_voices.py` | ACTIVE-CORE | 20 | 172 | engines.gm_voices |
| `tests/test_retirement_context.py` | ACTIVE-CORE | 20 | 161 | engines.retirement_context, engines.retirement_policy |
| `tests/test_scouting_reports.py` | ACTIVE-CORE | 20 | 387 | engines.scouting_reports, engines.scout_voice, engines.scouting_read |
| `tests/test_excitement_projection.py` | ACTIVE-CORE | 19 | 199 | engines.excitement_projection, engines.gotw_engine |
| `tests/test_nfl_history_link.py` | ACTIVE-CORE | 19 | 211 | engines.nfl_history.link |
| `tests/test_coaching_carousel_db.py` | ACTIVE-CORE | 18 | 453 | engines.coaching_carousel, pipeline.load_save, engines.coach_hot_seat, engines.coach_save_sync (+2) |
| `tests/test_draft_class_shape.py` | ACTIVE-CORE | 18 | 367 | engines.draft_class_shape, engines.trade_value, tools.draft_class_fit, engines.scouting_value |
| `tests/test_gm_personas.py` | ACTIVE-CORE | 18 | 221 | engines.gm_personas, engines.gm_llm, engines.gm_voices |
| `tests/test_nfl_history_store.py` | ACTIVE-CORE | 18 | 250 | engines.nfl_history.store, engines.nfl_history.read |
| `tests/test_retirement_modifiers.py` | ACTIVE-CORE | 18 | 149 | engines.retirement_policy, engines.retirement_context |
| `tests/test_scouting_engine.py` | ACTIVE-CORE | 18 | 269 | engines.scouting_engine, engines.scouting_read, engines.scouting_value, engines.scouting_boards (+2) |
| `tests/test_coach_save_sync.py` | ACTIVE-CORE | 17 | 487 | engines.coach_save_sync |
| `tests/test_godfather_gates.py` | ACTIVE-CORE | 17 | 449 | engines.gm_voices, engines.gm_rollover, engines.owner_context, engines.coaching_carousel |
| `tests/test_position_tryouts.py` | ACTIVE-CORE | 17 | 297 | engines.position_tryouts, engines.ovr_weights, engines.scouting_value |
| `tests/test_scouting_v210_wiring.py` | ACTIVE-CORE | 17 | 409 | engines.scouting_boards, engines.scouting_engine, engines.scouting_events, pipeline.weekly_engines (+2) |
| `tests/test_draft_round_trades.py` | ACTIVE-CORE | 16 | 163 | engines.draft_room, engines.gm_rationale, engines.gm_trade_engine |
| `tests/test_p5_shadow_migration.py` | ACTIVE-CORE | 16 | 270 | db/migrations/2027_02_31_p5_shadow_observability.sql |
| `tests/test_compensatory_picks_run.py` | ACTIVE-CORE | 15 | 412 | engines.compensatory_picks_run, engines.contracts_engine, engines.compensatory_picks_engine |
| `tests/test_coordinators.py` | SUSPECT-PAST | 15 | 363 | db.db_handler, engines.coach_profile, engines.coordinator_seeder |
| `tests/test_game_script_engine.py` | ACTIVE-CORE | 15 | 193 | engines.game_script_engine |
| `tests/test_owner_tree_shadow_persistence.py` | ACTIVE-CORE | 15 | 580 | engines.gm_rollover, engines.owner_policy, engines.owner_context, engines.coach_hot_seat (+4) |
| `tests/test_player_and_playoff_metrics.py` | ACTIVE-CORE | 15 | 117 | engines.nfl_history.read, engines.playoff_clout_engine, engines.player_popularity_engine |
| `tests/test_coty_engine.py` | ACTIVE-CORE | 14 | 158 | engines.coty_engine |
| `tests/test_front_office.py` | ACTIVE-CORE | 14 | 247 | engines.front_office |
| `tests/test_gm_direction.py` | ACTIVE-CORE | 14 | 215 | engines.gm_direction |
| `tests/test_report_card_run.py` | ACTIVE-CORE | 14 | 245 | engines.report_card_run, engines.owner_policy, engines.report_card_engine, engines.staff_contracts_engine |
| `tests/test_dev_quality.py` | ACTIVE-CORE | 13 | 128 | engines.dev_quality |
| `tests/test_draft_room.py` | ACTIVE-CORE | 13 | 180 | engines.draft_room, engines.draft_order, engines.gm_trade_engine, engines.tuning.decision_compare |
| `tests/test_fantasy_league_sim.py` | ACTIVE-CORE | 13 | 197 | engines.fantasy_league_sim |
| `tests/test_season_ledger.py` | ACTIVE-CORE | 13 | 117 | engines.season_ledger |
| `tests/test_team_vision.py` | ACTIVE-CORE | 13 | 192 | engines.team_vision, engines.gm_direction |
| `tests/test_carousel_appeal_enhanced.py` | ACTIVE-CORE | 12 | 151 | engines.gm_rollover, engines.coaching_carousel, engines.staff_contracts_engine |
| `tests/test_clutch_engine.py` | ACTIVE-CORE | 12 | 136 | engines.clutch_engine, engines.game_script_engine |
| `tests/test_prospect_ids.py` | ACTIVE-CORE | 12 | 155 | engines.prospect_ids |
| `tests/test_season_archive.py` | ACTIVE-CORE | 12 | 168 | engines.season_archive |
| `tests/test_career_milestones.py` | ACTIVE-CORE | 11 | 127 | engines.career_milestones, engines.nfl_history.read |
| `tests/test_compensatory_draft_flow.py` | ACTIVE-CORE | 11 | 152 | engines.trade_value, engines.contracts_engine |
| `tests/test_mock_draft_engine.py` | ACTIVE-CORE | 11 | 166 | engines.mock_draft_engine, pipeline.ingest_prospects |
| `tests/test_scouting_value.py` | ACTIVE-CORE | 11 | 94 | engines.scouting_value, engines.scouting_engine |
| `tests/test_draft_board_posts.py` | ACTIVE-CORE | 10 | 100 | newsroom.social_desk, newsroom.social_writer |
| `tests/test_fo_standing.py` | ACTIVE-CORE | 10 | 93 | engines.fo_standing, newsroom.db_tools, engines.fo_quality, engines.dev_quality (+2) |
| `tests/test_nfl_history_awards.py` | ACTIVE-CORE | 10 | 146 | engines.nfl_history.awards, engines.player_popularity_engine |
| `tests/test_draft_board.py` | ACTIVE-CORE | 9 | 105 | pipeline.draft_board, pipeline.ingest_prospects |
| `tests/test_fo_quality.py` | ACTIVE-CORE | 9 | 70 | engines.fo_quality |
| `tests/test_game_credit.py` | ACTIVE-CORE | 9 | 90 | engines.game_credit_engine |
| `tests/test_mock_draft_tools.py` | ACTIVE-CORE | 9 | 148 | newsroom.db_tools, pipeline.draft_board, engines.mock_draft_engine, newsroom.swarm_dispatcher (+1) |
| `tests/test_napper_engines.py` | ACTIVE-CORE | 9 | 439 | engines.napper_seeder, engines.napper_chat_engine, engines.napper_trade_engine |
| `tests/test_napper_lineup_engine.py` | ACTIVE-CORE | 9 | 101 | engines.napper_lineup_engine |
| `tests/test_owner_policy.py` | ACTIVE-CORE | 9 | 169 | engines.owner_policy, engines.agent_loops.base, engines.transactions_engine |
| `tests/test_prospect_ratings.py` | ACTIVE-CORE | 9 | 146 | pipeline.prospect_ratings, pipeline.load_save, engines.prospect_ids, engines.scouting_value |
| `tests/test_scout_directors.py` | ACTIVE-CORE | 9 | 166 | engines.scout_directors, engines.scout_voice |
| `tests/test_scouting_calibration.py` | ACTIVE-CORE | 9 | 101 | engines.scouting_boards |
| `tests/test_college_conferences.py` | ACTIVE-CORE | 8 | 102 | tools.college_conferences, engines.scouting_value |
| `tests/test_colleges.py` | ACTIVE-CORE | 8 | 82 | pipeline.colleges |
| `tests/test_draft_comp_integration.py` | ACTIVE-CORE | 8 | 420 | engines.draft_room, engines.draft_order, pipeline.league_office, engines.contracts_engine |
| `tests/test_draft_order.py` | ACTIVE-CORE | 8 | 109 | engines.draft_order |
| `tests/test_fantasy_projections.py` | ACTIVE-CORE | 8 | 207 | engines.fantasy_league_sim, engines.fantasy_projection_engine |
| `tests/test_free_agency_report_card.py` | ACTIVE-CORE | 8 | 118 | engines.trade_value, engines.free_agency_engine, newsroom.report_card_article |
| `tests/test_napper_weekly.py` | ACTIVE-CORE | 8 | 99 | engines.napper_weekly, engines.napper_trade_engine |
| `tests/test_scout_director_wiring.py` | ACTIVE-CORE | 8 | 122 | engines.scout_directors, engines.scouting_boards, engines.scouting_engine, engines.scouting_reports |
| `tests/test_scouting_tryouts.py` | ACTIVE-CORE | 8 | 341 | pipeline.scouting_tryouts, engines.scouting_value, engines.scouting_events |
| `tests/test_cap_history.py` | ACTIVE-CORE | 7 | 65 | engines.cap_history, engines.contracts_engine |
| `tests/test_gm_record.py` | ACTIVE-CORE | 7 | 60 | engines.gm_record, newsroom.swarm_dispatcher |
| `tests/test_jc2a_eligibility.py` | ACTIVE-CORE | 7 | 108 | engines.coaching_carousel, engines.compensatory_picks_engine |
| `tests/test_scouting_narrative.py` | ACTIVE-CORE | 7 | 83 | engines.scouting_narrative, engines.scouting_value, engines.scouting_engine |
| `tests/test_game_stat_generator.py` | ACTIVE-CORE | 6 | 61 | engines.game_stat_generator |
| `tests/test_nfl_history_coach_baseline.py` | ACTIVE-CORE | 6 | 68 | engines.nfl_history.coach_baseline |
| `tests/test_team_box_estimator.py` | ACTIVE-CORE | 6 | 114 | engines.team_box_estimator |
| `tests/test_tendency_engine.py` | ACTIVE-CORE | 6 | 61 | engines.tendency_engine |
| `tests/test_twi_draft_credit.py` | ACTIVE-CORE | 6 | 64 | engines.twi_engine |
| `tests/test_coaching_tree_facts.py` | ACTIVE-CORE | 5 | 79 | engines.coaching_tree_facts |
| `tests/test_napper_playoffs.py` | ACTIVE-CORE | 5 | 60 | engines.napper_playoffs |
| `tests/test_nfl_mirror_trades.py` | ACTIVE-CORE | 5 | 60 | engines.nfl_mirror.trades, engines.nfl_mirror.real_state |
| `tests/test_player_splits.py` | ACTIVE-CORE | 5 | 64 | engines.player_splits |
| `tests/test_contracts.py` | ACTIVE-CORE | 4 | 54 | pipeline.contracts |
| `tests/test_matchup_edges.py` | ACTIVE-CORE | 4 | 50 | engines.matchup_edges |
| `tests/test_napper_trade_refill.py` | ACTIVE-CORE | 4 | 94 | engines.napper_lineup_engine |
| `tests/test_scouting_feedback.py` | ACTIVE-CORE | 4 | 81 | engines.draft_room, engines.fo_quality, engines.scouting_engine, pipeline.weekly_engines |
| `tests/test_player_career_ratings.py` | ACTIVE-CORE | 3 | 29 | newsroom.db_tools |
| `tests/test_scout_directors_e2e_pg.py` | ACTIVE-CORE | 3 | 176 | engines.gm_llm, pipeline.load_save, engines.prospect_ids, personality.lifecycle (+5) |
| `tests/test_team_efficiency.py` | ACTIVE-CORE | 3 | 37 | engines.team_efficiency_engine |
| `tests/test_injuries.py` | ACTIVE-CORE | 2 | 64 | engines.fantasy_projection_engine |
| `tests/test_market_constants.py` | ACTIVE-CORE | 2 | 39 | engines.market_constants |

### A.4 Personality, inbox & relationships (76 files, 1613 collected tests, 24,556 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_personality_development.py` | ACTIVE-CORE | 59 | 325 | engines.personality_development, personality.core, engines.progression_policy |
| `tests/test_inbox_voice.py` | ACTIVE-CORE | 58 | 540 | engines.inbox.voice, engines.gm_llm, engines.spoken, engines.gm_writer (+5) |
| `tests/test_inbox_kinds_gm_talk.py` | ACTIVE-CORE | 57 | 818 | engines.inbox.kinds.gm_talk, engines.gm_talks, engines.inbox.store, engines.inbox.voice (+6) |
| `tests/test_relationship_producer_rules.py` | ACTIVE-CORE | 57 | 623 | engines.relationship_producers.rules, pipeline.league_office, personality.relationship_events, engines.relationship_producers.sources (+1) |
| `tests/test_personality_features.py` | ACTIVE-CORE | 55 | 1042 | personality.features, engines.retirement_policy, engines.player_trade_requests, engines.personality_contract_store |
| `tests/test_personality_contract_policy.py` | ACTIVE-CORE | 50 | 285 | engines.personality_contract_policy, personality.core, engines.free_agency_engine |
| `tests/test_coach_profiles.py` | ACTIVE-CORE | 47 | 360 | personality.coach_profiles, personality.core, newsroom.personas, personality.slider_inference (+1) |
| `tests/test_personality_lifecycle_store.py` | ACTIVE-CORE | 44 | 689 | personality.store, personality.lifecycle, personality.lifecycle_store, personality.core |
| `tests/test_relationship_events.py` | ACTIVE-CORE | 43 | 379 | personality.relationship_events |
| `tests/test_coach_hot_seat.py` | ACTIVE-CORE | 39 | 514 | engines.coach_hot_seat, engines.owner_context, engines.coaching_carousel, newsroom.offseason_service |
| `tests/test_relationships.py` | ACTIVE-CORE | 36 | 401 | newsroom.relationships |
| `tests/test_watch_save_personality_arrivals.py` | ACTIVE-CORE | 36 | 601 | pipeline.watch_save, personality.core, personality.lifecycle, pipeline.league_office (+1) |
| `tests/test_counterpart_memory.py` | ACTIVE-CORE | 34 | 727 | engines.counterpart_memory, newsroom.press_room, engines.gm_rationale, newsroom.press_facts (+1) |
| `tests/test_coaching_trees.py` | ACTIVE-CORE | 33 | 255 | personality.coaching_trees, personality.relationship_events |
| `tests/test_owner_wiring.py` | ACTIVE-CORE | 30 | 527 | engines.inbox.kinds.owner, engines.gm_rollover, engines.owner_policy, engines.owner_context (+7) |
| `tests/test_personality_staff_registry.py` | ACTIVE-CORE | 30 | 506 | personality.staff_registry, personality.lifecycle, engines.coaching_carousel, personality.coach_profiles (+3) |
| `tests/test_relationship_producer_store.py` | ACTIVE-CORE | 30 | 684 | personality.store, personality.core |
| `tests/test_agent_loops_wiring.py` | ACTIVE-CORE | 29 | 606 | engines.inbox.store, engines.inbox.voice, personality.features, engines.agent_loops.base (+8) |
| `tests/test_personality_inventory.py` | ACTIVE-CORE | 29 | 468 | tools.personality_inventory, personality.lifecycle, personality.lifecycle_store |
| `tests/test_relationship_producer_run.py` | ACTIVE-CORE | 27 | 860 | engines.relationship_producers.run, personality.core, personality.store, personality.staff_registry (+5) |
| `tests/test_contract_policy_store.py` | ACTIVE-CORE | 26 | 329 | personality.features, engines.personality_contract_store, engines.personality_contract_policy |
| `tests/test_inbox_parse.py` | ACTIVE-CORE | 26 | 104 | engines.inbox.parse |
| `tests/test_personality_evolution.py` | ACTIVE-CORE | 26 | 316 | personality.evolution, personality.core, personality.evolution_rules |
| `tests/test_inbox_kinds_prospect_scout.py` | ACTIVE-CORE | 23 | 390 | engines.inbox.kinds.scout, engines.inbox.kinds.prospect, engines.prospect_ids, engines.inbox.registry (+2) |
| `tests/test_agent_loops_coach.py` | ACTIVE-CORE | 22 | 480 | engines.agent_loops.coach, personality.store, engines.agent_loops.base, engines.depth_chart_engine (+2) |
| `tests/test_agent_loops_promises_wiring.py` | ACTIVE-CORE | 22 | 374 | pipeline.watch_save, engines.agent_loops.base, engines.agent_loops.coach, engines.agent_loops.watcher (+1) |
| `tests/test_focus_run.py` | ACTIVE-CORE | 22 | 424 | personality.focus, personality.focus_run, personality.focus_facts, personality.focus_store |
| `tests/test_inbox_kinds_reporter.py` | ACTIVE-CORE | 22 | 326 | engines.inbox.kinds.reporter, engines.inbox.scan, engines.inbox.store, engines.inbox.voice (+1) |
| `tests/test_inbox_kinds_role_talk.py` | ACTIVE-CORE | 22 | 339 | engines.inbox.kinds.role_talk, engines.inbox.store, engines.inbox.actors, engines.inbox.registry |
| `tests/test_personality_coaching.py` | ACTIVE-CORE | 20 | 141 | engines.personality_coaching |
| `tests/test_coach_profile.py` | ACTIVE-CORE | 19 | 207 | engines.coach_profile |
| `tests/test_inbox_kinds_vision.py` | ACTIVE-CORE | 19 | 237 | engines.inbox.kinds.vision, engines.inbox.scan, engines.inbox.store, engines.team_vision (+2) |
| `tests/test_personality_lifecycle.py` | ACTIVE-CORE | 19 | 302 | personality.lifecycle, personality.core, engines.prospect_ids |
| `tests/test_owner_profiles.py` | ACTIVE-CORE | 18 | 339 | personality.owner_profiles, personality.core, newsroom.personas, engines.owner_context (+3) |
| `tests/test_personality_core.py` | ACTIVE-CORE | 18 | 292 | personality.core |
| `tests/test_personality_development_integration.py` | ACTIVE-CORE | 18 | 329 | engines.personality_development, personality.store, engines.progression, engines.progression_state (+3) |
| `tests/test_personality_evolution_development.py` | ACTIVE-CORE | 18 | 138 | personality.evolution, personality.evolution_development, pipeline.watch_save |
| `tests/test_personality_staff_lifecycle.py` | ACTIVE-CORE | 18 | 423 | personality.lifecycle, personality.store, pipeline.load_save, engines.gm_rollover (+5) |
| `tests/test_inbox_appraisal.py` | ACTIVE-CORE | 17 | 209 | engines.inbox.appraisal, engines.inbox.store |
| `tests/test_reactions.py` | ACTIVE-CORE | 17 | 275 | personality.reactions, personality.core, personality.relationship_events |
| `tests/test_focus.py` | ACTIVE-CORE | 16 | 185 | personality.focus |
| `tests/test_relationship_store.py` | ACTIVE-CORE | 16 | 421 | personality.store, personality.relationship_store, personality.core, personality.relationship_events |
| `tests/test_slider_inference.py` | ACTIVE-CORE | 16 | 159 | personality.slider_inference, personality.core |
| `tests/test_agent_loops_base.py` | ACTIVE-CORE | 15 | 221 | engines.agent_loops.base |
| `tests/test_coach_profile_review.py` | ACTIVE-CORE | 15 | 228 | tools.coach_profile_review, personality.coach_profiles |
| `tests/test_personality_core_store.py` | ACTIVE-CORE | 15 | 295 | personality.core, personality.store, newsroom.personas |
| `tests/test_personality_depth_integration.py` | ACTIVE-CORE | 15 | 138 | engines.depth_chart_engine, engines.personality_coaching, engines.personality_development |
| `tests/test_personality_draft_lifecycle.py` | ACTIVE-CORE | 15 | 262 | personality.store, pipeline.load_save, engines.prospect_ids, pipeline.draft_board (+2) |
| `tests/test_inbox_kinds_press.py` | ACTIVE-CORE | 14 | 203 | engines.inbox.kinds.press, engines.inbox.scan, engines.inbox.store, engines.inbox.voice (+2) |
| `tests/test_personality_lifecycle_arrivals.py` | ACTIVE-CORE | 14 | 221 | personality.lifecycle, personality.core, engines.prospect_ids |
| `tests/test_relationship_preview.py` | ACTIVE-CORE | 14 | 205 | personality.relationship_preview, personality.core, personality.relationships, personality.relationship_events |
| `tests/test_personality_cli.py` | ACTIVE-CORE | 13 | 206 | personality.core, personality.store, personality.__main__ |
| `tests/test_agent_loops_statements.py` | ACTIVE-CORE | 12 | 180 | newsroom.social_desk, newsroom.social_writer, newsroom.social_publish, engines.agent_loops.player |
| `tests/test_inbox_actors.py` | ACTIVE-CORE | 12 | 112 | engines.inbox.actors, db.franchises, engines.inbox.registry |
| `tests/test_inbox_scan.py` | ACTIVE-CORE | 12 | 198 | engines.inbox.scan, engines.inbox.store, engines.inbox.actors, engines.inbox.registry |
| `tests/test_personality_evolution_run.py` | ACTIVE-CORE | 12 | 364 | personality.evolution, personality.evolution_run, personality.core, personality.evolution_facts |
| `tests/test_personality_evolution_wiring.py` | DUPLICATE-OVER-TESTED | 12 | 178 | personality.evolution, newsroom.personas, pipeline.watch_save, personality.coach_profiles |
| `tests/test_watch_save_shadow_summaries.py` | ACTIVE-CORE | 12 | 317 | pipeline.watch_save, personality.shadow_summary |
| `tests/test_personality_evolution_store.py` | ACTIVE-CORE | 11 | 360 | personality.evolution_store, personality.core, personality.evolution_run |
| `tests/test_personality_inventory_arrivals.py` | ACTIVE-CORE | 11 | 243 | tools.personality_inventory, personality.lifecycle |
| `tests/test_contract_policy_context.py` | ACTIVE-CORE | 10 | 155 | personality.core, newsroom.personas, personality.store, engines.career_earnings (+3) |
| `tests/test_focus_refresh_wiring.py` | DUPLICATE-OVER-TESTED | 10 | 167 | pipeline.watch_save, personality.focus_run |
| `tests/test_agent_loops_player.py` | ACTIVE-CORE | 9 | 182 | engines.agent_loops.player, engines.trade_value, engines.agent_loops.base, engines.free_agency_engine |
| `tests/test_inbox_store.py` | ACTIVE-CORE | 9 | 302 | engines.inbox.store, engines.inbox.actors |
| `tests/test_coaching_tree_hiring.py` | ACTIVE-CORE | 8 | 115 | engines.coaching_tree_hiring, personality.features, engines.coaching_carousel, personality.coaching_trees |
| `tests/test_personality_development_inputs.py` | ACTIVE-CORE | 8 | 128 | engines.personality_development_inputs, personality.core, newsroom.personas, personality.store |
| `tests/test_builder_118_fixes.py` | ACTIVE-CORE | 7 | 230 | personality.features, pipeline.league_office, engines.tuning.season_loop, engines.transactions_engine |
| `tests/test_contract_policy_report.py` | ACTIVE-CORE | 7 | 66 | tools.personality_contract_policy_report |
| `tests/test_focus_store.py` | ACTIVE-CORE | 7 | 198 | personality.focus_store |
| `tests/test_personality_lifecycle_review.py` | ACTIVE-CORE | 7 | 68 | personality.lifecycle |
| `tests/test_inbox_registry.py` | ACTIVE-CORE | 6 | 103 | engines.inbox.registry, engines.inbox.actors |
| `tests/test_personality_bind_players_pg.py` | ACTIVE-CORE | 5 | 300 | personality.store, personality.lifecycle, personality.lifecycle_store, tools.personality_inventory |
| `tests/test_coaching_tree_review.py` | ACTIVE-CORE | 4 | 75 | tools.coaching_tree_review, personality.coaching_trees |
| `tests/test_inbox_kinds_league_office.py` | ACTIVE-CORE | 3 | 93 | engines.inbox.kinds.league_office, engines.inbox.store, engines.inbox.voice, engines.inbox.actors (+1) |
| `tests/test_personality_arrivals_pg.py` | ACTIVE-CORE | 3 | 307 | personality.store, pipeline.watch_save, personality.lifecycle, personality.lifecycle_store |
| `tests/test_personality_universe_drain.py` | ACTIVE-CORE | 3 | 187 | personality.store, personality.lifecycle, personality.lifecycle_store, engines.relationship_producers.run (+2) |

### A.5 Newsroom, press & social (54 files, 1343 collected tests, 23,007 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_press_facts.py` | ACTIVE-CORE | 136 | 2650 | newsroom.press_facts, engines.counterpart_memory |
| `tests/test_press_agents.py` | ACTIVE-CORE | 87 | 1395 | newsroom.press_agents, engines.spoken, personality.core, newsroom.press_facts (+1) |
| `tests/test_social_desk.py` | ACTIVE-CORE | 74 | 1185 | newsroom.social_desk, engines.rookie_rule, newsroom.social_writer |
| `tests/test_llm_provider_go.py` | ACTIVE-CORE | 63 | 763 | engines.llm_provider, engines.gm_llm |
| `tests/test_openai_tool_loop.py` | ACTIVE-CORE | 63 | 1301 | newsroom.tool_loop.schema, newsroom.tool_loop.openai_loop, newsroom.tool_loop.go_allowance |
| `tests/test_fact_gate.py` | ACTIVE-CORE | 53 | 792 | newsroom.fact_gate |
| `tests/test_social_publish.py` | ACTIVE-CORE | 47 | 742 | newsroom.social_publish, newsroom.social_desk, newsroom.social_writer |
| `tests/test_weekly_run.py` | ACTIVE-CORE | 46 | 575 | newsroom.weekly_run, engines.llm_provider, newsroom.article_jobs, newsroom.model_default |
| `tests/test_press_room.py` | ACTIVE-CORE | 42 | 1248 | newsroom.press_room, personality.core, personality.store, newsroom.run_context (+4) |
| `tests/test_media_guard.py` | ACTIVE-CORE | 41 | 855 | newsroom.media_guard, newsroom.fact_gate, newsroom.weekly_run, pipeline.watch_save (+7) |
| `tests/test_social_writer.py` | ACTIVE-CORE | 38 | 401 | newsroom.social_writer, newsroom.personas, newsroom.social_publish |
| `tests/test_slot_targets.py` | ACTIVE-CORE | 37 | 396 | newsroom.slot_targets, newsroom.swarm_dispatcher |
| `tests/test_agent_memory.py` | ACTIVE-CORE | 34 | 531 | newsroom.agent_memory, engines.llm_provider |
| `tests/test_llm_provider.py` | ACTIVE-CORE | 34 | 580 | engines.llm_provider, db.llm_usage, engines.gm_llm, newsroom.agent_memory (+1) |
| `tests/test_swarm_fact_gate.py` | ACTIVE-CORE | 33 | 768 | newsroom.weekly_run |
| `tests/test_db_tools_dossier_facts.py` | ACTIVE-CORE | 32 | 483 | newsroom.db_tools, engines.rookie_rule, engines.records_engine |
| `tests/test_roster_moves.py` | ACTIVE-CORE | 31 | 266 | newsroom.roster_moves |
| `tests/test_newsroom_trades.py` | ACTIVE-CORE | 28 | 408 | newsroom.db_tools, newsroom.social_desk, newsroom.roster_moves, newsroom.social_writer (+2) |
| `tests/test_personas.py` | ACTIVE-CORE | 27 | 279 | newsroom.personas, newsroom.social_writer |
| `tests/test_p5_11_shadow_observability.py` | ACTIVE-CORE | 25 | 642 | newsroom.all_pro, pipeline.load_save, newsroom.award_ballots, engines.scouting_boards (+3) |
| `tests/test_press_wiring.py` | ACTIVE-CORE | 25 | 446 | server.api, pipeline.mod_packs, newsroom.press_room, newsroom.weekly_run (+5) |
| `tests/test_press_cast.py` | ACTIVE-CORE | 23 | 378 | newsroom.press_cast |
| `tests/test_award_rookie_rule.py` | ACTIVE-CORE | 21 | 384 | engines.rookie_rule, newsroom.db_tools, engines.award_candidates |
| `tests/test_social_writer_go.py` | ACTIVE-CORE | 21 | 317 | newsroom.social_writer, newsroom.social_publish, tools.social_model_compare, newsroom.tool_loop.go_transport |
| `tests/test_go_transport.py` | ACTIVE-CORE | 20 | 368 | newsroom.tool_loop.go_transport, db.llm_usage, tools.go_usage, newsroom.tool_loop.go_allowance |
| `tests/test_award_ballots.py` | ACTIVE-CORE | 19 | 386 | newsroom.award_ballots, newsroom.all_pro, newsroom.award_winners, engines.award_candidates |
| `tests/test_llm_config.py` | ACTIVE-CORE | 18 | 263 | engines.llm_config, engines.gm_llm, engines.llm_provider, newsroom.agent_memory (+1) |
| `tests/test_db_tools_award_race.py` | ACTIVE-CORE | 17 | 193 | newsroom.db_tools |
| `tests/test_spoken.py` | ACTIVE-CORE | 17 | 80 | engines.spoken |
| `tests/test_playoff_overrides.py` | ACTIVE-CORE | 15 | 107 | newsroom.playoff_overrides |
| `tests/test_weekly_run_social.py` | ACTIVE-CORE | 14 | 217 | newsroom.weekly_run, newsroom.social_publish, newsroom.swarm_dispatcher |
| `tests/test_league_memory.py` | ACTIVE-CORE | 13 | 402 | newsroom.league_memory, newsroom.db_tools, newsroom.run_context, engines.records_engine |
| `tests/test_award_winners.py` | ACTIVE-CORE | 12 | 245 | newsroom.award_winners |
| `tests/test_article_jobs.py` | ACTIVE-CORE | 10 | 217 | newsroom.article_jobs |
| `tests/test_all_pro.py` | ACTIVE-CORE | 9 | 255 | newsroom.all_pro |
| `tests/test_fantasy_desk.py` | ACTIVE-CORE | 9 | 133 | newsroom.fantasy_desk, newsroom.swarm_dispatcher |
| `tests/test_press_archive_pg.py` | ACTIVE-CORE | 9 | 251 | server.press_api, newsroom.press_room |
| `tests/test_season_landscape.py` | ACTIVE-CORE | 9 | 106 | newsroom.season_landscape |
| `tests/test_fantasy_tools.py` | ACTIVE-CORE | 8 | 129 | newsroom.fantasy_tools, newsroom.run_context, newsroom.fantasy_desk, newsroom.swarm_dispatcher |
| `tests/test_local_portfolio.py` | ACTIVE-CORE | 8 | 48 | newsroom.local_portfolio |
| `tests/test_power_rankings.py` | ACTIVE-CORE | 8 | 73 | newsroom.power_rankings |
| `tests/test_swarm_feed_ids.py` | ACTIVE-CORE | 8 | 267 | newsroom.article_jobs, newsroom.swarm_dispatcher |
| `tests/test_entity_patterns.py` | ACTIVE-CORE | 7 | 56 | newsroom.entity_patterns |
| `tests/test_offseason_catalog.py` | ACTIVE-CORE | 7 | 229 | newsroom/config/article_types.json |
| `tests/test_swarm_capture.py` | ACTIVE-CORE | 7 | 177 | newsroom.weekly_run, newsroom.model_default, newsroom.swarm_dispatcher |
| `tests/test_newsroom_injuries.py` | ACTIVE-CORE | 6 | 206 | db.db_handler, newsroom.db_tools, newsroom.social_desk, newsroom.fantasy_desk (+3) |
| `tests/test_voter_article_alignment.py` | ACTIVE-CORE | 6 | 131 | newsroom.award_ballots, newsroom.award_winners, newsroom.swarm_dispatcher |
| `tests/test_nfl_history_writer_tools.py` | ACTIVE-CORE | 5 | 138 | newsroom.db_tools, engines.nfl_history.read, newsroom.swarm_dispatcher |
| `tests/test_run_context.py` | ACTIVE-CORE | 5 | 53 | newsroom.run_context |
| `tests/test_article_saving.py` | ACTIVE-CORE | 4 | 78 | newsroom.swarm_dispatcher |
| `tests/test_league_office_annual.py` | ACTIVE-CORE | 4 | 101 | pipeline.league_office, engines.report_card_run, engines.staff_contracts_run, newsroom.report_card_article (+2) |
| `tests/test_press_approve_pg.py` | ACTIVE-CORE | 4 | 242 | server.api, server.press_api, newsroom.press_room, newsroom.press_agents |
| `tests/test_defense_tools.py` | ACTIVE-CORE | 3 | 31 | newsroom.db_tools |
| `tests/test_llm_usage.py` | ACTIVE-CORE | 1 | 40 | db.llm_usage |

### A.6 Progression & tuning (39 files, 1028 collected tests, 21,103 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_decision_compare.py` | ACTIVE-CORE | 126 | 4126 | engines.tuning.decision_compare, pipeline.load_save, engines.tuning.decision_targets |
| `tests/test_tuning_loop.py` | ACTIVE-CORE | 104 | 1889 | engines.progression, engines.tuning.compare, tools.madden_pilot.win, tools.mod_builder.recipe (+6) |
| `tests/test_season_loop.py` | ACTIVE-CORE | 91 | 2028 | engines.tuning.season_loop, pipeline.watch_save, tools.madden_pilot.jobs, engines.tuning.decision_compare (+1) |
| `tests/test_tuning_ledger.py` | ACTIVE-CORE | 57 | 1475 | tools.tuning_ledger, engines.tuning.tuning_ledger, db.migrate, engines.draft_room (+11) |
| `tests/test_form_engine.py` | ACTIVE-CORE | 55 | 317 | engines.form_engine, engines.ovr_weights, engines.progression |
| `tests/test_progression_long.py` | ACTIVE-CORE | 49 | 1280 | engines.progression, engines.tuning.progression_long, engines.tuning.progression_fit, engines.tuning.long_progression_fit |
| `tests/test_feature_readers_owners.py` | ACTIVE-CORE | 47 | 738 | engines.tuning.feature_readers_owners, engines.gm_rollover |
| `tests/test_progression.py` | ACTIVE-CORE | 41 | 748 | engines.progression, engines.ovr_weights, engines.trade_value |
| `tests/test_nfl_history_nflverse.py` | ACTIVE-CORE | 34 | 276 | engines.nfl_history.nflverse, engines.nfl_history.fetch, engines.nfl_history.store, engines.nfl_history.teams |
| `tests/test_progression_report.py` | ACTIVE-CORE | 34 | 299 | engines.progression_report |
| `tests/test_feature_readers_core.py` | ACTIVE-CORE | 33 | 880 | engines.tuning.feature_readers_core, personality.lifecycle, personality.relationships, personality.shadow_summary (+2) |
| `tests/test_feature_readers_office.py` | ACTIVE-CORE | 33 | 633 | engines.tuning.feature_readers_office |
| `tests/test_feature_compare.py` | ACTIVE-CORE | 31 | 615 | engines.tuning.feature_compare, personality.features, personality.shadow_summary, engines.tuning.feature_readers_core (+1) |
| `tests/test_rotation_probe.py` | ACTIVE-CORE | 30 | 571 | engines.tuning.rotation_probe, engines.tuning.compare, tools.rotation_measure |
| `tests/test_decision_targets.py` | ACTIVE-CORE | 28 | 593 | engines.tuning.decision_targets |
| `tests/test_progression_save.py` | ACTIVE-CORE | 24 | 339 | engines.progression_save, engines.ovr_weights |
| `tests/test_progression_policy.py` | ACTIVE-CORE | 23 | 180 | engines.progression_policy |
| `tests/test_progression_checkpoint.py` | ACTIVE-CORE | 15 | 209 | engines.progression, engines.progression_checkpoint, engines.ovr_weights, pipeline.drift_check (+3) |
| `tests/test_progression_evidence.py` | ACTIVE-CORE | 15 | 134 | engines.progression_evidence |
| `tests/test_progression_state.py` | ACTIVE-CORE | 14 | 238 | engines.progression_state |
| `tests/test_progression_writer.py` | ACTIVE-CORE | 14 | 262 | newsroom.db_tools, newsroom.run_context, engines.progression_state |
| `tests/test_progression_inputs.py` | ACTIVE-CORE | 13 | 174 | engines.progression_inputs, engines.progression_evidence |
| `tests/test_tuning.py` | ACTIVE-CORE | 13 | 300 | pipeline.load_save, engines.tuning.compare, engines.tuning.targets |
| `tests/test_progression_parallel.py` | ACTIVE-CORE | 12 | 225 | engines.progression, engines.tuning.progression_parallel, engines.tuning.progression_fit |
| `tests/test_progression_shape.py` | ACTIVE-CORE | 12 | 442 | engines.progression, db.seed_clean_db, pipeline.load_save, engines.progression_save (+3) |
| `tests/test_ovr_weights.py` | ACTIVE-CORE | 11 | 137 | engines.ovr_weights |
| `tests/test_progression_fastpath.py` | ACTIVE-CORE | 11 | 207 | engines.progression, engines.dev_quality, engines.trade_value, engines.tuning.progression_fit |
| `tests/test_progression_offseason.py` | ACTIVE-CORE | 10 | 140 | engines.progression_offseason, engines.progression_state |
| `tests/test_builder_186_fixes.py` | ACTIVE-CORE | 8 | 170 | pipeline.league_office, engines.progression_state, engines.progression_checkpoint, engines.tuning.decision_compare |
| `tests/test_season_loop_features.py` | ACTIVE-CORE | 8 | 250 | engines.tuning.season_loop, engines.tuning.feature_compare |
| `tests/test_builder_190_fixes.py` | ACTIVE-CORE | 5 | 234 | engines.ovr_weights, engines.progression_state, engines.progression_checkpoint, engines.tuning.decision_compare |
| `tests/test_nflverse_sources.py` | ACTIVE-CORE | 5 | 86 | engines.tuning.nflverse_sources |
| `tests/test_progression_reporting_integration.py` | ACTIVE-CORE | 5 | 111 | engines.progression_report, engines.progression_state, engines.progression_offseason, engines.progression_checkpoint |
| `tests/test_progression_scenarios.py` | ACTIVE-CORE | 5 | 229 | engines.ovr_weights, engines.progression_state, engines.progression_policy, engines.progression_checkpoint |
| `tests/test_builder_119_fixes.py` | ACTIVE-CORE | 3 | 116 | pipeline.league_office, engines.tuning.season_loop |
| `tests/test_builder_192_fixes.py` | ACTIVE-CORE | 3 | 149 | engines.ovr_weights, engines.progression_state, engines.progression_checkpoint |
| `tests/test_builder_120_fixes.py` | ACTIVE-CORE | 2 | 141 | pipeline.league_office, engines.tuning.season_loop |
| `tests/test_builder_121_fixes.py` | ACTIVE-CORE | 2 | 65 | pipeline.league_office, engines.tuning.season_loop |
| `tests/test_builder_188_fixes.py` | ACTIVE-CORE | 2 | 97 | engines.ovr_weights, engines.progression_state, engines.progression_checkpoint |

### A.7 Headshots, portraits & likeness (20 files, 559 collected tests, 10,231 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_likeness.py` | ACTIVE-CORE | 151 | 1192 | tools.likeness, headshots.style, headshots.likeness_hair |
| `tests/test_facescan_build.py` | ACTIVE-CORE | 57 | 1759 | tools.facescan_build, headshots.facescan.match, headshots.facescan.cohort, headshots.facescan.manifest (+1) |
| `tests/test_local_headshot.py` | ACTIVE-CORE | 44 | 770 | headshots.local.cli, headshots.local.donors, headshots.local.adapter, headshots.make_headshot (+4) |
| `tests/test_portrait_store.py` | ACTIVE-CORE | 40 | 647 | headshots.portraits.store, tools.portrait_sources, headshots.portraits.normalize |
| `tests/test_facescan_match.py` | ACTIVE-CORE | 37 | 858 | headshots.facescan.match, headshots.facescan.base_heads |
| `tests/test_facescan_base_heads.py` | ACTIVE-CORE | 30 | 628 | headshots.facescan.base_heads, tools.facescan_build |
| `tests/test_portrait_passes.py` | ACTIVE-CORE | 29 | 415 | headshots.portraits.passes, headshots.portraits.store, headshots.portraits.prompts |
| `tests/test_portrait_converter.py` | ACTIVE-CORE | 23 | 430 | headshots.portrait_converter.cli |
| `tests/test_facescan_preview.py` | ACTIVE-CORE | 21 | 815 | headshots.facescan.preview, tools.facescan_build, headshots.facescan.manifest, headshots.facescan.blender_render |
| `tests/test_browser_backend.py` | ACTIVE-CORE | 19 | 383 | headshots.local.backends |
| `tests/test_coach_headshots.py` | ACTIVE-CORE | 18 | 313 | headshots.coach_headshots, headshots.local.donors, headshots.local.backends, tools.build_coach_donor_library (+1) |
| `tests/test_facescan_project.py` | ACTIVE-CORE | 14 | 238 | headshots.facescan.project |
| `tests/test_facescan_check_crop.py` | ACTIVE-CORE | 13 | 329 | tools.facescan_build, headshots.facescan.ingame |
| `tests/test_facescan_landmarks.py` | ACTIVE-CORE | 13 | 203 | headshots.facescan.landmarks |
| `tests/test_portrait_review.py` | ACTIVE-CORE | 13 | 219 | headshots.portraits.review, headshots.portraits.store |
| `tests/test_portrait_install.py` | ACTIVE-CORE | 12 | 255 | headshots.portraits.install, headshots.portraits.store, headshots.portrait_converter.dds |
| `tests/test_facescan_warp.py` | ACTIVE-CORE | 8 | 357 | headshots.facescan.warp, headshots.facescan.compose |
| `tests/test_portrait_pack.py` | ACTIVE-CORE | 8 | 216 | tools.portrait_pack, tools.mod_builder.recipe, headshots.portrait_converter.dds, headshots.portrait_converter.converter |
| `tests/test_facescan_calibrate.py` | ACTIVE-CORE | 5 | 72 | headshots.facescan.calibrate, headshots.facescan.match |
| `tests/test_rookie_headshots.py` | ACTIVE-CORE | 4 | 132 | headshots.rookie_headshots |

### A.8 Server APIs & UI (31 files, 565 collected tests, 10,706 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_franchise_api.py` | ACTIVE-CORE | 66 | 1177 | server.franchise_api, engines.contracts_engine, engines.depth_chart_engine, engines.personality_contract_policy |
| `tests/test_personas_db.py` | ACTIVE-CORE | 45 | 732 | newsroom.personas, personality.core, server.debug_api, personality.store (+2) |
| `tests/test_history_api.py` | ACTIVE-CORE | 41 | 507 | server.history_api, newsroom.db_tools, newsroom.social_desk, engines.records_engine |
| `tests/test_personality_relationships.py` | ACTIVE-CORE | 37 | 369 | personality.relationships, server.personality_api, personality.relationship_events |
| `tests/test_offseason_service.py` | ACTIVE-CORE | 33 | 599 | newsroom.offseason_service, server.debug_api, newsroom.run_context, newsroom.offseason_run |
| `tests/test_inbox_api.py` | ACTIVE-CORE | 32 | 595 | server.inbox_api, engines.inbox.scan, engines.inbox.store, engines.inbox.voice (+3) |
| `tests/test_records_engine.py` | ACTIVE-CORE | 31 | 737 | engines.records_engine, db.db_handler, server.history_api |
| `tests/test_debug_api.py` | ACTIVE-CORE | 28 | 405 | server.debug_api, engines.draft_room, engines.front_office |
| `tests/test_personality_api.py` | ACTIVE-CORE | 27 | 424 | server.personality_api, personality.core, newsroom.personas |
| `tests/test_press_api.py` | ACTIVE-CORE | 25 | 473 | server.api, server.press_api, newsroom.press_room |
| `tests/test_press_archive_api.py` | ACTIVE-CORE | 18 | 322 | server.press_api, newsroom.press_room |
| `tests/test_inbox_kinds_contract.py` | ACTIVE-CORE | 17 | 267 | engines.inbox.kinds.contract, engines.inbox.store, engines.inbox.voice, engines.inbox.actors (+1) |
| `tests/test_napper_draft.py` | ACTIVE-CORE | 17 | 855 | server.api, engines.napper_seeder, engines.napper_draft_engine |
| `tests/test_front_office_api.py` | ACTIVE-CORE | 15 | 226 | server.api, server.front_office_api |
| `tests/test_staff_contracts_api.py` | ACTIVE-CORE | 15 | 249 | server.front_office_api |
| `tests/test_draft_api.py` | ACTIVE-CORE | 14 | 382 | server.draft_api, server.franchise_api, engines.college_stats |
| `tests/test_napper_api.py` | ACTIVE-CORE | 11 | 215 | server.api, server.napper_api, engines.napper_seeder, engines.napper_chat_engine (+1) |
| `tests/test_report_card_api.py` | ACTIVE-CORE | 10 | 138 | server.front_office_api, engines.report_card_engine |
| `tests/test_api_defense_stats.py` | ACTIVE-CORE | 9 | 155 | server.api |
| `tests/test_custom_commission.py` | ACTIVE-CORE | 9 | 193 | newsroom.custom_commission, server.api, pipeline.notify, newsroom.model_default |
| `tests/test_builder_183_fixes.py` | ACTIVE-CORE | 8 | 319 | pipeline.load_save, server.franchise_api, pipeline.league_office, engines.coach_save_sync (+1) |
| `tests/test_franchise_registry.py` | ACTIVE-CORE | 8 | 86 | db.franchises, engines.inbox.actors, server.franchise_api |
| `tests/test_napper_restart.py` | ACTIVE-CORE | 7 | 178 | server.napper_api, engines.napper_playoffs, engines.napper_draft_engine |
| `tests/test_search_and_player_stats.py` | ACTIVE-CORE | 7 | 79 | server.api |
| `tests/test_napper_e2e.py` | ACTIVE-CORE | 6 | 382 | server.api, server.napper_api, engines.napper_seeder |
| `tests/test_napper_stat_lines.py` | ACTIVE-CORE | 6 | 37 | server.napper_api |
| `tests/test_nfl_history_api.py` | ACTIVE-CORE | 6 | 138 | server.api, server.history_api, engines.nfl_history.read |
| `tests/test_social_api.py` | ACTIVE-CORE | 6 | 65 | server.social_api |
| `tests/test_facility_score_scale.py` | ACTIVE-CORE | 4 | 144 | server.franchise_api, engines.free_agency_engine, engines.report_card_engine, engines.transactions_engine (+1) |
| `tests/test_napper_injuries.py` | ACTIVE-CORE | 4 | 91 | engines.napper_injuries, server.napper_api |
| `tests/test_napper_draft_alignment.py` | ACTIVE-CORE | 3 | 167 | server.api, engines.napper_draft_engine |

### A.9 Agent, DB & test infrastructure (38 files, 854 collected tests, 16,189 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_agent_board_post.py` | INFRA/GUARD | 76 | 1452 | tools.agent_board_post, tools.mu_coord.store, tools.mu_coord.client, tools.mu_coord.render (+4) |
| `tests/test_spawn_agent.py` | INFRA/GUARD | 68 | 757 | tools/spawn_agent.sh |
| `tests/test_mu_coord_server.py` | INFRA/GUARD | 49 | 1142 | tools.mu_coord.server, tools.mu_coord.store, tools.mu_coord.client, tools.mu_coord.render (+2) |
| `tests/test_offseason_check.py` | INFRA/GUARD | 49 | 428 | pipeline.load_save, tools.offseason_check.e2e, tools.offseason_check.checks, tools.offseason_check.report (+4) |
| `tests/test_mu_coord_store.py` | INFRA/GUARD | 48 | 1335 | tools.mu_coord.store, tools.mu_coord.schema, tools.mu_coord.__main__, tools.mu_coord.migrate_board |
| `tests/test_agent_board_wake.py` | INFRA/GUARD | 42 | 810 | tools.agent_board_wake |
| `tests/test_writer_config.py` | INFRA/GUARD | 38 | 514 | newsroom/config + newsroom/swarm_dispatcher.py |
| `tests/test_migrate.py` | INFRA/GUARD | 36 | 523 | db.migrate |
| `tests/test_agent_board_rotate.py` | INFRA/GUARD | 34 | 470 | tools.agent_board_rotate, tools.agent_board_post |
| `tests/test_mu_coord_client.py` | INFRA/GUARD | 32 | 798 | tools.mu_coord.client, tools.mu_coord.store, tools.mu_coord.render, tools.mu_coord.schema (+1) |
| `tests/test_agy_batch.py` | INFRA/GUARD | 30 | 677 | tools/agy_batch.sh |
| `tests/test_context_check.py` | INFRA/GUARD | 30 | 608 | tools.context_check |
| `tests/test_go_usage.py` | INFRA/GUARD | 27 | 406 | tools.go_usage |
| `tests/test_commit_paths.py` | INFRA/GUARD | 25 | 531 | tools.commit_paths |
| `tests/test_agent_board_signoff.py` | INFRA/GUARD | 23 | 260 | tools.agent_board_signoff |
| `tests/test_musage.py` | INFRA/GUARD | 22 | 286 | tools/musage.py |
| `tests/test_antigravity_usage.py` | INFRA/GUARD | 20 | 319 | tools.antigravity_usage |
| `tests/test_agent_board_inbox.py` | INFRA/GUARD | 16 | 426 | tools.agent_board_inbox, tools.agent_board_wake, tools.agent_board_rotate |
| `tests/test_conftest_provisioning.py` | INFRA/GUARD | 16 | 318 | tests/conftest.py (integration DB provisioning) |
| `tests/test_mu_coord_mcp.py` | INFRA/GUARD | 15 | 622 | tools.mu_coord.mcp, tools.mu_coord.client, tools.mu_coord.render, tools.mu_coord.schema (+1) |
| `tests/test_mu_coord_render.py` | INFRA/GUARD | 15 | 375 | tools.mu_coord.render, tools.mu_coord.client, tools.agent_board_rotate |
| `tests/test_muse_session.py` | DUPLICATE-OVER-TESTED | 14 | 294 | tools/muse_session.sh |
| `tests/test_opencode_session.py` | DUPLICATE-OVER-TESTED | 14 | 265 | tools/opencode_session.sh |
| `tests/test_claude_account.py` | INFRA/GUARD | 12 | 127 | tools.claude_account |
| `tests/test_commit_audit.py` | INFRA/GUARD | 12 | 213 | tools.commit_audit |
| `tests/test_press_archive_ui.py` | INFRA/GUARD | 12 | 247 | Mu_Network/src (Press Room UI source guard) |
| `tests/test_seed_clean_db.py` | INFRA/GUARD | 12 | 122 | db.seed_clean_db |
| `tests/test_usage_check.py` | INFRA/GUARD | 11 | 114 | tools.usage_check, tools.usage_statusline |
| `tests/test_opencode_config.py` | INFRA/GUARD | 10 | 192 | .opencode/opencode.json, .opencode/agents/repo-qa.md |
| `tests/test_seed_verify.py` | INFRA/GUARD | 9 | 301 | tools.seed_verify, personality.features, personality.coach_profiles, personality.owner_profiles |
| `tests/test_agent_board_listen.py` | INFRA/GUARD | 8 | 252 | tools.mu_coord.store, tools.mu_coord.render |
| `tests/test_conftest_clone_pg.py` | INFRA/GUARD | 6 | 224 | tests/conftest.py (test-DB clone PG guards) |
| `tests/test_press_history_entry.py` | INFRA/GUARD | 6 | 101 | Mu_Network/src (Game Center box source guard) |
| `tests/test_ui_type_scale.py` | INFRA/GUARD | 6 | 399 | Mu_Network/src/index.css + TSX (UI source guard) |
| `tests/test_press_panel_note.py` | INFRA/GUARD | 5 | 90 | Mu_Network/src/PressConferencePanel.tsx |
| `tests/test_init_db_schema.py` | INFRA/GUARD | 3 | 55 | db/init_db.sql |
| `tests/test_tuning_probe_guard.py` | INFRA/GUARD | 2 | 41 | engines.tuning.supersim_loop |
| `tests/test_mu_sessions_plugin.py` | INFRA/GUARD | 1 | 95 | .opencode/plugins/mu-sessions/tui.js |

### A.10 Research, evaluation & auxiliary tools (37 files, 687 collected tests, 11,069 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_player_trade_requests.py` | ACTIVE-AUX | 53 | 550 | engines.player_trade_requests, personality.core, personality.reactions, personality.relationship_events |
| `tests/test_voice_cast_registry.py` | ACTIVE-AUX | 46 | 488 | tools.voice_cast.registry |
| `tests/test_social_quality_report.py` | ACTIVE-AUX | 42 | 553 | tools.social_quality_report |
| `tests/test_voice_cast_cast.py` | ACTIVE-AUX | 39 | 579 | tools.voice_cast.cast, engines.gm_voices, newsroom.press_cast, tools.voice_cast.brief (+1) |
| `tests/test_llm_compare.py` | ACTIVE-AUX | 37 | 681 | tools.llm_compare |
| `tests/test_voice_cast_cli.py` | ACTIVE-AUX | 33 | 420 | tools.voice_cast.cast, tools.voice_cast.__main__, tools.voice_cast.registry |
| `tests/test_voice_cast_design.py` | ACTIVE-AUX | 33 | 717 | tools.voice_cast.design, tools.voice_cast.brief, tools.voice_cast.registry |
| `tests/test_primetime_merge_check.py` | ACTIVE-AUX | 30 | 305 | tools.mmc_harness.primetime_merge_check |
| `tests/test_rotation_space.py` | ACTIVE-AUX | 30 | 419 | tools.rotation_space |
| `tests/test_voice_cast_render.py` | ACTIVE-AUX | 29 | 480 | tools.voice_cast.render, tools.voice_cast.registry |
| `tests/test_voice_cast_brief.py` | ACTIVE-AUX | 28 | 347 | tools.voice_cast.brief, engines.gm_voices |
| `tests/test_press_corpus.py` | ACTIVE-AUX | 26 | 236 | tools.press_corpus |
| `tests/test_social_model_compare_blind.py` | ACTIVE-AUX | 25 | 270 | tools.social_model_compare |
| `tests/test_player_trade_request_store.py` | ACTIVE-AUX | 20 | 499 | personality.store, engines.player_trade_request_store, personality.core, engines.player_trade_requests |
| `tests/test_progression_state_check.py` | ACTIVE-AUX | 20 | 294 | engines.progression_state, tools.progression_state_check, engines.progression_checkpoint |
| `tests/test_personality_trade_request_wiring.py` | ACTIVE-AUX | 19 | 351 | personality.core, personality.store, pipeline.watch_save, personality.features (+8) |
| `tests/test_player_trade_request_preview.py` | ACTIVE-AUX | 16 | 165 | tools.player_trade_request_preview, engines.player_trade_requests |
| `tests/test_personality_development_demo.py` | ACTIVE-AUX | 15 | 142 | tools.personality_development_demo |
| `tests/test_career_earnings.py` | ACTIVE-AUX | 14 | 137 | engines.career_earnings, engines.cap_history |
| `tests/test_trained_model_pilot.py` | ACTIVE-AUX | 14 | 889 | tools.training.label_map, tools.training.pilot_eval, tools.training.pilot_gold, tools.madden_pilot.screens (+5) |
| `tests/test_article_model_compare.py` | ACTIVE-AUX | 13 | 200 | tools.article_model_compare |
| `tests/test_rotation_measure.py` | ACTIVE-AUX | 12 | 254 | tools.rotation_measure |
| `tests/test_p8_scratch_franchise.py` | ACTIVE-AUX | 10 | 201 | tools/p8_scratch_franchise.sh |
| `tests/test_retirement_g4_fixture.py` | ACTIVE-AUX | 10 | 129 | tools.retirement_g4_fixture |
| `tests/test_retirement_preview.py` | ACTIVE-AUX | 10 | 109 | tools.retirement_preview, engines.retirement_policy |
| `tests/test_franchise_repack_spike.py` | ACTIVE-AUX | 9 | 205 | franchise repack spike scripts (tools/) |
| `tests/test_voice_cast_probe.py` | ACTIVE-AUX | 9 | 282 | tools.voice_cast.probe |
| `tests/test_franchise_mod_inventory.py` | ACTIVE-AUX | 8 | 288 | tools.franchise_mod_inventory, tools.fbmod_inspect |
| `tests/test_personality_contract_demo.py` | ACTIVE-AUX | 7 | 106 | tools.personality_contract_demo, engines.free_agency_engine |
| `tests/test_latency_spike.py` | ACTIVE-AUX | 6 | 83 | tools.latency_spike |
| `tests/test_social_model_compare_spend.py` | ACTIVE-AUX | 6 | 153 | tools.social_model_compare, newsroom.personas, newsroom.agent_memory, newsroom.tool_loop.go_transport |
| `tests/test_retirement_stage_census.py` | ACTIVE-AUX | 4 | 66 | tools.retirement_stage_census |
| `tests/test_save_write_logger.py` | ACTIVE-AUX | 4 | 67 | tools.save_write_logger, pipeline.gpu_queue.process_check |
| `tests/test_article_factcheck.py` | ACTIVE-AUX | 3 | 101 | tools.article_factcheck |
| `tests/test_character_sheets.py` | ACTIVE-AUX | 3 | 121 | tools.character_sheets |
| `tests/test_trade_flow_measure.py` | ACTIVE-AUX | 3 | 86 | tools.trade_flow_measure |
| `tests/test_trade_replay_order.py` | ACTIVE-AUX | 1 | 96 | tools.trade_flow_measure |

### A.11 Legacy / other (1 files, 0 collected tests, 70 LOC)

| File | Class | Tests | LOC | Primary target(s) / workflow |
|---|---|---:|---:|---|
| `tests/test_dedupe.py` | SUSPECT-PAST | 0 | 70 | none (legacy cv2 video-dedupe script, 0 tests) |
## Appendix B — JavaScript Test-File Mapping (30 files)

`node --test` suites; case counts are `test(...)` occurrences (not a runner count). Targets are the relative production modules imported by each test file, or the harness it drives via CLI/fixtures.

| File | `test(` cases | LOC | Imports / protects |
|---|---:|---:|---|
| `pipeline/save_reader/test/ars_final_state.test.mjs` | 1 | 306 | ../lib.mjs, ../pc_save_reader.mjs, ../sign.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/cfb_facts.test.mjs` | 9 | 154 | ../cfb_save_reader.mjs |
| `pipeline/save_reader/test/cfb_save_reader.test.mjs` | 14 | 281 | ../cfb_save_reader.mjs |
| `pipeline/save_reader/test/count_errors.test.mjs` | 2 | 124 | ../list_change.mjs, ../sign.mjs, ../trade.mjs |
| `pipeline/save_reader/test/depth_chart.test.mjs` | 2 | 119 | ../lib.mjs, ../pc_save_reader.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/draft_tables.test.mjs` | 2 | 42 | ../record_edits.mjs, ../draft_tables.mjs |
| `pipeline/save_reader/test/frenzy_signing.test.mjs` | 2 | 66 | ../pc_save_reader.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/game_tables.test.mjs` | 4 | 94 | ../pc_save_reader.mjs, ../lib.mjs |
| `pipeline/save_reader/test/league_setup.test.mjs` | 3 | 207 | ../lib.mjs, ../league_setup.mjs |
| `pipeline/save_reader/test/lib.test.mjs` | 29 | 301 | ../lib.mjs |
| `pipeline/save_reader/test/open_negotiation.test.mjs` | 2 | 84 | ../pc_save_reader.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/prune_capacity.test.mjs` | 8 | 190 | ../prune_capacity.mjs |
| `pipeline/save_reader/test/read_save.test.mjs` | 6 | 399 | `../pc_save_reader.mjs` (CLI) + snapshot fixtures |
| `pipeline/save_reader/test/record_edits.test.mjs` | 5 | 131 | ../lib.mjs, ../record_edits.mjs, ../draft_tables.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/redraft_roster_limit.test.mjs` | 2 | 86 | ../pc_save_reader.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/redraft_udfa.test.mjs` | 1 | 52 | ../pc_save_reader.mjs, ../save_writer.mjs, ../lib.mjs, ../sign.mjs |
| `pipeline/save_reader/test/release.test.mjs` | 2 | 137 | ../lib.mjs, ../pc_save_reader.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/retire.test.mjs` | 7 | 430 | ../lib.mjs, ../pc_save_reader.mjs, ../retire.mjs, ../roster_integrity.mjs, ../save_writer.mjs, ../sign.mjs |
| `pipeline/save_reader/test/roster_integrity_expiring.test.mjs` | 1 | 115 | ../lib.mjs, ../pc_save_reader.mjs, ../roster_integrity.mjs, ../save_writer.mjs, ../sign.mjs |
| `pipeline/save_reader/test/sign.test.mjs` | 4 | 220 | ../lib.mjs, ../pc_save_reader.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/staff.test.mjs` | 15 | 611 | ../lib.mjs, ../staff.mjs |
| `pipeline/save_reader/test/trade.test.mjs` | 3 | 212 | ../lib.mjs, ../draft_tables.mjs, ../pc_save_reader.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/user_team.test.mjs` | 10 | 458 | ../lib.mjs, ../staff.mjs, ../save_writer.mjs |
| `pipeline/save_reader/test/write_save.test.mjs` | 14 | 778 | ../lib.mjs, ../draft_tables.mjs, ../pc_save_reader.mjs, ../save_writer.mjs, ../sign.mjs, ../list_change.mjs |
| `tools/phone_sim/test/approve.test.mjs` | 5 | 134 | ../lib/approve.mjs, ../lib/packet.mjs, ../lib/store.mjs, ../lib/facts.mjs, ../lib/lint.mjs, ../lib/model.mjs, ./helpers/fixtures.mjs |
| `tools/phone_sim/test/context.test.mjs` | 5 | 120 | ../lib/context.mjs, ../lib/store.mjs, ../lib/facts.mjs, ./helpers/fixtures.mjs |
| `tools/phone_sim/test/facts.test.mjs` | 9 | 126 | ../lib/facts.mjs, ../lib/store.mjs, ./helpers/fixtures.mjs |
| `tools/phone_sim/test/lint.test.mjs` | 9 | 87 | ../lib/lint.mjs, ../lib/facts.mjs, ../lib/model.mjs, ./helpers/fixtures.mjs |
| `tools/phone_sim/test/rules.test.mjs` | 5 | 83 | ../lib/rules.mjs, ../lib/store.mjs, ./helpers/fixtures.mjs |
| `tools/phone_sim/test/store.test.mjs` | 9 | 141 | ../lib/store.mjs, ../lib/model.mjs, ./helpers/fixtures.mjs |

## Appendix C — Reproduce this audit

```bash
# Inventory / collection (on committed baseline)
.venv/bin/python -m pytest --collect-only -q
.venv/bin/python -m pytest --collect-only -q -m "not integration"
git ls-files 'tests/test_*.py' | wc -l
git ls-files 'pipeline/save_reader/test/*.test.mjs' 'tools/phone_sim/test/*.test.mjs' | wc -l
# Dead fixture check
git grep -n 'team_salary' -- tests tools engines newsroom pipeline server || true
# Suspect leftovers
git grep -n 'def test_' -- tests/test_dedupe.py || true
git grep -n 'coordinator_seeder' -- engines pipeline newsroom tools server db | grep -v '^db/migrations/'
# Stale names
git grep -n 'weekly_capture' -- tests
```

No files were edited or deleted during the audit; the companion prune plan is a proposal for JR's decision.
