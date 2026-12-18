# Project Mu — Tradeoff Register

**Date:** 2026-12-16
**Author:** `deepseek-v4.1-flash (tradeoff-audit)` — HANDOFF M-5117 from `orchestrator-19`
**Scope:** RESEARCH / AUDIT ONLY. No code, no PC, no database writes. Read-only queries against the coordination DB and the OpenCode session DB.
**Update (2026-12-16, Gemini Developer API retirement `OPEN_DECISIONS` D49):** the paid Gemini Developer API (text, embeddings, vision, images, paid TTS) was retired on 2026-12-16. Active entries below that named Gemini API as a current route/fallback/TTS are amended or marked superseded/obsolete; their measured numbers and dated rationale are kept as history. Antigravity `gemini-4-*` subscription routes are not the Developer API and stay.
**Question (JR, 2026-12-16, relayed in M-5117):** where did a model have to make a tradeoff in Project Mu's history — what was it, is it still relevant, and should it be re-evaluated now that we may have more freedom, tokens and better models?

---

## 1. Definition and method

**Tradeoff (M-5117):** a point where a model (not JR's own ruling — though exceptions/deferrals JR ratified are marked `[JR-ratified]`) chose one side of a compromise: a workaround, scope cut, approximation, deferred item, accepted exception, temporary hack or heuristic. Pure JR decisions with no compromise are excluded and listed separately in §4.

**Surfaces mined (all local, read-only):**

| Surface | Size / what was read | Result |
|---|---|---|
| `docs/agent_board_archive/*.md` (29 files) + `AGENT_CONVERSATION.md` | ~9.5 MB; parsed 5,065 distinct `M-` numbers (max M-5119; duplicate numbers kept verbatim per board rule), every message body keyword-scanned | 177 strong-phrase hits (tradeoff/deferred/for now/not worth/we accept/good enough/known limitation/workaround/approximation/cut corner/compromise/out of scope/punt/hand-wave), 180 workaround/temporary/placeholder/by-hand hits, 38 heuristic/approximation hits, 362 for-now/acceptable hits; candidates read in full |
| `data/coord/mu_coord.db` (SQLite, opened `mode=ro`) | 2,444 messages; 51 decisions; 293 sessions; 51 decisions read in full with titles/bodies | Matches `OPEN_DECISIONS` D1–D48, D100–D102; no extra decided tradeoff missing from the docs |
| `docs/reference/OPEN_DECISIONS.md` | All 1,040 lines / D1–D48, D100–D102 read | Every decision classified: accepted exception, deferral, or pure ruling |
| `docs/reference/*.md` (91 files) + `docs/done/*.md` (~100 files) + `PROJECT_SPEC.md`, `CLOSE_OUT_CHECKLIST.md`, `AGENTS.md` | Keyword grep (~400 strong hits across 120+ files); all candidate sections read in context | Primary source for what was built, why, and current status |
| `git log` | 3,496 commits; messages scanned for tradeoff/deferred/fallback/skip/approximate/heuristic keywords | Commit shas used as evidence; no separate tradeoff record in commit bodies beyond docs/board |
| `~/.local/share/opencode/opencode.db` (889 MB, opened `mode=ro`) | 81,416 `session_message` rows, 74,948 assistant messages, 675 sessions; full parse of assistant text/reasoning for tradeoff phrases | 38 explicit "tradeoff" snippets, 168 "good enough", 113 "workaround", 98 "approximate", 96 "heuristic", 148 "for now", 200 "deferred", 87 "not worth"; transcript-only entries cite message id + session title |
| `/tmp/opencode/*.log` | 17 logs, 31,395 lines | Console echoes of board/doc/transcript content; no independent tradeoff found beyond the sources above |

**Limits.** Not every low-severity audit deferral or TODO is an entry; where a class repeated (e.g. named audit-item deferrals, shared-file commit incidents) it is grouped. Dates are the date the decision/tradeoff was recorded (UTC/EST as stamped on the board or commit). IDs are `T-nn`. "Status" is judged against the repository as it stands on 2026-12-16.

**Status key:** `Y` still relevant · `PARTIAL` partly superseded / partly open · `OBSOLETE` superseded or closed · `[JR-ratified]` accepted exception or deferral JR approved.

---

## 2. Register at a glance

| ID | Area | Tradeoff (short) | Status | Rec |
|---|---|---|---|---|
| T-01 | Models | Short-call text sites on `glm-5.3-flash` "for now"; quality read owed | Y | **Revisit now** |
| T-02 | Models | Automatic Gemini/Ollama fallback removed (fail loud / template); Gemini API retired 2026-12-16 (D49) | Y | Leave |
| T-03 | Models | DeepSeek on shared OpenCode Go allowance; direct token empty | Y | Leave |
| T-04 | Models | Auditors must be a non-builder model; no DeepSeek audit; no quota meter on Gemini routes | Y | Leave (review meter) |
| T-05 | Pilot | Local 7B VLM rejected; catalog + OCR heuristics stay | CLOSED (D50, 2026-12-17) | **Closed** — trained-model pilot path closed by JR |
| T-06 | Models | Muse limited to computer-use/builder (training endpoint) | Y | Leave |
| T-07 | Models | Muse Ember step 2 not run; Gemini decision models parked | PARTIAL | Revisit low cost |
| T-08 | Workflow | Headless no-window DeepSeek/Muse sessions | Y | Leave |
| T-09 | Workflow | Board still projected in append mode; dual-write / DLQ / duplicates | PARTIAL (ops switch ready) | **Revisit via ops flip** |
| T-10 | Workflow | Board archive git-ignored; duplicate numbers kept verbatim | Y | Leave |
| T-11 | Workflow | `commit_paths` temporary-index helper + heuristic sweep check | Y | Leave |
| T-12 | Newsroom | Record-book one-directional reconcile workaround (D2 superseded it) | OBSOLETE | Obsolete |
| T-13 | Newsroom | Creative texture / invented quotes allowed where canonical data leaves room; grounded quote-provenance + G1 deterministic gate landed 2026-12-17; **D54 supersedes the quote-invention/voiced-media policy** with the canonical quote ledger (built offline, flag off) | Y [JR-ratified] | Deterministic gate retained; D54 quote ledger awaits audit + JR live enable |
| T-14 | Newsroom | Fact-gate subject-resolution heuristic (`will`) | Y | Revisit low cost |
| T-15 | Newsroom | Memory callback-only rule; fuzzy week references unverified | Y [JR-ratified] | Revisit D32 |
| T-16 | Newsroom | Press opener/answer word caps accepted model overshoot + whole-sentence trim | Y [JR-ratified] | Leave |
| T-17 | Newsroom | Template fallbacks / inbox budget / press wait (revisited 2026-12-17; M-5473 findings fixed) | PARTIAL (code item closed; residual JR model/copy call) | Monitor |
| T-18 | Newsroom | Social quality metric blind spot; P8-02 research running | PARTIAL | **Revisit now** |
| T-19 | Newsroom | Local SDXL "face or scene" limit; superseded by FLUX.2 klein | OBSOLETE (for SDXL) | Revisit adoption |
| T-20 | Pilot | OCR/screen-catalog heuristics vs a VLM-driven agent | Y | **Revisit now** |
| T-21 | Pilot | MMC launch route kept; `--direct-exe` available not preferred | Y | Leave |
| T-22 | Pilot | Save-first `advance` redesign deferred behind 20-line reader fix | OBSOLETE (built 2026-12-17) | Built |
| T-23 | Pilot | `pshd_0024` year-mismatch stop loosened (drawn-year trust); safety gap restored/closed 2026-12-17 | OBSOLETE (restored 2026-12-17) | Restored |
| T-24 | Pilot | M-1281 deferred audit tail left on safe side | PARTIAL (mostly closed) | Leave |
| T-25 | Pilot | EA offline mode warn-and-proceed + splash kill rule | Y [JR-ratified] | Leave |
| T-26 | Platform | PC-2 offline behind firewall; no EA cloud sync; branch handoff | Y [JR-ratified] | Leave |
| T-27 | Tuning | Sabos 2.2 supersim accepted as shipped (noise/partial coverage) | Y [JR-ratified] | Revisit via baseline run |
| T-28 | Tuning | Supersim-only repack; 275 encrypted legacy payloads unported | Y [JR-ratified] | **Revisit now** — research + proof + A/B plan delivered; blocked on plaintext |
| T-29 | Tuning | P6-05 freeze on accepted exceptions (A4/A5/A1/A2) | Y | Leave (scheduled) |
| T-30 | Tuning | Long-horizon fit: simplified hazard, proxy starts, RNG stream deferred | Y | Leave |
| T-31 | Mods | In-house mod maintenance + version-stamp proof | Y [JR-ratified] | Leave |
| T-32 | Tuning | Live prior pick curve enabled for fresh live first offseason (2026-12-16), scoped to fitted classes (no class with draft_season <= season); negative-value pick dumps still out of scope | PARTIAL | Leave dumps (JR M-4679) |
| T-33 | Data | 15 OK / 8 BLOCKED / 14 IMPOSSIBLE metrics; one approximation shipped | Y | Leave |
| T-34 | Data | Legacy `db_handler` name-keyed GREATEST upsert left in place | Y | **Revisit now** |
| T-35 | Data | Snapshot-origin entry seasons, started proxy, missing nflverse datasets | Y | Revisit |
| T-36 | Data | P5: 2 features unmeasurable in shadow, 6 untuneable until data exists | Y | Closed in repo 2026-12-17 (M-5383 F1-F4 fixed; data D1-D4 → T-35) |
| T-37 | Data | `extract.py` Gemini re-read / vote heuristics for ambiguous tables (Gemini API retired 2026-12-16; `extract.py` removed) | OBSOLETE | Historical only |
| T-38 | Data | Real NFL history loaded by hand; `madden_2036` archival-only | Y | Leave |
| T-39 | Platform | Fresh-save reset; obsolete code kept and marked for later deletion | PARTIAL | Revisit (prune) |
| T-40 | Engines | Franchise API user-offer scorer omits facility inputs | PARTIAL (re-audit pending 2026-12-17) | **Recheck** — M-5391 F1/F2/F3 fixed by `fix-t40-facility` (JR option A) |
| T-41 | Engines | Post-draft ARS count deferred to final-state check | Y | Leave (tracked bug) |
| T-42 | Faces | Tier T texture-only (no mesh/hair/normal); 0.32 floor; in-game floor owed | PARTIAL | **Revisit now** |
| T-43 | Faces | Portrait aging "not good enough to ship"; cloud image edit untried | Y | **Revisit now** |
| T-44 | Faces | Portrait pipeline pinned post-2034; spike passed; new M-5101 assessment | PARTIAL | **Revisit now** |
| T-45 | Voice | Gemini TTS for named cast, Kokoro for players; 200-slot/two-speaker caps | OBSOLETE (D49 retired 2026-12-16) | Retired; local Kokoro future route |
| T-46 | Mods | Presentation harness: 49 movie/RES specs recorded as deferred steps | PARTIAL | Revisit |
| T-47 | Workflow | `Mu Base` install guard was a model-invented restriction; removed | OBSOLETE | Obsolete |
| T-48 | Engines | Personality release-one scope drops; neutral placeholders; deferred traits | Y | Revisit low |
| T-49 | Engines | Mid-season coach review persists rows only on a firing | Y | Leave (revisit design) |
| T-50 | Engines | Coach progression out of scope; created coaches start modest level | Y | Revisit |
| T-51 | UI | Container flat at 1440; focus accessibility limitation remains | Y | Revisit low |
| T-52 | Canon | Fictional canon `INVENTED-DRAFT`; Whitfield donor deferred to pre-start | Y [JR-ratified] | Before canonical start |
| T-53 | Mods | Madden update watcher: offline detection/audit/plans automated (fail-closed PC gate, invalid receipts rejected, verified swaps, prior-vanilla precheck); live SDK/UAC/apply hooks JR-gated | Y | Wire live runner after 2026-12-17 recovery |

---

## 3. Register — detailed entries

### A. Models, agents and repository workflow

#### T-01 · Short-call text sites moved to `glm-5.3-flash` "for now"
- **Date:** 2026-11-13 (completed 2026-11-19; amended 2026-11-29)
- **Sources:** `OPEN_DECISIONS.md` D3; `docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` §1, §8; board M-671, M-866, M-1226/M-1233; commits `c8545f2f`, `9e3fa084`; `CLOSE_OUT_CHECKLIST.md` P8-06b; `PROJECT_SPEC.md` §1; G fix-go-allowance transcript (`msg_1d2045ace001Z9v1RJW0RqdqLU`, session `Mu fix-go-allowance (deepseek)`, 2026-11-12).
- **What traded:** every decision/short-call site (Agent Wire, press, inbox voice, season memories, GM short calls, persona bios/rationale/scouting) moved to GLM for allowance, accepting a measured quality gap: JR's blind Agent Wire read scored Gemini 46 / GLM 35 / Muse 39 (GLM last on 11 of 20); inbox voice was a 5–4 wash; memories, scouting prose, GM lines and a dry presser were never read; the real inbox p95 with Madden open was never taken. The per-archetype prompt pass and blind re-read in §9 stayed owed.
- **Why:** allowance, not quality — the $100/month Go allowance and a two-day Go outage; JR's words: "Let's move everything to GLM for now."
- **Status:** **Y** — GLM is the current production baseline (`PROJECT_SPEC.md` §1); quality re-read/prompt pass still owed; Go-allowance fallback removed (T-02); allowance token accounting deliberately deferred in M-768/M-771 (go_allowance lines / fallback pricing).
- **Recommendation:** **REVISIT NOW.** This is the highest-leverage model tradeoff: one blind read across the four unread sites on current/better Go/local models (GLM/DeepSeek/Muse; the Gemini Developer API was retired 2026-12-16, D49) plus the archetype prompt pass is cheap and settles whether the allowance choice should become a measured routing table. More quota/tokens also removes the original excuse. The historical Gemini 46 / GLM 35 read is kept as dated evidence only.

#### T-02 · Automatic Gemini/Ollama fallback removed; Gemini API retired (D49); Go allowance now fails to caller/template
- **Date:** 2026-11-29 (amended 2026-12-16, D49)
- **Sources:** `OPEN_DECISIONS.md` D3 (amended 2026-11-29 and 2026-12-16), D49; commits `7eff7486`, `4daa1400`; `docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` §1; (context: D3 note citing M-2949/M-2950).
- **What traded:** a silent paid Gemini fallback (and local Ollama fallback) that kept the weekly pipeline alive during the Go outage was removed; a spent allowance now raises or degrades to the site's template/error. On 2026-12-16 the Gemini Developer API itself was retired (D49): no `gemini` provider/env/prefix or `gemini-*` model id is accepted; the default is OpenCode Go (`glm-5.3-flash`) and local Ollama is explicit.
- **Why:** cost and control — a silent paid swap could hide prompt blow-ups (e.g. 51k-token presser prompts under retime) and would buy quality with Gemini cash.
- **Status:** **Y** — policy in force; `allow_fallback`/`fallback_model` remain as no-ops; the historical explicit Gemini route is gone (D49).
- **Recommendation:** **LEAVE** the no-silent-payment rule; revisit only the user-visible degradation if a Go outage hits a live week again (e.g. warning/retry budget rather than paid swap). Local Ollama remains explicit and keyless.

#### T-03 · DeepSeek route moved to shared OpenCode Go allowance; direct provider token empty
- **Date:** launcher default 2026-11-16; direct route already exhausted
- **Sources:** `PROJECT_SPEC.md` §1.1 skill/layout lines; `.opencode/opencode.json`; `.claude/skills/deepseek/SKILL.md`; `docs/done/OPENCODE_DEEPSEEK_ROUTE_PLAN.md`; `docs/reference/AGENTS.md` (Go allowance $100/month shared).
- **What traded:** per-token direct `deepseek/deepseek-flash` billing and the old `~/bin/claude-deepseek` wrapper for the shared Go allowance, which forces a 60% context hand-over and shares quota across every DeepSeek session; the direct provider stays configured but reads Insufficient Balance.
- **Why:** direct token empty / allowance economics.
- **Status:** **Y** — current route pin; DeepSeek builders do the bulk of implementation and `/audit` is barred from them (T-04).
- **Recommendation:** **LEAVE** unless Go allowance becomes a throughput constraint; revisit model/context choices as better models arrive on Go/other routes.

#### T-04 · Auditor independence: non-builder model, DeepSeek never audits; no plan-quota meter on Gemini routes
- **Date:** 2026-11-10 onward; Hydrogen 2026-11-12/Codex/Argon; Neon 2026-11-28
- **Sources:** `AGENTS.md`/`CLAUDE.md` "Talking to other agents"; `.claude/skills/audit/SKILL.md`; `GEMINI_4_HYDROGEN_EVALUATION.md` §3.5, :154; M-2796/M-2797; `.agents/skills/{hydrogen,neon}/SKILL.md`.
- **What traded:** builder capacity and a uniform harness for an independent second model; Gemini auditor routes (Hydrogen/Neon) have no plan-quota or context meter, so they use scripted `agy` batches and a batch/console hand-over instead of `/usage` + 85%/99% and 60% context checks. The Hydrogen evaluation explicitly says a Hydrogen auditor without a watcher is worse at the exact failure that parked audit-5.
- **Why:** "review has to come from a different model from the builders, and no session audits its own work."
- **Status:** **Y**.
- **Recommendation:** **LEAVE** the independence rule; revisit once an Antigravity/other-route quota & context instrument exists (or when model quality rankings change enough to re-balance which models are allowed to audit).

#### T-05 · Local 7B VLM rejected for pilot menus; catalog + OCR stay
- **Date:** 2026-11-12
- **Sources:** `docs/reference/LOCAL_VISION_LATENCY.md` (:4, :14, :33); `docs/reference/LOCAL_VISION_HOST.md` (:3 status not adopted); `MUSE_EMBER_EVALUATION.md`; board M-535, M-676, M-678; transcript `muse-ember-plan-2` (`msg_1d0d23008001mz7DXcH4Pa0bLp`, 2026-11-12): "fast enough, yes — good enough, no" (49% screen-kind / 17% highlight-selected); `M-5103` pilot-agentic-research handoff (2026-12-16).
- **What traded:** the possibility of a general model-driven screen reader for a fast deterministic catalog/OCR driver; the 7B model was accurate enough on one lucky frame but misnamed half the screen kinds, and the Mac vision host was measured and not adopted (6.2 s vs 2.2 s on PC). The repo already holds **2,467 labelled pilot frames** for a fine-tune.
- **Why:** model capability and latency; deterministic guards were safer for keys that mutate saves.
- **Status:** **CLOSED 2026-12-17 (D50)** — catalog/OCR remains live; the trained-model pilot path (T-05 Madden pilot state-reader LoRA, Phase 1/Colab training) is closed by JR after the full-season sim performed well on the deterministic pilot; training a model for edge cases that only came up while building/debugging is unnecessary now. Phase 0 artifacts stay for reference; other trained-model projects stay parked (D3). T-20 agentic pilot (no training) is separate and continues.
- **Recommendation:** **CLOSED** — revisit only if JR reopens the path.

#### T-06 · Muse sessions restricted to computer-use/builder work (training endpoint)
- **Date:** 2026-11-12
- **Sources:** `MUSE_EMBER_EVALUATION.md` §1.2 (R7); `docs/reference/AGENTS.md` Muse paragraph; `.claude/skills/muse/SKILL.md`.
- **What traded:** broader Muse capacity (propose/execute/audit, repo-wide builder) for privacy: `muse-spark-*-contributor` requests go to a training endpoint, so its use stays at computer-use frames and the spike, not repo-wide work.
- **Why:** training-on-request-data contract; JR approval narrowed scope.
- **Status:** **Y**.
- **Recommendation:** **LEAVE** while the route trains on request data; revisit if the contract changes.

#### T-07 · Muse Ember benchmark step 2 unrun (no Zen balance); Gemini decision models parked
- **Date:** 2026-11-12
- **Sources:** `MUSE_EMBER_EVALUATION.md` header + §1.2 B2; `docs/reference/MODEL_ROUTING_EVALUATION.md` D6; `MUSE_EMBER_ROTATION_PLAN` D9.
- **What traded:** a completed Spark-vs-Ember route comparison was not run because Ember is Zen-only and the balance was empty; separately, `gemini-decision-1`/`jev-1.13-free` returned 400 and were parked as not a dependency.
- **Why:** billing/availability; no dependency.
- **Status:** **PARTIAL** — decision models remain parked/obsolete; the Ember step is still an open route question.
- **Recommendation:** low-cost **revisit** only if choosing the Muse/OpenCode Go routing; zero impact on current pipeline.

#### T-08 · Headless DeepSeek/Muse sessions open no tmux window
- **Date:** 2026-11-12
- **Sources:** `docs/reference/AGENTS.md` (§ "Windows are only for codex, claude and agy routes"); board M-0743/M-0744; transcript `builder-11 setup` (`msg_1d1d43b49001h7Pz88nvFTfbwK`, 2026-11-12): "that's a regression in automation, but JR accepted the trade-off when choosing 'create the session, no window'"; `.opencode/plugins/mu-sessions/tui.js`.
- **What traded:** direct window control/visibility for headless `opencode run` sessions (a background OpenCode session plus log file; TUI tab plugin added as mitigation).
- **Why:** harness/route and quota choice; the launcher could not open a TUI tab in a running window (M-0743/M-0744).
- **Status:** **Y**.
- **Recommendation:** **LEAVE** — the session-tab plugin covers visibility; revisit only if a richer operator UI is desired.

#### T-09 · Board projected in append mode; dual-write, DLQ, duplicates still present
- **Date:** cutover 2026-11-28; updated 2026-12-17 (`t09-board-render-cleanup`, M-5346)
- **Sources:** `docs/reference/AGENTS.md` coordination plane; `docs/done/AGENT_COORDINATION_V2_PLAN.md` §14; board M-2380; `data/coord/mu_coord.db` (read-only 2026-12-16: 2,444 messages, 383 DLQ warnings, 45,695 pending deliveries; read-only 2026-12-17 after safe reconcile: 2,683 messages, 51,439 pending = 50,000 active-session + 1,439 JR, 4,574 acked, 450 DLQ = 106 recipient_signed_off + 344 unknown_label, 0 live leases/0 open tasks); `tools/mu_coord/reconcile.py`; `tests/test_mu_coord_reconcile.py`; board M-525 (duplicate numbers kept verbatim); M-5117.
- **What traded:** a single render-mode source of truth for an append mirror kept until legacy listeners cycle out; direct-write projection uses `<board>.lock`; the bridge can fall back to appending on a coordination outage, so the Markdown board and `mu_coord` can diverge transiently and delivery backlog/DLQ grows. `CLAUDE.md`/`AGENTS.md` used to keep `cat >>` guidance as advisory (M-2380); removed 2026-12-17, and board writes now point to `agent_board_post` / `mu_coord post` / MCP only.
- **Why:** migration compatibility (legacy listeners and PC-2 bridge); per plan §14, render is switched only once legacy listeners cycle out.
- **Status:** **PARTIAL — live mode still `append`, switch prepared (2026-12-17).** Listener inventory: 1 active session follows the plane (`mu_coord inbox --label trained-model-pilot-2 --watch`); 10 active legacy append-board readers remain (`agent_board_inbox --watch`: series-structure, creative-beats, pilot-save-first-advance, t28-legacy-payloads, trained-model-audit-fix; `agent_board_listen.sh`: audit-c5, execute-seasonal-portraits, t35-data-gaps, p5-gaps-closure, t32-prior-pick-curve), plus 5 `mcp-stdio` servers. Flipping live render now would silence those legacy readers by design, so the live flip did not happen. Render cutover was verified on a copied live DB/board (234 lines ≤250, banner + `END_MARKER`, M- floor preserved, verbatim board archived once) and exact ops steps are in `docs/reference/AGENTS.md` § Coordination plane. Audit M-5387 (M1/L1/N1) is fixed 2026-12-17 (`fix-coord-docs`): the ops steps now cover every PC-1 live writer — daemon restart by `tmux kill-window -t mu:coord` then `tools/coord_daemon.sh --window` (`load_env` runs once per script start), every `mu_coord mcp-stdio` server with a `ps` check that none pre-flip survives (`CoordClient` also re-reads `.env` per write when `env` is not explicit), and shells exporting `MU_COORD_PROJECTION_MODE`; reconcile tests pin a reopened label and a paused session keeping pending, and `ack_signed_off_pending` acks set-based per label with `entity_id=label` and `{acked, first, last, reconcile}`. New `python3 -m tools.mu_coord reconcile` reports pending/DLQ read-only by session class; `--apply` drained 2,322 pending deliveries for 156 signed-off sessions and left active/JR pending and all 450 DLQ rows untouched (messages never deleted). `cat >>` fallback guidance removed from `CLAUDE.md`/`AGENTS.md`, `docs/reference/AGENTS.md`, `PC2_RUNBOOK.md` and the builder/audit skills.
- **Recommendation:** **OPS SWITCH READY** — do not flip until the 10 legacy append listeners have cycled out (or switched to `mu_coord inbox --watch`); then set `MU_COORD_PROJECTION_MODE=render` in PC-1's `.env`, restart the `mu:coord` daemon loop (`tmux kill-window -t mu:coord`, then `tools/coord_daemon.sh --window` — `.env` is loaded once per script start), restart every PC-1 `mu_coord mcp-stdio` server and confirm with `ps -eo pid,args | grep 'mu_coord mcp-stdio'` that none older than the flip survives, and unset exported `MU_COORD_PROJECTION_MODE` in long-lived shells. Keep active-session pending until read/ack/sign-off; DLQ rows are read-only warnings.

#### T-10 · Board archive is git-ignored; duplicate message numbers stay verbatim
- **Date:** 2026-11-10 onward
- **Sources:** board M-255/M-260, M-525/M-544; `tools/agent_board_rotate.py`; `docs/reference/AGENTS.md` shared tools; `docs/agent_board_archive/` (29 files, 9.5 MB).
- **What traded:** board history outside git (archive lives only on this checkout) and stable references over renumbering duplicate M-numbers; rotation is deferred while a build wave is active and old closed messages are moved (kept for open claims/handoffs/questions).
- **Why:** repo size / append-only stability, and listener compatibility with moving archives.
- **Status:** **Y**.
- **Recommendation:** **LEAVE** the verbatim/no-renumber rule; ensure the git-ignored archive is backed up outside the repo.

#### T-11 · `commit_paths` temporary-index hunk commit helper + heuristic sweep check
- **Date:** 2026-11-17 onward (incidents `7773aec9`, `057715c1`)
- **Sources:** `AGENTS.md` "Committing a shared file"; board M-1923, M-1930, M-1931, M-2086, M-2597; `tools/commit_paths.py`.
- **What traded:** plain `git commit --only` simplicity for a custom hunk-splicing helper in a temporary index, because `--only` commits the whole working-tree file and swept another session's hunks twice. The post-hoc `--check` comparison is a best-effort heuristic (`M-2597` shows only the two-place heuristic warning).
- **Why:** concurrent sessions sharing one main checkout and `PROJECT_SPEC.md` edits.
- **Status:** **Y**.
- **Recommendation:** **LEAVE** while the shared checkout model persists; a stricter `--check` or per-session worktree for spec edits would remove residual sweep risk.

---

### B. Newsroom, fact gate and writing quality

#### T-12 · Record-book reconcile one-directional workaround (superseded by D2)
- **Date:** 2026-11-12
- **Sources:** `OPEN_DECISIONS.md` D2; commit `8fbac3e3`; `docs/reference/OPEN_DECISIONS.md` §D2 evidence (`newsroom/db_tools.py`, `newsroom/swarm_dispatcher.py:446/2403`, `newsroom/press_facts.py:507`, `server/history_api.py`, `engines/records_engine.py:14`); `PROJECT_SPEC.md` §2.9; board `fix-records-d2-surfaces` (M-1013).
- **What traded:** a model-facing choice between patching one surface (make a recorded line only worsen a mark, to fix Davis without a policy ruling) and one shared bidirectional rule. D2 ruled the season line always owns the record and made the helper bidirectional; the narrow fix was wrong.
- **Why:** missing policy authority at first; four surfaces read the record book differently.
- **Status:** **OBSOLETE** — superseded by D2; helper retained with the policy parameter only for reversal.
- **Recommendation:** **OBSOLETE**; keep the shared helper, do not reopen.

#### T-13 · Creative texture: invented quotes, access, scenes allowed where canonical data leaves room
- **Date:** recorded 2026-11-12; editorial rule; pilot-only no-invention policy withdrawn
- **Sources:** `PROJECT_SPEC.md` §1 (line 15); `docs/done/V3_DOSSIER_EVALUATION.md` :45, :151, :155; `tools/dossier_pilot.py:24-28,215`; `tools/dossier_cards.py:119`; `PRESS_CONFERENCE_PLAN.md` S3; `VOICE_AGENTS_FEASIBILITY.md:231`; `docs/reference/T13_GROUNDEDNESS_AUDIT.md` (2026-12-17); `newsroom/groundedness.py`; `newsroom/fact_gate.py`.
- **What traded:** strict strict-verifiability/no-invention (removed pilot-only policy) for journalistic realism: writers may invent quotes, private reporting access, scenes, dialogue and unrecorded plays, but must not invent canonical numbers or contradict scores/stats/identity/chronology. The regex audit checks structure/clichés/counts only — it cannot detect wrong records, misidentified players or invented quotes. For press conferences the coach is quoted only from his transcript; the general writers' shared rule still permits invented quotes elsewhere.
- **Why:** JR's editorial rule; the stricter pilot-only film-session rewrite conflicted with the production task contract; creative texture alone is not a factual failure.
- **Groundedness update (2026-12-17, `t13-groundedness`, M-5367):** `newsroom/groundedness.py` + `newsroom/fact_gate.py` now add a deterministic groundedness layer while keeping T-13 texture: quote provenance per quotation (`transcript` / `evidence_backed` / `invented_named` allowed texture / `anonymous_texture` / `invented_head_coach` hard CONTRADICTED) checked verbatim against press-conference transcripts in the writer's evidence (brief exchanges and `get_press_conference` on-record blocks; declined pressers quote nothing); present-tense identity/role/team checks against the evidence's player/coach rows; explicit record value/holder/season checks against the reconciled `get_record_book` value (stale `book_value` not accepted); rubric passes 4–6 for quotations/records/identity/chronology; additive `quote_provenance` + `grounding` in the stored fact-gate payload; writer prompt `QUOTE PROVENANCE & GROUNDEDNESS RULE`; one-rewrite/fail-open/per-game-guard/schema-probe guards unchanged; press transcript-only behaviour untouched. Optional strict mode `GROUNDED_STRICT_NAMED_QUOTES=1` and `quote_manifest()` voiced-safe safe/unsafe split exist for the open call. Audit/findings: `docs/reference/T13_GROUNDEDNESS_AUDIT.md`; tests: `tests/test_quote_provenance.py`, `tests/test_swarm_fact_gate.py` (211 targeted passed, offline).
- **Audit M-5472 fix (2026-12-17, `fix-t13-grounded`):** transcripts are speaker-attributed per approved answer/opening (JSON subject and tool block header; reporter questions, header-less blocks and another coach's closed presser never verify a quote; ambiguous attribution stays unsafe), named non-coach `evidence_backed` requires speaker-specific evidence, and quote segments match whole normalized tokens in order within one answer ("bet" no longer matches "better"); the clean-checker single-rewrite path and saved provenance for the retained draft are pinned. `tests/test_quote_provenance.py` 45 tests, `tests/test_swarm_fact_gate.py` 3 T-13 tests; 211 targeted passed. JR voiced-media call unchanged/open.
- **G1 deterministic expansion (2026-12-17, `spike-g1-groundedness`, M-5645; writing-frontier Spike 1):** `newsroom/groundedness.py` adds fail-open, explicit-pattern deterministic checks for game scores/winners, player stat-line numbers (season vs box-score/standout scope), standings records/division leaders/point differentials, award winners (`career_awards`/team history/coach COTY), injury status (IR/weeks/duration) and transaction/contract terms (moves/trades/contract summaries). Robust brief/tool-result JSON extraction handles both live `TOOL` blocks and captured concatenated tool results; findings merge through the existing fact gate `claims`/`grounding` payload with no schema change. `docs/reference/T13_GROUNDEDNESS_AUDIT.md` §3.5; tests `tests/test_groundedness_expansion.py` (38 tests, offline; 181 targeted passed with the existing groundedness/fact-gate suites) plus clean-archive replay on 18 archived comparison articles (2,535 claim sentences; 0 G1 findings, 0 existing quote/identity/record findings). No PC/Madden/save/DB/paid API/live model calls.
- **D54 update (2026-12-17, `quote-ledger-build`, M-5719; `docs/reference/OPEN_DECISIONS.md` D54; `docs/reference/T13_GROUNDEDNESS_AUDIT.md` §6):** **JR D54 replaces T-13's quote-invention/voiced-media policy entirely** — quotes in articles, social, beat and voiced media come from the canonical quote ledger/transcripts (head-coach press transcripts plus Mu-owned simulated player/coordinator/GM quote cards), never invented named quotes. Offline build landed feature-flagged OFF by default: migration `2027_03_12_quote_ledger.sql` (`quote_ledger_cards`/`quote_ledger_quotes`, additive/idempotent/mirrored, scratch-PG tested), `newsroom/quote_desk.py` + `quote_ledger.py` + `config/quote_ledger.json` (4–6 non-HC stylized quote cards/team-week from frozen facts + deterministic validation + bounded regenerate, CLOSED on-record coach transcript sync, as-of-week `get_quotes`/brief block), strict deterministic gate (`named_quote_ledger` CONTRADICTED for any named quote not matching the ledger; T-13 identity/record/G1 and head-coach transcript checks retained; `voiced_safe` from ledger source; `quote_manifest` from ledger), weekly + on-demand cadence; `tests/test_quote_ledger.py` (29 offline + scratch PG; M-5800 audit fixes 2026-12-18 bring it to 65 tests: 56 offline + 9 scratch PG). T-13 deterministic gate checks stay in force; the §5 voiced-media question is superseded, not separately answered. **M-5800 audit fixes (4 HIGH, 6 MED, 5 LOW; flag still OFF):** H1 withheld press turns never reach prompts; H2 unledgered quotes block publication (no news_feed row); H3/M3 ledger gate extracts short/long/multi-paragraph speech and handles colon/possessive/role/pronoun/follow-on attribution while ignoring non-speech phrases; H4 as-of-week rule (press weeks < N, cards <= N, no cap, get_quotes clamped, later season empty); M1 checker-down deterministic gate + rewrite; M2 gate unbounded; M4 voiced_safe only from ledger/transcript and negated-ellipsis rejection; M5 active transcript retirement; M6 savepoints/unreadable None/NUL scrub; L1 rejected cards kinds/counts only; L2 strict-named rewrite prompt unchanged; L3 dead strict_quoting removed; L4 cost/volume corrected (~4,608 calls/season, ~$4.05 list, no staff emitted by packet); L5a Week 23 press sync in offseason_run, L5c on-demand retries rejected cards, L5d same-name team disambiguation. L5b (cross-season quotes) remains JR's open design question. Enable only after audit + JR approval (apply migration, set config/flag; generation and strict quoting turn on together).
- **Status:** **Y `[JR-ratified]`** — T-13's deterministic gate half stays in force; **D54 supersedes the quote-invention/voiced-media policy** (offline ledger build landed, flag OFF pending audit + JR live enable). The old §5 voiced-media question is closed as superseded.
- **Recommendation:** **D54 ledger path.** Keep the T-13 deterministic checks; enable the canonical quote ledger after audit + JR approval so all named quotes are ledger-only and voiced media manifests derive from ledger sources; anonymous prose colour remains prose-only.

#### T-14 · Fact-gate subject-resolution heuristic (`will`)
- **Date:** 2026-11-13
- **Sources:** OpenCode transcript `U1: fact gate accepts true lines` (`msg_1d6c317980013PYzIzFyDSG0X5`, seq 299, 2026-11-13): "can resolve as a subject; this follows the plan's 'extend the pattern', flagged as a known trade-off"; `newsroom/fact_gate.py`.
- **What traded:** recall/precision in the fact gate — a pattern that can resolve "will" as a subject accepts some true lines at the cost of potential false accepts/false rejects; the transcript records it as a known trade-off rather than building a parser.
- **Why:** plan asked to extend the existing pattern; cheap heuristic vs a semantic checker.
- **Status:** **Y** (unless superseded by later fact-gate work — no evidence of replacement in the docs).
- **Recommendation:** low-cost **revisit** with an LLM/structured fact gate; keep deterministic checks as fast pre-filter.

#### T-15 · Press memory fact-gate rules: callback-only, conservative present tense, fuzzy week unverified, off-record forbidden
- **Date:** 2026-11-13 (D20/D21), 2026-11-14 (D30), 2026-11-16 (D32)
- **Sources:** `OPEN_DECISIONS.md` D20, D21, D30 (incl. 2026-11-17 extension), D32; commits `44f38bf1`, `202b6adc`, `9508fae5`, `997524c7`; `newsroom/press_facts.py:1576-1610`; board M-1828, M-1747/M-1759/M-1769.
- **What traded:** D20/D21 kept remembered numbers out of THE FACTS and accepted only as a callback (a present-tense claim must match tonight's sheet); D32 resolved explicit "in week N" callbacks but deliberately left fuzzy references ("last week", "the opener", "after the bye") **unverified**, because reliable resolution would trade a real hole for false rejects; D30 forbids repeating off-record remarks on record. (Earlier U3 transcript note `msg_1d7a0dc67001EZmIlcbYyBrHg4`, 2026-11-14, records that memory numbers were handed to the model by design, later tightened.)
- **Why:** gate's job is catching invented numbers; conservative side protects against false rejects/laundering.
- **Status:** **Y `[JR-ratified]`**.
- **Recommendation:** **LEAVE** D20/D21/D30 (safety rules). **REVISIT D32's fuzzy-phrase hole now**: a cheap LLM/date resolver can resolve "last week"/"the opener" for a callback and flag mismatches without the old false-reject tradeoff.

#### T-16 · Press opener/answer caps accepted model overshoot; whole-sentence fallback trim
- **Date:** 2026-11-13
- **Sources:** `OPEN_DECISIONS.md` D23–D25; `newsroom/press_agents.py:114,1117,552`; commit `44f38bf1`; commit `d913e999`.
- **What traded:** the model overshoots its word cap whatever cap it is given (at 240: 249–273 words); instead of enforcing a hard mid-sentence cut, opening budget stays 240 and fallback cuts to the last whole sentence (accepting slightly under the cap). Banned-ending rule widened to curly apostrophes and no-apostrophe spellings.
- **Why:** model compliance/readability; whole sentences look better than mid-thought cuts.
- **Status:** **Y `[JR-ratified]`**.
- **Recommendation:** **LEAVE**; a stronger instruction-following model may make trims rarer, so re-checking the cap/trim behavior is harmless but low priority.

#### T-17 · Template fallbacks, inbox budget and press wait before template
- **Date:** 2026-11-09 → 2026-11-13; revisited 2026-12-17 (`t17-template-fallbacks`, M-5374/M-5385, `9b862e0e`); audit M-5473 findings fixed 2026-12-17 (`fix-t17-fallbacks`, M-5484)
- **Sources:** board M-0002/M-0005 (fallback share 26.5% → 6.0%, commit `bade682`); M-999 (placeholder GM opening line when the call missed `INBOX_LLM_BUDGET_S = 4.0`); P8-10/P8-16 walks (`docs/reference/P8_PAGE_CHECKS_2026-11-12.md` §9.7, §10.1, §11.1, §12 — original transcript `Mu p8-09-presser`, seq 1942): GM opening 7.0 s under the old 4.0 s budget, GM replies 2.0–3.1 s, press rounds ~7–8 s for 3–6 parallel calls; `dc961851` (2026-11-12) raised the inbox budget to 10.0 s; `docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` §2 (`glm-5.3-flash` p50 2.28 s, p95 3.06 s warm) and P1-10 press per-call p50 2.251 s / p95 3.324 s; `docs/reference/AGENT_LIVELINESS_BRAINSTORM.md` §5.1 (GLM-5.3 p95 13.2 s, Muse p95 33.2 s against 10 s); D24 ending ban fallback; `engines/inbox/voice.py`, `engines/gm_writer.py`, `engines/gm_talks.py`, `engines/gm_negotiation.py`, `engines/gm_rationale.py`, `engines/fallback_telemetry.py`, `newsroom/press_agents.py`, `newsroom/press_room.py`; read-only SQL on `madden_mu2026` == `madden_test` rows, 2026-12-17 (no writes): `press_turns` 4 FALLBACK / 53 (7.5%; 2 OPENING, 2 ANSWER), `gm_trade_negotiation_turns` 12/12 LLM, `gm_trade_proposals.rationale_source` 6/6 TEMPLATE (all 6 STALLED stored by `gm_talks._stall` with `llm=None` by design), `inbox_messages` 5 TEMPLATE / 6 counterpart lines (historical P8-10 walk before the 10 s raise); tests `tests/test_fallback_telemetry.py` (new) and updated `tests/test_inbox_voice.py`/`test_gm_writer.py`/`test_gm_talks.py`/`test_gm_negotiation.py`/`test_gm_rationale.py`/`test_press_agents.py`/`test_press_room.py`; audit verdict M-5473 (M-5430: `data/audit_reports/audit-codex-1/T17.md` + `t17.py`) and its fix tests.
- **What traded:** guaranteed instant/consistent responses for prose quality: on a model miss or failed/banned output, GM/press replies fall back to templates (a visible placeholder-style opening and template prose). The register's "4 s inbox budget" and "10 s press wait" were stale: `INBOX_LLM_BUDGET_S` has been **10.0 s** since `dc961851` (2026-11-12), and press model calls had **no explicit timeout** before this revisit (`PRESS_EFFECTS_WAIT_S = 10.0` in `server/press_api.py` is the approve background-work wait, not a model wait). Revisit implementation: `MU_INBOX_LLM_BUDGET_S` (default 10.0 s, clamped 0.01–120 s, read per call; `gm_talk._llm_budget`/`parse` use it), a bounded one-retry on an inbox reply the checks reject (reason appended, same deadline, only while ≥ `RETRY_MIN_REMAINING_S` 0.5 s remains; never after a timeout/error), `PRESS_LLM_TIMEOUT_S` 10.0 s / `MU_PRESS_LLM_TIMEOUT_S` per press call (a timeout falls back open without retry; a Go allowance/provider exception still raises to FAILED/retry-later), and one structured `[fallback]` telemetry line + process counters per template fallback (`engines/fallback_telemetry.py`), with `placeholder_opening` marking a first counterpart line or the canned GM opening wording (`I'm listening. What did you have in mind?`, `Let's talk.`). Post-audit M-5473 fixes: a budgeted GM line (`gm_writer.write_line`, the inbox GM_TALK path) shares **one monotonic deadline** across both attempts — each call gets only the remaining time, a validation retry needs ≥ `GM_RETRY_MIN_REMAINING_S` 0.5 s left (the 100 ms budget / 75 ms empty-JSON probe makes one attempt), a timeout or error is never retried, and `gm_talks.call_with_timeout` treats a zero/negative wait as an immediate timeout instead of the unbounded `gm_llm.call` (`timeout=None` keeps the unbudgeted callers' two attempts) — scoped to that line's model calls, not a universal deadline for optional player loops (`voice.compose`'s optional `loop_reply` hook runs first, synchronously on the caller thread before the compose deadline starts, its model I/O and DB work outside the budget); `fallback_telemetry.record` degrades malformed optional fields (`retries`/`elapsed_s`/`budget_s`) safely and construction never raises into the reply path; `press_agents.coach_pick` records one `PICK` `[fallback]` event with `model_attempted: false` (reason `no hands raised`) on empty hands without calling a model. No paid API route was added (default stays `glm-5.3-flash` on Go; retired Gemini ids/providers refused). Template prose remains by design for failures and banned endings; telemetry is the failure signal.
- **Why:** latency budget and guaranteed non-empty replies; early model slowness. Current-default evidence: `glm-5.3-flash` p95 3.06 s warm, live inbox 1.6–1.9 s and GM replies 2.0–3.1 s (one 7.0 s opener at 10 s), press ≈1.2–2.4 s per call / p95 3.3 s, so the 10 s defaults leave >3× headroom; a flagship (`glm-5.3`/Muse) would miss 10 s on p95 (13.2 s / 33.2 s), which is a model choice, not a budget bug.
- **Status:** **PARTIAL (revisited 2026-12-17; M-5473 findings fixed)** — code side is addressed offline: configurable 10 s budgets, bounded retry, press timeout fallback, placeholder/template telemetry, single deadline for a budgeted GM line, malformed-field-safe telemetry, empty-hands press event, no paid route; targeted tests pass. Audit recheck of the M-5473 fix is pending. Residual for JR/product: (a) whether any site should move model or raise the default budget (flagship misses 10 s p95); (b) whether the template copy itself should be reworded/retired; (c) a live-week telemetry read of `[fallback]` / `placeholder_opening` rates once a real inbox/presser week runs (this revisit made no live model calls).
- **Recommendation:** **MONITOR / close the code item** — leave the 10 s defaults and `glm-5.3-flash`; revisit the tradeoff only if live `[fallback]` placeholder-opening telemetry rises or a default model changes; JR call on model/copy.

#### T-18 · Social quality metric blind spot; P8-02 quality research running
- **Date:** metric built/run owed 2026-11-18; research spawned 2026-12-16 (M-5102)
- **Sources:** `docs/reference/P8_02_SOCIAL_MEASURE.md:134` ("trade-off the metric cannot see: the number is in prose, not digits"); `tools/social_quality_report.py`; HANDOFF M-5102; `docs/reference/AGENTS.md` social gates.
- **What traded:** metric convenience over coverage — gates count distinct openers/trigrams, forward-looking shares and posts citing "3+ numbers" via digits, so a post citing numbers in prose is undercounted; persona spread and quality are measured by proxy rather than human read. The original P8-02 build was also gated on thresholds over a baseline archive.
- **Why:** automatable measurements; limited human-review budget.
- **Status:** **PARTIAL** — active research session `twitter-realism-research` is auditing tweets vs real NFL Twitter and evaluating scaffolding vs few-shot/retrieval vs LoRA/local fine-tune.
- **Recommendation:** **REVISIT NOW** — align metrics with the in-flight research; better judge models can score realism on a sampled set and fix the prose-number blind spot.

#### T-19 · Local SDXL "keep the face or paint the scene" limit — superseded by FLUX.2-klein-4B
- **Date:** 2026-11-13 (FLUX follow-up 2026-11-14)
- **Sources:** `docs/reference/ARTICLE_ART_EXPERIMENT.md` §5, §7, §9 (SDXL 1.0 first, then `FLUX.2-klein-4B`); `docs/reference/ART_AND_AUDIO_FEASIBILITY.md:16,152`; transcript `Mu exp-article-art-2 (deepseek)` (2026-11-13): "Identity portraits: face vs scene tradeoff", "not worth chasing: photoreal player faces (uncanny + identity risk)".
- **What traded:** on SDXL, identity-preserving art could not also paint a scene; local weekly generation was rejected for faces ("not yet for the ones that need a face"), and the article page keeps Unsplash placeholders/fallbacks rather than waiting for art. The FLUX.2-klein follow-up showed multi-reference + edit-pass solves the identity-vs-scene conflict at $0/24 min GPU per week, but leaves a per-article human pick and a proposed vision/OCR banned-content gate not yet built.
- **Why:** 2026-11-13 model capability (SDXL CLIP truncation/no face adapter) and no paid image key; later superseded locally.
- **Status:** **OBSOLETE for the SDXL tradeoff**; adoption of the klein workflow (two-reader gate, edit pass) remains **open**.
- **Recommendation:** **REVISIT ADOPTION** — with klein, the old "no face" limit is gone; the remaining cost is selection/gating, worth a small trial before canonical content volume.

---

### C. Madden pilot and PC operations

#### T-20 · Pilot relies on OCR/screen-catalog heuristics rather than VLM understanding
- **Date:** ongoing from 2026-11-10; active research 2026-12-16
- **Sources:** `PROJECT_SPEC.md` pilot/steer sections; `docs/reference/MADDEN_PILOT.md`; `docs/reference/MADDEN_SPIKE_AGENT.md`; board M-1294/M-1373/M-1494 (deferred tail), M-4891/M-4892 (tile load proof), M-5103; `tools/madden_pilot/{screens,step_advance,win_agent,catalog}.py`.
- **What traded:** deterministic catalog/OCR/guards (blast-radius safety on key presses, save guards, never press blind) for general screen understanding; unknown screens stop the run and OCR errors require hand-tuned band/box rules (header band fixes M-4409, M-4429, `pshd_0024`, tile OCR `M-3085`, dim/splash variants). Baseline pilot completion at 2026-11-12 was 126 runs / 80 ok / 46 stops (63%), 30–40 s per simmed week.
- **Why:** local vision models were weak (T-05), and keyboard automation can corrupt saves; conservative stops were safer than guessing.
- **Status:** **Y** — catalog + OCR still the live layer; `pilot-agentic-research` M-5103 designed the VLM/structured-tool agent with the hard guards retained, and `t20-agentic-pilot` landed its offline Waves 1–2 on 2026-12-17 (`tools/madden_pilot/{trace,observe,occlusion,recovery,vlm_schema,agent}.py` + additive `screens.match_report`, `vision` structured adapter, `vision_bench --task screen|recovery`; `MU_PILOT_AGENT=off` default, `MU_PILOT_VLM_CLOUD=0` default, no live integration or PC run yet; guide `docs/reference/MADDEN_AGENTIC_PILOT.md`). The `fix-t20-agentic` batch for audit M-5474 then tightened the offline safety surface: model Back only through `Pilot.back_recover` on the exact named catalogued modal, catalog-authorized dismiss and pre-dispatch safety/cover guards with post-look failure invalidating authorization, `vlm_describe` dispatched only by the checked model branch and direct calls suppressed on off/forbidden/cover/game/known/terminal frames, approved cloud routes and shared cloud budget preflight/unpriced refusals/conservative missing-usage charges, bounded redacted proposal trace evidence, and an honest structured bench (common catalog/opaque IDs, gold in scoring only, screen/recovery/hazard/latency/evidence gates, shared run budget, legacy choice preserved on failed/incompatible recovery runs). The `fix-t20-endpoint` batch for audit M-5641 (M-5685) then bound the validated structured endpoints explicitly to SDK client construction: caller `env` is authoritative, a disagreeing process/dotenv URL override is refused, the resolved OpenCode Go override is validated and bound, and the paid OpenAI SDK default is never used.
- **Recommendation:** **REVISIT NOW** — combine modern VLM classification with the existing guards (e.g. VLM proposes screen, deterministic checks confirm; hard EXIT_MADDEN/save policy untouched) and/or fine-tune the small VLM on the 2,467 labelled frames. Offline module layer is built; shadow/fallback integration (Waves 3–5) and live gates wait on JR's Q1–Q3 answers (cloud exception frames, local VLM host/model, model authority).

#### T-21 · MMC launch route kept; `--direct-exe` available but not preferred
- **Date:** 2026-11-20, amended 2026-11-24
- **Sources:** `OPEN_DECISIONS.md` D41; board M-2354, M-2431/M-2441 (crash was `M27_Unlockedv84B`, not the route), M-2405/M-2421 (MMC skip-copy trap), M-2433–M-2435; commit `4ae80ab6`.
- **What traded:** an apparently simpler direct-exe launch for the MMC route that applies the current mod pack; the direct route skips `ModData` regeneration (would score the previous iteration) and the earlier crash attribution was wrong (the bad mod caused it). Every scored tuning iteration now must verify an applied unique version stamp (`mods.json` lists `iter<N>-<sha8>`).
- **Why:** measurement validity (applied tree must match iteration) and corrected diagnosis.
- **Status:** **Y**.
- **Recommendation:** **LEAVE** — keep MMC for scored launches, keep `--direct-exe` for non-tuning convenience only.

#### T-22 · Save-first `advance` redesign deferred behind a 20-line reader fix
- **Date:** 2026-12-10; built 2026-12-17 (`pilot-save-first-advance`, M-5328, JR 2026-12-16 "we do")
- **Sources:** board M-4429 (and M-4426/4441/4444 context), M-4299, M-5328, M-5468, M-5640; commits `c36ad9c4`, `1bdf052a`, `874da488`; `tools/madden_pilot/header_band.py`/`jobs.py`/`step_advance.py`; MADDEN_PILOT; plan `docs/done/PILOT_SAVE_FIRST_ADVANCE_PLAN.md`.
- **What traded:** a larger save-first redesign — press advance → quit → read autosave header → decide → copy, with an explicit authoritative-file rule — was deferred to a `/propose` plan; JR chose the 20-line glued-header reader fix ((a)) now. The deferred design "would delete the whole 262/285-stop class, not just this shape" (M-4429).
- **Why:** replay was blocked at week 5; a quick reader fix unblocked the run without a redesign.
- **Status:** **OBSOLETE (built 2026-12-17; audit-c5 M-5468 PARTIAL fixes F1–F6 landed same day by `fix-t22-savefirst`; audit-codex-5 M-5640 PARTIAL MED at `874da488` F1 fix landed by `fix-t22-savefirst-2`)** — the quick fix landed first (right-save stops 132 proved / 176 unproved, 99 removed per M-4409 batch) and then the save-first advance replaced the OCR week as a decision input: the named save's header is the `from` stop, the autosave's own header is the `to` stop after the quit, the hub OCR header is evidence only (`hub_read`), the copy follows `_save_first_verdict`, and the advance load no longer stops on the hub OCR header (right-save 262/285-stop class regression fixtures in `tests/test_madden_pilot_jobs.py`; `sim-season`/`boot-game` keep `_verify_loaded`; stepped `_copy_autosave` and advance-mode load follow the same rule). Audit-c5 fixes: in-place `--franchise` requires a confirmed tile record (F1); a live unreadable header refuses before press/copy and the hub-OCR fallback is dry-run only (F2); the autosave must have been written by this advance and the named save's sha catches same-mtime rewrites (F3); judged bytes are verified at the copy and the named save is re-read after replace (F4); `_copy_autosave`'s save-first rule is advance-mode only, with `sim-season` keeping copy-when-newer (F5); real-shaped save headers (WEEK 19/20/21/23, preseason, offseason) cover the season boundaries (F6). Audit-codex-5 M-5640 F1 fix: the advance preserves the pilot's actual loaded identity (never writes the `--franchise` flag into `loaded_franchise`), so a refusal followed by a retry on the same Pilot stays refused; tile identity and the live named save header are proved before any key, including the draft-week `Z` tab walk, so missing/mismatched proof or an unreadable named header stops with zero keys/sims/copies while a confirmed tile and readable named save still walk to `DRAFT_HUB` and sim the draft.
- **Recommendation:** **BUILT** — no further action; T-20's agentic pilot builds on the save-first advance. The live advance walk remains blocked until audit-codex-5's M-5640 F1 recheck passes; recheck owed.

#### T-23 · `pshd_0024` year-mismatch stop loosened (trust drawn year)
- **Date:** 2026-12-10; safety gap restored/closed 2026-12-17 (`t23-year-mismatch-safety`, M-5405, board M-5406/M-5413).
- **Sources:** board M-4409/M-4410/M-4411 (explicit "Trade-off on record" / "Trade-off for the recheck"), M-4413/M-4421, M-4436/M-4441/M-4446, M-4450 (later fixes), M-5405; audit-c1; builders 195/196/197; `tools/madden_pilot/{jobs,header_band}.py`; `tests/test_madden_pilot_jobs.py`; `tests/test_madden_pilot_lv_fixes.py` T-23 tests.
- **What traded:** a frame whose OCR read the year wrong (`2028:`) but whose pixels drew `2026:WEEK` no longer stopped when the live read agreed with the drawn year; additionally the drawn two-digit week was explicitly not added as a second signal (M-4299), accepting a weaker proof to avoid false stops. The explicit `head` reread receipt remains tested.
- **Why:** 103 frames drew 2026 and read `2028:`; stopping on every OCR mismatch produced a large false-stop class.
- **What was restored (2026-12-17, T-23; claim narrowed by `fix-t23-year`, M-5471):** the independent second signal is back in the live header read: `read_header` proves the drawn year from the header band (`drawn_year`). On the ordinary `<year> WEEK n` OCR line the band's `reread_week_digits` checks OCR's week — a different band read (or no read when the OCR year was wrong) leaves the header unproven (`week: None`), while a band that reads nothing beside an agreeing year refuses nothing. On the glued, carried and short/mangled `WEK` header paths the week is recovered directly from the drawn glyphs at two agreeing upscales, never compared with the OCR digit (`WEK 18` over a drawn 12 reads 12 and refuses 18); the proved-tile two-digit settlement prohibition is a separate rule and still never settles a two-digit disagreement. A real frame whose pixel year cannot be read is unproven (JR's R1-b ruling), never loaded on the OCR year. The last fallback found by T-23 was `header_band.read_band_header`'s colon/`WEK` band path: when a real frame's year cell did not read it kept the OCR year beside the proved band week, so a synthetic `2028:` + `WEEK` line over a 2026 frame with a blanked year cell accepted a 2028/4 save on both tiles; it now returns an unproven WEEK header (OCR fallback only for a no-PNG fake/replay). `pshd_0024` (pixels 2026/9, OCR 2028/8) reads `{2026, WEEK, None}` and stops a 2026/8 save on both tiles; the 103-frame class reads drawn 2026 with band-corroborated week 1 (accepts 2026/1, stops 2028/1); a drawn two-digit week 13 whose OCR week agrees with the band reads `{2026, WEEK, 13}` (accepts 2026/13, stops 2028/13 and 2026/18), and the separate proved-tile rule still never settles a two-digit disagreement. The explicit `head` reread receipt, T-22 save-first authoritative-file rule (`_verify_loaded_save_first` keeps hub OCR as evidence only) and all hard guards are preserved; `sim-season`/`boot-game` `_verify_loaded` unchanged.
- **Status:** **OBSOLETE (restored 2026-12-17)** — safety gap closed; audit-c1 had already CLOSED the M-4413 F1/F3 fix (M-4421), and T-23's remaining colon-band fallback is fixed and covered by synthetic 103-frame/true-mismatch and WEK direct-read regression tests in `tests/test_madden_pilot_lv_fixes.py`.
- **Recommendation:** **RESTORED / CLOSED** — no remaining safety tradeoff; T-20's agentic/VLM pilot may build on the restored signal without reopening the 103-frame false-stop class.

#### T-24 · Pilot audit tail deferred (M-1281 M6–M10, L1–L13)
- **Date:** 2026-11-13/14
- **Sources:** board M-1293, M-1297, M-1302, M-1373, M-1388, M-1494; commits `209fac78`, `8fbf4603`, `31e63715`.
- **What traded:** wave completion for defect closure: audit-c1 wave-0 items M6–M10 and L1–L13 were "deferred by name", with several left on the safe side as JR questions; later 8 CLOSED, 3 PARTIAL (M6, M7, L13), M9/L3/L5/L11/L12 unchanged and L10 doc caveats owed. This is a process tradeoff (explicit named deferral, not a silent cut) and mostly resolved later.
- **Why:** wave time/session boundaries and open JR design questions.
- **Status:** **PARTIAL (mostly historical)** — the named deferral process is now standard ("deferred items named, never silent"); individual low items may remain.
- **Recommendation:** **LEAVE** — no material tradeoff left in this batch; verify the few PARTIAL/unmodified rows only if touching that pilot code.

#### T-25 · EA offline mode warn-and-proceed; splash killed via EA process rule
- **Date:** 2026-11-19
- **Sources:** `OPEN_DECISIONS.md` D38; board M-2243/M-2246/M-2270; commit `6ebe710c`; `MADDEN_FAILURES.md` §8/retired refusals; `MADDEN_PILOT.md:678-679`.
- **What traded:** earlier preflight refusals on EA offline mode / missing EADesktop (which blocked otherwise healthy launches) were relaxed to warnings after JR measured that the splash is dismissed once `Madden27.exe` exists (kill EALaunchHelper/EALauncher/EADesktop); the failure class kept in `madden_failures` as a retired refusal so old receipts classify.
- **Why:** over-conservative guard false-refused a supported offline path; JR's measurement.
- **Status:** **Y `[JR-ratified]`**.
- **Recommendation:** **LEAVE** — measured rule works; keep evidence logging.

#### T-26 · PC-2 lives offline behind a firewall; no EA cloud sync; branch handoff
- **Date:** 2026-11-20
- **Sources:** `OPEN_DECISIONS.md` D43, D44, D100; `docs/reference/PC2_RUNBOOK.md` §0; board M-2374/M-2407.
- **What traded:** a second parallel Madden seat for independence/concurrency, at the cost of EA cloud sync from PC-2 (offline firewall), no shared builder/auditor quota benefit (work stays on PC-1), and branch-push handoff instead of direct `main` merges; saves/DB split with PC-1 as single league-week writer.
- **Why:** shared quota means moving agents buys nothing; account contention and offline firewall solved a second seat.
- **Status:** **Y `[JR-ratified]`**.
- **Recommendation:** **LEAVE** — the rules remain coherent; revisit only if cloud sync or a third seat becomes useful.

---

### D. Tuning, progression and mods

#### T-27 · Franchise Mod 2.2 supersim accepted as shipped, with noise and partial-coverage caveats
- **Date:** 2026-11-24
- **Sources:** `OPEN_DECISIONS.md` D45; board M-2442 (clean-pack 0.205, void iters), M-2468; `docs/reference/P4_06_SUPERSIM_TUNE.md`; `data/tuning/runs/sb22-narrow/`; `MADDEN_FAILURES.md` §8.
- **What traded:** further tuning (and the full `--repeats 3` confirmation) for accepting 2.2 as shipped: score 0.205 against the 0.210 gate on one season/one sample, margin inside the ~0.02 noise; verified run reached week 7 (later runs to regular-season end), still no full season/offseason/played game. JR: "We can accept it as shipped"; no tuning planned.
- **Why:** six-field space near-optimal as shipped; tuning iterations worse; the unlock mod had been skewing sims.
- **Status:** **Y `[JR-ratified]`** — supersim uses Mu's own `franchise_supersim_b3487916` repack now; first league run is a baseline measurement (D48).
- **Recommendation:** **REVISIT VIA BASELINE RUN** — measure the canonical baseline on full season/offseason/played-game coverage before treating 0.205 as final; no blind constant changes.

#### T-28 · Supersim-only repack accepted; 275 encrypted legacy payloads (playbooks/FTC/Lua) unported
- **Date:** 2026-11-28
- **Sources:** `OPEN_DECISIONS.md` D47, D48; `docs/reference/FRANCHISE_MOD_2_2_INVENTORY.md`; `docs/reference/FRANCHISE_REPACK_SPIKE.md`; commits `78b45942`, `f0a3b41e`, `fe859485`; board M-2663, M-2701, M-2716, M-2729, M-2734.
- **What traded:** full FranchiseMod 2.2 behavior for the supersim EBX half only: 275 legacy payloads (264 playbook XML, 4 `.ftc`, 7 `.lua`) are `FMENC001`-encrypted with no plaintext on disk and project rules forbid decrypting another author's mod; no author contact for a 3487916+ build. Supersim EBX governs simmed-week stats (what P4/P5 gate); playbooks/Lua mainly live playcalling/AI, while Mu's V2 engines own progression/contracts/depth/transactions. The 159 EBX assets (2,184 ops) were ported and read back.
- **Why:** game update 3487916 broke the mod; encryption/ownership constraints; Mu could not wait.
- **Status:** **Y `[JR-ratified]`** — standing rule: if a public 3487916+ release drops, capture its applied legacy payloads out of `ModData` before the next patch and run the one-file `import-legacy` probe; `MOD_BUILDING.md` was re-measured on 3491796 (Dec 8 update) showing mods still break per build.
- **Update 2026-12-17 (`t28-legacy-payloads`, M-5326; research `docs/reference/T28_LEGACY_PAYLOADS_RESEARCH.md`, plan `docs/not_started/T28_LEGACY_PAYLOAD_PLAN.md`):** build `3491796` confirmed live/EBX-readable (`MmcHarness info`); current `Mu Base` applied tree passes the `.mods.json` proof (19/19 entries match the selected pack in order, sha256 `6d40abe5…`, includes `Mu_MuSupersimP4Final` `p4-final` and `Mu_FatigueRotation1` `fatrot-1`, no crashlog since 2026-12-15 21:43; FATWINDOW7 285/285 games on the same mods.json sha). No public 3487916+/3491796 FranchiseMod release or plaintext of the 275 legacy payloads was found on the indexed web/GitHub (Discord-gated, no public licence). EA's 2026-06-04 Franchise Deep Dive says M27 SuperSim was re-tuned to reduce playbook influence (not remove it), and `supersim_pass_play.throwto_weight_playbook_odds` is vanilla 85 / Sabos 0 / `p4-final` 40 (matchup 60) — so JR's playbook hypothesis is plausible but unmeasured; FTC are franchise-common tables (not play-by-play), Lua are live-game AI scripts. One-file probe per kind and a single-boot `import-legacy-batch` command are planned, not built (PC-write boundary).
- **Recommendation:** **REVISIT VIA PLAN** — approve the T28 plan's PC probes (`Mu Test`), batch command and A/B (current stack vs +XML+Lua on clones; FRESH-franchise arm for FTC only if triggered); no public release to port yet, so no immediate legacy layer and no change to `Mu Base`.

#### T-29 · P6-05 freeze on accepted exceptions (A4.in_season, A4.offseason, A5, A1/A2)
- **Date:** 2026-12-10 → 2026-12-14
- **Sources:** `docs/reference/P6_05_FREEZE_DECLARATION.md`; `docs/reference/TUNING_LEDGER.md:106-107`; `docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md:204-231`; board M-4449 (A4 in-season accepted), M-4752 (scratch replay instead of walk), M-4764 (A5 accepted FAILED_SHORT), M-4776/M-4780; `data/tuning/acceptance_exceptions.json`; commits `cbe55573`, `a8c6ad5e` (M-4776), `6e369cc4`? (latter mod guard).
- **What traded:** a clean rehearsal pass for freezing the incumbent constants: RPLY 2026–2028 window shows A4.in_season PASS only as **accepted exception** (2028 week 6 weekly engines killed, 5+ trades would be needed to fail; exact record keyed to DB/seasons/missing weeks/M-4449), A4.offseason **accepted exception not a pass** (12 executed vs 45–84 measured on old engine; JR accepted scratch replay evidence instead of a fresh walk), A5 **FAILED_SHORT accepted at freeze** (2027→28 pair 14.1%, cause expiring cohort shrink; revisit only if 3-season mean sustains <~19.9%; first lever RE-SIGN extension bar), A1/A2 FAIL with long-horizon fit recommending no constant change (seed-fragile fits; keep incumbent). 14 versions + fatrot-1 frozen, no constant changed.
- **Why:** window length/time, old-engine data, seed-fragile search; freeze value outweighs a searched constant that fails revalidation; JR call to freeze incumbent constants even though window not clean.
- **Status:** **Y** — freeze stands; A5 review trigger at canonical 2030 and again at 2034; `fatrot-1` added post-freeze 2026-12-14 (2,530 constants, 15 freezes).
- **Recommendation:** **LEAVE** — respect freeze rules (no blind constant changes). Scheduled re-checks; if/when revisited, the A5 first lever is the RE-SIGN extension bar measured on scratch offseasons, and a longer window can replace the accepted exceptions with real evidence.

#### T-30 · Long-horizon progression fit: simplified hazard primary, started proxy, RNG stream deferred
- **Date:** 2026-12-11
- **Sources:** `docs/done/LONG_HORIZON_PROGRESSION_FIT_PLAN.md` §2.6 item 3, S5/S12/R6/R9/Q1–Q7, §8; board M-4459 (JR answers); M-4494; `P6_05_FREEZE_DECLARATION.md` Run B.
- **What traded:** a simplified exit hazard (primary, labelled projection-only, shared with live calibration) rather than replaying exits through `retirement_policy.evaluate_active_retirement`; coarse "started" proxy rather than own-position snap counts (REC/FRONT lumping may inflate shares); RNG-stream optimization **deferred by design** because a single sequential stream changes every draw and invalidates all fit baselines/live pins; snapshot-origin players get `entry_season ≈ first_replay_season − years_pro` with missed seasons invisible (flagged, not primary A1 cohort). Run B searched 29 tunables on 20 seasons × 5 seeds × 60 budget; no finalist beat incumbent on every seed → keep incumbent.
- **Why:** speed/shared live calibration; data gaps; cost of re-baselining; short window makes search seed-fragile.
- **Status:** **Y** — simplified hazard and proxies ship; RNG stream still deferred; Wave-0 gap spike remains the escalation gate.
- **Recommendation:** **LEAVE** for now; revisit only if the Wave-0 census shows the simplified hazard gap is large or a longer canonical window makes the search meaningful.

#### T-31 · In-house mod maintenance + version-stamp proof
- **Date:** 2026-11-24 (D102); version stamp 2026-12-01 (D41 amended)
- **Sources:** `OPEN_DECISIONS.md` D102, D41 (amended); board M-2614, M-2431/M-2441, M-2405/M-2421, M-2433–M-2435; commit `4ae80ab6`; `docs/reference/MOD_BUILDING.md` (re-measured on 3491796).
- **What traded:** waiting for third-party author builds for a standing in-house rebuild job (with recipes/verification); and trusting a launch receipt for a scored tuning iteration for a unique version stamp in `Data/mods.json` after MMC was found to skip a copy when pack name matched (`b20790bd`), voiding run3's scores. MMC launch route kept (T-21).
- **Why:** two game updates in a week broke `FranchiseMod2.2` and stopped tuning/shadow/Tier T for days; stale apply invalidated measurement.
- **Status:** **Y `[JR-ratified]`**.
- **Recommendation:** **LEAVE** — standing process; ensure the maintained-mod inventory covers builds 3491796+.

#### T-32 · Live prior pick curve for the fresh first offseason; trade engine scope cuts and heuristics
- **Date:** 2026-12-12/13 (amended 2026-12-17 pre-start; builder `t32-prior-pick-curve`, HANDOFF M-5329; scope fixed by builder `fix-t32-pickcurve`, HANDOFF M-5487 / M-5364 F1–F3)
- **Sources:** board M-4705, M-4707, M-4710, M-4715/M-4716, M-4717/M-4718, M-4723, M-4675, M-4679, M-4744, M-5329, M-5364, M-5487; commits `3a6f68d0` (prior pick-curve fallback), `c4976eae`, `9ef62c10`, `c7f89d5e`, `ad3a4c9e`, `26fa26e1`; `engines/trade_value.py`; `tests/test_trade_value.py`; `docs/reference/A4_OFFSEASON_GENERATION.md` §5.9; HANDOFF M-4707.
- **What traded:** live-league trade values originally kept the flat parent pick curve because changing live behavior without evidence was risky: builder-215's stored prior pick curve applied only on `madden_tune_*` databases when no class had `actual_pick`; live kept the flat curve until its own `actual_pick` data existed (JR ratified Q2). Also out of scope/open: F4 pending-deals cap reservation (later decided "reserve within the stage", M-4723), token late picks for negative-value dumps out of scope (M-4707/M-4679), volume gate methodology moved vs marked. **Amended 2026-12-17 (JR's 2026-12-16 T-32 pre-start decision; scope fixed by M-5364 F1):** the stored prior curve now applies to live/fresh databases too whenever the fit has no eligible class with actual picks (`read_fit_rows` takes only the latest class with `draft_season <= season` and `actual_pick` set). The fit cannot use the class drafted in offseason S (`draft_season` S+1) until season rolls to S+1, so the scoped reading — confirmed for orchestrator-19 and relayed to audit in the M-5487 fix HANDOFF — keeps live on the prior curve through the rest of offseason S after its draft-plan load (stage 4/5, `gm_talks`, `front_office`, `gm_negotiation`), exactly as tuning already did; the earlier any-class `_has_actual_pick_history` guard was removed (F2 moot), and tuning DB behavior is unchanged (prior whenever no fitted class has actual picks). Once an eligible class (`draft_season <= season`) has actual picks, live and tuning both fit the actual class exactly as before. F4 staged reservation was confirmed landed (`c7f89d5e` + `ad3a4c9e`) and audit-cp's recheck of `ad3a4c9e` is CLOSED (M-4744; nothing open from M-4705/M-4718/M-4735). Negative-value pick-dump behavior was rechecked without changing it: `constructed_packages` still never tries a token late pick as the only return for a negative-value veteran (the single-pick variant is added only when `gap_to_core > 0` and an empty `sentv` is dropped by the F1-R1 guard; a probe gave 0 such packages), so it remains a reported gap deferred by JR's M-4679 ruling (widen acceptance bars ahead of a token late pick).
- **Why:** a new walk has no `actual_pick` rows, so the pick curve was all zeros and draft-day trade volume collapsed (40–44 vs 45–84); the fresh canonical franchise's first live offseason would hit the same collapse.
- **Status:** **PARTIAL (M-5364 F1–F3 fixed, recheck pending)** — live/fresh first-offseason prior curve uses the eligible-class scope (`draft_season <= season`): prior whenever `read_fit_rows` has no fitted class, including live after the S+1 class loads through the rest of offseason S; tests pin live-fresh, post-draft-load (red on `26fa26e1`), eligible-actuals fitted actual, tuning unchanged, no zero/distorted pricing, and a real-PG scratch check (empty DB and a 2027 row for 2026 both give picks 1/32/256 = $9.31M / $8.99M / $0.82M at 2026); any-class guard removed; F4 staged reservation landed and closed; token late picks for negative-value dumps remain out of scope/unchanged.
- **Recommendation:** **LEAVE** the negative-value dump shape unless JR asks; the pre-start live prior-curve decision is now implemented with the scoped eligible-class rule.

---

### E. Data, metrics and platform correctness

#### T-33 · Advanced metrics: 15 OK / 8 BLOCKED / 14 IMPOSSIBLE; one computable approximation ships
- **Date:** 2026-11-10/11
- **Sources:** board M-288, M-464 (JR: move conflicting metrics to BLOCKED), M-530 (commit `c50a159`); `docs/reference/MADDEN_STATS_AND_ADVANCED_METRICS.md` §4.3–4.5; `docs/done/MADDEN_STATS_INGEST_PLAN.md` Q3 (list impossible metrics as impossible, do not approximate); `MADDEN_STATS_INGEST_HANDOFF.md`.
- **What traded:** metric completeness for honesty: 37 metrics become 15 OK / 8 BLOCKED / 14 IMPOSSIBLE; `stuff_rate_all_snaps` ships as `STUFFS / DOWNSPLAYED` (OK but not per-run snap); `coverage_rating_lite`, burn %, sack conversion, explosive rate, snap share and others are BLOCKED because Madden counters contradict the premise (e.g. `DEFTARGETS` 48,001 vs 14,117 targets; `RUSH10` 179 < `RUSH20` 306) and fields like targets/routes/air yards/separation/pressures do not exist in the save. Chosen alternative was "list them as impossible" instead of a plausible-looking approximation.
- **Why:** Madden 27 save fields absent/inconsistent; approximation would look real to writers/fantasy.
- **Status:** **Y**.
- **Recommendation:** **LEAVE** — only revisit if a new game build/export exposes missing fields; do not resurrect BLOCKED approximations without new data.

#### T-34 · Legacy name-keyed `db_handler` upsert merges same-name teammates with GREATEST
- **Date:** 2026-12-05
- **Sources:** board M-3734 (audit-cp F: `db/db_handler.py:406` merges two same-name teammates' stats with GREATEST; "out of scope unless still used for tuning DBs"), M-3736 (`hydrogen2-builder-135` wired the newer `load_season_lines`/`load_capture.load_weekly` path and left the legacy name-keyed upsert); code: `db/db_handler.py:406`; module imports in `pipeline/main.py`, `pipeline/batch_historical.py`, `pipeline/batch_menus.py`, `pipeline/resolve_player.py`, `pipeline/roster_scanner.py`, `pipeline/schedule_scanner.py`.
- **What traded:** correctness of legacy season-stats inserts for an audit scope boundary: same-name teammates can have their counting stats merged by `GREATEST`, and the legacy path was left in place because it was believed to be unused or tuning-only. It is still imported by the old pipeline/main and batch/scanner modules.
- **Why:** out-of-scope audit item; newer pipeline path replaced the weekly loaders.
- **Status:** **Y** — the legacy module remains present and imported by several pipeline entry points; scope was never verified dead.
- **Recommendation:** **REVISIT NOW** — verify whether any active/tuning path can still call `db_handler.insert_season_stats`; if yes migrate to the pgid/identity-keyed loader or delete the legacy path. Low effort, real data-integrity risk.

#### T-35 · Snapshot-origin entry seasons, started proxy, missing nflverse datasets (hire quality etc.)
- **Date:** 2026-11-13 and 2026-12-11 (improved 2026-12-17)
- **Sources:** `docs/done/LONG_HORIZON_PROGRESSION_FIT_PLAN.md` §S5, R6, line 75; `docs/reference/P5_REPORT_READINESS.md` D3 line 98, line 319; `docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md` §4; `docs/reference/PROGRESSION_DEVELOPMENT_VERDICT.md`; `docs/reference/T35_DATA_GAPS_RESEARCH.md`; `docs/not_started/T35_DATA_BUILD_PLAN.md`; `data/history/LICENSES.md`; audit verdict M-5388 (`data/audit_reports/audit-c5-4e232fe/REPORT.md`).
- **What traded:** faithful real-NFL measurement for available-data proxies: snapshot-origin players approximate `entry_season` (missed seasons invisible, flagged, excluded from primary A1 cohort); "started" is a coarse-group proxy rather than own-position snap counts; nflverse has no contracts, GM/coordinator tenures, hire-quality or club cash/facility ledgers, so hire quality is "not scorable", HC changes stay the proxy, and several P5 features report rather than gate.
- **Why:** public real-NFL data gaps and snapshot inflow; measuring now beat waiting for curated datasets.
- **Status:** **Y** — D1–D4 of `P5_REPORT_READINESS` remain deferred design/data items. **2026-12-17 T-35 build + audit fixes (M-5327, `fix-t35-datagaps`/M-5388):** committed real derived tables now exist (entry seasons; listed-position snap-start proxy with K/P/LS excluded, 69.4% exact / 91.9% within ±1; curated HC tenures from games.csv + `nfl_hc_interim_overrides.csv`, 254 stints, 183 full-time hires + 41 interim appointments, 27 mid-season changes 2015–2025; Wikipedia GM/HC/OC/DC staff observations with exact role-title classification, CC BY-SA attribution, `interim` flag and 1,399 role rows / 550 stints; OTC-via-nflverse cash/cap/contract aggregates, 27,839 player-team-seasons). Honest limits are recorded: HC tenures are curated and not "exact"; the A3 `decision_targets` mid-season target shares the games.csv undercount (pre-existing, separate handoff — T-36 must not rely on it as-is); Wikipedia final-staff tables miss mid-season fired HCs/GMs/coordinators; staff prior-HC history is left-censored to 2015+; OTC terms remain a JR publication decision (do not push public without ruling).
- **Recommendation:** **REVISIT** before treating P5 gates as final; the T-35 datasets and limits are in `docs/reference/T35_DATA_GAPS_RESEARCH.md` (wave 1/2 units U2–U7 remain after JR's Q1–Q6).

#### T-36 · P5 design gaps: 2 features unmeasurable in shadow, 6 untuneable until data exists
- **Date:** 2026-11-13 (inventory) and later P5 build
- **Sources:** `docs/reference/P5_REPORT_READINESS.md` §0–§1, :56, :177, :262, :319–322; `docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md:507` (post-2034 deferral); `docs/done/PERSONALITY_EVOLUTION_PLAN.md` note.
- **What traded:** full P5 feature validation for build-wave time: `scout_directors` and `media_voters` cannot be observed in a shadow season (design gap; `media_voters` never runs under `season_loop`, `scout_directors` board/report rows active-only), `coach_loop`/`player_loop` model behavior forced off by `MU_NO_LLM=1`, 12 features record evidence no reader reads, 3 keep evidence only in files, 6 §7.2 comparators did not exist, and 6 features cannot be tuned until missing inputs/columns exist (e.g. `staff_moves` tree-edge column, hire-quality/cash data). Post-2034 deferral for some comparator changes.
- **Why:** time and missing schema/data; shadow-mode design limits.
- **Status:** **Y (repo gaps closed 2026-12-17, `p5-gaps-closure`; audit-c5 M-5383 PASS with F1-F4 LOW fixed by `fix-p5-gaps`)** — the P5 feature-report spine (20/20 readers, `feature_compare`), shadow observability (`award_ballot_shadows`, `scout_director_shadows`, `personality_shadow_summaries` and the file-only fallbacks), the `staff_moves` tree-edge/mentor and `tree_shadow` columns (`2027_03_10_staff_moves_tree_provenance.sql`), safe `MU_NO_LLM` enforcement plus explicit `llm_half` metrics, and the D1-D4 `not scorable in P5` markers are all on main with offline tests. External data bands (D1-D4) remain T-35/JR data decisions.
- **Recommendation:** **LEAVE in repo** — all buildable T-36 gaps are closed and tested; D1-D4 external datasets are tracked under T-35/JR (`not scorable in P5` option A until a curated source exists).

#### T-37 · `extract.py` Gemini screenshot extraction re-read / vote heuristics
- **Date:** ongoing from 2026-10/13 (retired 2026-12-16, D49)
- **Sources:** `PROJECT_SPEC.md` §1.1 `extract.py` entry (re-read wrong row length / >40 chars / malformed number at model thinking; two-read row keeps copy highest above page bottom; ties re-read twice and voted; columns majority-voted across pages; wide pages paired by number/position with cross-checks; `--career` etc.).
- **What traded:** deterministic parsing purity for Gemini-vision robustness heuristics; ambiguous rows are re-read at higher thinking/cost instead of failing or guessing, and some ambiguity is settled by position/voting heuristics.
- **Why:** OCR/vision table extraction from screenshots is noisy; screenshots fade at page edges.
- **Status:** **OBSOLETE** — the paid Gemini Developer API was retired 2026-12-16 (D49) and the `extract.py` / Gemini vision path was removed; this entry is historical.
- **Recommendation:** **HISTORICAL ONLY**; any future extraction work uses the save reader/local OCR or local/subscription vision with no paid API.

#### T-38 · Real NFL history loaded by hand; `madden_2036` archival-only, no new migrations
- **Date:** 2026-11-11 / Q7
- **Sources:** `docs/done/REAL_NFL_HISTORY_PLAN.md` Q7 (by hand for now; watcher step would touch `pipeline/watch_save.py` while other plans change it); board M-441 (`madden_2036` archival only for now; do not apply `2027_02_26`; 2037 terms stay a P3 question); `PROJECT_SPEC.md` §1 line 15 (loaded once per franchise DB by hand after first save load and before first season archive); `PROGRESSION_DEVELOPMENT_VERDICT.md:130`.
- **What traded:** automation for avoiding watcher conflicts/risk: real-NFL history init is a manual step, and the old `madden_2036` universe gets no new migrations/term application and stays read-only.
- **Why:** watcher file contention; archival safety.
- **Status:** **Y**.
- **Recommendation:** **LEAVE** now; make the manual `engines.nfl_history init` step part of the canonical-start checklist.

#### T-39 · Fresh-save reset; obsolete code kept and marked for later deletion
- **Date:** 2026-10-30 onward
- **Sources:** `PROJECT_SPEC.md` §1 line 15; `AUDIT_LEDGER.md` §3b; `@AUDIT-STATUS: OBSOLETE_FRESH_SAVE` markers; board M-441.
- **What traded:** repository cleanliness for audit safety/time: Mu's old 2026–2036 history discarded as inflated, old universe read-only in `madden_2036`, but teleport/old-history code remains in the repo marked obsolete for deletion by the audit plan after V3. This leaves dead-but-imported code and stale docs (e.g. T-34 legacy path).
- **Why:** safe, auditable reset; deletion deferred until post-V3 audit plan.
- **Status:** **PARTIAL** — reset done; obsolete code still present.
- **Recommendation:** **REVISIT (PRUNE)** — schedule the post-V3 deletion/cleanup now that canonical work is near; stale imported paths are a live risk.

#### T-40 · Franchise API user-offer scorer omits facility inputs
- **Date:** 2026-12-07 (P5-12 built; M-3898/M-3902); re-opened PARTIAL 2026-12-17 (audit M-5391; JR option A)
- **Sources:** board M-3898 (`server/franchise_api.py:1160` `_score` still omits facility inputs as deferred in M-1261/M-1832), M-3902 (P5-12 acceptance met; facility wiring in transactions/contract context), M-1260/M-1248 context; audit M-5391 (`data/audit_reports/audit-c5-036a2b0/REPORT.md`); JR option A decision 2026-12-17 via M-5506; HANDOFF M-5506; `CLOSE_OUT_CHECKLIST.md` P5-12 row; `server/franchise_api.py` `_score`/`team_context`.
- **What traded:** user-facing offer score parity for scope: `free_agency_engine` and transactions/contract context gained facility personal weights/sensitivities (veteran/family/travel, ego, room penalty, refusal), while the user-offer `_score` path in `franchise_api.py` omitted facility inputs. `t40-offer-score-parity` (M-5345, `036a2b0f`) made `team_context` return the latest card's `facility_score` and eight `facility_grades` and passed both for every offer; audit M-5391 confirmed re-sign/extension parity but found F1 MED: FREE_AGENT offers still carried `facility_score` while the engine's FA wave/street/UDFA team dicts deliberately omit the composite, so the user FA score could differ and the decision flip; F2 LOW: the parity test hand-copied the team dict and mocked `team_context`; F3 LOW: `scheme_fit` was in the user team dict only while the engine uses neutral S_scheme.
- **Why:** deferred in earlier P5-12 waves; the first T-40 fix matched the contract context for all offer kinds; JR chose **option A** on 2026-12-17 instead of adding the composite to the engine's FA plan (which would change CPU free agency and frozen tuning): leave `facility_score` out for FREE_AGENT offers in `_score` and keep the grades; no engine change, frozen constants untouched; re-sign/extension keeps both as fixed in `036a2b0f`.
- **Status:** **PARTIAL (pending re-audit)** — `t40-offer-score-parity` (M-5345) fixed re-sign/extension facility parity; `fix-t40-facility` (2026-12-17, HANDOFF M-5506) implements JR's option A: `_score(..., kind=)` passes `facility_grades` only for FREE_AGENT (matching `transactions_engine.plan_offers`/`market_needs`; grades-only `facility_sensitivity` uses the baseline composite for Q2 refusal) and both `facility_score` + `facility_grades` for RESIGN/EXTENSION (matching `personality_contract_context.evaluate_voluntary_contract`); `scheme_fit` is dropped from the user team dict so S_scheme is the engine's neutral 0.5; F2 tests build the engine dict with `plan_offers`/`evaluate_voluntary_contract`, plus a real-PG `team_context == transactions_engine.fetch_teams` test and the all-A+ $3.0M/2y / all-D- $3.5M M-5391 repro in `tests/test_facility_score_scale.py`; 8 T-40 cases in `tests/test_franchise_api.py`; absent facility data preserves the pre-T-40 arithmetic. Register row, checklist P5-12 and spec §3 reset to PARTIAL pending re-audit.
- **Recommendation:** **RE-AUDIT** — verify M-5391 F1/F2/F3 closed under option A; no engine or frozen-tuning change.

#### T-41 · Post-draft ARS count validation deferred to final-state check; RESIGN 80-man gap
- **Date:** 2026-12-15
- **Sources:** board M-5002 (audit defect), M-5005/M-5007 (commit `fe02e9d3`: post-draft roster trim to 80, redraft ARS count deferred to final-state check, follow-on sign refusals suppressed), M-5032/M-5031 (RESIGN stage pushes SEA past 80 active; follow-on sign refusals family).
- **What traded:** checking the ARS count at the redraft step for a quick fix to the 2027 UDFA save-writer defect (MIA 82 active); validation moved to the final-state check and follow-on refusals suppressed.
- **Why:** root cause was cascade; final-state check catches it later.
- **Status:** **Y** — open follow-up M-5032 for RESIGN past 80 active.
- **Recommendation:** **LEAVE** (tracked bug being fixed); after the M-5032 fix, verify final-state check actually blocks 80+ active before canonical start.

---

### F. Faces, portraits, voice and presentation

#### T-42 · Tier T facescan is texture-only: no mesh/hair/normal; 0.32 floor; in-game floor owed; tabled end-to-end
- **Date:** 2026-11-13 → 2026-11-29
- **Sources:** `docs/done/CYBERFACE_TIER_T_PLAN.md` §1 Out, §8 Q2/Q4, §9 build log; `OPEN_DECISIONS.md` D46, D101; `docs/reference/FACESCAN_PIPELINE_EXPLORATION.md:34`; `MOD_BUILDING.md:281`; board M-1838, M-2581, M-2598, M-2899, M-2898; commit `9890cf87`.
- **What traded:** hair/geometry fidelity and full in-game validation for a texture-only pipeline: Tier T duplicates a shipped head and paints the AI headshot texture; inherits the base hair ("same haircut, different face"), ships no normal map, no mesh import (harness has no mesh command; MMC Editor window only); floor re-derived to 0.32 on 28 AI-target pairs (D46), Tier T generated players only, likeness target is AI headshot not real photo (D101); real-player `buf_12` is only a relative A/B; Blender→in-game conversion −11.4% means the in-game floor is still owed one measurement. Full 12-player r5 passed crash-free (0.2641 mean vs r2 0.0518; audit PASS M-2898), then JR tabled the working end-to-end pipeline 2026-11-29 to resume close-out work.
- **Why:** harness scope/no mesh importer; hair separate asset; cost/complexity; PC build mismatch blocked the in-game floor measurement (M-2598); real-photo vs AI-target mix-up.
- **Status:** **PARTIAL** — pipeline built and working end-to-end at r5; tabled; in-game floor still owed; aesthetics (hair/geometry) deliberately out of scope.
- **Recommendation:** **REVISIT NOW** — canonical franchise approaches and generated players need faces; newer 3D/hair tooling and stronger matching models may lift the "same haircut" and likeness limits; at minimum take the owed in-game floor measurement and decide whether Tier M is worth it.

#### T-43 · Portrait aging: "not good enough to ship"; cloud image editor untried
- **Date:** 2026-11-13
- **Sources:** `docs/reference/PORTRAIT_AGING_EXPERIMENT.md` §1, §5 (verdict: Route 1 keeps the man but barely ages; Route 2 ages/lightens but wrecks the picture; identity/aging trade 0.35/0.75), `docs/reference/PORTRAIT_AGING_EXPLORATION.md` :124; `OPEN_DECISIONS.md` D8 Q2/Q3 held; transcript `Mu exp-portrait-aging (deepseek)` (`msg_1d735be77001o08z3QLMF75KUF`, seq 1379, 2026-11-13): "the plumbing is fine and the route is fixable — the two models I tried are not worth fixing"; Gemini image-edit trial untried because of local-only/licensing preference and JR's word needed.
- **What traded:** aging fidelity vs identity preservation (two 2026-11 models both failed the ship bar); cloud instruction-edit trial not run because it would upload real people's photos under a local-only preference.
- **Why:** model capability (2026-11 SDXL/HRFAE; HRFAE priors) and photo-licensing/local-only constraint.
- **Status:** **Y** — portrait pipeline pinned post-2034; new M-5101 portrait-pipeline session assessing production pipeline.
- **Recommendation:** **REVISIT NOW** — modern instruction-editing/identity-preserving image models (local FLUX edit/ComfyUI or a subscription image tool; the paid Gemini image API was retired 2026-12-16, D49) should be retried with JR's licensing say; this was the original reason JR pinned portraits post-2034.

#### T-44 · Portrait pipeline pinned post-2034; one-portrait spike passed Route 2; new M-5101 assessment
- **Date:** 2026-11-12/13 (pin), 2026-12-07 (spike), 2026-12-16 (M-5101)
- **Sources:** `OPEN_DECISIONS.md` D8 (pin post-2034, then one-portrait spike option a; Q2/Q3 held); `docs/reference/P8_15_ONE_PORTRAIT_SPIKE.md` (Route 1 MFT does not reach Madden; Route 2 MMC texture replace `Mu_PortraitSpikeCoker.fbmod` PASS in-game on `ROSTER_LIST`/`PLAYER_CARD`; R4 new/unindexed portrait IDs deferred post-2034; framing defaults note); board M-5101/M-5115 (new portrait-pipeline plan session), M-5075.
- **What traded:** production portrait pipeline deferred for aging uncertainty and risk; the spike took the cheaper existing-ID texture-replace route (Route 2) rather than MFT or new portrait IDs (adding new IDs needs duplicating ImageLibraryTexture/BRT/AssetMetaList; harness only replaces existing textures today). Framing/default scale for post-2034 pipeline still unfixed (`headroom_ratio` 0.05 vs vanilla ~17% headroom).
- **Why:** JR pin after aging issues; harness lacked new-ID path; no production need before 2034 takeover at the time.
- **Status:** **PARTIAL** — Route 2 spike passes; full pipeline held post-2034; M-5101 (2026-12-16) is now re-evaluating the full production pipeline and JR asked "in game portraits, has that been done?"
- **Recommendation:** **REVISIT NOW** — active M-5101; with Route 2 proven and better portrait generation/conversion, the old post-2034 pin is being reconsidered for the canonical pre-start/roster build.

#### T-45 · Voice: Gemini 3.8 TTS for named cast, Kokoro for players; 200-voice/two-speaker caps; likeness deferred — **SUPERSEDED / RETIRED 2026-12-16 (D49)**
- **Date:** 2026-11-14 (D31), 2026-11-19 (D34, D37); superseded/retired 2026-12-16 (D49, Q4 = A)
- **Sources:** `OPEN_DECISIONS.md` D31, D34, D37, D49; `docs/reference/VOICE_AGENTS_FEASIBILITY.md` §4.1, §10; `docs/done/VOICE_CAST_SCAFFOLDING_PLAN.md`; `REGIONAL_ACCENT_POC_PLAN.md` D1; board M-2163/M-2165/M-2180/M-2200; `docs/reference/GEMINI_4_HYDROGEN_EVALUATION.md` etc.; `VOICE_AGENTS_FEASIBILITY.md:231` (invented quotes under real name risk).
- **What traded (historical):** a single vendor/route for all voices for cost/consistency: Gemini 3.8 TTS for ~64 named cast (measured $0.0117–0.0168/1k chars, mean $0.0143; streaming TTFA 1.14–1.70 s but two tail stalls at 135/137 s forcing pre-rendered fillers and 6–8 s retry), while players (2,847) exceed the 200 stored custom voices/project cap and stay on local Kokoro; player layer unsettled (Kokoro blends vs 217 en-US library voices). Duplex `gemini-3.8-live` connects 0.302 s / 0.717 s TTFA but rejects custom voices, so live duplex uses library voices only; multi-speaker capped at two prebuilt speakers, so custom-voice dialogue is synthesized per turn and concatenated. Named-broadcaster likeness allowed for private build but deferred to 2034 (D37).
- **Why:** 200-voice cap, 1-year TTL, two-speaker cap, latency tail stalls, cost; local Kokoro free/no keys/ToS for players; privacy/voice-likeness stance.
- **Status:** **OBSOLETE — `[JR-ratified]` retired.** D49 (2026-12-16, Q4 = A) retired the paid Gemini TTS route and `tools/voice_cast/` plus its seven tests; D34 is superseded. Local Kokoro remains the future local voice route; `data/voice_cast/` local artifacts are left untouched.
- **Recommendation:** **RETIRED / historical only.** Do not revisit the paid Gemini TTS route; any future named-cast or player voice work starts on local Kokoro/Piper/XTTS-class tooling with the quote-provenance gate.

#### T-46 · Presentation harness: 49 `manual_or_deferred_step` movie/RES specs
- **Date:** 2026-11-19
- **Sources:** board M-2149 (build dry-run exit 0, 275 specs, 384 steps, 49 `manual_or_deferred_step`: 1 `flow_res`, 24 `movie_chunk`, 24 raw `.casrecord` movie `ebx_edit`), M-2150, M-2153 (audit-c1 M1: 49 deferred specs still gave `"ok": True`; later fixed to partial/ok false); `docs/done/OWNED_PRESENTATION...`/`docs/in_progress/DYNAMIC_PRESENTATION_*`; `tools/presentation_builder/build.py`; `OPEN_DECISIONS.md` D35; `FRANCHISE_MOD_2_2_INVENTORY.md` (RIFF-blocked EBX).
- **What traded:** broadcast/HUD completeness for harness capability: `MmcHarness` lacks direct binary RES/movie import verbs (`import-legacy` + `export-mod --legacy` exists but unexercised for movie/res), so 49 of 275 specs are deferred and builds report partial; D35's explicit 17-path overwrite allow-list relaxed the absolute owned-prefix rule to allow in-place font/CBS replacement.
- **Why:** harness missing binary RES/movie commands; D35 needed for original EA path replacements; scope/time.
- **Status:** **PARTIAL** — 49 deferred specs remain; build now honestly marks partial; dynamic presentation work paused/in-progress files show activity.
- **Recommendation:** **REVISIT** when finishing the broadcast stack: build/verify direct movie/RES import, or narrow the product claim to the 226 executable specs.

#### T-47 · Model-invented `Mu Base` guard ("JR keeps that pack by hand"); removed
- **Date:** 2026-12-15/16 (guard existed earlier; JR correction M-5075/M-5076; fix M-5080/M-5082)
- **Sources:** board M-5075 (JR: "you should be able to install to mu base, as long as it's versioned, you should just notify me"), M-5076 (JR never made the rule), M-5077/M-5078, M-5080/M-5081/M-5082, M-5083 (audit-cp PARTIAL recheck), M-5084; commit `6e369cc4`; `tools/mod_builder/install.py`.
- **What traded:** this is the inverse of a tradeoff — a model-authored safety rule justified by an attributed JR preference was discovered to be an invented constraint, and replaced with a versioned-only allowance + notification based on frozen ledger version in `data/tuning/frozen.json`. Good example for the register: model-made guardrails can outlive their (never-existing) authority.
- **Why (former constraint):** accepted as "JR keeps that pack by hand" without checking.
- **Status:** **OBSOLETE** — replaced by versioned `Mu Base` install at `6e369cc4` (audit-cp M-5083 had one MED + lows/nits open, owned by next builder; none rolled back).
- **Recommendation:** **OBSOLETE** — close the audit-cp findings and keep the "never attribute a rule to JR without a citation" habit.

---

### G. Engines, roster, personality, UI, canon

#### T-48 · Personality release-one scope drops; neutral placeholders; deferred traits
- **Date:** 2026-11-07 → 2026-11-13
- **Sources:** `docs/done/PERSONALITY_DEVELOPMENT_COACHING_PLAN.md` S14, :59, :322–323; `docs/reference/PERSONALITY_GENERATED_EFFECTS_DESIGN.md` :21, :38, :75–76, :124; `docs/reference/PERSONALITY_PANTHERS_SAMPLE.md` :43; board M-4513 (two traits deferred to future >5-trait cornerstone functionality); `PERSONALITY_CONTRACT_POLICY_PLAN.md` R2 (unknown evidence disables effect, no local approximation); `PERSONALITY_PLAN.md:226` (money/contention tradeoff preserves monotonicity only under documented coefficient limits).
- **What traded:** live mechanical fidelity for not inventing unsupported coefficients: release one excludes physical ratings, wear, durability, health/recovery, ceilings, REVIEW odds, PT flags and live scheme installation; catalogue zero-valued effect placeholders are not approved coefficients; `WORKOUT_FANATIC` appears in preview with a deferred reason; `LEGACY_BUILDER/COASTING` retirement willingness deferred until baseline hazard/goals/offers/write authority exist (Q5; Q1/H1 later added some); unknown evidence disables contract effect; `scout_directors` etc. Note: `PERSONALITY_PANTHERS_SAMPLE` sliders are neutral `[5,5,5,5,5,5]` placeholders, not measurements; four unnamed/unnamed characters use `INVENTED-DRAFT`.
- **Why:** missing inputs/coefficients; avoid unsupported training effects or forcing compensating slider changes; reviewable design.
- **Status:** **Y** — some effects added later (contract ambition/relationships/development), but scope tags remain.
- **Recommendation:** **REVISIT LOW** — if canonical sim needs richer personality consequences, extend only where inputs now exist; otherwise leave.

#### T-49 · Mid-season coach review persists rows only on a firing
- **Date:** 2026-11-18
- **Sources:** OpenCode transcript `Mu builder-55 (deepseek)` (`msg_1ecc06038001ycZDjnU62NmKVA`, seq 203, 2026-11-18): "the mid-season phase only files a row for a firing (a retained coach's mid-season receipt is not persisted), because a non-fired row is the trigger the coordinator review and ready_to_hire are built on — a row per evaluated team mid-season would start coordinator reviews in week 8."
- **What traded:** evidence completeness (retained-coach mid-season evaluations lack persisted rows) for not triggering coordinator reviews/hiring prematurely; a data model where presence of a row implies firing.
- **Why:** existing trigger semantics; retrofitting would change coordinator review timing.
- **Status:** **Y** (no later doc found changing it).
- **Recommendation:** **LEAVE** unless a new persisted "evaluated, retained" status field is added to separate review evidence from firing events.

#### T-50 · Coach progression out of scope; created coaches start at a modest Madden level
- **Date:** 2026-11-10
- **Sources:** `docs/done/COACH_SAVE_WRITES_PLAN.md` D9 line 46: created coaches start at a modest Madden level based on years coaching and grow later through coach progression, which is out of scope (was Q3).
- **What traded:** coaching-carousel realism for scope: new head coaches are created with a modest Madden level, no in-save growth mechanic; growth deferred.
- **Why:** scope/time and risk in save writer.
- **Status:** **Y**.
- **Recommendation:** **REVISIT** if the canonical league's long-run coaching quality needs progression; low urgency versus start-blocking items.

#### T-51 · UI container flat at 1440; focus accessibility limitation remains
- **Date:** 2026-11-12
- **Sources:** `docs/done/UI_TYPE_AND_CONTAINER_PLAN.md` D5–D9 (:32), §11 :323 ("label text is now ≥4.5:1; the known limitation about focus remains"); board M-915 (850/820 scroll).
- **What traded:** responsive width and full a11y for time: container fixed at 1440, tab bar wraps below 1200, only 203 text uses of `--gray-500` moved, focus limitation accepted and documented.
- **Why:** scope of a type/container pass; accessibility follow-up separate.
- **Status:** **Y**.
- **Recommendation:** **REVISIT LOW** if UI polish/accessibility matters before the canonical front end is used for release.

#### T-52 · Fictional canon `INVENTED-DRAFT`; Whitfield donor insertion deferred to pre-start
- **Date:** 2026-12-11
- **Sources:** board M-4500/M-4501/M-4513/M-4517/M-4589; `docs/CLOSE_OUT_CHECKLIST.md` §9 P7-08; `docs/canonical_profiles/` files; `PROJECT_SPEC.md` layout.
- **What traded:** content completeness/authorial certainty for speed: cast and bonds are `INVENTED-DRAFT` pending JR rename/veto; Marcus Whitfield full donor insertion deferred to just before canonical start (P7-08, not DB-only); some traits deferred to future >5-trait roadmap; a player's fictional team placeholder explicitly nulled, not inferred (JR ruling M-4619).
- **Why:** JR's timeline/veto retained; donor needs a genuinely spare FA record and pre-flight on a TUNE clone.
- **Status:** **Y `[JR-ratified]`** — still on close-out checklist P7-08; canonical start approaching.
- **Recommendation:** **CHECKLIST ITEM, NOT A MODEL REVISIT** — complete P7-08 before canonical start; no model-capability angle.

#### T-53 · Madden update watcher: offline detection/audit/plans automated, live PC/SDK hooks JR-gated
- **Date:** 2026-12-17
- **Sources:** HANDOFF M-5392 (`mod-update-watcher`); `docs/in_progress/MOD_UPDATE_WATCHER_PLAN.md`; `docs/reference/MOD_BUILDING.md` §8; `docs/MOD_INSTALL.md` §4; `docs/reference/MADDEN_FAILURES.md` §6; `tools/mod_update_watch/`; `tests/test_mod_update_watch.py`.
- **What traded:** offline-first safety for full automation. The watcher classifies MmcHarness `game_build`/cache/fingerprint vs local hints (mtime-only touch ignored), defers on `mu_coord` PC leases/processes before any live probe or hint post, validates receipts (failed/invalid `ok=false`/bad build never acts as authority or promotes a baseline), audits packs with explicit per-kind target coverage (real `find` records, truncation, read-only SQLite indexes), plans new-slug Mu rebuilds with the prior unmodified vanilla export (never the edited payload; absent/changed blocks) and in-place swaps with backups/rollback (API dry-run default, re-verified replacement bytes, verified direct-child ModData clears only), and composes board/ntfy notices with failed audits never reporting ready — all dry-run by default (`tools/mod_update_watch`; audit M-5417/M-5470 fixed). Live `MmcHarness info` probes (`--probe-harness`), pack `--apply`, ModData clearing, board/ntfy posting and the Update Profile SDK / elevated Task Scheduler steps stay explicit opt-in/JR hands; a scheduler loop and auto-run rebuilds are not wired.
- **Why:** three prior patches (2026-11-18, 11-24, 12-08) and the 2026-12-17 update needed manual recovery; an automatic action on a false mtime positive or during a PC session would break the franchise/pack safely, and MMC's SDK/elevation steps cannot be done unattended.
- **Status:** **Y** — offline design + implementation + 28 synthetic tests landed (hardened for M-5470/M-5417); open decisions Q1–Q4 in the plan (cadence/probe, auto-post, auto-rebuild, third-party policy); `known_builds.json` stops at build 3491796 until the 2026-12-17 recovery records the new build.
- **Recommendation:** **REVISIT AFTER 2026-12-17 RECOVERY** — add the new build facts/baseline (`accept-baseline --info-json`), then decide Q1–Q4 and wire the live runner/automation; leaves no model-capability angle.

---

## 4. Pure JR rulings (no model compromise; excluded from the register)

These are recorded decisions with no model tradeoff to revisit, listed so the boundary is explicit: fresh-save reset and 2026–2036 history discarded (`PROJECT_SPEC` §1); 2034 takeover and CPU years; dossier evaluation cancelled (2026-11-12) and Colab path retired (2026-11-13); `D1` merge resolution; `D4` fact-gate comment edit with drift; `D5` drop literal `JR` fallback; `D7` drafted cohort gate population; `D8` portrait pin/spike; `D10`/`D29` pilot timeout split; `D11`/`D12` run-dir reuse refusals; `D13` PROCEED WITHOUT PROGRESSION auto-confirm; `D14` LV2 quit route; `D15` fail-soft; `D16` tuning deltas stay in Mu Tune; `D18`/`D19`/`D20`/`D21`/`D30`/`D32` counterpart-memory rulings (the compromises inside are registered T-15); `D22` GM per-call budgets; `D23`–`D28` press voice/form rules; `D33`/`D101` Tier T scope; `D35` 17-path overwrite allow-list; `D36` sanctioned reseed sha re-record; `D37` named voice likeness private build; `D38` EA offline mode; `D39` depth 6; `D40` baseline lineage; `D42` decision numbering; `D44` PC-2 shadow DB; `D45` accept 2.2 as shipped; `D46` Tier T floor 0.32; `D47`/`D48` league-run pause/release (the underlying partial-port compromise is T-28); `D100` PC-2 placement; `D102` maintain mods in-house; `D3` GLM "for now" is JR's call but the quality tradeoff it accepted is T-01/T-02.

---

## 5. Superseded and obsolete tradeoffs (do not revisit)

- **T-12** record-book one-directional workaround — superseded by D2.
- **T-07** Gemini decision models parked — no dependency; only if they return.
- **T-21** `--direct-exe` not preferred — corrected attribution (bad mod, not route); MMC route stands.
- **T-24** pilot audit deferred tail — 8 closed, 3 partial, remaining named; historical process record.
- **T-47** `Mu Base` guard invented rule — replaced by versioned install (`6e369cc4`); close audit leftovers.
- **T-19** SDXL identity-vs-scene limit — superseded locally by FLUX.2-klein-4B (adoption still open).
- **T-42/T-43/T-44** are not obsolete: the 2026-11 pin was superseded in practice by the Dec 7 portrait spike and the M-5101 reassessment; that is why they sit on the revisit list.
- **T-45** Gemini 3.8 TTS for the named cast — superseded/retired 2026-12-16 (D49, Q4 = A): the Gemini Developer API is retired and `tools/voice_cast/` with its tests was deleted; local Kokoro remains the future local voice route.

---

## 6. Ranked "revisit now" shortlist

Ranked by expected value now, specifically where the original constraint was model capability, tokens/context/quota, or deferred effort that more freedom/better models can now afford. (Operational items that are cheap but not model-capability driven follow at the end.)

1. **T-01 — Short-call writing quality: GLM "for now" and the four unread sites.** Biggest cross-cutting quality lever (Agent Wire, press, inbox, memories, scouting, GM lines). The original deal was allowance-driven and a blind read is owed; run the §9 per-archetype prompt pass and a blind read on current/better Go/local models (GLM, DeepSeek, Muse; the Gemini Developer API was retired 2026-12-16, D49). More tokens/quota now exists to route by measured quality instead of one default. *Effort: low; impact: high.*
2. **T-20 + T-05 — Agentic/VLM pilot instead of OCR/catalog heuristics + rejected 7B.** A 2026-11 7B VLM (49% kind / 17% selected) is not a test of Dec-2026 models; the repo has 2,467 labelled frames and active M-5103/M-5105 research. Keep the guards, let a VLM propose screens and fine-tune a small local model; the 63% completion baseline has large headroom. *Effort: medium; impact: high (PC time, fewer stops).*
3. **T-22 — Save-first `advance` redesign.** **Built 2026-12-17** (`docs/done/PILOT_SAVE_FIRST_ADVANCE_PLAN.md`): press advance → quit → read the autosave header → decide → copy, with the explicit authoritative-file rule; the hub OCR week is evidence only on the advance path and the 262/285-stop right-save class has regression fixtures in `tests/test_madden_pilot_jobs.py`. Audit-c5 M-5468 PARTIAL (F1–F6) fixed same day by `fix-t22-savefirst`: confirmed-tile in-place guard, live header authority (dry-run-only fallback), fresh written stable judged bytes, TOCTOU copy check, advance-only `_copy_autosave` scope, real WEEK 19-shape fixtures. Audit-codex-5 M-5640 PARTIAL MED at `874da488` F1 fixed by `fix-t22-savefirst-2`: actual loaded identity preserved, zero keys/sims/copies on missing/mismatched tile proof or unreadable live named header including before draft-tab `Z` navigation, valid draft control retained.
4. **T-44 + T-43 + T-42 — Portraits and faces as canonical start approaches.** Three linked 2026-11 assumptions now due: portrait pipeline pinned post-2034 (spike passed Dec 7; M-5101 assessing now), aging models failed the bar with old SDXL/HRFAE and a cloud edit never tried, and Tier T is texture-only/tabled with an owed in-game floor. Better image/3D models and JR's renewed interest justify re-evaluating now. *Effort: medium; impact: high for canonical presentation.*
5. **T-13 + T-15 + T-14 — Groundedness of writing: invented quotes and the fuzzy/heuristic fact gate.** **T-13 gate built 2026-12-17** (`t13-groundedness`, M-5367): deterministic quote provenance (head-coach transcript-only hard; invented named/anonymous texture tagged), identity/team and explicit record value/holder/season checks merged into the fact gate with additive payload, rubric passes 4–6 and writer prompt; `T13_GROUNDEDNESS_AUDIT.md`; 196 targeted tests passed. One editor call stays open: invented quotes under real names in voiced media (recommendation (a): voice only evidence-backed/transcript quotes; `quote_manifest()` ready). T-15 D32 fuzzy week references and T-14 subject heuristic remain open. *Effort: remaining JR call only; impact: medium–high.*
6. **T-32 — Live prior pick curve (DONE pre-start 2026-12-16; scope fixed by M-5364 F1, recheck pending; remaining negative-value dump gap).** The live/fresh first-offseason decision is implemented: `fits_from_db` uses the stored prior curve whenever the fit has no eligible class with actual picks (`draft_season <= season`), so live stays on it after the S+1 draft class loads through the rest of that offseason, exactly like tuning; once an eligible class has actual picks it fits actual as before; tests pin it including a real-PG check. F4 staged reservation landed and recheck is CLOSED. Token late picks for negative-value veteran dumps remain out of scope per JR M-4679 (still never constructed). *Effort: done; remaining dump shape low.*
7. **T-36 — P5 measurement gaps (2 unmeasurable features, 6 untuneable, missing columns/data).** Canonical start is gated on V2/P5 readiness; `staff_moves` tree-edge column, `scout_directors`/`media_voters` shadow observability, hire-quality dataset and missing comparators are concrete. Better models/tools can build/annotate these; leaving them deferred keeps 6 features untunable. *Effort: medium; impact: high for gating.*
8. **T-40 — Franchise API user-offer scorer omits facility inputs.** **PARTIAL pending re-audit 2026-12-17** (`fix-t40-facility`, M-5506; audit M-5391): `t40-offer-score-parity` (M-5345) fixed re-sign/extension parity, and JR chose **option A** for FREE_AGENT — `_score` passes the eight `facility_grades` only (no `facility_score`), matching `plan_offers`/`market_needs`, keeping both for RESIGN/EXTENSION, with S_scheme neutral (no `scheme_fit`); no engine change or frozen-tuning change. Engine-builder parity tests, PG `team_context == fetch_teams` and the M-5391 all-A+/all-D- repro added. *Re-audit pending.*
9. **T-34 — Legacy name-keyed `db_handler` GREATEST upsert.** Still imported by old pipeline entry points; same-name teammates can silently merge stats. Verify dead or migrate/delete; low effort, real correctness risk. *Effort: low; impact: medium.*
10. **T-17 — Template fallbacks / inbox budget / press wait (revisited 2026-12-17, `9b862e0e`; M-5473 fixed).** `INBOX_LLM_BUDGET_S` has been 10.0 s since `dc961851` and is now `MU_INBOX_LLM_BUDGET_S`-configurable; press calls now wait up to `PRESS_LLM_TIMEOUT_S` 10.0 s (`MU_PRESS_LLM_TIMEOUT_S`) and fall back open without retry while provider exceptions still FAIL/retry; rejected inbox replies get one bounded retry (0.5 s minimum remaining); a budgeted GM line shares one monotonic deadline across its attempts (remainder only, 0.5 s retry floor, zero wait never unbounded, scoped to the line's model calls — optional player loops run earlier on the caller thread); malformed telemetry fields degrade safely and empty press hands record a `model_attempted: false` PICK event; every fallback emits `[fallback]` JSON with a `placeholder_opening` flag. Read-only shares: press 4/53 (7.5%), talks 12/12 LLM, rationales 6/6 TEMPLATE by design (`_stall`, no model), inbox 5/6 historical pre-raise. Residual is a JR model/copy call and live telemetry after a real week; no paid route added. *Effort: code done; residual low.*
11. **T-15 (D32) — Fuzzy week references in press memory.** Cheap dedicated evaluation: LLM/date resolution of "last week"/"the opener" callbacks should beat the false-reject tradeoff recorded in 2026-11; keep D20/D21/D30 safety rules. *Effort: low; impact: medium.*
12. **T-45 — Voice players layer and local TTS (Gemini TTS retired 2026-12-16, D49).** The historical hybrid Gemini/Kokoro solution was forced by the 200 stored voice cap / 1-year TTL / two-prebuilt-speaker cap and live-duplex custom-voice rejection; the paid Gemini TTS route and `tools/voice_cast/` are now retired. The player layer remains unsettled on local Kokoro (blends vs 217 library voices); decide any future local voice work separately. *Effort: low–medium; impact: medium.*
13. **T-37 + T-19 — Extraction re-reads and article art adoption.** T-37's Gemini re-read/vote path was retired with the Gemini Developer API (2026-12-16, D49); any future extraction work uses local/subscription vision. FLUX.2-klein-4B solved the old face-vs-scene limit and needs only the selection + vision/OCR banned-content gate trial. *Effort: low–medium; impact: medium.*
14. **T-23 — `pshd_0024` loosened year-mismatch stop.** **RESTORED/CLOSED 2026-12-17** (`t23-year-mismatch-safety`, M-5405; claim narrowed by `fix-t23-year`, M-5471): the live read proves the drawn year; on the ordinary OCR-week line the band's digits check OCR's week (a differing read leaves the header unproven, while a band that reads nothing beside an agreeing year refuses nothing), and the glued, carried and short/mangled `WEK` paths read the drawn week directly from the pixels (`WEK 18` over drawn 12 reads 12 and refuses 18); the proved-tile two-digit settlement prohibition is separate and a two-digit disagreement is never settled. Unreadable pixel year is unproven; `pshd_0024` stops a 2026/8 save, the 103-frame class still loads its 2026 save. Synthetic 103-frame/true-mismatch tests and the WEK fixture in `tests/test_madden_pilot_lv_fixes.py` cover 12 proved and 12 unproved tile calls; T-22 save-first authority and the explicit `head` reread receipt kept. *Historical entry only.*

Also cheap and worth doing now, not model-capability-driven: **T-09** render switch is prepared (verified on a copy; flip `.env` to `render`, restart the daemon via `tmux kill-window -t mu:coord` then `tools/coord_daemon.sh --window`, restart every `mcp-stdio` server, and clear exported mode variables once legacy listeners cycle out; safe `reconcile --apply` done and `cat >>` guidance dropped); **T-11** keep backup of git-ignored archive; **T-39** schedule prune of `OBSOLETE_FRESH_SAVE` code; **T-46** finish or narrow presentation stack claims; **T-41** finish the RESIGN 80-man fix before start; **T-38** put manual `nfl_history init` on the canonical-start checklist.

---

## 7. Closing note

This register is evidence-based from the local conversation surfaces on 2026-12-16; it deliberately makes no code or spec changes. The two clearest patterns in the history are: (1) many model tradeoffs were *information* tradeoffs (unknown save fields, missing real-NFL datasets, unread quality sites, unmeasured floors) that newer models/measurements can now afford to close; and (2) almost every deferred item survived with a clear named trigger — the worth of re-reading them now is not that the old choices were wrong, but that the constraints (small local VLMs, quota-driven defaults, 2026-11 image/audio models, short evidence windows) have moved.
