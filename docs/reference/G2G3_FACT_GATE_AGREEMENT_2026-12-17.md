# G2/G3 fact-gate two-reader agreement + claim certificates — offline spike report

**Status:** offline prototype and evaluation, landed for audit; **audit M-5798 (21f853a6) F1-F10 and
recheck M-5925 fixes landed separately** (`FACT_GATE_TWO_READER` still off by default; M-5925 closed
F2/F4/F6/F8/F9 and N1/N2). Session `spike-g2g3-factgate`
(`deepseek-v4.1-flash`), 2026-12-17, HANDOFF **M-5735** (writing-frontier Spike 3, source
`docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §4.2/§9, citing M-5618). **No live model call,
no paid API, no PC/Madden/DB write, no migration.** Files: this module, the `_apply_fact_gate` seam in
`newsroom/swarm_dispatcher.py`, tests/fixtures, `tools/fact_gate_g2g3_eval.py`, this report, and
`PROJECT_SPEC.md` rows (shared files via `tools.commit_paths --include-range`).

## 1. What landed

| Path | What it is |
|---|---|
| `newsroom/fact_gate_agreement.py` | New additive module: two-reader agreement on LLM `CONTRADICTED` claims, GauntletScore-style evidence ledger, structured claim certificates with code-verified evidence spans and numeric source fields. Same call/result shape as `fact_gate.check` plus additive `certificates`, `evidence_ledger`, `agreement`; `maybe_check` production seam is opt-in via `FACT_GATE_TWO_READER=1`. |
| `tests/test_fact_gate_agreement.py` | 83 offline tests (1 skipped without the git-ignored archive; fake clients/fixtures, no network/DB): deterministic-hard preservation including quote merges (F1), numbered-id agreement/verdict/conflict/fail-open/retry (F2/F10), shared rubric rules (F3), dispatcher guarded/extras behavior (F4), span verification in the shown window and boundaries (F8), source fields/numeric pair checks (F6), check types, result-shape compatibility, `certify_result` preserving stored counts (F5), real-`fga.check` verified-set metrics and mutation checks (F7), stored-payload replay. |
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
  deterministic finding that duplicates an LLM catch marks that LLM claim hard too — using the merge's
  own rule (equal claim norm OR non-empty quote containment in either direction), including a
  quote-merged finding (F1).
- **Only LLM `CONTRADICTED` claims are contested.** On a clean article there is no second call. On a
  flagged article the second reader gets **one claim-scoped call** (the same evidence window plus
  only the contested claims, no full article) at temperature 0/low thinking/same 32,768 output cap,
  with its own independent rubric carrying the first reader's shared ground rules (rookie/experience,
  head-coach transcript-only quotations, reconciled records/never a stale `book_value`, never outside
  knowledge; F3). `FACT_GATE_SECOND_MODEL` / `second_model` can name another Go model
  (cross-family); the default is the resolved gate model with the independent prompt/reader. **Limit:**
  with the default the two readers are the same model at temperature 0 and reader 2 is shown reader
  1's verdict and quote, so agreement may be correlated; a different-family calibration has not
  been run.
- **Agreement rule.** Contested claims are numbered with ids; the reply must echo `id` and compatible
  claim text. Matching is by `id` plus exact or contained normalised claim text at token boundaries
  (a changed number, name or negation, a one-word overlap, or a tie matching another contested claim
  is incompatible), never position; a missing, conflicting duplicate, wrong-text or unreadable answer
  is `second_reader_unavailable` for that claim (fail-open keeps the first verdict; counted per
  claim in `agreement.unavailable`; F2, F10). A contested claim
  stays `CONTRADICTED` only when reader 2 returns an exact `CONTRADICTED` (`two_reader_agree`). Only
  an exact `SUPPORTED`/`UNSUPPORTED` (after stripping punctuation/markdown) downgrades it to
  `UNSUPPORTED` with `checker_verdict: "CONTRADICTED"`, `guard: "two_reader_disagreement"`,
  `agreement: false`, `ledger_rule: "two_reader_no_agreement"`; counts/ok are recomputed, and the
  existing `rewrite_prompt`/dispatcher flow no longer sees it as a contradiction.
- **Fail-open.** First-reader outage returns the exact skipped shape. Second-reader outage (no client,
  build/transport error, unparsable answer after one retry, or a missing/invalid claim entry) keeps
  the first reader's verdict with `ledger_rule: "second_reader_unavailable"` — the gate never goes
  blind and never raises. Any certificate/agreement exception returns the first-reader result
  unchanged with `agreement.error`.
- **Rewrite flow and dispatcher seam (F4).** Confirmed LLM contradictions and hard deterministic
  findings remain in `claims` exactly as before, so `_apply_fact_gate` requests one rewrite and
  re-checks using the same `rewrite_prompt`/kept-better rules. `_apply_fact_gate` now calls
  `fact_gate_agreement.maybe_check` (unchanged `fact_gate.check` unless `FACT_GATE_TWO_READER` is on),
  includes `two_reader_disagreement` in the payload's `guarded` list **with its guard name**, prints
  a count, and stores `payload_extras` from the check that produced the published text. Only *new*
  re-check `two_reader_disagreement` downgrades count against a rewrite: a claim reader 2 already
  cleared in the draft and clears again in the re-check does not discard a genuine correction, while
  a downgrade alone cannot turn `flagged` into `rewritten` (F4; a re-check that rewords such a claim
  looks new and keeps the draft, the safe direction). The second reader shares the dispatcher's
  `CheckerSession`, so each model is built once across the draft and re-check (N1). With the flag off
  the payload and output stay byte-identical.

### G3 — structured claim certificates and evidence spans

One certificate per claim (`result["certificates"]`, also attached to each claim as `certificate`):

- `claim`, final `verdict`, `check_type` (`score_result`, `stat_line`, `standings`, `record`,
  `quote_provenance`, `identity_role`, `award_status`, `injury_status`, `transaction`, `chronology`,
  `other`) and `check_type_source` (`issue` for deterministic categories, else `inferred`);
  `category`/`check` when a deterministic issue supplied them; `hard`/`deterministic`.
- `evidence_span`, `span_verified`, `span_match` (`exact` / `normalized` / `missing` / `not_a_span`),
  `span_status` (`verified` / `unverified` / `not_in_evidence` / `no_quote`), `quote_status`,
  `span_start`/`span_end` offsets into the **shown window**
  (`fact_gate.window_evidence_detail(evidence)[0]`, not the full evidence; F8), and `span_text` (the
  actual code-located source text). Exact matches require token boundaries; normalized token matches
  keep numeric signs and decimal points intact (F8). M-5925 F8 also rejects numeric spans cut out of
  grouped or signed numbers (`204 yards` in `1,204 yards`, `72` in `-72`) on both paths and keeps
  Unicode word characters whole (`Ünal`, `Peña`). Absence markers ("not in evidence", "not in
  press conference transcript", "not in canonical quote ledger") are classified `not_in_evidence`,
  never as a verified span.
- `source_fields` for structured numeric evidence (`key: value`, `key=value`, and underscore-key
  `key value` forms; value, parsed number, `per_game` flag, form), excluding identifier keys (`ID`,
  `*_id`) and week/season/year keys, and `numeric_check` (`status`: `match` / `partial` / `mismatch` /
  `no_claim_number` / `no_source_numbers`, with `claim_numbers`, `quote_numbers`, `source_numbers`,
  `matched`, `missing`, `keyed_matches`, `span_verified`). Digit-hyphen-digit (`11-5`, `16-0`,
  `24-21`) is read as a pair, not a minus sign; a true negative (`-4`) stays negative; claim numbers
  are compared against all quote numbers (with keyed matches reported separately) and identifiers and
  week/season context are excluded (F6). M-5925 F6 also reads `minus-72`/`minus 72` and passive
  `outscored by 72` as -72, skips word-glued digits (`49ers`) while keeping ordinals (`3rd`) and
  units (`4Q`, `2.55M`), and skips dates, years before `season`/a team name and both numbers in
  `Weeks 3 and 4`. Recheck F6: `minus-72`/`minus 72` and passive `outscored by
  72` read as -72; digits glued to an unknown word suffix (`49ers`) are not numbers while ordinals
  (`3rd`) and units (`4Q`, `2.55M`) stay; a year before `season` or a team name, dates, and both
  numbers in `Weeks 3 and 4` are skipped.
- `code_rules` listing applied rules (`deterministic_groundedness`, `span_verified`,
  `absence_marker`, `numeric_*`, `per_game_guard`).

`result["evidence_ledger"]` holds one entry per first-reader-flagged contradiction (including
downgraded and guarded ones): `claim`, `first_verdict`/`final_verdict`, `hard`, `code_rule`,
`agreed`, `reader1` (`model`, `verdict: CONTRADICTED`, evidence quote, `span_verified`, `check_type`),
`reader2` (`model`, `verdict`, `evidence`, `check_type` or `None`), `certificate_index`,
`check_type`, `span_verified`. Certificates never change a verdict by themselves; they make every
finding auditable and testable and feed the agreement ledger. `certify_result(result, evidence)` in
single-reader mode keeps the input `counts` and `ok` and treats a verdict-less dispatcher `claims`
list (the stored payload shape holds only contradicted claims) as `CONTRADICTED` for certificates and
ledger, so it can no longer zero a real stored payload (F5). **Size (accepted knowingly, F10):** each
certificate is stored on its claim and again in `certificates`; `payload_extras` is about 32 KB per
article (median) and 39 KB max over the archive. Storing all-claim certificates is kept deliberately
for auditability until the dispatcher schema question is decided (an alternative is flagged claims
only).

## 3. Offline evaluation (no live calls, $0)

Command: `python3 -m tools.fact_gate_g2g3_eval` (JSON: `--json`).

### 3.1 Verified set (13 items: 9 gold contradictions, 4 negatives, 1 hard)

Gold set = triage §2 rows 1–8 (6 TP, 2 FP, all stored CONTRADICTED), Carson fabrication, synthetic
fabricated stat line, deterministic wrong game winner (hard), and two clean controls
(SUPPORTED/UNSUPPORTED). **Every policy is driven through the real `fga.check` with fake first- and
second-reader clients** (no policy is recomputed from labels; F7). Reader 1 returns CONTRADICTED on
9 TP + 2 triage FP (11 predictions) and clean on the **2** clean negatives (the 4 negatives include
the 2 triage FPs), so 9 TP, 2 FP, 0 FN.

| Policy | TP | FP | FN | Precision | Recall | Extra 2nd-reader calls |
|---|---:|---:|---:|---:|---:|---:|
| Single reader | 9 | 2 | 0 | 0.8182 | 1.0 | 0 |
| Two-reader, mocked oracle 2nd reader | 9 | 0 | 0 | **1.0** | **1.0** | 8 (of 10 fixture articles) |
| Two-reader, 2nd agrees with everything | 9 | 2 | 0 | 0.8182 | 1.0 | 8 |
| Two-reader, 2nd denies everything | 1 | 0 | 8 | 1.0 | 0.1111 | 8 |
| Two-reader unavailable (fail-open) | 9 | 2 | 0 | 0.8182 | 1.0 | 8 attempted |

Findings: a second reader that agrees with the first buys no precision (extra call only); the
**mocked oracle** second reader is an **upper bound by construction** (it returns the fixture's gold
label), so its 1.0/1.0 shows only that perfect reader 2 would remove both verified FPs with no
true-positive loss — it is not a measured model rate; a weak/over-strict second reader costs 8 of 9
TPs except the hard deterministic finding, which stays contradicted — so precision gain must not be
bought with an uncalibrated reader (matches the spike's kill criterion; JR's Q2 bar is still open).
Extra-call cost is one call per flagged article, never per claim; the fixture's extra-prompt estimate
is 793 tokens over 8 calls (749 before the id numbering and shared rules; still synthetic short
quotes, not a real prompt size — see stored replay below for the real-window estimate).

### 3.2 Stored payload replay (22 articles, 884 stored claims — G3 parse/coverage test)

Archived `verify_output/model_compare` rows paired by `(slot, model)` between `results.jsonl`
(evidence) and `veracity.jsonl` (stored claims): **18 articles / 719 claims** (2026-11-12 run) +
**4 articles / 165 claims** (2026-12-17 model-cast blind run) = **22 articles** (in §9's 20–50
article range) / **884 claims**.

| Measure | 2026-11-12 (18 art.) | 2026-12-17 cast (4 art.) | Total |
|---|---:|---:|---:|
| Claims / certificates | 719 / 719 | 165 / 165 | 884 / 884 |
| Certificate code-built validity rate | 1.0 | 1.0 | **1.0** |
| Contradicted claims | 35 | 16 | 51 |
| Evidence spans verified in stored evidence (`verified`) | 298 (41.45%) | 61 (36.97%) | **359 / 884 (40.61%)** |
| Contradicted spans verified | 18 / 35 (51.43%) | 5 / 16 (31.25%) | 23 / 51 (45.10%) |
| Claims with structured source fields | 13 | 27 | 40 / 884 (4.5%) |
| Articles that would trigger one 2nd call | 13 / 18 | 3 / 4 | 16 / 22 (72.7%) |
| Est. 2nd-reader prompt tokens (chars/4) | 361,574 | 71,959 | 433,533 |
| Est. first-reader prompt tokens (chars/4) | 526,307 | 115,484 | 641,791 |
| Est. 2nd/first prompt-token ratio | 0.6870 | 0.6231 | 0.6755 |

Check-type split (884): `stat_line` 420, `other` 292, `score_result` 51, `record` 29,
`identity_role` 26, `standings` 25, `chronology` 20, `award_status` 16, `transaction` 3,
`injury_status` 2. Numeric-check split (884): `match` 388, `mismatch` 43, `partial` 44,
`no_claim_number` 172, `no_source_numbers` 237 (after F6 recheck: hyphen pairs kept, all quote
numbers compared, minus/outscored-by signs and `49ers` fixed, identifiers/dates/week/season/year
context excluded). Span statuses: `verified` 359, `unverified`
229, `no_quote` 295, `not_in_evidence` 1. **295 of 884 claims carry no quote at all, and all 295 are
UNSUPPORTED.** Of the **589 real quotes**, 359 (**61.0%**) verify, 229 (38.9%) do not, and 1 is an
absence marker. `certificate_parse_rate = 1.0` only checks that the code-built certificate dicts have
their own required keys after being built from stored claims; it is not a model-output parse/coverage
rate (the stored runs predate the structured certificate). The 51 stored contradicted claims include
5 deterministic ones; **46 would actually be contested** (the same 16 articles), and their estimated
second-reader tokens are 433,178 (all 51: 433,533).

Cost: one extra second-reader call only on an article with at least one LLM contradiction (16/22
stored articles), with a claim-scoped prompt averaging about 0.675× the first reader's prompt size
(excluding the full article, including the evidence window); a rewrite re-check can contest again,
so a corrected article can cost up to 2 second-reader calls (4 with parse retries) plus the rewrite
call itself. Retries add at most one more call on a parse failure. No live Go call was made, so this
is a prompt-character estimate, not measured billing; a live calibration would need a bounded Go
allowance decision (research §11 Q2).

## 4. Integration seam (wired at the dispatcher, flag off by default)

`newsroom/fact_gate_agreement.py` has the same result shape as `fact_gate.check`, and the seam is
now wired on the dispatcher side (F4; `FACT_GATE_TWO_READER` remains off by default):

1. `SwarmDispatcher._apply_fact_gate` calls `fact_gate_agreement.maybe_check(candidate, evidence,
   session=checker_session, ...)` instead of `fact_gate.check(...)`. `maybe_check` is **unchanged
   `fact_gate.check`** unless `FACT_GATE_TWO_READER=1`/`on`/`true`/`yes`; when on, the second reader
   uses `FACT_GATE_SECOND_MODEL` (default the gate model) and shares the checker's `CheckerSession`
   (one cached client per model across the draft and re-check; N1). The returned `claims`/`counts`
   drive the existing rewrite and re-check flow; a downgraded claim is `UNSUPPORTED` and is not
   rewritten. Only new re-check `two_reader_disagreement` downgrades count against a rewrite (a
   repeated draft downgrade does not discard a genuine correction, and a downgrade alone cannot turn
   `flagged` into `rewritten`; F4). The payload's `guarded` list includes `two_reader_disagreement`
   entries with their guard name and a count is printed.
2. The dispatcher stores `fact_gate_agreement.payload_extras(result)` (`certificates`,
   `evidence_ledger`, `agreement`) for the check that produced the published text (draft or adopted
   rewrite; a discarded rewrite keeps the draft's extras). The keys are additive in the
   `news_feed.fact_gate` JSONB payload (no migration; old readers ignore unknown keys), and only
   present when the result carries them (flag off keeps the payload unchanged). `certify_result(
   result, evidence)` annotates an existing stored result/offline CLI output in single-reader mode,
   preserving counts/ok.

No production default changes are made here; `maybe_check` leaves the existing behavior byte-for-byte
when the flag is off.

## 5. Tests and limitations

- New: `.venv/bin/pytest -p no:cacheprovider -m "not integration" tests/test_fact_gate_agreement.py`
  → **121 passed** (the archive replay test runs when the git-ignored archive is present and is skipped otherwise). The M-5798
  regression tests cover F1-F10 and M-5925 covers F2/F4/F6/F8/F9/N1/N2: quote-merged/reverse-containment
  hard findings, numbered-id matching, exact echo/contained text and exact verdicts, shared reader
  rules, dispatcher guarded/extras behavior and new-only re-check downgrades, stored-payload
  `certify_result`, numeric pairs/identifiers and minus/49ers/date/week-list/year fixes, real-`fga.check`
  verified-set policies with mutation checks, shown-window span verification and boundaries and
  Unicode tokens, per-claim unavailable counts, shared second-reader session builds, and a differential
  merge-vs-hard-rule fuzz test.
- Existing targeted regression: `tests/test_fact_gate.py tests/test_swarm_fact_gate.py
  tests/test_groundedness_expansion.py tests/test_fact_gate_agreement.py` → **258 passed** (all
  offline).
- No live model calls, no paid API, no PC/Madden/DB writes; unrelated dirty files left untouched.
- Limitations / open for JR and the auditor: the oracle/deny-all/agree-all second-reader policies
  are **mocked** and the oracle **returns the fixture's gold label by construction**, so 1.0/1.0 is
  an upper bound, not a measured model rate. Reader 2 defaults to the **same model** at temperature 0
  and is shown reader 1's verdict and quote, so same-model agreement may be correlated; actual
  second-reader quality (and the certificate-vs-free-form judge comparison) needs a bounded live
  calibration on the hand-verified triage set, ideally with a different model family/prompt, before
  any production enable. `check_type` inference on free-form LLM claims leaves 33% `other` in the
  stored 2026-11-12 run; span verification shows that of 589 real stored quotes, 359 (61.0%) verify
  and 229 (38.9%) do not (plus 1 absence marker), while 295 stored claims carry no quote at all (all
  UNSUPPORTED absence claims, not a quote rate); certificate code-checks do not override or
  replace the second reader yet; a second call adds one flagged-article call (~0.6755× first prompt
  characters in the stored replay; up to 2 calls per article counting a rewrite re-check, 4 with
  parse retries) unless a cheaper evidence slice is validated. Payload size is accepted knowingly:
  per-claim certificates are duplicated in the payload (median ~32 KB, max ~39 KB per article).
