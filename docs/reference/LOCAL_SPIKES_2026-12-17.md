# Local-model spikes — decision models (L3) and local fact-triage / embeddings (G5/P6/L1/L2)

**Session:** `spike-local-models` (`deepseek-v4.1-flash`) for HANDOFF **M-5739** (orchestrator-19, JR-approved writing-frontier spikes: Spike 7 **L3** and Spike 8 **G5/P6/L1/L2**).
**Status:** offline prototype, mock/unit tests, read-only archive extraction and report **delivered; live local-model/GPU measurements are pending the PC seat** (`pc:pc1` was leased by `resume-intro-probe` for the whole session and `dyn-pres-pc-p1` is queued next for P8-13 P1). No paid API, no Go model call, no model download, no canonical database write, no production flag or default change. Unrelated dirty files and other builders' files were left untouched.

## 1. What landed

| File | What it is |
|---|---|
| `newsroom/local_decision.py` (new) | Local closed-call decision adapter: `DecisionOption` / `DecisionPolicy` / `DecisionResult`, `SystemOneBackend` (`POST /v1/systemone`, matching the Ollama v0.35+ OpenAPI: `model` + `state` + `questions{name:{type:"choice",instructions,criteria}}` → `answers{name:{choice,probabilities,confidence}}`), `OllamaChatBackend` (compatible local Ollama chat model via `/api/chat` with a JSON-schema `{"choice": key}` answer), `MockDecisionBackend` (offline smoke only, report marked `mock: true`), `DecisionSink` (in-memory + optional JSONL record of decisions/abstentions), closed-call wrappers and evaluation (`evaluate_decision_cases`, `summarize_thresholds`). |
| `newsroom/local_triage.py` (new) | Advisory local claim triage `LocalClaimTriage` (`CONTRADICTED` / `CLEAR` / abstain) over the same backends, `eval_triage`, `order_for_gate` (reorder only, never drops), local retrieval validation `validate_retrieval`, `ollama_embedder` (wraps `newsroom.local_embeddings.embed_texts`, keyless, fails closed), `mock_embedder` (offline only), read-only `inspect_league_memory` / `dimension_filter_report` / `reindex_plan`. |
| `tools/local_spikes.py` (new) | CLI: `extract-archived` (read-only DB extraction), `decision-eval`, `triage-eval`, `embedding-eval`, `db-status`, `status`. `--backend mock` is a plumbing smoke only; real runs use `--backend systemone|ollama_chat|ollama` with a local `--model` tag. |
| `tests/test_local_decision.py`, `tests/test_local_triage.py` (new) | 24 offline tests (fakes only; no DB/network/GPU/model). |
| `tests/fixtures/local_spikes/` (new) | `decision_cases.jsonl` (36 archived press cases extracted read-only from `madden_mu2026`), `labelled_claims.json` (the 8 hand-verified claims from `FACT_GATE_FLAG_TRIAGE_2026-11-13.md` §2: 6 TP = CONTRADICTED, 2 FP = CLEAR), `embedding_corpus.json` + `embedding_queries.json` (synthetic known-callback corpus/queries). |

No production module imports the new modules; `press_agents`, `fact_gate`, `league_memory`, `local_embeddings`, dispatcher settings and defaults are unchanged.

### 1.1 Decision-model design (L3)

Closed calls only — never prose. Three adapters reuse existing state and fallbacks so policy and validators stay the authority:

- **`coach_pick_decision(subject, hands, state, backend)`** — options are the raised hands' agent ids; state is the hands (names/outlets/roles/follow-up flag), coach pick/skip history and podium guidance. An abstain/invalid/unavailable result calls the existing deterministic `press_agents.fallback_pick`; empty hands make no model call. Returns `agent_id`, `source` (`DECISION_MODEL` | `FALLBACK`), `abstained`, `fallback_used`, `decision`.
- **`reporter_action_decision(attendee, state, backend)`** — chooses only the closed action (`ASK` | `FOLLOW_UP` | `REACT` | `PASS`) from the legal set (no `FOLLOW_UP` when the reporter did not ask the last question or two follow-ups are already in a row; cap/done returns `PASS`/`ENGINE` with no call). The text model still writes the question's voice; abstain calls the supplied `text_fallback` (e.g. `reporter_turn`) or returns `fallback_required: true`.
- **`agent_loop_choice_decision(persona_block, facts, options, history, backend, policy_key=...)`** — options are the agent-loop option keys; abstain/invalid returns the seeded `policy_key` with `source: POLICY`, mirroring `engines/agent_loops/base.py` (`MODEL` vs `POLICY`).

