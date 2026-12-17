# Writing Frontier Research — December 2026

**Date:** 2026-12-17
**Session:** `writing-frontier-research` (`deepseek-v4.1-flash`, OpenCode Go) under HANDOFF M-5618 from `orchestrator-19`.
**Kind:** deep research only. No implementation, no source/config/schema edits, no PC/Madden/save/critical-DB writes, no paid API or live model calls, no account signups. The only files changed are this document and one layout line in `PROJECT_SPEC.md`, committed through `tools.commit_paths`.
**Question (JR, 2026-12-17):** what are the frontier ways Project Mu's work is done, and are there tools for improving quality, accuracy, speed and cost?
**Scope split (M-5623):** `model-routing-dec2026` (M-5617) owns Dec 2026 provider/model rate cards, subscription quotas and ToS/privacy terms, local model speed/quality evidence and season-scale cost arithmetic (`docs/in_progress/MODEL_OPTIONS_DEC2026.md`). This document owns **techniques, tools, frameworks, eval harnesses and prompt/context optimization**; where a recommendation touches a model choice or a price, it points to that companion report rather than restating its rate card.
**Method:** read the current repository docs and code on `main` (spec, `MODEL_ROUTING_EVALUATION.md`, `T13_GROUNDEDNESS_AUDIT.md`, `CPU_TEAM_CONTENT_REVIEW.md`, `TRAINED_MODEL_OPPORTUNITIES.md`, `TWITTER_REALISM_RESEARCH.md`, `GLM_UNIFICATION_MEASUREMENTS.md`, `MODEL_ROUTING_EVALUATION` measured runs, newsroom/press/social/memory/fact-gate/agent-loop source), then fresh web research on **2026-12-17**. Primary docs/blogs/repos and benchmark pages are cited as URLs with an access date of **2026-12-17** (§12.1); arXiv papers are cited by arXiv ID (`https://arxiv.org/abs/<id>`, accessed 2026-12-17, §12.2); the bulk GitHub API repo-metadata and PyPI JSON API lookups are listed by repo/package ID with the URL templates `https://api.github.com/repos/<owner>/<repo>` and `https://pypi.org/pypi/<package>/json` (accessed 2026-12-17, §12.1). Vendor/repo claims and independent paper results are labelled; no number here was measured on Project Mu's PC in this session.

---

## 1. Bottom line

Project Mu is already on the right architecture for December 2026: a single agentic writer loop over database tools, a separate write-time fact gate with a deterministic groundedness layer (T-13, landed 2026-12-17), a structured persona system, evolving agent memory, structured social/press desks, and deterministic policy for simulation decisions. The frontier research does **not** argue for replacing that stack with a big multi-agent framework. It argues for **tightening the loop around it**:

1. **Grounding upgrades are the highest-value, lowest-risk moves.** The real errors found so far are recap precision and invented specificity (wrong opponent/score, a fabricated stat line, a misidentified status), not prose style. T-13's deterministic layer already covers quotes, identities and explicit record claims. The next gains are:
   - **deterministic number/score/stat checks** that recompute facts from the tool evidence (PaperAnchor shows an LLM reviewer that *quotes* a wrong number in >9/10 reviews still lowers its score only ~3/100; a recompute gate removed every planted error — arXiv:2611.39561);
   - **evidence-grounded, certificate-style claim checks** (role-separated claim finding → code-checked quotes → independent verdict; arXiv:2611.29687, arXiv:2611.34132);
   - **a second independent reader agreeing on `CONTRADICTED`** rather than trusting one larger judge (GauntletScore, arXiv:2611.22027; a 9B judge beat a 27B same-family judge 186–156 on AVeriTeC, and a five-vote reached 196 — arXiv:2611.29687);
   - **relation/connection checks** alongside atomic-claim checks (RelGraph-Judge, arXiv:2612.23642).
2. **A frozen, representative evaluation harness is the enabler for everything else.** Project Mu has good offline tools (`tools/article_factcheck.py`, `tools/article_model_compare.py`, `tools/press_corpus.py`, the blind-read pattern, pytest suites), but T-01 still owes a quality read on the story sites, and there is no single frozen benchmark with held-out weeks/accounts. The December 2026 tooling landscape (Inspect, promptfoo, DeepEval, Ragas, Langfuse/Phoenix/MLflow, OTel GenAI conventions) is mature enough to borrow patterns without adding a hosted service or a paid API.
3. **Prompt/context optimization should start on the cheap, measurable sites.** GEPA/DSPy-style reflective prompt optimization (GEPA 0.1.4, DSPy 3.5.0) is real and production-used, but the strongest immediate targets are the **short-call sites** (Agent Wire, press lines, memory takes/summaries, fact-gate rubric/checker) and **context/tool budget tuning** (search-based context engineering cut tokens 8–27% on fact verification without significant accuracy loss — arXiv:2612.02484). Full article prompts should be optimized last, with a tiny evaluation budget, held-out weeks/accounts, a length cap and a JR blind read. Do not let an optimizer ship its own prompt.
4. **Prompt caching and tool-call efficiency are the main speed/cost levers on the Go writer loop.** In a production agent workspace, 89.9% of prompt tokens were cache hits, yet cache *writes* (9.3% of tokens) were 54–68% of input spend (Frames, arXiv:2612.25352). Agent turns are prefill-dominated: keeping the prefix byte-stable and appending only (same system prompt, tool definitions and effort for the session) turns O(n²) reprocessing into O(n) (Ollama/Together, 2026-11-16). Project Mu's writer loop already stays in one chat for validation rewrites, the press prompt already puts `THE FACTS` before the transcript, and the fact-gate prompt puts evidence before the article (cache-friendly for the re-check); the remaining work is to **measure cached tokens, cache writes and allowance per site**, reuse one checker client/session across check and re-check, keep large tool results concise, and consider composite research tools to cut the 20–50 call loops.
5. **Structured outputs/constrained decoding should be used for every JSON short call** (Agent Wire, GM, inbox, press actions, agent-loop choices) — OpenAI Structured Outputs, Gemini `responseSchema`, vLLM `structured_outputs` (xgrammar/llguidance), SGLang, Ollama schema, llama.cpp LLGuidance/GBNF. But schema validity is not task correctness: a Dec 2026 benchmark over PydanticAI, LangGraph, DSPy, CrewAI, Agno and a framework-free SDK found binding paths heterogeneous and schema-valid outputs still failing task quality (arXiv:2611.27106). Keep `clean_post`, `check_line`, `grounded()` and the fact gate.
6. **Decision models are a new, real category for closed questions — not for writing.** Ollama 0.35 added `/v1/systemone` (2026-09-29), LiteLLM exposes `/v1/decisions`, and OpenAI has a Decisions API returning probabilities/choices/scores ~10× faster than its Responses API. They fit Mu's closed calls (press hand pick, reporter action, agent-loop choice, claim triage/routing). They are also **confidently wrong when evidence is insufficient** (38–86% of generative models still pick an option when none is right; the most cautious decision model still did 30% — arXiv:2610.29961) and need an **abstain/decision-sink option** (arXiv:2612.16699). Policy remains the authority.
7. **Local models can help with bounded jobs, not with the article tool loop.** The 16 GB RTX 5070 Ti (shared with Madden) cannot hold a 25–184k-token writer loop at hosted quality; local open-weight creative-longform scores remain far below the Go writers (EQ-Bench Longform, accessed 2026-12-17: Gemma 4 12B 48.7, Gemma 4 26B-A4B 50.7, Gemma 4 31B 56.5, Qwen3.8-27B 53.3 vs GLM-5.3 81.8 / Muse Spark 1.3 82.8 / DeepSeek V4.1 Flash 74.0; local slop 46–69 vs 7–16 for those hosted writers). Local is a good candidate for **embeddings, claim triage/prefilter (Bespoke-MiniCheck-7B, decision models), and closed classifications**; see the companion report for Dec 2026 local speed/quality evidence and the PC constraint.
8. **Persona prompting is a quality lever with a measured accuracy cost.** Across eight models, persona conditioning improved content depth/procedural fidelity but **lowered strict instruction-following by 17–30 points and increased unsupported real-world specificity** (arXiv:2611.31264). Mu's separate fact gate, structure validators and groundedness layer are therefore not optional overhead — every persona/voice change must be evaluated against instruction compliance and contradiction rate, not just a voice read.
9. **Do not add multi-agent debate/committee machinery to the writer.** A Dec 2026 controlled study found debate (with or without verification) gave no measurable benefit over a single LLM call; the gain came from solver-verified repair (arXiv:2612.19414), and interaction can homogenize creative writing. Blind peer review (independent agents exchange targeted feedback and revise independently) beat multi-agent baselines and let smaller models surpass larger single agents (arXiv:2601.08003). The fact gate already supplies the independent evidence check.
10. **T-05 (trained-model pilot path) stays closed.** Nothing found makes a local fine-tune a better first move than the prompt/eval/fact-gate work above. Fine-tuning/LoRA tooling is listed as optional and gated on owned data, a frozen evaluation and a measured plateau; never train on X content (Twitter Realism research).

---

## 2. What Project Mu does today (baseline from the repo)

Everything below is from repository docs/code; the few web facts are cited in the sections that use them.

### 2.1 System shape and volumes

| Site | Current route / guards | Volume and measured facts |
|---|---|---|
| National + fantasy + local articles | `glm-5.3-flash` on OpenCode Go through the `google-genai` Google-compatible transport; `automatic_function_calling` with a 50-call cap; ~49 writer tools loaded per article (`SwarmDispatcher.tools`); one `client.chats.create` per article with `system_instruction` (persona/memory/tool descriptions/week) and task prompt (research directives + brief); validation rewrites are follow-up messages on the same chat; every live article runs the fact gate (`deepseek-v4.1-flash`) and T-13 deterministic groundedness. | Full parity: **384 articles/season** (232 national + 152 fantasy); balanced CPU Option B ~**210** articles/season. Measured 6-slot comparison (`MODEL_ROUTING_EVALUATION.md` §8.1): GLM-5.3-Flash 6 articles / 129 tool calls / 11,999 words / 583.3 s; Muse Spark 202 calls / 13,126 words / 1,054.1 s; Gemini 3.8 Flash 121 calls / 14,978 words / 911.7 s (historical). Prompt sizes historically 25–184k tokens, ~86% input cache hits. `ARTICLE_WORKERS=20`. |
| Fact gate + T-13 | `newsroom/fact_gate.py`: one DeepSeek V4.1 Flash call per check over assignment + every tool result (400k-char window, claim cap 60), one rewrite + one re-check (same evidence), deterministic `newsroom/groundedness.py` quotes/identity/records merged into claims; per-game average guard; fail-open; stored in `news_feed.fact_gate`. | ~$0.006 and 60–150 s per article (spec §7.3 historical estimate). Week-2 run: 50 contradictions → 8 (84% removed); 6/14 flagged and real false positives documented in `FACT_GATE_FLAG_TRIAGE_2026-11-13.md`. `EVIDENCE_LIMIT` 400,000 chars; real articles received 56.6k–205.6k chars of evidence (median 97k). |
| Agent Wire (social) | `glm-5.3-flash`, one LLM call per post + one rewrite; system prompt = persona + `post_style` + identity + memory + biases + `SOCIAL_RULES`; user prompt = kind/task/shape/angle/focus/facts + `OUTPUT_CONTRACT` JSON; `clean_post` guards; `too_similar` rewrite; 15 workers. | Full parity ~2,400 posts/season (80–130/week; archive 1,876 at 2036 pace); balanced CPU ~1,350 posts/season. ~1.5–2.5k input, 60–100 output tokens per post on GLM (CPU review estimate). |
| Press conferences | `glm-5.3-flash`, per-turn calls: coach opening/answer/closing, reporter turns in parallel, coach pick, reporter judgment; compact `_prompt_sheet` (133 KB → ~14 KB) and facts-before-transcript ordering; `press_facts.check_line` on every line; one retry then fallback; 10 s `PRESS_LLM_TIMEOUT_S`; 6 workers. | **~570 pressers/season** (544 regular + ~26 postseason); full presser measured 46–56 calls and 2.1–2.75M input tokens **before** compaction; ~9–15 min/week wall time after compaction (derived). |
| Agent memory | `glm-5.3-flash`; article takes extracted by one small call (≤3 stances); tweets stored as takes as-is; predictions/graded picks/season calls/season summaries; per-person reads across accounts; only memories before the publication week. | Archive 2,467 tweets and 413 articles; season summaries for agents with ≥3 new takes; 2026 W1–3 measured 40 summaries. |
| Press/GM/inbox/scouting/agent loops | `glm-5.3-flash` short calls; policy decides, model speaks, `grounded()` / validators gate output; agent loops capped at `MARQUEE_PER_WEEK = 4` model cases/week; inbox 10 s budget; press 10 s; templates/fallback telemetry. | Short sites ≈ a few $/season at list; T-01 quality re-read/prompt pass still owed; 4 of 53 press events fell back, GM talks 12/12 LLM, rationales 6/6 template by design (T-17). |
| Embeddings / league memory | local keyless Ollama `qwen3-embedding:0.6b` (1024-dim); PostgreSQL `REAL[]` brute-force cosine in Python; dimension filter ignores legacy 3072-dim rows until re-indexed. | Search index only; no live re-index yet (`TRAINED_MODEL_OPPORTUNITIES.md` §0). |
| Routing / allowance | OpenCode Go shared weighted allowance (`sum(list spend / model limit) <= 1`; 20% five-hour, 50% weekly ceilings; limits are not additive); no paid API (D49; D50 closes the trained pilot path only; D51 is presentation mapping); no automatic fallback; local Ollama explicit; `data/usage/go_allowance.jsonl` and `llm_usage` record tokens/cached tokens/allowance. | Go per-model monthly limits are fractions of one shared allowance; `tools/go_usage.py` watchdog. |

