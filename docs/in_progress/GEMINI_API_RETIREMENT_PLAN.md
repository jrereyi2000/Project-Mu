# Project Mu: Gemini API Retirement Plan

**Status:** built and on main (2026-12-16); approved by JR (2026-12-16); all units U1–U8 merged (U9 not run per Q5=A; Q6 applied by orchestrator).

**As built (wave 0–1):**
- Q6 implemented by the orchestrator alongside wave 1: bare `gemini` CLI spawn route removed from `tools/spawn_agent.sh` and `tests/test_spawn_agent.py` (now refused as an unknown agent, exit 2), `GEMINI.md` symlink deleted, `AGENTS.md` -> `CLAUDE.md` kept, Antigravity `agy`/`agy2` `gemini-4-*` routes untouched (`79cd4541`, `88b6d408`).
- U4: local Ollama embedder defaults to `qwen3-embedding:0.6b` (1024-dim), keyless, fails closed with `LocalEmbeddingError` "local embedding unavailable"; no model download, no live re-index (runbook in PROJECT_SPEC §3.3o).
- U5: local headshot generator is the only image path (ComfyUI primary via `LOCAL_HEADSHOT_BACKEND`, clear `LocalHeadshotError` when unavailable); `team_colors` is a static 32-team lookup; `build_batch_request`/`get_client`/`ensure_api_key`/`get_thread_client` removed; canonical `nano-banana-3` status/hashes untouched; appearance packets/README point to local ComfyUI or Antigravity/Codex subscription workflows; test skip guard added for absent git-ignored donor assets.
- U6: `tools/social_model_compare.py` Go-only defaults; `PRICES` projection $0 with ceiling guard; defensive secret-scrub names kept in `tools/offseason_check/scratch.py`.
- U3: `social_writer.PRICES = {}`; `SwarmDispatcher(api_key=...)` accepted-ignored for compatibility; `gemini-*` ids/provider refused; memory extraction uses `agent_memory.memory_text`.
- U7: `tools/voice_cast/` (9 modules) and its 7 `tests/test_voice_cast_*.py` files deleted; git-ignored `data/voice_cast/` untouched; D34 marked superseded in `OPEN_DECISIONS.md` (U8) and PROJECT_SPEC §7.16 marked retired.
- U8: `.env.example`/`README.md` free of paid Gemini keys; active docs/not_started plans updated (dated 2026-12-16 retired notes, D49 recorded in OPEN_DECISIONS, history kept per Q5); new `tests/test_gemini_api_retirement.py` guard passes on active tree and fails on injected fixture tokens (skips git-ignored `db/backups/*.sql` historical dumps).
**Builds on:** [`docs/reference/GEMINI_API_RETIREMENT_AUDIT.md`](../reference/GEMINI_API_RETIREMENT_AUDIT.md)
(the complete file:line inventory), [`TEST_SUITE_PRUNE_PLAN.md`](TEST_SUITE_PRUNE_PLAN.md) D5
(`newsroom/tool_loop/router.py` + `gemini_loop.py` ownership), `PROJECT_SPEC.md` §7.3/§7.8/§7.12/§7.16,
`docs/reference/OPEN_DECISIONS.md` D3/D17/D34, JR's 2026-12-16 direction from HANDOFF M-5233, and
`docs/not_started/SEASONAL_PORTRAIT_PLAN.md` (which already assumes old headshot paths are retired and must not be
edited by this plan's units).

**Goal:** Move Project Mu off the paid Gemini Developer API completely. No code, config, env var, model id,
pricing table, test, help text or active doc may read `GEMINI_API_KEY`/`GOOGLE_API_KEY`, build a `google-genai`
client aimed at Google's Gemini endpoint, default to a paid Gemini model, or advertise Gemini API as a route/fallback.
Text and tool loops use the OpenCode Go subscription allowance (or explicit local Ollama); embeddings use a local
embedding model; image/headshot generation uses local ComfyUI (primary) or Antigravity subscription where JR
chooses, never a paid API; voice TTS is retired from Gemini or moved local (Decision Q4); Antigravity Gemini 4
subscription agents/skills/tooling stay. `google-genai` stays only as the Go transport if JR keeps Decision D1
(never pointed at Google's endpoint). `MuPhone/` stays untouched unless JR separately confirms.

**Delivers:**
- Deleted/guarded Gemini API seams: `call_gemini`, `GeminiText`, `media_guard.gemini_client`, Gemini branches of
  `resolve_provider`/`resolve_model`/`generate_text`/`ProviderText`, `go_transport.client_for_model` Gemini branch,
  `fact_gate`/`custom_commission`/`social_writer`/`social_publish`/`swarm_dispatcher`/`agent_memory` Gemini
  keys/clients, all `GEMINI_API_KEY`/`GOOGLE_API_KEY` readers/messages.
- Default text provider resolved to OpenCode Go (`go`, `glm-5.3-flash` / `MU_GO_TEXT_MODEL`) with local Ollama
  explicit; no paid-model default anywhere.
- Local embedding backend + re-index path for `newsroom/league_memory.py` (model/dimension per Q2); `gemini-embedding-001`
  and Gemini pricing removed.
- Local/Antigravity-only headshot path: `headshots/make_headshot.py` and `headshots/rookie_headshots.py` use
  `headshots.local.generator` (ComfyUI primary) / explicit local backend, static team-color table only, no Gemini image
  or text calls, no Gemini Batch JSONL; `pipeline/weekly_engines.step_rookie_headshots` keeps its contract.
- D5 retirement: `newsroom/tool_loop/gemini_loop.py` and `newsroom/tool_loop/router.py` deleted (recommended) or
  router rewritten OpenAI-compatible-only, with `__init__.py` exports/README/spec/tests cleaned; Go transport
  `go_transport.py` remains as Go-only OpenCode Go transport.
- Tools cleaned: `llm_compare`, `social_model_compare`, `latency_spike`, `article_model_compare`,
  `persona_side_by_side`, `article_factcheck`, `voice_cast` (retire or local per Q4), plus env/docs/spec.
- A regression guard test (`tests/test_gemini_api_retirement.py`) that fails if active production code/config/docs
  re-introduce a Gemini Developer API key/client/model/default/pricing or if Antigravity `gemini-4-*` subscription
  tooling is removed by accident.
- Updated `PROJECT_SPEC.md` active sections and rewritten active docs; `.env.example` and `README.md` no paid Gemini
  key; local `.env` ops note for JR to remove its `GEMINI_API_KEY` line after code cleanup.

**JR's answers (2026-12-16, HANDOFF M-5262):** all Q1–Q10 answered = A:
- **Q1 (D1) = A:** keep `google-genai` ONLY as the OpenCode Go transport (Go base URL + `OPENCODE_GO_API_KEY`); delete all Gemini-key/Google-endpoint clients, paths, defaults, pricing, env/docs refs. No paid API calls anywhere.
- **Q2 (D2) = A:** local Ollama embedding backend for `league_memory`, but do NOT download a model now (PC switch later). Configurable (default e.g. `qwen3-embedding:0.6b`), fail closed with a clear error when Ollama/model is unavailable — no paid API fallback. No live re-index now; document the re-index/ops step for after the PC switch.
- **Q3 (D3) = A as clarified:** headshots/portrait generation uses the Codex subscription image tool (`gpt-image-2.5-sunburst`; `tools/headshot_batch_codex.py` pattern / Codex subscription quota) — local ComfyUI and Antigravity subscription are allowed alternatives; NEVER paid Gemini/OpenAI API keys or tokens. Draft-class base heads come from CFB 27 players, so draft-class headshots can be generated ahead of time before the canonical Madden franchise runs or while it sims through 2033; canonical cast uses its approved appearance sheets. For this plan: strip Gemini API/key/Batch/TEXT_MODEL/image calls from headshots code, preserve contracts, point to subscription/local paths, static team colors.
- **Q4 (D4) = A:** retire/shelve `tools/voice_cast` and its 5 tests, mark D34/Gemini TTS superseded; local Kokoro remains the future local voice route.
- **Q5 (D5) = A:** eliminate all active code/config/spec/README/env/tests/help/active-doc references; add dated retired note; keep immutable historical docs/evidence as dated history; archive/annotate `docs/OPEN_MODEL_RESEARCH.md` if appropriate. (U9 not run.)
- **Q6 (D6) = A:** remove bare `gemini` CLI spawn route + tests/docs refs and remove `GEMINI.md`; keep `AGENTS.md` symlink to `CLAUDE.md`; keep all Antigravity `gemini-4-*` `agy`/`agy2` routes/tooling.
- **Q7 (D7) = A:** keep `nano-banana-3` provenance labels as Antigravity subscription provenance (do not rewrite canonical status/hashes); replace AI Studio/Gemini web appearance-packet workflow text with local ComfyUI or Antigravity subscription (`agy`) instructions.
- **Q8 (D8) = A:** default text provider OpenCode Go (`glm-5.3-flash`), Ollama explicit, keep current no-automatic-fallback (Go/Ollama failure raises or site template fallback; never paid API).
- **Q9 (D9) = A:** local `.env` `GEMINI_API_KEY` line removal is an ops step after code cleanup (do not commit `.env`); leave `MuPhone/` untouched (dirty) unless JR separately confirms.
- **Q10 (D10) = A:** delete `newsroom/tool_loop/gemini_loop.py` and `router.py`, remove exports/README/spec entries and retire their Gemini/router tests (keep OpenAI loop tests).

---

## 0. Survey (code facts that set the scope)

| # | Fact (file:line) | Consequence |
|---|---|---|
| S1 | `engines/llm_config.py:15` `DEFAULT_MODEL = "gemini-3.8-flash"`; `:115-155` builds `google.genai.types` configs; `engines/llm_provider.py:40-42` `DEFAULT_GEMINI_MODEL`/`DEFAULT_FALLBACK_MODEL = "gemini-3.8-flash:low"`; `:252-301` `resolve_provider` defaults/accepts `gemini`; `:304-362` `resolve_model` Gemini branch; `:487-540` `call_gemini` reads `GEMINI_API_KEY`/`GOOGLE_API_KEY`/`.env` and builds `genai.Client(api_key=...)`; `:648-783` `generate_text` Gemini branch; `:788-874` Gemini `MODEL_PRICES`/cash pricing; `engines/gm_llm.py:14-69` `GeminiText`/`api_key()`/`make_llm` Gemini branch. | Title every text site is on Go by D3, but the seam still falls back to paid Gemini if a provider is named/defaulted. Remove Gemini provider/client/key/pricing; default raw text calls to Go (recommended) and keep local Ollama explicit; if D1 keeps google-genai as Go transport, keep only SDK config/type/Go-client usage. |
| S2 | `newsroom/league_memory.py:27` `DEFAULT_MODEL = os.environ.get(..., "gemini-embedding-001")`; `:47-49,119-163` reads Gemini key, builds `genai.Client`, calls `embed_content`, logs paid pricing comment `:455`; `_LOCAL_EMBEDDER` hook `:32-44,110-117` exists unused; `:633` filters candidate embeddings by query dimension; `PROJECT_SPEC:1983/2745` documents dimension 3072/Gemini metric. | Active paid embedding path remains in article writer `search_league_memory`. Replace with local embedder + re-index; old 3072-dim Gemini rows must be re-embedded (or isolated) when local dimension differs. Choose local model/dim in Q2 from `docs/reference/TRAINED_MODEL_OPPORTUNITIES.md:26` candidates (EmbeddingGemma-300M, Qwen3-Embedding-0.6B) or installed local Ollama embedding model. |
| S3 | `newsroom/fact_gate.py:222-233` Gemini key/client branch (`client_for_model` default Go already at `:76`); `newsroom/custom_commission.py:100-114,403` Gemini key/client branch (Go default already); `newsroom/social_writer.py:15-18,785-787,848-901` Gemini `PRICES`, client/key; `newsroom/social_publish.py:712-727` `_gemini_client` fallback; `newsroom/swarm_dispatcher.py:795-818,1620-1648,1853-1857,2347` `api_key`/`GEMINI_API_KEY` loading, Gemini skip/client branch, Gemini error strings, `gemini_text` memory call; `newsroom/agent_memory.py:554-690` Gemini provider/key/gate/`gemini_text`; `newsroom/media_guard.py:107-156` `gemini_client`/`model_client` Gemini branch; `newsroom/press_room.py`, `weekly_run.py`, `run_context.py`, `model_default.py`, `offseason_run.py`, `config/social_desk.json` comments/help. | Production defaults are already Go, but every site can still construct a Gemini client/key branch. Remove these branches and key plumbing; keep Go paths and existing no-automatic-paid-fallback rule; per Q8 decide whether Go failures should auto-fall back to local Ollama (recommend explicit only for now). |
| S4 | `newsroom/tool_loop/gemini_loop.py:17-193` (reads `GEMINI_API_KEY` `:53-64`, builds Google client `:67-68`, Go route `:41-46`); `router.py:1-152` (Gemini dispatch `:47,58-59,71-76,84-87,132-133`); only non-test importer is `newsroom/tool_loop/__init__.py`; no live caller after `tools/dossier_ab_compare.py` deleted (`TEST_SUITE_PRUNE_PLAN` D5, `TEST_SUITE_AUDIT.md:281,304,324`); `tests/test_openai_tool_loop.py:673-905,987,1269-1295` tests them. | D5 assigned this session: retire both modules and their Gemini/router tests, or keep router only as openai-compatible-only. Deleting them removes a dormant paid-key path. Live writer AFC is in `swarm_dispatcher._execute_agent`, not `gemini_loop.py`. |
| S5 | `newsroom/tool_loop/go_transport.py:34,55-62,73-118,289-309`: Go uses `google-genai` with `base_url` `https://opencode.ai/inference/go/google` + `x-opencode-session`, key `OPENCODE_GO_API_KEY` only; `:39-40,65-71` `_NON_GO_PREFIXES`/`is_go_model` reject `gemini-*`; `client_for_model` `/ :305-309` still reads `GEMINI/GOOGLE_API_KEY` and builds `genai.Client(api_key=key)` for non-Go. `engines/llm_config.py`, `engines/llm_provider.retry_options`, `social_writer.py:879`, `swarm_dispatcher.py:1629`, `fact_gate.py:734`, `custom_commission.py:90`, `tools/article_model_compare.py:482` use `google.genai.types` config types with Go clients. | Per handoff, google-genai **as Go transport only** is not paid Gemini API. Recommendation D1: keep transport + SDK types, remove Google-endpoint Gemini branch from `client_for_model` and all callers; reject `gemini-*` rather than send to Google. Alternative D1-B: migrate Go text/AFC off SDK to `openai_loop` OpenAI-compatible Go endpoint and remove `google-genai` dependency/types — larger change, separate transport unit. |
| S6 | `headshots/make_headshot.py:3-4` imports genai/types, `:9-10` Google client, `:14-15` `IMAGE_MODEL = "gemini-nano-banana-2.1"`, `TEXT_MODEL = "gemini-3.8-flash"`, `:91-96` team-color Gemini call (all 32 teams already cached), `:140-150` Gemini image call, `:155-210` Gemini Batch API JSONL builder, `:226-228` `GEMINI_API_KEY` CLI gate. `headshots/rookie_headshots.py:19-20,39-53,151-195` direct Gemini image call/key/thread client; called by `pipeline/weekly_engines.py:830-841` (`step_rookie_headshots`, wired `:894,898`, `watch_save.py:1772-1773`). `headshots/local/{adapter,backends,generator}.py` already has local `ComfyUIBackend`, `DiffusersBackend`, `BrowserBackend`, `MockBackend`; `headshots/coach_headshots.py:151-156` imports `team_colors`. | Paid image API is active for rookies and fallback for all headshots. Replace with local `headshots.local.generator.generate_headshot` (ComfyUI primary per Q3; optional reuse `season_backends` once other session lands) + static `team_colors`; delete Gemini Batch JSONL/`build_batch_request` or replace with local job manifest; remove `google.genai` imports from headshot modules; keep rembg/DDS/static webp contracts. |
| S7 | `tools/voice_cast/{__main__,probe,design,render,cast,registry}.py`: `__main__.py:104-119` key + `genai.Client`; `probe.py:50,223-249,310-315` `models/gemini-3.8-live` Live API + key; `design.py:68,75-76,182,681` Gemini 3.8 Flash Lite TTS + prices; `render.py:82,91-97,188` Gemini TTS + prices; `cast.py:15,57` 200 Gemini stored-voice cap; `registry.py:4,34` Gemini catalogue/cap; five `tests/test_voice_cast_*.py`; no production importer outside `tools/voice_cast`; local `data/voice_cast/` artifacts (git-ignored). | Paid Gemini TTS/Live scaffold is dormant but active CLI and advertise; Q4 decides retire/shelve vs port to local TTS (Kokoro/Piper/XTTS). Recommend retire Gemini TTS now and leave local voice work separate. |
| S8 | `tools/appearance_packets.py:1,75` builds AI Studio / Gemini web upload packets; `docs/canonical_profiles/appearances/README.md:118` documents it; `tools/character_sheets.py:355` default provenance model `"nano-banana-3"`; three `status.json` record `"model": "nano-banana-3"`; `docs/not_started/SEASONAL_PORTRAIT_PLAN.md` already uses local ComfyUI primary / Antigravity subscription Nano Banana 3 fallback and prohibits paid routes (`PAID_OR_UNSUPPORTED_ROUTES` `:265`). | Manual AI Studio web packets are not API-token calls but advertise a Google Gemini path outside local/Antigravity subscription. Q3/D7: replace packet instructions with local ComfyUI/Antigravity subscription workflow; keep `nano-banana-3` only as Antigravity provenance if confirmed; do not edit seasonal plan files (other owner). |
| S9 | `newsroom/swarm_dispatcher.py` uses `google.genai` AFC `client.chats.create` (`:1629-1687`) even for Go client; `social_writer.py:879` rewrite turns use `types.Content/Part`; `fact_gate.py:734`/`custom_commission.py:90` config types; `headshots/local/adapter.py:85-89` `_MockGenAIResponse`; `tests/test_media_guard.py`, `test_llm_provider_go.py`, `test_swarm_capture.py`, `test_go_transport.py` use google-genai client/fakes. | Under D1 (keep Go transport), these are Go SDK transport usages and stay (rename comments/mocks, remove Google-endpoint assumptions). Under D1-B they move to OpenAI-compatible messages/tools. Plan assumes D1 unless JR selects D1-B; units list exact test rewrites for D1. |
| S10 | `.env.example:7-8` advertises `GEMINI_API_KEY`; local git-ignored `.env` exists with one `GEMINI_API_KEY=` line (value not read); `README.md:18` env list; `requirements.txt:17` `google-genai>=1.0.0`; `PROJECT_SPEC.md` 83 non-subscription matching lines + long routing/standard paragraphs (`:268-269,336,339,346-354,632-635,1126,1131,1552,1983,2378,2612,2658,2745,3253-3323,3452-3461,3499-3506` at snapshot); `.env.example` no local embedding/image note. | Root setup/docs still instruct a paid Gemini key. U8 owns env/README/active docs + orchestrator owns PROJECT_SPEC; ops step after code cleanup removes local `.env` line (not committed). `google-genai` stays only if D1 keeps Go transport. |
| S11 | Antigravity Gemini 4 subscription tooling/docs/skills (`spawn_agent.sh:45-60,141-153`, `agy_batch.sh`, `agent_board_*`, `antigravity_usage.py`, `musage.py`, `context_check.py`, `.agents/skills/**`, `.claude/skills/**`, tests) are separate subscription sessions. Bare `gemini` CLI spawn (`spawn_agent.sh:6,68-69,92,140,155`; `GEMINI.md`; `test_spawn_agent.py:241,313,342`) is a subscription CLI, not Antigravity, and not explicitly named by JR's "keep Antigravity Gemini 4". `MuPhone/` dirty has own `@google/genai`/key per handoff. | Keep Antigravity Gemini 4 tooling untouched; Q6 decides bare `gemini` CLI/`GEMINI.md`; `MuPhone/` outside this plan's ownership unless JR confirms separately. |
| S12 | Test coverage: 47 test files mention Gemini/keys/genai; active-paid assertions in `test_llm_config.py`, `test_llm_provider.py`, `test_llm_provider_go.py`, `test_agent_memory.py`, `test_custom_commission.py`, `test_social_writer_go.py`, `test_social_writer.py`, `test_social_publish.py`, `test_social_model_compare_spend.py`, `test_latency_spike.py`, `test_article_model_compare.py`, `test_llm_compare.py`, `test_article_saving.py`, `test_swarm_capture.py`, `test_media_guard.py`, `test_rookie_headshots.py`, `test_local_headshot.py`, `test_openai_tool_loop.py`, `test_go_transport.py`, `test_voice_cast_*.py`, `test_press_room.py`, `test_press_wiring.py`, `test_inbox_voice.py`, `test_gm_personas.py`, `test_weekly_run.py`, `test_article_jobs.py`, `test_llm_usage.py`; many `tests/test_agent_board_*`/`test_agy_batch`/`test_antigravity_usage`/`test_context_check`/`test_musage`/`test_spawn_agent` are Antigravity subscription or comment-only. | Tests are part of the retirement: rewrite to Go/Ollama/local expectations, retire D5 router/gemini_loop tests, retire voice_cast if Q4 retires, add guard test; do not touch `execute-test-prune` owned files (`test_coordinators.py`, `test_dedupe.py`, back-recovery merge, `test_muse/opencode_session`, prune plan). |
| S13 | Historical docs: 89 archive/historical files with 608 non-Antigravity matching lines at snapshot (appendix audit §5.4), including `docs/done/**` (34 files/306 lines), `docs/reference/**` historical measurement/audit docs, 24 `docs/sample_articles/**`, 6 `docs/writers/**`; active reference/not-started docs separately listed (`OPEN_DECISIONS`, `CLOSE_OUT_CHECKLIST`, `OPEN_MODEL_RESEARCH`, `PILOT_AGENTIC_PLAN`, `TWEET_GENERATION_PLAN`, `TRAINED_MODEL_OPPORTUNITIES`, `TRADEOFF_REGISTER`, `GEMINI_4_HYDROGEN_EVALUATION`). | Q5 decides historical docs policy. Recommended: update active docs/future not_started plans + add superseded/archive notes; leave immutable past plans/evidence/sample outputs as dated history (optional archive move) rather than rewriting thousands of historical lines; literal zero-reference scrub would need a separate bulk docs pass with `tools.commit_paths` per directory and JR approval. |

---

## 1. Scope

**In:**
- All production Python under `engines/`, `newsroom/`, `headshots/`, `tools/`, `pipeline/`, `server/`, `db/`,
  `personality/` that reads a Gemini API key, constructs a Google-endpoint client, defaults to a paid Gemini model,
  advertises a Gemini model/pricing, or mentions Gemini API in active code/help/messages.
- Active test files that assert paid Gemini behavior; new guard regression test; D5 `router.py` + `gemini_loop.py`
  retirement/rewrite and their `test_openai_tool_loop.py` tests (coordinate with `execute-test-prune`).
- Active docs/config/spec: `.env.example`, `README.md`, `PROJECT_SPEC.md`, `docs/reference/OPEN_DECISIONS.md`,
  active reference docs that advertise Gemini routes, `docs/not_started/PILOT_AGENTIC_PLAN.md`,
  `docs/not_started/TWEET_GENERATION_PLAN.md`, optional historical-docs archive pass per Q5, and local `.env` ops
  note (not committed).
- D5 ownership: `newsroom/tool_loop/router.py`, `newsroom/tool_loop/gemini_loop.py`, their exports/README/tests.
- Re-index/migration plan for `league_memory` embeddings (Q2): backup/verify existing rows, embed with local model,
  optionally clean legacy Gemini rows; no test DB writes.

**Out (non-goals / other owners):**
- `MuPhone/` submodule: **do not touch** (dirty working tree; handoff says do not touch unless JR confirms). If JR
  wants its `@google/genai`/`GEMINI_API_KEY` removed, a separate MuPhone-confirmed session owns it.
- Antigravity Gemini 4 subscription agents/skills/board/usage/context tooling (`gemini-4-*`): keep; no API removal.
- Bare `gemini` CLI spawn route / legacy `GEMINI.md`: only per Q6 decision, not part of core text retirement.
- `docs/in_progress/TEST_SUITE_PRUNE_PLAN.md` and prune-owned paths (`tests/test_coordinators.py`, `test_dedupe.py`,
  back-recovery files, `test_muse_session.py`/`test_opencode_session.py`, plan file itself): `execute-test-prune`
  owns those; do not edit. Our U2 owns D5 router/gemini_loop files and their tests after coordination.
- `docs/not_started/SEASONAL_PORTRAIT_PLAN.md` and `headshots/portraits/season_backends.py` (new seasonal plan file
  owned by `seasonal-portrait-plan` session): do not edit; coordinate reuse only after merge.
- No PC/Madden/save/pack writes; no live model/API calls in tests; no new paid API route.
- Dossier/Colab/old PS5 OCR legacy code: only active Gemini references in current supported code/docs; historical
  dead code in legacy archived paths listed in audit appendix follows Q5/docs policy, not a rewrite.

---

## 2. Design

### 2.1 Text provider seam (D1: keep google-genai as Go transport)

- **Providers:** `resolve_provider` accepts only `"go"` and `"ollama"` (explicit `provider`, `go:`/`go/`,
  `ollama:`/`ollama/`, env `LLM_PROVIDER_<SOURCE|LABEL>`/`LLM_PROVIDER`, bare Go ids via `is_go_model`). `gemini`
  provider name, `gemini:`/`gemini/` prefix and env values are rejected with a clear `ValueError` or treated as
  unknown/refused (do not silently map to Go; tests pin refusal). Default with no named provider is **`go`**
  (recommended; Q8 confirms), model `default_go_model()` (`glm-5.3-flash` or `MU_GO_TEXT_MODEL`). Local Ollama is
  explicit (`provider="ollama"`/`ollama:` / env) and remains keyless.
- **Defaults:** `engines/llm_config.DEFAULT_MODEL` becomes a Go default (`os.environ.get("MU_GO_TEXT_MODEL") or
  "glm-5.3-flash"` or a shared constant owned by `llm_config` imported by `llm_provider`; avoid circular import).
  `DEFAULT_GEMINI_MODEL` and `DEFAULT_FALLBACK_MODEL` are removed (or `resolve_fallback_model` returns `None`/no-op
  for compatibility without a Gemini id). `make_content_config`/`parse_model_thinking`/`resolve_thinking_level` keep
  `model:level` parsing and `google.genai.types` configs for Go transport under D1; comments/examples use Go ids.
- **`generate_text`:** only `go` and `ollama` branches; no `gemini_client`/`gemini_api_key` locals; no `call_gemini`;
  no automatic paid fallback (current behavior). `api_key`/`allow_fallback`/`fallback_model` accepted only as
  deprecated no-ops if callers/tests require signature compatibility; remove Gemini semantics. Unknown model ids
  that look Gemini (`gemini-*`) error clearly (or are rejected in provider resolution) rather than route to Go/Google.
- **`ProviderText`/`GoText`:** `ProviderText` supports `go`/`ollama`; `_gemini_text`/`GeminiText` removed. Go call
  uses `GoText`/`go_transport.go_client()` and `OPENCODE_GO_API_KEY` only. `engines/gm_llm.py`: remove `api_key()`,
  `GeminiText`, `DEFAULT_GEMINI_MODEL`; `make_llm` builds GoText or ProviderText (Go/Ollama) or returns `None`
  template fallback when disabled/no Go key; no Gemini branch. `engines/llm_provider.MODEL_PRICES` keeps only Go rows;
  `cost_estimate` bases `allowance`/`local`/`unpriced` (no Gemini cash row; if JR wants a Go list-price basis, keep
  existing allowance note semantics).
- **`db/llm_usage.py`:** `normalize_model_name` drops `gemini:` special case, keeps `ollama:` and `:level` stripping
  for Go ids; `_usage`/`UsageMeter` keep SDK response shape because Go transport uses the Go-compatible SDK.
- **`engines/llm_provider.retry_options` / `client_http_options`:** keep for Go transport under D1; no Gemini
  fallback language.

### 2.2 Newsroom sites, fact gate, commission, media guard, agent memory

- `newsroom/fact_gate.py`: `client_for_model` returns Go client for Go model ids only (`go_transport.go_client`),
  rejects/returns error for `gemini-*`/non-Go ids; no `GEMINI_API_KEY` read/media_guard.gemini_client. Default stays
  `deepseek-v4.1-flash` (Go). `ask_checker` keeps `google.genai.types` config for Go transport (D1) or uses shared
  `make_content_config`; tests assert no Gemini fallback/key.
- `newsroom/custom_commission.py`: `classify_prompt` requires/accepts Go model ids only (default
  `DEFAULT_WRITER_MODEL = glm-5.3-flash`); uses `go_transport.client_for_model` Go-only/`go_client`; remove Gemini key
  / `.env` parsing and Gemini error string; remove `api_key` arg plumbing from `execute_commission` and callers
  (`server/debug_api.py` doesn't pass key; check callers `git grep execute_commission`); CLI help "Go model id".
- `newsroom/social_writer.py`: remove paid Gemini `PRICES` rows; `billing` returns `allowance` for Go ids, `local`
  for Ollama, `priced` only if any non-Gemini priced model remains (none by default -> `unpriced`), `cost_note` labels
  accordingly. Remove `provider="gemini"`/`gemini-*` route branch, `load_api_key`/`_gemini_client` path; Go ids use
  `go_transport.go_client` (or injected Go client); Ollama path stays; rewrite turns use `google.genai.types` only if
  D1 keeps Go SDK (or OpenAI-compatible messages if D1-B). Keep JSON contract/clean/guards/rewrite.
- `newsroom/social_publish.py`: delete `_gemini_client`; `_model_client` returns Go client for Go ids (writer handles
  Ollama path) and raises for unsupported/Gemini ids; remove GEMINI key error/docstring.
- `newsroom/swarm_dispatcher.py`: remove `api_key` constructor loading/env scans; live path: if injected `client` use
  it (comparison seam); else Go model -> `go_transport.go_client()`, build Go AFC chat via SDK (D1) with tools as
  today, UsageMeter across calls; Gemini/unknown model -> error/skip with Go-only failure reason, never Google client
  or `GEMINI_API_KEY` message; exception strings "Error calling model/Go". Memory extraction call uses new
  `agent_memory` helper (Go) without `api_key`. Keep `client`/`capture` seam and fact-gate rewrite integration.
- `newsroom/agent_memory.py`: remove Gemini provider/prefix/env branches; provider resolution via `model_provider`
  returns `go`/`ollama` only; `summaries_enabled` checks `OPENCODE_GO_API_KEY` for Go (and no key needed for Ollama if
  local; or explicit local check); `llm_text` no Gemini key forwarding; rename `gemini_text` -> `memory_text`/keep
  deprecated alias only if needed within wave then remove; `refresh_season_summaries` drops `api_key` param (or accepts
  ignored keyword temporarily), uses `media_guard.model_client("go", label=...)`/Go client; update `weekly_run` caller
  and `swarm_dispatcher` takes call.
- `newsroom/media_guard.py`: remove `gemini_client`; `model_client(provider, api_key=None, label=...)` returns Go
  client for `"go"` only (ignores `api_key`/kept keyword for compatibility), None for Ollama/unknown; update docs
  ("Go/Google-compatible SDK client timeout/retry", not Gemini API).
- `newsroom/press_room.py`, `weekly_run.py`, `run_context.py`, `model_default.py`, `offseason_run.py`,
  `config/social_desk.json`: wording/provider rule docs to Go/Ollama; defaults unchanged Go (`PRESS_MODEL`,
  `DEFAULT_WRITER_MODEL`, `MEMORY_MODEL`, `SOCIAL_MODEL`, `DEFAULT_INBOX_MODEL`); `press_provider` accepts Go/Ollama
  ids/env, rejects/ignores gemini; `weekly_run` `--dry-run`/`--model` help; no live API behavior change beyond provider
  rejection.

### 2.3 Tool loop / D5 retirement

- **D5 recommended option:** delete `newsroom/tool_loop/gemini_loop.py` and `newsroom/tool_loop/router.py`; remove
  their exports from `newsroom/tool_loop/__init__.py` (`run_gemini_tool_loop`, `execute_agent_tool_loop`,
  `resolve_tool_loop_provider`); update `models.py`/`README.md` wording to OpenAI-compatible loop + Go
  Google-compatible SDK transport that live `swarm_dispatcher._execute_agent` uses; keep `openai_loop.py`,
  `go_transport.py`, `go_allowance.py`, `schema.py`/models. Optional alternative if JR Q-D5 wants a dispatch helper:
  keep a minimal `router.py` OpenAI-compatible-only (no `gemini` provider/prefix/default; raise unsupported for
  `gemini`) and keep only its non-Gemini tests; plan default is delete (no live caller).
- **`go_transport.py`:** keep `GO_GOOGLE_BASE_URL`, `go_client`, `go_api_key`, `is_go_model`, allowance metering,
  `client_for_model` Go-only; remove Gemini branch at `:305-309`; `client_for_model(model, api_key=None, go_key=None,
  session=None, label="")` returns Go client for Go ids and raises `ValueError` for `gemini-*`/unknown (no Google
  client build); update docstrings; keep `_NON_GO_PREFIXES`/referencing Gemini ids as rejection list.
- **D5 tests:** rewrite/retire `TestGeminiToolLoop` + Gemini sections of `TestToolLoopRouter` in
  `tests/test_openai_tool_loop.py` (keep OpenAI/opencode-go/loop tests); no `gemini_loop.py`/`router.py` imports;
  no `run_gemini_tool_loop`/`execute_agent_tool_loop`/`resolve_tool_loop_provider` exported; add guard test asserting
  modules absent and `go_transport.client_for_model("gemini-...")` refuses without `google.genai.Client` Google
  construction. Do not modify prune-owned files.
- **D1 transport types:** `engines/llm_config.py`, `llm_provider.retry_options`, `fact_gate.py`, `custom_commission.py`,
  `social_writer.py` rewrite turns, `swarm_dispatcher.py` AFC chats keep `google.genai.types` against Go client under
  D1; all client construction uses `go_transport.go_client`/Go base URL with `OPENCODE_GO_API_KEY`. If JR picks D1-B
  (no google-genai dependency), a separate transport unit migrates these calls to `openai_loop.py`/OpenAI-compatible Go
  endpoint and removes `requirements.txt:17`; plan's wave structure otherwise reduces to those files being D1-B work.

### 2.4 Local league-memory embeddings (Q2)

- `newsroom/league_memory.py`: `DEFAULT_MODEL` becomes the selected local model id (e.g.
  `qwen3-embedding:0.6b` / `embeddinggemma` or local ONNX tag; Q2). Implement a built-in local embedder:
  - Option A (recommended default if Ollama is present/agreed): local Ollama HTTP embedding via existing
    `get_ollama_base_url()` (`POST /api/embed` or `/api/embeddings`, check API shape), keyless, batch loop, timeout;
    optional env `LOCAL_EMBED_MODEL`/`OLLAMA_MODEL_LEAGUE_MEMORY`/`LEAGUE_MEMORY_MODEL` with local model default.
  - Option B: Python ONNX/sentence-transformers local model (EmbeddingGemma-300M/Qwen3-Embedding-0.6B) loaded locally,
    no network, no key; dependency/packaging implications documented.
  - Keep `_MOCK_EMBEDDER`/`_LOCAL_EMBEDDER` hooks for tests; if no local backend configured, raise clear error /
    fail-open writer tool behavior as today (article writer should not crash? check `search_league_memory` callers;
    currently `embed_text` raises on missing key and writer tool catches? inspect `newsroom/db_tools.py` behavior and
    preserve soft failure with clear message "local embedding unavailable").
- Remove Gemini API branch (`:119-163`), `api_key()` (`:47-49`), Google pricing comment/estimate (`:455`); CLI
  `--dry-run` prints local estimate/local model and no dollar cost (or "local: $0.00"); update help text/default.
- Re-index migration (run in implementation wave on explicit database/scratch first, never uncontrolled live):
  `python3 -m newsroom.league_memory index --model <local> --commit` after backup/check; old `gemini-embedding-001`
  rows are dimension-filtered by `:633` and become invisible until re-embedded; plan includes a backup table or
  idempotent re-index (ON CONFLICT updates embeddings/model per source). `PROJECT_SPEC` schema line dimension update
  (from 3072 to selected dimension; `REAL[]` untyped) and `model` values. No DB writes in this study; execution wave
  requires JR/DB ops approval? Existing plan practice: scratch first then documented CLI; plan notes live re-index as
  an explicit step with backup/rollback (copy table / pg_dump) and JR confirmation before live re-embed if needed.

### 2.5 Headshots / portraits (Q3)

- `headshots/make_headshot.py`: keep deterministic `appearance`/prompts/`parse_line`/`_color_cache`/`team_colors`;
  make `team_colors` a pure lookup of the 32-team table (no Gemini text call; for unknown team return/raise clearly
  rather than call a model). Remove `google.genai` imports, `get_client`, `IMAGE_MODEL` Gemini id, `TEXT_MODEL`,
  `ref_image` Gemini image call, and `build_batch_request` Gemini Batch JSONL (replace with local job metadata
  function only if any caller/docs need it; otherwise delete and update `HEADSHOT_PIPELINE` historical note).
  `make_headshot(...)` calls `headshots.local.generator.generate_headshot(prompt=..., ref_image=..., backend=...)`
  (ComfyUI primary per Q3; respect `USE_LOCAL_HEADSHOTS`/`LOCAL_HEADSHOT_BACKEND`; no silent fallback to any API; if
  local backend unavailable raise clear error). CLI description/key gate removed; local backend required.
- `headshots/rookie_headshots.py`: remove `google.genai` imports, `ensure_api_key`, `get_thread_client`, Gemini
  `IMAGE_MODEL` import (use shared local prompt/model constants), Gemini image retry/client call; generate image bytes
  through local generator (`generate_headshot`/adapter or helper), preserve rembg, `static/players/{id}.webp`,
  backup webp, DDS export and batch/logging APIs (`generate_rookie_headshots(season, ..., log_fn=...)`). Missing local
  backend raises clear error so `pipeline/weekly_engines.step_rookie_headshots` fails with explicit message (no paid
  fallback). `headshots/audit_roster_portraits.py` can keep `patch_headshot_generator` if signature preserved or call
  local path directly; remove monkeypatch dependency if practical.
- `headshots/local/adapter.py`: keep local routing/patch functions/tests, update patch wrappers to new local-only
  functions/signatures; remove `_MockGenAIResponse` if no test needs old shape; ensure `make_headshot`/`rookie` imports
  no google-genai; update `headshots/local/README.md:3,13`, `headshots/headshot_appearance_generator.py:7`; keep
  `headshots/coach_headshots.py` importing static `team_colors` (add `test_coach_headshots` regression).
- Optional reuse: if `headshots/portraits/season_backends.py` (other session) is merged before U5, U5 may import its
  ComfyUI/Antigravity helper read-only or keep `headshots.local.backends.ComfyUIBackend`; **do not edit seasonal plan
  files**. Antigravity subscription image edits are an optional fallback only via an offline command/session adapter,
  never `GEMINI_API_KEY`/paid API; no automatic call from batch loops unless JR selects Antigravity fallback in Q3.
- `tools/appearance_packets.py` + `docs/canonical_profiles/appearances/README.md`: per Q3/D7 replace AI Studio/Gemini
  web packet text with local ComfyUI or Antigravity subscription (`agy`) workflow instructions; keep manifest/packet
  mechanics. Do not rewrite `status.json` `"nano-banana-3"` provenance unless Q3/Q5 says; add a note that
  `nano-banana-3` is Antigravity subscription provenance if confirmed.

### 2.6 Tools cleaners and voice_cast (Q4)

- `tools/llm_compare.py`: docs/help examples Go/Ollama; `parse_model_spec` accepts Go/Ollama/unprefixed models and
  rejects `gemini-*` with clear error (or leave provider to reject; test pins rejection); remove `api_key` propagation
  or make no-op; `estimate_cost` for Go/Ollama/unpriced only; update HTML/report text only if it says Gemini.
- `tools/social_model_compare.py`: remove `load_api_key`/Gemini key check/Gemini client branch; default `--models` to
  Go ids (`glm-5.3-flash` + `muse-spark-1.3-contributor` or `deepseek-v4.1-flash`); use Go writer client for Go models
  (if any model unsupported, refuse); `PRICES` becomes empty/Go-allowance so projection records `$0` allowance/no
  card; update `--max-spend-usd` docs if needed. `load_old_writer` old git revision may still contain Gemini branch at
  `OLD_WRITER_REV`; its prompt build is old code, keep `types` shim only for its Go/rewrite path or restrict old
  writer to Go models; document that `OLD_WRITER_REV` is historical prompt source, not a Gemini call route (tests use
  fake client/dry-run).
- `tools/latency_spike.py`: docstring Go/local; missing-model message names `OPENCODE_GO_API_KEY` for Go (and local
  Ollama no-key note if applicable), no GEMINI branch; press model default `press_room.PRESS_MODEL` (Go) only.
- `tools/article_model_compare.py`: remove Gemini `PRICES` row/default models/client/key reads; models Go-only
  (`DEFAULT_MODELS` Go ids); `client_for_model` returns Go `go_client` or error for unsupported; judge Go client via
  `types` (D1); docs.
- `tools/persona_side_by_side.py`: default model Go (`glm-5.3-flash`), no API key check (Go client from writer), docs
  "model calls"; remove Gemini wording.
- `tools/article_factcheck.py:171` help Go id; `tools/verify_newsroom.py:1`, `tools/verify_session.sh:4` wording;
  `tools/offseason_check/scratch.py:87` keep defensive scrub or neutral; `tools/mu_coord/client.py:79` comment neutral
  (and `test_mu_coord_client.py` fixture name optional); `tools/liveliness_experiment/cases.py` historical labels note;
  `tools/antigravity_usage.py:27` wording list-price reference; keep all Antigravity tooling.
- `tools/voice_cast/*` + `tests/test_voice_cast_*.py`: Q4 recommended **retire/shelve** Gemini TTS/Live scaffold:
  delete the package and its five test files (or move to `docs/_archive`/git history as JR prefers), remove
  `PROJECT_SPEC` layout/§7.16 active description (replace retired note), mark `VOICE_CAST_SCAFFOLDING_PLAN`/D34
  superseded; leave git-ignored `data/voice_cast/` untouched or archive to a backup path only with JR's word (no
  deletion without confirmation). If JR chooses local TTS port instead: rewrite `render.py`/`design.py`/`__main__.py`
  to local Kokoro/Piper/XTTS backend, remove Google client/key/model ids/prices/cap wording, rewrite tests to fake
  local engine, keep registry format/cache/CLI; plan recommends retirement now to avoid a new untested TTS effort.

### 2.7 Docs, spec, env, active wording, guard test, and Q5 historical policy

- `.env.example`: remove lines `7-8` and update AI/vision comment to OpenCode Go allowance + optional Ollama; mention
  local embeddings/images need no API key. `README.md:18` env list update. `requirements.txt`: keep `google-genai` only
  if D1; remove in D1-B.
- `PROJECT_SPEC.md`: orchestrator applies spec changes after each wave (not unit-owned): active sections/layout rows
  in audit §5.2 all 83 non-subscription lines/phrases; add no new Gemini API route; keep Antigravity `gemini-4-*`
  subscription lines and update any "Gemini agent" generic wording only if Q6; update §7.12 tool loop to delete
  `gemini_loop.py`/`router.py` entries; §7.16 voice cast retired; update model standard §7.3/§7.8/§7.12 to Go/Ollama
  and local embeddings/images; update schema `league_memory` dimension (Q2); update CLI setup/commands/env/docs rows.
- Active docs: `docs/reference/OPEN_DECISIONS.md` add dated 2026-12-16 JR decision retiring Gemini Developer API
  (D3 amended: explicit Gemini route removed; fact gate/embeddings/image/TTS per Q2/Q3/Q4; historical TTS D34
  superseded/retired or local per Q4); update active route sentences; keep historical decision rationale dated if
  Q5. `docs/not_started/PILOT_AGENTIC_PLAN.md` remove Gemini cloud VLM option/pricing/route -> Go/local only.
  `docs/not_started/TWEET_GENERATION_PLAN.md` remove live Gemini baseline arm/route -> Go/Ollama; mark past read
  numbers historical if retained. `docs/reference/TRAINED_MODEL_OPPORTUNITIES.md` update current-route claims,
  preserve local-embedding recommendation. `docs/reference/TRADEOFF_REGISTER.md` annotate/supersede Gemini/D34 entries
  where active; active reference docs that still present Gemini as available route get superseded note. `docs/reference
  OPEN_DECISIONS.md`, `CLOSE_OUT_CHECKLIST.md` active wording; `CLAUDE.md`/`AGENTS.md` generic agent mentions optional
  (keep Antigravity Gemini 4 skill docs).
- **Guard test** (new `tests/test_gemini_api_retirement.py`, owned by U8 final wave): offline AST/regex scan over
  active production paths (`engines/`, `newsroom/`, `headshots/`, `tools/`, `pipeline/`, `server/`, `db/`,
  `personality/`, excluding tests/docs/archive) and active config/env docs (`PROJECT_SPEC.md` active? maybe scan only
  code/config to avoid historical prose; scan `.env.example`, `README.md`, `tools/voice_cast` absence, active
  `[".env.example"]`): fail on `GEMINI_API_KEY`/`GOOGLE_API_KEY` identifiers/strings, `gemini-3`, `gemini-2.5`,
  `gemini-embedding`, `nano-banana-2`, `gemini-.*-tts`, `gemini-3.8-live`, `call_gemini`, `GeminiText`,
  `gemini_client`, `gemini_loop`, `provider.*gemini` (except rejection guard constants/docs allowed lists), and
  assert `newsroom/tool_loop/gemini_loop.py` and `router.py` absent (if D5 deletion chosen); assert
  `go_transport.go_client` base URL constant is Go and no `genai.Client` construction without Go `http_options` base
  URL in active code (allow whitelist in `go_transport.go_client` only); assert Antigravity `gemini-4-*` subscription
  tooling still exists (do not accidentally delete). Guard must be updated if D1-B changes transport.
- **Historical Q5 (conditional U9):** recommended annotation/archive path — add a short superseded note or move
  historical docs under `docs/_archive/` only if JR chooses; do not rewrite historical numbers/quotes; `docs/done/**`,
  `docs/sample_articles/**`, `docs/writers/**`, historical `docs/reference/measurement` docs, `AUDIT_LEDGER` lines
  are immutable historical evidence. If JR wants literal zero-reference scrub instead, U9 lists every appendix file
  from audit §5.4 and applies mechanical doc text replacements/redactions in a dedicated docs-only PR with
  `tools.commit_paths`, accepting loss of historical accuracy; still never touch `MuPhone` (separate owner).

---

## 3. Risks and unknowns

| # | Risk or unknown | How we find out | If it goes wrong |
|---|---|---|---|
| R1 | Removing Gemini branches may break a call site/test that still expects `GEMINI_API_KEY` error text or injects a Gemini-shaped client (47 test files touch Gemini). | Per-unit targeted tests + full offline suite after each wave; `git grep` guard test; explicit `api_key` deprecation compatibility in U1/U3. | Fix call sites in same wave/writer unit; keep `api_key` accepted-ignored only as compatibility keyword where needed for external callers, never read/use it; add regression tests. |
| R2 | `google-genai` transport vs removing SDK: if D1 keeps Go transport, `google.genai.types` imports remain and audit's "no references" is narrower (only key/client Google endpoint removed). | JR D1 decision; guard test whitelists `go_transport.py`/SDK types; docs state Go transport exception clearly. | If JR prefers zero google-genai dependency, execute D1-B transport migration to OpenAI-compatible Go endpoint (`openai_loop`/HTTP) before removing requirement; larger wave/risk tracked separately. |
| R3 | Local embedding switch changes dimension/model; existing `league_memory` rows unsearchable or mixed dimensions; retrieval quality/precision shifts. | Q2 model choice; scratch DB `tests/test_league_memory.py`; retrieval spot-check on known queries before live re-index; dimension filter `:633`. | Keep old rows untouched/invisible until re-index; backup table/pg_dump; provide rollback; smaller local model acceptable; document quality caveat. Do not silently call Gemini fallback. |
| R4 | Headshot generation has no local backend running/configured in weekly pipeline; `step_rookie_headshots` raises and stops ingest where Gemini was previously used. `SEASONAL_PORTRAIT_PLAN` owns new seasonal backends not yet merged. | Q3 decision; verify local ComfyUI/diffusers backend config on PC (`LOCAL_HEADSHOT_BACKEND`, ComfyUI host) before enabling; tests mock local generator; seasonal plan S9/R10 coordination. | Fail loud/explicit WeekStopped with clear "local headshot backend not configured" message (acceptable vs paid fallback per JR); operator configures ComfyUI or runs offline; optional Antigravity subscription adapter only if JR approves Q3; no paid API fallback. |
| R5 | `voice_cast` deletion removes tests/module; `tools/appearance_packets` AI Studio manual flow tied to canonical appearance tree owned by other session. | Q4/Q3 decisions; coordinate file ownership with seasonal/appearance owners; don't touch canonical status/manifest unless Q3/Q5 says. | Retire only `tools/voice_cast` + its tests/spec layout entry; keep canonical appearance tree/hashes; if local TTS wanted later, separate plan. For appearance packets, update text workflow only. |
| R6 | Concurrent sessions editing `PROJECT_SPEC.md`/`docs/not_started/TEST_SUITE_PRUNE_PLAN.md`/`docs/not_started/SEASONAL_PORTRAIT_PLAN.md` cause rebase/line conflicts; `execute-test-prune` owns `test_openai_tool_loop.py`? (no, D5 says our session owns router/gemini_loop/tests; prune session explicitly must not edit them). | Read board/claims before editing; use `tools.commit_paths` by path/hunk ranges for spec; do not edit prune/seasonal-owned files; check `git status`/log before merging. | Keep their files untouched; rebase/merge by path helper; ask JR only on same-line conflict. |
| R7 | Historical docs scrub (Q5) risks huge noisy diff or accidentally touching Antigravity docs/skills. | Q5 decision; appendix §5.4 inventory; guarded file list excludes `.agents/skills/**` subscription docs except wording notes. | Default recommended archive/annotation path; avoid mass rewrite; never alter Antigravity agent tooling/docs or `MuPhone`. |
| R8 | `MuPhone/` dirty submodule or local `.env` holds Gemini key; removing env var before code cleanup breaks current paid paths; touching MuPhone would mix dirty work. | Ops sequence: code cleanup waves first, then remove `.env` key line; check `MuPhone` only with JR confirmation; don't read/print values. | Leave `.env` untouched during code waves except documenting; remove line only after all Gemini readers gone (guard test/grep); MuPhone deferred separate. |
| R9 | Guard test false positives/negatives: `google.genai` imports in Go transport/tests/Antigravity docs. | Design explicit allowlist (`go_transport.py` base URL, SDK type imports with Go client, Antigravity `gemini-4-*` strings) and test both guard modes; run against active paths. | Narrow guard to forbidden API seams/keys/models/env; keep transport/subscription exceptions documented; audit final `git grep` review. |

**Spike first:** none required for text/go transport (already Go production defaults). Before U4 live re-index, run a
short local embedding spike on CPU/GPU with chosen Q2 model (e.g. embed 20 known chunks/query in scratch/offline,
measure dimension/runtime and retrieval sanity; no Gemini calls). Before U5 production roster ingest, confirm the
local image backend (`LOCAL_HEADSHOT_BACKEND=comfyui` or diffusers) can generate one test PNG on the PC; if not
available, merge code with explicit error and schedule PC config separately (no paid fallback).

---

## 4. Tests (synthetic, no live DB/API calls)

Run with `pytest -m "not integration" <files>` in repo `.venv`; integration tests only on `madden_test` per existing
policy. Every unit adds/adjusts tests and runs its targeted files; final wave runs full offline suite.

- **U1 (text seam):**
  - `tests/test_llm_config.py`: Go model ids for parse/thinking/config; `make_content_config(None)` uses Go default;
    no GeminiText/gemini_text tests.
  - `tests/test_llm_provider.py`: default provider `go`; `gemini` provider/prefix/env rejected; no `call_gemini`
    import/call; Ollama path/no fallback tests preserved; Go log/usage tests; `resolve_fallback_model` no Gemini id;
    `ProviderText` only Go/Ollama; `MODEL_PRICES` has no Gemini keys and `estimate_cost("gemini-3.8-flash", ...)`
    is unpriced/refused rather than cash.
  - `tests/test_llm_provider_go.py`: keep all Go/GoText/ProviderText/Ollama/model resolution/usage/allowance tests;
    remove Gemini-name/provider/model tests; add refusal tests for `gemini-*`, `LLM_PROVIDER_*=gemini`, no
    `google.genai.Client` build when Gemini named, `make_llm` returns None/Go only with no GEMINI key effect.
  - `tests/test_agent_memory.py`: Go/Ollama provider only; `gemini_text` removed/renamed; Go key gate; no API key
    forwarding; summaries Go path same timed client test.
  - `tests/test_llm_usage.py`: model normalization Go/Ollama, no `gemini:` case (or generic removed), meter counts Go.
- **U2 (Go transport + D5):**
  - `tests/test_go_transport.py`: Go client base URL/session header/key-only/ledger/real-SDK-stub tests kept;
    `is_go_model` rejects `gemini-*`; `client_for_model` Go-only and `gemini-*` raises without constructing Google
    client; import-without-SDK behavior preserved (if D1).
  - `tests/test_openai_tool_loop.py`: retire `TestGeminiToolLoop`/Gemini router tests/imports; keep OpenAI loop, schema,
    endpoints, opencode-go alias, env provider tests; assert deleted modules absent/not importable if D5 delete.
  - `tests/test_media_guard.py` (shared Go timeout/retry tests after U1/U3; assign U2 or U3? **Ownership: U3 owns**
    after U1? Plan file ownership below assigns `test_media_guard.py` to U3 to avoid overlap; U2 owns only
    `test_go_transport.py`, `test_openai_tool_loop.py`): U3 removes gemini_client/call_gemini/Gemini embedder tests,
    tests Go client timeout/retry, Ollama no fallback, rate-limit/allowance behavior, no GEMINI env patches.
- **U3 (newsroom sites / headshots? Split U3 short-call sites, U4 embeddings, U5 headshots):**
  - U3 owns `tests/test_fact_gate.py`, `test_swarm_fact_gate.py`, `test_custom_commission.py`,
    `test_social_writer_go.py`, `test_social_writer.py`, `test_social_publish.py`,
    `test_social_model_compare_spend.py`? (tool test U6; move to U6; U3 owns writer/publish tests), `test_swarm_capture.py`,
    `test_article_saving.py`, `test_article_jobs.py`, `test_press_room.py`, `test_press_wiring.py`,
    `test_inbox_voice.py`, `test_gm_personas.py`, `test_weekly_run.py`, `test_agent_memory.py`? U1 owns agent_memory
    tests; U3 changes weekly_run caller tests; coordinate). Tests assert: fact_gate/custom_commission/social writer/
    publish/swarm answer without any `GEMINI_API_KEY` or Google client; Go model routes to Go; missing Go key raises
    Go error/no save; `gemini-*` model rejected (custom/social/writer) rather than building Gemini; Agent Wire cost
    labels allowance/local/unpriced no priced Gemini; press/inbox provider only Go/Ollama; agent memory summaries Go
    key; article saving Go missing-key/exception tests; memory extraction uses Go helper no api_key.
  - U4 owns `tests/test_league_memory.py`: mock/local embedder seams, default model local, no Gemini key/client/file
    read, local embed error path clear, dimension filtering/search with local vectors; `tests/test_media_guard.py`
    embedder retry test removed/moved to local path. (Test may need no real DB; existing integration tests skip/mark
    accordingly.) Add local embedder unit test with fake HTTP/local function.
  - U5 owns `tests/test_rookie_headshots.py`, `test_local_headshot.py`, `test_coach_headshots.py` (if changed):
    local generator mock path produces PNG/webp/backup/DDS; no `GEMINI_API_KEY`/`get_thread_client`/`google.genai`
    import; missing local backend raises; `make_headshot.team_colors` static 32 teams/unknown raises or deterministic;
    `build_batch_request` absent or local manifest; adapter patch tests updated; coach_headshots colors static.
- **U6 (tools):**
  - `tests/test_llm_compare.py`: Go/Ollama model specs, Gemini ids rejected, costs Go/allowance/unpriced, report
    generation preserved.
  - `tests/test_latency_spike.py`: missing model names Go key only; no GEMINI key text; Go press default.
  - `tests/test_article_model_compare.py`: Go model costs/defaults/judge; Gemini model rejected/no price row;
    blind/scoreboard preserved.
  - `tests/test_social_model_compare_spend.py`: no Gemini priced model; Go allowance $0/unknown behavior and ceiling
    preserved/adapted.
  - tests for `tools/persona_side_by_side.py` if present (none direct; add CLI default/Go key behavior if practical),
    `tools/article_factcheck.py` help text if tested.
- **U7 (voice_cast, gated Q4):** if retire, delete `tests/test_voice_cast_{cli,design,probe,registry,render}.py`
  with package and guard test asserts package absent/not imported; if local port, rewrite tests to fake local engine,
  no google-genai/key/model ids/prices.
- **U8 (docs/env/guard test):**
  - New `tests/test_gemini_api_retirement.py`: offline guard as §2.7; tests both pass now and fail if a synthetic
    forbidden token (`GEMINI_API_KEY`, `gemini-3.8-flash`, `call_gemini`, `gemini_client`, `gemini_loop`) is injected
    into fixture temp file/import scan; allowlist tests confirm `go_transport.go_client` Go endpoint and Antigravity
    `gemini-4-*` agent tooling remain.
  - `tests/test_mu_coord_client.py` neutral secret fixture update if changed; no other behavior.
  - Docs check: run `git grep -i` audit command on active paths (guard test also); ensure `.env.example` has no
    `GEMINI_API_KEY`, README no paid key line, `PROJECT_SPEC` active lines 0 non-subscription Gemini API hits.
  - Full offline suite after final wave: `pytest -m "not integration"` (or repo standard suite command) with known
    baseline; no live model calls.
- **Integration/human checks:** U4 live re-index on backup/scratch/local DB with JR approval; U5 one local ComfyUI image
  test on PC if available; no paid API calls; `MuPhone` untouched.

---

## 5. Work breakdown and exclusive file ownership

Shared files (orchestrator only, never owned by a unit): `PROJECT_SPEC.md`, this plan, `docs/in_progress/` move when
approved, `CLAUDE.md`/`AGENTS.md` (if Q6 generic wording). No unit edits another unit's files or `MuPhone/`, prune-owned
files, seasonal-plan files (`docs/not_started/SEASONAL_PORTRAIT_PLAN.md`, `headshots/portraits/season_backends.py`), or
Antigravity subscription tooling except explicit wording rows below.

### U1: Text provider seam + agent-memory/media/usage core (Wave 0)

- **Owns:** `engines/llm_config.py`, `engines/llm_provider.py`, `engines/gm_llm.py`, `newsroom/agent_memory.py`,
  `newsroom/media_guard.py`, `db/llm_usage.py`, `tests/test_llm_config.py`, `tests/test_llm_provider.py`,
  `tests/test_llm_provider_go.py`, `tests/test_agent_memory.py`, `tests/test_llm_usage.py`; no other files.
- **Reads:** audit §2.1/§2.2, `PROJECT_SPEC` §7.12/model standard excerpts, audit §4 tests; board claims.
- **Depends on:** none (Q1 D1 assumption: keep google-genai Go transport; if Q1=D1-B, stop and re-scope transport).
- **Done when:** provider seam has only Go/Ollama, default Go, no Gemini provider/prefix/key/client/pricing; all Gemini
  clients/branches gone; targeted tests pass; no import of `call_gemini`/`GeminiText` in owned files.
- **Verify:** `pytest -m "not integration" tests/test_llm_config.py tests/test_llm_provider.py tests/test_llm_provider_go.py tests/test_agent_memory.py tests/test_llm_usage.py`; `git grep -n "GEMINI_API_KEY\|GOOGLE_API_KEY\|gemini-3\.8\|gemini-2\.5\|call_gemini\|GeminiText" engines/llm_config.py engines/llm_provider.py engines/gm_llm.py newsroom/agent_memory.py newsroom/media_guard.py db/llm_usage.py` (only explicit refusal tests/comments remain, ideally none).

### U2: Go transport boundary + D5 tool-loop retirement (Wave 0)

- **Owns:** `newsroom/tool_loop/go_transport.py`, `newsroom/tool_loop/gemini_loop.py` (delete), `newsroom/tool_loop/router.py`
  (delete recommended; or rewrite to OpenAI-only if Q-D5), `newsroom/tool_loop/__init__.py`, `newsroom/tool_loop/models.py`,
  `newsroom/tool_loop/README.md`, `tests/test_go_transport.py`, `tests/test_openai_tool_loop.py`.
- **Reads:** audit §2.3, `TEST_SUITE_PRUNE_PLAN` D5/§2.5/§4, `TEST_SUITE_AUDIT.md` router note, audit §4 tests; check
  board for `execute-test-prune` claims (do not edit their files).
- **Depends on:** none for file edits; U1 interface fixed in plan (`llm_provider` no Gemini; `go_transport` Go-only).
  Run Wave 0 parallel with U1; if `go_transport.client_for_model` signature removes `api_key`, coordinate with U3/U6 in
  Wave 1.
- **Done when:** `gemini_loop.py`/`router.py` deleted and exports removed (or D5 alternative implemented), `go_transport.py`
  Go-only with clear error for `gemini-*`/unknown, README/models no Gemini claims, Go ledger/header/no-key behavior
  preserved; targeted tests pass.
- **Verify:** `pytest -m "not integration" tests/test_go_transport.py tests/test_openai_tool_loop.py`; `git grep -n "gemini_loop\|run_gemini_tool_loop\|execute_agent_tool_loop\|resolve_tool_loop_provider" newsroom/tool_loop` (only no/legacy comments if intentional); test `go_transport.client_for_model("gemini-3.8-flash")` raises without Google client.

### U3: Newsroom short-call sites, fact gate, commission, social, writer, dispatcher, wording (Wave 1)

- **Owns:** `newsroom/fact_gate.py`, `newsroom/custom_commission.py`, `newsroom/social_writer.py`,
  `newsroom/social_publish.py`, `newsroom/swarm_dispatcher.py`, `newsroom/press_room.py`, `newsroom/weekly_run.py`,
  `newsroom/run_context.py`, `newsroom/model_default.py`, `newsroom/offseason_run.py`,
  `newsroom/config/social_desk.json`, tests: `tests/test_fact_gate.py`, `tests/test_swarm_fact_gate.py`,
  `tests/test_custom_commission.py`, `tests/test_social_writer_go.py`, `tests/test_social_writer.py`,
  `tests/test_social_publish.py`, `tests/test_swarm_capture.py`, `tests/test_article_saving.py`,
  `tests/test_article_jobs.py`, `tests/test_press_room.py`, `tests/test_press_wiring.py`, `tests/test_inbox_voice.py`,
  `tests/test_gm_personas.py`, `tests/test_weekly_run.py`, `tests/test_media_guard.py`, `tests/test_swarm_feed_ids.py`,
  `tests/test_article_factcheck.py` (only if help/forbidden wording changed; else untouched).
- **Reads:** audit §2.2/§4; U1/U2 interfaces (`llm_provider`, `agent_memory`, `media_guard`, `go_transport`, deleted
  tool_loop modules); `PROJECT_SPEC` relevant sections for exact expected behavior.
- **Depends on:** U1, U2 (provider seam and transport boundary merged first).
- **Done when:** all owned active modules have no `GEMINI_API_KEY`/`GOOGLE_API_KEY`/Google endpoint client/Gemini model
  route/pricing/key messages; defaults Go; Go/Ollama paths and no-paid-fallback preserved; tests updated and passing;
  no change to `test_agent_memory.py` (U1) or tool tests (U6).
- **Verify:** targeted owned tests; `git grep -n "GEMINI_API_KEY\|GOOGLE_API_KEY\|gemini-3\|gemini-2\|gemini_client\|call_gemini\|gemini_text\|Gemini error\|provider=\"gemini\""` over owned files (only explicit refusal tests/comments or none).

### U4: Local league-memory embeddings + re-index (Wave 0 or 1; gated Q2)

- **Owns:** `newsroom/league_memory.py`, new local embedder helper module if needed (e.g. `newsroom/local_embeddings.py`,
  name owned by U4), `tests/test_league_memory.py` (and any new `tests/test_local_embeddings.py`).
- **Reads:** audit §2.2/§3.2/§5.2; `docs/reference/TRAINED_MODEL_OPPORTUNITIES.md:26`; Q2 decision; existing
  `newsroom/league_memory.py` local hook/CLI/tests.
- **Depends on:** none for code if local embedder standalone (can run Wave 0 with U1/U2); Q2 answer needed before
  final model id/re-index; if no Q2 answer, implement testable local backend + env-config with documented default
  pending Q2? Plan gates live re-index on Q2.
- **Done when:** no Gemini embedding default/key/client/pricing branch; local embedder works offline/fake HTTP test;
  CLI/docs show local model and no dollar cash estimate; tests pass; re-index runbook/script (command/backup/rollback)
  documented in plan/spec, live re-index executed only with JR approval/backup.
- **Verify:** `pytest -m "not integration" tests/test_league_memory.py`; `git grep -n "GEMINI_API_KEY\|GOOGLE_API_KEY\|gemini-embedding-001\|google import genai" newsroom/league_memory.py newsroom/local_embeddings.py` (none); dry-run output shows local model.

### U5: Headshots/portraits local-only path (Wave 1; gated Q3)

- **Owns:** `headshots/make_headshot.py`, `headshots/rookie_headshots.py`, `headshots/coach_headshots.py` (only import
  compatibility), `headshots/local/adapter.py`, `headshots/local/README.md`,
  `headshots/headshot_appearance_generator.py`, `headshots/audit_roster_portraits.py`,
  `tools/appearance_packets.py` (packet text/workflow per Q3; coordinate with canonical README owner? include
  `docs/canonical_profiles/appearances/README.md` only if no other session owns dirty/active changes — check; else
  docs U8), `tests/test_rookie_headshots.py`, `tests/test_local_headshot.py`, `tests/test_coach_headshots.py`.
- **Reads:** audit §2.4/§4; Q3 decision; `docs/not_started/SEASONAL_PORTRAIT_PLAN.md` S9/R10 read-only; local
  `headshots/local/backends.py` ComfyUI/diffusers interfaces; `pipeline/weekly_engines.py:830-841` contract
  (`generate_rookie_headshots(season, log_fn=log)` returns report dict) without editing weekly_engines.
- **Depends on:** none code-wise; Q3 answer for primary/fallback; seasonal `season_backends` optional only if already
  merged (do not edit it).
- **Done when:** no `google.genai`/`GEMINI_API_KEY`/`IMAGE_MODEL` Gemini/`TEXT_MODEL`/Batch API in headshot modules;
  local generator is the image path (ComfyUI primary; Antigravity optional only if Q3 selects and via offline adapter
  never key/API); `team_colors` pure static; `make_headshot`/`rookie_headshots` signatures/report hooks preserved;
  missing local backend fails clear; tests pass; `appearance_packets` instructions local/Antigravity no AI Studio
  Gemini web if Q3; `docs/canonical_profiles` provenance untouched unless JR says.
- **Verify:** `pytest -m "not integration" tests/test_rookie_headshots.py tests/test_local_headshot.py tests/test_coach_headshots.py`; `git grep -n "gemini\|GEMINI\|google.genai\|genai\|nano-banana-2" headshots/make_headshot.py headshots/rookie_headshots.py headshots/local/adapter.py headshots/coach_headshots.py headshots/headshot_appearance_generator.py` (none; `team_colors` static).

### U6: Tools/CLI cleaners (Wave 1)

- **Owns:** `tools/llm_compare.py`, `tools/social_model_compare.py`, `tools/latency_spike.py`,
  `tools/article_model_compare.py`, `tools/persona_side_by_side.py`, `tools/article_factcheck.py`,
  `tools/offseason_check/scratch.py` (optional scrub list note/keep), `tools/verify_newsroom.py`,
  `tools/verify_session.sh`, `tools/mu_coord/client.py` (comment only), `tools/liveliness_experiment/cases.py`
  (comment label note), `tools/antigravity_usage.py` (wording only), tests `tests/test_llm_compare.py`,
  `tests/test_latency_spike.py`, `tests/test_article_model_compare.py`, `tests/test_social_model_compare_spend.py`,
  `tests/test_mu_coord_client.py` (fixture rename optional).
- **Reads:** audit §2.5/§4; U1/U2 interfaces; Q8 if spend/default behavior affects tools.
- **Depends on:** U1, U2 (provider/Go client interfaces merged); U4 not needed.
- **Done when:** tools advertise/accept only Go/Ollama/local, no Gemini key/client/pricing/default; voice_cast excluded
  (U7); all owned tests pass; no change to `tools/voice_cast` or `tools/mu_coord` behavior beyond comment/fixture.
- **Verify:** targeted owned tests; `git grep -n "GEMINI_API_KEY\|GOOGLE_API_KEY\|gemini-3\|gemini-2\|gemini-embedding\|genai.Client(api_key\|provider=\"gemini\""` over owned tools (only explicit rejection/no comments).

### U7: Voice cast retirement or local port (Wave 2; gated Q4)

- **Owns:** `tools/voice_cast/__main__.py`, `cast.py`, `design.py`, `probe.py`, `registry.py`, `render.py`,
  `tests/test_voice_cast_cli.py`, `test_voice_cast_design.py`, `test_voice_cast_probe.py`,
  `test_voice_cast_registry.py`, `test_voice_cast_render.py`; if retired, delete package + tests (or move/archive path
  only per JR); do **not** delete `data/voice_cast/` local artifacts without JR's explicit word (git-ignored; leave
  untouched or archive per JR).
