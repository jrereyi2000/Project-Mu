# Close-out status inventory — what exists in the repo today

> **Retired-API note (2026-12-16, `OPEN_DECISIONS` D49).** This 2026-11-12/13 snapshot is historical. The paid Gemini
> Developer API was retired on 2026-12-16: the Gemini model routes, explicit fallback, embeddings/vision on Gemini and
> paid Gemini TTS it describes are gone. Current routes: OpenCode Go for text (article writer default `muse-ember-1.1`
> since D55, 2026-12-18; short-call sites `glm-5.3-flash`) or explicit local
> Ollama for text, local Ollama `qwen3-embedding:0.6b` (fail closed) for embeddings, local ComfyUI / Codex subscription /
> Antigravity subscription for images. Antigravity `gemini-4-*` subscription agents/tooling stay.

**Written 2026-11-12 by `deepseek-v4.1-flash (closeout-survey)`**, against `main` at `9278242`.
**Source:** [`docs/CLOSE_OUT_CHECKLIST.md`](../CLOSE_OUT_CHECKLIST.md) (666 lines on 2026-11-13, P0–P9, Appendices A–C).

**Brought current 2026-11-13 by `deepseek-v4.1-flash (fix-closeout-docs-b)`**, against the checklist as it stood
that morning (board M-1162 item 4, `B-2`). The checklist is the authority; this file is the inventory. This pass had
**no database, no PC and no test run**, so every changed row names either the commit I read or the checklist
measurement it rests on, and a row it could not verify that way was left alone. What changed: P8-11, P8-12, P8-16
and P8-17 (tonight's close-out), P1-09's budget, P1-11's apply, and the rows the checklist had already contradicted
(P3-04, P3-08, P4-01, P4-03, P4-04, P5-01, P6-03, P7-00e, P8-04, P8-05, P8-06, P8-06b). Rows still
carrying 2026-11-12 evidence are **not** re-measured by this pass — they are the checklist's to re-tick, not mine.

**Brought current 2026-11-16 by `deepseek-v4.1-flash (builder-25)`** (docs batch, board M-1789), against `main` at
`202b6adc`: **P5-13** (it said NOT FOUND and is not — `31a087b0` with `7e4be81e`/`b8ec481f` builds the owner gate,
so only the shadow measurement is owed), **P8-12** (D29 Q1/Q2/Q3 in `88922802`, the
`franchise_verified`/`franchise_missing` checks N7–N9, `--timeout`'s pre-READY scope and the Seat 1 rule from board
M-1781) and **P8-17** (its findings were already on `main`; the row no longer claims a confirmed root cause,
M-1420's wording). No database, no PC and no test run in this pass beyond the pilot's own offline suite; every
changed row names the commit or the `file:line` it rests on.

**Brought current 2026-11-17 by `deepseek-v4.1-flash (builder-32)`** (bug-fix batch, board M-1828), against `main`
at `aeb78ba3`: **P5-12** (the table still said NOT FOUND; it was built `73959905` and is now wired — `builder-32`
puts the report card's categories in the team dicts `transactions_engine.plan_offers`/`market_needs` hand the
`free_agency_engine` wave, street and UDFA paths, so `facility_sensitivity` can fire; the policy-off path stays
byte-identical because the composite is not passed, proved in `tests/test_transactions_engine.py`). **P5-13** was
re-read against `main`: the gate and its 17 tests are unchanged and nothing offline is left to build — the owed
shadow measurement needs a live/shadow season, which is why its row stays at the shadow-measurement caveat. No
database, no PC; every changed row names the commit or test it rests on.

**Brought current 2026-11-19 by `deepseek-v4.1-flash (builder-80)`** (P8-06a, board M-2127), against `main` at
`9e3fa084`: **P8-06 / P8-06a / P8-06b** — all three decided, P8-06a implemented. The rows and the bullet below now
record D3 (JR 2026-11-13: every decision / short-call site on `glm-5.3-flash` for allowance) and `9e3fa084`'s two
last defaults (`engines/gm_llm.DEFAULT_MODEL`, `newsroom/config/social_desk.json`). No database, no PC; the offline
suite (9296 passed, 69 skipped) is the only measurement in this pass.

This is an **inventory, not an audit**. Auditing is postponed (JR has no Codex quota, board M-0642) and a
DeepSeek-routed session never audits. Nothing here is a verdict on whether a thing is *right*.

## How to read a row

| Status | Means exactly this |
|---|---|
| **IMPLEMENTED** | I read the named file/function/table/flag and it exists and behaves as the checklist describes; where a test is named, it exists and passed in my run. **This is the ceiling — "the code is there and its tests pass."** |
| **PASS** | The item is a live check somebody walked and passed; the report is named on the row. |
| **PARTIAL** | Some of the item exists and some does not; the gap is named. |
| **CANCELLED** | JR cancelled the item; nothing is owed and no work follows from it. |
| **NOT FOUND** | I looked for the named artifact or behaviour and did not find it. |
| **UNVERIFIED-NEEDS-AUDIT** | The artifact exists, but saying whether it is *correct* needs judgement I am not allowed to give. Used only where the item's "done when" is itself a judgement. |

**What I did not do:** no verdicts (no CLOSED / PARTIAL-AUDIT / OPEN), no commit-range review, no correctness
claims, no writes outside this doc and one spec line, nothing on the Madden PC, no plan under `docs/in_progress/`
edited, and no database touched except read-only `SELECT`s and `db.migrate status` on `madden_test` and
`madden_mu2026`.

**Evidence I ran or read today (2026-11-12, ~05:41–05:55 EST):**

- `db.migrate status` on both databases: **`144 applied, 0 pending, 0 drifted, 0 in ledger only`** each;
  `db/migrations/*.sql` = **144 files**.
- `pytest` subset A (21 files: agent loops, scouting, voter, inbox voice, GM talks/trades, annual steps, report
  cards, staff contracts, watcher, retirements, godfather, decision targets, migrate, league office, season loop,
  tuning): **653 passed, 5 skipped**.
- `pytest` subset B (10 files: social desk/quality, press room/agents/wiring, dossier pilot, Go transport, swarm
  capture, article model compare, inbox API): **266 passed** (+9 subtests).
- `pytest` subset C (personality features/CLI/API): **64 passed, 1 skipped**.
- `personality.features show` on `madden_mu2026`: **20 features, every one `off`**, 0 clearances.
- No integration, live-network, Madden or save-writing job was run.

---

## Summary

| Section | Items | IMPLEMENTED | PASS | PARTIAL | CANCELLED | NOT FOUND | NEEDS-AUDIT |
|---|---|---|---|---|---|---|---|
| P0 — decisions | 7 | 6 | 0 | 1 | 0 | 0 | 0 |
| P1 — close the code | 27 | 27 | 0 | 0 | 0 | 0 | 0 |
| P1 §3.5 — plan disposition | 9 | 8 | 0 | 0 | 0 | 1 | 0 |
| P2 — tuning-league infrastructure | 9 | 9 | 0 | 0 | 0 | 0 | 0 |
| P3 — offline tuning | 9 | 5 | 0 | 3 | 0 | 1 | 0 |
| P4 — Madden supersim | 8 | 2 | 0 | 1 | 0 | 5 | 0 |
| P5 — shadow seasons | 14 | 1 | 0 | 0 | 0 | 13 | 0 |
| P6 — clearance/activation/dress rehearsal | 5 | 0 | 0 | 3 | 0 | 2 | 0 |
| P7 — canonical 2026 start | 9 | 3 | 0 | 2 | 0 | 4 | 0 |
| P8 — checkpoint-2 quality of life | 20 | 4 | 4 | 7 | 1 | 4 | 0 |
| P9 — 2026–2033 → 2034 | 4 | 0 | 0 | 0 | 0 | 4 | 0 |
| **Total** | **121** | **65** | **4** | **17** | **1** | **34** | **0** |

Read the total as: **the code-closing phase (P0–P2) is essentially complete in the tree; the tuning and
checkpoint phases (P3–P9) are mostly not started.** All 34 NOT FOUND rows are in P3–P9 except §3.5's one
plan-disposition miss (`FRESH_SAVE_STRATEGY_NOTES.md` still sitting in `docs/in_progress/`).

The first version of this table (2026-11-12) counted 112 items and 49/16/47; both were arithmetically wrong — the
section rows already summed to **121** items — and the four P8 PASS rows were not counted at all. Corrected
2026-11-13 against the rows below, which are the record.

Where a "done" claim rests only on a plan doc or a board message, the row says so. That is the
`IMPLEMENTED but unverified` case the task asked about; it is concentrated in P1/P2, whose plans were written
and merged but not re-checked after later changes.

---

## P0 — Decisions to lock before the programme starts

| ID | One-line ask | Status |
|---|---|---|
| P0-1 | Tuning-before-2026 written into the plans | IMPLEMENTED |
| P0-2 | What "tuned" means — acceptance thresholds | IMPLEMENTED |
| P0-3 | 5 simulated seasons count as tuned | IMPLEMENTED |
| P0-4 | The model (provider settled; model per job open) | PARTIAL |
| P0-5 | Un-hold the three deferrals | IMPLEMENTED |
| P0-6 | The 2026 base save `CAREER-MUBASE` | IMPLEMENTED |
| P0-7 | All personality features `active` at 2026 week 1 | IMPLEMENTED |

**Evidence**

- **P0-1** — `PROJECT_SPEC.md` §1 states the revision; `docs/done/V2_MASTER_PLAN.md:392-403` carries the
  "Revised (JR, 2026-11-08): tuning happens *before* 2026 week 1" block and links the checklist.
- **P0-2** — `docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md` exists with §0 (§0 the two audits), §1 scoring,
  §2 nflverse 2015–2025 decision rates, §4 "not yet computable", §5 "rejected as gates", §7 decisions;
  `engines/tuning/decision_targets.py` exists; `data/tuning/decision_targets.{json,md}` are on disk (dated
  2026-11-08).
- **P0-3** — recorded in the checklist row itself; `data/tuning/progression_fit_seed{0,1,2}.md` were produced
  with 5 seasons / budget 200 (the md headers carry the run settings).
- **P0-4** — **SETTLED**: the provider half is real (`newsroom/tool_loop/openai_loop.py`,
  `newsroom/tool_loop/go_transport.py`, `tools/go_usage.py` all exist; `docs/reference/MODEL_ROUTING_EVALUATION.md`
  is on `main`), and the model-per-job half was decided as P8-06: `glm-5.3-flash` on OpenCode Go writes the
  articles and every decision / short-call site, with `gemini-3.8-flash` kept as the explicit fallback. P8-06a
  (`9e3fa084`, 2026-11-19) moved the last two site defaults (`engines/gm_llm.DEFAULT_MODEL` and
  `newsroom/config/social_desk.json`'s `model`). `engines/llm_provider.py` still answers `gemini` when nothing
  names a provider — that is its caller-agnostic default, not a site default, and every site above names Go.
  **Updated 2026-12-18 (D55):** the article writer default is now `muse-ember-1.1`; the decision/short-call sites stay on `glm-5.3-flash`.
- **P0-5** — all three landed: P1-06 (below), P1-09 (below), P1-07 (below).
- **P0-6** — `data/baselines/CAREER-MUBASE.sha256` and `data/baselines/CAREER-MUBASE.pristine` exist; the
  sha256 pins the PC save path. `madden_mu2026.league_state` = `current_season 2026`, `current_week 1`,
  `madden_league_id 1287775425` (read-only query today), which is the LeagueID the checklist names. The cap
  figures (22,120 raw / 34,120 total) are save-level and not checkable from here.
- **P0-7** — the decision is written (checklist §3.2 / §5 map it to P5–P6). Note the *state* today: 20 features,
  **20 `off`** (`personality.features show` on `madden_mu2026`) — correct for an unstarted P5.

---

## P1 — Close the code

| ID | One-line ask | Status |
|---|---|---|
| P1-01 | Reconcile migration state | IMPLEMENTED |
| P1-02 | Add migration-state tracking | IMPLEMENTED |
| P1-03 | Verify every migration is mirrored in `db/init_db.sql` | IMPLEMENTED |
| P1-04 | Apply migrations to a franchise database | IMPLEMENTED |
| P1-05 | Agent loops U3 wiring | IMPLEMENTED |
| P1-06 | Agent Wire U3 planner | IMPLEMENTED |
| P1-07 | Retirement restore authority (G4) | IMPLEMENTED |
| P1-08 | Free-agency contract-row creation | IMPLEMENTED |
| P1-09 | Inbox latency spike + `llm_compare` gate | IMPLEMENTED |
| P1-10 | Press cloud latency + constants re-check | IMPLEMENTED |
| P1-11 | Scouting-director wiring | IMPLEMENTED (receipt applied 2026-11-13) |
| P1-12 | Voter article alignment | IMPLEMENTED |
| P1-13 | Interview summary voice | IMPLEMENTED |
| P1-14 | SCOUT risers needs-proxy decision | IMPLEMENTED |
| P1-15 | `OPEN_PRESSER` navigation | IMPLEMENTED |
| P1-16 | Carried-talk flag persistence | IMPLEMENTED |
| P1-17 | Carried-talk team accounting | IMPLEMENTED |
| P1-18 | Comp-pick producer wired | IMPLEMENTED |
| P1-19 | Comp-pick article scheduling | IMPLEMENTED |
| P1-20 | Report-card producer | IMPLEMENTED |
| P1-21 | Report-card article scheduling | IMPLEMENTED |
| P1-22 | Staff-contract producer | IMPLEMENTED |
| P1-23 | CPU owner facility-upgrade AI | IMPLEMENTED |
| P1-24 | `watch_save` skips `CAREER-TUNE-*` | IMPLEMENTED |
| P1-25 | Trade-talks replay + transcript review | IMPLEMENTED |
| P1-26 | Retirement rows at the season boundary | IMPLEMENTED |
| P1-27 | Godfather trigger gates, part 1 | IMPLEMENTED |

**Evidence**

- **P1-01** — `db.migrate status` today: `144 applied, 0 pending, 0 drifted, 0 in ledger only` on `madden_test`.
  The checklist's "behind six" list is history; `2027_02_09_init_db_parity.sql` and the wave-3 files are applied.
- **P1-02** — ledger table populated (144 rows); `db/migrate.py` subcommands `status`, `apply`, `baseline`,
  `diff`, `sync-init-db`; `tests/test_migrate.py` passed (subset A).
- **P1-03** — `db.migrate diff` between the two databases reported "Schemas are identical" (board M-0640, and
  `sync-init-db` reported `db/init_db.sql already current (144 migrations)`); `tests/test_migrate.py` green.
- **P1-04** — `madden_mu2026` at 144/0/0, **216 public tables**, `db.franchises list` shows
  `madden_mu2026 league_id=1287775425 name=mu2026 saves=CAREER-MUBASE`; `personality.features show` runs (rc 0)
  and lists 20 features. The checklist's "128 applied" is stale — see Appendix B.
- **P1-05** — `tests/test_agent_loops_wiring.py`, `tests/test_agent_loops_statements.py`,
  `tests/test_agent_loops_promises_wiring.py` all passed; `coach_loop` and `player_loop` are in
  `personality/features.py` `FEATURES`. The "shadow run records CHART/CONTRACT/LEAK" half needs a shadow season,
  which does not exist (P5).
- **P1-06** — `newsroom/social_desk.py` with `--season/--week/--json/--dsn` (`main()` at :3526);
  `tools/social_quality_report.py`; `tests/test_social_desk.py` and `tests/test_social_quality_report.py` passed.
- **P1-07** — `docs/reference/RETIREMENT_G4_RUNBOOK.md`, `verify_output/retirement_g4/proof_draft.json`
  (`kind: retirement-authority-proof-v1`, `fixture_id: g4-2026-11-09`, `schema_version: 7`),
  `verify_output/retirement_g4/census.json`, `tools/retirement_g4_fixture.py`; the signing restore is
  `pipeline/league_office.py:2105 step_restore_retirees`.
- **P1-08** — `pipeline/save_reader/sign.mjs`; `save_writer.mjs:222` opens with `autoUnempty: true`;
  `tests/test_league_office.py` passed. The Node test `pipeline/save_reader/test/sign.test.mjs` exists (not run
  by me — needs the Node harness).
- **P1-09** — `engines/inbox/voice.py:37 INBOX_LLM_BUDGET_S = 10.0` (JR, 2026-11-12; the 4.0 s P1-09 budget is in
  the comment beside it, p50 1.988 s / p95 2.462 s / max 2.501 s — `dc961851`, board M-1011/M-1002); the 10.0 s
  figure is the measured opening line's 7.0 s plus headroom. `tools/llm_compare.py:59-60` has `inbox_reply` and
  `inbox_appraisal`; `docs/reference/P1_LATENCY_AND_INBOX_GATE.md` records the 4.0 s spike figures.
- **P1-10** — same report file, press-cloud section (83 calls, 278,679 in / 9,200 out, $0.0474, 111 s).
- **P1-11** — **IMPLEMENTED, applied 2026-11-13.** `engines/scouting_engine.py:479 reviewed_scout_context` reads
  `persona_lifecycle_batches` for an applied `staff:scout` batch; `scout_reports` gained `team_id`, `scout_id`,
  `voice` (migration `2027_02_11`); `tests/test_scout_director_wiring.py` passed on 2026-11-12. The batch this row
  was missing is now live on `madden_mu2026`: `status "applied"`, batch `54e85384…`, counts `{initialized 0, bound 0,
  retained 0, pending 3236, quarantined 0}`, and after it **1 `persona_lifecycle_universes`, 1
  `persona_lifecycle_batches`, 32 `scout_directors`**, with `reviewed_scout_context` returning the receipt where it
  returned `None` before (checklist P1-11, `7216d332`; the receipt itself was prepared at `d8d375de`). The
  measurement is orchestrator-2's on JR's word; this pass did not query the database. The item's own done-when — a
  scouting run whose report rows carry `scout_id` + `voice` and whose board lean moves — still needs the next
  scouting step to run, which is the pipeline's, not this row's.
- **P1-12** — `newsroom/swarm_dispatcher.py:1464 _ballot_brief`, used at :1589 before the Week 19/22 articles;
  `tests/test_voter_article_alignment.py` passed.
- **P1-13** — `engines/inbox/voice.py:384-385` honours `kind.intent_voice`; `tests/test_inbox_voice.py` and
  `tests/test_inbox_kinds_prospect_scout.py` passed.
- **P1-14** — decision-only item; recorded in the checklist row and no longer in `docs/FOLLOW_UPS.md`; the
  behaviour it describes (needs-weighted `fit`, no strict needs filter) is in
  `engines/scouting_boards.py:86 fit_bias`.
- **P1-15** — `Mu_Network/src/components/franchise/InboxModule.tsx:42` resolves `link_table` to a page and
  `:473` navigates on `OPEN_PRESSER`; `tests/test_inbox_kinds_press.py` exists. The browser click-through is
  P8-08, not this item.
- **P1-16** — migration `2027_02_12_trade_talk_flags.sql`; column exists
  (`gm_trade_negotiations.flags ARRAY`, read-only query); `engines/gm_talks.py:497-502` writes and reads it;
  `tests/test_gm_talks.py` passed.
- **P1-17** — `engines/gm_talks.py:844 resume_talks`, called at `engines/gm_trade_engine.py:2208` before the
  search; `tests/test_gm_trade_engine.py` passed.
- **P1-18 / P1-19 / P1-20 / P1-21 / P1-22 / P1-23** — all wired in
  `pipeline/league_office.py:3331-3347` (`compensatory_picks_run.award_and_persist`,
  `staff_contracts_run.annual`, `report_card_run.annual`, then `compensatory_picks_article.run(...)` and
  `report_card_article.run(...)`); `engines/owner_policy.py:198 facility_style`, `:208
  facility_upgrade_orders`; tests `test_league_office_annual.py`, `test_report_card_run.py`,
  `test_staff_contracts_run.py` passed. Tables exist on both databases (`team_report_cards`,
  `owner_cash_ledgers`, `staff_contracts`).
- **P1-24** — `pipeline/watch_save.py:101 TUNE_SAVE_PREFIX`, `:119 is_tuning_db`, `:125-148` refuse a clone
  routed anywhere but `madden_tune_*`, `:2174` `--allow-tune-save`; `tests/test_watch_save.py` passed.
- **P1-25** — `docs/done/UNILATERAL_TRADE_ENGINE_PLAN.md`, `docs/done/GM_TALK_VOICE_PLAN.md`,
  `verify_output/p1_25/voice2/` (5+ transcripts: agreed, agreed_counter, stalled ×2, walked_away). JR's
  approval is a doc claim, not something I can verify.
- **P1-26** — `pipeline/load_save.py:523 load_retirements`; migration `2027_02_04_nfl_history`-era tables exist
  (`player_retirements` present on both DBs); `tests/test_load_retirements.py` passed.
- **P1-27** — `engines/gm_rollover.py:480 hot_seat_only`, `engines/coaching_carousel.py:416 candidate_sliders`;
  `tests/test_godfather_gates.py` passed.

### §3.5 — Plan disposition (what leaves `in_progress/`)

| Plan | Checklist says | Status today |
|---|---|---|
| `COACH_PLAYER_AGENT_LOOPS_PLAN.md` | `done/` | IMPLEMENTED — in `docs/done/` |
| `AGENT_WIRE_VOICE_PLAN.md` | `done/` | IMPLEMENTED — in `docs/done/` |
| `FRONT_OFFICE_INBOX_PLAN.md` | remove from FOLLOW_UPS once P1-09 + P8-02 land | IMPLEMENTED as state — the plan is in `done/`; its one FOLLOW_UPS row ("Inbox page visual check") correctly stays open because P8-02 has not landed |
| `PERSONALITY_PLAN.md` | stays until P6 | IMPLEMENTED as state — still in `docs/in_progress/` |
| `PROGRESSION_PLAN.md` | stays until P3 signs / P6 applies | IMPLEMENTED as state — still in `docs/in_progress/` |
| `SEASON_CONTINUITY_PLAN.md` | `done/` | IMPLEMENTED — in `docs/done/` |
| `V2_MASTER_PLAN.md` | stays until P7 | IMPLEMENTED as state — still in `docs/in_progress/` |
| `FRESH_SAVE_STRATEGY_NOTES.md` | `done/` or delete | **NOT FOUND** — still `docs/done/FRESH_SAVE_STRATEGY_NOTES.md` |
| `V3_STUDIO_PLAN.md`, `V3_DOSSIER_EVALUATION.md`, `DYNAMIC_PRESENTATION_*` | stay (checkpoint 2) | IMPLEMENTED as state |

---

## P2 — Tuning-league infrastructure

| ID | One-line ask | Status |
|---|---|---|
| P2-01 | First live `sim-season` | IMPLEMENTED |
| P2-02 | Extend the pilot catalog for the offseason | IMPLEMENTED |
| P2-03 | Offseason stage handling (one stop at a time) | IMPLEMENTED |
| P2-04 | Tuning database + routing | IMPLEMENTED |
| P2-05 | A tuning-run harness (`season_loop`) | IMPLEMENTED |
| P2-06 | Reset and isolation policy | IMPLEMENTED |
| P2-07 | Media off by default in tuning | IMPLEMENTED |
| P2-09 | Re-baseline the tuning tooling | IMPLEMENTED |
| P2-10 | Week-by-week tuning seasons | IMPLEMENTED |

(There is no **P2-08** in the checklist — the numbering skips it. Flagged in Appendix B.)

**Evidence**

- **P2-01** — `tools/madden_pilot/__main__.py:282 sim-season`, `:288 advance`; run artifacts under
  `data/tuning/seasons/p2d…p2h/` (per-run `pilot_regular/`, `pilot_playoffs/`, `run.json`, `season_2026.md`).
  Live-run evidence itself is board/doc history (M-0332 and the checklist).
- **P2-02** — `tools/madden_pilot/catalog.json` holds **40 screens** (`len(catalog["screens"])` on 2026-11-13),
  including the offseason set named by the
  item: `ADVANCE_LOCKED`, `LIVE_EVENT_FRENZY`, `LIVE_EVENT_FRENZY_MODAL`, `FREE_AGENCY_ENDED`, `DRAFT_HUB`,
  `DRAFT_LAUNCH`, `ACCOUNT_ERROR`. The empty postseason hubs are handled inside `HUB_WEEKLY`'s header words
  (`DIVISIONAL`, `CONFERENCE`, `CHAMPIONSHIP` at catalog.json:766-768) rather than as separate screens.
  The checklist's "27 screens" is now stale.
- **P2-03** — one-stop advance is `tools/madden_pilot/__main__.py:288` (`--no-quit`, `--franchise`);
  `engines/tuning/season_loop.py` drives advance → `watch_save --once --dsn madden_tune_<run>` → advance and
  records every stop in `progress.json`; the draft-order lock is `80237fb`.
- **P2-04** — `pipeline/watch_save.py:134 setup_tuning_dsn`, flags `--auto-init` / `--reseed` /
  `--confirm-reseed` (`:51-57`), `:147` refuses a non-`madden_tune_*` destination; recipe in
  `docs/reference/TUNING_LEAGUE.md` §2–§5. One board claim does not hold: `engines/tuning/tuning_db.py` (M-0092)
  does not exist — the tuning-DSN logic is all in `pipeline/watch_save.py`, which is where P2-04's behaviour
  actually lives.
- **P2-05** — `engines/tuning/season_loop.py:491 main` with `--run`; `data/tuning/seasons/p2g/season_2026.md`
  reads **score 0.187, 257 of 398 stats inside the band** (matches the checklist); `p2f` 0.193.
- **P2-06** — `docs/reference/TUNING_LEAGUE.md` §3 has Create / Reset / Drop, including the exact
  `--reseed --confirm-reseed madden_tune_p2a` command at §3 line 77.
- **P2-07** — `engines/llm_provider.py:48 NO_LLM_ENV = "MU_NO_LLM"`, `:52-56` the kill switch;
  `pipeline/watch_save.py:1634-1635` sets `MU_NO_LLM=1` for every `madden_tune_*` ingest child unless the
  operator set `MU_NO_LLM=0`.
- **P2-09** — `tools/madden_pilot/jobs.py:50 BASELINE_SAVE = "CAREER-MU2026"`,
  `engines/tuning/supersim_loop.py:52 BASE_SAVE = "CAREER-MU2026"`, and `.claude/skills/tune/SKILL.md:59` names
  `CAREER-MU2026` and forbids `CAREER-WEEK1`.
- **P2-10** — commits `22db37f`, `f0e7bbd`, `e76995c`, `b348af5` all present by sha; `--max-weeks` at
  `engines/tuning/season_loop.py:272`; `data/tuning/seasons/p2h/progress.json` exists with `week_01`,
  `week_02`, `week_03` stop folders and `save: CAREER-TUNE-P2H`.

---

## P3 — Offline tuning (deterministic engines)

| ID | One-line ask | Status |
|---|---|---|
| P3-01 | Build the 2015–2025 targets | IMPLEMENTED |
| P3-02 | Run the progression fit | IMPLEMENTED |
| P3-03 | Career-length targets (real half) | PARTIAL |
| P3-04 | Development-curve targets verdict | IMPLEMENTED (verdict accepted, both follow-ups landed) |
| P3-05 | Retirement baseline | NOT FOUND |
| P3-06 | `decision_targets.py` | IMPLEMENTED |
| P3-06a | Measure Mu's own player inflow | IMPLEMENTED |
| P3-07 | Decision comparison report | PARTIAL |
| P3-08 | Post-unilateral trade flow re-measure | PARTIAL (re-measured twice; audit recheck owed) |

**Evidence**

- **P3-01** — `data/tuning/targets_2015_2025.json` on disk (135,064 bytes, 2026-11-10 13:53);
  `engines/tuning/targets.py` exists (git-ignored data, as the spec says).
- **P3-02** — `data/tuning/progression_fit_seed{0,1,2}.md|.json` on disk (2026-11-10 19:39), each with the
  ranked-constants table and before/after score. Nothing applied — consistent with "recommends only"
  (`engines/tuning/progression_fit.py:81`). **The corrected-engine re-run finished 2026-11-12 21:00**
  (`p3-decision-fit`, seeds 0–2, 200 of 200 replays each: **0.9544 → 0.9295, 0.9268 → 0.8688,
  0.9596 → 0.9043**), and **no constant is named at one value by all three seeds**, so it recommends nothing;
  the tables and the cross-seed comparison are in `PROGRESSION_FIT_2026-11-12.md` §9. Still nothing applied —
  the constants question belongs to P5-06.
- **P3-03** — **PARTIAL**: the real-NFL half exists — `data/tuning/decision_targets.md` §"Career length
  (seasons), by position" with the drafted/all/undrafted split and the 4.36 vs 3.40 reconciliation. The
  "compare with Mu's output" half waits on P5; P3-06a measured the inflow that bounds it.
- **P3-04** — **IMPLEMENTED.** The verdict exists (`docs/reference/PROGRESSION_DEVELOPMENT_VERDICT.md`, written
  2026-11-11) and is accepted (checklist P3-04 ticks it), and its two follow-ups landed: the 2036 target season by
  `ded2627` + `e93e417` (audited R9, closed on re-check) and the full-roster calibration by `46d1716` (P3-04b,
  merged `c82f13b`, audited PASS R8); `db/migrations/2027_02_26_league_shape_season.sql` adds
  `league_state.shape_season` and `engines/progression.py:1280` reads `league_shape_season(cur)` instead of the
  constant 2036. The P3-02 re-run the verdict asked for is done (P3-04a at `a252164` plus the corrected-engine
  re-run that finished 2026-11-12, seeds 0–2, full roster; tables in `PROGRESSION_FIT_2026-11-12.md` §2/§9,
  nothing applied). The watch item is P5's, not this row's: revisit the term if it goes above +1.5 a year.
- **P3-05** — NOT FOUND: no retirement base-rate calibration artifact; `docs/FOLLOW_UPS.md` does not list it and
  no plan file covers it.
- **P3-06** — module + `tests/test_decision_targets.py` (passed) + `TUNING_ACCEPTANCE_THRESHOLDS.md` §2. The
  "remaining: curated items with no open dataset" (GM/coordinator changes, blockbuster rate, holdouts) is
  stated in §4 of that doc and still open.
- **P3-06a** — **IMPLEMENTED 2026-11-12 (`p3-decision-fit`)**: `decision_compare.read_player_inflow` measures
  players entering per season on a Mu database (first signed-or-played season), split drafted (Madden's
  `players.draft_round` 1–7, else a linked actual pick, else bounded by the class's pick count) vs undrafted,
  with the roster bound (`slots / entrants`) and a report-only `A1.inflow` row in every decision report.
  Measured on `madden_tune_p2c`: **2027 — 247 entrants (244 rookies, 3 veterans first seen), at least 224
  drafted and at most 20 undrafted, 1,869 slots → 7.57 seasons (6.87 on 32 × 53)**. `p2g`/`p2f` show 188/193
  entrants and 165 rookies (their DRAFT stage wrote only the comp picks). **Population chosen: the drafted
  cohort stands** (92% of Mu's rookie inflow), with the all-comers 4.36 as the floor; recorded in
  `TUNING_ACCEPTANCE_THRESHOLDS.md` §0.2, §2 A1 and §7 decision 2. Tests: `tests/test_decision_compare.py`
  (exact split, bounded split, unknown class, Postgres measurement; 62 passed on the scratch p2g copy).
- **P3-07** — **PARTIAL**: `engines/tuning/decision_compare.py` exists and `season_loop` writes the report —
  `data/tuning/seasons/p2g/decisions_2026.md` is on disk and reads "INCOMPLETE — 2 pass, 0 fail, 33 not
  measured" (it predates F4/F5 and the drafted-cohort change; p2g carries no `players.draft_round`, so A1/A2/A6
  stay unmeasured there). **F4 (A6 started-season) and F5 (A1/A2 ended-career cohort) are built**, not held:
  `7375d1f`, with the R1b/R2b/R4 (`a2238d8`) and A6 chart-in-force (`76a22fa`) rounds CLOSED in
  `data/audit_reports/p307_*` and `a6_rules_fix`. Verified 2026-11-12 (`p3-decision-fit`) with three new
  Postgres cohort tests (`tests/test_decision_compare.py`, 58 passed): the A6 class reaches a measured share,
  the A1/A2 cohort reaches measured gates with an unsigned free agent inside, and the audit's lone
  `(Y-2, 26)` chart credits only Y-1. The 33-not-measured remains the live symptom of the p2g data (no draft
  round, no linked class, no weekly trade engine), not of an unbuilt gate.
- **P3-08** — **PARTIAL (measured and the constant is set; the audit recheck is owed).** The re-measure exists and
  is deterministic: with `a9ba5a1e` + `d6ce55fd` the replay's books and rosters load in identity order, and weeks
  4–8 of a fresh `madden_2036` clone gave **25 talks — 10 AGREED, 15 STALLED, 0 WALKED_AWAY (60.0% breakdown)**,
  10 executed in-season trades (≈12.5 a season, inside 5–21) and 55 LLM / 6 TEMPLATE lines (9.8% fallback). The
  constant follows it: **`engines/gm_trade_engine.py:32 TALK_STALL = 0.60`** (`ed9b2642`, 2026-11-13, with the
  fixture, test and ledger entry — the checklist's P3-08 row still reads "still 0.64" and is out of date). The
  ledger is `docs/reference/TUNING_LEDGER.md` §"Trade flow". What keeps it PARTIAL is the **audit recheck**:
  `audit-p3-trade` was PARTIAL at `9f5dbf78` and its MED/LOW fixes are `19803b1e`/`a30a2201`. The row is in
  `docs/FOLLOW_UPS.md` as "→ JR / P3-07", which is the wrong owner now.

---

## P4 — Madden supersim: measure Sabos first

| ID | One-line ask | Status |
|---|---|---|
| P4-01 | Baseline the installed game | IMPLEMENTED (measured 2026-11-12; the gate **fails**) |
| P4-02 | Pass → stop, record "Sabos as-is" | NOT FOUND |
| P4-03 | Verify EBX access | IMPLEMENTED |
| P4-04 | Narrow `space.json` from the worst stats | PARTIAL (`data/p4/space.json` waits on JR; F1–F4 closed `c78d6543`+`07827437`, M-1116; N1 MED open) |
| P4-05 | Measure noise first | NOT FOUND |
| P4-06 | Run the loop | NOT FOUND |
| P4-07 | Install accepted deltas | NOT FOUND |
| P4-08 | Re-run §5.4 save checks on the modded save | NOT FOUND |

**Evidence**

- **P4-01** — **IMPLEMENTED, and the gate fails.** `CAREER-TUNE-BASE26` (clone of `CAREER-MU2026`, launched with
  `Mu Base`, 47 of 67 entries enabled, pack fingerprint verified) ran the 2026 regular season — 272 games, 17.0 a
  team — and `pc_save_reader` + `engines/tuning/compare` score it **0.210 over 398 stats, 235 inside the 2015–2025
  band (59.0%)**. One stat is more than 2 band widths out: `RB.rec_yards.p50` (sim 99.0 against 207.2–256.0, 2.22);
  next worst `FRONT.def_tackles.p50` 1.91 and `RB.rec_yards.rank25` 1.73. The report is
  [`P4_01_SUPERSIM_BASELINE.md`](P4_01_SUPERSIM_BASELINE.md) and the full table `data/tuning/seasons/p4a/P4-01_compare.md`
  (both absent when this inventory was first written). That is the P4 go/no-go, so P4-02's pass path is not taken
  and P4-03…P4-06 are real work; the two-season noise gate (P4-05) is still unmeasured.
- **P4-02** — NOT FOUND, and correctly so: the pass path is not taken because P4-01 failed, so no "Sabos used
  as-is" entry is owed yet; the checklist says to record "Sabos not used as-is" when P4-06 concludes. The tuning
  ledger now exists (`docs/reference/TUNING_LEDGER.md`, see P6-03), so when that record is owed, there is a place
  for it.
- **P4-03** — IMPLEMENTED: `MmcHarness.exe info` on the PC returned `ebx_readable: true`,
  `key_source: editor_builtin`, `key_file_present: false` (nothing searched for, downloaded or written), editor
  1.1.0.7, game build 3464873, 1,451,494 EBX items (`p4-03-ebx`, 2026-11-12; `docs/reference/MOD_BUILDING.md:152`
  carries the earlier 2026-10-31 probe). The re-probe this row asked for is done.
- **P4-04…P4-08** — **P4-04 PARTIAL, the rest NOT FOUND.** `data/p4/space.json` now exists: Route 1 worked
  headless (`7f343a12`) — 157 of 190 `supersim*` assets are replaced by FranchiseMod1.3 (33 vanilla), values read
  from the applied `ModData` pack with a 14/14 vanilla control — and the space holds 8 fields with `start` = the
  running Sabos value, **waiting on JR's review**. The F1 HIGH that used to keep it partial is closed: F1–F4 were
  **CLOSED** at `c78d6543`+`07827437` (audit-c1, M-1116) — the 81 `base_ops` now restore every Sabos value in
  the 4 touched assets. That audit's **N1 MED** is what is open instead: 89 harness calls a build, so an
  iteration costs ~25–40 min more until a batched `ebx-set` lands. Still absent: the two-baseline noise
  measurement (P4-05), the loop's `data/tuning/runs/<run>/` history (P4-06), an accepted delta in `Mu Base`
  (P4-07) and the modded-save save-check rerun (P4-08).

---

## P5 — Shadow seasons: the decision engines

| ID | One-line ask | Status |
|---|---|---|
| P5-01 | Migrations on the tuning DB; every feature can reach `shadow` | IMPLEMENTED (done 2026-11-12; P5-01a closed) |
| P5-02 | `producers` + `relationships` for one season | NOT FOUND |
| P5-03 | `profiles` lifecycle inventory | NOT FOUND |
| P5-04 | `evolution` + `focus_refresh` | NOT FOUND |
| P5-05 | Contract features vs FA bands | NOT FOUND |
| P5-06 | `development_learning` vs the progression fit | NOT FOUND |
| P5-07 | `trade_requests` + `retirement` | NOT FOUND |
| P5-08 | `development_opportunity` + `coach_loop` | NOT FOUND |
| P5-09 | `player_loop` | NOT FOUND |
| P5-10 | Owner family (5 features) | NOT FOUND |
| P5-11 | `scout_directors` + `media_voters` | NOT FOUND |
| P5-12 | Facility personality sensitivities + Q2 refusal | IMPLEMENTED (built `73959905` 2026-11-13; wired into the wave/street/UDFA team dicts 2026-11-17 `builder-32`; gated on personality activation, shadow measurement owed) |
| P5-13 | Godfather gates, part 2 | IMPLEMENTED (built, gated report-only and on `main`, `31a087b0`+`7e4be81e`+`b8ec481f`; the shadow measurement is owed) |
| P5-14 | Cumulative league | NOT FOUND |

**Evidence**

- **P5-01** — **IMPLEMENTED (2026-11-12, `p5-01-shadow-gate`, M-0709/M-0715).** The gate was run on a tuning
  database, not just read off the switchboard: `madden_tune_p2g` was backed up and migrated **138 → 145**, all 20
  features were taken to `shadow` one at a time and confirmed by `personality.features show`, then returned to
  `off` (40 history rows, version `p501-gate-1`) — that is the item's done-when, "every feature can reach
  `shadow`". `personality_feature_modes` / `_mode_changes` / `_clearances` exist on `madden_test` and
  `madden_mu2026` too, and `set … shadow` is exercised by `tests/test_personality_features.py:101-147`. **P5-01a
  (the switchboard's record-keeping unit) was audited and CLOSED 2026-11-12** (`audit-p5-01a`, M-0817/M-0818) with
  one LOW left open (a database with no `schema_migrations` table tracebacks instead of refusing,
  `personality/features.py:329`).
- **P5-13** — **IMPLEMENTED, report-only (2026-11-13, `31a087b0`, hardened by `7e4be81e`/`b8ec481f`).** The
  `DEEP_POCKETS` + `HEADLINE_HUNTER` half is its own gate: `engines/coaching_carousel.py:405` (`godfather_owner_gate`)
  requires **both** traits of `GODFATHER_TRAITS` (`:402`; one alone blocks and the record names the missing half)
  plus `GODFATHER_CASH` (`:395`), and `:427` (`godfather_owner_views`) is the cycle's single owner read — inside
  its own `SAVEPOINT`, never raising, so a malformed profile is a warning rather than a dead cycle. A `2027_02_02`
  database (applied on `madden_test`/`madden_mu2026` 2026-11-09) can measure the branch with the owner features
  off, shadowing or active, and the outcome is report-only in `report['godfather']` and the `tree_<season>.json`
  sidecar: no firing, hire or offer changes. Tests: `tests/test_godfather_gates.py:229-424` (8 owner cases, 17 in
  the file; `pytest tests/test_godfather_gates.py` on 2026-11-16 = **16 passed, 1 skipped**). **Owed: the
  shadow-season measurement only** — the shadow season is stopped (JR 2026-11-13), which is why its checklist row
  moved ☐ → ◐ and not to ☑. The checklist's "needs `2027_02_02` applied" half is satisfied and no code is owed.
  Re-read 2026-11-17 (`builder-32`, board M-1828): the gate and `tests/test_godfather_gates.py` (16 passed, 1
  skipped) are unchanged on `main` at `aeb78ba3`, so a P5-13 batch has nothing offline left to build — the owed
  shadow measurement needs a live/shadow season and was not proxied.
- **P5-02…P5-14** — NOT FOUND: no shadow-season run, no per-feature report, no adjusted/versioned constants.
  `personality.features show` on `madden_mu2026` reports 20 features, 20 `off`, and
  `personality_feature_clearances` has 0 rows. The engines themselves exist (the checklist's §7.2 report columns
  are engine-level features, off by default), so these are "not started", not "not built". **P5-13 is the
  exception: its gate is built and gated (see above); P5-12's facility sensitivities and F-refusal are built in
  `free_agency_engine` and, since 2026-11-17 (`builder-32`), wired — `plan_offers`/`market_needs` hand the wave,
  street and UDFA paths the report card's categories — so like P5-13 what remains is a season with the feature on,
  which is why P5-12 stays unmeasured too.**
  **The report layer they
  will be read through landed 2026-11-13** (`421fbe9d`, `fix-p5-report-findings`: the feature readers over their
  own shadow evidence — audited PARTIAL by `audit-h2`, M-1170, with one MED `F10` in
  `feature_readers_owners.py:438`), so each item now has a report to read; none of them has a season to read yet.

---

## P6 — Clearance, activation, dress rehearsal

| ID | One-line ask | Status |
|---|---|---|
| P6-01 | Export a clearance per feature | PARTIAL |
| P6-02 | Import and activate on the real franchise | PARTIAL |
| P6-03 | Write the tuning ledger | PARTIAL (file exists and is committed; the freeze it records does not) |
| P6-04 | Dress rehearsal | NOT FOUND |
| P6-05 | Freeze declaration | NOT FOUND |

**Evidence**

- **P6-01 / P6-02** — **PARTIAL**: the CLI verbs exist — `personality/features.py:616 export-clearance`,
  `:621 import-clearance`, `:623 activate-cleared` (with `--label`, `--out`, `--report`, `--review`), tests in
  subset C. No clearance has been produced or imported: `personality_feature_clearances` = 0 rows on both
  databases, 20 features `off`.
- **P6-03** — **PARTIAL**: `docs/reference/TUNING_LEDGER.md` now exists and is tracked (12 KB; the manifest says
  it is the record the change-control rule needs), so the row's own done-when ("`TUNING_LEDGER.md` (or
  `data/tuning/frozen.json`) committed") is met on its letter. What is not done is the substance: the ledger
  carries the constants tuned so far (the `TALK_STALL` trade-flow entry, with its measurement, determinism
  evidence and caveat) and not "every frozen constant", because nothing has been frozen — that is P6-05, and
  `data/tuning/frozen.json` does not exist. The checklist still marks P6-03 open.
- **P6-04 / P6-05** — NOT FOUND: no rehearsal report, no freeze declaration in the spec or a ledger.

---

## P7 — Start the canonical 2026 franchise (Checkpoint 1)

| ID | One-line ask | Status |
|---|---|---|
| P7-00 | The canonical start path | PARTIAL |
| P7-00e | Pilot managed-save allowance | IMPLEMENTED (built 2026-11-12, `bcd59b55`) |
| P7-01 | Roster-size mod verification | IMPLEMENTED |
| P7-02 | Re-run §5.4 save checks on the modded save | NOT FOUND |
| P7-03 | Create and register the 2026 franchise | IMPLEMENTED |
| P7-04 | First `league_office setup` | PARTIAL |
| P7-05 | Seed verification (owners/coaches/GMs/inventory/history/features) | NOT FOUND |
| P7-06 | Start the watcher/freeze/site and run 2026 week 1 | NOT FOUND |
| P7-07 | Tuning is now closed | NOT FOUND |

**Evidence**

- **P7-00** — **PARTIAL**: (a) hash-pinned baseline exists (`data/baselines/CAREER-MUBASE.sha256`,
  `.pristine`); (b) the franchise DB is registered (`db.franchises list`: LeagueID 1287775425); (c) setup is
  recorded as done and `madden_mu2026` carries the result (2,847 players, 32 `team_seasons`); (d) the watcher
  scoping exists; (f) tuning re-baselined (P2-09). **(e) is missing** — see P7-00e.
- **P7-00e** — **IMPLEMENTED (2026-11-12, `bcd59b55`, merged `a01c50d7`).** The allowance this row found missing
  is built: `python3 -m tools.madden_pilot sim-season --managed` (`tools/madden_pilot/__main__.py:414,444`), one
  rule in `jobs.save_name_refusal(save, managed)` (`jobs.py:418`) — `CAREER-TUNE-*` unchanged, `CAREER-MU*` only
  with `--managed`, every other name refused with or without it, and **`CAREER-MUBASE` refused even with the
  flag** — plus a managed run allowing only that save's own tile and lifting the TUNE-only quit guard for its own
  quit. `tests/test_madden_pilot_jobs.py` covers the accepted run, the flag-less refusal, the other prefixes, the
  baseline and F1's in-place/`--clone` refusals. `clone-save` still refuses a `CAREER-MU*` destination, and
  `advance`/`watch-game` stay TUNE-only, as designed.
- **P7-01** — IMPLEMENTED: `engines/transactions_engine.py:60 ROSTER_LIMIT = 65`; the save-side evidence (65 at
  cut day, +$40M cap) is JR's in-game confirmation recorded in the checklist and not re-checkable here.
- **P7-02** — NOT FOUND: no §5.4 save-check rerun artifact.
- **P7-03** — IMPLEMENTED: `db.franchises list` shows `madden_mu2026` active, and its database exists with 216
  tables and `league_state` 2026/1. (It is the seeded rehearsal franchise from P1-04; the canonical *start* is
  still P7-06.)
- **P7-04** — **PARTIAL**: `pipeline/league_office.py` setup exists and its output `CAREER-MU2026` is the
  recorded clone source (P2-09), which implies it ran. The item's own "output save reads back clean" needs the
  PC and a save reader; I could not check it. Nothing in `madden_mu2026` contradicts it (2,847 players = the
  bootstrapped population the checklist quotes).
- **P7-05** — NOT FOUND: `madden_mu2026` today has `team_owners` 0, `coaches` 32, `gm_profiles` 32,
  `gm_team_seasons` 32, `nfl_games` **0** (history not loaded), `nfl_player_seasons` **0**, 20 features **off**.
  The item wants 32 owners, 96 coach profiles, the full lifecycle inventory, `nfl_history` loaded and all
  features `active`.
- **P7-06 / P7-07** — NOT FOUND: no week-1 run record, no freeze date.

---

## P8 — Checkpoint 2: live-franchise quality of life

| ID | One-line ask | Status |
|---|---|---|
| P8-01 | Agent Wire U3 planner (same as P1-06) | IMPLEMENTED |
| P8-02 | Measure tweets against the 2036 baseline | PARTIAL |
| P8-03 | Blind-read a week of live posts | NOT FOUND |
| P8-04 | Close the dossier factual defects | IMPLEMENTED (closed at the source 2026-11-12) |
| P8-04a | DeepSeek arm for the dossier pilot | IMPLEMENTED |
| P8-05 | Paired pilot on the widened Go matrix | CANCELLED (JR, 2026-11-12 — the article-level track did run) |
| P8-06 | Decide routing / provider / model per job | DECIDED (articles 2026-11-12; every decision / short-call site 2026-11-13, D3) |
| P8-06a | If a Go model wins: move the newsroom callers | IMPLEMENTED (`9e3fa084`, 2026-11-19) |
| P8-06b | Pick the model for the decision call sites | DECIDED (D3, JR 2026-11-13 — GLM on allowance; the quality re-read is still owed) |
| P8-07 | Sample-read a live week's slate | NOT FOUND |
| P8-08 | Inbox page visual check | PASS (re-walk 2026-11-12) |
| P8-09 | Presser page visual check | PASS (all 8 steps; no-comment / end pressed 2026-11-12) |
| P8-10 | Trade Machine + League Talks visual check | PASS (all 4 steps; 409 exercised 2026-11-12) |
| P8-11 | Command Center layout sweep | IMPLEMENTED (closed 2026-11-13; collector exits 0) |
| P8-12 | Boot straight into the game | PARTIAL (both live legs pass — pregame 2026-11-12, kickoff 2026-11-13; its first full audit is in with every finding fixed (`1f4fc744`, `82df3c4d`, D29 `88922802`) and awaits `audit-c1`; the one live piece owed is D29 Q2's opening-graphics stop, M-1785) |
| P8-13 | Dynamic presentation mod — production integration | PARTIAL |
| P8-14 | Mods for playability | PARTIAL |
| P8-15 | In-game portraits (optional/deferred) | NOT FOUND |
| P8-16 | Interactivity latency with the live model | PASS (all three surfaces; the inbox trade path re-walked after `366ffebc`, Q3 fixed `2beda8f9`) |
| P8-17 | Full week's pipeline wall time | PARTIAL (the live timed week is done: 22 min 31 s, acceptable, M-1348; its 2 MED + 5 LOW were already on `main` — `47b87452`/`938ec974`, rechecked by `audit-c1`; waits on the auditor's verification recheck, not on new code) |

**Evidence**

- **P8-01** — identical to P1-06 (evidence above).
- **P8-02** — **PARTIAL**: `tools/social_quality_report.py` exists with `--db/--season/--weeks/--json`
  (`:333-336`) and `tests/test_social_quality_report.py` passed; the archive-baseline reproduction
  (553/317, 160/72, 88/40) is recorded in `docs/done/AGENT_WIRE_VOICE_PLAN.md:232,312`. The "live league must
  beat it" half needs a live season, and `madden_2036` is outside the databases I may query.
- **P8-03** — NOT FOUND: no blind read record for a live week (`FOLLOW_UPS` carries it as "Agent Wire blind A/B
  + live post read", open).
- **P8-04** — **IMPLEMENTED (closed at the source 2026-11-12).** The three named defects are fixed in
  `newsroom/db_tools.py` + `tools/dossier_pilot.py`, writer routing and model choice untouched: (1) the per-team
  leaders payload names the one metric that ranks each list, so an interceptions-list row is no longer read as the
  tackle leader; (2) QB scheme splits label every figure as a per-game count/average, scope each split to the
  opponent's season defense, and list the pressure/hurry and interception-rate splits that are not recorded;
  (3) `get_record_book` cross-checks previous values against the holder's recorded season line and flags a
  disagreeing `BOOK` row as `source_conflict`. The regressions are `tests/test_db_tools_dossier_facts.py` and
  `tests/test_dossier_pilot.py` (both on disk; the checklist says they fail at the parent commit). JR cancelled the
  dossier evaluation the same day: the `db_tools.py` corrections stay because the ReAct/tool-call readers use them.
- **P8-04a** — IMPLEMENTED: `tools/dossier_pilot.py:5-6` documents `--provider gemini|deepseek`,
  `:39 DEEPSEEK_MODEL = 'deepseek-flash'`, peak/off-peak pricing at `:54`; built at `fc3fe72`, truncation
  flagging at `e99bec4`; `tests/test_dossier_pilot.py` passed. Retained as archive evidence after the eval's
  cancellation, not a production dependency.
- **P8-05** — **CANCELLED by JR (2026-11-12): production stays on the ReAct/tool-call path, so the paired dossier
  matrix is not run and nothing is owed on it.** The parallel *article-level* track did run to completion:
  [`NEWSROOM_MODEL_SIDE_BY_SIDE_PLAN.md`](../done/NEWSROOM_MODEL_SIDE_BY_SIDE_PLAN.md) (now in `done/`) put the
  newsroom's own compiled prompts and tool set through Gemini 3.8 Flash, Muse Spark 1.3 and GLM-5.3-Flash on the
  `madden_2036` Week 18 archive — six slots each, no failures, and JR's blind read ranked GLM-5.3-Flash 10,
  Gemini 9, Muse 9 (results in `MODEL_ROUTING_EVALUATION.md` §8.1). That measurement, not the dossier matrix, is
  what fed P8-06.
- **P8-06 / P8-06a / P8-06b** — **all three DECIDED; P8-06a is implemented.** The article half of P8-06 is
  decided: `glm-5.3-flash` on OpenCode Go wrote every article through `newsroom/model_default.DEFAULT_WRITER_MODEL`
  (`ac8df19`), with `gemini-3.8-flash` kept only as a control and fallback (both later retired: `gemini-3.8-flash` by
  D49 on 2026-12-16; the article default switched to `muse-ember-1.1` by D55 on 2026-12-18). The other half is **D3 (JR, 2026-11-13):
  every decision / short-call site moved to `glm-5.3-flash` for allowance — "Let's move everything to GLM for now"**
  (`docs/reference/OPEN_DECISIONS.md`), and `9e3fa084` (2026-11-19) closed the last two defaults
  (`engines/gm_llm.DEFAULT_MODEL`, `newsroom/config/social_desk.json`'s `model`), so Agent Wire, season memories,
  press conferences, the inbox voice and the GM short calls all reach Go with no provider env. Each site's env var
  still wins and Gemini is the explicit fallback. The decision is an **allowance** one: the short-text evidence in
  `GLM_UNIFICATION_MEASUREMENTS.md` is unchanged (Agent Wire trails on GLM — Gemini 46 / GLM 35, GLM last on 11 of
  20 — with three sites unread), so the per-archetype prompt pass and the blind re-read in its §9 are still owed.
- **P8-07** — NOT FOUND.
- **P8-08 / P8-09** — walked by `p8-08-walk` on 2026-11-12 (`ffacb880`, report §2.1/§3.1) against the disposable
  scratch franchise (`mu_scratch_p808`, `user_teams: ["CAR"]`, dropped after the walk). **P8-08 PASS**: 4 WAITING_JR
  threads, the tab count, a thread and its reply forms, and CHI refused with `CHI isn't one of your user teams (CAR)`.
  **P8-09 PASS (2026-11-12 23:02)**: `p8-09-presser` closed the two steps the first walk could not press, on a fresh
  copy of the same fixture (report §9). `No comment` (`POST /press/65/answer {"no_comment":true}` 200) left the
  session LIVE with a new round of hands, a second question was picked and `That's all, thanks`
  (`POST /press/65/end` 200) took it to REVIEW with `end_reason = SUBJECT_ENDED`; review, edit (`PUT` 200), approve
  (CLOSED), the published transcript and a read-only link to another published presser were all walked at 1440×900
  and 900×900. **The earlier "multi-round script" premise was wrong**: only the first round is cast
  (`_draft_first_round`), every later round is generated inside `answer_user` by `_run_round` (report §9.1). One
  cast and 11 press calls, `gemini-3.8-flash`. Both rows' first pass was BLOCKED on the live franchise's empty
  registry, which `7d8c244f` fixed.
- **P8-10** — **PASS (2026-11-12 23:14)**: `check-d-ui` verified the package builder and a published
  transcript (§4.1/§4.3) and `p8-09-presser` closed the 409 (§9.7) — on a scratch copy at `:8012` a UI `POST /inbox`
  returned **201** (thread 8 `GM_TALK`, Hollis Lockhart) and the same package a second time returned **409**
  `{"detail":"a trade talk with AZ is already open"}`, rendering *"A talk with ARI's GM is already open."* with a
  working **OPEN THE INBOX** link. Two findings came with it: inbox model calls are never written to `llm_usage`
  (two of the meters count but nothing flushes them — fixed in `366ffebc`), and the GM's opening line fell back to
  its template past the then-`INBOX_LLM_BUDGET_S = 4.0` (handed to `p8-16-live-feel`; the budget is **10.0** since
  `dc961851`, see P1-09).
- **P8-11** — **IMPLEMENTED / CLOSED (2026-11-13).** The sweep found two layout defects (the site header scrolling
  sideways below ~1050 px, the 11-tab bar inner-scrolling with no affordance) and, at a real 1440p display, a
  1240 px column with 7–9 px labels at 4.04–4.37:1. The fixes landed in two commits: the `gc-table` wrap
  (**`3b8dae97`**) gives **0 px sideways scroll at 11 widths, 2560→800**, and **`09c9282b`** takes both live
  violations out — `#records` `h3 > small` 8 px / 1.82:1 → 10 px / 5.99:1 and the `#franchise-roster` badge
  2.68:1 → 4.94:1 — while making the collector honest (`paintedPair` compositing, the visible single-choice
  `<select>` value, `ratioExact`). Measured: `node tools/ui_layout_check.mjs --surfaces all` exits **0** and the
  `--selftest` is **17/17**; on the two affected routes the collector exits 0 at 1440 and 900 where `09c9282b^`
  exits 4 with 4 hard rows (checklist P8-11; `audit-h2` audited `09c9282b` CLOSED, M-1163). JR's open question was
  answered 2026-11-13: the **104 rung as the clamp maximum** is what he meant, not a flat 104 px at 1440.
- **P8-12** — **PARTIAL: both live legs pass, the first full audit's findings are all fixed, and one live piece (D29
  Q2) is owed.** The `boot-game` pilot job routes launch → cold boot → the save's own tile → the game-week check →
  GAMEDAY → PLAY SEASON GAME, stopping on `GAME_PREGAME_READY` (`--to pregame`) or, after READY, as the opening
  graphics begin (`--to kickoff`, D29 Q2); it never kicks, calls a play or snaps, and a timeout or unknown screen
  writes `handback.json` and exits 2 (guide `docs/reference/MADDEN_PILOT.md` §4–§6; report
  `P8_12_BOOT_GAME_LIVE_ACCEPTANCE.md`). Live on the real PC: `--to pregame` on `CAREER-TUNE-BOOT26` **and**
  `--managed` on `CAREER-MU2026` both reached the pregame with `handback: false` (2026-11-12); the stock CLI's
  cold-boot `TypeError` was closed at `af41950c`, and the unreadable READY stop at `bd0436ac`. **The kickoff leg
  PASSES live 2026-11-13** (`p8-12-kickoff-run`, `data/pilot_runs/2026-11-13_041352_boot-game`): READY read and
  pressed once, the ~61 s intro, then `GAME_KICKOFF_RECEIVE` with `football_key: none`, `handback: false`. **The
  build's first full audit is in** (2026-11-13, `audit-cp`, `data/audit_reports/audit-cp/p812-boot-game/`: PARTIAL,
  3 MED, no HIGH) **and its findings are fixed:** F1 (unguarded `run(argv)`) and F4/F5/F7–F9 at `1f4fc744`, F2's
  re-run evidence at `82df3c4d`, F3 as D29 Q1 and F6 as D29 Q3 (`88922802`), with `franchise_verified` /
  `franchise_missing` from N7–N9 (`boot_game`'s block `tools/madden_pilot/jobs.py:3348-3355`, the shared read `_franchise_verification` at `:1526`); `--timeout` caps the pre-READY chain and
  the post-READY intro has its own fixed 120 s (`BOOT_INTRO_TIMEOUT`, `jobs.py:149-152`). `audit-c1` is verifying
  `88922802`. **Owed: one live `boot-game --to kickoff` run for D29 Q2** — two Seat 1 attempts never saw a Madden
  window because EA Desktop was stuck critical-offline and had no window of its own (M-1783/M-1785); JR restarted
  it at 13:54 and a pilot session re-runs the same command. **`--park-saves` is no longer an open item:** the
  M-1164 findings (F1 HIGH `LIST_WORDS`, F2–F3 MED) were closed at `bd35b65c` and audited CLOSED. **Seat 1:** every
  run sets `MU_PILOT_LOCAL=1` and claims `CLAIM · Madden PC (Seat 1)` while Seat 2 stays tabled (M-1781,
  `MADDEN_PILOT.md` §9.1).
- **P8-13** — **PARTIAL**: the research is in `docs/in_progress/DYNAMIC_PRESENTATION_{HANDOFF,RESEARCH,
  RESOURCE_AUDIT}.md` and `docs/_archive/DYNAMIC_PRESENTATION_MOD_PLAN.md`; no production integration code,
  and the item's "CBS banner layouts / night-package gaps / pack-vs-static" questions are still open there.
- **P8-14** — **PARTIAL**: `docs/MOD_INSTALL.md:77` documents the `Mu Base` pack and the broken/mod list (Hair
  Fix moved to `Broken/`); `pipeline/mod_packs.py` exists. The 2026 season ran week 1 → the Wild Card stop under
  `Mu Base` (67 entries, 47 enabled, fingerprint verified) with no crash and no relaunch; a full year including the
  offseason and the rollover is still open, as is folding `Mu Tune` in (P4-05). Note the count mismatch: the
  checklist says "49 always-on mods", `MOD_INSTALL.md` says "Always on (47)".
- **P8-15** — NOT FOUND (and Appendix C lists it as deliberately out of scope).
- **P8-16** — **PASS**: all three surfaces measured with the live model. *Inbox:* `check-d`'s draft parser and the
  GM's reply (1.9 s, in character). *Presser:* the whole walk with the game's real numbers (`check-d`; `p8-09-presser`
  for `No comment`, `That's all, thanks`, edit) and its **latency on the page** (report §11): start 7,982 ms for 6
  calls, pick 850 ms, answer 7,911 ms for 3, end 848 ms, approve ≈5.4 s for 3 verdicts — per call 1.2–2.4 s, inside
  P1-10's p50 2.251 / p95 3.324 s. *GM negotiation:* report §10 (the first live two-turn talk, two counters in the
  GM's voice, then agreed) found the inbox's own offer path unusable in season; **`366ffebc`** fixed it (two-sided
  package + the `#debug` card's checklist, the start sends the opening offer, `ROSTER_MAX_IN_SEASON` 65, the inbox's
  calls metered as `source='inbox'`), `audit-cp` closed F1–F3 there, and the **re-walk (report §12)** closed two deals
  through the page — an opening offer accepted (proposal #1 plus the 65-man release) and a four-turn counter answered
  through the new checklist (proposal #2) — on 3 `inbox` usage rows. `ACCEPT THEIR COUNTER` was not pressed (the
  form path agreed instead) and the id in JR's own line is N4's documented form, not a defect. **Audit trail,
  corrected 2026-11-13 (this row as first committed at `3bf8191f` overstated it):** `audit-cp`'s N1 original
  defect, N2, N4, N5 and the two nits closed at **`5ba38f22`**, and Q1's typed draft builds two-sided legs at
  **`a891bf3b`**; Q2 stands (queued deals do not count toward the 65-man check — the confirm-time recheck is the
  net). **Q3 (one-sided deals) was still open on the server** — `gm_negotiation.py:533` refused nothing
  one-sided and `:128` let a counter empty a club — and needed and got a server fix in **`2beda8f9`**
  (`_engine_assets` raises `400 SIDES_MESSAGE` before any negotiation row or turn; `counter_options.consider`
  requires both clubs), with **N1-R1/N1-R2** closed in the same commit (`audit-h2`, M-1165). Q1's phrase half
  (`Q1-F`) and the draft `Send` (`InboxModule.tsx:736`, the client half) stay open; the server's 400 is the guard.
- **P8-17** — **PARTIAL: the live timed week is done and acceptable, and the row waits on the auditor's recheck, not
  on a confirmed root cause.** Measured 2026-11-12: after simming 2026 week 1 on the live franchise,
  `watch_save --once` spent **8 min 10 s** through load + engines + inbox/scouting/archive + league office (272
  games, save written, run 1 `WRITTEN`); the media step then went silent for 12 min and was cut off at 21 min 28 s.
  **`d1fe9387` guarded two ways the silence could have happened** — the step's progress used bare `print()`,
  block-buffered into the ingest child's log and discarded when the run was killed, and no media-step client had an
  HTTP timeout — but that commit is hardening, not a diagnosis, so **no root cause is recorded as confirmed**
  (M-1420's F7 wording; the checklist row now says the same). The step now logs `[Newsroom] stage: …` before each
  stage with a 60 s heartbeat and a run duration, and every media call, connect and lock is bounded
  (`MU_MEDIA_CALL_TIMEOUT_S` 300 s, `MU_MEDIA_DB_CONNECT_TIMEOUT_S` 30 s, `MU_MEDIA_DB_LOCK_TIMEOUT_S` 120 s). The
  audit's F6 (the SIGTERM test could not lean on the runner's buffering) closed at **`6b7468d5`** (`audit-h2`,
  M-1162); its 2 MED + 5 LOW were already on `main` (`47b87452`, `78ed2136`, `938ec974`, `6b7468d5`), and
  `fix-p8-17-findings` verified all seven at HEAD `d33e0c84` with the audit's own repros and landed nothing new
  (M-1420/M-1421). **The live timed week is DONE 2026-11-13** (`p8-17-week3-timed-2`, M-1348): one managed week
  moved `CAREER-MU2026`/`madden_mu2026` to 2026 week 3, then a detached timed `watch_save --once` ran **1,351 s
  (22 min 31 s), exit 0** — load 16 s, engines 34 s, league office 46 s (run 2 `WRITTEN`), media 1,250.7 s (93%),
  freeze 2 s; `news_feed` 29→288, `llm_usage` 343→980; verdict acceptable
  ([`P8_17_WEEK3_TIMING.md`](P8_17_WEEK3_TIMING.md)). The earlier 12 silent minutes are also explained: that week's
  media slate *did* complete on the old code (14 articles + 15 tweets, 343 `llm_usage` rows), ~4 min after the
  parent was killed — the ingest child outlived the parent, so its output was discarded, not a hang.

---

## P9 — 2026–2033 → the 2034 takeover

| ID | One-line ask | Status |
|---|---|---|
| P9-01 | Run 2026–2033 as a fully CPU league | NOT FOUND |
| P9-02 | Monthly health check | NOT FOUND |
| P9-03 | 2034: mark the team user-controlled and hand over | NOT FOUND |
| P9-04 | Post-takeover QoL pass | NOT FOUND |

**Evidence**

- All four: nothing to run yet. P9 is downstream of P7; `madden_mu2026` is at 2026 week 1 with no completed
  season (`league_state` 2026/1; its 272 `games` rows are the seeded schedule — every week from 2 on is 0–0 and
  only 15 week-1 rows carry a non-zero score).

---

## Appendix A — FOLLOW_UPS traceability (as it stands today)

The checklist claims "every open row in `docs/FOLLOW_UPS.md`, mapped. Nothing is dropped." That is now **mostly**
true but not exactly: `docs/FOLLOW_UPS.md` has **11 open rows**. Eight of them appear below; two of them
("Agent Wire quality targets unmeasured", "Agent Wire blind A/B + live post read") are checklist items P8-02 and
P8-03 but have no row in this traceability table; and one ("Mid-season head-coach firings") is mapped nowhere.

| # | Follow-up | Ticketed at | Today |
|---|---|---|---|
| 1 | Scouting-director wiring | P1-11 | landed (receipt applied 2026-11-13; 32 directors live) |
| 2 | SCOUT risers needs-proxy | P1-14 | landed (decision) |
| 3 | Interview summary voice | P1-13 | landed |
| 4 | Voter article alignment | P1-12 | landed |
| 5 | Agent loops U3 wiring | P1-05 | landed |
| 6 | Agent Wire U3 | P1-06 / P8-01 | landed |
| 7 | Retirement restore authority (G4) | P1-07 | landed |
| 8 | Free-agency contract-row creation | P1-08 | landed |
| 9 | Inbox latency spike + `llm_compare` | P1-09 | landed |
| 10 | Inbox page visual check | P8-08 | landed (re-walk 2026-11-12) |
| 11 | Press cloud latency + constants | P1-10 | landed |
| 12 | Press migration not applied | P1-01 / P1-04 | landed |
| 13 | Presser page visual check | P8-09 | landed (2026-11-12, report §9) |
| 14 | `OPEN_PRESSER` navigation | P1-15 | landed |
| 15 | Madden pilot live acceptance | P2-01 / P2-02 | landed (P2-01/02) |
| 16 | Supersim tuning loop never run | P4-01…P4-04 | open |
| 17 | Trade-talks migrations not applied | P1-01 / P1-04 | landed |
| 18 | Trade-talks replay + review | P1-25 | landed |
| 19 | Trade Machine + League Talks visual | P8-10 | landed (2026-11-12, report §9.7) |
| 20 | Carried talk loses its flags | P1-16 | landed |
| 21 | Carried-talk team accounting | P1-17 | landed |
| 22 | Comp-pick producer not wired | P1-18 | landed |
| 23 | Comp-pick article scheduling | P1-19 | landed |
| 24 | Report-card migration not applied | P1-01 / P1-04 | landed |
| 25 | Report-card producer not wired | P1-20 | landed |
| 26 | Report-card article scheduling | P1-21 | landed |
| 27 | Facility sensitivities + Q2 refusal | P5-12 | IMPLEMENTED (`73959905`), wired into the wave path 2026-11-17; gated on personality activation, shadow measurement owed |
| 28 | CPU owner facility-upgrade AI | P1-23 | landed |
| 29 | Staff-contracts migration not applied | P1-01 / P1-04 | landed |
| 30 | Staff-contract producer not wired | P1-22 | landed |
| 31 | Godfather trigger gates | P1-27 / P5-13 | P1-27 landed; P5-13 built, report-only (`31a087b0`), shadow measurement owed |
| 32 | Post-unilateral trade flow re-measure | P1-25 / P3-08 | P3-08 open |
| 33 | Trade Finder misses rival overpay | — (no gate) | open by design |
| **—** | **Mid-season head-coach firings** (FOLLOW_UPS, added after the P3-07 audit) | **not mapped** | **open** — Appendix A needs a row 34 |
| **—** | **Agent Wire quality targets unmeasured** | **no Appendix A row** (checklist P8-02) | open |
| **—** | **Agent Wire blind A/B + live post read** | **no Appendix A row** (checklist P8-03) | open |

Count: **24 landed/closed, 9 open or partial** across the 33 numbered rows, plus 3 open rows the table does not
carry (the mid-season firing row and the two Agent Wire rows).

---

## Appendix B — Corrections to Appendix B (§13/§13.1) of the checklist

Appendix B describes 2026-11-09/10. These are the facts it now gets wrong, all checked today:

| Checklist says | Today |
|---|---|
| "127/127 migrations" (§13, both databases) and "128 applied" (P1-04) | **144 applied / 0 pending / 0 drifted / 0 in ledger only** on `madden_test` and `madden_mu2026` when re-read 2026-11-12 (board M-0640), and `db/init_db.sql` current at 144. **`db/migrations/` now holds 146 files** (`ls db/migrations/*.sql` on 2026-11-13): `2027_02_30_fact_gate.sql` and `2027_02_31_p5_shadow_observability.sql` are the two newest, and the latter is still to apply on both databases (checklist §0.1). This pass had no database, so it did not re-read the ledger. |
| "Pilot catalog: 19 screens after P2-01" (§13) and "27 screens" (§13.1, P2-02) | **40 screens** in `tools/madden_pilot/catalog.json` (`len(catalog["screens"])`, 2026-11-13), including `ACCOUNT_ERROR` and the offseason/live-event set. |
| "the seven newest migrations replay as no-ops" (P1-03) | True when written; the ledger carries 144 applied and the newest file is now `2027_02_31_p5_shadow_observability.sql` (`2027_02_29_stats_counter_season_games` was the head in November). |
| "Uncommitted work in the tree: `docs/MOD_INSTALL.md`, several plans, plus untracked research and Colab-result ZIPs" (§13) | Different tree now: the tracked modifications are a moved `docs/done/OPENCODE_*` pair and `docs/done/PRE_PC_WORK_2.md`, plus `headshots/local/backends.py`, `tools/article_model_compare.py`, `tests/test_article_model_compare.py`; a large set of untracked PNG/ZIP/PDF files sits at the root. Not mine, left untouched. |
| "Databases: … `madden_v3_eval_20261030` …" | Still true; the cluster now also holds `madden_press_scratch`, `madden_tt_voice` and five `mu_scratch_*` audit/builder databases (`pg_database`, read-only). |
| "Offline suite: 5,522 passed / 2 failed …" (§13.1) | I did **not** run the full suite; I ran three subsets (653+266+64 passed, 6 skipped). The 5,522 figure is not re-checked. |
| P2 numbering | The checklist has no **P2-08**; the sequence jumps P2-07 → P2-09. |
| P7-00e cites `tools/madden_pilot/jobs.py:372` | That line is now `wait_menu`; `sim_season` is at `:858` and `TUNE_SAVE_PREFIX` at `:48`. The behaviour is unchanged, the line number is stale. |
| P8-14 says `Mu Base` has "49 always-on mods" | `docs/MOD_INSTALL.md:77` says "Always on (47)". |

---

## Known-unverified: the blocked audit queue

These are **not** checklist items, but they are the "code exists, nobody has checked it" case, and any later
reader of this inventory should not mistake them for verified work:

- **stats3 R1/R2** — `26d1141` (per-game club identity, new `tests/test_advanced_metrics_coverage.py`) and its
  253-line test file. No audit verdict.
- **stats2b R1** — `07decd3` (legacy season-games bound, touches `db/init_db.sql` and
  `2027_02_29_stats_counter_season_games.sql`, both now applied to both databases). No audit verdict.
- **U18 N1** — `a641efa`: **CLOSED** by audit-5 at M-0632. The only audited item in this list.
- **`opencode-route-plan` plan reviews** — M-0618 (`dbdac5f^..8a972c0`) and M-0628
  (`dc96309^..fff897f`), blocked on quota alone.

Everything else in the audit queue is **unverified, not failed** (board M-0637/M-0642).

---

## Proposed checklist ticks and corrections — for JR

I did not edit `docs/CLOSE_OUT_CHECKLIST.md`. These are the exact lines I would change, quoted with their
section. Counts are what the evidence above supports.

**Since this section was written (2026-11-12), the checklist has taken most of it.** Of the two tick proposals
below, **P4-03 is now ticked ☑** (the fresh probe was run 2026-11-12, `p4-03-ebx`); the P7-03 tick is still open.
Two rows outside this section have also closed: **P1-11 is ticked ☑** with the receipt applied 2026-11-13, and
**P8-11 is ticked and CLOSED** (`3b8dae97` + `09c9282b`). The corrections in items 3–8 are still open in the
checklist as far as this pass read it, with one change: the P7-00e line number to substitute is now
`jobs.py:418` (`save_name_refusal`).

### Would tick (☐ → ☑)

1. **§9 P7-03** —
   > "| ☐ | **P7-03** | Create the 2026 franchise; register it: `python3 -m pipeline.watch_save <save> --once --auto-init --franchise-name <name>` with **no** `--user-team`. | `db.franchises list` shows it active; its DB exists. | M |"
   → tick, with the correction "as the seeded `madden_mu2026` (P1-04); the canonical start remains P7-06",
   because `db.franchises list` shows `madden_mu2026  league_id=1287775425  saves=CAREER-MUBASE` and its
   216-table database exists.

2. **§6 P4-03 (optional)** —
   > "| ☐ | **P4-03** | **Fail → verify EBX access.** `MmcHarness.exe info` → `ebx_readable: true`, `key_source: editor_builtin`. Never search for or download the key. | Info returns true. | S |"
   → tick with "verified 2026-10-31 before P4 started (`docs/reference/MOD_BUILDING.md:152`); re-probe when
   P4-01 runs". I would only tick it if JR accepts a documented past probe.

### Would correct in place (no status change)

3. **§9 P7-00e** — replace `(tools/madden_pilot/jobs.py:372)` with `(tools/madden_pilot/jobs.py:418,
   save_name_refusal; `TUNE_SAVE_PREFIX` at :48)`. The line moved; the guard is the same. (The checklist has since
   ticked this row — it is built at `bcd59b55` — so the correction now names the built rule.)

4. **§4 P2-02** and **§13** — "27 screens"/"19 screens" → "40 screens today
   (`tools/madden_pilot/catalog.json`, 2026-11-13)".

5. **§3.1 P1-04** — "128 applied" → "144 applied (2026-11-12; board M-0640)", and §13's "127/127" the same.

6. **§12 Appendix A** — add a row **34**: "Mid-season head-coach firings | CLOSE_OUT_CHECKLIST P3-07 audit |
   P3-07 / unassigned", and rows for the two Agent Wire follow-ups (→ P8-02, P8-03), so no open `FOLLOW_UPS`
   row is unmapped.

7. **§3.5** — `FRESH_SAVE_STRATEGY_NOTES.md` is still in `docs/in_progress/`; either move it to `done/` or
   delete it, per the row's own disposition.

8. **§10.4 P8-14** — "49 always-on mods" → decide whether the number should be 47 (`docs/MOD_INSTALL.md:77`)
   or the doc is behind the pack.

### Would leave unticked, with a note

- **P5-01** — "every feature must be able to reach `shadow`" is true of the switchboard in both readable
  databases and is test-covered, but I did not inspect a `madden_tune_*` database; the note belongs on the row
  when P5 starts.
- **P6-01 / P6-02** — the CLI verbs exist; nothing has been exported or imported (0 clearance rows).
- **P7-00** — (e) is the one missing sub-step; the rest is done.
- **P7-04** — setup is implied by `CAREER-MU2026` being the clone source, but its own save read-back is a
  PC check I could not run.