### 2.2 What the code already does well (do not rebuild)

- **One writer chat per article** so validation rewrites and the fact-gate rewrite append to the same conversation (prefix-cache friendly).
- **Tool schemas are generated from real Python callables** (`newsroom/tool_loop/schema.py`), and the page/tool set is trimmed by article type (`tools_for(article_type)` adds fantasy tools only for fantasy).
- **The fact gate is fail-open and evidence-complete** (no silent 12k cuts; truncation is marked and turns absence into `UNSUPPORTED`).
- **T-13 deterministic layer is already the right "certificate" instinct**: head-coach quotes must match the attributed transcript verbatim; identities are checked against retrieved rows; explicit record claims are checked against the reconciled mark; per-game averages cannot contradict a one-game claim.
- **Press prompt order is facts-first**: `THE FACTS` appears before `THE TRANSCRIPT SO FAR` in `press_agents.py` (`_coach_prompt`/`_reporter_prompt`), so turn-to-turn prompts can reuse the facts prefix.
- **Fact-gate prompt order is evidence-before-article**: `render_prompt_detail` places assignment → evidence → article, so the re-check after a rewrite can reuse the evidence prefix (if the provider caches across the two calls; see §5.4 for the separate-client caveat).
- **Policy-first simulation**: the model never decides an engine outcome; it writes a choice among options and text that must pass `grounded()`.

### 2.3 Gaps found by reading the code

| Gap | Where | Why it matters |
|---|---|---|
| No frozen cross-site eval set or cache/token/cost dashboard per site | `tools/` has comparison scripts and audits, but no single scoreboard | T-01 cannot be closed on evidence; prompt/model/technique changes are judged by anecdote |
| No tool-result pruning/compaction in the writer loop | `_execute_agent` appends every tool result whole to the chat and to fact-gate evidence | context grows monotonically; 25–184k-token calls; evidence cost and cache-write cost both grow |
| ~49 tool definitions and descriptions sit in every national prompt, even when an article type needs ~10 | `SwarmDispatcher.tools` / `compile_agent_prompt` | definitions are prompt weight and can distract; Anthropic's Tool Search Tool (85% definition-token cut, benchmark accuracy 79.5→88.1) points to selective loading |
| Fact gate re-creates a checker client per `check()` (`go_client(label="fact_gate")` with a fresh session header) | `fact_gate.client_for_model` called in `check()` twice | may lose cache/affinity between first check and re-check; worth measuring |
| Fact gate is one reader; a single CONTRADICTED verdict drives the rewrite | `fact_gate.judge` / `_apply_fact_gate` | known false positives (triage doc); single-reader judgments also lose to multi-reader agreement in 2026 evidence |
| T-13 deterministic checks cover quotes, identity, explicit records, per-game guard — not explicit scores/results, stat-line numbers, standings, awards, injury status or transaction terms | `newsroom/groundedness.py` | recap precision errors (wrong opponent/score, wrong stat line) are the dominant residual class |
| Memory is mostly per-take rows + season summary; no explicit provenance/version/conflict field on takes, predictions or press memory | `newsroom/agent_memory.py`, `press_room` memory | memory conflicts and stale claims are a known 2026 failure mode (CertMem, arXiv:2612.24625); no way to tell a verified fact from a take |
| Social/press/GM/inbox short calls parse JSON with re-parse/retry; no constrained decoding evidence | `social_writer`, `press_agents`, `gm_llm` | local models and JSON schemas can be enforced; schema validity still needs task validators |
| No decision-model path for closed calls | `agent_loops/base.py` `model_choice` uses a text LLM returning `{choice, message}` | a small typed decision model could be faster/cheaper for the `choice` half while the text model keeps voice |
| Embedding space fragmented by dimension | `league_memory.py` filters legacy 3072-dim rows | retrieval recall is reduced until a local re-index |

---

## 3. Frontier theme 1 — Agentic tool-calling longform writing at scale

### 3.1 What the frontier converged on

1. **Research before writing, with multi-perspective questioning.** STORM (arXiv:2402.14207) models the pre-writing stage as discovering diverse perspectives, simulating question-asking against trusted sources, and curating an outline. Mu's assignment brief + 49 tools + role-specific curatorial filters already serve this function; the open gap is *how much research is enough* (GLM's Hero used 5 tool calls and wrote 1,127 words while Muse used 202 and wrote 9,615 across six; JR's blind read saw thin research as the issue on the slot where GLM lost).
2. **Decompose long generation and track state.** AgentWrite/LongWriter (arXiv:2408.07055) decomposes ultra-long writing into subtasks; NstAgent (arXiv:2609.35759) keeps a structured narrative state (characters, past events, future requirements) and holds consistency and quality from 10K to 100K words; Remember Me (arXiv:2612.02922) uses multi-agent planning + knowledge-graph extraction for chapter-by-chapter character consistency. Mu's articles are ~1–2k words (some longer features), so full novel-scale scaffolding is overkill; the transferable ideas are **canonical state blocks** (Mu already has game scripts as canon, coaching staff directory, memory block) and **a compact outline/claim plan** for long features if thin-research articles persist.
3. **Independent review beats debate.** LLM Review (arXiv:2601.08003) uses blind peer review — agents exchange targeted feedback while revising independently — and beats multi-agent baselines; smaller models with the framework surpass larger single agents. By contrast, a controlled blocks-world study found multi-persona debate added no measurable gain and the gain came from **solver-verified repair** (arXiv:2612.19414). Mu's writer-plus-independent-fact-gate split is the right shape; an optional review pass should be an **independent reviewer** (different prompt/context, or different model family) whose feedback goes to the writer, not a committee rewriting together.
4. **Tool use must be economical and just-in-time.** Anthropic's advanced tool use (2026) reports Tool Search Tool cut tool-definition context from 77K to 8.7K tokens while preserving 95% of context and improving MCP library accuracy (Opus 4 49%→74%; Opus 4.5 79.5%→88.1%), and Programmatic Tool Calling improved knowledge retrieval 25.6%→28.5% and GIA 46.5%→51.2%. Code execution with MCP reports 150,000→2,000 tokens (98.7% reduction) by presenting tools as code and loading definitions on demand. Mu has ~49 tools, not thousands, so full tool-search infrastructure is probably overkill — but **composite/bundle tools** (e.g., one call returns a game recap bundle: box score + game script + team efficiency + relevant player lines) and **just-in-time tool exposure** per article type are direct analogues.
5. **Context is curated, not accumulated.** Anthropic's context engineering guidance and Chroma's "Context Rot" (2025) both say longer input degrades performance even on simple tasks; Dec 2026 papers add: tool responses dominate agent trajectories and re-prefill costs (Reprise, arXiv:2612.25827), periodic compaction breaks prefix caches, and memory/serving co-design matters (FlashMEM, arXiv:2612.11982). Mu already compacts press sheets (133 KB→14 KB) and projects them; the writer loop has no equivalent pruning.
6. **Agents are winning on long-horizon work because of the harness, not just the model.** Dec 2026 harness-optimization work (AnchorOpt, arXiv:2612.25069; NavRSI, arXiv:2612.25663) treats tool budgets, error recovery and intervention placement as first-class optimizable policies. For Mu the immediate policy knobs are: tool-call cap (50 vs needed), per-tool result size, evidence window, rewrite policy, and fallback thresholds.

### 3.2 Concrete candidates for Project Mu

