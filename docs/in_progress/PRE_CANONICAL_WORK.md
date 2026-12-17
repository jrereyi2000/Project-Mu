# Pre-Canonical Work — Master Backlog and Grouping

**Recorded:** 2026-12-17 (EST) by `orchestrator-19` at JR's request so the priority grouping survives chat/UI loss.
**Maintained by:** `orchestrator-19` (update the status cells/owners as sessions land; link evidence in run reports/board).
**Companion sources:** `docs/CLOSE_OUT_CHECKLIST.md` (P7/P8/P9 rows), `docs/reference/TRADEOFF_REGISTER.md` (T-01…T-52), `docs/reference/OPEN_DECISIONS.md`, and the plan docs under `docs/not_started/`, `docs/in_progress/`, `docs/done/`.
**Status snapshot:** 2026-12-17 ~08:00 EST — PostgreSQL is **up** (`madden-db` container, port 5432 listening); **`audit-c5` signed off (quota 5h 87%, resets Thu 09:50 EST; weekly 83%, resets Mon 03:00 EST) — audit queue is paused waiting for the next auditor**; several builders are running (listed in the tables below). The canonical 2026 start is **not** yet approved (`P7` rows are open).

**How to read:** every outstanding item from the pre-canonical discussions appears once, grouped as **Start Blockers**, **Alongside canonical franchise**, **Closed / not blockers (audit debt)**, or **Post-start**. `T-xx` IDs are tradeoff-register entries; `P7/P8/P9` IDs are close-out checklist rows.

---

## 1. START BLOCKERS (before the canonical 2026 franchise)

### 1a. 2026-12-17 Madden update recovery — blocks ALL PC/P7 work (JR, 2026-12-17)

Madden 27 updated at **~07:33 EST 2026-12-17** (`Madden27.exe` 247,687,056 B, `_Madden27.exe.orig`; game files rewritten). JR: **"PC sessions wont work we're going to need to update the SDK and stuff first"** and **"we also are going to need to make sure no mods broke, if so fix them."** Until this recovery is done, no `madden_pilot` launch/sim, no P7-03/04/05/06/08, no P8-14 or P8-13 PC track. `p8-14-full-year-check` was halted (M-5389).

| Step | What | Status / owner |
|---|---|---|
| **U1 — SDK update** | Launch Madden **once vanilla** through EA Desktop (ModData holds only Default), then let MMC's **Update Profile SDK** window update (`TmpProfiles/MADDEN27SDK.dll`, MMC cache rebuilt) — hand step at PC; or new MMC/SDK release if MMC is updated upstream. | **Not started** — `new-build-recovery-dec17` (M-5390) will diagnose and QUESTION JR for the hand step if MMC needs it. Current profiles: Editor `MADDEN27SDK.dll` 2026-10-21 25,126,912 B; ModManager `MADDEN27SDK.dll` 2026-12-08 25,131,520 B; Editor cache 2026-12-08 16:31; Manager cache 2026-12-08 14:54. |
| **U2 — Harness/cache refresh** | `MmcHarness.exe info` processes the patch (expect 3–5 min first call), reports new `game_build` = `cache_build`, `ebx_readable`; refresh MMC Editor/ModManager caches; check `tools/mod_builder/asset_index.py` cache-layout recognition on the new `madden27.cache` (it fell back to heuristic scanning on 3491796). | **In progress:** `new-build-recovery-dec17` (M-5390) — new build appears to be **`3495249`**; landed `4b81a2d9` `fix(mod-index): allow an empty ebx type in the build 3495249 cache layout`. |
| **U3 — Mod compat audit** | Check every enabled mod in `Mu Base`, `Mu Tune`, `Mu Test`, `Mu Bench`, `Mu Faces` (+ any other used packs): asset-target listings vs new build (`find` ebx/res/chunk), `check.json`/game_version, legacy collector chunks (vanilla `corenode.ast` hash vs previous; `Presentation_Common` chunk id). List which mods broke or lost targets. | **Running:** `new-build-recovery-dec17` (M-5390). |
| **U4 — Rebuild/fix broken mods** | Rebuild our legacy `Mu_FranchiseOnly` under new slug `franchise_only_b<newbuild>` (`Mu_FranchiseOnlyB<newbuild>.fbmod`), swap in place across packs with `manager_config.backup-*` first; rebuild any other broken Mu mod / repair/disable third-party mods with JR's call; keep old filenames untouched. | **Running:** `new-build-recovery-dec17` (M-5390). |
| **U5 — Verify packs live** | Launch `Mu Base` (and `Mu Tune`/`Mu Test`/`Mu Bench`/`Mu Faces` as applicable) through JR's Task Scheduler elevated launch / PC hand; confirm `applied_verified` at FRANCHISE_LANDING, `crashlog.txt` untouched, stale pre-update `ModData/<pack>` cleared; record pack fingerprints/sha and new build. | **Running:** `new-build-recovery-dec17` (M-5390); PC hand if UAC/SDK dialog. |
| **U6 — Docs + unblock** | Update `docs/reference/MOD_BUILDING.md` §8, `docs/MOD_INSTALL.md`, `docs/reference/MADDEN_FAILURES.md` §6, `PROJECT_SPEC.md` via `tools.commit_paths`; note pilot catalog/screen-anchor check needed on the new build; then resume **P8-14** (`p8-14-full-year-check` or a new session) and P7 PC steps. | **Running:** `new-build-recovery-dec17` (M-5390); resume P8-14 after. |

