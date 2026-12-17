"""A1 composite read-only research bundle tools (Spike 5, M-5736).

Writers currently call 3-5 individual tools per game or team to gather the same facts, paying the
round-trip and prompt cost each time (WRITING_FRONTIER_RESEARCH_DEC2026.md §3.2 A1). This module
adds two composite tools over the EXISTING read-only query functions in ``newsroom.db_tools``:

* ``get_game_recap_bundle(game_id, season=0)`` - box score (with the canonical game script),
  advanced game analytics, that week's slate, and the season standings (4 existing queries).
* ``get_team_week_bundle(team_identifier, week=0, season=0)`` - team context, season schedule,
  injury report, efficiency profile, and roster/depth chart (5 existing queries).

Design constraints:

* **Read-only / same cutoffs.** Every sub-query is an existing read-only ``newsroom.db_tools``
  callable and runs inside the same ``newsroom.run_context`` article context, so publication-week
  cutoffs and visibility rules apply exactly as when the writer calls the individual tool. The
  allow-list below refuses any name that is not a known read-only bundle source.
* **Compact, lossless JSON.** Sub-query results are parsed and dumped as compact JSON
  (``separators=(",", ":")``) with short data keys and a ``sources`` ledger naming the underlying
  tool, arguments, status and original character count. No sub-query payload is dropped: what a
  single tool returned is present under ``data.<key>``. Errors, plain-text returns, and skipped
  dependent queries (e.g. no week available for the slate) are recorded explicitly in ``sources``.
* **Individual tools stay.** Nothing here removes or replaces the 49/60 individual tools; bundles
  are additive and can be appended to ``SwarmDispatcher.tools`` or exposed only in selective sets.

Offline/mock tests call the pure ``build_game_recap_bundle`` / ``build_team_week_bundle`` helpers
with an injected ``queries`` mapping, so no database connection is opened.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Tuple

from langchain_core.tools import tool

BUNDLE_SCHEMA_VERSION = "mu.research_bundle/v1"

GAME_RECAP_BUNDLE_NAME = "get_game_recap_bundle"
TEAM_WEEK_BUNDLE_NAME = "get_team_week_bundle"

# The only existing read-only tools a bundle is allowed to call. Keeping this explicit makes the
# read-only guarantee testable and prevents a future edit from pulling in a write path.
ALLOWED_BUNDLE_QUERIES = frozenset({
    "get_game_box_score",
    "get_advanced_game_analytics",
    "get_weekly_slate",
    "get_season_standings",
    "get_team_context",
    "get_team_season_schedule",
    "get_team_injury_report",
    "get_team_efficiency_profile",
    "get_team_roster_depth_chart",
})


def _query_func(fn: Any) -> Callable:
    """Unwrap a LangChain StructuredTool to its plain Python callable."""
    return getattr(fn, "func", fn)


def default_query_registry() -> Dict[str, Callable]:
    """Return the real read-only ``newsroom.db_tools`` callables keyed by tool name.

    Imported lazily so unit tests and offline replay can inject mocks without importing the DB
    driver path (and so no module-level connection is made).
    """
    from newsroom import db_tools

    registry: Dict[str, Callable] = {}
    for name in sorted(ALLOWED_BUNDLE_QUERIES):
        fn = getattr(db_tools, name, None)
        if fn is not None:
            registry[name] = fn
    return registry


def _args_dict(args: Tuple[Any, ...], kwargs: Mapping[str, Any]) -> Dict[str, Any]:
    """Small JSON-safe argument record for the sources ledger."""
    if not args and not kwargs:
        return {}
    out: Dict[str, Any] = {}
    for key, value in kwargs.items():
        out[key] = value
    if args:
        out["_positional"] = list(args)
    return out


def _parse_result(raw: Any) -> Tuple[Any, str]:
    """Parse a tool's return value into JSON data or an explicit text/error record.

    Status is one of ``ok`` (parsed JSON), ``text`` (plain-text return, e.g. a not-found or error
    message the individual tool would also return) or ``error`` (``raw`` was None).
    """
    if raw is None:
        return {"error": "empty result from query"}, "error"
    if isinstance(raw, (dict, list)):
        return raw, "ok"
    text = str(raw)
    stripped = text.strip()
    if not stripped:
        return {"text": ""}, "text"
    try:
        return json.loads(stripped), "ok"
    except Exception:
        return {"text": text}, "text"


def _run_query(
    queries: Mapping[str, Callable],
    sources: list,
    data: Dict[str, Any],
    key: str,
    tool_name: str,
    *args: Any,
    **kwargs: Any,
) -> Tuple[Optional[str], Optional[Dict[str, Any]], Optional[str]]:
    """Run one allow-listed read-only query and record its source entry + parsed data.

    Returns ``(status, parsed_data, error_text)`` so a bundle can decide whether a dependent query
    can run (for example the slate needs the box score's week).
    """
    if tool_name not in ALLOWED_BUNDLE_QUERIES:
        raise ValueError(f"query {tool_name!r} is not an allowed read-only bundle source")
    entry = {
        "key": key,
        "tool": tool_name,
        "args": _args_dict(args, kwargs),
    }
    fn = queries.get(tool_name) if queries is not None else None
    if fn is None:
        entry.update({"status": "unavailable", "chars": 0, "reason": "query callable not provided"})
        sources.append(entry)
        data[key] = {"error": f"query {tool_name} is unavailable"}
        return "unavailable", data[key], entry["reason"]
    try:
        raw = _query_func(fn)(*args, **kwargs)
    except Exception as exc:  # never let one sub-query break the bundle
        entry.update({"status": "error", "chars": 0, "reason": str(exc)})
        sources.append(entry)
        data[key] = {"error": str(exc)}
        return "error", data[key], str(exc)
    parsed, status = _parse_result(raw)
    entry.update({"status": status, "chars": len(raw) if isinstance(raw, str) else len(json.dumps(parsed, separators=(",", ":")))})
    sources.append(entry)
    data[key] = parsed
    return status, parsed, None


def _skip_source(sources: list, data: Dict[str, Any], key: str, tool_name: str, reason: str, args: Mapping[str, Any]) -> None:
    """Record a skipped dependent query explicitly (never a silent omission)."""
    sources.append({
        "key": key,
        "tool": tool_name,
        "args": dict(args),
        "status": "skipped",
        "chars": 0,
        "reason": reason,
    })
    data[key] = {"skipped": True, "reason": reason}


def _bundle_json(bundle_name: str, sources: list, data: Dict[str, Any]) -> str:
    executed = sum(1 for s in sources if s["status"] in ("ok", "text"))
    payload = {
        "bundle": bundle_name,
        "version": BUNDLE_SCHEMA_VERSION,
        "query_count": executed,
        "sources": sources,
        "data": data,
    }
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def _week_from(parsed: Any) -> Optional[int]:
    """Read an integer week from a parsed sub-query payload, if present."""
    if isinstance(parsed, dict):
        value = parsed.get("week")
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    return None


def build_game_recap_bundle(game_id: int, *, season: int = 0, queries: Optional[Mapping[str, Callable]] = None) -> str:
    """Pure builder for ``get_game_recap_bundle`` (testable with an injected query mapping)."""
    qmap = default_query_registry() if queries is None else queries
    sources: list = []
    data: Dict[str, Any] = {}

    _status, box, _err = _run_query(qmap, sources, data, "box_score", "get_game_box_score", game_id)
    _status, advanced, _err = _run_query(qmap, sources, data, "advanced_game_analytics", "get_advanced_game_analytics", game_id)

    week = _week_from(box)
    if week is None:
        week = _week_from(advanced)
    if week is None:
        _skip_source(
            sources, data, "week_slate", "get_weekly_slate",
            "week unavailable from box score/advanced analytics; call get_weekly_slate directly",
            {"week": None, "season": season},
        )
    else:
        _run_query(qmap, sources, data, "week_slate", "get_weekly_slate", week, season)

    _run_query(qmap, sources, data, "standings", "get_season_standings", season)
    return _bundle_json("game_recap", sources, data)


def build_team_week_bundle(
    team_identifier: str,
    *,
    week: int = 0,
    season: int = 0,
    queries: Optional[Mapping[str, Callable]] = None,
) -> str:
    """Pure builder for ``get_team_week_bundle`` (testable with an injected query mapping)."""
    qmap = default_query_registry() if queries is None else queries
    sources: list = []
    data: Dict[str, Any] = {}

    _run_query(qmap, sources, data, "team_context", "get_team_context", team_identifier)
    _run_query(qmap, sources, data, "season_schedule", "get_team_season_schedule", team_identifier, season)
    _run_query(qmap, sources, data, "injury_report", "get_team_injury_report", team_identifier, week, season)
    _run_query(qmap, sources, data, "team_efficiency", "get_team_efficiency_profile", team_identifier, season)
    _run_query(qmap, sources, data, "roster_depth_chart", "get_team_roster_depth_chart", team_identifier, season)
    return _bundle_json("team_week", sources, data)


@tool
def get_game_recap_bundle(game_id: int, season: int = 0) -> str:
    """Composite read-only game recap research bundle (A1). Runs four existing queries in one call: get_game_box_score(game_id) (including the canonical game_script), get_advanced_game_analytics(game_id), get_weekly_slate(week, season) for the game's week, and get_season_standings(season). Returns compact JSON with a `sources` ledger (tool, args, status, original chars) and the parsed payloads under `data`; every individual tool is still available for follow-up. Same publication-week cutoff/read-only rules as the individual tools. Missing/error sub-queries are recorded explicitly, never silently omitted."""
    return build_game_recap_bundle(game_id, season=season)


@tool
def get_team_week_bundle(team_identifier: str, week: int = 0, season: int = 0) -> str:
    """Composite read-only team week research bundle (A1). Runs five existing queries in one call: get_team_context, get_team_season_schedule, get_team_injury_report, get_team_efficiency_profile, and get_team_roster_depth_chart for a team name/abbreviation/ID. Returns compact JSON with a `sources` ledger (tool, args, status, original chars) and the parsed payloads under `data`; every individual tool is still available for follow-up. Same publication-week cutoff/read-only rules as the individual tools. Missing/error sub-queries are recorded explicitly, never silently omitted."""
    return build_team_week_bundle(team_identifier, week=week, season=season)


BUNDLE_TOOLS = [get_game_recap_bundle, get_team_week_bundle]
BUNDLE_TOOL_NAMES = frozenset({GAME_RECAP_BUNDLE_NAME, TEAM_WEEK_BUNDLE_NAME})


def bundle_tools() -> list:
    """Return a fresh list of the composite bundle tools (LangChain StructuredTools)."""
    return list(BUNDLE_TOOLS)
