"""U4 (PILOT_SPEED_AND_UNKNOWNS_PLAN §2.5): frozen unknowns, `unknown_back`, and known-unknown policies.

Offline only: every test drives a fake driver through `Pilot(..., driver=...)`. Nothing here reaches
`win.call`, the PC or Madden (`tests/conftest.py` refuses it as well).

Three rules, and the safety one above them all: **nothing presses a key on a frame the pilot cannot
read.** A frozen UNKNOWN may take exactly one Back, and only when the *last known* screen's catalog
entry says its own Back is safe (`unknown_back`), only inside the three loops that can act on it
(`goto`, `jobs.wait_known`, `jobs.wait_menu` — `Pilot.recovering()`), and never twice for one frozen
frame. Every other look stops instead. `nearest_screens` names the closest catalog screens in the
stop's `info` for a person to read; nothing may use it to authorize a press (plan D3).
"""
import json
from pathlib import Path

import pytest

import pipeline.notify
from tools.madden_pilot import jobs, navigate
from tools.madden_pilot.navigate import Pilot, Unknown
from tools.madden_pilot.screens import Frame, load_catalog

CAT = load_catalog()
UNREADABLE = ["ZZZ UNMAPPED FRAME", "NOT A CATALOG SCREEN"]
ROSTER_LIST = ["VIEW PLAYER CARD", "PLAYER NAME", "SORT", "BACK"]
LAUNCHER = ["Handling LCUs...", "Launching game now...",
            "This window will stay open until you close the game."]
MENU_FRAGMENT = ["BACK"]


def words_of(lines):
    words = []
    for i, line in enumerate(lines):
        for j, word in enumerate(str(line).split()):
            words.append({"text": word, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i})
    return words


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += max(float(seconds), 0.0)


class FrameDriver:
    """A fake win_agent showing `lines`/`digest`, with the same look shape as the real driver.

    A full look writes its PNG and answers with OCR words; the cheap hash-first look answers with the
    digest only. `keys` records every key press, so a test can prove that an unreadable frame took
    (or did not take) a Back."""

    def __init__(self, lines, digest="d1", clock=None):
        self.lines = list(lines)
        self.digest = digest
        self.clock = clock or FakeClock()
        self.calls, self.looks, self.keys = [], [], []

    def call(self, cmd):
        self.calls.append(list(cmd))
        if cmd[0] == "look":
            cheap = "--no-save" in cmd
            self.looks.append((cheap, "--ocr" in cmd))
            out = cmd[cmd.index("--out") + 1]
            reply = {"ok": True, "digest": self.digest, "hash": "ff",
                     "timing_ms": {"capture": 5.0, "ocr": 0.0, "save": 0.0}}
            if cheap:
                return dict(reply, png=None)
            Path(out).write_bytes(b"png")
            return dict(reply, png=out, words=words_of(self.lines), lines=list(self.lines),
                        size=[2560, 1440])
        if cmd[0] == "key":
            self.keys.append(cmd[cmd.index("--name") + 1])
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}


@pytest.fixture(autouse=True)
def no_real_notice(monkeypatch):
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: True)


def make_pilot(tmp_path, driver, **kw):
    clock = FakeClock()
    driver.clock = clock
    pilot = Pilot(CAT, tmp_path, driver=driver, clock=clock,
                  sleep=lambda s: clock.advance(s), **kw)
    pilot.fake_clock = clock
    return pilot


def read_stop(tmp_path):
    return json.loads((tmp_path / "stop.json").read_text())


def freeze(pilot, driver, steps=2, seconds=20.0):
    """Two looks on a static unrecognised frame, then move the clock past the frozen timeout."""
    for _ in range(steps):
        pilot.look()
    pilot.fake_clock.t += seconds


# ------------------------------------------------------------------ the frozen rule (§2.5)
def test_a_static_unknown_with_no_signature_stops_frozen_after_15s_and_3_looks(tmp_path):
    driver = FrameDriver(UNREADABLE)
    pilot = make_pilot(tmp_path, driver)
    freeze(pilot, driver)
    with pytest.raises(Unknown) as caught:
        pilot.look()                                   # the third look: 20 s and 3 looks
    assert pilot.screen == "UNKNOWN"
    assert str(caught.value).startswith(
        "frozen unrecognised screen for 20s (no change in picture or text)")
    info = caught.value.info
    assert info["frozen"] is True
    nearest = info["nearest"]
    assert 0 < len(nearest) <= 3
    assert all(set(entry) >= {"screen", "score", "matched", "missing"} for entry in nearest)
    assert all(entry["screen"] in CAT["screens"] for entry in nearest)
    stop = read_stop(tmp_path)
    assert stop["frozen"] is True and stop["nearest"] == nearest


