"""builder-228: the 2026-12-14 week-band read defect (M-4878, from orchestrator-19's M-4877).

The fatigue probe's multi-week sim stopped twice on frames whose hub header plainly shows the
week. Both saved step files are copied verbatim into `tests/fixtures/pilot_lv/` (JSON + PNG, the
JSON's `png` path rewritten), so the tests never read a run directory:

* `hub_week_12_0190.*` — `data/tuning/runs/fatigue-base/iter_000/pilot_0/steps/0190_HUB_WEEKLY.*`,
  drawn `2026: WEEK 12`; OCR read `2026: WEK 12` (the second E lost), so no header path anchored
  the line and `read_header` returned the phase `"WEK"` with no week.
* `hub_week_1_draft_card_0019.*` —
  `data/tuning/runs/fatigue-base.void-weekread/iter_000/pilot_0/steps/0019_HUB_WEEKLY_DRAFT_CARD.*`,
  drawn `2026: WEEK 1`; the year cell's crop reached a vertical decoration at x≈199 that bridged
  the header line and the line below, so `year_from_band` merged the glyphs and the drawn year
  failed, leaving the header unproven.

The fix is in the read, not a guessed fallback: the drawn glyphs give the cell (the first blank
column after the drawn `K`, ending past the drawn digits), the header line's own columns give the
year's ink rows, and a frame with no drawn digit still comes back as a WEEK header with no week.
"""
import json
from pathlib import Path

import pytest

from tools.madden_pilot import header_band, jobs
from tools.madden_pilot.screens import Frame

FIXTURES = Path(__file__).with_name("fixtures") / "pilot_lv"


def fixture_frame(name):
    """The saved look as a `screens.Frame`: its own words, lines, PNG and size."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


@pytest.mark.parametrize("name,week", [
    ("hub_week_12_0190", 12),
    ("hub_week_1_draft_card_0019", 1),
])
def test_the_saved_fatigue_frames_read_their_exact_week(name, week):
    frame = fixture_frame(name)
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": week}
    assert header_band.reread_week_digits(frame) == week
    assert header_band.reread_year_digits(frame) == 2026


def test_the_three_letter_wek_anchor_reads_the_drawn_digits():
    """`WEK 12` anchors the header, and 12 comes from the drawn glyphs, never from OCR's token."""
    frame = fixture_frame("hub_week_12_0190")
    year, week, digit = header_band._anchor_words(frame)
    assert [word["text"] for word in (year, week, digit)] == ["2026:", "WEK", "12"]
    assert week.get("short")
    assert header_band.read_band_header(frame) == {"year": 2026, "phase": "WEEK", "week": 12}


def test_a_header_with_no_drawn_digit_still_refuses_a_week():
    """No digit token and no picture: a WEEK header with no week, never an invented one."""
    frame = Frame(None,
                  [{"text": "2026:", "box": [225, 141, 43, 28], "line": 0},
                   {"text": "WEEK", "box": [272, 141, 37, 28], "line": 0}],
                  ["2026: WEEK"], [1920, 1080])
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": None}
    assert header_band.read_band_header(frame) is None
    assert header_band.reread_week_digits(frame) is None


def test_a_wek_line_outside_the_header_band_is_not_read_as_a_week():
    """The `WEK` shape is only the hub header when it sits in the measured header band.

    Away from the band it keeps the parent's own read (a `WEK` phase with no week), never a
    week number: the shape can only ever prove a week on the header's own line."""
    frame = Frame(None,
                  [{"text": "2026:", "box": [225, 700, 43, 28], "line": 0},
                   {"text": "WEK", "box": [272, 700, 33, 28], "line": 0},
                   {"text": "12", "box": [309, 700, 17, 28], "line": 0}],
                  ["2026: WEK 12"], [1920, 1080])
    assert header_band._anchor_words(frame) == (None, None, None)
    assert header_band.read_band_header(frame) is None
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEK", "week": None}