### 1b. Hard P7 / ops floor — required, not yet done

| ID | Outstanding | Status / owner | Notes |
|---|---|---|---|
| **Ops — Postgres** | PostgreSQL must be running for P7-04/P7-05/P7-06 and real-PG checks. | **UP 2026-12-17** (`madden-db` container, 5432 listening). | Real-PG checks can now run; previously NOT RUN across U14/seed_verify/test-prune/seasonal. |
| **Ops — PC slot** | Reserve a PC session for the P7 sequence (and P8-13/P8-14 PC checks). | **BLOCKED on 1a update recovery** | Only one PC session at a time; claim PC resource on the board. |
| **P7-04** | First `league_office setup` on the canonical franchise DB + read-back (32 users, fill-roster off, every player 50). | **Not started** | Checklist still marks open despite P7-00(c); confirm/re-run on the canonical DB. |
| **P7-03** | Create/register the canonical 2026 franchise DB (`pipeline.watch_save <save> --once --auto-init --franchise-name <name>`, no `--user-team`); confirm active in `db.franchises list`. | **Not started** | Needs PC + DB + JR's start go. |
| **P7-05** | Run `tools/seed_verify.py` on the canonical DB: 32 owners, 96 coach profiles, 32 GMs, lifecycle inventory, `nfl_history` 1999–2025 loaded, `personality.features` all active. | **Preflight built** (2026-12-16, `P7_05_SEED_VERIFICATION.md`); run pending P7-03. | 9 offline tests in `tests/test_seed_verify.py`. |
| **P7-08 / T-52** | Insert Marcus Whitfield as a player (spare-FA donor insertion; identity/QB/Stanford; DB `players` row link; personality profile + role-link carry-over). Trial on `CAREER-TUNE-*` clone first, then `CAREER-MUBASE`/`CAREER-MU2026`. | **Not started** | Just before canonical start; PC + DB. |
| **P7-00(d)** | Scope canonical watcher with `--pattern "CAREER-MU*"` when the live league starts. | **Not started** (P7-00 a/b/c/e/f done) | Start-time step. |
| **P7-06** | Start `pipeline.watch_save` (P7-00d pattern), `weekly_freeze`, site; run 2026 week 1 end-to-end (sim → ingest → engines → league office → media). | **Not started** | Final go/no-go. |

Already ticked: **P7-01** roster mod, **P7-02** save checks (Run 3, 2026-12-16), **P7-07** tuning closed/frozen.

### 1c. Pre-start decisions/builds (Group A) — status as of 2026-12-17

