# Project Mu Audit Routing

**Repo-wide commit-type taxonomy → D56 auditor-class routing.**

Authority: JR's D56 decision (`docs/reference/OPEN_DECISIONS.md` D56), HANDOFFs M-6085 / M-6087 / M-6088 / M-6089, and `.claude/skills/audit/SKILL.md` (the full tier policy and model startup). If this document and D56 disagree, **D56 wins**. This file is the exhaustive surface map and the design note for `tools/audit_routing.py`; it changes no production behavior and adds no live calls.

Audits are **report-only** review by a model other than the builder. **DeepSeek never audits, and no session audits its own work.** All primary-auditor tiers run on the **OpenCode Go subscription only** (no paid API, no Extra Usage).

---

## 1. The tiers (D56)

| Tier / model | Class | Go limit | Use for | After the builder fixes |
|---|---|---|---|---|
| **Kimi K3.1 Pro** `kimi-k3.1-pro` | `kimi` | $60/mo | **Default primary auditor for complex work** — complex, multi-file, behavioral, schema, pipeline/engine/newsroom/DB/PC-harness/model-routing/policy changes and anything not safely lower-tier | **Qwen4 Max strict recheck** |
| **Qwen4 Max** `qwen4-max` | `qwen` | $15/mo | **Default strict-scope rechecker** | Verifies every filed finding is fixed **and** looks for logic/data bugs the primary auditor missed, only over the changed diff + original finding list + relevant tests; any remaining issue or missed bug → **new, fresh DeepSeek builder** (never re-arm an old builder), then Qwen rechecks again |
| **GLM-5.3** `glm-5.3` | `glm53` | $200/mo | **Small, self-contained standalone tasks whose blast radius is captured by the golden path** — config tweaks, wiring, simple scripts, simple changes, additive DB plumbing, docs/status updates; single-pass review / rubber stamp | **GLM-5.3 rechecks its own findings**; escalate to Kimi if the scope grew |
| **MiniMax M4** `minimax-m4` (**max reasoning**) | `minimax` | $15/mo | **Mu Network and any UI / front-end / layout commits** | **Qwen4 Max strict recheck** |
| **Elite:** Claude Opus 5.5, Codex (GPT-6.2 Sol), Gemini 4 Argon (incl. `argon2`), Gemini Helium (default Antigravity model since JR 2026-12-18, D58; route classes `hydrogen`/`hydrogen2`, incl. `hydrogen2`), Gemini 4 Neon (incl. `neon2`) | `elite` | plan / Antigravity | **Escalation ONLY:** really complex / in-depth work, large-scale repo reviews or refactors, Qwen-found Kimi logic/data bug (primary-tier failure), repeated failed primary recheck loops | Elite re-audit/recheck as routed, same CLOSED/PARTIAL/OPEN evidence standard |

**Escalation triggers to elite (only these):**