- **Reads:** audit §2.5/§3.2; Q4; `docs/done/VOICE_CAST_SCAFFOLDING_PLAN.md`/D34 history.
- **Depends on:** Q4 decision; no code dependency on U1-U6 (if local port, use separate local TTS engine and no
  google-genai/key).
- **Done when:** (retire) package/tests gone or explicitly archived, no active imports/references in code; (port) local
  TTS backend replaces all Gemini TTS/Live ids/models/prices/key/client/cap wording, tests fake local engine pass.
- **Verify:** `pytest -m "not integration" tests/test_voice_cast_*.py` only if ported; `git grep -n "gemini-3\.8.*tts\|gemini-3\.8-live\|GEMINI_API_KEY\|google.genai\|genai.Client" tools/voice_cast tests/test_voice_cast_*.py` (none if retain dir; if retired path absent).

### U8: Docs/env/active wording, spec support, guard test, ops note (Wave 2)

- **Owns:** `.env.example`, `README.md`, `docs/reference/OPEN_DECISIONS.md`, `docs/reference/TRAINED_MODEL_OPPORTUNITIES.md`
  (current-route wording only), `docs/reference/TRADEOFF_REGISTER.md` (active/superseded wording), active
  `docs/reference/**` wording only if not historical per Q5, `docs/not_started/PILOT_AGENTIC_PLAN.md`,
  `docs/not_started/TWEET_GENERATION_PLAN.md`, `docs/OPEN_MODEL_RESEARCH.md` (archive banner/move only if Q5),
  `CLAUDE.md`/`AGENTS.md` generic agent wording only if Q6/needed (keep Antigravity), `tests/test_gemini_api_retirement.py`
  (new), `tests/test_mu_coord_client.py`? (U6 owns; no overlap — leave fixture to U6), `tools/verify_*`? U6 owns.
  Do **not** edit `docs/not_started/SEASONAL_PORTRAIT_PLAN.md`, `docs/in_progress/TEST_SUITE_PRUNE_PLAN.md`, prune
  files, `PROJECT_SPEC.md` (orchestrator), or any code files owned by U1-U7.
