"""P8-12 F6: `--timeout` caps the whole game-start chain, and `--to kickoff` refuses a budget that
cannot fit the measured intro.

The audit (data/audit_reports/audit-cp/p812-boot-game/audit-p812-boot-game.md §F6) found two
halves: `_open_game` handed one timeout to each of its three waits afresh, so a 180 s `--timeout`
could run about 360 s; and a `--timeout` the help allowed (>= 10 s) starved the ~61 s intro, so
`--to kickoff` could never succeed. One test per half, both red on the parent. No PC, no database.

Kept in its own file so the boot-game cases in tests/test_madden_pilot_jobs.py (other builders are
editing that file's boot_game tests) don't collide; the fake and pilot are theirs.
"""
import json

import pytest

import pipeline.notify
from tools.madden_pilot import jobs
from tools.madden_pilot.__main__ import LOADING, ScriptedMadden
from tools.madden_pilot.navigate import Pilot, Stuck
from tools.madden_pilot.screens import load_catalog

CAT = load_catalog()


@pytest.fixture(autouse=True)
def no_real_watcher(monkeypatch):
    def boom():
        raise AssertionError("tests must not run the real watcher check")
    monkeypatch.setattr(jobs, "watcher_running", boom)


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


def fake_madden(start="HUB_WEEKLY", tiles=("TUNE-X",), **kw):
    return ScriptedMadden(CAT, start=start, tiles=tiles, out=kw.pop("out", lambda s: None), **kw)


def make_pilot(tmp_path, fake):
    return Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight)


def boot(tmp_path, fake, **kw):
    pilot = make_pilot(tmp_path, fake)
    kw.setdefault("save", "CAREER-TUNE-X")
    kw.setdefault("folder", tmp_path / "none")
    kw.setdefault("watcher", lambda: False)
    kw.setdefault("launch", False)
    return pilot, jobs.boot_game(pilot, **kw)


def result_json(tmp_path):
    return json.loads((tmp_path / "result.json").read_text())


# ---------------------------------------------------------------- half 1: the chain cap
def test_boot_game_timeout_caps_the_whole_chain_not_each_wait(tmp_path, notices, monkeypatch):
    """One budget for the chain: with `--timeout 40` and stages that each take 30 s and *succeed*,
    the second wait may only have what is left of the 40 s, and the run ends as a hand-back at the
    budget instead of walking the whole chain in about 90 s.

    Parent (`jobs.py` before this fix): `_open_game` was handed one `min(90, remaining)` and gave
    that same number to each wait afresh, so all three stages ran their 30 s — about 2.3x the
    budget — and `--to pregame` reported `status: ok`."""
    timeout, stage = 40.0, 30.0
    given = []

    def slow_wait(pilot, screens, wait_timeout, poll=2.0, what=None):
        """A real wait's arithmetic at a stage length the test controls: the stage takes `stage`
        seconds (a slow loading screen), then the screen is read; a wait whose own timeout cannot
        hold the stage gives up at that timeout, exactly as the real one does."""
        given.append((what, wait_timeout))
        if wait_timeout < stage:
            pilot.sleep(wait_timeout)
            pilot.stop(f"waited {wait_timeout}s for {what}, still on {pilot.screen}", Stuck)
        pilot.sleep(stage)
        for _ in range(20):                       # the loading frames, read without spending time
            frame, screen = pilot.look()
            if screen in screens:
                return frame, screen
        pilot.stop(f"waited {wait_timeout}s for {what}, still on {pilot.screen}", Stuck)

    monkeypatch.setattr(jobs, "wait_known", slow_wait)
    fake = fake_madden()
    _, out = boot(tmp_path, fake, franchise="TUNE-X", to="pregame", timeout=timeout)
    assert out["status"] == "handback", out
    assert out["kind"] == "Stuck", out
    assert "the pregame" in out["reason"], out
    # the deadline, not the sum of the waits: the first wait took the whole budget (so it is the
    # chain's number, not PREGAME_TIMEOUT's 90), and the next got only what was left of it
    assert [what for what, _ in given] == ["a franchise hub", "the pregame"], given
    assert given[0][1] == timeout and given[-1][1] < stage, given
    assert fake.t <= timeout + 10, (fake.t, out)
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["status"] == "handback" and handback["kind"] == "Stuck"
    assert not (tmp_path / "stop.json").exists()          # the hand-back is the one ending file
    assert any("handback" in msg for msg, _ in notices)


class SlowChainMadden(ScriptedMadden):
    """The real chain, slowed through the real waits: PLAY SEASON GAME sits on loading frames for
    a while before the pregame pivot, and the pivot's SELECT does the same before READY."""

    STAGE_LOOKS = 30

    def game_key(self, name, label, select):
        handled = super().game_key(name, label, select)
        if handled and self.screen == "GAME_PREGAME_PIVOT":
            self.pending = [LOADING] * self.STAGE_LOOKS
        return handled


