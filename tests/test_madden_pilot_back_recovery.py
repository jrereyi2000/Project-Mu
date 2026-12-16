"""A screen that will not clear gets one Back before the hand-back (M-3112, M-3115, M-3116).

JR 2026-11-30: "for both gaps the back button can be hit to get to a known screen". The two PC-2
failures were one shape — `ADVANCE_MENU`'s FORCE ADVANCE flyout staying up under the press, and
`PRACTICE_TYPE` (a known-unknown with `policy: wait`) timing out. The rule lives on the Pilot
(`_back_recovery_allowed` / `back_recover`: one per screen per run, at most two a run, an opt-out,
and the confirm block), and the live paths that use it are `jobs.wait_known` (where the FORCE
ADVANCE stop came from) and `_sim_one_week` (JR's read-the-week-then-retry-once branch).

No PC, no database.
"""
import json
from pathlib import Path
from unittest import mock

import pytest

import pipeline.notify
from tools.madden_pilot import jobs, navigate
from tools.madden_pilot.screens import UNKNOWN, Frame, load_catalog

CAT = load_catalog()


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: True)


def hub_week(n):
    """A GAMEDAY frame carrying its own `2026. WEEK n` header."""
    f = Frame(None, [{"text": "GAMEDAY", "line": 0}, {"text": f"2026. WEEK {n}", "line": 1}])
    f._screen = "HUB_GAMEDAY"
    return f


def advance_menu():
    f = Frame(None, [{"text": "FORCE ADVANCE", "line": 0},
                     {"text": "READY TO ADVANCE", "line": 1}])
    f._screen = "ADVANCE_MENU"
    return f


def practice_type():
    f = Frame(None, [{"text": "PRACTICE TYPE", "line": 0}, {"text": "NORMAL", "line": 1}])
    f._screen = UNKNOWN
    return f


def _pair(item):
    """A script entry: a `(frame, screen)` pair, or a frame carrying its own `_screen`."""
    if isinstance(item, tuple):
        return item
    return item, getattr(item, "_screen", UNKNOWN)


class Script:
    """A Pilot carrying the real Back rule, with its reads and presses scripted.

    The class's own `_back_recovery_allowed`, `back_recover` and `stop` are kept (that is what is
    under test); `look`, `press`, `goto`, `highlight`, `confirm_on` and `highlighted` are the
    scripted game. `look` pops one `(frame, screen)` per call and the last one repeats.
    """

    def __init__(self, tmp_path, frames, catalog=CAT, step=100.0):
        p = navigate.Pilot.__new__(navigate.Pilot)
        p.catalog = catalog
        p.screens = catalog["screens"]
        p.keys = catalog.get("keys", {})
        p.back_recoveries = []
        p._back_recovered = set()
        p.run_dir = tmp_path
        p.step = 0
        p.last_png = None
        p.loaded_franchise = None
        p.machine = "test"
        p.last_known = "HUB_GAMEDAY"
        p._back_cleared = False
        p._back_cleared_on = None
        p._policy_name = p._policy_since = None
        p._defer_wait = False
        p.unknown_run = 0
        p.unknown_limit = 20
        p.unknown_budget_s = None
        p.unknown_budget_since = None
        p._frozen_key = p._frozen_since = None
        p._frozen_looks = 0
        p._frozen_back_tried = False
        p._recovering = 0
        p.recovery_ok = False
        p.recover_back = False
        p.now = 0.0
        p.presses = []
        p.queue = [_pair(item) for item in frames]
        p.frame, p.screen = p.queue.pop(0)

        def look(fresh=False):
            if p.queue:
                p.frame, p.screen = p.queue.pop(0) if len(p.queue) > 1 else p.queue[0]
            p.now += step
            return p.frame, p.screen

        p.look = look
        p.clock = lambda: p.now
        p.idle = lambda poll=1.0: setattr(p, "now", p.now + float(poll))
        p.sleep = p.idle
        p.press = lambda key, hold=None, wait=0.6, times=1, _confirm=False: p.presses.append(key)
        # `goto` takes the advance's landing guard (M-3297 LOW-8); the script is the walk here.
        p.goto = lambda screen, **kw: look()
        p.highlight = lambda label, limit=12: True
        p.confirm_on = lambda screen, label, wait=0.6, continue_for=None: p.presses.append("space")
        p.highlighted = lambda labels=None, frame=None, screen=None: "FORCE ADVANCE"
        self.pilot = p

    def __getattr__(self, name):
        return getattr(self.pilot, name)