| Item | Outstanding | Status / owner | Notes |
|---|---|---|---|
| **T-32** | Live first-offseason **prior pick curve** (fresh DB has no `actual_pick` rows; flat parent risks 40–44 vs 45–84 trade-volume collapse). Enable stored prior curve for live until actuals exist, then fit actual; tests; confirm F4 staged reservation/negative-value check. | **Done (`26fa26e1`)**: live/fresh stored prior pick curve when no `actual_pick` rows exist; guard; tests + A4/spec/T-32 docs; F4 confirmed landed/CLOSED (`c7f89d5e`+`ad3a4c9e`). Awaiting `audit-c5` recheck. | Token late pick for negative-value veteran dumps still not constructed and remains out of scope per M-4679 (JR-facing residual). |
| **T-36** | Close all **P5 feature/shadow gaps**: `staff_moves` tree-edge/mentor column + persist `tree_shadow` (new migration/ledger sync); shadow observability for `scout_directors`/`media_voters`; readers/comparators for unread/file-only evidence; safe `MU_NO_LLM` halves handling; tests. | **Done (`67014342`, `10cb094a`, `b2a2a2b`)**: new migration `2027_03_10_staff_moves_tree_provenance.sql` + init_db ledger; tree columns/tree_shadow persisted; safe `MU_NO_LLM` refusal + model-half readers (`NOT_MEASURED` explicit); shadow observability for media_voters/scout_directors verified + readers/tests; `docs/in_progress/P5_GAPS_CLOSURE_PLAN.md`. **audit-c5 PASS with 4 LOW findings (M-5383)** — follow-ups open. | No code/schema residual. Remaining D1–D4 are data (FA band, holdout/trade-request band, hire-quality dataset, cash-to-cap) marked not scorable in P5; `t35-data-gaps` sourcing proxies. |
| **T-40** | `server/franchise_api.py:_score` user-offer scorer **omits facility inputs** present in engine/transactions context; add parity + equal-score test. | **Done (`036a2b0f`)**: `team_context` returns latest report card `facility_score` + 8 category grades (None when absent); `_score` passes both inputs; 175-line equal-score test. Awaiting `audit-c5` review (M-5382). | Marked OBSOLETE/closed in register. |
| **T-23** | `pshd_0024` **year-mismatch stop loosened**: restore independent week+year signal (or VLM/OCR reread) without reintroducing the 103-frame false-stop class; tests; or formally narrow/accept with audit. | **Done (`a413c9b0`, register hunks `7a6cc038`)**: `header_band.read_band_header` colon/`WEK` unreadable-pixel-year now returns `week: None` (unproven/stops) instead of OCR year beside proved week; no-PNG fallback retained; independent drawn-year + band-week corroboration restored without the 103-frame class; 5 new T-23 tests (735 passed). **Awaiting next auditor** (M-5427). | Safety / save-integrity review closed in code; T-20 files unblocked. |
| **P8-14** | Full-year + offseason + 2026→2027 **rollover crash-free check** on current `Mu Base` (incl. `fatrot-1`) on a `CAREER-TUNE-*` clone; record pack fingerprint/read-back. | **BLOCKED on 1a update recovery** — `p8-14-full-year-check` signed off (M-5411): EA auto-update hit during its launch (`GameUpdateRequired` → 89 game files updated; old-build Mu Base launched windowless/stuck), no pass measured, PC released, no commits/doc. Clone **`CAREER-TUNE-FULL26`** (week 1, sha `5f2a3225…`) left in saves; artifacts `data/pilot_runs/p8_14_{clone,launch,launch2}`. Fresh P8-14 session resumes after U1–U6. | Regular-season crash-free was measured on older pack; not the full year/rollover. |
| **T-28** | Research whether missing **275 encrypted legacy payloads** (playbooks/FTC/Lua) affect supersim RB/untunable numbers; deep web search for public 3491796 release/plaintext; read-only proof that supersim repack/Mu Base applies cleanly on build 3491796; plan A/B probe/import if obtainable. | **Delivered 2026-12-17:** `t28-legacy-payloads` (M-5326) — `docs/reference/T28_LEGACY_PAYLOADS_RESEARCH.md` + `docs/not_started/T28_LEGACY_PAYLOAD_PLAN.md`. Proof PASS (build 3491796 live; Mu Base 19/19 `.mods.json` match incl. `fatrot-1`; FATWINDOW7 285/285). No public 3491796+ release/plaintext found; playbook influence plausible (EA deep dive; `throwto_weight_playbook_odds` 40 in p4-final) but unmeasured. **Next:** JR approve PC probes/batch/A-B in the plan. | Never decrypt others' mods; no Madden launch/save/pack writes in research session. |
| **T-35** | Build missing real-NFL datasets/proxies ourselves: snapshot-origin entry seasons, own-position snap-count "started", coordinator/GM/HC hire-quality/tenure, contract/cash/facility proxies; sources/licenses; extraction scripts/derived data. | **Done (`4e232feb`)**: `tools/t35_{entry_seasons,started_proxy,hc_tenures,staff,contracts_cash}.py` + 9 derived CSVs in `data/history/` + `docs/reference/T35_DATA_GAPS_RESEARCH.md` + `docs/not_started/T35_DATA_BUILD_PLAN.md`; 9 tests passed. Awaiting `audit-c5` recheck. | Follow-up after audit: wire these datasets into P5 reporting/comparators (D1–D4 were marked not scorable in P5 by T-36 code). |
| **T-22** | Save-first `advance` redesign (`press advance → quit → read autosave header → decide → copy`, explicit authoritative-file rule); remove the 262/285-stop class; keep hard guards; tests. | **Done (`1bdf052a`)**: `_save_first_verdict`, `_verify_loaded_save_first`, stepped advance + `_copy_autosave`; plan `docs/done/PILOT_SAVE_FIRST_ADVANCE_PLAN.md`; +647/-116 tests. Awaiting `audit-c5` recheck (M-5402). | Offline; T-23/T-20 unblocked. |
| **P8-13** | Dynamic presentation PC track **P0–P4** + cut-over to static mode (blocked on 1a update recovery) (`Mu Test` → Seat-1 acceptance incl. owed halftime run → `Mu Base` release gate); D35 25 original-EA `known_media_gaps` ruling; Build 2 logos/music separate. | **Not started** — PC + JR; offline U1–U6 built and audits closed. | Start blocker only if static presentation mod is wanted live in 2026; otherwise alongside/post-start. (`OWNED_PRESENTATION_MOD_PLAN` is the same track.) |
| **T-09** | Board render projection, DLQ/pending cleanup, drop `cat >>` guidance; confirm listeners. | **Code/docs done (`bc9fa325`)**: `tools/mu_coord/reconcile.py` + `reconcile [--apply]`, `ack_signed_off_pending`, render cutover tests, `cat >>` guidance removed; **live projection still `append`** — 10 legacy append listeners block live flip. **audit-c5 PASS with 1 MED, 1 LOW, 1 NIT (M-5387)** — live reconcile safe. | Ops switch ready in docs; apply once legacy listeners cycle to `mu_coord inbox --watch`; active pending kept (51,784), DLQ report-only. |
| **T-13** | Invented-quote rule / grounded **quote-provenance + fact gate**; re-decide invented quotes under real names in voiced media. | **Landed 2026-12-17** (`c8514e36`, `1edb89df`, `bb123de5`, `t13-groundedness`, M-5367); **awaiting next auditor** (HANDOFF M-5419) + **JR voiced-media decision** (invented named quotes `voiced_safe:false`; strict mode flag `GROUNDED_STRICT_NAMED_QUOTES`): `newsroom/groundedness.py` + fact-gate wiring (`quote_provenance`/`grounding` payload, rubric passes 4–6, writer rule), audit `docs/reference/T13_GROUNDEDNESS_AUDIT.md`, 196 targeted offline tests passed. Awaiting `audit-c5` recheck; **JR voiced-media decision open** (recommended: voice only evidence-backed/transcript quotes; `quote_manifest()` ready). | Not a technical P7 blocker; JR editorial call for voiced rule. |
| **T-17** | Template fallbacks / 4 s inbox budget / 10 s press wait: measure fallback share on current models, raise budget/reduce template misses. | **Done (`9b862e0e`, `7a6cc038`; signed off M-5432)**: audit found inbox budget already 10.0 s since `dc961851` (register stale), press had no explicit model timeout; added `engines/fallback_telemetry.py` (`[fallback]` JSON + `placeholder_opening`), `MU_INBOX_LLM_BUDGET_S` (default 10 s, 0.01–120, per-call), bounded validation retry, `PRESS_LLM_TIMEOUT_S` 10 s (`MU_PRESS_LLM_TIMEOUT_S`) timeout falls back open while exceptions still FAILED, telemetry across writers/press; read-only DB shares: press 4/53 FALLBACK 7.5%, inbox 5/6 historical, trade rationales 6/6 TEMPLATE by design. Targeted 416 passed; full offline 12,245 passed (9 failed + 4 errors environment-related). **Awaiting next auditor** (M-5430). | JR product calls: model/default budget + template copy wording; live-week `[fallback]` telemetry read. GLM-5.3/Muse p95 exceed 10 s (model choice). |
| **Ops cleanup** | Remove `GEMINI_API_KEY` line from PC `.env`; record D49 plane decide token. | **`.env` line removed by `orchestrator-19` 2026-12-17** (verified 0 left); **D49 plane token still JR** (needs JR authority token). | Cheap; code no longer reads Gemini keys. |

