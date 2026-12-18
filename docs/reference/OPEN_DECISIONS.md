# Open decisions — only JR can make these

**Written 2026-11-12 by `deepseek-v4.1-flash (decide-e)`. Briefs only: nothing built, merged, or applied.**
Thirty-two calls across the decision blocks; each is recorded **DECIDED <date> — "your words"** as it is answered.
D1–D9 are the original nine from the brief; D10–D17 are the pilot, `mod_check`, league-office, P4-07 and
newsroom-timing decisions; D18–D22 are the counterpart-memory block; D23–D25 the voice-opener block; D26–D28 the
voice-register block; D29–D32 the P8-12 §6, counterpart-memory F-4, regional-accent and press-facts INF-1 calls.
When you answer one on the board, this file is edited to say **DECIDED <date> — "your words"**.

**Number blocks (JR, 2026-11-20, D42).** **PC-1 writes `D1–D99`; PC-2 owns `D100–D199`.** Two boxes were picking the same
"next" number, and a decision renumbered after the fact breaks every citation of it, so the blocks are disjoint and a session
takes the next free number **inside its own block**. Allocate it with `python3 -m tools.agent_board_post --append-decisions`, which is
atomic; `--decision` alone only **peeks** and reserves nothing. One reassignment happened when the rule was made: PC-2's first
decision (signed `D41` on its branch) became **D100**.

**Status after JR's answers (2026-11-13/14/16): all thirty-three decided (D1–D33).** D29–D33 add the P8-12 §6
questions, the counterpart-memory F-4 off-the-record question, the regional-accent PoC and press-facts INF-1. The full
decision-by-decision record is in the sections below; a rolling status line sits at the foot of the file. The two new-work proposals
(special interview types beyond post-game, and the newsroom article-type art audit) are open for **planning**, not
decisions — both are on the board at M-1554 for orchestrator-3 to spawn up to Hydrogen `/propose` sessions.

---

### D1 · Merge branch `p3-decision-fit`?
**DECIDED 2026-11-12 — "Okay fix the merge" (JR).** Merged into `main` as **`68f58943`** with the combined
resolution option (a): main's R9/R8/P3-04a attribution kept, the branch's "P3-06a done" and "corrected-engine
re-run open" added, main's P3-08 row kept beside the branch's P3-06a/P3-07 rows. `tests/test_decision_compare.py`
gave 42 passed / 20 skipped at the merge (the Postgres cases need a database). The branch is not deleted; the
checklist's stale P5-01a and visual-mod-check lines were corrected in the same pass. **Resolved by
`deepseek-v4.1-flash (orchestrator)` on JR's word — not by an agent acting alone.**
**Question.** `git merge p3-decision-fit` (`6ea814fc`) conflicts on two lines of `docs/CLOSE_OUT_CHECKLIST.md`;
do we merge it with the mechanical resolution both sessions described?

**Options.** (a) Merge with the combined resolution: keep main's R9/R8/P3-04a attribution, add the branch's
"P3-06a done (247 entrants, ≥224 drafted)" and "corrected-engine re-run open", and take main's P3-08 row beside
the branch's P3-06a/P3-07 rows. (b) Hold it. (c) "Take theirs" — **unsafe**: the branch predates today's P3-08,
P7-00e and P8-12 commits and would silently revert them (M-0852).

**Unblocks.** P3-06a ☑, P3-07's F4/F5 tests, the P3-02 row's true state; the whole P3 lane stops being a branch.
**Evidence.** M-0844 (conflict list), M-0850 (exact resolution + branch contents `d6f451ee`/`d0330764`),
`docs/CLOSE_OUT_CHECKLIST.md:17-23`, `:235`, `:248-249`.
**Recommend.** (a) — it is a two-hunk paste, and nothing else can tick P3-06a without it.
**Done 2026-11-12** (see the DECIDED note above): `68f58943`.

---

### D2 · P8-04 F1 — is the record book or the season line authoritative?
**DECIDED 2026-11-12 — "The season line always owns the record." (JR).** Option (a): where a recorded season
line disagrees with a `BOOK` row, the **recorded line wins**, and the rule is applied in **one shared place** so
every surface agrees — `get_record_book`, `find_records_broken_in_week` (swarm slate + `press_facts`),
`server/history_api.py` (`#records`) and `records_engine --apply`. Spec §2.9's "the record book is the authority
for its seasons" is replaced by this rule.

**What a builder must undo and do.** `8fbac3e3` made the reconcile **one-directional** (a recorded line may only
make a mark worse) to fix Davis without this decision. That is now wrong: the reconcile becomes **bidirectional**
again, and the `kept_book_result` branch goes. The narrow fix is *not* enough — three surfaces still read BOOK, so
the same awkward case (Crawford: book 67, recorded 71, new 69) would be "ranks" in the tool and "broke" on
`#records` and in a press fact. One helper, called by all four.
**Evidence.** `data/audit_reports/audit-p8-dossier/p8-04-recheck.md` §D3/F1; `newsroom/db_tools.py`
(`reconcile_record_events`, `get_record_book`), `newsroom/swarm_dispatcher.py:446/2403`,
`newsroom/press_facts.py:507`, `server/history_api.py`, `engines/records_engine.py:14` and its `evaluate`;
`PROJECT_SPEC.md:1044` (§2.9).
**First step.** A builder extracts the reconcile into one helper with a BOOK-vs-recorded policy parameter set to
"recorded wins", calls it from the four surfaces, and adds the fake-cursor test the audit asked for (BOOK 67 /
recorded 71 / new 69 → "ranks", and the same answer from the top-10 and `records_set_this_season` sections).
**Reverses by** flipping the parameter; keep the helper either way.

---

### D3 · P8-06b — which model writes the decision call sites?
**DECIDED 2026-11-13 — JR moved every site to GLM "for now": "Let's move everything to GLM for now."** The four short-call sites (`INBOX_MODEL`, `PRESS_MODEL`, `SOCIAL_MODEL`, `AGENT_MEMORY_MODEL`) default to `glm-5.3-flash` on OpenCode Go; the article default already is. This is an **allowance** decision, not a quality one — `GLM_UNIFICATION_MEASUREMENTS.md` §1/§8 still shows Agent Wire losing on GLM (Gemini 46 / GLM 35) and the three unread sites unread, so the quality re-read and the prompt pass in §9 remain owed. A Go-allowance fallback to `gemini-3.8-flash` kept the pipeline alive during the 2026-11-13 two-day Go quota outage; the swap was logged and priced as Gemini — **that automatic fallback is removed, below.**

**Amended 2026-11-29 — JR removed Gemini 3.8 Flash as an automatic fallback** (board M-2949/M-2950, folded into `builder-press-p817`). A provider error now raises to the caller instead of being answered by Gemini:
- `engines/llm_provider.py`: the Go weekly/monthly allowance handled in `generate_text` no longer switches provider; `go_allowance_error` survives only so `media_guard` can stop retrying a call that cannot succeed.
- `engines/llm_provider.py`: an Ollama connection error or timeout in `generate_text` and in `ProviderText.__call__` re-raises instead of building a Gemini client.
- `newsroom/social_writer.py`: `write_post` re-raises `OLLAMA_FALLBACK_EXCEPTIONS` instead of calling itself on Gemini (the in-flight rewrite still keeps its first post on an Ollama failure).

**Historical note (2026-11-29 wording, before the 2026-12-16 retirement in D49):** at that time an explicit route still worked — `provider="gemini"`, `LLM_PROVIDER_<SITE>=gemini`, or a `gemini-*` model id built the Gemini client on the Gemini model. **Amended 2026-12-16 (D49, Q1/Q8 = A):** the explicit Gemini route is retired; no `gemini` provider/env/prefix or `gemini-*` model id is accepted now (each raises a clear `ValueError`), and the default provider is Go (`glm-5.3-flash`) with local Ollama explicit and no automatic fallback. The `allow_fallback` and `fallback_model` keyword arguments stay on the public signatures for caller compatibility and are **no-ops**. The sites' own failure behaviour is unchanged (a GM short call's template, Agent Wire's `[NOT SAVED]` error, a presser's FALLBACK turn, the inbox template), so a spent Go allowance degrades the week's writing instead of buying Gemini with it. The 2026-11-29 reason is cost and control: the press retime (P8-17/P8-20) is shrinking the 51k-token presser prompts, and a silent paid swap would hide exactly that kind of blow-up.

**Prior record (2026-11-12, superseded by the line above): DECIDED 2026-11-12 — deferred by JR, not open.** The recorded ruling (`CLOSE_OUT_CHECKLIST.md` P8-06b):
"**Decision deferred by JR (2026-11-12):** improve the writing and prompting first and re-read, because passing
`gemini-3.8-flash` is not the bar he wants — he does not rate 3.8 Flash as a voice benchmark either." Every site
stays on Gemini until then; nothing is flipped.
**What reopens it.** The per-archetype prompt pass (`GLM_UNIFICATION_MEASUREMENTS.md` §9.1), then the same blind
read; the three unread sites (a memory block, 10 scouting reports, the `llm_compare` GM tasks) and the inbox p95
with Madden open are measurements to collect on the way, not decisions.
**Unblocks once decided.** P8-06b ☑ and P8-06's per-job routing table; ~$45/mo of Gemini cash calls.
**Evidence.** `docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` §1, §2 (p95 3.06 s vs 4.0), §8 (Agent Wire Gemini
46 / GLM 35 / Muse 39; inbox 5–4 GLM, a wash), §9 (what would change it); checklist P8-06b row.
**If it reopens, my line is still (c)** — no site has a read that beats Gemini, so a switch buys allowance, not
writing. **First step then:** one dry press conference + your blind read (≈$0.01, no code, no defaults).

---

### D4 · Fact-gate migration line-11 comment
**DECIDED 2026-11-12 — "Correct the comment as well." (JR).** Option (b): the line-11 comment is corrected even
though the file is applied.

**What it costs, so the edit is done safely.** `db/migrate.py:69-74` checksums every file: `status` reports
`drift` when an applied file's bytes changed (`:136-137`) and `apply` **raises** on a mismatch (`:180-181`). So a
comment edit needs three things in one commit: (1) the corrected comment; (2) `db/init_db.sql`'s ledger row
regenerated (`python3 -m db.migrate sync-init-db`, `db/init_db.sql:4309` holds the current
`9cbd17d5…59bb4`); (3) a checklist/spec note that every existing database will now show
`2027_02_30_fact_gate` as **one DRIFT row** in `db.migrate status`, by design — do not "fix" it with
`db.migrate baseline`, which would stamp genuinely missing migrations as applied.
**What the comment should say.** `skipped` = the gate deliberately did not judge it (mock run, `MU_NO_LLM=1`,
`FACT_GATE_ARTICLES=0`); the column's NULL = **not checked** (a row written before the migration). The spec
§7.3 sentence `fix-c-findings` corrected (`ec8cebec`) already has this wording — reuse it verbatim.
**Evidence.** `db/migrations/2027_02_30_fact_gate.sql:11`; `data/audit_reports/audit-fact-gate-2/report.md:61-64`
(N2) and `:74` (the sha check that kept it untouched); `db/migrate.py:69-74`, `:136-137`, `:180-181`;
`PROJECT_SPEC.md` §7.3.
**First step.** A docs-only commit: the comment, the regenerated ledger row, the drift note. No schema change, so
nothing re-runs.

---

### D5 · `--set-by` — require it?
**DECIDED 2026-11-12 — "Drop the literal chair fullback." (JR).** Read as *drop the literal `'JR'` fallback* —
option (c); the transcription garbled it, so correct me on the board if that is not what you meant.

**The change.** `personality/features.py`'s `_actor` keeps its chain — flag → `MU_SET_BY` → `MU_AGENT_MODEL` —
and loses only the final `or "JR"`. With no actor identifiable, a **`shadow`/`active`** write exits 2 with a
message naming the flag; `off` and read paths stay permissive, so a kill switch can never be blocked by a
missing name. Nothing is required that is not already exported on every spawn route (`b8a7170`), so the only
callers that change behaviour were hand-started bare `claude`/`gemini` sessions (the bare `gemini` CLI route was later retired 2026-12-16, D49/Q6).
**Evidence.** M-0722; `docs/reference/P5_01_SHADOW_GATE.md:335-339` (the 40 P5-01 rows that read `set_by = JR`);
`tools/spawn_agent.sh` exporting `MU_AGENT_MODEL` on every route; `personality/features.py:_actor`.
`audit-p5-01a`'s F1 LOW (no `schema_migrations` table → traceback) is a separate, still-open item.
**First step.** One builder edits `_actor` plus one test per branch (flag, env, model, none→exit 2 on shadow,
none→ok on off), and adds the P5-01a row note.

---

