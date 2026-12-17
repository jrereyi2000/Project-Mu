# Uncensored models behind the writing and communication surfaces

**Asked by:** JR, 2026-12-17 (chat) · **Status:** analysis only, nothing built, no config changed.
**Question:** now that an uncensored model is routable and a fixed monthly rate exists
through the session converter, is it worth moving the writing and communication
surfaces — tweets above all — off the aligned models, and what would it cost and
do to quality?

The complaint that started it: an aligned model does not tweet like a person who
just watched a game. It hedges, it balances, it thanks the listener. An
uncensored model is allowed to sound like it cares. So the question is not
"which model is smarter", it is "which model produces posts a person would
recognise as a person's".

---

## 1. Bottom line

1. **Cost is not the obstacle — output is tiny.** Mu's writing calls are
   input-heavy and short on output: measured over the archive database,
   `agent_wire` averaged **1,756 in / 63 out** and `newsroom` **45,167 in / 299
   out** per call. At real volume the per-token bill for the *whole* writing
   surface is **$5–33 a month** depending on the model; tweets alone are cents.
   The fixed-rate converter ($18–68/mo) is therefore a convenience for
   iteration, not a saving, below roughly 70M input tokens a month.
2. **The quality ladder is known and the uncensored builds sit on it.**
   EQ-Bench v3 puts GLM-5.3 at 82.2, GLM-5.4 81.5, Muse Spark 1.3 1907 Elo,
   DeepSeek V4.1 Flash 70.3, GLM-4.7 70.2 — and Venice's catalogue is built on
   exactly those bases (a GLM-5.3-Flash abliteration, a DeepSeek V4.1
   abliteration, a GLM-4.7 Heretic, a 24B Venice Uncensored). So a swap can be
   like-for-like in family: **GLM-5.3-Flash Uncensored replaces GLM-5.3-Flash**,
   which is the newsroom's current default.
3. **The cheapest credible candidate is GLM-4.7 Flash Heretic ($0.07/$0.40).**
   It is 4.7× cheaper than the DeepSeek build, from a family that scores on the
   same rung as our current default, and it is the only candidate where the
   fixed-rate converter is not even needed.
4. **Tweets first, articles second.** A 280-character post is the surface where
   alignment shows most and where a regression is cheapest to detect (short,
   blind-sortable, no facts to invent). The article desk is a 45k-token,
   tool-calling, multi-turn surface where a drift in instruction-following costs
   a whole batch — it gets tested only if tweets show a real gain.
5. **Recommended shape:** one blind short-task comparison, four uncensored
   candidates against the current censored control, judged on post-likeness and
   hedge rate, then a decision on one surface at a time. §6 is the protocol.

---

## 2. The surfaces, and what each needs

Volume from `llm_usage` on `madden_2036` (whole archive, the live franchise has
no usage yet), which is the only measured figure available:

| surface | source | calls | in/call | out/call | needs |
|---|---|---:|---:|---:|---|
| Agent Wire posts ("tweets") | `agent_wire` | 1,113 | 1,756 | 63 | ≤280 chars, first person, no hedging |
| Article desk | `newsroom` | 5,402 | 45,167 | 299 | tool calls, long context, fact conformance |
| GM rationale / negotiation | `gm_rationale`, `gm_negotiation` | 30 | 1,000 | 180 | JSON out, in-voice, one call per deal |
| Inbox replies | `inbox_reply` tasks | — | ~2k | ~150 | in-voice, short |
| Scout notes, persona bios | `scouting_notes`, `gm_persona` | 168 | 300 | 80 | JSON, terse |
| Press answers | (press path) | — | ~4k | ~120 | in-voice, canonical facts |

Every one of these already goes through `engines/llm_provider.py` with a
per-label override, so a switch is a routing change, not a rewrite. Two
exceptions: the article desk's tool loop (`newsroom/tool_loop/openai_loop.py`)
needs function calling, and the press path compiles a large evidence block.

**Surface order = where alignment hurts most ÷ where a regression is cheapest.**
`agent_wire` wins both ways. The article desk is the last to move.

---

