"""Offline unit tests for the CPU OCR prototype, standalone 0HRS norm, and border_highlight fix."""
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from tools.madden_pilot import cpu_ocr
from tools.madden_pilot.screens import Frame, border_highlight, classify, load_catalog

CAT = load_catalog()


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


@pytest.mark.parametrize("hrs_line", ["O HRS", "0 HRS", "FREE AGENT FRENZY 0 HRS REMAINING"])
def test_standalone_zero_hrs_classifies_live_event_page_ended(hrs_line):
    lines = ["LIVE EVENT", "GAMEDAY", "SALARY OVERVIEW", "DESIRED YEARS", hrs_line]
    frame = Frame(None, None, lines)
    assert frame.lines[-1] == hrs_line
    assert frame.raw_lines[-1] == hrs_line
    assert frame.has("0HRS")
    assert classify(frame, CAT) == "LIVE_EVENT_PAGE_ENDED"


@pytest.mark.parametrize("hrs_line", ["10 HRS", "IO HRS", "20 HRS", "40 HRS", "10HRS"])
def test_nonzero_hrs_never_matches_0hrs_or_live_event_page_ended(hrs_line):
    lines = [
        "LIVE EVENT", "GAMEDAY", "SALARY OVERVIEW", "DESIRED YEARS",
        "NEGOTIATE CONTRACT", hrs_line,
    ]
    frame = Frame(None, None, lines)
    assert not frame.has("0HRS")
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY"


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