**Abstain / decision sink.** Every choice question appends an explicit `__abstain__` criterion described as "the state does not justify any other option" (the decision-sink pattern of arXiv:2612.16699). A pick of the sink, an invalid/unknown key, an unreadable reply, or a timeout/HTTP error returns `choice=None, abstained=True` with `source` `ABSTAIN` / `INVALID` / `UNAVAILABLE` and never raises. Optional `min_confidence` / `min_margin` gates (entropy-based confidence on `probabilities`) default to `0.0` so the sink option is the signal; `summarize_thresholds` sweeps them offline from recorded rows with no new calls. `DecisionSink` stores each call's model/backend/choice/candidate/confidence/margin/latency/usage/error for calibration and fallback reporting.

### 1.2 Local fact-triage and embedding design (G5/P6/L1/L2)

- **Advisory triage:** `LocalClaimTriage.triage_claims` returns `advisory: true`, `gate_authoritative: true`, `dropped: 0`, every input claim present in `flagged`/`deferred`, and `order_for_gate` only reorders (flagged first; never filters). The Go fact gate remains the authority; the module has no wiring into `fact_gate.check` or the dispatcher. Metrics from `eval_triage`: TP/FN/FP/TN, precision on flagged, recall on decided, end-to-end recall, false-negative rate, coverage, abstain rate, latency.
- **Embedding retrieval validation:** `validate_retrieval` embeds a corpus + known-callback queries with any injectable embedder and reports recall@k, hit@1, MRR, dimension consistency, team/season filter behavior and embedding/ranking latency at $0 cash. `inspect_league_memory` is a read-only `SELECT` report of stored `league_memory` model/dimension distribution (legacy other-dimension rows stay hidden under the query-dimension filter), with a batch estimate; no writes.

## 2. Read-only archived data extracted (`madden_mu2026`)

`python3 -m tools.local_spikes extract-archived --db madden_mu2026 --out data/spikes/local_models_2026-12-17` (connection opened with `default_transaction_read_only=on`; only SELECTs):

| Source table | Extracted | Notes |
|---|---|---|
| `press_hands` + `press_conferences` | **36 decision cases** | **15 `coach_pick`** rounds with `pick_source='AGENT'`, one recorded pick and ≥2 raised hands (labels are the recorded text-path choice, i.e. agreement with the recorded path, not human ground truth); **4** single-option AGENT rounds skipped as uninformative; **2** USER-controlled rounds skipped. |
| `press_turns` + `press_conferences` | (included in the 36) | **21 `reporter_action`** turns: `QUESTION→ASK` (10), `FOLLOW_UP→FOLLOW_UP` (9), `REACT→REACT` (2), each with up to 5 prior turns as transcript context. |
| `news_feed.fact_gate` | **28 stored claims** | 10 published `claims` + 18 `claims_first` draft claims; all carry the stored checker verdict `CONTRADICTED` (not hand-verified ground truth). |
| `agent_loop_decisions` | **0 rows** | empty in both `madden_mu2026` and `madden_2036`, so no archived agent-loop closed-call cases exist; the adapter is unit-tested with synthetic options instead. |
| `league_memory` | **0 rows in both `madden_mu2026` and `madden_2036`** | table exists, empty, no models/dims/legacy rows. L1 is therefore an initial indexing validation, not a re-embed of legacy rows. `inspect_league_memory` reports 0 total / 0 legacy / 0 batches on both DBs. |

The 36 press cases are committed as `tests/fixtures/local_spikes/decision_cases.jsonl`; the 28 stored claims and extraction summary are in the git-ignored `data/spikes/local_models_2026-12-17/`.

## 3. Offline results (tests and plumbing smoke — not model measurements)

