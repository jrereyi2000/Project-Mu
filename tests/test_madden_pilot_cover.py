"""A covering foreign window is not `MADDEN_LOAD_ART` (M-1905 FINDING 1, builder-46).

`look` grabs Madden's client rect with mss, so a window drawn over the game supplies the pixels.
On 2026-11-17 four launches handed back `UNKNOWN [MADDEN_LOAD_ART]` while EA's own full-screen
`EA Splash Screen` covered the game: the splash's MADDEN 27 promo art reads exactly the words the
load-art signature matches, and behind it the game sat at PRESS ANY BUTTON
(`data/pilot_runs/tier-t-unblock-frames/REPORT.md` FINDING 1, frames 01/03/09).

The rule these tests pin: while a frame is read, the Madden client window is compared with the
other top-level windows; a foreign window over more than `COVER_MIN_FRACTION` of it is named (with
what to do), the frame is recorded as `COVERED`, and it is never classified as a catalogued screen
or read as load art. No PC: every window list here is a fake.
"""
import json

import pytest

import pipeline.notify
from tools.madden_pilot import jobs
from tools.madden_pilot.__main__ import ScriptedMadden
from tools.madden_pilot.navigate import (
    COVER_MIN_FRACTION, Pilot, Stuck, covering_window, rect_covered,
)
from tools.madden_pilot.screens import load_catalog

CAT = load_catalog()
GAME = {"title": "Madden NFL 27", "pid": 42, "exe": "Madden27.exe", "minimized": False,
        "rect": [0, 0, 2560, 1440]}
SPLASH = {"title": "EA Splash Screen", "pid": 7, "exe": "EALaunchHelper.exe", "minimized": False,
          "rect": [0, 0, 2560, 1440]}


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


class CoveringMadden(ScriptedMadden):
    """The scripted fake with a window list of its own, so a cover can be rehearsed exactly."""

    def __init__(self, *args, windows=None, **kw):
        self.window_list = list(windows or [GAME])
        self.window_calls = 0
        super().__init__(*args, **kw)

    def call(self, cmd):
        if cmd[0] == "windows":
            self.window_calls += 1
            return {"ok": True, "windows": self.window_list}
        return super().call(cmd)


def fake_madden(start="HUB_WEEKLY", windows=None, tiles=("ALLUSER", "TUNE-X")):
    return CoveringMadden(CAT, start=start, windows=windows, tiles=tiles, out=lambda s: None)


def make_pilot(tmp_path, fake, **kw):
    return Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight, **kw)


# ------------------------------------------------------------------ the geometry, on its own
def test_rect_covered_is_the_fraction_of_the_game_the_window_covers():
    assert rect_covered([0, 0, 100, 100], [0, 0, 100, 100]) == 1.0
    assert rect_covered([0, 0, 100, 100], [0, 0, 50, 100]) == 0.5
    assert rect_covered([0, 0, 100, 100], [0, 0, 30, 100]) == pytest.approx(0.3)
    assert rect_covered([0, 0, 100, 100], [100, 100, 50, 50]) == 0.0     # touching, not covering
    assert rect_covered([0, 0, 0, 0], [0, 0, 100, 100]) == 0.0           # a degenerate window
    assert rect_covered(None, [0, 0, 100, 100]) == 0.0                   # no rect, no claim


def test_covering_window_names_the_window_drawn_over_the_game():
    cover = covering_window([SPLASH, GAME])
    assert cover is not None
    assert cover["title"] == "EA Splash Screen" and cover["exe"] == "EALaunchHelper.exe"
    assert cover["fraction"] == 1.0 and cover["game_rect"] == GAME["rect"]


def test_covering_window_ignores_a_window_behind_the_game_or_a_small_one():
    # EnumWindows order is topmost first: a window AFTER the game is behind it and covers nothing.
    assert covering_window([GAME, SPLASH]) is None
    # a notification strip over the bottom 20% is under the threshold, and the picture is Madden's
    assert covering_window([{**SPLASH, "title": "Notification", "rect": [0, 1152, 2560, 288]},
                            GAME]) is None
    # a partly-covered frame above the threshold is still named: it is not Madden's picture
    half = {**SPLASH, "rect": [0, 0, 1280, 1440]}
    assert covering_window([half, GAME])["fraction"] == 0.5
    assert COVER_MIN_FRACTION == 0.5


