"""U4 (PILOT_SPEED_AND_UNKNOWNS_PLAN §2.3, §2.4): hash-first looks and change-driven waits.

Offline only: every test drives a fake driver through `Pilot(..., driver=...)`. Nothing here reaches
`win.call`, the PC or Madden (`tests/conftest.py` refuses it as well).

The property under test is the one that makes reuse safe: a reused frame is the **same picture** as
the frame whose OCR it reuses (the driver's 160x90 digest is equal), so every read of it — the
border, the cover probe, the frozen-unknown rule — sees exactly what a fresh OCR would. The frames it
does not reuse are proven too: a game state never reuses (its clocks move), the in-a-row cap forces a
re-read, `fresh=True` forces one, and `MU_PILOT_HASH_FIRST=0` turns the whole thing off.
"""
import json
import time
from pathlib import Path

import pytest

import pipeline.notify
from tools.madden_pilot import navigate, win
from tools.madden_pilot.navigate import Pilot
from tools.madden_pilot.screens import load_catalog

CAT = load_catalog()
FRANCHISE_LIST = ["CURRENT FRANCHISES", "ALLUSER-AUTOSAVE", "TUNE-SPIKE", "ALLUSER", "CREATE NEW LEAGUE",
                  "ACCEPT", "DELETE", "BACK"]
PAUSE_MENU = ["RESUME", "INSTANT REPLAY", "CALL TIMEOUT", "SUPER SIM", "CELEBRATIONS", "STATS",
              "COACHING", "OPTIONS", "QUIT GAME", "2nd", "2:54", "SELECT", "BACK"]
PLAY_CALL = ["COACH SUGGESTIONS", "PLAYSHEETS", "FORMATION", "CONCEPT", "SELECT", "BACK"]
UNREADABLE = ["ZZZ UNMAPPED FRAME", "NOT A CATALOG SCREEN"]


def words_of(lines):
    words = []
    for i, line in enumerate(lines):
        for j, word in enumerate(str(line).split()):
            words.append({"text": word, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i})
    return words


class FakeClock:
    """Monotonic seconds that move when the pilot sleeps or when a `wait_change` blocks."""

    def __init__(self, start=0.0):
        self.t = start

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += max(float(seconds), 0.0)


class DigestDriver:
    """A fake win_agent whose picture is `lines` and whose digest is `digest`.

    A full look (`--ocr`) writes its `--out` PNG and answers with OCR words and the driver's
    `timing_ms`; the cheap hash-first look (`--no-save`, no `--ocr`) writes nothing and answers with
    the digest alone. Every look's `(cheap, ocr)` shape is kept, so a test can say exactly which
    calls a run made. `wait_change` blocks for its `--timeout`, exactly as the real verb does."""

    def __init__(self, lines=None, digest="d1", clock=None):
        self.lines = list(FRANCHISE_LIST if lines is None else lines)
        self.digest = digest
        self.clock = clock or FakeClock()
        self.calls = []
        self.looks = []
        self.keys = []
        self.wait_change_error = None

    def call(self, cmd):
        self.calls.append(list(cmd))
        if cmd[0] == "look":
            cheap = "--no-save" in cmd
            self.looks.append((cheap, "--ocr" in cmd))
            out = cmd[cmd.index("--out") + 1]
            reply = {"ok": True, "digest": self.digest, "hash": "ff",
                     "timing_ms": {"capture": 5.0, "ocr": 0.0 if cheap else 30.0,
                                   "save": 0.0 if cheap else 7.0}}
            if cheap:
                return dict(reply, png=None)
            Path(out).write_bytes(b"png")
            return dict(reply, png=out, words=words_of(self.lines), lines=list(self.lines),
                        size=[2560, 1440])
        if cmd[0] == "key":
            self.keys.append(cmd[cmd.index("--name") + 1])
            return {"ok": True}
        if cmd[0] == "wait_change":
            if self.wait_change_error is not None:
                raise self.wait_change_error
            self.clock.advance(float(cmd[cmd.index("--timeout") + 1]))
            return {"ok": True, "changed": False, "digest": self.digest, "waited_ms": 1.0}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}


