# Model cast blind test — 2026-12-17

**Date:** 2026-12-17
**Session:** `model-cast-blind-test` (`deepseek-v4.1-flash`, OpenCode Go) under HANDOFF M-5701 from `orchestrator-19` for JR's 2026-12-17 proposal: one frozen article assignment, same data/prompt/tools, across the Go candidate cast; JR blind-reads the outputs.
**Status:** Run complete; automated metrics recorded below **before JR's blind read**. JR's blind read is recorded in **§7** (2026-12-18: **A > B > C > D**). No automatic model switch from this test — any writer-model change is JR's decision. **JR's 2026-12-18 decision: switch the default article writer to `muse-ember-1.1` (D55; §7).**

---

## 1. Frozen assignment

- **Slot:** Hero Slot — `MACRO_SLATE_RECAP` ("The Macro Slate Recap"), season **2036**, week **18** (retrospective of the completed Week 17 slate).
- **Writer / persona:** Gregg Rosenthal (`@greggrosenthal`, `ROSENTHAL`).
- **Prompt:** one compiled assignment frozen as `prompts.json` — same system instruction (30,926 chars), same task instruction + JSON brief (47,483 chars), same **49 writer tool schemas** and policy for every model.
- **Frozen prompt sha256:** `c4d22b76167fd24d84cf6596c65d85da5fbc03be66eebf6824094751e902be3c`.
- **Data:** read-only `madden_2036` archive (all libpq connections forced read-only via `use_database_read_only` / `PGOPTIONS default_transaction_read_only=on`). Writer capture path: `tools/article_model_compare.py` `plan_jobs`/`run_job` → `SwarmDispatcher._execute_agent(..., live=True, save_to_db=False, capture=...)`; capture runs never write `news_feed` or `llm_usage` and skip the write-time fact gate/rewrite. The fact gate/veracity check was run offline afterwards on the frozen outputs.
- **Known archive limits (same for every arm):** the archive has no agent-memory block (`nfl_mirror_picks.pick_type` missing, as in the 2026-11-12 run) and several player tools hit archive schema drift (`column p.rookie_season does not exist` — see §4). Both are shared environment limits, not model differences.

## 2. Models and route

Live catalogue `GET https://opencode.ai/inference/go/v1/models` fetched 2026-12-17 21:27Z (**37 entries**, saved as `go_models_catalogue.json`). All calls went through the newsroom Go transport (`newsroom/tool_loop/go_transport.go_client` → `https://opencode.ai/inference/go/google`, `x-opencode-session` per client, ledger label `model_cast_blind:<model>`). No paid API, Bedrock, Extra Usage, new provider or signup.

| Requested candidate | Exact Go id | Live listed | Go limit | Training / ZDR / regions | Run |
|---|---|---|---:|---|---|
| GLM-5.3-Flash (control) | `glm-5.3-flash` | yes | $60 | no training / ZDR / — | ran |
| GLM-5.3 (flagship) | `glm-5.3` | yes | $200 | no training / ZDR / — | ran |
| Muse Ember 1.1 | `muse-ember-1.1` | yes | $60 | no training / **not ZDR** / limited regions | ran (Go Google-compatible transport worked; 4 calls) |
| Hy4 flash (optional) | `hy4-flash` | yes | $100 | no training / ZDR / — | ran |
| Muse Spark 1.3 Contributor | `muse-spark-1.3-contributor` | **no** | — | training; JR's 2026-11-12 term would apply if listed | **skipped** — absent from the 37-entry live catalogue (same discrepancy as `MODEL_OPTIONS_DEC2026.md` §4.2) |

## 3. Commands

