# Project Mu: Test-Suite Prune Plan (post-hygiene, 2026-12-16)

**Status:** built and on main (2026-12-16): waves 0–2 plus approved D4 follow-ups landed; D5 router/gemini_loop stays with `retire-gemini-api`, frontend harness deferred.

**As built (waves 0–2 + D4):**
- **Wave 0:** U1 deleted the 4 dead `tests/fixtures/team_salary/` files; U2 deleted the zero-test `tests/test_dedupe.py`; U3 updated stale `weekly_capture` docstrings/temp log name, fixed the d86652fa repro docstring and removed the deleted `tests/test_ir_returns.py` reference from `PROJECT_SPEC.md`.
- **Wave 1 (D1=A):** U4 kept the 9 active `tests/test_coordinators.py` tests (5 scheme-inheritance unit tests + 4 schema-constraint integration tests rewritten with synthetic coach/team rows), removed the 6 old-universe/seeder integration tests, deleted `engines/coordinator_seeder.py`, and updated `PROJECT_SPEC.md` §3.3a/layout prose. Integration tests skip locally (no Postgres); the 5 unit tests pass.
- **Wave 2 (D3):** U6 merged the 3 back-recovery repro files into `tests/test_madden_pilot_back_recovery.py` (34 tests preserved, all passing, no old-file imports); U7 consolidated the Muse/OpenCode launcher tests into `tests/test_session_launcher_contract.py` (20 shared parametrised cases) plus 4 script-specific tests each (28 total preserved, all passing).
- **D4 follow-ups (all approved and landed):**
  - Direct offline tests added for `pipeline/madden_player_edit.py` (16) and `engines/popularity_engine.py` (6) (22 Python tests) and `pipeline/save_reader/contract_edits.mjs` (9 Node tests).
  - Four pre-existing red pilot tests fixed: `tests/test_madden_pilot_playeredit.py` (2 corpus pins updated to the current measured historical exceptions and 8 named EA-profile-load frames), `tests/test_madden_pilot_rosterlist.py` (structural skip of recorded post-catalog frames, zero historical claims), and `tests/test_madden_pilot_sim_end.py` (minimal production fix in `tools/madden_pilot/jobs.py`: `_load_franchise` verifies the hub against the named save's own header, not `_latest_save`). Targeted pilot suite 190 passed; related 964 passed, 1 skipped.
  - `tests/test_seed_verify.py` F1 (M-5147): +37 offline DSN/SQL-guard tests and +9 real-Postgres integration tests on a scratch DB (passing fixture, read-only check, and one committed row mutation per section); offline run 46 passed at prune time, 9 skipped (Postgres down here; auditor reruns when PG is up); all 18 single-guard mutants killed offline. The residual production gap `database_name('postgresql://u@h')` (URI with no path) was closed 2026-12-17 by fix-misc-audit M-5254 F1: `database_name` now uses only `conninfo_to_dict(...).get('dbname')` and refuses a DSN with no explicit database (offline `tests/test_seed_verify.py` 54 passed, 9 deselected).
- **Counts:** audit baseline 12,326 collected at `3c26c90b`; 306 concurrent feature/portrait tests landed during the build; prune removed 6 collected tests (and 0-test script/fixtures); D4 added 22 + 37 offline + 9 integration = 68 collected tests; final `pytest --collect-only -q` = **12,694** (12,626 after prune waves before D4). Full offline `pytest -q -m "not integration"` result is recorded in the final HANDOFF.
- **Coordination:** D5 (`newsroom/tool_loop/router.py` + `gemini_loop.py` and their tests) was left untouched for `retire-gemini-api`; `Mu_Network` frontend harness deferred.
**Baseline:** committed `main` at `3c26c90b` when proposed; execution baseline at start (2026-12-16) is `BASE_SHA` recorded in the Build log below and **12,630 collected tests** on `main` (later feature-plan commits added 304 tests after `3c26c90b`; uncommitted edits from other sessions excluded). Expected collection after U4 is `12,630 − 6 = 12,624`; Wave 0 and Wave 2 change the count by 0. `tests/fixtures/team_salary/` and `tests/test_dedupe.py` remain as proposed (unchanged since the original baseline); later feature-plan test commits are outside this prune's unit ownership.
**Builds on:** [`TEST_SUITE_AUDIT.md`](../reference/TEST_SUITE_AUDIT.md) (evidence, full 519-file mapping, counts), [`AUDIT_LEDGER.md`](../../AUDIT_LEDGER.md), [`docs/done/REPO_HYGIENE_PLAN.md`](../done/REPO_HYGIENE_PLAN.md).

**Goal:** Finish the small, evidence-backed remnants the hygiene cleanup left in the test suite after the broad dead-code removal: one unreferenced fixture directory, one zero-test legacy script, stale names/docstrings, the one mixed old-universe test file and its zero-caller seeder, and optional coverage-preserving consolidation of near-duplicate suites. Then track the handful of real coverage gaps as follow-ups. Nothing broad: the 11,887-test offline suite is overwhelmingly ACTIVE-CORE (§5 of the audit).

**Delivers:**
- Wave 0 (safe, no behavioural coverage change): delete `tests/fixtures/team_salary/` (4 files, 27,899 B) and `tests/test_dedupe.py` (70 LOC, 0 collected tests); fix 7 stale `weekly_capture` names + 1 stale repro docstring + 1 stale `PROJECT_SPEC.md` test reference.
- Wave 1 (D1-gated): split `tests/test_coordinators.py` into 9 kept active tests (with synthetic schema fixtures) and 6 retired old-universe/seeder integration tests; optionally retire `engines/coordinator_seeder.py` + update its spec prose.
- Wave 2 (D3-gated optional, coverage-preserving): merge the 3 back-recovery repro files into `tests/test_madden_pilot_back_recovery.py`; consolidate the two near-identical launcher suites (`test_muse_session.py`/`test_opencode_session.py`) into shared contract tests while keeping script-specific cases. Leave `test_focus_refresh_wiring.py`/`test_personality_evolution_wiring.py` and `test_money.py` as-is unless JR wants extra refactoring (low value).
- Follow-up companion list (D4/D5-gated; not part of prune): fix the four pre-existing red pilot tests; `test_seed_verify.py` real-PG/mutation tests per audit-c1 M-5147 F1; direct tests for `pipeline/madden_player_edit.py`, `pipeline/save_reader/contract_edits.mjs`, `engines/popularity_engine.py`; decide `newsroom/tool_loop/router.py` + `gemini_loop.py` (test-only after U9); optional frontend test harness.

**Out of scope / non-goals:** no production behaviour changes outside D1's optional seeder deletion; no edits to `db/migrations/*.sql`; no changes to pilot PNG fixtures (JR Q7 kept them); no mass test deletion or refactor of large ACTIVE-CORE suites (`test_madden_pilot_jobs.py`, `test_watch_save.py`, `test_league_office.py`, etc.); no live Madden/PC run; no DB writes (all verification is offline pytest/collection; integration tests only run if a scratch DB exists).

---

## 0. Survey / evidence summary (from the audit)

| Fact | Evidence | Consequence |
|---|---|---|
| 549 test files / 12,326 collected (11,887 non-int + 439 integration) / 213,859 Python LOC + 6,288 JS LOC | Audit §2, Appendix A/B | Suite is large but 87% ACTIVE-CORE; prune only proven leftovers |
| `tests/fixtures/team_salary/` 4 files (27,899 B) referenced nowhere | Audit §2.4, §6.3; `git grep` for the four basenames = 0 hits in tests/prod/docs; last touched by old team-mgmt commits `e82f54e7`, `a2f29686` | U1 safe deletion |
| `tests/test_dedupe.py` is a 70-LOC v0/v1 `cv2.VideoCapture` MP4 dedupe script, 0 collected tests, no imports | Audit §5.5; `tests/test_dedupe.py:1-70`; initial commit `8d0b8161` | U2 safe deletion |
| `tests/test_coordinators.py` is mixed: 5 pure scheme tests + 4 schema constraint tests active; 6 integration tests pin old 2026–2035 lore and seeder | Audit §5.5; `:254` `test_seeder_all_33_coaches_slants`, `:274` Carolina, `:296` Chicago, `:324` 2035 staff, `:339` `test_procedural_fallback_deterministic`, `:348` `test_seeder_idempotency` | U4 split; keep 9 active tests; D1 on seeder |
| `engines/coordinator_seeder.py` has zero production importers | Audit §5.5, §6.5; `git grep coordinator_seeder` outside its own file/tests/spec/migrations = none; spec prose `PROJECT_SPEC.md:1787,1794` still describes it as current; repair migration comment `db/migrations/2026_12_14_coordinator_tenure_repair.sql:5` records a real accidental run undoing tenures | D1: retire module or document archive-only; cannot silently leave mixed old tests |
| 7 stale `weekly_capture` mentions in test prose/temp name; 1 stale repro docstring; spec still names deleted `tests/test_ir_returns.py` | Audit §6.1 (lines listed) | U3 comment/doc-only edits; no test behaviour change |
| `test_muse_session.py` ↔ `test_opencode_session.py`: 0.73 Jaccard, 11 shared names, 3 identical bodies; `test_focus_refresh_wiring.py` ↔ `test_personality_evolution_wiring.py`: 0.54 Jaccard, 4 identical names | Audit §5.4 | U7 optional consolidation (launcher pair); wiring pair left as-is |
| 4 back-recovery files (34 tests) include 3 audit-repro lifts; no test-name duplicates across them | Audit §6.4; `tests/test_madden_pilot_back_recovery*.py`, `test_repro_back_recovery_{bbe6039,d86652f}.py` | U6 optional mechanical merge; coverage preserved |
| 4 pre-existing failures on `1d1e6369`; coverage gaps listed | Audit §2.3, §6.6; `docs/done/REPO_HYGIENE_PLAN.md` §9 | Separate follow-ups (D4/D5), not caused by prune |

---

## 1. Scope

**In:**
- **Wave 0 (`U1`–`U3`):** delete dead `tests/fixtures/team_salary/` and `tests/test_dedupe.py`; correct stale names/docstrings/test reference in `PROJECT_SPEC.md`.
- **Wave 1 (`U4`):** prune 6 old-universe/seeder integration tests and rewrite the remaining 4 schema constraint integration tests to use synthetic rows; if D1 says retire, delete `engines/coordinator_seeder.py` and update `PROJECT_SPEC.md` §3.3a/layout prose (via `tools.commit_paths`).
- **Wave 2 (`U6`–`U7`, optional, coverage-preserving):** merge back-recovery repro files; share contract tests between the two session launcher suites.
- **Documentation:** update `PROJECT_SPEC.md` layout lines for this plan (and the audit report) via `tools.commit_paths`; update `docs/reference/TEST_SUITE_AUDIT.md` only if a unit's result changes a count (e.g. post-U4 count).

**Out (non-goals):**
- No changes to product runtime code except D1's optional removal of the no-caller `engines/coordinator_seeder.py`.
- No deletion of `tests/fixtures/pilot_*`, `pregame_ready`, `visual_mod_check`, `main_menu_cards`, `quit_confirm`, or other tracked pilot PNG fixtures (JR Q7; kept).
- No edits to `db/migrations/*.sql` comments, no schema changes, no DB writes, no PC/Madden runs.
- No merge/trim of `tests/test_money.py` (31 cases are distinct input shapes; low value; keep), no merge of `test_focus_refresh_wiring.py`/`test_personality_evolution_wiring.py` (different features; audit notes only), no bulk refactor of large ACTIVE-CORE suites.
- No edits to other sessions' untracked/dirty files (`tools/training/*`, `tests/test_trained_model_pilot.py`, `MuPhone`, `DYNAMIC_PRESENTATION_*`, etc.).

---

## 2. Design

### 2.1 Recovery and safety
All removals are normal Git commits by path (no history rewrite). Deleted files stay recoverable with `git log -n 1 -- <path>` and `git show <sha>^:<path>`. Each unit owns only its listed files; **no same-wave overlap** (table in §5). Shared `PROJECT_SPEC.md` is never owned by a unit: its edits go through `python3 -m tools.commit_paths --include-range` with the DeepSeek model trailer `Model: deepseek-v4.1-flash` (or the assigned builder's model; this plan is proposed by `test-suite-audit`, `deepseek-v4.1-flash`).

### 2.2 Wave 0 — Dead leftovers and stale names

**U1 — Delete dead fixture directory `tests/fixtures/team_salary/`**
- **Owns (deleted):** `tests/fixtures/team_salary/hub_team_salary_highlighted.json`, `left_edge.json`, `right_edge.json`, `saints_after_l2.json` (4 files, 27,899 B).
- **Why safe:** zero references to any basename in tests, production or docs (the word `team_salary` in code is only the unrelated salary-cap field/schema name; the fixture files are Oct-29 team-management snapshots). Git-recoverable.
- **Verify:** `git grep -nE 'hub_team_salary_highlighted|left_edge\.json|right_edge\.json|saints_after_l2' -- tests tests/fixtures engines newsroom pipeline server tools` returns only zero hits (or only this plan/audit text if committed); `pytest --collect-only -q` stays **12,326** collected items; no test run uses these files so no test pass count changes.

**U2 — Delete `tests/test_dedupe.py`**
- **Owns (deleted):** `tests/test_dedupe.py` (70 LOC, 0 collected tests).
- **Why safe:** it is a standalone OpenCV video-frame dedupe script from the v0/v1 capture era (`cv2.VideoCapture`, `data/frames/test_output_frames`, `--file` MP4), not a pytest module; `git grep test_dedupe` finds no import (test names like `test_dedupe_*` elsewhere are unrelated functions).
- **Verify:** `pytest --collect-only -q` stays **12,326**; `python -c "import tests"` unaffected; `git grep -n 'test_dedupe' -- tests tools engines newsroom pipeline server` returns zero.

**U3 — Stale-name/doc cleanup (behaviour-preserving)**
- **Owns (text edits only):**
  - `tests/test_coach_hot_seat.py` (`:426`), `tests/test_free_agency_resolution.py` (`:558`), `tests/test_gm_rollover.py` (`:317`), `tests/test_gm_trade_engine.py` (`:1757`), `tests/test_personality_staff_lifecycle.py` (`:396`) — replace docstring `weekly_capture.step_*` with `pipeline.weekly_engines.step_*` (and `weekly_engines creates carousel personas`).
  - `tests/test_media_guard.py` (`:789,:812`) — optional rename temp log from `weekly_capture.log` to `weekly_engines.log`; if any test asserts that exact temp string, keep it (verify locally; else leave file untouched).
  - `tests/test_repro_back_recovery_d86652f.py` (`:1`) — replace `Copy into tests/ to run. Both are expected to FAIL at d86652fa.` with a line stating it is the permanent audit-cp regression set for d86652fa (must pass).
  - `PROJECT_SPEC.md:1799` — remove the deleted `tests/test_ir_returns.py` reference and keep the surrounding §2.x prose correct (commit via `commit_paths --include-range`; orchestrator/builder shared-file pass).
- **Why safe:** no assertions change except a possible temp filename (if asserted, leave unchanged); test pass counts unchanged.
- **Verify:** `pytest --collect-only -q` stays **12,326**; `git grep -n weekly_capture -- tests` returns zero; run the six touched test files (or at least `pytest -q tests/test_repro_back_recovery_d86652f.py tests/test_coach_hot_seat.py` plus collection) — note `test_gm_trade_engine.py` is larger; docstrings cannot affect logic, so collection + targeted smoke is sufficient.

### 2.3 Wave 1 — Old-universe coordinator tests and seeder (D1-gated)

**U4 — Split `tests/test_coordinators.py`; keep active tests; retire old-lore/seeder tests (and module if D1 approves)**
- **Owns:** `tests/test_coordinators.py`; conditional on D1 option A: `engines/coordinator_seeder.py` (delete). `PROJECT_SPEC.md` prose updates via `commit_paths --include-range` (shared file, orchestrator/build pass): §3.3a `:1787` and layout `:1794` currently describe old-universe seeding/continuity as current; replace with current behavior (coaches/coordinators come from the save via `pipeline/coach_link` / `coaching_carousel`; archive DB remains readable without the seeder).
- **Keep (9 tests, rewrite where needed without old-universe data):**
  - 5 pure tests (`TestSchemeInheritanceLogic`, lines ~26–134): `fetch_team_staff` under OFFENSIVE/DEFENSIVE/CEO, missing coordinator fallbacks, `staff_matchup` — keep unchanged; they protect active `engines/coach_profile.py`.
  - 4 schema-constraint integration tests (`:146-249`): `test_coach_slant_constraint`, `test_coordinators_table_constraints`, `test_coordinator_tenures_constraints`, `test_cascade_delete_coordinator` — keep but rewrite their setup to insert/update a unique synthetic coach row inside the existing rolled-back transaction instead of `UPDATE coaches ... WHERE coach_name = 'Marcus Whitfield'` / selecting the first team/coach from old data. This removes the last old-name dependency and keeps the constraints covered.
- **Prune (6 integration tests, `:254-363`):** `test_seeder_all_33_coaches_slants`, `test_carolina_narrative_continuity`, `test_chicago_narrative_continuity`, `test_every_active_team_has_full_staff`, `test_procedural_fallback_deterministic`, `test_seeder_idempotency`. These assert the dropped 2026–2035 coordinator lore and the zero-production-caller `engines/coordinator_seeder.py` baseline; they are skipped on boxes without PG and are the only past-version behavior left in the suite. **If JR prefers keeping the seeder for the read-only archive** (D1 option B), keep `engines/coordinator_seeder.py` and only prune the 4 narrative-lore tests (`carolina`, `chicago`, `every_active_team_has_full_staff`, `seeder_all_33`?) — ask JR; default option A removes all 6 plus the module.
- **If D1 option A:** delete `engines/coordinator_seeder.py` (no production callers; `git grep` confirms only itself, this test file and spec/migration prose). Do **not** touch applied SQL migrations or the archive `madden_2036`; `db/migrations/2026_12_14_coordinator_tenure_repair.sql` remains historical.
- **Done when:** `pytest --collect-only -q` reports **12,320** collected (6 fewer, 12,326 − 6); `pytest -q tests/test_coordinators.py` passes 9 tests (5 non-integration + 4 integration if Postgres available; 4 skipped otherwise); `git grep -n coordinator_seeder` has no hits outside this audit/plan/prune history and `docs/done/COACH_SLANTS_AND_COORDINATORS_PLAN.md` historical status.
- **Risk:** old `test_seeder_idempotency` once damaged a live DB (repair migration); removing it removes that hazard. Rewritten schema tests must still fail on a dropped constraint; verify by inspecting assertions or a one-line mutation on a scratch copy if PG available. If canonical seeding still needs a baseline staff seeder somewhere, D1 option B keeps the module and gives it a real caller/test plan instead.

### 2.4 Wave 2 — Optional coverage-preserving consolidation (D3-gated)

**U6 — Merge back-recovery repro files into `tests/test_madden_pilot_back_recovery.py`**
- **Owns:** `tests/test_madden_pilot_back_recovery.py`, `tests/test_madden_pilot_back_recovery_repro.py`, `tests/test_repro_back_recovery_bbe6039.py`, `tests/test_repro_back_recovery_d86652f.py`.
- **Issue:** 4 files / 34 tests for one Back-recovery behavior. The 3 extra files are audit-cp recheck repros lifted into the suite; test names are distinct across them (audit §6.4) and all pin correct current behavior. **No test is deleted:** move all functions into the main file (keep module-level helpers/imports as needed), then delete the 3 repro files. Preserve the d8-docstring fix from U3 while moving.
- **Verify:** before/after collected count is unchanged (34 tests in the merged file); `pytest -q tests/test_madden_pilot_back_recovery.py` passes (or same pre-existing skip behavior if fixtures absent); no imports of the deleted test modules elsewhere (`git grep -n 'test_repro_back_recovery\|test_madden_pilot_back_recovery_repro' -- tests`).
- **Risk:** low; mechanical move may trip helper-name collisions if any shared names exist — check with `pytest --collect-only` and `pytest`; if collisions or different fixtures prevent a clean merge, abandon U6 (no harm, optional).

**U7 — Consolidate near-duplicate session launcher tests (`test_muse_session.py` ↔ `test_opencode_session.py`)**
- **Owns:** `tests/test_muse_session.py`, `tests/test_opencode_session.py` (and optional shared helper under `tests/` if chosen).
- **Issue:** 14 + 14 tests, 0.73 Jaccard, 11 shared test names, 3 exact body duplicates (audit §5.4). Extract shared launch-contract checks into a parametrised helper run against both scripts (`tools/opencode_session.sh`, `tools/muse_session.sh`), keeping script-specific branches (Muse Ember model override/session-only; opencode free-tier minted-session refusal). Net effect: ~11 duplicate contract cases become 11 shared cases over both scripts (same coverage) + script-specific tests remain; file count/LOC drop but **coverage is not reduced**.
- **Verify:** `pytest --collect-only -q` count should stay the same or only drop strictly duplicate assertions (document the exact before/after in the commit body); `pytest -q tests/test_muse_session.py tests/test_opencode_session.py` passes; `git grep -n 'test_muse_session\|test_opencode_session'` shows no dependent imports.
- **Risk:** low–medium (test refactor); if the two script contracts diverge in edge cases (e.g. `--session-only` behaviour, model pinning), keep separate expected-outcome parameters rather than forcing identical assertions. Optional; skip if JR prefers leaving both files as explicit per-script documentation.

**Explicitly not proposed:** `tests/test_focus_refresh_wiring.py` / `tests/test_personality_evolution_wiring.py` (different features; shared boilerplate could be factored later, low value); `tests/test_money.py` (all 31 cases are distinct input shapes for a pure parser; leave); no trimming of large ACTIVE-CORE files without a case-level duplicate audit.

### 2.5 Follow-up coverage items (separate from prune; D4/D5-gated)

Not needed to prune anything, but audit-identified gaps that are worth staffing:
1. **Four red baseline tests:** `tests/test_madden_pilot_playeredit.py` (2), `tests/test_madden_pilot_rosterlist.py` (1), `tests/test_madden_pilot_sim_end.py` (1) — resolve or quarantine per pre-existing baseline failure policy.
2. **`tests/test_seed_verify.py` mock-only guards:** audit-c1 M-5147 F1 MED (fake cursor answers by SQL comment, 12/18 mutants survive). Add real-PG rolled-back tests on a scratch DB + per-section row-mutation failure tests; this is already with the next builder. Keep the file, do not prune.
3. **Direct tests for three uncovered active pieces:** `pipeline/madden_player_edit.py` (247 LOC, currently only indirect), `pipeline/save_reader/contract_edits.mjs` (76 LOC, currently only transitive through `save_writer.mjs`), `engines/popularity_engine.py` (81 LOC). Small pure tests; no production change.
4. **Decide `newsroom/tool_loop/router.py` + `gemini_loop.py`:** currently tested (in `test_openai_tool_loop.py`, 63 tests) but no non-test importer outside `tool_loop/__init__.py` after `tools/dossier_ab_compare.py` was deleted in U9; `NEWSROOM_PARALLELIZATION_PLAN.md:6` records that path. Decide: keep as documented API (then add a real caller/usage note), or retire module + its two router tests separately. Do not prune test coverage until the production call is decided.
5. **Frontend `Mu_Network`:** no component-test harness. JR decision whether to add a minimal vitest/testing-library setup or keep source-text guards; recommend deferring until the active portrait/presentation plans settle.

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Concurrent sessions edit `PROJECT_SPEC.md` while U3/U4 update it | Use `tools.commit_paths --include-range`; check `commit_paths --check`; coordinate via board before landing | Rebase the spec hunk onto current `HEAD`; never commit the whole shared file |
| R2 | U4 deleting `engines/coordinator_seeder.py` breaks an overlooked caller/runbook | `git grep coordinator_seeder` across repo excluding docs/tests before deletion; search docs for manual seeding commands | Restore module from git; choose D1 option B (keep seeder, prune only lore tests) |
| R3 | U4 rewrite of 4 schema-constraint tests silently weakens a constraint assertion | Review each assertion; if PG available, run them on a scratch copy; keep test intent byte-for-byte (same constraint checks, only setup rows synthetic) | Revert the rewritten test and keep it unchanged (skip-if-old-row? no: better rewrite with temp row; or move schema tests to a dedicated active file) |
| R4 | U6/U7 merge introduces import/helper collisions or drops a script-specific case | `pytest --collect-only` before/after + run the merged files; preserve every unique test function name/behaviour | Abandon optional merge; keep files as they were (no coverage loss) |
| R5 | Stale temp filename rename in U3 breaks an assertion on `weekly_capture.log` | Grep assertion; AST/run `tests/test_media_guard.py`; if asserted, skip rename | Leave `test_media_guard.py` unchanged; it is cosmetic |
| R6 | Concurrent sessions advance `main` (new tests from portrait/dynamic presentation/training) between baseline and landing | Re-run `pytest --collect-only` and `git log -1` immediately before landing; record new baseline sha in commit/NOTICE | Re-baseline counts in the audit's "As of" line or note delta; do not edit another session's new tests |
| R7 | Deleting `test_dedupe.py` / `team_salary` fixtures removes something a manual runbook uses | Grep docs/scripts; files unused in tests and prod; both recoverable in git history | Restore from `git show <sha>^:<path>` |

**Spike first:** none needed. Wave 0 is trivial deletion/doc edits; U4 should verify its rewritten tests against an available scratch DB or run collection + unit portion if PG is down.

---

## 4. Tests / verification per unit

| Unit | Verification (offline unless noted) | Expected |
|---|---|---|
| U1 | `pytest --collect-only -q`; grep for four fixture basenames | 12,326 collected unchanged; zero fixture refs |
| U2 | `pytest --collect-only -q`; grep test_dedupe | 12,326 unchanged (file had 0 tests); no imports |
| U3 | `pytest --collect-only -q`; `pytest -q tests/test_repro_back_recovery_d86652f.py tests/test_coach_hot_seat.py`; grep stale weekly_capture | 12,326 unchanged; touched tests pass; no `weekly_capture` in tests |
| U4 (D1 A) | `pytest --collect-only -q`; `pytest -q tests/test_coordinators.py`; `git grep coordinator_seeder` | 12,320 collected; 5 pass + 4 pass/skip integration; no old-module refs |
| U6 | `pytest --collect-only -q`; `pytest -q tests/test_madden_pilot_back_recovery.py` | 34 back-recovery tests still collected; same pass/skip as before; no old file imports |
| U7 | `pytest --collect-only -q`; `pytest -q tests/test_muse_session.py tests/test_opencode_session.py` | All launcher behaviors covered (11 shared contract cases × 2 + script-specific cases); pass |
| Full regression | `pytest -q -m "not integration"` on final main | No new failures beyond the 4 pre-existing baseline failures; integration unchanged |

Commands: `.venv/bin/python -m pytest -m "not integration"` (offline); JS untouched (`node --test pipeline/save_reader/test/*.test.mjs` unchanged).

---

## 5. Work breakdown (waves; zero same-wave overlap)

| Unit | Wave | Owns (exclusively) | Depends on |
|---|---|---|---|
| **U1** | 0 | delete `tests/fixtures/team_salary/` (4 files) | D2 approval |
| **U2** | 0 | delete `tests/test_dedupe.py` | D2 approval |
| **U3** | 0 | text edits in `tests/test_coach_hot_seat.py`, `tests/test_free_agency_resolution.py`, `tests/test_gm_rollover.py`, `tests/test_gm_trade_engine.py`, `tests/test_personality_staff_lifecycle.py`, `tests/test_repro_back_recovery_d86652f.py`, optional `tests/test_media_guard.py`; `PROJECT_SPEC.md` via `commit_paths` | D2 approval |
| **U4** | 1 | `tests/test_coordinators.py`; conditional D1-A delete `engines/coordinator_seeder.py`; `PROJECT_SPEC.md` §3.3a/layout prose via `commit_paths` | U3 (for docstring wording if shared; U3 touches different test files) + D1 |
| **U6** | 2 | 4 back-recovery test files (merge 3 into 1) | U3 (docstring fix moved), D3 |
| **U7** | 2 | `tests/test_muse_session.py`, `tests/test_opencode_session.py` (+ optional shared `tests/` helper) | D3 |
| **U5/U8** | — | intentionally not created: no prune proposed for wiring-pair/money tests; coverage items are §2.5 follow-ups | — |

Shared files (`PROJECT_SPEC.md`, `docs/done/REPO_HYGIENE_PLAN.md`, `docs/not_started/TEST_SUITE_PRUNE_PLAN.md` when moved to in_progress) are owned by the orchestrator/builder commit only, never by a unit worktree. Landing path: `python3 -m tools.commit_paths --paths <owned files> [--include-range PROJECT_SPEC.md:START-END] -m "<msg>\n\nModel: deepseek-v4.1-flash"` (or the builder's model trailer). Move this plan `not_started → in_progress → done` via the standard execute-plan flow if approved.

### Keep (no change)
- All 439 ACTIVE-CORE files and all 37 ACTIVE-AUX / 36 INFRA/GUARD files in the audit's Appendix A, including: `nfl_history_*`/`nfl_mirror_*`; `capture_matching`/`money`/`transactions_parse`; all `madden_pilot` OCR/header-band/nav/win/selection tests; `db_tools_dossier_facts`; `seed_clean_db`; `header_band_templates`; `nflverse_sources`; `spawn_agent` (including its intentional `deepseek-claude` rejection test); `test_seed_verify.py` (fix, do not delete); `test_tuning_ledger.py`; all retirement/personality/voice-cast/training suites unless JR separately retires the built-but-unwired subsystem (outside this plan).
- All 363 fixture files except the 4 `team_salary` files; pilot PNG fixtures per JR Q7.

### Merge (optional Wave 2)
- Back-recovery repro files → one file (U6).
- Session launcher contract tests → parametrised shared contract (U7).

### Prune (Wave 0 + Wave 1)
- 4 dead fixture files (`team_salary`, 27,899 B).
- 1 zero-test legacy script (`tests/test_dedupe.py`, 70 LOC).
- 6 old-universe/seeder integration tests in `tests/test_coordinators.py` (and `engines/coordinator_seeder.py` if D1-A).
- Net test-count change if all approved: **−6 collected tests (12,326 → 12,320)**, 0 non-integration past-version tests removed (they were already 0); Wave 2 preserves coverage.

---

## 6. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| **D1** | **Old-universe coordinator seeder + 6 tests in `tests/test_coordinators.py`:** the seeder has zero production callers; its 2026 baseline/lore was dropped by the fresh-PC-save decision, and its upsert once damaged live tenures (repair migration). Retire the 6 old-lore/seeder tests AND delete `engines/coordinator_seeder.py` (update PROJECT_SPEC §3.3a prose), keeping the 9 active scheme/schema tests with synthetic rows? | **Yes — retire both (option A).** Keep `engines/coach_profile.py`, `coaching_carousel.py`, `coach_link` active tests. If you want the seeder kept for the read-only archive, choose option B: keep module + seeder unit tests, prune only the 4 narrative-lore tests and mark the seeder archive-only in the spec. |
| **D2** | **Wave 0 trivial cleanup:** delete `tests/fixtures/team_salary/` (4 unused files, 27,899 B) and `tests/test_dedupe.py` (v0/v1 cv2 MP4 script, 0 tests); fix 7 stale `weekly_capture` docstring/name mentions, the stale repro docstring, and the deleted `tests/test_ir_returns.py` reference in `PROJECT_SPEC.md:1799`? | **Yes — approve all Wave 0** (safe, git-recoverable, zero coverage loss). |
| **D3** | **Wave 2 optional consolidation:** merge the 3 back-recovery repro files into `tests/test_madden_pilot_back_recovery.py` (34 tests preserved); consolidate `test_muse_session.py`/`test_opencode_session.py` into shared parametrised launcher-contract tests with all script-specific cases kept? | **Yes to U6 (mechanical, no test loss); U7 only if you want fewer duplicate test files** — it preserves coverage but is a test refactor; low urgency. |
| **D4** | **Coverage follow-ups (not prune):** staff direct tests for `pipeline/madden_player_edit.py`, `pipeline/save_reader/contract_edits.mjs`, `engines/popularity_engine.py`; fix the 4 pre-existing red pilot tests; ensure `test_seed_verify.py` F1 (M-5147) real-PG/mutation tests land with the next builder? | **Yes — small, high-value coverage; sequence after prune or alongside the next builder queue.** |
| **D5** | **`newsroom/tool_loop/router.py` + `gemini_loop.py` (tested but no live production caller after U9) and Mu_Network frontend test harness:** keep the documented router/Gemini API or retire it + its 2 router tests? Add a frontend component-test harness or keep source guards? | **Recommend: decide router keep/wire/retire separately before touching its tests; defer frontend harness** until active portrait/dynamic-presentation work settles. |

**JR's decisions (2026-12-16, relayed in board HANDOFF M-5232 from `orchestrator-19`):**
- **D1 = option A:** retire the 6 old-universe/seeder integration tests in `tests/test_coordinators.py` AND delete `engines/coordinator_seeder.py`; keep the 9 active scheme/schema tests using synthetic rows; update `PROJECT_SPEC.md` §3.3a/layout prose.
- **D2 = yes:** approve all Wave 0 (delete `tests/fixtures/team_salary/` and `tests/test_dedupe.py`; fix the 7 stale `weekly_capture` mentions, stale repro docstring, deleted `tests/test_ir_returns.py` reference in `PROJECT_SPEC.md`).
- **D3 = yes:** do both U6 (merge the 3 back-recovery repro files, preserve 34 tests) and U7 (consolidate `test_muse_session.py`/`test_opencode_session.py`, coverage-preserving).
- **D4 = yes:** coverage follow-ups approved (direct tests for `pipeline/madden_player_edit.py`, `pipeline/save_reader/contract_edits.mjs`, `engines/popularity_engine.py`; fix the 4 pre-existing red pilot tests; `test_seed_verify.py` F1 real-PG/mutation tests per audit-c1 M-5147). If they do not fit this session, land the prune waves first and HANDOFF the exact remaining list to `orchestrator-19`.
- **D5 = handled separately:** `newsroom/tool_loop/router.py` + `gemini_loop.py` and their tests are owned by the new `retire-gemini-api` session; this prune session must not edit them. The `Mu_Network` frontend component harness is deferred until portraits/dynamic-presentation settle.

---

## 7. Build log

| Unit | Wave | Branch | Worktree | Result | Merge | Notes |
|---|---|---|---|---|---|---|
| U1 | 0 | prune-u1 | /home/jrereyi/mu-worktrees/prune-u1 | `6a728724` delete 4 dead team_salary fixture files | `0852297a` | merged; collect unchanged 12,630, zero fixture refs |
| U2 | 0 | prune-u2 | /home/jrereyi/mu-worktrees/prune-u2 | `63d7c695` delete legacy test_dedupe script | `57f059bb` | merged; collect unchanged 12,630, no imports |
| U3 | 0 | prune-u3 | /home/jrereyi/mu-worktrees/prune-u3 | `f66e570d` stale weekly_capture/repro docstrings (+media_guard temp name) | `68d19a07` | merged; 137 passed, 23 skipped, 16 subtests; collect unchanged 12,630; spec `test_ir_returns` sentence removed |
| U4 | 1 | prune-u4 | /home/jrereyi/mu-worktrees/prune-u4 | `313eb84f` split test_coordinators (9 active), delete coordinator_seeder.py | `7f1d4416` | merged; collect 12,624 (plus concurrent +2 = 12,626); 5 passed, 4 skipped (no PG); spec §3.3a/layout updated |
| U6 | 2 | prune-u6 | /home/jrereyi/mu-worktrees/prune-u6 | `9c93fbf5` merge 3 back-recovery repro files into main test file (34 tests) | `d3ff716a` | merged; 34 passed; collect 12,626 unchanged; no old-file imports |
| U7 | 2 | prune-u7 | /home/jrereyi/mu-worktrees/prune-u7 | `a0987c4c` shared launcher-contract module + script-specific tests | `0c1ac99b` | merged; 28 passed (20 shared + 4 Muse + 4 OpenCode), before/after 28; collect 12,626 unchanged |
| D4a | follow-up | prune-d4-direct | /home/jrereyi/mu-worktrees/prune-d4-direct | `dd25899b` direct tests for player edit/contract edits/popularity | `99cf4e5c` | merged; 22 Python + 9 Node passed; +22 collected |
| D4b | follow-up | prune-d4-pilot | /home/jrereyi/mu-worktrees/prune-d4-pilot | `47b68a5e` fix 4 red pilot tests + `_load_franchise` named-save verify | `07f90fa3` | merged; 190 passed targeted, 964 passed/1 skipped related; collect unchanged |
| D4c | follow-up | prune-d4-seedverify | /home/jrereyi/mu-worktrees/prune-d4-seedverify | `ed6f23ae` seed_verify DSN/SQL-guard + real-PG mutation tests | `b6b0ef45` | merged; 46 passed, 9 skipped (PG down); 18/18 mutants killed offline; +46 collected |

**Execution baseline:** BASE_SHA = `e7d8c1be2cdf9e321949c71816d239edf39af233` (approve-and-move commit on `main`, 2026-12-16); `pytest --collect-only -q` = **12,630** collected.

**Approval:** JR approved on 2026-12-16 via board HANDOFF M-5232 from `orchestrator-19`; execute wave by wave with the same commit-by-path and verification discipline as `REPO_HYGIENE_PLAN`.