- **New tests:** `pytest tests/test_local_decision.py tests/test_local_triage.py -q` → **24 passed**.
- **Related existing suites (unchanged code):** `tests/test_press_agents.py`, `tests/test_local_embeddings.py` + new tests → **130 passed** (not integration); `tests/test_league_memory.py -m "not integration"` → **19 passed**.
- **CLI mock smoke** (deterministic first-option mock; every report is marked `mock: true` and is **not** a model quality result):
  - `decision-eval --backend mock`: n=36 (15 coach_pick, 21 reporter_action), coverage 1.0, abstain 0, agreement 17/36 (47.2%) — expected for a "pick the first sorted option" mock; proves the plumbing/metrics path.
  - `triage-eval --backend mock`: n=8 (6 positive, 2 negative), tp=6, fp=2, fn=0, precision 0.75, recall end-to-end 1.0 — this is the mock choosing the first offered label (`CONTRADICTED`) on every claim, not a model result.
  - `embedding-eval --backend mock`: 8-doc synthetic corpus, 7 known-callback queries, dim 64, recall@3 = 1.0, hit@1 = 1.0, MRR = 1.0, cost $0.00 — hashed bag-of-words mock, proves the metric and filter path only.

Output files: `data/spikes/local_models_2026-12-17/{decision_eval_mock.json,triage_eval_mock.json,embedding_eval_mock.json,*.stdout,decision_cases.jsonl,fact_gate_claims.jsonl,extract_summary.json}` (git-ignored).

## 4. PC / GPU status (live runs pending)

Checked read-only via `python3 -m tools.local_spikes status` and the coordination store:

- **`pc:pc1` lease:** held by **`resume-intro-probe`** (acquired 2026-12-17T21:50:13Z, expires 2026-12-18T01:50:13Z; T1–T3 resume/intro probe). **`dyn-pres-pc-p1`** posted (M-5724/M-5725) that it needs the seat next for the P8-13 P1 live build/install. This session did **not** claim the PC, did not touch Madden/pilot/manager_config/saves, did not run GPU inference and did not alter the lease.
- **Local Ollama:** reachable at `http://localhost:11434`, version **0.40.22** (supports `/v1/systemone`; a probe with an unknown model returns `404 model not found`, confirming the endpoint is served), **models installed: none** (`/api/tags` and `/v1/models` empty). No downloads or pulls were attempted.
- **Hardware read-only:** NVIDIA GeForce RTX 5070 Ti, 16,303 MiB VRAM, 3,479 MiB used at check time (4% util — whatever is using it is not ours); WSL2 RAM 11 GiB total / 5.3 GiB available; `/home` 819 GiB free. The WSL RAM figure is lower than the 32 GB assumption in the model report, so any local candidate must be chosen to fit ~11 GiB system RAM (small embeddings / small decision models are fine; large RAM-offloaded MoE is not planned here).

### 4.1 Live run plan (after `pc:pc1` is free; claim it on the board first, after P1 releases)

1. Post a CLAIM/lease request for `pc:pc1` (`--purpose` local spikes), confirm no Madden process is active (respect `pipeline/gpu_queue/process_check`), keep runs short and unload models between steps (`OLLAMA_KEEP_ALIVE=...` / `ollama stop`). Do not touch canonical DBs; any `league_memory --commit` re-index runs only on a `mu_scratch_*` database or with JR's explicit approval.
2. Install local-only models (verify tags with `ollama list`/`ollama show` first; never `:cloud` tags, never a paid plan):
   - Embedding: `ollama pull qwen3-embedding:0.6b` (repo default, 1024-dim, ~0.6 GB; per `MODEL_OPTIONS_DEC2026.md` §7 it is already the chosen default; optional Qwen3-Embedding-4B only if retrieval misses).
   - Decision model: a local System One model (Ollama docs example tag `nimble`; verify the local tag/model size before pulling — 9B-class 4-bit fits 16 GB VRAM; no cloud variant). For a compatible chat backend, a small local chat model (e.g. check local availability of Gemma 4 E4B / Qwen3.5-4B / MiniCheck-7B-class; exact Ollama tags must be confirmed on the PC).
