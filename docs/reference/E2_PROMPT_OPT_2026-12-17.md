# E2 Prompt/Program Optimization Spike — Fact Gate & Agent Wire

**Date:** 2026-12-17 (corrected 2026-12-18 after audit M-5797)
**Session:** `spike-e2-prompt-opt` (`deepseek-v4.1-flash`, offline + bounded OpenCode Go allowance), HANDOFF **M-5737** for JR's approval of the writing-frontier spikes (**M-5618**); audit fixes by `fix-e2-docs` (**M-5834**, verdict **M-5797**).
**Research:** `docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §5.2 / §9 (Spike 6, E2: context/agent playbook optimization on short-call sites).
**Scope:** offline tooling + tiny bounded Go metric calls only. No production source/config edits, no auto-apply, no PC/Madden/save/DB writes, no paid API / Extra Usage / new provider, unrelated dirty files untouched.

> **Audit correction notice (M-5797).** The fact-gate measurements from the original live run are withdrawn as invalid: the original scorer could grade a true sentence fragment in place of the contradicted claim (F1), and its claims were not saved, so the run cannot be rescored. The earlier dev table and held-out comparison are therefore not valid results and must not be cited. The current production rubric is still unchanged and no auto-apply exists. Agent Wire's structural gain is instruction-following on the block's own length/number rules, not an independent quality win (F3).

---

## 1. What was built

- `tools/e2_prompt_opt.py` — a dependency-free, lightweight GEPA/DSPy-style prompt-program search over composable clarification blocks for two short-call sites:
  1. **fact-gate**: the `newsroom.fact_gate.build_rubric()` system prompt on a frozen hand-labelled stored-evidence fixture (`tests/fixtures/e2_prompt_opt/fact_gate_cases.json`, 12 dev cases from the stored 2036 Week 18 runs + 8 held-out cases from the hand-verified 2026 Week 2 triage). Every case carries `key_tokens` naming the false/key part so a contradiction of an unrelated fragment cannot pass (M-5797 F1). The deterministic gate, fail-open path, `apply_per_game_guard`, groundedness merge and production rubric are never modified. The spike checker is **not** the full production checker (M-5797 F6): it calls `generate_content` directly without `fact_gate.judge`'s retry, the `per_game_keys` rubric argument (which differs for `heldout-bears-219` and `heldout-dallas-run-first`), `apply_per_game_guard`, or the groundedness merge (which alone contradicts `dev-vikings-49ers-winner`); each fact-gate output records this in `checker_fidelity`.
  2. **agent-wire**: the production `newsroom.social_writer.build_post_prompt()` prompt on the frozen 2035 Week 9 benchmark capture, split by account into 10 dev / 8 held-out assignments (`tests/fixtures/e2_prompt_opt/agent_wire_split.json`; the 2 REPLY assignments are excluded because their parent text depends on the model under test). Prompts are rebuilt offline from the capture + committed `agent_accounts.json`/`agent_personas.json` (no DB, no memory block); baseline and candidates use the same builder. A committed small fixture (`tests/fixtures/e2_prompt_opt/agent_wire_capture_fixture.json`) carries the post identity/facts and per-model outputs so a clean checkout passes without the git-ignored capture (M-5797 F7); `--wire-benchmark` can point at the full capture.
- **Search** (same shape for both tracks): seed programs = baseline + each single clarification block; score on dev; one recombination round takes the best dev program + the next-best unseen block; select the best dev program (ties break to the shorter prompt); evaluate the baseline and the selected program once on the held-out split. A prompt-growth cap refuses bloated prompts (`FACT_MAX_EXTRA_CHARS=1800`, `WIRE_MAX_EXTRA_CHARS=1400`). Blocks are authored from general audit classes, not copied from held-out cases (M-5797 F4); a program whose calls error is marked invalid and excluded from selection (F8).
- **Budget guard** (live mode, shared by `run_live` and the single-track `main` path): `tools.go_usage` snapshot before, between every batch and after; it **fails closed** unless all three windows have a fresh numeric percent under the guard thresholds (80/95/90%) (M-5797 F2). Non-zero status, stale data, error/empty/None snapshots and missing/unknown percentages refuse before any call. `LiveRunner` counts every actual `generate_content` call at a client proxy (rewrites/retries included), enforces `--max-calls` (default 350), a list-cost ceiling (`--max-list-usd`, default $3.00) with a worst-case batch reserve, and treats a missing/None cost as unknown spend that stops the run. `--max-monthly-delta-pct` default 5.0 is re-checked between batches against the before snapshot, and an unknown after-run percentage makes `monthly_delta_ok` false. Go-only model ids are refused before any call.
- **No auto-apply:** every output JSON carries `"no_auto_apply": true`; only the E2 tool, fixtures, tests and docs are committed.
- **E1 reuse:** the tool reads `tests/fixtures/eval_scoreboard/benchmark_manifest.json` (sha256 `ab08b51d…cfb235`, `e1-2026-12-17`) and records the split linkage: fact-gate dev is E1's dev week `2036-w18`; Agent Wire's benchmark week `2035-w9` is E1's held-out week (`week_is_heldout: true`), and the inner dev/held-out split is account-disjoint (but not subject-disjoint: 4 of 8 held-out assignments, 3/8/16/18, share a game or player with a dev assignment — reported in `shared_subjects`/`shared_heldout_assignments`, M-5797 F4).

**Why no `gepa`/`dspy`:** neither package is installed in the repo venv (`gepa`, `dspy`, `promptfoo`, `inspect_ai` all absent), and this spike did not install packages or add dependencies. The lightweight evolutionary/reflective search above reproduces the essential GEPA discipline — bounded evaluations, composable prompt blocks, dev search, a one-shot held-out evaluation, length cap, no auto-apply — without a new dependency.

---

## 2. Exact commands

Offline validation (no model call; socket-blocked in the test suite):

```
.venv/bin/python -m tools.e2_prompt_opt all --offline --out verify_output/e2_prompt_opt/offline.json
```

Live run (OpenCode Go only; ~3 minutes wall time with 4 workers):

```
.venv/bin/python -m tools.e2_prompt_opt all --live \
  --wire-benchmark captures/social_compare/2035_w9_20261112_125730.json \
  --fact-model deepseek-v4.1-flash --wire-model glm-5.3-flash \
  --max-list-usd 3.0 --max-calls 350 --workers 4 \
  --out verify_output/e2_prompt_opt/live.json --out-dir verify_output/e2_prompt_opt
