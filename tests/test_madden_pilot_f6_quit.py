"""P8-12 F6's three remaining halves and LV2's quit route, against scripted fake Maddens.

Audit: `data/audit_reports/audit-10/f6-8db655c/report.md` (F6-A/F6-B/F6-C) and M-1416 (the brief),
M-1413 §1 (JR's ruling on LV2's quit route). No PC, no database, no save.

* **F6-A** — `_open_game` gave watch-game's GAMEDAY hop 30 s, so one swallowed Tab (a hub still
  settling) left no room for the retry it had at the parent (`goto(timeout=90)`).
* **F6-B** — the budget was checked before each wait, never before the press group after it. A
  stage arriving on the wait's last look let R2 fire Space at 60.4 s on a 60 s budget and R3 at
  120.2 s on 120 s; the hand-back then described a game one menu step behind the screen.
* **F6-C** — the hand-back names the screen the game is actually on, and each wait's share of the
  chain stays pinned to what is left of `--timeout`.
* **LV2** — `quit` from the title (`OMADDEN±27 / PRESS ANY BUTTON / PROFILE UNAVAILABLE`) walks
  the catalogued route to CURRENT FRANCHISES instead of pressing nothing.

Each F6 half and LV2 has at least one test that is red on the parent commit, off the audit's own
repros (`repro_f6.py`, `repro_watch_goto.py`); the two ordering guards marked below are green on
both and exist to keep the audit's M1/M2/M5/M6 mutants dead. Kept in its own file so the
boot-game cases in `tests/test_madden_pilot_jobs.py` don't collide.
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


def make_pilot(tmp_path, fake):
    return Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight)


def boot(tmp_path, fake, **kw):
    pilot = make_pilot(tmp_path, fake)
    kw.setdefault("save", "CAREER-TUNE-X")
    kw.setdefault("folder", tmp_path / "none")
    kw.setdefault("watcher", lambda: False)
    kw.setdefault("launch", False)
    kw.setdefault("franchise", "TUNE-X")
    return pilot, jobs.boot_game(pilot, **kw)


# ------------------------------------------------------------------------- F6-A
class SwallowTab(ScriptedMadden):
    """The audit's repro: Madden ignores the first hub Tab (a hub still settling)."""

    swallowed = 0

    def on_key(self, name):
        if self.screen == "HUB_WEEKLY" and name == self.keymap.get("tab_prev") and not self.swallowed:
            self.swallowed = 1
            return
        return super().on_key(name)


def test_watch_games_gameday_hop_keeps_its_retry_time(tmp_path):
    """F6-A: with no chain deadline (watch-game's `_open_game`), the hop gets `timeout` (90 s) as
    it had at the parent, not 30 s. One swallowed Tab cost the run its only retry: the pin stopped
    `Stuck goto HUB_GAMEDAY timed out on HUB_WEEKLY t 30.6 keys ['z']`."""
    fake = SwallowTab(CAT, start="HUB_WEEKLY", tiles=["TUNE-X"], out=lambda s: None)
    pilot = make_pilot(tmp_path, fake)
    jobs._allow_play_season_game(pilot)
    assert jobs._open_game(pilot) == "GAME_PREGAME_READY"
    assert fake.keys[:2] == ["z", "z"], fake.keys


def test_boot_game_opens_the_game_with_the_default_budget(tmp_path, notices):
    """The boot-game twin: `--timeout 150` still ends `ok` on the same swallowing fake."""
    fake = SwallowTab(CAT, start="HUB_WEEKLY", tiles=["TUNE-X"], out=lambda s: None)
    _, out = boot(tmp_path, fake, to="pregame", timeout=150)
    assert out["status"] == "ok", out
    assert out["screen"] == "GAME_PREGAME_READY"


def test_the_gameday_hop_and_the_chain_share_one_budget(tmp_path, notices, monkeypatch):
    """F6-C (M5/M6): the hop's own timeout AND its per-hop settle are what is left of the chain,
    never a fresh 30 s/90 s."""
    seen = []
    real_goto = Pilot.goto

    def spy(self, target, **kw):
        seen.append((target, dict(kw), self.clock()))
        return real_goto(self, target, **kw)

    monkeypatch.setattr(Pilot, "goto", spy)
    fake = SwallowTab(CAT, start="HUB_WEEKLY", tiles=["TUNE-X"], out=lambda s: None)
    _, out = boot(tmp_path, fake, to="pregame", timeout=60)
    (target, kw, at), = [(t, k, c) for t, k, c in seen if t == "HUB_GAMEDAY"]
    deadline = 60.0
    assert target == "HUB_GAMEDAY"
    assert kw["timeout"] <= deadline - at, (kw, at)
    assert kw["hop_timeout"] <= min(30.0, kw["timeout"]), kw
    assert out["status"] == "ok", out