@pytest.fixture(autouse=True)
def _no_highlight_moves(monkeypatch):
    """The advance's FORCE ADVANCE pin is settled by the script; it is not what these tests are."""
    monkeypatch.setattr(jobs, "_move_highlight", lambda *a, **k: True)


# ---------------------------------------------------------------- the rule itself
def test_one_back_per_screen(tmp_path):
    """M-3112 F3: the same screen never takes a second Back, whatever the run's budget."""
    p = Script(tmp_path, [hub_week(5)]).pilot
    assert p._back_recovery_allowed("ADVANCE_MENU", "first")
    assert not p._back_recovery_allowed("ADVANCE_MENU", "second")
    assert [r["from"] for r in p.back_recoveries] == ["ADVANCE_MENU"]


def test_the_run_takes_at_most_two_backs(tmp_path):
    """M-3112: the run-wide budget still holds across different screens."""
    p = Script(tmp_path, [hub_week(5)]).pilot
    assert p._back_recovery_allowed("ADVANCE_MENU", "first")
    assert p._back_recovery_allowed("PRACTICE_TYPE", "second")
    assert not p._back_recovery_allowed("SOME_OTHER", "third")


def test_a_screen_can_opt_out(tmp_path):
    """M-3112 F4: `no_back_recovery` on a real screen lives under `catalog["screens"]`."""
    cat = json.loads(json.dumps(CAT))
    cat["screens"]["ADVANCE_MENU"]["no_back_recovery"] = True
    p = Script(tmp_path, [hub_week(5)], catalog=cat).pilot
    assert not p._back_recovery_allowed("ADVANCE_MENU", "opted out")


def test_a_post_confirm_frame_gets_no_back(tmp_path):
    """M-3112 F5: an unknown's Back is refused while a confirming Space's block is up."""
    p = Script(tmp_path, [hub_week(5)]).pilot
    p._back_cleared, p._back_cleared_on = True, "ADVANCE_MENU"
    assert not p._back_recovery_allowed("PRACTICE_TYPE", "post-confirm")


def test_advance_menu_is_the_named_exception(tmp_path):
    """JR M-3116 "choose option (b)": one Back after the FORCE ADVANCE Space is allowed, and only
    there — the screen is named, so its Back does not need the confirm block cleared."""
    p = Script(tmp_path, [hub_week(5)]).pilot
    p._back_cleared, p._back_cleared_on = True, "ADVANCE_MENU"
    assert p._back_recovery_allowed("ADVANCE_MENU", "stuck flyout")


def test_the_recoveries_survive_a_stepped_call(tmp_path):
    """M-3112 F8: a fresh Pilot per `step-do` restores the spent recoveries."""
    p = navigate.Pilot(CAT, tmp_path, driver=None, sleep=lambda s: None, clock=lambda: 0.0,
                       initial_back_recovered=["ADVANCE_MENU"],
                       initial_back_recoveries=[{"from": "ADVANCE_MENU", "why": "x", "at": 1.0}])
    assert not p._back_recovery_allowed("ADVANCE_MENU", "again")
    assert len(p.back_recoveries) == 1


# ---------------------------------------------------------------- wait_known (gap 1's live path)
def test_the_force_advance_wait_spends_one_back_and_returns_the_hub(tmp_path):
    """M-3112 F1: the live stop is `jobs.wait_known`, not `Pilot.wait_for`. At its timeout the one
    Back is pressed and the hub it reached is returned as the wait's answer."""
    s = Script(tmp_path, [advance_menu(), advance_menu(), hub_week(6)])
    frame, screen = jobs.wait_known(s.pilot, ["HUB_WEEKLY", "HUB_GAMEDAY"], 90, 3.0,
                                    what="the end of FORCE ADVANCE")
    assert screen == "HUB_GAMEDAY"
    assert s.presses.count("back") == 1
    assert s.back_recoveries[0]["from"] == "ADVANCE_MENU"


