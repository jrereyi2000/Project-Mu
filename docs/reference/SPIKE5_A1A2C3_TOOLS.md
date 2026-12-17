# Spike 5 — Composite research tools, result budget, selective tool exposure (A1/A2/C3)

**Status:** offline spike landed (2026-12-17, `spike-a1a2c3-tools`, HANDOFF M-5736). Default writer loop is
unchanged; every mechanism is additive/new-module behind explicit calls or `mode="selective"`.
**Source:** `docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §3.2 (A1, A2), §5.4 (C3), §9 Spike 5.

## Scope and files

| Piece | New files | Tests / replay |
|---|---|---|
| **A1** composite read-only research bundles | `newsroom/tool_loop/research_bundles.py` | `tests/test_research_bundles.py` |
| **A2** tool-result compaction budget + expand path | `newsroom/tool_loop/tool_result_budget.py` | `tests/test_tool_result_budget.py` |
| **C3** selective tool exposure / per-type budgets | `newsroom/tool_loop/tool_exposure.py`, `newsroom/config/tool_exposure_sets.json` | `tests/test_tool_exposure.py` |
| Offline replay / measurement harness | `tools/spike5_offline_replay.py` | `tests/test_spike5_replay.py` |

No edits were made to `newsroom/swarm_dispatcher.py`, `newsroom/tool_loop/compaction.py`,
`newsroom/tool_loop/tool_cache.py`, `newsroom/tool_loop/evidence_prompt.py`, `newsroom/dossier.py`,
`newsroom/config/slim_tool_sets.json`, `newsroom/db_tools.py`, `newsroom/fact_gate.py`, or
`newsroom/groundedness.py` (owned by `dossier-slim-build` / `quote-ledger-build` / plan U0–U3).
The default full loop, prompts and tool lists are untouched unless a caller opts in.

## A1 — composite read-only research bundle tools

`newsroom/tool_loop/research_bundles.py` adds two LangChain `@tool` callables over the **existing**
read-only `newsroom.db_tools` functions; all 49/60 individual tools stay available:

- `get_game_recap_bundle(game_id, season=0)` — 4 existing queries in one call:
  `get_game_box_score` (includes the canonical `game_script`), `get_advanced_game_analytics`,
  `get_weekly_slate(week, season)` (week read from the box score/advanced payload), and
  `get_season_standings(season)`.
- `get_team_week_bundle(team_identifier, week=0, season=0)` — 5 existing queries:
  `get_team_context`, `get_team_season_schedule`, `get_team_injury_report`,
  `get_team_efficiency_profile`, `get_team_roster_depth_chart`.

Contract (`mu.research_bundle/v1`): compact JSON (`separators=(",", ":")`, no pretty whitespace)
with `bundle`, `version`, `query_count`, a `sources` ledger (`key`, `tool`, `args`, `status`
`ok|text|error|unavailable|skipped`, `chars`, `reason` when not ok) and `data` keyed by the short
names in the ledger. Every sub-query payload is parsed and preserved; no payload is dropped. A
raising or plain-text sub-query is recorded explicitly, and a skipped dependent slate (no week
parseable) carries an explicit `skipped` entry + reason. Only names in
`ALLOWED_BUNDLE_QUERIES` (all read-only `get_*` existing tools) may be called, and every sub-query
runs under the same `newsroom.run_context` publication-week cutoff as the individual tool.
`build_game_recap_bundle` / `build_team_week_bundle` accept an injected `queries` mapping for
offline mocks; `BUNDLE_TOOLS` / `bundle_tools()` exposes the two tools.

## A2 — tool-result compaction budget with explicit omission markers and expand path

`newsroom/tool_loop/tool_result_budget.py`:

- `compact_tool_result(tool_name, result, *, args=None, budget_chars=None, per_tool_budgets=None, tool_budgets=None, call_id=None, store=None) -> (text, meta)`.
  Default budget `DEFAULT_TOOL_BUDGET_CHARS = 8000` (matching the U1 plan default);
  per-tool overrides via `per_tool_budgets` or the `tool_budgets` alias; `budget_chars` wins.
- Results within budget are returned byte-identical (`truncated: False`, `omitted_chars: 0`,
  `marker: None`). Over-budget results keep a head (2/3) + tail (1/3) of the kept content around an
  explicit marker; the marker is mandatory even at tiny budgets (never a silent cut).
  Marker:
  `[RESULT TRUNCATED — PARTIAL RESULT: <tool> returned <N> chars; showing <K>, omitting <O>. Expand with expand_tool_result(call_id="tb-…", offset=0, limit=4000). Do not infer omitted facts or contradictions.]`
  and, without a store, `... Re-call <tool> with narrower filters to retrieve the rest (args={...}) ...`.
- `meta` carries `original_chars`, `sent_chars`, `kept_chars`, `omitted_chars`, `truncated`
  (plus compatibility alias `shortened`), `marker`, `budget_chars`, deterministic content-addressed
  `call_id`, and `expand` (`{"kind": "store"|"recall", ...}`). `budget_report(metas)` aggregates
  calls/truncated calls/chars saved for capture and E1.
- `ToolResultStore` keeps full raw results by `call_id` in-process (bounded LRU, thread-safe);
  `expand_from_store(store, call_id, offset=0, limit=4000)` returns a JSON-ready chunk with
  `text`, `total_chars`, `returned_chars`, `has_more`, `next_offset`; `expand_tool_result` is the
  `@tool` wrapper over the process-wide store (`default_store()` / `reset_default_store()`).
  Reassembling chunks reproduces the original result exactly (tested).
- `wrap_tool_with_budget(tool_fn, ..., store=..., on_meta=...)` calls the tool once and returns the
  same compacted text a writer loop shows the model and a dispatcher appends to `evidence_blocks`;
  `on_meta` receives the meta and LangChain-style `name`/`description` attributes are preserved.

**Coordination with `dossier-slim-build`:** its U1 `newsroom/tool_loop/compaction.py` (owned by that
session, not edited here) already has a head/tail marker with a recall-only hint
(`TRUNCATED_MARKER`, meta `shortened`). Our standalone module adds the store/`expand_tool_result`
path and `ToolResultStore`; `compact_tool_result` accepts its `tool_budgets` keyword and emits a
`shortened` alias so U1 can swap or delegate to this module without changing callers. Integration
choice stays with the dispatcher-seam owner.

## C3 — selective tool exposure and per-article-type tool budgets

`newsroom/tool_loop/tool_exposure.py` + `newsroom/config/tool_exposure_sets.json` (`version: v1`):

- **Default is `full`.** `select_tools(all_tools, article_type_info, mode=None)` with the shipped
  config (`default_mode: "full"`) returns every tool in its original order — byte/order-identical to
  today's `tools_for` behavior. `mode="selective"` opts in.
- **Required tools come from the article type itself.** `extract_article_tool_names` scans the
  `article_types.json` definition's `data_queried` (declared) and directive/curatorial/structure/
  example-hook/focus prose (prose) for tool-shaped tokens (`get_*`, `check_*`, `search_*`). Any
  directive-named tool missing from the available catalog is reported in `unsupported_required`
  and forces the **explicit full fallback**, never a silent drop.
- **Small core + search/find.** Every selective plan includes config `core_tools`
  (`search_league_memory`, `get_team_articles`, `get_player_articles`) and the discovery tool
  `search_research_tools` (registered catalog search over names/descriptions, top matches with a
  short description, bounded by config `max_results: 8`). `resolve_selected_tools(plan, all_tools)`
  maps names back to objects and injects the search tool, raising `KeyError` if a selected name is
  neither available nor the mechanism. `grant_discovered_tools(plan, names, all_tools)` adds
  discovered tools within the remaining budget; if that would exceed budget it returns the full
  tool list with an explicit `discovery_exceeds_budget_*` reason.
- **Budgeted with explicit fallback.** `max_tools_default = 12` (per-type override via
  `type_budgets`). If required+core+search exceeds the budget, the plan returns `mode: "full"` with
  `fallback_reason: "required_<n>_exceeds_budget_<budget>"` and `tool_names` = all tools. Ordering is
  deterministic: config core order, then sorted required names, then the search mechanism last.
- **Metric-named article types.** Eight types whose `data_queried` names metrics rather than tool ids
  get explicit `type_fallbacks`: `MACRO_SLATE_RECAP`, `PLAYOFF_PREDICTOR`,
  `PRE_SEASON_ROSTER_TIERS`, `POSITIONAL_PLAYER_TIERS`, `POSITIONAL_TOP_10_HIERARCHY`,
  `NATIONAL_OPINION_COLUMN`, `MARKET_GRAVITY_LEGACY_AUDIT`, `SUPER_BOWL_ROUNDTABLE_CONSENSUS`.
- **Bundle composition.** `type_overrides` adds `get_game_recap_bundle` to
  `MACRO_SLATE_RECAP`, `SINGLE_GAME_SCHEMATIC_AUTOPSY`, `PLAYOFF_AUTOPSY`, and
  `get_team_week_bundle` to `LOCAL_POSTGAME_REPORT_CARD`, `LOCAL_MATCHUP_PRIMER`,
  `LOCAL_SEASON_PROGRESS_REPORT`, `LOCAL_PLAYER_SPOTLIGHT` (so when bundles are appended to the
  catalog those types expose them alongside the individual tools).
- `validate_exposure_config(config, known_names, article_type_ids=...)` checks every config tool
  name, search tool, budget and article-type id; `ExposurePlan.to_dict()` emits
  `mu.tool_exposure/v1`.

## Offline replay and measured results

Command (no DB, no network, no model calls):

```bash
.venv/bin/python -m tools.spike5_offline_replay            # compact JSON
.venv/bin/python -m tools.spike5_offline_replay --pretty   # readable
```

Deterministic result (`determinism_sha256` changes only if code/config/inputs change; current run
`fa2212f5…`). Article types: all 68 in `newsroom/config/article_types.json`. Catalog in the
working-tree run: 50 `newsroom.db_tools` tools (including concurrent quote-ledger `get_quotes`) +
11 `FANTASY_TOOLS` + 2 bundle tools = 52 national / 63 fantasy full pool.

| Metric | Result |
|---|---|
| Config validation errors | 0 |
| Selective plans / full fallbacks | 67 / 1 (`FRANCHISE_STATE_OF_THE_UNION`: required 13 > budget 12 → explicit full) |
| Directive-named required tools covered | 268 / 268 |
| Selective tool count range | 5–12 tools (vs 52 national / 63 fantasy full) |
| `TRADE_GRADES` | 52 → 11 tools; definitions 27,235 → 5,403 chars (saved 21,832, ~80%) |
| `MACRO_SLATE_RECAP` | 52 → 11 tools (includes `get_game_recap_bundle`); 27,235 → 5,501 chars |
| `FANTASY_START_SIT` | 63 → 10 tools; 31,918 → 4,828 chars |
| `LOCAL_MATCHUP_PRIMER` | 52 → 12 tools (includes `get_team_week_bundle`); 27,235 → 7,485 chars |
| Search check `"game box score"` | top match `get_game_box_score`, 4 matches, 63 available |

A1/A2 replay on mocked game `101` (4 pretty-JSON mocks):

| Metric | Individual flow | Bundle flow |
|---|---|---|
| Tool calls | 4 | 1 (3 calls saved) |
| Result chars | 18,810 (pretty JSON) | 14,303 (compact JSON, 4,507 saved before any budget) |
| Sources / query_count | 4 tools | `[get_game_box_score, get_advanced_game_analytics, get_weekly_slate, get_season_standings]`, 4 |
| Compaction at budget 1,600 | — | 14,303 → 1,600 sent, 12,946 omitted, explicit marker present |
| Expand path | — | store `call_id` `tb-d1e1d646…`; 21 chunks at limit 700 reassembled exactly to the 14,303-char original |
| Wrapper check | — | `wrap_tool_with_budget` returns the same compacted text as direct compaction |

**Reading the numbers:** these are synthetic offline fixtures proving the mechanics, determinism,
coverage and lossless expand path; they are not a live quality/cost measurement. Spike 5's kill
criterion (no gain in calls/time/quality, or blind-read regression on a fixed week) still requires
the live paired experiment with JR's model-cast choice and Go budget; this spike did not spend Go
allowance or touch a DB.

## Tests

```bash
.venv/bin/python -m pytest -m "not integration" \
  tests/test_research_bundles.py tests/test_tool_result_budget.py \
  tests/test_tool_exposure.py tests/test_spike5_replay.py -q
