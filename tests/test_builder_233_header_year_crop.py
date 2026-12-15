"""builder-233: the 2026-12-14 header-band year-crop defect (M-4948, from orchestrator-19's M-4945).

The FATWINDOW2 A4/A7 window stopped at 2026 Week 4 because the pilot's header band could not read
the year: the CPU backend's OCR `WEEK` box is 28 px tall around 16 px glyphs, so `year_from_band`'s
`round(height * 0.35)` gap threshold was 10 px and the bright left header graphic (x145..218) ends
exactly 10 px before the first drawn year digit at x229. The strict `>` merged it into the year
cell (6 runs instead of 4) and `drawn_year` returned None, so `_verify_loaded` refused the hub.

Both saved looks are copied into `tests/fixtures/pilot_lv/` (JSON + PNG, the JSON's `png` path
rewritten):
* `week_4_header.*` — `data/tuning/seasons/FATWINDOW2/week_04/steps/0014_HUB_WEEKLY.*`,
  drawn `2026: WEEK 4` (the failed stop).
* `week_4_header_retry.*` — `data/tuning/seasons/FATWINDOW2/week_01-2/steps/0016_HUB_WEEKLY.*`,
  the resume retry with the same header.

The fix treats a gap equal to the separator threshold as a separator. A frame whose year cell or
week digit cannot be read from the pixels still leaves the header unproven and stops.
"""
import contextlib
import io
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


def _verify_stop(frame, year, week, tile="TUNE-FATWINDB"):
    """The stop reason `_verify_loaded` gives for a save, or None when it accepts it."""
    from types import SimpleNamespace as NS

    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=tile,
               stop=lambda msg, *a, **kw: stopped.append(msg))
    with contextlib.redirect_stdout(io.StringIO()):
        jobs._verify_loaded(pilot, "CAREER-TUNE-FATWINDB", Path("/nonexistent"),
                            disk={"year": year, "phase": "WEEK", "week": week})
    return stopped[0] if stopped else None


@pytest.mark.parametrize("name", ["week_4_header", "week_4_header_retry"])
def test_the_week_4_fatigue_frames_read_their_drawn_year_and_week(name):
    """M-4948: `2026: WEEK 4` reads 2026 and week 4 from the drawn pixels, not an unproven stop."""
    frame = fixture_frame(name)
    assert any("2026: WEEK 4" in line for line in frame.lines)
    _, week, _ = header_band._header_words(frame)
    assert week is not None
    assert header_band.year_from_band(frame.png, week["box"]) == 2026
    assert header_band.drawn_year(frame) == 2026
    assert header_band.reread_year_digits(frame) == 2026
    assert header_band.reread_week_digits(frame) == 4
    assert header_band.reread_week_digits_measured(frame) == 4
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": 4}


@pytest.mark.parametrize("name", ["week_4_header", "week_4_header_retry"])
def test_the_week_4_fatigue_frame_accepts_its_save_and_stops_a_wrong_one(name):
    """The window's Week 4 hub accepts 2026 WEEK 4 and still stops a wrong week or season."""
    frame = fixture_frame(name)
    for tile in ("TUNE-FATWINDB", ""):
        assert _verify_stop(frame, 2026, 4, tile=tile) is None
        assert _verify_stop(frame, 2026, 5, tile=tile) is not None
        assert _verify_stop(frame, 2027, 4, tile=tile) is not None


def _erased_frame(tmp_path, box, lines, words):
    """The real Week 4 frame with one pixel rectangle blanked, still anchored on its header."""
    from PIL import Image, ImageDraw

    image = Image.open(FIXTURES / "week_4_header.png").convert("L")
    ImageDraw.Draw(image).rectangle(box, fill=0)
    png = tmp_path / "erased.png"
    image.save(png)
    return Frame(str(png), words, lines, [1920, 1080])


def test_no_readable_year_still_leaves_the_header_unproven(tmp_path):
    """Wrong-graphic/no-year refusal: blanking the drawn year digits, leaving the graphic, refuses."""
    frame = fixture_frame("week_4_header")
    erased = _erased_frame(tmp_path, (225, 143, 269, 166), frame.raw_lines, frame.words)
    assert header_band.drawn_year(erased) is None
    assert header_band.year_from_band(erased.png,
                                      header_band._header_words(erased)[1]["box"]) is None
    assert jobs.read_header(erased) == {"year": 2026, "phase": "WEEK", "week": None}
    for tile in ("TUNE-FATWINDB", ""):
        assert _verify_stop(erased, 2026, 4, tile=tile) is not None


def test_no_readable_week_digit_still_leaves_the_header_unproven(tmp_path):
    """A bare `2026: WEEK` header with its drawn digit blanked still refuses any week save."""
    frame = fixture_frame("week_4_header")
    words = [w for w in frame.words if w.get("text") != "4" or abs(w["box"][0] - 313) > 20]
    erased = _erased_frame(tmp_path, (309, 143, 330, 166), ["2026: WEEK"], words)
    assert jobs.read_header(erased) == {"year": 2026, "phase": "WEEK", "week": None}
    assert header_band.read_band_header(erased) is None
    assert header_band.reread_week_digits(erased) is None
    for tile in ("TUNE-FATWINDB", ""):
        assert _verify_stop(erased, 2026, 4, tile=tile) is not None
