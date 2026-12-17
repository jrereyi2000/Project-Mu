# Project Mu: Evidence Dossier + Slim Tool Loop Plan

**Status:** proposal, awaiting JR's approval (2026-12-17). Written by `dossier-slim-loop-plan`
(`deepseek-v4.1-flash`) from HANDOFF M-5706 (`orchestrator-19`) for JR's 2026-12-17 direction:
plan the hybrid **deterministic evidence dossier + slim tool loop (+ optional cheap
planner/tool-caller vs strong writer)** experiment that follows the failed V3 zero-tool dossier
approach. **No implementation is done now**; no source, PC, DB, or paid-API changes are made by
this planning session. The experiment in §3 runs **after** `model-cast-blind-test` (M-5701)
reports and JR approves the budget.

**Builds on:**
[`PROJECT_SPEC.md`](../../PROJECT_SPEC.md) §1, §7.3 (writer prompt/tools, fact gate);
[`V3_DOSSIER_EVALUATION.md`](../done/V3_DOSSIER_EVALUATION.md) (the cancelled experiment and
P8-04 source fixes); [`WRITING_FRONTIER_RESEARCH_DEC2026.md`](../reference/WRITING_FRONTIER_RESEARCH_DEC2026.md)
§3/§4/§5/§9 (A1/A2/A3/C1/C3/C4/E1/G1); [`MODEL_OPTIONS_DEC2026.md`](../in_progress/MODEL_OPTIONS_DEC2026.md)
§4–§5 (Go-only routes, allowance math, model cast pending);
[`CACHE_AND_PROMPT_ORDER_AUDIT.md`](../reference/CACHE_AND_PROMPT_ORDER_AUDIT.md) (C1);
[`EVAL_SCOREBOARD.md`](../reference/EVAL_SCOREBOARD.md) (E1);
[`T13_GROUNDEDNESS_AUDIT.md`](../reference/T13_GROUNDEDNESS_AUDIT.md) (T-13/G1);
[`OPEN_DECISIONS.md`](../reference/OPEN_DECISIONS.md) D54 (canonical quote ledger supersedes T-13
quote policy; `quote-ledger-build` M-5719 running offline);
[`EDITORIAL_MATRIX.md`](../EDITORIAL_MATRIX.md); and
[`MODEL_CAST_BLIND_TEST_2026-12-17.md`](../in_progress/MODEL_CAST_BLIND_TEST_2026-12-17.md)
(pending M-5701; the writer model is parameterized until it lands).

**Goal:** keep the writer's adaptive research but stop paying for a 49-tool ReAct loop on every
article. A deterministic, as-of-week, source-tagged evidence **dossier** gives every standard
article compact, labelled evidence up front; a **slim per-type tool set** (3–8 relevant tools plus
search/follow-up, full fallback for exploratory pieces) lets the writer fill gaps; a shared
**per-week tool-result cache** and **result compaction** cut repeated calls and prompt bloat; and
an optional cheap **planner/tool-caller** can run bounded follow-up calls so a strong writer
composes from a frozen dossier + evidence pack. The experiment compares these against today's
49-tool ReAct on one frozen archive week with the model cast's selected writer model, the E1
scoreboard, G1/T-13, the fact gate and JR's blind read, and kills the idea if quality or grounding
regresses or cost does not improve.

**Delivers (if JR approves and a builder executes U0–U5):**
- `newsroom/dossier.py` — deterministic `build_article_dossier(slot, brief, season, week, ...)`
  and the `mu.evidence_dossier/v1` contract.
- `newsroom/config/dossier_templates.json` — per-family section/template definitions.
- `newsroom/config/slim_tool_sets.json` — per-article-family slim tool lists and full-loop fallback map.
- `newsroom/tool_loop/tool_cache.py` — C4 per-week deterministic tool-result cache (in-process +
  optional JSON replay).
- `newsroom/tool_loop/compaction.py` — A2 per-tool result compaction with explicit omission markers.
- `newsroom/tool_loop/evidence_prompt.py` — availability-specific prompt blocks (dossier, evidence
  pack, slim/no-tool wording) so prompt text never contradicts the exposed tools (V3 lesson).
- `newsroom/swarm_dispatcher.py` — backward-compatible `evidence_mode` seam (`full` default,
  `dossier_slim`, `planner_writer`), slim `tools_for`, mode-aware `compile_agent_prompt`.
- `newsroom/tool_loop/planner.py` — optional bounded planner/tool-caller producing a frozen
  `mu.evidence_pack/v1` (Arm C).
- `tools/dossier_loop_experiment.py` — offline/live paired experiment runner writing
  E1-compatible artifacts, manifests and blind packets (no `news_feed`/`llm_usage` writes).
- Tests `tests/test_evidence_dossier.py`, `tests/test_slim_tool_loop.py`,
  `tests/test_planner_arm.py`, `tests/test_dossier_loop_experiment.py`.
- If adopted after U4/JR: default-off production flag, optional `news_feed` provenance columns
  (U5), and `docs/in_progress/EVIDENCE_DOSSIER_SLIM_TOOL_LOOP_EXPERIMENT.md` report.

---

## 0. Survey (code and measured facts that set the scope)

