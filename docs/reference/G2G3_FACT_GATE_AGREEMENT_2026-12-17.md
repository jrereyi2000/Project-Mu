# G2/G3 fact-gate two-reader agreement + claim certificates — offline spike report

**Status:** offline prototype and evaluation, landed for audit. Session `spike-g2g3-factgate`
(`deepseek-v4.1-flash`), 2026-12-17, HANDOFF **M-5735** (writing-frontier Spike 3, source
`docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §4.2/§9, citing M-5618). **No live model call,
no paid API, no PC/Madden/DB write, no migration.** Only new files plus one `PROJECT_SPEC.md` hunk
(shared-file commit via `tools.commit_paths --include-range`); `newsroom/fact_gate.py`,
`newsroom/groundedness.py` and `newsroom/swarm_dispatcher.py` were **not edited** (leased by
`quote-ledger-build` at build time; the integration seam is documented below).

## 1. What landed

| Path | What it is |
|---|---|
| `newsroom/fact_gate_agreement.py` | New additive module: two-reader agreement on LLM `CONTRADICTED` claims, GauntletScore-style evidence ledger, structured claim certificates with code-verified evidence spans and numeric source fields. Same call/result shape as `fact_gate.check` plus additive `certificates`, `evidence_ledger`, `agreement`; `maybe_check` production seam is opt-in via `FACT_GATE_TWO_READER=1`. |
| `tests/test_fact_gate_agreement.py` | 41 offline tests (fake clients/fixtures; no network/DB): deterministic-hard preservation, agreement/disagreement/fail-open/retry, span verification, source fields/numeric check, check types, result-shape compatibility, `certify_result`, verified-set metrics, stored-payload replay. |
| `tests/fixtures/fact_gate_agreement/verified_set.json` | Hand-verified set: the 8 claims from `FACT_GATE_FLAG_TRIAGE_2026-11-13.md` §2 (6 TP, 2 FP) + known true positives (Carson fabrication, synthetic stat line, deterministic G1 game winner) + 2 clean controls = 13 items (9 gold contradictions, 1 hard). |
| `tests/fixtures/fact_gate_agreement/stored_payload_sample.json` | 16 stored veracity claims sampled from the archived runs (stable fixture; full archives are used when present). |
| `tools/fact_gate_g2g3_eval.py` | Offline evaluation harness: verified-set policy comparison (precision/recall/extra-call cost) + 22-article stored-payload certificate replay (`python3 -m tools.fact_gate_g2g3_eval [--json] [--no-replay]`). |
| `docs/reference/G2G3_FACT_GATE_AGREEMENT_2026-12-17.md` | This report. |

## 2. Design

### G2 — two-reader agreement only where it matters

- **First reader:** the existing `fact_gate.check()` runs unchanged (rubric, parse repair/retry,
  per-game guard, deterministic `groundedness.analyze` merge via `merge_grounding_findings`, fail-open
  skip). Its result is never altered by certificate code.
- **Deterministic findings stay hard.** Any groundedness finding (`quote_provenance`, `identity`,
  `record`, `game_result`, `stat_line`, `standings`, `award`, `injury`, `transaction`, including a G1
  finding merged into `claims`) is marked `hard: true`, recorded in the ledger as
  `code_rule: "deterministic_hard"`, **never sent to the second reader**, and never downgraded. A
  deterministic finding that duplicates an LLM catch marks that LLM claim hard too.
- **Only LLM `CONTRADICTED` claims are contested.** On a clean article there is no second call. On a
  flagged article the second reader gets **one claim-scoped call** (the same evidence window plus
  only the contested claims, no full article) at temperature 0/low thinking/same 32,768 output cap,
  with its own independent rubric; one parse retry mirrors `fact_gate.judge`, never a loop.
  `FACT_GATE_SECOND_MODEL` / `second_model` can name another Go model (cross-family); the default is
  the resolved gate model with the independent prompt/reader.
- **Agreement rule.** A contested claim stays `CONTRADICTED` only when the second reader returns
  `CONTRADICTED` (`two_reader_agree`). An explicit `SUPPORTED`/`UNSUPPORTED`/`ABSTAIN` answer
  downgrades it to `UNSUPPORTED` with `checker_verdict: "CONTRADICTED"`,
  `guard: "two_reader_disagreement"`, `agreement: false`, `ledger_rule: "two_reader_no_agreement"`;
  counts/ok are recomputed, and the existing `rewrite_prompt`/dispatcher flow no longer sees it as a
  contradiction (`rewrite_prompt([c for c in claims if c["verdict"] == "CONTRADICTED"])` is empty).
- **Fail-open.** First-reader outage returns the exact skipped shape. Second-reader outage (no client,
  build/transport error, unparsable answer after one retry, or a missing answer for a claim) keeps
  the first reader's verdict with `ledger_rule: "second_reader_unavailable"` — the gate never goes
  blind and never raises. Any certificate/agreement exception returns the first-reader result
  unchanged with `agreement.error`.
- **Rewrite flow.** Confirmed LLM contradictions and hard deterministic findings remain in `claims`
  exactly as before, so `_apply_fact_gate` requests one rewrite and re-checks using the same
  `rewrite_prompt`/kept-better rules. `check()`/`maybe_check()` return all the old result keys
  (`claims`, `counts`, `ok`, `model`, `truncated`, `truncation`, `quote_provenance`, `grounding`)
  with `claim`/`evidence`/`derived` preserved, plus additive fields.

### G3 — structured claim certificates and evidence spans

One certificate per claim (`result["certificates"]`, also attached to each claim as `certificate`):

- `claim`, final `verdict`, `check_type` (`score_result`, `stat_line`, `standings`, `record`,
  `quote_provenance`, `identity_role`, `award_status`, `injury_status`, `transaction`, `chronology`,
  `other`) and `check_type_source` (`issue` for deterministic categories, else `inferred`);
  `category`/`check` when a deterministic issue supplied them; `hard`/`deterministic`.
- `evidence_span`, `span_verified`, `span_match` (`exact` / `normalized` / `missing` / `not_a_span`),
  `span_status` (`verified` / `unverified` / `not_in_evidence` / `no_quote`), `quote_status`,
  `span_start`/`span_end` offsets into the evidence window, and `span_text` (the actual code-located
  source text). Absence markers ("not in evidence", "not in press conference transcript", "not in
  canonical quote ledger") are classified `not_in_evidence`, never as a verified span.
- `source_fields` for structured numeric evidence (`key: value`, `key=value`, and underscore-key
  `key value` forms; value, parsed number, `per_game` flag, form), and `numeric_check` (`status`:
  `match` / `partial` / `mismatch` / `no_claim_number` / `no_source_numbers`, with `claim_numbers`,
  `quote_numbers`, `source_numbers`, `matched`, `missing`, `span_verified`).
- `code_rules` listing applied rules (`deterministic_groundedness`, `span_verified`,
  `absence_marker`, `numeric_*`, `per_game_guard`).

`result["evidence_ledger"]` holds one entry per first-reader-flagged contradiction (including
downgraded and guarded ones): `claim`, `first_verdict`/`final_verdict`, `hard`, `code_rule`,
`agreed`, `reader1` (`model`, `verdict: CONTRADICTED`, evidence quote, `span_verified`, `check_type`),
`reader2` (`model`, `verdict`, `evidence`, `check_type` or `None`), `certificate_index`,
`check_type`, `span_verified`. Certificates never change a verdict by themselves; they make every
finding auditable and testable and feed the agreement ledger.

## 3. Offline evaluation (no live calls, $0)

Command: `python3 -m tools.fact_gate_g2g3_eval` (JSON: `--json`).

### 3.1 Verified set (13 items: 9 gold contradictions, 4 negatives, 1 hard)

Gold set = triage §2 rows 1–8 (6 TP, 2 FP, all stored CONTRADICTED), Carson fabrication, synthetic
fabricated stat line, deterministic wrong game winner (hard), and two clean controls
(SUPPORTED/UNSUPPORTED). Reader 1 predicts CONTRADICTED on 9 TP + 2 triage FP (11 predictions) and
clean on the 4 other negatives, so 9 TP, 2 FP, 0 FN.

| Policy | TP | FP | FN | Precision | Recall | Extra 2nd-reader calls |
|---|---:|---:|---:|---:|---:|---:|
| Single reader (today) | 9 | 2 | 0 | 0.8182 | 1.0 | 0 |
| Two-reader, oracle 2nd reader | 9 | 0 | 0 | **1.0** | **1.0** | 8 (of 10 fixture articles) |
| Two-reader, 2nd agrees with everything | 9 | 2 | 0 | 0.8182 | 1.0 | 8 |
| Two-reader, 2nd denies everything | 1 | 0 | 8 | 1.0 | 0.1111 | 8 |
| Two-reader unavailable (fail-open) | 9 | 2 | 0 | 0.8182 | 1.0 | 8 attempted |

Findings: a second reader that agrees with the first buys no precision (extra call only); a
calibrated/oracle second reader removes both verified FPs with **no true-positive loss**; a
weak/over-strict second reader costs 8 of 9 TPs except the hard deterministic finding, which stays
contradicted — so precision gain must not be bought with an uncalibrated reader (matches the spike's
kill criterion; JR's Q2 bar is still open). Extra-call cost is one call per flagged article, never
per claim; the fixture's extra-prompt estimate is small because fixture quotes are short (749 est.
tokens over 8 calls — not a real prompt size; see stored replay below for the real-window estimate).

### 3.2 Stored payload replay (22 articles, 884 stored claims — G3 parse/coverage test)

Archived `verify_output/model_compare` rows paired by `(slot, model)` between `results.jsonl`
(evidence) and `veracity.jsonl` (stored claims): **18 articles / 719 claims** (2026-11-12 run) +
**4 articles / 165 claims** (2026-12-17 model-cast blind run) = **22 articles** (in §9's 20–50
article range) / **884 claims**.

| Measure | 2026-11-12 (18 art.) | 2026-12-17 cast (4 art.) | Total |
|---|---:|---:|---:|
| Claims / certificates | 719 / 719 | 165 / 165 | 884 / 884 |
| Certificate parse/coverage rate | 1.0 | 1.0 | **1.0** |
| Contradicted claims | 35 | 16 | 51 |
| Evidence spans verified in stored evidence (`verified`) | 298 (41.45%) | 61 (36.97%) | **359 / 884 (40.61%)** |
| Contradicted spans verified | 18 / 35 (51.43%) | 5 / 16 (31.25%) | 23 / 51 (45.10%) |
| Claims with structured source fields | 128 | 40 | 168 / 884 (19.0%) |
| Articles that would trigger one 2nd call | 13 / 18 | 3 / 4 | 16 / 22 (72.7%) |
| Est. 2nd-reader prompt tokens (chars/4) | 361,470 | 71,921 | 433,391 |
| Est. first-reader prompt tokens (chars/4) | 526,307 | 115,484 | 641,791 |
| Est. 2nd/first prompt-token ratio | 0.6868 | 0.6228 | 0.6753 |

Check-type split (884): `stat_line` 420, `other` 292, `score_result` 51, `record` 29,
`identity_role` 26, `standings` 25, `chronology` 20, `award_status` 16, `transaction` 3,
`injury_status` 2. Numeric-check split (884): `match` 195, `mismatch` 170, `partial` 126,
`no_claim_number` 143, `no_source_numbers` 250. Span statuses: `verified` 359, `unverified` 229,
`no_quote` 295, `not_in_evidence` 1 (the stored runs predate the structured certificate, so "no
quote" is a SUPPORTED/UNSUPPORTED claim with an empty quote or the archive's empty evidence; 40.6%
of stored quotes are verbatim/normalized in the stored evidence, which is itself a G3 signal: the
checker often paraphrases its evidence quote instead of quoting the span, and those quotes should not
count as code-verified spans).

Cost: one extra second-reader call only on an article with at least one LLM contradiction (16/22
stored articles), with a claim-scoped prompt averaging about 0.675× the first reader's prompt size
(excluding the full article, including the evidence window); retries add at most one more call on a
parse failure. No live Go call was made, so this is a prompt-character estimate, not measured
billing; a live calibration would need a bounded Go allowance decision (research §11 Q2).

## 4. Integration seam (deliberately not wired into production)

`newsroom/fact_gate_agreement.py` has the same result shape as `fact_gate.check`, so a future
session can integrate in two small edits once the shared files are free and JR approves a default:

1. In `SwarmDispatcher._apply_fact_gate`, call `fact_gate_agreement.maybe_check(text, evidence,
   session=checker_session, second_session=fact_gate.CheckerSession())` instead of
   `fact_gate.check(...)`. `maybe_check` is **unchanged `fact_gate.check`** unless
   `FACT_GATE_TWO_READER=1`/`on`/`true`/`yes`; when on, the second reader uses
   `FACT_GATE_SECOND_MODEL` (default the gate model) with its own `CheckerSession` (independent Go
   session/prefix). The returned `claims`/`counts` drive the existing rewrite and re-check flow; a
   downgraded claim is `UNSUPPORTED` and is not rewritten. On an adopted rewrite, the re-check goes
   through the same path (`rewrite_prompt` still receives only `CONTRADICTED`).
2. Store `fact_gate_agreement.payload_extras(result)` (`certificates`, `evidence_ledger`,
   `agreement`) as additive keys in the `news_feed.fact_gate` JSONB payload (no migration; old
   readers ignore unknown keys). `certify_result(result, evidence)` can annotate an existing stored
   result/offline CLI output (single-reader mode, verdicts unchanged).

No production default changes are made here; `maybe_check` leaves the existing behavior byte-for-byte
when the flag is off.

## 5. Tests and limitations

- New: `.venv/bin/pytest -p no:cacheprovider -m "not integration" tests/test_fact_gate_agreement.py`
  → **41 passed** (includes the stored-replay certificate test when the git-ignored archive exists).
- Existing targeted regression: `tests/test_fact_gate.py tests/test_swarm_fact_gate.py
  tests/test_groundedness_expansion.py tests/test_fact_gate_agreement.py` → **174 passed**.
- No live model calls, no paid API, no PC/Madden/DB writes; unrelated dirty files left untouched.
- Limitations / open for JR and the auditor: the oracle/deny-all/agree-all second-reader policies
  are **mocked**; actual second-reader quality (and the certificate-vs-free-form judge comparison)
  needs a bounded live calibration on the hand-verified triage set before any production enable;
  `check_type` inference on free-form LLM claims leaves 33% `other` in the stored 2026-11-12 run;
  span verification shows checker paraphrase quotes (59.4% of stored claims) are not verbatim spans;
  certificate code-checks do not override or replace the second reader yet; a second call adds one
  flagged-article call (~0.68× first prompt characters in the stored replay) unless a cheaper
  evidence slice is validated.
