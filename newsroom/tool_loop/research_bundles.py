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


ERROR_PREFIXES = ("Error:", "Tool Error:")


def _parse_result(raw: Any) -> Tuple[Any, str]:
    """Parse a tool's return value into JSON data or an explicit text/error record.

    Status is one of ``ok`` (parsed JSON), ``text`` (plain-text return such as a not-found /
    not-played message the individual tool would also return) or ``error`` (the tool failed:
    ``raw`` was None, raised, returned an ``Error: ...`` / ``Tool Error: ...`` string, or a JSON
    object with a top-level ``error`` key). The real ``db_tools`` functions catch their database
    exceptions and RETURN ``"Error: ..."``, so a failed query must be recognised from its text.
    """
    if raw is None:
        return {"error": "empty result from query"}, "error"
    if isinstance(raw, dict):
        return raw, ("error" if raw.get("error") else "ok")
    if isinstance(raw, list):
        return raw, "ok"
    text = str(raw)
    stripped = text.strip()
    if not stripped:
        return {"text": ""}, "text"
    if stripped.startswith(ERROR_PREFIXES):
        return {"text": text}, "error"
    try:
        parsed = json.loads(stripped)
    except Exception:
        return {"text": text}, "text"
    if isinstance(parsed, dict) and parsed.get("error"):
        return parsed, "error"
    return parsed, "ok"


def _result_reason(parsed: Any, raw: Any) -> str:
    """Human-readable ledger ``reason`` for a text/error record."""
    if isinstance(parsed, dict):
        if parsed.get("error") is not None:
            return str(parsed.get("error"))
        if isinstance(parsed.get("text"), str):
            return parsed["text"].strip()[:300] or "empty text result"
    text = str(raw if raw is not None else "").strip()
    for prefix in ERROR_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            break
    return text[:300] or "empty text result"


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
    if status in ("error", "text"):
        entry["reason"] = _result_reason(parsed, raw)
    sources.append(entry)
    data[key] = parsed
    return status, parsed, None if status != "error" else entry.get("reason")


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


