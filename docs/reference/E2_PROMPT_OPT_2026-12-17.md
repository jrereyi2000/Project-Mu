# E2 Prompt/Program Optimization Spike — Fact Gate & Agent Wire

**Date:** 2026-12-17
**Session:** `spike-e2-prompt-opt` (`deepseek-v4.1-flash`, offline + bounded OpenCode Go allowance), HANDOFF **M-5737** for JR's approval of the writing-frontier spikes (**M-5618**).
**Research:** `docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §5.2 / §9 (Spike 6, E2: context/agent playbook optimization on short-call sites).
**Scope:** offline tooling + tiny bounded Go metric calls only. No production source/config edits, no auto-apply, no PC/Madden/save/DB writes, no paid API / Extra Usage / new provider, unrelated dirty files untouched.

---

## 1. What was built

- `tools/e2_prompt_opt.py` — a dependency-free, lightweight GEPA/DSPy-style prompt-program search over composable clarification blocks for two short-call sites:
  1. **fact-gate**: the `newsroom.fact_gate.build_rubric()` system prompt on a frozen hand-labelled stored-evidence fixture (`tests/fixtures/e2_prompt_opt/fact_gate_cases.json`, 12 dev cases from the stored 2036 Week 18 runs + 8 held-out cases from the hand-verified 2026 Week 2 triage). The deterministic gate, fail-open path, `apply_per_game_guard` and production rubric are never modified.
  2. **agent-wire**: the production `newsroom.social_writer.build_post_prompt()` prompt on the frozen 2035 Week 9 benchmark capture, split by account into 10 dev / 8 held-out assignments (`tests/fixtures/e2_prompt_opt/agent_wire_split.json`; the 2 REPLY assignments are excluded because their parent text depends on the model under test). Prompts are rebuilt offline from the capture + committed `agent_accounts.json`/`agent_personas.json` (no DB, no memory block); baseline and candidates use the same builder.
- **Search** (same shape for both tracks): seed programs = baseline + each single clarification block; score on dev; one recombination round takes the best dev program + the next-best unseen block; select the best dev program (ties break to the shorter prompt); evaluate the baseline and the selected program once on the held-out split. A prompt-growth cap refuses bloated prompts (`FACT_MAX_EXTRA_CHARS=1800`, `WIRE_MAX_EXTRA_CHARS=1400`).
- **Budget guard** (live mode): `tools.go_usage` snapshot before/after; refuses to start if the rolling/weekly/monthly windows are at the guard thresholds (80/95/90%); `LiveRunner` enforces a call ceiling (`--max-calls`, default 350) and a list-cost ceiling (`--max-list-usd`, default $3.00); the Go ledger delta is summed for this session's label only; `--max-monthly-delta-pct` default 5.0 is checked against the before/after `go_usage` monthly percentages. Go-only model ids (non-Go ids are refused before any call).
- **No auto-apply:** every output JSON carries `"no_auto_apply": true`; only new files (`tools/e2_prompt_opt.py`, fixtures, tests, this doc) are committed.
- **E1 reuse:** the tool reads `tests/fixtures/eval_scoreboard/benchmark_manifest.json` (sha256 `ab08b51d…cfb235`, `e1-2026-12-17`) and records the split linkage: fact-gate dev is E1's dev week `2036-w18`; Agent Wire's benchmark week `2035-w9` is E1's held-out week (`week_is_heldout: true`), and the inner dev/held-out split is account-disjoint.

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
  --fact-model deepseek-v4.1-flash --wire-model glm-5.3-flash \
  --max-list-usd 3.0 --max-calls 350 --workers 4 \
  --out verify_output/e2_prompt_opt/live.json --out-dir verify_output/e2_prompt_opt
```

Tests:

```
.venv/bin/python -m pytest -p no:cacheprovider -m "not integration" tests/test_e2_prompt_opt.py -q
# 19 passed
```

Outputs (git-ignored under `verify_output/e2_prompt_opt/`): `offline.json`, `live.json`, and the held-out Agent Wire blind-read packet for JR — `agent_wire_heldout_blind.md`, `agent_wire_heldout_sheet.csv`, and the separate `agent_wire_heldout_key.json`.

Input hashes at run time:

