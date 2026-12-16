"""Offline reference checks for the committed P8-15 portrait library map (PORTRAIT_PIPELINE_PLAN §2.3).

The map is produced once on PC-1 by dumping `assetlibrary_playerportraits_brt` with MmcHarness
(`docs/reference/PORTRAIT_WAVE0_MEASUREMENTS.md`). These tests pin its schema and the sanity
facts the allocator and pack builder rely on; they need no PC, database or network.
"""
from __future__ import annotations

import json
from pathlib import Path

from tools.portrait_pack import load_library

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "docs" / "reference" / "player_portrait_library.json"
PREFIX = "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/"


def _raw() -> dict:
    return json.loads(LIBRARY.read_text(encoding="utf-8"))


def test_library_schema_and_known_coker_entry():
    raw = _raw()
    assert set(raw) == {"source", "blocked_ids", "assets"}
    assert "assetlibrary_playerportraits_brt" in raw["source"]
    assert "3491796" in raw["source"]
    assets = raw["assets"]
    assert len(assets) == 5364
    assert len({int(key) for key in assets}) == len(assets)
    assert raw["assets"]["10036"] == PREFIX + "plpo_CokerJalen"
    assert "0" not in assets  # plpo_Blank placeholder is not an allocatable portrait ID
    assert all(key.isascii() and key.isdigit() for key in assets)
    assert all(path.startswith(PREFIX) for path in assets.values())


def test_library_loads_through_pack_loader_and_blocks_coach_collisions():
    library = load_library(LIBRARY)
    assert len(library["assets"]) == 5364
    blocked = library["blocked_ids"]
    # The coach block collision (5355 = plpo_McQuaideJake) and every coach-used PlayerPortraits ID.
    assert 5355 in blocked
    assert 365 in blocked  # CAREER-MUBASE coach and player shared ID (Darnay Holmes)
    assert 385 in blocked  # CAREER-MUBASE coach and player shared ID (Justin Jefferson)
    assert len(blocked) == 76
    assert blocked <= set(library["assets"])
    assert all(isinstance(value, int) and value > 0 for value in blocked)