| # | Fact (file:line) | Consequence for this plan |
|---|---|---|
| S1 | Writer tools are one flat list: `SwarmDispatcher.tools` has **49** callables (`newsroom/swarm_dispatcher.py:847-899`); `tools_for(article_type)` (`:901-906`) adds **11** `FANTASY_TOOLS` (`newsroom/fantasy_tools.py:943`) only for `FANTASY_*` types. | Every national article loads 49 tool schemas/descriptions plus their ~49-line description block in the system prompt; fantasy loads 60. Slim exposure must be a per-type filter over the same callables, not a second data layer. |
| S2 | Article taxonomy: 68 article types in `newsroom/config/article_types.json` (**27** fantasy); weekly slate families in `docs/EDITORIAL_MATRIX.md`: Hero (`MACRO_SLATE_RECAP`, `SUPER_BOWL_GAME_RECAP`), Slot 1/2 (`SLATE_LOOKAHEAD_PREDICTIONS`, `SINGLE_GAME_SCHEMATIC_AUTOPSY`), feature trio (e.g. `PLAYER_DEEP_PROFILE`, `FRANCHISE_STATE_OF_THE_UNION`, `SEASON_PROGRESS_AUDIT`, columnists), Slots 6–8 (`LOCAL_MATCHUP_PRIMER` / `LOCAL_POSTGAME_REPORT_CARD`), standalone `POWER_RANKINGS`, special `AWARDS_TRACKER`, `HISTORIC_RECORD_BREAK`, `TRADE_GRADES`, playoffs/offseason Week 24. Each type carries `curatorial_autonomy`, `directive`, `data_queried`, `focus`. | Templates should key on article **family** (recap, feature, fantasy, local, awards/records, exploratory) with per-type overrides; exploratory types (columns/roundtables/rankings) keep the full loop fallback. |
| S3 | `article_types.json` directives already **name tools by name** (e.g. `get_coach_profile` 33 mentions, `get_fantasy_rankings` 21, `get_team_cap_sheet` 19, `get_player_scheme_splits` 14; 0–7 named tools in sampled types). A sample `LOCAL_MATCHUP_PRIMER` names 7 tools, `SINGLE_GAME_SCHEMATIC_AUTOPSY` 4, `PLAYER_DEEP_PROFILE` 3, `FANTASY_START_SIT` 6, `POWER_RANKINGS` 3, `HISTORIC_RECORD_BREAK` 5. | The prompt already hints at a smaller set; slim sets can be seeded from `curatorial_autonomy`/`directive` tool mentions plus the dossier section tools. Any type that names a tool must include it or explicitly say it is unavailable. |
| S4 | Prompt assembly: `compile_agent_prompt` (`swarm_dispatcher.py:937`) renders persona/memory/staff then `AVAILABLE DATABASE REAC/TOOLS:` with one line per tool (`:986`) and `WEEK CONTEXT`; the task prompt starts with `ASSIGNMENT BRIEF`, `TASK`, research directives (`:1440+`). `national_writer_guidelines` is a long "CRITICAL WRITER RESEARCH TOOLS" block naming many tools. | V3 found copying this prompt into a no-tools arm left contradictory research instructions. Prompt blocks must be **availability-specific** (`full` / `slim` / `dossier_only` / `planner_writer`), generated from the same tool list actually exposed. |
| S5 | Writer loop: one `client.chats.create(...)` per article with `automatic_function_calling.maximum_remote_calls = 50` (`swarm_dispatcher.py:1666-1674`); validation rewrites and fact-gate rewrites append to the same chat. Tool wrapper logs name/args, captures `entry["result"] = res_text[:12000]` for the trace (`:1648`), and appends the **full** `res_text` to `evidence_blocks` for the fact gate (`:1655`). | The loop is already cache-friendly (one chat, append-only) and is the right reuse point. Tool results are never compacted in the writer loop; the trace truncates at 12k only for `tool_trace`, while the gate gets the full text. |
| S6 | `run_openai_tool_loop` (`newsroom/tool_loop/openai_loop.py:344`) is the OpenAI-shaped multi-turn loop (`max_steps=50`, tools via `python_func_to_openai_tool` in `newsroom/tool_loop/schema.py:186`, full tool output appended as `role:"tool"` content at `:544-568`, per-call `usage_calls` with input/cached/output/thinking/latency/finish_reason, `_record_allowance`). `go_transport.py` is the Google-shaped AFC transport used by the live writer, metering every request into `data/usage/go_allowance.jsonl`. | Reuse `run_openai_tool_loop` for the planner/tool-caller arm (bounded `max_steps`, same schema converter, same metering); do not replace the live AFC loop for the writer arm. |
| S7 | As-of-week context: `_execute_agent` calls `set_article_context(season, week)` at `swarm_dispatcher.py:1591`; `newsroom/run_context.py` hides games/articles from the publication week onward (`cutoff_week:90`, `is_visible_week:102`, `article_run_context:48`). The module docstring (`:9-11`) warns that **season totals, records, popularity, ratings and team_seasons aggregates are latest-only** and cannot recreate an old snapshot. | Both arms must enter `article_run_context` before compile/dossier/tools. The dossier must label latest-only fields (`latest_only_fields`) identically across arms and never present them as historical as-of values. A frozen archive still needs per-source cutoff review. |
| S8 | Fact gate: `newsroom/fact_gate.py` — `EVIDENCE_LIMIT = 400_000` chars, `BRIEF_LIMIT = 60_000`, `MAX_CLAIMS = 60`, `MAX_OUTPUT_TOKENS = 32_768`, `THINKING_LEVEL = "LOW"`, model `deepseek-v4.1-flash` (`:76-111`); `CheckerSession` (`:248`) reuses one Go client/session for check + re-check; `window_evidence_detail` (`:301`) cuts visibly with `TRUNCATION_MARKER`; `check` (`:862`) merges `groundedness.grounding_findings`. `_apply_fact_gate` (`swarm_dispatcher.py:2158`) runs one rewrite + one re-check, keeping the version with fewer contradictions. Evidence = `task_instruction` + every full tool result block (`:2009-2020`). | Dossier and planner-pack text placed inside `task_instruction` is automatically the gate's evidence. If tools are compacted, the gate must receive the **same compacted text the writer saw**, with omission markers; never silently drop evidence and never turn absence into `CONTRADICTED`. |
| S9 | T-13/G1 deterministic groundedness: `newsroom/groundedness.py::analyze` (`:3222`) runs quote provenance, identity and record checks plus G1 scores/results (`analyze_games:2334`), stat lines (`:2561`), standings (`:2659`), awards (`:2842`), injuries (`:2912`), transactions (`:3078`); `quote_manifest` (`:3270`) returns `voiced_safe` quotes. **D54 (S18) replaces the T-13 quote-invention/voiced-media policy with the canonical quote ledger**; T-13/G1 deterministic checks remain in force until ledger integration replaces them. P8-04 source fixes are already in `db_tools.py`: `get_record_book` (`:3210`) flags `source_conflict` and resolves tied/broke/ranks; `get_defense_special_teams_leaders` (`:2122`) returns `ranked_by` + per-line labels; `get_player_scheme_splits` (`:1181`) carries `metric_labels`/`metric_scope`/`not_recorded`. Regressions in `tests/test_db_tools_dossier_facts.py`. | The dossier must preserve these labels/conflicts, not flatten them; the deterministic gate stays unchanged in both arms and is scored by E1. G1/T-13 are the factual CV for every arm. Quote provenance is scored under the policy in force (ledger once M-5719 lands; both arms identical). |
| S10 | E1 scoreboard: `tools/eval_scoreboard.py` (schema `mu.eval_scoreboard/v1`, version `e1-2026-12-17`) scores article runs offline from `prompts.json`, `results.jsonl`/`results.json`, `veracity.jsonl`, `grounding.csv`, `blind_read.md`; metrics include fact-gate counts, live `groundedness.analyze`, structure rules, tokens/cache/latency/cost, human blind read; held-out split manifest validation; 55 pinned baselines pass; no LLM judge; byte-identical JSON (`docs/reference/EVAL_SCOREBOARD.md`). | The experiment runner must emit these exact artifact shapes so E1 scores all arms without modification; JR's blind read is the only voice/quality authority. |
| S11 | `tools/article_model_compare.py` is the existing live comparison harness: read-only DB (`use_database_read_only`, default `madden_2036` at `:63`), slots `Hero Slot, Slot 1, Slot 4, Standalone, Fantasy 1` (`:64`), compiles prompts through production commissioning (`plan_jobs:163`), runs `_execute_agent` with `capture` (`run_job:222`), records `tool_calls`, `usage_calls`, tokens and list cost (`cost_usd:94`), writes `prompts.json`, `results.jsonl`, `blind_read.md`, `factual_review.csv`, `grounding.csv`, `summary.md`; `allowance_guard` (`:133`) refuses a pass at 50% five-hour / 25% monthly Go headroom. A capture run never runs the fact gate or writes `news_feed`/`llm_usage`. | Extend this pattern in a new runner (`tools/dossier_loop_experiment.py`) rather than breaking `article_model_compare.py`; keep its read-only, no-write contract, blind packet and allowance guard. |
| S12 | Measured six-slot compare (`verify_output/model_compare/20261112_053537`, reproduced by E1): **GLM-5.3-Flash** 6 articles / 129 tool calls / 11,999 words / 583.3 s / 5,884,526 input tokens (4,899,264 cached, 83.3%) / 44,660 output+thinking / $0.3171 list / 239 claims, 13 CONTRADICTED (5.4%), 53.6% SUPPORTED / T-13 4 quotes, 0 voiced-safe, 0 issues / blind 10 pts (3 firsts, 1 last). **Muse Spark 1.3 Contributor** 6 / 202 calls / 13,126 words / 1,054.1 s / 8,626,330 input (86.4% cached) / 223,892 out+think / $0.1772 / 16 CONTRADICTED (6.7%), 50.8% SUPPORTED / blind 9. **Gemini 3.8 Flash** (historical, retired) 121 calls / 14,978 words / 911.7 s / $2.5595. | Baseline for calls/article is ~20–34 in the archive compare and ~127 in production samples (`MODEL_OPTIONS_DEC2026.md` §2: 73M uncached + 456M cached + 9.7M output per 80 articles/month; contexts 25–184k tokens, ~86% cached). A 50%+ call cut and 30%+ uncached-token cut are meaningful against these baselines. |
| S13 | C1 cache/token ledger (`docs/reference/CACHE_AND_PROMPT_ORDER_AUDIT.md` §2): on the existing ledger `swarm_dispatcher` had 267 calls / 2.38M uncached / 8.51M cached / 78.1% cached / $0.9195 allowance; `fact_gate` had 63 calls / 1.88M uncached / 298k cached / 13.7% cached / $0.6552 allowance and $1.0920 list, output+thinking 868k (**26% of ledger allowance for 3.3% of calls**). Cache writes are reported by Go only when the response carries a cache-creation count (unsupported in Google-shaped usage today, `n/a`). | Cost measurement must report uncached/cached/cache-write/output+thinking/allowance/list separately, not a hit rate alone. The fact gate is a large cache/cost site; compact dossier evidence also shrinks its 400k-char window. |
| S14 | `newsroom/fact_gate.py:80-111` already has a per-article `CheckerSession` (C1 fix) and a visible truncation marker; `tools/article_factcheck.py` uses the same rubric/parser/guard offline. | The experiment can run the fact gate **offline** on each arm's output against that arm's evidence with the exact same rubric and checker model, without a rewrite; no live write path needed and all arms are judged equally. |
| S15 | Opinion desk is separate and default-off (`newsroom/opinion_desk.py`, `newsroom/config/opinion_desk.json`, D53): frozen as-of-week facts packet with canonical sha256, one structured call per account/week, takes are private ledger opinions and **never article evidence**; articles stay independent/fact-gated. | Do not fold opinion-desk takes into dossier evidence. The dossier may reuse its packet/hash pattern (canonical JSON sha256, explicit fact ids) only as a design precedent. |
| S16 | Model routing is Go-only (`newsroom/model_default.py:14`, `NEWSROOM_MODEL` default `glm-5.3-flash`; `FACT_GATE_MODEL` `deepseek-v4.1-flash`; no paid Gemini/OpenAI/Bedrock; `MODEL_OPTIONS_DEC2026.md` D49). | The experiment uses only OpenCode Go models and the existing Go transport/meter; no new provider or paid API. Both arms use the same writer model selected by/after the cast. |
| S17 | Read-week/on-demand media direction (2026-12-17, `PRE_CANONICAL_WORK.md` §2b): articles may later be generated on demand for selected slots/weeks, with a stronger writer affordable for fewer selected articles; Hero pre-generated; opinion desk stays weekly. | `build_article_dossier` and the slim/planner paths must be callable **per single article** (no weekly batch assumption) so they fit the on-demand flow. The experiment runs on a frozen archive week; it sets no production scheduling. |
| S18 | D54 (2026-12-17, `docs/reference/OPEN_DECISIONS.md:1135-1141`): the **canonical quote ledger replaces T-13's quote-invention/voiced-media policy entirely**. Quotes in articles/social/beat/voiced media must come from the ledger/transcripts (head-coach press transcripts + Mu-owned quote bank), never invented named quotes; writers read quotes via a ledger tool/brief block and may quote only verbatim from the ledger; deterministic gate enforces ledger-only named quoting and `voiced_safe` derives from ledger source; T-13 deterministic checks remain in force until ledger integration replaces them. `quote-ledger-build` (M-5719) is running offline, flag off until audit + JR live enable. | Both arms must share one quote policy. Add a **ledger quotes** dossier section and keep the ledger's read-only quote tool in the slim set as soon as M-5719 lands and its tool name is fixed; if it has not landed by U4, run both arms under the current T-13 rules and do not treat invented-quote rates as an experiment win. Dossier never invents quotes; it carries ledger source ids. |
| S19 | Model cast M-5701 report landed `52781d12` (`docs/in_progress/MODEL_CAST_BLIND_TEST_2026-12-17.md`): Hero Slot `MACRO_SLATE_RECAP`, 2036 W18, 49 tools, 4 Go models ran (`glm-5.3-flash`, `glm-5.3`, `muse-ember-1.1`, `hy4-flash`; `muse-spark-1.3-contributor` not listed in the 37-entry catalogue). Automated results (before JR's blind read): 10–25 tools, 33–475 s, input 166,791–358,094 tokens (cache hit 70.6–79.3%), writer list $0.0066–$0.4410 / allowance $0.0046–$0.1323; 0 dispatch errors but 3–6 tool-result errors per arm (`column p.rookie_season does not exist` on `get_player_season_stats`/`get_player_context`/`get_award_race`/`get_defense_special_teams_leaders`) plus no archive agent-memory block; structure pass 2/4; fact-gate contradicted 0–14.6% (screen, includes phrasing false positives). Blind packet `blind_packet.md` + `scoring_sheet.md` await JR; no model switch from the test. | U4 still waits for JR's blind read/selection, not just the report; writer model remains `WRITER_MODEL` parameter. The cast's known archive schema drift is a **shared environment limit**: preflight must detect tool errors and block cells whose required dossier sections depend on unreadable tools (or use a JR-approved read-only scratch fixture), rather than turning `"column ... does not exist"` into empty evidence. Cast cost data calibrates the budget caps (writer list $0.47 total for 4 Hero runs). |

### 0.1 V3 dossier failure lessons, and what has changed since

V3 (`docs/done/V3_DOSSIER_EVALUATION.md`, cancelled by JR 2026-11-12; Colab arm retired 2026-11-13)
was a **zero-tool, fixed packet** arm with known defects. The plan must fix each cause rather than
repeat it:

| V3 failure | Evidence | What changes now |
|---|---|---|
| Fixed packet was partial: 6 dossier helpers covered a fraction of a 46-tool space; player/career/contract history, league memory, previous articles, transitions and family-specific evidence were missing. | `V3_DOSSIER_EVALUATION.md:25,43`, `docs/done/V3_DOSSIER_EVALUATION.md:43` | Deterministic dossier is **per article family** with explicit section coverage + missing-data contract, and **slim tools stay available** for follow-up; full loop fallback for exploratory types. |
| Harness never entered `article_run_context`; latest-only aggregates leaked into older-week stories (49.3% red-zone TD rate from 17 games used in a Week-12 lead). | `V3_DOSSIER_EVALUATION.md:40-41,110` | Every compile/dossier/tool call runs inside `article_run_context`; dossier labels latest-only fields; preflight cutoff tests and an explicit snapshot manifest. |
| Prompt contamination: copying the full compiled system prompt kept research/tool instructions that contradicted the no-tools arm. | `V3_DOSSIER_EVALUATION.md:39` | Prompt blocks are generated from the actual exposed tool list and mode (`full`/`slim`/`dossier_only`/`planner_writer`); diff-check test asserts no unavailable tool is named. |
| Stale `BOOK` row produced a "broke" claim for a tied record; leaders list misread as tackle leader; per-game interceptions described as a pressure rate. | `V3_DOSSIER_EVALUATION.md:119-136,187-224` | P8-04 fixes are retained at the source (`db_tools.py` `source_conflict`, `ranked_by`, `metric_labels`/`not_recorded`); dossier compiler preserves labels and conflicts; G1/T-13 explicitly checks these classes. |
| Small dossier unit wasn't the problem: W21 corrected pair dossier took 20.17 s / 0 calls vs ReAct 59.47 s / 19 calls, but cost **$0.0785 vs $0.0636** because the 27k-token packet had little implicit cache vs ReAct's cached loop; only two smoke pairs, model-specific (Gemini). | `V3_DOSSIER_EVALUATION.md:122-140,158-171` | Experiment is **matched-model, multi-slot, repeated where affordable**, and measures uncached input/cached input/list cost/allowance, not just wall time. Tool compaction, shared prefix and the C4 cache target the dossier prefill; the planner arm tests moving tool-call cost to a cheap model. |
| The old dossier path and pilot code were removed after cancellation; no live dossier tooling remains. | `tools/dossier_pilot.py`/`tools/dossier_cards.py` absent on `main`; only the V3 archive doc and P8-04 `db_tools` tests remain. | New builder lives in `newsroom/dossier.py` with tests; no resurrection of the retired Colab/harness code. |

What has changed since V3 (so the new experiment can rely on them): G1 deterministic
groundedness + T-13 quote/identity/record rules (`groundedness.py`, `tests/test_groundedness_expansion.py`);
E1 frozen scoreboard (`tools/eval_scoreboard.py`, 55 pinned baselines); C1 cache ledger and
`CheckerSession` reuse (`tools/cache_usage_report.py`); separate opinion desk (D53, default off,
takes never article evidence); Go-only routing; read-week/on-demand direction.

---

## 1. Scope

**In:**
- A deterministic, as-of-week, source-tagged evidence dossier builder for the standard article
  families (recap, feature, fantasy, local, awards/records) with an explicit coverage/missing
  contract and P8-04 labels preserved.
- Per-article-family slim tool sets (3–8 tools + search/follow-up), with the full 49/60-tool loop
  kept as fallback for exploratory types and as the control arm.
- Availability-specific prompt blocks and result compaction; a shared per-week deterministic
  tool-result cache (C4).
- An optional cheap planner/tool-caller + strong-writer split (Arm C) with a bounded, validated
  evidence pack.
- A paired, matched-model experiment after the model cast (M-5701), scored with E1 + fact gate +
  G1/T-13 + JR blind read, under an explicit Go-allowance budget cap.
- A report and an adopt/kill decision; integration is a separate U5 only if JR adopts.

**Out (non-goals):**
- No production default change, no `news_feed`/`llm_usage`/memory writes during the experiment,
  no paid API/Bedrock/Extra Usage, no new provider, no local article writer.
- No multi-agent writer committee/debate and no learned router; the planner/tool-caller is a
  single bounded retriever, not a committee.
- No change to editorial rules, personas, T-13 invented-texture rules, fact-gate rubric/model,
  or opinion-desk takeover of article evidence.
- No resurrection of the Colab/notebook path or the old V3 harness.
- No automatic model switch from the model cast (M-5701); the cast result is input only.

---

## 2. Design

### 2.1 Three modes and the rejected baseline

| Mode | Name | What runs | Purpose |
|---|---|---|---|
| A | `full` (control) | Today's ReAct writer: 49 tools (or 60 fantasy), no dossier, no compaction, no C4 cache, `max_remote_calls=50`. | Baseline that must not regress. |
| B | `dossier_slim` | Deterministic dossier in the writer's first prompt + slim 3–8-tool set (+ search/follow-up) + A2 compaction + C4 per-week cache, same single-writer ReAct loop. | Main candidate: adaptive research at much lower call/token cost. |
| C | `planner_writer` (optional) | Dossier → cheap planner/tool-caller issues bounded follow-up tool calls and freezes an evidence pack → strong writer composes from dossier + pack with 0–2 tools. | Tests whether tool-mechanics cost can be offloaded to a cheaper model without hurting voice/quality. |

**Rejected as the experiment arm:** the V3 **zero-tool fixed dossier** (no follow-up tools). It
was cancelled for coverage/leakage/cost reasons above; the plan keeps a no-tool wording variant
only inside Arm C's writer (`dossier_only` prompt mode with 0 tools) and for fixture tests, not as
a fourth live trial arm.

### 2.2 Dossier contract and deterministic builder (U0)

New module `newsroom/dossier.py`. Public interface:

```python
DOSSIER_SCHEMA_VERSION = "mu.evidence_dossier/v1"

def build_article_dossier(
    *,
    slot: str,
    brief: dict,
    season: int,
    week: int,
    article_type: str,
    agent_id: str | None = None,
    slot_target: dict | None = None,
    tool_runner=None,          # test seam; default runs newsroom.db_tools callables
    cache=None,                # newsroom.tool_loop.tool_cache.ToolResultCache
    max_chars: int | None = None,
) -> dict: ...
```

Behaviour:
- **Pure read-only prep, zero model calls.** It enters `article_run_context(season, week)`
  itself (idempotent) and calls existing `newsroom.db_tools` functions only; every result is
  deterministic for the same `(db snapshot, season, week, article_type, slot, brief, subject)`.
- **Compile from the frozen brief + slot subject.** Uses `brief`, `slot_target` and
  `article_type` config (`article_types.json` `data_queried`/`curatorial_autonomy`) to choose a
  template from `newsroom/config/dossier_templates.json`; no invented subject.
- **Schema** (`mu.evidence_dossier/v1`):

```json
{
  "schema_version": "mu.evidence_dossier/v1",
  "dossier_id": "<sha256 of canonical content without dossier_id>",
  "franchise": {"name": "...", "season": 2036, "week": 18},
  "publication_horizon": {"season": 2036, "week": 18, "offseason_event": null},
  "article_type": "MACRO_SLATE_RECAP",
  "slot": "Hero Slot",
  "agent_id": "BARNWELL",
  "subject": {"kind": "league|team|game|player|...", "team_id": null, "game_id": null, "note": "..."},
  "template": {"id": "recap", "version": "v1", "required_sections": ["..."]},
  "sections": [
    {
      "id": "weekly_slate",
      "title": "Week 17 results (as of publication)",
      "status": "available|missing|error|source_conflict|not_recorded",
      "source": {"tool": "get_weekly_slate", "args": {"week": 18, "season": 2036},
                 "cutoff_applied": true, "raw_sha256": "..."},
      "cards": [{"fact_id": "F-0001", "label": "...", "value": "...", "unit": "...",
                 "scope": "season|game|career", "league_rank": 3, "as_of": "through Week 17",
                 "source_field": "..."}],
      "labels": {"metric_labels": {}, "metric_scope": {}, "not_recorded": [],
                 "latest_only_fields": [], "ranked_by": {}},
      "original_sha256": "..." },
  ],
  "records": {"events": [], "source_conflicts": []},
  "injuries": [],
  "recent_articles": [],
  "press": {"available": false, "note": "no closed presser before publication week"},
  "missing": [{"section": "player_career", "reason": "no subject selected yet"}],
  "source_conflicts": [{"section": "record_book", "detail": "BOOK 27 vs recorded season line 29"}],
  "freshness": {"as_of_rule": "article_run_context hides week >= publication week",
                "latest_only_fields": ["season_stats", "team_seasons", "popularity", "ratings"]},
  "stats": {"sections": 6, "chars": 0, "estimated_tokens": 0, "tool_calls": 6,
            "cache_hits": 0, "compile_ms": 0, "omitted_rows": 0}
}
```

- **Statuses are explicit, never "complete" on error:** `available`, `missing` (tool returned no
  data / subject not chosen), `error` (tool raised; error text recorded, section marked
  `error`), `source_conflict` (P8-04 conflict carried with both values), `not_recorded` (a
  figure the source explicitly does not record, e.g. pressure/hurry splits). A tool exception
  never becomes evidence prose; required-section `error` blocks the run in preflight (§3.2).
- **P8-04 / labels preserved verbatim:** `source_conflict`, `ranked_by`, `metric_labels`,
  `metric_scope`, `not_recorded` from the tool payloads are copied into section `labels`; card
  values keep units/scope; no numeric OVR in writer-facing evidence (V3 v2 rule); no stale
  `BOOK` value promoted to "broken" or "shattered".
- **Cards are compact, source-indexed JSON or terse Markdown:** each card has a stable
  `fact_id` (`F-####`) and `source_field`; the rendered prompt form is tight (short label:
  value (unit, scope, rank, as_of)) so the dossier is smaller than the raw tool outputs it
  replaces. Target ≤ 20–30k characters (≈7–12k tokens) for standard families, vs the measured
  56.6k–205.6k chars real articles received (`fact_gate` evidence; median 97k).
- **No silent truncation:** any row cap or char cap writes `omissions: {"omitted_rows": n,
  "reason": "row cap", "expand_tool": "..."}` into the section and `stats.omitted_rows`.
  `max_chars` is a safety cap with an explicit marker; the default is no cut of required cards.
- **Missing data is evidence-shaped too:** a `missing` entry becomes a short explicit line in
  the prompt (`MISSING: player_career — no subject chosen; call <tool> or treat as unknown`), never
  a zero.
- **Coverage map:** every template section names the `db_tools` tool(s) it wraps and the
  fallback tool the writer may call if `missing`. A section is required or optional in
  `dossier_templates.json`; preflight checks required sections are `available` or explicitly
  `missing` (for untargeted types where subject selection is the writer's job, `missing` is
  allowed and labelled; `error` always blocks).
- **Performance:** compile target ≤ 500 ms for standard families (V3 dry compile was 165 ms for
  6 helpers on 2036 W12); `stats.compile_ms` recorded and included in experiment wall time.

`newsroom/config/dossier_templates.json` shape:

```json
{
  "version": "v1",
  "families": {
    "recap": {
      "article_types": ["MACRO_SLATE_RECAP", "SUPER_BOWL_GAME_RECAP"],
      "required_sections": ["weekly_slate", "game_box_score", "standings", "team_efficiency", "record_book"],
      "optional_sections": ["record_events", "league_transactions", "coach_profile", "recent_articles"],
      "section_tools": {"weekly_slate": "get_weekly_slate", "game_box_score": "get_game_box_score", "...": "..."},
      "slim_tools_file": "slim_tool_sets.json"
    },
    "feature": {"article_types": ["PLAYER_DEEP_PROFILE", "FRANCHISE_STATE_OF_THE_UNION", "SEASON_PROGRESS_AUDIT", "PLAYER_PROGRESS_REPORT", "..."], "...": "..."},
    "fantasy": {"article_types": ["FANTASY_*"], "...": "..."},
    "local": {"article_types": ["LOCAL_MATCHUP_PRIMER", "LOCAL_POSTGAME_REPORT_CARD", "LOCAL_PLAYER_SPOTLIGHT", "LOCAL_SEASON_PROGRESS_REPORT"], "...": "..."},
    "awards_records": {"article_types": ["AWARDS_TRACKER", "HISTORIC_RECORD_BREAK", "OFFICIAL_AP_ALL_PRO_ROSTER", "FREE_AGENCY_SIGNING_GRADES", "NFL_DRAFT_CLASS_RECAP"], "...": "..."},
    "exploratory": {"article_types": ["NATIONAL_OPINION_COLUMN", "POWER_RANKINGS", "PLAYOFF_PREDICTOR", "SUPER_BOWL_ROUNDTABLE_CONSENSUS", "..."], "full_loop_fallback": true, "sections": ["brief_context", "standings", "weekly_slate", "league_transactions"]}
  }
}
```

Template details per family (each ≤ 8 sections to keep the packet compact):
- **recap**: weekly slate / prior-week results, box score(s) with game script/play-by-play,
  standings, team efficiency/advanced analytics, player season stat lines, record book/record
  events, transactions, subject coach if targeted.
- **feature**: subject team/player context (5-year arc, career, splits), season stats, team
  context/history, contract/cap (only when relevant), coach profile, draft/GM record for
  franchise audits, recent articles/memory, standings.
- **fantasy**: `get_fantasy_rankings`, `get_fantasy_player_profile`, `get_fantasy_usage`,
  `get_fantasy_defense_vs_position`, matchup/opponent context, `get_player_scheme_splits`,
  injury report, week results.
- **local**: team context/schedule, injuries, transactions/trades/rumors, press conference,
  matchup edges, efficiency, depth chart, defensive/special-teams leaders.
- **awards_records**: record book/candidate leaders, award race, rankings/leaderboards,
  player stat lines/context, standings, stored ballot facts (when present).
- **exploratory**: a small common dossier (slate, standings, transactions, record book) and the
  **full 49/60-tool loop** kept available; no slim restriction on the writer.

### 2.3 Slim per-type tool exposure (U1, C3)

`newsroom/config/slim_tool_sets.json`:

```json
{
  "version": "v1",
  "default_followup_tools": ["search_league_memory", "get_team_articles", "get_player_articles"],
  "families": {
    "recap": {"tools": ["get_game_box_score", "get_weekly_slate", "get_team_efficiency_profile",
                        "get_advanced_game_analytics", "get_team_season_schedule", "get_season_standings",
                        "get_player_season_stats", "get_record_book"], "max_tools": 8},
    "feature": {"tools": ["get_player_context", "get_player_career", "get_player_season_stats",
                          "get_team_context", "get_team_history", "get_coach_profile",
                          "get_team_efficiency_profile", "get_player_contract"], "max_tools": 8},
    "fantasy": {"tools": ["get_fantasy_rankings", "get_fantasy_player_profile", "get_fantasy_usage",
                          "get_fantasy_defense_vs_position", "get_player_scheme_splits",
                          "get_team_injury_report", "get_fantasy_week_results"], "max_tools": 8},
    "local": {"tools": ["get_team_context", "get_team_season_schedule", "get_team_injury_report",
                        "get_matchup_edges", "get_team_efficiency_profile", "get_coach_profile",
                        "get_league_transactions", "get_press_conference"], "max_tools": 8},
    "awards_records": {"tools": ["get_record_book", "get_award_race", "get_player_season_stats",
                                 "get_player_context", "get_team_context", "get_season_standings",
                                 "get_defense_special_teams_leaders", "get_league_transactions"], "max_tools": 8}
  },
  "exploratory_behavior": "full_loop",
  "per_type_overrides": {}
}
```

- `SwarmDispatcher.tools_for(article_type=None, mode="full")`: when `mode="slim"` returns the
  family tools + `default_followup_tools` (all validated to exist in `self.tools`/`FANTASY_TOOLS`;
  a missing/unknown name is a configuration error at import/test time). Tool order is
  deterministic (config order) so prompt prefixes are byte-stable. `exploratory` returns the full
  list.
- Every `article_types.json` directive-named tool for a type must be in that type's slim set or
  override, asserted by a unit test (`tests/test_slim_tool_loop.py` scans directives for
  `get_*`/`check_trade_package`/`search_league_memory` names); if a directive names more than 8,
  the type gets the full loop (fallback) rather than an incomplete slim set.
- The prompt's `AVAILABLE DATABASE REAC/TOOLS:` block and the national/beat research directives
  are rendered from the **same actual list** (`evidence_prompt.py`); `mode="slim"` instructions
  say "these N tools are available; the dossier already contains …; call search/follow-up only
  for gaps"; `mode="dossier_only"` says "no tools are available; use the dossier only; if a fact
  is missing, do not invent it"; `mode="full"` reproduces today's text byte-for-byte.
- Full loop stays available for exploratory pieces and as a per-run fallback if a run fails
  preflight.

### 2.4 Evidence compaction (U1, A2)

New `newsroom/tool_loop/compaction.py`:

```python
DEFAULT_TOOL_BUDGET_CHARS = 8_000
TOOL_BUDGETS = {...}  # optional per-tool overrides in config, e.g. verbose box scores/leaderboards

def compact_tool_result(tool_name: str, result: str, *, budget_chars: int | None = None) -> tuple[str, dict]:
    """Returns (text_for_model, meta). Never silently drops text: if len(result) > budget,
    keep a head + tail (or structured row cap for JSON/table tools), append
    TRUNCATION_MARKER naming omitted chars and the tool/args to call for more; meta records
    original_chars, sent_chars, omitted_chars, marker."""
```

- Used only in modes `dossier_slim` / `planner_writer`; control (`full`) keeps today's
  full-result behavior so the comparison isolates the hybrid.
- The **same compacted text** is passed to the writer and appended to `evidence_blocks` for the
  fact gate, with the omission marker visible to both. The raw full result may be stored in the
  git-ignored run trace only for audit (not sent to writer/gate); never used to claim a fact the
  writer could not see (gate treats absence as `UNSUPPORTED`, not `CONTRADICTED`).
- Budgets are logged per call in the capture (`tool_calls[].chars_before/after/omitted`) and
  reported by E1; a v1 default of 8,000 chars per result with per-tool overrides is tuned on the
  offline fixture, not on the held-out blind read.

### 2.5 Shared per-week deterministic tool-result cache (U1, C4)

New `newsroom/tool_loop/tool_cache.py`:

```python
class ToolResultCache:
    def __init__(self, db_fingerprint: str | None = None): ...
    def key(self, tool_name: str, kwargs: dict) -> str:
        # sha256(canonical_json({tool, args (sorted), season, week, offseason_event, db_fingerprint}))
    def get_or_call(self, tool_name: str, fn: Callable, *args, **kwargs) -> str: ...
    def stats(self) -> dict:  # hits, misses, calls, chars_saved
    def dump(self, path: str) -> None: ...
    @classmethod
    def load(cls, path: str) -> "ToolResultCache": ...
```

- Key includes the current `run_context` `(season, week, offseason_event)` so results never leak
  across weeks; in-process only for production/experiment, optional JSON dump/load for offline
  replay and deterministic tests. Cache stores raw result strings and errors; callers apply
  compaction after retrieval. All current tools are read-only, so caching is safe within one week;
  a tool that ever writes must be refused by the cache (`allowed_tools` allow-list of current
  read-only tool names).
- Dossier builder, writer tool wrapper (in hybrid modes), and planner all share one cache per
  weekly run/experiment cell, so articles in the same week reuse the same DB reads and see
  identical evidence. Cache hits/misses are recorded in `stats` and the capture manifest; the
  control arm does not use this cache (its cost includes its own repeated calls).
- Cache key includes `db_fingerprint` (recorded snapshot name/hash in the experiment manifest) so
  a replay from a different snapshot cannot silently reuse results.

### 2.6 Optional planner/tool-caller vs strong writer split (U2, Arm C)

New `newsroom/tool_loop/planner.py`:

```python
EVIDENCE_PACK_SCHEMA_VERSION = "mu.evidence_pack/v1"

def build_evidence_pack(
    *,
    dossier: dict,
    task_instruction: str,
    season: int,
    week: int,
    planner_model: str,
    tool_names: list[str],
    cache: ToolResultCache | None = None,
    max_calls: int = 8,
    max_steps: int = 4,
    max_chars: int = 60_000,
    client=None,              # Go client injected for tests
) -> dict: ...
```

- Planner is a cheap/fast Go model (`DOSSIER_PLANNER_MODEL`, parameterized; candidates from
  `MODEL_OPTIONS_DEC2026.md`: `deepseek-v4.1-flash` for structure/tool-calling at low cost
  off-peak, `glm-5.3-flash` as control, `hy4-flash`/Muse Ember if listed and approved; final
  choice is a JR decision Q5). It receives a **compact dossier outline** (section ids/status/summary
  cards and missing list), the slim tool schemas, and the article assignment; it is told to call
  only tools that fill explicit `missing`/gap entries, with a hard call cap and allowed-tool
  allow-list.
- Runs through `run_openai_tool_loop` (or the Go AFC loop through the same `go_transport`
  metering) with `max_steps=4`, `max_calls=8`, validated JSON arguments (reject unknown args/tools),
  results compacted and cached; errors recorded, never raised into the writer.
- Produces a frozen `mu.evidence_pack/v1`:

```json
{
  "schema_version": "mu.evidence_pack/v1",
  "base_dossier_id": "...",
  "pack_id": "<sha256 of canonical pack without pack_id>",
  "planner_model": "...",
  "calls": [{"tool": "...", "args": {...}, "status": "ok|error", "chars": 0, "text": "..."}],
  "sections_added": ["..."],
  "missing": [{"fact": "...", "why": "..."}],
  "stats": {"calls": 3, "steps": 2, "planner_input_tokens": 0, "planner_output_tokens": 0,
            "planner_list_cost_usd": 0.0, "planner_ms": 0, "cache_hits": 0},
  "sterile": true
}
```

- **Strong writer** runs in `planner_writer` mode with dossier + pack in the first prompt and
  **0–2 tools** (default 0; a `follow_up_tools=2` variant can be tested if JR wants; record which
  was run). Writer model is the cast-selected writer (`WRITER_MODEL`); planner and writer never
  share a chat; the planner never writes article prose and never sees the persona voice block
  (only assignment + dossier outline + tool schemas), so its output cannot contaminate voice.
- **Failure/fallback:** planner invalid JSON/unknown tool/error → pack records the failure; if
  planner makes 0 valid calls or fails to return within the cap, the writer still gets the
  dossier and (by default) the slim 2-tool fallback rather than failing the article; the run is
  marked `planner_failed` and counted in yield/cost. If planner cost per cell exceeds the
  measured writer saving (checked after Stage 1 smoke), Arm C is dropped or simplified.
- Planner and writer token/cost/time are reported separately and combined in Arm C metrics.

### 2.7 Prompt/context assembly and caching (U1)

- Update `SwarmDispatcher._execute_agent` signature with `evidence_mode: str | None = None`
  (default from `MU_WRITER_EVIDENCE_MODE`, default `"full"` so existing callers are byte-identical)
  and optional `client`/`capture` retained. Modes:
  - `full`: today's behavior exactly (49/60 tools, no dossier, no compaction, no cache, current
    prompt text; regression test asserts identical prompts/tool list).
  - `dossier_slim`: build/load dossier for `(slot, brief, season, week, article_type)` inside the
    `article_run_context`; compile prompt with dossier block + slim tools + slim research
    directives; wrap tools with C4 cache + A2 compaction; `maximum_remote_calls` stays 50.
  - `planner_writer`: build dossier, call `planner.build_evidence_pack`, compile prompt with
    dossier + pack + `dossier_only`/`writer_tools` directive; expose 0–2 tools; no planner
    output outside the evidence block.