| Input | sha256 |
|---|---|
| `tests/fixtures/e2_prompt_opt/fact_gate_cases.json` | `a1b93bff25124b76dd9bf597bafea6e16756e7587590e8d45f996bdb36cb85bb` |
| `tests/fixtures/e2_prompt_opt/agent_wire_split.json` | `4b05a5c5d5d86c8bfc9a6baf26bba66327e3baee1c4c059a758ea3bb94e0902c` |
| `captures/social_compare/2035_w9_20261112_125730.json` | `ff1e788f2967a4070b6caa800050111c1ffb1cb218ff6fa3ea8d696a670fa669` |
| `tests/fixtures/eval_scoreboard/benchmark_manifest.json` | `ab08b51de8500196bacc8a8c6c69e6edde3c0c66c082c7fe71cb7155e0cfb235` |
| `newsroom/config/agent_accounts.json` | `89067b923803733c3a5485a2116f843cff0d710b74c40582c7bbb8633dbabc8d` |
| fact-gate baseline rubric (5367 chars) | `8ee3f08760570e61f7cb4542cf1f5aef87f015056eb119e75a93a24d0bbcb15c` |

---

## 3. Budget used (live run)

- `tools.go_usage` before → after: **rolling 8% → 9%**, **weekly 85% → 85%**, **monthly 46% → 47%** (`monthly_delta_pct = +1.0`, cap `<= 5.0`; all under the guard thresholds). The 8% before already included two small smoke calls (one fact-gate case, one Agent Wire post) made to verify transport before the full run.
- Go ledger delta for label `e2_prompt_opt`: **177 calls** (176 runner `before_call` reservations + one Agent Wire guard rewrite), models `deepseek-v4.1-flash` and `glm-5.3-flash`; **268,276 input / 127,840 cached / 49,621 output tokens** (output includes thinking); **list cost $0.0506** (cap $3.00, 1.7% of cap); **allowance $0.0389**. No paid API, Extra Usage, new provider or package install.
- No calls were refused by the call or list-cost ceiling; `list_cost_ok` and `monthly_delta_ok` are both `true` in `live.json`.

---

## 4. Fact-gate track (stored evidence; no production change)

Candidate blocks tested: `record_tied`, `definition_note`, `single_game_rate`, `invented_person`, `wrong_name_identity`.

**Dev (12 stored 2036-w18 cases):**

| program | accuracy | correct | rubric chars |
|---|---:|---:|---:|
| baseline | 0.8333 | 10/12 | 5367 |
| `record_tied` | **1.0000** | **12/12** | 5750 |
| `single_game_rate` | 0.9167 | 11/12 | 5907 |
| `invented_person` | 0.9167 | 11/12 | 5913 |
| `wrong_name_identity` | 0.9167 | 11/12 | 5636 |
| `definition_note` | 0.8333 | 10/12 | 5743 |
| `record_tied+invented_person` (recombination) | 0.8333 | 10/12 | 6296 |

Selected on dev: **`record_tied`** (100% dev). Baseline dev misses were `dev-jason-rivers-name` (expected CONTRADICTED, got SUPPORTED) and `dev-mendoza-ints` (expected CONTRADICTED, got SUPPORTED).

**Held-out (8 hand-verified 2026 Week 2 triage claims):**

⚠️ **No held-out win — baseline retained; nothing applied.** The dev-selected `record_tied` program **regressed** on held-out: baseline **5/8 (0.625)** vs selected **4/8 (0.500)**, delta **−0.125**. Baseline already passes five held-out cases — including the per-game single-game case (`heldout-bears-219`) and the coach-index case (`heldout-dan-quinn`, SUPPORTED after the coach-index fix). The three baseline failures are the same triage shapes the research warned about: `heldout-gb-dal-atl-running` (expected CONTRADICTED, got UNSUPPORTED), `heldout-dallas-run-first` (expected CONTRADICTED, got SUPPORTED), and `heldout-trench-edge-advantage` (expected SUPPORTED, got CONTRADICTED — the scale-note-read-as-value false positive). `record_tied` did not fix those and additionally flipped `heldout-afc-west-1-0` to SUPPORTED.

Kill-criterion reading (research §9): *no held-out win* → **do not apply**; the fact-gate rubric stays unchanged. This is a useful negative result: on the triage set the current rubric's remaining gap is definition/scale-note handling and run-first/categorical reasoning, not the record-tied rule; a future iteration should search on a larger hand-labelled set built around those classes (and evaluate each candidate on held-out only once).

---

## 5. Agent Wire track (frozen 2035-w9 benchmark; no production change)

Candidate blocks tested: `format_variety`, `fresh_openers`, `fan_numbers`, `beat_texture`.

**Dev (10 assignments):**

