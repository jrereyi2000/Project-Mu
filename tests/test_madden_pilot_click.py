"""Offline unit tests for the pilot driver's `click` verb (audit-cp M-2953 H1/M1/M3).

Every Windows-only module is stubbed in ``sys.modules`` and every real call is monkeypatched —
`grab_screen`, `ocr_image`, `send_click`, `root_under_point`/`WindowFromPoint` — so no test touches a
desktop, presses a mouse button or reads a window. The rules pinned here are the audit's:

* the point and the anchor must resolve to the **same** root window, whose exe is on EA's allow-list
  and whose title is `EA Splash Screen` (H1);
* the point is re-resolved immediately before the press, and the screen is recaptured after it (M1);
* the receipt carries the root (`hwnd`/`root_title`/`exe`/`pid`), the matched pair and the outcome;
* the bare `--x/--y` route is refused without `--allow-point` and is gated the same way (M3);
* the phrase/anchor/nearest-window and clipped-label readers are tested directly.
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

PILOT = Path(__file__).resolve().parents[1] / "tools" / "madden_pilot"
SCREEN = [0, 0, 1920, 1080]

EA_ROOT = {"hwnd": 41, "title": "EA Splash Screen", "pid": 404,
           "exe": r"C:\Program Files\EA Games\EALaunchHelper.exe", "exe_base": "ealaunchhelper.exe"}
TERMINAL_ROOT = {"hwnd": 7, "title": "WindowsTerminal", "pid": 99,
                 "exe": r"C:\Windows\System32\WindowsTerminal.exe",
                 "exe_base": "windowsterminal.exe"}
EA_DESKTOP_ROOT = {"hwnd": 55, "title": "EA Desktop", "pid": 21,
                   "exe": r"C:\EA\EADesktop.exe", "exe_base": "eadesktop.exe"}
# An EA-owned program whose window is not the splash: only the title should refuse it (audit-cp M-3045
# LOW-1 narrowed the exe list to the one measured splash owner).
EA_WRONG_TITLE_ROOT = {"hwnd": 56, "title": "EA Desktop", "pid": 22,
                       "exe": r"C:\Program Files\EA Games\EALaunchHelper.exe",
                       "exe_base": "ealaunchhelper.exe"}


@pytest.fixture
def agent(monkeypatch):
    """`win_agent` loaded fresh with its Windows-only imports stubbed."""
    for name in ("win32api", "win32con", "win32gui", "win32process"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    spec = importlib.util.spec_from_file_location("madden_pilot_win_agent_click_under_test",
                                                  PILOT / "win_agent.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def word(text, x, y, w=70, h=20, line=0):
    return {"text": text, "line": line, "box": [x, y, w, h]}


def line(words, y, line_no=0, x=300, step=75):
    """A run of OCR words on one line, each its own box."""
    return [word(text, x + i * step, y, line=line_no) for i, text in enumerate(words)]


def dialog(phrase=("Continue", "with", "local", "data"), anchor=("Unable", "to", "connect"),
           phrase_y=240, anchor_y=200):
    return line(anchor, anchor_y, line_no=0) + line(phrase, phrase_y, line_no=1)


def rig(agent, monkeypatch, words, post_words=None, root=None, root_fn=None):
    """Fake screen read, OCR and click. `post_words` is the post-click recapture's OCR."""
    def lines_of(items):
        grouped = {}
        for wd in items:
            grouped.setdefault(wd.get("line", 0), []).append(wd["text"])
        return [" ".join(texts) for texts in grouped.values()]

    responses = [(lines_of(words), list(words))]
    if post_words is not None:
        responses.append((lines_of(post_words), list(post_words)))
    state = {"sent": [], "root_calls": [], "root": root or EA_ROOT, "root_fn": root_fn,
             "grabs": 0}

    def grab():
        state["grabs"] += 1
        return SCREEN, object()

    def ocr(_image):
        return responses.pop(0) if len(responses) > 1 else responses[0]

    def root_under_point(x, y):
        state["root_calls"].append((x, y))
        if state["root_fn"] is not None:
            return state["root_fn"](x, y, len(state["root_calls"]))
        return state["root"]

    monkeypatch.setattr(agent, "grab_screen", grab)
    monkeypatch.setattr(agent, "ocr_image", ocr)
    monkeypatch.setattr(agent, "send_click", lambda x, y: state["sent"].append((x, y)))
    monkeypatch.setattr(agent, "root_under_point", root_under_point)
    return state


