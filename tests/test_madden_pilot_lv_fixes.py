"""P8-12's two live findings from the 2026-11-13 audit (fixpilot-lv1-lv2), offline.

Fixtures are `audit-cp`'s own saved frames, copied verbatim from `data/pilot_runs/` (git-ignored)
into `tests/fixtures/pilot_lv/` so the tests never read a run directory at run time. Only each
JSON's `png` path is rewritten to point at the copy:

* `hub_week_band_l3b_0001.*` — `2026-11-13_audit-cp_L3b_kickoff/steps/0001_HUB_WEEKLY.*`, a look
  whose OCR reads `2026.` and `WEEK` with **no digit word** (one of the three L3 hand-backs).
* `hub_week_band_l1_0030.*` — `2026-11-13_audit-cp_L1_boot/steps/0030_HUB_WEEKLY.*`, the one look
  in six that did read `2026 WEEK 3`.
* `title_l0_0001.*` — `2026-11-13_audit-cp_L0_quit/steps/0001_UNKNOWN.*`, the title screen reading
  `OMADDEN±27` / `PRESS ANY BUTTON` / `PROFILE UNAVAILABLE`; the run recorded it as UNKNOWN and
  `quit` burned 21 looks on it with zero keys.

Both fixtures are the same week-3 save (`CAREER-TUNE-BOOTA`), and the band is pixel-identical in
the two PNGs: the digit is on screen in both — the L3b look simply lost it in OCR.
"""
import json
import re
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import header_band, jobs
from tools.madden_pilot.__main__ import ScriptedMadden
from tools.madden_pilot.navigate import Pilot
from tools.madden_pilot.screens import UNKNOWN, Frame, classify, load_catalog

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_lv"


def fixture_frame(name):
    """The saved look as a `screens.Frame`: its own words, lines, PNG and size."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    return Frame(str(FIXTURES / doc["png"]), doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


# ---------------------------------------------------------------- LV1 [MED]
def test_the_week_digit_is_read_from_the_header_band_on_both_saved_frames():
    """LV1: the lone week digit is dropped by OCR on most looks, so `--to kickoff` hands back.

    The fix reads the digit from a cropped, upscaled look at the header band of the frame's own
    PNG (right of the `WEEK` word), and `_WEEK_RE` is not widened: on the L3b look the OCR words
    hold no digit at all, and the week must still read 3 — as it does on the L1 look, where OCR
    did read it. Both frames are this save's week 3.
    """
    lost, misread = fixture_frame("hub_week_band_l3b_0001"), fixture_frame("hub_week_band_l1_0030")

    # the failed look really has no digit word for the reader to fall back on: its header line
    # carries the year and WEEK and nothing after it (a news line's "Week 2" is another week, and
    # `_WEEK_RE` never takes a week without the year beside it)
    header = next(line for line in lost.lines if line.upper().startswith("2026"))
    assert not re.search(r"20\d\d\W*WEEK\s*[0-9IL|!O]{1,2}\b", header.upper())
    assert "WEEK" in header.upper()

    assert jobs.read_header(lost) == {"year": 2026, "phase": "WEEK", "week": 3}
    assert jobs.read_header(misread) == {"year": 2026, "phase": "WEEK", "week": 3}


def test_the_header_band_never_reads_a_number_that_is_not_the_week():
    """The band read is anchored on the `WEEK` word, so it cannot take 2026, a news-line week or a
    postseason phase for the week, and an unsure glyph is no read at all."""
    # a postseason header ("2026. WILD CARD") has no bare WEEK word: nothing is read from pixels
    wildcard = Frame(str(FIXTURES / "hub_week_band_l3b_0001.png"),
                     [{"text": "2026.", "box": [229, 147, 38, 16], "line": 0},
                      {"text": "WILD", "box": [271, 147, 40, 16], "line": 0},
                      {"text": "CARD", "box": [315, 147, 40, 16], "line": 0}])
    assert header_band.read_band_header(wildcard) is None
    assert jobs.read_header(wildcard) == {"year": 2026, "phase": "WILD CARD", "week": None}

    # a WEEK word with an empty cell after it (nothing drawn where the digit would be): no read,
    # so the caller keeps its hand-back instead of inventing a week
    blank = Frame(str(FIXTURES / "hub_week_band_l3b_0001.png"),
                  [{"text": "2026.", "box": [229, 147, 38, 16], "line": 0},
                   {"text": "WEEK", "box": [1160, 950, 36, 16], "line": 0}])
    assert header_band.digits_from_band(blank.png, [229, 147, 38, 16], [1160, 950, 36, 16]) is None
    assert jobs.read_header(blank) is None


# ---------------------------------------------------------------- LV2 [LOW]
def test_quit_from_the_saved_title_frame_does_not_stop_on_unknown(tmp_path, notices, monkeypatch):
    """LV2: the title (`OMADDEN±27 / PRESS ANY BUTTON / PROFILE UNAVAILABLE`) was uncatalogued, so
    `quit` saw 21 UNKNOWN looks, pressed nothing and stopped (exit 1).

    Driven from the audit's own saved words: the title now classifies, and `quit` reports that
    nothing is loaded and presses nothing. It cannot reach the desktop by a key — the title's
    PRESS ANY BUTTON only opens the main menu, and the desktop exit (`EXIT MADDEN`'s YES) is
    never chosen — so it says so instead of stopping on an unrecognised screen.
    """
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    saved = json.loads((FIXTURES / "title_l0_0001.json").read_text())

    class SavedTitle(ScriptedMadden):
        """The audit's title frame until a key is pressed, then the catalog's own routing."""

        def call(self, cmd):
            if cmd[0] == "look" and self.screen == "TITLE_SCREEN":
                self.looks += 1
                return {"ok": True, "png": str(FIXTURES / saved["png"]), "size": [1920, 1080],
                        "words": saved["words"]}
            return super().call(cmd)

    fake = SavedTitle(CAT, start="TITLE_SCREEN", tiles=("TUNE-X",), out=lambda s: None)
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    out = jobs.quit_franchise(pilot)

    assert out["status"] == "ok", out                 # not "stopped" on UNKNOWN
    assert out["screen"] == "TITLE_SCREEN" and out["quit"] is False and out["loaded"] is False
    assert "nothing loaded" in out["why"]
    assert fake.keys == []                            # zero keys, as the audit recorded

    # the saved words classify as the title, and the run recorded TITLE_SCREEN, not UNKNOWN
    assert classify(Frame(None, saved["words"], saved["lines"]), CAT) == "TITLE_SCREEN"
    steps = sorted((tmp_path / "steps").glob("*_*.json"))
    assert steps and json.loads(steps[0].read_text())["screen"] == "TITLE_SCREEN"
    assert UNKNOWN not in {json.loads(p.read_text())["screen"] for p in steps}