| program | score | structured | guard clean | median words | 3+ numbers | cliché share |
|---|---:|---:|---:|---:|---:|---:|
| baseline | 0.8546 | 100% | 100% | — | — | 0% |
| `fan_numbers` | **0.8609** | 100% | 100% | — | — | 0% |
| `fan_numbers+fresh_openers` | 0.8380 | 100% | 100% | — | — | 10% |
| `fresh_openers` | 0.8292 | 100% | 100% | — | — | 0% |
| `format_variety` | 0.8030 | 90% | 100% | — | — | 10% |
| `beat_texture` | 0.7666 | 100% | 100% | — | — | 10% |

Selected on dev: **`fan_numbers`**.

**Held-out (8 assignments, disjoint accounts; automated deterministic structural score `mu.e2.agent_wire_structural/v1`):**

| metric | baseline | `fan_numbers` | delta |
|---|---:|---:|---:|
| **structural score** | 0.7660 | **0.8668** | **+0.1008** |
| structured parse rate | 100% | 100% | 0 |
| guard-clean rate | 87.5% | **100%** | +12.5 pp |
| distinct openers / opener ratio | 8 / 1.0 | 8 / 1.0 | 0 |
| median words (real-X target 22) | 27.0 | **22.5** | closer |
| posts with 3+ numbers (gate ≤15%) | 50.0% | **12.5%** | −37.5 pp |
| mean numbers per post | 2.375 | **1.25** | −1.125 |
| cliché post share | 0% | 0% | 0 |
| hashtag share (real 30%) | 0% | 0% | 0 |
| multi-line share (real ~51%) | 12.5% | 12.5% | 0 |
| question share (real 7%) | 12.5% | 0% | −12.5 pp |
| no closing punctuation (real ~75%) | 87.5% | 87.5% | 0 |
| forward-looking share | 12.5% | 50.0% | +37.5 pp |

The selected `fan_numbers` block is the length/number discipline rule: fan reactions stay short (about 5–25 words) with zero or one number, leave the score/stat line to reporters unless it is the point, and never cite 3+ numbers. The held-out result is a **deterministic structural win** (mostly the 3+ numbers gate and guard-clean rate; median words closer to the real-X norm). The real-X hashtag/multi-line shares remain at 0% on this small sample; `format_variety` did not win dev (it dropped one structured parse and increased cliché share on 10 posts), which is a caution against a broad format mandate on a short benchmark.

**Held-out blind read still required (research §9/§10 #14).** JR's packet is at `verify_output/e2_prompt_opt/agent_wire_heldout_blind.md` (anonymous A/B pairs, no model names/metrics) with `agent_wire_heldout_sheet.csv`; the mapping is in the separate `agent_wire_heldout_key.json`. Do not open the key until scoring. No prompt change is applied to `newsroom/social_writer.py` or configs; promotion would need a JR blind-read win plus the normal audit.

---

## 6. Tests and limits

- `tests/test_e2_prompt_opt.py` (19 passed): fixture validation/no split overlap; wire split account-disjointness and REPLY exclusion; prompt block append + growth cap + no mutation of the production rubric; deterministic offline prompt rebuild; fact claim matching/scoring; Go usage window guard; live runner call ceiling and ledger delta label filter; optimizer dev selection + held-out reporting with fake runners (including the baseline-wins path); blind packet hides baseline/candidate labels and model ids; socket-blocked offline determinism; CLI offline and live non-Go refusal / window refusal.
- **Limits:** fact-gate held-out is 8 hand-verified claims from one week (one checker call per case at temperature 0, no repeats/variance estimate); Agent Wire held-out is 8 posts (one model, one week), the prompt was rebuilt from the capture + configs without DB memory, and the structural score is a proxy for the JR blind read, not a voice verdict. The search uses a small authored block library rather than learned GEPA reflections because the optimizer packages are not available offline; no package was installed. The fact-gate negative held-out result is reported as-is; the kill criterion is met for the dev-selected rule.
- **Next steps if JR wants a follow-up:** (1) read the Agent Wire held-out blind sheet; if JR prefers `fan_numbers` or a revised block, hand it to a normal audited builder for a production prompt/config change and rerun the E1 scoreboard; (2) build a larger fact-gate labelled set from stored triage/audit findings (definition/scale-note, categorical run-first, per-game, record, identity) and re-run E2 with a larger budget; (3) optionally wrap the frozen benchmark in promptfoo/Inspect if a dependency is later approved.