### 1d. Queued behind a running start-blocker (do not start concurrently)

- *(T-20 has started — see §2a/§5.)* T-20 (`t20-agentic-pilot`, M-5406) runs waves 1–2 offline pure modules/tests now; it avoids T-23's claimed `header_band.py`/header-reading `jobs.py` hunks while T-23 runs.

---

## 2. ALONGSIDE THE CANONICAL FRANCHISE

### 2a. Tradeoff items

| ID | Tradeoff / next action | Status |
|---|---|---|
| **T-01** | Short-call writing sites on GLM; blind read + per-archetype prompt pass on current Go models. | Open |
| **T-05** | Local 7B VLM rejected → small advisory VLM state reader; Phase 0 artifacts ready. | **Audit fix landed `41d63182`** (audit-cp M-5190 non-JR findings NEW-1..3/NITs closed; artifacts re-staged); awaiting `audit-c5` recheck; JR gold review (`gold_review.html`), taxonomy choices, headline metric + Colab handoff still pending |
| **T-07** | Muse Ember step 2 / Gemini decision models parked (low-cost revisit). | Open |
| **T-11** | Keep backup of git-ignored board archive. | Open (cheap) |
| **T-14** | Fact-gate subject-resolution heuristic (`will`) — low cost. | Open |
| **T-15 (D32)** | Fuzzy week references in press memory. | Open |
| **T-18** | Social metric blind spot + P8-02 tweet implementation. | Research + `TWEET_GENERATION_PLAN.md` delivered; implementation pending |
| **T-19** | Local SDXL face-or-scene limit → FLUX.2-klein article-art adoption. | Open |
| **T-20** | Agentic/VLM pilot implementation (`PILOT_AGENTIC_PLAN.md`). | **Waves 1–2 landed (`b06d7d47`, `23818e47`; signed off M-5435)**: `trace/observe/occlusion/recovery/vlm_schema/agent.py`, additive `screens.match_report`, structured vision backend/bench, 7 test files (80 new tests; 380 targeted passed), `MADDEN_AGENTIC_PILOT.md`; defaults `MU_PILOT_AGENT=off`, `MU_PILOT_VLM_CLOUD=0`. **Awaiting next auditor** (M-5434). | JR Q1–Q3 unanswered (M-5407: cloud exception frames, local VLM host/model, model authority); deferred U6 win telemetry, U7 navigate integration, U8 jobs/step/CLI + failure taxonomy, live shadow/fallback gates — next T-20 session. |
| **T-27** | Sabos 2.2 supersim accepted as shipped — baseline/leave as needed. | Open/as-needed |
| **T-42** | Tier T facescan texture-only; in-game floor measurement owed; decide Tier T / new 3D-hair tooling. | Partial/tabled |
| **T-43** | Portrait aging old models failed → local ComfyUI edit identity-quality spike needed. | Partly superseded by seasonal early-30s plan; spike pending |
| **T-44** | Portrait pipeline pinned post-2034 → now built; finalize after seasonal tune/recheck + U6 sample run. | In progress/largely resolved |
| **T-48** | Personality release-one scope drops / neutral placeholders / deferred traits. | Open (low) |
| **T-50** | Coach progression out of scope; created coaches start modest level. | Open (revisit) |
| **T-51** | UI container flat at 1440; focus accessibility limitation. | Open (low) |

