# Spike 5 — Composite research tools, result budget, selective tool exposure (A1/A2/C3)

**Status:** offline spike landed (2026-12-17, `spike-a1a2c3-tools`, HANDOFF M-5736); audit M-5795 fixes
landed 2026-12-18 (`fix-a1a2c3-tools`, fixing all 7 MED and 5 LOW findings); audit-cp recheck M-5917
fixes (`fix2-a1a2c3`, F1/F2 + MED-3/MED-4/MED-7 remainder + LOW F3–F7, all findings closed offline).
Default writer loop is unchanged; every mechanism is additive/new-module behind explicit calls or
`mode="selective"`.
**Source:** `docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md` §3.2 (A1, A2), §5.4 (C3), §9 Spike 5.
**Audit fixes:** failed queries (`Error: ...` / `Tool Error: ...` / JSON `error`) are ledger errors
with a reason and count 0; game bundles read the game's own season and team bundles skip
`team_context` for another season and clamp future weeks / replace the stored record under a cutoff;
A2 compacts bundles section by section (valid JSON, every data key kept, per-section marker + call_id),
`make_expand_tool(store)` binds expand to a private store, no-store args are capped and never longer
than the original; C3 scans active playoff overrides, exposes per-article catalogs with a fixed
`call_research_tool(name, args)` proxy, annotates compiled prompts for hidden tool mentions, and the
replay restates required-tool coverage as "by construction". Recheck M-5917 fixes: inner tool functions
set `__name__`/`__doc__` so the model is offered `search_research_tools` / `call_research_tool` /
`expand_tool_result` (and real descriptions) through the dispatcher; the proxy logs one capture/evidence
entry under the inner tool name/args through the dispatcher wrapper (no duplicate, failed calls never in
evidence); the proxy validates/coerces args through the tool schema and removed tools stay out of the
catalog/proxy; team bundles skip injury and roster sections at cutoff week 0, game bundles skip
slate/standings when the season lookup fails with no explicit season (and mark an explicit season
unverified), and no-context team bundles compare against `db_tools.resolve_season()`; bundles stay valid
JSON down to about 1,300 chars and `meta["marker"]` is text actually sent. "Lossless" below means the parsed
structure survives compact JSON: nulls, zeros, order, big integers and non-ASCII survive, while
standard JSON caveats remain (duplicate keys collapse to the last, floats beyond double precision
round, `NaN`/`Infinity`/`1e400` are not portable JSON).

## Scope and files

| Piece | New files | Tests / replay |
|---|---|---|
| **A1** composite read-only research bundles | `newsroom/tool_loop/research_bundles.py` | `tests/test_research_bundles.py` |
| **A2** tool-result compaction budget + expand path | `newsroom/tool_loop/tool_result_budget.py` | `tests/test_tool_result_budget.py` |
| **C3** selective tool exposure / per-type budgets | `newsroom/tool_loop/tool_exposure.py`, `newsroom/config/tool_exposure_sets.json` | `tests/test_tool_exposure.py` |
| Offline replay / measurement harness | `tools/spike5_offline_replay.py` | `tests/test_spike5_replay.py` |