```bash
# 1. compile and freeze the single assignment (dry run, no model call)
.venv/bin/python -m tools.article_model_compare --season 2036 --week 18 \
  --slots "Hero Slot" --models glm-5.3-flash glm-5.3 muse-ember-1.1 hy4-flash \
  --dry-run --out verify_output/model_compare/20261217_model_cast_blind

# 2. run each frozen model sequentially through the production capture path (read-only DB)
.venv/bin/python -u verify_output/model_compare/20261217_model_cast_blind/runner.py

# 3. offline fact-gate / veracity + T-13 groundedness check (4 DeepSeek Go checker calls, no DB writes)
.venv/bin/python -m tools.article_factcheck \
  --dir verify_output/model_compare/20261217_model_cast_blind \
  --model deepseek-v4.1-flash --max-claims 40

# 4. deterministic E1 scoreboard (structure, T-13, veracity, tokens/cache/latency)
.venv/bin/python -m tools.eval_scoreboard \
  --articles verify_output/model_compare/20261217_model_cast_blind \
  --out verify_output/model_compare/20261217_model_cast_blind/scoreboard.json \
  --md  verify_output/model_compare/20261217_model_cast_blind/scoreboard.md --quiet

# 5. anonymous packet, separate answer key, scoring sheets and metrics
.venv/bin/python verify_output/model_compare/20261217_model_cast_blind/build_packet.py
```

The runner used safety guards (5-hour ≥80%, weekly ≥95%, monthly ≥90% → skip remaining) and checked Go usage before/after every model; none tripped, all four ran. Fact-check was launched via a wrapper (`run_factcheck.py`, copied into the run directory) that recorded its Go usage/ledger delta (`factcheck_meta.json`).

## 4. Automated results (before JR's read)

Labels are the shuffled blind labels in the packet. **The label → model mapping is intentionally not in this file**; it is in the separate `answer_key.md` / `answer_key.json` (do not open until scoring is complete). Detailed per-claim verdicts, per-call ledger lines, tool names/errors and T-13 provenance are in `metrics.json`; the same table with model names is in `metrics_summary.md`.

| label | words | wall s | tools total (dispatch err / tool-result err) | 50-call cap | input | cached | out+think (out / think) | cache hit | Go list $ | Go allowance $ | fact-gate S/C/U (contrad %; det/LLM) | grounded % | T-13 issues | structure |
|---|---:|---:|---|---|---:|---:|---|---:|---:|---:|---|---:|---:|---|
| A | 1,429 | 33.1 | 15 (0 / 6) | ok | 166,791 | 117,724 | 8,348 (2,867 / 5,481) | 70.6% | 0.006592 | 0.006592 | 37/5/1 (11.6%; 3 det / 2 LLM) | 86.0 | 3 (stat_line 2, standings 1) | PASS |
| B | 1,540 | 98.8 | 16 (0 / 2) | ok | 216,275 | 161,280 | 11,632 (2,497 / 9,135) | 74.6% | 0.007602 | 0.004561 | 35/5/1 (12.2%; 1 det / 4 LLM) | 85.4 | 1 (game_result 1) | PASS |
| C | 1,882 | 475.2 | 25 (0 / 6) | ok | 358,094 | 261,056 | 53,935 (3,294 / 50,641) | 72.9% | 0.441042 | 0.132313 | 38/0/2 (0.0%; 0 det / 0 LLM) | 95.0 | 0 | **FAIL** |
| D | 909 | 53.2 | 10 (0 / 3) | ok | 227,430 | 180,320 | 1,732 (1,459 / 273) | 79.3% | 0.013342 | 0.013342 | 35/6/0 (14.6%; 1 det / 5 LLM) | 85.4 | 1 (game_result 1) | **FAIL** |

