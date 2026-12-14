"""builder-229: the 2026-12-14 load-path bounce after the band fix (M-4891, from M-4890/M-4892).

Offline only. The load-bearing frames of the failed P0 rerun are copied verbatim into
`tests/fixtures/pilot_lv/` (JSON + PNG, the JSON's `png` path rewritten), so the tests never read a
run directory:

* `load_list_0005.*` — CURRENT FRANCHISES with TUNE-FATBASE outlined (the tile was right; the same
  frames in the runs that loaded).
* `load_landing_0007.*` — the FRANCHISE_LANDING the intentional list -> main-menu -> list round trip
  reached (JR's 2026-11-10 rebuild rule), footer `EXIT`.
* `load_fell_back_landing_0012.*` — the FRANCHISE_LANDING the tile's Space fell back to instead of
  starting a load.
* `load_exit_madden_0013.*` — EXIT MADDEN? one look later, with no key pressed by the pilot.

**What the evidence says** (audit-cp M-4892, reproduced here): the week-band reader is not involved
(`read_header` is None on every one of these frames), the list -> landing -> list round trip is the
normal refresh, and the tile at 0005 is the right one. The run splits after the tile's Space: the
good runs show PROGRESSION_WARNING, this one the landing page and then EXIT MADDEN?. One Back on
the list gives the landing; one Back there opens EXIT MADDEN? — and the pilot's automatic Back does
not fire on either screen (`unknown_back` / `back_on_timeout` are not set). A stray or repeated key
is possible and the old step log could not tell.

**The fix, two parts, no retry and no header change:**
1. `Pilot` records every key it sends, with its time, in the step log and `keys.jsonl`
   (`_log_key`), so a key at the load's moment that is not listed came from outside the pilot.
2. `jobs._await_load_start` takes the frame right after the tile's Space and stops at once, naming
   the screen, when a load lands back on FRANCHISE_LANDING (or stays on FRANCHISE_LIST) instead of
   the old 60 s wait that drifted onto EXIT MADDEN?. It presses nothing (one Back on the landing is
   EXIT MADDEN?).
"""
import json
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import jobs
from tools.madden_pilot.navigate import Pilot, Stuck
from tools.madden_pilot.screens import Frame, border_highlight, classify, load_catalog

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_lv"
TILES = ("TUNE-FATBASE", "TUNE-FATBASE-AUTOSAVE", "TUNE-RPLY", "TUNE-RPLY-A")
FRAMES = {
    "FRANCHISE_LIST": "load_list_0005",
    "FRANCHISE_LANDING": "load_landing_0007",
    "EXIT_MADDEN": "load_exit_madden_0013",
}