- **Reads:** audit §5/§6, plan §2.7, Q2/Q3/Q4/Q5/Q6/Q8 answers; current `PROJECT_SPEC` active sections.
- **Depends on:** U1-U7 merged (guard test needs final code; active docs decisions/answers).
- **Done when:** `.env.example`/README no Gemini API key or paid route; active docs/not_started plans updated per
  decisions/Q5; `OPEN_DECISIONS` has dated 2026-12-16 JR decision/supersession and active text no longer advertises
  Gemini route; guard test passes over final active code/config and asserts Antigravity `gemini-4-*` tooling stays;
  local `.env` ops note written in NOTICE/spec (no secret read/print); spec deltas reported to orchestrator.
- **Verify:** `pytest -m "not integration" tests/test_gemini_api_retirement.py`; guard/active `git grep` over code +
  `.env.example`/README shows no Gemini API keys/paid model defaults; Antigravity `gemini-4-*` tests still pass.

### U9 (conditional, only if Q5 chooses literal historical scrub): Historical docs cleanup (Wave 3)

- **Owns:** historical docs listed in audit §5.4 appendix: `docs/done/**`, `docs/sample_articles/**`, `docs/writers/**`,
  historical `docs/reference/**` files (not `OPEN_DECISIONS.md`/active reference unless separated by exact path list),
  `docs/canonical_profiles/appearances/**` status/README only if Q3/Q5 asks, `AUDIT_LEDGER.md`, `docs/CLOSE_OUT_CHECKLIST.md`
  if Q5 says literal scrub/no annotation. Never touches Antigravity `.agents/skills/**`, `.claude/skills/**`, `MuPhone`,
  or active code.