- **Prompt ordering (cache-friendly):** stable blocks first (persona/identity/memory/staff/tools
  as today) → `WEEK CONTEXT` → user task: `ASSIGNMENT BRIEF` → `EVIDENCE DOSSIER` (canonical
  deterministic rendering with `dossier_id`) → optional `PLANNER EVIDENCE PACK` (`pack_id`) →
  `TASK` + availability-specific research directives + article-type directives/curatorial/structure.
  The dossier block sits before volatile instructions; no timestamps/random IDs at the top of the
  prefix; one chat per article; validation and fact-gate rewrites append to the same chat.
- `evidence_prompt.py` owns:
  `render_dossier_block(dossier: dict, *, max_chars: int | None = None) -> str`,
  `render_pack_block(pack: dict) -> str`,
  `research_directives_for(mode: str, tool_names: list[str], article_type: str | None, directives_cfg: dict) -> str`,
  `assert_no_unavailable_tool_mentions(prompt: str, allowed_tool_names: list[str]) -> list[str]`.
  The assert is used in tests for every family and in the experiment preflight; it fails a run
  rather than sending a prompt that names a tool the writer cannot call.
- **Fact-gate input:** because dossier/pack live inside `task_instruction`, `_apply_fact_gate`
  receives them plus tool blocks automatically; the gate's existing evidence window/markers and
  `CheckerSession` are unchanged. No new evidence plumbing, no silent cuts.