### 2b. Plans / workstreams

- **Trained-model learning pilot** — `trained-model-audit-fix` landed `41d63182` closing remaining audit-cp M-5190 non-JR items and re-staging artifacts (audit-c5 recheck queued); then **JR review** of gold sheet `C:\Users\jrere\Documents\MuPilotStateReader\gold_review.html` + 3 taxonomy choices + headline metric (full-400 vs novel-252) + **Colab handoff** (303 MB bundle + notebook, L4/A100 or signed-in browser). Other trained-model projects parked: fact-gate triage, local embeddings, short-form voice LoRA, Kokoro accent.
- **Agentic pilot** — `PILOT_AGENTIC_RESEARCH.md` + `PILOT_AGENTIC_PLAN.md` delivered; build starts after T-22.
- **Tweets** — `TWITTER_REALISM_RESEARCH.md` + `TWEET_GENERATION_PLAN.md` delivered; plan awaiting approval/implementation. P8-02 live baseline measure needs a live media week (post-start).
- **RAM hooks / live commentator** — research delivered (`MADDEN_MEMORY_HOOKS_RESEARCH.md`); recommended route: file-feed `INGAME-RESUMEDATA` + external TTS/mixer after SLOW-sim latency gate; keep file save writer; optional read-only RAM spike on throwaway offline profile; write proof/hooking separate JR decision. Nothing started.
- **Seasonal portraits** — offline U1–U5 built; `seasonal-portrait-tune` landed `e94f1152` (backlog/priority queue, realistic-rare jewelry, hair/facial cooldowns, skill-position style gate, per-player seed overrides + non-design audit fixes); awaiting `audit-c5` recheck. **Pending:** audit-c5 design questions **N-3** (age-up from base discards season jersey/hair edits), **N-8** (`Expiring` status/snapshot stage), **N-9** (ineligible carry-forward), canonical principals <75 skip 30s sheet, **Q5** deterministic bit-exact donor-plate splice; **local ComfyUI edit-quality spike**; **U6 sample run** (one canonical 2026–2033 season + jersey-swap flow test); P8-15 **U7** conditional + **U8** pack/in-game/Mu Base only after all portrait work + JR approval (Q2); draft-class base scope (signed ≥75 vs top prospects) pending.
- **Mod update watcher / updater agent** (JR, 2026-12-17) — side work to run alongside/while the canonical franchise runs: automated Madden update detection + SDK/caches refresh + mod compatibility audit/rebuild/swap/verify so future game updates don't need the manual `new-build-recovery` drill. **Delivered offline-first (`c81b365d`, `7ca355d7`, `5684c715`; `mod-update-watcher` signed off M-5418)**: `tools/mod_update_watch/` (signals, state, compat audit, planner, swap/rollback, coord defer, notify preview, tick CLI) + 20 synthetic tests, plan `docs/in_progress/MOD_UPDATE_WATCHER_PLAN.md` (160 lines), tradeoff T-53. **Awaiting next auditor** (HANDOFF M-5417); after 2026-12-17 recovery: add new build to `data/mod_update_watch/known_builds.json` + `accept-baseline --info-json`. Open for JR (plan §6): Q1 probe cadence/allow `--probe-harness`, Q2 auto-post board QUESTION/ntfy, Q3 auto-run Mu rebuild commands vs list only, Q4 third-party broken-mod policy (currently JR). Live scheduler/runner not enabled by default.
- **Dynamic presentation audit / Build 2** — offline U1–U6 built, audits closed (2 LOW/1 NIT/1 INFO non-blocking); PC P0–P4 listed under 1b; D35 25 original-media `known_media_gaps` ruling; Build 2 logos/music separate follow-up (Q1).
- **College women headshot audit** — active other session (`Headshot generator`); `docs/in_progress/COLLEGE_WOMEN_HEADSHOT_AUDIT.md`.
- **Regional accent PoC plan** — paused awaiting JR local-vs-paid choice (`docs/not_started/REGIONAL_ACCENT_POC_PLAN.md`).
- **Madden update watcher** — offline-first design + implementation landed (`docs/in_progress/MOD_UPDATE_WATCHER_PLAN.md`, `tools/mod_update_watch/`, `tests/test_mod_update_watch.py`, M-5392): detects patch via MmcHarness build/fingerprint vs local hints (mtime touch ignored), defers on `mu_coord` PC-busy, audits packs, plans new-slug rebuilds + in-place swap/rollback, composes board/ntfy notice; dry-run default, no live PC/network. **Next:** add the 2026-12-17 new build metadata + baseline (`accept-baseline --info-json`), answer plan Q1–Q4 and wire the live runner/scheduler (side work while the franchise runs; no save/DB writes).
- **Phone sim** — existing `docs/in_progress/PHONE_SIM_PLAN.md` (other workstream).