def _bundle_json(
    bundle_name: str,
    sources: list,
    data: Dict[str, Any],
    *,
    season: Optional[int] = None,
    season_note: Optional[str] = None,
) -> str:
    # A failed query never counts as executed; only ok/text returns do.
    executed = sum(1 for s in sources if s["status"] in ("ok", "text"))
    payload: Dict[str, Any] = {
        "bundle": bundle_name,
        "version": BUNDLE_SCHEMA_VERSION,
        "query_count": executed,
        "sources": sources,
        "data": data,
    }
    if season:
        payload["season"] = season
    if season_note:
        payload["season_note"] = season_note
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def _int_season(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def default_game_season_lookup(game_id: int) -> Optional[int]:
    """Read the game's real season from ``games`` (read-only lookup used by the game bundle).

    A box score does not carry its season, so a bundle that trusted the article's season mixed a
    prior-season game with the current season's slate and standings. This is a single SELECT; any
    failure returns None, and the bundle then uses only an explicit season (noted unverified) or
    skips slate/standings when no season was given.
    """
    try:
        import psycopg
        from newsroom import db_tools

        with psycopg.connect(db_tools.db.db_conn_info) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT season FROM games WHERE id = %s", (int(game_id),))
                row = cur.fetchone()
                return _int_season(row[0]) if row else None
    except Exception:
        return None


def _week_from(parsed: Any) -> Optional[int]:
    """Read an integer week from a parsed sub-query payload, if present."""
    if isinstance(parsed, dict):
        value = parsed.get("week")
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
    return None


def _source_entry(sources: list, key: str) -> Optional[Dict[str, Any]]:
    for entry in sources:
        if entry.get("key") == key:
            return entry
    return None


def build_game_recap_bundle(
    game_id: int,
    *,
    season: int = 0,
    queries: Optional[Mapping[str, Callable]] = None,
    game_lookup: Optional[Callable[[int], Optional[int]]] = None,
) -> str:
    """Pure builder for ``get_game_recap_bundle`` (testable with an injected query mapping).

    The slate and standings use the game's own season (read from the ``games`` row, via
    ``game_lookup`` in tests or ``default_game_season_lookup`` on the real path), never blindly
    the article's current season: a Week 11 article recapping a Week 10 game from last season must
    get last season's slate and standings. An explicit ``season`` that disagrees is overridden and
    the disagreement is recorded in ``season_note`` and the affected ledger entries.
    """
    qmap = default_query_registry() if queries is None else queries
    sources: list = []
    data: Dict[str, Any] = {}

    _status, box, _err = _run_query(qmap, sources, data, "box_score", "get_game_box_score", game_id)
    _status, advanced, _err = _run_query(qmap, sources, data, "advanced_game_analytics", "get_advanced_game_analytics", game_id)

    requested_season = _int_season(season) or 0
    lookup = game_lookup
    if lookup is None and queries is None:
        lookup = default_game_season_lookup
    game_season: Optional[int] = None
    if lookup is not None:
        try:
            game_season = _int_season(lookup(game_id))
        except Exception:
            game_season = None
    if game_season is None and requested_season == 0:
        # Offline fixtures may carry a season key (the real box score never does).
        for parsed in (box, advanced):
            if isinstance(parsed, dict):
                game_season = _int_season(parsed.get("season"))
                if game_season:
                    break
    season_note = None
    season_resolved = True
    if game_season is not None:
        resolved_season = game_season
        if requested_season and requested_season != game_season:
            season_note = (
                f"explicit season {requested_season} disagrees with game season {game_season}; "
                f"using game season {game_season}"
            )
    elif requested_season:
        # Explicit season without a games-row confirmation: use it, but say it is unverified.
        resolved_season = requested_season
        season_note = (
            f"requested season {requested_season} unverified (games row lookup unavailable); using it"
        )
    else:
        # A failed/absent lookup with no explicit season must not fall back to the current season.
        resolved_season = 0
        season_resolved = False
        season_note = (
            "game season could not be resolved from the games row and no season was given; "
            "slate and standings skipped (pass season explicitly or call the tools directly)"
        )

    week = _week_from(box)
    if week is None:
        week = _week_from(advanced)
    if not season_resolved:
        _skip_source(
            sources, data, "week_slate", "get_weekly_slate", season_note,
            {"week": week, "season": None},
        )
        _skip_source(
            sources, data, "standings", "get_season_standings", season_note,
            {"season": None},
        )
    else:
        if week is None:
            _skip_source(
                sources, data, "week_slate", "get_weekly_slate",
                "week unavailable from box score/advanced analytics; call get_weekly_slate directly",
                {"week": None, "season": resolved_season},
            )
        else:
            _run_query(qmap, sources, data, "week_slate", "get_weekly_slate", week, resolved_season)

        _run_query(qmap, sources, data, "standings", "get_season_standings", resolved_season)

        if season_note:
            for key in ("week_slate", "standings"):
                entry = _source_entry(sources, key)
                if entry is not None:
                    entry["requested_season"] = requested_season or resolved_season
                    entry["season_note"] = season_note
    return _bundle_json(
        "game_recap", sources, data, season=resolved_season or None, season_note=season_note,
    )


def build_team_week_bundle(
    team_identifier: str,
    *,
    week: int = 0,
    season: int = 0,
    queries: Optional[Mapping[str, Callable]] = None,
) -> str:
    """Pure builder for ``get_team_week_bundle`` (testable with an injected query mapping).

    Same-cutoff contract: under an active publication-week cutoff the stored ``get_team_context``
    record is replaced with the visible schedule record (or omitted), the context is skipped when
    the bundle asks for a different season (``get_team_context`` takes no season), and an explicit
    future ``week`` is clamped to the cutoff so later results never leak through the injury report.
    """
    qmap = default_query_registry() if queries is None else queries
    sources: list = []
    data: Dict[str, Any] = {}

    from newsroom import run_context

    ctx_season = _int_season(run_context.context_season())
    requested_season = _int_season(season) or 0
    resolved_season = requested_season or (ctx_season or 0)
    cut = run_context.cutoff_week(resolved_season) if resolved_season else None
    reference_season = ctx_season
    if reference_season is None and resolved_season:
        # No article context (CLI/offline use): compare against the league's current season
        # rather than mixing a prior-season team bundle with current-season context.
        try:
            from newsroom import db_tools
            reference_season = _int_season(db_tools.resolve_season(0))
        except Exception:
            reference_season = None

    season_mismatch = (
        reference_season is not None and resolved_season and int(reference_season) != resolved_season
    )
    if season_mismatch:
        if ctx_season is not None:
            reason = (
                f"get_team_context has no season selector; article context is season {ctx_season} "
                f"but the bundle asks for season {resolved_season}"
            )
        else:
            reason = (
                f"get_team_context has no season selector; current league season is {reference_season} "
                f"but the bundle asks for season {resolved_season}"
            )
        _skip_source(
            sources, data, "team_context", "get_team_context", reason,
            {"team": team_identifier, "season": resolved_season},
        )
    else:
        _run_query(qmap, sources, data, "team_context", "get_team_context", team_identifier)

    _run_query(qmap, sources, data, "season_schedule", "get_team_season_schedule", team_identifier, resolved_season)

    effective_week = week
    injury_note = None
    if cut == 0:
        # Publication cutoff week 0 means this season is entirely after the article's: week 0
        # would make get_team_injury_report read the live league week and leak future injuries.
        _skip_source(
            sources, data, "injury_report", "get_team_injury_report",
            "publication cutoff week 0 hides the entire season; later-season injuries are not visible",
            {"team": team_identifier, "week": week, "season": resolved_season},
        )
    else:
        if cut is not None:
            try:
                week_int = int(week or 0)
            except (TypeError, ValueError):
                week_int = 0
            if week_int > cut:
                effective_week = cut
                injury_note = f"requested week {week_int} clamped to publication cutoff week {cut}"
        _run_query(qmap, sources, data, "injury_report", "get_team_injury_report", team_identifier, effective_week, resolved_season)
        if injury_note:
            entry = _source_entry(sources, "injury_report")
            if entry is not None:
                entry["requested_week"] = week
                entry["note"] = injury_note

    _run_query(qmap, sources, data, "team_efficiency", "get_team_efficiency_profile", team_identifier, resolved_season)
    if cut == 0:
        _skip_source(
            sources, data, "roster_depth_chart", "get_team_roster_depth_chart",
            "publication cutoff week 0 hides the entire season; later-season roster is not visible",
            {"team": team_identifier, "season": resolved_season},
        )
    else:
        _run_query(qmap, sources, data, "roster_depth_chart", "get_team_roster_depth_chart", team_identifier, resolved_season)

    if cut is not None and isinstance(data.get("team_context"), dict):
        context = data["team_context"]
        if "record" in context:
            schedule = data.get("season_schedule")
            visible_record = schedule.get("record") if isinstance(schedule, dict) else None
            if visible_record:
                context["record"] = visible_record
                context["record_source"] = f"season_schedule through publication cutoff week {cut}"
                note = (
                    f"stored team_seasons record replaced by visible season_schedule record "
                    f"under publication cutoff week {cut}"
                )
            else:
                context.pop("record", None)
                context["record_omitted"] = (
                    f"stored team_seasons record omitted under publication cutoff week {cut}; "
                    "use season_schedule"
                )
                note = f"stored team_seasons record omitted under publication cutoff week {cut}"
            entry = _source_entry(sources, "team_context")
            if entry is not None:
                entry["note"] = note

    return _bundle_json("team_week", sources, data, season=resolved_season)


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