### 2.8 Grounding/eval hooks (E1/G1/T-13/fact gate)

- No change to `newsroom/fact_gate.py`, `newsroom/groundedness.py`, or P8-04 `db_tools.py` logic
  in U0–U3. The dossier compiler carries their labels/conflicts through.
- **Quote ledger (D54, S18):** the dossier gains an optional `quotes` section (ledger/transcript
  entries with source ids, `voiced_safe` from ledger source) and the slim/full tool set keeps the
  ledger's read-only quote tool once `quote-ledger-build` (M-5719) fixes its name and lands.
  `evidence_prompt.py` renders ledger quotes as the only citable named speech; both arms run the
  same ledger flag. If M-5719 lands before U4, pin its commit, include it in the freeze manifest
  and the E1/G1 `quote_provenance` scoring; if not, both arms stay on the current T-13 gate and
  the report says so. Never invent named quotes in dossier cards.
- The experiment runner uses `tools/article_factcheck.py`'s rubric/parser/guard (or a shared
  helper calling `fact_gate.judge`) offline on each arm's output against **that arm's** evidence
  (`task_instruction` + final sent tool results), same checker model (`deepseek-v4.1-flash`),
  same `MAX_CLAIMS`, no rewrite; it also runs `newsroom.groundedness.analyze` (T-13/G1) and
  `tools/eval_scoreboard.py` (structure, tokens/cache/latency/cost, blind read).