---

## 3. CLOSED / NOT BLOCKERS (status + remaining audit/cleanup debt)

| Item | Status |
|---|---|
| **T-34** | **Verified closed:** `db/db_handler.py` reduced to `_get_or_create_team`/`get_current_league_state` (1.7 KB); legacy `insert_season_stats`/`GREATEST` gone; old callers deleted by hygiene. Mark obsolete in tradeoff register. |
| **T-37** | Obsolete — Gemini re-read/extract removed (D49). |
| **T-45** | Retired — Gemini TTS/`voice_cast` gone (D49); local Kokoro remains future route. |
| **T-46** | Resolved — presentation builder 275 specs / 0 deferred; 25 original-media gaps tracked separately. |
| **T-39** | Mostly closed by hygiene cleanup; verify/close residual. |
| **Repo hygiene + U14 parity** | Done (`1f7d5e54`); audit-c5 F1–F3 CLOSED; 2 LOW stale spec text; real-PG checks NOT RUN (now Postgres up). |
| **Test-suite relevance audit + prune** | Done (`0931cb35` audit, `e53202c2` prune); audit-cp PASS, 2 LOW/2 NIT. |
| **Gemini API retirement** | Done (`121383e8..bfe2782c`; plan `docs/done/GEMINI_API_RETIREMENT_PLAN.md`; fix `0614026e`); audit-c5 F1–F7 CLOSED; new **N1 LOW** (two static imports bypass guard), **N2 NIT** (case-sensitive paid-id regex), **N3 NIT** (README prefix list), **P1 process LOW** (spec commit sweep); `.env` line removed; D49 plane token JR; `MuPhone/` untouched. |
| **MmcHarness windowless fix** | Done (`f079c12a`); audit PASS 1 MED/3 LOW/3 NIT; F1 closed; remaining lows/nits open. |
| **MmcHarness output move** | Done (`77f41377`); audit PASS no findings; whitelist `C:\Madden27Modding\MuHarness\bin` in Norton. |
| **Dynamic presentation offline build** | Done (`64d11907..4339feaa` + fixes `8d438cb2`); all findings CLOSED; 2 LOW/1 NIT/1 INFO non-blocking. |
| **Seasonal portrait offline build** | Done (`cc2cab2e..4d6aebc8`, amendments `3652f67f`, tune `e94f1152`); audit-c5 recheck pending + design questions under 2b. |
| **Real-PG checks** | Postgres now up; real-PG tests/checks previously NOT RUN across U14 parity, `seed_verify` F1, test-prune D4c, seasonal. |