@pytest.fixture(autouse=True)
def no_real_notice(monkeypatch):
    """A stop sends an ntfy notice; the tests only need the stop itself."""
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: True)


def make_pilot(tmp_path, driver, **kw):
    clock = FakeClock()
    if isinstance(driver, DigestDriver):
        driver.clock = clock
    slept = []
    pilot = Pilot(CAT, tmp_path, driver=driver, clock=clock,
                  sleep=lambda s: (slept.append(s), clock.advance(s)), **kw)
    pilot.slept = slept
    pilot.fake_clock = clock
    return pilot


def step_doc(tmp_path, step):
    """The step JSON a look wrote, whatever screen it named."""
    found = sorted((tmp_path / "steps").glob(f"{step:04d}_*.json"))
    assert len(found) == 1, found
    return json.loads(found[0].read_text())


# ------------------------------------------------------------ the reuse itself (§2.3)
def test_an_identical_digest_reuses_the_ocr_and_the_png(tmp_path):
    """One cheap look, no OCR and no second PNG: the step names the frame it repeats."""
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    first, screen = pilot.look()
    assert screen == "FRANCHISE_LIST"
    earlier = Path(first.png)
    assert earlier.exists() and earlier.name == "0001_FRANCHISE_LIST.png"

    second, screen = pilot.look()
    assert screen == "FRANCHISE_LIST"
    assert driver.looks == [(False, True), (True, False)]      # full, then the cheap digest only
    assert Path(second.png) == earlier                          # the frame points at the earlier PNG
    assert earlier.exists()                                     # ... which is still there
    assert second.lines == first.lines and second.words == first.words

    doc = step_doc(tmp_path, 2)
    assert doc["repeat_of"] == 1
    assert doc["png"] == str(earlier)
    assert doc["lines"] == FRANCHISE_LIST
    assert not (tmp_path / "steps" / "0002_FRANCHISE_LIST.png").exists(), "a repeat writes no PNG"


def test_a_differing_digest_makes_the_full_saved_call(tmp_path):
    """A cheap look that misses costs one cheap and one full call, and the step is a real frame."""
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    driver.digest = "d2"
    frame, screen = pilot.look()
    assert driver.looks == [(False, True), (True, False), (False, True)]
    doc = step_doc(tmp_path, 2)
    assert "repeat_of" not in doc
    assert Path(frame.png).name == "0002_FRANCHISE_LIST.png"
    assert Path(frame.png).exists()
    # the driver's own split is summed over both calls, as `timing_ms` says
    assert doc["timing_ms"]["capture"] == 10.0
    assert doc["timing_ms"]["ocr"] == 30.0
    assert doc["timing_ms"]["save"] == 7.0


def test_a_game_state_screen_never_reuses(tmp_path):
    """A clock or scorebug changes under the digest, so those screens always get fresh OCR."""
    driver = DigestDriver(PAUSE_MENU)
    pilot = make_pilot(tmp_path, driver)
    assert pilot.look()[1] == "PAUSE_MENU"
    pilot.look()
    assert driver.looks == [(False, True), (False, True)], "no cheap look on a game state"


def test_an_unknown_frame_after_a_game_state_never_reuses(tmp_path):
    """`last_known` in `GAME_STATE_SCREENS` keeps a fresh OCR on the frames after a play call."""
    driver = DigestDriver(PLAY_CALL)
    pilot = make_pilot(tmp_path, driver)
    assert pilot.look()[1] == "GAME_PLAY_CALL"
    driver.lines = list(UNREADABLE)                    # a replay wipe: the picture changed
    driver.digest = "d2"
    assert pilot.look()[1] == "UNKNOWN" and pilot.last_known == "GAME_PLAY_CALL"
    before = len(driver.looks)
    pilot.look()                                        # same digest as the unknown frame
    assert driver.looks[before:] == [(False, True)], "a game-state unknown still gets fresh OCR"


