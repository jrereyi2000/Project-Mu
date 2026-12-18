# E2 Prompt/Program Optimization Spike — Fact Gate & Agent Wire

**Date:** 2026-12-17 (corrected 2026-12-18 after audit M-5797 and recheck M-5899)
**Session:** `spike-e2-prompt-opt` (`deepseek-v4.1-flash`, offline + bounded OpenCode Go allowance), HANDOFF **M-5737** for JR's approval of the writing-frontier spikes (**M-5618**); audit fixes by `fix-e2-docs` (**M-5834**, verdict **M-5797**) and `fix2-e2` (**M-5985**, recheck **M-5899**).
**Research:** `docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §5.2 / §9 (Spike 6, E2: context/agent playbook optimization on short-call sites).
**Scope:** offline tooling + tiny bounded Go metric calls only. No production source/config edits, no auto-apply, no PC/Madden/save/DB writes, no paid API / Extra Usage / new provider, unrelated dirty files untouched.

> **Results are in a separate spoiler file: `docs/reference/E2_PROMPT_OPT_RESULTS_OPEN_AFTER_SCORING.md`. Open it only after scoring the Agent Wire held-out blind packet.** This file keeps the method, commands, packet facts, hashes, budget, tests and limits so it does not bias the blind read (audit M-5899 R4).

> **Audit correction notice (M-5797).** The fact-gate measurements from the original live run are withdrawn as invalid: the original scorer could grade a true sentence fragment in place of the contradicted claim (F1), and its claims were not saved, so the run cannot be rescored. The earlier dev table and held-out comparison are therefore not valid results and must not be cited. The current production rubric is still unchanged and no auto-apply exists. The Agent Wire structural result is instruction-following on a block's own length/number rules, not an independent quality win (F3); see the spoiler file.

---

## 1. What was built

- `tools/e2_prompt_opt.py` — a dependency-free, lightweight GEPA/DSPy-style prompt-program search over composable clarification blocks for two short-call sites:
  1. **fact-gate**: the `newsroom.fact_gate.build_rubric()` system prompt on a frozen hand-labelled stored-evidence fixture (`tests/fixtures/e2_prompt_opt/fact_gate_cases.json`, 12 dev cases from the stored 2036 Week 18 runs + 8 held-out cases from the hand-verified 2026 Week 2 triage). Every CONTRADICTED case carries `false_part`: alternative subject+predicate token groups with aliases/digit-word pairs (for example `bears|chicago + 219 + ran|rushed`, `49ers|san francisco + beat|won`, `four|4 + interceptions|INTs`), and every returned claim is treated as relevant (no similarity filter); a contradiction of an unrelated detail about the same team does not pass, and conflicting claims are saved as `ambiguous` for hand review (M-5899 R1). The deterministic gate, fail-open path, `apply_per_game_guard`, groundedness merge and production rubric are never modified. The spike checker is **not** the full production checker (M-5797 F6): it calls `generate_content` directly without `fact_gate.judge`'s retry, the `per_game_keys` rubric argument (which differs for `heldout-bears-219` and `heldout-dallas-run-first`), `apply_per_game_guard`, or the groundedness merge (which alone contradicts `dev-vikings-49ers-winner`); each fact-gate output records this in `checker_fidelity`.
  2. **agent-wire**: the production `newsroom.social_writer.build_post_prompt()` prompt on the frozen 2035 Week 9 benchmark capture, split by account into 10 dev / 8 held-out assignments (`tests/fixtures/e2_prompt_opt/agent_wire_split.json`; the 2 REPLY assignments are excluded because their parent text depends on the model under test). Prompts are rebuilt offline from the capture + committed `agent_accounts.json`/`agent_personas.json` (no DB, no memory block); baseline and candidates use the same builder. A committed small fixture (`tests/fixtures/e2_prompt_opt/agent_wire_capture_fixture.json`) carries the post identity/facts and per-model outputs so a clean checkout passes without the git-ignored capture (M-5797 F7); `--wire-benchmark` can point at the full capture.
- **Search** (same shape for both tracks): seed programs = baseline + each single clarification block; score on dev; one recombination round takes the best dev program + the next-best unseen block; select the best dev program (ties break to the shorter prompt); evaluate the baseline and the selected program once on the held-out split. A prompt-growth cap refuses bloated prompts (`FACT_MAX_EXTRA_CHARS=1800`, `WIRE_MAX_EXTRA_CHARS=1400`). Blocks are authored from general audit classes; the originals of three fact-gate blocks (`definition_note`, `single_game_rate`, `invented_person`) were partly written from held-out cases and their echoed keys/examples were removed after M-5797 F4 (M-5899 R5). A program whose calls error is marked invalid and excluded from selection (F8).
- **Budget guard** (live mode, shared by `run_live` and the single-track `main` path): `tools.go_usage` snapshot before, between every batch and after; it **fails closed** unless all three windows have a fresh finite numeric percent under the guard thresholds (80/95/90%) (M-5797 F2, M-5899 R2). Non-zero status, stale data, error/empty/None snapshots, missing/unknown and non-finite (NaN/Inf) percentages refuse before any call. `LiveRunner` counts every **actual HTTP attempt** at the client's HTTP layer (`_api_client._request_once`, so SDK retries are counted: four 429-then-200 requests count four) and enforces `--max-calls` per attempt; the list-cost ceiling (`--max-list-usd`, default $3.00) reserves the worst-case per-call cost (`max(32,768 max output tokens × $0.60/M = ~$0.02, largest call seen)`) under one lock that includes calls in flight; a reply with no ledger row is unrecorded spend (ledger rows fewer than completed calls) and stops the run; a missing/None/NaN cost is unknown spend that stops the run. `--max-monthly-delta-pct` default 5.0 is re-checked between batches against the before snapshot on both paths, and an unknown/non-finite after-run percentage makes `monthly_delta_ok` false. Go-only model ids are refused before any call.
- **Blind packet output (M-5899 R3):** a live run writes its held-out packet to a **new run folder per run** when `--out-dir` is omitted (`verify_output/e2_prompt_opt/runs/<utc-stamp>-<pid>-<token>/`), refuses before spending any call if an explicit folder already holds a packet, sheet or key (`FileExistsError`; CLI exit 3), and `write_wire_blind_packet` itself refuses to overwrite any of the three files. A packet or winner is written only when **both** held-out arms ran and are valid; a stop between arms reports `status: partial-heldout` with no packet and no `heldout_result`/winner (both tracks; M-5899 R3/R7). If one arm errors the winner is `invalid` and the status is `invalid-heldout`, never `ok`.
- **No auto-apply:** every output JSON carries `"no_auto_apply": true`; only the E2 tool, fixtures, tests and docs are committed.
- **E1 reuse:** the tool reads `tests/fixtures/eval_scoreboard/benchmark_manifest.json` (sha256 `ab08b51d…cfb235`, `e1-2026-12-17`) and records the split linkage: fact-gate dev is E1's dev week `2036-w18`; Agent Wire's benchmark week `2035-w9` is E1's held-out week (`week_is_heldout: true`), and the inner dev/held-out split is account-disjoint (but not subject-disjoint: 4 of 8 held-out assignments, 3/8/16/18, share a game or player with a dev assignment — reported in `shared_subjects`/`shared_heldout_assignments`, M-5797 F4).

**Why no `gepa`/`dspy`:** neither package is installed in the repo venv (`gepa`, `dspy`, `promptfoo`, `inspect_ai` all absent), and this spike did not install packages or add dependencies. The lightweight evolutionary/reflective search above reproduces the essential GEPA discipline — bounded evaluations, composable prompt blocks, dev search, a one-shot held-out evaluation, length cap, no auto-apply — without a new dependency.

---

## 2. Exact commands

Offline validation (no model call; socket-blocked in the test suite):

```
.venv/bin/python -m tools.e2_prompt_opt all --offline --out verify_output/e2_prompt_opt/offline.json
```

Live run (OpenCode Go only; ~3 minutes wall time with 4 workers). Omit `--out-dir` so the run gets a fresh folder; passing an existing packet folder is refused:

```
.venv/bin/python -m tools.e2_prompt_opt all --live \
  --wire-benchmark captures/social_compare/2035_w9_20261112_125730.json \
  --fact-model deepseek-v4.1-flash --wire-model glm-5.3-flash \
  --max-list-usd 3.0 --max-calls 350 --workers 4 \
  --out verify_output/e2_prompt_opt/live.json