def args(agent, *argv):
    ns = agent.build_parser().parse_args(["click", *map(str, argv)])
    return ns


# ------------------------------------------------------------------------------ the phrase readers
def test_phrase_boxes_spans_words_on_one_ocr_line(agent):
    words = line(("Continue", "with", "local", "data"), 240)
    (box,) = agent._phrase_boxes(words, "  continue   WITH local data ")
    assert box == [300, 240, 70 * 4 - 5, 20] or box[0] == 300 and box[1] == 240
    assert box[2] >= 275 and box[3] == 20
    # a phrase split over two lines is not one box
    assert agent._phrase_boxes([word("Continue", 300, 240), word("data", 300, 260, line=1)],
                               "Continue data") == []


def test_tail_matching_reads_a_clipped_button_label(agent):
    """Windows OCR dropped the leading glyphs (`ntinue with local data`), so the tail is accepted."""
    words = line(("ntinue", "with", "local", "data"), 240)
    assert agent._phrase_boxes(words, "Continue with local data") == []
    (box,) = agent._phrase_boxes_tail(words, "Continue with local data")
    assert box[0] == 375 and box[1] == 240       # the 3-word tail


def test_nearest_to_anchor_returns_the_pair_and_its_distance(agent):
    near = [100, 100, 40, 20]
    far = [900, 900, 40, 20]
    anchor = [140, 100, 40, 20]
    box, anchor_box, distance = agent._nearest_to_anchor([far, near], [anchor])
    assert box == near and anchor_box == anchor and distance == pytest.approx(40)
    assert agent._nearest_to_anchor([], [anchor]) is None
    assert agent._nearest_to_anchor([near], []) is None


# ------------------------------------------------------------------------------------ send_click
def test_send_click_places_the_pointer_then_sends_two_mouse_inputs(agent, monkeypatch):
    calls = []
    import ctypes

    def cursor(x, y):
        calls.append(("cursor", x, y))
        return 1

    def send_input(count, _inp, size):
        calls.append(("input", count, size))
        return 1

    monkeypatch.setattr(agent, "user32", types.SimpleNamespace(SetCursorPos=cursor,
                                                               SendInput=send_input))
    monkeypatch.setattr(agent, "abort_requested", lambda: False)
    monkeypatch.setattr(ctypes, "sizeof", lambda _t: 40)
    agent.send_click(640, 480, settle=0)
    assert calls[0] == ("cursor", 640, 480)
    assert [c[0] for c in calls[1:]] == ["input", "input"]


def test_send_click_honours_the_abort_gesture_before_moving(agent, monkeypatch):
    monkeypatch.setattr(agent, "abort_requested", lambda: True)
    monkeypatch.setattr(agent, "user32", types.SimpleNamespace(
        SetCursorPos=lambda x, y: pytest.fail("must not move the pointer"),
        SendInput=lambda *a: pytest.fail("must not click")))
    with pytest.raises(agent.AgentError, match="abort"):
        agent.send_click(10, 10)


def test_send_click_refuses_when_the_pointer_cannot_be_placed(agent, monkeypatch):
    monkeypatch.setattr(agent, "abort_requested", lambda: False)
    monkeypatch.setattr(agent, "user32", types.SimpleNamespace(
        SetCursorPos=lambda x, y: 0, SendInput=lambda *a: pytest.fail("must not click")))
    with pytest.raises(agent.AgentError, match="SetCursorPos refused"):
        agent.send_click(10, 10)


