# Model cast prompt-realism blind test — 2026-12-18

**Date:** 2026-12-18
**Session:** `model-cast-blind-test-2` (`deepseek-v4.1-flash`, OpenCode Go) under HANDOFF M-5976 from `orchestrator-19`: a fresh **narrow** blind test — Muse Ember 1.1 (`muse-ember-1.1`) vs GLM-5.3 (`glm-5.3`) — on the same frozen Hero Slot `MACRO_SLATE_RECAP` 2036 W18 ROSENTHAL assignment at current `main` after the Track A prompt-realism fixes and D55 default writer switch. No production or config changes; no automatic model switch.

**Status:** Run complete — pre-registered before the first model call (see §1); both arms produced articles, the offline fact-check and deterministic E1 scoreboard are done, and automated metrics below were recorded **before JR's blind read**. The label → model mapping was kept only in the sealed answer key (`answer_key.md` / `answer_key.json`) until JR gave his blind read; his informal rank/notes and the decode are recorded in §6.

---

## 1. Pre-registration (written 2026-12-18T10:49Z, before any model call)

- **Code state:** `main` at `2482f6c316c532267067fc8c455d7709620ccb17` (2026-12-18), which includes Track A prompt-realism fixes `a25ee620` + `cfd64329` + `a2ec305c` and the D55 default writer switch `35c51e7e`. The assignment was compiled fresh at this `main`; the 2026-12-17 frozen prompt (`c4d22b76…be3c`) was **not** reused.
- **Frozen prompt:** `verify_output/model_compare/20261218_prompt_realism_blind/prompts.json`, sha256 `35b1d98e6059ff1fb2462c483c771ced9f171cda1c3e7a11003015ef9a3fb567`. One job: Hero Slot — The Macro Slate Recap (`MACRO_SLATE_RECAP`), season 2036, week 18, Gregg Rosenthal (`@greggrosenthal`, `ROSENTHAL`), system instruction 30,926 chars, task instruction + JSON brief 43,886 chars (was 47,483 chars on 2026-12-17), **49 writer tool schemas** (`SwarmDispatcher.tools_for("MACRO_SLATE_RECAP")` at current `main`, `quote_desk.enabled() == False`), read-only `madden_2036` archive.
- **Models (2, Go ids only):** `muse-ember-1.1` and `glm-5.3`, both verified listed in the live `/inference/go/v1/models` catalogue fetched 2026-12-18 (37 entries, saved as `go_models_catalogue.json`). Route: OpenCode Go Google-compatible endpoint `https://opencode.ai/inference/go/google` via `newsroom.tool_loop.go_transport.go_client` (ledger label `model_cast_prompt_realism_blind:<model>`), same production capture path as 2026-12-17 (`tools/article_model_compare.py` `run_job` → `SwarmDispatcher._execute_agent(..., live=True, save_to_db=False, capture=...)`). No production DB/`news_feed`/`llm_usage`/save/PC writes; no paid API/Bedrock/Extra Usage/new provider/signup.
- **Budget cap and guards (pre-registered):**
  - Total list spend **≤ $1.50** and total Go calls **≤ 120** (both writers + offline fact-check, if run). Expected: GLM-5.3 ≈ $0.44 list, Ember ≈ $0.007, DeepSeek fact-check ≈ $0.06.
  - Go allowance guards checked via `tools/go_usage` **before and after every model** (and before/after fact-check): skip/stop if 5-hour ≥ 80%, weekly ≥ 95%, or monthly ≥ 90%.
  - Writer calls serialized, one model at a time, single worker; the wrapper also enforces the cumulative call cap and stops a model as soon as its cumulative list cost crosses $1.50. A cost/usage receipt is written to `metrics.json` and `factcheck_meta.json`.
  - Offline fact-check with DeepSeek Go (`deepseek-v4.1-flash`, `--max-claims 40`, ~$0.06 last run) only if it fits the remaining cap; otherwise recorded as deterministic-screen-only.
