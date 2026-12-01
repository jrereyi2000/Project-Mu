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