```

Tests:

```
.venv/bin/python -m pytest -p no:cacheprovider -m "not integration" tests/test_e2_prompt_opt.py -q
# 42 passed
```

Outputs (git-ignored under `verify_output/e2_prompt_opt/`): `offline.json`, `live.json` (the archived run), and **JR's current unscored packet** — `agent_wire_heldout_blind.md` and `agent_wire_heldout_sheet.csv` directly in `verify_output/e2_prompt_opt/`, with the answer key beside them at `verify_output/e2_prompt_opt/agent_wire_heldout_key.json`. Plainly, that existing packet has **no assignment facts**, used the archived run's constant shuffle seed, and has **no** `verify_output/e2_prompt_opt_key/` folder (that folder does not exist). It is pristine and must not be overwritten; a live run with no `--out-dir` now writes to a new `runs/<stamp>/` folder, and its packet includes each assignment's facts, a random shuffle seed recorded only in the key, and a separate sibling key dir `<run_dir>_key/` (M-5797 F9, M-5899 R3/R4). Do not open the key or the results file until scoring.

Input hashes: **archived run time (`6a95eaa5`, `live.json`) vs current tree after the M-5899 fixes.** Three fact-gate block texts (`definition_note`, `single_game_rate`, `invented_person`) were reworded after the archived run, and the fixture gained `false_part` groups, so the archived run cannot be reproduced from this code and the fact-gate hashes differ (M-5899 R4/R5). No live rerun was made.

| Input | archived run time sha256 | current tree sha256 |
|---|---|---|
| `tests/fixtures/e2_prompt_opt/fact_gate_cases.json` | `a1b93bff25124b76dd9bf597bafea6e16756e7587590e8d45f996bdb36cb85bb` | `eaa11a2b2c432caa320f64e1d02def6062fe5379bff94e04d2966c8eebbdb293` |
| `tests/fixtures/e2_prompt_opt/agent_wire_split.json` | `4b05a5c5d5d86c8bfc9a6baf26bba66327e3baee1c4c059a758ea3bb94e0902c` | `4b05a5c5d5d86c8bfc9a6baf26bba66327e3baee1c4c059a758ea3bb94e0902c` |
| `tests/fixtures/e2_prompt_opt/agent_wire_capture_fixture.json` | `7908a78b4cc044ab1cbdbf100ff6e31c0b1bae92dc1818197c97be041658fc4b` | `7908a78b4cc044ab1cbdbf100ff6e31c0b1bae92dc1818197c97be041658fc4b` |
| `captures/social_compare/2035_w9_20261112_125730.json` (full capture, run time) | `ff1e788f2967a4070b6caa800050111c1ffb1cb218ff6fa3ea8d696a670fa669` | `ff1e788f2967a4070b6caa800050111c1ffb1cb218ff6fa3ea8d696a670fa669` |
| `tests/fixtures/eval_scoreboard/benchmark_manifest.json` | `ab08b51de8500196bacc8a8c6c69e6edde3c0c66c082c7fe71cb7155e0cfb235` | `ab08b51de8500196bacc8a8c6c69e6edde3c0c66c082c7fe71cb7155e0cfb235` |
| `newsroom/config/agent_accounts.json` | `89067b923803733c3a5485a2116f843cff0d710b74c40582c7bbb8633dbabc8d` | `89067b923803733c3a5485a2116f843cff0d710b74c40582c7bbb8633dbabc8d` |
| fact-gate baseline rubric (5367 chars) | `8ee3f08760570e61f7cb4542cf1f5aef87f015056eb119e75a93a24d0bbcb15c` | `8ee3f08760570e61f7cb4542cf1f5aef87f015056eb119e75a93a24d0bbcb15c` |

---

## 3. Budget used (archived live run)

- `tools.go_usage` before → after: **rolling 8% → 9%**, **weekly 85% → 85%**, **monthly 46% → 47%** (`monthly_delta_pct = +1.0`, cap `<= 5.0`; all under the guard thresholds). The 8% before already included **three small smoke calls** made before the run to verify transport: **2 deepseek + 1 glm** (the ledger has 180 rows and **$0.0519** list total including them; M-5797 F10a).
- Go ledger delta for label `e2_prompt_opt` during the run: **177 calls**, models `deepseek-v4.1-flash` and `glm-5.3-flash`; **268,276 input / 127,840 cached / 49,621 output tokens** (output includes thinking); **list cost $0.0506** (cap $3.00, 1.7% of cap); **allowance $0.0389**. No paid API, Extra Usage, new provider or package install.
- No calls were refused by the call or list-cost ceiling; the historical run stayed inside every cap. Its guard implementation nevertheless had the fail-open holes listed in M-5797 F2 and M-5899 R2 (unknown usage passed, rewrites/SDK retries uncounted, monthly cap checked only after, None cost counted as $0, no row counted as $0, reserve not a true bound, NaN percent passed); the corrected tool now fails closed, counts HTTP attempts including SDK retries, refuses unrecorded ledger rows, reserves the worst-case per-call cost under one lock with in-flight calls, re-checks between batches on both paths and treats unknown/non-finite cost/usage as a stop/not-ok.

---

## 4. Fact-gate track (stored evidence; no production change)

> **No valid accuracy measurement from this live run (M-5797 F1).** The original scorer (`claim_similarity` + first-maximum `match_claim`) could grade a true fragment of the sentence in place of the contradicted claim, so the same checker answer scored differently depending on claim order. Every dev miss and the one held-out case separating the two programs were this artifact, and the dev ranking that picked `record_tied` rested on it too. `live.json` stored only a claim count and the matched claim, not the full normalized claims, so the run cannot be rescored and the true scores are unknown. The earlier dev table and held-out comparison are withdrawn and must not be cited as a result. Keeping the production rubric is still right, and nothing was applied.

**What changed after the audits (offline only, no rerun):**

- `score_fact_answer` treats **every returned claim as relevant** (the article is one sentence; the old 0.45 similarity filter dropped contradictions such as "The game went to overtime") and saves every normalized claim (`normalized_claims`). A CONTRADICTED case passes only when a claim covering its `false_part` alternative token groups is CONTRADICTED and no claim covering the false part is SUPPORTED; an unrelated contradiction does not pass. SUPPORTED passes only when at least one claim exists and every claim is SUPPORTED; UNSUPPORTED needs an UNSUPPORTED claim and no CONTRADICTED claim. Results are claim-order independent. The fixture adds `key_tokens` and `false_part` to all CONTRADICTED cases; all 26 plausible answers in the M-5899 repro table are covered in every order (M-5797 F1, M-5899 R1).
- Conflicting covering claims (SUPPORTED and CONTRADICTED for the same false part) are marked `ambiguous` with a `review_reason` and listed in the summary for hand review instead of being scored silently (M-5899 R1).
- Candidate blocks `definition_note`, `single_game_rate` and `invented_person` no longer echo held-out keys or examples (`trench_edge_ovr`, `1-0`, `head_coaches`); they are general clarifications, the archived run cannot be reproduced from the new block texts, and **the existing 8 cases cannot serve as a fresh held-out set for those blocks** — a future rerun needs a fresh labelled held-out set (F4, R5).
- Fixture evidence commentary was removed (`(Dallas won by throwing)`, `no Isaiah Carson appears anywhere in the evidence`); tests now reject label text in evidence (F5).
- The spike checker's difference from production is recorded in `checker_fidelity` in every fact-gate output (F6).
- A call-erroring program is marked invalid and never selected; with every call failing the track reports `status: invalid-no-valid-programs` rather than `ok` (F8); a single invalid held-out arm reports `invalid-heldout`, and a stop between arms reports `partial-heldout` with no winner (M-5899 R3/R7).

The original live run's dev-selection and held-out numbers are not evidence for any rule. A rerun of the fact-gate track requires new Go spend: **JR's call**. A future rerun should use a fresh held-out set and the corrected scorer; the earlier claim that the remaining gap was run-first/categorical reasoning is not supported by a valid measurement.

---

## 5. Agent Wire track (frozen 2035-w9 benchmark; no production change)

Method: the four candidate blocks append general style clarifications to the rebuilt production Agent Wire prompt; the deterministic structural scorer (`mu.e2.agent_wire_structural/v1`) uses the existing `tools.social_quality_report` metrics plus real-X shape targets and a cliché screen, with no LLM judge, and reports instructed and uninstructed components separately (M-5797 F3). `WIRE_BLOCK_COMPONENTS["format_variety"]` now includes `median_words_score` because that block states a word range (M-5899 R8). No production prompt changed.

**The dev selection, held-out numbers, decomposition and interpretation are recorded only in `docs/reference/E2_PROMPT_OPT_RESULTS_OPEN_AFTER_SCORING.md`, which contains spoilers and must stay closed until JR has scored the packet.** The archived run's blind packet for JR is described in §2 above; scoring it is still required before any promotion decision.

---

## 6. Tests and limits

- `tests/test_e2_prompt_opt.py` (**42 passed** on a clean checkout without the git-ignored capture): fixture validation/no split overlap/`key_tokens` + `false_part` presence; wire split account-disjointness, shared-subject reporting and REPLY exclusion; prompt block append + growth cap + no mutation of the production rubric; block text free of held-out keys *and* a stronger dynamic held-out restatement check that also catches a paraphrase (M-5899 R9); evidence free of label commentary; deterministic offline prompt rebuild from the committed fixture; claim-order-independent fact scoring covering all 26 plausible M-5899 answers plus ambiguous-claim review and every fixture case; checker-fidelity disclosure; Go usage window guard failing closed on every unknown shape including status, missing percent and NaN on both paths; ledger None/NaN cost unknown; missing ledger rows (unrecorded spend) stop the run and mark it not ok; SDK HTTP retries counted at `_request_once` and blocked by `max_calls=1`; concurrent workers reserving in-flight calls under the list cap; mid-run usage crossing stops before the next batch on `run_live` and `main`; wire rewrites counted never exceeding `max_calls`; unknown after-usage makes monthly delta not ok; optimiser dev selection + held-out reporting with fake runners (including baseline-wins); stop between held-out arms gives `partial-heldout`, no packet and no winner on both tracks; one invalid held-out arm gives `invalid-heldout`, never `ok`; total outage marks programs invalid and does not select; Agent Wire instructed/uninstructed score reporting; blind packet overwrite refusal (packet/sheet/key), fresh per-run folder, facts/separate key/random seed; socket-blocked offline determinism; CLI offline and live non-Go refusal / window refusal.
- **Limits:** fact-gate held-out is 8 hand-verified claims from one week (one checker call per case at temperature 0, no repeats/variance estimate), and the live run's accuracy numbers are withdrawn (F1); a valid measurement needs a rerun with the corrected scorer and a fresh labelled held-out set. Agent Wire held-out is 8 posts (one model, one week), the prompt was rebuilt from the capture + configs without DB memory, and the structural score is a proxy for the JR blind read, not a voice verdict; the search uses a small authored block library rather than learned GEPA reflections because the optimizer packages are not available offline; no package was installed.
- **Next steps if JR wants a follow-up:** (1) score the current Agent Wire held-out blind sheet first; if JR wants a production prompt/config change, hand the chosen block to a normal audited builder and rerun the E1 scoreboard; (2) if JR approves a fact-gate rerun, build a larger hand-labelled set with a fresh held-out split and run the corrected scorer; (3) optionally wrap the frozen benchmark in promptfoo/Inspect if a dependency is later approved.
