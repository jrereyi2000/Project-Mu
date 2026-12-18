# Frozen Eval Scoreboard (E1) — Offline Writing-Site Evaluation

**Date:** 2026-12-17
**Session:** `spike-e1-eval-scoreboard` (`deepseek-v4.1-flash`, offline), HANDOFF M-5646 for JR's approval of the writing-frontier spikes (M-5618).
**Scope:** offline eval tooling only. No PC/Madden/save/canonical DB writes, no paid API, no live model calls, no new runtime dependency. New files: `tools/eval_scoreboard.py`, `tests/test_eval_scoreboard.py`, `tests/fixtures/eval_scoreboard/` (blind reads, split manifest, known baselines), this reference doc. Shared `PROJECT_SPEC.md` layout lines are committed by hunk via `tools.commit_paths`. Nothing in `newsroom/groundedness.py`, `newsroom/fact_gate.py` or the ledger tooling is edited here (owned by `spike-g1-groundedness` and `spike-c1-cache-audit`).

---

## 1. What it does

`tools/eval_scoreboard.py` scores existing comparison outputs and captured weeks per site against a frozen benchmark and writes one deterministic JSON/Markdown scoreboard:

```
python3 -m tools.eval_scoreboard \
  --articles verify_output/model_compare/20261112_053537 \
  --social captures/social_compare/2035_w9_20261112_125730.json \
  --press tests/fixtures/press_corpus \
  --blind-read tests/fixtures/eval_scoreboard/blind_reads.json \
  --manifest tests/fixtures/eval_scoreboard/benchmark_manifest.json \
  --baseline tests/fixtures/eval_scoreboard/known_baselines.json \
  --out verify_output/eval_scoreboard/scoreboard.json \
  --md verify_output/eval_scoreboard/scoreboard.md \
  --check-baseline
```

- **Offline and deterministic.** It imports only the standard library and existing pure helpers (`newsroom.groundedness`, `tools.social_quality_report`, `tools.press_corpus`). No DB, network, SDK client or model call is constructed; the output JSON is byte-identical for the same input files (sorted keys, sorted model rows, no timestamps or absolute paths) and the Markdown is rendered from that JSON. Input file SHA-256 hashes are recorded in the scoreboard.
- **Reproduces the known baselines.** On the 2026-11-12 captures it reproduces all 51 pinned checks (article words/tools/seconds/cost/tokens/veracity, blind-read points/firsts/lasts, social structure/guard/token/latency, press fixture counts, split counts): `Baseline: PASS`, exit 0 with `--check-baseline`. A changed metric fails the check and exits 1.
- **Held-out discipline.** A split manifest maps weeks and accounts to named splits (`dev`, `heldout`, …). Definitions are validated for overlap, every scored item is classified by its week/account (articles: run week + handle; social: capture week + account; press: team), and a case matching two splits is reported as a conflict (`isolated: false`), which `--strict` turns into exit 1. The code refuses overlapping split definitions rather than silently reusing an optimization week/account for validation.
- **No LLM judge.** Voice is a **published human blind read** only, loaded from a fixture/sheet; the scorer never asks a model to judge writing. The per-item Borda rule matches `MODEL_ROUTING_EVALUATION.md` §8.1 (ties take the points of their lowest tied place; `firsts`/`lasts` exclude fully tied items): article blind read 10 / 9 / 9, social blind read 46 / 39 / 35.

### Per-site measurements

