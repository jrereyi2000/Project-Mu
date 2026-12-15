"""builder-237: the dim mid-transition hub header frame that stopped FATWINDOW6 at 2028 WEEK 16.

The load's own check (`_load_franchise` -> `_verify_loaded`) judged the first hub-classified look
straight away. On 2028 WEEK 16 that look was caught mid fade-in (header line max grey 123, below
`header_band.INK` 150), so `drawn_year`/`reread_*` all gave None, `read_header` left the week
unproven under R1-b, and the run stopped Stuck although the next look was bright and proved
`2028: WEEK 16`.

Fixtures copied verbatim into `tests/fixtures/pilot_lv/` (JSON `png` path rewritten):
* `hub_fade_2028_week_16_0016.{json,png}` — FATWINDOW6 `week_16/steps/0016_HUB_WEEKLY.*`, dim.
* `hub_settled_2028_week_16_0031.{json,png}` — FATWINDOW6 `week_15/steps/0031_HUB_WEEKLY.*`, bright,
  the same `2028: WEEK 16` header.

The fix adds `header_band.header_ink`/`header_dim` (the header line's own OCR boxes, not a fixed
cell) and `jobs._settle_hub_look` (bounded re-looks, pressing no key, called by `_load_franchise`).
`read_header`, `drawn_year` and every reread stay unchanged: a bright but unreadable frame still
refuses (R1-b), nothing is guessed, and a dim-forever frame stops with a clear clause.
"""
import contextlib
import io
import json
from pathlib import Path

import pytest

from tools.madden_pilot import header_band, jobs
from tools.madden_pilot.screens import Frame

FIXTURES = Path(__file__).with_name("fixtures") / "pilot_lv"
DIM = "hub_fade_2028_week_16_0016"
SETTLED = "hub_settled_2028_week_16_0031"


def fixture_frame(name):
    """The saved look as a `screens.Frame`: its own words, lines, PNG and size."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


def _verify_stop(frame, year, week, tile="TUNE-FATWINDC"):
    """The stop reason `_verify_loaded` gives for a save, or None when it accepts it."""
    from types import SimpleNamespace as NS

    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=tile,
               stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    with contextlib.redirect_stdout(io.StringIO()):
        jobs._verify_loaded(pilot, "CAREER-TUNE-FATWINDC", Path("/nonexistent"),
                            disk={"year": year, "phase": "WEEK", "week": week})
    return stopped[0] if stopped else None


class SettlePilot:
    """A fake pilot replaying a sequence of frames through `_settle_hub_look`; no key is pressed."""

    def __init__(self, frames, screen="HUB_WEEKLY"):
        self.frames = list(frames)
        self.screen = screen
        self.frame = self.frames[0]
        self.tile_verified_this_run = "TUNE-FATWINDC"
        self.looks = 0
        self.sleeps = []
        self.presses = []
        self.stopped = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def look(self):
        self.looks += 1
        if len(self.frames) > 1:
            self.frame = self.frames.pop(1)
        return self.frame, self.screen

    def press(self, *args, **kwargs):        # a re-look must never press a key
        self.presses.append((args, kwargs))
        raise AssertionError(f"_settle_hub_look pressed a key: {args} {kwargs}")

    def stop(self, msg, *args, **kwargs):
        self.stopped.append((msg, kwargs.get("safety")))


def _settle_then_verify(frames, year, week):
    pilot = SettlePilot(frames)
    jobs._settle_hub_look(pilot)
    assert pilot.presses == []
    with contextlib.redirect_stdout(io.StringIO()):
        jobs._verify_loaded(pilot, "CAREER-TUNE-FATWINDC", Path("/nonexistent"),
                            disk={"year": year, "phase": "WEEK", "week": week})
    return pilot


def test_the_dim_fixture_is_unsettled_and_reads_no_half_guess():
    """The fade frame's own values: ink 123, all pixel reads None, R1-b `week: None`."""
    frame = fixture_frame(DIM)
    assert header_band.header_ink(frame) == 123
    assert header_band.header_dim(frame) is True
    assert header_band.drawn_year(frame) is None
    assert header_band.reread_year_digits(frame) is None
    assert header_band.reread_week_digits(frame) is None
    assert header_band.reread_week_digits_measured(frame) is None
    assert jobs.read_header(frame) == {"year": 2028, "phase": "WEEK", "week": None}
    # The single-frame refusal is kept: a dim frame on its own still stops (no look is invented).
    stopped = _verify_stop(frame, 2028, 16)
    assert stopped is not None and "no readable digit" in stopped[0] and stopped[1] is True