def fixture_doc(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def fixture_frame(name):
    """A saved look as a `screens.Frame`: its own words, lines, PNG and size."""
    doc = fixture_doc(name)
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


@pytest.fixture(autouse=True)
def no_real_notice(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


# ---------------------------------------------------------------- the preserved frames themselves
@pytest.mark.parametrize("name", ["load_list_0005", "load_landing_0007",
                                  "load_fell_back_landing_0012", "load_exit_madden_0013"])
def test_the_preserved_frames_classify_as_the_run_recorded_them(name):
    doc = fixture_doc(name)
    assert classify(fixture_frame(name), CAT) == doc["screen"]


@pytest.mark.parametrize("name", ["load_list_0005", "load_landing_0007",
                                  "load_fell_back_landing_0012", "load_exit_madden_0013"])
def test_the_band_reader_does_not_read_a_menu_frame_as_a_hub(name):
    """audit-cp M-4892 1: the week-band fix is not involved — no menu/list frame carries a header."""
    assert jobs.read_header(fixture_frame(name)) is None


def test_the_list_frame_outlines_the_tile_the_run_confirmed():
    """The tile was right at 0005 (`TUNE-FATBASE`), as in the runs that loaded (audit-cp M-4892 3)."""
    assert border_highlight(fixture_frame("load_list_0005"), list(TILES), reach=0.075) == "TUNE-FATBASE"


def test_the_fell_back_landing_is_one_back_from_exit_madden():
    """The landing page's own footer reads EXIT, and one look later the run was on EXIT MADDEN?.

    That is why nothing may be pressed after the tile's Space falls back there: a Back would open
    the dialog the pilot must never touch.
    """
    landing = fixture_frame("load_fell_back_landing_0012")
    assert landing.has("EXIT")
    assert CAT["screens"]["EXIT_MADDEN"]["confirm_ok"] == []
    assert "up" in CAT["screens"]["EXIT_MADDEN"]["forbidden_keys"]


# ---------------------------------------------------------------- the replay of the bounce
class BounceMadden:
    """The recorded load bounce, served from the preserved frames (M-4891).

    Landing -> CURRENT FRANCHISES through CREATE / LOAD; Back on the list returns the landing (the
    measured route); the tile's Space *this time* returned the landing page (`…0012`) instead of a
    load, and the next look shows EXIT MADDEN? (`…0013`) with no key — the recorded drift.
    """

    def __init__(self):
        self.screens = {
            "FRANCHISE_LIST": fixture_frame("load_list_0005"),
            "FRANCHISE_LANDING": fixture_frame("load_landing_0007"),
            "EXIT_MADDEN": fixture_frame("load_exit_madden_0013"),
        }
        self.fell_back_frame = fixture_frame("load_fell_back_landing_0012")
        self.screen = "FRANCHISE_LANDING"
        self.highlight = "CONTINUE"
        self.fell_back = False
        self.bounced = False
        self.bounce_landing = 0
        self.t = 0.0
        self.keys = []
        self.key_log = []
        self.exit_keys = 0

    # the driver interface the Pilot calls
    def clock(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(float(seconds), 0.01)

    def call(self, cmd):
        op = cmd[0]
        if op == "windows":
            return {"ok": True, "windows": [{"title": "Madden NFL 27", "pid": 1,
                                              "minimized": False, "exe": "Madden27.exe"}]}
        if op == "focus":
            return {"ok": True, "hwnd": 1}
        if op == "look":
            if self.bounce_landing:
                self.bounce_landing -= 1          # the landing frame right after the Space (0012)
            elif self.bounced and self.screen == "FRANCHISE_LANDING":
                self.screen = "EXIT_MADDEN"       # the recorded drift: no key, one look later (0013)
            frame = self.fell_back_frame if (self.screen == "FRANCHISE_LANDING" and self.fell_back) \
                else self.screens[self.screen]
            return {"ok": True, "png": frame.png, "size": [1920, 1080], "words": frame.words}
        if op == "key":
            name = cmd[cmd.index("--name") + 1]
            times = int(cmd[cmd.index("--times") + 1]) if "--times" in cmd else 1
            self.keys.append(name)
            self.key_log.append({"name": name, "screen": self.screen, "at": round(self.t, 2)})
            for _ in range(times):
                self.on_key(name)
            return {"ok": True, "name": name, "sent": times}
        return {"ok": True}

    def on_key(self, name):
        if self.screen == "FRANCHISE_LANDING":
            if name == "right" and self.highlight == "CONTINUE":
                self.highlight = "CREATE / LOAD"
            elif name == "space" and self.highlight == "CREATE / LOAD":
                self.screen = "FRANCHISE_LIST"
                self.highlight = "TUNE-FATBASE"
            elif name == "backspace":
                self.screen = "EXIT_MADDEN"       # Back on the landing is EXIT (the footer)
        elif self.screen == "FRANCHISE_LIST":
            if name == "backspace":
                self.screen = "FRANCHISE_LANDING"
                self.highlight = "CONTINUE"
            elif name == "space":
                # The tile's Space did not start a load: the landing page came back (0012).
                self.screen = "FRANCHISE_LANDING"
                self.highlight = "CONTINUE"
                self.fell_back = True
                self.bounced = True
                self.bounce_landing = 1
        elif self.screen == "EXIT_MADDEN":
            self.exit_keys += 1


def make_pilot(tmp_path, fake):
    return Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight)


def test_a_tile_load_that_falls_back_to_the_landing_stops_at_once_and_presses_nothing(tmp_path):
    """Red on `44654d8b`: the old code waited 60 s and the run ended on EXIT MADDEN?."""
    fake = BounceMadden()
    pilot = make_pilot(tmp_path, fake)
    with pytest.raises(Stuck) as stop:
        jobs._load_franchise(pilot, "TUNE-FATBASE", save="CAREER-TUNE-FATBASE",
                             folder=tmp_path / "saves")
    reason = str(stop.value)
    assert "did not start a load" in reason and "FRANCHISE_LANDING" in reason, reason
    assert "TUNE-FATBASE" in reason
    # The recorded drift: EXIT MADDEN? is never reached and never pressed.
    assert fake.exit_keys == 0 and fake.screen == "FRANCHISE_LANDING"
    # Nothing was sent after the tile's Space, and it was the only Space on the list.
    confirms = [entry for entry in fake.key_log if entry["screen"] == "FRANCHISE_LIST"
                and entry["name"] == "space"]
    assert len(confirms) == 1, fake.key_log
    assert fake.key_log[-1] is confirms[0], fake.key_log
    # Stopped at the landing's frame, not after the old 60 s wait.
    assert fake.t < 20, fake.t


def test_the_key_log_names_every_press_with_its_time_and_the_step_that_followed_it(tmp_path):
    """audit-cp M-4892: a key the pilot did not send must be provable, not suspected."""
    fake = BounceMadden()
    pilot = make_pilot(tmp_path, fake)
    with pytest.raises(Stuck):
        jobs._load_franchise(pilot, "TUNE-FATBASE", save="CAREER-TUNE-FATBASE",
                             folder=tmp_path / "saves")

    # `keys.jsonl` carries every key as it was sent, with a wall-clock time.
    lines = [json.loads(line) for line in (tmp_path / "keys.jsonl").read_text().splitlines()]
    assert len(lines) == len(pilot.key_log) == len(fake.keys)
    assert all(isinstance(entry["at"], float) for entry in lines)
    confirm = [entry for entry in lines if entry.get("confirm")]
    assert confirm and confirm[-1]["screen"] == "FRANCHISE_LIST"
    assert confirm[-1]["key"] == "space"

    # The step JSON written for the frame right after that Space carries it, so the record is in
    # the step log too (the file a reader opens after a hand-back).
    steps = sorted((tmp_path / "steps").glob("*.json"))
    after = [doc for doc in map(lambda p: json.loads(p.read_text()), steps)
             if any(key.get("confirm") and key.get("screen") == "FRANCHISE_LIST"
                    for key in doc.get("keys") or [])]
    assert len(after) == 1, [doc.get("step") for doc in after]
    assert after[0]["screen"] == "FRANCHISE_LANDING"
    tile_space = [key for key in after[0]["keys"]
                  if key.get("confirm") and key.get("screen") == "FRANCHISE_LIST"][-1]
    assert tile_space["key"] == "space" and tile_space["times"] == 1


def test_the_loader_does_not_press_back_inside_the_fell_back_landing(tmp_path):
    """`_leave_to_main_menu` on the landing reads its own rail words and stops: no Back, no EXIT."""
    fake = BounceMadden()
    fake.screen = "FRANCHISE_LANDING"
    fake.fell_back = True
    pilot = make_pilot(tmp_path, fake)
    assert jobs._leave_to_main_menu(pilot) == "FRANCHISE_LANDING"
    assert fake.keys == [] and fake.screen == "FRANCHISE_LANDING"