- **Reads:** audit §5.4 appendix, Q5 answer; uses `tools.commit_paths` per directory/hunk (large docs churn).
- **Depends on:** Q5; runs only after U8 if oracle chooses literal scrub. Recommended default is **not** run this
  destructive history rewrite; instead audit already records every historical line and U8 adds active-doc
  superseded/retired notes (a lightweight U8 doc note; optional archive move of `docs/OPEN_MODEL_RESEARCH.md`).
- **Done when:** per JR Q5 choice — either historical docs annotated/archived per approved policy or literal text
  scrub completed with audit report; no Antigravity/MuPhone files touched; tests unaffected (docs only).
- **Verify:** `git diff --stat` only approved paths; `pytest -m "not integration"` still passes (no code touched);
  guard test passes; spot-check Antigravity skills/`gemini-4-*` untouched.

---

## 6. Waves

| Wave | Units | Needs merged first | Why together |
|---|---|---|---|
| 0 | U1, U2, U4 | — | Core provider seam, Go transport/D5 tool loop, and local embedding engine have disjoint file ownership; U4 gated on Q2 model default (code can use local backend/env-config while Q2 pending), U1/U2 establish interfaces U3/U6 build on. If Q2 not answered, U4 code merges with local backend and Q2-selected default documented as pending/refuses no-model; live re-index waits. |
| 1 | U3, U5, U6 | Wave 0 (U1/U2 for U3/U6; U5 independent) | Newsroom sites, headshots local path, and tool cleaners touch disjoint files; all depend on U1/U2 interfaces (U5 on Q3 decision). |
| 2 | U7, U8 | Wave 1 (U8 needs all code; U7 gated Q4; U8 docs needs decisions Q2-Q8) | Voice cast retirement/local port plus final docs/env/active refs and guard test; U8 guard test runs over final code. |
| 3 (conditional) | U9 | U8 + Q5 | Only if JR chooses literal historical scrub rather than recommended annotation/archive policy. |

