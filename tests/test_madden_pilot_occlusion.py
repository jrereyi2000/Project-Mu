"""Offline tests for pure window-occlusion helpers (plan U3 / §2.3)."""
from __future__ import annotations

import json
from pathlib import Path

from tools.madden_pilot import occlusion
from tools.madden_pilot.screens import Frame

FIXTURES = Path(__file__).with_name("fixtures") / "pilot_lv"
GAME_RECT = [0, 0, 1920, 1080]


def win(title, rect, *, exe="Foreign.exe", pid=200, style="0x0", exstyle="0x0",
        minimized=False, foreground=False):
    return {"title": title, "exe": exe, "pid": pid, "rect": list(rect), "style": style,
            "exstyle": exstyle, "minimized": minimized, "foreground": foreground}


def game(**overrides):
    fields = dict(title="Madden NFL 27", rect=GAME_RECT, exe="Madden27.exe", pid=100)
    fields.update(overrides)
    return win(**fields)


def test_full_cover_geometry_and_fraction():
    windows = [win("Terminal", GAME_RECT), game()]
    rows = occlusion.foreign_overlaps(windows, GAME_RECT)
    assert len(rows) == 1
    row = rows[0]
    assert row.title == "Terminal" and row.exe == "Foreign.exe" and row.pid == 200
    assert row.rect == (0, 0, 1920, 1080)
    assert row.overlap_px == 1920 * 1080
    assert row.fraction == 1.0
    assert row.hits == ("client",)


def test_partial_overlap_math_and_min_px():
    # 100x100 box at (300, 200) overlaps 10,000 px of the game.
    windows = [win("Console", [300, 200, 100, 100]), game()]
    rows = occlusion.foreign_overlaps(windows, GAME_RECT)
    assert rows[0].overlap_px == 10000
    assert rows[0].fraction == round(10000 / (1920 * 1080), 4)
    assert occlusion.foreign_overlaps(windows, GAME_RECT, min_px=20000) == []
    # Outside the game rect: no overlap.
    outside = [win("Aside", [2000, 0, 100, 100]), game()]
    assert occlusion.foreign_overlaps(outside, GAME_RECT) == []


def test_topmost_first_only_windows_above_the_game_count():
    windows = [game(), win("Behind", [0, 0, 1920, 1080])]
    assert occlusion.foreign_overlaps(windows, GAME_RECT) == []
    windows = [win("Above", [0, 0, 200, 200]), game(), win("Behind", [0, 0, 1920, 1080])]
    rows = occlusion.foreign_overlaps(windows, GAME_RECT)
    assert [r.title for r in rows] == ["Above"]


def test_own_process_minimized_and_click_through_ignored():
    windows = [
        win("Game child", GAME_RECT, exe="Other.exe", pid=100),
        win("Minimized", GAME_RECT, minimized=True),
        win("NVIDIA GeForce Overlay DT", GAME_RECT, style="0x9c000000", exstyle="0x800a8"),
        win("Click through", GAME_RECT, exstyle="0x20"),
        game(),
    ]
    assert occlusion.foreign_overlaps(windows, GAME_RECT) == []
    # ignore_styles=False turns style filtering off (diagnostic mode only).
    rows = occlusion.foreign_overlaps(windows, GAME_RECT, ignore_styles=False)
    assert {r.title for r in rows} == {"NVIDIA GeForce Overlay DT", "Click through"}


def test_regions_hits_ocr_and_rail():
    windows = [win("Console", [300, 100, 250, 600]), game()]
    regions = {"ocr": [[310, 150, 80, 20], [900, 150, 50, 20]],
               "rail": [0, 100, 400, 900]}
    rows = occlusion.foreign_overlaps(windows, GAME_RECT, regions=regions)
    assert rows[0].hits == ("client", "ocr", "rail")
    # No ocr box inside the window -> only rail + client.
    rows = occlusion.foreign_overlaps(windows, GAME_RECT,
                                      regions={"ocr": [[900, 150, 50, 20]], "rail": [0, 0, 100, 100]})
    assert rows[0].hits == ("client",)


def test_ocr_box_overlaps_names_window_and_rect():
    words = [
        {"text": "AUTHE", "box": [360, 150, 80, 20], "line": 0},
        {"text": "FRA", "box": [360, 190, 40, 20], "line": 1},
        {"text": "PLAY", "box": [1000, 500, 60, 20], "line": 2},
    ]
    windows = [win("MmcHarness", [300, 100, 250, 600]), game()]
    rows = occlusion.ocr_box_overlaps(windows, words, (1920, 1080), GAME_RECT)
    assert len(rows) == 1
    assert rows[0].title == "MmcHarness"
    assert rows[0].rect == (300, 100, 250, 600)
    assert "ocr" in rows[0].hits and "client" in rows[0].hits
    # No word under the window -> no row; no words -> empty.
    assert occlusion.ocr_box_overlaps(windows, [{"box": [1000, 500, 10, 10]}],
                                      (1920, 1080), GAME_RECT) == []
    assert occlusion.ocr_box_overlaps(windows, [], (1920, 1080), GAME_RECT) == []


def test_partial_covers_rows_and_full_flag():
    windows = [win("Console", [300, 100, 250, 600]), game()]
    rows = occlusion.partial_covers(windows, GAME_RECT)
    assert rows[0]["title"] == "Console"
    assert rows[0]["full"] is False
    assert rows[0]["overlap_fraction"] < 0.5
    full = occlusion.partial_covers([win("Splash", GAME_RECT), game()], GAME_RECT)
    assert full[0]["full"] is True


def test_rail_clip_fixture_yields_named_partial_occluder():
    """M-4901's clipped `AUTHE`/`FRA` frame words are cut by a floating console."""
    doc = json.loads((FIXTURES / "rail_clip_0007.json").read_text(encoding="utf-8"))
    words = doc["words"]
    # Locate the clipped rail words' boxes and place a foreign window over the rail region.
    clipped = [w for w in words if str(w.get("text", "")).upper() in ("AUTHE", "FRA", "AUTHENTIC", "FRANCHISE")]
    assert clipped, "fixture must carry the clipped rail words"
    box = next((w for w in clipped if w.get("box")), None)
    assert box is not None
    x, y, w, h = box["box"]
    # The console sits over the middle of the rail, covering the clipped word.
    console = win("MmcHarness.exe", [max(0, x - 10), max(0, y - 20), w + 80, h + 120],
                  exe="MmcHarness.exe", pid=300)
    game_rect = [0, 0, 1920, 1080]
    rows = occlusion.ocr_box_overlaps([console, game()], words, (1920, 1080), game_rect)
    assert rows, "the clipped OCR box must name its overlapping foreign window"
    assert rows[0].title == "MmcHarness.exe"
    assert rows[0].rect == tuple(console["rect"])
    # Diagnostics only: no press API exists on the module.
    assert not hasattr(occlusion, "press")