1. Really complex / in-depth work or a large-scale repo review/refactor (the classifier's `--refactor`/`--repo-wide` flag, or an explicit orchestrator/JR escalation).
2. Qwen4 Max finds logic/data bugs the primary Kimi auditor missed (a primary-tier failure). Tell the orchestrator/JR, then escalate the work to elite.
3. Repeated failed recheck loops (two or more fresh builder rounds on the same finding/class). Tell the orchestrator/JR, then escalate.
4. Any change that meets the classifier's large-change threshold is routed to **Kimi complex by default** with `escalation_flag: true`; escalate to elite only when it is genuinely a large-scale repo review/refactor or the other triggers hold.

DeepSeek never audits; no session audits its own work. A seeded Qwen/Kimi/MiniMax/GLM-5.3 session may launch a fresh DeepSeek builder for fix rounds (its `MU_AGENT_CLASS` is a primary-auditor class, not `deepseek`).

---

## 2. Golden path / happy path (M-6087)

**Happy path = the ordinary, error-free canonical route with expected inputs, where existing tests/fixtures/golden files/receipts already define what success looks like.** It is not "does it look right", and it is not tuning/design/editorial quality.

1. **Canonical week-to-week franchise/simming loop**: advancing a week, save header/read, ingest, engines, league office, media, weekly freeze/rollover — runs cleanly and produces expected outputs/receipts. Not judging sim realism/balance.
2. **Engines running**: every weekly/offseason engine completes in its normal route and writes its expected tables/rows/order/contracts; existing fixtures/golden checks pass. **Tuning logic, formulas/constants/balance validation is ABOVE GLM-5.3** — route complex/Kimi (or elite if a tuning redesign).
3. **Article/newsroom writer flow happy path**: compile prompt from the canonical brief → writer/tool-loop path (fixture/stub or test model) → fact-gate/T-13 wiring → store/publish → site/API read; expected fields/provenance/receipts, tests/golden fixtures pass. Prompt quality, slate realism, editorial judgment, fact-gate policy and model routing are **not** happy-path rubber stamps (Kimi/complex or JR).
4. **Database basic plumbing**: additive migrations apply, `db.migrate status` clean, `init_db` mirror parity/readback, seed/query/CRUD/import paths return expected rows/types, backup/restore. **Not** semantic/provenance redesign or complex migration logic (Kimi).
5. **Mu Network / front-end / API**: routes resolve, pages render, documented endpoint/JSON shapes, existing UI smoke/golden checks pass. **Visual/layout/UX/layout judgment is MiniMax M4 (max reasoning) scope, not GLM.**
6. **Config/wiring/simple scripts/CLI**: config load/defaults/env precedence, wiring between existing components, simple deterministic scripts, receipt JSON shape, CLI flags — classic GLM-5.3 scope **when an existing golden-path test/fixture covers the blast radius**.
7. **Explicitly NOT GLM happy path**: tuning logic/constants/formulas; sim realism; prompt/model/fact-gate/quote-ledger policy; editorial/slate decisions; Opinion Desk semantics; non-additive/complex migrations; performance/concurrency/security; cross-cutting refactors; or **any change whose touched path has no existing golden-path test/fixture to prove the blast radius**.

### Practical routing test (JR via orchestrator-19, M-6087/M-6088)

> **Practical audit-routing test:** can the builder's HANDOFF name the exact golden-path test/fixture/smoke and expected result, and is the change small/isolated with no behavior-policy or tuning judgment? **Yes → GLM-5.3 single-pass rubber stamp** (GLM-5.3 rechecks its own findings after builder fixes; escalate if scope grows). **UI / Mu Network / front-end / layout → MiniMax M4 (max reasoning)**. **No existing golden-path coverage, or any tuning/design/behavior-policy judgment → Kimi K3.1 Pro initial audit → fresh builder → Qwen4 Max strict-scope recheck** (new builder again if Qwen finds any issue or logic/data bug Kimi missed). **Elite Opus/Hydrogen/Codex only for really complex/in-depth work, large-scale repo reviews/refactors, Qwen-found Kimi misses, or repeated failed primary rounds.** If you cannot name the golden-path check that catches a regression, it is NOT a GLM-5.3 rubber-stamp task.

Apply the test in this order:

1. **Escalation check:** is this a really complex/in-depth change, a large-scale repo review/refactor, a Qwen-found Kimi miss, or a repeated failed recheck loop? If yes → **elite**, stop.
2. **UI check:** is the substance Mu Network / UI / front-end / layout? → **MiniMax M4**. If it also changes core pipeline/engine/model/save-write logic beyond UI field wiring, add the **Kimi complex** auditor (or escalate).
3. **GLM-5.3 checklist:** all must hold — small/self-contained; exact existing golden-path test/fixture/smoke + expected result named by the builder; scope unambiguous; not behavioral/schema/shared-prompt/cross-cutting; no behavior-policy or tuning/editorial judgment. If yes → **GLM-5.3**. If no/uncertain → **Kimi K3.1 Pro**.
4. **Recheck:** Kimi or MiniMax findings → **Qwen4 Max strict recheck**; GLM-5.3 findings → **GLM-5.3 recheck**, escalating if scope grew; elite escalation as above.

### GLM-5.3 fail-safe (never rubber-stamp these)

Route to **Kimi K3.1 Pro** (or elite where an escalation trigger holds) instead of GLM-5.3 whenever any of these is true:

- tuning logic, formulas, constants, balance or sim realism;
- prompt, model selection/allowance routing, fact-gate, groundedness, quote-ledger/quote-desk, Opinion Desk, social/press editorial semantics;
- editorial/slate/letter-grade judgment or persona/voice policy;
- complex, semantic, provenance or non-additive database migrations;
- performance, concurrency or security;
- cross-cutting refactors or schema/shared-prompt/behavioral changes;
- UI/front-end/layout work (MiniMax M4, not GLM);
- any change whose touched path has **no existing golden-path test/fixture/smoke** to prove the blast radius;
- uncertain scope, mixed high-risk surfaces, unknown paths, or large changes.

---

## 3. Repo surface taxonomy

Rules live in `tools/audit_routing_rules.json` and are applied **first-match in list order**. Docs and exact simple-config patterns are ordered before broad catch-alls. Every path in the repo maps to one of the types below; any path that matches no rule is `unknown` and **fails closed to Kimi K3.1 Pro**.

Legend: **GLM** = GLM-5.3 (rechecker GLM-5.3); **MM** = MiniMax M4 max reasoning (rechecker Qwen4 Max); **Kimi** = Kimi K3.1 Pro (rechecker Qwen4 Max); **Elite** = escalation only (elite recheck).

### 3.1 UI / front-end / layout (`ui_frontend` → MM)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `Mu_Network/**` — React 19 + TypeScript + Vite source: `src/App.tsx`, `main.tsx`, `DebugPage.tsx`, `DraftPage.tsx`, `NapperPage.tsx`, `api.ts`, `index.css`, `napper.css`, `context/SystemContext.tsx`, `lib/*`, `types/*`, `components/{draft,fantasy,franchise,history,league,napper,newsroom,personality,press,shell,social,team}/**`, `public/**`, built `dist/**`, package config | `ui_frontend` | **MM** | Qwen4 Max | Existing UI smoke/golden check named in the HANDOFF (e.g. `tests/test_ui_*` and/or `tools/ui_layout_check.mjs --selftest` or recorded layout run) with expected result; routes resolve, pages render, documented endpoint/JSON shapes hold; visual/layout/UX judgment is MiniMax scope |
| `static/**` — site UI assets/markup/CSS/images (including `static/players/*.webp` when used as UI assets) | `ui_frontend` | **MM** | Qwen4 Max | Same UI smoke/golden check; layout/type-floor/contrast invariants where applicable |
| `MuPhone` / `MuPhone/**` — standalone iPhone 18 simulator UI submodule | `ui_frontend` | **MM** | Qwen4 Max | MU phone UI smoke/golden check or recorded layout check; documented client routes/JSON shapes hold |
| `tools/ui_layout_check.mjs`, `tools/press_archive_walk.mjs` | `ui_frontend` | **MM** | Qwen4 Max | `--selftest` / recorded layout-check output with expected gate result; golden-path UI pass |
| `tests/test_ui_*`, `tests/test_press_history_entry.py` | `ui_frontend` | **MM** | Qwen4 Max | Targeted UI tests with expected pass result; layout/type-floor/contrast invariants preserved. Press UI source guards `tests/test_press_archive_ui.py` and `tests/test_press_panel_note.py` stay `tests_fixtures` → Kimi (stricter than MiniMax), matching the D56/SKILL test-file scope |

### 3.2 API backend (`api_backend` → Kimi; UI-payload wiring may use `--ui-scope` → MM)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `server/**` — `api.py`, `social_api.py`, `debug_api.py`, `napper_api.py`, `franchise_api.py`, `inbox_api.py`, `front_office_api.py`, `draft_api.py`, `history_api.py`, `personality_api.py`, `press_api.py` | `api_backend` | **Kimi** | Qwen4 Max | Endpoint/JSON-shape tests and route smoke/golden check with expected payloads; if the commit is UI-only payload wiring, name the UI check and use `--ui-scope` (or add the MiniMax UI specialist) |

### 3.3 Engine, tuning and simulation

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| **Tuning/sim:** `engines/tuning/**` (compare, decision_compare, feature_compare, feature_readers_*, season_loop, supersim_loop, nflverse_sources), `engines/progression*.py`, `engines/game_stat_generator.py`, `engines/team_box_estimator.py`, `engines/form_engine.py`, `engines/clutch_engine.py`, `engines/excitement_projection.py`, `engines/twi_engine.py`, `engines/matchup_edges.py`, `engines/ovr_weights.py`, `engines/market_constants.py`, `engines/game_script_engine.py`, `engines/advanced_metrics.py`, `tools/tuning_ledger.py`, `data/tuning/**` | `tuning_sim` | **Kimi** | Qwen4 Max | Existing engine fixture/golden test, expected rows/order/contracts receipts; tuning changes need the named target band/golden fixture plus before/after measurement (tuning judgment is Kimi scope, never GLM) |
| **Core engines:** rest of `engines/**` — `award_candidates`, `cap_history`, `career_*`, `coach_*`, `coaching_*`, `college_stats`, `compensatory_picks_*`, `contracts_engine`, `coty_engine`, `counterpart_memory`, `depth_chart_engine`, `dev_quality`, `draft_*`, `fallback_telemetry`, `fantasy_*`, `fire_coordinator`, `fo_*`, `free_agency_engine`, `front_office`, `game_credit_engine`, `gm_*`, `gotw_engine`, `mock_draft_engine`, `napper_*`, `owner_*`, `personality_*`, `player_popularity_engine`, `player_splits`, `player_trade_*`, `playoff_clout_engine`, `popularity_engine`, `position_tryouts`, `prospect_ids`, `records_engine`, `report_card_*`, `retirement_*`, `rookie_rule`, `scout_directors`, `scout_voice`, `scouting_*`, `season_*`, `spoken`, `staff_*`, `team_efficiency_engine`, `team_vision`, `tendency_engine`, `trade_value`, `transactions_engine`, and subpackages `engines/agent_loops/**`, `engines/inbox/**`, `engines/history_backfill/**`, `engines/nfl_history/**`, `engines/nfl_mirror/**`, `engines/relationship_producers/**`, `engines/tuning/**` (tuning rule above wins) | `engine_core` | **Kimi** | Qwen4 Max | Existing engine fixture/golden test or expected table/row/order/contract receipt named in the HANDOFF; save-write touches also follow full integration recheck rules |
| `engines/llm_config.py`, `engines/llm_provider.py` | `model_routing_quota` | **Kimi** | Qwen4 Max | Provider/price/limit invariant test with expected values; no paid API call (see §3.4) |

### 3.4 Newsroom / editorial / fact-gate / quote / Opinion Desk (`newsroom_editorial` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `newsroom/**` — `agent_memory`, `all_pro`, `article_jobs`, `award_ballots`, `award_winners`, `compensatory_picks_article`, `custom_commission`, `db_tools`, `dossier`, `entity_patterns`, `fact_gate`, `fact_gate_agreement`, `fantasy_desk`, `fantasy_tools`, `groundedness`, `league_memory`, `local_*`, `media_guard`, `memory_provenance`, `offseason_run/service`, `opinion_desk`, `persona_eval`, `persona_state`, `personas`, `playoff_overrides`, `power_rankings`, `press_agents`, `press_cast`, `press_facts`, `press_room`, `quote_desk`, `quote_ledger`, `relationships`, `report_card_article`, `roster_moves`, `run_context`, `season_landscape`, `slot_targets`, `social_desk`, `social_publish`, `social_writer`, `swarm_dispatcher`, `weekly_run`, `config/**` (incl. `coach_personas`, `coaching_trees`, `owner_personas`), `tool_loop/**`; `docs/writers/**` | `newsroom_editorial` | **Kimi** | Qwen4 Max | Prompt compile → writer/tool-loop fixture/stub/test model → fact-gate/T-13 wiring → store/publish → site/API read golden test with expected fields/provenance/receipts (e.g. `tests/test_article_factcheck.py` and matching writer tests); no live paid model call. Prompt/model/fact-gate/quote/Opinion Desk/editorial judgment is never GLM |
| `newsroom/model_default.py` | `model_routing_quota` | **Kimi** | Qwen4 Max | Route/price/limit invariant test with expected values (see below) |

### 3.5 Model routing / quota / agent launchers (`model_routing_quota` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `engines/llm_provider.py`, `engines/llm_config.py`, `newsroom/model_default.py`, `tools/go_usage.py`, `tools/musage.py`, `tools/usage_check.py`, `tools/usage_statusline.py`, `tools/usage_statusline_personal.sh`, `tools/antigravity_usage.py`, `tools/claude_account.py`, `tools/article_model_compare.py`, `tools/llm_compare.py`, `tools/social_model_compare.py`, `tools/cache_usage_report.py`, `tools/spawn_agent.sh`, `tools/opencode_session.sh`, `tools/muse_session.sh`, `tools/venice_session.sh`, `tools/claude_personal.sh` | `model_routing_quota` | **Kimi** | Qwen4 Max | Matching offline tests (`tests/test_go_usage.py`, `tests/test_musage.py`, `tests/test_usage_check.py`, `tests/test_llm_provider.py`, `tests/test_article_model_compare.py`, or the route/price/limit invariant test) with expected values; no paid API call |

### 3.6 Database

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `db/migrations/**` (all `.sql` migrations and helper `.py` such as `2027_02_22_backfill_applied_refs.py`) | `database_migration` | **Kimi** | Qwen4 Max | `python3 -m db.migrate status` clean; `init_db` mirror parity/readback golden check; migration apply/readback expected rows/types and idempotency check; destructive/non-additive/semantic changes stay Kimi. Non-`.sql` files under `db/migrations/**` (e.g. Python backfills) always stay `database_migration` → Kimi, even with `--additive-migration` |
| `db/migrations/**` **only `.sql`** with explicit `--additive-migration` confirmation that the SQL is strictly additive (`CREATE`/`ADD` only) | `database_additive_migration` | **GLM** (happy-path additive plumbing only, and only with `--golden-path` evidence named; otherwise **Kimi**) | GLM-5.3 recheck | `python3 -m db.migrate status` clean; `init_db` mirror parity/readback golden check; expected readback rows/types; no `DROP`/`DELETE`/`UPDATE`/`ALTER COLUMN` type/rename/semantic rewrite. Missing golden-path evidence, tests/other Kimi surfaces, or mixed substantive simple types (e.g. `config_wiring_simple` + this) fail closed to Kimi |
| `db/**` core — `db_handler.py`, `migrate.py`, `init_db.sql`, `seed_clean_db.py`, `franchises.py`, `llm_usage.py`, `run_sql.py`, `backup_db.sh`, `restore_db.sh`, `clear_news_feed.sh`, `backups/**` | `database_core` | **Kimi** | Qwen4 Max | DB/query/CRUD/import fixture or golden test with expected rows/types; `init_db` parity when schema changes; scratch/in-memory DB only, never a live database |

### 3.7 Pipeline / save ingestion / simulation loop (`pipeline_ingest_save` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `pipeline/**` — `weekly_engines`, `watch_save`, `weekly_freeze`, `load_save`, `load_transactions`, `coach_link`, `contracts`, `draft_board`, `draft_results`, `drift_check`, `game_launch`, `ingame_resume`, `ingest_prospects`, `league_office`, `league_office_mirror`, `league_office_personality`, `money`, `mod_packs`, `notify`, `presentation`, `prospect_ratings`, `retirement_edits`, `retirement_window`, `save_tryouts`, `scouting_tryouts`, `snapshot_players`, `trade_moves`, `transactions_parse`, `capture_matching`, `colleges`, `commentary_names`, `madden_player_edit`, `assets/**`, `gpu_queue/**`, `save_reader/**` (incl. `test/**`) | `pipeline_ingest_save` | **Kimi** | Qwen4 Max | Offline fixture/golden test or snapshot-smoke check named in the HANDOFF with expected tables/rows/receipts; save-write changes also need `tools.offseason_check` tables where applicable; never a live PC/database in audit |

### 3.8 Personality (`personality_social_sim` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `personality/**` — traits, evolution, features, contract/coaching policy context, relationships, memory provenance, persona state | `personality_social_sim` | **Kimi** | Qwen4 Max | Personality contract/evolution/feature golden tests and fixture receipts with expected values; no live model call |

### 3.9 Image generation and QA (`image_generation` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `forgecore/**`, `faceforge/**`, `swapforge/**`, `headshots/**` (incl. `body`, `facescan`, `local`, `portrait_converter`, `portraits`), `tools/portrait_*.py`, `tools/headshot_*.py`, `tools/body_*.py`, `tools/likeness.py`, `tools/appearance_*.py`, `tools/character_sheets.py`, `tools/coach_portrait_pack.py`, `tools/build_coach_donor_library.py` | `image_generation` | **Kimi** | Qwen4 Max | Offline fixture/golden test and recorded JSON summary (e.g. `docs/reference/SWAPFORGE_FIXTURE_SUMMARY.json`, `SWAPFORGE_QUALITY_SUMMARY.json`, `SWAPFORGE_COMPOSITE_SUMMARY.json`) with expected values; no image rendering/network call in audit |

### 3.10 PC / Madden / mods / presentation harness (`pc_madden_harness` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `tools/madden_pilot/**` (agent, assets, capture, catalog, checks, corpus, cpu_ocr, framediff, header_band, jobs, navigate, observe, occlusion, recovery, screens, seat2_bridge, sim, spike, step_advance, trace, vision, vision_bench, vlm_schema, win, win_agent, requirements-win.txt), `tools/mmc_harness/**` (MmcHarness.cs, build.sh, boxed_values, packaging_probe, primetime_merge_check, win_hidden, recipes/**, research/**), `tools/mod_builder/**`, `tools/mod_check/**`, `tools/mod_update_watch/**`, `tools/presentation_builder/**`, `tools/offseason_check/**` (checks, e2e, invariant, report, safety, save_wiring.mjs, scratch, timelines), `tools/phone_sim/**` (server.mjs, lib/**, test/**), `tools/training/**`, `tools/fbmod_conflicts.py`, `tools/fbmod_inspect.py`, `tools/franchise_mod_inventory.py`, `tools/spike5_offline_replay.py`, `tools/madden_failures.py`, `PC_MODS/**` | `pc_madden_harness` | **Kimi** | Qwen4 Max | Offline fixture/stub test for the harness/pilot/mod logic (e.g. screen-catalog/corpus or guarded-navigation fixture); recorded screen/catalog check when applicable; no live PC/Madden run in audit |

### 3.11 Coordination / agent tooling (`coordination_tooling` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `tools/mu_coord/**` (`__main__`, `client`, `mcp`, `migrate_board`, `reconcile`, `render`, `schema`, `server`, `store`), `tools/agent_board_*.py`, `tools/agent_board_*.sh`, `tools/context_check.py`, `tools/coord_daemon.sh`, `tools/agy_batch.sh`, `tools/liveliness_experiment/**` | `coordination_tooling` | **Kimi** | Qwen4 Max | Offline `tests/test_mu_coord_*`, `test_agent_board_*`, `test_context_check*`, board-tool fixture tests with expected results; no live coordination DB write in audit |

### 3.12 Agent policy, skills and decisions (`agent_policy_docs` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `AGENTS.md`, `CLAUDE.md` (symlink), `.mcp.json`, `.claude/**` (`settings.json`, `agents/**`, `skills/**`), `.agents/**` (project skills), `.opencode/**` (`opencode.json`, `agents/**`, `plugins/**`, `skills/**`), `docs/reference/AGENTS.md`, `docs/reference/OPEN_DECISIONS.md`, `docs/reference/AUDIT_ROUTING.md`, `docs/reference/COMMIT_AUDIT.md`, `docs/reference/ACCEPTANCE_CHECKS.md` | `agent_policy_docs` | **Kimi** | Qwen4 Max | Doc/policy invariant tests and board/skill checks that cover the rule change; routing-table tests where relevant |

### 3.13 Audit tooling (`audit_tooling` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `tools/commit_audit.py`, `tools/commit_paths.py`, `tools/audit_routing.py`, `tools/audit_routing_rules.json`, `tools/git-hooks/**` | `audit_tooling` | **Kimi** | Qwen4 Max | `tests/test_commit_audit.py` / `tests/test_commit_paths.py` / `tests/test_audit_routing.py` and the routing matrix golden cases |

### 3.14 Data, captures and assets (`data_assets` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `data/**` (except `data/tuning/**` → `tuning_sim`), `captures/**`, `modified_franchises/**`, `docs/canonical_profiles/**` (`appearances`, `cast`, `series`, `state`), root `CAREER-*` save files | `data_assets` | **Kimi** | Qwen4 Max | Seed/verify/fixture comparison or golden check with expected values and source/provenance cited; no live DB/PC read in audit |

### 3.15 Tests and fixtures (`tests_fixtures` → Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `tests/**` (except `tests/test_ui_*` and `tests/test_press_history_entry.py` → `ui_frontend`; `tests/test_press_archive_ui.py` and `tests/test_press_panel_note.py` are Press UI source guards that remain here → Kimi/stricter, matching the D56/SKILL test-file scope) incl. `tests/conftest.py`, `tests/fixtures/**`, `tests/__init__.py` | `tests_fixtures` | **Kimi** | Qwen4 Max | The targeted tests plus the suite covering the changed fixture, with expected results; golden fixtures unchanged unless the intended change is named |

### 3.16 Docs, status and evidence reports (`docs_status` → GLM)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `docs/**` (generic: `in_progress`, `done`, `not_started`, `reference` notes, `sample_articles`, `models`, `_archive`, `agent_board_archive`, etc. except policy docs, `docs/writers/**` and `docs/canonical_profiles/**` above), `PROJECT_SPEC.md`, `README.md`, `AUDIT_LEDGER.md`, `verify_output/**` | `docs_status` | **GLM** when small/isolated + `--golden-path` evidence named; otherwise **Kimi** | GLM-5.3 recheck | Diff read with any doc invariant/spec test that covers it named in the HANDOFF; no behavior changed; if the doc encodes policy/design judgment, route Kimi instead; missing golden-path evidence fails closed to Kimi |

### 3.17 Simple config / wiring (`config_wiring_simple` → GLM, fail-safe Kimi)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| `pyproject.toml`, `requirements.txt`, `pytest.ini`, `.env.example`, `.gitignore`, `.gitmodules`, `tools/phone_sim/package.json`, `tools/phone_sim/config.json` | `config_wiring_simple` | **GLM** when small/isolated + existing golden-path evidence named; otherwise **Kimi** | GLM-5.3 recheck | Existing golden-path test/fixture/smoke named in the builder HANDOFF with expected result (config load/defaults/env precedence test, CLI flag smoke, or golden fixture); if no existing golden-path coverage exists, or `--golden-path` is omitted, fail closed to Kimi K3.1 Pro |

### 3.18 Standalone tool fallback (`tools_utility` → Kimi, fail-closed)

| Surface / modules | Commit type | Initial | Rechecker | Required golden-path evidence |
|---|---|---|---|---|
| Any remaining `tools/**` path not matched above (e.g. `a7_snap_baseline`, `article_factcheck`, `coaching_tree_review`, `college_conferences`, `dossier_*`, `draft_class_*`, `e2_prompt_opt`, `eval_scoreboard`, `facescan_build`, `fact_gate_g2g3_eval`, `latency_spike`, `local_spikes`, `p8_scratch_franchise.sh`, `persona_side_by_side`, `personality_*`, `player_trade_request_preview`, `progression_state_check`, `retirement_*`, `rookie_usage_diagnosis`, `rotation_*`, `save_write_logger`, `seed_verify`, `social_quality_report`, `t35_*`, `trade_flow_measure`, `verify_newsroom`, `verify_session`, etc.; `tools/body_*.py` and `tools/headshot_*.py` are `image_generation` and `tools/mod_builder/**` / `tools/mod_check/**` / `tools/mod_update_watch/**` are `pc_madden_harness`, not this fallback) | `tools_utility` | **Kimi** (fail closed) | Qwen4 Max | Offline unit test/fixture or CLI smoke check named in the HANDOFF with expected result; fail closed to Kimi K3.1 Pro |

### 3.19 Unknown paths (`unknown` → Kimi, fail-closed)

Any path not matched by a rule (new top-level directory, unclassified file) → `unknown`, **Kimi K3.1 Pro**, `fail_closed: true`, necessarily reviewed at complex scope. If the surface recurs, add a rule to `tools/audit_routing_rules.json` and a test case in `tests/test_audit_routing.py`.

---

## 4. Qwen4 Max strict-recheck mode (after Kimi or MiniMax findings)

When Qwen is the strict-scope rechecker after a builder fixes Kimi or MiniMax findings:

- **Scope is strict:** only the changed commit diff, the original finding list and the relevant tests. Never a whole-repo re-audit.
- **Verify every filed finding is actually fixed** — regression/golden checks, expected values, file:line and a repro or rerun of the exact check; do not accept "looks fixed".
- **Also look for logic/data bugs the primary auditor missed** in the changed diff and its immediate call paths (the second half of the recheck).
- **Any remaining issue or missed logic/data bug:** post the full fix brief as a HANDOFF and launch a **new, fresh DeepSeek builder session** (`tools/spawn_agent.sh <builder-label> deepseek "Your session label is <builder-label>. Read the board and pick up HANDOFF M-<n> addressed to <builder-label>."`); say why on the board first and give the new label. **Never re-arm or continue an old builder session.** Then Qwen rechecks again.
- A missed logic/data bug that shows Kimi missed the class of defect is a **primary-tier failure** → tell the orchestrator/JR and escalate the work to the elite tier.
- Two or more fresh builder rounds on the same finding/class = repeated failed recheck loop → escalate to elite.
- Stats are usually 91% of tokens: keep report/HANDOFF context small, use pinned worktree diffs and `python3 -m tools.go_usage --model qwen4-max` before/after; Qwen's $15/month limit does not allow whole-repo contexts.

---

## 5. Worked examples

| Example commit | Paths (CLI input) | Classifier result | Initial auditor | Rechecker | Escalation | Golden-path evidence the builder must name |
|---|---|---|---|---|---|---|
| **Config tweak** | `pyproject.toml` (or `requirements.txt`, `.env.example`) | `config_wiring_simple`; `--golden-path "tests/test_llm_provider.py: 12 passed"` | **GLM-5.3** | GLM-5.3 | no | Exact config/defaults/env-precedence test or CLI smoke + expected result; if none exists → Kimi |
| **Wiring** | `tools/phone_sim/config.json` or `tools/phone_sim/package.json` + `--golden-path "config/CLI smoke: passed"` | `config_wiring_simple` | **GLM-5.3** | GLM-5.3 | no | Existing golden-path fixture/CLI smoke covering the wiring, expected result; no behavior-policy judgment; no `--golden-path` → Kimi |
| **UI / layout change in Mu Network** | `Mu_Network/src/App.tsx`, `Mu_Network/src/index.css` | `ui_frontend` | **MiniMax M4** (max reasoning) | Qwen4 Max | no | Existing UI smoke/golden check (`tests/test_ui_*`, `tools/ui_layout_check.mjs --selftest` or recorded layout run) + expected pass; routes/pages/JSON shapes |
| **Engine/tuning change** | `engines/tuning/season_loop.py`, `engines/progression.py` | `tuning_sim` | **Kimi K3.1 Pro** | Qwen4 Max | no | Named target band/golden fixture + before/after measurement; engine fixture expected rows/order/contracts receipts; never GLM |
| **Newsroom prompt/model/fact-gate** | `newsroom/fact_gate.py`, `newsroom/quote_ledger.py`, `newsroom/opinion_desk.py` | `newsroom_editorial` | **Kimi K3.1 Pro** | Qwen4 Max | no | Prompt compile → writer/tool-loop stub → fact-gate/T-13 → store/publish → site/API read golden test with expected fields/receipts; `tests/test_article_factcheck.py` etc.; no live model call |
| **Additive migration** | `db/migrations/2027_03_13_add_col.sql --additive-migration --golden-path "db.migrate status clean; init_db parity test passed"` | `database_additive_migration` | **GLM-5.3** (happy-path additive plumbing only) | GLM-5.3 | no | `db.migrate status` clean; `init_db` mirror parity/readback; migration apply/readback expected rows/types; SQL strictly additive. Without `--additive-migration` / `--golden-path`, or with tests/other Kimi/mixed simple surfaces → Kimi |
| **Complex/non-additive migration** | `db/migrations/2027_03_13_rewrite.sql` (no additive flag) | `database_migration` | **Kimi K3.1 Pro** | Qwen4 Max | no | `db.migrate status` clean; `init_db` parity/readback; apply/rollback/idempotency evidence; semantic/provenance logic is Kimi, never GLM |
| **PC / Madden harness change** | `tools/madden_pilot/navigate.py`, `tools/mmc_harness/packaging_probe.py` | `pc_madden_harness` | **Kimi K3.1 Pro** | Qwen4 Max | no | Offline fixture/stub or catalog/corpus check with expected result; recorded screen/catalog check where applicable; no live PC/Madden run in audit |
| **Docs / status update** | `docs/in_progress/PLAN_STATUS.md`, `PROJECT_SPEC.md` (text only) + `--golden-path "doc diff read + spec test: passed"` | `docs_status` | **GLM-5.3** | GLM-5.3 | no | Diff read + any doc/spec invariant test named in HANDOFF; no behavior changed; policy/decision content instead routes `agent_policy_docs` → Kimi; no `--golden-path` → Kimi |
| **Tests-only** | `tests/test_foo.py`, `tests/fixtures/foo.json` | `tests_fixtures` | **Kimi K3.1 Pro** | Qwen4 Max | no | Targeted tests + covering suite expected results; golden fixture unchanged unless intended; test changes alter the safety net so never GLM |
| **Model / allowance routing** | `tools/go_usage.py`, `engines/llm_provider.py` | `model_routing_quota` | **Kimi K3.1 Pro** | Qwen4 Max | no | Route/price/limit invariant tests (`tests/test_go_usage.py`, `tests/test_llm_provider.py`, etc.) with expected values; no paid API call |
| **Repo-wide refactor** | `--paths engines/... --repo-wide` (or `--refactor`, or `--escalate`) | `engine_core` with `escalation_flag: true`, `elite_recommended: true`; `--escalate` used for Qwen-found Kimi miss / repeated failed rounds | **Elite** (Opus 5.5 / Codex / Helium (hydrogen route) / Neon / Argon as routed) | Elite | **yes** | Same evidence standard; escalate only for really complex/large-scale/repeat/missed-bug cases |
| **Mixed UI + engine** | `Mu_Network/src/App.tsx` + `engines/gotw_engine.py` | primary `engine_core`, specialist `ui_frontend`; `fail_closed: true` | **Kimi K3.1 Pro** + MiniMax M4 UI specialist | Qwen4 Max | no | Engine fixture/golden test + UI smoke/golden check; mixed high-risk surfaces fail closed to highest-risk class |
| **Unknown path** | `mystery/thing.xyz` | `unknown`; `fail_closed: true` | **Kimi K3.1 Pro** | Qwen4 Max | no | Add a surface rule if recurring; unknown never qualifies for a lower tier |

Flags can only make routing **stricter**, never looser: `--scope-uncertain`, `--behavior-policy`, `--tuning-judgment`, `--performance`, `--concurrency`, `--security`, `--high-risk` force at least Kimi K3.1 Pro; a GLM-5.3 candidate with no `--golden-path` evidence **fails closed to Kimi K3.1 Pro by default** (D56 M-6088 practical test); `--require-evidence` is kept as a backward-compatible no-op; `--additive-migration` (strictly additive `.sql` only — non-`.sql` files under `db/migrations/**` stay Kimi) and `--ui-scope` must be truthful declarations by the caller; `--refactor`/`--repo-wide`/`--escalate` set the elite tier (elite overrides the GLM evidence gate without a false Kimi fail-closed reason).

---

## 6. Classifier CLI: `tools/audit_routing.py`

Offline, **stdlib-only**, read-only. No network, no database, no PC/Madden access, no paid API and no live model call. It does not change production behavior.

```bash
# paths -> concise text
python3 -m tools.audit_routing --paths Mu_Network/src/App.tsx

# paths -> full JSON (schema audit-routing/v1)
python3 -m tools.audit_routing --paths newsroom/fact_gate.py --json

# repeated path groups and builder-named golden-path evidence
python3 -m tools.audit_routing --paths pyproject.toml --golden-path "tests/test_config.py: 2 passed" --json

# read-only git input (rev-parse verified; git diff-tree --no-renames --name-only -r --root SHA;
# merge commits diff against their first parent via git rev-list --parents)
python3 -m tools.audit_routing --commit 5bcb11c0 --json

# read-only git range (endpoints rev-parse verified; git diff --no-renames --name-only A..B)
python3 -m tools.audit_routing --diff origin/main..HEAD --json

# truthful strict overrides
python3 -m tools.audit_routing --paths db/migrations/2027_03_13_add.sql --additive-migration
python3 -m tools.audit_routing --paths server/api.py --ui-scope
python3 -m tools.audit_routing --paths engines/gotw_engine.py --repo-wide --json
```

**Options:** `--paths PATH...` (repeatable) or `--commit SHA` or `--diff A..B` (mutually exclusive; `--repo DIR` for git commands; option-like (`-`-prefixed) or unresolvable revisions are rejected with exit 2 before git runs), `--rules PATH` (default `tools/audit_routing_rules.json`), `--golden-path EVIDENCE` (repeatable; required for any GLM-5.3 result), `--require-evidence` (backward-compatible no-op), `--additive-migration` (`.sql` only), `--ui-scope`, `--refactor`/`--repo-wide`, `--escalate`, `--scope-uncertain`, `--behavior-policy`, `--tuning-judgment`, `--performance`, `--concurrency`, `--security`, `--high-risk`, `--json`.

**Exit codes:** `0` routed (including fail-closed Kimi results); `2` usage error, unreadable/invalid rules file (JSON syntax or structure), or git failure.

**JSON result fields (`schema: audit-routing/v1`):**

- `inputs` — source (`paths` / `commit` / `diff`), normalized paths, path count, and commit/diff/repo when used;
- `commit_types` / `matched_rules` — every detected type with description, auditor, class, rechecker, paths and matched patterns; sorted by highest risk;
- `primary_type`, `primary_description` — the highest-risk detected type (docs companions do not outrank code);
- `initial_auditor`, `initial_auditor_class`, `rechecker`, `rechecker_class`, `rechecker_mode`;
- `specialists` — MiniMax M4 UI specialist when a commit mixes UI with a Kimi/elite primary surface;
- `escalation_flag`, `escalation_triggers`, `elite_recommended`;
- `golden_path_evidence_required`, `builder_golden_path_evidence`, `golden_path_evidence_supplied`, `evidence_status`;
- `fail_closed`, `fail_closed_reason`, `reasons`, `warnings`, `overrides`.

**Fail-closed behavior:**

- unknown paths → `unknown`, Kimi K3.1 Pro, `fail_closed: true`;
- mixed surfaces with different tiers → highest-risk class, `fail_closed: true` (docs-only companion ignored);
- mixed substantive GLM-5.3 types (e.g. `config_wiring_simple` + `database_additive_migration`) → Kimi K3.1 Pro, `fail_closed: true`;
- `tools/**` unmatched by a specific rule → `tools_utility`, Kimi, `fail_closed: true`;
- high-risk flags / scope uncertainty / behavior-policy / tuning judgment / performance / concurrency / security → at least Kimi, never GLM/MiniMax;
- large changes (default ≥20 changed paths or ≥5 top-level surfaces; docs, simple config and additive migrations count too; the docs-only companion exclusion applies only to the mixed-surface tier check) → Kimi default, `escalation_flag: true`, `fail_closed: true`;
- any GLM-5.3 candidate without `--golden-path` evidence → Kimi K3.1 Pro, `fail_closed: true` (default; `--require-evidence` is a backward-compatible no-op);
- `--additive-migration` on a non-`.sql` path under `db/migrations/**` → stays `database_migration`, Kimi;
- explicit `--refactor`/`--repo-wide`/`--escalate` → elite tier with `escalation_flag: true` (no false Kimi evidence fail-closed reason).

**Rules config:** `tools/audit_routing_rules.json` (`schema: audit-routing-rules/v1`) is an ordered list of surfaces (`type`, `auditor`, `description`, `patterns`, `evidence`), `large_change` thresholds (`max_paths`/`max_surfaces` must be positive non-boolean integers), and `migration_additive` (strictly additive `.sql` only). `patterns`/`evidence` must be non-empty lists of non-empty strings. Adding a repo surface: add/reorder a rule, add path tests in `tests/test_audit_routing.py`, and update §3 of this document. If the rule file is missing, syntactically invalid or structurally malformed, the CLI exits 2 with one `audit_routing: …` line rather than guessing a lower tier.

---

## 7. Existing tests and pointers

- `tests/test_audit_routing.py` — 138 offline tests covering path→type mapping for every surface, UI/Mu Network → MiniMax, small config/wiring/docs → GLM-5.3 only with named golden-path evidence (missing evidence fails closed to Kimi by default; `--require-evidence` is a no-op), tuning/newsroom/fact-gate/quote/Opinion Desk → Kimi, database migrations default Kimi / additive `.sql` GLM (non-`.sql` helpers stay Kimi; mixed substantive GLM types fail closed), mixed and unknown fail-closed, large-change (including docs/config/additive migrations) and escalation flags, high-risk flags, `--refactor` elite without a false Kimi fail-closed reason, `--commit` merge first-parent / `--diff` `--no-renames` in throwaway repos, git option-injection rejection, malformed rules JSON exit 2, and CLI errors.
- `.claude/skills/audit/SKILL.md` — D56 tier policy, practical routing test, GLM-5.3 checklist, Qwen strict-recheck mode, MiniMax scope and quota rules.
- `.claude/skills/primary-auditor/SKILL.md` — OpenCode Go primary-auditor model startup and inboxes `kimi`, `qwen`, `minimax`, `glm53`.
- `docs/reference/OPEN_DECISIONS.md` D56 — authoritative decision; D56 wins on any disagreement with this document.
- `AGENTS.md` / `CLAUDE.md` — D56 summary and pointer to this taxonomy (owned by `audit-tier-setup`).
- HANDOFFs M-6085 (D56 setup), M-6087 (golden/happy path definition), M-6088 (practical routing test), M-6089 (this taxonomy and classifier).
