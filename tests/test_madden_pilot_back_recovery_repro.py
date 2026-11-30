"""audit-cp's recheck repros for 1e40ed4f (M-3135, M-3137), lifted into the suite.

Each test asserts the CORRECT behaviour (JR M-3116) and failed at 1e40ed4f; all five must pass on
the fix. Source: data/audit_reports/audit-cp/back-recovery-1e40ed4/test_repro_back_recovery_1e40ed4.py.
"""
import pytest

from tools.madden_pilot import jobs, navigate
from tools.madden_pilot.screens import Frame
from tests.test_madden_pilot_back_recovery import (  # noqa: F401  (fixtures are autouse)
    Script, advance_menu, hub_week, _quiet, _no_highlight_moves)


def hub_text(text, screen="HUB_GAMEDAY"):
    f = Frame(None, [{"text": "GAMEDAY", "line": 0}, {"text": text, "line": 1}])
    f._screen = screen
    return f


def test_N1_preseason_late_sim_is_never_retried(tmp_path):
    """HIGH. read_header drops the preseason week digit ({'phase': 'PRESEASON WEEK', 'week': None}
    for weeks 1, 2 and 3), so `_same_week_read` calls PRESEASON WEEK 1 -> PRESEASON WEEK 2 "the same
    week" and presses a second FORCE ADVANCE after an advance that ran late: a double advance.
    JR M-3116: the next week -> never a second FORCE ADVANCE; a read that cannot tell -> hand back."""
    s = Script(tmp_path, [hub_text("2026: PRESEASON WEEK 1"), advance_menu(), advance_menu(), advance_menu(),
                          hub_text("2026: PRESEASON WEEK 2"), advance_menu(), advance_menu(), advance_menu(), hub_text("2026: PRESEASON WEEK 3")])
    try:
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90)
    except navigate.PilotStop:
        pass
    assert s.presses.count("space") == 1, f"second FORCE ADVANCE pressed: {s.presses}"


def test_N2_unreadable_after_week_hands_back(tmp_path):
    """MED. The Back reaches a hub whose header does not read (here HUB_GAMEDAY with no header; live:
    a dropped digit, a BYE WEEK hub, HUB_OPTIONS/HUB_ROSTER/HUB_OTHER which carry no header). The
    branch is skipped silently: no hand-back, no week_recoveries entry (JR M-3116 point 4)."""
    blank = Frame(None, [{"text": "GAMEDAY", "line": 0}])
    blank._screen = "HUB_GAMEDAY"
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(), blank])
    with pytest.raises(navigate.PilotStop):
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90)


def test_N3_unreadable_before_week_is_not_carried_on(tmp_path):
    """MED. The before-read is off whatever frame is in hand at entry; when it does not read, the
    same-week case is recorded as 'carried-on' (no retry, and a branch that was never decided)."""
    blank = Frame(None, [{"text": "GAMEDAY", "line": 0}])
    blank._screen = "HUB_GAMEDAY"
    s = Script(tmp_path, [blank, advance_menu(), advance_menu(), advance_menu(), hub_week(5)])
    try:
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90)
    except navigate.PilotStop:
        return                                  # a hand-back is the right answer
    assert all(r["branch"] != "carried-on" for r in s.pilot.week_recoveries), s.pilot.week_recoveries


def test_N4_back_that_reaches_a_non_hub_hands_back(tmp_path):
    """MED. JR M-3116: 'the Back doesn't reach a weekly hub -> hand back'. `_advance_once` waits for
    every catalogued screen but ADVANCE_MENU, so a Back landing on FRANCHISE_LANDING is returned and
    `_sim_one_week` carries on with no read, no branch and no stop. (`back_to` is never read in code.)"""
    land = Frame(None, [{"text": "FRANCHISE", "line": 0}])
    land._screen = "FRANCHISE_LANDING"
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(), land])
    with pytest.raises(navigate.PilotStop):
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90)


def test_N5_handback_receipt_keeps_the_recoveries(tmp_path):
    """MED (F7 PARTIAL). In hand-back mode (`--step`/`--resume`/`--auto`, `pilot.handback_stops`)
    the job writes handback.json through `_boot_handback`, which copies neither `back_recoveries`
    nor `week_recoveries`, and then DELETES stop.json, the only file that carried
    `back_recoveries`. JR M-3116 point 4: the Back, the week read and the branch go to result.json or
    handback.json."""
    import json
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(),
                          hub_week(5), advance_menu(), advance_menu(), advance_menu()])
    with pytest.raises(navigate.PilotStop) as e:
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90)
    payload = jobs._boot_handback(s.pilot, e.value, job="sim", mode="sim", next_text="x")
    hb = json.loads((tmp_path / "handback.json").read_text())
    assert hb.get("back_recoveries"), sorted(hb)
    assert hb.get("week_recoveries"), sorted(hb)


def test_N1b_a_changed_save_carries_on_instead_of_retrying(tmp_path):
    """M-3150: a 5 -> 5 hub read retries only when the save did not move under the flyout. Here the
    autosave changed, so the sim ran late: carry on, never a second FORCE ADVANCE."""
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(),
                          hub_week(5), hub_week(5), hub_week(5),
                          advance_menu(), advance_menu(), advance_menu()])
    stamps = [(1, 100), (2, 200)]
    screen = jobs._sim_one_week(s.pilot, poll=3.0, timeout=90,
                                fingerprint=lambda: stamps.pop(0) if stamps else (2, 200))
    assert screen == "HUB_GAMEDAY"
    assert s.presses.count("space") == 1
    assert s.pilot.week_recoveries[-1]["branch"] == "carried-on"


def test_N1c_an_unchanged_save_still_retries_once(tmp_path):
    """M-3150: the save did not move, so the same week really is a stall and the one retry runs.
    M-3157 R6: the retry also needs the hub to still read the same week after the settle looks."""
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(),
                          hub_week(5), hub_week(5), hub_week(5),
                          advance_menu(), advance_menu(), advance_menu()])
    with pytest.raises(navigate.PilotStop):
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90, fingerprint=lambda: (1, 100))
    assert s.presses.count("space") == 2
    assert s.pilot.week_recoveries[-1]["branch"] == "retried"


def test_N1d_offseason_stage_to_the_same_stage_hands_back(tmp_path):
    """M-3137 N1: FREE AGENCY -> FREE AGENCY carries no week number, so it is "can't tell" and hands
    back after the one Space."""
    s = Script(tmp_path, [hub_text("2026: FREE AGENCY"), advance_menu(), advance_menu(), advance_menu(),
                          hub_text("2026: FREE AGENCY"), advance_menu(), advance_menu(), advance_menu()])
    with pytest.raises(navigate.PilotStop):
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90)
    assert s.presses.count("space") == 1
