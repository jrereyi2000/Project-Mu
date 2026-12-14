"""builder-230: the main menu whose words a foreign window covers must keep being refused (M-4900/M-4901).

The fatigue probe's `sim-season` run died on `0007`, one look after EXIT MADDEN?'s NO was taken
with Space. The main menu came up with its rail reading `AUTHE` (AUTHENTIC) and `FRA` (FRANCHISE),
classify answered UNKNOWN, `unknown_signature` named `MAIN_MENU_OTHER_MODE`, and a known-unknown
with `policy: handback` ended the repeat with nothing pressed.

**That is the right answer, and this file keeps it that way** (audit-cp M-4901, 2026-12-14). The
rail is not clipped at the capture edge: a console window titled
``C:\\Users\\jrere\\AppData\\Local\\Temp\\mu-harness-b83-…\\MmcHarness.exe`` (framed "Norton
CyberCapture") sat over the middle of the menu with its left edge at x≈312 of 1920 and hid the rest
of both words.
OCR read exactly what was visible. Accepting `FRA` / `AUTHE` as prefixes would let the pilot press
arrows and Space on a menu it cannot read while another program's window is over the game, so the
reading stays refused; the cause is fixed on the other side, by the harness tests not starting that
exe while `Madden27.exe` is running (`tests/test_mmc_harness_presentation.py`).

The saved frame is copied verbatim into `tests/fixtures/pilot_lv/rail_clip_0007.*` (JSON + PNG, the
JSON's `png` path rewritten) so the tests never read a run directory. Nothing here presses a key.
"""
import json
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot.navigate import Pilot, Unknown
from tools.madden_pilot.screens import (Frame, OCR_WORD_ALIASES, UNKNOWN, classify, load_catalog,
                                        unknown_signature)

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_lv"


def fixture_doc(name="rail_clip_0007"):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def fixture_frame(name="rail_clip_0007"):
    """The saved look as a `screens.Frame`: its own words, lines, PNG and size."""
    doc = fixture_doc(name)
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


def words_frame(lines):
    words = []
    for i, line in enumerate(lines):
        for j, word in enumerate(str(line).split()):
            words.append({"text": word, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i})
    return Frame(None, words, lines, [1920, 1080])


def with_lines(*replacements):
    """The saved frame's lines with some of them swapped, so a test changes one reading only."""
    lines = list(fixture_doc()["lines"])
    for old, new in replacements:
        lines[lines.index(old)] = new
    return words_frame(lines)


class _FrameDriver:
    """Shows one frame forever and records every key. No PC, no window."""

    def __init__(self, frame):
        self.frame, self.keys = frame, []

    def call(self, cmd):
        if cmd[0] == "look":
            return {"ok": True, "words": self.frame.words, "lines": self.frame.lines,
                    "size": self.frame.size}
        if cmd[0] == "key":
            self.keys.append(cmd[cmd.index("--name") + 1])
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(seconds, 0.01)


@pytest.fixture(autouse=True)
def no_real_notice(monkeypatch):
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: True)


def make_pilot(tmp_path, driver):
    clock = _Clock()
    return Pilot(CAT, tmp_path, driver=driver, sleep=clock.sleep, clock=clock)


# ------------------------------------------------------------------ the frame is still refused

def test_the_covered_frame_is_not_a_screen():
    """Red if any reading ever accepts `FRA`/`AUTHE` as a rail word (M-4901): the menu under
    another program's window is not a screen the pilot may act on."""
    frame = fixture_frame()
    assert "FRA" in frame.lines and "AUTHE" in frame.lines
    assert frame.has("FRANCHISE") is False
    assert classify(frame, CAT) == UNKNOWN


def test_the_covered_frame_hands_back_with_no_key(tmp_path):
    """The pilot stops Unknown on the known-unknown and presses nothing at all."""
    frame = fixture_frame()
    assert unknown_signature(frame, CAT)[0] == "MAIN_MENU_OTHER_MODE"
    driver = _FrameDriver(frame)
    pilot = make_pilot(tmp_path, driver)
    with pytest.raises(Unknown):
        pilot.look()
    assert driver.keys == []


def test_the_clipped_words_are_never_folded():
    """No measured misread turns `FRA` or `AUTHE` into a rail label: the fold list holds whole
    misreads only (`RANCHISE` is measured and deliberately dropped, plan R7), and a prefix is not
    one of them."""
    assert "FRA" not in OCR_WORD_ALIASES and "AUTHE" not in OCR_WORD_ALIASES
    frame = fixture_frame()
    assert "FRANCHISE" not in frame.text and "AUTHENTIC" not in frame.text


def test_an_unambiguous_prefix_is_still_not_a_rail_word():
    """Even a longer fragment of the same label stays UNKNOWN: no length of prefix is accepted,
    because the evidence that is missing is the rest of the drawn word, not a spelling slip."""
    for fragment in ("FRA", "FRAN", "FRANCH", "FRANCHIS"):
        frame = with_lines(("FRA", fragment))
        assert classify(frame, CAT) == UNKNOWN, fragment


@pytest.mark.parametrize("old,new", [
    ("FRA", "FR"),
    ("AUTHE", "AU"),
])
def test_a_too_short_fragment_is_not_a_rail_word_either(old, new):
    frame = with_lines((old, new))
    assert classify(frame, CAT) == UNKNOWN


def test_the_same_page_with_its_rail_readable_is_the_landing():
    """The refusal is about the missing word only: the frame's own page, with FRANCHISE read whole,
    is `FRANCHISE_LANDING` as it always was, so the fixture cannot hide a second defect."""
    frame = with_lines(("FRA", "FRANCHISE"), ("AUTHE", "AUTHENTIC"))
    assert classify(frame, CAT) == "FRANCHISE_LANDING"
