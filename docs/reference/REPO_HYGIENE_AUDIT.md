# Project Mu — Deep Repository Hygiene Audit

**Date:** 2026-12-16
**Baseline commit:** `5e7152f0` (`main`)
**Auditor:** `gemini-4-hydrogen-xhigh` (`hygiene-audit`, `mu_coord` session)
**Mode:** Offline, report-only (`HEAD` untouched; no files deleted or refactored; uncommitted local work preserved)

---

## Executive Summary

Project Mu carries significant evolutionary layering across four distinct eras — **v0** (Twitch stream capture + Streamlit dashboards + Redis events), **v1** (PS5 Remote Play via `chiaki-ng` + Apple Vision / Gemini OCR + root capture/extract scripts), **v2-teleport / mu-history** (dropped when switching to the fresh 2034 PC save), and **v3 dossier pilot** (`P8-05` cancelled 2026-11-12) — alongside current **PC v2/v2+** production systems (`watch_save.py`, `load_save.py`, `pc_save_reader.mjs`, `save_writer.mjs`, `engines/`, `newsroom/`, `Mu_Network/`, `server/`, `tools/madden_pilot/`, `tools/mu_coord`, `tools/phone_sim/`, `tools/mmc_harness/`).

While [`AUDIT_LEDGER.md`](../../AUDIT_LEDGER.md) (2026-10-29 to 2026-11-10) catalogued Tiers 1–5 and added `@AUDIT-STATUS` markers, **almost none of the tagged dead files were actually removed**, leaving ~85+ MB of confirmed obsolete or root-bloat artifacts, corrupted and drifted sections in [`PROJECT_SPEC.md`](../../PROJECT_SPEC.md), 60 actionable stale `docs/in_progress/` / `docs/not_started/` path references, and several dangerous **active back-edges** where live PC-era modules (`pipeline/watch_save.py`, `server/debug_api.py`, `pipeline/load_save.py`, `engines/*.py`, `engines/tuning/*.py`, `engines/nfl_history/link.py`, `tools/madden_pilot/header_band.py`) still import files tagged for deletion.

A companion wave-based cleanup proposal has been prepared for JR's approval at [`docs/not_started/REPO_HYGIENE_PLAN.md`](../not_started/REPO_HYGIENE_PLAN.md).

### Tracked Repository Footprint (`git ls-files`)

| Area | Tracked Files | Tracked Size | Primary Composition / Notes |
|---|---:|---:|---|
| `tests/` | 916 | 121.03 MB | Dominant share is screenshot PNG fixtures in `tests/fixtures/` |
| `static/` | 1,695 | 82.14 MB | 1,694 player WebP cutouts (`static/players/`) + `.gitkeep` |
| `<root>` | 16 | 75.80 MB | `backup_latest.sql` (73.10 MB), `PROJECT_SPEC.md` (2.33 MB), `madden_capture.py`, `extract.py`, 3× identical agent instruction files |
| `docs/` | 462 | 15.56 MB | 106 `docs/done/` plans, reference logs/PDFs, `CLOSE_OUT_CHECKLIST.md` (170 KB), `WAKEUPS.md` (111 KB) |
| `data/` | 45 | 9.95 MB | Binary CFB draft classes (`7.66 MB`), `tuning/frozen.json` (1.13 MB), `history/` CSVs (`nfl_*`, `rosters_2026.csv`, `start_2026.csv`) |
| `tools/` | 202 | 4.87 MB | Operational CLI/pilot/coord/MMC harnesses + mixed one-off probes & repairs |
| `engines/` | 211 | 4.80 MB | Quantitative analytics + tuning + dead `engines/history_backfill/` (`11` files) |
| `newsroom/` | 194 | 3.51 MB | Agent swarm newsroom & fact-gate runtime |
| `pipeline/` | 124 | 2.37 MB | Active PC save ingestion (`load_save.py`, `watch_save.py`, `save_reader/`) + unpruned v0/v1/teleport shims |
| `Mu_Network/` | 132 | 1.74 MB | React 19 + TypeScript UI (zero orphaned source files across 110 files) |
| `db/` | 175 | 0.98 MB | `init_db.sql` + 154 `.sql` + 10 `.py` migrations + `seed_clean_db.py` + `db_handler.py` |

*(Plus tracked submodule `MuPhone` at root and `.agents/skills/musage` symlink/directory.)*

---

## 1. `PROJECT_SPEC.md` vs. Code Alignment

[`PROJECT_SPEC.md`](../../PROJECT_SPEC.md) (2,444,546 bytes / ~2.33 MB) has both structural line corruption and substantial content drift relative to the codebase at `5e7152f0`.

### 1.1 Literal Line Corruption (`HIGH`)
1. **`PROJECT_SPEC.md:1045`** (section summarizing `docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md`) is truncated mid-word at `**back in in_progre`.
2. **`PROJECT_SPEC.md:953`** (section summarizing `docs/done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md`) has the severed remainder of line 1045 spliced onto its tail, corrupting that line (`...plate path retiress after audit-c1 M-2153...`).