# ----------------------------------------------------------------------------- the root gate
def test_root_under_point_reads_the_root_window_and_its_process(agent, monkeypatch):
    calls = []
    monkeypatch.setattr(agent.win32gui, "WindowFromPoint",
                        lambda point: calls.append(("point", point)) or 77, raising=False)
    monkeypatch.setattr(agent.win32gui, "GetAncestor",
                        lambda hwnd, flag: calls.append(("root", hwnd, flag)) or 88, raising=False)
    monkeypatch.setattr(agent, "_window_info",
                        lambda hwnd: {"hwnd": hwnd, "title": "EA Splash Screen", "pid": 404,
                                      "exe": r"C:\Program Files\EA Games\EALaunchHelper.exe"})
    root = agent.root_under_point(640, 480)
    assert calls == [("point", (640, 480)), ("root", 77, 2)]
    assert root["hwnd"] == 88 and root["exe_base"] == "ealaunchhelper.exe"
    assert agent.root_refusal(root) is None


def test_root_refusal_needs_an_ea_process_and_the_splash_title(agent):
    assert agent.root_refusal(None)
    assert "not one of EA's own programs" in agent.root_refusal(TERMINAL_ROOT)
    # LOW-1 (audit-cp M-3045): only `EALaunchHelper.exe` is a measured splash owner, so `EADesktop.exe`
    # is refused even with the splash title's words around it.
    assert agent.EA_OWNED_EXES == ("EALaunchHelper.exe",)
    assert "not one of EA's own programs" in agent.root_refusal(EA_DESKTOP_ROOT)
    assert "not 'EA Splash Screen'" in agent.root_refusal(EA_WRONG_TITLE_ROOT)
    assert agent.root_refusal(EA_ROOT) is None


# -------------------------------------------------------------------------------------- cmd_click
def test_the_bare_point_route_is_refused_without_the_opt_in(agent, monkeypatch):
    """M3: this used to be an unguarded click at any point on the desktop."""
    state = rig(agent, monkeypatch, dialog())
    with pytest.raises(agent.AgentError, match="--allow-point"):
        agent.cmd_click(args(agent, "--x", 640, "--y", 480))
    assert state["sent"] == []


def test_the_bare_point_route_still_refuses_a_foreign_root(agent, monkeypatch):
    state = rig(agent, monkeypatch, dialog(), root=TERMINAL_ROOT)
    with pytest.raises(agent.AgentError, match="not one of EA's own programs"):
        agent.cmd_click(args(agent, "--x", 640, "--y", 480, "--allow-point"))
    assert state["sent"] == []


def test_the_bare_point_route_clicks_once_on_ea_s_splash_root(agent, monkeypatch):
    state = rig(agent, monkeypatch, dialog())
    out = agent.cmd_click(args(agent, "--x", 640, "--y", 480, "--allow-point"))
    assert state["sent"] == [(640, 480)]
    assert out["route"] == "point" and out["hwnd"] == 41
    assert out["root_title"] == "EA Splash Screen" and out["pid"] == 404


def test_the_bare_point_route_re_runs_the_root_gate_before_the_press(agent, monkeypatch):
    """LOW-B (audit-cp M-3045): the re-check compared hwnds only, so a window with the same hwnd but a
    foreign owner slipped through. `root_refusal` is re-run on the second read."""
    def root_fn(x, y, n):
        if n == 1:
            return EA_ROOT
        return {**EA_ROOT, "title": "WindowsTerminal", "exe": r"C:\Windows\System32\WindowsTerminal.exe",
                "exe_base": "windowsterminal.exe"}

    state = rig(agent, monkeypatch, dialog(), root_fn=root_fn)
    with pytest.raises(agent.AgentError, match="not one of EA's own programs"):
        agent.cmd_click(args(agent, "--x", 640, "--y", 480, "--allow-point"))
    assert state["sent"] == []


# ------------------------------------------------------------------------------- click --screen
def test_the_screen_route_needs_an_anchor(agent, monkeypatch):
    rig(agent, monkeypatch, dialog())
    with pytest.raises(agent.AgentError, match="at least one --anchor"):
        agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data"))


def test_the_screen_route_refuses_when_no_anchor_reads(agent, monkeypatch):
    state = rig(agent, monkeypatch, line(("Continue", "with", "local", "data"), 240))
    with pytest.raises(agent.AgentError, match="none of the anchors"):
        agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                             "--anchor", "Unable to connect"))
    assert state["sent"] == []