Recheck M-5917 added one minimal hook in `newsroom/swarm_dispatcher.py`'s `_execute_agent` tool wrapper:
when a tool function is marked self-logging (the `call_research_tool` proxy), the wrapper logs the one
capture/evidence entry under the inner tool's name/args and lets exceptions propagate to its normal
`Tool Error` path (no evidence). The default full loop, prompts and tool lists are untouched unless a
caller opts in; no oracle/wiring is enabled by default. No edits were made to
`newsroom/tool_loop/compaction.py`, `newsroom/tool_loop/tool_cache.py`, `newsroom/tool_loop/evidence_prompt.py`,
`newsroom/dossier.py`, `newsroom/config/slim_tool_sets.json`, `newsroom/db_tools.py`, `newsroom/fact_gate.py`,
or `newsroom/groundedness.py` (owned by `dossier-slim-build` / `quote-ledger-build` / plan U0–U3).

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
`ok|text|error|unavailable|skipped`, `chars`, `reason` for text/error) and `data` keyed by the short
names in the ledger. Failed queries are errors, not data: a raising sub-query, `None`, a returned
`Error: ...` / `Tool Error: ...` string (how the real `db_tools` functions return exceptions) or a
JSON object with a top-level `error` key is `status: "error"` with `reason` and is excluded from
`query_count`; not-found / not-played plain text stays `text` with its reason. Every sub-query
payload is parsed and preserved; no payload is dropped. A skipped dependent slate (no week
parseable) carries an explicit `skipped` entry + reason. Only names in `ALLOWED_BUNDLE_QUERIES`
(all read-only `get_*` existing tools) may be called, and every sub-query runs under the same
`newsroom.run_context` publication-week cutoff as the individual tool.

- **Game bundle seasons:** the slate and standings use the game's own season, read from the `games`
  row by `game_id` (`default_game_season_lookup` on the real path; inject `game_lookup` in tests).
  An explicit `season` that disagrees is overridden and recorded in payload `season_note` and the
  `week_slate`/`standings` ledger entries (`requested_season`, `season_note`), never silently mixed.
  If the season lookup fails/returns None: an explicit `season` is used and noted unverified in
  `season_note`; with no season given (or a missing game id) the slate and standings are recorded
  `skipped` with a reason instead of falling back to the current league season.