- **Scoring criteria (same as 2026-12-17):** 1–5 each for **voice/persona fidelity**, **instruction/structure compliance**, **depth/analysis**, **factual grounding**, **slop/cliché** (1 = heavy filler/cliché, 5 = fresh), plus **overall preference rank** (1 = best; ties allowed). Two-label Borda: 2/1 points, tied labels sharing the average of occupied places (two tied 1st = 1.5 each; two tied 2nd = 1.5 each; all tied = 1.5 each).
- **Blind packet and protocol:** `verify_output/model_compare/20261218_prompt_realism_blind/blind_packet.md` holds the two anonymous articles labelled **A–B** in randomized order. The randomization seed is `model-cast-prompt-realism-blind-2036-W18-HeroSlot-2026-12-18-2` and the mapping is sealed in `answer_key.md` / `answer_key.json` (do **not** open until scoring is complete). Protocol: (1) read only `blind_packet.md`; (2) score A–B on the five 1–5 criteria and record the overall rank/Borda with ties allowed in `scoring_sheet.md` / `scoring_sheet.csv` / `ranking_sheet.csv`; (3) then open `answer_key.md` and decode; (4) automated metrics are context, not the verdict, and no model switch follows from this single test without JR's read.
- **Run directory (git-ignored):** `verify_output/model_compare/20261218_prompt_realism_blind/` — `runner.py` and `build_packet.py` adapted from the 20261217 run, `run_factcheck.py` wrapper, `prompts.json`, `go_models_catalogue.json`, and the artifacts listed in §4.

---

## 2. Commands

```bash
# 0. live Go catalogue check (37 entries, saved in the run dir); no model call
curl -sS https://opencode.ai/inference/go/v1/models -o verify_output/model_compare/20261218_prompt_realism_blind/go_models_catalogue.json

# 1. compile and freeze the single assignment at current main (dry run, no model call)
.venv/bin/python -m tools.article_model_compare --season 2036 --week 18 \
  --slots "Hero Slot" --models muse-ember-1.1 glm-5.3 \
  --dry-run --out verify_output/model_compare/20261218_prompt_realism_blind

# 2. run each frozen model sequentially through the production capture path (read-only DB;
#    budget wrapper + Go guards). muse-ember-1.1 ran first; the first glm-5.3 attempt was
#    interrupted by an OpenCode server restart after 2 calls, then glm-5.3 was re-run from
#    scratch (the partial attempt produced no article; its 2 calls remain in the cost totals).
.venv/bin/python -u verify_output/model_compare/20261218_prompt_realism_blind/runner.py
.venv/bin/python -u verify_output/model_compare/20261218_prompt_realism_blind/runner.py glm-5.3

# 3. offline fact-gate / veracity + T-13 groundedness check (DeepSeek Go, no DB writes)
.venv/bin/python verify_output/model_compare/20261218_prompt_realism_blind/run_factcheck.py

# 4. deterministic E1 scoreboard (structure, T-13, veracity, tokens/cache/latency)
.venv/bin/python -m tools.eval_scoreboard \
  --articles verify_output/model_compare/20261218_prompt_realism_blind \
  --out verify_output/model_compare/20261218_prompt_realism_blind/scoreboard.json \
  --md  verify_output/model_compare/20261218_prompt_realism_blind/scoreboard.md --quiet

# 5. anonymous A-B packet, sealed answer key, scoring sheets and metrics
.venv/bin/python verify_output/model_compare/20261218_prompt_realism_blind/build_packet.py
```