def test_the_reuse_cap_forces_a_fresh_look(tmp_path):
    """`OCR_REUSE_MAX = 3` looks in a row may reuse; the fourth request is a full saved look."""
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    for _ in range(navigate.OCR_REUSE_MAX):
        pilot.look()
    assert [cheap for cheap, _ in driver.looks] == [False, True, True, True]
    for step in (2, 3, 4):
        assert step_doc(tmp_path, step)["repeat_of"] == 1
    pilot.look()                                        # the fourth would-be reuse
    assert driver.looks[-1] == (False, True)
    assert "repeat_of" not in step_doc(tmp_path, 5)


def test_fresh_true_forces_the_ocr(tmp_path):
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    pilot.look(fresh=True)
    assert driver.looks == [(False, True), (False, True)]
    assert "repeat_of" not in step_doc(tmp_path, 2)


def test_confirm_on_never_presses_space_from_a_reused_frame(tmp_path):
    """L1 (audit-c1 M-2465): a reused frame's PNG is the *earlier* look's picture, so Space reads fresh.

    Red on the parent: `confirm_on` took the border and rail from the reused frame, and a 3x3 +40 blob
    was missed once by the digest. The press that changes state now pays one full look first."""
    driver = DigestDriver(FRANCHISE_LIST, digest="d1")
    pilot = make_pilot(tmp_path, driver,
                       highlight_reader=lambda frame, labels, spec: "TUNE-SPIKE")
    pilot.look()
    frame, screen = pilot.look()                        # same digest: the first frame is reused
    assert screen == "FRANCHISE_LIST" and getattr(frame, "reused", False) is True
    assert driver.looks[-1] == (True, False)            # the cheap look that proved it identical
    before = len(driver.looks)
    pilot.confirm_on("FRANCHISE_LIST", "TUNE-SPIKE")
    assert driver.looks[before] == (False, True)        # a full OCR look, not the reused picture
    assert driver.keys == ["space"]


def test_mu_pilot_hash_first_0_turns_reuse_off(tmp_path, monkeypatch):
    monkeypatch.setenv("MU_PILOT_HASH_FIRST", "0")
    assert navigate.hash_first_enabled() is False
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    pilot.look()
    assert driver.looks == [(False, True), (False, True)]


def test_the_hash_first_switch_is_one_constant():
    """The plan wants the default on, and one line to flip it (R1)."""
    assert navigate.HASH_FIRST is True
    assert navigate.hash_first_enabled({}) is True
    assert navigate.hash_first_enabled({"MU_PILOT_HASH_FIRST": "0"}) is False
    assert navigate.hash_first_enabled({"MU_PILOT_HASH_FIRST": "1"}) is True


def test_a_cheap_look_that_fails_falls_back_to_the_full_one(tmp_path):
    """An older driver that refuses `--no-save` must not end the run on an optimisation."""

    class NoCheap(DigestDriver):
        def call(self, cmd):
            if cmd[0] == "look" and "--no-save" in cmd:
                self.calls.append(list(cmd))
                return {"ok": False, "error": "unrecognised arguments"}
            return super().call(cmd)

    driver = NoCheap()
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    frame, screen = pilot.look()
    assert screen == "FRANCHISE_LIST"
    assert [cheap for cheap, _ in driver.looks] == [False, False]
    assert "repeat_of" not in step_doc(tmp_path, 2)


# ------------------------------------------------------------- the step JSON (§2.3)
def test_every_step_carries_t_timing_ms_and_transport(tmp_path, monkeypatch):
    monkeypatch.setitem(win._LAST_TRANSPORT, "transport", "daemon")
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    started = time.time()
    pilot.look()
    doc = step_doc(tmp_path, 1)
    assert isinstance(doc["t"], (int, float)) and started - 1 <= doc["t"] <= time.time()
    assert set(doc["timing_ms"]) == {"capture", "ocr", "save", "classify"}
    assert doc["timing_ms"]["capture"] == 5.0 and doc["timing_ms"]["ocr"] == 30.0
    assert doc["timing_ms"]["save"] == 7.0
    assert doc["timing_ms"]["classify"] >= 0.0
    assert doc["transport"] == "daemon"

    pilot.look()                                   # the reused step carries the same fields
    repeated = step_doc(tmp_path, 2)
    assert repeated["transport"] == "daemon"
    assert set(repeated["timing_ms"]) == {"capture", "ocr", "save", "classify"}
    assert repeated["repeat_of"] == 1


