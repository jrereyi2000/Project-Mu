"""C4 cache: deterministic per-week keys, read-only allow-list, dump/load replay."""
import json

import pytest

from newsroom.run_context import article_run_context, set_offseason_cutoff
from newsroom.tool_loop.tool_cache import ToolResultCache


def _runner(calls, value="result"):
    def fn(**kwargs):
        calls.append(kwargs)
        return f"{value}:{kwargs.get('week', '')}"
    return fn


def test_key_includes_season_week_offseason_and_db_fingerprint():
    cache = ToolResultCache(db_fingerprint="db-a")
    with article_run_context(2036, 18):
        k1 = cache.key("get_weekly_slate", {"week": 17, "season": 2036})
        assert k1 == cache.key("get_weekly_slate", {"season": 2036, "week": 17})
        with article_run_context(2036, 17):
            k_week = cache.key("get_weekly_slate", {"week": 17, "season": 2036})
        assert k_week != k1
        token = set_offseason_cutoff("draft")
        try:
            k_event = cache.key("get_weekly_slate", {"week": 17, "season": 2036})
        finally:
            from newsroom.run_context import reset_offseason_cutoff
            reset_offseason_cutoff(token)
        assert k_event != k1
    other = ToolResultCache(db_fingerprint="db-b")
    with article_run_context(2036, 18):
        assert other.key("get_weekly_slate", {"week": 17, "season": 2036}) != k1


def test_get_or_call_caches_and_refuses_cross_week_reuse():
    calls = []
    cache = ToolResultCache(db_fingerprint="db")
    with article_run_context(2036, 18):
        first = cache.get_or_call("get_weekly_slate", _runner(calls), week=17)
        second = cache.get_or_call("get_weekly_slate", _runner(calls), week=17)
        assert first == second == "result:17"
        assert len(calls) == 1
        stats = cache.stats()
        assert stats["hits"] == 1 and stats["misses"] == 1 and stats["calls"] == 2
        assert stats["chars_saved"] == len(first)
    with article_run_context(2036, 17):
        third = cache.get_or_call("get_weekly_slate", _runner(calls), week=17)
        assert third == "result:17"
        assert len(calls) == 2                    # no cross-week reuse


def test_non_read_only_or_unknown_tool_is_refused():
    cache = ToolResultCache()
    with article_run_context(2036, 18):
        with pytest.raises(ValueError):
            cache.get_or_call("delete_table", lambda: "boom")
        with pytest.raises(ValueError):
            cache.key("not_a_writer_tool", {})


def test_dump_load_round_trip_returns_cached_result_without_calling(tmp_path):
    calls = []
    cache = ToolResultCache(db_fingerprint="db-hash")
    with article_run_context(2036, 18):
        cache.get_or_call("get_season_standings", _runner(calls, "standings"), season=2036)
    path = tmp_path / "cache.json"
    cache.dump(str(path))
    loaded = ToolResultCache.load(str(path))
    assert loaded.db_fingerprint == "db-hash"
    with article_run_context(2036, 18):
        result = loaded.get_or_call("get_season_standings", _runner(calls, "different"), season=2036)
    assert result == "standings:"
    assert len(calls) == 1
    assert loaded.stats()["hits"] == 1
    payload = json.loads(path.read_text())
    assert payload["schema_version"] == "mu.tool_cache/v1"


def test_cache_only_stores_successes_and_recovers_on_call_two():
    calls = {"n": 0}

    def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("connection reset")
        return "good"

    cache = ToolResultCache()
    with article_run_context(2036, 18):
        with pytest.raises(RuntimeError):
            cache.get_or_call("get_weekly_slate", flaky, week=1)
        assert cache.get_or_call("get_weekly_slate", flaky, week=1) == "good"
        assert calls["n"] == 2

    calls2 = {"n": 0}

    def error_string(**kwargs):
        calls2["n"] += 1
        return "Error: connection reset" if calls2["n"] == 1 else "good"

    with article_run_context(2036, 18):
        assert cache.get_or_call("get_weekly_slate", error_string, week=2).startswith("Error:")
        assert cache.get_or_call("get_weekly_slate", error_string, week=2) == "good"
        assert calls2["n"] == 2


def test_cache_preserves_dict_results_and_refuses_db_fingerprint_mismatch(tmp_path):
    from newsroom.dossier import build_article_dossier
    payload = {"rows": [{"team": "Jets", "record": "8-8"}]}

    def runner(name, args):
        return payload

    kwargs = dict(slot="S", brief={}, season=2036, week=18, article_type="MACRO_SLATE_RECAP",
                  tool_runner=runner)
    uncached = build_article_dossier(**kwargs)
    cached = build_article_dossier(**kwargs, cache=ToolResultCache(db_fingerprint="db-a"))
    assert cached["dossier_id"] == uncached["dossier_id"]

    cache = ToolResultCache(db_fingerprint="db-a")
    with article_run_context(2036, 18):
        cache.put("get_weekly_slate", {"week": 1}, "x")
    path = tmp_path / "cache.json"
    cache.dump(str(path))
    with pytest.raises(ValueError):
        ToolResultCache.load(str(path), db_fingerprint="db-b")
    assert ToolResultCache.load(str(path), db_fingerprint="db-a").db_fingerprint == "db-a"