| Site | Input | Scored |
|---|---|---|
| **Articles** | `tools/article_model_compare.py` output dir (`results.json` or `results.jsonl`, `prompts.json`, `veracity.jsonl`, `grounding.csv`) | **Fact gate**: claims, SUPPORTED / CONTRADICTED / UNSUPPORTED counts and rates from `veracity.jsonl` (or an equivalent gate payload). **T-13 deterministic groundedness**: live offline `newsroom.groundedness.analyze(article, evidence)` per result — quotes, voiced-safe count, provenance mix, issues by check (`quote_provenance`/`identity`/`record`, plus any checks G1 adds). **Structure**: deterministic writer-format rules (H1 first, `> **EXCERPT:**` present and ≤ 250 chars, banned clichés, internal metric symbols/LaTeX, Madden/OVR/rating wording, blank-line heading spacing, colon-headline share). **Tokens/cache/latency**: input, cached, cache-hit rate, output+thinking, wall seconds (total/mean/p50/p95), list cost from `usage_calls`; grounding-sheet flags. **Voice**: published human blind read. |
| **Agent Wire / social** | `tools/social_model_compare.py` capture JSON | Per model: structured parse rate, `clean_post` guard problems, opener ratio, distinct openers, forward-looking share, 3+ number share, median words, closing-punctuation share, hashtags/emoji/multi-line/question shape, mean within-week trigram overlap (`tools.social_quality_report.metrics/summarize`); input/cached/output/thinking tokens, cache-hit rate, thinking share, latency total/s/post; published blind read. |
| **Press** | Directory of generated presser `.txt` transcripts (+ committed `newsroom/config/press_corpus_stats.json`) | `tools/press_corpus.aggregate/eval_report` deltas vs the real corpus (questions per presser, follow-up rate, question/answer length, question-type TVD, PASS/CHECK verdict). |

`tools/tweet_realism_report.py` named in the handoff does not exist in this checkout (no git history either); the existing Agent Wire metrics live in `tools/social_quality_report.py` and `docs/reference/TWITTER_REALISM_RESEARCH.md`, and the scoreboard calls those functions.

### Optional promptfoo/Inspect wrapper

Not added. It is optional in the handoff and the repo has no Inspect or promptfoo dependency; the offline zero-dependency script plus documented JSON schema gives the same dataset/scorer separation (inputs hashed, scores per site, split discipline, baseline checks) that a wrapper would provide. A later wrapper can read `verify_output/eval_scoreboard/scoreboard.json` or call `tools.eval_scoreboard.build_scoreboard` as its scorer without changing this tool.

---

## 2. Input contracts

### Blind-read JSON (`--blind-read`, repeatable)

```json
{"reads": [
  {"id": "articles-2036-w18-jr", "site": "articles", "run": "20261112_053537",
   "reader": "JR", "date": "2026-11-12", "source": "MODEL_ROUTING_EVALUATION.md §8.1",
   "kind": "per_item", "models": ["glm-5.3-flash", "gemini-3.8-flash", "muse-spark-1.3-contributor"],
   "items": [{"item": "Hero Slot", "ranks": {"glm-5.3-flash": 1, "gemini-3.8-flash": 2, "muse-spark-1.3-contributor": 3}}]},
  {"id": "social-2035-w9-jr", "site": "social", "run": "2035_w9_20261112_125730",
   "kind": "aggregate", "items_scored": 20,
   "scores": {"gemini-3.8-flash": 46, "muse-spark-1.3-contributor": 39, "glm-5.3-flash": 35},
   "firsts": {"gemini-3.8-flash": 10, "muse-spark-1.3-contributor": 4, "glm-5.3-flash": 6},
   "lasts": {"gemini-3.8-flash": 4, "muse-spark-1.3-contributor": 5, "glm-5.3-flash": 11}}
]}
```

`site` is `articles`, `social` or `press`; `run` matches the artifact directory/file basename (omit it only when exactly one read exists for that site). Ranks are 1 = best. Unknown models or empty items are refused.

### Split manifest (`--manifest`)

```json
{"version": "e1-2026-12-17",
 "splits": {"dev": {"weeks": ["2036-w18"], "accounts": []},
            "heldout": {"weeks": ["2035-w9"], "accounts": []}},
 "heldout": ["heldout"]}
```

Weeks accept `2036-w18`, `2036:18` or `[2036, 18]`. A week or account in two splits is refused. The scoreboard reports items, sites, weeks and account counts per split, unassigned items, and case-level conflicts.

### Known baselines (`--baseline`)