def test_transport_reporting_never_ends_a_look(tmp_path, monkeypatch):
    def boom():
        raise RuntimeError("no transport")

    monkeypatch.setattr(win, "transport_info", boom)
    pilot = make_pilot(tmp_path, DigestDriver())
    pilot.look()
    assert step_doc(tmp_path, 1)["transport"] is None


# --------------------------------------------------------- change-driven waits (§2.4)
def test_idle_waits_on_the_last_digest_through_the_daemon(tmp_path, monkeypatch):
    monkeypatch.setitem(win._LAST_TRANSPORT, "transport", "daemon")
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    pilot.idle(2.0)
    wait = [c for c in driver.calls if c[0] == "wait_change"][-1]
    assert wait[wait.index("--digest") + 1] == "d1"
    assert wait[wait.index("--timeout") + 1] == "2.0"
    assert pilot.slept == [], "a served wait_change is not also a sleep"


def test_idle_falls_back_to_a_sleep_on_a_driver_error(tmp_path, monkeypatch):
    monkeypatch.setitem(win._LAST_TRANSPORT, "transport", "bridge")
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    driver.wait_change_error = RuntimeError("the bridge dropped")
    pilot.idle(1.5)                                 # never raises
    assert pilot.slept == [1.5]


def test_idle_sleeps_when_the_transport_is_one_process_per_command(tmp_path, monkeypatch):
    monkeypatch.setitem(win._LAST_TRANSPORT, "transport", "spawn")
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    pilot.idle(1.0)
    assert not [c for c in driver.calls if c[0] == "wait_change"]
    assert pilot.slept == [1.0]


def test_idle_sleeps_without_a_digest(tmp_path, monkeypatch):
    monkeypatch.setitem(win._LAST_TRANSPORT, "transport", "daemon")
    pilot = make_pilot(tmp_path, DigestDriver())
    pilot.idle(1.0)                                 # no look yet: no digest to wait on
    assert not [c for c in pilot.driver.calls if c[0] == "wait_change"]
    assert pilot.slept == [1.0]


def test_idle_never_touches_the_digest_it_waited_on(tmp_path, monkeypatch):
    """The next look must see the change: a wait that updated `last_digest` would reuse stale OCR."""
    monkeypatch.setitem(win._LAST_TRANSPORT, "transport", "daemon")
    driver = DigestDriver()
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    assert pilot.last_digest == "d1"
    driver.digest = "d2"                            # the picture changed while waiting
    pilot.idle(1.0)
    assert pilot.last_digest == "d1"
    pilot.look()
    assert driver.looks[-1] == (False, True)        # a full look, not a reuse of the old frame


def test_wait_for_idles_instead_of_a_fixed_sleep(tmp_path, monkeypatch):
    monkeypatch.setitem(win._LAST_TRANSPORT, "transport", "daemon")
    driver = DigestDriver(UNREADABLE)
    pilot = make_pilot(tmp_path, driver)
    with pytest.raises(navigate.Stuck):
        pilot.wait_for(["FRANCHISE_LIST"], timeout=2, poll=1.0)
    assert [c for c in driver.calls if c[0] == "wait_change"], "wait_for waits on the picture"


def test_settle_idles_instead_of_a_fixed_sleep(tmp_path, monkeypatch):
    monkeypatch.setitem(win._LAST_TRANSPORT, "transport", "daemon")
    driver = DigestDriver(UNREADABLE)
    pilot = make_pilot(tmp_path, driver)
    pilot.look()
    pilot._settle("FRANCHISE_LIST", timeout=2, poll=1.0)
    assert [c for c in driver.calls if c[0] == "wait_change"], "_settle waits on the picture"
