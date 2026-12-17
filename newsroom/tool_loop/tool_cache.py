"""C4 shared per-week deterministic tool-result cache (EVIDENCE_DOSSIER_SLIM_TOOL_LOOP_PLAN §2.5).

The cache keys every result on `(tool, args, season, week, offseason_event, db_fingerprint)` and
refuses any tool outside the current read-only allow-list. It stores raw result strings (callers
apply A2 compaction after retrieval) and can dump/load JSON for offline replay and tests. It is
in-process for production/experiment use and never used by the `full` control arm.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from typing import Callable

from newsroom.run_context import context_offseason_event, context_season, context_week

# Current read-only writer tools (newsroom/db_tools.py + newsroom/fantasy_tools.py). A write
# tool or an unknown name is refused by the cache.
READ_ONLY_TOOLS = frozenset({
    "get_game_box_score", "get_player_season_stats", "get_player_context", "get_team_context",
    "get_team_season_schedule", "get_league_leaderboards", "get_advanced_team_analytics",
    "get_advanced_game_analytics", "get_opponent_adjusted_credit", "get_coach_of_the_year_race",
    "get_award_race", "get_clutch_profile", "get_coach_profile", "get_player_career",
    "get_offseason_movement", "get_team_history", "get_player_scheme_splits",
    "get_team_efficiency_profile", "get_matchup_edges", "get_weekly_slate",
    "get_season_standings", "get_top_popular_players", "get_top_rated_players",
    "get_defense_special_teams_leaders", "get_all_team_popularities", "get_draft_order",
    "get_team_draft_needs", "get_team_roster_depth_chart", "get_draft_trade_value",
    "get_franchise_rebuild_status", "get_mock_draft", "get_scouted_draft_board",
    "get_team_articles", "get_player_articles", "get_team_injury_report", "get_record_book",
    "get_team_cap_sheet", "get_player_contract", "get_player_progression",
    "get_league_transactions", "get_trade_rumors", "check_trade_package",
    "get_draft_risers_fallers", "get_team_draft_record", "get_front_office_standing",
    "get_front_office_rankings", "get_gm_record", "search_league_memory", "get_press_conference",
    "get_fantasy_rankings", "get_fantasy_week_results", "get_fantasy_usage",
    "get_fantasy_waiver_wire", "get_fantasy_defense_vs_position", "get_fantasy_player_profile",
    "get_fantasy_draft_board", "get_fantasy_mock_draft", "get_fantasy_season_leaders",
    "get_fantasy_projection_accuracy", "get_fantasy_injuries",
    # D54 canonical quote ledger read-only tool (newsroom/quote_ledger.py; flag off until JR enables).
    "get_quotes",
})


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)


class ToolResultCache:
    """In-process deterministic cache for read-only writer tools."""

    SCHEMA_VERSION = "mu.tool_cache/v1"

    def __init__(self, db_fingerprint: str | None = None, allowed_tools: set[str] | None = None):
        self.db_fingerprint = db_fingerprint
        self.allowed_tools = frozenset(allowed_tools) if allowed_tools is not None else READ_ONLY_TOOLS
        self._entries: dict[str, dict] = {}
        self._lock = threading.RLock()
        self._hits = 0
        self._misses = 0
        self._calls = 0
        self._chars_saved = 0

    # ---------------------------------------------------------------- keys / stats
    def key(self, tool_name: str, kwargs: dict | None = None, *,
            args: tuple | list | None = None) -> str:
        if tool_name not in self.allowed_tools:
            raise ValueError(f"tool {tool_name!r} is not an allowed read-only cached tool")
        payload = {
            "tool": tool_name,
            "args": list(args or []),
            "kwargs": kwargs or {},
            "season": context_season(),
            "week": context_week(),
            "offseason_event": context_offseason_event(),
            "db_fingerprint": self.db_fingerprint,
        }
        return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()

    def stats(self) -> dict:
        with self._lock:
            return {
                "hits": self._hits,
                "misses": self._misses,
                "calls": self._calls,
                "entries": len(self._entries),
                "chars_saved": self._chars_saved,
            }

    # ---------------------------------------------------------------- lookup
    def get_or_call(self, tool_name: str, fn: Callable, *args, **kwargs) -> str:
        cache_key = self.key(tool_name, kwargs, args=args)
        with self._lock:
            entry = self._entries.get(cache_key)
            if entry is not None:
                self._hits += 1
                self._calls += 1
                if entry.get("error"):
                    raise RuntimeError(entry["error"])
                result = entry.get("result", "")
                self._chars_saved += len(result)
                return result
            self._misses += 1
            self._calls += 1
        try:
            result = fn(*args, **kwargs)
        except Exception as exc:
            with self._lock:
                self._entries[cache_key] = {"error": str(exc), "result": None}
            raise
        text = "" if result is None else str(result)
        with self._lock:
            self._entries[cache_key] = {"result": text, "error": None}
        return text

    def put(self, tool_name: str, kwargs: dict | None, result: str, *,
            args: tuple | list | None = None, error: str | None = None) -> str:
        cache_key = self.key(tool_name, kwargs, args=args)
        with self._lock:
            self._entries[cache_key] = {"result": None if error else str(result), "error": error}
        return cache_key

    # ---------------------------------------------------------------- persistence
    def dump(self, path: str) -> None:
        with self._lock:
            payload = {
                "schema_version": self.SCHEMA_VERSION,
                "db_fingerprint": self.db_fingerprint,
                "entries": self._entries,
            }
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, sort_keys=True, indent=1)

    @classmethod
    def load(cls, path: str, *, db_fingerprint: str | None = None,
             allowed_tools: set[str] | None = None) -> "ToolResultCache":
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
        fingerprint = db_fingerprint if db_fingerprint is not None else payload.get("db_fingerprint")
        cache = cls(db_fingerprint=fingerprint, allowed_tools=allowed_tools)
        entries = payload.get("entries") or {}
        if isinstance(entries, dict):
            cache._entries = dict(entries)
        return cache