### D6 · P3-02 constants — is "wait for P5" still the call?
**DECIDED 2026-11-12 — yes, and it was already your call, not an open question.** The ruling is recorded in
`docs/reference/PROGRESSION_FIT_2026-11-12.md` §0 decision 1 ("No constant is applied… The constants question
belongs to the first shadow season's reports (P5-06), not to this fit") and in `docs/CLOSE_OUT_CHECKLIST.md:235`
("Nothing from either set is applied (JR 2026-11-12)"). The P3-02 row also records the still-open corrected-engine
re-run; that is a *measurement* owed, not a decision.
**What would reopen it.** Only a wish to revisit before P5-06, or the fit's tripwire: the development term reaching
+1.50 a year on the full roster (it is +1.00 now; the sample's line was +1.50).
**The numbers, for the record.** 0.9603→0.9184 (sample) and 0.9337→0.8927 (full roster); `AGE_BAND_OFFSET[0]`
survives 4 of 5 seeds with one direction dissent — which is why "no change" is the defensible freeze.
**Evidence.** `docs/reference/PROGRESSION_FIT_2026-11-12.md` §0 and §2; `docs/CLOSE_OUT_CHECKLIST.md:235`; P5-06
row `:367`.
**First step.** None. Do not mark this open again unless the tripwire trips.

---

### D7 · P3-06a — is the drafted cohort the A1 gate population?
**DECIDED 2026-11-12 — an explicit call: the drafted cohort, with all-comers 4.36 as the reported floor**
("write it as an explicit call", JR). Mu produces ~247 entrants a season (≥224 drafted, ≤20 undrafted, 92%
drafted; roster bound 7.57 seasons against 1,869 slots), so the drafted cohort is the gate population and the
all-comers mean is reported, never gated. Recorded in `TUNING_ACCEPTANCE_THRESHOLDS.md` §0.2/§2 A1/§7 decision 2
and the P3-06a row, which went ☑ with the D1 merge (`68f58943`, carrying `d0330764`).
**What it unblocks.** The A1 career-length gate is final: median 5–6 by group, ±1 (±1.5 QB/K/P), measured on
players with `draft_round BETWEEN 1 AND 7`; P3-03's comparison uses the same population.
**Evidence.** `docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md:52`, `:70-71`, `:111-112`, `:308-310`; M-0850
(the measurement); checklist `:248`, `:271`.
**Revisit only if** Mu's own inflow shifts the drafted share materially below ~90% in a shadow season.

---

### D8 · P8-13 pack-vs-static, and P8-15 portraits
**P8-13 — SETTLED, and my brief was stale. Corrected 2026-11-12 on JR's word: "a lot of the work has been done
and is being done by Codex. The dynamic presentation mod is actually nearly wrapped up."** I had built this
section from the checklist row and `docs/_archive/DYNAMIC_PRESENTATION_MOD_PLAN.md`; the live state is in
**`docs/in_progress/DYNAMIC_PRESENTATION_HANDOFF.md`** (Codex, 2026-11-10/11) and
`docs/in_progress/DYNAMIC_PRESENTATION_RESEARCH.md`, and the checklist's "decide pack-vs-static" line is itself
stale. What that work shows:

- **The decision is already made and proved:** one static `.fbmod` switching in-process from native Madden
  context. **v0.5.1 passed same-stadium AFC → NFC → AFC with no reload** (`RESEARCH.md:299`, `:309`, `:553`), and
  v0.36/v0.37 played the CBS/FOX matchup and replay-out movies in one session (`HANDOFF.md` verified table).
  Native selection is the accepted route; "no manifest consumer is required for the accepted deterministic rule"
  (v0.5.1 receipt). No runtime bridge.
- **What is actually left** (`HANDOFF.md` "Remaining work"): night halftime recovery and trace; source
  reconciliation (CBS ticker, postseason corners/fonts, banner/QB panels, team ID, touchdown media,
  timeout/two-minute flows); team logos and broadcast music scoping (shared global slots, per-game ownership
  undecided); then **consolidating the three research mods into one `.fbmod`**, removing the v0.42/v0.43 diagnostic
  markers, and running the same-session Franchise matrix on the combined export.
- **What it explicitly does not establish:** a production replacement for `pipeline/mod_packs.py`, and it says
  nothing about crowd density or ball/BCA. So packs stay for those three; the broadcast mod is the static half.
- **Builds on disk:** `data/mod_builds/halftime_{route,outro}_marker/` (v0.42, v0.43 — diagnostics, to be removed
  before the release), the three research probes, and `verify_output/dynamic_presentation/` (r4–r5 assets).
  Receipts and hashes are in each `TEST.md`/`install_receipt.json`.

**So there is no pack-vs-static call for you to make.** The one genuine open item is P8-13's *production cut-over*:
after consolidation, whether to replace `mod_packs.py`'s broadcast routing with the single mod (keeping packs for
crowd/ball/BCA) — that is a plan question for Codex, not a decision for you.

**P8-15 — DECIDED 2026-11-12: "pin the portraits to post to 2034" (JR).** Explicit, and it supersedes the undated
2026-11-03 deferral (`V2_MASTER_PLAN.md:340`). No portrait *pipeline* work before 2034. `headshots/portrait_converter/`
stays as built, and `PLYR_PORTRAIT` stays unwritten. The P8-15 row should read "post-2034" instead of "decide
do-now or post-2034".

**P8-15 spike — DECIDED 2026-11-13 (option (a)), JR: "Question 1 A. For Q2 and Q3 we'll hold off on that because
we were having issues with aging player."** The **one-portrait spike runs now** as a one-off proof — MFT
custom-portrait import first, MMC texture replace as the fallback, one player, checked on **Madden's own** player
card/roster/presentation — while the portrait **pipeline** (aging, converter, league-wide install) stays
post-2034. This supersedes `OPEN_DECISIONS.md:176-178` as written before (it said "the one-portrait spike is not
scheduled"), `docs/CLOSE_OUT_CHECKLIST.md:509` ("the spike waits until after the 2034 takeover") and
`PROJECT_SPEC.md:852` (no scheduled spike); those three owners correct their lines. **Q2 (band edges vs smooth
aging) and Q3 (do real veterans age) are HELD, not answered** — JR: aging players was where the problems were,
so the design questions wait. **Needs for the spike:** a `Madden PC` claim, a scratch copy of a save, and JR at
the in-game check (`docs/reference/PORTRAIT_AGING_EXPLORATION.md:148-160`; audit-16 M1).

**P8-15 production pipeline — DECIDED 2026-12-16 (JR; supersedes the pending recommended-defaults paragraph immediately above).** JR answered `PORTRAIT_PIPELINE_PLAN` Q1–Q8 on 2026-12-16: **Q1 yes** — activate the production portrait pipeline now (the 2026-11-12 post-2034 pin is superseded for this pipeline; aging bands Q2/Q3 of D8 stay held per Q8); **Q2** — the portrait pack is generated only when **all** portrait work is finished, then Mu tells JR it is done and he approves its installation; no pack build/install until then, and every `Mu Base` install needs JR's approval; **Q3 yes** — if the first real class import does not set `PLYR_PORTRAIT` correctly, use the guarded `expect`-guard queue and a `CAREER-TUNE-*` clone proof first, preferring replace-in-slot if the import sets a stable ID; **Q4 expanded** — portraits are regenerated **every season**: jersey swaps, continuity-aware hair/facial-hair swaps, jewelry additions gated by position/overall/popularity/personality, then the canonical age-up policy; base headshots from the CFB saves already discussed; generation is local ComfyUI preferred, else Antigravity subscription with Nano Banana 3 (no paid API tokens); a per-season Madden restart to load that season's pack is acceptable; design a year-keyed headshot storage structure; **Q5 pending JR's visual choice** — show both framing options (vanilla framing vs. smaller framing) via the separate `portrait-wave0-pc` comparison sheet; keep `legacy` as install default and refuse explicit `madden_portrait` while unmeasured; **Q6 local only** — real people's ESPN photos never enter a released `.fbmod`; **Q7 real-player slots only** — retired real-player slots, never shared generic slots; **Q8 answered already** — D8 aging Q2/Q3 stay held. The Q4 seasonal design is `docs/done/SEASONAL_PORTRAIT_PLAN.md` (proposal, awaiting JR approval; no pack build/install). The earlier recommended-defaults paragraph above is kept as the historical pending record and is no longer pending.

**SEASONAL_PORTRAIT_PLAN answers — DECIDED 2026-12-16 (JR, board M-5269; recorded in `docs/done/SEASONAL_PORTRAIT_PLAN.md` §8 and design sections).** The remaining `SEASONAL_PORTRAIT_PLAN` §8 answers:
- **Q-Base + Q-Comfy:** **no CFB-save appearance seeding.** Base headshots are generated with the recent Headshot generator session approach — prompt profiles + `tools/headshot_batch_codex.py` using the **Codex subscription image tool** (`gpt-image-2.5-sunburst`; no paid API keys/tokens), RGBA PNG outputs/manifests and picker review. CFB 27 draft classes supply the players; their base headshots can be generated ahead of the canonical Madden franchise or while it sims through 2033. Primary backend = Codex subscription image tool for now; Antigravity + Nano Banana 3 subscription fallback; local ComfyUI optional later (not primary). Canonical cast uses its approved appearance sheets.
- **Q-Pop:** regenerate **every season for every player** — JR: "Regenerate every season for everyone this is my local project." Local personal project; the Q6 real-photo/local-only constraint still stands for any shared/released `.fbmod`.
- **Q-Jewelry:** silver is in the **same tier as gold** — material is not a tier. Tiers are by **size/complexity/quality** (basic chain → specced-out custom piece, Johnny Dang style in plain description only, no brand names in data). Gate jewelry **primarily by player personality**; position/overall/popularity remain secondary caps/weights, not the main gate.
- **Q-Age:** only **ONE age-up** is needed, around the **early 30s** for now (single configurable transition ~age 30–32, not 22/30 bands); canonical cast uses its approved `30s` sheet; D8 experimental aging bands stay held.
- **Q5:** the framing difference comes from the reference images' jersey proportions. Decision: **use the base heads and try swapping them onto the donor images from the original approach** (head-only splice onto donor jersey plates/collar aperture, plate bit-exact — `PORTRAIT_AGING_EXPLORATION.md` Route B / `data/headshots/donors` / passes) rather than choosing a rescale framing constant; `legacy` remains the install default and explicit `madden_portrait` stays refused until implemented and measured.
- **Q2 gate:** confirmed — no portrait pack build/install until ALL portrait work is done and JR approves installation; every `Mu Base` install needs JR's word.
- **Q-Pop amendment — eligibility gate — DECIDED 2026-12-16 (JR, board M-5292; corrected M-5304):** the seasonal pipeline no longer refreshes every player. Configurable defaults: **`eligible_statuses = ["Signed"]` only** (FreeAgent/PracticeSquad/Draft are never regenerated), **`min_overall = 75`** (configurable; `null` disables), and **NO opponent-schedule/team filter by default** (`opponent_schedule_filter = False`). JR's correction M-5304: he had forgotten Mu itself (the web UI/static player pages) is a headshot surface for all players, not only the Madden pack; the optional team/schedule filter stays configurable off (with user team + opponents when enabled and an all-teams fallback when no user team/schedule exists). N-10 real 2026 capture fixture counts after audit-c5 recheck (checked-in status+overall fixture derived from `FATWINDOW3/snapshot.json`): 3,238 players total; 1,552 Signed; default gate eligible 562; signed sweep ≥70 953 / ≥72 789 / ≥75 562 / ≥78 408 / ≥80 321; Expiring 870 (266 ≥75) excluded by the Signed-only default pending JR's N-8 answer; in-season seed snapshot 2,091 Signed / 778 ≥75. Ineligible rows are recorded in `plan.json` with gate reasons but never rendered/generated/carried forward (N-9 carry-forward of an earlier approved year for an ineligible player is pending JR); base/draft-class generation scope stays JR-pending. Recorded in `docs/done/SEASONAL_PORTRAIT_PLAN.md` §2.1/§8.
- **Q-Comfy amendment — per-pass backend routing — DECIDED 2026-12-16 (JR, board M-5300):** the Codex subscription image tool (`gpt-image-2.5-sunburst`) is needed **ONLY for initial BASE headshot generation** (creative base creation / CFB draft-class bases ahead of time). All seasonal **EDIT** passes (`jersey`/base splice, `hair`, `facial_hair`, `jewelry`, `age_up`) default to **local ComfyUI primary → Antigravity subscription fallback only if local is unavailable/fails**, never Sunburst quota and never a paid API. Per-pass `route_policy` config defaults: base -> `["codex", "antigravity"]`; every edit kind -> `["comfyui", "antigravity"]`; explicit non-codex `--route`/`--backend`/`--route-order`/`route_policy` remain backcompat options; any edit pass naming codex is refused (N-7/M-5319). Local ComfyUI edit quality/identity preservation is unproven and is validated by a small PC/ComfyUI spike in U6 with Antigravity as fallback until proven. U6 (M-5281): no synthetic sample season — the sample run is one canonical 2026–2033 season when the franchise starts plus one jersey-swap flow test during a season. Recorded in `docs/done/SEASONAL_PORTRAIT_PLAN.md` §2.6/§5/§8.
- **Late tuning (M-5319) — DECIDED 2026-12-16/17 (JR, board M-5319; implemented in PLAN_VERSION `season-portrait-policy-v3`):** (1) persistent per-season backlog/priority queue in `plan.json` (`backlog.queue`/tiers: tier 1 `required` = Signed + overall>=75 default-gate due edits (jersey/age_up), tier 2 `optional_style` = gate-eligible style-only edits (hair/facial_hair/jewelry), tier 3 `extra_eligible` = gate-eligible unchanged/extra players) plus runner `--limit`/`--time-budget` deferral persisted in `seasons/<YYYY>/backlog.json` with clean resume/no rework; default gate unchanged (Signed, min_overall 75, no opponent filter); (2) realistic NFL media-day jewelry rarity: `P_JEWELRY_REROLL=0.04`, `P_JEWELRY_SKIP=0.70`, most/average players wear none, tiers 1–2 rare, tier 3 only exceptional personality (`jewelry_tier3_min_swagger=0.75`), personality still primary gate; (3) hair cooldown max once every 3 seasons (`HAIR_MIN_SEASONS_BETWEEN_CHANGES=3`) and lower `P_HAIR_CHANGE=0.06`; facial hair conservative (`P_FACIAL_HAIR=0.06`, `FACIAL_HAIR_MIN_SEASONS_BETWEEN_CHANGES=2`, no yearly reroll); most repaints are jersey swaps; (4) skill-position style gate default `STYLE_GATE_POSITIONS` = QB/HB/FB/RB/WR/TE, CB/NB/FS/SS/S, LB/MIKE/WILL/SAM/MLB/LOLB/ROLB, EDGE/DE/LE/RE/DT/NT (Madden save front-seven strings LE/RE→EDGE, MLB/LOLB/ROLB→LB mapped by M-5332 F-B; front-seven scope pending JQ-1); OL C/G/T/OT/OG/IOL/LG/RG/LT/RT and K/P/LS hold current style (no hair/facial/jewelry edits); team-change jersey splice still applies to anyone whose team/jersey changed and age-up stays per plan; (5) per-player seed/style overrides keyed by player_key or pgid via config `player_overrides` and CLI `--player-overrides`/`--seed-override`, deterministic and tested. Recorded in `docs/done/SEASONAL_PORTRAIT_PLAN.md` §2.3/§2.4/§2.7/§8.
- **Audit-c5 recheck non-design fixes + pending design questions — 2026-12-17 (M-5318/M-5320; second recheck M-5332/M-5486):** fixed N-7 (`run_season` refuses stale `plan_version`/`config_hash`, missing `route_policy`/`eligibility_config`, run `--config` gate differences; re-evaluates eligibility at runtime; edit passes can never reach codex), N-1 (`AZ` → `ARI` and other team aliases in donor lookup), N-2 (canonical 30s sheet staged as RGBA PNG and passed as Image 1; missing sheet blocks `canonical_sheet_missing`), N-4 (`LOCAL_ONLY` marker written before DDS/CSV files; pack builder also checks install receipt and per-row season manifests), N-5 (donor team string `^[A-Z]{2,3}$` + resolved path inside donor dir), N-6 (retry after a crashed replace records old manifest sha + `recovered_partial_replace`, no mismatched archive image), N-10 (checked-in real-data capture fixture drives the counts test), N-11 (codex-first stale text fixed). **M-5332 F-A/F-B/F-C/F-D + NITs fixed:** `--limit`/`--time-budget` charge only rows about to generate (repeated `--limit 2` runs process 2/2/1 with 5 backend calls and empty `deferred`; approved/unchanged/resume rows never consume a slot; injectable `clock` kwarg for non-zero budget tests); `POSITION_GROUP_MAP` maps Madden `LE/RE` → `EDGE` and `MLB/LOLB/ROLB` → `LB` and `STYLE_GATE_POSITIONS` names the raw save strings; hand-edited non-edit pass kinds (e.g. `base`) block `invalid_pass_kind` and codex is banned for every kind in the runner; override facial/jewelry values are validated strictly (facial vocabulary/aliases, jewelry rendered vocabulary, no brand tokens; invalid raises `ValueError` naming `player_overrides[<key>]`); run checks the canonical sheet's sha against plan (`canonical_sheet_sha_mismatch`) and the stored `context_hash`/`plan_hash` (`context_hash_mismatch`/`plan_hash_mismatch`; plan refreshes `context_hash` over the enriched record). **Open design questions sent to JR — pending, not guessed (M-5423 lists them waiting on JR):** N-3 (age_up starts from base, discarding this season's jersey/hair edits), N-8 (Madden `Expiring` status excluded: 870 in off-season / 266 ≥75; which snapshot stage the plan reads), N-9 (ineligible player with an earlier approved year gets no season row; whether to carry forward his last approved image), canonical principals below 75 skip their 30s sheet that season, Q5 (deterministic bit-exact donor-plate splice/plate post-check), and JQ-1 front-seven style edits (current default includes them consistently), JQ-2 carry-forward/unchanged rows counting toward `--limit` (current F-A fix: no), JQ-3 tier-3 jewelry reachability (current defaults unchanged), JQ-4 whether explicit overrides may break the canonical hair lock/texture rule (current behavior unchanged). Current behavior stays as documented until JR answers.
- **Q-Restart — DECIDED 2026-12-16 (JR, board M-5274): ACCEPT the per-season portrait pack + full Madden restart (same-slot Route B)** — JR: "Honestly thinking about it thats totally fine, thats infrequent enough"; no hot-swap or preloaded-slot PC experiment needed (the `PORTRAIT_HOTSWAP_RESEARCH.md` §4 briefs stay optional notes). Research in `docs/reference/PORTRAIT_HOTSWAP_RESEARCH.md`. Dynamic presentation's no-restart is native context selection among pre-existing assets inside one static pack loaded at startup, **not** runtime texture/file hot-swapping. **Pre-Experiment-A record (kept as history):** at the time this said true portrait hot-swap (replace applied ModData/texture or `.fbmod` while Madden runs) was unproven/unsupported; loaded franchise ignores external save edits until exit to Franchise List + reload (no full restart). Preloading all seasonal variants into unused portrait slots **cannot fit** everyone-every-season: 5,364 positive library IDs (5,365 incl. `plpo_Blank`), 1,111 generic/shared forbidden (Q7), 76 blocked, 1 coach-block collision → 4,177 usable named IDs; only ≈1.3–1.45k free usable on the 2026 save (1,454 free usable / 1,341 allocator-eligible on local `CAREER-MU2026` capture) vs ≈3,000+ unique players per season; 2 seasons ≈6.1–6.7k IDs > whole library; retired-slot recycling frees only hundreds/year; new IDs unsupported (R4). Alternating A/B slots + `PLYR_PORTRAIT` save edit + Franchise List reload can cover only a capped subset (~670 players × 2 seasons) and does not eliminate the per-season pack + restart for everyone else. **Decision (JR, 2026-12-16, M-5274):** keep the per-season pack + full Madden restart (same-slot Route B) for Q-Pop; hot-swap/preloaded-slot PC experiments are not needed. Q-Restart is answered (see bullet above). **Record corrected 2026-12-17 after Experiment A (below):** the "unproven/unsupported" wording was the pre-test expectation.
- **Q-Restart record correction — Experiment A measured 2026-12-17 (PC-1, build 3495249, `resume-intro-probe`, commit `8d8afca6`; recorded in `PORTRAIT_HOTSWAP_RESEARCH.md` §4.1 Result; decision unchanged):** a metadata-identical **same-size** applied payload swapped on disk while Madden ran did **not** show on the card after away/back (boundary i), **did** show after opening another player's card and returning (boundary ii), reproduced forward twice and reverse once, and persisted through boundary iii (exit to Franchise List + tile reload) and boundary iv (full restart). A **mismatched-size** payload rendered the generic team-logo fallback. Working conditions: **identical size class** and **card re-open** as the trigger; mechanism is a **size-consistent applied-record replacement**. Caveat: **one observed slot (`plpo_CokerJalen`/`10036`) on one build**, **no automation was added**, and it stays an unsupported, build-fragile ModData file-patching result for research only — not a production mechanism and not how the dynamic presentation mod works. The per-season pack + full restart decision for Q-Pop stands; the slot-space limit is unchanged. Experiment B (preloaded A/B slot + `PLYR_PORTRAIT` save write + Franchise List tile reload in the same process, no restart) is written as a runnable brief in `PORTRAIT_HOTSWAP_RESEARCH.md` §4.2 and is **not yet run**; the three-way choice (today's pack+restart, A's in-session swap, B's preloaded slot) is summarised for JR in §5 without picking one.

---