**File ownership check (exclusive):**

| File/group | Unit |
|---|---|
| `engines/llm_config.py`, `engines/llm_provider.py`, `engines/gm_llm.py`, `newsroom/agent_memory.py`, `newsroom/media_guard.py`, `db/llm_usage.py`; tests `test_llm_config`, `test_llm_provider`, `test_llm_provider_go`, `test_agent_memory`, `test_llm_usage` | U1 |
| `newsroom/tool_loop/{go_transport,gemini_loop,router,__init__,models}.py`, `newsroom/tool_loop/README.md`; tests `test_go_transport`, `test_openai_tool_loop` | U2 |
| `newsroom/{fact_gate,custom_commission,social_writer,social_publish,swarm_dispatcher,press_room,weekly_run,run_context,model_default,offseason_run}.py`, `newsroom/config/social_desk.json`; tests `test_fact_gate`, `test_swarm_fact_gate`, `test_custom_commission`, `test_social_writer_go`, `test_social_writer`, `test_social_publish`, `test_swarm_capture`, `test_article_saving`, `test_article_jobs`, `test_press_room`, `test_press_wiring`, `test_inbox_voice`, `test_gm_personas`, `test_weekly_run`, `test_media_guard`, `test_swarm_feed_ids`, `test_article_factcheck` (if wording) | U3 |
| `newsroom/league_memory.py`, new `newsroom/local_embeddings.py` (or chosen name), `tests/test_league_memory.py`, new local-embedder test | U4 |
| `headshots/{make_headshot,rookie_headshots,coach_headshots,audit_roster_portraits,headshot_appearance_generator}.py`, `headshots/local/adapter.py`, `headshots/local/README.md`, `tools/appearance_packets.py` (workflow text; coordinate canonical README), tests `test_rookie_headshots`, `test_local_headshot`, `test_coach_headshots` | U5 |
| `tools/{llm_compare,social_model_compare,latency_spike,article_model_compare,persona_side_by_side,article_factcheck,verify_newsroom,antigravity_usage}.py`, `tools/verify_session.sh`, `tools/mu_coord/client.py` comment, `tools/liveliness_experiment/cases.py` label note, `tools/offseason_check/scratch.py` (note only); tests `test_llm_compare`, `test_latency_spike`, `test_article_model_compare`, `test_social_model_compare_spend`, `test_mu_coord_client` fixture rename | U6 |
| `tools/voice_cast/*`, `tests/test_voice_cast_*.py` | U7 |
| `.env.example`, `README.md`, `docs/reference/OPEN_DECISIONS.md`, `docs/reference/TRAINED_MODEL_OPPORTUNITIES.md`, `docs/reference/TRADEOFF_REGISTER.md` active wording, active `docs/reference/**` wording only per Q5, `docs/not_started/PILOT_AGENTIC_PLAN.md`, `docs/not_started/TWEET_GENERATION_PLAN.md`, `docs/OPEN_MODEL_RESEARCH.md` per Q5, optional `CLAUDE.md`/`AGENTS.md` agent wording; `tests/test_gemini_api_retirement.py` new | U8 |
| Historical docs appendix paths (`docs/done/**`, `docs/sample_articles/**`, `docs/writers/**`, historical `docs/reference/**`, `AUDIT_LEDGER.md`, `docs/CLOSE_OUT_CHECKLIST.md` only if literal Q5 scrub) | U9 (conditional) |
| `PROJECT_SPEC.md`, this plan, `docs/in_progress/` move, shared `CLAUDE.md` decisions | Orchestrator only |
| `docs/not_started/SEASONAL_PORTRAIT_PLAN.md`, `headshots/portraits/season_backends.py`; `docs/in_progress/TEST_SUITE_PRUNE_PLAN.md` + prune-owned tests/plan files; `MuPhone/**`; Antigravity subscription tooling/tests | Untouched / other owners (do not edit) |

