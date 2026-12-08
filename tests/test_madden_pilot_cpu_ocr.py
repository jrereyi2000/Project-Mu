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