- A3 light evidence linking: dossier cards carry `fact_id`; the writer is asked (in the dossier
  heading only) to cite facts naturally, not to emit a machine-readable claim block (avoid
  output-format burden noted in frontier §3.2 A3). Future work may add a claim-to-`fact_id`
  crosswalk; not required for this experiment.

### 2.9 Feature flags and integration seam

- Env/route flags: `MU_WRITER_EVIDENCE_MODE=full|dossier_slim|planner_writer` (default `full`);
  `DOSSIER_PLANNER_MODEL` (default set with Q5); `NEWSROOM_MODEL` remains the writer;
  `MU_EVIDENCE_DOSSIER_ENABLED`/`MU_DOSSIER_CACHE=1` only inside hybrid modes. No production path
  changes unless the flag is set; `full` is byte-identical (test).
- Experiment capture never writes `news_feed`, agent memory, or `llm_usage`; Go calls still meter
  into `data/usage/go_allowance.jsonl` at the transport level (as `article_model_compare.py` does),
  with run artifacts under `verify_output/dossier_experiment/<run>/` (git-ignored).
- If adopted later (U5): optional migration adding `news_feed.evidence_mode`,
  `news_feed.dossier_id`, `news_feed.evidence_pack_id` (additive, nullable) and the
  `fact_gate` payload recording `evidence_mode`/`dossier_id`; production default remains `full`
  until a live fixed-week shadow check matches the experiment.

---

## 3. Experiment design (run after `model-cast-blind-test` M-5701)

### 3.1 Preconditions and cast coupling

1. `docs/in_progress/MODEL_CAST_BLIND_TEST_2026-12-17.md` is committed (it landed `52781d12`
   with four Go candidates and the anonymous blind packet) and **JR has read the blind packet
   and selected or accepted the cast's writer model**. The report alone is not the selection:
   the experiment plan is written assuming the cast selects the writer, and **writer model is
   parameterized** as `WRITER_MODEL` (read from JR's decision; if JR has not named one, use the
   production control `glm-5.3-flash` and record that in the manifest). Same `WRITER_MODEL` for
   all arms. Note the cast's shared archive limits (`madden_2036` has no agent-memory block and
   missing `p.rookie_season` breaks several player tools); §3.2 preflight handles them.
2. Planner model for Arm C is parameterized as `PLANNER_MODEL` (Q5) and must be a currently
   listed Go model; verify `/inference/go/v1/models`/route like the cast does before Stage 1.
3. JR approves the plan, slots/weeks and Go budget cap (§11 Q1–Q7); no paid API/Bedrock/Extra
   Usage; no production DB/save/PC writes.
4. E1/C1/G1 spikes are landed (awaiting audit as of 2026-12-17); if audit fixes change their
   behavior before U4, re-run the offline preflight and pin the new commit in the manifest.

### 3.2 Snapshot, freeze and leakage discipline

- **Archive:** read-only `madden_2036` (same archive as `article_model_compare.py` default; every
  connection sets `default_transaction_read_only=on` via `tools.llm_compare.use_database_read_only`).
  No scratch restore required for a read-only run, but the manifest records DB name, server
  identity, table row-count checksums for games/articles/teams/players/records and the git
  commit; if JR prefers a disposable `mu_scratch_dossier_eval_*` copy, the runner accepts `--db`
  DSN and verifies read-only. **Known archive limits (cast report §1/§4):** `nfl_mirror_picks.pick_type`
  is missing (no agent-memory block) and `p.rookie_season` is missing, so
  `get_player_season_stats`, `get_player_context`, `get_award_race` and
  `get_defense_special_teams_leaders` return `Error: column p.rookie_season does not exist`.
  Every arm sees the same environment, but the dossier preflight must not convert a tool error
  into empty evidence: record the error per section and block a cell whose required section
  depends on a broken tool. Options for JR (Q11): (a) pick slots/families whose required sections
  and slim tools do not use the four broken tools (box scores, standings, record book,
  career/team/coach tools work per the cast); or (b) approve a disposable read-only scratch clone
  restored from the archive with the missing columns added as a fixture (no production DB
  change), with the snapshot hash recorded in the manifest. Both arms in a cell must use the
  same option and snapshot.
- **Freeze manifest** (`manifest.json`): commit SHA, prompt builder/dossier schema/pack schema
  version, `dossier_templates.json` + `slim_tool_sets.json` SHA-256, `WRITER_MODEL`,
  `PLANNER_MODEL`, `FACT_GATE_MODEL`, temperature 0.7, max output tokens, thinking/effort, retry
  policy, Go session prefix, season/week, slots, article types, agent ids, brief SHA-256,
  dossier SHA-256 per cell, model list/route check, allowance snapshot before/after each cell.
- **Exact prompts/evidence:** compile the brief + assignment + slot target once per slot
  (`prompts_frozen.json`) from production commissioning (`SwarmDispatcher.commission_weekly_editorial_slate`
  / `build_weekly_assignment_brief`), then reuse the same frozen brief for every arm; only the
  mode-specific tool/dossier/pack block differs, and that diff is recorded. Archive `agent_id`
  and persona/memory are the real ones for that week (no synthetic `beat_car`/invented memory;
  V3 lesson).
- **No future/today leakage:** every compile, dossier build, tool call and planner call runs
  inside `article_run_context(season, week)`; preflight calls a `leakage_test` that invokes the
  relevant tools and asserts no game with `week >= publication week`, no article from the
  publication week onward, and no later-season row appears; it also checks `latest_only_fields`
  are listed in `freshness` and labelled identically in every arm. A failed leakage test blocks
  the run (no calls spent).
- **Block on unreadable/missing evidence:** before any model call per cell, the runner builds
  the dossier offline and verifies: `dossier_id` determinism (build twice → same hash), every
  required section is `available` or explicitly allowed `missing` (never `error`), no
  `source_conflict` is silently resolved, all named tools exist, prompt availability assertions
  pass, and no forbidden/unavailable tool is mentioned. Any failure prints
  `BLOCKED: <cell> <reason>` and spends no Go allowance; the cell is reported blocked, not run.
  A cell whose archive data is unreadable/incomplete (e.g. missing week rows) is dropped from
  the paired set and recorded; the experiment does not fill gaps by invention.

### 3.3 Arms and matched controls

| Arm | Mode | Writer | Planner | Tools exposed | C4 cache | Compaction | Fact gate |
|---|---|---|---|---|---|---|---|
| A | `full` | `WRITER_MODEL` | none | 49 (60 fantasy) | no | no | same offline gate + G1/T-13 |
| B | `dossier_slim` | `WRITER_MODEL` | none | family slim (3–8 + search/follow-up; exploratory = full) | yes | yes (8k/result default) | same |
| C (optional) | `planner_writer` | `WRITER_MODEL` | `PLANNER_MODEL` (bounded 4 steps / 8 calls) | writer 0 (or 2 follow-up) | yes | yes | same |