3. Run the live harness (all local, $0 cash, no Go allowance):
   ```bash
   # decision model (systemone or chat-compatible local model)
   python3 -m tools.local_spikes decision-eval --cases tests/fixtures/local_spikes/decision_cases.jsonl \
       --backend systemone --model <local-tag> --out data/spikes/local_models_2026-12-17/decision_eval_<tag>.json
   python3 -m tools.local_spikes decision-eval --cases tests/fixtures/local_spikes/decision_cases.jsonl \
       --backend ollama_chat --model <local-tag> --out data/spikes/local_models_2026-12-17/decision_eval_<tag>.json

   # advisory claim triage on the eight hand-labelled claims (and on stored claims as a checker-agreement proxy)
   python3 -m tools.local_spikes triage-eval --backend ollama_chat --model <local-tag> \
       --out data/spikes/local_models_2026-12-17/triage_eval_<tag>.json

   # local embeddings on the synthetic known-callback fixture (plumbing + local speed), then a real corpus
   python3 -m tools.local_spikes embedding-eval --backend ollama --model qwen3-embedding:0.6b \
       --out data/spikes/local_models_2026-12-17/embedding_eval_<tag>.json
   python3 -m tools.local_spikes db-status --db madden_mu2026 --db madden_2036
   ```
   A real-corpus embedding check should export a read-only `news_feed`/`agent_memory_entries` sample to JSON with hand-written expected callbacks (outside canonical DBs) and pass it to `embedding-eval`; re-indexing `league_memory` (`python3 -m newsroom.league_memory index --model qwen3-embedding:0.6b --dry-run` then `--commit`) belongs on a scratch DB only until JR approves canonical writes.
4. Record the results (accuracy/coverage/abstain/latency/token usage from the report JSON), the model tags/sizes, GPU/RAM time and any Madden contention in a follow-up NOTICE/HANDOFF; no production switch.

### 4.2 Proposed measurement bars / kill criteria (for JR/audit; not yet exercised)

- **L3 decision model — kill** if agreement on decided archived cases is no better than the current text path or abstain coverage is too low to be useful (proposed first screen on the 36 archived press cases: decided agreement ≥ 0.85 with abstain rate ≤ 0.15, p95 latency in the ms–tens-of-ms range vs ~1.2–2.4 s press text calls; a fair text-path re-run on the same states needs Go/PC and is not part of this offline spike). Policy/validators remain the authority on every fallback.
- **G5/P6 local triage — kill** if recall on the 8 hand-verified CONTRADICTED claims falls below the agreed bar (proposed: end-to-end recall ≥ 0.95 to avoid silently missing a real contradiction, precision on flagged ≥ 0.60 to be useful as a focused-review prefilter, abstain rate low enough for coverage) or if it adds no Go-call/latency benefit. It stays advisory-only and never removes a claim.
- **L1 local embeddings — kill** if known-callback recall@k does not improve over the current baseline / falls below the agreed bar (proposed recall@5 ≥ 0.90 on a hand-labelled callback set); with `league_memory` empty in both DBs, the first real measurement is an initial index on a scratch DB, $0 cash.

## 5. Caveats and limits

- No live local-model result exists yet: mock smoke metrics in §3 are plumbing only, and the report JSON carries `"mock": true` + a explicit note. Do not cite those numbers as model accuracy/quality.
- The archived press cases are **recorded text-path choices** (15 coach picks + 21 reporter actions), so they measure agreement with the existing path; they are not independent gold labels. `agent_loop_choices` has no archived rows; its adapter is covered only by unit tests.
- The hand-labelled claim fixture has only 8 claims (6 TP / 2 FP) from one archived week; the 28 stored claims add a checker-verdict agreement corpus but are not hand-verified ground truth. A larger verified claim set is needed before any precision/recall claim about triage.
- `ollama` was running with zero models; model tags, sizes and latency are unmeasured until the PC run. The WSL RAM budget is 11 GiB (not 32 GB), so avoid RAM-offloaded multi-tens-of-GB models.
- `/v1/systemone` request/response shape was implemented from the Ollama OpenAPI page (accessed 2026-12-17) and validated with fake HTTP responses; timeout/error paths fail open to abstain. The presence of the endpoint on 0.40.22 was confirmed, but no model was installed to exercise a real choice response.
- No paid API, Go key, model download, canonical DB write, or production default/flag change occurred. `PROJECT_SPEC.md` gets a short layout/§7 entry for the new offline files only.