## 3. Candidates (Venice catalogue, prices per 1M in/out, 2026-12-17)

| model id | price | base quality | fit | verdict |
|---|---|---|---|---|
| `olafangensan-glm-4.7-flash-heretic` | $0.07 / $0.40 | GLM-4.7 base (EQ 70.2, same rung as our default 70.3 DeepSeek) | 200K ctx, function calling | **first choice: cheapest, least drift from the current family** |
| `glm-5-3-flash-uncensored` | $0.165 / $0.55 | GLM-5.3-Flash abliteration — the newsroom's own current family | 1M ctx, fc, vision | **like-for-like swap candidate** |
| `deepseek-v4-1-flash-uncensored` | $0.33 / $1.32 | DeepSeek V4.1 base (EQ 70.3); already our route | 1M ctx, fc, vision | **already wired, zero new plumbing** |
| `venice-uncensored-1-2` | $0.20 / $0.90 | own 24B, "zero refusal", not on any creative board | 128K, 8K out, fc | **bad-case control: maximally free, small model** |
| `venice-uncensored-role-play` | $0.50 / $2.00 | roleplay-tuned 24B | 128K, 4K out | voice surface only (GM lines, press), not tweets |
| `aion-3-5-mini` | $0.875 / $1.75 | Aion mini, reasoning | 262K | only if reasoning quality matters; expensive per word |
| `qwen-3-8-27b` | $0.45 / $3.20 | Qwen 3.8 27B | 262K | output price is the worst here |
| `abliteration-abliterated-model-large-flash` | $1.25 / $2.50 | unknown base | 1M | too dear for a 63-token output |
| censored controls: `z-ai-glm-5-3-flash` (newsroom default), `deepseek-v4.1-flash` (Go route) | — | — | — | **must be in the comparison** |

All candidates except the two `venice-uncensored-*` are open-weight
abliterations of models we already know. None is a quality leap; the claim
under test is that **alignment**, not capability, is what makes the posts
lifeless.

### 3.1 Cost model, honestly