```json
{"name": "known-2026-11-12-captures",
 "checks": [{"name": "article glm words",
             "path": ["articles", "models", "glm-5.3-flash", "words_total"],
             "expected": 11999, "tolerance": 0}]}
```

`path` is a JSON key path (list segments, so model ids with dots are unambiguous). Numbers compare within `tolerance` (default 0.05 for floats, 0 for ints); strings/bools compare exactly with strict JSON types (`1` never matches `true` or `0` `false`); a missing path fails even when `expected` is `null`; a check without a required `expected` key is malformed (exit 2). `--check-baseline` exits 1 on any failure; `--strict` also exits 1 on split isolation failure. Exit 2 is a usage or missing-input error.

---

## 3. Measured result on the existing captures (2026-12-17)

Command in §1 on `verify_output/model_compare/20261112_053537` (2036 Week 18, 6 slots × 3 models; Gemini is historical, retired 2026-12-16), `captures/social_compare/2035_w9_20261112_125730.json` (2035 Week 9, 20 assignments × 3 models) and the committed synthetic press fixture. Full output is written to `verify_output/eval_scoreboard/scoreboard.{json,md}` (git-ignored). Baseline: **PASS (51/51 checks)**; splits isolated: **yes** (18 dev article items in 2036-w18, 20 held-out social items in 2035-w9, 4 press items unassigned).

### Articles — reproduced from `MODEL_ROUTING_EVALUATION.md` §8.1 and the veracity run

| model | articles | words | tools | seconds | input tokens | cached | cache % | out+think | $ list | claims | contradicted | grounded % | blind pts (1st/last) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemini-3.8-flash | 6 | 14,978 | 121 | 911.7 | 14,132,119 | 12,825,527 | 90.8% | 164,706 | 2.5595 | 240 | 6 (2.5%) | 53.3% | 9 (1/1) |
| glm-5.3-flash | 6 | 11,999 | 129 | 583.3 | 5,884,526 | 4,899,264 | 83.3% | 44,660 | 0.3171 | 239 | 13 (5.4%) | 53.6% | **10 (3/1)** |
| muse-spark-1.3-contributor | 6 | 13,126 | 202 | 1,054.1 | 8,626,330 | 7,451,176 | 86.4% | 223,892 | 0.1772 | 240 | 16 (6.7%) | 50.8% | 9 (2/2) |

Structure and T-13 are computed now on the archived 18 articles (the run predates T-13):

| model | structure passed | structure notes | T-13 quotes / voiced-safe / issues | T-13 detail |
|---|---:|---|---|---|
| gemini-3.8-flash | 5/6 (83.3%) | 1 article with 16 heading-spacing gaps | 1 / 0 / 0 | quote provenance 0, identity 0, record 0 |
| glm-5.3-flash | 6/6 (100%) | — | 4 / 0 / 0 | 4 unattributed; 3/6 colon headlines |
| muse-spark-1.3-contributor | 5/6 (83.3%) | 1 article with 16 heading-spacing gaps; 1 Madden-mode phrase | 9 / 0 / 1 | 1 identity issue, 8 unattributed, 1 invented named |

No deterministic T-13 check fires on the two clean runs; Muse has one identity finding (an article role/team assertion that disagrees with evidence). The heading-spacing hits are real violations of the prompt's blank-line formatting rule in the two Slot 1 slate lookaheads (`## Matchup` immediately followed by a `Kickoff:` line), not tool noise. `structure` is a deterministic format screen, not the DB-backed structured validators for Power Rankings / All-Pro / Awards / Super Bowl MVP.

### Agent Wire — reproduced from `GLM_UNIFICATION_MEASUREMENTS.md` §8 and the capture