**Coordination notes:** `execute-test-prune` is building `TEST_SUITE_PRUNE_PLAN`; our U2 owns D5 modules/tests
only and never edits prune-owned files; board CLAIM/NOTICE before each wave/unit; spec changes reported to
orchestrator and applied with `tools.commit_paths` (shared `PROJECT_SPEC.md` uses `--include-range`/path helper);
`seasonal-portrait-plan` owns seasonal portrait files, our U5 only removes old Gemini paths and optionally reuses
their local backend if already merged; no PC/Madden/save/pack/DB writes in code units (U4 live re-index is an
explicit ops step with backup/JR approval; U5 local image generation can be dry/mock tested offline).

---

## 7. Spec changes when built

- **Repository Layout:** delete `newsroom/tool_loop/gemini_loop.py` + `router.py` entries after D5 deletion; remove/replace
  `tools/voice_cast/` entry with retired/local note per Q4; update descriptions for `engines/llm_config.py`,
  `llm_provider.py`, `gm_llm.py`, `newsroom/{fact_gate,custom_commission,league_memory,media_guard,social_writer,
  social_publish,swarm_dispatcher,agent_writer...,social_desk.json}`, `headshots/make_headshot.py`/`rookie_headshots.py`
  and `tools/*` layout rows; add new `newsroom/local_embeddings.py` (if created) and `tests/test_gemini_api_retirement.py`
  rows; keep Antigravity `gemini-4-*` agent tooling rows/skills docs.