def test_a_back_that_reaches_nothing_known_still_hands_back(tmp_path):
    """A Back that lands somewhere the wait was not looking stops, naming both screens."""
    s = Script(tmp_path, [advance_menu(), advance_menu(), hub_week(6)])
    with pytest.raises(navigate.Stuck) as e:
        jobs.wait_known(s.pilot, ["HUB_WEEKLY"], 90, 3.0, what="the end of FORCE ADVANCE")
    assert s.presses.count("back") == 1
    assert "one Back from ADVANCE_MENU reached HUB_GAMEDAY" in str(e.value)


def test_the_stop_receipt_names_the_back(tmp_path):
    """M-3112 F7: a stop that leaned on a Back says so on `stop.json`."""
    s = Script(tmp_path, [advance_menu(), advance_menu(), hub_week(6)])
    with pytest.raises(navigate.Stuck):
        jobs.wait_known(s.pilot, ["HUB_WEEKLY"], 90, 3.0, what="the end of FORCE ADVANCE")
    stop = json.loads((tmp_path / "stop.json").read_text())
    assert stop["back_recoveries"][0]["from"] == "ADVANCE_MENU"


# ---------------------------------------------------------------- _sim_one_week (JR's branch)
def test_the_same_week_is_retried_exactly_once(tmp_path):
    """JR M-3116: the hub shows the same week, so the advance did not run — re-open ADVANCE WEEK,
    re-pin FORCE ADVANCE, Space, once. The second stall hands back (the screen already spent its
    Back), so the run takes one Back and one retry, never a loop.

    M-3150/M-3157: the retry needs the save's own evidence (unchanged before and after) and a
    settled re-read of the hub, so the stall is scripted with a stable stamp and enough hub frames
    for the settle looks."""
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(),
                          hub_week(5), hub_week(5), hub_week(5),
                          advance_menu(), advance_menu(), advance_menu()])
    with pytest.raises(navigate.Stuck):
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90, fingerprint=lambda: (1, 100))
    assert s.presses.count("back") == 1
    assert s.presses.count("space") == 2                 # the first attempt and the one retry
    assert s.week_recoveries == [{"before": {"year": 2026, "phase": "WEEK", "week": 5},
                                  "after": {"year": 2026, "phase": "WEEK", "week": 5},
                                  "branch": "retried"}]


def test_the_next_week_carries_on_without_a_second_advance(tmp_path):
    """JR M-3116: the hub shows the next week, so the advance ran late — carry on, and never press
    a second FORCE ADVANCE."""
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(), hub_week(6)])
    screen = jobs._sim_one_week(s.pilot, poll=3.0, timeout=90)
    assert screen == "HUB_GAMEDAY"
    assert s.presses.count("back") == 1
    assert s.presses.count("space") == 1
    assert s.week_recoveries[0]["branch"] == "carried-on"


def test_a_normal_advance_takes_no_back_and_records_nothing(tmp_path):
    """No stall, no recovery: the ordinary week is untouched."""
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), hub_week(6)])
    assert jobs._sim_one_week(s.pilot, poll=3.0, timeout=90) == "HUB_GAMEDAY"
    assert "back" not in s.presses
    assert getattr(s.pilot, "week_recoveries", []) == []


# ---------------------------------------------------------------- PRACTICE_TYPE (gap 2)
def test_practice_type_spends_exactly_one_back(tmp_path):
    """M-3112 F2: the timeout spends one Back, and the press is not followed by a nested look, so
    the second Back cannot follow at once."""
    frames = [practice_type()] * 12
    p = Script(tmp_path, frames, step=5.0).pilot

    def look(fresh=False):
        p.now += 5.0
        p.frame, p.screen = practice_type(), UNKNOWN
        p._unknown_look(p.frame, None, p.now)
        return p.frame, p.screen

    p.look = look
    with pytest.raises(navigate.Unknown):
        for _ in range(20):            # 100 s: the 30 s wait times out, then hands back
            p.look()
    assert p.presses.count("back") == 1
    assert p.back_recoveries[0]["from"] == "PRACTICE_TYPE"


def test_practice_type_waits_without_a_back_after_a_confirm(tmp_path):
    """M-3112 F5: the same frame right after a confirming Space takes no Back."""
    p = Script(tmp_path, [practice_type()], step=5.0).pilot
    p._back_cleared, p._back_cleared_on = True, "ADVANCE_MENU"

    def look(fresh=False):
        p.now += 5.0
        p.frame, p.screen = practice_type(), UNKNOWN
        p._unknown_look(p.frame, None, p.now)
        return p.frame, p.screen

    p.look = look
    with pytest.raises(navigate.Unknown):
        for _ in range(20):
            p.look()
    assert "back" not in p.presses


