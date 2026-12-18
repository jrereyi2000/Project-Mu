#!/usr/bin/env python3
"""Offline replay/measurement harness for Spike 5 (A1/A2/C3) - no DB, no network, no model calls.

Runs three deterministic checks:

1. **C3 selective exposure** over all 68 article types in ``newsroom/config/article_types.json``:
   verifies config validity, that every directive-named required tool is exposed (or the plan
   explicitly falls back to the full loop), and reports tool counts and definition-char reduction
   for sample article types against the full loop.
2. **A1 composite bundle** on a mocked game: calls the four individual query mocks vs the one
   ``get_game_recap_bundle`` tool over the same mocks, counting calls and result characters.
3. **A2 compaction + expand path** on the bundle result: compact at a budget, assert the explicit
   omission marker is present, retrieve the full text through ``expand_from_store`` in chunks and
   assert the reassembled text equals the original (nothing lost), and report saved chars.

Output is deterministic compact JSON on stdout (or ``--out PATH``). Used by tests/test_spike5_replay.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from typing import Any, Dict, List

from newsroom.tool_loop import research_bundles as rb
from newsroom.tool_loop import tool_exposure as te
from newsroom.tool_loop import tool_result_budget as tb

REPLAY_SCHEMA_VERSION = "mu.spike5_replay/v1"
ARTICLE_TYPES_PATH = "newsroom/config/article_types.json"
REPLAY_BUDGET_CHARS = 8000


def _load_article_types() -> Dict[str, Any]:
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, ARTICLE_TYPES_PATH), "r", encoding="utf-8") as fh:
        return json.load(fh)["article_types"]


def _load_playoff_overrides() -> Dict[str, Any]:
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "newsroom", "config", "playoff_overrides.json")
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh).get("playoff_overrides", {}) or {}


def _full_tool_catalog() -> Dict[str, List[Any]]:
    """Build the current tool catalog from the real modules without opening any DB connection."""
    from newsroom import db_tools, fantasy_tools

    base: List[Any] = []
    for name in sorted(vars(db_tools)):
        obj = getattr(db_tools, name)
        if hasattr(obj, "name") and hasattr(obj, "description") and hasattr(obj, "func"):
            base.append(obj)
    fantasy = list(fantasy_tools.FANTASY_TOOLS)
    bundles = rb.bundle_tools()
    return {"base": base, "fantasy": fantasy, "bundles": bundles}


def _mock_game_queries() -> Dict[str, Any]:
    """Deterministic mock sub-query callables that return large, compact-detectable JSON strings."""
    perf = [f"Mock Player {i} (QB, Mock Team): {200 + i} pass yds, {i % 4} TD, {i % 3} INT."
            for i in range(60)]
    script = [f"Q{(i % 4) + 1} {(14 - (i % 14)):02d}:{(60 - i) % 60:02d} - scoring play {i}: Mock Team scores."
              for i in range(80)]
    box = {
        "matchup": "Mock Away 17 @ Mock Home 24",
        "week": 18,
        "excitement_index": "63.0 (Good Game)",
        "key_performances": perf,
        "team_situational": {
            "Mock Home": {"third_down": "7/12", "red_zone": "3 TD, 1 FG on 5 trips",
                          "penalties": "4 for 35 yds", "by_quarter": "7-7-3-7"},
            "Mock Away": {"third_down": "5/11", "red_zone": "2 TD, 0 FG on 3 trips",
                          "penalties": "6 for 50 yds", "by_quarter": "3-7-7-0"},
        },
        "game_script": script,
    }
    advanced = {
        "game_id": 101, "matchup": "Mock Away @ Mock Home", "week": 18, "status": "COMPLETED",
        "ovr_favorite": "Mock Home", "final": "Mock Away 17 @ Mock Home 24",
        "offensive_pace_production": 57.4, "upset_leverage": 46.2, "underdog_won": False,
        "single_game_excitement": "63.0 (Good Game)", "opponent_adjusted_game_credit": {"Mock Home": 2.4, "Mock Away": -2.4},
    }
    slate = {
        "season": 2026, "week": 18, "total_games": 16,
        "games": [{"game_id": 101 + i, "matchup": f"Away {i} @ Home {i}", "status": "COMPLETED",
                   "away_score": 17, "home_score": 24, "margin": 7, "excitement_index": "60.0"} for i in range(16)],
    }
    standings = {
        "season": 2026,
        "divisions": [{"division": f"Division {i}", "teams": [
            {"team": f"Team {j}", "wins": 10, "losses": 7, "win_pct": 0.588, "points_for": 360, "points_against": 340}
            for j in range(4)]} for i in range(8)],
    }
    return {
        "get_game_box_score": lambda game_id: json.dumps(box, indent=2),
        "get_advanced_game_analytics": lambda game_id: json.dumps(advanced, indent=2),
        "get_weekly_slate": lambda week, season=0: json.dumps(slate, indent=2),
        "get_season_standings": lambda season=404: json.dumps(standings, indent=2),
    }


def _definition_chars(tools: List[Any]) -> int:
    return sum(len(te.tool_name(t)) + len(te.tool_description(t)) + 12 for t in tools)


def _replay_c3(catalog: Dict[str, List[Any]], article_types: Dict[str, Any]) -> Dict[str, Any]:
    cfg = te.load_exposure_config()
    all_known = catalog["base"] + catalog["fantasy"] + catalog["bundles"]
    known_names = [te.tool_name(t) for t in all_known]
    config_errors = te.validate_exposure_config(cfg, known_names, article_type_ids=article_types.keys())
    if config_errors:
        raise RuntimeError(f"tool_exposure_sets.json invalid: {config_errors}")

    base_and_bundles = catalog["base"] + catalog["bundles"]
    type_summaries: Dict[str, Any] = {}
    selective_count = fallback_count = required_covered = required_total = 0
    selective_sizes: List[int] = []
    fallback_types: List[str] = []
    sample_types = ["TRADE_GRADES", "MACRO_SLATE_RECAP", "FANTASY_START_SIT", "LOCAL_MATCHUP_PRIMER"]

    for tid, info in article_types.items():
        pool = list(base_and_bundles)
        if str(tid).upper().startswith("FANTASY_"):
            pool += catalog["fantasy"]
        at_info = {"id": tid, **info}
        full_plan = te.select_tools(pool, at_info, config=cfg, mode="full")
        sel_plan = te.select_tools(pool, at_info, config=cfg, mode="selective")
        missing = [r for r in sel_plan.required_names if r not in sel_plan.tool_names]
        required_total += len(sel_plan.required_names)
        required_covered += len(sel_plan.required_names) - len(missing)
        if missing and sel_plan.mode == "selective" and not sel_plan.fallback_reason:
            raise RuntimeError(f"{tid}: required tools missing from selective plan: {missing}")
        if sel_plan.fallback_reason:
            fallback_count += 1
            fallback_types.append(tid)
        else:
            selective_count += 1
            selective_sizes.append(len(sel_plan.tool_names))
        if tid in sample_types:
            selected_objs = te.resolve_selected_tools(sel_plan, all_known + [te.SEARCH_MECHANISM_TOOL])
            type_summaries[tid] = {
                "mode": sel_plan.mode,
                "fallback_reason": sel_plan.fallback_reason,
                "full_tool_count": len(full_plan.tool_names),
                "selected_tool_count": len(sel_plan.tool_names),
                "omitted_count": sel_plan.omitted_count,
                "required_covered": f"{len(sel_plan.required_names) - len(missing)}/{len(sel_plan.required_names)}",
                "tool_names": sel_plan.tool_names,
                "definition_chars_full": _definition_chars(pool),
                "definition_chars_selected": _definition_chars(selected_objs),
                "definition_chars_saved": _definition_chars(pool) - _definition_chars(selected_objs),
            }

    # Playoff override weeks: scan the override-merged article definition too.
    playoff_overrides = _load_playoff_overrides()
    override_cases = override_selective = override_fallback = 0
    for tid, entries in playoff_overrides.items():
        info = article_types.get(tid)
        if not info:
            continue
        for ov_entry in entries or []:
            for week in ov_entry.get("target_weeks") or []:
                pool = list(base_and_bundles)
                if str(tid).upper().startswith("FANTASY_"):
                    pool += catalog["fantasy"]
                plan = te.select_tools(
                    pool, {"id": tid, **info}, config=cfg, mode="selective",
                    week=week, playoff_overrides=playoff_overrides,
                )
                override_cases += 1
                if plan.fallback_reason:
                    override_fallback += 1
                else:
                    override_selective += 1
                    missing = [r for r in plan.required_names if r not in plan.tool_names]
                    if missing:
                        raise RuntimeError(f"{tid} week {week}: override required tools missing: {missing}")

    # Search/find mechanism check: registered full catalog returns a known tool for a query.
    te.register_tool_catalog(all_known)
    try:
        search_raw = te.search_tool_result("game box score", limit=4)
        search_payload = json.loads(search_raw)
    finally:
        te.reset_tool_catalog()

    return {
        "config_version": cfg.get("version"),
        "article_type_count": len(article_types),
        "selective_plans": selective_count,
        "fallback_to_full_plans": fallback_count,
        "fallback_types": fallback_types,
        "required_tools_covered": f"{required_covered}/{required_total}",
        "required_tools_coverage_note": (
            "by construction: select_tools inserts every scanned required tool name into the "
            "selective plan, or returns the explicit full fallback list (not an independent check)"
        ),
        "playoff_override_scans": {
            "cases": override_cases,
            "selective_plans": override_selective,
            "fallback_to_full_plans": override_fallback,
        },
        "selective_tool_count_min": min(selective_sizes) if selective_sizes else None,
        "selective_tool_count_max": max(selective_sizes) if selective_sizes else None,
        "full_national_tool_count": len(catalog["base"]) + len(catalog["bundles"]),
        "full_fantasy_tool_count": len(catalog["base"]) + len(catalog["bundles"]) + len(catalog["fantasy"]),
        "sample_types": type_summaries,
        "search_check": {
            "query": "game box score",
            "top_match": (search_payload.get("matches") or [{}])[0].get("name"),
            "match_count": len(search_payload.get("matches") or []),
            "total_available": search_payload.get("total_available"),
        },
    }


def _replay_a1_a2() -> Dict[str, Any]:
    queries = _mock_game_queries()
    game_id = 101
    season = 2026

    # A1 naive: four individual tool calls, each returning pretty JSON.
    naive_names = ["get_game_box_score", "get_advanced_game_analytics", "get_weekly_slate", "get_season_standings"]
    naive_results = [
        queries["get_game_box_score"](game_id),
        queries["get_advanced_game_analytics"](game_id),
        queries["get_weekly_slate"](18, season),
        queries["get_season_standings"](season),
    ]
    naive_chars = sum(len(r) for r in naive_results)

    # A1 bundle: one call over the same four mock queries, compact JSON.
    bundle_text = rb.build_game_recap_bundle(game_id, season=season, queries=queries)
    bundle_payload = json.loads(bundle_text)
    source_tools = [s["tool"] for s in bundle_payload["sources"]]
    if source_tools != naive_names:
        raise RuntimeError(f"bundle source order mismatch: {source_tools}")

    # A2: compact the bundle result with an explicit marker + expandable store.
    store = tb.ToolResultStore()
    compacted, meta = tb.compact_tool_result(
        rb.GAME_RECAP_BUNDLE_NAME, bundle_text,
        args={"game_id": game_id, "season": season},
        budget_chars=REPLAY_BUDGET_CHARS, store=store,
    )
    if not meta["truncated"]:
        raise RuntimeError("replay bundle result was not truncated at the replay budget")
    marker = meta["marker"] or ""
    if tb.TRUNCATION_MARKER_PREFIX not in compacted or tb.TRUNCATION_MARKER_PREFIX not in marker:
        raise RuntimeError("explicit truncation marker missing from compacted text/meta")
    try:
        compact_payload = json.loads(compacted)
    except Exception as exc:
        raise RuntimeError(f"compacted bundle is not valid JSON: {exc}")
    if set(compact_payload.get("data") or {}) != set(bundle_payload["data"]):
        raise RuntimeError("compacted bundle lost a data key")

    # A2 expand round-trip: read the full stored result in chunks and reassemble exactly.
    chunks: List[str] = []
    offset = 0
    expand_calls = 0
    while True:
        page = tb.expand_from_store(store, meta["call_id"], offset=offset, limit=700)
        expand_calls += 1
        chunks.append(page["text"])
        if not page["has_more"]:
            break
        offset = page["next_offset"]
        if expand_calls > 100:
            raise RuntimeError("expand loop did not terminate")
    reassembled = "".join(chunks)
    if reassembled != bundle_text:
        raise RuntimeError(
            f"expand round-trip mismatch: {len(reassembled)} != {len(bundle_text)} chars"
        )

    # Wrapper check: the same compacted text/args path a dispatcher wrapper would return.
    wrapper_meta: List[Dict[str, Any]] = []

    def _mock_bundle_call(game_id: int, season: int = 0) -> str:
        return bundle_text

    wrapped = tb.wrap_tool_with_budget(
        _mock_bundle_call,
        tool_name=rb.GAME_RECAP_BUNDLE_NAME,
        budget_chars=REPLAY_BUDGET_CHARS,
        store=tb.ToolResultStore(),
        on_meta=wrapper_meta.append,
    )
    wrapped_text = wrapped(game_id, season=season)
    if not wrapper_meta or not wrapper_meta[0]["truncated"]:
        raise RuntimeError("wrapped tool meta did not record truncation")

    return {
        "naive_flow": {
            "tool_calls": len(naive_names),
            "sources": naive_names,
            "result_chars": naive_chars,
        },
        "bundle_flow": {
            "tool_calls": 1,
            "bundle": bundle_payload["bundle"],
            "version": bundle_payload["version"],
            "sources": source_tools,
            "query_count": bundle_payload["query_count"],
            "full_result_chars": len(bundle_text),
            "calls_saved": len(naive_names) - 1,
            "chars_saved_vs_naive": naive_chars - len(bundle_text),
        },
        "compaction": {
            "budget_chars": REPLAY_BUDGET_CHARS,
            "original_chars": meta["original_chars"],
            "sent_chars": meta["sent_chars"],
            "omitted_chars": meta["omitted_chars"],
            "truncated": meta["truncated"],
            "marker_present": True,
            "marker_excerpt": marker.strip()[:180],
            "valid_json": True,
            "all_keys_present": True,
            "expand_kind": meta["expand"]["kind"],
            "call_id": meta["call_id"],
            "expand_calls_to_reassemble": expand_calls,
            "expand_roundtrip_exact": reassembled == bundle_text,
            "wrapper_text_matches_compaction": wrapped_text == compacted,
        },
    }


def run_replay() -> Dict[str, Any]:
    """Run the full deterministic offline replay and return the summary dict."""
    catalog = _full_tool_catalog()
    article_types = _load_article_types()
    c3 = _replay_c3(catalog, article_types)
    a1_a2 = _replay_a1_a2()
    summary: Dict[str, Any] = {
        "schema_version": REPLAY_SCHEMA_VERSION,
        "spike": "5 (A1/A2/C3)",
        "handoff": "M-5736",
        "offline": True,
        "c3_selective_tool_exposure": c3,
        "a1_a2_bundle_and_budget": a1_a2,
    }
    canonical = json.dumps(summary, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    summary["determinism_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return summary


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline replay for Spike 5 (A1/A2/C3), no DB/network.")
    parser.add_argument("--out", help="write the deterministic JSON summary to this path")
    parser.add_argument("--pretty", action="store_true", help="indent stdout JSON (not written if --out)")
    args = parser.parse_args(argv)
    summary = run_replay()
    text = json.dumps(summary, indent=2 if args.pretty else None, sort_keys=True,
                      separators=None if args.pretty else (",", ":"), ensure_ascii=False)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