def test_the_screen_route_refuses_when_the_phrase_does_not_read(agent, monkeypatch):
    state = rig(agent, monkeypatch, line(("Unable", "to", "connect"), 200))
    with pytest.raises(agent.AgentError, match="is not on the screen"):
        agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                             "--anchor", "Unable to connect"))
    assert state["sent"] == []


def test_a_terminal_root_under_the_point_refuses_the_screen_press(agent, monkeypatch):
    """H1: the phrase and its anchor read on the frame, but the point is a terminal's."""
    state = rig(agent, monkeypatch, dialog(), root=TERMINAL_ROOT)
    with pytest.raises(agent.AgentError, match="not one of EA's own programs"):
        agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                             "--anchor", "Unable to connect"))
    assert state["sent"] == []


def test_an_ea_root_with_the_wrong_title_refuses(agent, monkeypatch):
    state = rig(agent, monkeypatch, dialog(), root=EA_WRONG_TITLE_ROOT)
    with pytest.raises(agent.AgentError, match="not 'EA Splash Screen'"):
        agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                             "--anchor", "Unable to connect"))
    assert state["sent"] == []


def test_an_anchor_that_leaves_the_dialog_root_before_the_press_refuses(agent, monkeypatch):
    """H1(2): the anchor's own centre must resolve to the same root as the pressed point.

    The anchor passes the pre-choice filter (it is on EA's root then) and its root changes before the
    press, which is the race this check exists for."""
    seen = {}

    def root_fn(x, y, n):
        count = seen[(x, y)] = seen.get((x, y), 0) + 1
        if (x, y) == (410, 210):                    # the anchor box's centre
            return EA_ROOT if count == 1 else TERMINAL_ROOT
        return EA_ROOT

    state = rig(agent, monkeypatch, dialog(), root_fn=root_fn)
    with pytest.raises(agent.AgentError, match="different window"):
        agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                             "--anchor", "Unable to connect"))
    assert state["sent"] == []


def test_the_window_is_re_checked_immediately_before_the_press(agent, monkeypatch):
    """M1: the read, the multi-second OCR and the click are not one moment; a window that changes
    under the point between them is a refusal, not a press."""
    seen = {}

    def root_fn(x, y, n):
        if (x, y) != (447, 250):                    # the pressed phrase's centre
            return EA_ROOT
        count = seen["point"] = seen.get("point", 0) + 1
        return EA_ROOT if count <= 2 else TERMINAL_ROOT  # filter, gate, then the re-check

    state = rig(agent, monkeypatch, dialog(), root_fn=root_fn)
    with pytest.raises(agent.AgentError, match="changed between the read and the press"):
        agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                             "--anchor", "Unable to connect"))
    assert state["sent"] == []


def test_a_terminal_pair_beside_the_dialog_cannot_shadow_the_real_button(agent, monkeypatch):
    """LOW-3: a terminal quoting the runbook can carry both the phrase and the anchors, and its pair
    was nearer than the dialog's, so the nearest match was the terminal's — refused (safe) but the
    real button was never tried. Pairs are filtered to EA's own root before the nearest is chosen."""
    words = (line(("Unable", "to", "connect"), 200, line_no=0)
             + line(("Continue", "with", "local", "data"), 240, line_no=1)
             # the same two lines, closer together, in a terminal on the right of the desktop
             + line(("Unable", "to", "connect"), 900, line_no=2, x=1200)
             + line(("Continue", "with", "local", "data"), 920, line_no=3, x=1200))
    state = rig(agent, monkeypatch, words,
                post_words=line(("Unable", "to", "connect"), 200),
                root_fn=lambda x, y, n: EA_ROOT if y < 600 else TERMINAL_ROOT)
    # the terminal's pair really is the nearer one, so the filter is what saves the press
    assert agent._nearest_to_anchor(
        [[1200, 920, 295, 20], [300, 240, 295, 20]],
        [[1200, 900, 220, 20], [300, 200, 220, 20]])[0] == [1200, 920, 295, 20]
    out = agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                               "--anchor", "Unable to connect"))
    assert state["sent"] == [(447, 250)]
    assert out["box"][1] == 240 and out["anchor_px"] < 60