- **Team bundle cutoffs:** `get_team_context` has no season argument, so it is recorded `skipped`
  with a reason when the resolved season differs from the article context season (or, with no
  article context, from `db_tools.resolve_season()`'s current league season). Under an active
  publication-week cutoff its stored `record` is replaced by the visible `season_schedule` record
  (`record_source`) or omitted (`record_omitted`), and an explicit future `week` is clamped to the
  cutoff (`note`, `requested_week`) before `get_team_injury_report` runs. When the cutoff is week 0
  (a season later than the article's) both `injury_report` and `roster_depth_chart` are recorded
  `skipped` with a reason, never read through live-league defaults or a future roster.
- `build_game_recap_bundle` / `build_team_week_bundle` accept an injected `queries` mapping for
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
- **Research bundles are compacted section by section.** A `mu.research_bundle/*` result that
  exceeds the budget keeps valid JSON with every `data` key present: over-budget sections become
  `{"__truncated__": true, "call_id", "original_chars", "kept_chars", "omitted_chars", "marker",
  "text"}` (the marker names the section and its own `call_id`/expand call; the full section is in
  the store when one is supplied); at tight budgets (< 400 chars per section) the object drops the
  optional numeric fields and keeps `__truncated__`/`call_id`/`marker` so the bundle still fits. A
  section whose marker would be longer than the section itself is left whole. The bundle stays valid
  JSON down to the minimum holding the ledger plus one short marker per key (about 1,300 chars for a
  full real bundle); below that (smaller than `MIN` budget) the generic head/tail fallback applies.
  `meta["marker"]` is the summary marker carried in the sent payload (`truncation_marker`), never an
  unseen string. `meta` adds `truncated_sections`, `sections_truncated_count` and
  `section_truncation` per key; `budget_report` sums `sections_truncated`. The full bundle is still
  stored under the bundle `call_id` for exact reassembly.
- `meta` carries `original_chars`, `sent_chars`, `kept_chars`, `omitted_chars`, `truncated`
  (plus compatibility alias `shortened`), `marker`, `budget_chars`, deterministic content-addressed
  `call_id`, and `expand` (`{"kind": "store"|"recall", ...}`). If the compacted text would not be
  shorter than the original (tiny result / tiny budget), the original is returned byte-identical
  with `truncated: False`; recall-hint args are capped at `MAX_MARKER_ARGS_CHARS` (200). Exact
  head/tail slices are `len(text) == kept_chars + len(marker)`.
- `ToolResultStore` keeps full raw results by `call_id` in-process (bounded LRU, thread-safe;
  `max_entries` must be positive, raising `ValueError` otherwise);
  `expand_from_store(store, call_id, offset=0, limit=4000)` returns a JSON-ready chunk with
  `text`, `total_chars`, `returned_chars`, `has_more`, `next_offset`; `expand_tool_result` is the
  `@tool` wrapper over the process-wide store (`default_store()` / `reset_default_store()`).
  **Per-article wiring uses `make_expand_tool(store)`**, an `expand_tool_result` tool bound to that
  private store; a second article's store cannot resolve the first article's `call_id`.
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
  example-hook/focus prose (prose) for tool-shaped tokens (`get_*`, `check_*`, `search_*`).
  `select_tools(..., week=W, playoff_overrides=...)` merges the active playoff override's
  directive/curatorial/structure text first (`effective_article_type_info`), so override-only tools
  (e.g. `get_defense_special_teams_leaders`, `get_player_season_stats` in Slate Lookahead;
  `get_team_season_schedule`, `get_weekly_slate` in Super Bowl Contender Blueprint) are scanned.
  Any directive-named tool missing from the available catalog is reported in `unsupported_required`
  and forces the **explicit full fallback**, never a silent drop.
- **Small core + per-article search/find + fixed call proxy.** Every selective plan includes config
  `core_tools` (`search_league_memory`, `get_team_articles`, `get_player_articles`), the discovery
  tool `search_research_tools` (per-article catalog search over names/descriptions, top matches with
  a short description, bounded by config `max_results: 8`) and the fixed proxy
  `call_research_tool(name, args)` (`search_mechanism.call_tool`). The chat's tool list is fixed at
  creation, so a discovered tool is callable through this proxy in the same run context; it validates
  and coerces arguments through the tool's `args_schema` (bad/missing values return `invalid_args`
  without calling the tool) and removed (`type_overrides.<type>.remove`) names stay out of the
  per-article search catalog and proxy (`unknown_tool`). Inner functions set their offered
  `__name__`/`__doc__` so the dispatcher/Google transport exposes `search_research_tools`,
  `call_research_tool` and `expand_tool_result` with descriptions. Standalone it logs one
  `evidence_blocks`/capture entry; under the dispatcher wrapper it skips its own logging so the
  wrapper records one entry named for the inner tool/args (failed calls never reach evidence).
  `ToolCatalog`, `make_search_tool`, `make_call_research_tool` and `make_selective_toolset` keep one
  catalog per article (the legacy process-global `register_tool_catalog` stays for compatibility
  only). `resolve_selected_tools` injects the search/call mechanisms and raises `KeyError` on an
  unavailable selected name; `grant_discovered_tools` still adds discovered tools within budget
  (explicit full fallback if over).
- **Budgeted with explicit fallback.** `max_tools_default = 13` (per-type override via
  `type_budgets`; +1 covers the fixed call proxy). If required+core+call+search exceeds the budget,
  the plan returns `mode: "full"` with `fallback_reason: "required_<n>_exceeds_budget_<budget>"` and
  `tool_names` = all tools. Ordering is deterministic: config core order, then sorted required
  names, then `call_research_tool`, then the search mechanism last.
- **Compiled-prompt availability.** `annotate_prompt_tool_availability` /
  `annotate_compiled_prompt` leave full-mode prompts byte-identical and, for a selective plan, append
  an explicit `TOOLS NOT DIRECTLY EXPOSED FOR THIS ARTICLE` block marking every prompt-named tool
  the plan hides (directing the writer to `call_research_tool` or the exposed tools). This keeps the
  shared dispatcher's hard-coded research guidelines intact while making every named tool exposed
  or explicitly marked unavailable (the design question of trimming the templates is still JR's).
  The bundle tools in the catalog are a prerequisite for selective mode: without them 7 of the 67
  selective types fall back full with `required_tool_unavailable`.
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
`0754ac1f…` after the M-5917 recheck fixes; replay budget 8,000). Article types: all 68 in
`newsroom/config/article_types.json`.
Catalog in the working-tree run: 50 `newsroom.db_tools` tools (including concurrent quote-ledger
`get_quotes`) + 11 `FANTASY_TOOLS` + 2 bundle tools = 52 national / 63 fantasy full pool. (The
earlier published `fa2212f5…` / 52→11 figures came from a tree with the then-uncommitted `get_quotes`;
this table reflects the fixed modules with the call proxy and budget 13.)

| Metric | Result |
|---|---|
| Config validation errors | 0 |
| Selective plans / full fallbacks | 67 / 1 (`FRANCHISE_STATE_OF_THE_UNION`: required 14 > budget 13 → explicit full) |
| Directive-named required tools covered | 268 / 268 **by construction** (`select_tools` inserts every scanned name or falls back full) |
| Playoff override-week scans | 12 cases, all selective (override-merged directive scanned) |
| Selective tool count range | 6–13 tools (vs 52 national / 63 fantasy full) |
| `TRADE_GRADES` | 52 → 12 tools; definitions 27,235 → 5,807 chars (saved 21,428, ~79%) |
| `MACRO_SLATE_RECAP` | 52 → 12 tools (includes `get_game_recap_bundle`); 27,235 → 5,905 chars |
| `FANTASY_START_SIT` | 63 → 11 tools; 31,918 → 5,232 chars |
| `LOCAL_MATCHUP_PRIMER` | 52 → 13 tools (includes `get_team_week_bundle`); 27,235 → 7,889 chars |
| Search check `"game box score"` | top match `get_game_box_score`, 4 matches, 63 available |

A1/A2 replay on mocked game `101` (4 pretty-JSON mocks):

| Metric | Individual flow | Bundle flow |
|---|---|---|
| Tool calls | 4 | 1 (3 calls saved) |
| Result chars | 18,810 (pretty JSON) | 14,635 (compact JSON, 4,175 saved before any budget) |
| Sources / query_count | 4 tools | `[get_game_box_score, get_advanced_game_analytics, get_weekly_slate, get_season_standings]`, 4 |
| Compaction at budget 8,000 | — | 14,635 → 7,999 sent, 8,383 omitted, valid JSON, every data key kept, `meta["marker"]` sent |
| Expand path | — | store `call_id` `tb-db5e1b23…`; 21 chunks at limit 700 reassembled exactly to the 14,635-char original |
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
# 64 passed
```

Covers: bundle query order/args/count, compact JSON, error/text/skip/unavailable explicitness,
failed-query `Error:`/`Tool Error:`/JSON-`error` detection and count 0 (fakes and the real registry
with DB down), game-season lookup (omitted/right/wrong), team-bundle prior-season skip and
cutoff record replacement + injury-week clamp, read-only allow-list and non-collision with existing
tools; budget under/over/tiny, marker contents, exact head/tail slices, deterministic call ids,
per-tool budgets/alias, no-store args cap and never-longer-than-original, store expand reassembly,
`make_expand_tool` private-store isolation, section-wise bundle compaction (valid JSON, every key
kept/marked, per-section expand), errors and clamping, `expand_tool_result` JSON tool, wrapper
same-text/meta; config validity, full-mode identity, all-68-type required-tool coverage, active
playoff-override scans, compiled real prompts annotated so every named tool is exposed or marked,
per-article catalog isolation, search-then-`call_research_tool` through the selective toolset and
evidence, explicit full fallbacks (over-budget, unavailable required, no type info, missing search
tool, bad call tool), overrides/budgets/extra tools, discovery grant within and over budget, catalog
search ranking/bounds/errors, resolve injection; M-5917 recheck tests cover failures at cutoff week 0,
failed/raising/unverified season lookups and no-context team season skip, bundle valid JSON + sent marker
at 8,000/4,000/2,500/1,600 with sections left whole when markers are longer, real `_execute_agent`
declarations offering `search_research_tools`/`call_research_tool`/`expand_tool_result` with
descriptions, one proxied capture/evidence entry named for the inner tool (failed calls not in
evidence), proxy schema coercion/`invalid_args`, and removed tools unreachable; replay determinism with
`socket.socket` blocked (8,000-budget valid-JSON check included).

## Integration points (for the `swarm_dispatcher` / U1 owner)

Nothing below has been applied to shared files; these are the exact hooks to add when/if the
mechanism is adopted (keep default-off so the full loop stays byte-identical when off):

1. **A1 bundles:** `from newsroom.tool_loop.research_bundles import bundle_tools` and append
   `bundle_tools()` to `SwarmDispatcher.tools` (or inject only for selective plans). Our
   `tool_exposure_sets.json` overrides already name both bundle tools for the recap/local types.
   No DB schema, migration or `db_tools.py` change; individual tools remain.
2. **C3 selection:** in `compile_agent_prompt` and `_execute_agent`, derive the article type info
   (`get_article_type_for_writer`) and call
   `plan = select_tools(all_tools, at_info, config=load_exposure_config(), mode=selected_mode, week=week, playoff_overrides=self.playoff_overrides)`
   (step 1, appending `bundle_tools()` to `all_tools`, is a prerequisite: without bundles 7 of 67
   selective types fall back full). Use `make_selective_toolset(plan, all_tools, evidence_blocks=..., capture=...)`
   for both the prompt's tool-description block and the tool list passed to the model (same list
   both places): the returned list carries this article's private search catalog, `search_research_tools`,
   and the fixed `call_research_tool(name, args)` proxy. The dispatcher's `_execute_agent` wrapper
   recognizes the proxy's self-logging marker: it logs one capture/evidence entry named for the inner
   tool and parsed args (failed inner calls propagate to the wrapper's `Tool Error` path and never
   enter evidence), so passing the toolset's `evidence_blocks`/`capture` is safe and does not double
   count. Apply
   `annotate_compiled_prompt(compiled, plan, all_tools)` (or annotate both prompt strings) so any
   hard-coded prompt tool the plan hides is explicitly marked unavailable. `plan.to_dict()` is
   capture/E1-ready and `fallback_reason` makes any full fallback visible.
3. **A2 budget:** in a hybrid mode only, make one `store = ToolResultStore()` per article, wrap each
   tool function with `wrap_tool_with_budget(fn, store=store, on_meta=...)`, and expose
   `make_expand_tool(store)` (NOT the process-wide `expand_tool_result`, which reads the shared
   default store and would answer `unknown_call_id`) in the tool list; append the wrapper's
   returned text (the same text the model sees) to `evidence_blocks`; record
   `budget_report(metas)` in the capture manifest. For the control `full` arm do nothing.
4. **U1 compatibility:** U1's `compaction.py` marker/meta already exist (`shortened`, `tool_budgets`);
   this module keeps the same default budget 8000 and accepts `tool_budgets` + emits `shortened`,
   and only differs by adding the store/expand path and deterministic `call_id` (plus richer
   `expand`/`kept_chars` meta and section-wise bundle compaction). U1 can keep its module or
   delegate to `tool_result_budget.compact_tool_result`; either way our bundle/exposure modules are
   standalone.

## Constraints honored

Offline/mock only: no PC/Madden/saves, no canonical/scratch DB writes, no paid API or live LLM
calls, no production default changes, no edits to `db_tools.py` or unrelated dirty files (one
minimal self-logging proxy hook in `swarm_dispatcher.py`'s `_execute_agent` wrapper, identical
behaviour for the default full loop). The real compiled prompts are exercised offline with
`psycopg.connect` patched to fail; the real `db_tools` error path is exercised with the same patch.
No new migration.