- **§1 Current direction / §1.2 setup:** note Gemini Developer API retired 2026-12-16; remove `GEMINI_API_KEY` from
  env config/setup table (`.env.example` now Go/local only); update `.env.example`/`README` layout descriptions.
- **§7.3 Newsroom model standard:** rewrite active routing paragraphs (all 83 non-subscription lines per audit §5.2/
  §5.3): Go default + explicit Ollama policy per Q8; remove Gemini fallback/route/key/price and Google embeddings/vision
  claims; local embedding model (Q2) + local/Antigravity headshot path (Q3); local/no-paid image/voice rules; fact gate
  Go; custom commission/social/press/inbox/GM model rules; update `llm_usage` schema wording; update `league_memory`
  embedding dimension/model and re-index note; update `/api/debug/classify_article` description from Gemini Flash to Go.
- **§7.12 Tool loops and provider seam:** remove Gemini AFC `gemini_loop.py`/router sections and Gemini provider text;
  document Go-only `go_transport` (`google-genai` as Go transport only under D1, `x-opencode-session`, Go allowance
  metering, `OPENCODE_GO_API_KEY`), Go/Ollama provider resolution/default, D5 deletion; document `openai_loop` providers.
- **§7.16 Voice Cast:** mark Gemini 3.8 TTS/Live scaffold retired/shelved (Q4) or rewrite to local TTS if Q4 ports it;
  remove active Gemini TTS model/pricing/probe docs; note D34 superseded.
- **§2.20 Headshots/portraits and §6 legacy extraction lines:** remove Gemini Batch API/nano-banana-2.1 batch
  description; describe local ComfyUI/Antigravity image path and static team colors; remove/relabel legacy Gemini OCR
  extraction sentence at §6 line if obsolete; update `PROJECT_SPEC` line 15/1734 historical route wording per Q5.
- **§5/§7 references/not-started rows:** update active open/close docs rows if wording says live Gemini routes; keep
  historical done-plan rows historical/annotated per Q5.
- **New docs:** this plan in `docs/not_started/`; audit in `docs/reference/` (already added to layout in research
  commit); after `/execute-plan` moves plan through `docs/in_progress/` to `docs/done/`, update layout/move accordingly.

---

## 8. Decisions for JR