```

Tests:

```
.venv/bin/python -m pytest -p no:cacheprovider -m "not integration" tests/test_e2_prompt_opt.py -q
# 31 passed
```

Outputs (git-ignored under `verify_output/e2_prompt_opt/`): `offline.json`, `live.json`, and the held-out Agent Wire blind-read packet for JR — `agent_wire_heldout_blind.md` and `agent_wire_heldout_sheet.csv` in the output dir, with the answer key in a separate sibling key dir (`verify_output/e2_prompt_opt_key/agent_wire_heldout_key.json`) and a random shuffle seed recorded only in the key (M-5797 F9). The packet includes each assignment's facts so factual soundness can be judged.

Input hashes at run time (the run used the full git-ignored capture; the committed fixture is the clean-checkout equivalent for post identity/facts/output text):

| Input | sha256 |
|---|---|
| `tests/fixtures/e2_prompt_opt/fact_gate_cases.json` (updated fixture now carries `key_tokens` and clean evidence) | `2cb25b402109dd027e6fde293e0fb654a921acb52e2ef538110cb4fbd9128156` |
| `tests/fixtures/e2_prompt_opt/agent_wire_split.json` | `4b05a5c5d5d86c8bfc9a6baf26bba66327e3baee1c4c059a758ea3bb94e0902c` |
| `tests/fixtures/e2_prompt_opt/agent_wire_capture_fixture.json` | `7908a78b4cc044ab1cbdbf100ff6e31c0b1bae92dc1818197c97be041658fc4b` |
| `captures/social_compare/2035_w9_20261112_125730.json` (full capture, run time) | `ff1e788f2967a4070b6caa800050111c1ffb1cb218ff6fa3ea8d696a670fa669` |
| `tests/fixtures/eval_scoreboard/benchmark_manifest.json` | `ab08b51de8500196bacc8a8c6c69e6edde3c0c66c082c7fe71cb7155e0cfb235` |
| `newsroom/config/agent_accounts.json` | `89067b923803733c3a5485a2116f843cff0d710b74c40582c7bbb8633dbabc8d` |
| fact-gate baseline rubric (5367 chars) | `8ee3f08760570e61f7cb4542cf1f5aef87f015056eb119e75a93a24d0bbcb15c` |

---

## 3. Budget used (live run)

- `tools.go_usage` before → after: **rolling 8% → 9%**, **weekly 85% → 85%**, **monthly 46% → 47%** (`monthly_delta_pct = +1.0`, cap `<= 5.0`; all under the guard thresholds). The 8% before already included **three small smoke calls** made before the run to verify transport: **2 deepseek + 1 glm** (the ledger has 180 rows and **$0.0519** list total including them; M-5797 F10a).
- Go ledger delta for label `e2_prompt_opt` during the run: **177 calls**, models `deepseek-v4.1-flash` and `glm-5.3-flash`; **268,276 input / 127,840 cached / 49,621 output tokens** (output includes thinking); **list cost $0.0506** (cap $3.00, 1.7% of cap); **allowance $0.0389**. No paid API, Extra Usage, new provider or package install.
- No calls were refused by the call or list-cost ceiling; the historical run stayed inside every cap. Its guard implementation nevertheless had the fail-open holes listed in M-5797 F2 (unknown usage passed, rewrites uncounted, monthly cap checked only after, None cost counted as $0); the corrected tool now fails closed, counts calls at `generate_content`, re-checks between batches and treats unknown cost/usage as a stop/not-ok.

---

## 4. Fact-gate track (stored evidence; no production change)

> **No valid accuracy measurement from this live run (M-5797 F1).** The original scorer (`claim_similarity` + first-maximum `match_claim`) could grade a true fragment of the sentence in place of the contradicted claim, so the same checker answer scored differently depending on claim order. Every dev miss and the one held-out case separating the two programs were this artifact, and the dev ranking that picked `record_tied` rested on it too. `live.json` stored only a claim count and the matched claim, not the full normalized claims, so the run cannot be rescored and the true scores are unknown. The earlier dev table and held-out comparison are withdrawn and must not be cited as a result. Keeping the production rubric is still right, and nothing was applied.

**What changed after the audit (offline only, no rerun):**

- `score_fact_answer` now scores at case level and saves every normalized claim (`normalized_claims`). A CONTRADICTED label passes only when a relevant claim covering the case's `key_tokens` is CONTRADICTED; SUPPORTED passes only when at least one relevant claim exists and every relevant claim is SUPPORTED; UNSUPPORTED needs a relevant UNSUPPORTED claim and no relevant CONTRADICTED claim. Results do not depend on claim order. The fixture adds `key_tokens` to all 20 cases (for example `four interceptions`, `Elton Truman`, `only two`).
- Candidate blocks `definition_note`, `single_game_rate` and `invented_person` no longer echo held-out keys or examples (`trench_edge_ovr`, `1-0`, `head_coaches`); they are general clarifications, and **the existing 8 cases cannot serve as a fresh held-out set for those blocks** — a future rerun needs a fresh labelled held-out set (F4).
- Fixture evidence commentary was removed (`(Dallas won by throwing)`, `no Isaiah Carson appears anywhere in the evidence`); tests now reject label text in evidence (F5).
- The spike checker's difference from production is recorded in `checker_fidelity` in every fact-gate output (F6).
- A call-erroring program is marked invalid and never selected; with every call failing the track reports `status: invalid-no-valid-programs` rather than `ok` (F8).

The original live run's dev-selection and held-out numbers are not evidence for any rule. A rerun of the fact-gate track requires new Go spend: **JR's call**. A future rerun should use a fresh held-out set and the corrected scorer; the earlier claim that the remaining gap was run-first/categorical reasoning is not supported by a valid measurement.

---

## 5. Agent Wire track (frozen 2035-w9 benchmark; no production change)

Candidate blocks tested: `format_variety`, `fresh_openers`, `fan_numbers`, `beat_texture`.

**Dev (10 assignments):**

| program | score | structured | guard clean | median words | 3+ numbers | cliché share |
|---|---:|---:|---:|---:|---:|---:|
| baseline | 0.8546 | 100% | 100% | 26.5 | 20% | 0% |
| `fan_numbers` | **0.8609** | 100% | 100% | 20.0 | 10% | 0% |
| `fan_numbers+fresh_openers` | 0.8380 | 100% | 100% | 22.0 | 30% | 10% |
| `fresh_openers` | 0.8292 | 100% | 100% | 23.5 | 10% | 0% |
| `format_variety` | 0.8030 | 90% | 100% | 25.0 | 20% | 10% |
| `beat_texture` | 0.7666 | 100% | 100% | 23.0 | 40% | 10% |

Selected on dev: **`fan_numbers`**. The dev selection margin is only **0.0063** (paired bootstrap 95% interval **−0.042 to +0.075**) — noise, not a clear dev winner.

> **Spoiler notice (M-5797 F9).** The paragraphs below describe the selected block and the held-out result. If you are the blind reader, score `agent_wire_heldout_blind.md` first; the packet now prints the assignment facts, the key lives in the separate `_key` directory, and the shuffle seed is random, not a constant in the code.

**Held-out (8 assignments, disjoint accounts; automated deterministic structural score `mu.e2.agent_wire_structural/v1`):**

| metric | baseline | `fan_numbers` | delta |
|---|---:|---:|---:|
| **structural score** | 0.7660 | **0.8668** | **+0.1008** |
| uninstructed score (length/number/guard components removed) | 0.8022 | 0.7976 | **−0.0046** |
| structured parse rate | 100% | 100% | 0 |
| guard-clean rate | 87.5% | **100%** | +12.5 pp |
| distinct openers / opener ratio | 8 / 1.0 | 8 / 1.0 | 0 |
| median words (real-X target 22) | 27.0 | **22.5** | closer |
| posts with 3+ numbers (gate ≤15%) | 50.0% (4/8) | **12.5%** (1/8) | −37.5 pp |
| mean numbers per post | 2.375 | **1.25** | −1.125 |
| cliché post share | 0% | 0% | 0 |
| hashtag share (real 30%) | 0% | 0% | 0 |
| multi-line share (real ~51%) | 12.5% | 12.5% | 0 |
| question share (real 7%) | 12.5% | 0% | −12.5 pp |
| no closing punctuation (real ~75%) | 87.5% | 87.5% | 0 |
| forward-looking share | 12.5% | 50.0% | +37.5 pp |

**The +0.1008 is circular and uncertain (M-5797 F3).** The selected `fan_numbers` block instructs fan reactions to stay short (about 5–25 words) and cite zero or one number, never 3+ numbers. The scorer rewards median words near 22 and ≤15% of posts with 3+ numbers, so the gain says **the model followed the block's own length/number instruction**; no independent score component improved. Component decomposition: `number_score` **+0.07000**, `guard_clean_rate` **+0.01875** (one baseline post was "rewritten once for length", so also a length effect), `median_words_score` **+0.01500**, `question_score` **−0.00300** = **+0.10075** (rounded 0.1008). In counts, posts with 3+ numbers went from **4 of 8 to 1 of 8**. Exact paired swap test: **p = 0.125 two-sided** (0.0625 one-sided); paired bootstrap 95% interval **+0.015 to +0.165**; one sample per post at temperature 0.9. Removing the components the block instructs (`median_words_score`, `number_score`, `guard_clean_rate`) leaves the held-out uninstructed score basically flat/slightly down (0.8022 → 0.7976, −0.0046).

**Split subject overlap (M-5797 F4).** The inner split is account-disjoint, but 4 of 8 held-out assignments (3, 8, 16, 18) share their game or player subject with a dev assignment; the validator now reports `shared_subjects` and `shared_heldout_assignments` instead of only claiming disjoint accounts.

The real-X hashtag share remains 0% on this small sample; multi-line share is **12.5%** (not 0%, matching the table above, M-5797 F10b); `format_variety` did not win dev (it dropped one structured parse and increased cliché share on 10 posts), a caution against a broad format mandate on a short benchmark.

**Held-out blind read still required (research §9/§10 #14).** JR's packet is in the output dir (`verify_output/e2_prompt_opt/agent_wire_heldout_blind.md`, anonymous A/B pairs with facts, no model names/metrics) with `agent_wire_heldout_sheet.csv`; the mapping is in the separate key directory (`verify_output/e2_prompt_opt_key/agent_wire_heldout_key.json`). Do not open the key until scoring. No prompt change is applied to `newsroom/social_writer.py` or configs; promotion would need a JR blind-read win plus the normal audit.

---

## 6. Tests and limits

- `tests/test_e2_prompt_opt.py` (**31 passed** on a clean checkout without the git-ignored capture, M-5797 F7): fixture validation/no split overlap/`key_tokens` presence; wire split account-disjointness, shared-subject reporting and REPLY exclusion; prompt block append + growth cap + no mutation of the production rubric; block text free of held-out keys; evidence free of label commentary; deterministic offline prompt rebuild from the committed fixture; order-independent case-level fact scoring with key-token guards for every fixture case (split fragments in every order; all-SUPPORTED, unrelated-fragment CONTRADICTED and false-CONTRADICTED-on-SUPPORTED all fail); checker-fidelity disclosure; Go usage window guard failing closed on every unknown shape; ledger None cost treated as unknown; live runner call ceiling and ledger-delta label filter; mid-run usage crossing stops before the next batch; wire rewrites counted at `generate_content` never exceeding `max_calls`; unknown after-usage makes monthly delta not ok; optimiser dev selection + held-out reporting with fake runners (including baseline-wins); total outage marks programs invalid and does not select; Agent Wire instructed/uninstructed score reporting; blind packet includes facts, keeps the key elsewhere and uses a random seed; socket-blocked offline determinism; CLI offline and live non-Go refusal / window refusal.
- **Limits:** fact-gate held-out is 8 hand-verified claims from one week (one checker call per case at temperature 0, no repeats/variance estimate), and the live run's accuracy numbers are withdrawn (F1); a valid measurement needs a rerun with the corrected scorer and a fresh labelled held-out set. Agent Wire held-out is 8 posts (one model, one week), the prompt was rebuilt from the capture + configs without DB memory, and the structural score is a proxy for the JR blind read, not a voice verdict; the gain is instruction-following on instructed components. The search uses a small authored block library rather than learned GEPA reflections because the optimizer packages are not available offline; no package was installed.
- **Next steps if JR wants a follow-up:** (1) read the Agent Wire held-out blind sheet; if JR prefers `fan_numbers` or a revised block, hand it to a normal audited builder for a production prompt/config change and rerun the E1 scoreboard; (2) if JR approves a fact-gate rerun, build a larger hand-labelled set with a fresh held-out split and run the corrected scorer; (3) optionally wrap the frozen benchmark in promptfoo/Inspect if a dependency is later approved.