# 37 passed
```

Covers: bundle query order/args/count, compact JSON, error/text/skip/unavailable explicitness,
read-only allow-list and non-collision with existing tools; budget under/over/tiny, marker
contents, deterministic call ids, per-tool budgets/alias, store expand reassembly, errors and
clamping, `expand_tool_result` JSON tool, wrapper same-text/meta; config validity, full-mode
identity, all-68-type required-tool coverage, explicit full fallbacks (over-budget, unavailable
required, no type info, missing search tool), overrides/budgets/extra tools, discovery grant within
and over budget, catalog search ranking/bounds/errors, resolve injection; replay determinism with
`socket.socket` blocked.

## Integration points (for the `swarm_dispatcher` / U1 owner)

Nothing below has been applied to shared files; these are the exact hooks to add when/if the
mechanism is adopted (keep default-off so the full loop stays byte-identical when off):

1. **A1 bundles:** `from newsroom.tool_loop.research_bundles import bundle_tools` and append
   `bundle_tools()` to `SwarmDispatcher.tools` (or inject only for selective plans). Our
   `tool_exposure_sets.json` overrides already name both bundle tools for the recap/local types.
   No DB schema, migration or `db_tools.py` change; individual tools remain.
2. **C3 selection:** in `compile_agent_prompt` and `_execute_agent`, derive the article type info
   (`get_article_type_for_writer`) and call
   `plan = select_tools(all_tools, at_info, config=load_exposure_config(), mode=selected_mode)`; use
   `resolve_selected_tools(plan, all_tools)` for both the prompt's tool-description block and the
   tool list passed to the model (same list both places); register
   `register_tool_catalog(all_tools)` before exposing `search_research_tools`, and optionally call
   `grant_discovered_tools` if the loop adds discovered tools dynamically. `plan.to_dict()` is
   capture/E1-ready and `fallback_reason` makes any full fallback visible.
3. **A2 budget:** in a hybrid mode only, wrap each tool function with
   `wrap_tool_with_budget(fn, store=ToolResultStore(), on_meta=...)`; include `expand_tool_result`
   in the exposed tool set whenever a store is used so the marker's call path is callable; append
   the wrapper's returned text (the same text the model sees) to `evidence_blocks`; record
   `budget_report(metas)` in the capture manifest. For the control `full` arm do nothing.
4. **U1 compatibility:** U1's `compaction.py` marker/meta already exist (`shortened`, `tool_budgets`);
   this module keeps the same default budget 8000 and accepts `tool_budgets` + emits `shortened`,
   and only differs by adding the store/expand path and deterministic `call_id` (plus richer
   `expand`/`kept_chars` meta). U1 can keep its module or delegate to
   `tool_result_budget.compact_tool_result`; either way our bundle/exposure modules are standalone.

## Constraints honored

Offline/mock only: no PC/Madden/saves, no canonical/scratch DB writes, no paid API or live LLM
calls, no production default changes, no edits to other sessions' files or unrelated dirty files.