# ------------------------------------------------------------------------- F6-B / F6-C
class Timed(ScriptedMadden):
    """The fake with a record of every key and the clock when it was sent."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timed = []

    def call(self, cmd):
        if cmd[0] == "key":
            self.timed.append((round(self.t, 3), cmd[cmd.index("--name") + 1], self.screen))
        return super().call(cmd)


def late_chain(tmp_path, monkeypatch, stages, to="pregame", timeout=60.0, fake_cls=None,
               start="HUB_WEEKLY"):
    """Boot through a chain whose named stages arrive when the audit's repro says.

    `stages` maps a wait's `what` to the seconds it spends: `"all"` arrives on the wait's own last
    look (the real `wait_known` looks before it checks the clock), `"spent"` arrives exactly at
    the deadline with nothing left, a number is a fixed stage, and `"almost"` leaves a second and
    a half before the deadline. Returns the fake, the run's result and the state the route
    recorded when it started.

    `start` is the screen the fake is on: `HUB_GAMEDAY` is the case the audit's repros start from,
    where no hop stands between the hub and the press group.
    """
    fake = (fake_cls or Timed)(CAT, start=start, tiles=["TUNE-X"], out=lambda s: None)
    state = {}
    real_allow, real_wait = jobs._allow_play_season_game, jobs.wait_known

    def allow(pilot):
        state["deadline"] = pilot.clock() + timeout
        state["from"] = len(fake.timed)
        return real_allow(pilot)

    def wait(pilot, screens, wait_timeout=None, poll=2.0, what=None, timeout=None):
        if timeout is not None:
            wait_timeout = timeout
        if what in stages:
            stage = stages[what]
            if stage == "all":
                fake.t += float(wait_timeout) - 1e-6
            elif stage == "spent":
                fake.t += float(wait_timeout)
            elif stage == "almost":
                fake.t += max(0.0, float(wait_timeout) - 1.5)
            else:
                fake.t += float(stage)
        state.setdefault("budgets", {})[what] = float(wait_timeout)
        return real_wait(pilot, screens, wait_timeout, poll=poll, what=what)

    monkeypatch.setattr(jobs, "_allow_play_season_game", allow)
    monkeypatch.setattr(jobs, "wait_known", wait)
    _, out = boot(tmp_path, fake, to=to, timeout=timeout)
    return fake, out, state


def keys_from(fake, state):
    return fake.timed[state["from"]:]


def late_keys(fake, state):
    return [key for key in keys_from(fake, state) if key[0] >= state["deadline"] - 1e-9]


def test_no_key_is_pressed_after_the_deadline_on_the_pregame_pivot(tmp_path, notices, monkeypatch):
    """F6-B (audit R2): the pivot arrives on the pregame wait's last look; its SELECT used to fire
    at 60.4 s on a 60 s budget and the run then stopped claiming nothing more was pressed."""
    fake, out, state = late_chain(tmp_path, monkeypatch, {"the pregame": "all"}, timeout=60.0)
    assert out["status"] == "handback", out
    assert late_keys(fake, state) == [], late_keys(fake, state)
    assert out["screen"] == "GAME_PREGAME_PIVOT", out        # the screen it is really on
    handback = json.loads((tmp_path / "handback.json").read_text())
    assert handback["screen"] == "GAME_PREGAME_PIVOT"
    assert "the --timeout budget is spent" in handback["reason"]


def test_no_key_is_pressed_after_the_deadline_on_ready(tmp_path, notices, monkeypatch):
    """F6-B (audit R3): `--to kickoff --timeout 120` with a 40 s pregame stage; READY arrives on
    the ready wait's last look and its Space used to fire at 120.2 s."""
    fake, out, state = late_chain(tmp_path, monkeypatch,
                                  {"the pregame": 40, "the ready screen": "all"},
                                  to="kickoff", timeout=120.0)
    assert out["status"] == "handback", out
    assert late_keys(fake, state) == [], late_keys(fake, state)
    assert not [(t, k) for t, k, screen in keys_from(fake, state)
                if k == "space" and screen == "GAME_PREGAME_READY"]


def test_play_season_game_is_not_pressed_after_the_deadline(tmp_path, notices, monkeypatch):
    """F6-B's first press group: the hub lands with the budget spent, so confirming PLAY SEASON
    GAME would start a game with no time left to walk it; the run hands back instead. (A guard:
    green on the parent too, because the next `_chain_budget` stopped before the goto.)"""
    fake, out, state = late_chain(tmp_path, monkeypatch, {"a franchise hub": "spent"}, timeout=60.0)
    assert out["status"] == "handback", out
    assert keys_from(fake, state) == [], keys_from(fake, state)
    assert out["screen"] in jobs.HUBS, out