def test_the_frozen_rule_needs_three_looks_not_only_the_clock(tmp_path):
    """Two looks 100 s apart are not a frozen frame: the third look is what proves it static."""
    driver = FrameDriver(UNREADABLE)
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    pilot.fake_clock.t += 100.0
    pilot.look()                                       # 2 looks, 100 s: still not frozen
    assert pilot.screen == "UNKNOWN"
    with pytest.raises(Unknown):
        pilot.look()                                   # the third look freezes it


def test_a_frozen_frame_without_a_digest_is_never_called_frozen(tmp_path):
    """No digest is no proof that the pixels are unchanged, so the old budget still applies."""

    class NoDigest(FrameDriver):
        def call(self, cmd):
            reply = super().call(cmd)
            reply.pop("digest", None)
            return reply

    driver = NoDigest(UNREADABLE)
    pilot = make_pilot(tmp_path, driver)
    with pytest.raises(Unknown) as caught:
        for _ in range(60):
            pilot.fake_clock.t += 20.0
            pilot.look()
    assert not caught.value.info.get("frozen")
    assert str(caught.value).startswith("unrecognised screen for 21 looks")


def test_a_changing_unknown_keeps_the_unknown_limit(tmp_path):
    """A frame whose picture changes is not frozen: today's 20-look budget still ends it."""
    driver = FrameDriver(UNREADABLE)
    pilot = make_pilot(tmp_path, driver)
    with pytest.raises(Unknown) as caught:
        for i in range(60):
            driver.digest = f"d{i}"                    # a new picture every look
            pilot.look()
    assert str(caught.value).startswith("unrecognised screen for 21 looks")
    assert not caught.value.info.get("frozen")


# ------------------------------------------------------------------- known-unknown policies
def test_a_handback_signature_stops_on_the_first_look(tmp_path):
    driver = FrameDriver(LAUNCHER)
    pilot = make_pilot(tmp_path, driver)
    with pytest.raises(Unknown) as caught:
        pilot.look()
    assert pilot.step == 1
    assert "[LAUNCHER_CONSOLE: " in str(caught.value)
    assert caught.value.info["unknown_policy"] == "handback"
    assert read_stop(tmp_path)["unknown_policy"] == "handback"


def test_a_wait_signature_stops_after_max_s_not_after_unknown_limit(tmp_path):
    """`MENU_FRAGMENT` waits its own 30 s; the 20-look budget never ends it."""
    driver = FrameDriver(MENU_FRAGMENT)
    pilot = make_pilot(tmp_path, driver)
    with pytest.raises(Unknown) as caught:
        for second in range(1, 90):
            pilot.fake_clock.t = float(second)
            pilot.look()
    assert pilot.step > 21, pilot.step                     # well past the 20-look budget
    assert "did not clear after" in str(caught.value)
    assert "its catalogued wait is 30s" in str(caught.value)
    assert "[MENU_FRAGMENT: " in str(caught.value)
    info = caught.value.info
    assert info["unknown_policy"] == "wait" and info["unknown_waited_s"] >= 30.0
    assert not info.get("frozen"), "a wait entry never counts towards the frozen rule"


def test_a_wait_entry_that_clears_is_no_stop_at_all(tmp_path):
    driver = FrameDriver(MENU_FRAGMENT)
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    driver.lines = ["CURRENT FRANCHISES", "TUNE-SPIKE"]
    driver.digest = "d2"
    pilot.fake_clock.t += 5.0
    assert pilot.look()[1] == "FRANCHISE_LIST"