| # | Question | Options | Recommendation |
|---|---|---|---|
| Q1 (D1) | **Keep `google-genai` purely as the OpenCode Go transport, or remove the SDK entirely?** Today `go_transport.go_client()` builds a `google-genai` client on Go's Google-compatible base URL with `OPENCODE_GO_API_KEY`, and `engines/llm_config.py`, `llm_provider.retry_options`, `social_writer`, `swarm_dispatcher` AFC, `fact_gate`, `custom_commission` use `google.genai.types` config types against that Go client. Removing all Google-endpoint clients/keys is separate from removing the SDK package. | **A (Recommended):** keep `google-genai` as Go transport only; delete `call_gemini`/Google-endpoint client/key branches and any Gemini ids/pricing; guard test whitelists Go transport. Lowest risk, preserves current Go tool-loop/writer behavior. **B:** migrate Go text/AFC/tool loops to OpenAI-compatible Go endpoint (`opencode-go` / `openai_loop`) and drop `google-genai` dependency/types; larger transport rewrite, needs separate unit. | **A** — keep `google-genai` as Go transport only; no `GEMINI_API_KEY`/Google endpoint calls, no Gemini API model ids/defaults/pricing. |
| Q2 (D2) | **Which local embedding model/backend replaces `gemini-embedding-001` for `league_memory`?** Current default dim 3072 is `gemini-embedding-001`; `TRAINED_MODEL_OPPORTUNITIES.md:26` names EmbeddingGemma-300M (Matryoshka 768→128) or Qwen3-Embedding-0.6B as low-risk local candidates; existing `_LOCAL_EMBEDDER` hook unused; table `embedding REAL[]` untyped and search filters by query dimension (`league_memory.py:633`). | **A (Recommended):** local Ollama embedding model if present/configurable (`LEAGUE_MEMORY_MODEL` local tag; e.g. `embeddinggemma`/`qwen3-embedding:0.6b` — pick exact installed model after local check) or ONNX Qwen3-Embedding-0.6B; local only, keyless; re-embed existing rows via backup/idempotent index, old Gemini rows invisible until replaced (documented). **B:** Python CPU ONNX sentence-transformers EmbeddingGemma-300M no Ollama dependency (new Python deps, slower CPU). **C:** other installed local embedding model (JR names). Also confirm re-index policy: backup + replace all existing Gemini rows with local vectors (recommended) vs leave old rows invisible/delete. | **A** Read-before-Decision: verify PC installed Ollama embedding model; if none, install optional local model (`qwen3-embedding:0.6b`/`embeddinggemma`) or use ONNX Qwen3-Embedding-0.6B; default local, no paid embedding API; backup/re-index existing `league_memory` rows and update `PROJECT_SPEC` dimension. |
| Q3 (D3) | **Headshot/portrait image path:** local ComfyUI/diffusers (`headshots/local/backends.py` already has `ComfyUIBackend`, `DiffusersBackend`, `BrowserBackend`, `MockBackend`; `generate_headshot` default mock; local GPU/ComfyUI config must be running) vs Antigravity subscription Nano Banana 3 (offline `agy` command/session, per `SEASONAL_PORTRAIT_PLAN.md`; never paid API tokens). What about `tools/appearance_packets.py` AI Studio / Gemini web manual packets and `nano-banana-3` provenance? | **A (Recommended):** local ComfyUI primary (`LOCAL_HEADSHOT_BACKEND=comfyui`; diffusers local fallback if configured) for `make_headshot`/`rookie_headshots`; no API key; explicit error if local backend unavailable; team colors static table; Antigravity subscription route optional/manual where chosen by seasonal/canonical work (no automatic paid API). Replace AI Studio/Gemini web packet instructions with local/Antigravity workflow; keep `nano-banana-3` as Antigravity provenance only if confirmed. **B:** local ComfyUI + automatic Antigravity subscription fallback adapter (offline `agy`, never API tokens); more moving parts. **C:** local only, delete appearance web packets tool. | **A** — local ComfyUI primary for headshots/portraits (diffusers local fallback optional), Antigravity subscription only manual/offline where needed, team colors static, no paid API; replace AI Studio packet wording with local/Antigravity. Confirm `nano-banana-3` provenance is Antigravity subscription and keep status JSON labels unchanged. |
| Q4 (D4) | **Gemini 3.8 TTS / Live voice_cast scaffold:** `tools/voice_cast/` is dormant (no production importers) but active CLI, uses paid Gemini 3.8 Flash TTS/Lite TTS/Live (`GEMINI_API_KEY`, models/prices in `design.py`/`render.py`, Live probe `probe.py`), five test files; `D34` picked Gemini TTS for named cast, players stay local Kokoro (`TRADEOFF_REGISTER.md:470`). JR direction says subscription/local only. | **A (Recommended):** retire/shelve `tools/voice_cast/` and its five tests, mark D34/Gemini TTS superseded, remove active §7.16 Gemini TTS docs/layout; keep local Kokoro/Piper route for future voice work (separate effort if desired); leave/archive git-ignored `data/voice_cast/` artifacts per JR (no automatic delete). **B:** port voice_cast to local Kokoro/Piper/XTTS backend (rewrite design/render/probe/CLI/tests to local engine, remove Gemini ids/prices/key/cap); larger new work, no paid API. | **A** — retire Gemini TTS scaffold now; local Kokoro stays the available local voice route for any future work. |
| Q5 (D5) | **Historical docs/artifacts references:** audit found 89 historical files / 608 non-Antigravity matching lines (34 `docs/done` plans, historical `docs/reference` measurement/audit docs, 24 `docs/sample_articles`, 6 `docs/writers`, canonical appearance README/status provenance, `AUDIT_LEDGER`, `CLOSE_OUT_CHECKLIST` history), plus `docs/OPEN_MODEL_RESEARCH.md`. "Eliminating all references" could mean active code/config/docs/spec only, or literal zero references everywhere including history. | **A (Recommended):** eliminate from all active code/config/spec/README/env/tests/help/active docs and future `not_started` plans; update active reference docs that present Gemini as a live route; add a dated "Gemini Developer API retired 2026-12-16" note/supersession to active decision/checklist docs; keep immutable historical done plans/measurements/sample outputs/evidence as dated history (optionally move `docs/OPEN_MODEL_RESEARCH.md` to `docs/_archive` or add archive banner). **B:** literal scrub of all historical docs/sample outputs too (U9 conditional; loses historical evidence text, large docs-only diff, must exclude Antigravity skill docs and MuPhone). | **A** — active references gone; historical evidence archived/annotated as retired, not rewritten; U9 runs only if JR explicitly wants B. |
| Q6 (D6) | **Bare `gemini` CLI spawn route and legacy `GEMINI.md`:** `tools/spawn_agent.sh:140` has `gemini) cmd=(gemini -i ...)` (subscription CLI, no Gemini API key), listed in CLAUDE/AGENTS spawn docs and `tests/test_spawn_agent.py`; `GEMINI.md` is legacy same-rules agent instruction file. Antigravity `agy`/`agy2` Gemini 4 routes must be kept. | **A (Recommended):** remove bare `gemini` CLI spawn case + its tests/docs references if JR does not use that CLI; keep `GEMINI.md` only if legacy Gemini CLI agents still need it, else retire/redirect to `AGENTS.md`; **B:** keep bare `gemini` CLI route and `GEMINI.md` as subscription session tooling (not Developer API; only reword docs to say not API). | **A** if unused: retire bare `gemini` spawn route and legacy `GEMINI.md`; keep all Antigravity `gemini-4-*` `agy`/`agy2` agents/skills/tools untouched. If JR still uses bare `gemini -i`, choose B and keep with explicit subscription label. |
| Q7 (D7) | **AI Studio / Gemini web appearance packets and `nano-banana-3` provenance:** `tools/appearance_packets.py:1,75` + `docs/canonical_profiles/appearances/README.md:118` build manual upload packets for "AI Studio / Gemini web" (no API key/token, but not local or OpenCode Go/Antigravity); `tools/character_sheets.py:355` default model and three `status.json` record `"nano-banana-3"` (per `SEASONAL_PORTRAIT_PLAN.md`, Antigravity subscription image-edit model, never paid API). | **A (Recommended):** replace packet workflow text with local ComfyUI or Antigravity subscription (`agy` session) instructions; confirm/keep `nano-banana-3` as Antigravity subscription provenance and add note, do not rewrite canonical status/hashes; **B:** if `nano-banana-3` actually came from a paid API run, stop/flag and investigate before keeping provenance (audit says `SEASONAL_PORTRAIT_PLAN` treats it as Antigravity); local-only replacement. | **A** — local ComfyUI/Antigravity packet workflow; keep `nano-banana-3` provenance as Antigravity subscription label (no paid API), clarify in docs. (Combines with Q3 if desired.) |
| Q8 (D8) | **Default local text behavior and fallback:** current code has no automatic fallback between providers (JR removed automatic Ollama/Go→Gemini on 2026-11-29); all site defaults are Go `glm-5.3-flash`/`deepseek-v4.1-flash`, and Ollama is explicit. JR's direction says "always falling back to a subscription or a local model, not anything where runs are using API tokens." Should an unspecified `generate_text()` default to Go (`glm-5.3-flash`) and should Go allowance/provider failures automatically fall back to local Ollama, or stay explicit? | **A (Recommended):** default provider **Go** (`glm-5.3-flash`, subscription allowance) for `generate_text()`/`resolve_provider()`, explicit `ollama` when local desired; keep current no-automatic-fallback behavior (Go/Ollama failure raises or site template fallback as today) so an outage never silently changes voice/quality and no paid key is used; document "no paid API fallback; local Ollama explicit". **B:** default Go + automatic Go→Ollama fallback on Go quota/connection error (opt-in env/config?); more resilience but local model availability/quality/costless latency differs and tests must cover; still never paid API. **C:** default local Ollama (requires local model running; site defaults would need care) — not recommended for production newsroom. | **A** — Go default, Ollama explicit, no automatic paid fallback; optionally revisit automatic local fallback as a separate opt-in later. |
| Q9 (D9) | **Local `.env` and `MuPhone/`:** main checkout `.env` has one `GEMINI_API_KEY=` line (untracked/git-ignored; value not read); `MuPhone/` is dirty and has its own `@google/genai`/`GEMINI_API_KEY` per handoff, must not be touched in this plan. | **A (Recommended):** after code cleanup confirms no Gemini readers, JR/ops removes the `GEMINI_API_KEY` line from PC-1 `.env` (and check PC-2 `.env`) as an uncommitted local ops step; leave `MuPhone/` untouched; if JR wants MuPhone cleaned, spawn/authorize a separate MuPhone owner session after its dirty work is resolved. **B:** JR specifies a different env cleanup path/MuPhone confirmation. | **A** — ops remove `.env` Gemini line after code cleanup; `MuPhone` explicitly out of scope unless JR confirms separately. |
| Q10 (D10) | **D5 router/gemini_loop choice (plan default delete vs rewrite router):** `TEST_SUITE_PRUNE_PLAN` D5 asked keep/wire vs retire; audit found no non-test importer outside `tool_loop/__init__.py`, old caller deleted (`dossier_ab_compare.py`), `TEST_SUITE_AUDIT` calls them dormant; `test_openai_tool_loop.py` has many router/Gemini tests. | **A (Recommended):** delete `newsroom/tool_loop/gemini_loop.py` and `router.py`, remove exports/README/spec entries and retire their Gemini/router tests (keep OpenAI loop tests); **B:** keep a minimal `router.py` rewritten OpenAI-compatible-only (no Gemini provider/prefix/default), with non-Gemini tests; delete `gemini_loop.py`. | **A** — delete both dormant modules with D5; no live caller, removes Gemini key/client + dead surface; `openai_loop.py` callers stay direct. |

---

## 9. Suggested execution order after JR's approval

1. Record JR's Q1-Q10 answers in this plan + `OPEN_DECISIONS` (dated 2026-12-16 decision); confirm Q1 transport
   choice, Q2 embedding model, Q3 image path, Q4 voice_cast, Q5 history policy, Q6 bare CLI, Q8 fallback.
2. Wave 0: spawn/begin U1 and U2 (disjoint paths), U4 core local embedder; run targeted tests; report spec deltas.
   (If Q1 = D1-B, hold U1/U2 SDK-type cleanup and add transport migration unit first.)
3. Wave 1: U3, U5, U6 (disjoint paths) against merged Wave 0 interfaces; run targeted tests + relevant suite slices;
   U4 live re-index only with backup/JR approval.
4. Wave 2: U7 (per Q4), U8 docs/env/guard test; full offline suite; update `PROJECT_SPEC` active sections via
   `tools.commit_paths`; run audit of active grep/guard; move plan to done per `/execute-plan`.
5. Ops: after code no longer reads `GEMINI_API_KEY`, JR/ops removes the line from local `.env` (not committed);
   verify `MuPhone` untouched; note U9 only if Q5=B.

---

## 10. Build log

| Unit | Wave | Branch | Worktree | Result | Merge |
|---|---|---|---|---|---|
| U1 | 0 | `gemini-u1` | `~/.local/share/opencode/worktree/404d9f/gemini-u1` | merged | a00fd841 |
| U2 | 0 | `gemini-u2` | `~/.local/share/opencode/worktree/404d9f/gemini-u2` | merged | 3f767bea |
| U4 | 0 | `gemini-u4` | `~/.local/share/opencode/worktree/404d9f/gemini-u4` | merged | 5a840819 |
| U3 | 1 | `gemini-u3` | `~/.local/share/opencode/worktree/404d9f/gemini-u3` | merged | b3e94ffb |
| U5 | 1 | `gemini-u5` | `~/.local/share/opencode/worktree/404d9f/gemini-u5` | merged | 403a9267 |
| U6 | 1 | `gemini-u6` | `~/.local/share/opencode/worktree/404d9f/gemini-u6` | merged | fdd433f0 |
| U7 | 2 | `gemini-u7` | `~/.local/share/opencode/worktree/404d9f/gemini-u7` | merged | eea9dedd |
| U8 | 2 | `gemini-u8` | `~/.local/share/opencode/worktree/404d9f/gemini-u8` | merged | a7530d35 |