def _open_on_gameday(tmp_path, spent):
    """The audit's own F6-B schedule: `_open_game` on a hub that has only `60 - spent` s left."""
    fake = Timed(CAT, start="HUB_GAMEDAY", tiles=["TUNE-X"], out=lambda s: None)
    pilot = make_pilot(tmp_path, fake)
    jobs._allow_play_season_game(pilot)
    deadline = pilot.clock() + 60.0
    fake.t += spent                                     # the hub wait spends the budget
    return fake, pilot, deadline


def test_a_hub_that_arrives_just_inside_the_deadline_still_gets_no_confirm(tmp_path):
    """F6-B residual (audit-11 finding 2): the budget runs out *inside* the press group.

    The hub arrives 0.5 s before the deadline, so `_chain_spent` before the group passes and
    `highlight("PLAY SEASON GAME")` moves the border with one press and wait — after which the pin
    fired Space at 60.1 s on a 60 s budget, which starts a game. Moving the border late is
    harmless; the confirm is the key that must stay inside the deadline."""
    fake, pilot, deadline = _open_on_gameday(tmp_path, 59.5)
    with pytest.raises(Stuck, match="budget is spent"):
        jobs._open_game(pilot, deadline=deadline)
    assert fake.timed and all(t < deadline for t, _, _ in fake.timed), fake.timed
    assert not [k for _, k, _ in fake.timed if k == "space"], fake.timed


def test_a_spent_budget_on_the_gameday_hub_presses_nothing_at_all(tmp_path):
    """The audit's mutant B1: delete the `_chain_spent` before PLAY SEASON GAME's highlight and
    nothing notices, because the old guard started on HUB_WEEKLY where the hop's budget stops
    first. From the hub itself a spent budget means not one key, cursor included."""
    fake, pilot, deadline = _open_on_gameday(tmp_path, 60.0)
    with pytest.raises(Stuck, match="budget is spent"):
        jobs._open_game(pilot, deadline=deadline)
    assert fake.timed == [], fake.timed


class ReadyNotHighlighted(Timed):
    """READY arrives with the border on EDIT UNIFORMS, so `highlight` has to walk back up to it."""

    def go(self, screen):
        super().go(screen)
        if screen == "GAME_PREGAME_READY":
            self.idx = self.options.index("EDIT UNIFORMS")


def test_ready_not_pre_highlighted_sends_no_late_space(tmp_path, notices, monkeypatch):
    """F6-B's READY twin (audit-11 finding 2): READY arrives 1.5 s before the deadline with the
    border on another option, so moving it to READY crosses the deadline. The pin then pressed
    Space — which starts the game — at 120.3 s on a 120 s budget."""
    fake, out, state = late_chain(tmp_path, monkeypatch,
                                  {"the pregame": 40, "the ready screen": "almost"},
                                  to="kickoff", timeout=120.0, fake_cls=ReadyNotHighlighted,
                                  start="HUB_GAMEDAY")
    assert out["status"] == "handback", out
    assert late_keys(fake, state) == [], late_keys(fake, state)
    assert not [(t, k) for t, k, screen in keys_from(fake, state)
                if k == "space" and screen == "GAME_PREGAME_READY"]
    assert any(k in ("up", "down") for _, k, _ in keys_from(fake, state)), keys_from(fake, state)


def test_the_handback_names_the_screen_the_game_is_actually_on(tmp_path, notices, monkeypatch):
    """F6-C: a press made inside the budget moves the game on, then the budget runs out. The
    hand-back must name READY, the screen the game is on, not the pivot it was pressed on."""
    fake, out, state = late_chain(tmp_path, monkeypatch, {"the pregame": "almost"}, timeout=60.0)
    assert out["status"] == "handback", out
    assert out["screen"] == "GAME_PREGAME_READY", out
    # the pivot's SELECT itself was inside the budget (a key before the deadline, not after)
    pressed = [(t, key, screen) for t, key, screen in keys_from(fake, state) if key == "space"]
    assert pressed and all(t < state["deadline"] for t, _, _ in pressed), pressed
    assert any(screen == "GAME_PREGAME_PIVOT" for _, _, screen in pressed), pressed


class SlowKickoff(Timed):
    """READY's Space opens the broadcast intro as loading frames (`looks` × 2 s poll)."""

    INTRO_LOOKS = 40

    def on_key(self, name):
        ready = self.screen == "GAME_PREGAME_READY"
        super().on_key(name)
        if ready and self.screen != "GAME_PREGAME_READY":
            self.pending = [LOADING] * self.INTRO_LOOKS