def test_a_screen_whose_only_pair_sits_in_a_terminal_refuses(agent, monkeypatch):
    """LOW-3: with nothing on EA's root there is nothing to press, and the refusal says why."""
    words = (line(("Unable", "to", "connect"), 900, line_no=0, x=1200)
             + line(("Continue", "with", "local", "data"), 920, line_no=1, x=1200))
    state = rig(agent, monkeypatch, words, root=TERMINAL_ROOT)
    with pytest.raises(agent.AgentError, match="not one of EA's own programs"):
        agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                             "--anchor", "Unable to connect"))
    assert state["sent"] == []


def test_an_anchor_further_than_the_bound_refuses(agent, monkeypatch):
    state = rig(agent, monkeypatch, dialog(anchor_y=800))
    assert agent._nearest_to_anchor(
        [[300, 240, 280, 20]], [[300, 800, 150, 20]])[2] > 300
    with pytest.raises(agent.AgentError, match="further than --max-anchor-px"):
        agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                             "--anchor", "Unable to connect"))
    assert state["sent"] == []


def test_a_screen_press_clicks_the_button_once_and_records_the_root_and_outcome(agent, monkeypatch):
    """H1/M1/M2: one click at the phrase's centre, on a proved EA root, with the post-click read."""
    state = rig(agent, monkeypatch, dialog(), post_words=line(("Unable", "to", "connect"), 200))
    out = agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                               "--anchor", "Unable to connect"))
    assert state["sent"] == [(447, 250)]
    assert out["route"] == "screen" and out["matched"] == "exact"
    assert out["hwnd"] == 41 and out["root_title"] == "EA Splash Screen" and out["pid"] == 404
    assert out["anchors"] == ["Unable to connect"] and out["anchor_px"] < 60
    assert out["post_click"]["phrase_still_reads"] is False
    assert state["grabs"] == 2                     # the read and the post-click recapture


def test_the_nearest_pair_is_the_one_pressed(agent, monkeypatch):
    """A phrase that also reads far away (a chat, a log viewer) cannot pull the click off the dialog."""
    words = (line(("Unable", "to", "connect"), 200, line_no=0)
             + line(("Continue", "with", "local", "data"), 240, line_no=1)
             + line(("Continue", "with", "local", "data"), 900, line_no=2))
    state = rig(agent, monkeypatch, words,
                post_words=line(("Unable", "to", "connect"), 200))
    out = agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                               "--anchor", "Unable to connect"))
    assert state["sent"] == [(447, 250)]
    assert out["box"][1] == 240


def test_a_clipped_label_is_pressed_by_its_tail(agent, monkeypatch):
    words = (line(("Unable", "to", "connect"), 200, line_no=0)
             + line(("ntinue", "with", "local", "data"), 240, line_no=1))
    state = rig(agent, monkeypatch, words,
                post_words=line(("Unable", "to", "connect"), 200))
    out = agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                               "--anchor", "Unable to connect"))
    assert len(state["sent"]) == 1 and out["matched"] == "tail"


def test_a_post_click_read_that_still_shows_the_phrase_says_so(agent, monkeypatch):
    """The outcome is what the recapture reads, not that coordinates were sent (M2)."""
    words = dialog()
    rig(agent, monkeypatch, words, post_words=words)
    out = agent.cmd_click(args(agent, "--screen", "--phrase", "Continue with local data",
                               "--anchor", "Unable to connect"))
    assert out["clicked"] == [447, 250]
    assert out["post_click"]["phrase_still_reads"] is True


# -------------------------------------------------------------------------------- click --title
def title_rig(agent, monkeypatch, state, hwnd=7, title="WindowsTerminal", exstyle="0", exe=None):
    if exe is None:
        exe = (r"C:\Windows\System32\WindowsTerminal.exe" if "Terminal" in title
               else r"C:\Program Files\EA Games\EALaunchHelper.exe")
    window = {"hwnd": hwnd, "title": title, "pid": 99, "exe": exe, "elevated": False,
              "minimized": False, "exstyle": exstyle, "rect": list(SCREEN)}
    state.setdefault("focused", [])
    monkeypatch.setattr(agent, "list_windows", lambda pattern: [window])
    monkeypatch.setattr(agent, "focus_window", lambda h: state["focused"].append(h) or True)
    monkeypatch.setattr(agent, "find_foreign", lambda h: window)
    monkeypatch.setattr(agent, "capture", lambda rect: {"image": object()})
    monkeypatch.setattr(agent, "user32", types.SimpleNamespace(GetForegroundWindow=lambda: hwnd))
    return window


