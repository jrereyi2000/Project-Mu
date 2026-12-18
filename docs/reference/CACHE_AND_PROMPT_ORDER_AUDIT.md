# Cache/Token Ledger and Prompt-Order Audit (C1)

**Date:** 2026-12-17
**Session:** `spike-c1-cache-audit` (`deepseek-v4.1-flash`) under HANDOFF `M-5647` from `orchestrator-19`, for JR's 2026-12-17 approval of the writing-frontier spikes.
**Scope:** Spike 4 (C1) in `docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §5.4/§9. Offline only: read-only ledger/DB queries, no PC/Madden/save/canonical DB writes, no paid API or live model calls, no prompt behavior changes outside fact-gate client reuse and reporting/accounting tooling.
**Related:** writing-frontier research `M-5618`; sibling spikes `spike-g1-groundedness` (`M-5645`) and `spike-e1-eval-scoreboard` (`M-5646`).

---

## 1. What changed

| Change | Where | What it does |
|---|---|---|
| One checker client/session across fact-gate check + recheck | `newsroom/fact_gate.py` (`CheckerSession`), `newsroom/swarm_dispatcher.py` (`_apply_fact_gate`) | `_apply_fact_gate` creates one `CheckerSession` and passes it to the first `check()` and the post-rewrite re-check. The session builds the checker's Go client once per resolved model through `client_for_model` (same `x-opencode-session` header/prompt-cache affinity) and caches a failed build. It is per-article, never a process-wide client shared across article worker threads, and it never borrows the writer's client/model. |
| Cache-write accounting | `newsroom/tool_loop/go_transport.py`, `newsroom/tool_loop/go_allowance.py`, `newsroom/tool_loop/openai_loop.py` | Responses that report a cache-creation/write token count now populate `cache_write` in `response_usage` and write an optional `cache_write_tokens` field on the Go allowance ledger line (absent when the provider did not report it — never a fabricated 0; an explicit reported 0 is kept). The OpenAI-shaped path reads `prompt_tokens_details.cache_write_tokens` / `cache_creation_tokens` / `cache_creation_input_tokens` (and top-level spellings), and its ledger lines carry the token counts too (`input`, `cached`, and the inclusive completion `output` recorded once; `completion_tokens_details.reasoning_tokens` stays a diagnostic and is never added twice, while only explicitly disjoint candidate + thought counts are summed, matching `go_transport`). |
| Per-site report tool | `tools/cache_usage_report.py` (new) | `python3 -m tools.cache_usage_report [--ledger PATH] [--db DSN|NAME] [--since ISO] [--until ISO] [--json]` reads the Go allowance ledger and, optionally, `llm_usage` read-only (`default_transaction_read_only=on`) and prints per-site calls, uncached input (`input - cached`), cached input, cache writes, output+thinking, allowance/list cost and cached share. `--db` accepts a DSN or a bare database name. |
| Tests | `tests/test_fact_gate.py`, `tests/test_swarm_fact_gate.py`, `tests/test_go_transport.py`, `tests/test_openai_tool_loop.py`, `tests/test_cache_usage_report.py` (new) | Checker session reuse + failed-build cache + check→recheck shared prompt prefix; ledger cache-write field present/absent/explicit zero; report sums/filters/Markdown/CLI/DB-error path. |

No migration is added. `llm_usage` still has no `cache_write_tokens` column; the report detects it and uses it if a later migration adds one, and otherwise prints `n/a` for cache writes there. Prompts and model routing are unchanged.

---

## 2. Measured offline report (existing ledgers)

Run on 2026-12-17 against the existing `data/usage/go_allowance.jsonl` (1,882 entries, timestamps 2026-11-13 to 2026-12-01) and read-only `madden_mu2026.llm_usage` (1,810 rows, 2026-11-13 to 2026-11-14):

```bash
.venv/bin/python -m tools.cache_usage_report --db madden_mu2026
.venv/bin/python -m tools.cache_usage_report --db madden_mu2026 --json
```

### 2.1 Go allowance ledger by label

| Site / ledger label | Calls | Uncached input | Cached input | Cache writes | Output+thinking | Allowance | List cost | Cached share |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| swarm_dispatcher | 267 | 2,382,510 | 8,509,732 | n/a | 613,737 | $0.9195 | $0.9195 | 78.1% |
| llm_provider | 1,440 | 4,863,491 | 1,059,520 | n/a | 178,393 | $0.8505 | $0.8505 | 17.9% |
| fact_gate | 63 | 1,878,787 | 298,112 | n/a | 868,353 | $0.6552 | $1.0920 | 13.7% |
| social_publish | 112 | 182,910 | 3,072 | n/a | 142,936 | $0.0990 | $0.0990 | 1.7% |
| **TOTAL** | 1,882 | 9,307,698 | 9,870,436 | n/a | 1,803,419 | $2.5242 | $2.9611 | 51.5% |

Reading the ledger:

- The article writer (`swarm_dispatcher`) has the highest cache hit share (78.1%) — the one-chat-per-article + append-only tool loop works as designed.
- `fact_gate` has the lowest share among the large sites (13.7%): 63 calls, 2,176,899 input tokens (1,878,787 uncached), 868,353 output+thinking, $0.6552 allowance and $1.0920 list cost ($0.0104 allowance / $0.0173 list per call; output+thinking averages ~13,783 per call). Its allowance is 26.0% of the ledger total for only 3.3% of calls. The check→recheck pair used to get a new Go client/session on every `check()`, which is the defect fixed in §1; this ledger snapshot predates the fix, so 13.7% is the baseline to compare a post-fix fixed week against, not a post-fix result.
- `llm_provider` is one process-wide Go client/label (`engines/llm_provider.get_go_client()`) shared by all short-call sites (`press`, memory, inbox, scouting, etc.). Its 17.9% cached share mixes those sites; the ledger cannot split them by site because the label is fixed at client construction. `llm_usage` splits sites by `source` but has no dollars.
- `social_publish` (Agent Wire) runs 112 calls at 1.7% cached share; prompts vary by account/persona/facts, and the per-post rewrite reuses the same client/prompt prefix inside a post (§3).
- Cache writes are `n/a` for every existing ledger line because Go's Google-shaped `usageMetadata` reports `promptTokenCount` and `cachedContentTokenCount` only — no cache-write/creation token count. The new field/parser/report path is ready for any response that reports one; `$0`-defaulting was deliberately avoided.
- `Output+thinking` in the ledger is `output_tokens`, which already includes thinking: `go_transport.response_usage` adds Go's `thoughtsTokenCount` to candidates (disjoint Google-shaped counts), and the OpenAI-shaped path records the inclusive `completion_tokens` once (its nested `reasoning_tokens` is a diagnostic breakdown, not a second count).

### 2.2 `llm_usage` by source (historical sample)

| Site (source) | Calls | Uncached input | Cached input | Cache writes | Output | Thinking | Output+thinking | Allowance | Cached share |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| newsroom | 783 | 4,390,799 | 30,696,846 | n/a | 210,381 | 338,584 | 548,965 | n/a | 87.5% |
| press | 381 | 19,020,801 | 0 | n/a | 45,387 | 1,572 | 46,959 | n/a | 0.0% |
| agent_wire | 367 | 589,882 | 0 | n/a | 29,242 | 263,145 | 292,387 | n/a | 0.0% |
| scout_report | 128 | 76,182 | 0 | n/a | 9,802 | 0 | 9,802 | n/a | 0.0% |
| agent_memory | 91 | 128,605 | 0 | n/a | 14,959 | 1,955 | 16,914 | n/a | 0.0% |
| gm_persona | 32 | 11,809 | 0 | n/a | 10,427 | 0 | 10,427 | n/a | 0.0% |
| scouting_notes | 16 | 5,305 | 0 | n/a | 1,371 | 2,273 | 3,644 | n/a | 0.0% |
| gm_talks | 12 | 16,846 | 0 | n/a | 660 | 0 | 660 | n/a | 0.0% |
| **TOTAL** | 1,810 | 24,240,229 | 30,696,846 | n/a | 322,229 | 607,529 | 929,758 | n/a | 55.9% |

This `llm_usage` sample is historical: 2026-11-13 to 2026-11-14, mostly the retired Gemini 3.8 Flash route (e.g. 650 of 783 newsroom rows and 381/381 press rows) plus 133 newsroom + 14 agent_memory `glm-5.3-flash` rows. It is included to prove the report path and to show the schema gap (`llm_usage` is token-only: no dollars, no cache-write column), not as a current-route benchmark. The current Go traffic is in §2.1's ledger.

---

## 3. Prompt-order audit (cacheable prefixes)

Checked the prompt builders on `main` for stable blocks first, volatile blocks last, append-only multi-turn histories, and whether a client/session is reused. Line numbers are from the `M-5647` change set.

| Site | Builder / client | Order audited | Verdict / recommendation |
|---|---|---|---|
| Fact gate (check) | `newsroom/fact_gate.py:358` (`render_prompt_detail`); rubric system instruction; client via `CheckerSession` (`:248`) | System rubric (stable) → user prompt `EVIDENCE THE WRITER RETRIEVED…` (whole assignment + tool results) → `ARTICLE:`. Rubric additions (truncation, per-game keys) are deterministic for a given article. | **Good:** evidence precedes the article, so check and recheck share a byte-stable prefix; a unit test pins that prefix. **Fixed:** `CheckerSession` reuses one Go client/session across check + recheck (`swarm_dispatcher.py:2188`, `:2190`, `:2254`); old code called `client_for_model` per `check()`, creating a new `x-opencode-session` each time. Further option (not done): reuse one session across articles for rubric-prefix sharing — thread-safety would need review. |
| Fact gate (retry) | `fact_gate.judge` / `REPAIR_INSTRUCTION` | First prompt → same prompt + short suffix on the malformed-answer retry; same client. | **Good:** append-only suffix keeps the prefix cacheable. |
| Writer (articles) | `newsroom/swarm_dispatcher.py:1039` (`system_instruction`), `:1440` (`task_instruction`), `:1666` (`chats.create`) | One `chats.create` per article with persona/identity/memory/tools/week context as system instruction, assignment brief + task directives as the first user message; automatic function calling appends tool calls/results; validation rewrites and the fact-gate rewrite are follow-up messages on the same chat. | **Good:** one long-lived chat, stable prefix within an article; ledger cached share 78.1%. Keep tool/function order deterministic for a given article type. `WEEK CONTEXT` and `LEAGUE COACHING STAFFS` sit late in the system block. |
| Agent Wire | `newsroom/social_writer.py:293` (`build_post_prompt`), `:851/:863/:871` (`write_post`); `newsroom/social_publish.py:625` (`_Writer`) | System: persona → post style → identity → memory → biases → `SOCIAL_RULES`. User: POST TYPE → TASK → mandatory rule → SHAPE → angle/slant/stance → parent/pick_games → FOCUS/FACTS → output contract. The rewrite reuses the same client/config and sends `[user prompt, model raw reply, short rewrite ask]`. | **Good within a post:** volatile facts/angle sit late and the rewrite reuses the prefix; `_Writer` reuses one client across a run. Low cached share in the old ledger (1.7%) is expected from per-account/per-post prompt diversity, not misordered prefixes. Watch whether a single shared session across 15 workers helps or hurts routing on the next fixed-week run. |
| Press conferences | `newsroom/press_agents.py:866` (`_reporter_prompt`), `:1197` (`_coach_prompt`); `press_room.MeteredLLM` via `generate_text` (`llm_provider.get_go_client`) | Reporter: persona → memory → relationship → room/role line → **THE FACTS** → **THE TRANSCRIPT SO FAR** → hands/picked → follow-up rule → rules/schema. Coach: coach profile → personality → mood → (OPENING script lines / ANSWER press history) → guidance → **THE FACTS** → **THE TRANSCRIPT SO FAR** → task → rules. Facts precede the transcript in both, as the research noted. | **Reporter good.** **Coach recommendation:** `_mood_line(state)` and `_script_lines`/`_press_history_block` sit *before* THE FACTS, and mood can change across ANSWER turns, invalidating the facts+transcript prefix each turn. Moving the volatile mood/script/history block after the transcript/task would preserve the prefix; no behavior change was made in this C1 scope. Prompts are rebuilt per turn (no chat history object); facts JSON must stay byte-stable for cross-turn reuse. |
| Agent memory | `newsroom/agent_memory.py:177` (`takes_extraction_prompt`), `:187` (`summary_prompt`) | `takes_extraction_prompt` starts `You maintain the long-term memory of {display_name}…` then HEADLINE/ARTICLE. `summary_prompt` starts `You maintain the long-term memory of {display_name}. Their fixed identity: "{identity}".` then previous memory, new takes, graded predictions. | **Single-turn, so no check/recheck reuse.** **Recommendation:** the volatile account name/identity is at the very front, so cross-account shared-instruction prefix caching is minimal. Moving the static instruction before the name/identity would let the repeated instruction prefix cache across the summary batch; no behavior change in scope. |
| Inbox / GM rationale | `engines/inbox/voice.py:336` (`prompt`), `engines/gm_rationale.py:215` (`prompt`) | Inbox: `You are {who}…` → voice lines → `SPOKEN_RULE` → relationships → intent line → history → note → fact sheet → closing/JSON. GM rationale: fixed opening → `GM A/GM B` lines → fact sheet → years_left rule → rules → JSON. | **Single-turn.** Per-thread/per-deal names and voices precede the fact sheet; acceptable at current volume, and a recommendation only if these become high-volume cached sites: put the fixed instruction/rules first and account/deal fields after. |
| Client/session reuse summary | `engines/llm_provider.get_go_client` (`:493`), `social_publish._Writer`, `social_writer.write_post` | `generate_text`/`GoText` share one process-wide Go client (`llm_provider` label); Agent Wire `_Writer` reuses one client (`social_publish`); `write_post` reuses the client for the post + rewrite; fact gate now reuses one client per check/recheck (`fact_gate`). Writer creates one client per article call. | No new client churn found besides the fixed fact gate. The coarse `llm_provider` ledger label is the main attribution gap: all short-call sites share one process client, so allowance per site is not separable without passing a per-site ledger label (future work, not changed here). |

---

## 4. Offline replay and A/B plan

**Done offline (no paid API):**

- Unit tests pin the session behavior (`tests/test_fact_gate.py`: one `client_for_model` build for two `check()` calls, failed build cached, shared evidence prefix before `ARTICLE:`; `tests/test_swarm_fact_gate.py`: `_apply_fact_gate` + real rewrite path builds the checker client once, the writer client stays separate, both calls go through the same checker).
- Unit tests pin cache-write accounting: Go response with/without a cache-write count (`tests/test_go_transport.py`), explicit zero vs absent (`tests/test_openai_tool_loop.py`), and ledger rows only carrying `cache_write_tokens` when reported.
- The report tool was run on the existing ledger + `madden_mu2026` (§2) and is deterministic from those inputs; no live calls were made.

**A/B not run here (would need a live week and spend):** no fixed live week was replayed because this spike is offline-only and the ledger cannot reconstruct per-request check/recheck pairs or session headers from the old rows. Exact plan for the next live fixed-week check:

1. Pick one fixed publication week and freeze the prompt code, model ids and `MU_GO_SESSION` prefix. Record the pre-change baseline from the existing ledger window with
   `python3 -m tools.cache_usage_report --since <week-start> --until <week-end+1> --db <franchise-db> --json`
   and `python3 -m tools.go_usage --source ledger --monthly-limit 100 --json` (baseline already on disk: `fact_gate` 63 calls / 13.7% cached / $0.6552 allowance / $1.0920 list in the 2026-11-13..12-01 window).
2. Run the same fixed week on the post-fix code (checker client reuse). After the run, re-run the same report command and compare the `fact_gate` row: calls, uncached/cached input, cached share, output+thinking, allowance, list cost; also count check/recheck attempts from stored `news_feed.fact_gate` `attempts` (first vs second `CONTRADICTED`) and wall time per article.
3. Read per-call session IDs from the Go request headers (or add an optional non-sensitive `session` tag to ledger lines) only if the goal is confirming cache affinity rather than just end-to-end token/allowance movement.
4. Kill criterion (from writing-frontier §9): no meaningful cache/write/latency difference on the fixed week → stop C1; if cached share rises and allowance/fall-time drops with unchanged fact-gate verdicts/rewrites, keep it. No prompt text was changed, so quality is unaffected; still verify the verdict counts match.

**What remains open:** the fixed-week live A/B (above); optional cross-article checker-session sharing; moving the press coach mood block and the memory display-name/identity after stable prefixes if the fixed-week report shows those sites have enough cacheable volume to matter; per-site ledger labels for `llm_provider` short calls; and a DB column/report path for cache-write tokens if a provider that reports them is used for `llm_usage` (the report already detects an optional `cache_write_tokens` column).