class OverlongKickoff(SlowKickoff):
    """Intro exceeding fixed 120 s `BOOT_INTRO_TIMEOUT` (each `pilot.look()` consumes 3 empty LOADING
    frames across OCR_RETRIES over ~2.4 s per poll, so 180 frames exceed 120 s)."""

    INTRO_LOOKS = 180


def test_the_kickoff_wait_uses_fixed_120s_after_pre_ready_budget(tmp_path, notices, monkeypatch):
    """D29 Q3: 50 s pregame and 50 s ready fit `--timeout 120` (pre-READY chain <= 120 s), and
    the post-READY intro gets its own fixed `BOOT_INTRO_TIMEOUT` (120 s): 80 s intro succeeds
    even though 100 + 80 > 120, while 130 s > 120 s still hands back cleanly."""
    fake, out, state = late_chain(tmp_path / "ok", monkeypatch,
                                  {"the pregame": 50, "the ready screen": 50},
                                  to="kickoff", timeout=120.0, fake_cls=SlowKickoff)
    assert out["status"] == "ok", out
    assert state["budgets"]["the ready screen"] <= 70.0, state["budgets"]
    assert fake.t > 120.0 and fake.t <= 210.0, fake.t

    fake2, out2, state2 = late_chain(tmp_path / "long", monkeypatch,
                                     {"the pregame": 50, "the ready screen": 50},
                                     to="kickoff", timeout=120.0, fake_cls=OverlongKickoff)
    assert out2["status"] == "handback", out2
    assert fake2.t <= 240.0, fake2.t


# ------------------------------------------------------------------------- LV2
def test_quit_from_the_title_walks_to_the_franchise_list(tmp_path, notices):
    """LV2 (JR, M-1413 §1): the title's PRESS ANY BUTTON is pressed through to the main menu and
    the catalogued route walked to CURRENT FRANCHISES — the screen a load starts from — instead of
    the old "presses nothing" report."""
    fake = ScriptedMadden(CAT, start="TITLE_SCREEN", tiles=["TUNE-X"], out=lambda s: None)
    pilot = make_pilot(tmp_path, fake)
    out = jobs.quit_franchise(pilot)
    assert out["status"] == "ok", out
    assert out["screen"] == "FRANCHISE_LIST", out
    assert out["quit"] is False and out["loaded"] is False          # nothing was loaded to quit
    assert out["quit_route"] == "title" and out["start_screen"] == "TITLE_SCREEN"
    assert fake.keys[0] == "space"                                  # PRESS ANY BUTTON
    assert fake.screen == "FRANCHISE_LIST"


def test_quit_from_the_boot_splash_reaches_the_franchise_list(tmp_path, notices):
    """The cold-boot splash is the same route one screen earlier (it goes splash -> title)."""
    fake = ScriptedMadden(CAT, start="BOOT_SPLASH", tiles=["TUNE-X"], out=lambda s: None)
    pilot = make_pilot(tmp_path, fake)
    out = jobs.quit_franchise(pilot)
    assert out["status"] == "ok" and out["quit"] is False, out
    assert out["screen"] == "FRANCHISE_LIST", out
    assert out["start_screen"] == "BOOT_SPLASH", out


def test_the_saved_title_frame_reaches_the_franchise_list(tmp_path, notices):
    """The audit's own title words (`OMADDEN±27 / PRESS ANY BUTTON / PROFILE UNAVAILABLE`) drive
    the same route: the title classifies and its control is the first key pressed."""
    from pathlib import Path

    fixtures = Path(__file__).with_name("fixtures") / "pilot_lv"
    saved = json.loads((fixtures / "title_l0_0001.json").read_text())

    class SavedTitle(ScriptedMadden):
        def call(self, cmd):
            if cmd[0] == "look" and self.screen == "TITLE_SCREEN":
                self.looks += 1
                return {"ok": True, "png": str(fixtures / saved["png"]), "size": [1920, 1080],
                        "words": saved["words"]}
            return super().call(cmd)

    fake = SavedTitle(CAT, start="TITLE_SCREEN", tiles=("TUNE-X",), out=lambda s: None)
    pilot = make_pilot(tmp_path, fake)
    out = jobs.quit_franchise(pilot)
    assert out["status"] == "ok" and out["screen"] == "FRANCHISE_LIST", out
    steps = sorted((tmp_path / "steps").glob("*_*.json"))
    assert json.loads(steps[0].read_text())["screen"] == "TITLE_SCREEN"