# ---------------------------------------------------------------------- unknown_back (§2.5)
def test_unknown_back_takes_exactly_one_back_inside_a_recovery_loop(tmp_path):
    """`ROSTER_LIST`'s Back is catalogued; a frozen frame after it gets one Back, then a stop."""
    driver = FrameDriver(ROSTER_LIST)
    pilot = make_pilot(tmp_path, driver)
    assert pilot.look()[1] == "ROSTER_LIST"
    driver.lines = list(UNREADABLE)                     # the screen went unrecognisable
    driver.digest = "d2"
    freeze(pilot, driver, steps=2)
    with pilot.recovering():
        pilot.look()                                    # frozen: asks for its one Back
    assert pilot.recover_back is True
    assert driver.keys == []
    assert pilot.take_back(wait=1.0) is True
    assert driver.keys == ["backspace"]                 # once, through press()
    assert pilot.recover_back is False
    with pytest.raises(Unknown) as caught:              # still frozen: no second Back
        pilot.look()
    assert driver.keys == ["backspace"]
    assert caught.value.info["frozen"] is True


def test_a_frozen_frame_outside_a_recovery_loop_never_presses(tmp_path):
    """No `recovering()`: the very same frame stops, and not one key is sent."""
    driver = FrameDriver(ROSTER_LIST)
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    driver.lines = list(UNREADABLE)
    driver.digest = "d2"
    freeze(pilot, driver, steps=2)
    with pytest.raises(Unknown) as caught:
        pilot.look()
    assert driver.keys == []
    assert pilot.recover_back is False
    assert caught.value.info["frozen"] is True


def test_a_screen_without_unknown_back_never_takes_a_back(tmp_path):
    """`FRANCHISE_LIST` has no exits at all, so a frozen frame after it stops with no key."""
    driver = FrameDriver(["CURRENT FRANCHISES", "TUNE-SPIKE", "CREATE NEW LEAGUE"])
    pilot = make_pilot(tmp_path, driver)
    assert pilot.look()[1] == "FRANCHISE_LIST"
    driver.lines = list(UNREADABLE)
    driver.digest = "d2"
    freeze(pilot, driver, steps=2)
    with pytest.raises(Unknown):
        with pilot.recovering():
            pilot.look()
    assert driver.keys == [] and pilot.recover_back is False


def test_a_frozen_frame_under_confirm_on_never_presses(tmp_path):
    """`confirm_on`'s own look runs outside `recovering()`, so it can never press on a frozen frame."""
    driver = FrameDriver(["CURRENT FRANCHISES", "TUNE-SPIKE", "CREATE NEW LEAGUE"])
    pilot = make_pilot(tmp_path, driver)
    assert pilot.look()[1] == "FRANCHISE_LIST"
    driver.lines = list(UNREADABLE)
    driver.digest = "d2"
    freeze(pilot, driver, steps=2)
    pilot.screen = None                                 # force confirm_on to re-read the frame
    with pytest.raises(Unknown) as caught:
        pilot.confirm_on("FRANCHISE_LIST", "TUNE-SPIKE")
    assert driver.keys == []
    assert caught.value.info["frozen"] is True


def test_goto_takes_the_one_back_a_frozen_frame_asked_for(tmp_path):
    """`goto` is a recovery loop: it presses the Back the frozen frame asked for, then stops."""
    driver = FrameDriver(ROSTER_LIST)
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    driver.lines = list(UNREADABLE)
    driver.digest = "d2"
    freeze(pilot, driver, steps=2)
    with pytest.raises(Unknown):
        pilot.goto("FRANCHISE_LIST", timeout=5, hop_timeout=2, poll=1.0)
    assert driver.keys == ["backspace"], driver.keys


def test_wait_known_takes_the_one_back_a_frozen_frame_asked_for(tmp_path):
    driver = FrameDriver(ROSTER_LIST)
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    driver.lines = list(UNREADABLE)
    driver.digest = "d2"
    freeze(pilot, driver, steps=2)
    with pytest.raises(Unknown):
        jobs.wait_known(pilot, ["FRANCHISE_LIST"], timeout=4, poll=1.0)
    assert driver.keys == ["backspace"], driver.keys


# --------------------------------------------------------------- the catalog's own guards
def test_every_unknown_back_screen_has_a_catalogued_back_exit_and_is_no_hub():
    marked = {name: spec for name, spec in CAT["screens"].items() if spec.get("unknown_back")}
    assert marked, "some screen must carry unknown_back"
    assert {"ROSTER_LIST", "INJURY_LIST", "PLAYER_CARD", "USER_TEAMS", "EA_MUSIC"} <= set(marked)
    for name, spec in marked.items():
        assert not name.startswith("HUB_"), name
        assert name not in ("DRAFT_HUB", "FRANCHISE_LANDING"), name
        assert name not in navigate.GAME_STATE_SCREENS, name
        backs = [target for target, steps in (spec.get("exits") or {}).items()
                 if steps and steps[0] and steps[0][0] == "back"]
        assert backs, name
        assert all(target in CAT["screens"] for target in backs), name
        assert all(not CAT["screens"][target].get("forbidden") for target in backs), name