### 1.2 Contradictory / False Prose (`HIGH`)
- **`PROJECT_SPEC.md:25`:** Claims `AGENTS.md` is a `relative symlink to CLAUDE.md, tracked by Git` and omits `GEMINI.md`. In reality all three (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`) are tracked as three separate 18,155-byte regular files (identical SHA-256 `8230447c2637f06d11f759394a356833f6a292f849a8dfbdbbaeb3506b567e29`), and all three start with `# Project Mu — Claude Instructions`.
- **`PROJECT_SPEC.md:204`:** Claims `pipeline/save_reader/` is `not wired into the pipeline yet`, despite `pipeline/watch_save.py:100` invoking `pc_save_reader.mjs` and `pipeline/load_save.py`, `league_office.py`, and `save_writer.mjs` actively consuming and editing saves.
- **`PROJECT_SPEC.md:938`:** Lists `AGENT_COORDINATION_V2_PLAN.md` under `docs/done/` while its trailing sentence still reads `"Remains in in_progress/ until MU_COORD_PROJECTION_MODE=render..."`.
- **`PROJECT_SPEC.md:1148`:** States `"Research follows docs/not_started/DYNAMIC_PRESENTATION_MOD_PLAN.md"`, even though dynamic presentation work was superseded by [`docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md`](../in_progress/OWNED_PRESENTATION_MOD_PLAN.md) and active working-tree handoff/research docs (`DYNAMIC_PRESENTATION_HANDOFF.md`, `DYNAMIC_PRESENTATION_RESEARCH.md`).
- *(Accuracy note: `PROJECT_SPEC.md:27` describing `tools/phone_sim/server.mjs` as `to build` IS currently accurate per wave 1-of-3 status.)*

### 1.3 Stale Plan Paths & Obsolete v0/v1 Operational Docs (`MEDIUM`)
- **Stale `docs/in_progress/` references in spec:** `PROJECT_SPEC.md:223` (`SAVE_CAPACITY_PRUNE_PLAN.md`), `:2266` (`ARTICLE_FACT_GATE_PLAN.md`), and `:3195` (`ARTICLE_FACT_GATE_PLAN.md`) — both plans now reside in `docs/done/`.
- **Legacy runbooks/instructions left live:**
  - `:1177` directs `./db/restore_db.sh backup_latest.sql` and tells Linux runs to `--ignore` `test_pipeline_upgrades.py` and `test_team_overalls.py`.
  - `:1184` & `:2710` document dead `python3 -m pipeline.main`.
  - `:1193` documents `OBSOLETE_FRESH_SAVE` `pipeline.teleport`.
  - `:1226-1229`, `:1978-2027` document `OBSOLETE_FRESH_SAVE` `history_backfill`, `load_career_totals`, and history staging schema tables (`history_team_arc`, `history_player_lines`, `history_player_rows`, `player_career_totals`).
  - `:1232`, `:1234-1238` still carry full operational sections for `weekly_capture.py`, `madden_capture.py`, `extract.py`, `load_capture.py`, and `resolve_player.py`.

### 1.4 Missing from Repository Layout (`MEDIUM`)
Tracked files/modules missing from the spec's Repository Layout tree:
- Root submodule config `.gitmodules`
- Pilot & appearance tooling: `tools/madden_pilot/header_band.py` (1,282L, commit `bb90bd0c`), `tools/appearance_packets.py` (258L), `tools/appearance_viewer.py` (212L)
- Offseason verification package: `tools/offseason_check/{checks,e2e,invariant,safety,scratch,timelines}.py`
- Draft classes: `data/draft/classes/CAREERDRAFT-CFB2027`, `CAREERDRAFT-CFB2028`, `CAREERDRAFT-CFB2029` and their `.manifest.json` sidecars
- Save-reader & simulator tests/locks: `pipeline/save_reader/package-lock.json` and 7 newer `pipeline/save_reader/test/*.test.mjs` files (25 test files total now exist), `tools/phone_sim/test/` (`8` files)
- Owned presentation harness probes: `tools/mmc_harness/recipes/dynamic_presentation_{clone,hud,native,teamid}_probe.json`
- Unindexed docs/templates/debug leftovers: individual `docs/models/*.md` (`9` files), `docs/reference/Gemini_Conversation.pdf`, `docs/reference/Gemini_NFL-Finances-and-Contender-Dynamics_20261031-1900.pdf`, `pipeline/templates/*.png`, `tools/debug/*.py`

---

## 2. Dead Code, Unexecuted `AUDIT_LEDGER.md` Tiers 1–5 & Hazardous Back-Edges

[`AUDIT_LEDGER.md`](../../AUDIT_LEDGER.md) remains largely **unexecuted** except for two 2026-10-30 decouplings (`pipeline/madden_player_edit.py` extracted from `teleport.py`; `visual_edits.mjs` static import stripped from `save_writer.mjs`), three removed Tier-2 root artifacts (`WEEKLY_RUN`, `Panthers Full History.pdf`, `PROGRESS.md`), and the resolved `db/seed_clean_db.py:249-250` cleanup (`DELETE FROM franchise_records WHERE source <> 'NFL'; DELETE FROM league_record_entries WHERE source <> 'NFL';`, resolving the old `AUDIT_LEDGER.md:183` seed warning).

### 2.1 Critical Hazardous Back-Edges (`HIGH` — Must Decouple Before Deleting Targets)

| # | Tagged-Obsolete Target | Active Importers Found | Symbols Required by Active Code |
|---|---|---|---|
| **B1** | `engines/history_backfill/sources.py` (357L, `OBSOLETE_FRESH_SAVE`) | `engines/tuning/decision_targets.py:51`, `engines/tuning/targets.py:40` | `CACHE_DIR`, `NFLVERSE`, `_get`, `sum_career` (`ortools` is ONLY used in `engines/history_backfill/team_arc.py:56`) |
| **B2** | `pipeline/attribute_reader.py` (626L) + `pipeline/attribute_digits.json` (`OBSOLETE_FRESH_SAVE`) | `tools/madden_pilot/header_band.py:97-106` | `load_templates` reading `pipeline/attribute_digits.json` for pilot numeral detection |
| **B3** | `pipeline/weekly_capture.py` (1,460L, Tier 4 `LEGACY_SHIM`) | `pipeline/watch_save.py:87-94`, `server/debug_api.py:34-49,75,856`, `Mu_Network/src/DebugPage.tsx:47-57`, plus **20 test files** (18 importing `weekly_capture`, `tests/test_watch_save.py:2550-2552` mocking it, `tests/test_debug_api.py:232,329` asserting CLI args) | `run_offseason_start_engines`, `run_weekly_engines`, `step_articles`, `step_preseason_engines`, `step_rookie_headshots`, `WeekStopped`, `step_gm`, `step_street_fa`, `step_season_ledger`, `step_gm_rollover`, `step_scouting_season`, `CAPTURES`, `capture_done`, `extract_done`, `folder_mode`, `#debug` `JOB_KINDS` CLI entrypoint |
| **B4** | `pipeline/load_capture.py` (1,784L, Tier 4 `LEGACY_SHIM`) | **8 active `engines/` modules** (`dev_quality.py:321`, `draft_room.py:673`, `fo_quality.py:269`, `fo_standing.py:135`, `inbox/__main__.py:46`, `inbox/scan.py:187`, `scouting_engine.py:986`, `scouting_reports.py:631`), `pipeline/load_save.py:92,1220`, plus **11 test files** (`test_p5_11_shadow_observability.py`, `test_scout_directors_e2e_pg.py`, `test_coaching_carousel_db.py`, `test_scouting_v210_wiring.py`, `test_watch_save.py`, `test_personality_draft_lifecycle.py`, `test_rookie_season_stamp.py`, `test_season_name_slips.py`, `test_personality_staff_lifecycle.py`, `test_injuries.py`, `test_team_overalls.py`) | `DSN` (already duplicated in `pipeline/load_save.py:99`), `team_line_totals(cur, game_id, team_id)` (line 1139), plus `CLASS_ENTRY_SCHEMA` / `class_personality` in `test_personality_draft_lifecycle.py` and test monkeypatching of `load_capture.DSN` |
| **B5** | `data/history/*` (listed for prune in `AUDIT_LEDGER.md §3b`) | `engines/nfl_history/link.py:36` reads `rosters_2026.csv`; `engines/tuning/progression_fit.py` & `progression_long.py` read `nfl_careers_through_2025.csv`; `engines/nfl_history/` & `engines/nfl_mirror/` read `nfl_awards_1999_2025.csv`, `nfl_link_overrides.csv`, `nfl_staff_changes_2026.csv`, `nfl_trades_2026.csv` | **Only `data/history/start_2026.csv` (2,016 B) has zero non-`history_backfill` callers.** All 6 other CSVs remain live dependencies! |

### 2.2 Status Correction on Misclassified Modules vs. `AUDIT_LEDGER.md`
- **Re-classified ACTIVE (must NOT delete):**
  - `pipeline/capture_matching.py`: imported by `engines/front_office.py`, `pipeline/load_save.py`, `pipeline/load_transactions.py`, `pipeline/draft_results.py`, `pipeline/transactions_parse.py`, `tests/test_capture_matching.py` (contains only a comment mentioning `madden_capture.norm_pos` at line 256).
  - `pipeline/money.py`: imported by `pipeline/load_transactions.py`, `tests/test_load_transactions.py`, `tests/test_money.py`.
  - `pipeline/transactions_parse.py`: imported by `engines/front_office.py`, `pipeline/load_transactions.py`, `tests/test_trade_moves.py` (contains only comments mentioning `madden_capture` at lines 10, 26).
  - Kept as documented in ledger: `pipeline/{contracts,trade_moves,ingest_prospects,draft_board,draft_results,notify}.py` and `engines/game_stat_generator.py`.
- **Newly confirmed OBSOLETE despite "Kept" label in `AUDIT_LEDGER.md:42,170` & `PROJECT_SPEC.md:144`:**
  - `pipeline/teleport_draft.py` (341L) + `tests/test_teleport_draft.py` (252L): **0 active callers**. Only imported by dead `pipeline/teleport.py:282,298` and its own unit test; superseded by [`docs/done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md`](../done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md) (`pp. 41, 66`) and `draft_tables.mjs` / `draft_class_fit.py` / `draft_class_store.py`.

### 2.3 Tiers 1–5 & Cancelled V3 Dossier Inventory

| Group | Files / Assets | Status & Callers |
|---|---|---|
| **Tier 1 (`PRUNE_FILE v0`)** | `dashboards/{__init__.py (2L), admin_dashboard.py (308L), espn_dashboard.py (177L)}`; `pipeline/{main.py (476L), ingest_stream.py (129L), sort_video.py (150L), batch_historical.py (164L), batch_menus.py (253L), template_classifier.py (109L), roster_scanner.py (138L), schedule_scanner.py (154L), heal_roster.py (181L)}`; `pipeline/templates/*.png` (10 files, 94.1 KB) | **Zero active or test callers.** Only comments/spec cite `pipeline.main` (`newsroom/media_guard.py:35`, `newsroom/weekly_run.py:7`, `PROJECT_SPEC.md:1184,2710`). |
| **Tier 2 (`PRUNE_FILE v0/v1`)** | `tools/{vision_cells.py (80L), vision_dump.py (76L)}`; `tools/debug/{__init__.py, debug_flicker.py, extract_schedule_weeks.py, read_block_17.py, validate_draft_recap_flow.py}` | **Zero callers.** (`WEEKLY_RUN`, `Panthers Full History.pdf`, `PROGRESS.md` already deleted.) |
| **Tier 3 (`db/db_handler.py`)** | `db/db_handler.py:4,7-8,11-15,48-438`; `pipeline/tombstone.py` (47L); `pipeline/__init__.py` (3L); `tests/test_db.py` (44L); `tests/test_records_engine.py:407-480` | `DatabaseHandler()` opens `self.redis_client` on every instantiation even though all ~25 active `engines/` & `newsroom/` callers only read `.db_conn_info` or `.get_current_league_state()`. Still imports dead `pipeline.ocr_extractor` & defines 7 `@tombstone` methods. Note: 12 active non-test callers still construct `DatabaseHandler`. |
| **Tier 4 Leaves (`LEGACY_SHIM v1`)** | `madden_capture.py` (4,541L), `extract.py` (1,302L), `pipeline/{ocr_extractor.py (292L), resolve_player.py (451L), ir_returns.py (141L), extract_draft_results.py (323L), extract_prospects_ocr.py (686L), extract_team_overalls_ocr.py (308L), extract_transactions_ocr.py (207L), extract_injuries_ocr.py (497L)}`, `engines/backfill_team_stats.py` (84L), `tools/{check_capture_load.py (82L), rebuild_backfill.py (69L)}`, `db/migrations/migrate_{db,player_stats,season_stats,super_bowl_week}.py`, plus v1-only tests (`test_madden_capture.py`, `test_madden_capture_contracts.py`, `test_extract_prospects_ocr.py`, `test_ir_returns.py`, `test_pipeline_upgrades.py`, `test_team_overalls.py`, `test_load_capture.py`, `test_load_capture_contracts.py`, `test_weekly_capture*.py` after `U3`/`U8` extraction) | **Zero active production callers** (outside `ocr_extractor` in `db_handler.py` & `load_capture`/`weekly_capture` handled via B3/B4). Note: `pipeline/extract_draft_board_ocr.py` and `pipeline/extract_draft_recap_ocr.py` do not exist. |
| **Tier 5 Leaves (`OBSOLETE_FRESH_SAVE`)** | **Teleport:** `pipeline/{teleport.py (304L), teleport_contracts.py (147L), teleport_appearance.py (178L), character_visuals.py (432L), load_attributes.py (227L), attribute_reader.py (626L) [after B2]}` + `pipeline/save_reader/{visual_edits.mjs (284L), test/visual_edits.test.mjs (117L)}` + `tests/test_teleport{,_appearance,_contracts,_release}.py` + `tests/test_{attribute_reader,load_attributes}.py` + `tests/fixtures/attributes/` (3 files, 1.43 MB). **History Backfill:** `engines/history_backfill/` (11 modules) [after B1], `pipeline/load_career_totals.py` (259L), `data/history/start_2026.csv`, `tests/test_history_{career,player_lines,sources,team_arc}.py`, `db/migrations/{2026_10_24_player_id_keys, 2026_10_27_name_casing, 2026_11_21_rename_colliding_players, 2026_11_22_rename_colliding_prospects}.py`, `player_career_totals` + `history_{team_arc,player_lines,player_rows}` tables in `db/init_db.sql:1953-2050`. | All modules in `engines/history_backfill/`, `load_career_totals.py`, and teleport leaves have **zero active production callers** once B1 & B2 are decoupled. *(Missing vs ledger expectations: `test_character_visuals.py`, `test_load_career_totals.py`, `test_history_backfill.py` do not exist.)* |
| **Cancelled V3 Dossier Pilot (`P8-05` cancelled 2026-11-12)** | `tools/dossier_{ab_compare.py (382L), cards.py (132L), offline_eval.py (53L), pilot.py (589L)}` + `tests/test_dossier_{cards.py (58L), pilot.py (481L)}` | **Zero active production callers.** *(Active Draft Central `prospect_dossier` endpoints and `tests/test_db_tools_dossier_facts.py` stay.)* |

### 2.4 Other Code Findings (Single-Occurrence Dead Symbols, UI/Server & Dependencies)
- **13 single-occurrence dead helpers in active modules** (`def` exists once repo-wide with 0 callers/tests):
  - `db/migrate.py:201` (`sql_without_comments`)
  - `engines/compensatory_picks_engine.py:319` (`load_qfas`)
  - `engines/gm_personas.py:298` (`get_gm_persona`)
  - `engines/gm_rationale.py:363` (`write_rationales`)
  - `engines/gm_trade_engine.py:2507` (`template_rationale`)
  - `engines/player_trade_requests.py:355` (`qualification_from_dict`)
  - `engines/progression.py:2167` (`development_report`)
  - `headshots/local/donors.py:147` (`build_all_donor_masks`)
  - `headshots/portrait_converter/dds.py:223` (`rgb_to_565`)
  - `newsroom/fact_gate.py:318` (`clip_brief`)
  - `newsroom/run_context.py:90` (`is_event_visible`)
  - `newsroom/social_writer.py:720` (`assignment_money`)
  - `personality/coaching_trees.py:54` (`batch_of`)
- **`Mu_Network/src/` (110 files) & `server/`:** Zero orphaned components/pages in `Mu_Network/src/`; all 11 sub-routers in `server/` are mounted in `server/api.py`. Only `server/debug_api.py` (`JOB_KINDS`, legacy `pipeline.weekly_capture` CLI) + `Mu_Network/src/DebugPage.tsx` retain v1 job wiring.
- **Dependencies (`requirements.txt` & `.env.example`):**
  - `requirements.txt:15` `redis>=5.0.0` (only `db/db_handler.py` dead branch + `test_records_engine.py` skip guard)
  - `:44` `streamlit>=1.35.0` (only dead `dashboards/`)
  - `:45` `streamlink>=6.7.0` (only dead `pipeline/main.py`, `ingest_stream.py`)
  - `:24` `ortools` (only dead `engines/history_backfill/team_arc.py:56`)
  - `:37-40` `pyobjc-framework-*` (macOS-only v1 OCR/Quartz)
  - `:14` `sqlalchemy` (only `engines/game_stat_generator.py` & dead `tools/{check_capture_load,rebuild_backfill}.py`)
  - `.env.example:21` (`REDIS_URL`), `:32-35` (`CHIAKI_HOST*`).

---

## 3. Stale References Across Code, Docs, Config & Skills

### 3.1 `docs/in_progress/` & `docs/not_started/` Path Sweep (100 total matches)
After `5e7152f0` moved 106 completed plans to `docs/done/` (independently reported by `audit-cp` in `M-5085` / `M-5095`):

| Bucket | Count | Action | Locations |
|---|---:|---|---|
| **Immutable applied SQL migration comments** | 31 | **DO NOT EDIT** (editing alters file SHA-256 -> `applied (comment changed)` in `db/migrate.py`) | `db/migrations/*.sql` |
| **Intentional test/code fixtures** | 9 | **DO NOT EDIT** | `tools/commit_paths.py:24`, `tests/test_commit_paths.py:321,330,339,340,343` |
| **Actionable stale plan paths** | 60 | **UPDATE to `docs/done/` or `docs/in_progress/`** | See exact file list below |

Exact actionable stale path locations (60 occurrences across 38 files, verified at `5e7152f0`):
- **Root/config:** `.env.example:44`; `AGENTS.md:19`, `CLAUDE.md:19`, `GEMINI.md:19`; `AUDIT_LEDGER.md:21,64`; `PROJECT_SPEC.md:223,2266,3195`
- **Data / DB:** `data/draft/classes/README.md:32`; `data/tuning/feature_targets.json:4`; `db/init_db.sql:1760,1834,1852,2281,4151`
- **Docs:** `docs/done/MADDEN_STATS_INGEST_HANDOFF.md:22`; `docs/done/OPENCODE_GO_PIPELINE_PLAN.md:41`; `docs/done/P5_FEATURE_REPORTS_PLAN.md:303,389`; `docs/done/PILOT_STEP_ADVANCE_PLAN.md:277`; `docs/in_progress/OWNED_PRESENTATION_MOD_PLAN.md:242,252` (`not_started/OWNED_PRESENTATION_MOD_PLAN.md` -> `in_progress`); `docs/reference/CLOSE_OUT_STATUS.md:802`; `docs/reference/{COACH_DONOR_PHOTOS,MADDEN_COACH_RECORDS}.md:3`; `docs/reference/GEMINI_4_HYDROGEN_EVALUATION.md:204`; `docs/reference/TUNING_LEAGUE.md:23`
- **Code:** `engines/{coach_hot_seat.py:427, coaching_carousel.py:59,862,1116, gm_rollover.py:451}`; `engines/tuning/{feature_readers_owners.py:3, rotation_probe.py:4}`; `headshots/facescan/{__init__,base_heads,cohort}.py:1`; `newsroom/config/{focus_templates,persona_traits,slider_leans}.json:2`; `newsroom/fact_gate.py:17`; `newsroom/tool_loop/{go_allowance.py:3, openai_loop.py:9}`; `pipeline/save_reader/staff.mjs:2`; `Mu_Network/src/components/personality/personality.css:1`; `tools/{draft_class_store.py:2, go_usage.py:2, personality_inventory.py:26, rotation_space.py:4, ui_layout_check.mjs:5,947,1021}`; `tools/madden_pilot/{catalog.json:4, jobs.py:1902}`; `tools/voice_cast/__init__.py:1`
- **Tests:** `tests/{test_feature_readers_owners,test_owner_tree_shadow_persistence,test_p5_11_shadow_observability,test_p5_shadow_migration,test_personality_inventory_arrivals,test_voice_cast_cast}.py:1`; `tests/test_go_usage.py:3`

*(Note: 5 live docs still cite `docs/not_started/DYNAMIC_PRESENTATION_MOD_PLAN.md`: `PROJECT_SPEC.md:1148`, `OWNED_PRESENTATION_MOD_PLAN.md:242`, `DYNAMIC_PRESENTATION_RESEARCH.md:3`, `CLOSE_OUT_STATUS.md:675`, `OPEN_DECISIONS.md:167` — leave `DYNAMIC_PRESENTATION_RESEARCH.md` untouched while dirty, and update spec/docs once JR settles §8 Q4 / owned-presentation supersession.)*

### 3.2 Stale Code, Fallback & Platform References
- **Dead `pipeline/teleport_appearance.py` line citations:** `headshots/facescan/base_heads.py:36`, `cohort.py:15,58`, `match.py:7,10,15,78,90,97,125`, and `tools/mmc_harness/README.md:77`.
- **Expired `deepseek-claude` fallback** (spec window ended `2026-11-26`): still wired in `CLAUDE.md`/`AGENTS.md`/`GEMINI.md` and `tools/spawn_agent.sh` + `tests/test_spawn_agent.py`.
- **Retired PS5/macOS/Colab/Streamlit tooling refs:** `README.md` (101L) and `docs/USAGE_GUIDE.md` (13 KB) still document macOS + `chiaki-ng` + Streamlit dashboards; `madden_capture` comment-only notes in `pipeline/capture_matching.py:256`, `pipeline/transactions_parse.py:10,26`, `server/debug_api.py:893`.

---

## 4. `tools/` Classification (`202` tracked files, `4.87 MB`)

Because several one-off repairs and benchmark harnesses have dedicated unit tests or active runbook citations, `tools/` splits into **five distinct tiers** rather than one binary keep/delete bucket:

| Category | Meaning | Files | Coupling / Caveat |
|---|---|---|---|
| **A. Dead v0/v1 & Cancelled** | Safe / planned delete | `tools/debug/*` (5 files); `tools/{vision_cells,vision_dump,check_capture_load,rebuild_backfill}.py`; `tools/dossier_{ab_compare,cards,offline_eval,pilot}.py` | Only tests are dead `test_dossier_{cards,pilot}.py`. |
| **B. Completed One-Off Repairs & Donor Builders** | Archive to `tools/_archive/` or remove with tests (JR Q3) | `tools/{repair_double_draft.py (263L), repair_redraft_facts.py (235L), apply_review_decisions.py (746L), build_reviewer_html.py (458L), build_coach_donor_library.py (399L)}` *(+ non-tools: `db/run_sql.py (10L)`, `engines/backfill_team_stats.py (84L)`, `headshots/gen.py (56L)`)* | `tests/test_coach_headshots.py:34` imports `build_coach_donor_library`; `tests/test_builder_119_fixes.py:14` imports `repair_double_draft`; `tests/test_m3757_fixes.py:10-11` imports `repair_double_draft` + `repair_redraft_facts`; `tools/draft_class_fit.py:28` has docstring note citing `repair_redraft_facts`. |
| **C. Completed Runbook / Benchmark Verification Harnesses** | Archive or keep per close-out policy (JR Q3) | `tools/{trade_flow_measure.py (219L), retirement_g4_fixture.py (169L), retirement_stage_census.py (124L), latency_spike.py (202L), rehearse_editorial_flow.py (304L), rehearse_wakeups.py (100L), verify_newsroom.py (445L), save_write_logger.py (216L), franchise_mod_inventory.py (397L), verify_session.sh (27L), p8_scratch_franchise.sh (251L)}`, `tools/liveliness_experiment/{__init__.py,cases.py,run.py}` *(+ non-tools: `tests/a5_mover_table.py (189L)`)* | Each verification script has a matching `tests/test_<name>.py` regression test and/or `docs/reference/` runbook entry. |
| **D. Shelved / In-Research Feature Tools** | Hold until JR Q3/Q4 | `tools/{rookie_usage_diagnosis.py (974L), a7_snap_baseline.py (850L)}` (`A7_ROOKIE_USAGE_PLAN.md` **SHELVED 2026-12-15**; cited by `engines/tuning/decision_targets.py:1133`); `tools/mmc_harness/{packaging_probe.py, primetime_merge_check.py, boxed_values.py}` + `recipes/dynamic_presentation_*_probe.json` (4 files, live research under `OWNED_PRESENTATION_MOD_PLAN`) | Do NOT delete MMC probes while `OWNED_PRESENTATION_MOD_PLAN` is in progress. |
| **E. Active Operational Tooling** | **KEEP** | `mu_coord*`, `coord_daemon.sh`, `commit_paths.py`, `agent_board_*`, `madden_pilot/*` (incl. `first_down_line.py`, `header_band.py`), `phone_sim/*`, `mmc_harness/build_mod.mjs`, `offseason_check/*`, `spawn_agent.sh`, `claude_*`, `opencode_*`, `muse_*`, `usage_check*`, `go_usage.py`, `draft_class_*`, `rotation_space.py`, `ui_layout_check.mjs`, `voice_cast/*`, `personality_inventory.py`, `appearance_{packets,viewer}.py`, `archive_runs.py` | Core coordination, pilot, mod build, tuning, and CI tooling. (`first_down_line.py` is actively tested by `test_madden_pilot_jobs.py:3144`.) |

---

## 5. Repository Root, Binary Bloat & Dirty/Untracked Local Artifacts

### 5.1 Root Clutter & Identical Instruction Triplication
- `backup_latest.sql`: **76,652,451 B (73.10 MB)** — Oct 29 database dump tracked at root (`db/init_db.sql` + `db/seed_clean_db.py` already rebuild clean schemas; `PROJECT_SPEC.md:1177` still points to `./db/restore_db.sh backup_latest.sql`).
- `madden_capture.py`: **208,228 B (4,541L)** & `extract.py`: **61,298 B (1,302L)** — v1 PS5/OCR runners still tracked at repo root.
- `NOTES.md`: **16,061 B (167L)** & `README.md`: **4,032 B (101L)** — legacy notes / macOS+chiaki-ng+Streamlit README.
- `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`: **3 × 18,155 B identical regular files** (`sha256` `8230447c2637f06d11f759394a356833f6a292f849a8dfbdbbaeb3506b567e29`) all starting `# Project Mu — Claude Instructions` (contrary to `PROJECT_SPEC.md:25`'s symlink claim).
- `.gitignore`: ignores `*.sql.gz`, `db/backups/`, `CAREER-*`, `captures/`, `verify_output/`, `PC_MODS/`, `data/*`, **but does NOT ignore root `*.sql`, `*.mov`, or `.claude/settings.local.json`**.

### 5.2 Binary Bloat Breakdown (`tests/fixtures/`, `static/players/`, `data/draft/`)
- **`tests/fixtures/` (`121.03 MB` inside `tests/`):**
  - `pilot_lv/`: **162 files, 59.20 MB** (live pilot PNG frames — actively backing pilot tests)
  - `pilot_playeredit/`: **60 files, 11.95 MB**
  - `pregame_ready/`: **11 files, 11.67 MB**
  - `visual_mod_check/`: **22 files, 8.84 MB**
  - `main_menu_cards/`: **15 files, 7.49 MB**
  - `quit_confirm/`: **7 files, 4.07 MB**
  - `pilot_card/`: **4 files, 3.05 MB**
  - `attributes/`: **3 files, 1.43 MB** *(ONLY obsolete subdir; tied to Tier 5 `attribute_reader.py`)*
  - Remaining 21 subdirs/files total ~3.33 MB (`pilot_franchise_list/` 1.32 MB, `pilot_unknowns/` 0.69 MB, etc.).
- **`static/players/` (`82.14 MB`, 1,694 cutouts + `.gitkeep`):** Actively served by `server/api.py:2818` and `server/napper_api.py:534,...` (`/static/players/{id}.webp`, `robot_avatar.webp`). Note [`docs/reference/PORTRAIT_AGING_EXPERIMENT.md`](../reference/PORTRAIT_AGING_EXPERIMENT.md) (`pp. 68–78`) warns these Oct 29 cutouts carry older ID keys relative to `madden_2036` and will need clean regeneration or cleanup for the canonical fresh run (JR Q7).
- **`data/draft/classes/` (`7.66 MB`):** Three `CAREERDRAFT-CFB2027..2029` binaries (2.55 MB each) + manifests — intentional & active per [`DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md`](../done/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md).

### 5.3 Untracked & Dirty Working-Tree Artifacts (Preserved Untouched)
Do **not** include these in any cleanup commit or automated sweep without explicit JR clearance:
- Dirty modified / submodule state: `MuPhone` submodule (`m`), `docs/in_progress/DYNAMIC_PRESENTATION_HANDOFF.md` (`M`), `docs/in_progress/DYNAMIC_PRESENTATION_RESEARCH.md` (`M`)
- Untracked local files/artifacts (`??`): `.claude/settings.local.json`, 7 × `CAREER-*` save files (~5.66 MB each, git-ignored), `load_draft.mov` (~90.45 MB), 5 × `college_women_profiles*.json` (~644 KB), `docs/reference/AGENT_BOARD_ONBOARDING.md`, `tools/mmc_harness/recipes/dynamic_presentation_packaging_probe.json`, `tools/mmc_harness/research/packaging_boundary_inventory.json` (plus empty untracked `D/` directory)

---

## 6. Orphaned / Superseded `docs/` & `db/migrations/` Nuances

### 6.1 `docs/` Orphaned, Superseded, or Unindexed Bloat
- **Top-level bloat/obsolete docs (`docs/`):**
  - `docs/WAKEUPS.md` (111 KB raw 2035 W17 stdout capture dump)
  - `docs/USAGE_GUIDE.md` (13 KB macOS/`chiaki-ng` v1 setup guide)
  - `docs/OPEN_MODEL_RESEARCH.md` (19 KB — conclusions folded into `docs/done/PC_MIGRATION_PLAN.md` §7)
  - `docs/NARRATIVE_COHESIVENESS_REVIEW.md` (15 KB — Oct 27 2036 narrative snapshot review)
  - `docs/MMC_MOD_SURVEY.md` (10 KB — Oct 28 Discord/teleport survey)
- **Unreferenced `docs/reference/` binaries:**
  - `docs/reference/Gemini_Conversation.pdf` (272.8 KB)
  - `docs/reference/Gemini_NFL-Finances-and-Contender-Dynamics_20261031-1900.pdf` (315.1 KB)
- **Unreferenced `docs/models/` (5 of 9 files have no active spec/code references vs kept models `legacy_floor.md`, `nfl_player_popularity_specification.md`, `proposed_metric_definitions.md`, `base_market_gravity_specification.md`):**
  - `Game of The Week Evaluation Model.md`, `Seasons Played Algorithm.md`, `base_market_gravity.md`, `nfl_team_watchability_index.md`, `unified_nfl_excitement_watchability_and_popularity_specification.md`
- **Superseded / Shelved / Tabled `docs/not_started/` (3 of 4 files):**
  - `A7_ROOKIE_USAGE_PLAN.md` (**SHELVED 2026-12-15**)
  - `DYNAMIC_PRESENTATION_MOD_PLAN.md` (**SUPERSEDED** by `OWNED_PRESENTATION_MOD_PLAN.md` — pending `5e7152f0`-style move/update)
  - `UNBLOCKED_PC_CONTROL_PLAN.md` (**TABLED** — confirm archive/delete with JR)
  - *(Note `REGIONAL_ACCENT_POC_PLAN.md` remains planned.)*

### 6.2 `db/migrations/` Mechanics & Safeguards (`154 .sql`, `10 .py`)
[`db/migrate.py`](../../db/migrate.py) (`lines 347–350`) tracks every applied `.sql` filename + SHA-256 hash in `schema_migrations`:
1. Any DB row in `schema_migrations` whose `.sql` file is deleted from `db/migrations/` is flagged **`"unknown"`** by `migrate.py status` unless `schema_migrations` is also pruned.
2. Any applied `.sql` file whose text (even a comment!) changes is flagged **`"applied (comment changed)"`**.
3. `db/init_db.sql:4360-4455` pre-seeds all 154 `.sql` migrations into `schema_migrations` for fresh DB init.
4. Consequently:
   - **Never edit comments inside applied `.sql` files in isolation.**
   - **`db/migrations/*.py` scripts (`4` obsolete `2026_*` Python data fixers + `4` `migrate_*.py` v0/v1 scripts)** are **not** in `schema_migrations` and can be cleanly removed in Wave 1/2 (`2027_02_22_backfill_applied_refs.py` should stay or be checked as the `2027_*` helper).
   - **Dropping pre-canonical `2026_*` `.sql` migrations and `history_*` staging tables** MUST be done as one coordinated squash pass (`init_db.sql` + `sync-init-db` + DB `schema_migrations` prune across `madden_test`/tuning/fresh DBs), gated on JR Q5.