def test_the_settled_fixture_reads_2028_week_16_and_still_stops_a_wrong_save():
    """The bright week-15 frame proves the same header and keeps every wrong-save refusal."""
    frame = fixture_frame(SETTLED)
    assert header_band.header_ink(frame) == 255
    assert header_band.header_dim(frame) is False
    assert header_band.drawn_year(frame) == 2028
    assert jobs.read_header(frame) == {"year": 2028, "phase": "WEEK", "week": 16}
    for tile in ("TUNE-FATWINDC", ""):
        assert _verify_stop(frame, 2028, 16, tile=tile) is None
        assert _verify_stop(frame, 2028, 17, tile=tile) is not None
        assert _verify_stop(frame, 2027, 16, tile=tile) is not None


def test_dim_then_bright_relooks_once_then_accepts():
    """Dim, then bright: one re-look (no key), then the settled 2028/W16 header is accepted."""
    pilot = _settle_then_verify([fixture_frame(DIM), fixture_frame(SETTLED)], 2028, 16)
    assert pilot.looks == 1
    assert pilot.hub_settle_looks == 2
    assert pilot.stopped == []
    assert jobs.read_header(pilot.frame) == {"year": 2028, "phase": "WEEK", "week": 16}


def test_dim_dim_then_bright_relooks_twice_then_accepts():
    """Dim twice, then bright: two re-looks, then 2028/16 is accepted."""
    pilot = _settle_then_verify([fixture_frame(DIM), fixture_frame(DIM), fixture_frame(SETTLED)],
                                2028, 16)
    assert pilot.looks == 2
    assert pilot.hub_settle_looks == 3
    assert pilot.stopped == []


def test_dim_forever_stops_after_the_bound_with_the_fade_in_clause():
    """Dim forever: exactly HUB_SETTLE_LOOKS re-looks, then Stuck safety=True naming the fade."""
    pilot = SettlePilot([fixture_frame(DIM)] * 10)
    jobs._settle_hub_look(pilot)
    assert pilot.looks == jobs.HUB_SETTLE_LOOKS == 4
    assert pilot.presses == []
    with contextlib.redirect_stdout(io.StringIO()):
        jobs._verify_loaded(pilot, "CAREER-TUNE-FATWINDC", Path("/nonexistent"),
                            disk={"year": 2028, "phase": "WEEK", "week": 16})
    assert pilot.stopped and pilot.stopped[0][1] is True
    reason = pilot.stopped[0][0]
    assert "no readable digit" in reason
    assert "dim" in reason and "never finished fading in" in reason
    assert "123 < 150" in reason and "over 5 looks" in reason


def test_a_bright_first_look_triggers_no_relook():
    """Already settled: zero re-looks and the save is accepted."""
    pilot = _settle_then_verify([fixture_frame(SETTLED)], 2028, 16)
    assert pilot.looks == 0
    assert pilot.stopped == []


def test_after_settling_a_wrong_save_still_stops():
    """The re-look only gives R1-b another picture; a wrong week or season still stops."""
    pilot = _settle_then_verify([fixture_frame(DIM), fixture_frame(SETTLED)], 2028, 17)
    assert pilot.looks == 1
    assert pilot.stopped and pilot.stopped[0][1] is True
    assert "2028 WEEK 16" in pilot.stopped[0][0] and "holds 2028 WEEK 17" in pilot.stopped[0][0]

    pilot = _settle_then_verify([fixture_frame(DIM), fixture_frame(SETTLED)], 2027, 16)
    assert pilot.looks == 1
    assert pilot.stopped and pilot.stopped[0][1] is True
    assert "is 2028" in pilot.stopped[0][0] and "holds 2027" in pilot.stopped[0][0]


def test_dim_then_bright_settle_accepts_but_wrong_saves_stop():
    """The real informed fake-pilot replay: settle then verify against right and wrong saves."""
    for year, week, should_stop in ((2028, 16, False), (2028, 17, True), (2027, 16, True)):
        pilot = _settle_then_verify([fixture_frame(DIM), fixture_frame(SETTLED)], year, week)
        assert pilot.looks == 1
        assert bool(pilot.stopped) is should_stop, (year, week, pilot.stopped)