def test_every_known_unknown_carries_a_policy_and_a_wait_has_its_own_seconds():
    unknowns = CAT["unknowns"]
    assert len(unknowns) == 14
    for name, entry in unknowns.items():
        assert entry.get("policy") in ("wait", "handback"), name
        if entry["policy"] == "wait":
            assert isinstance(entry.get("max_s"), (int, float)) and entry["max_s"] > 0, name
        else:
            assert "max_s" not in entry, name
    handbacks = {name for name, entry in unknowns.items() if entry["policy"] == "handback"}
    assert handbacks == {"LAUNCHER_CONSOLE", "DESKTOP_WINDOW", "MAIN_MENU_OTHER_MODE"}


def test_the_patching_progress_load_is_a_known_unknown_with_a_wait():
    """The frame U3's corpus guard pinned: the MADDEN load art under `FRANCHISE PATCHING`."""
    frame = Frame(None, words_of(["FAS PORTS", "OMADDENb27", "FRANCHISE PATCHING",
                                  "Patching the offline Franchise save file, please wait.."]))
    from tools.madden_pilot.screens import classify, unknown_signature
    assert classify(frame, CAT) == "UNKNOWN"
    assert unknown_signature(frame, CAT)[0] == "FRANCHISE_PATCHING_PROGRESS"
    entry = CAT["unknowns"]["FRANCHISE_PATCHING_PROGRESS"]
    assert entry["policy"] == "wait" and entry["max_s"] == 120


def test_a_caller_that_times_the_frame_itself_defers_the_catalogued_wait(tmp_path):
    """S6: `jobs.wait_menu`'s `--load-stall` names a stuck load; the catalog's wait must not preempt it."""
    driver = FrameDriver(MENU_FRAGMENT)
    pilot = make_pilot(tmp_path, driver)
    with pilot.defer_unknown_wait():
        for second in range(1, 60):
            pilot.fake_clock.t = float(second)
            pilot.look()                                # 58 s past the 30 s entry: no stop
    assert pilot.screen == "UNKNOWN"


def test_nearest_screens_appears_only_in_a_stops_info():
    """`nearest_screens` is a diagnosis (plan D3): nothing may press a key on its ranking."""
    source = Path(navigate.__file__).read_text().splitlines()
    uses = [i for i, line in enumerate(source) if "nearest_screens(" in line]
    assert len(uses) == 1, [source[i] for i in uses]
    index = uses[0]
    around = source[max(0, index - 3):index + 1]
    assert any("self.stop(" in line for line in around), around
    assert any('"nearest"' in line for line in around), around


# ------------------------------------- a confirm clears Back until a recognised look (audit-c1 M1)
ADVANCE_MENU = ["JUMP AHEAD", "READY TO ADVANCE", "FORCE ADVANCE"]


def _advance_pilot(tmp_path):
    """A pilot on `ADVANCE_MENU` (one of the ten `unknown_back` screens) with a readable border."""
    driver = FrameDriver(ADVANCE_MENU)
    pilot = make_pilot(tmp_path, driver,
                       highlight_reader=lambda frame, labels, spec: "FORCE ADVANCE")
    assert pilot.look()[1] == "ADVANCE_MENU"
    return pilot, driver


def _frozen_after_confirm(pilot, driver, digest="d2"):
    """The advance's transition: static, unrecognised frames, then one look inside `recovering()`."""
    driver.lines = list(UNREADABLE)
    driver.digest = digest
    freeze(pilot, driver, steps=2)
    with pytest.raises(Unknown) as caught:
        with pilot.recovering():
            pilot.look()
    return caught.value


def test_a_confirm_on_advance_menu_takes_no_back_on_the_frozen_frame_after_it(tmp_path):
    """M1: `confirm_on("ADVANCE_MENU", …)` then a static unrecognised frame presses **nothing**.

    Red on the parent: `_frozen_action` read `last_known` alone, so the frozen frame the advance
    leaves behind got one Back into an operation the game had already begun. Before U4 this stopped
    with no key, and that is what it does again."""
    pilot, driver = _advance_pilot(tmp_path)
    pilot.confirm_on("ADVANCE_MENU", "FORCE ADVANCE")
    assert driver.keys == ["space"]
    caught = _frozen_after_confirm(pilot, driver)
    assert driver.keys == ["space"]                    # no Back on the transition
    assert pilot.recover_back is False
    assert caught.info["frozen"] is True