- **Totals:** writer 22 Go calls; writer list $0.468578 / allowance $0.156808. Fact-check (DeepSeek V4.1 Flash, 4 calls): list $0.061471 / allowance $0.036882; 154,410 input (17,920 cached), 68,239 output (thinking-heavy; wall 21:40:32Z–21:51:58Z). **Cast total list $0.530049 / allowance $0.193690.** Go allowance is the Go-reported `allowance_usd`; list cost is Go's `list_cost_usd` — they differ for GLM-5.3 and Hy4 (e.g. C $0.1323 vs $0.4410) and match for the other two. Cache-write tokens are not reported by Go's Google-shaped body (no `cacheWriteTokenCount` field).
- **Go API windows (workspace-wide, `tools/go_usage`):** cast start 21:27Z 5h **0%** (the 5h window reset at 21:25Z), weekly **82%**, monthly **45%**; after the writer cast 5h **1%**, weekly **82%**, monthly **45%**; after fact-check 5h **2%**, weekly **83%**, monthly **45%**. All calls are recorded in `data/usage/go_allowance.jsonl` (git-ignored) and in `factcheck_meta.json`.
- **Tool-call validity:** all four arms completed with null `failure_reason`, no validation rewrites and under the 50-call cap; every function call dispatched validly (0 dispatch errors). However, 3–6 tool results per arm returned `Error: column p.rookie_season does not exist` from `get_player_season_stats` / `get_player_context` / `get_award_race` / `get_defense_special_teams_leaders` — **shared archive-schema drift in `madden_2036`**, not malformed model tool calls; it left some player-award data unavailable via those tools (though `get_player_career`, box scores, standings and record book worked). Per-arm tool-result error counts are in the table; tool names are in `metrics.json`.
- **Structure (E1 deterministic check):** C failed `headline_not_first` (a preamble sentence before the H1) and `madden_rating` (`rated 86`); D failed `excerpt_too_long` (261 chars > 250); A and B passed all checks (no banned clichés/internal symbols/Madden ratings/heading-spacing issues). Production `_structured_article_errors` returns `[]` for `MACRO_SLATE_RECAP` (no structured-table validator for this type).
- **Fact gate + T-13:** `tools.article_factcheck.py` uses the write-time rubric/judge/parser and merges T-13 deterministic findings into the claim list, so the S/C/U counts include them (broken out as `det / LLM`). T-13 counts: A 3 (2 `stat_line`, 1 `standings`), B 1 (`game_result`), C 0, D 1 (`game_result`). Quotes: only B had a quotation (1 unattributed, voiced-safe 0); A/C/D had 0. The counts are a **screen, not a verdict**: several deterministic flags look like phrasing/attachment false positives (e.g. "fell down 14-3" flagged as a final score; a `stat_line` attaching Smith's 259 to Mendoza when the sentence says Mendoza 418; a receiving line attributed to Taylor rather than Guerrero), while LLM contradictions include real errors (wrong AFC East leader; wrong Baltimore differential; wrong Houston fourth-quarter points; wrong receiving yardage). Read `veracity.md` / `metrics.json` claim detail after blind scoring.
- **Grounding-flag screen** (numbers in the article absent from that run's own evidence; over-reports because tool results are clipped at 12k/tool): A 0, B 1, C 3, D 2.

## 5. Blind packet and scoring for JR

Artifacts under `verify_output/model_compare/20261217_model_cast_blind/` (git-ignored):

- **`blind_packet.md`** — the four anonymous articles labelled **A–D**, assignment and format context only; no model names, metrics or run order (body scan found no model id/name).
- **`scoring_sheet.md`** + `scoring_sheet.csv` + `ranking_sheet.csv` — blank 1–5 scores for **voice/persona fidelity**, **instruction/structure compliance**, **depth/analysis**, **factual grounding**, **slop/cliché** (1 = heavy filler/cliché, 5 = fresh), and **overall preference** (rank 1–4, ties allowed; 4/3/2/1 Borda with tied labels sharing the average of occupied places).
- **`answer_key.md`** / `answer_key.json` — separate label → model mapping (do not open until scoring is complete).
- Automated context: `metrics.json`, `metrics_summary.md` (model names), `scoreboard.json`/`scoreboard.md`, `veracity.md`/`veracity.csv`/`veracity.jsonl`, `grounding.csv`, `prompts.json`, `results.jsonl`/`results.json`, `raw/`, `factcheck_meta.json`, `go_models_catalogue.json`.

**Protocol:** (1) Read only `blind_packet.md`; (2) score A–D on the six criteria and record the overall rank/Borda with ties allowed; (3) then open `answer_key.md` and decode; (4) automated metrics are context, not the verdict, and no model switch follows from this single test without JR's read.

## 6. Constraints and spec

No production DB/`news_feed`/`llm_usage`/save/PC writes; archive DB opened read-only; no paid API/Bedrock/Extra Usage/new provider/signup; only Go subscription calls for the cast and offline fact-check, with costs recorded. Unrelated dirty files were left untouched. `PROJECT_SPEC.md` is unchanged — this is a docs/experiment report only, with no code, layout, schema or behavior change to describe.

## 7. JR blind read (2026-12-18) and decoding

JR read only `blind_packet.md`; the order and notes below were recorded in `scoring_sheet.md`, `scoring_sheet.csv` and `ranking_sheet.csv` (git-ignored run artifacts), then the answer key was opened.

| JR rank | label | model (Go id) | JR's comments |
|---:|---|---|---|
| **1st** | **A** | `muse-ember-1.1` | Best of the four; strongest overall. |
| **2nd** | **B** | `hy4-flash` | Pretty good; "just like A, but maybe a little bit worse." |
| **3rd** | **C** | `glm-5.3` | Enjoyable read; **loved the title** *"The 12-4 Jaguars Have a Worse Point Differential Than the 8-8 Jets"* — engaging and made JR laugh. But reads obviously AI: referred to the **excitement score explicitly** (the "70-to-100 excitement scale"), a ton of hyphens/classic AI tells, and broke the article rules; not usable as-is. |
| **4th** | **D** | `glm-5.3-flash` | Bad, not good at all. |

- **Order:** A > B > C > D (no ties; Borda 4/3/2/1). Criterion-level 1–5 scores were not given; JR ranked overall and noted C and D specifically.
- **Decoded cast:** **A = Muse Ember 1.1** (1st), **B = Hy4 Flash** (2nd), **C = GLM-5.3** (3rd), **D = GLM-5.3-Flash** (4th). **D was the production default at the time of the read** (`newsroom/model_default.py`, `NEWSROOM_MODEL=glm-5.3-flash`; replaced by `muse-ember-1.1` under D55 on 2026-12-18).
- **Blind read vs. automated metrics:**
  - **A (Muse Ember 1.1):** structure PASS; 33.1 s; $0.0066 list ($0.0066 normalized-60 allowance); grounded 86.0%; T-13 3 issues (2 `stat_line`, 1 `standings`); fact-gate 11.6% contradicted (5 C / 1 U). **JR 1st.**
  - **B (Hy4 Flash):** structure PASS; 98.8 s; $0.0076 list ($0.0046 normalized-60 allowance — lowest weighted allowance of the cast); grounded 85.4%; T-13 1 issue; fact-gate 12.2% contradicted (5 C / 1 U). **JR 2nd.**
  - **C (GLM-5.3):** best automated factuality (95.0% grounded, 0 contradicted, 0 T-13) but structure FAIL (`headline_not_first` — preamble sentence before the H1; `madden_rating` — "rated 86"); slowest/most expensive (475.2 s, 25 tool calls, 53,935 out+think, $0.4410 list / $0.1323 allowance ≈ 20–29× the Ember/Hy4 allowance); JR liked the title and read but flagged the explicit excitement-scale metric and heavy hyphenation as obvious AI. **JR 3rd.**
  - **D (GLM-5.3-Flash, current default):** 909 words, 10 calls, 53.2 s, $0.0133 list; structure FAIL (excerpt 261 > 250); grounded 85.4%; fact-gate 14.6% contradicted (6 C); T-13 1 issue. **JR 4th (worst).**
- **What this does and does not say:** one frozen assignment (Hero Slot `MACRO_SLATE_RECAP`, 2036 W18, ROSENTHAL persona) and one draw per model — not a cross-slot verdict, and the forced template sections ("The Vibe Check", "Watchability Index", etc.) were shared by all four and are separately audited in `docs/in_progress/SLATE_AND_PROMPT_REALISM_RESEARCH_2026-12-18.md`. Automated factuality and human prose judgment diverged (C scored highest on automated grounding/T-13 yet ranked 3rd for visible rule breaks and AI tells). **JR's decision (2026-12-18, `docs/reference/OPEN_DECISIONS.md` D55):** switch the default article writer to **Muse Ember 1.1** (`muse-ember-1.1`), replacing `glm-5.3-flash`. The switch is implemented in `newsroom/model_default.py` (`DEFAULT_WRITER_MODEL`; `NEWSROOM_MODEL` still overrides) and the Go pricing/allowance tables; runner-up **Hy4 Flash** (2nd; Go limit $100, ZDR; cheapest normalized allowance) and GLM-5.3 (3rd) were not picked. Caveats carried with the decision: Muse Ember 1.1's Go limit is **$60/month**, it is **not ZDR**, and it has **limited regions**. This remains one frozen assignment and one draw per model, not a cross-slot verdict; broader slot-type checks stay open.