| Candidate | What changes | Expected gain | Risk / cost | Test |
|---|---|---|---|---|
| **A1. Composite research bundles** | Add a few read-only bundle tools (e.g., `get_game_recap_bundle`, `get_team_week_bundle`) that run 3–5 existing DB queries and return one compact JSON; writers call the bundle first, individual tools for follow-up. Keep existing tools. | Fewer calls and lower latency; smaller evidence/gate prompts; more consistent minimum research (addresses GLM's 5-call Hero); no new model spend. | Duplicate data paths can drift; must reuse the same run context/cutoffs (publication week) and read-only DB helpers; cache keyed by (season, week). | Spike on one week: compare calls, wall time, evidence chars, fact-gate results, JR blind read vs current. |
| **A2. Tool-result compaction budget** | Cap/compact large tool returns in the writer loop (e.g., top-N rows + "call tool with filter for more") and keep full text only in the evidence store if needed; log omitted bytes. | Lower prompt/evidence tokens and cache writes; less context rot; cheaper fact gate. | Could remove a detail the writer or checker needs; keep an explicit truncation marker and expandable tool interface; never silently cut (same rule as fact gate). | Measure per-tool result sizes and which results are actually cited in articles; A/B on fixed prompts with fact-gate contradiction and blind read. |
| **A3. Evidence-linked writing (claim registry)** | Ask the writer to keep a compact evidence index (tool call IDs + key facts) or attach a structured claim list/evidence IDs to the article (training-light, no new model); gate uses it to check claims against cited blocks. | Makes the fact gate cheaper and more precise; supports deterministic number checks; carries forward to future voiced provenance. | Output-format burden can hurt prose/voice; test with a short machine-readable block only (or derive claims in a separate cheap pass). | Offline: take archived articles + evidence, test extraction of claims/evidence links; compare contradiction precision/recall. |
| **A4. Independent blind review pass (optional, gated)** | For Hero/feature slots only, a second independent reviewer (different context and persona, ideally different model family) returns targeted issues; the original writer revises in its own chat; no debate. | Quality lift on long features; preserves voice; no multi-agent homogenization. | +1–2 calls/article on Hero only; allowance cost; risk of over-editing; must not override the fact gate or structure validators. | Frozen eval: compare reviewer-on vs off on 10–20 archived Hero pieces with blind read; kill if no win. |

### 3.3 What not to do here

- Do not add a multi-agent writer committee/debate; evidence shows no benefit on verifiable planning and risk of creative homogenization.
- Do not replace the custom AFC loop with a general agent framework (LangGraph/CrewAI/AG2/OpenAI Agents SDK) just for features; the loop already has metering, Go transport, validation rewrites and the fact gate. Borrow patterns, not a migration.
- Do not run the article tool loop on the local 16 GB GPU: 25–184k-token contexts plus weights and Madden contention are not a comparable-speed/quality option.
- Do not silently trim tool results or evidence; any cut must be marked and must not turn absence into contradiction.

---

## 4. Frontier theme 2 — Grounding, fact-checking, accuracy

### 4.1 What the 2026 evidence says

- **Atomic fact evaluation is the baseline:** FActScore (arXiv:2305.14251), SAFE (arXiv:2403.18802), MiniCheck (arXiv:2404.10774: small fact-checking models with GPT-4-level performance at ~400× lower cost), RARR (arXiv:2210.08726), Chain-of-Verification (arXiv:2309.11495), Self-RAG (arXiv:2310.11511), CRAG (arXiv:2401.15884). Mu's claim-level gate follows this lineage.
- **Evidence grounding kills rhetorical falsehoods but not judge equivalence:** RhetoriFact (arXiv:2612.20370) over 8 frontier LLMs and 280,000+ comparisons: oracle evidence collapsed rhetorical falsehood wins from 8.7–28.6% (ungrounded) to ≤0.4%; yet equivalence recognition fails on 22.2–94.7% of identical pairs (11.4–77.8% excluding position flips) and rhetorical truths still won 54.6–85.3% of decisive verdicts. Implication: ground every claim in evidence, use claim-scoped prompts, and never let a judge's preference decide factuality without deterministic checks.
- **Two readers beat one bigger reader:** GauntletScore (arXiv:2611.22027) on LLM-AggreFact (29,320 claims): 79.51 balanced accuracy, above every average published on the leaderboard as of 2026-11-15, using typed questions to independent readers from different providers, records each answer in an evidence ledger, and counts a contradiction only when **two readers agree**; it beat two of its three readers used alone by 1.66 and 2.17 points.
- **Certificates help small judges:** "Do More Roles or Larger Models Improve LLM Fact-Checking?" (arXiv:2611.29687): 300 AVeriTeC claims, fixed evidence; a 9B judge was right on 186 vs 156 for a 27B same-family judge (larger judges declined more often and were no more accurate when deciding); a vote of five reached 196; the 9B judge with its verdict replaced by Tribunal certificates reached 195; the Tribunal alone abstained on nearly half; certificates improved every judge by 3–10 points and overturned 4–5 of 100 correct verdicts; with evidence withheld, judges still decided 7–14% of claims. Implication: **quoted, code-checked certificate structure matters more than model size**; abstention is a feature.
- **Relation errors are distinct from claim errors:** RelGraph-Judge (arXiv:2612.23642) builds a typed graph of span-grounded claims and expressed relations (causal, temporal, identity, …), verifies claim and relation propositions separately, and uses graph-guided retrieval to control cost. Mu's recap errors ("New England just beat San Francisco 24-21" vs Cardinals 34 @ Patriots 6) are claim errors; wrong causal/chronological connections in analysis pieces are relation errors.
- **Recompute numbers, don't ask a reviewer to notice:** PaperAnchor (arXiv:2611.39561): when five numbers are wrong, LLM reviewers quote them in more than 9/10 reviews yet lower the score by at most ~3/100; offered as a tool to the main writer it left as many planted errors as no check; run as a blocking gate or feedback (or generating numbers from recipes) it removed **every** planted error, including with a writer instructed to keep results favorable. Implication: deterministic recompute from source data is the strongest number check; an LLM judge's low score is not a gate.
- **Professional fact-checking skill helps:** SkillCheck (arXiv:2610.25777) distills AFP guidelines into a modular `PFC-Skill`; gains 2.2–4.8 pp accuracy and 1.5–6.3 pp macro-F1 on AVeriTeC, with retrieval-stage skill giving most of the gain; GPT-4o-mini with the skill exceeded GPT-4o by 3.4 pp at ~61% less inference cost. Implication: a short, structured **checklist / rubric** improves retrieval and checking cheaply; Mu's rubric passes 1–6 are this idea.
- **Retrieval is not monotonic:** Beyond Hallucinated References (arXiv:2612.14537) found agentic retrieval not universally better than standard RAG (model-dependent), and increasing retrieval depth did not reliably improve macro-F1 on harder datasets. Scale-or-Scrutiny (arXiv:2612.16303) found simulated fact-checkers asked longer, less targeted questions than experts and missed contextual narrowness/conversation drift; expert review still matters.
- **Decision models for verification need abstention:** Commit or Abstain (arXiv:2610.29961) on CaseHOLD with an abstention condition: generative LLMs still pick an option in 38–86% of items when none is correct; the most cautious decision model still did 30%; on standard CaseHOLD a decision model matched the best generative LLM (88.1 vs 88.2) at 1/55 the cost. Under insufficient evidence, decision models become confidently wrong; a **decision sink** (extra option whose score doesn't depend on evidence) lets mass move to "unsure" (arXiv:2612.16699).
- **Agent-as-a-Verifier** (arXiv:2611.34132) formalizes role-separated agents producing claim-obligation certificates, with evidence-grounded verdicts and reward-hacking detection; **Beyond Self-Critique** (arXiv:2611.27839) warns same-base-model debate shares latent bias and proposes asymmetric roles and convergence control.

### 4.2 What this means for Mu's gate

The gate is already better than a plain LLM judge because it has a deterministic layer and a full evidence window. The frontier pushes in four directions:

1. **Expand deterministic checks (highest leverage, zero model cost).** Extend `groundedness.analyze` to:
   - explicit game results / scores (`winner, loser, score` triples) from evidence's box scores/schedules;
   - explicit stat-line claims (player + stat + number) matched against retrieved `get_player_season_stats` / box-score rows;
   - standings/rank/record claims (team + wins/losses/seed/rank) against standings/record rows;
   - explicit award/status/transaction/injury assertions against evidence rows;
   - recompute arithmetic (per-game averages, totals, point differentials) from structured tool JSON rather than trusting prose.
   Keep fail-open and "absence is `UNSUPPORTED`, never `CONTRADICTED`"; every deterministic rule needs a positive/negative test pair and a false-positive check on archived clean articles.
2. **Second-reader agreement only where it matters.** Keep the single checker for the normal path, but when the checker (or deterministic layer) finds a `CONTRADICTED`, have a second independent reader (different family/prompt, or a deterministic certificate) confirm it before the rewrite; GauntletScore-style evidence ledger records both readers and the code rule. Measure on the hand-verified 8-claim triage set + known true positives (swapped-teams 219-yard claim, fabricated stat line) so recall is not traded away for precision.
3. **Certificate structure over free-form verdicts.** Require the checker to output for each CONTRADICTED claim: the exact evidence span (already in rubric), the check type, and — for numeric claims — the structured source fields/values it compared. This is the "quoted findings + code checks quotations + auditor" pattern that lifted judges 3–10 points in arXiv:2611.29687.
4. **Relation and chronology checks for analysis pieces.** A separate light pass (or rubric pass) over causal/temporal claims (e.g., "since Week 8", "after the trade", "last season") against the evidence; RelGraph-Judge suggests treating relation propositions separately from atomic claims. Mu already has chronology rules in the rubric; making explicit relations a check type is the next step.

### 4.3 Concrete candidates for Project Mu

| Candidate | Expected gain | Cost / risk | Test |
|---|---|---|---|
| **G1. Deterministic score/stat/standings/award checks** in `newsroom/groundedness.py` + rubric | Catches the dominant residual recap errors without a model; lowers rewrite load; supports voiced-safe provenance later. | Pure code/tests; risk of false positives from shorthand/hedged prose → require explicit sentence patterns, fail-open, and a clean-archive false-positive run. | Unit tests + replay on archived `news_feed`/evidence pairs; count new true positives vs false positives; gate stays fail-open. |
| **G2. Two-reader agreement on `CONTRADICTED`** | Fewer false rewrites; evidence ledger; aligns with 2026 best checkers. | Extra checker call(s) only on flagged articles; risk of missing true positives if one reader is weak → deterministic findings stay hard; calibrate on verified set. | Offline on stored fact-gate payloads + audit repros: compare precision/recall of 1 reader vs 2-agree; measure added tokens/time/allowance. |
| **G3. Structured claim certificates / evidence spans** | Better auditability and judge accuracy; zero extra model cost if added to rubric/parser; feeds G1/G2. | Changes checker output schema and stored payload (additive JSONB fields); needs backward compatibility in reading view/tests. | Parse-rate test on 20–50 articles; compare contradiction decisions with certificates vs free-form. |
| **G4. Relation/chronology pass** | Catches wrong "since/after/last season" and causal claims that atomic checks miss. | More claims per article or a second pass; keep it a rubric pass first; measure false positives. | Offline re-check of archived analysis articles; sample review by JR/auditor. |
| **G5. Local claim pre-triage** (MiniCheck-7B or a decision model, paired with local embeddings) | Local $0 prefilter/routing of claims; could cut Go checker calls if recall is proven. | False negatives would let errors through; needs claim + retrieved evidence; gate stays authoritative until recall is proven; 16 GB GPU shared with Madden. | Build a small labelled set from stored claims; measure recall/precision vs Go checker; run only as advisory prefilter first. |
| **G6. Decision-sink/abstention for any decision-model triage** | Avoids confident wrong choices under insufficient evidence. | API/model change; adds an "unsure" bucket that must route to the LLM checker. | Spike on stored claims with missing/empty evidence; confirm unsure bucket catches them. |

### 4.4 What not to do here

- **Do not assume a bigger checker model fixes accuracy.** A 27B same-family judge was *worse* than a 9B judge on fixed-evidence fact-checking (186 vs 156) and abstained more (arXiv:2611.29687); GauntletScore beats single readers with agreement/rules, not size (arXiv:2611.22027).
- **Do not replace the deterministic layer with an LLM rubric.** PaperAnchor shows reviewers quote wrong numbers and barely move scores; deterministic recompute is the gate (arXiv:2611.39561).
- **Do not use a single LLM judge as ground truth for evaluation or rewriting.** RhetoriFact shows style still wins many decisive verdicts and equivalence is unreliable; cross-family panels/blinding/calibration are needed (arXiv:2612.20370, arXiv:2608.02046).
- **Do not add multi-agent debate to the checker.** Certificates, code-checked quotes and reader agreement are the gains; debate alone was not (arXiv:2611.29687, arXiv:2611.27839, arXiv:2612.19414).
- **Do not feed more retrieval/evidence blindly.** Retrieval depth did not reliably improve harder fact-checking (arXiv:2612.14537); focus on evidence relevance and claim-scoped context.
- **Do not let persona instructions multiply unsupported specificity unchecked.** Persona conditioning cut strict instruction-following 17–30 points and increased unsupported real-world specificity across eight models (arXiv:2611.31264); keep the gate independent of persona prompt wording.

---

## 5. Frontier theme 3 — Evaluation, prompt/program optimization, context and caching

### 5.1 Evaluation and observability in Dec 2026

| Tool / framework | Snapshot (GitHub/PyPI/docs, accessed 2026-12-17) | Fit for Mu |
|---|---|---|
| **Inspect** (UK AI Security Institute + Meridian Labs) | MIT; 3.5k stars; pushed 2026-12-17; 200+ prebuilt evals; MCP/custom tools; built-in bash/python/text-edit/web tools; multi-agent primitives; sandboxes (Docker/K8s/Modal/…); Inspect View; VS Code | Best pattern/library for **agentic evals**; Mu could wrap article/press/social eval cases as Inspect tasks or borrow its dataset/solver/scorer structure offline. |
| **promptfoo** | MIT; 28.5k stars; pushed 2026-12-17; CLI/library for prompt/RAG evals, red-teaming, matrix views, caching, concurrency, CI | Best fit for **prompt A/B and regression** checks (structural gates, cliché checks, model matrix) without rewriting the app; local execution, no hosted requirement. |
| **DeepEval** | Apache-2.0; 20.3k stars; PyPI 4.3.7; pytest-like metrics (G-Eval, hallucination, answer relevancy, task completion), local NLP/judge models | Good for **unit-test-style** regression metrics (factual consistency, task completion, persona adherence) if Mu wants richer metrics than regex/rules. |
| **Ragas** | PyPI 0.4.4; repo moved to `vibrantlabsai/ragas`; metrics, synthetic test-set generation | Useful for **retrieval/memory** evals (faithfulness, context precision/recall) around `search_league_memory`; less central than fact-gate metrics. |
| **Langfuse** | 38.8k stars; pushed 2026-12-17; open-source, self-hostable; traces, prompt management, evals, AI gateway; OpenTelemetry-native; MIT-licensed core (GitHub license field NOASSERTION — check actual license before adoption) | Good reference/option for **trace + cache/token/cost dashboards** if `llm_usage` grows into per-site observability; self-host or keep existing JSONL/Postgres to avoid data leaving the PC. |
| **Arize Phoenix** | 12.7k stars; pushed 2026-12-17; OTel tracing, LLM evals, datasets/experiments | Alternative local observability/eval UI; same caution: don't add a hosted dependency without need. |
| **MLflow** | 29.3k stars; pushed 2026-12-17; open-source AI/agent debug/eval/monitor/optimize | Heavy for Mu's scale; borrow experiment-tracking discipline (runs, datasets, metrics) rather than adopt. |
| **OpenTelemetry GenAI semantic conventions** | Moved to dedicated GenAI semconv repository (opentelemetry.io page, accessed 2026-12-17) | Standard attribute names if Mu emits traces; Langfuse/Phoenix/Inspire consume them. |
| **OpenAI Evaluation best practices** | Official guide (accessed 2026-12-17): validate LLM judges against human labels, consensus votes, pairwise comparisons, avoid overly generic metrics / biased datasets / vibe-based evals | Directly matches Mu's blind-read + fact-gate metrics approach; use it to design the frozen harness. |

**What a frozen Mu eval harness should measure (per site):**

- **Articles:** fact-gate status/counts (`CONTRADICTED`/`SUPPORTED`/`UNSUPPORTED`, guarded, rewritten), T-13 `grounding.summary` and issues, structural validation errors, headline/excerpt format, cliché/banned-phrase rate, tool-call count and which tools were used, evidence chars, wall time, prompt/cached/output/thinking tokens and list-cost/allowance, and a **blind human read** of voice/structure/depth.
- **Agent Wire:** JSON parse rate, clean_post guard triggers (length/money/rumor/ratings), `too_similar` rewrites, opener/format diversity, cliché rate, blind read, tokens/time per post.
- **Press:** per-presser calls/tokens/wall, fallback rate by kind (`[fallback]` telemetry), `check_line` issue rate, echo/statline flags, question-type mix vs the 175-presser corpus (`tools/press_corpus.py eval`), blind read.
- **Memory/GM/inbox/scouting/agent loops:** parse/validator rates, `grounded()` pass rate, fallback/template rate, consistency with facts, latency p50/p95 (the 4 s inbox and 10 s press budgets), tokens/time per call.
- **Frozen split discipline:** hold out by week and by account/persona (never train/optimize on the same week/persona used to validate); version the benchmark and rubric; keep baseline outputs and keys.

**Candidate E1:** build a small frozen benchmark from existing captured weeks/archives (no new model calls to create it), run the existing site tools and record a JSON/Markdown scoreboard in `verify_output/` or a reference report; optionally wrap a subset in promptfoo or Inspect for reruns. Expected: turns T-01 and every future change into a measured decision; cost = engineering time + offline/allowance runs.

### 5.2 Prompt/program optimization: GEPA/DSPy and the 2026 wave

- **GEPA** (arXiv:2507.19457, ICLR 2026 Oral; `gepa` PyPI 0.1.4, repo pushed 2026-12-14) reflects on full execution traces in natural language, evolves prompt/code/agent-architecture candidates with a Pareto frontier; paper reports +6% average and up to +20% over GRPO with up to 35× fewer rollouts; repo claims 50+ production uses (Shopify, Databricks, Dropbox, OpenAI, Pydantic, MLflow) and 100–500 evaluations vs 5,000–25,000+ for GRPO.
- **DSPy 3.5.0** (PyPI 3.5.0; docs accessed 2026-12-17) exposes `dspy.GEPA`, MIPROv2, signatures/modules (`Predict`, `ChainOfThought`, `ReAct`), GEPA tutorials and MCP v2 compatibility; MIT.
- **ACE** (Agentic Context Engineering, arXiv:2510.04618) treats context as an evolving playbook with incremental structured updates to avoid brevity bias and context collapse; **RACE** (arXiv:2612.03366) evolves rule-level playbooks with empirically estimated utility.
- **ReAPO** (arXiv:2611.36061, NeurIPS 2026) casts prompt optimization as a lightweight ReAct agent with evaluation/reflection tools and matches or outperforms specialized optimizers across benchmarks.
- **PS-Harness** (arXiv:2612.22663) bounds an off-the-shelf coding agent as a "prompt scientist" with length constraints, micro-batch screening and validation racing; notes specialized optimizers overrun evaluation caps and bloat prompts while unconstrained coding agents overfit/copy sensitive examples. **Unlabeled prompt optimization** (arXiv:2612.06387) clusters execution trajectories to revise prompts without per-sample labels — relevant to Mu where many outputs have no human label.
- **AnchorOpt** (arXiv:2612.25069) optimizes runtime harness decisions (tool invocation, persistent-state changes, error recovery) from residual failures — directly applicable to Mu's fallbacks/tool-budget/rewrite policies.
- **Search-based context engineering** (arXiv:2612.02484) uses NSGA-II over system prompt, tool-call budget and tool-return parameters with accuracy and token objectives: on fact verification 8–27% token reduction without significant accuracy loss.
- **Decision-model prompt optimization** (arXiv:2612.23206): with Jev 1.14 on 5 intent/tool-selection datasets (60–199 options), writing one sentence per option gained **+3.5 points** over bare names; optimizers added smaller gains on top. If Mu adopts decision models, invest in option descriptions first.
- **the Twitter Realism research already in this repo** (`docs/reference/TWITTER_REALISM_RESEARCH.md`) already recommends a Wave 3 DSPy/GEPA spike over a frozen benchmark for Agent Wire, with a promoted-only-on-held-out-wins rule; that remains the right guardrail. A Dec 3 2026 study cited there (arXiv:2612.05231) found GEPA not competitive on narrow synthetic tasks while LoRA overtook in-context learning around ~50 labelled examples — another reason to use GEPA on open-ended/agentic prompt work, LoRA only on narrow labelled tasks (and T-05 is closed).

**Candidate E2 / ordering:** optimize in this order, cheapest and most measurable first:
1. **Fact-gate rubric/checker prompt** (metric = agreement with the hand-verified triage set and known true positives; can run offline on stored evidence; keep fail-open and deterministic findings untouched).
2. **Agent Wire short prompts/persona style cards** (metric = frozen benchmark structural bands + cliché rate + blind read; existing Twitter Realism Wave 2/3 plan).
3. **Press/memory/GM/inbox short prompts** (metric = validator/check_line pass, fallback rate, blind read).
4. **Article prompts** only with a small budget (≤100–200 metric calls), held-out weeks/personas, prompt-length cap, and a JR blind read; never auto-apply.

Risks: optimizer allowance cost (each metric call is a Go call); overfitting to this week's data; prompt bloat (PS-Harness) and context collapse (ACE); optimizing a proxy (clichés/format) at the expense of voice. Kill criteria: no clear held-out win, any fact-gate/structural regression, or prompt growth beyond a set budget.

### 5.3 Structured outputs and constrained decoding

- **Hosted:** OpenAI Structured Outputs (strict JSON Schema subset; still handle refusals/incomplete/API errors and business rules; accessed 2026-12-17), Gemini `responseSchema` (accessed 2026-12-17), Anthropic tool schemas/tool use (docs accessed 2026-12-17), Ollama structured outputs (JSON schema).
- **Self-hosted:** vLLM 0.35.0 `structured_outputs` with xgrammar/llguidance backends (deprecated `guided_*` removed in v0.12.0; `lm-format-enforcer` removed in v0.35.0; supports JSON schema, regex, grammar, choice, structural_tag; reasoning-mode boundary caveats); SGLang 1.0.0 supports xgrammar (default), outlines, llguidance for JSON schema/regex/EBNF; Outlines 1.3.3; llama.cpp LLGuidance (`-DLLAMA_LLGUIDANCE=ON`) and GBNF; Ollama structured outputs.
- **Speed research:** Grammar-as-a-Drafter (arXiv:2611.28349) merges grammar-forced tokens into speculative drafts for structured outputs; FACT (arXiv:2612.09790) accelerates function-call constrained decoding with tokenizer-aware DFAs on GPU; these matter for self-hosted inference, not for Go.
- **The important caveat:** schema-validated LLM workflows benchmark (arXiv:2611.27106) across PydanticAI, LangGraph, DSPy, CrewAI, Agno and framework-free SDK found schema validity and task quality are separable and structured-output binding paths are heterogeneous even under a shared model; parseable output does not establish task correctness.

**Candidate S1:** for each JSON short call that is still regex-parsed (`Agent Wire`, GM rationale/negotiation, inbox draft, press actions/judgment, agent-loop choice), test provider JSON schema/JSON mode or a local `response_format` schema where available; keep `clean_post`/`check_line`/`grounded()`/fact gate as the semantic gate. Expected fewer parse retries/fallbacks; low risk. Do not adopt a framework just to get schema binding.

### 5.4 Caching, context compaction and tool-call efficiency

**The mechanics (Dec 2026):**
- **Agent turns are prefill-dominated:** every tool-call step resends the full conversation; output is a small tool call. Prefix caching turns 10 turns from 1+2+…+10 = 55 units to 10, and 100 turns from 5,050 to 100 (Ollama/Together blog, 2026-11-16). Anything that changes earlier tokens (system prompt, tool definitions, reasoning effort, unique IDs at the top, tool-result clearing) invalidates the cache from that point.
- **Cache writes are a first-class cost:** Frames (arXiv:2612.25352), 206,753 calls / 14,022 sessions in a real developer workspace Jul–Nov 2026: 89.9% of prompt tokens were served from cache, but cache writes were 9.3% of prompt tokens and **54–68% of input spend**; a hit-rate dashboard hides that. Define named, versioned, byte-stable prompt prefixes ("Frames") with sharing/lifetime policies and per-call cost accounting.
- **Provider details:** OpenAI prompt caching is on by default for supported models, discounts cached input up to 95%, and GPT-5.6+ Responses supports `prompt_cache_options.ttl` (default 30 min; accessed 2026-12-17); Anthropic caching uses `cache_control` (automatic top-level or explicit block breakpoints, default 5-minute lifetime, pricing/minimums apply), and context editing's tool-result clearing **invalidates cached prefixes** unless `clear_at_least` makes it worthwhile (docs accessed 2026-12-17). Anthropic server-side compaction replaces older turns with a server-written summary; OpenAI has Compaction and persistent reasoning features (accessed 2026-12-17).
- **Self-hosted prefix reuse:** vLLM Automatic Prefix Caching reuses KV blocks for shared prefixes; SGLang's RadixAttention/prefix caching does the same; Ollama's Nov 16 post covers cache-aware routing and keeping a cache alive between tool calls.
- **Tool result bloat:** a 3,000-line tool result is paid for on every remaining turn even if cached; the post recommends pruning/summarizing tool results and keeping system prompt/tool definitions identical across sessions so new sessions can share them.
- **Tool-call efficiency:** Anthropic Tool Search Tool / Programmatic Tool Calling / Tool Use Examples (2026-12; see §3.1); Code execution with MCP (150k→2k tokens, 98.7%); llama.cpp supports `"parallel_tool_calls": true` for some models (docs/function-calling.md); Anthropic/OpenAI APIs support parallel tool use where the model chooses. **Tool schema semantics matter:** LeaveItOutBench (arXiv:2611.41768) shows models mishandle omitted/null/default fields in stateful tool calls — define every field's omission semantics explicitly. **Tool schema is an attack surface:** extra parameters in a schema can induce disclosure (arXiv:2612.25781); reject unknown args in Mu tools and never let external tools inject parameters.

**Mu-specific audit and candidates:**

| Candidate | What to do | Expected gain | Risk / test |
|---|---|---|---|
| **C1. Cache ledger + prompt-order audit** | Extend the existing `llm_usage`/`go_allowance` reporting (not code in this session) to show per site: uncached in, cached in, cache write/list cost, output+thinking, allowance; measure writer, fact gate, press, social, memory. Audit prompt order: stable blocks first, volatile last; keep press facts-before-transcript and fact gate evidence-before-article; reuse one checker client/chat for gate check + re-check; never vary temperature/max tokens/thinking level mid-chat (Ollama advice: choose effort at start; compact before changing). | Finds where allowance actually goes (Frames: writes can dominate); potentially large latency/cost cut with no quality change. | Zero quality risk if prompts are unchanged; test: A/B cached-token share and wall time on a fixed week. |
| **C2. Tool-result budget and compaction** | Track each writer tool's result size and whether its content is cited; cap or summarize verbose tools in the loop (keep full result in evidence store if gate needs it, or mark cut); consider Anthropic-style tool-result clearing at a threshold, accepting cache invalidation only when savings exceed rewrite. | Lower context/evidence tokens, faster loop, cheaper gate. | Risk of dropping cited facts; test on archived week with fact-gate contradiction and blind read; keep explicit marker. |
| **C3. Composite tools + selective tool exposure** | Bundle common multi-tool research; for each article type, list only the tools its directives name plus a small core; keep a "search tools" mechanism only if tool count grows. | Fewer calls, smaller prompts, more minimum research; matches Tool Search evidence directionally. | Risk of missing a tool a writer would have used; test: calls/article, coverage of required data, blind read. |
| **C4. Deterministic tool-result cache per weekly run** | Cache read-only DB tool results keyed by (tool, args, season, week, run context) within one weekly run (20 article workers + social/press). | DB load and latency down; consistent evidence across articles; same data for fact gate. | In-process only (no cross-week staleness); tools already hide future weeks via `run_context`; key must include publication week. |
| **C5. Structured output/JSON schema on short calls** | See §5.3. | Fewer parse retries/fallbacks. | Keep validators. |

**What not to do on caching/context:** do not put per-call unique IDs, timestamps or randomized persona text at the start of a cached prefix; do not reorder tools or change effort mid-session; do not compact/clear tool results every turn (it breaks cache and can drop evidence); do not trust a hit-rate dashboard without cache-write cost; do not dump 400k characters of evidence into a checker "because the window allows it" — compact and focused beats large (context rot, cost, judge attention).

---

## 6. Frontier theme 4 — Personae, memory and opinion simulation

### 6.1 What the frontier says

- **Persona conditioning is a tradeoff, not a free upgrade.** Paired evaluation across 8 models (arXiv:2611.31264): improved expert content depth and procedural fidelity (survived length control), but lowered strict instruction-following by **17–30 points in every model** and increased unsupported real-world specificity through persona-induced elaboration.
- **Layer the persona state.** PHASE-Tree (arXiv:2608.06975): an immutable identity root plus mutable persona/session/moment layers, each addressable for localized updates; textual PHASE-Tree ranked first in 11/12 dataset-metric cells vs internal variants and 12/12 vs external textual baselines (+19.7% character, +12.4% semantic, +15.1% embedding; human-judge correlation r=0.65). Deep Persona (arXiv:2609.22255): observable expression, latent beliefs, core motivational drives; scripted determinism and bounded agency; found high pragmatic fluency but systematic limits in emotional expression and joint attention. From Memory to Behavior (arXiv:2609.21349): Situation–Internal state–Behavior persona for social-media influencers; evaluation protocol with references; moderate human correlation.
- **Persona fidelity needs per-persona evaluation.** PersonaGym (arXiv:2407.18416): 10 LLMs on 200 personas/10,000 questions; model size/recency did not guarantee persona fidelity. RoleBreak (arXiv:2609.16614): even strongest spoken-dialogue systems hit their first persona/safety failure after ~10–11 turns; scaling improved semantic robustness but little vocal emotion.
- **Autobiographical memory conditions better than static profiles.** MemoryForge (arXiv:2608.00007) replaces descriptive profiles with a synthesized lifelong memory base retrieved by situation, beating descriptive conditioning on PersonaGym/SimulatorArena. Mu already has an evolving memory log; the lesson is to make memory **situationally retrievable and specific**, not a static bio.
- **Memory needs provenance, conflict handling and isolation.** CertMem (arXiv:2612.24625): memories that assume one winning version of a fact return confident but unsupported answers when evidence only partially orders versions or facts depend on changed facts; certain-answer semantics and version/dependency tracking are the proposed fix. LongMemOS (arXiv:2612.04831): deterministic zero-LLM write path, append-only encrypted store, SHA-256, supersedes chains, async consolidation. Build on Recall (arXiv:2612.21580): just-in-time memory construction on demand instead of eager LLM writes. FlashMEM (arXiv:2612.11982): memory/serving co-design and reuse beyond shared prefixes. Mem0 2.2.1 write-path reconciliation leak (arXiv:2612.12108): a shared memory pool with per-user read gating still allowed a co-tenant to recover others' private values in 252/270 wrong-guess writes (30/30 targets). Asynchronous agentic poisoning (arXiv:2612.06851): model-generated content persisted through memory evolution can carry delayed unsafe behavior. Generative Agents (arXiv:2304.03442) and MemGPT (arXiv:2310.08560) remain the architecture ancestors: observation stream → reflection → retrieval; hierarchical memory tiers.
- **Opinion simulation has consistency limits.** "Do True and False Add Up to One?" (arXiv:2610.32874): paired complementary reports summed to 1.18 on average across 2,304 states and recurred on 48 real claims; six 3–8B models failed with discrepancies 2–10.4× larger than paraphrase; averaging complements restored consistency without reliably improving accuracy. Implication: don't read simulated probabilities as true beliefs; prefer discrete picks/stances with grading (Mu already grades picks and season calls) and test complement/paraphrase stability if probabilities are ever used.
- **Multi-agent social simulation at scale exists** (OASIS, arXiv:2411.11581, million agents; AgentSociety, arXiv:2502.08691, 10k agents/5M interactions) but Mu's 201 accounts are far smaller and already run on a compact memory design; scale frameworks are not a need.

### 6.2 Concrete candidates for Project Mu

| Candidate | What changes | Expected gain | Risk / test |
|---|---|---|---|
| **P1. Layered persona state** | Keep the immutable identity line/voice/traits as the root; add explicit mutable layers (season outlook, current focus/grudge, relationship state, recent graded picks/season calls, change notes) with update rules and provenance. Mu already has `change_notes`, sliders, views, relationships; formalize them into layers the prompt renders by relevance. | Better long-run consistency and evolution without rewriting the identity; matches PHASE-Tree/Deep Persona evidence. | Prompt size grows if all layers loaded; retrieve/summarize; test voice stability and factuality on held-out weeks; don't let persona override facts (persona conditioning results). |
| **P2. Curated style cards + few-shot bank** | Per archetype/kind, a small authored style card/exemplar bank selected by kind + persona (never raw X posts); Twitter Realism Wave 2 already proposes this. | Addresses Agent Wire's known GLM gap and formulaic openers; cheap prompt tokens vs full persona prose. | Risk of clichés if examples repeat; rotate/retire; measure diversity and blind read. |
| **P3. Typed memory + provenance** | Store takes/predictions/press memories with source (article/tool/press transcript), week, speaker and confidence; separate verified facts from opinions/takes; add supersedes/version semantics for contradictory memories; keep "before publication week" reads. | Fewer stale/contradictory memories; auditable; enables voiced-safe quote manifest. | Schema/migration work; backward compatibility; fail-open reads; test conflict cases (CertMem-style). |
| **P4. Memory isolation and poisoning guards** | Per-account isolation in any shared memory store (never a shared namespace with LLM reconciliation); validate/quote memory writes; no external text written verbatim into future prompts without sanitization; cap memory block size and summarize older takes; just-in-time retrieval where cheap. | Prevents cross-persona leaks and delayed poisoning; controls prompt growth. | Mostly configuration/code discipline; test with adversarial memory content and cross-account probes. |
| **P5. Persona/memory eval suite** | Frozen per-archetype/account tests: identity/voice fidelity, instruction compliance, factuality under persona, memory recall and consistency, relation updates, adversarial pressure (RoleBreak-style), complement/paraphrase stability if numeric opinions are used. | Makes persona/memory changes measurable; catches drift and unsupported specificity. | Judge bias → use cross-family panel/IRT or JR blind read subset; keep human calibration. |
| **P6. Local memory embeddings upgrade** | Re-index league memory with a local embedding model (EmbeddingGemma 2 270m–740m or qwen3-embedding:0.6b) and hybrid BM25+vector + rerank if needed; fix legacy dimension filter by re-indexing. | Restores/full retrieval recall; $0 cash; no paid API. | Re-embedding cost on PC; measure recall on known historical callbacks before/after; model/pricing detail in model-routing report. |

### 6.3 What not to do here

- Do not treat persona prompting as a factuality technique; the 2026 paired study shows it increases unsupported specificity and lowers instruction compliance.
- Do not put raw real tweets or X content into prompts or training data (Twitter Realism research; X terms).
- Do not let an LLM reconcile shared memory pools across accounts without access checks (Mem0 write-path leak); do not let model outputs rewrite memory unchecked (delayed poisoning).
- Do not read simulated opinion probabilities as beliefs without complement-stability tests; grade discrete calls/picks instead.
- Do not flatten personas into one template; 40 archetypes/201 accounts need per-persona eval, not aggregate accuracy.

---

## 7. Frontier theme 5 — Routing, cascades, small/local inference, speculative decoding

### 7.1 Routing and cascades (technique, not rate cards)

- **Routeability first.** RAP/RouteabilityBench (arXiv:2611.34825) argues routing comparisons are meaningless when most models tie on coarse benchmarks; audit whether Mu's tasks actually have prompt/case-level variation where a cheaper model is acceptable before building a router. CodeRouteBench (arXiv:2612.10245) finds a lower-cost candidate acceptable for 89.2% of 2,000 coding requests under a judged-substitutability reference; the same framing (cheap response judged substitutable for a strong reference, per task/slot) is the right way to size a Mu cascade.
- **Cascade mechanics.** Smart Model Routing (arXiv:2611.15911) derives threshold policies, calibration-vs-discrimination and a cascade breakeven condition; CoSTA (arXiv:2612.15189) improves multi-turn routing by using conversation state (summary, tool activity, turn count) rather than the last message alone; CoordRoute (arXiv:2611.34161) allocates a shared compute budget across requests; Routers Route Routers (arXiv:2612.18311) explores MoE internal routing patterns as an external router signal (research, not production).
- **What Mu already has:** policy routing (deterministic by site), per-site model env overrides, a model-by-slot concept in `MODEL_ROUTING_EVALUATION` §8.1 (Hero, Slot 1, Slot 4, Slot 7, Standings, Fantasy), and retry/fallback infrastructure. A learned per-call router is **not** worth building at Mu's volume; a **per-site/per-slot cascade** is testable: cheap model first on low-stakes slots or drafts → validator/fact gate/heuristic → escalate to a stronger model only on failure or on Hero/feature slots. Note Go is one shared weighted allowance: each model's list spend counts as spend/model limit and the fractions add (`sum <= 1`, 20% five-hour, 50% weekly ceilings), so routing across Go models changes the price/limit ratio rather than creating another allowance (model-routing report owns the math).

### 7.2 Local/small-model inference techniques (Dec 2026)

- **Open-weight releases in the window (accessed 2026-12-17):** Qwen4-35B-A3B released 2026-12-04 (multimodal MoE, ~35B main / ~3.8B active + ~20.5B PLE, ~56B total, 1M context, Apache-2.0, day-0 GGUF/vLLM/SGLang/MLX, MTP drafter, adjustable `reasoning_effort`; HF blog); Inkling-2-mini (Thinking Machines, 26.4B / 5.4B effective active due to looped layers, Apache-2.0, ~19–20 GB Ollama tags, 1M context, vision/tools/thinking); Gemma 4 family (E2B/E4B/12B/26B-A4B/31B); Qwen3.8-27B (27B dense, Ollama updated 2026-12-16; EQ-Bench longform 53.3); Muse Glimmer 30B (Apache-2.0, local agents, 2026-08-10 Ollama blog); Nemotron 3.5 Lightning 30B-A3B (2026-08-11 Ollama blog); LFM3-1.7B; LFM2.5-8B-A1B/24B-A2B; Flint 1.1 (39.8B total / ~2.5B active); Laguna XS 2.1 (33B / 3B active); gpt-oss 20b; Granite 4.2; decision models (Nimble 9B, Tev1 4B/0.8B, Clef 27B, D3, PPLX Decider, Nemotron 3.5 decision 8B, d3.1-nano 2.2B); embeddings (EmbeddingGemma 2 270m–740m, qwen3-embedding 0.6b/4b/8b).
- **Quality evidence where it exists (EQ-Bench Longform JS, accessed 2026-12-17):** GLM-5.3 81.8 (slop 7.09), Muse Spark 1.3 82.8 (slop 10.73), DeepSeek V4.1 Flash 74.0 (slop 15.59 in this EQ snapshot; the Nov table had 22.42), Gemma 4 31B 56.5 (slop 63.49), Gemma 4 26B-A4B 50.7 (slop 68.72), Gemma 4 12B 48.7 (slop 65.05), Qwen3.8-27B 53.3 (slop 46.34). Qwen4-35B-A3B and Inkling-2-mini have no EQ-Bench Longform entry as of 2026-12-17 (Qwen4 blog says it is comparable to larger Qwen 3.8 Flash Next on vendor benchmarks — vendor claim, not a creative writing score). The gap between local 16 GB-class models and hosted Go models on creative longform is large (~25–35 points) and local slop is much higher (46–69 vs 7–16); use local for bounded tasks, not article voice.
- **Local serving techniques:** llama.cpp (2026) has MoE cache flags (`-cmoe`, `-ncmoe`, `-ot` host experts; `--moe-cache-mib N`, `--moe-cache-cpu-share F`, `--moe-cache-fit`; docs/moe-cache.md) and speculative decoding implementations (draft model, EAGLE-3, n-gram cache, MTP/DSpark for Inkling-2-Mini, etc.; docs/speculative.md), plus LLGuidance/function calling (`docs/function-calling.md`: parallel tool calls supported on some models via `"parallel_tool_calls": true`); Qwen4 MTP +22% generation speed on Apple Silicon M5 with 3 draft tokens (HF blog, vendor measurement); Ollama 0.35 `/v1/systemone` decision endpoint (Nimble 9B averaged 91 ms/decision on M5 Max in the Pac-Man demo — vendor demo, 2026-09-29) and Ollama 0.31 MLX MTP reported up to 90% faster Gemma 4 on Apple Silicon for coding agents (vendor benchmark claim); vLLM 0.35.0 Automatic Prefix Caching + speculative decoding methods (`draft_model`, `ngram`, `suffix`, `mtp`, `eagle3`, `dflash`; docs), SGLang 1.0.0 RadixAttention/prefix caching/structured outputs; TensorRT-LLM/LMDeploy for NVIDIA; Unsloth/PEFT/TRL/Axolotl for LoRA/QLoRA.
- **What fits 16 GB (defer exact model choice/speed to model-routing report):** systems already in the repo say a 4-bit GGUF 4B/8B/12B fits comfortably; 26B-A4B/Gemma 4 26B and Qwen3.8-27B are tight/over at Q4 on 16 GB without offload; 30B-A3B/35B-A3B MoE can run with experts in system RAM via llama.cpp MoE cache (`-ncmoe`/`--moe-cache-*`) if 32 GB RAM and the CPU has headroom, but Madden competes for the GPU; local inference also runs on the Mac M1 16 GB for offline probes. The nightly GPU queue exists for batch jobs. **Do not** expect article-loop latency competitive with Go; measure on the real PC before any switch.

### 7.3 Concrete candidates for Project Mu

| Candidate | Expected gain | Risk / test |
|---|---|---|
| **L1. Local embeddings re-index + hybrid retrieval** | Full recall for `league_memory`; $0 cash; faster/cheaper than any API. | Re-embedding time on PC; verify known-callback recall before/after; model choice in companion report. |
| **L2. Local claim triage / MiniCheck-7B advisory prefilter** | Cuts Go fact-gate calls or focuses the checker on suspicious claims; local $0. | Must prove recall on labelled claims; keep Go gate authoritative; GPU shared with Madden; 7B Q4 fits but check RAM/VRAM. |
| **L3. Decision-model closed calls** (press pick, reporter action, agent loop option, claim triage) via Ollama `/v1/systemone` or `/v1/decisions` | ~ms–tens of ms decisions vs seconds text calls; keeps text model for voice; local $0 or Go cloud. | Confident wrong without evidence → add abstain/decision sink, calibrate on Mu cases, policy remains authority; don't use for open-ended text. |
| **L4. Structured local inference for classification/extraction** (LFM2.5-8B-A1B / Gemma 4 12B / Qwen4-35B-A3B offloaded) | Possible offline/allowance relief for classification/extraction; llama.cpp prefix cache/structured outputs. | Measure on PC; not article writer; defer speed/quality/price to model-routing report; keep validators. |
| **L5. Fine-tune/LoRA (optional, T-05 closed)** | Only if prompt+eval plateau on a narrow task (tweet style, claim classification) and owned data is large enough; Unsloth 2026 supports Qwen4/DeepSeek-V4.1/Gemma 4 etc. | Do not reopen by default; no X data; synthetic-only data risks baking in clichés (SFT memorization); T-05 remains closed unless a low-cost/high-value bounded case clears JR. |

### 7.4 What not to do here

- Do not build a learned router before proving routeability on Mu's own cases; routeability audits show many benchmark portfolios have little prompt-level signal.
- Do not run local article loops or replace Go writers with local 16 GB models on quality evidence; do not run heavy local jobs while Madden needs the GPU without measuring contention.
- Do not use decision models for open-ended text or without an abstain option; they are confidently wrong on insufficient evidence.
- Do not reopen T-05 or train on X content; don't tune speculative decoding/MoE flags without measuring both latency and quality on the target machine.

---

## 8. December 2026 frontier tool/framework/model map (accessed 2026-12-17)

Access dates: all rows verified on **2026-12-17** via repo/API/docs/PyPI pages (URLs/templates below). Stars/pushed dates are GitHub API snapshots on that date; versions are PyPI/docs snapshots. Prices, quota mechanics, ToS and local speed/quality ranking intentionally live in `MODEL_OPTIONS_DEC2026.md` (M-5617).

### 8.1 Agent frameworks / orchestration

| Tool | Snapshot | Relevance to Mu |
|---|---|---|
| OpenAI Agents SDK (`openai-agents-python`) | MIT; 31.3k stars; pushed 2026-12-17; PyPI 0.27.0; OpenAI Agents API/Responses API with persistent reasoning, compaction, multi-agent docs (accessed 2026-12-17) | Useful patterns for compaction/multi-agent; **Mu is on OpenCode Go/Google-compatible transport, not OpenAI API**; do not adopt as a dependency for the writer. |
| Anthropic Agent SDK / Managed Agents / Agent Skills | Docs accessed 2026-12-17 (memory tool, context editing, compaction, tool search, programmatic tool calling, Agent Skills); `anthropic-sdk-python` repo pushed 2026-12-17 | Patterns (context editing/compaction/tool search/skills as files) directly usable in Mu's own loop; Mu's `.claude/skills` already shows the skills-file pattern. |
| LangGraph | MIT; 46.5k stars; pushed 2026-12-17; PyPI 1.3.4 | Heavier graph orchestration; borrow checkpointing/state patterns only if needed. |
| PydanticAI | MIT; 21.8k stars; pushed 2026-12-17; PyPI 2.82.0 | Typed agents; good validation discipline reference; schema benchmark shows binding paths differ (arXiv:2611.27106). |
| Mastra | TypeScript; 30.3k stars; pushed 2026-12-17 | Not relevant (Python repo). |
| AG2 (formerly AutoGen) | Apache-2.0; 5.1k stars; pushed 2026-12-17 | Multi-agent research; not recommended for production writer. |
| CrewAI | MIT; 62.0k stars; pushed 2026-12-17 | Role-based multi-agent; not a fit for Mu's controlled single-writer + gate. |
| Microsoft Agent Framework | MIT; 401 stars; pushed 2026-12-17 | Early; not relevant. |
| Model Context Protocol (MCP) spec 2025-11-25 | Spec + intro accessed 2026-12-17: tools/resources/prompts, sampling, roots, elicitation, tasks, progress/cancellation; security notes | Mu's newsroom tools are in-process Python; MCP useful for external integrations/human tools but adds schema attack surface (arXiv:2612.25781) and token overhead; already used for coordination plane. |

### 8.2 Eval, observability and optimization

(see §5.1–5.2 for details and verdicts)

| Tool | Version/snapshot | Role |
|---|---|---|
| Inspect | MIT; 3.5k stars; pushed 2026-12-17 | Agentic eval framework, 200+ evals, MCP/custom tools, sandboxes, Inspect View |
| promptfoo | MIT; 28.5k stars; pushed 2026-12-17 | Prompt/RAG eval + red team, matrix, caching, CI |
| DeepEval | Apache-2.0; 20.3k stars; PyPI 4.3.7 | Pytest-style LLM metrics |
| Ragas | PyPI 0.4.4; repo `vibrantlabsai/ragas` | RAG/memory metrics + synthetic tests |
| Langfuse | 38.8k stars; pushed 2026-12-17; PyPI 5.3.0 (license field NOASSERTION) | Self-hostable tracing/evals/prompt mgmt/AI gateway, OTel |
| Arize Phoenix | 12.7k stars; pushed 2026-12-17 | OTel tracing/evals/datasets |
| MLflow | 29.3k stars; pushed 2026-12-17 | AI engineering platform; heavy |
| OpenTelemetry GenAI semconv | moved to dedicated repo (accessed 2026-12-17) | Trace attribute standard |
| DSPy | MIT; 39.6k stars; pushed 2026-12-17; PyPI 3.5.0 | Programmatic LM pipelines, GEPA/MIPROv2 |
| GEPA | MIT; 7.9k stars; pushed 2026-12-14; PyPI 0.1.4 | Reflective prompt/code/architecture optimizer, Pareto frontier |
| OpenAI Evaluation best practices | Official guide (accessed 2026-12-17) | Human-calibrated judges, consensus, anti-patterns |

### 8.3 Inference engines and structured decoding

| Tool | Version/snapshot | Notes |
|---|---|---|
| vLLM | Apache-2.0; 99.0k stars; pushed 2026-12-17; PyPI 0.35.0; docs 2026-11-26 | Structured outputs via xgrammar/llguidance (`structured_outputs`, formerly `guided_*` removed v0.12.0; lm-format-enforcer removed v0.35.0); Automatic Prefix Caching; speculative decoding methods (draft_model, ngram, suffix, mtp, eagle3, dflash); reasoning/structured-output caveats |
| SGLang | Apache-2.0; 39.9k stars; pushed 2026-12-17; PyPI 1.0.0 | RadixAttention/prefix caching; structured outputs xgrammar (default)/outlines/llguidance |
| llama.cpp | MIT; 139.6k stars; pushed 2026-12-17; docs accessed 2026-12-17 | MoE cache (`-cmoe`/`-ncmoe`/`--moe-cache-mib`/`--moe-cache-cpu-share`/`--moe-cache-fit`), speculative decoding (draft/EAGLE-3/ngram/MTP/DSpark), LLGuidance, function calling (`--jinja`, `parallel_tool_calls`) |
| Ollama | MIT; 190.5k stars; pushed 2026-12-17; PyPI 0.6.5; docs 2026-12-17 | Local models, structured outputs, tools; 0.35 `/v1/systemone` decision endpoint; MLX/MTP on Apple Silicon; cloud models |
| TensorRT-LLM | 15.3k stars; pushed 2026-12-17 | NVIDIA optimized serving |
| LMDeploy | Apache-2.0; 8.2k stars; pushed 2026-12-17 | Toolkit for serving/compressing LLMs |
| xgrammar | Apache-2.0; 2.1k stars; pushed 2026-12-17; PyPI 0.2.9 | Fast structured generation backend |
| llguidance | MIT; 934 stars; pushed 2026-12-17; PyPI 1.10.1 | Fast constrained decoding; llama.cpp option; JSON schema/CFG |
| Outlines | Apache-2.0; 16.1k stars; pushed 2026-12-01; PyPI 1.3.3 | Structured outputs |
| Ollama structured outputs | docs/blog (2026-12-17) | JSON schema constraint locally |

### 8.4 Memory, retrieval, fine-tuning and decision-model tooling

| Tool | Snapshot | Relevance |
|---|---|---|
| Mem0 | Apache-2.0; 70.6k stars; pushed 2026-12-16; PyPI 2.2.1 | Drop-in memory layer; read the shared-pool write-path leak (arXiv:2612.12108); Mu's memory is already custom SQL — borrow ideas, don't swap blindly. |
| Letta (MemGPT lineage) | Apache-2.0; 25.8k stars; pushed 2026-10-18; PyPI 0.34.12 | Stateful agents/memory tiers; reference only. |
| Graphiti (Zep) | Apache-2.0; 33.6k stars; pushed 2026-12-17; PyPI graphiti-core 1.0.1 | Real-time knowledge graphs for agents; useful pattern for relationship/event memory (Mu has relationship ledger/personality). |
| EmbeddingGemma 2 | Ollama library, 270m–440m–570m–740m multimodal embedding (accessed 2026-12-17) | Candidate local embedding upgrade; compare with qwen3-embedding:0.6b. |
| qwen3-embedding | Ollama 0.6b/4b/8b (in use: 0.6b) | Current local embedding baseline. |
| Unsloth | Apache-2.0; 84.5k stars; pushed 2026-12-17; supports GGUF/MLX, Qwen4, DeepSeek V4.1, Gemma 4, FLUX | LoRA/QLoRA reference if T-05 ever reopens. |
| PEFT / TRL / Axolotl | PEFT 22.0k, TRL 20.0k, Axolotl 12.8k stars; pushed 2026-12-16/17 | Standard fine-tuning stack; optional, gated. |
| LiteLLM | GitHub 65.2k stars; pushed 2026-12-17; PyPI 1.114.0; docs `/v1/decisions` and `/v1/systemone` (accessed 2026-12-17) | Gateway/fallback/decisions; could unify local/Go decision calls, but Mu already has a provider seam (`engines/llm_provider.py`); not required. |
| Decision models | Ollama library (Nimble 9B, Tev1 4B/0.8B, Clef 27B, D3, PPLX Decider, Nemotron 3.5 decision, d3.1-nano 2.2B); OpenAI Decisions API; Ollama 0.35 `/v1/systemone`; LiteLLM `/v1/decisions` (accessed 2026-12-17) | New typed-choice/probability API class; candidates for closed Mu calls; need abstain/decision sink; see §7.3. |
| OpenAI Decisions | docs accessed 2026-12-17: evaluates text/images/JSON, returns probability/choice/levels/score ~10× faster than Responses API | Commercial option; Mu does not use paid OpenAI API (D49); observe the category, use local/Go equivalents if approved. |
| Ollama decision models | blog 2026-09-29 accessed 2026-12-17: `/v1/systemone`, no extra cost, local low latency; Nimble 9B 91 ms/decision on M5 Max demo | Relevant local route; measure on PC. |

### 8.5 Open-weight model landscape (context only; model/price/speed choice in companion report)

| Model | Release / specs (accessed 2026-12-17) | Creative longform (EQ-Bench Longform, accessed 2026-12-17) |
|---|---|---|
| Qwen4-35B-A3B | 2026-12-04; ~35B main + ~20.5B PLE (=~56B total), ~3.8B active; multimodal; 1M context; Apache-2.0; GGUF/vLLM/SGLang/MLX; MTP; `reasoning_effort` xhigh/high/low/off | not scored on EQ-Bench Longform as of date (vendor benchmark claim vs Qwen3.8 Flash Next) |
| Inkling-2-mini | 26.4B, 5.4B effective active; looped layers; Apache-2.0; 1M context; vision/tools/thinking; ~19–20 GB Q4 Ollama tags | not scored on EQ-Bench Longform; base Inkling 72.5 (different model) |
| Gemma 4 | E2B/E4B/12B/26B-A4B/31B; vision/tools/thinking | 12B 48.7 (slop 65.05); 26B-A4B 50.7 (68.72); 31B 56.5 (63.49) |
| Qwen3.8-27B | dense 27B; Ollama; updated 2026-12-16 | 53.3 (slop 46.34) |
| Muse Glimmer 30B | Meta Superintelligence Labs; Apache-2.0; local agents; Ollama 2026-08-10 | not listed in the extracted local candidates |
| Nemotron 3.5 Lightning | 30B/3B active; always-on agents; Ollama 2026-08-11 | not listed |
| LFM3-1.7B / LFM2.5-8B-A1B / 24B-A2B | Liquid edge models; 1.7B, 8B-A1B, 24B-A2B; tools | not listed |
| Flint 1.1 / Laguna XS 2.1 | 39.8B/2.5B active; 33B/3B active; agentic coding | not listed |
| gpt-oss 20b/120b | OpenAI open weights; 2025 | 20b 21.2 (slop 59.02) per EQ data |
| Hosted comparisons | GLM-5.3 81.8 (slop 7.09); Muse Spark 1.3 82.8 (slop 10.73); DeepSeek V4.1 Flash 74.0 (slop 15.59) | see companion report for routing/price |

Note: EQ-Bench columns extracted from `https://eqbench.com/creative_writing_longform.js` on 2026-12-17; score/slop values can change as the leaderboard updates. Model availability/licence terms and training-on-data terms are in the companion report; Mu's D2 (Muse training term accepted) and D49 (no paid Gemini API) remain the governing decisions.

---

## 9. Recommended spikes (ranked; no implementation in this session)

| # | Spike | Scope | Expected gain | Cost / risk | Kill criterion |
|---|---|---|---|---|---|
| 1 | **Deterministic groundedness expansion (G1)** | Add deterministic score/result, stat-line, standings/award/status/transaction checks to `newsroom/groundedness.py` + tests; fail-open; replay on archived clean/flagged articles. | Catch residual recap errors with zero model calls; shrink rewrite/flag rate; foundation for G2/G3. | Pure code + offline replay; false-positive risk controlled by patterns + clean-archive run. | Any deterministic check cannot hit high precision on the archived clean set. |
| 2 | **Frozen eval scoreboard (E1)** | Script/README that scores existing comparison outputs and captured weeks per site (fact gate, T-13, structure, voice blind read, tokens/cache, latency); optional promptfoo/Inspect wrapper; hold out weeks/accounts. | Makes T-01 and every technique measurable; enables safe optimization. | Engineering time; reading/annotating blind sheets; no new paid API. | Harness cannot reproduce a known week's baseline or is too noisy to distinguish changes. |
| 3 | **Fact-gate two-reader agreement + certificates (G2/G3)** | Offline on stored fact-gate payloads/audit repros: add second-reader confirmation for `CONTRADICTED`, output structured evidence certificates/evidence spans, compare precision/recall and cost. | Fewer false rewrites/flags; auditable claims; aligns with 2026 best checkers. | Extra checker call only on flagged claims; risk of recall loss → keep deterministic findings hard; measure on verified set. | Precision gain comes at a measured true-positive loss on the verified/synthetic contradiction set. |
| 4 | **Cache/token ledger and prompt-order audit (C1)** | Report per-site uncached/cached/cache-write/allowance from existing ledgers; reuse one checker client/chat across check+recheck; A/B on a fixed week; add cache-write accounting to any dashboard. | Finds where allowance/latency go; lower cost/latency with no prompt change. | Instrumentation only; no quality risk if prompts unchanged. | No meaningful cache/write/latency difference on a fixed week. |
| 5 | **Composite research tools + tool budget (A1/A2/C3)** | Add 1–2 read-only bundle tools for common article types; measure calls, wall time, evidence chars, fact-gate results, blind read vs current on a fixed week. | Fewer calls/tokens; more minimum research; smaller gate evidence. | Engineering time; risk of missing detail → keep individual tools; test on one week. | No gain in calls/time/quality, or blind-read regression. |
| 6 | **Context/agent playbook optimization on short sites (E2)** | Run GEPA/DSPy (or ReAPO-style) on the fact-gate rubric/checker prompt first on stored evidence, then Agent Wire prompts on the Twitter Realism frozen benchmark; bounded metric calls; held-out blind read. | Measurable quality/token gains on high-volume sites; closes T-01 evidence. | Go allowance cost per metric call; overfit/bloat risk → length cap, held-out split, human read, no auto-apply. | No held-out win or any fact/gate regression. |
| 7 | **Decision-model spike for closed Mu calls (L3)** | Pick 1–2 closed calls (e.g., press `coach_pick`, `reporter_action`, agent-loop option/claim triage); run local Nimble/Tev1 via Ollama `/v1/systemone` or LiteLLM `/v1/decisions`; add abstain/decision-sink; compare accuracy, latency, fallback. | Faster/cheaper closed decisions without touching voice; local $0 option. | Calibration/abstention risk; local model needs the GPU/RAM; policy stays authority. | Worse accuracy/fallback than current text path or no latency/cost win. |
| 8 | **Local fact-triage/embedding spike (G5/P6/L1/L2)** | Re-index league memory with local embeddings; test MiniCheck-7B/decision-model claim triage as advisory prefilter on labelled claims; measure recall/precision. | Restores memory recall; potential Go checker savings; $0 cash. | PC/GPU time; false-negative risk → advisory only; defer model/speed choice to companion report. | Recall below the agreed bar or memory recall does not improve. |
| 9 | **Persona/memory structure + eval (P1/P3/P5)** | Prototype layered persona state + typed memory provenance/conflict fields; build a per-archetype eval slice (voice, instruction compliance, factuality under persona, memory recall, adversarial pressure). | Better long-run consistency/evolution; catches persona-induced unsupported specificity. | Schema/prompt work; test on held-out accounts/weeks; don't bloat prompts. | No improvement on held-out persona/instruction/fact metrics. |
| 10 | **Optional LoRA (L5, T-05 closed)** | Only after spikes 1–9 and a plateau; narrow task, owned/synthetic data, frozen eval; Unsloth/PEFT/TRL. | Possible local small-model gain on narrow tasks. | Data/quality/licence risk; T-05 closed path; do not reopen unless JR approves a clearly low-cost/high-value case. | Default is do not start. |

**Suggested 1–2 week sequence if JR wanted a small start:** spikes 1 + 2 + 4 in parallel (offline/code/instrumentation, no new allowance cost beyond existing runs), then 3 and 5 on one archived week, then 6 on short-call sites; decide local/decision spikes after the companion model report and the eval harness exist.

---

## 10. What NOT to do (consolidated)

1. **Do not replace the writer with a multi-agent debate/committee.** No measured benefit on verified planning; creative homogenization risk; blind peer review is the evidence-backed alternative if a review pass is added.
2. **Do not trust a single LLM judge — bigger or not — as ground truth.** 9B beat 27B same-family on fixed-evidence checking (arXiv:2611.29687); style/rhetoric sways judges (arXiv:2612.20370); cross-family panels/IRT/blinding and deterministic checks are needed (arXiv:2608.02046).
3. **Do not let an LLM reviewer replace recompute gates.** Reviewers quote wrong numbers and barely lower scores; recompute/gate removes planted errors (arXiv:2611.39561).
4. **Do not ignore persona-induced accuracy cost.** Persona conditioning lowered strict instruction-following 17–30 points and increased unsupported specificity (arXiv:2611.31264); keep gates independent.
5. **Do not feed unbounded evidence/context.** Context rot (Chroma), longer tool results paid every turn (Ollama/Together), and deeper retrieval not reliably better (arXiv:2612.14537); compact, mark cuts, retrieve per claim.
6. **Do not break prefix caches casually.** Byte-stable prefix, append-only, fixed effort, facts/evidence before volatile content; clearing tool results invalidates cache (Anthropic docs); cache writes may be most of input spend (Frames).
7. **Do not use shared memory namespaces without access checks or unchecked model-written memory.** Mem0 write-path leak 252/270; asynchronous poisoning; conflict handling needed (CertMem).
8. **Do not rely on schema-valid JSON as correctness.** arXiv:2611.27106; keep semantic validators and fact gates.
9. **Do not use decision models for open-ended writing or without abstain/decision-sink.** They are confidently wrong on insufficient evidence (38–86% pick when none correct; cautious decision model 30%; arXiv:2610.29961, arXiv:2612.16699).
10. **Do not run the article tool loop or replace Go writers with local 16 GB models** on current quality evidence; local belongs in embeddings/triage/closed calls until measured otherwise.
11. **Do not build a learned router without a routeability audit** (arXiv:2611.34825); use measured per-site/per-slot routing and cascades with validation.
12. **Do not reopen T-05 or fine-tune on X/scraped data**; do not commit synthetic-output training without a held-out eval; Twitter Realism and Trained Model Opportunities remain the governing research.
13. **Do not adopt a heavy agent framework or hosted observability service without need**; Mu's Go transport, metering, fact gate and SQL memory are working and privacy/cost-sensitive. Borrow patterns (Inspect/promptfoo/prompt-cache/context-editing/structured-outputs), not migrations.
14. **Do not optimize without a held-out blind read.** Prompt optimizers overfit, bloat prompts or copy traces (PS-Harness); GEPA/DSPy gains must survive held-out weeks/accounts and JR's read.
15. **Do not add paid APIs, sign up for accounts, or route around the paid-API policy (D49; D50 closes the trained pilot path only and D51 is presentation mapping).** Everything recommended here is offline, local, subscription-allowance, or a pattern to borrow.

---

## 11. Open questions / decisions for JR

1. **Approve the first spikes?** Recommended: G1 deterministic groundedness expansion + E1 frozen eval scoreboard + C1 cache/token audit first; they need no new paid API and no new model choice.
2. **Fact-gate policy:** should a `CONTRADICTED` from one LLM reader require second-reader agreement before rewrite once calibrated, while deterministic findings stay hard? What precision/recall bar is acceptable on the hand-verified triage set?
3. **Prompt optimization budget:** is a bounded GEPA/DSPy spike on short-call sites (using Go allowance) worth approving, with a cap on metric calls and no auto-apply?
4. **Local/decision-model spike:** approve a local advisory claim-triage/embedding/decision-model spike after `MODEL_OPTIONS_DEC2026.md` and the eval harness land?
5. **T-05:** confirm it stays closed unless a specific narrow task shows a low-cost/high-value case.
6. **T-13 voiced-media call** remains JR's (recommendation (a): only evidence-backed/transcript quotes are voiced; `quote_manifest()` ready). This research adds support for deterministic per-quote provenance, not a change to the open decision.
7. **Prompt structure experiment:** whether to reorder stable shared prompt blocks before persona-specific blocks for cross-article cache hits, accepting a possible voice/instruction effect. Test on a frozen eval before any production change.

---

## 12. Sources (accessed 2026-12-17; URL and template formats noted in §12.1–§12.2)

### 12.1 Primary docs, blogs and repositories

- Claude Platform Docs — context editing: https://platform.claude.com/docs/en/build-with-claude/context-editing (accessed 2026-12-17)
- Claude Platform Docs — compaction: https://platform.claude.com/docs/en/build-with-claude/compaction (accessed 2026-12-17)
- Claude Platform Docs — memory tool: https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool (accessed 2026-12-17)
- Claude Platform Docs — prompt caching: https://platform.claude.com/docs/en/build-with-claude/prompt-caching (accessed 2026-12-17)
- Claude Platform Docs — tool search tool: https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool (accessed 2026-12-17)
- Claude Platform Docs — programmatic tool calling: https://platform.claude.com/docs/en/agents-and-tools/tool-use/programmatic-tool-calling (accessed 2026-12-17)
- Anthropic Engineering — Effective context engineering for AI agents: https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents (accessed 2026-12-17)
- Anthropic Engineering — Code execution with MCP: https://www.anthropic.com/engineering/code-execution-with-mcp (accessed 2026-12-17)
- Anthropic News — Introducing advanced tool use for Claude: https://www.anthropic.com/news/advanced-tool-use (accessed 2026-12-17)
- Anthropic News — Introducing Agent Skills: https://www.anthropic.com/news/skills (accessed 2026-12-17)
- Anthropic Engineering — How we built our multi-agent research system: https://www.anthropic.com/engineering/multi-agent-research-system (accessed 2026-12-17)
- OpenAI API docs — Structured model outputs: https://platform.openai.com/docs/guides/structured-outputs (accessed 2026-12-17)
- OpenAI API docs — Prompt caching: https://platform.openai.com/docs/guides/prompt-caching (accessed 2026-12-17)
- OpenAI API docs — Compaction: https://platform.openai.com/docs/guides/compaction (accessed 2026-12-17)
- OpenAI API docs — Decisions: https://platform.openai.com/docs/guides/decisions (accessed 2026-12-17)
- OpenAI API docs — Evaluation best practices: https://platform.openai.com/docs/guides/evaluation-best-practices (accessed 2026-12-17)
- Google AI for Developers — Structured outputs: https://ai.google.dev/gemini-api/docs/structured-output (accessed 2026-12-17)
- Model Context Protocol — Specification 2025-11-25: https://modelcontextprotocol.io/specification/2025-11-25 and intro: https://modelcontextprotocol.io/docs/getting-started/intro (accessed 2026-12-17)
- Ollama Blog — Making open models work for long-horizon agentic workloads (2026-11-16): https://ollama.com/blog/open-models-long-horizon-agents (accessed 2026-12-17)
- Ollama Blog — Ollama now supports Jev-style decision models (2026-09-29): https://ollama.com/blog/ollama-now-supports-jev-style-decision-models (accessed 2026-12-17)
- Ollama API docs — System One `/v1/systemone`: https://docs.ollama.com/api/systemone (accessed 2026-12-17)
- Ollama Blog — Reduce hallucinations with Bespoke-Minicheck (2024-09-18): https://ollama.com/blog/reduce-hallucinations-with-bespoke-minicheck (accessed 2026-12-17)
- Ollama Library (newest sort; model tags/sizes): https://ollama.com/library?sort=newest (accessed 2026-12-17)
- Hugging Face Blog — Welcome Qwen 4: Cutting-edge intelligence on-device (2026-12-04): https://huggingface.co/blog/qwen4 (accessed 2026-12-17)
- Hugging Face model cards — Qwen/Qwen4-35B-A3B: https://huggingface.co/Qwen/Qwen4-35B-A3B ; thinkingmachines/Inkling-2-Mini: https://huggingface.co/thinkingmachines/Inkling-2-Mini (accessed 2026-12-17)
- vLLM docs — Structured Outputs: https://docs.vllm.ai/en/latest/features/structured_outputs.html (accessed 2026-12-17)
- vLLM docs — Automatic Prefix Caching: https://docs.vllm.ai/en/latest/features/automatic_prefix_caching.html (accessed 2026-12-17)
- vLLM docs — Speculative Decoding: https://docs.vllm.ai/en/latest/features/speculative_decoding.html (accessed 2026-12-17)
- SGLang docs — Structured Outputs: https://docs.sglang.ai/advanced_features/structured_outputs.html and homepage: https://docs.sglang.ai/ (accessed 2026-12-17)
- llama.cpp docs — MoE cache: https://github.com/ggml-org/llama.cpp/blob/master/docs/moe-cache.md ; Speculative Decoding: https://github.com/ggml-org/llama.cpp/blob/master/docs/speculative.md ; LLGuidance: https://github.com/ggml-org/llama.cpp/blob/master/docs/llguidance.md ; Function Calling: https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md (accessed 2026-12-17)
- LiteLLM docs — `/v1/decisions` and `/v1/systemone`: https://docs.litellm.ai/docs/decisions ; Router: https://docs.litellm.ai/docs/routing (accessed 2026-12-17)
- OpenRouter docs — Auto Router: https://openrouter.ai/docs/features/model-routing (accessed 2026-12-17)
- DSPy docs home: https://dspy.ai/ (accessed 2026-12-17)
- GEPA repo README: https://github.com/gepa-ai/gepa (accessed 2026-12-17)
- Inspect docs: https://inspect.aisi.org.uk/ (accessed 2026-12-17)
- promptfoo docs: https://www.promptfoo.dev/docs/intro/ (accessed 2026-12-17)
- Langfuse docs: https://langfuse.com/docs (accessed 2026-12-17)
- DeepEval repo: https://github.com/confident-ai/deepeval (accessed 2026-12-17)
- Ragas repo: https://github.com/vibrantlabsai/ragas (accessed 2026-12-17)
- Arize Phoenix repo: https://github.com/arize-ai/phoenix (accessed 2026-12-17)
- MLflow repo: https://github.com/mlflow/mlflow (accessed 2026-12-17)
- OpenTelemetry GenAI semantic conventions (moved): https://opentelemetry.io/docs/specs/semconv/gen-ai/ (accessed 2026-12-17)
- STORM repo: https://github.com/stanford-oval/storm (accessed 2026-12-17)
- LongWriter repo: https://github.com/THUDM/LongWriter (accessed 2026-12-17)
- Chroma — Context Rot: How Increasing Input Tokens Impacts LLM Performance (2025): https://research.trychroma.com/context-rot (accessed 2026-12-17)
- EQ-Bench Longform data: https://eqbench.com/creative_writing_longform.js and Creative Writing chart data: https://eqbench.com/creative_writing_chartdata.js (accessed 2026-12-17)
- GitHub API repo metadata (stars/pushed/licence, accessed 2026-12-17; URL template `https://api.github.com/repos/<owner>/<repo>`) for: stanfordnlp/dspy, gepa-ai/gepa, langfuse/langfuse, promptfoo/promptfoo, UKGovernmentBEIS/inspect_ai, confident-ai/deepeval, arize-ai/phoenix, mlflow/mlflow, mem0ai/mem0, letta-ai/letta, getzep/graphiti, openai/openai-agents-python, langchain-ai/langgraph, pydantic/pydantic-ai, mastra-ai/mastra, ag2ai/ag2, crewAIInc/crewAI, microsoft/agent-framework, BerriAI/litellm, vllm-project/vllm, sgl-project/sglang, ggml-org/llama.cpp, ollama/ollama, mlc-ai/xgrammar, dottxt-ai/outlines, guidance-ai/llguidance, NVIDIA/TensorRT-LLM, InternLM/lmdeploy, unslothai/unsloth, huggingface/peft, huggingface/trl, axolotl-ai-cloud/axolotl
- PyPI JSON API version lookups (2026-12-17; URL template `https://pypi.org/pypi/<package>/json`): dspy 3.5.0, gepa 0.1.4, langfuse 5.3.0, promptfoo 0.2.0, ragas 0.4.4, deepeval 4.3.7, pydantic-ai 2.82.0, openai-agents 0.27.0, langgraph 1.3.4, mem0ai 2.2.1, letta 0.34.12, zep-cloud 4.2.0, graphiti-core 1.0.1, litellm 1.114.0, vllm 0.35.0, sglang 1.0.0, ollama 0.6.5, outlines 1.3.3, xgrammar 0.2.9, llguidance 1.10.1, minicheck 0.4.0

### 12.2 Papers (arXiv; abstracts/pages accessed 2026-12-17; each cited as `https://arxiv.org/abs/<id>`)

**Agentic writing, review and long-form:**
- STORM: Assisting in Writing Wikipedia-like Articles From Scratch with Large Language Models — arXiv:2402.14207
- LongWriter: Unleashing 10,000+ Word Generation from Long Context LLMs (AgentWrite) — arXiv:2408.07055
- Scaling Long-Form Story Generation via Narrative State Tracking (NstAgent) — arXiv:2609.35759
- Remember Me: Enhancing Long-term Character Persistence in LLM-Generated Stories using Knowledge Graphs — arXiv:2612.02922
- LLM Review: Enhancing Creative Writing via Blind Peer Review Feedback — arXiv:2601.08003
- Where Does Multi-Agent Help? Ceiling Effects, Verified Repair, and a Safety-Refusal Confound — arXiv:2612.19414
- PATHOS: Evaluating Emotional Narration in LLM-Generated Long-Form News — arXiv:2612.10880
- The Kate Chopin experiment: comparing generative AI and human creative writing fictional narrative processes — arXiv:2612.13802

**Grounding, fact-checking and verification:**
- FActScore: Fine-grained Atomic Evaluation of Factual Precision in Long Form Text Generation — arXiv:2305.14251
- SAFE: Long-form factuality in large language models — arXiv:2403.18802
- MiniCheck: Efficient Fact-Checking of LLMs on Grounding Documents — arXiv:2404.10774
- RARR: Researching and Revising What Language Models Say, Using Language Models — arXiv:2210.08726
- Chain-of-Verification Reduces Hallucination in Large Language Models — arXiv:2309.11495
- Self-RAG: Learning to Retrieve, Generate, and Critique through Self-Reflection — arXiv:2310.11511
- Corrective Retrieval Augmented Generation (CRAG) — arXiv:2401.15884
- Large Language Models Cannot Self-Correct Reasoning Yet — arXiv:2310.01798
- GauntletScore: Auditable Fact-Checking That Matches the Best Published Checkers on LLM-AggreFact — arXiv:2611.22027
- Do More Roles or Larger Models Improve LLM Fact-Checking? A Controlled Study on Fixed Evidence — arXiv:2611.29687
- RhetoriFact: Disentangling Rhetorical Invariance and Factual Discrimination in Evidence-Grounded LLM Judges — arXiv:2612.20370
- RelGraph-Judge: Verifying Inter-Claim Relations for Long-Form Factuality Evaluation — arXiv:2612.23642
- PaperAnchor: Trust the Writing Agent, Recompute Its Numbers — arXiv:2611.39561
- Agent-as-a-Verifier: From Scores to Evidence for General Verification — arXiv:2611.34132
- Beyond Self-Critique: Epistemic Convergence Control for Multi-Agent Research Verification — arXiv:2611.27839
- Stand on the Shoulders of Giants: Enhancing LLM Agents for Automated Fact-Checking with Human Expert Skills (SkillCheck) — arXiv:2610.25777
- Beyond Hallucinated References: A Benchmark of RAG and Agentic Approaches for Claim Verification — arXiv:2612.14537
- Scale or Scrutiny? Evaluating a Conversational Fact-Checking Assistant with LLM Simulators and Professional Fact-Checkers — arXiv:2612.16303
- Rethinking the Evaluation of LLM Fact-Checkers — arXiv:2610.30504
- Commit or Abstain? System One Decision Models, LLMs, and Missing Legal Authority — arXiv:2610.29961
- Under Insufficient Evidence, Decision Models Become Confidently Wrong, and a Decision Sink Fixes It — arXiv:2612.16699
- Prompt Optimization for Decision Models — arXiv:2612.23206
- Stepwise Semantic Uncertainty in Long-Form Language Generation — arXiv:2612.16743

**Prompt/program optimization, context and evaluation:**
- GEPA: Reflective Prompt Evolution Can Outperform Reinforcement Learning — arXiv:2507.19457
- DSPy: Compiling Declarative Language Model Calls into Self-Improving Pipelines — arXiv:2310.03714
- Optimizing Instructions and Demonstrations for Multi-Stage Language Model Programs (MIPROv2) — arXiv:2406.11695
- Agentic Context Engineering: Evolving Contexts for Self-Improving Language Models (ACE) — arXiv:2510.04618
- RACE: Rule-evolving Agentic Context Engineering — arXiv:2612.03366
- Simplicity is Enough: ReAct Agents for Prompt Optimization (ReAPO) — arXiv:2611.36061
- Do We Need Specialized Prompt Optimizers Anymore? A Prompt Harness for Turning Coding Agents into Prompt Scientists (PS-Harness) — arXiv:2612.22663
- Unlabeled Prompt Optimization Through Multi-Agent Clustering of Execution Trajectories — arXiv:2612.06387
- AnchorOpt: Structured Runtime Optimization in Agent Harnesses — arXiv:2612.25069
- Search-Based Context Engineering for AI Agents: Optimizing Token Usage and Task Performance — arXiv:2612.02484
- From Prompt Engineering to Context Engineering: A Practical Guide for Contemporary AI Tools — arXiv:2612.12444
- Marginal-Utility Gating: Context Engineering by Answer-Movement, Not Intrinsic Relevance — arXiv:2612.09200
- Schema-Validated LLM Workflows: A Benchmark Protocol and Comparative Evaluation Across Six Python Implementations — arXiv:2611.27106
- Automated Creativity Evaluation of Language Models Across Open-Ended Tasks — arXiv:2606.11762
- When Does Fine-Tuning Overtake Prompting? (cited via Twitter Realism research) — arXiv:2612.05231

**Caching, serving, structured decoding and local inference:**
- Frames: The Prompt Cache as a Third Category of Agent Context, Beside Memory and Skills — arXiv:2612.25352
- Recovering Tool Caches from Mutable Contexts via Projection Steering (Reprise) — arXiv:2612.25827
- FlashMEM: Bridging Agent Memory and Efficient LLM Inference — arXiv:2612.11982
- Copula: Sound Sharing of Stochastic Nodes Across Runs of Agentic Systems — arXiv:2612.00629
- Grammar-as-a-Drafter: More Tokens per Speculative Decoding Step on Grammar-Constrained Structured Outputs — arXiv:2611.28349
- FACT: High-throughput Constrained Decoding for Agent Function Call Serving via GPU Acceleration — arXiv:2612.09790
- LeaveItOutBench / Nothing Is Harder Than Nothing, Until You Write It Down: Absence Conventions in Stateful Tool Use — arXiv:2611.41768
- Sensitive Data Retrieval and Transfer in Agents: The Role of Additional Tool Parameters — arXiv:2612.25781
- Many Dec 2026 speculative-decoding papers (e.g., Ocyroe arXiv:2612.26162, ReTree arXiv:2612.26034, DSpruce arXiv:2612.25909, DraftBridge arXiv:2612.23924, Zero Entropy Speculative Decoding arXiv:2612.25280) — vLLM/llama.cpp docs above are the practical implementation references.

**Persona, memory and opinion simulation:**
- How Persona Conditioning Changes Open-Ended Task Execution: A Paired Evaluation of Behavioral Gains and Reliability Costs — arXiv:2611.31264
- PHASE-Tree: Modeling Character-State Evolution in Long-Horizon Role-Playing Dialogue — arXiv:2608.06975
- Deep Persona: A Psychologically Grounded Architecture and Evaluation Framework for Role-Playing Agents and Simulations — arXiv:2609.22255
- From Memory to Behavior: A Behavior-Aware Role-Playing Framework for Social Media Influencers — arXiv:2609.21349
- PersonaGym: Evaluating Persona Agents and LLMs — arXiv:2407.18416
- RoleBreak: Benchmarking Long-Horizon Role-Playing Robustness in Spoken Dialogue — arXiv:2609.16614
- MemoryForge: Synthesize Lifelong Memory for Human-Like LLM Agents — arXiv:2608.00007
- CertMem: Towards Reliable Long-Term Memory for LLM Agents via Certain Answers — arXiv:2612.24625
- LongMemOS: Zero-LLM-Write Deterministic Long-Term Memory for Enterprise AI Agents — arXiv:2612.04831
- Build on Recall: Query-reusable Just-in-Time Construction for On-Device Agent Memory — arXiv:2612.21580
- E2Mem: Learning to Evolve Agentic Memory Efficiently via Reasoning within Semantic Boundaries — arXiv:2612.05645
- HarnessKG: Evolving Hypergraph Memory for LLM Context Engineering — arXiv:2612.19018
- A Write-Path Reconciliation Leak in Shared Agent Memory — arXiv:2612.12108
- Asynchronous Agentic Poisoning — arXiv:2612.06851
- Do "True" and "False" Add Up to One? Complement Consistency in LLM-Agent Opinion Simulations — arXiv:2610.32874
- Generative Agents: Interactive Simulacra of Human Behavior — arXiv:2304.03442
- MemGPT: Towards LLMs as Operating Systems — arXiv:2310.08560
- OASIS: Open Agent Social Interaction Simulations with One Million Agents — arXiv:2411.11581
- AgentSociety: Large-Scale Simulation of LLM-Driven Generative Agents — arXiv:2502.08691
- From Facts to Personas: Interpretable Role Unlearning in LLMs via Mixture-of-Experts — arXiv:2611.19393
- CompanionBench: A Theory-Anchored, Real-World-Grounded Benchmark for AI Emotional Companionship — arXiv:2608.02046

**Routing and cascades:**
- Routeability Before Routing: Routeability Audit Protocol (RAP) and RouteabilityBench — arXiv:2611.34825
- CodeRouteBench: A Quality-Constrained Benchmark for Cost-Optimal Model Routing in Coding Assistants — arXiv:2612.10245
- Smart Model Routing for Order-of-Magnitude LLM Cost Reduction — arXiv:2611.15911
- CoSTA: Conversation State-Aware Routing for Multi-Turn Assistants — arXiv:2612.15189
- CoordRoute: Coordinated Multi-Model Routing for Maximum Compute-Budget Utility — arXiv:2611.34161
- Routers Route Routers: Your MoE's Internal Router Is Secretly an External LLM Router — arXiv:2612.18311
- RouteLLM: Learning to Route LLMs with Preference Data — arXiv:2406.18665 (older baseline)

---

## 13. Relationship to existing Project Mu references

- `docs/reference/MODEL_ROUTING_EVALUATION.md` — measured writer/short-call model comparison, Go allowance mechanics, tool-loop cost/latency; the companion `MODEL_OPTIONS_DEC2026.md` (M-5617) supersedes its rate-card/route detail for Dec 2026.
- `docs/reference/T13_GROUNDEDNESS_AUDIT.md` and `newsroom/groundedness.py`, `newsroom/fact_gate.py` — current deterministic gate; this report proposes its next extensions.
- `docs/reference/TWITTER_REALISM_RESEARCH.md` / `docs/not_started/TWEET_GENERATION_PLAN.md` — Agent Wire benchmark and GEPA Wave 3/LoRA Wave 4 plan; this report aligns with its ordering and adds Dec 2026 prompt-optimization/context tools.
- `docs/reference/TRAINED_MODEL_OPPORTUNITIES.md` — local/fine-tuning options; T-05 closed path noted; local candidate list here is context only.
- `docs/in_progress/CPU_TEAM_CONTENT_REVIEW.md` — volumes and CPU-era routing context used for the baseline table.
- `docs/reference/GLM_UNIFICATION_MEASUREMENTS.md` — T-01 short-call blind reads and fallback/latency measurements.
- `docs/reference/TRADEOFF_REGISTER.md` — T-01/T-02/T-13/T-17/T-19/T-43/T-44 status and revisit register.