def test_covering_window_skips_the_games_own_window_and_answers_none_without_a_game():
    own = {**SPLASH, "title": "Madden NFL 27 (loading)", "pid": GAME["pid"]}
    assert covering_window([own, GAME]) is None
    assert covering_window([SPLASH]) is None                 # no game window to compare against
    assert covering_window([]) is None and covering_window(None) is None


# ------------------------------------------------------------------ through one look
def test_an_uncovered_frame_is_read_as_the_screen_it_is(tmp_path):
    fake = fake_madden("HUB_WEEKLY")
    pilot = make_pilot(tmp_path, fake)
    frame, screen = pilot.look()
    assert screen == "HUB_WEEKLY" and fake.keys == []


def test_a_covering_window_stops_the_look_and_names_it(tmp_path, notices):
    fake = fake_madden("HUB_WEEKLY", windows=[SPLASH, GAME])
    pilot = make_pilot(tmp_path, fake)
    with pytest.raises(Stuck) as raised:
        pilot.look()
    reason = raised.value.reason
    assert "EA Splash Screen" in reason and "EALaunchHelper.exe" in reason
    assert "covers 100% of Madden's client area" in reason
    assert "pressed nothing" in reason
    stop = json.loads((tmp_path / "stop.json").read_text())
    assert stop["cover"]["title"] == "EA Splash Screen"
    assert stop["cover"]["fraction"] == 1.0
    assert "close EA Splash Screen" in stop["cover"]["next"]
    assert fake.keys == []                                   # nothing is pressed on a cover
    # the frame is kept, as its own record: never as the hub it accidentally resembles
    step = json.loads((tmp_path / "steps" / "0001_COVERED.json").read_text())
    assert step["screen"] == "COVERED" and step["cover"]["title"] == "EA Splash Screen"
    assert step["lines"], "the discarded frame's OCR still travels with it"
    assert not list((tmp_path / "steps").glob("*_HUB_WEEKLY.json"))


def test_a_covered_load_frame_is_never_called_madden_load_art(tmp_path, notices):
    """The measured false hand-back: the splash's promo art reads MADDEN/SPORTS like load art."""
    fake = fake_madden("MADDEN 27", windows=[SPLASH, GAME])   # the fake's words match the signature
    pilot = make_pilot(tmp_path, fake)
    with pytest.raises(Stuck) as raised:
        pilot.look()
    assert "MADDEN_LOAD_ART" not in raised.value.reason
    stop = json.loads((tmp_path / "stop.json").read_text())
    assert "unknown_signature" not in stop and "unknown_reason" not in stop
    assert stop["cover"]["title"] == "EA Splash Screen"
    assert pilot.last_known is None                          # a cover never becomes the last screen


def test_the_probe_costs_one_extra_read_only_when_a_frame_needs_it(tmp_path):
    fake = fake_madden("HUB_WEEKLY")
    pilot = make_pilot(tmp_path, fake)
    pilot.look()
    assert fake.window_calls == 1                            # the first look: no screen before it
    pilot.look()
    assert fake.window_calls == 1                            # a steady recognised screen: no probe
    assert pilot.screen == "HUB_WEEKLY"


# ------------------------------------------------------------------ through the jobs
def test_boot_game_hands_back_naming_the_covering_window(tmp_path, notices):
    fake = fake_madden("LOADING", windows=[SPLASH, GAME])
    out = jobs.boot_game(make_pilot(tmp_path, fake), save="CAREER-TUNE-X", watcher=lambda: False,
                         folder=tmp_path / "none", run=lambda argv: None, madden_running=lambda: False,
                         manager_running=lambda: False, launch_timeout=600, timeout=30)
    assert out["status"] == "handback" and out["kind"] == "Stuck", out
    assert out["cover"]["title"] == "EA Splash Screen"
    assert "close EA Splash Screen" in out["next"]
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["cover"]["exe"] == "EALaunchHelper.exe"
    assert not (tmp_path / "stop.json").exists()             # a hand-back, not a hard stop
    assert fake.keys == []