def test_a_bare_round_word_beside_a_week_line_is_not_the_round(tmp_path):
    """M-3157 (c), R2's root: the live week-18 hub's news card says "WILDCARD" beside its own
    "WEEK 18", and reading that as the postseason round made a week-18 late sim look like the
    WILDCARD-week hub. Only `<ROUND> WEEK` — the header line's own shape — names the round there."""
    card = Frame(None, [{"text": "GAMEDAY", "line": 0}, {"text": "WEEK 18", "line": 1},
                        {"text": "WILDCARD", "line": 2}])
    card._screen = "HUB_GAMEDAY"
    assert jobs.read_header(card) is None
    hub = Frame(None, [{"text": "GAMEDAY", "line": 0}, {"text": "WILDCARD WEEK", "line": 1}])
    hub._screen = "HUB_GAMEDAY"
    assert jobs.read_header(hub) == {"year": None, "phase": "WILDCARD", "week": None}


def test_a_hub_that_repaints_during_the_settle_carries_on(tmp_path):
    """M-3157 R6: the one post-Back look can catch a hub mid-repaint. The settle re-reads it, and a
    different week is the advance that ran late — carry on, never a second FORCE ADVANCE."""
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(),
                          hub_week(5), hub_week(6)])
    screen = jobs._sim_one_week(s.pilot, poll=3.0, timeout=90, fingerprint=lambda: (1, 100))
    assert screen == "HUB_GAMEDAY"
    assert s.presses.count("space") == 1
    assert s.pilot.week_recoveries[-1]["branch"] == "carried-on"


def test_a_hub_that_stops_reading_during_the_settle_hands_back(tmp_path):
    """M-3157 R6 with M-3150's rule: a settle look that cannot read the hub is "can't tell", so the
    advance hands back rather than press a second FORCE ADVANCE."""
    blank = Frame(None, [{"text": "GAMEDAY", "line": 0}])
    blank._screen = "HUB_GAMEDAY"
    s = Script(tmp_path, [hub_week(5), advance_menu(), advance_menu(), advance_menu(),
                          hub_week(5), blank])
    with pytest.raises(navigate.PilotStop):
        jobs._sim_one_week(s.pilot, poll=3.0, timeout=90, fingerprint=lambda: (1, 100))
    assert s.presses.count("space") == 1


# ---------------------------------------------------------------- the receipt
def test_the_job_receipt_carries_the_recoveries(tmp_path):
    """M-3112 F7: `result.json` says which Backs were spent and which week branch was taken."""
    @jobs.job("back-recovery-test")
    def _job(pilot, progress):
        pilot.back_recoveries = [{"from": "ADVANCE_MENU", "why": "stuck", "at": 1.0}]
        pilot.week_recoveries = [{"before": {"year": 2026, "phase": "WEEK", "week": 5},
                                  "after": {"year": 2026, "phase": "WEEK", "week": 5},
                                  "branch": "retried"}]
        return {"status": "ok"}

    s = Script(tmp_path, [hub_week(5)])
    s.pilot.dry_run = True
    result = _job(s.pilot)
    on_disk = json.loads((tmp_path / "result.json").read_text())
    for receipt in (result, on_disk):
        assert receipt["back_recoveries"][0]["from"] == "ADVANCE_MENU"
        assert receipt["week_recoveries"][0]["branch"] == "retried"


# ------------------------------------------- audit-cp recheck repros for 1e40ed4f (M-3135, M-3137)
# Each test asserts the CORRECT behaviour (JR M-3116) and failed at 1e40ed4f; all must pass on the
# fix. Lifted from audit-cp's standalone 1e40ed4f recheck repro script.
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


# ------------------------------------------- audit-cp recheck repros for bbe60396 (M-3152)
# Each asserts the CORRECT behaviour (JR M-3116, audit-cp M-3150). Frame text below is copied
# verbatim from real live steps of data/pilot_runs/2026-11-10_024158_sim-season/steps/
# (0156_ADVANCE_MENU = week 18, 0178_HUB_GAMEDAY = WILDCARD week, 0153_HUB_GAMEDAY = week 18).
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


# ------------------------------------------- permanent audit-cp regression set for d86652fa (M-3165)
# Run in tests/ and expected to PASS.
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