def test_the_title_route_refuses_a_terminal_root(agent, monkeypatch):
    """LOW-MED-2: this route used to press any title-matched window once raised, so
    `click --title ".*Terminal.*" --phrase X` clicked into another program. It now passes the same
    EA gate as `--screen`: a terminal root is refused and nothing is sent."""
    state = rig(agent, monkeypatch, dialog(), root=TERMINAL_ROOT)
    title_rig(agent, monkeypatch, state)
    with pytest.raises(agent.AgentError, match="not one of EA's own programs"):
        agent.cmd_click(args(agent, "--title", ".*Terminal.*", "--phrase",
                             "Continue with local data"))
    assert state["sent"] == []


def test_the_title_route_checks_the_window_before_focusing_or_reading_it(agent, monkeypatch):
    """LOW-A (audit-cp M-3045): the old gate ran after `focus_window` and a capture, so
    `click --title ".*Terminal.*"` raised a terminal and OCR'd it before refusing. The matched
    window's own exe and title are checked first: nothing is focused, captured or sent."""
    state = rig(agent, monkeypatch, dialog(), root=TERMINAL_ROOT)
    title_rig(agent, monkeypatch, state)
    with pytest.raises(agent.AgentError, match="not one of EA's own programs"):
        agent.cmd_click(args(agent, "--title", ".*Terminal.*", "--phrase",
                             "Continue with local data"))
    assert state["focused"] == []
    assert state["grabs"] == 0
    assert state["sent"] == []
    assert state["root_calls"] == []


def test_the_title_route_refuses_an_ea_window_with_the_wrong_title_before_focus(agent, monkeypatch):
    """The exe gates first, the title gates too: an EA program's non-splash window is refused without
    being raised (LOW-A)."""
    state = rig(agent, monkeypatch, dialog(), root=EA_WRONG_TITLE_ROOT)
    title_rig(agent, monkeypatch, state, hwnd=55, title="EA Desktop")
    with pytest.raises(agent.AgentError, match="not 'EA Splash Screen'"):
        agent.cmd_click(args(agent, "--title", ".*EA Desktop.*", "--phrase",
                             "Continue with local data"))
    assert state["focused"] == [] and state["grabs"] == 0 and state["sent"] == []


def test_the_title_route_presses_on_ea_s_splash_root(agent, monkeypatch):
    """The route it was written for still works: the splash's own surface, one click, root recorded."""
    state = rig(agent, monkeypatch, dialog())
    title_rig(agent, monkeypatch, state, hwnd=41, title="EA Splash Screen")
    out = agent.cmd_click(args(agent, "--title", "EA Splash Screen", "--phrase",
                               "Continue with local data"))
    assert state["sent"] == [(447, 250)]
    assert out["route"] == "phrase" and out["hwnd"] == 41
    assert out["root_title"] == "EA Splash Screen" and out["matched"] == "exact"


def test_the_title_route_re_checks_the_root_before_the_press(agent, monkeypatch):
    """The same M1 re-check as `--screen`: a root that changes between the read and the press refuses."""
    calls = {"point": 0}

    def root_fn(x, y, n):
        calls["point"] += 1
        return EA_ROOT if calls["point"] == 1 else TERMINAL_ROOT

    state = rig(agent, monkeypatch, dialog(), root_fn=root_fn)
    title_rig(agent, monkeypatch, state, hwnd=41, title="EA Splash Screen")
    with pytest.raises(agent.AgentError, match="changed between the read and the press"):
        agent.cmd_click(args(agent, "--title", "EA Splash Screen", "--phrase",
                             "Continue with local data"))
    assert state["sent"] == []