# ------------------------------------------- click-through overlays are not covers (A2 F3)
# Measured on PC-1 (`cover_ignored.jsonl`): NVIDIA's overlay is full-screen, above every window,
# relaunches within a second of being killed, and takes no input — `WS_DISABLED` (style
# "0x9c000000") plus a layered, transparent extended style ("0x80020").
NVIDIA = {"title": "NVIDIA GeForce Overlay DT", "pid": 61480, "exe": "NVIDIA Overlay.exe",
          "minimized": False, "rect": [0, 0, 2559, 1440], "style": "0x9c000000",
          "exstyle": "0x80020"}


def test_a_disabled_click_through_overlay_is_not_a_cover():
    """audit A2 F3: the overlay's own styles say nothing can be read from under it.

    Red on the parent: `covering_window` returned the overlay dict for every look, so every
    changed or UNKNOWN frame on that box stopped as "a foreign window covers the game".
    """
    assert covering_window([NVIDIA, GAME]) is None              # WS_DISABLED + transparent
    assert covering_window([{**NVIDIA, "exstyle": "0x0"}, GAME]) is None        # WS_DISABLED alone
    assert covering_window([{**NVIDIA, "style": "0x94000000", "exstyle": "0x20"}, GAME]) is None
    assert covering_window([{**NVIDIA, "style": "0x94000000", "exstyle": "0x80020"}, GAME]) is None


def test_the_splash_and_a_real_dialog_are_still_covers():
    """The filter is the styles, never an exe allow-list: an opaque splash or a modal dialog stays.

    `EA Splash Screen` carries neither style, and neither does a real `Frosty Mod Manager` dialog.
    """
    assert covering_window([SPLASH, GAME])["title"] == "EA Splash Screen"
    dialog = {**SPLASH, "title": "Frosty Mod Manager", "exe": "MMCModManager.exe",
              "style": "0x94cf0000", "exstyle": "0x00040000"}
    assert covering_window([dialog, GAME])["title"] == "Frosty Mod Manager"


def test_a_window_with_no_style_reported_is_still_a_cover():
    """A driver that answers no style (or an old window dict) is not evidence of an overlay."""
    assert covering_window([SPLASH, GAME])["fraction"] == 1.0
    assert covering_window([{**SPLASH, "style": "not-a-number"}, GAME])["title"] == "EA Splash Screen"


def test_an_overlay_does_not_stop_a_look_and_the_frame_is_read(tmp_path):
    """Through one look: the overlay is in the list, the hub still classifies as the hub."""
    fake = fake_madden("HUB_WEEKLY", windows=[NVIDIA, GAME])
    pilot = make_pilot(tmp_path, fake)
    frame, screen = pilot.look()
    assert screen == "HUB_WEEKLY" and fake.keys == []


# ------------------------------------------ the step engine's cover hand-back (A2 F4)
def test_a_stepped_session_hands_back_the_cover_and_its_next(tmp_path, notices):
    """audit A2 F4: `step_advance` caught a cover stop and dropped `cover` and `cover["next"]`.

    In a stepped session (`step-start`/`step-do`/`--auto`) the frame that is another window's
    picture handed back "take over from the screen" with `next` the generic `wait … --until-change`
    / `look` commands, and no cover block anywhere: the reader could not tell a splash from a
    stuck load, which is exactly what M-1905 built the block for.

    Red on the parent: `cover` in the result and in `handback.json` was False, and `next[0]` was
    a `step-do … look`.
    """
    from tools.madden_pilot import step_advance

    fake = fake_madden("HUB_WEEKLY", windows=[SPLASH, GAME])
    run = tmp_path / "step"
    out = step_advance.start_step_session(
        "advance", "CAREER-TUNE-X", run, driver=fake, watcher=lambda: False,
        sleep=fake.sleep, clock=fake.clock,
        highlight_reader=lambda frame, labels, spec: fake.highlight)
    assert out["status"] == "handback", out
    assert out["kind"] == "Stuck"
    assert out["cover"]["title"] == "EA Splash Screen"
    assert out["cover"]["fraction"] == 1.0
    assert "close EA Splash Screen" in out["next"][0]
    handback = json.loads((run / "handback.json").read_text())
    assert handback["cover"]["exe"] == "EALaunchHelper.exe"
    assert "close EA Splash Screen" in handback["next"][0]
    assert not (run / "stop.json").exists()          # folded into the hand-back, as jobs does
