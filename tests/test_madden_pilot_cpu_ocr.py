"""Offline unit tests for the CPU OCR prototype, standalone 0HRS norm, and border_highlight fix."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw

from tools.madden_pilot import cpu_ocr
from tools.madden_pilot.screens import Frame, border_highlight, classify, load_catalog

CAT = load_catalog()
ROOT = Path(__file__).resolve().parents[1]
PILOT_RUNS = ROOT / "data" / "pilot_runs"
TUNING_SEASONS = ROOT / "data" / "tuning" / "seasons"


def _load_corpus_frame(json_path: Path) -> Frame:
    doc = json.loads(json_path.read_text(encoding="utf-8"))
    png = json_path.with_suffix(".png")
    size = Image.open(png).size if png.exists() else doc.get("size")
    return Frame(str(png) if png.exists() else None, doc.get("words") or [], doc.get("lines") or [], size=size)


def test_border_highlight_does_not_straddle_fill_above_and_button_below(tmp_path):
    """SIM TO MIDSEASON sitting between READY TO ADVANCE's white pill above and ADVANCE WEEK's
    disconnected outline below must not falsely match `outlined` and cancel READY TO ADVANCE.
    """
    png = tmp_path / "advance_menu.png"
    img = Image.new("RGB", (1200, 900), (15, 15, 20))
    d = ImageDraw.Draw(img)
    # Selected row pill around READY TO ADVANCE
    d.rectangle([500, 480, 900, 525], fill=(240, 240, 240))
    # Unrelated button outline below the popup menu
    d.rectangle([500, 635, 900, 700], outline=(240, 240, 240), width=3)
    img.save(png)

    words = [
        {"text": "READY", "box": [520, 490, 75, 25], "line": 0},
        {"text": "TO", "box": [600, 490, 30, 25], "line": 0},
        {"text": "ADVANCE", "box": [635, 490, 100, 25], "line": 0},
        {"text": "SIM", "box": [620, 560, 40, 26], "line": 1},
        {"text": "TO", "box": [665, 560, 25, 26], "line": 1},
        {"text": "MIDSEASON", "box": [695, 560, 120, 26], "line": 1},
    ]
    frame = Frame(str(png), words, ["READY TO ADVANCE", "SIM TO MIDSEASON"])
    assert border_highlight(frame, ["READY TO ADVANCE", "SIM TO MIDSEASON"]) == "READY TO ADVANCE"


def test_border_highlight_keeps_unclipped_wide_gap_outline_with_occluded_right_edge(tmp_path):
    """HIGH-1: an outlined button whose gap exceeds 2*h (~2.5*h for Windows OCR) and whose right
    border is occluded (e.g. BREAKING NEWS card) or rounded outside the side window still matches.
    """
    png = tmp_path / "hub_gameday.png"
    img = Image.new("RGB", (1920, 1080), (20, 25, 35))
    d = ImageDraw.Draw(img)
    # Top and bottom horizontal border runs for ADVANCE WEEK (gap = 81 px vs h = 32 -> 2.53*h),
    # with only the left vertical border drawn (right side occluded by another card).
    d.rectangle([1004, 834, 1320, 835], fill=(240, 240, 240))
    d.rectangle([1004, 916, 1320, 917], fill=(240, 240, 240))
    d.rectangle([1004, 834, 1006, 917], fill=(240, 240, 240))
    img.save(png)

    words = [
        {"text": "ADVANCE", "box": [1011, 859, 125, 32], "line": 0},
        {"text": "WEEK", "box": [1142, 859, 84, 32], "line": 0},
        {"text": "PLAY", "box": [1380, 859, 60, 32], "line": 0},
        {"text": "SEASON", "box": [1445, 859, 95, 32], "line": 0},
        {"text": "GAME", "box": [1545, 859, 80, 32], "line": 0},
    ]
    frame = Frame(str(png), words, ["ADVANCE WEEK PLAY SEASON GAME"])
    assert border_highlight(frame, ["WEEKLY RECAP", "ADVANCE WEEK", "PLAY SEASON GAME"]) == "ADVANCE WEEK"


@pytest.mark.skipif(
    not (PILOT_RUNS / "2026-11-10_042440_sim-season" / "steps" / "0004_HUB_GAMEDAY.json").exists(),
    reason="data/pilot_runs corpus frame absent",
)
def test_corpus_hub_gameday_1617x1321_keeps_advance_week_highlight():
    frame = _load_corpus_frame(PILOT_RUNS / "2026-11-10_042440_sim-season" / "steps" / "0004_HUB_GAMEDAY.json")
    assert frame.size == (1617, 1321)
    assert classify(frame, CAT) == "HUB_GAMEDAY"
    assert border_highlight(frame, CAT["screens"]["HUB_GAMEDAY"]["options"]) == "ADVANCE WEEK"


@pytest.mark.skipif(
    not (TUNING_SEASONS / "p5sh2" / "stop_11" / "steps" / "0027_HUB_GAMEDAY.json").exists(),
    reason="data/tuning corpus frame absent",
)
def test_corpus_hub_gameday_breaking_news_keeps_advance_week_highlight():
    frame = _load_corpus_frame(TUNING_SEASONS / "p5sh2" / "stop_11" / "steps" / "0027_HUB_GAMEDAY.json")
    assert classify(frame, CAT) == "HUB_GAMEDAY"
    assert border_highlight(frame, CAT["screens"]["HUB_GAMEDAY"]["options"]) == "ADVANCE WEEK"


@pytest.mark.parametrize("hrs_line", ["O HRS", "0 HRS", "FREE AGENT FRENZY 0 HRS REMAINING"])
def test_standalone_zero_hrs_classifies_live_event_page_ended(hrs_line):
    lines = ["LIVE EVENT", "GAMEDAY", "SALARY OVERVIEW", "DESIRED YEARS", hrs_line]
    frame = Frame(None, None, lines)
    assert frame.lines[-1] == hrs_line
    assert frame.raw_lines[-1] == hrs_line
    assert frame.has("0HRS")
    assert classify(frame, CAT) == "LIVE_EVENT_PAGE_ENDED"


@pytest.mark.parametrize("hrs_line", ["O HRS", "0 HRS", "OHRS"])
def test_empty_pool_zero_hrs_classifies_live_event_page_ended(hrs_line):
    """MED-1: empty-pool 0HRS LIVE EVENT page must classify as LIVE_EVENT_PAGE_ENDED, not HUB_WEEKLY."""
    lines = [
        "LIVE EVENT", "GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER",
        "ALL PLAYERS", "SEASON HEALTH", "No Players Available", "FREE AGENT FRENZY", hrs_line,
    ]
    frame = Frame(None, None, lines)
    assert classify(frame, CAT) == "LIVE_EVENT_PAGE_ENDED"


def test_empty_pool_live_hrs_still_classifies_live_event_frenzy():
    lines = [
        "LIVE EVENT", "GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER",
        "ALL PLAYERS", "SEASON HEALTH", "No Players Available", "FREE AGENT FRENZY", "10 HRS",
    ]
    frame = Frame(None, None, lines)
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY"


@pytest.mark.skipif(
    not (PILOT_RUNS / "2026-12-07_145520_quit" / "steps" / "0002_LIVE_EVENT_FRENZY.json").exists(),
    reason="data/pilot_runs corpus frame absent",
)
def test_corpus_empty_pool_ended_live_event_classifies_live_event_page_ended():
    frame = _load_corpus_frame(PILOT_RUNS / "2026-12-07_145520_quit" / "steps" / "0002_LIVE_EVENT_FRENZY.json")
    assert classify(frame, CAT) == "LIVE_EVENT_PAGE_ENDED"


@pytest.mark.parametrize("hrs_line", ["10 HRS", "IO HRS", "20 HRS", "40 HRS", "10HRS", "1 0 HRS", "I 0 HRS", "I O HRS", "2 0 HRS"])
def test_nonzero_hrs_never_matches_0hrs_or_live_event_page_ended(hrs_line):
    lines = [
        "LIVE EVENT", "GAMEDAY", "SALARY OVERVIEW", "DESIRED YEARS",
        "NEGOTIATE CONTRACT", hrs_line,
    ]
    frame = Frame(None, None, lines)
    assert not frame.has("0HRS")
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY"


def test_non_digit_word_before_zero_hrs_still_folds_to_0hrs():
    frame = Frame(None, None, ["TO 0 HRS"])
    assert frame.has("0HRS")


def test_cpu_ocr_word_results_and_fallback_rescale():
    fake_out = SimpleNamespace(
        txts=["READY TO ADVANCE", "WEEK 1"],
        boxes=[
            [[100, 200], [300, 200], [300, 220], [100, 220]],
            [[400, 50], [490, 50], [490, 70], [400, 70]],
        ],
        word_results=[
            [("READY", 0.99, [[100, 200], [170, 200], [170, 220], [100, 220]]),
             ("TO", 0.99, [[175, 200], [200, 200], [200, 220], [175, 220]]),
             ("ADVANCE", 0.99, [[205, 200], [300, 200], [300, 220], [205, 220]])],
            [],
        ],
    )
    lines, words = cpu_ocr.rapid_result_to_words(fake_out, sx=2.0, sy=2.0)
    assert lines == ["READY TO ADVANCE", "WEEK 1"]
    assert words[0] == {"text": "READY", "box": [200, 400, 140, 40], "line": 0}
    assert words[2] == {"text": "ADVANCE", "box": [410, 400, 190, 40], "line": 0}
    assert [w["text"] for w in words[3:]] == ["WEEK", "1"]
    assert words[3]["line"] == 1 and words[3]["box"][1] == 100


def test_cpu_ocr_splits_multiword_word_result_into_distinct_boxes():
    fake_out = SimpleNamespace(
        txts=["ADVANCE WEEK"],
        boxes=[[[100, 200], [220, 200], [220, 220], [100, 220]]],
        word_results=[[("ADVANCE WEEK", 0.99, [[100, 200], [220, 200], [220, 220], [100, 220]])]],
    )
    _, words = cpu_ocr.rapid_result_to_words(fake_out, sx=1.0, sy=1.0)
    assert [w["text"] for w in words] == ["ADVANCE", "WEEK"]
    assert words[0]["box"] != words[1]["box"]
    assert words[1]["box"][0] > words[0]["box"][0]


def _reset_engine_cache(monkeypatch):
    if hasattr(cpu_ocr, "_ENGINES"):
        monkeypatch.setattr(cpu_ocr, "_ENGINES", {})
    if hasattr(cpu_ocr, "_ENGINE"):
        monkeypatch.setattr(cpu_ocr, "_ENGINE", None)


def test_ocr_engine_does_not_mutate_env_on_import_failure(monkeypatch):
    _reset_engine_cache(monkeypatch)
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.delenv("ORT_LOGGING_LEVEL", raising=False)
    monkeypatch.setitem(sys.modules, "rapidocr", None)

    with pytest.raises(ModuleNotFoundError):
        cpu_ocr.ocr_engine()

    import os
    assert "CUDA_VISIBLE_DEVICES" not in os.environ
    assert "ORT_LOGGING_LEVEL" not in os.environ


def test_ocr_engine_cache_respects_arguments(monkeypatch):
    calls = []

    class FakeRapidOCR:
        def __init__(self, params):
            calls.append(params)

    fake_mod = SimpleNamespace(
        EngineType=SimpleNamespace(ONNXRUNTIME="ort"),
        LangRec=SimpleNamespace(EN="en"),
        ModelType=SimpleNamespace(MOBILE="mobile"),
        OCRVersion=SimpleNamespace(PPOCRV5="ppocrv5"),
        RapidOCR=FakeRapidOCR,
    )
    _reset_engine_cache(monkeypatch)
    monkeypatch.setitem(sys.modules, "rapidocr", fake_mod)
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.delenv("ORT_LOGGING_LEVEL", raising=False)

    e1 = cpu_ocr.ocr_engine()
    e2 = cpu_ocr.ocr_engine()
    e3 = cpu_ocr.ocr_engine(threads=4, limit_side_len=640)
    assert e1 is e2
    assert e3 is not e1
    assert len(calls) == 2
    assert calls[0]["EngineConfig.onnxruntime.intra_op_num_threads"] == cpu_ocr.DEFAULT_THREADS
    assert calls[0]["Det.limit_side_len"] == cpu_ocr.DEFAULT_LIMIT_SIDE_LEN
    assert calls[1]["EngineConfig.onnxruntime.intra_op_num_threads"] == 4
    assert calls[1]["Det.limit_side_len"] == 640


def test_cpu_ocr_bgr_and_image_rescale_back_to_original_coords(monkeypatch):
    seen_shapes = []

    def fake_engine(resized, use_cls=False, return_word_box=True):
        seen_shapes.append(resized.shape)
        assert use_cls is False and return_word_box is True
        return SimpleNamespace(
            txts=["ADVANCE WEEK"],
            boxes=[[[50, 100], [150, 100], [150, 120], [50, 120]]],
            word_results=[[
                ("ADVANCE", 0.99, [[50, 100], [110, 100], [110, 120], [50, 120]]),
                ("WEEK", 0.99, [[115, 100], [150, 100], [150, 120], [115, 120]]),
            ]],
        )

    monkeypatch.setattr(cpu_ocr, "ocr_engine", lambda: fake_engine)

    bgr = np.zeros((1080, 1920, 3), dtype=np.uint8)
    lines, words = cpu_ocr.ocr_bgr(bgr, max_width=960)
    assert seen_shapes == [(540, 960, 3)]
    assert lines == ["ADVANCE WEEK"]
    assert words == [
        {"text": "ADVANCE", "box": [100, 200, 120, 40], "line": 0},
        {"text": "WEEK", "box": [230, 200, 70, 40], "line": 0},
    ]

    pil_img = Image.new("RGB", (1920, 1080), (0, 0, 0))
    lines2, words2 = cpu_ocr.ocr_image(pil_img, max_width=960)
    assert seen_shapes == [(540, 960, 3), (540, 960, 3)]
    assert lines2 == lines and words2 == words


def test_win_agent_defaults_to_cpu_ocr_end_to_end(monkeypatch, tmp_path):
    """win_agent defaults to cpu_ocr with no winrt stubbed and returns identical lines/words."""
    pytest.importorskip("rapidocr")
    import importlib.util
    import types

    for name in ("win32api", "win32con", "win32gui", "win32process"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))

    img = Image.new("RGB", (640, 200), (20, 20, 20))
    d = ImageDraw.Draw(img)
    d.text((40, 60), "READY TO ADVANCE", (245, 245, 245))

    class Session:
        def grab(self, region):
            return SimpleNamespace(size=img.size, bgra=img.tobytes("raw", "BGRX"))
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False

    mss_mod = types.ModuleType("mss")
    mss_mod.mss = Session
    monkeypatch.setitem(sys.modules, "mss", mss_mod)
    monkeypatch.delenv("MU_PILOT_OCR", raising=False)

    agent_path = ROOT / "tools" / "madden_pilot" / "win_agent.py"
    spec = importlib.util.spec_from_file_location("madden_pilot_win_agent_cpu_e2e", agent_path)
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)

    monkeypatch.setattr(agent, "find_window", lambda title_re: {
        "hwnd": 7, "title": "Madden NFL 27", "pid": 1, "exe": "Madden27.exe",
        "rect": [0, 0, 640, 200], "foreground": True, "minimized": False,
        "elevated": False, "style": "0x14000000", "exstyle": "0x0",
    })
    monkeypatch.setattr(agent, "focus_window", lambda hwnd: True)
    monkeypatch.setattr(agent, "in_abort_corner", lambda: False)

    out = tmp_path / "look.png"
    saved = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--ocr"])
    memory = agent.run_command(["look", "--title", "Madden", "--out", str(out), "--no-save", "--ocr"])
    assert saved["ok"] is True and memory["ok"] is True
    assert saved["ocr_backend"] == memory["ocr_backend"] == "cpu"
    assert saved["lines"] == memory["lines"]
    assert any("READY TO ADVANCE" in line for line in saved["lines"])
    assert saved["words"] == memory["words"] and len(saved["words"]) >= 3


def test_navigate_write_step_records_ocr_backend(tmp_path):
    from tools.madden_pilot.navigate import Pilot

    class FakeDriver:
        def call(self, cmd):
            out = None
            for i, arg in enumerate(cmd):
                if arg == "--out" and i + 1 < len(cmd):
                    out = Path(cmd[i + 1])
            Image.new("RGB", (640, 360), (15, 20, 30)).save(out)
            return {
                "ok": True,
                "png": str(out),
                "size": [640, 360],
                "lines": ["READY TO ADVANCE", "JUMP AHEAD", "SIM TO MIDSEASON"],
                "words": [
                    {"text": "READY", "box": [20, 40, 60, 20], "line": 1},
                    {"text": "TO", "box": [85, 40, 25, 20], "line": 1},
                    {"text": "ADVANCE", "box": [115, 40, 80, 20], "line": 1},
                ],
                "digest": "abc",
                "hash": "0" * 16,
                "ocr_backend": "cpu",
                "timing_ms": {"capture": 1.0, "ocr": 2.0, "save": 1.0},
            }

    pilot = Pilot(CAT, tmp_path / "run", driver=FakeDriver())
    _frame, screen = pilot.look(fresh=True)
    assert screen == "ADVANCE_MENU"
    step_doc = json.loads((tmp_path / "run" / "steps" / "0001_ADVANCE_MENU.json").read_text())
    assert step_doc["ocr_backend"] == "cpu"


def test_cpu_ocr_rejoins_split_word_results_fragments():
    """Spaced display text like FRANCHISE split by RapidOCR into FR/A/N/C/HISE rejoins into one word."""
    fake_out = SimpleNamespace(
        txts=["FRANCHISE"],
        boxes=[[[90, 320], [515, 320], [515, 376], [90, 376]]],
        word_results=[[
            ("FR", 0.99, [[90, 320], [177, 320], [177, 373], [90, 373]]),
            ("A", 0.99, [[187, 320], [229, 320], [229, 373], [187, 373]]),
            ("N", 0.99, [[240, 320], [282, 320], [282, 374], [240, 374]]),
            ("C", 0.99, [[294, 321], [335, 321], [335, 374], [294, 374]]),
            ("HISE", 0.99, [[348, 321], [503, 322], [503, 375], [348, 374]]),
        ]],
    )
    lines, words = cpu_ocr.rapid_result_to_words(fake_out, sx=1.5, sy=1.5)
    assert lines == ["FRANCHISE"]
    assert len(words) == 1
    assert words[0]["text"] == "FRANCHISE"
    assert words[0]["box"][0] == 135 and words[0]["box"][2] == 619


def test_roster_list_classifies_with_conv_column_present():
    """Full roster frames carry a CONV column (read accurately by cpu_ocr); must still classify ROSTER_LIST."""
    lines = ["ROSTER", "PLAYER NAME", "NAME", "CONV", "POS", "AGE", "OVR", "VIEW PLAYER CARD", "SORT"]
    frame = Frame(None, None, lines)
    assert classify(frame, CAT) == "ROSTER_LIST"

    injury = Frame(None, None, ["ROSTER", "PLAYER NAME", "NAME", "CONV", "POS", "INJURY", "VIEW PLAYER CARD"])
    assert classify(injury, CAT) == "INJURY_LIST"


def test_player_edit_classifies_cpu_ocr_handedness_spelling():
    """Narrow-font HaNDEDNeSsS from cpu_ocr must still classify PLAYER_EDIT."""
    frame = Frame(None, None, ["PLAYER INFO", "FIRST NAME", "LAST NAME", "HaNDEDNeSsS", "COLLEGE"])
    assert classify(frame, CAT) == "PLAYER_EDIT"


def test_border_highlight_disambiguates_tab_and_panel_duplicates_and_checks_both_band_edges(tmp_path):
    """Multi-occurrence labels (MANAGE ROSTER tab vs ROSTER row; right-card STATS vs menu STATS)
    and light-fill bands whose outer edge is narrower than their text-adjacent edge still resolve."""
    png = tmp_path / "menu.png"
    img = Image.new("RGB", (1200, 800), (20, 25, 35))
    d = ImageDraw.Draw(img)
    # Selected top tab pill around MANAGE ROSTER (bright box at x=400..560, y=50..90)
    d.rectangle([400, 50, 560, 90], outline=(240, 240, 240), width=3)
    # Selected right-card STATS pill (x=950..1040, y=260..300)
    d.rectangle([950, 260, 1040, 300], outline=(240, 240, 240), width=3)
    # Selected left menu row ADJUST LINEUP with a fill whose top row is slightly narrower than the text
    d.rectangle([45, 198, 220, 210], fill=(240, 240, 240))
    d.rectangle([40, 200, 280, 220], fill=(240, 240, 240))
    d.rectangle([40, 256, 280, 272], fill=(240, 240, 240))
    img.save(png)

    words = [
        {"text": "MANAGE", "box": [408, 60, 70, 20], "line": 0},
        {"text": "ROSTER", "box": [482, 60, 70, 20], "line": 0},
        {"text": "ADJUST", "box": [50, 222, 90, 32], "line": 1},
        {"text": "LINEUP", "box": [145, 222, 95, 32], "line": 1},
        {"text": "STATS", "box": [960, 270, 70, 20], "line": 2},
        {"text": "ROSTER", "box": [50, 300, 70, 32], "line": 3},
        {"text": "CONTRACTS", "box": [50, 350, 110, 32], "line": 4},
        {"text": "DEPTH", "box": [50, 380, 60, 20], "line": 5},
        {"text": "CHART", "box": [115, 380, 60, 20], "line": 5},
        {"text": "STATS", "box": [50, 420, 70, 32], "line": 6},
    ]
    frame = Frame(str(png), words, ["MANAGE ROSTER", "ADJUST LINEUP", "STATS", "ROSTER", "CONTRACTS", "DEPTH CHART", "STATS"])
    assert border_highlight(frame, ["ADJUST LINEUP", "ROSTER", "CONTRACTS", "DEPTH CHART", "STATS"]) == "ADJUST LINEUP"


def test_pause_menu_super_sim_alias_highlights_super(tmp_path):
    """cpu_ocr reads SUPERSIM/SUPER SIM where Windows OCR truncated to SUPER; PAUSE_MENU alias maps it."""
    png = tmp_path / "pause.png"
    img = Image.new("RGB", (600, 400), (20, 25, 35))
    d = ImageDraw.Draw(img)
    d.rectangle([40, 140, 240, 180], fill=(240, 240, 240))
    img.save(png)
    words = [
        {"text": "RESUME", "box": [50, 60, 80, 24], "line": 0},
        {"text": "SUPERSIM", "box": [50, 148, 100, 24], "line": 1},
        {"text": "QUIT", "box": [50, 220, 50, 24], "line": 2},
        {"text": "GAME", "box": [105, 220, 55, 24], "line": 2},
    ]
    frame = Frame(str(png), words, ["RESUME", "SUPERSIM", "QUIT GAME"])
    spec = CAT["screens"]["PAUSE_MENU"]
    assert classify(frame, CAT) == "PAUSE_MENU"
    assert border_highlight(frame, spec["options"], aliases=spec.get("aliases")) == "SUPER"


def test_player_card_stats_and_contracts_alias_highlights_split_ccontracts(tmp_path):
    """MED-1: cpu_ocr splits STATS & CONTRACTS into STATS & + oversized CCONTRACTS; alias recovers it."""
    png = tmp_path / "player_card.png"
    img = Image.new("RGB", (400, 900), (15, 18, 28))
    d = ImageDraw.Draw(img)
    # PLAYER_CARD k=2 rail outline spanning STATS & and CCONTRACTS (y=313..408)
    d.rectangle([20, 313, 200, 408], outline=(240, 240, 240), width=3)
    img.save(png)

    words = [
        {"text": "GOALS", "box": [53, 175, 48, 22], "line": 0},
        {"text": "VIEW", "box": [53, 250, 40, 20], "line": 1},
        {"text": "IN", "box": [98, 250, 18, 20], "line": 1},
        {"text": "DEPTH", "box": [120, 250, 48, 20], "line": 1},
        {"text": "CHART", "box": [59, 285, 40, 20], "line": 2},
        {"text": "STATS", "box": [53, 360, 40, 24], "line": 3},
        {"text": "&", "box": [93, 360, 8, 24], "line": 3},
        {"text": "CCONTRACTS", "box": [44, 375, 148, 24], "line": 4},
        {"text": "EDIT", "box": [53, 800, 38, 22], "line": 5},
        {"text": "PLAYER", "box": [96, 800, 60, 22], "line": 5},
    ]
    frame = Frame(
        str(png),
        words,
        ["GOALS", "VIEW IN DEPTH", "CHART", "STATS &", "CCONTRACTS", "EDIT PLAYER"],
        size=(400, 900),
    )
    spec = CAT["screens"]["PLAYER_CARD"]
    assert border_highlight(
        frame,
        spec["options"],
        reach=spec.get("border_reach", 0.06),
        aliases=spec.get("aliases"),
    ) == "STATS & CONTRACTS"


def test_cpu_ocr_displaced_word_box_falls_back_to_line_box():
    """LOW-1: when word_results places a word's centre outside ±4 px of its line box, split the line box."""
    fake_out = SimpleNamespace(
        txts=[" CONTRACTS", "STATS & CONTRACTS"],
        boxes=[
            [[41, 373], [113, 373], [113, 397], [41, 397]],
            [[41, 420], [211, 420], [211, 444], [41, 444]],
        ],
        word_results=[
            [("CONTRACTS", 0.99, [[113, 373], [194, 373], [194, 397], [113, 397]])],
            [
                ("STATS", 0.99, [[41, 420], [91, 420], [91, 444], [41, 444]]),
                ("&", 0.99, [[96, 420], [106, 420], [106, 444], [96, 444]]),
                ("CONTRACTS", 0.99, [[230, 420], [320, 420], [320, 444], [230, 444]]),
            ],
        ],
    )
    lines, words = cpu_ocr.rapid_result_to_words(fake_out, sx=1.0, sy=1.0)
    assert lines == [" CONTRACTS", "STATS & CONTRACTS"]
    assert words[0] == {"text": "CONTRACTS", "box": [41, 373, 72, 24], "line": 0}
    assert [w["text"] for w in words[1:]] == ["STATS", "&", "CONTRACTS"]
    for w in words[1:]:
        cx = w["box"][0] + w["box"][2] / 2.0
        assert 41 - 4 <= cx <= 211 + 4