---

## 4. POST-START (after 2026 week 1)

- **P9-01** run 2026–2033 as a fully CPU league (weekly sim → ingest → engines → league office → media; weekly freeze on commits).
- **P9-02** monthly health checks (league shape, decision rates).
- **P9-03** 2034: mark user team + Command Center handover.
- **P9-04** post-takeover QoL pass (final validation of checkpoint 2).
- **P8-02 ◐** live social baseline measurement against 2036; **P8-15 ◐** portrait pack release only when all portrait work is done + JR approval; anything deferred above.

---

## 5. Active sessions at snapshot (2026-12-17 ~08:00 EST)

- **Running:** `new-build-recovery-dec17` (M-5390, PC recovery — claimed Madden PC, new build **3495249** detected, asset_index fix `4b81a2d9` landed; mod audit/rebuild next). Other JR-started sessions: `canon-timeline`/`canon-ui` (M-5414), `college-women-headshots`/`college-women-bodies` (M-5397).
- **Signed off since the first list:** `t20-agentic-pilot` (T-20 Waves 1–2 `b06d7d47`+`23818e47`, M-5435), `t17-template-fallbacks` (T-17 `9b862e0e`+`7a6cc038`, M-5432), `t23-year-mismatch-safety` (T-23 `a413c9b0`, M-5428), `p8-14-full-year-check` (blocked by EA auto-update, no commits, PC released, M-5411), `t13-groundedness` (`c8514e36`/`1edb89df`/`bb123de5`, M-5421), `mod-update-watcher` (`c81b365d`/`7ca355d7`/`5684c715`, M-5418), `pilot-save-first-advance` (T-22, `1bdf052a`), `t28-legacy-payloads` (`ca581af7`), `t40-offer-score-parity` (`036a2b0f`), `t35-data-gaps` (`4e232feb`), `t09-board-render-cleanup` (`bc9fa325`), `trained-model-audit-fix` (`41d63182`), `t32-prior-pick-curve` (`26fa26e1`), `p5-gaps-closure` (`67014342`/`10cb094a`/`b2a2a2b`).
- **Auditor:** **`audit-c5` signed off** due to quota (M-5423/M-5424). Waiting for the next auditor: **M-5402 T-22 `1bdf052a`** (report `data/audit_reports/audit-c5-1bdf052/REPORT.md` pending from its subagent; check evidence/post verdict or rerun), **M-5417 mod-update-watcher**, **M-5419 T-13 groundedness**; also waiting: T-23 (`a413c9b0`, M-5427), T-17 (`9b862e0e`+`7a6cc038`, M-5430), T-20 (`b06d7d47`+`23818e47`, M-5434), new-build-recovery-dec17. Verdicts already posted awaiting fix builders: M-5318/M-5332 seasonal, M-5364 T-32 F1 MED, M-5383 P5 F1–F4 LOW, M-5387 T-09 M1 MED, M-5388 T-35 2 HIGH/4 MED, M-5391 T-40 F1 MED (JR A/B), M-5309 gemini N1–N3, M-5286 U14 N1/N2 LOW, M-5363 pilot NEW-A NIT; still open from M-5255 with no fix NOTICE: M-5198 `f079c12a` F2–F4, M-5225 dyn-pres lows, M-5254 test-prune lows.
- **JR decisions waiting (from audit M-5423):** seasonal N-3/N-8/N-9/canonical <75/Q5 splice/JQ-1..4; T-40 option A/B; T-35 OTC publication terms; T-22 plan (built); T-13 voiced-media invented named quotes; mod-update-watcher Q1–Q4.
- **Queued:** **P8-14** resumes after `new-build-recovery-dec17` finishes (clone `CAREER-TUNE-FULL26` ready); **P7 PC steps** and **P8-13** also wait on update recovery. Postgres is up.