| model | posts | structured | guard problems | opener ratio | 3+ numbers | median words | no end punct | input | cached | thinking | seconds | $ list | blind pts (1st/last) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| gemini-3.8-flash | 20 | 100% | 0 | 100.0% | 0.0% | 15.0 | 85.0% | 32,353 | 0 | 17,414 | 194.2 | 0.0950 | **46 (10/4)** |
| glm-5.3-flash | 20 | 100% | 0 | 90.0% | 15.0% | 24.5 | 85.0% | 31,002 | 0 | 289 | 45.4 | 0.0000* | 35 (6/11) |
| muse-spark-1.3-contributor | 20 | 100% | 0 | 100.0% | 0.0% | 13.0 | 100.0% | 31,240 | 1,205 | 47,524 | 439.5 | 0.0000* | 39 (4/5) |

\*Go calls are unpriced in the capture's cost field (allowance, not $0 cash); the scoreboard keeps the captured value and labels nothing as free.

### Press — synthetic fixture smoke (not a live generated-presser capture)

The committed `tests/fixtures/press_corpus/` (4 synthetic transcripts, 12 questions) scores through `tools.press_corpus.eval_report` against the committed 175-presser / 2,092-question corpus stats: questions/presser 3.0 vs 11.954, follow-up 0.0833 vs 0.1214, Q-length 6.4 vs 21.5, answer-length 7.9 vs 80.5, question-type TVD 0.356, verdict `questions_per_presser=CHECK, follow_up_rate=PASS, question_length=CHECK, question_type_mix=CHECK`. A real generated-presser directory (a saved `run-week` output or DB export) can be passed with `--press DIR`; none is on disk in this offline session and the live DB is unreachable here (no `psycopg` / server in this environment).

---

## 4. Tests and kill-criterion check

```
.venv/bin/python -m pytest -p no:cacheprovider -m "not integration" tests/test_eval_scoreboard.py -q
# 35 passed
```

Coverage: structure checks (clean/negative pair, missing H1/excerpt, excerpt > 250, cliché, internal symbol, Madden rating, heading spacing, `1.01 overall pick` not flagged); T-13 synthetic transcript vs invented head-coach quote; blind-read per-item tie rule, aggregate read, refusal of unknown models/empty/multiple reads; split validation, classification by week/account, case conflict; baseline pass/fail/tolerance/missing path; synthetic article run (veracity, T-13, structure, tokens/cache/latency), social capture (parse, guards, metrics, tokens, latency), press eval; deterministic byte-identical JSON/Markdown, exit codes 0/1/2, and a socket-blocked "no network call" test. `test_reproduces_the_known_2026_11_12_baselines` re-runs the real local captures with socket connects blocked and asserts all 51 baseline checks pass; it skips only where those git-ignored artifacts are absent.

**Kill criterion (research §9):** *any deterministic check cannot hit high precision / harness cannot reproduce a known week's baseline / too noisy to distinguish changes.* The 51-check baseline reproduces exactly and determinism is byte-for-byte; the only non-deterministic input is the human blind-read fixture, which is versioned with its reader/date/source.

---

## 5. Limits and follow-ups

- **No live snapshot mode yet.** The scoreboard scores saved comparison outputs and captures; a later `--dsn` read-only exporter could snapshot a stored `news_feed` / presser week into the same section shapes. This session deliberately does not touch PostgreSQL.
- **Blind reads are human artifacts.** The 2026-11-12 article and social reads exist only as published tables; the fixture records the article per-slot ranks and the social aggregate totals with their source docs. A future blind sheet should add per-item social ranks and a held-out reader pass.
- **T-13 numbers move with G1.** Because T-13 is computed live via `newsroom.groundedness.analyze`, the issues-by-check columns automatically include the deterministic score/stat-line/standings/awards/injury/transaction checks once `spike-g1-groundedness` lands. The known-baseline fixture intentionally pins T-13 plumbing (`articles`, not issue counts) so G1 cannot break the reproduction check; re-run the scoreboard after G1/C1 land to record the new verified snapshot.
- **Cache-write accounting** awaits C1's ledger work: the capture's `usage_calls` has input/cached/output/thinking but no cache-write field, so this scoreboard reports cache-hit share only and does not invent cache-write cost.
- **No paid or live calls:** the scoreboard is safe to run from pytest, offline jobs, or CI.
