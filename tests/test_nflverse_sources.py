"""Tests for engines/tuning/nflverse_sources.py (offline: network mocked, no DB)."""
import io
import os
from pathlib import Path

from engines.tuning import nflverse_sources as NS


def test_paths_and_base_url():
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    assert os.path.normpath(NS.OUT_DIR) == os.path.join(repo_root, "data", "history")
    assert os.path.normpath(NS.CACHE_DIR) == os.path.join(repo_root, "data", "history", ".cache")
    assert NS.NFLVERSE == "https://github.com/nflverse/nflverse-data/releases/download"


def test_get_caches_and_refreshes(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    monkeypatch.setattr(NS, "CACHE_DIR", str(cache))
    calls = []
    payloads = [b"first payload", b"refreshed payload"]

    def fake_urlopen(req, timeout=None):
        calls.append((req.full_url, timeout))
        return io.BytesIO(payloads[len(calls) - 1])

    monkeypatch.setattr(NS.urllib.request, "urlopen", fake_urlopen)

    path = NS._get("https://example.test/a.csv", "a.csv")
    assert path == str(cache / "a.csv")
    assert open(path, "rb").read() == b"first payload"
    assert calls == [("https://example.test/a.csv", 60)]

    # Second call reuses the cache without touching the network.
    assert NS._get("https://example.test/a.csv", "a.csv") == path
    assert len(calls) == 1

    # refresh=True downloads again and overwrites the cache.
    assert NS._get("https://example.test/a.csv", "a.csv", refresh=True) == path
    assert len(calls) == 2
    assert open(path, "rb").read() == b"refreshed payload"


def test_sum_career_parity_keys_and_rounding():
    rows = [
        {"season": "2024", "games": "17", "passing_yards": "4000", "def_tackles_solo": "3",
         "def_tackle_assists": "2", "def_sacks": "1.25",
         "fg_made_20_29": "5", "fg_missed_0_19": "1", "fg_made_50_59": "2", "fg_missed_60_": "1"},
        {"season": 2025, "games": "10", "passing_yards": "NA", "def_sacks": "1.25", "completions": ""},
    ]
    out = NS.sum_career(rows)
    expected_keys = set(NS.CAREER_FIELDS) - {"espn_id", "gsis_id", "player_id", "full_name"}
    assert set(out) == expected_keys
    assert out["games_played"] == 27
    assert out["pass_yards"] == 4000
    assert out["def_solo"] == 3 and out["def_assists"] == 2 and out["def_tackles"] == 5
    assert out["def_sacks"] == 2.5
    assert (out["kick_fgm_29"], out["kick_fga_29"]) == (5, 6)
    assert (out["kick_fgm_39"], out["kick_fga_39"]) == (0, 0)
    assert (out["kick_fgm_49"], out["kick_fga_49"]) == (0, 0)
    assert (out["kick_fgm_50"], out["kick_fga_50"]) == (2, 3)
    assert (out["first_season"], out["last_season"], out["seasons"]) == (2024, 2025, 2)
    assert out["completions"] == 0
    # fractional values round to one decimal place; whole values are ints
    assert all(isinstance(v, int) for k, v in out.items() if k not in ("def_sacks", "first_season",
                                                                       "last_season", "seasons"))

    rounded = NS.sum_career([{"season": "2024", "def_sacks": "1.234", "fg_made": "1.5"}])
    assert rounded["def_sacks"] == 1.2
    assert rounded["kick_fgm"] == 1.5


def test_sum_career_empty_rows():
    out = NS.sum_career([])
    assert set(out) == set(NS.CAREER_FIELDS) - {"espn_id", "gsis_id", "player_id", "full_name"}
    assert (out["first_season"], out["last_season"], out["seasons"]) == (None, None, 0)
    assert out["def_tackles"] == 0 and out["games_played"] == 0
    assert all(out[k] == 0 for k in NS.CAREER_COLUMNS.values())


def test_tuning_modules_do_not_import_history_backfill():
    root = Path(NS.__file__).resolve().parents[2]
    for rel in ("engines/tuning/decision_targets.py", "engines/tuning/targets.py"):
        source = (root / rel).read_text(encoding="utf-8")
        assert "engines.history_backfill" not in source
        assert "engines.tuning.nflverse_sources" in source