- Fresh prompt compile at `main` `2482f6c3`: `prompts.json` sha256 `35b1d98e6059ff1fb2462c483c771ced9f171cda1c3e7a11003015ef9a3fb567` (different from 2026-12-17's `c4d22b76…be3c`; task brief shrank from 47,483 to 43,886 chars under Track A, system instruction unchanged at 30,926 chars, 49 writer tool schemas).
- The runner checked `tools/go_usage` before and after every model and applied the pre-registered guards (5h ≥80%, weekly ≥95%, monthly ≥90% → skip/stop); none fired. Its request wrapper also enforced the cumulative run caps (≤120 calls, ≤$1.50 list) and counted the interrupted attempt's 2 calls against them.
- Two OpenCode server restarts hit the session during the run (one killed the first `glm-5.3` attempt mid-loop after 2 calls; the detached `glm-5.3` rerun, the detached fact-check, and the offline packet build all completed before the later restarts). No completed result was discarded or re-run: `results.jsonl` kept `muse-ember-1.1` and resumed only `glm-5.3`; the 2 orphan ledger calls are counted in the budget and totals below.
- Fact-check ran via the wrapper `run_factcheck.py`, which recorded its Go usage/ledger delta in `factcheck_meta.json`: 2 calls (2026-12-18T11:05:32Z–11:12:43Z), list $0.035527 / allowance $0.021316.

## 3. Automated results (before JR's read)

Labels are the shuffled blind labels in the packet (`answer_key.md` holds the mapping; **do not open it until scoring is complete**). Detailed per-claim verdicts, per-call ledger lines, tool names/errors and T-13 provenance are in `metrics.json`; the same table with model names is in `metrics_summary.md` (and `veracity.md`).

| label | words | wall s | tools total (dispatch err / tool-result err) | 50-call cap | input | cached | out+think (out / think) | cache hit | Go list $ | Go allowance $ | fact-gate S/C/U (contrad %; det/LLM) | grounded % | T-13 issues | structure |
|---|---:|---:|---|---|---:|---:|---|---:|---:|---:|---|---:|---:|---|
| A | 1,069 | 266.7 | 19 (0 / 6) | ok | 199,658 | 179,776 | 25,660 (1,737 / 23,923) | 90.0% | 0.344936 | 0.103481 | 37/3/0 (7.5%; 0 det / 3 LLM) | 92.5 | 0 | PASS |
| B | 1,030 | 18.5 | 5 (0 / 0) | ok | 66,760 | 28,660 | 5,551 (1,740 / 3,811) | 42.9% | 0.004667 | 0.004667 | 39/0/1 (0.0%; 0 det / 0 LLM) | 97.5 | 0 | PASS |

- **Budget and cost receipt:** writer ledger 9 calls, list **$0.349603** / allowance **$0.108148** (the answer-key table maps labels to models; the model-level ledger lines are in `metrics.json`). One model's first attempt was interrupted by the harness restart after 2 calls (ledger: 2 calls, 68,688 input / 28,032 cached / 21,193 output, list $0.157456, allowance $0.047237) and was re-run from scratch; its completed draw cost $0.187481 list / $0.056244 allowance. Completed-attempt writer spend is $0.192148 list. Fact-check (DeepSeek V4.1 Flash, 2 calls): 56,382 input (1,024 cached), 45,367 output, list $0.035527 / allowance $0.021316. **Cast total list $0.385130 / allowance $0.129464; 11 ledger calls (9 writer + 2 fact-check; 9 calls across the two completed draws + fact-check).** Well inside the pre-registered cap (**≤$1.50 list, ≤120 calls**).
- **Go API windows (`tools/go_usage`, workspace-wide):** before the run 5h **0%** / weekly **2%** / monthly **1%**; after `muse-ember-1.1` 2/3/1; before `glm-5.3` 3/4/2 and after 4/4/2; after fact-check 5h **5%** / weekly **4%** / monthly **2%**. All far below the guards (80% / 95% / 90%). All calls are in `data/usage/go_allowance.jsonl` (git-ignored) and recorded in `results.jsonl` / `factcheck_meta.json`.
- **Tool-call validity:** both completed arms had null `failure_reason`, no validation rewrites and stayed under the 50-call cap; all function calls dispatched validly (0 dispatch errors). The A arm made 19 tool calls (`get_game_box_score` 7, `get_player_context` 3, `get_player_season_stats` 3, `get_opponent_adjusted_credit` 2, `get_player_career` 2, `get_clutch_profile` 1, `search_league_memory` 1); 6 of its tool results returned `Error: column p.rookie_season does not exist` from `get_player_season_stats` (3) and `get_player_context` (3) — **shared archive-schema drift in `madden_2036`**, not a malformed model call. The B arm made 5 tool calls, all `get_game_box_score`, with 0 tool-result errors.
- **Structure (E1 deterministic check):** both arms PASS (H1 headline first, `> **EXCERPT:**` 171 chars <250, blank-line heading spacing clean, no banned clichés / internal metric symbols / Madden ratings). Production `_structured_article_errors` returns `[]` for `MACRO_SLATE_RECAP`.
- **Fact gate + T-13:** `tools.article_factcheck.py` used the write-time rubric/judge/parser and merged T-13 deterministic findings into the claim list. Both arms had **0 T-13 issues** and **0 quotes** (quote ledger off; D54 no-invented-quotes rule produced quote-free copy). Fact-gate verdicts (40 claims each): A 37 SUPPORTED / 3 CONTRADICTED / 0 UNSUPPORTED (7.5% contradicted; 0 deterministic / 3 LLM); B 39 SUPPORTED / 0 CONTRADICTED / 1 UNSUPPORTED (0.0% contradicted; 0 deterministic / 0 LLM). The three LLM contradictions and the one unsupported claim are listed in `veracity.md` / `veracity.csv`; the counts are a **screen, not a verdict**.
- **Grounding-flag screen** (numbers in the article absent from that run's own evidence; over-reports because tool results are clipped at 12k/tool): A 1 (the single flag is the digit `.500` in a sentence, a formatting false positive), B 0.
- **Factual review:** `factual_review.csv` was written by the standard writer; `factcheck_meta.json` records the checker's Go usage before/after and ledger delta.

## 4. Blind packet and scoring for JR

Artifacts under `verify_output/model_compare/20261218_prompt_realism_blind/` (git-ignored):

- **`blind_packet.md`** — the two anonymous articles labelled **A–B**, assignment and format context only; no model names, metrics or run order (body scan found no model-id/name hits).
- **`scoring_sheet.md`** + `scoring_sheet.csv` + `ranking_sheet.csv` — blank 1–5 scores for **voice/persona fidelity**, **instruction/structure compliance**, **depth/analysis**, **factual grounding**, **slop/cliché** (1 = heavy filler/cliché, 5 = fresh), and **overall preference** (rank 1–2, ties allowed; **2/1 Borda**, tied labels sharing the average of occupied places: two tied 1st = 1.5 each; two tied 2nd = 1.5 each; all tied = 1.5 each).
- **`answer_key.md`** / **`answer_key.json`** — separate label → model mapping and seed (do **not** open until scoring is complete).
- Automated context: `metrics.json`, `metrics_summary.md` (model names), `scoreboard.json`/`scoreboard.md`, `veracity.md`/`veracity.csv`/`veracity.jsonl`, `grounding.csv`, `factual_review.csv`, `prompts.json`, `results.jsonl`/`results.json`, `raw/`, `factcheck_meta.json`, `go_models_catalogue.json`, `runner.py`, `run_factcheck.py`, `build_packet.py`.

**Protocol:** (1) Read only `blind_packet.md`; (2) score A–B on the five 1–5 criteria and record the overall rank/Borda with ties allowed; (3) then open `answer_key.md` and decode; (4) automated metrics are context, not the verdict, and no model switch follows from this single test without JR's read.

## 5. Constraints and spec

No production DB/`news_feed`/`llm_usage`/save/PC writes; archive DB opened read-only (`use_database_read_only` + `PGOPTIONS default_transaction_read_only=on`); no paid API/Bedrock/Extra Usage/new provider/signup; only OpenCode Go subscription calls for the two writer arms and the offline fact-check, with costs recorded, serialized and inside the pre-registered cap; no automatic model switch and no config/production changes. Unrelated dirty files were left untouched (concurrent sessions' uncommitted hunks in `tools/article_model_compare.py` — a cost fallback only — and `tools/eval_scoreboard.py` — baseline validation only — appeared late in the run and do not affect prompt compilation, capture, ledger costing or this run's scoreboard output). `PROJECT_SPEC.md` is unchanged — this is a docs/experiment report only, with no code, layout, schema or behavior change to describe.

## 6. JR blind read and decoding

**JR's blind read (recorded 2026-12-18 under HANDOFF M-6234):** JR read `blind_packet.md` only; the answer key was opened after his preference was recorded.

- **Overall preference (informal): 1st A, 2nd B — A better overall.**
- **Notes:** both reads were flatter and duller than the 2026-12-17 packet, with not much personality.
- No 1–5 criterion scores were given. This is recorded as a **rank plus notes only, an informal read**, not a five-criterion scoring sheet; the scoring/ranking CSVs remain blank and no Borda points were assigned.

**Decode (after JR's read):** **A = `glm-5.3`**, **B = `muse-ember-1.1`** (A = 19 tool calls, 3 LLM fact-gate contradictions, ~22× list cost; B = 5 tool calls, 1 unsupported claim, list cost $0.004667 — see §3 for the automated context, which is not the verdict).

**Implication for D55 / Track A:** this is **one draw on a single slot** (`MACRO_SLATE_RECAP`, ROSENTHAL, 2036 W18), not a verdict on the cast. It does not overturn D55: the default stays `muse-ember-1.1` and no routing changes follow. The pair of flat reads — including the more voiced column write — points at **Track A prompt over-correction**: the mandatory numbered skeletons were correctly removed, but rich writer scaffolding was replaced by generic "optional device" briefs, leaving little positive voice to write from. The next step is the Track A-2 voice/persona pass (positive writer voices and tone-only style examples, encouraged signature devices without mandatory skeletons, a concise research-depth nudge and a balanced anti-AI guard that targets filler rather than voice), then a **fresh blind re-test** before any model-switch decision.
