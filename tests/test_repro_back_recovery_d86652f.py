"""audit-cp recheck of d86652fa (M-3165). Copy into tests/ to run. Both are expected to FAIL at d86652fa."""
import json
from pathlib import Path

import pytest

from tools.madden_pilot import jobs, navigate
from tools.madden_pilot.screens import Frame
from tests.test_madden_pilot_back_recovery import (  # noqa: F401  (fixtures are autouse)
    Script, advance_menu, hub_week, _quiet, _no_highlight_moves)

LIVE = Path("/home/jrereyi/Project-Mu/data/pilot_runs/2026-11-10_042440_sim-season/steps/0003_HUB_GAMEDAY.json")


def test_N1_a_news_ticker_week_is_not_a_week_line():
    """The real WILDCARD-week GAMEDAY hub carries the ticker "Week 18 Top Performer: ..." — a
    sentence, not a year-less `WEEK n` line. It must still read WILDCARD (it did at the parent)."""
    frame = Frame(None, [{"text": "GAMEDAY", "line": 0}, {"text": "WILDCARD", "line": 1},
                         {"text": "Week 18 Top Performer: Rams LEDG Byron Young:", "line": 2}])
    assert jobs.read_header(frame) == {"year": None, "phase": "WILDCARD", "week": None}


@pytest.mark.skipif(not LIVE.is_file(), reason="live corpus absent")
def test_N1_live_wildcard_week_hub_still_reads_wildcard():
    d = json.loads(LIVE.read_text())
    frame = Frame(None, d["words"])
    assert jobs.read_header(frame) == {"year": None, "phase": "WILDCARD", "week": None}


def test_N2_a_save_that_stops_reading_during_the_settle_hands_back(tmp_path):
    """The docstring and M-3165 say a save that stops reading during the settle hands back; a
    `_save_stamp` None (OSError) compares unequal and is taken as "moved" -> carried on."""
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(),
                          hub_week(5), hub_week(5), hub_week(5)])
    stamps = [(1, 100)]
    with pytest.raises(navigate.PilotStop):
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90,
                           fingerprint=lambda: stamps.pop(0) if stamps else None)
    assert s.presses.count("space") == 1
