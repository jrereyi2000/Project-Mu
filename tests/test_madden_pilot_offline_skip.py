"""`_OfflineContinue.receipt["skipped"]` says why this poll pressed nothing (audit-cp M-3177 R2).

`"not polled"` belongs to an instance that was never polled (a refusal or a driver failure before
the window wait — M-3141 LOW-1). An enabled poll that ran and found the game already up, spent its
attempts, waited on the gap or failed its window read used to leave "not polled" behind, which on
PC-2 misreported a wait that had happened. Each branch now writes its own reason. All four tests are
red at the parent, which answers "not polled" for every one of them.
"""
import pytest

from tools.madden_pilot import jobs


SPLASH_WINDOW = {"title": "EA Splash Screen", "exe": "EALaunchHelper.exe", "hwnd": 41,
                 "pid": 404, "rect": [0, 0, 1280, 720]}


def _click():
    """A press that was made but did not take: enough to spend one attempt without a confirmation."""
    return {"ok": True, "clicked": [1280, 900], "route": "screen",
            "post_click": {"phrase_still_reads": True}}


def test_a_poll_with_the_game_already_up_says_so():
    off = jobs._OfflineContinue(windows=lambda: pytest.fail("nothing to read: the game is up"),
                                click=lambda: pytest.fail("nothing to press"))
    off.poll(game_window=True)
    assert off.receipt["skipped"] == "game window up", off.receipt
    assert off.receipt["attempts"] == [] and off.receipt["clicked"] is False


def test_a_poll_whose_attempts_are_spent_says_so():
    now = [0.0]
    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW], click=_click,
                                attempts=1, gap=10.0, clock=lambda: now[0])
    off.poll()
    assert off.receipt["attempts"] and off.receipt["skipped"] is None
    now[0] = 100.0                                  # the gap has passed: only the bound remains
    off.poll()
    assert off.receipt["skipped"] == "no attempts left", off.receipt
    assert len(off.receipt["attempts"]) == 1


def test_a_poll_inside_the_gap_says_it_is_waiting():
    now = [0.0]
    off = jobs._OfflineContinue(windows=lambda: [SPLASH_WINDOW], click=_click,
                                attempts=5, gap=20.0, clock=lambda: now[0])
    off.poll()
    now[0] = 5.0                                    # too soon for the second press
    off.poll()
    assert off.receipt["skipped"] == "waiting for the gap", off.receipt
    assert len(off.receipt["attempts"]) == 1


def test_a_window_read_that_fails_says_so_and_keeps_its_error():
    def boom():
        raise RuntimeError("win_agent windows timed out")

    off = jobs._OfflineContinue(windows=boom, click=lambda: pytest.fail("nothing to press"))
    off.poll()
    assert off.receipt["skipped"] == "window read failed", off.receipt
    assert off.receipt["errors"] and off.receipt["attempts"] == []