def test_the_chain_cap_leaves_a_route_that_fits_alone(tmp_path, notices):
    """The same slow route through the real waits finishes inside a budget that can hold it: the
    cap refuses nothing that fits."""
    fake = SlowChainMadden(CAT, start="HUB_WEEKLY", tiles=["TUNE-X"], out=lambda s: None)
    _, out = boot(tmp_path, fake, franchise="TUNE-X", to="pregame", timeout=150)
    assert out["status"] == "ok", out
    assert out["screen"] == "GAME_PREGAME_READY"
    assert out["screen_checks"][-1]["check"] == "pregame"


# ---------------------------------------------------------------- half 2: D29 Q3 pre-READY vs fixed intro
def test_to_kickoff_splits_pre_ready_timeout_from_fixed_120s_intro(tmp_path, notices, monkeypatch):
    """D29 Q3: `--timeout` bounds only GAMEDAY -> READY; post-READY intro gets fixed 120 s.

    Pre-READY takes 10 s (fits `--timeout 20`), then the post-READY intro takes 90 s (fits fixed
    `BOOT_INTRO_TIMEOUT = 120`, even though 10 + 90 > 20) -> succeeds. Conversely, if the intro
    exceeds 120 s (125 s), `--to kickoff` hands back even with `--timeout 300`.
    """
    class IntroDriver(ScriptedMadden):
        pass

    def fake_open(pilot, timeout=jobs.PREGAME_TIMEOUT, deadline=None):
        assert deadline is not None
        pilot.sleep(10.0)
        pilot.go_now = None
        return "GAME_PREGAME_READY"

    fake = IntroDriver(CAT, start="HUB_GAMEDAY", tiles=["TUNE-X"], out=lambda s: None)
    monkeypatch.setattr(jobs, "_open_game", fake_open)
    monkeypatch.setattr(jobs, "_save_header", lambda *a, **kw: {"year": 2026, "phase": "WEEK", "week": 1})

    def intro_90s(pilot, timeout=jobs.BOOT_INTRO_TIMEOUT, poll=2.0):
        assert timeout == jobs.BOOT_INTRO_TIMEOUT == 120
        pilot.sleep(90.0)
        fake.screen = "GAME_KICKOFF"
        return fake.call(["look"]), "GAME_KICKOFF", False

    monkeypatch.setattr(jobs, "_wait_opening_graphics", intro_90s)
    # Prepare fake frame transitions for READY confirm
    def fake_confirm_on(self, expected, label, wait=3.0):
        self.driver.keys.append("space")
        self.screen = "GAME_PREGAME_READY"
        return True

    fake_p = make_pilot(tmp_path / "ok", fake)
    monkeypatch.setattr(fake_p, "confirm_on", lambda *a, **kw: None)
    monkeypatch.setattr(fake_p, "highlight", lambda *a, **kw: None)
    out = jobs.boot_game(fake_p, save="CAREER-TUNE-X", franchise="TUNE-X", to="kickoff",
                         timeout=20, watcher=lambda: False, folder=tmp_path / "none", launch=False)
    assert out["status"] == "ok", out

    # Now intro exceeds 120 s -> must hand back even when --timeout is 300
    fake2 = IntroDriver(CAT, start="HUB_GAMEDAY", tiles=["TUNE-X"], out=lambda s: None)
    observed = {}

    def intro_too_long(pilot, timeout=jobs.BOOT_INTRO_TIMEOUT, poll=2.0):
        observed["timeout"] = timeout
        pilot.sleep(timeout)
        pilot.stop(f"waited {timeout}s for the opening graphics, still on UNKNOWN", Stuck)

    monkeypatch.setattr(jobs, "_wait_opening_graphics", intro_too_long)
    fake_p2 = make_pilot(tmp_path / "slow", fake2)
    monkeypatch.setattr(fake_p2, "confirm_on", lambda *a, **kw: None)
    monkeypatch.setattr(fake_p2, "highlight", lambda *a, **kw: None)
    out2 = jobs.boot_game(fake_p2, save="CAREER-TUNE-X", franchise="TUNE-X", to="kickoff",
                          timeout=300, watcher=lambda: False, folder=tmp_path / "none", launch=False)
    assert out2["status"] == "handback" and out2["kind"] == "Stuck", out2
    assert observed["timeout"] == 120


def test_to_pregame_and_kickoff_both_share_the_ten_second_floor(tmp_path, notices):
    """D29 Q3: `--to kickoff` no longer refuses 10-119 s; both targets share the 10 s floor."""
    for to in ("pregame", "kickoff"):
        fake = fake_madden(start="FRANCHISE_LIST")
        _, out = boot(tmp_path / f"ok_{to}", fake, to=to, timeout=10)
        assert out["status"] != "refused", (to, out)
        assert fake.keys
        _, small = boot(tmp_path / f"small_{to}", fake, to=to, timeout=9)
        assert small["status"] == "refused" and "10 s minimum" in small["why"], (to, small)
