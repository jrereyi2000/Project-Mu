"""audit-cp recheck repros for bbe60396 (M-3152). Each asserts the CORRECT behaviour (JR M-3116,
audit-cp M-3150). Copy into tests/ beside test_madden_pilot_back_recovery.py and run:
  .venv/bin/python -m pytest tests/test_repro_back_recovery_bbe6039.py -q

Frame text below is copied verbatim from real live steps of
data/pilot_runs/2026-11-10_024158_sim-season/steps/ (0156_ADVANCE_MENU = week 18,
0178_HUB_GAMEDAY = WILDCARD week, 0153_HUB_GAMEDAY = week 18).
"""
from unittest import mock

import pytest

from tools.madden_pilot import jobs, navigate
from tools.madden_pilot.screens import Frame, load_catalog
from tests.test_madden_pilot_back_recovery import (  # noqa: F401  (fixtures are autouse)
    Script, advance_menu, hub_week, _quiet, _no_highlight_moves)

ADV_MENU_WEEK18 = ['z', 'GAMEDAY', 'ATLANTA', 'WEEKLY HUB', 'MANAGEROSTER', 'COACH CENTRAL', 'Steders',
                   '153-7', 'O VR', 'LEAGUE', 'OPTIONS', 'GAMEDAY', 'WEEK 18', '4:25 PM ET',
                   'Bank of America Stadium@', 'Sunny', 'WILDCARD', 'FALCONS', '9-7', 'WEEKLY RECAP',
                   'BACK', 'DIVISION', 'OVR', 'READY TO ADVANCE', 'FORCEADVANCE', 'JUMP AHEAD',
                   'SIM TO SUPER', 'ADVANCE WEEK', 'SELECT', 'S [C] D.CANALES', 'LVL', 'CAROLINA', '6-10',
                   'PROFILEUNAVAILABLE']
HUB_GAMEDAY_WILDCARD = ['GAMEDAY', 'MANAGEROSTER', 'WILDCARD WEEK', 'COACH CENTRAL', 'LEAGUE', 'OPTIONS',
                        'e 22', 'NFC EAST', 'Philadelphia eagles"', 'Dallas Cowboys', 'NOW', 'VIEW PLAYOFF',
                        'BRACKET', 'News Center', 'SELECT CREATE SAVEPOINT', 'BACK', '6 [C] D.CANALES',
                        'LVL', 'SATURDAY', '1:00 PM ET', 'PROFILEUNAVAILABLE']


def _frame(lines, screen):
    f = Frame(None, lines=lines, words=[{"text": t, "line": i} for i, t in enumerate(lines)])
    f._screen = screen
    return f


def test_R1_read_header_calls_week18_and_wildcard_week_the_same_point():
    """The root of R2: a week-18 ADVANCE_MENU/HUB_GAMEDAY frame reads the card word 'WILDCARD', and
    the WILDCARD-week hub reads 'WILDCARD WEEK'; both are (None, 'WILDCARD', None) and
    `_week_distinct` accepts a postseason round as distinct."""
    a = jobs.read_header(_frame(ADV_MENU_WEEK18, "ADVANCE_MENU"))
    b = jobs.read_header(_frame(HUB_GAMEDAY_WILDCARD, "HUB_GAMEDAY"))
    assert not (jobs._week_distinct(a) and jobs._week_distinct(b) and jobs._same_week_read(a, b)), (a, b)


def test_R2_stepped_week18_late_sim_is_not_retried_without_a_fingerprint(tmp_path):
    """HIGH. The stepped `sim-chunk week` (step_advance.py:1404-1405) calls `_sim_one_week(pilot)` with
    no fingerprint, on an ADVANCE_MENU frame. At week 18 that frame reads WILDCARD; a late sim's Back
    lands on the WILDCARD-week hub, which also reads WILDCARD -> 'same week' -> retried on OCR alone
    -> a second FORCE ADVANCE (the wildcard round simmed). M-3150: a retry needs an unchanged save;
    no fingerprint is 'can't tell' -> hand back."""
    s = Script(tmp_path, [_frame(ADV_MENU_WEEK18, "ADVANCE_MENU"), advance_menu(), advance_menu(),
                          advance_menu(), _frame(HUB_GAMEDAY_WILDCARD, "HUB_GAMEDAY"),
                          advance_menu(), advance_menu(), advance_menu()])
    try:
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90)        # the stepped call's exact shape
    except navigate.PilotStop:
        pass
    assert s.presses.count("space") == 1, f"second FORCE ADVANCE pressed: {s.presses}"


def test_R3_no_fingerprint_never_retries_on_ocr_alone(tmp_path):
    """MED (docstring vs code). `_sim_one_week`'s docstring says 'No fingerprint ... carries on rather
    than pressing again', but with fingerprint=None a distinct same-week read retries (jobs.py:5175).
    Correct per M-3150: no save evidence -> hand back, no second Space."""
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(),
                          hub_week(5), advance_menu(), advance_menu(), advance_menu()])
    try:
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90)
    except navigate.PilotStop:
        pass
    assert s.presses.count("space") == 1, s.presses


def test_R4_an_unreadable_save_stamp_is_not_unchanged(tmp_path):
    """LOW. `_save_stamp` returns None on OSError; None == None reads as 'did not move', so a save that
    cannot be stat'ed before and after still licenses the retry. Unreadable is 'can't tell'."""
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(),
                          hub_week(5), advance_menu(), advance_menu(), advance_menu()])
    try:
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90, fingerprint=lambda: None)
    except navigate.PilotStop:
        pass
    assert s.presses.count("space") == 1, s.presses


def test_R5_back_to_pending_hands_back_on_a_non_hub(tmp_path):
    """N4 second half had no test. A Back spent on PRACTICE_TYPE sets `_back_to_pending`; the next
    recognised screen that is not a weekly hub must stop (navigate.py:847-857)."""
    cat = load_catalog()
    p = navigate.Pilot(cat, tmp_path, driver=None, sleep=lambda s: None, clock=lambda: 0.0)
    p.press = lambda *a, **k: None
    assert p.back_recover("PRACTICE_TYPE", "timeout")
    assert p._back_to_pending == "HUB_WEEKLY"
    land = Frame(None, lines=["FRANCHISE"], words=[{"text": "FRANCHISE", "line": 0}])
    with mock.patch.object(navigate, "classify", lambda frame, catalog: "FRANCHISE_LANDING"), \
            mock.patch.object(p, "_capture", lambda out_png, timing: (land, "d1")), \
            mock.patch.object(p, "_reuse_ready", lambda fresh: False), \
            mock.patch.object(p, "covered", lambda: None):
        with pytest.raises(navigate.PilotStop):
            p.look()