### D9 · Sequencing — P4-01 or P5-02 first, and does P3-05 start?
**DECIDED IN PRACTICE 2026-11-12 — nothing is waiting on you here.** P4-01 runs first: `check-d` claimed the PC
and started it (M-0854 check-d), and the standing rule is **"P5-02 stays unassigned until P4-01's verdict"**
(M-0834, restated in `orchestrator-2`'s table). The order my brief recommended is the order now running, so the
only open part is whether you want P5-02 to jump the queue — say so and `check-d` hands the PC over.
**P3-05: no — answered by the code, not a choice.** P3-05 calibrates the retirement base rate against P3-03, and
P3-03 has no Mu-side numbers until a shadow season runs (`CLOSE_OUT_CHECKLIST.md:236`, `:238`;
`CLOSE_OUT_NEXT_STEP.md` §1 rejected P3-05 as "blocked: it needs P3-03, which needs a shadow season"). So
P3-08's close does **not** release P3-05, whatever the board table says; P3-05 starts after P5-02's season.
**Unblocks.** P4 (all of it), P5's per-feature loop, the "tuned league" checkpoint.
**Evidence.** checklist `:293` (P4-01), `:363` (P5-02), `:236` (P3-03 needs P5), `:238` (P3-05 needs P3-03);
`M-0854 (check-d)` for the live claim; `docs/reference/CLOSE_OUT_NEXT_STEP.md:66-80` and §2.1 (which rejected
P4-01 first on gating breadth — overruled by P4-01 being a ~20 min sim, not a season per feature).
**Risk to note.** N1 (`screens.py`) is measured clean but *unverified* until `audit-q1` rechecks it, so P4-01's
season is provisional until that verdict (`audit-queue`, M-0865).
**First step.** None from you; `check-d` is running it.

---

### D10 · P8-12 F6 — does `--timeout` cap the whole chain, and does the 120 s kickoff floor stand?
**DECIDED 2026-11-13 — "I said yes; voice transcription was bad." (JR), confirming the board record at M-1417.**
`--timeout` is **one deadline for the whole GAMEDAY → target chain**, and every wait takes only what is left of it
(`_chain_budget`); a spent budget is the same hand-back, never another wait's full allowance. **No semantics change
is needed — that is what is built.** The **120 s `KICKOFF_MIN_TIMEOUT` floor is unchanged** (M-1417: the measured
READY → kickoff intro is about 61 s, and `--to kickoff` below 120 s is refused before any look or key); nothing in
this answer loosens it, and nothing here asks for more slack.
**SUPERSEDED FOR `--to kickoff` by D29 Q3 (`88922802`) — read that entry with this one.** `--timeout` now caps the
**pre-READY** stretch (GAMEDAY → `GAME_PREGAME_READY` plus the READY confirm), with a 10 s floor for both `--to`
targets, and the broadcast intro after READY gets its own fixed `BOOT_INTRO_TIMEOUT = 120` s (`KICKOFF_MIN_TIMEOUT`
stays only as a historical constant). The whole-chain sentence above still describes the waits before READY; reading
D10 alone gives the superseded rule.
**What is left is builder work, not a call:** F6-A (the 90 s GAMEDAY hop retry), F6-B (no press at or after the
deadline — audit-11 M-1441 F2 still PARTIAL), F6-C (the hand-back names the real screen).
**Evidence.** `tools/madden_pilot/jobs.py:169-174` (the measured intro and `BOOT_INTRO_TIMEOUT`), `:2226-2245`
(`_chain_budget`), `:2246-2262` (`_budget_stop`/`_chain_spent`), `:3272`/`:3276`
(`_KICKOFF_FALLBACK_SCREENS`/`_frame_color_stats`), `:3434-3435` and `:1220-1223` (the `--timeout` refusals); board
M-1376, M-1417, **M-1659** (L3: 87.27 s READY → kickoff — the figure is M-1659's, not M-1660's); audit-11 M-1441;
`88922802`.
**First step.** None. Do not reopen unless JR changes the floor or the intro allowance.

---

### D11 · LOW-C — may `--auto` reuse a run directory?
**DECIDED 2026-11-13 — "yes reuse anywhere." (JR, twice), confirming and widening board M-1416 §1.**
**Narrowed 2026-11-16 — JR chose option (a): `--auto` may reuse a run directory for the tuning loops
(`season_loop`, `supersim_loop`), which is what the code does (JR in chat, relayed by `orchestrator-4` in M-1769,
answering `audit-h` M-1767 MED-3; it supersedes the wider 2026-11-13 reading above).** The wider sentence this entry
used to carry — reuse with no refuse rule at all — is not what the 2026-11-16 answer says, and it contradicted the
evidence-protection line below and the code, which still refuses an occupied `--run-dir` on a `--auto` step run
(`tools/madden_pilot/__main__.py:706-730`, `_step_flag_refusal`).
**What stays exactly as it is (evidence protection, not the reuse rule):** a directory holding a real session
(`step_state.json`) or its `steps/` frames is refused; a directory holding only `handback.json`/`result.json` is not
treated as occupied.
**LOW-C is closed as not-a-defect — no code change.**
**Evidence.** `tools/madden_pilot/__main__.py:706-730`, `tools/madden_pilot/step_advance.py:1391`, `:1415`
(`_start_refusal`, `occupied_reason`); board
M-1396 Q1, M-1416 §1, M-1767 MED-3, M-1769.
**First step.** None — the code already matches; the wording is corrected here.

---

### D12 · `mod_check` — refuse a re-run into the same `--run-dir`?
**DECIDED 2026-11-13 — "I agree with your recommendation." (JR), confirming board M-1416 §2.**
Two layers, recorded precisely:
- **The mod-check pilot-driver job directory** (`watch-game/NN_<target>`, `tools/mod_check/runner.py:1418-1421`) is
  **refused** if it already holds a previous job's steps, and **no auto-suffix is picked** for the caller — it names
  the worn directory and tells the caller to pick a fresh `--run-dir`, the same way the pilot does (M-1416 §2, JR
  2026-11-13: "2) Yes refuse").
- **The outer `data/mod_checks/runs/<stamp>_<slug>/` folder is untouched by that rule**: every run still gets a
  fresh directory, and same-second allocations are suffixed numerically (`-2`, `-3`…), so two invocations never
  share steps. That is the layer that *may* auto-suffix; the evidence-protection refusal lives only on the inner
  job dir.
**Evidence.** `tools/mod_check/runner.py:411-420` (`_worn_job_dir`) and `:1418-1421` (the refusal that names the
worn dir), `:825-829` (`_run_allocation`, the `-2`/`-3` suffix) and `--reuse-launch`; board M-1396 Q2, M-1416 §2;
audit-11 M-1441 (mod_check refusal CLOSED).
**First step.** None — the code already matches.

---

### D13 · PROCEED WITHOUT PROGRESSION — keep auto-confirming?
**DECIDED 2026-11-13 — "yes it should autoconfirm." (JR), confirming board M-1413/M-1416 §3.**
The `PROGRESSION_WARNING` dialog — "Unable to connect to EA servers. You will not be able to earn progression
towards your objectives or cosmetic unlocks … **PROCEED WITHOUT PROGRESSION / CANCEL**" — is **auto-confirmed** on
every save class (`CAREER-MU*` and `CAREER-TUNE-*` alike). The dialog is **EA's offline-services notice, not Mu's
progression engine**, so it is always safe to press through; it never changes Mu's tuning.
**What the code does and must keep doing:** the screen is catalogued with **two** confirms, and the two play
different parts. `PROCEED WITHOUT PROGRESSION` is the only **confirm** a load or a step suggestion makes — it is what
`jobs._load_franchise` presses after the tile's Space and what the stepped engine names
(`tools/madden_pilot/jobs.py:1954-1957`, `tools/madden_pilot/step_advance.py:867-869`, `:1849-1851`). `CANCEL` is the
**back-out only**: it is the catalogued exit that returns to `CURRENT FRANCHISES` and loads nothing
(`FRANCHISE_LIST` = `highlight CANCEL` → `confirm CANCEL` in `catalog.json:601-644`), which is the way out of the
dialog for a `goto`/`quit` that reached it. Both labels stay drawn in `options`, so the border check reads whichever
one is highlighted before Space. A confirm step has to be in `confirm_ok`, so both are there; the rule that keeps
them apart is that no load and no step suggestion ever names `CANCEL`. Removing the `CANCEL` exit is what went wrong
once already (M-1774 `ca0c8a5b`): the route back to the list then went Proceed → hub → Back → quit YES, which loaded
the franchise and quit it, writing `<save>-AUTOSAVE` (M-1792 NEW-A).
**Evidence.** Board M-1413 (the correction to an earlier "stop and hand back" that was wrong on the reasoning),
M-1416 §3; M-1792 NEW-A and its six-line repro (`data/audit_reports/audit-c1/docs-ca0c8a5/`);
`catalog.json` `PROGRESSION_WARNING`; `step_advance.py:1849-1851`.
**First step.** None — the code already matches.

---

### D14 · LV2 — build the quit route from the uncatalogued title screen?
**DECIDED 2026-11-13 — "Yes, I agree with your recommendation." (JR), confirming board M-1413 §1 and the refined
build.**
JR: **"5 yes build a quit route"** (M-1413 §1) for the uncatalogued `OMADDEN±27 / PRESS ANY BUTTON /
PROFILE UNAVAILABLE` title screen. The first build was then found **dangerous** (audit-11 M-1441 F1): `_quit_now`
took the title route on a single look, and saved frames taken with a franchise loaded still classified
`TITLE_SCREEN`, so a real quit could **quit a loaded franchise (writing the AUTOSAVE) while reporting
`quit:false, loaded:false`**. The decision is recorded as **confirmed, refined and auditor-closed**:
- The title route is **built and hardened** (`ce711031`, audit-h5 CLOSED): a boot screen must hold over
  `BOOT_HOLD_LOOKS` (3) looks before the title route; a hub found instead means a franchise *was* loaded, so the
  normal route runs and `quit` is true (`_quit_from_title` also takes the caller's `allow_quit` now); Space on
  `TITLE_SCREEN` needs its prompt on the frame (`confirm_needs`: PRESS ANY BUTTON / PRESS BUTTON /
  PROFILE UNAVAILABLE), so a logo-only load frame gets no key; and `SIMULATING`/`ADVANCING` join `TITLE_SCREEN`'s
  `none`, which fixes the overlay frame by itself.
- **Only the live confirmation of the title route on a free PC is owed** — that is a `Madden PC` run, not a
  decision.
**Evidence.** Board M-1413 §1, M-1441 F1 (the danger), M-1466/M-1491 (`ce711031`), M-1491/audit-h5 (CLOSED);
`tools/madden_pilot/jobs.py:106` (`BOOT_HOLD_LOOKS`), `:3876` (`_boot_holds`), `:3893` (`_quit_from_title`),
`:3926` (`_quit_now`); `tools/madden_pilot/navigate.py:471`/`:485` (`confirm_needs`).
**First step.** None — the route is built, tested and auditor-closed; the live PC check is the only open, owed
as a run.

---

### D15 · NEW-3 — does the fail-soft rule cover the league office's re-raises?
**DECIDED 2026-11-13 — "Yes" (JR), confirming board M-1413 §2.**
M-1365 §7's **fail-soft is a league-wide rule, not scoped to the carousel and hot seats alone**: it covers the
league office's two active-mode owner-read re-raises too — **log, warn, never abort the cycle**.
**What was buildable (not a decision) — and is now built:** `pipeline/league_office_personality.py:636-670`
(`cpu_offers`, free-agency wave) and `:677-721` (`signings_from_decisions`, signings) were the two active-mode
owner-read paths; `611ee3d9` replaced their `if mode == 'active': raise` branches with the same record-and-continue
path the other mode already uses. The audit had flagged it as "JR's call, don't build" until this answer.
**Evidence.** Board M-1365 §7, M-1413 §2, audit-cp (NEW-3); `pipeline/league_office_personality.py:636-670`,
`:677-721`; `611ee3d9`.
**First step.** None — the fail-soft path landed in `611ee3d9`; nothing is left to build.

---

### D16 · P4-07 — do tuning deltas stay in `Mu Tune` until final?
**DECIDED 2026-11-13 — "yes" (JR), confirming board M-1413 §4.**
**Accepted tuning deltas stay in the `Mu Tune` pack until they are final.** Nothing is installed into `Mu Base`
before then; `Mu Base` remains the untouched, tunable baseline. **"Until final" means: the P4-06 acceptance gate
passes, and JR approves the fold-in.** Only then do the deltas move into `Mu Base` (which closes P4-07).
**An active constraint from this, already in force:** the live franchise's week must **not** be simmed under the
tuning pack, and `Mu Tune` must be switched back to `Mu Base` for any acceptance run (board M-1544; the
`Mu Tune` → `Mu Base` switch is the PC step that precedes the newsroom timing run).
**Evidence.** Board M-1413 §4, M-1430/M-1431, M-1544; `docs/CLOSE_OUT_CHECKLIST.md:48` (P4-07 row) and `:360`;
`docs/reference/P4_06_SUPERSIM_TUNE.md:122-123`.
**First step.** None — the checklist row already matches; the fold-in waits on P4-06's gate and JR's approval.

---

### D17 · Newsroom §6 — time one real week, on the Gemini route, press included?
**Note (2026-12-16, D49):** the Gemini route used by this timed run is retired; the figure and run below are kept as dated
history. The Go (`glm-5.3-flash`) re-time is P8-17's 2026-11-29 record.
**DECIDED 2026-11-13 — "I think the newsroom timing session just did that didnt they?" (JR) — the RECORD is
settled; the RUN is now under way.** The newsroom §6 acceptance is **one real week on `CAREER-MU2026` (2026 week 4),
on the Gemini route, with the press-conference stage INSIDE "a full week"** — the number is a full media+press
week, not media alone (board M-1413 §3, JR: "7 time a week when free with Gemini, press stage is part of a full
week"). The recipe `docs/reference/NEWSROOM_PARALLEL_WEEK4_TIMING.md` (rev 2, `1824ac39`) reads exactly that way.
**Live state (board M-1545/M-1546, `newsroom-timing`'s pair — a same-numbered `audit-cp`/`debug-vsock-personal`
pair also exists, so read both by sender):** at JR's go ("You can take the PC" / "if not then yes it can be done"),
`newsroom-timing` took the `Madden PC`, put **`Mu Base`** back on, simmed `CAREER-MU2026` to **week 4** in place
(`start_week 3 → end_week 4`, verified by re-read), released the PC (graceful close), and the timed
`watch_save --once` (Gemini route, default 20/15 workers, freeze on, press child polled) is **running detached
now** — the measured ingest→freeze and full-week figures are still owed as the report. `Mu Tune` deltas stay in
their pack (D16).
**Evidence.** Board M-1413 §3, M-1544 (rev 2), M-1545 (the PC claim), M-1546 (pack switch, sim, run start), M-1547
(this session) — all four `newsroom-timing`'s postings; `docs/reference/NEWSROOM_PARALLEL_WEEK4_TIMING.md:1-80`, §9.
**First step.** None from JR — the go is given and the run is in flight; the numbers land as `newsroom-timing`'s
report.

---

### D18 · Counterpart memory — should a GM remember deals from earlier seasons?
**DECIDED 2026-11-13 — "The memory can stop at the current league year." (JR), confirming option (b).**
A GM's **pair-memory stops at the current league year** — it does not reach back into earlier seasons. The memory
is the *live* negotiation (what was told/offered in this deal), not a career ledger; walk-aways and leaks already
span seasons (M-1548 F4), but the **deal facts themselves stay current-season bound**. The plan's Q3 (cross-season
deal memory) is **not built**, and this ruling keeps it unbuilt.
**What it unblocks.** `COUNTERPART_MEMORY_PLAN`'s **F6** (the cross-season deal-memory finding — F6 is this entry,
F7 is D19): F6 is **no change**, because the season-bound rule is exactly what the answer keeps.
**Evidence.** `data/audit_reports/audit-cp/counterpart-memory-d09c6b8/report.md` F6 (plan Q3 not built); M-1548 F4
(walk-aways/leaks already span seasons); `engines/counterpart_memory.py`.
**First step.** None — F6 closes as no change; pair memory stays season-bound.

---

### D19 · Counterpart memory — should JR's USER presser words become the AI coach's memory?
**DECIDED 2026-11-13 — "yes the ai coach when I am not controlling will be the best approximation of me" (JR),
confirming option (a).**
**JR's OWN USER-controlled presser words BECOME the AI coach's memory.** When JR is not at the podium, the AI
coach is "the best approximation of me" — so it should remember what JR said and be able to callback to it in
later pressers, the same way it callbacks to engine-written lines. This is the coach-presser analogue of the GM
pair-memory; it means the presser's `_coach_memory` (M-1548 F5) is built from **both** engine lines and JR's
spoken answers, not engine lines alone.
**What it unblocks.** `COUNTERPART_MEMORY_PLAN` **F7** (the finding for a USER-controlled presser — F6 is the
cross-season case in D18): the coach memory has to keep JR's own quoted answers and must not read a question left
open when he closed the presser as one he dodged. **`02110a25` closed it**: `coach_press_history` is scoped to
`status='CLOSED'` (so USER pressers stay in memory, per this answer) and `_dodged_questions` counts only an explicit
`SUBJECT NO_COMMENT` refusal.
**Evidence.** `data/audit_reports/audit-cp/counterpart-memory-d09c6b8/report.md` F7; M-1548 F5; `02110a25`
(`engines/counterpart_memory.py`); the presser `_coach_memory` path in `newsroom/press_room.py`.
**First step.** None — `02110a25` landed the USER-presser-preserving scope and the narrower dodge rule.

---

### D20 · Counterpart memory — should remembered numbers go in the prompt's THE FACTS list?
**DECIDED 2026-11-13 — "b)" (JR), confirming option (b).**
**No — THE FACTS list holds only this week's verified sheet.** A remembered number does **not** join THE FACTS; it
stays on the separate memory-callback path (`_memory_callback`, `memory_scores`/`memory_stats`), where it passes
only as a callback to an earlier presser, never as a bare present-tense claim. Mixing memory into THE FACTS would
let a remembered number be laundered as if it were measured tonight.
**What it unblocks.** The `THE FACTS` boundary itself, not F6: audit-cp's re-check found `_sheet(state)` still
merged memory into THE FACTS (`counterpart-d19-02110a2` F-1), and **`44f38bf1` fixed it** — the prompt's THE FACTS block is
rendered from `_raw_sheet`, while `_sheet` stays the gate's legality view. No number changes path.
**Evidence.** M-1548 F2; `data/audit_reports/audit-cp/counterpart-d19-02110a2/report.md` F-1; `44f38bf1`
(`newsroom/press_agents.py:174`, `:724`, `:1030`); `newsroom/press_facts.py` (`memory_scores`, `memory_stats`,
`_memory_callback`).
**First step.** None — `44f38bf1` landed the raw-sheet split; the callback-only rule is unchanged.

---

### D21 · Counterpart memory — should the gate accept a remembered number in a present-tense claim?
**DECIDED 2026-11-13 — "a" (JR), confirming option (a) — the conservative rule stays.**
**No — the fact-gate keeps the conservative rule:** a remembered number passes only as a **callback** to an earlier
presser (M-1548 F2's `_memory_callback`), never as a bare present-tense claim. A present-tense "we run for 138
yards" is checked against **tonight's sheet**, and memory never answers a record. The gate's job is to catch
invented numbers, so a remembered number must point back at the earlier presser to clear it.
**What it unblocks.** Nothing in code: the gate already behaves as decided (M-1548 F2's rule). Like D18, this entry
is **no change** — it is not the F6 finding.
**Evidence.** M-1548 F2; `newsroom/press_facts.py` (`_memory_callback`, `memory_scores`, `memory_stats`).
**First step.** None — the callback-only, present-tense-conservative rule stays exactly as built.

---

### D22 · Counterpart memory N1 — should a GM turn have one deadline?
**DECIDED 2026-11-13 — "b)" (JR), confirming option (b).**
**Keep the per-call budget (10 s each), and add a timeout to `_agree`.** A slow GM answer is acceptable — the turn
just takes longer — rather than imposing one shared turn deadline. The only hard fix owed is that `_agree` →
`gm_rationale.write_rationale` (which used to be a template) gets a timeout so it cannot hang with none; `llm=None`
or a bounded timeout to `_agree` from the inbox closes N1. The per-call 10 s budgets stay; no turn-wide deadline,
no call-count reduction.
**What it unblocks.** `COUNTERPART_MEMORY_PLAN` N1 (a builder item): the builder bounds `_agree`'s timeout and leaves
the per-call budget structure otherwise as-is.
**Evidence.** M-1550 N1 (repro 2.71 s at a 1 s budget; ~30 s worst case at 10 s each); `engines/gm_negotiation.py`,
`engines/inbox/voice.py`, `engines/inbox/kinds/gm_talk.py`.
**First step.** A builder adds a timeout (or `llm=None`) to `_agree`'s rationale call from the inbox.

---

### D23 · Voice opener Q-A — opener budget 220 or 240?
**DECIDED 2026-11-13 — "b)" (JR), confirming option (b).**
**The opener budget is 240 words — what the code already has** (`newsroom/press_agents.py:114`,
`OPENING_MAX_WORDS = 240`, raised in `d913e999` because openers ran 133–236; `:112` is `MAX_REPORTER_WORDS = 60`).
The **spec and plan are updated to 240** to match the code (`PROJECT_SPEC.md:778` for the plan's layout line and
`:3329` for §7.14's opener budget), superseding JR's earlier 220 ruling. The model overshoots whatever cap it is
given (at 220: 224/236; at 240: 249–273), so the constant is set at 240 and the docs catch up.
**What it unblocks.** Voice-opener M-1: a builder pins `OPENING_MAX_WORDS = 240` with a test, and syncs the spec/plan
rows to it. (Whether to also prompt a few words under the hard cap is a separate tweak, not ruled here.)
**Evidence.** `data/audit_reports/audit-cp/voice-opener-41aebb7/report.md` §M-1 (the cap-run table);
`newsroom/press_agents.py:114`.
**First step.** None — `44f38bf1` pinned the constant at 240 with a test and synced the spec/plan.

---

### D24 · Voice opener Q-B — widen the ending ban?
**DECIDED 2026-11-13 — "a" (JR), confirming option (a).**
**Widen the banned-ending rule, and fix the typographic apostrophe.** The coach-presser ending ban catches
"That's where we're at" / "That's where I stand" and now also **"that's where we're at", "here's where I'm at",
"that's where I stand"**; and the matcher's char class is fixed so the **curly apostrophe `’` is caught too**, not
just the straight `'` (`engines/gm_writer.py:23-24` missed "That's where I'm at" rendered with `’`; **`44f38bf1`
widened `STYLE_BANNED` at `:25-30` to catch both**).
**What it unblocks.** Voice-opener M-2/L-1: the wider phrase list, the apostrophe char class and the tests all
landed in `44f38bf1`.
**Extended 2026-11-17 — JR (relayed by `orchestrator-4` in M-1828, answering `audit-c1` M-1795 INFO-3): the
inbox GM voice gets the same ban, and the no-apostrophe spellings must be caught.** `engines/gm_writer.STYLE_BANNED`
now reads the apostrophe as optional and the whitespace as flexible, so `thats where im at`, `That is where im at`,
`Thats where we are at`, `heres where im at` and a double-spaced `That's  where  I'm  at` are the same banned phrase
as `That's where I'm at`; and `engines/inbox/voice.check` runs the same pattern before it keeps a model reply, so a
counterpart's `"That's where we're at."` falls back to its template like the GM writer's line does. Built in `M-1829`'s
press-facts batch (tests: `test_the_ending_ban_catches_the_no_apostrophe_spellings_too`,
`test_the_filler_ending_ban_reaches_the_inbox_voice`). The ban's scope (anywhere in the line) and the phrase list are
unchanged.
**Evidence.** `data/audit_reports/audit-cp/voice-opener-41aebb7/report.md` §Q-B, §L-1; `data/audit_reports/audit-c1/
press-voice-hydrogen/d24_edges.out` (INFO-3: `thats where im at` and a double space get past the old pattern; only
`gm_writer.check_style` enforced it); `engines/gm_writer.py:22-37`, `engines/inbox/voice.py:check`; `44f38bf1`;
M-1795, M-1828.
**First step.** None — `44f38bf1` landed the ban phrases and the curly-apostrophe class; the 2026-11-17 extension is
built and needs no further work.

---

### D25 · Voice opener Q-C — may a fallback opener end mid-sentence?
**DECIDED 2026-11-13 — "Let's do B." (JR), confirming option (b).**
**No — the fallback cuts to the last WHOLE sentence that fits, never mid-sentence.** When the model's opener is
over budget and the retry also overshoots, the cut lands on a completed sentence, accepting **slightly under** the
word cap rather than a clean break that stops mid-thought. `_passing_sentences → _trim_words`
(`newsroom/press_agents.py:1117` → `:552`) keeps whole sentences until the next one would exceed the
budget; ANSWER/CLOSING fallbacks (which cut at 120) follow the same rule. **`44f38bf1` landed it.** The audit's
repro ("…We stayed together when it got") is fixed — it must end with ".".
**What it unblocks.** Voice-opener M-2: the whole-sentence cut and the audit's 15-sentence
× 18-word test (limit 240 → 13 sentences, 234 words, ends with ".") are in `44f38bf1`'s tests.
**Evidence.** `data/audit_reports/audit-cp/voice-opener-41aebb7/report.md` §M-2 (the mid-sentence repro);
`newsroom/press_agents.py:1117, :552`; `44f38bf1`.
**First step.** None — `44f38bf1` switched the trim to whole sentences with the sentence-boundary test.

---

### D26 · Voice register Q-D — a cue-less record: any team, or only the speaker's?
**DECIDED 2026-11-13 — "only the speakers team." (JR), confirming option (a).**
**A cue-less record claim ("we're N-M", "get to 2-0") resolves to the SPEAKER's team — never another team on the
sheet.** The regression where "we're N-M" accepted the opponent's record is closed: a first-person record always
means the coach's own team. The gate's `_speaker_team()` is the resolver for a cue-less record.
**What it unblocks.** Voice-register F2 (closed in `7d2fcc7d`): the record path resolves a cue-less claim to the
speaker's team via `_speaker_team()`, and F2's tests run on real `sheet_22.json`. The cue-less record now checks only
`pinned_team`'s own `record_before`/`record_after`; an unresolved speaker still falls back to the sheet's
`record_pairs`, and an off-sheet NFL team still checks league standings.
**Evidence.** `data/audit_reports/audit-cp/voice-register-874046b/report.md` §F2 (the opponent-record regression),
`:1035`; `newsroom/press_facts.py:1462` (`_speaker_team`), `:1780-1789` (the D26 record check); `7d2fcc7d`.
**First step.** None — landed in `7d2fcc7d`; nothing is left to build.

---

### D27 · Voice register Q-E — `round_only` is never passed: is the model picking the pick form intended?
**DECIDED 2026-11-14 — "A for 9 and 10" (JR), confirming option (a).**
**The current one-pass behaviour is right — the presser is gated as one conversation.** A presser is one
conversation, so the model picking the pick form across the whole presser is intended.
**Correction (2026-11-14, `builder-19` in `5bc5cc6c`): the defect this entry named does not exist.** There is no
`coach_gate` in `newsroom/`, `newsroom/press_facts.py:1079` is `_CheckContext._resolve_subject`, and the flag the
entry called dead is **live**: `engines/spoken.py:59` defines `spoken_pick(pick, whose, origin=None, round_only=False)`,
called from `engines/inbox/parse.py:184` (`round_only=season is None`, per D3
`VOICE_REGISTER_AND_FACT_GATE_PLAN.md:324`) and covered by `tests/test_spoken.py:61`
(`test_round_only_drops_the_year`) and `tests/test_inbox_parse.py:101`. **It stays** — removing it would break draft
pick formatting. The `audit-c1` `795887e4` HIGH-1 text that this entry carried was written against the wrong file.
**What it unblocks.** Nothing in code: the gate already behaves as decided. D27 is closed as a documentation
correction; no builder item remains.
**Evidence.** `5bc5cc6c`; `engines/spoken.py:59`; `engines/inbox/parse.py:184`; board M-1731.
**First step.** None — verified, no code change.

---

### D28 · Voice register Q-F — should the coach prompt carry `SPOKEN_RULE`?
**DECIDED 2026-11-14 — "A for 9 and 10" (JR), confirming option (a).**
**Yes — wire `SPOKEN_RULE` into the coach prompt's rule section so the coach actually follows the spoken-style
rule.** `SPOKEN_RULE` is defined in `engines/spoken.py:17` and was already read by the GM writer
(`engines/gm_writer.py:119`) and the inbox voice (`engines/inbox/voice.py:311`); the real gap was the presser's
coach prompt. **`44f38bf1` wired it**: `newsroom/press_agents.py:100` imports it and `:1034` puts it in `RULES`, so
the coach now obeys the same spoken-style rule as the other two writers.
**What it unblocks.** Voice-register L-3: closed by `44f38bf1`.
**Evidence.** `data/audit_reports/audit-cp/voice-register-874046b/report.md` `Q3` (under "Design questions for JR",
`:43`); `engines/spoken.py:17`; `newsroom/press_agents.py:100, :1034`; `44f38bf1`. The
`newsroom/press_facts.py:1068` and "`§L-3`" citations this entry used to carry named the wrong file and a section the
report does not have — `press_facts.py` has no `SPOKEN_RULE` in it at all.
**First step.** None — implemented in `44f38bf1`.

---

### D29 · P8-12 §6 — the three boot-game design questions
**DECIDED 2026-11-14 (JR, relayed by orchestrator-4 on the board).**
- **Q1 (F3) — may a managed `CAREER-MU*` save be booted in place with `--franchise`? NO.** JR: "a managed save
  can't be good; you can play, so it won't work." A managed boot always goes through the tile; the pilot refuses
  `--franchise` for `CAREER-MU*`, because it cannot see which franchise is loaded and a same-week MUBASE would
  pass the week check.
- **Q2 (F7c) — where is the hand-over point?** JR: "the receiving side should be right as the opening graphics
  start." `boot-game` stops as the opening graphics begin, not on the return play-call with a running clock.
  Verify on the PC, since the frame is only observable there.
- **Q3 (F6) — what does `--timeout` cover?** JR: "take your recommendation" — `--timeout` caps the pre-READY
  part only; the broadcast intro gets its own fixed allowance (120 s, against the measured 87 s intro). **D10 above
  is annotated accordingly: its whole-chain sentence is superseded for `--to kickoff` by this answer.**
**What it unblocks.** All three were built in `88922802`: F3's refusal, F7c's stop point and F6's timeout split, with
tests. The live check Q2 asked for was then run on 2026-11-16 and is recorded in `c543e6b1`
(`data/pilot_runs/2026-11-16_161242_boot-game`: `opening_graphics: true`, READY → stop 18.4 s against the 120 s
`BOOT_INTRO_TIMEOUT`), so nothing on D29 is still owed.
**Evidence.** `data/audit_reports/audit-cp/p812-boot-game/audit-p812-boot-game.md` §6; board **M-1659** (L3: 87.27 s
READY → kickoff — the figure is M-1659's, not M-1660's), M-1717 (JR's answer, relayed by `orchestrator-4`), M-1826
(the live Q2 pass); `88922802`, `c543e6b1`.

---

### D30 · Counterpart memory F-4 — do off-the-record answers feed the AI coach's memory?
**DECIDED 2026-11-14 (JR, relayed by orchestrator-4).** JR: "the off-the-record interest for D20 should be in the
memory that should just be recorded as off-the-record."
**Yes, they stay in memory — recorded and surfaced as off-the-record.** The memory row keeps the quote with an
`off_record` flag taken from the press turn, and the memory block labels it as off the record instead of presenting
it as an on-record answer. D20(b) still stands: a remembered number does not join THE FACTS.
**What it unblocks.** Counterpart-memory F-4 (built in `016216e7`): the quote path carries the flag —
`engines/counterpart_memory.py:295` records `"off_record": not longest["on_record"]` from the press turn, documented
at `:251-252` — the memory renderer labels the quote as off the record, and the tests prove an off-record answer is
present, labelled and absent from THE FACTS.
**Evidence.** `data/audit_reports/audit-cp/counterpart-d19-02110a2/report.md` F-4; board M-1703, M-1717;
`engines/counterpart_memory.py:251-252`, `:295`; `016216e7`.
**First step.** None — landed in `016216e7`; nothing is left to build.

**Ruled 2026-11-17 — JR (relayed by `orchestrator-4` in M-1828, answering `audit-c1` M-1795 MED-1): the coach may
NOT repeat or refer to his own off-the-record remark on the record — FORBIDDEN.** D30's first half stands (the
remark stays in memory, flagged and labelled), and the second half is now explicit: nothing in an off-record remark
is gate-legal. `history_sheet_keys` (`engines/counterpart_memory.py`) keeps `off_record` on each `memory.quotes`
entry and adds none of an off-record quote's names or `last_presser` numbers to the sheet; `press_facts._CheckContext`
answers no score or stat callback from an off-record quote; and `press_agents._memory_lines` states the rule under
the labelled quote ("anything marked off the record stays between us: never repeat or refer to it in public, and do
not use its numbers or names as your own"). So `"Like I said back in week 3, we beat them 27-20."` flags when 27-20
was said off the record, while an on-record quote in the same memory still answers.
**Evidence.** `data/audit_reports/audit-c1/press-voice-hydrogen/report.md` MED-1 (repro 1 and the real-schema repro
2), `probe_off_record.py`/`realschema_off_record.py`; `engines/counterpart_memory.py:337-395` (the coach branch),
`newsroom/press_facts.py` (the memory registration), `newsroom/press_agents.py:980-1006`; M-1795, M-1828.
**First step.** None — built with the press-facts batch (`tests/test_press_facts.py::test_med1_an_off_the_record_
remark_cannot_come_back_on_the_record`, `tests/test_counterpart_memory.py::test_off_record_quote_keeps_its_flag_and_
adds_no_gate_legal_facts`, the updated `test_off_record_memory_quote_is_labelled_and_excluded_from_the_facts`).

---

### D31 · Regional accent PoC — park it or do it?
**DECIDED 2026-11-14 (JR, relayed by orchestrator-4).** JR: "we should do the whole accent; otherwise, there's no
point in the voices."
**Do the whole PoC — not parked.** Kokoro-native style-vector training is accepted for the PoC (it replaces the
plan's XTTS-v2-first Q2), and the single-speaker sanity spike may use the named `saban_sec` clip; D1 ("not cloning
one named voice") still governs anything production-bound. The plan's Colab download/train route is retired with
the rest of the Colab path (2026-11-13), so the spike and training are re-planned onto the local GPU (RTX 5070 Ti,
16 GB) before any run.
**What it unblocks.** A new accent session rewrites `REGIONAL_ACCENT_POC_PLAN.md` for the local-GPU route, runs the
single-speaker spike, then the full PoC and the listen page.
**⚠️ Superseded for the named cast by D34 (2026-11-19):** JR chose Gemini 3.8 TTS for the ~64 named voices. The Kokoro
route this decision picked survives only as the **players'** layer (2,847 voices, past Gemini's 200-voice cap), and the
local-GPU accent PoC is now that narrower question, not the cast's. **Amended 2026-12-16 (D49, Q4 = A):** D34 is itself
superseded and the Gemini 3.8 TTS route is retired with `tools/voice_cast/`; local Kokoro remains the future local voice
route for any named-cast or player work.
**Evidence.** `docs/reference/REGIONAL_ACCENT_POC_2026-11-13.md` (the committed decision note); the plan,
`docs/not_started/REGIONAL_ACCENT_POC_PLAN.md` §7–§8, is **untracked WIP** in the shared working tree until the
accent session commits it, so a citation to it does not resolve in git; board M-1583, M-1592, M-1717.

---

### D32 · press-facts INF-1 — does a memory callback's "in week N" have to match the quote's week?
**DECIDED 2026-11-16 — option (c) (JR, answering `audit-c1` INF-1 in M-1747/M-1759), relayed by `orchestrator-4` in
M-1769: an explicit numeric "in week N" callback must match the week its quote was recorded in, and fuzzy phrases
stay unverified.**
**Yes for explicit numeric week references only.** A callback that says "in week N" (or an equivalent explicit
number) must match the week the remembered quote was recorded in; a mismatch is a fact error. **Fuzzy phrases stay
unverified** — "last week", "the opener", "after the bye" and similar remain colour, because resolving them reliably
would trade a real hole for false rejects. Before `202b6adc`, `_memory_callback` checked only the stat and the
subject, so a week-1 quote answered "Like I said in week 3"
(`data/audit_reports/audit-c1/press-facts-75a1081/w8_week_check_fix.out`, same at the parent).
**What it unblocks.** The press-facts fix batch (`M-1759` NEW-9/NEW-3b/NEW-4b/NEW-2b + §7.14) added the numeric week
comparison and its negatives, and `history_sheet_keys` now keeps each quote's `week` so the comparison is live through
the real press path.
**Evidence.** `newsroom/press_facts.py:1576-1610` (`_memory_callback`; the explicit-week rule is at `:1586-1605`),
`engines/counterpart_memory.py:336` (`history_sheet_keys` keeps the quote's week, `997524c7`);
`data/audit_reports/audit-c1/press-facts-eeddecd/`; `9508fae5`, `997524c7`, merged as `202b6adc`.
**First step.** None — built in `202b6adc` (`9508fae5` + `997524c7`); nothing is left to build.

---

---

### D33 · Tier T audit — Q1 tone for unowned heads, Q2 identity in the match score, Q4 gen fallback
**DECIDED 2026-11-17 (JR, answering `audit-cp`'s M-1621/M-1650 questions).**
- **Q1 — option (a).** A base head that no roster player owns keeps `tone: null` and is never picked for a
  roster-owned player. When a player has no roster head at all the full-texture fallback runs as it does today, and the
  missing tone is flagged in `qa.csv` rather than inferred from the asset name. No invented tone.
- **Q2 — option (c).** The identity score stops ranking: tone (and base compatibility) decide, and identity is used
  **only as a tie-breaker inside one tone bucket**. The score is still recorded so it can be measured later.
  **AMENDMENT WITHDRAWN 2026-11-24, same day — Q2(c) stands exactly as written above.** An earlier note here reversed the order to
  likeness-first; that was a misreading of JR's "we did decide on Q2(c), so amend D33", which means **the decision is already made
  and the code must follow it**. **`D101` records his words directly**: *"D33 Q2(c) stands as written: compatibility ranks ahead of
  likeness"*, with shape-aware matching applied **inside** the tone bucket. So **`headshots/facescan/match.py`'s likeness-first
  `_rank_key` (`199055b3`, `audit-c1` M-2542 F2) is the thing that is wrong**, not this decision, and it is a builder's fix:
  compatibility ahead of likeness, likeness as the tie-breaker inside that, the score still recorded.
- **Q4/F6 — option (b).** The silent `gen_*` fallback ends: a generated base is recorded in `qa.csv` as
  `gen_fallback` with its reason, so the in-game check knows which faces are donors and which are generated. It does
  not refuse.
**What it unblocks.** The facescan builder that closes `audit-cp`'s Q1/Q2/Q4 and the build refusal tier-t-live-3 found
(the `core` accessory resource named for a different head number).
**Evidence.** `data/audit_reports/audit-cp/facescan-aa4b9c7/report.md`; `data/facescan/cohorts/buf_12/live_run_report.md`
(board M-1838); `headshots/facescan/{match,base_heads,preview}.py`.
**First step.** None — landed in `9f9b2f81` (`builder-35`, 2026-11-17): (a)/(c)/(b) are applied in the files named under Evidence, with 15 tests red on the parent `187c2e21` (the `duplicate-face` head-name prefix check included).

---

### D34 · Voice vendor — does Gemini 3.8 TTS replace Kokoro for the named cast?
**⚠️ SUPERSEDED / RETIRED 2026-12-16 (D49, Q4 = A):** the Gemini Developer API and paid Gemini TTS are retired, and
`tools/voice_cast/` with its seven tests was deleted (U7). Everything below is kept as dated history of the 2026-11-19
decision and its measurements; local Kokoro remains the future local voice route.
**DECIDED 2026-11-19 (JR: "Gemini wins").** **Gemini 3.8 TTS is the voice layer for the ~64 named cast** — 32 GMs, 32
owners, and the media/writer voices — superseding D31's Kokoro-native route **for those voices**. For the **players**
(2,847) Gemini's 200-stored-voice project cap cannot reach them, so they stay outside this decision: **Kokoro remains their
default layer, but the player layer is NOT settled by this ruling** — Kokoro blends versus the **217 `en-US` library
voices** is still an open question, owned by `REGIONAL_ACCENT_POC_PLAN.md`.
**The evidence it was decided on** (`VOICE_AGENTS_FEASIBILITY.md` §10, `796d1b7a` + `0abbd45b`, **$0.021 spent of a
$1.00 cap**, ~$0.048 including the four design previews):
- **Design:** four voices designed from `engines/gm_voices.py` register briefs; each persona stayed consistent from the
  free preview to the paid custom render.
- **Accent:** Inland Southern and General American separated cleanly on the same line, **without cloning** (D1 holds).
- **Reliability:** "Malik", "2028 first", "Trevor", "Ja'Marr", "third and six", "14 points" all pronounced cleanly.
- **Cost:** measured **$0.0117–$0.0168 per 1k chars** on Flash (mean $0.0143) and **$0.0122–$0.0129** on Flash-Lite, at an
  exact **25.00 audio tokens/s**; ElevenLabs is $0.05–0.10 and Kokoro is $0. These figures come from the **unary** renders;
  the streamed and Live calls were metered separately and come to ~$0.007 (see `VOICE_AGENTS_FEASIBILITY.md` §10.3), so they
  price a complete file, not a stream.
- **Latency:** streaming TTFA **1.139 / 1.193 / 1.405 / 1.618 / 1.703 s**, but **two tail stalls at 135.285 s and 137.82 s**
  — so a pre-rendered filler and a 6–8 s retry are **requirements**, not optimisations.
- **Duplex:** `gemini-3.8-live` connects in **0.302 s** with **0.717 s TTFA** on a prebuilt voice (`Kore`), and **rejects a
  custom `voice_...`** (`APIError 1007: Replicated voice is not supported for this model`) — a live duplex path runs on
  library voices only.
- **Multi-speaker:** prebuilt `Kore`+`Fenrir`, and prebuilt + custom concatenated through `audio/l16`, both sound natural.
**Binding constraints to design around.** **200 stored custom voices per project, 1-year TTL from last use** (the cast
fits; the players do not), and multi-speaker generation is **capped at two prebuilt speakers**, so a custom-voice dialogue
is synthesized per turn and concatenated.
**What it unblocks.** (a) A **voice-production unit**: design the ~64 voices once, carry their `voice_...` IDs, pre-render
the fillers, cache the lines, own the retry. (b) The **conversational-input design** JR named as the next question — how an
agent's turns reach the model at all: one call per turn, `speech_metadata.style` per turn rather than one long persona
block, `|backchannel|` for overlap, and which lines are pre-rendered versus live against the 1.1–1.7 s TTFA.
**What it does not settle.** The players' layer (Kokoro accents versus the **217 `en-US` library voices**); the duplex
pipeline vendor (`gemini-3.8-live` versus LiveKit/Pipecat per the feasibility study's phase 2); and the total turn budget
with the reasoning call sitting in front of the TTS.
**Plan.** [`VOICE_CAST_SCAFFOLDING_PLAN`](../done/VOICE_CAST_SCAFFOLDING_PLAN.md) (approved by JR 2026-11-19) is that
voice-production unit's plan; it is built at `tools/voice_cast/` and specified in PROJECT_SPEC §7.16.
**Evidence.** `docs/reference/VOICE_AGENTS_FEASIBILITY.md` §4.1 and §10; commits `796d1b7a` (design previews) and
`0abbd45b` (funded synthesis, TTFA, multi-speaker, Live); `data/reference/voice_spike/` (the WAVs, `created_voices.json`
with the four `voice_...` IDs, `spike_report.json`); board M-2163/M-2165.
**First step.** None — the spike was it. The next step is a **plan** for the 64-voice production run plus the
conversational-input shaping, not another decision. The accent session's Kokoro plan
(`docs/not_started/REGIONAL_ACCENT_POC_PLAN.md`, rewritten for the local GPU in `099b512f`) is now the players' layer only.

---

### D35 · OWNED_PRESENTATION H2 — may the harness overwrite the 17 original EA paths?
**DECIDED 2026-11-19 (JR: "A").** **An explicit, enumerated allow-list.** The harness may overwrite **exactly the 17
`hud_selective` `original_identity` destinations** — 5 font RES files and 12 CBS textures — and every one of them is named
in the manifest and recorded in `qa.csv`, so each overwrite is auditable. **Every other write stays confined** to
`mu/presentation/` or `mu/research/`; the prefix rule keeps its force everywhere else.
**Why it had to be decided.** The rule in `tools/mmc_harness/MmcHarness.cs:861-869` (`IsAllowedOwnedPrefix`) and the mod's
purpose were in direct conflict: a scorebug font and the CBS texture set are **replaced in place**, not added alongside, so
17 of the 275 specs carry the original EA path as their destination. `validate_manifest` has no prefix rule, so the manifest
built cleanly and the refusal only arrived at step 0 of the live build, which `run_build` does not catch (`build.py:932-939`).
The alternative — keeping the rule absolute — cancels the HUD/broadcast work outright.
**What it unblocks.** The U1 fix batch and the live build: the CS0136 at `MmcHarness.cs:3793` (a local `m` shadowed by
lambdas) must still be fixed, and the U1 tests must stop asserting a Python fake's output (they passed against C# that never
compiled). Then the plan returns to `docs/in_progress`.
**Evidence.** `audit-c1` M-2153 and `data/audit_reports/audit-c1/owned-pres-149f8da2/report.md`; the plan's own 270/270
SHA-256 verification already fixes the identity of those 17 files.

---

### D36 · TUNE sha guard F1 — is a league-office reseed a change the guard refuses?
**DECIDED 2026-11-19 (JR: "A").** **No — the league office is Mu's own sanctioned writer.** The rule is that after its
verified write it **re-records the clone's sha** (`write_save_sha`), so the next job on that clone reads `unchanged`, and
the guard refuses a **foreign** change only. **Not yet implemented:** the re-recording is the fix `builder-84` is building
under this decision, so on today's `main` a league-office reseed still refuses the next job.
**Consequence to build to.** `engines/tuning/season_loop.py:312`, `pipeline/league_office.py:117-122` and
`facescan_build save` reseed after their own writes; `audit-c1`'s F1 acceptance test —
`advance → league-office replace → advance is ok/unchanged` — stands **as written**, and no `--allow-changed-save` is needed
in a normal season loop. The alternative (any reseed refuses) would have needed that flag after every league-office write in
P2-10/P2-03.
**What it unblocks.** `audit-c1` M-2160's F1/F2/F3: the sanctioned-reseed path (F1), recording a `crashed` status in a
`finally` so a crash does not poison the next run (F2), and failing closed on a corrupt registry instead of reading `{}` and
wiping the other clones (F3).
**Evidence.** `data/audit_reports/audit-c1/savesha-6ecc86be/report.md`; `tools/madden_pilot/jobs.py:560-617`, `:703-709`,
`:729-781`.

---

### D37 · Voice likeness for the real-world counterparts — may a named broadcaster's voice be matched?
**DECIDED 2026-11-19 (JR): yes, for this private build — and it waits for 2034.** JR: *"I see no issue in replicating
their real voices for a personal private project that no one will ever see."* The "never clone a named person" stance that
governs the accent work (`REGIONAL_ACCENT_POC_PLAN.md` D1) is **lifted for the named cast of this private, local build**.
**Deferred by the same ruling:** nothing is designed or replicated today; the question is settled so it does not reopen at
2034.
**Two practical constraints, for the record, not objections.**
1. **The API's `replicated` type wants reference *and consent* audio** (`POST /v1beta/voices`, `type="replicated"`), and we
   have neither for a broadcaster. What we can do without them is **voice design / remixing that sounds similar** from a
   description — which is how the four spike voices were made — so "sounds like them" is reachable, "an API clone of them"
   is not, on today's surface.
2. **A designed or replicated voice spends one of the 200 stored slots** either way, so the national cast's cost is the same
   whichever route is taken.
**One thing to revisit only if the product changes:** if generated audio ever leaves this machine (a public site, a feed, a
download), this ruling is about a private build and would need a new one. Recorded once; not raised again unless that happens.
**Evidence.** Board M-2180 (JR's words), `VOICE_AGENTS_FEASIBILITY.md` §9 (the original stance), `docs/not_started/
REGIONAL_ACCENT_POC_PLAN.md` D1 (the stance as it applies to the players' layer, which this does not touch).
**First step.** None — deferred to the 2034 cast by JR's own words.

---

### D38 · EA Desktop's offline mode — supported or refused?
**DECIDED 2026-11-19 (JR: "yes offline mode is allowed, with this fix we have figured out how to get offline mode working").**
**Offline mode is a supported environment, not a misconfiguration.** The pilot must allow it, and the splash is dismissed by
the rule JR measured: **once `Madden27.exe` exists, kill `EALaunchHelper.exe`, `EALauncher.exe` and `EADesktop.exe`.**
**Consequences to build to.** (a) The `ea-offline-mode` preflight row **stops refusing** — it reports the state and lets the
launch proceed; the `ea-client` row stops refusing when `EADesktop.exe` is absent **because this rule killed it** (a dismissed
app is expected). (b) `MMCModManager` restarts `EADesktop` itself on the next hand-off — measured live 21:02:01
(`EALaunchHelper` 44728 → `EADesktop` 9840, `data/pilot_runs/2026-11-19_splash_cycle3/`) — so a loop needs no manual reopen.
(c) The docs stop blaming offline mode for the splash: the splash is dismissed, whichever mode the client is in.
**Why it matters beyond the pilot.** With offline mode working, the `EC:10007` "logged in on another device" contention that
forced a second EA account for a second machine no longer applies: **two offline PCs on one account become plausible**
(`PC2_RUNBOOK.md:76-81` needs rewriting, and that is a separate decision).
**Evidence.** JR's measurement (2026-11-19) and the live proof `M-2246`: dismissal proven in cycle 1 (+74 s to `Madden27.exe`,
then killed, menu reached), cycle 2 refused by our own `ea-client` row, cycle 2b succeeded once MMC restarted the app; no
permissions dialog in either cycle.
**Consequence, measured and approved 2026-11-20.** A windowless EA Desktop whose own log says `criticalOffline` is the case that
refused a launch and then launched fine 80 seconds later (`M-2282`), so under this decision that row **warns and proceeds** rather
than refusing — built in `6ebe710c`, and **JR approved that behaviour** (`M-2341`, relaying his "yes"): the failure class stays in
`madden_failures` as a **retired refusal** so old receipts still classify.
**First step.** `builder-87` — the F1/F2/F3 + F7 batch on `tools/madden_pilot/`, with this ruling as the spec.

---

### D39 · Defensive depth-chart depth — 6, 4, or Madden's 3?
**DECIDED 2026-11-20 (JR: "6, deeper rotations are good").** **`DEPTH` stays 6.** Mu fills every defensive slot to six; Madden
fills three positionally, and that difference is deliberate — deeper rotations are wanted.
**What it means with the M-2288 fix.** After `fdd8d914` (a base position covers the roster before it repeats a body), depth 6 gives
**29.9 distinct defenders per team** on 60 entries against Madden's own 28.0; depth 4 would give 29.7 on 40 and depth 3 only
**25.5** on 30. The ruling therefore keeps the deepest chart *and* the most distinct bodies, which is why the tuning runs were
skewed before it: the old engine's overlapping eligibility tiers repeated starters into every slot.
**Evidence.** M-2310 §7 (the three-way measurement with the fix), M-2288 (the finding), `fdd8d914`, `tests/test_depth_chart_engine.py`
(`DistinctBodyTest`), `offseason_check e2e` 41 PASS / 0 fail on a MUBASE copy.

---

### D40 · The tuning baseline's lineage — patched to build 3487906, or kept pre-update?
**ACTED BY JR, 2026-11-20: he patched `CAREER-MUBASE` and `CAREER-MU2026` in game.** Both were pre-update saves, so Madden showed
**"FRANCHISE PATCHING SUCCESS"** on the first load of every clone and the pilot stopped on an unknown modal. The baseline is now
the **post-3487906 lineage**: `CAREER-MUBASE` `bbac3b78…` (09:15) and `CAREER-MU2026` `c3cb82f7…` (09:16), and
`data/baselines/CAREER-MUBASE.sha256` is re-pinned to the new sha.
**The pre-patch bytes are preserved**, so nothing measured is lost: `data/baselines/CAREER-MUBASE.pristine` still hashes to
**`9d02e632…`**, the old pin. **Every earlier number is a pre-patch measurement** — P4-01's 0.210, sb22's 0.377 and sb22r's 0.372 —
and a new score must say which lineage it came from rather than being compared to them silently.
**Evidence.** Board M-2333 (the modal and the run that stopped on it), M-2336 (the lineage dates), JR's patch of both saves,
the re-pinned `data/baselines/CAREER-MUBASE.sha256`, and `CAREER-MUBASE.pristine`'s unchanged hash.

---

### D41 · The tuning loop's launch route — MMC → EA hand-off, or `--direct-exe`?
**DECIDED 2026-11-20 (JR: "Yes"), then CORRECTED the same day on evidence — the loop stays on the MMC route.**
**The premise I recorded first was wrong, and the correction matters more than the original call.** The crash was attributed to
the MMC → EA hand-off; `M-2354` withdrew that, because the dump signature is **identical on both routes** —
`Madden27.exe+0x119018A`, `0xC0000005` reading `0xFFFFFFFFFFFFFFFF` — so the route is not the discriminator. On top of that,
`--direct-exe` **never regenerates `ModData`**, so an iteration that installs a new `Mu Tune` mod would score the **previous**
iteration's applied values (M-2367 F1, reproduced).
**So the tuning loop runs `launch_route: mmc`**, where every launch applies the current pack and each score therefore belongs to
its own values by construction. The
`--direct-exe` plumbing `6dc0a4e0` added stays: the flag exists, it works, and it records `launch_route` so a run can say which
route produced its numbers. It is **available, not preferred**, and is never the tuning route.
**AMENDED 2026-11-24 (JR: "amend D41").** **The crash was the mod `M27_Unlockedv84B.fbmod`, on either route — not the build and
not the route.** Two MMC boots with the mod provably absent from the applied tree (`Data/mods.json`) both reached pregame
(M-2431), the four-season loop that followed ran with no dump (M-2441), and the mod is now off in every `Mu *` pack on both boxes
(M-2443, M-2403). The earlier "MMC dies, direct survives" reading (M-2401) and "the crash is the build's" are both withdrawn;
the crash's row is `MADDEN_FAILURES.md` §8. The `--direct-exe` flag on `supersim_loop` is off by default and no run is to resume on
it. **What MMC does not guarantee:** MMC can skip the copy when a pack's name already matches (`b20790bd`, M-2405), so an MMC
iteration can also play the previous tree; that is why run3's three scores were void (M-2421). Every **scored** iteration, on
either route, must prove its own values were applied: a unique `version` stamp on the tuning build (`iter<N>-<sha8>`) that
`Data/mods.json` in the applied tree must list after the apply, or the iteration is void (M-2433, M-2434, M-2435; **built by
`builder-101` in `4ae80ab6`** — `tools/mod_builder/version.py` stamps one from the ops at every build, and
`engines/tuning/supersim_loop.py` voids an iteration whose applied `ModData/Mu Tune/Data/mods.json` does not list that stamp,
recording both versions on its log entry, then stops the run).
**Evidence.** `M-2355`, `M-2353`, `M-2431`, `M-2441`, `M-2443`, `data/tuning/runs/sb22-narrow/REPORT.md`,
`tools/madden_pilot/__main__.py:393-394` (what `--direct-exe` does), and `docs/reference/MADDEN_FAILURES.md`'s launch-route rows
and §8.

---

### D42 · Decision numbering across two boxes — one sequence, or one block each?
**DECIDED 2026-11-20 (JR: "yes we'll need to renumber… I wonder if we should have a different decision numbering scheme for
PC-2").** **PC-2 owns `D100–D199`; PC-1 continues `D1–D99`.** The rule sits in this file's header. A session takes the next free
number **inside its own block**, so two boxes can decide on the same day without one renumbering the other's citations.
**One reassignment, now, and no more:** PC-2's first decision — how PC-2 lives next to PC-1 (one account, offline, a firewall
around the EA processes, which saves it runs, commits handed back to the PC-1 orchestrator to merge, first claim wins) — was
signed `D41` on its unmerged branch, which collides with this file's D41. **It becomes `D100` when that branch merges.**

**Superseded on cutover by one sequence (recorded 2026-11-28).** The `AGENT_COORDINATION_V2_PLAN` decision **D4** (its own
numbering, not this file's `D4`) allocates decisions from one monotonic `mu_coord` sequence (`next_decision_id`), which the
plan's §7 asked to be recorded here: once the plane is live, `python3 -m tools.agent_board_post --append-decisions` with the
bridge active takes the next free number from that sequence instead of a D42 block, and `D100`–`D102` keep their numbers. The
two blocks above still govern a session that posts with the bridge off (the `--decision` peek and the block refusal), so
nothing changes until the cutover, and no decision is renumbered by this note.
Letter prefixes (`DP2-1`, `D-PC2-01`) were rejected: they break the `### D<n>` shape the file and its readers use.
**Evidence.** The collision itself (`main`'s D41 is the tuning loop's launch route, `7ae2a230`; the branch's D41 is PC-2's
placement decision), and JR's ruling above.

---

### D43 · What may two Madden boxes do at the same time?
**DECIDED 2026-11-20 (JR: "yes i agree").** PC-2 is verified as a second Madden seat, so the PC is no longer one serial resource.
**Claims become per box — `CLAIM · Madden PC-1` and `CLAIM · Madden PC-2`** — independent and first-wins within each box — and
the concurrency rule is:
- **Never on both, at any time:** `pipeline.watch_save` (it is the single writer of league weeks and owns the real database), a
  league-office run against `madden_mu2026`, and **the same save file**.
- **Both boxes, freely:** tuning/supersim loops on `CAREER-TUNE-*` clones (one run per box, distinct clone names per box);
  `madden_pilot` jobs on clones (boot, advance, sim, capture, spike); acceptance walks; capture/OCR; and MMC pack installs (each
  box has its own `ModData` and manager config).
- **PC-1 by default:** builds and audits — PC-2 shares the same model quota, so moving them buys nothing — with PC-2 free to take
  one when PC-1 is blocked.
**The one hard invariant: one writer of league weeks, and it is PC-1.** Everything else is per-box state.
**Evidence.** JR's verification that PC-2 acts as a second Madden seat (2026-11-20), PC-2's own placement decision (now D100),
and the queue that motivated it — the tuning loop holds one box for 2–2.5 h at a time while capture, acceptance and a shadow
season wait.

---

### D44 · May PC-2 write a database of its own, for the shadow season?
**DECIDED 2026-11-20 (JR: "Yes give PC-2 its own scratch/shadow DB").** **PC-2 gets a dedicated database on PC-1's Postgres** —
**`madden_tune_p5_shadow`** — so the long P5 shadow season can run on the second box without touching anything PC-1 owns.
**The rules that make it safe:**
- **Writes:** PC-2 may write **only** `madden_tune_p5_shadow` and scratch databases it creates itself (`mu_scratch_<label>_test`,
  dropped when done). **Never** `madden_mu2026` (the real franchise), **never** `madden_tune_p5_02` (the applied-identities league),
  never a `CAREER-MU*` save. The single-writer invariant of D43 is untouched: `pipeline.watch_save` stays PC-1's.
- **The identity import is re-run, not copied.** A lifecycle manifest is bound to the database's own export hash, so a fresh
  database needs its own `export → preview --existing → apply → bind-players → producers flush`, from the same approved artifacts
  (`data/tuning/seasons/p5-02/classifications.json`, `cutoff.json`, the snapshot) — not a copy of p5_02's tables.
- **The save is a clone** of the patched `CAREER-MU2026` (`c3cb82f7…`, D40), simmed on PC-2 with `Mu Test` on the **MMC** route
  (D41), and read back with `pc_save_reader.mjs`.
- **Hand-back:** PC-1 reads the database directly, so the shadow results need no file transfer; PC-2 posts receipts and hands its
  commits to the PC-1 orchestrator to merge (D100).
**Why it is worth a database rather than squeezing it onto PC-1:** the shadow season is hours of sim plus a full identity import,
which is exactly the job that cannot share a box with the tuning loop — and it is the measurement P5-02's applied identities have
been waiting on since the 4,639 envelopes were drained.
**Evidence.** JR's ruling; `docs/reference/P5_01_SHADOW_GATE.md` (the gate and its feature-mode method), `TUNING_LEAGUE.md`
(the identity import), and D40/D41/D43 for the lineage, the launch route and the two-box rules.

---

---

### D100 · How PC-2 lives next to PC-1 — one account, offline, and which saves it runs on
**DECIDED 2026-11-20 (JR: "there's no point in sharing builder and auditor work across devices, they use the same quota so
they might as well stay on the other PC. Hand commits back to the PC1 orchestrator to merge. You can read the live DB. First
claim wins, but they can run concurrently, so it shouldn't matter." — then "I've found a way to ensure PC2's madden stays
offline, I have a firewall built around all EA processes" and "park them" / "we need to reclone MUBASE and MU2026 from PC1,
they have been updated, and we need them as our base files".)**
**The rules.** Builder and auditor work stays on PC-1 (the quota is shared, so a second device adds nothing); a PC-2 session
lands work as a **branch push for the PC-1 orchestrator to merge** and never fast-forwards `main` itself; the live database is
**readable** from PC-2 and never written; PC-1's tree, pack library, saves and profile are read-only to PC-2; every launch is
announced and **first claim wins**, with both boxes allowed to run at once; neither session types into the other's window.
Written as `PC2_RUNBOOK.md` §0.
**Why the account is no longer a constraint.** PC-2 runs Madden **offline behind a firewall around EA's processes**, so the
`EC:10007`/`EC:10610` contention is one-way: a PC-1 launch still kicks PC-2's client to offline, a PC-2 launch does not reach
PC-1. Measured 2026-11-20 09:05 (`Unable to connect … EC:10610` → `Continue with local data` → title screen), which also means
**EA cloud sync cannot run from PC-2** while it stays offline.
**Which saves PC-2 runs on.** The 54 files EA had mirrored onto PC-2 are **parked** (`Documents\Madden NFL 27\pc1-saves-20261120\`),
not deleted, and PC-2's folder now holds only fresh copies of PC-1's **updated** bases, hash-checked:
`CAREER-MUBASE` `bbac3b78…` (also the pinned `data/baselines/CAREER-MUBASE.sha256`) and `CAREER-MU2026` `c3cb82f7…`, copied
2026-11-20 09:2x. Neither autosave nor any `PROFILE-MADDEN` is ever copied; PC-2 lets Madden create its own profile on the next
launch. The acceptance exit is settled too (D2): on `GAME_PREGAME_READY` the run **ends on the card** and the game is closed
gracefully, then `advance --auto` starts from the franchise list (`PC2_RUNBOOK.md` §7).

---


### D45 · Franchise Mod 2.2's supersim data — accept it as shipped, or tune it?
**DECIDED 2026-11-24 (JR: "We can accept it as shipped").** **2.2 is accepted untouched.** On a cleaned pack — `M27_Unlockedv84B`
removed, which had been skewing the sim — 2.2's own values score **0.205** against the **0.210** gate, and the only fair tuning
iterations (4–6, compared against 0.205) were all **worse**. `audit-c1`'s read is that the six-field space is near-optimal as
shipped, and JR has taken it.
**The caveat this acceptance carries, recorded so nobody later reads it as certified:** the 0.205 is **one season, one sample**, and
the gate margin (0.005) sits **inside the ~0.02 noise**. The `--repeats 3` confirmation was started on 2026-11-21 and produced no
scored iteration. **Coverage is also partial:** the verified run reached week 7, later runs simmed to the regular-season end, and
there is still no full season, no offseason stage and no *played* game. Those two gaps are the first jobs handed to PC-2
(2026-11-24), and this decision stands either way: **no tuning is planned**.
**Evidence.** `M-2442` (the clean-pack 0.205 and the void iters), `M-2468` (the coverage plan), `MADDEN_FAILURES.md` §8 (the unlock
mod as the cause), `data/tuning/runs/sb22-narrow/{log.jsonl,state.json}` (`best: 0.205`).

---

### D101 · What is Tier T for, and against which photos is it scored?
**DECIDED 2026-11-24 (JR, chat: "1) Tier T is only for generated players. 2) AI target photos should win. Real players already have facescans. 3) Keep Q2(c) as written.")**

**Tier T is for generated players only.** The likeness gate exists to check the cyberfaces the pipeline builds for **generated** players, not to reproduce real men. **Real players already have facescans**, so a cohort of real players — `buf_12`'s twelve Bills — is not a Tier T target, and a render-vs-real-photo cosine (0.148/0.141 on `buf_12`, M-2449) measured the wrong question rather than a poor mod.

**The AI target photos win.** The likeness target is the **AI face** the build is meant to reproduce — the `static/players` headshots (which measure 0.045 against the real men, M-2541). Scoring against real ESPN photos is retired for Tier T.

**So the floor is re-derived, not inherited.** 0.35 was calibrated on **real-photo** scans (17 shipped scans: genuine mean 0.49, rank-1 17/17, but 5 of the 17 fall under 0.35). For AI targets the floor must come from **AI-vs-render** pairs through the same render-and-crop path (`facescan_build calibrate`), and 0.35 does not carry over until that measurement says what a good AI-target score is.

**D33 Q2(c) stands as written: compatibility ranks ahead of likeness.** Shape-aware matching is applied **inside** the tone bucket, not ahead of compatibility, so `match.py`'s likeness-first `_rank_key` (`199055b3`, audit-c1 M-2542 F2) **was reverted, landed on `main` in `9890cf87`** (2026-11-24, `builder-102`, M-2576; rechecked CLOSED at M-2580) — the decision was not amended to fit the code.

**What this leaves standing from the PC-2 work.** The `buf_12` in-game captures are no longer Tier T evidence, but two results survive and are recorded: the **capture route works** (load → ring → roster page → row → card → editor → APPEARANCE, M-2447) and the **Blender → Madden conversion is faithful** (Blender render 0.167 → in-game 0.148, M-2449), so a likeness failure measured on a correct cohort is a construction question, not a conversion one.

---

### D46 · Tier T's likeness floor — keep 0.35, or give Tier T its own 0.32?
**DECIDED 2026-11-24 (JR: "It should take its own 0.32").** **Tier T gets its own floor constant, 0.32**, instead of inheriting
the 0.35 calibrated on a different question. The old 0.35 came from **real photo** scans (17 shipped scans: genuine mean 0.4918,
rank-1 17/17, but 5 of the 17 sat under 0.35); per **D101** Tier T now scores **generated** players against **AI target photos**, so
the anchor has to be re-derived and 0.32 is JR's call for it.
**What the measurement says, and the caveat attached.** On **28 AI-target pairs**: unpainted mean **0.1256** (rank-1 7/28), painted
**0.3888** (rank 1 of 28 for every player; the 0.2172 figure is `buf_12`'s twelve **real** players, which D101 says is not a Tier T pass rate) — so the painting carries most of the likeness, and the floor sits above what an unpainted donor reaches. **The
conversion to in-game is −11.4%**, so these are Blender numbers: **the in-game floor is still owed one measurement on the build that
ships**, and the constant may need re-stating then. The real-photo anchor stays untouched beside it (`calibration.json`,
`photos.json`), because that is what proved the metric at all.
**Evidence.** `M-2575` (the AI-target calibration and the conversion), `M-2541`/`M-2551` (the painter and eyes that moved the
numbers), D101, `headshots/facescan/calibrate.py`, `tools/facescan_build.TIER_T_FLOOR`.

---

### D102 · Do we maintain the mods we depend on, or wait for the author's builds?
**DECIDED 2026-11-24 (JR, chat: "3) Yes" to "whether rebuilding our mods per game build becomes a standing job").**

**The mods Project Mu's league work depends on are maintained in-house and rebuilt for every game build** — we do not wait for an author's build to unblock our own runs. A **standing maintained-mods inventory** is the deliverable: for each mod we depend on, its name and source, its **rebuild recipe** (which assets it touches, how it is regenerated), and the **verification** that proves the rebuilt file is the one applied and behaves like its reference.

**Why now.** `FranchiseMod2.2` broke twice in one week on game updates — 3487906 and again 3487916 — and each break stopped tuning, the P5 shadow seasons, 2.2's coverage and Tier T's in-game half for days while a third party was asked for a build. That is a structural dependency on someone else's binary for our own measurement, and it is what the last week was lost to.

**What it covers first:** `Mu_FranchiseOnly` and `Mu_Buf12` (both already rebuilt for 3487916 by `new-build-recovery`, M-2614), and `FranchiseMod2.2`, whose rebuild is scoped in M-2614's staged plan: a spike repacking three to five assets including one of the three changed fields, applied and **read back**; then the full **159-asset** repack, scripted from the existing read and verified by a season against the **0.205** reference. Until that verification lands, `FranchiseMod2.2` stays **off** and everything needing a league stays paused.

**What it changes in practice:** an update no longer means "ask for a build and wait"; it means re-running our own rebuild against the new head, re-pinning, and proving the applied tree — the same receipt rule `PC2_RUNBOOK.md` §2 now carries. The inventory itself belongs beside `docs/reference/MOD_BUILDING.md` (or in its own page) and is a builder's document, not this session's.

---

---

### D47 · Franchise Mod — is our supersim-half repack enough to restart league runs?
**DECIDED 2026-11-28 (JR: "fine to wait until the mod is completely ported over to restart league runs").** **League runs stay paused
until the franchise mod is ported completely** — not just the sim half. No P5 shadow season, no `/tune supersim`, no scored season
resumes on a partially ported mod.
**Where the port stands.** `78b45942` builds `franchise_supersim_b3487916` — **157 touched EBX assets, 2,184 ops, 82,025 B** — and it
applied cleanly in `Mu Bench` with the value read-back. That is the **supersim half only**: `audit-h`'s F1 (M-2663) is that
`FranchiseMod2.2` also carries **non-supersim payloads** — legacy XML, FTC and Lua — which no one has inventoried yet, so what the
complete port must reproduce is currently unknown.
**Next unit.** **Inventory the rest of the release, then port it**, using the same owned-build method that worked for the EBX half.
That inventory is offline work on the `.fbmod` we already hold — no PC, no season — and it is what turns "the sim half" into "the
mod".
**Caveat to carry.** The values in our repack are **ours now** and unmeasured: the 0.205 reference was Sabos' 2.2 on the old build,
so the first league run after the port is a **measurement**, not a tuning pass.
**Evidence.** `78b45942`, `FRANCHISE_REPACK_SPIKE.md`, M-2663 (F1), M-2256/M-2663 for the applied proof, `M-2703`.

---

### D48 · Franchise Mod — unblock league runs on our supersim-only repack while waiting on a public 3487916+ release?
**DECIDED 2026-11-28 (JR: "For one I don't have contact with any mod creators so asking them for a release or a playtest export is not feasible. ... Lets go C.").** **Supersedes D47's pause:** P4/P5 league runs are **unblocked on our audited supersim-only repack `franchise_supersim_b3487916`** (`78b45942`, PASSed by `audit-h2` M-2734 — all 157 field-diff `supersim*` EBX / 2,184 ops) while we wait passively for a public `3487916+` Sabos release.
**Why D47 was revised.** The full inventory (`f0a3b41e`, refined in `fe859485` per `audit-c1` M-2729) proved the remaining 275 legacy payloads (264 playbook XMLs — 156 off + 108 def — 4 `.ftc` binaries, 7 AI `.lua` scripts) are all `FMENC001`-encrypted with no plaintext on disk, no surviving `3487906` `ModData`, and no author contact to request a `3487916` build or plaintext export; project rules forbid decrypting another author's `.fbmod`. Supersim EBX governs simmed-week stats (what P4/P5 measure), whereas playbooks/Lua primarily govern live playcalling/AI and Mu's V2 engines already own progression, contracts, depth charts, and transactions.
**Standing rules for the resumed runs.** (1) The **first league run on `Mu_FranchiseSupersimB3487916.fbmod` is a baseline measurement** against the `0.210` gate, not a tuning pass (the `0.205` reference belonged to full Sabos 2.2 on build `3487906`). (2) `Mu Base` stays untouched until JR accepts the measurement (D16); run in `Mu Bench` (already proven `18/18` on PC-1 with `2,184/2,184` CAS read-back) or `Mu Tune`. (3) If a public `3487916+` Sabos release drops later, capture its applied legacy payloads out of `ModData` before the next Madden patch, and run the one-file `import-legacy` probe per kind (`audit-c1` M-2729/M-2740) as the first gate.
**Evidence.** D47 (`831028b1`), `78b45942` + `audit-h2` M-2734 PASS, `f0a3b41e` + `fe859485` (`docs/reference/FRANCHISE_MOD_2_2_INVENTORY.md`), `audit-c1` M-2729/M-2740.

---

### D49 · Gemini Developer API retirement — OpenCode Go transport only, local embeddings, local/subscription images, voice_cast retired
**DECIDED 2026-12-16 — JR answered Q1–Q10 = A (HANDOFF M-5262), retiring the paid Gemini Developer API from Project Mu.**
The inventory is `docs/reference/GEMINI_API_RETIREMENT_AUDIT.md` and the build plan is
`docs/done/GEMINI_API_RETIREMENT_PLAN.md`. The answers:
- **Q1 = A (keep `google-genai` as the OpenCode Go transport only):** `google-genai` stays solely as the transport to
  OpenCode Go (`https://opencode.ai/inference/go/google`, `x-opencode-session`, `OPENCODE_GO_API_KEY`; `google.genai.types`
  config types are allowed for that Go client only). Every Google-endpoint client, `GEMINI_API_KEY`/`GOOGLE_API_KEY`
  read, paid Gemini model id/pricing/route and `call_gemini`/`GeminiText`/`gemini_client`/`gemini_loop` seam is removed.
  No paid API calls anywhere.
- **Q2 = A (local embeddings):** `newsroom/league_memory.py` uses a local Ollama embedding model, default
  `qwen3-embedding:0.6b` (1024-dim), keyless, failing closed with `LocalEmbeddingError` ("local embedding unavailable");
  no paid embedding fallback. No model download now and no live re-index now — the re-index/ops step is documented for
  after the PC switch.
- **Q3 = A (images/headshots):** local ComfyUI is the headshot path (`LOCAL_HEADSHOT_BACKEND`); the Codex subscription
  image tool (`gpt-image-2.5-sunburst`, `tools/headshot_batch_codex.py` pattern) and Antigravity subscription are allowed
  alternatives; never paid Gemini/OpenAI API keys or tokens. Draft-class base heads come from CFB 27 players, so draft
  headshots may be generated ahead of the canonical Madden franchise; canonical cast uses its approved appearance sheets.
  `nano-banana-3` stays Antigravity subscription provenance.
- **Q4 = A (`voice_cast` retired):** `tools/voice_cast/` and its seven tests are retired/deleted; D34 (Gemini 3.8 TTS for
  the named cast) is superseded/retired; local Kokoro remains the future local voice route. Git-ignored `data/voice_cast/`
  artifacts are left untouched (no automatic delete).
- **Q5 = A (docs/history policy):** eliminate Gemini Developer API references from active code/config/spec/README/env/tests/
  help/active docs and future `not_started` plans; add dated retired notes; keep immutable historical docs and evidence
  (including `docs/done/**`, sample outputs, historical measurement/audit docs) as dated history without rewriting their
  numbers; `docs/OPEN_MODEL_RESEARCH.md` carries an archive/superseded banner; the literal U9 scrub is not run.
- **Q6 = A (bare `gemini` CLI retired):** the bare `gemini` CLI spawn route and legacy `GEMINI.md` were removed by the
  orchestrator in wave 1; `AGENTS.md` -> `CLAUDE.md` stays; all Antigravity `gemini-4-*` `agy`/`agy2` routes, skills and
  tooling stay.
- **Q7 = A (appearance packets):** `nano-banana-3` provenance stays as the Antigravity subscription label (canonical
  status/hashes untouched); AI Studio/Gemini web appearance-packet wording is replaced by local ComfyUI or Antigravity
  subscription workflow instructions.
- **Q8 = A (defaults/fallback):** default text provider is OpenCode Go (`glm-5.3-flash`, `MU_GO_TEXT_MODEL`); local Ollama
  is explicit; no automatic fallback between providers (a Go/Ollama failure raises or falls to the site template, never a
  paid API).
- **Q9 = A (local `.env`/`MuPhone`):** removing the local `.env` `GEMINI_API_KEY` line is an ops step after code cleanup
  (not committed; `.env` is not read or printed); `MuPhone/` stays untouched.
- **Q10 = A (D5 router/gemini_loop):** `newsroom/tool_loop/gemini_loop.py` and `router.py` were deleted with their
  Gemini/router tests; `openai_loop.py` and the Go-only `go_transport.py` remain.
**Amends D3; supersedes D34.** D17's Gemini-route timing record stays as dated history.

---

### D50 · Close the trained-model pilot path (T-05)
**DECIDED 2026-12-17 — "based on the performance of the full season sim training a model for edge cases that only came about when building and debugging is kind of unnecessary at this point, we should close that path" (JR, chat).**

- **Close the trained-model pilot path (T-05, Madden pilot state-reader LoRA):** do not run Phase 1/Colab training; close the pilot path as unnecessary now that the full-season sim works on the deterministic pilot.
- **Keep existing Phase 0 artifacts/code/spec as reference** (no deletion; git-ignored `data/experiments/pilot_state_reader/` stays).
- **Other trained-model projects** (embeddings, fact-gate triage, short-form voice LoRA, Kokoro accent) remain parked per D3.
- **Separate:** T-20 agentic pilot (deterministic kernel + optional VLM, no training) continues.
- Revisit only if JR reopens the path.

---

### D51 · P8-13 recovered presentation assets — Option 2 vanilla-template mapping
**DECIDED 2026-12-17 — "option 2" (JR chat, in reply to "what are those assets").**

**P8-13 recovered presentation assets — use Option 2 (vanilla-template mapping)** for the **122 recovered_mod specs** in the owned `Mu_Presentation.fbmod` manifest (98 `ebx_clone` + 24 `texture_clone`: 60 font-style EBX, 21 scorebug EBX, 13 quarter-card EBX, 7 CBS ticker EBX; 12 CBS + 11 FOX scorebug textures + 3 FOX quarter-card textures) instead of approving an MmcHarness raw recovered-baseline import path. Provenance stays vanilla-derived/rebuilt; recovered-baseline payloads are not imported into the owned mod. Ruling under D1.

---

### D52 · P8-13 remaining 50 assets — Mu-owned replacements
**DECIDED 2026-12-17 — "Yes we should generate Mu owned replacements for all 50" (JR, chat).**

**P8-13 remaining 50 unmapped assets — generate Mu-owned replacements for all 50** (26 EBX: 13 scorebug widgets, 3 ticker, 10 quarter-card EBX; 24 textures: 12 CBS HUD + 9 FOX HUD + 3 FOX quarter-card). No recovered-baseline payload import; authored/generated Mu-owned recipes/assets under owned `mu/presentation/...` destinations, preserving D51 Option 2 provenance and D35/owned-prefix/readback gates. Follow-up to D51.

---

### D53 · Start slate kept; separate opinion desk (Option B hybrid) adopted
**DECIDED 2026-12-17 — "wait no we still want to keep the existing slate, the conversation about opinions was about how much we should be growing the weekly slate, or running the full slate during 2026-2033 so that in 2034 everyone has robust opinions. For opinion options, lets do B, hybrid and a separate opinions desk" (JR, chat).**

- **Keep the existing article slate** for 2026–2033 (no reduction to Option A/D minimal articles); the slate discussion was about whether to grow/run the full weekly slate for persona opinions by 2034.
- **Adopt Option B (hybrid) with a separate opinion desk** for CPU teams: weekly structured, validated, provenance-tagged takes/picks/season-calls/about for all 201 accounts from a frozen facts packet, stored as memory/opinion ledger, never used as article evidence; existing article generation stays independent and fact-gated; take-first (C) not adopted before a held-out blind test.
- Cost: existing full slate + desk (~$3–7/season list add-on); full-slate cost remains the main allowance item and pacing/model choice must fit Go limits (no paid API).

---

### D54 · Canonical quote ledger replaces T-13 quote policy
**DECIDED 2026-12-17 — "This replaces T-13 entirely, it should come from the quote ledger" (JR, chat, on the T-13 voiced-media/provenance question).**

- **Canonical quote ledger replaces T-13's quote-invention/voiced-media policy entirely.** Quotes in articles, social, beat and voiced media must come from the canonical quote ledger/transcripts (head-coach press transcripts plus Mu-owned simulated player/coordinator/GM quote bank generated from facts + persona), never invented named quotes.
- Writers read quotes via a ledger tool/brief block and may quote only verbatim from the ledger; if no quote exists they paraphrase/analyse (or anonymous non-quoted colour if allowed). Deterministic gate enforces ledger-only named quoting; `voiced_safe` derives from ledger source.
- The separate T-13 voiced-media policy question is superseded; T-13 deterministic grounding checks remain in force as part of the gate until the ledger integration replaces them.

---

### D55 · Default article writer — switch from GLM-5.3-Flash to Muse Ember 1.1
**DECIDED 2026-12-18 — JR's blind read of the model-cast packet (`docs/in_progress/MODEL_CAST_BLIND_TEST_2026-12-17.md` §7, commit `087e9419`) ranked A > B > C > D: Muse Ember 1.1 1st, Hy4 Flash 2nd, GLM-5.3 3rd, GLM-5.3-Flash 4th (worst).**
- **Switch:** the default article writer in `newsroom/model_default.py` (`DEFAULT_WRITER_MODEL`) changes from `glm-5.3-flash` to `muse-ember-1.1`; `NEWSROOM_MODEL` still overrides it. Every article path (weekly national/fantasy slate, offseason package, custom commissions, `classify_prompt`) follows `DEFAULT_WRITER_MODEL`; non-article sites (fact gate, Agent Wire, memory, press, opinion desk, quote desk, compare tools, dossier experiment) keep their own defaults.
- **Go routing/pricing/allowance plumbing:** `engines/llm_provider.MODEL_PRICES` lists list price $0.07 in / $0.002 cached read / $0.35 out per 1M tokens (Go catalogue 2026-12-17; the blind test recorded list $0.0066 for the 2036 W18 Hero run); `tools/go_usage.py` has `MODEL_MONTHLY_LIMITS` with the live Go limit **$60/month** and `--model muse-ember-1.1` fills the ledger limit; `tools/article_model_compare.PRICES` carries `muse-ember-1.1` beside `hy4-flash`.
- **Caveats:** Go limit $60/month; **not ZDR**; limited regions. The blind test is one frozen Hero Slot assignment (2036 W18 `MACRO_SLATE_RECAP`, ROSENTHAL) and one draw per model — not a cross-slot verdict; the forced-template prompt questions stay with the separate prompt-realism track.
- **Runner-up:** `hy4-flash` (2nd; Go limit $100, ZDR, lowest normalized allowance); GLM-5.3 3rd; GLM-5.3-Flash 4th.
- **Evidence:** `docs/in_progress/MODEL_CAST_BLIND_TEST_2026-12-17.md` §7, `docs/in_progress/MODEL_OPTIONS_DEC2026.md` §4.1, `087e9419`, `verify_output/model_compare/20261217_model_cast_blind/go_models_catalogue.json`.
**Reverses by** setting `NEWSROOM_MODEL` or editing the default string in `newsroom/model_default.py`.

---

### D56 · Primary-auditor tier on OpenCode Go (Kimi K3.1 Pro, Qwen4 Max, GLM-5.3, MiniMax M4)
**DECIDED 2026-12-18 — JR's decision establishing the new primary-auditor tier on OpenCode Go (HANDOFF M-6085).**

- **Kimi K3.1 Pro** (`kimi-k3.1-pro`, Go limit **$60/month**): **default primary auditor for complex work** — the initial audit of complex, multi-file or behavioral work. Findings go to a builder; after the builder fixes them, **Qwen4 Max** does a strict-scope recheck.
- **Qwen4 Max** (`qwen4-max`, Go limit **$15/month**): **default strict-scope rechecker**. After a builder fixes Kimi or MiniMax findings, Qwen verifies every filed finding was actually fixed (regression/golden checks, expected values) **and** looks for logic/data bugs Kimi (or MiniMax) missed. Strict scope means the changed commit diff, the original finding list and the relevant tests — never a whole-repo re-audit. If Qwen finds any remaining issue or a missed logic/data bug, it launches a **new, fresh builder session** (never re-arm an old builder), then Qwen rechecks again.
- **GLM-5.3** (`glm-5.3`, Go limit **$200/month**): auditor for **small, self-contained standalone builder tasks whose blast radius is properly captured by the golden path** — config tweaks, wiring, simple scripts, simple changes. Single-pass review/rubber stamp. Explicit routing criteria/checklist and fail-safe: if the blast radius is not covered by existing golden-path tests/fixtures, or the scope is uncertain/behavioral/schema/shared-prompt/cross-cutting, route to the **Kimi complex tier** instead. If GLM-5.3 finds issues, a builder fixes them and GLM-5.3 rechecks (escalate if the scope grew).
  - **Happy path definition (JR via orchestrator-19, M-6087):** the ordinary, error-free canonical route with expected inputs, where existing tests/fixtures/golden files/receipts already define what success looks like — **not** "does it look right" and not tuning/design/editorial quality. It covers: (1) the canonical week-to-week franchise/simming loop — advancing a week, save header/read, ingest, engines, league office, media, weekly freeze/rollover — running cleanly and producing expected outputs/receipts (not judging sim realism/balance); (2) engines running — every weekly/offseason engine completes its normal route and writes expected tables/rows/order/contracts, existing fixtures/golden checks pass (**tuning logic, formulas/constants/balance validation is ABOVE GLM-5.3's pay grade** → Kimi/elite); (3) article/newsroom writer-flow happy path — compile prompt from canonical brief → writer/tool-loop path (fixture/stub or test model) → fact-gate/T-13 wiring → store/publish → site/API read with expected fields/provenance/receipts (prompt quality, slate realism, editorial judgment, fact-gate policy and model routing are **not** happy-path rubber stamps → Kimi/complex or JR); (4) database basic plumbing — additive migrations apply, `db.migrate status` clean, init_db mirror parity/readback, seed/query/CRUD/import paths return expected rows/types, backup/restore (not semantic/provenance redesign or complex migration logic → Kimi); (5) Mu Network/front-end/API — routes resolve, pages render, documented endpoint/JSON shapes, existing UI smoke/golden checks pass (visual/layout/UX judgment is **MiniMax M4** scope, not GLM); (6) config/wiring/simple scripts/CLI — config load/defaults/env precedence, wiring between existing components, simple deterministic scripts, receipt JSON shape, CLI flags when an existing golden-path test/fixture covers the blast radius; (7) **explicitly NOT GLM happy path:** tuning logic/constants/formulas; sim realism; prompt/model/fact-gate/quote-ledger policy; editorial/slate decisions; Opinion Desk semantics; non-additive/complex migrations; performance/concurrency/security; cross-cutting refactors; or any change whose touched path has no existing golden-path test/fixture to prove the blast radius.
  - **Practical audit-routing test (JR, M-6088) — exact wording in `.claude/skills/audit/SKILL.md`:**
    > **Practical audit-routing test:** can the builder's HANDOFF name the exact golden-path test/fixture/smoke and expected result, and is the change small/isolated with no behavior-policy or tuning judgment? **Yes → GLM-5.3 single-pass rubber stamp** (GLM-5.3 rechecks its own findings after builder fixes; escalate if scope grows). **UI / Mu Network / front-end / layout → MiniMax M4 (max reasoning)**. **No existing golden-path coverage, or any tuning/design/behavior-policy judgment → Kimi K3.1 Pro initial audit → fresh builder → Qwen4 Max strict-scope recheck** (new builder again if Qwen finds any issue or logic/data bug Kimi missed). **Elite Opus/Hydrogen/Codex only for really complex/in-depth work, large-scale repo reviews/refactors, Qwen-found Kimi misses, or repeated failed primary rounds.** If you cannot name the golden-path check that catches a regression, it is NOT a GLM-5.3 rubber-stamp task.
    The **repo-wide surface/commit-type taxonomy** from M-6089 is `docs/reference/AUDIT_ROUTING.md` + `tools/audit_routing.py` (`audit-routing-map`), and must stay aligned with these D56 tier rules (D56 wins on disagreement).
- **MiniMax M4** (`minimax-m4`, Go limit **$15/month**, **max reasoning**): specialist auditor for **Mu Network and any UI / front-end / layout commits** (scope paths in `.claude/skills/audit/SKILL.md`: `Mu_Network/**`, `static/**` UI assets/markup, UI layout/front-end source and tests). Findings go to a builder, then **Qwen4 Max strict recheck**.
- **Escalate to the elite tier — Opus 5.5, Hydrogen, Codex (with the existing Argon/Neon auditor routes: Gemini 4 Argon, Hydrogen and Neon, including the `agy2` account-2 twins) — ONLY for:** really complex/in-depth work, large-scale repo reviews or refactors, or when Qwen finds logic/data bugs Kimi missed (primary-tier failure) / repeated failed recheck loops.
- **Rules:** DeepSeek never audits; no session audits its own work. All primary-auditor models run on the **OpenCode Go subscription only** (no paid API / Extra Usage). A seeded Qwen/Kimi (or MiniMax/GLM-5.3) auditor must be allowed to spawn a fresh DeepSeek builder for fix rounds; the DeepSeek spawn guard allows it because their `MU_AGENT_CLASS` is the primary-auditor class, not `deepseek`.
- **Model routes, skills and launchers:** `tools/spawn_agent.sh <label> kimi|qwen|minimax|glm53` starts them as OpenCode Go sessions with no tmux window (`MU_AGENT_CLASS=kimi|qwen|minimax|glm53`, `MU_AGENT_MODEL`, `MU_OPENCODE_MODEL=opencode-go/<model>`); model skills live in `.claude/skills/primary-auditor/SKILL.md` and the tiered policy in `.claude/skills/audit/SKILL.md`; board inboxes are `kimi`, `qwen`, `minimax`, `glm53`. **MiniMax M4 runs at max reasoning** (Go catalogue default; do not lower it).
- **Pricing, limits and budget guardrails:** list prices from the Dec-17 Go catalogue (`verify_output/model_compare/20261217_model_cast_blind/go_models_catalogue.json`): `kimi-k3.1-pro` $2.00 in / $0.20 cached / $10.00 out per 1M; `qwen4-max` $1.50 / $0.075 / $4.50; `minimax-m4` $0.80 / $0.05 / $3.10; `glm-5.3` $1.40 / $0.26 / $4.40. They are added to `engines/llm_provider.MODEL_PRICES` and `tools/article_model_compare.PRICES`; `tools/go_usage.MODEL_MONTHLY_LIMITS` carries all four limits and `monthly_limit_for()` accepts `opencode-go/`, `opencode-go:`, `go:`/`go/` prefixes and a `:effort` suffix. Guardrails: strict-scope rechecks, pinned worktree diffs, small report/HANDOFF context, `python3 -m tools.go_usage --model <model>` before and after audits; Qwen's $15 limit and Kimi's $60 limit are tight against their list prices, so whole-repo contexts are not allowed.
**Reverses by** changing the routing table in `AGENTS.md` (`CLAUDE.md`), `docs/reference/AGENTS.md` and `.claude/skills/audit/SKILL.md`, and the launcher aliases in `tools/spawn_agent.sh`.

---

### D57 · Dynamic presentation mod must be complete before the canonical franchise
**DECIDED 2026-12-18 (scope and sequencing only), reported by orchestrator-19 in HANDOFF M-6134; JR's own words for the scope decision are not on record:** the dynamic presentation mod must be completely done before the canonical franchise, including the parts left out of current Build 1: dynamic movie/flow media (matchup/opening/replay/halftime videos + `prg_sizzle_flow_p`), CBS/FOX team logos, and CBS/FOX broadcast music. P2/P4 are on hold until the complete mod is built and accepted. The earlier HD/franchise-specific clip remaster remains the post-cut-over stretch unless JR says otherwise.

- **Complete mod = Build 1 + Build 1B + Build 2, built before canonical.** Build 1 as installed (`Mu_Presentation.fbmod` `a44b9cc8…` in `Mu Test` only, 226 specs, 0 movie/flow specs, `known_media_gaps` 25 owner paths / 49 specs) is the HUD/broadcast visual stack only and is **not** the acceptance build. The complete mod adds: **Build 1B** — the 49 in-place primetime media/flow specs (25 owner paths: 24 movie EBX owners + 24 linked chunks + `prg_sizzle_flow_p` merged chooser), the 14 CBS/FOX afternoon Presentation movie/video-background identities per network (28 movie EBX + 28 chunks, alias registry + routing graphs), and the v0.41/v0.42/v0.43 halftime routing fix (full + skip, TNF halftime flows); **Build 2** — CBS/FOX NFL Team Logos v1.4 (446 shared keys / 127 differing) and CBS/FOX Primetime Broadcast Music v1.4 (239 shared keys / 202 differing, 72 afternoon audio overlaps, SNF opening conflict, same-session audio switching proof). *Planner's breakdown, not part of JR's reported decision:* the Build 1B/2 unit split, the afternoon 14-identity lists, the halftime diagnosis and the TNF flow items are the planner's breakdown of the M-6134 handoff, not JR's own wording.
- **P2/P4 are on hold** until the complete mod is built and accepted; the Seat-1 acceptance matrix is run against the complete build's SHA, not the Build 1 `Mu Test` install; `Mu Base` and `data/presentation/production.json` stay untouched (`mode: "packs"`) until then.
- **Audit-cp F4 answer / D35 owner-path approval — DECIDED 2026-12-18 by JR (M-6162, relayed ~16:42 UTC; recheck basis M-6164):** asked directly whether he approves `Mu_Presentation.fbmod` overwriting the **25 enumerated in-place original EA movie/flow owner paths** (24 movie EBX owners + their 24 movie chunks + `shared.prg_sizzle_flow_p`) under D35's exact-path allow-list, JR answered **"Yes, I do approve."** This approves those 25 paths only, beside the 17 D35 original-identity paths (**42 exact paths total**; no prefix or wildcard); each overwrite is enumerated in the manifest/allow-list and recorded in the build receipt (`in_place_media_overwrites`, **25 rows — one per owner path — covering 49 specs**), and **`qa.csv` has 42 rows** (17 original-identity + 25 in-place overwrites, as D35 requires; the earlier "`qa.csv` stays 17" note is superseded). The conservative Build-1 default that recorded those 25 as `known_media_gaps` is superseded for the complete build only. This does not relax D35's owned-prefix rule or any other write restriction, does not authorize decrypting other authors' mods, and **does not cover any other original EA path**. The 42 paths do not include `UI/Screen/InGame/ScoreHud/ScoreHudWrapper` or `global/rime/rimefontconfig`, which Build 1 also edits; those two are among the 12 exact paths JR approved in M-6194 (next bullet).
- **Exact EA paths for Build 1/P1b + U1R/U2/U3 — APPROVED 2026-12-18 by JR (M-6194, relayed ~17:30 UTC; audit-cp M-6187 N1/report §4):** asked to approve the exact EA path list (Build 1 already edits `UI/Screen/InGame/ScoreHud/ScoreHudWrapper` and `global/rime/rimefontconfig` outside the 42; U1R/U2/U3 need the remaining paths), JR answered **"Yes, that's approved."** The 12 approved exact paths are: `UI/Screen/InGame/ScoreHud/ScoreHudWrapper`; `global/rime/rimefontconfig`; `Presentation/Banners/RimeBannerWidgetChooser`; `content/ui/BottomlineTicker/BottomlineTickerWrapper` (only if ticker is routed); `content/FMV/high_movies_brt` (table `5c7e0e7b8cf26f2d`); `content/broadcastgraphics/mograph/L3_PreGame_Matchup_MH/L3_PreGame_MatchUp_MH_Widget`; `content/broadcastgraphics/mograph/WipeReplay_In/WipeReplay_In_MH_Widget`; `content/broadcastgraphics/mograph/WipeReplay_Out/WipeReplay_Out_MH_Widget`; `content/broadcastgraphics/mograph/Bumper_HalftimeReport/Bumper_HalftimeReport_Widget`; `content/broadcastgraphics/mograph/LogoID/LogoID_MH_Widget`; `muse/broadcastpresentation/assets/packages/quarter/halftime_p`; `muse/broadcastpresentation/assets/packages/quarter/halftimeshow_p`. Each is approved for overwrite in the owned mod, to be added to the D35 exact-path allow-list and **`qa.csv` as used** (baseline 42 lines/rows; final = 42 + approved paths actually used; no wildcard/prefix). `hud-conference-route` and `res-clone --register-font` must check the exact-path allow-list (refusal/acceptance harness test). **Not approved yet:** unresolved table `a61c609867c777f9` (name its exact path before asking) and any 18 movie assets outside `mu/` (M-6178) — each still needs exact-path naming and JR approval before use.
- **Build 2 / complete-plan Q answers — DECIDED 2026-12-18 by JR (M-6190, relayed by orchestrator-19):** all Build 2 decisions answered: **D-B2-a** include all logos now (both networks' 2D `TeamLogosMH` per game, 3D libraries, identical night logo set — one complete pass); **D-B2-b** include everything, one big mod (all CBS/FOX music-pack audio incl. FOX 49 quarter-break songs ~197 MB / 196,916,992 B and CBS-only 8 samples; Presentation-only optional audio list 5 end-of-game + Super Bowl + weekly recap); **D-B2-c (c)** each night pack's own audio (TNF/SNF/MNF v2.3 per-night owned audio; per-night clones of the 51 conflicting samples + new `sound-clone` verb); **D-B2-d** exclude the music-pack `bumper_nfl_sn_high` SNF opening movie by default (keep Build 1B/night SNF opening; JR said "Keep it, I see no issue with that"; if JR meant keep the music-pack movie too, correct this); **D-B2-e** approve B2-0 PC recovery capture of the four source packs + flow/logo trace; **D-B2-f (a)** yes, personal-use recovered logo/audio import into the owned mod; **D-B2-g** yes, by exact enumerated B2-0 list the mod may overwrite the specific vanilla music flow paths B2-0 lists, each added by exact path to the allow-list. **Q1 (c):** extra PC capture for low-quality movie lookup, primetime day/dusk variants and postgame flows; include recovered and record genuinely absent as explicit gaps; retained high-quality CBS/FOX afternoon media incl. day/dusk + afternoon generic wipe included. **Q4 (a):** runtime-visible gaps only + rest documented known gaps (Thanksgiving MNF/SNF scorebug cut-off is already an accepted cosmetic gap — no unit; historical source-parity rows, TNF halftime, postseason/unknown-ID and unrecovered Q1 items explicit GAP rows). **Q5 (a):** all offline units + B2-0 capture first, then one complete build + one P2 acceptance + one P4 pass; early isolated PC spike only if music-switching needs it. **Q2/F1** approved earlier (M-6162: 25 in-place owner paths, 42 baseline paths/rows; "Yes, I do approve."); **Q6** remains stretch (D57). Authoritative text: complete plan §4.2/§4.2a and `DYNAMIC_PRESENTATION_LOGOS_MUSIC_PLAN.md`; U5 splits into U5a (one-logo L3 proof with a Mu-made test image, no D-B2-f) and U5b (full logo set after U5a + D-B2-a/D-B2-f), and U6 follows U5b with D-B2-b/c/d/f/g decided.
- **Sequencing / amend notes:** *Planner's notes:* this supersedes the earlier Q1 "Build 1 first / team logos & broadcast music are a separate conditional Build 2 follow-up" sequencing and the `OWNED_PRESENTATION_MOD_PLAN` D2/Build-1-scope notes that deferred logos/music/movies out of Build 1; Build 1's built 226-spec artifact and history stay as recorded. HD/franchise-specific clip remaster remains post-cut-over stretch unless JR says otherwise. The complete work breakdown, original-goal reconciliation table, P2 matrix updates and revised P4 sequencing are in `docs/in_progress/DYNAMIC_PRESENTATION_COMPLETE_PLAN.md` (HANDOFF M-6134); companion tracks are M-6135 `dyn-pres-media-flow`, M-6136 `dyn-pres-halftime` and M-6137 `dyn-pres-logos-music`.
*Planner's note:* **Reverses by** restoring the Build-1-only cut-over sequencing (Q1) and returning the 25 media owner paths to `known_media_gaps`; the M-6194 exact-path approval and M-6190 Build 2/Q answers are reversed by withdrawing those approvals; no source payload is deleted.

---

### D58 · Gemini Helium is the default Antigravity model on both accounts
**DECIDED 2026-12-18 — JR: ASTER ABL released Gemini Helium; it is now the go-to Antigravity model for both `agy` (account 1) and `agy2` (account 2), better and cheaper than Hydrogen, with extending quota.** `agy models` / `agy2 models` both list `gemini-helium-high` / `-xhigh` / `-medium` / `-low`; the default effort is **`gemini-helium-high`**.

- **Default model:** `gemini-helium-high` is the default on both Antigravity accounts, replacing the Hydrogen default on every live surface: `tools/spawn_agent.sh` (`hydrogen` and `hydrogen2` routes), `tools/agy_batch.sh`, `tools/agent_board_wake.py` (`DEFAULT_AGY_MODEL`), `tools/musage.py` (`AGY_MODEL` / `AGY2_MODEL` probes), and the live docs/skills.
- **Route and inbox names stay:** `hydrogen` / `hydrogen2` remain the `agy` / `agy2` route, class and board-inbox labels; `MU_HYDROGEN_MODEL` / `MU_HYDROGEN2_MODEL` and `MU_USAGE_AGY_MODEL` / `MU_USAGE_AGY2_MODEL` overrides are retained, and explicit Argon/Neon pins are unchanged. The older `gemini-4-hydrogen-*` ids still route to the `hydrogen` / `hydrogen2` classes.
- **Mapping:** model ids `gemini-helium-*` map to the `hydrogen` class/inbox and `gemini-helium2-*` (account-2 alias) to `hydrogen2` in `tools/agent_board_inbox.py`, `tools/agent_board_wake.py`, `tools/agent_board_post.py`, `tools/context_check.py`, `tools/mu_coord/migrate_board.py`, `tools/antigravity_usage.py` (`model_family("gemini-helium-*") == "hydrogen"`, keeping ledger rows and list-cost proxy consistent) and `tools/agy_batch.sh` (account-2 suffix stripping). `musage` rows stay account-level Gemini Models.
- **Evidence:** HANDOFF M-6211 (orchestrator-19); `agy models` / `agy2 models` verified by orchestrator-19 2026-12-18. **Reverses by** setting the Hydrogen default back in those tools/docs and restoring `MU_HYDROGEN_MODEL`/`MU_HYDROGEN2_MODEL` to `gemini-4-hydrogen-high`.

---

### D59 · Portrait route — Route 1 per-season pack + restart with opponents-only target list
**DECIDED 2026-12-18 by JR.** JR picked **Route 1 — per-season pack plus full Madden restart — with an opponents-only target list** (rather than the whole league) for the seasonal portrait route. Recorded in `docs/reference/PORTRAIT_HOTSWAP_RESEARCH.md` §5 (the three-route table and its caveats stay as history) and in `docs/done/SEASONAL_PORTRAIT_PLAN.md` §8 Q-Restart.

- **Pick:** Route 1, per-season portrait pack + full Madden restart (same-slot Route B), scoped to an **opponents-only target list**: the opponents' relevant players — both starters (offense and defense) of each week's opponent — per week (~22 players a week, ~374 a season, inside the free-slot budget), packed season-ahead into that season's pack. This removes the whole-league regeneration cost.
- **Reasoning as recorded:** Route 1 is the only proven whole-league path, needs no file patching against a moving layout, and the opponents-only list (roughly 22 players a week, ~374 a season, inside the free-slot budget) removes the whole-league regeneration cost.
- **Q7 is unchanged:** slots stay fixed for life; real-player slots only, never shared generics.
- **Routes 2 and 3 are held:** Route 2 (A's in-session swap) is reserved for opponents' starters only if restarts measure expensive; Route 3 (B's preloaded A/B slot) is skipped.
- **Reopen measurement (later-session task; shape only, not implemented):** recorded in `PORTRAIT_HOTSWAP_RESEARCH.md` §5.1 — a reboot counter over the pilot receipts (`data/pilot_runs/*/result.json` `job` values: launches and boot-games per week/season) and a season-transition leg timing breakdown (pack build, install, boot, league-office writes). Trigger to revisit Route 2: restarts clustering where they cannot be overlapped, or each costing minutes.

---

### D60 · Quote-ledger, opinion and persona policies; U4/T-20 deferred; fact-gate two-reader off
**DECIDED 2026-12-18 — JR's 2026-12-18 policy answers, relayed by orchestrator-19 (HANDOFF M-6243, M-6253, M-6261; recorded as D60 because D59 was allocated to the portrait route in `387b1e80` before this commit).**

- **Quote ledger — invented named quote surviving the one rewrite (D54):** **hold the article, remove the quote, then publish** — never publish a flagged article with the invented quote intact; the rewrite/hold/removal behavior is deterministic and tested.
- **Quote ledger — canonical sources:** existing canonical **GM trade rationale** (`gm_trade_proposals.rationale_a/b` on executed trades) and **public player statements** (`agent_loop_decisions` `kind='LEAK' AND visibility='public'` rows) are added to the canonical ledger as sources (`gm_trade_rationale`, `player_statement`) so they can be quoted verbatim.
- **Quote ledger — last season's quotes:** **yes, but only one prior season, heavily weighted toward the current season** (current season primary; one prior season allowed, strongly down-weighted; never older than one prior season or future seasons).
- **Opinion desk — off-record reporter memory:** **yes** — reporters may privately remember an off-record answer; it is stored/labelled off-record in reporter memory and kept out of desk prompts (never repeated/published) (M-6244).
- **Persona memory:** repeated/several takes on one team across weeks = **history where the newest stands** (not a conflict; history count kept; true same-window opposing-lean conflict semantics kept clear); **outlook, focus and relationships carry across seasons** (not reset empty in week 1); **one person's two accounts = one consistent set of takes** (no account-vs-account supersession; same-person accounts share one consistent take history) (M-6245).
- **U4 evidence-dossier live experiment:** **deferred / not run for now** — JR sees no extra value over already-built U0–U3; no budget unless a new ask.
- **T-20 agentic/VLM Madden pilot:** **deferred / not adopted** — JR sees it as unnecessary because weekly runs on the finished pipeline are well-defined; existing offline modules stay untouched with `MU_PILOT_AGENT=off`, no live shadow/fallback rollout, no endpoint/adoption work, no Go/model calls (M-6253 addendum; supersedes the earlier "description only / no policy change" note).
- **Fact Gate two-reader:** **left OFF for now** (JR, 2026-12-18; M-6261).

---

### D61 · Mod-update watcher live-use decisions
**DECIDED 2026-12-18 — JR's mod-update watcher live-use decisions, relayed by orchestrator-19 (HANDOFF M-6260; M-6261; recorded as D61 because D59 was taken by the portrait route and D60 by the quote-ledger policy answers).**

- **Live PC use:** granted for the watcher once it is deployed on the new PC (PC-1 is being migrated; do not create a Task Scheduler task on PC-1).
- **Q1 cadence/source:** run **daily**, starting by checking whether a Madden update has been **posted** on EA's official Madden 27 news/updates page (`https://www.ea.com/games/madden-nfl/madden-nfl-27/news`, configurable URL, stdlib/injectable fetcher, no paid Google API). Parse the newest Title Update entry (title/date/url/content fingerprint) into baseline/state; a new update post triggers the updater, then `MmcHarness info` is authoritative when the PC is free (if the game is not actually patched, record pending and wait/retry; the post alone is not proof to rebuild). With no new update post, do not probe or launch anything; local filesystem hints stay secondary.
- **Q2 auto-post:** on **`UPDATE_CONFIRMED`**, automatically post the composed board QUESTION (and ntfy preview/send per existing hooks), with no manual `--post` needed in the live runner once deployed.
- **Q3 auto-rebuild:** on a confirmed update, when the PC is free (coord leases/process check clear) and SDK/cache state is current (if `WRITER_BLOCKED`/SDK update is needed, ask on the board and wait for JR's vanilla-launch + MMC Update Profile SDK click; never launch the game), automatically run the planned rebuild commands for affected mods (harness build/check), not just list them. Keep pack swap/apply and baseline acceptance gated/report-only unless already safe/dry-run; record rebuild receipts/results and blockers.
- **Q4 third-party mods:** if a patch breaks/stales a third-party mod that has a readable recipe, try to rebuild it too (planner includes any mod with a recipe, not only Mu-owned); mods with no readable recipe still go to board QUESTION/manual.
- **Thin live runner and PC-2 scaffolding:** wire a real runner module/CLI path: daily web update check -> state/save -> only on update candidate/local hint confirm PC-free -> claim short `pc:pc1`/`harness` lease while probing -> `MmcHarness info` -> classify/audit -> auto-post QUESTION on confirmed -> auto-rebuild when PC free/SDK clear -> plan swap/notify -> release lease -> state/telemetry. Fail closed on missing coord DB or busy; never touches saves/Postgres; dry-run/testable with injectable fetcher, harness receipt and poster. Provide reusable scheduler/task scaffolding for the new PC (Windows Task Scheduler XML and/or `schtasks`/cron install command generator, daily schedule, paths/working-dir/repo placeholders, dry-run render command that creates nothing) and deployment notes; create no task on PC-1.

---

**Status of the decisions: all decided (D1–D61 on PC-1, D100–D102 on PC-2).** D59 is the portrait-route pick; D60 records JR's 2026-12-18 quote-ledger, opinion-desk, persona-memory, U4/T-20 and fact-gate two-reader answers, and D61 the mod-update watcher live-use decisions. D29–D33 record JR's 2026-11-14/16/17 answers to the P8-12 §6questions, the counterpart-memory F-4 off-the-record question, the regional-accent PoC, press-facts INF-1 and Tier T's Q1/Q2/Q4. Two
new-work proposals remain open for planning, not decisions: (i) special interview types beyond post-game
(preseason/postseason), (ii) a comprehensive art audit of newsroom article types — both posted to the board M-1554
for orchestrator-3 to spawn up to Hydrogen `/propose` sessions.