Matched settings: same writer model, temperature 0.7, max output tokens, retry policy, one chat
per article, same frozen brief/persona/memory/system prompt except the mode-specific
availability/dossier block (which is captured and hashed); same `article_run_context`; same
checker model/rules for offline fact-check and same `groundedness.analyze`; same output save
format. No validation-rewrite differences: all arms run the same `_execute_agent` validation
rewrites if any are triggered by their article type (Power Rankings/All-Pro/etc.); record
rewrites. For C, planner calls/cost/time are counted in the arm's totals and reported separately.
Caching note: A has no C4 tool cache (today's behavior); B/C have C4; record cache hits/misses
and optionally add a diagnostic A+cache cell later to separate cache vs dossier effects (not a
required arm).

### 3.4 Sample size and slots

Primary week: **2036 Week 18** (has the existing six-slot baseline, 18-article week, and E1
known baselines). Optional held-out second week: **2036 Week 12** (midseason, different data
shape; also a V3 reference week) for generalization only after Stage 1 passes.

| Slot (example) | Family | Why |
|---|---|---|
| `Hero Slot` (`MACRO_SLATE_RECAP`, or `SUPER_BOWL_GAME_RECAP` if week 24) | recap | Standard national recap, highest visibility; 2036 W18 baseline exists. |
| Feature slot, e.g. Slot 3/4 (`PLAYER_DEEP_PROFILE` or `FRANCHISE_STATE_OF_THE_UNION`) | feature | Long-form analysis; checks dossier coverage of career/context/cap/coach. |
| `Fantasy 1` (`FANTASY_START_SIT` or another FANTASY_* slot) | fantasy | Slim fantasy tool set; fantasy tools + base stats/splits. |
| Exploratory: e.g. `Slot 1` (`SLATE_LOOKAHEAD_PREDICTIONS`) or a `NATIONAL_OPINION_COLUMN`/`POWER_RANKINGS` slot | exploratory | Tests the full-loop fallback and whether a small common dossier still helps; one exploratory only. |

Stages:
- **Stage 0 (offline, no model calls):** U0–U3 unit tests + dry compile all 4 slots; report
  dossier chars/estimated tokens/sections/missing/compile ms and leakage/availability tests.
- **Stage 1 (pilot, minimum paired set):** 4 slots × 3 arms = **12 articles** (if Arm C offline
  feasibility fails or JR defers it: 4 × 2 = 8 articles; if JR approves only 1 repeat no extra).
  Run arms interleaved per slot (A, B, C order rotated) to spread any time-based cache/drift.
- **Stage 2 (only if Stage 1 passes the quality/grounding gates and efficiency threshold):**
  add one repeat per cell (**+12 runs**) or, if budget allows, the held-out Week 12 slots
  (**+12 runs**); total cap **36 article runs**, no more without a new JR approval.
- Budget/time estimate: using the conservative production planning shape ($0.37/article high
  case, `MODEL_OPTIONS_DEC2026.md` §2) plus ~$0.02/article fact gate, Stage 1 (12 writer runs)
  ≈ **$4.70 list equivalent**; planner Arm C adds ~$0.005–0.03/article depending on model;
  diagnostic fact-check calls ~1–2 per article (~$0.01–0.02 each); Stage 2 total stays under
  **~$15–20 list equivalent**. Actual archive compare runs were ~$0.05/article, and the M-5701
  cast (one Hero slot × 4 models) spent **writer list $0.4686 / allowance $0.1568** plus
  fact-check list $0.0615 / allowance $0.0369, so Stage 1 should land well under the cap; the
  cap below leaves headroom for expensive models/planner.

### 3.5 Procedure (U4)

1. Offline preflight (`python3 -m tools.dossier_loop_experiment --season 2036 --week 18 --slots ... --dry-run --db ...`)
   using the read-only DSN; writes `verify_output/dossier_experiment/<run>/preflight.json`,
   `prompts_frozen.json`, `dossiers/<slot>.json`, `leakage_test.json`; exits non-zero if blocked.
2. Check Go headroom with `python3 -m tools.go_usage --json` (and record before/after); abort if
   any cap in §3.6 would be crossed.
3. Run Stage 1 live (`--live --arms full,dossier_slim[,planner_writer] --budget-usd <remaining per cap>`);
   each cell calls the production prompt compiler + `_execute_agent` capture path (no DB writes);
   writes `results.jsonl`, `prompts.json`, `dossiers/`, `packs/` (if C), `manifest.json`,
   `tool_traces/*.json`, `usage.jsonl` per arm. Failures retain cost and stay in the yield
   denominator; alternate arm order; no retried silent replacement (record retries).
4. Run offline fact check + G1/T-13 + E1:
   `python3 -m tools.article_factcheck --dir <run> --model deepseek-v4.1-flash` (or simulated
   per-arm evidence veracity), then `python3 -m tools.eval_scoreboard --articles <run> ...`
   (with blind read once JR fills it) writing `scoreboard.json/.md`.
5. Build the **blind packet**: anonymous labels (A–C per slot, shuffled with a seeded order
   recorded only in `answer_key.json`), one file `blind_read.md` / PDF with model names removed,
   plus `scoring_sheet.md` (dimensions: voice/persona fidelity, instruction/structure compliance,
   depth/analysis, factual grounding, slop/cliché, overall preference; 1–5 scores and rank/Borda
   with ties allowed); `answer_key.json` separate. JR reads ONLY `blind_read.md` + sheet.
6. Write `docs/in_progress/EVIDENCE_DOSSIER_SLIM_TOOL_LOOP_EXPERIMENT.md` report: setup, model
   ids, manifests/hashes, metrics table per arm/slot, E1/fact-check/G1 results, JR blind read,
   failures/blocks, budget ledger, decision recommendation; commit with `tools.commit_paths`
   (trailer `Model: deepseek-v4.1-flash`), NOTICE `orchestrator-19` + `jr`, HANDOFF audit.
7. Stage 2 only after JR sees Stage 1 and approves (budget/quality gates §4).

### 3.6 Budget, allowance cap and stop conditions

- **No paid API, no Bedrock, no Console Extra Usage, no new provider/account.** Only OpenCode Go
  with `OPENCODE_GO_API_KEY`; local Ollama not used for writer/planner.
- **Hard caps (proposed, JR approves):** Stage 1 ≤ **$12 list-cost/allowance equivalent**;
  whole experiment (Stage 1 + optional Stage 2 + fact checks + planner) ≤ **$25 list-cost
  equivalent**, and never consume more than **25% of a model's monthly Go limit** or cross
  **25% of the 5-hour window / 50% of the weekly window** (checked via `tools/go_usage --json`
  before each cell; the existing `allowance_guard` 50%/25% is a floor, this plan tightens it for
  the experiment). If a cap is hit mid-cell, stop before the next cell; retain costs; report
  incomplete cells honestly.
- **Stop conditions:** leakage/preflight failure (0 calls); any arm's provider/route error on a
  cell (record, continue only if the other arms of that cell can still be paired fairly; a
  missing arm renders the cell unpaired); Go allowance window refusal; dossier build error on a
  required section; planner failure rate ≥ 50% in Stage 1 (drop Arm C); any cap reached.
- Costs come from the Go transport usage rows (`usage_calls`: input/cached/output/thinking,
  `list_cost_usd`/`allowance_usd` when reported, per-tool pricing fallback per
  `article_model_compare.py` price table updated only with a common price source for the cast
  winner); never reported as "$0 cash" — pay Go allowance fractions honestly.

---

## 4. Metrics, acceptance and kill criteria

### 4.1 Metrics (per arm, per slot, and totals)

| Metric | Source | Notes |
|---|---|---|
| Tool calls / article, per-tool counts, invalid/error calls | `capture["tool_calls"]`; planner `calls`/`steps` for C | C reports writer + planner, and separately |
| Wall time: compile, dossier, planner, writer, fact check, total | runner timers; `usage_calls[].latency_s` | Include dossier compile in B/C total; report compile separately |
| Uncached input, cached input, cached share, cache-write tokens (if reported), output+thinking | `usage_calls` from Go transport | Report per article, mean/median/p50/p95; cache-write "n/a" when unreported, never fake 0 |
| List cost and Go allowance per article, per accepted article, total; allowance windows | usage rows + `go_allowance.jsonl` | Failed runs keep cost in denominator |
| Fact gate: claims, SUPPORTED, CONTRADICTED (count and rate), UNSUPPORTED, guarded, truncated | offline `article_factcheck`/shared `fact_gate.judge` | Same checker rubric/model/evidence rules for all arms; no rewrite |
| T-13/G1 deterministic: issues total and by check (`quote_provenance`, `identity`, `record`, `games`, `stat_lines`, `standings`, `awards`, `injuries`, `transactions`), quote provenance/voiced-safe | `groundedness.analyze` | Zero-increase gate |
| Structure: E1 `check_article_structure`, DB-backed article validators (Power Rankings etc.) | `tools/eval_scoreboard.py` / `_structured_article_errors` | Same as production |
| Evidence coverage: required sections available/missing/error/source_conflict, omitted chars, dossier chars/tokens, evidence chars sent, cache hits/misses | dossier `stats`, capture | Blocks and flags thin evidence |
| Yield: completed structurally-valid / gate-clean outputs over attempts; failures/blocks/truncations; retry/rewrite counts | runner manifest | All failures in denominator |
| Blind read: per-dimension 1–5, Borda points, firsts/lasts, overall preference, per-slot ranks (ties allowed), JR notes | JR sheet; E1 blind-read JSON | Human is authority; no LLM judge |

### 4.2 Acceptance thresholds (proposal for JR approval)

After Stage 1 (and Stage 2 if run), **B must meet all three gate families to be adopted**;
C is adopted only if it beats or ties B on efficiency while meeting the same quality/grounding
gates; otherwise B stands (or the idea is killed). Exact numbers are Q7 for JR; recommended:

1. **Quality (blind read):**
   - B median **overall** ≥ A median overall (ties count as equal; no worse).
   - No scored dimension median lower than A by **more than 0.5** (1–5 scale), and no slot in
     which B is ranked below A by JR as a serious unexplained regression (defined as JR's
     overall preference for A with a 2+ point dimension gap, noted in the report).
   - Borda total ≥ A (ties/equal points allowed); a tie with meaningful cost savings passes.
2. **Grounding / factual (hard gates, zero regressions):**
   - Total CONTRADICTED claims across paired slots in B ≤ A; no article with a new
     CONTRADICTED class absent from A's paired article; SUPPORTED share ≥ A − **2 percentage
     points**; UNSUPPORTED may rise only where dossier/compaction explicitly omitted data
     (recorded in report).
   - Deterministic T-13/G1 issue count ≤ A; zero new issues in any check class; all P8-04
     conflict/label rules respected (no "broke" from a `source_conflict`, no mislabelled metric).
   - Structure pass rate ≥ A and ≥ 90% (A is 6/6 on the 2026-11-12 GLM baseline); all DB-backed
     validators for the slot pass.
   - Yield ≥ A (completed publishable outputs divided by attempted cells; blocked/failed cells
     counted).
3. **Efficiency (meaningful reduction, include dossier/planner/gate time as applicable):**
   - ≥ **50% fewer writer tool calls** per article (A → B; C reports combined vs A).
   - ≥ **30% lower uncached input tokens** per article.
   - ≥ **25% lower list cost / Go allowance per accepted article** (include planner cost for C;
     report writer-only too).
   - ≥ **25% lower wall time** per accepted article (A mean → B mean; C includes planner;
     excluding human review).
   - At least 3 of these 4 efficiency targets met, and **none worse than A**; if only calls
     drop but tokens/cost/time do not, result is "partial, no switch" and feed back to U0/U1
     tuning.
4. **Adoption decision:** B (or C) may be adopted only after Stage 1 (and Stage 2 if required by
   JR) meets all gates, JR accepts the blind read, and U5 integration is separately approved.
   Until then production stays `MU_WRITER_EVIDENCE_MODE=full`.

### 4.3 Kill criteria

Stop and do not adopt if any of:
- Blind read shows lower median overall quality than A, or ≥ 1 serious slot regression, or
  persona/voice/structure scores drop by > 0.5 median on any dimension.
- Any increase in CONTRADICTED rate/count or T-13/G1 issues vs A, any leakage of future/today
  facts, any unlabelled missing-section inference, or any structural validator regression.
- Dossier preflight fails on required sections in ≥ 1 of the frozen cells and cannot be fixed
  before the run (blocked, no calls), or evidence coverage in B is materially below A's cited
  evidence without a documented fallback.
- Efficiency: B fails to reach ≥ 50% call reduction **and** ≥ 30% uncached-token reduction, or
  total list cost per accepted article is not lower than A; or dossier compile/wall time makes
  total slower than A.
- Arm C: planner produces unusable packs in ≥ half of cells, or planner+writer cost/time is not
  better than B, or quality drops vs B.
- Budget/allowance cap would be crossed, Go route fails, or the snapshot/manifest cannot be
  frozen or verified read-only.
- Any cross-model/extra provider/paid-API use (hard stop, not a gray area).

### 4.4 Outcomes

- **Adopt B** (or C if clearly better): U5 feature flag default off → shadow fixed-week check
  → JR turns on, with report + spec update.
- **Partial**: keep ReAct; record which mechanism helped (e.g. cache/compaction only) and
  consider a narrower follow-up (e.g. A2/C4 only, or slim tools without dossier).
- **Kill**: document findings in the plan/report and leave production `full`; no follow-up work
  without a new plan.

---

## 5. Tests (synthetic, no live DB, no model calls)

- `tests/test_evidence_dossier.py` → dossier schema/version fields and `dossier_id`
  determinism; template selection for each family; required/optional/missing/error statuses;
  P8-04 labels/conflicts carried verbatim (`source_conflict` never resolved to broken;
  per-game label not a rate; `ranked_by` kept); latest-only fields labelled; cutoff via
  `article_run_context` hides publication-week rows (fake cursor or monkeypatched tool);
  omissions recorded; no numeric OVR in writer-facing cards; error in required section blocks
  preflight; compile deterministic over fake tool runner; `dossier_templates.json` covers all
  non-exploratory article types and every template section names a real `db_tools` callable.
- `tests/test_slim_tool_loop.py` → `tools_for(mode="slim")` returns family tools + follow-up
  and never unknown names; deterministic order; exploratory returns full list; every directive-
  named tool in `article_types.json` is present or the type falls back to full; `full` prompt
  and tool list byte-identical to pre-change snapshot; `dossier_slim`/`planner_writer` prompt
  names no unavailable tool (`assert_no_unavailable_tool_mentions`); dossier block precedes TASK;
  compaction head/tail + explicit marker, same text to writer/evidence, omission meta recorded;
  C4 cache key includes season/week/offseason/db fingerprint, returns cached result, refuses
  cross-week reuse, refuses non-read-only tool names, dump/load round trip; `_execute_agent`
  in `full` mode performs no dossier/cache/compaction; capture mode writes no DB and records
  mode/dossier_id/stats.
- `tests/test_planner_arm.py` → planner receives only dossier outline + allowed tool schemas and
  not persona prose; validates JSON/tool allow-list, rejects unknown args/tools, enforces
  `max_calls`/`max_steps`, compacts and caches results, returns `mu.evidence_pack/v1` with
  deterministic `pack_id`; failure path marks `planner_failed`, never raises into writer; writer
  in `planner_writer` sees dossier+pack and 0–2 tools per config; no planner output outside the
  evidence block; costs token/time split writer vs planner.
- `tests/test_dossier_loop_experiment.py` → frozen manifest fields/hashes; leakage test blocks
  future-week data; preflight blocks missing/error/conflict-required cell before any client is
  constructed; read-only DSN enforced; `--dry-run` makes no network/model calls (socket-blocked
  test); output directory matches E1 input contract (`prompts.json`, `results.jsonl`,
  `veracity.jsonl`, `grounding.csv`, `blind_read.md`, `answer_key.json`); blind packet strips
  model names and shuffles deterministically; allowance guard refuses over budget before a
  cell; failures retain cost in yield denominator.

Run with `pytest -m "not integration" tests/test_evidence_dossier.py tests/test_slim_tool_loop.py tests/test_planner_arm.py tests/test_dossier_loop_experiment.py`.
No test opens a live DB, PC, or model endpoint; all use fake clients/cursors/monkeypatched
tool runners.

---

## 6. Work breakdown

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan,
`CLAUDE.md`, `docs/reference/TRADEOFF_REGISTER.md`, `docs/reference/OPEN_DECISIONS.md`.

### U0: Dossier schema, templates and deterministic builder

- **Owns:** `newsroom/dossier.py` (new), `newsroom/config/dossier_templates.json` (new),
  `tests/test_evidence_dossier.py` (new), `tests/fixtures/evidence_dossier/` (new).
- **Reads:** `newsroom/db_tools.py`, `newsroom/run_context.py`, `newsroom/config/article_types.json`,
  `docs/EDITORIAL_MATRIX.md`, `docs/done/V3_DOSSIER_EVALUATION.md`, `tests/test_db_tools_dossier_facts.py`.
- **Depends on:** none.
- **Done when:** `build_article_dossier` implements `mu.evidence_dossier/v1` for recap, feature,
  fantasy, local, awards_records and a small exploratory packet; required/missing/error/conflict
  statuses explicit; P8-04 labels preserved; cutoff enforced; no model calls; unit tests pass;
  an offline dry compile on the read-only archive for the four experiment slots reports
  chars/tokens/sections/compile_ms without errors.
- **Verify:** `pytest -m "not integration" tests/test_evidence_dossier.py` (passed) and
  `python3 -m tools.dossier_loop_experiment --dry-run` after U3 (offline preview).

### U1: Slim tools, prompt/context, compaction and per-week cache

- **Owns:** `newsroom/config/slim_tool_sets.json` (new), `newsroom/tool_loop/tool_cache.py`
  (new), `newsroom/tool_loop/compaction.py` (new), `newsroom/tool_loop/evidence_prompt.py`
  (new), `newsroom/swarm_dispatcher.py`, `tests/test_slim_tool_loop.py` (new),
  `tests/test_tool_cache.py`, `tests/test_tool_compaction.py` (new).
- **Reads:** `newsroom/swarm_dispatcher.py`, `newsroom/db_tools.py`, `newsroom/fantasy_tools.py`,
  `newsroom/config/article_types.json`, `newsroom/run_context.py`, `newsroom/tool_loop/`,
  `docs/reference/CACHE_AND_PROMPT_ORDER_AUDIT.md`.
- **Depends on:** U0 (schema/renderer interface fixed in §2.2; can start against the contract
  and merge after U0).
- **Done when:** `tools_for(article_type, mode="full"|"slim")` works; `compile_agent_prompt`
  accepts `tool_mode`/`dossier`/`evidence_pack`; availability-specific instructions tested;
  `_execute_agent` supports `evidence_mode` default `full` (byte-identical regression test) and
  `dossier_slim` (dossier + slim tools + C4 cache + A2 compaction, capture records stats);
  config validates all tool names; tests pass.
- **Verify:** `pytest -m "not integration" tests/test_slim_tool_loop.py tests/test_tool_cache.py tests/test_tool_compaction.py`.

### U2: Optional planner/tool-caller split

- **Owns:** `newsroom/tool_loop/planner.py` (new), `tests/test_planner_arm.py` (new),
  `newsroom/config/planner.json` (optional defaults: max_calls/max_steps/model env name).
- **Reads:** `newsroom/tool_loop/openai_loop.py`, `newsroom/tool_loop/go_transport.py`,
  `newsroom/tool_loop/schema.py`, `newsroom/tool_loop/tool_cache.py`,
  `newsroom/tool_loop/compaction.py`, U0 dossier schema.
- **Depends on:** U1 (cache/compaction); U0 schema.
- **Done when:** `build_evidence_pack` produces frozen `mu.evidence_pack/v1` using bounded calls
  and validated args; failure/fallback path; `SwarmDispatcher._execute_agent` `planner_writer`
  path (hook in U1) consumes pack and exposes 0–2 writer tools; capture records writer/planner
  split; tests pass.
- **Verify:** `pytest -m "not integration" tests/test_planner_arm.py`.

### U3: Offline replay/mocked tests and experiment runner

- **Owns:** `tools/dossier_loop_experiment.py` (new), `tests/test_dossier_loop_experiment.py`
  (new), `tests/fixtures/dossier_experiment/` (new).
- **Reads:** `tools/article_model_compare.py`, `tools/article_factcheck.py`,
  `tools/eval_scoreboard.py`, `newsroom/swarm_dispatcher.py`, `newsroom/model_default.py`,
  `newsroom/tool_loop/go_transport.py`, `docs/reference/EVAL_SCOREBOARD.md`.
- **Depends on:** U0, U1; Arm C support depends on U2 (runner runs A/B even if U2 is deferred).
- **Done when:** `--dry-run` offline compiles/validates dossiers for chosen slots/weeks and
  writes frozen prompts/manifest; leakage/preflight blocks; live capture path reuses
  `_execute_agent` with `evidence_mode` and no DB writes; outputs E1-compatible artifacts +
  blind packet/key; allowance/budget guard; mocked tests pass with socket blocked; no real calls
  in tests.
- **Verify:** `pytest -m "not integration" tests/test_dossier_loop_experiment.py` and
  `python3 -m tools.dossier_loop_experiment --season 2036 --week 18 --slots ... --dry-run`.

### U4: Live paired experiment (after model cast + JR budget approval)

- **Owns:** run artifacts under `verify_output/dossier_experiment/<run>/` (git-ignored),
  `docs/in_progress/EVIDENCE_DOSSIER_SLIM_TOOL_LOOP_EXPERIMENT.md` (new report).
- **Reads:** `docs/in_progress/MODEL_CAST_BLIND_TEST_2026-12-17.md`, this plan §3–§4, U0–U3 output.
- **Depends on:** M-5701 cast doc + writer model choice; JR approval of plan/budget/slots (Q1–Q7);
  U0–U3 merged; E1/C1/G1 audits stable.
- **Done when:** Stage 1 (and Stage 2 only if approved) run under caps with no production writes;
  manifest/preflight/leakage tests recorded; fact-check + G1/T-13 + E1 scoreboard + blind packet
  produced; JR blind read recorded; report committed via `tools.commit_paths` with trailer;
  NOTICE `orchestrator-19` + `jr`; HANDOFF audit.
- **Verify:** report shows complete budget ledger (Go allowance delta), all arms/cells or
  explained blocks, gate/fact-check counts, JR read, and an adopt/iterate/kill recommendation.

### U5: Report decision and integration (only if adopted)

- **Owns:** feature-flag production defaults/config, optional additive migration for
  `news_feed.evidence_mode/dossier_id/evidence_pack_id`, `PROJECT_SPEC.md`/layout/spec updates
  staged for orchestrator, integration tests, `docs/reference/` note.
- **Reads:** U4 report + JR decision; `PROJECT_SPEC.md` §7.3/§7.7b; `db/migrations` conventions.
- **Depends on:** U4 accepted and JR approves adoption.
- **Done when:** default remains off/on per JR; fixed-week shadow check matches experiment;
  no regression in existing tests; spec/repo layout updated; report/decision recorded.
- **Verify:** planned integration tests + full offline suite; fixed-week shadow scoreboard.

---

## 7. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 1 | U0 | — | Dossier schema/templates/builder is the base; no shared-file edits. |
| 2 | U1 | U0 | Slim tools, prompt blocks, compaction, cache and dispatcher seam consume the dossier contract. |
| 3 | U2, U3 | U1 | Planner arm (U2) and experiment runner (U3) are independent new files; U3 runs A/B even if U2 is deferred. |
| 4 | U4 | U0–U3, M-5701 cast, JR budget approval | Live paired experiment; no code changes except bug fixes if a blocker is found. |
| 5 | U5 | U4 + JR adoption decision | Integration only if adopted. |

**File ownership check:**

| File | Unit |
|---|---|
| `newsroom/dossier.py`, `newsroom/config/dossier_templates.json` | U0 |
| `newsroom/config/slim_tool_sets.json`, `newsroom/tool_loop/tool_cache.py`, `newsroom/tool_loop/compaction.py`, `newsroom/tool_loop/evidence_prompt.py`, `newsroom/swarm_dispatcher.py` | U1 |
| `newsroom/tool_loop/planner.py`, `newsroom/config/planner.json` | U2 |
| `tools/dossier_loop_experiment.py` | U3 |
| `verify_output/dossier_experiment/<run>/` (git-ignored), `docs/in_progress/EVIDENCE_DOSSIER_SLIM_TOOL_LOOP_EXPERIMENT.md` | U4 |
| integration migration/spec edits (if adopted) | U5 |

No unit touches `tools/article_model_compare.py`, `newsroom/fact_gate.py`,
`newsroom/groundedness.py`, `newsroom/db_tools.py` (P8-04 logic unchanged),
`docs/in_progress/MODEL_CAST_BLIND_TEST_2026-12-17.md`, or any `tools/madden_pilot` file.

---

## 8. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Dossier template misses data the writer would have queried (V3 coverage gap). | Dry compile + slim tools follow-up + exploratory slot; evidence coverage metric; blind read depth. | Add sections/raise slim set; if B still looks thin, keep ReAct or fall back to full for that family. |
| R2 | Latest-only aggregates (`season_stats`, records, popularity, ratings) look as-of-week but are not; historical misuse. | Leakage/preflight labels `latest_only_fields`; audit sample claims vs snapshot; G1 checks. | Label/remove latest-only fields identically in both arms; block cells if snapshot cannot be trusted; no historical claim beyond source. |
| R3 | Prompt still mentions an unavailable tool or contradicts dossier-only mode (V3 contamination). | `assert_no_unavailable_tool_mentions` on every compiled prompt + tests; diff record. | Preflight blocks; fix prompt renderer; rerun cell. |
| R4 | Compaction drops a detail the writer or gate needs. | Record omitted chars; compare fact-gate/grounding; expand marker names how to retrieve. | Raise budgets/restore full result for that tool; never silent; never let absence become contradiction. |
| R5 | C4 cache serves stale/wrong-week data or bypasses context. | Key includes season/week/offseason/db hash; cross-week test; cache disabled outside hybrid; leakage test. | Refuse cache / clear per run; if ambiguous, run without cache and report. |
| R6 | Dossier prefill makes B cost more (V3 W21: $0.0785 vs $0.0636) despite fewer calls. | Measure uncached/cached/cache-write/list cost per accepted article; compaction + compact cards; C4 cache. | Kill if cost/time does not improve; keep A2/C4 or slim tools without dossier. |
| R7 | Planner arm hallucinates tool calls/args, fails JSON, or costs more than it saves. | Bounded cap, allow-list, validation, `planner_failed` rate, separate cost report in Stage 1. | Drop Arm C; adopt B only; do not retry endlessly. |
| R8 | Model cast winner is unavailable/listing changes (e.g. Muse Spark) or JR hasn't chosen. | Verify live Go `/models` route before Stage 1; parameter `WRITER_MODEL`; report route failure honestly. | Use production control `glm-5.3-flash` (recorded) or pause U4 until JR names a working model. |
| R9 | Blind read bias/noise (few slots, one reader). | Anonymized shuffled labels; ties allowed; per-slot table; optional Stage 2 repeat/held-out week; no LLM judge as authority. | Treat ties as ties; require decisive quality/grounding gates; do not adopt on noise. |
| R10 | Budget/allowance overrun or Go route error. | `go_usage` guard before cells; hard caps; fail-fast per cell; costs retained. | Stop run, report partial results; resume only with new approval. |
| R11 | File collision with active sessions (`fix-t22`, `fix-t20`, `model-cast`, pending spikes A1/A2/C3/C4). | File ownership in §7; no edits to their files; check board claims before U0/U1. | Wait/rebase; do not sweep others' hunks; use `tools.commit_paths`. |
| R12 | Read-week/on-demand flow changes needed integration (dossier built per clicked article, not weekly). | Design keeps `build_article_dossier` per-article callable; U5 considers on-demand call path. | Defer production adoption to fit on-demand design; experiment still valid on frozen week. |
| R13 | Quote ledger (D54, M-5719) lands mid-build and changes the writer quote block/tool or `swarm_dispatcher.py`/`db_tools.py`. | Board check before U1; coordinate tool name/source-id shape with M-5719; pin commit in manifest; both arms same flag. | Reuse the ledger section/tool if landed; otherwise run both arms under current T-13 rules and report; never mix policies across arms; resolve shared-file hunks with `tools.commit_paths`. |

**Spike first (after approval, before U4):** U0/U1/U3 dry compile and mocked replay for the
four Stage 1 slots on the read-only archive (no Go calls) to measure dossier chars/tokens,
compile time, section coverage and prompt availability; then a single-cell smoke run (A vs B on
the Hero slot, 2 articles, within cap) before the full 12-run Stage 1, stopping if preflight or
quality/grounding gates fail on the smoke pair.

---

## 9. Dependencies and coordination

- **Model cast (M-5701):** the report landed `52781d12` (`docs/in_progress/MODEL_CAST_BLIND_TEST_2026-12-17.md`):
  four Go candidates ran the frozen Hero Slot 2036 W18 assignment; the blind packet and scoring
  sheet await JR's read, and no automatic model switch follows. U4 waits for JR's read/selection;
  the plan parameterizes `WRITER_MODEL` everywhere so no unit hardcodes a cast result. Do not
  edit its doc or `verify_output/model_compare/20261217_model_cast_blind/`.
- **Writing-frontier spikes:** E1, C1, G1 landed 2026-12-17 (awaiting audit). Next-wave
  A1/A2/C3/C4 are **not started** separately; this plan's U0/U1 implement the dossier-bundle
  parts of A1, A2 compaction, C3 selective exposure and C4 cache. If another approved session
  builds A1/A2/C3/C4 first, U0/U1 should reuse those modules instead of duplicating; check the
  board before starting. G2/G3/P1/P3/P5/E2/L3 etc. are unrelated to this experiment.
- **Quote ledger (D54, M-5719):** JR decided 2026-12-17 that the canonical quote ledger replaces
  T-13's quote-invention/voiced-media policy entirely (`docs/reference/OPEN_DECISIONS.md:1135-1141`);
  `quote-ledger-build` (M-5719) is running offline (additive schema, transcript ingestion,
  Mu-owned quote bank, read-only `get_quotes` writer access, strict ledger-only named-quote gate,
  flag off until audit + JR live enable). This plan does not depend on it to design/build U0–U3,
  but the dossier needs its `quotes` section/tool name once it lands. Coordinate with that
  session on the read-only tool name and quote-source id shape; if it lands before U4, pin its
  commit and run both arms with the same ledger flag; if not, run both arms under current T-13
  rules and report that. No invented named quotes; the separate opinion desk (D53, flag off)
  still never feeds article evidence (no takes in the dossier).
- **Read-week / on-demand article flow:** design/build not started; this plan does not
  implement it, but keeps the dossier callable per single article so it can gate/on-demand
  later (U5 checks fit).
- **No overlap / collision:** active builders `fix-t22-savefirst-2` and `fix-t20-endpoint`
  touch `tools/madden_pilot/` and related docs; `model-cast-blind-test` touches its doc and
  `verify_output/model_compare/20261217_model_cast_blind/`; `dyn-pres-pc-p1` (M-5718) is PC
  presentation work; `quote-ledger-build` (M-5719) owns its quote-ledger files (it may also
  touch `swarm_dispatcher.py`/`db_tools.py` for the ledger block/tool). U1 must claim
  `swarm_dispatcher.py` on the board and coordinate with any quote-ledger hunks before editing;
  do not sweep its hunks. This plan's files are
  `docs/not_started/EVIDENCE_DOSSIER_SLIM_TOOL_LOOP_PLAN.md` (now) and, after approval,
  `newsroom/dossier.py`, `newsroom/tool_loop/*`, `newsroom/config/*`, `newsroom/swarm_dispatcher.py`,
  `tools/dossier_loop_experiment.py`, `tests/test_*dossier*`/`test_slim_tool_loop.py`/
  `test_planner_arm.py` — no overlap. Unrelated dirty files in the checkout are left untouched.
- **JR approval:** plan approval, cast writer choice, planner choice, budget cap, slots/weeks,
  acceptance thresholds (Q1–Q9 below).

---

## 10. Spec changes when built

This planning session changes only this file under `docs/not_started/`; it does **not** edit
`PROJECT_SPEC.md`, `TRADEOFF_REGISTER.md`, `OPEN_DECISIONS.md`, or production code. When U0–U3
are built (after approval), update `PROJECT_SPEC.md` in the same work:
- §7.3 (writer tool loop / fact gate): document `MU_WRITER_EVIDENCE_MODE` modes (`full`
  default, `dossier_slim`, `planner_writer`), the dossier/pack evidence blocks, slim tool sets,
  compaction markers and per-week tool cache; keep the fact-gate/T-13 rules unchanged.
- Repository Layout: add `newsroom/dossier.py`, `newsroom/config/dossier_templates.json`,
  `newsroom/config/slim_tool_sets.json`, `newsroom/config/planner.json`,
  `newsroom/tool_loop/{tool_cache,compaction,evidence_prompt,planner}.py`,
  `tools/dossier_loop_experiment.py`, and the new test files/fixtures.
- D54 quote ledger: once `quote-ledger-build` (M-5719) lands, document the dossier `quotes`
  section / ledger quote tool and the shared ledger-only named-quote policy in §7.3 (T-13
  quote policy is superseded; deterministic checks remain until ledger integration replaces them).
- If adopted (U5): add the additive `news_feed` evidence-provenance columns/migration and the
  `fact_gate` payload fields; record the decision in `OPEN_DECISIONS.md`/`TRADEOFF_REGISTER.md`
  via `tools.commit_paths`; move this plan from `docs/not_started/` to `docs/in_progress/` and
  then `docs/done/` per `/execute-plan`.
- Plan pointer: no layout change is needed while this stays an unapproved plan; orchestrator
  may add a pointer line to `PRE_CANONICAL_WORK.md` if desired (not required here).

---

## 11. Decisions for JR

| # | Question | Recommendation |
|---|---|---|
| Q1 | Which writer model should both arms use after the model cast (M-5701)? | Use the cast's winning/selected writer; if not decided, run with the current control `glm-5.3-flash` and label it; parameter `WRITER_MODEL`. |
| Q2 | Approve this plan and the offline U0–U3 build now? | Yes, offline only, no production default change; U4 waits for the cast result and this Q&A. |
| Q3 | Budget/allowance cap for the live experiment? | Stage 1 ≤ $12 list/allowance equivalent, total ≤ $25, ≤25% of a model's monthly limit and ≤25% five-hour / 50% weekly window; Go only, no paid API/Bedrock/Extra Usage; stop on cap. |
| Q4 | Slots, weeks and sample size? | 2036 W18 × 4 slots (Hero recap, feature, fantasy, one exploratory) × 3 arms = 12 Stage 1 runs; optional Stage 2 repeat and held-out 2036 W12 only if Stage 1 passes; max 36 runs. |
| Q5 | Include the planner/tool-caller Arm C, and with which cheap Go planner model? | Include Arm C if offline feasibility and route check pass; param `PLANNER_MODEL` (recommend testing `deepseek-v4.1-flash` off-peak or `glm-5.3-flash` as cheap planner; avoid an untested route); drop C if it fails ≥50% or costs more than it saves. |
| Q6 | Approve the slim tool sets (3–8 per family + search/follow-up; full 49/60-tool fallback for exploratory types)? | Yes; seed from `article_types.json` directive mentions + dossier section tools; any type naming more tools keeps the full loop; show the exact per-family lists in the report/U4 manifest. |
| Q7 | Approve the acceptance/kill thresholds in §4.2–§4.3? | Accept proposed: blind median overall ≥ A, no dimension drop >0.5, Borda ≥ A; CONTRADICTED ≤ A, SUPPORTED ≥ A−2pp, T-13/G1 issues ≤ A, structure ≥ A; ≥50% fewer calls, ≥30% lower uncached tokens, ≥25% lower cost, ≥25% lower wall time (at least 3 of 4, none worse); kill on any quality/grounding regression or no cost improvement. |
| Q8 | Confirm editorial contract: dossier is evidence preparation only; persona/creative-texture rules unchanged; under D54 named quotes come only from the canonical quote ledger (both arms same policy; current T-13 gate until ledger lands); no numeric OVR in writer evidence; opinion-desk takes never article evidence. | Confirm as stated; D54 supersedes T-13 quote policy (2026-12-17); U0/U1 add the ledger `quotes` section/tool once M-5719 fixes its name, else both arms stay on current T-13 rules. |
| Q9 | If adopted, integration scope and default? | Default-off feature flag, fixed-week shadow first, then JR turns on; optional additive `news_feed` evidence columns; keep `full` available as fallback and control. |
| Q10 | Should a separate A1/A2/C3/C4 spike run before U0/U1, or should this plan's U0/U1 own them? | Let this plan's U0/U1 own the dossier-bundle/A2/C3/C4 pieces to avoid duplicate work; reuse any spike module that lands first. |
| Q11 | How to handle the known `madden_2036` archive schema drift (`p.rookie_season` missing on 4 player tools; no agent-memory block)? | Prefer option (a): use slots/families whose required dossier sections do not depend on the four broken tools and record the shared errors; if a needed slot is blocked, approve option (b) a disposable read-only scratch fixture from the archive with the missing columns added (no production DB change), hash pinned in the manifest. Both arms use the same snapshot. |