def _erased_year_frame(tmp_path):
    """The settled frame with its drawn year digits blanked; the rest of the header stays bright."""
    from PIL import Image, ImageDraw

    doc = json.loads((FIXTURES / f"{SETTLED}.json").read_text())
    image = Image.open(FIXTURES / doc["png"]).convert("L")
    ImageDraw.Draw(image).rectangle((225, 143, 269, 167), fill=0)
    png = tmp_path / "erased_year.png"
    image.save(png)
    return Frame(str(png), doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


def test_a_bright_unprovable_header_gets_no_relook_and_still_refuses(tmp_path):
    """R1-b is not loosened: bright header with no readable year -> zero re-looks, no fade clause."""
    frame = _erased_year_frame(tmp_path)
    assert header_band.header_dim(frame) is False
    assert header_band.header_ink(frame) == 255
    assert jobs.read_header(frame) == {"year": 2028, "phase": "WEEK", "week": None}
    pilot = SettlePilot([frame])
    jobs._settle_hub_look(pilot)
    assert pilot.looks == 0
    with contextlib.redirect_stdout(io.StringIO()):
        jobs._verify_loaded(pilot, "CAREER-TUNE-FATWINDC", Path("/nonexistent"),
                            disk={"year": 2028, "phase": "WEEK", "week": 16})
    assert pilot.stopped and pilot.stopped[0][1] is True
    assert "no readable digit" in pilot.stopped[0][0]
    assert "never finished fading in" not in pilot.stopped[0][0]


def test_a_look_that_leaves_the_hubs_stops_the_relook():
    """The settle loop returns as soon as a look leaves the hub screens, pressing nothing."""
    pilot = SettlePilot([fixture_frame(DIM), fixture_frame(DIM)])
    pilot.screen = "FRANCHISE_LIST"
    jobs._settle_hub_look(pilot)
    assert pilot.looks == 1
    assert pilot.presses == []


def test_header_ink_is_none_without_a_picture_or_a_header_line():
    """No picture or no header line: no ink to judge (and so not dim)."""
    assert header_band.header_ink(Frame(None, [{"text": "2028:", "box": [227, 141, 40, 28], "line": 0},
                                               {"text": "WEEK", "box": [273, 141, 31, 28], "line": 0},
                                               {"text": "16", "box": [311, 141, 12, 28], "line": 0}],
                                        ["2028: WEEK 16"])) is None
    no_header = Frame(str(FIXTURES / "hub_settled_2028_week_16_0031.png"),
                      [{"text": "WEEKLY", "box": [243, 19, 65, 32], "line": 0}], ["WEEKLY HUB"])
    assert header_band.header_ink(no_header) is None
    assert header_band.header_dim(no_header) is False


def test_load_franchise_settles_a_dim_hub_look_before_verify_loaded(tmp_path, monkeypatch):
    """The real defect path: `_load_franchise` waits for the hub, gets the fade, then re-looks."""
    dim, settled = fixture_frame(DIM), fixture_frame(SETTLED)

    class LoadPilot:
        def __init__(self):
            self.frame = dim
            self.screen = "FRANCHISE_LIST"
            self.hub_ready = False
            self.loaded_franchise = None
            self.tile_verified_this_run = ""
            self.looks = 0
            self.unknown_limit = 0
            self.stopped = []

        def look(self):
            self.looks += 1
            if self.hub_ready and self.frame is dim:
                self.frame = settled
            return self.frame, self.screen

        def goto(self, *args, **kwargs):
            return self.frame, self.screen

        def confirm_on(self, *args, **kwargs):
            return True

        def sleep(self, seconds):
            return None

        def stop(self, msg, *args, **kwargs):
            self.stopped.append((msg, kwargs.get("safety")))

    pilot = LoadPilot()
    monkeypatch.setattr(jobs, "_leave_to_main_menu", lambda p: None)
    monkeypatch.setattr(jobs, "_walk_to_tile", lambda p, tile, folder: True)

    def await_load_start(p, tile, *args, **kwargs):
        p.frame = dim                      # the first hub-classified look is the fade frame
        p.screen = "HUB_WEEKLY"
        p.hub_ready = True
        return dim, "HUB_WEEKLY"

    monkeypatch.setattr(jobs, "_await_load_start", await_load_start)
    monkeypatch.setattr(jobs, "_save_header",
                        lambda path: {"year": 2028, "phase": "WEEK", "week": 16})
    with contextlib.redirect_stdout(io.StringIO()):
        jobs._load_franchise(pilot, "TUNE-FATWINDC", save="CAREER-TUNE-FATWINDC",
                             folder=tmp_path)
    assert pilot.stopped == []
    assert pilot.frame is settled
    assert jobs.read_header(pilot.frame) == {"year": 2028, "phase": "WEEK", "week": 16}
    assert pilot.looks == 2              # initial look + one bounded re-look of the dim hub