def test_a_dismiss_also_takes_no_back_on_the_frozen_frame_after_it(tmp_path):
    """M1: `dismiss` is `_confirm=True` too, so it clears Back eligibility the same way."""
    pilot, driver = _advance_pilot(tmp_path)
    pilot.dismiss()
    assert driver.keys == ["space"]
    _frozen_after_confirm(pilot, driver)
    assert driver.keys == ["space"]
    assert pilot.recover_back is False


def test_a_recognised_look_restores_back_eligibility_after_a_confirm(tmp_path):
    """M1: the rule lasts until the next recognised look, and no longer.

    The frozen-look convenience every `unknown_back` screen was measured with still works when the
    frame follows a screen the pilot simply read."""
    pilot, driver = _advance_pilot(tmp_path)
    pilot.confirm_on("ADVANCE_MENU", "FORCE ADVANCE")
    _frozen_after_confirm(pilot, driver, digest="d2")
    assert driver.keys == ["space"]
    driver.lines = list(ROSTER_LIST)                   # a recognised screen: eligible again
    driver.digest = "d3"
    assert pilot.look()[1] == "ROSTER_LIST"
    driver.lines = list(UNREADABLE)
    driver.digest = "d4"
    freeze(pilot, driver, steps=2)
    with pilot.recovering():
        pilot.look()                                   # frozen: asks for its one Back again
    assert pilot.recover_back is True
    assert pilot.take_back() is True
    assert driver.keys == ["space", "backspace"]


@pytest.mark.parametrize("same_digest", [False, True], ids=["fresh-capture", "hash-first-reuse"])
def test_a_recognised_look_of_the_confirmed_screen_does_not_restore_back(tmp_path, same_digest):
    """N1 (audit-cp on `1a6517c2`): the screen the Space was pressed on is not a screen change.

    `confirm_on` waits 1.0 s and Madden often has not drawn the advance yet, so the first look after
    the Space still reads `ADVANCE_MENU` — with hash-first it is a byte-identical reuse of the very
    frame the Space was pressed on. Restoring Back there handed the advance's frozen transition the
    same Back the M1 rule exists to prevent. Red on `1a6517c2`: `keys: ['space'] recover_back: True`
    on both cases.
    """
    pilot, driver = _advance_pilot(tmp_path)
    pilot.confirm_on("ADVANCE_MENU", "FORCE ADVANCE")
    assert driver.keys == ["space"]
    if not same_digest:
        driver.digest = "d1b"                          # a fresh capture of the same screen
    with pilot.recovering():
        assert pilot.look()[1] == "ADVANCE_MENU"       # the transition has not been drawn yet
    assert pilot.recover_back is False
    driver.lines = list(UNREADABLE)
    driver.digest = "d2"                               # the advance's static transition frame
    freeze(pilot, driver, steps=2)
    with pytest.raises(Unknown) as caught:
        with pilot.recovering():
            pilot.look()
    assert driver.keys == ["space"]                    # no Back on the transition
    assert pilot.recover_back is False
    assert caught.value.info["frozen"] is True


# --------------------------------------------- the unknown budget is wall time (audit-c1 L2)
def test_a_patience_budget_is_spent_in_seconds_not_looks(tmp_path):
    """L2: an animated unknown keeps its whole patience timeout.

    Red on the parent: `patience` converted seconds to a look count, and an animated frame's `idle`
    returns as soon as the picture changes, so 60 s was spent in about 31 s of looks."""
    driver = FrameDriver(UNREADABLE)
    pilot = make_pilot(tmp_path, driver)
    with jobs.patience(pilot, 60, 1.0):
        for i in range(100):                       # 100 looks in 50 s: inside the 60 s budget
            driver.digest = f"d{i % 7 + 1}"        # the picture changes, so it is never frozen
            pilot.fake_clock.t += 0.5
            pilot.look()
        assert pilot.screen == "UNKNOWN"
        driver.digest = "final"
        pilot.fake_clock.t += 11.0                 # 60.5 s of looks: the budget is spent
        with pytest.raises(Unknown) as caught:
            pilot.look()
        assert str(caught.value) == "unrecognised screen for 60s"