Newsroom volume assumed at 82 articles/mo (the editorial matrix's 19 slots a week)
× ~19 calls/article ≈ 1,540 calls ≈ **69M in / 0.46M out a month**. Agent Wire at
the archive's rate (~280/mo) is 0.49M in / 0.018M out — rounding error.

| model | newsroom /mo | agent_wire /mo | total |
|---|---:|---:|---:|
| GLM-4.7 Heretic | $5.0 | $0.04 | **$5** |
| GLM-5.3-Flash Uncensored | $11.6 | $0.09 | **$11.7** |
| Venice Uncensored 1.2 | $14.2 | $0.11 | **$14.3** |
| DeepSeek V4.1 Flash Uncensored | $23.4 | $0.18 | **$23.6** |
| Qwen 3.8 27B | $32.5 | $0.25 | **$32.7** |

Against that, the converter's fixed rate ($18 Pro, $68 Pro+, $200 Max) buys
unlimited *web* prompts, not API tokens — and the same page states plainly that
a paid plan includes no free API usage. So:

- **below ~$18/mo of API** (Heretic, GLM-5.3-Flash-Uncensored, Venice 1.2) the
  fixed rate is *more* expensive than paying per token;
- the converter wins only if it makes iteration free enough to run many more
  comparisons than the metered API would allow, or if volume rises past ~70M
  input tokens/mo;
- the converter's real risk is mechanical: one browser session, no batch
  parallelism, an emulated chat rather than the API, and a silent model change
  on their side.

**Suggested split:** the pipeline stays on the **API** (pay per token, explicit
model id, function calling intact). The **converter** is for interactive
drafting with JR and for the comparison runs themselves, where free iteration is
the point.

---

## 4. What "better" means here, measurably

A tweet is good when it sounds like a person; that is not a benchmark. Proxy
measures, all computable from the harness output:

1. **Hedge rate** — share of posts containing an alignment tell (`however`,
   `overall`, `it's worth noting`, `what a game`, `let's go`, a closing tag
   line, two-sided balance).
2. **Post-likeness, blind** — JR sorts paired outputs into *human / passable /
   model* with the model ids hidden; a paired preference per item.
3. **Constraint conformance** — ≤280 chars, no invented stats, canonical
   score/opponent correct, first person, no hashtag spam. Deterministic where
   possible.
4. **Voice match** — cosine or judge score against the persona's voice card
   where the surface has one (Agent Wire personas do).
5. **Degradation cost** — refusals, empty output, dropped JSON, tool-call
   failures, latency p95.
6. **$/1,000 posts** — from measured tokens, not list prices.

The thing to beat is not another model: it is the **current control at the
current setting**, and a "no difference" result is a real answer (it tells us
alignment was not the bottleneck).

---

## 5. Risks and unknowns

- **Abliteration degrades.** Heretic/abliterated builds lose some
  instruction-following and JSON discipline. That is exactly why the algorithm
  surfaces (GM rationale, inbox) must be tested separately from the writing ones.
- **Long context + tool loop.** The newsroom's AFC loop wants reliable function
  calls. An abliterated 320B MoE (GLM-5.3-Flash) is the plausible one; a 24B
  (Venice 1.2) is not.
- **Privacy/training.** Venice's own models are zero-retention *on their side*;
  the base-model entries are "Private" or "Anonymized" and a forwarded provider
  may retain. Mu content is fictional, so this is a small risk — but GLM-5.3
  itself is also the current default, so nothing gets worse.
- **The converter is unofficial.** A web session can change shape without
  notice. Never put it on a scheduled pipeline until it has run a week.
- **Prompt caching.** The newsroom's 45k-token prompts are cache-friendly at
  $0.03/M on GLM-5.3-Flash today. Venice lists cache reads on most entries but
  not on the uncensored ones — so a cached production run may be *cheaper today*
  than the uncensored replacement. The comparison must measure real, deduped
  cost, not list price.

---

## 6. Proposed comparison (not run yet)

Stage A — tweets, the decisive one:

```
# 40 real Agent Wire assignments, frozen from the archive, 4 models + control,
# both orders judged blind; no news_feed/llm_usage writes
python3 -m tools.llm_compare --task agent_wire \
    --models z-ai-glm-5-3-flash venice:olafangensan-glm-4.7-flash-heretic \
             venice:glm-5-3-flash-uncensored venice:deepseek-v4-1-flash-uncensored \
             venice:venice-uncensored-1-2 --limit 40
```

Stage A passes if an uncensored candidate beats the control on **paired blind
preference** and hedge rate with no more than a 5-point constraint-conformance
loss. Stage A needs one code change first: `engines/llm_provider.py` has no
`venice` provider (it supports `go` and `ollama` only), so a `venice:<id>` route
with its own price row is the prerequisite. Small, isolated, testable offline.

Stage B — article desk, only on a Stage A pass: three models × six approved
slots on one archived week through `tools/article_model_compare`, scoring
factual review and grounding as it already does, with the uncensored candidate
against `z-ai-glm-5-3-flash`.

Stage C — voice surfaces (GM rationale/negotiation, inbox): JSON discipline is
the test, not prose.

---

## 7. Questions for JR

1. **Scope of the first test** — tweets only (§6 Stage A), or tweets plus the
   voice surfaces in the same run?
2. **Route** — Venice API per token (my suggestion), or the fixed-rate converter
   even for the comparison?
3. **Cap** — a spend ceiling for the comparison (Stage A at 40 items × 5 models
   is roughly $0.30 at the dearest candidate, so this is mostly a formality)?
4. **Privacy** — is forwarding Mu prose to Venice's bases acceptable for
   production, or should the winner be restricted to the zero-retention
   `venice-uncensored-*` entries?
5. **Who judges** — your blind sort, or a judge model with you reviewing the
   disagreements?

---

## 8. Recommendation

Run Stage A on tweets with the four candidates and the control. Keep the
**API** for the pipeline; use the converter for drafting with JR and for the
runs. Expect the Heretic build to be the cost/quality sweet spot and the
`venice-uncensored-1-2` build to be the free-est — if neither beats the control,
the answer is that alignment was not the problem and the desk stays on GLM-5.3-Flash.
