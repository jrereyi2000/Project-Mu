"""P8-12's two live findings from the 2026-11-13 audit (fixpilot-lv1-lv2), offline.

Fixtures are `audit-cp`'s own saved frames, copied verbatim from `data/pilot_runs/` (git-ignored)
into `tests/fixtures/pilot_lv/` so the tests never read a run directory at run time. Only each
JSON's `png` path is rewritten to point at the copy:

* `hub_week_band_l3b_0001.*` — `2026-11-13_audit-cp_L3b_kickoff/steps/0001_HUB_WEEKLY.*`, a look
  whose OCR reads `2026.` and `WEEK` with **no digit word** (one of the three L3 hand-backs).
* `hub_week_band_l1_0030.*` — `2026-11-13_audit-cp_L1_boot/steps/0030_HUB_WEEKLY.*`, the one look
  in six that did read `2026 WEEK 3`.
* `title_l0_0001.*` — `2026-11-13_audit-cp_L0_quit/steps/0001_UNKNOWN.*`, the title screen reading
  `OMADDEN±27` / `PRESS ANY BUTTON` / `PROFILE UNAVAILABLE`; the run recorded it as UNKNOWN and
  `quit` burned 21 looks on it with zero keys.

The frames the recheck added (audit M-1395, LV1 F1 and LV2 F2), copied the same way:

* `hub_overlay_0168.*`, `hub_under_overlay_0167.*`, `preseason_overlay_0016.*` and
  `load_under_overlay_0149.*` — the four frames whose pixels the first fix read the sim overlay's
  own digits from (`2026-11-12_202623_sim-season/steps/0168_UNKNOWN` and `0167_HUB_WEEKLY`,
  `2026-11-10_133905_advance/steps/0016_UNKNOWN`,
  `2026-11-10_024158_sim-season/steps/0149_TITLE_SCREEN`). Their PNGs are needed: the overlay's
  digits are what the band matched.
* `preseason_overlay_0015.json` and `hub_week18_0169.json` — the same overlay class
  (`2026-11-10_134022_advance/steps/0015_UNKNOWN`) and the settled week-18 hub the replay ends on
  (`2026-11-12_202623_sim-season/steps/0169_HUB_WEEKLY`); classification and `_WEEK_RE` read them
  from the OCR words, so they carry no PNG.
* `lv2_news_center.json`, `lv2_team_intro.json`, `lv2_ingame_logo.json` — the three load-screen
  classes the `*MADDEN*` wildcard also matched (the franchise-load News Center, the
  `CAROLINA PANTHERS` team intro, an in-game quit flow's logo frame) — and
  `lv2_title_no_button.json`, the older title whose button sits below the captured area
  (`MADDEN`, no `PRESS ANY BUTTON`). Classification needs words and lines only.
* `lv2_changed_frames.json` — every one of the 65 frames the first fix changed the class of, as
  OCR words and lines, so the audit's own acceptance test can be replayed offline: the 28 with
  `PRESS ANY BUTTON` are the title, the other 37 are not.

Both fixtures are the same week-3 save (`CAREER-TUNE-BOOTA`), and the band is pixel-identical in
the two PNGs: the digit is on screen in both — the L3b look simply lost it in OCR.
"""
import contextlib
import io
import json
import re
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import header_band, jobs
from tools.madden_pilot.__main__ import ScriptedMadden
from tools.madden_pilot.navigate import Forbidden, Pilot, Stuck
from tools.madden_pilot.screens import UNKNOWN, Frame, border_highlight, classify, load_catalog

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_lv"


def fixture_frame(name):
    """The saved look as a `screens.Frame`: its own words, lines, PNG and size."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


# ---------------------------------------------------------------- LV1 [MED]
def test_the_week_digit_is_read_from_the_header_band_on_both_saved_frames():
    """LV1: the lone week digit is dropped by OCR on most looks, so `--to kickoff` hands back.

    The fix reads the digit from a cropped, upscaled look at the header band of the frame's own
    PNG (right of the `WEEK` word), and `_WEEK_RE` is not widened: on the L3b look the OCR words
    hold no digit at all, and the week must still read 3 — as it does on the L1 look, where OCR
    did read it. Both frames are this save's week 3.
    """
    lost, misread = fixture_frame("hub_week_band_l3b_0001"), fixture_frame("hub_week_band_l1_0030")

    # the failed look really has no digit word for the reader to fall back on: its header line
    # carries the year and WEEK and nothing after it (a news line's "Week 2" is another week, and
    # `_WEEK_RE` never takes a week without the year beside it)
    header = next(line for line in lost.lines if line.upper().startswith("2026"))
    assert not re.search(r"20\d\d\W*WEEK\s*[0-9IL|!O]{1,2}\b", header.upper())
    assert "WEEK" in header.upper()

    assert jobs.read_header(lost) == {"year": 2026, "phase": "WEEK", "week": 3}
    assert jobs.read_header(misread) == {"year": 2026, "phase": "WEEK", "week": 3}


def test_the_header_band_never_reads_a_number_that_is_not_the_week():
    """The band read is anchored on the `WEEK` word, so it cannot take 2026, a news-line week or a
    postseason phase for the week, and an unsure glyph is no read at all."""
    # a postseason header ("2026. WILD CARD") has no bare WEEK word: nothing is read from pixels
    wildcard = Frame(str(FIXTURES / "hub_week_band_l3b_0001.png"),
                     [{"text": "2026.", "box": [229, 147, 38, 16], "line": 0},
                      {"text": "WILD", "box": [271, 147, 40, 16], "line": 0},
                      {"text": "CARD", "box": [315, 147, 40, 16], "line": 0}])
    assert header_band.read_band_header(wildcard) is None
    assert jobs.read_header(wildcard) == {"year": 2026, "phase": "WILD CARD", "week": None}

    # a WEEK word with an empty cell after it (nothing drawn where the digit would be): no read,
    # so the caller keeps its hand-back instead of inventing a week
    blank = Frame(str(FIXTURES / "hub_week_band_l3b_0001.png"),
                  [{"text": "2026.", "box": [229, 147, 38, 16], "line": 0},
                   {"text": "WEEK", "box": [1160, 950, 36, 16], "line": 0}])
    assert header_band.digits_from_band(blank.png, [229, 147, 38, 16], [1160, 950, 36, 16]) is None
    assert jobs.read_header(blank) is None


# ---------------------------------------------------------------- M-1790 [MED]
def test_a_mangled_week_digit_is_read_from_its_own_cell():
    """M-1790: the live week-4 hub's digit came back as `a` — `2026: WEEK a` — and the phase
    reader took `WEEK A` for a phase of its own, so `boot-game` stopped "the franchise is at WEEK
    A, not a regular-season game week" on a regular-season week and handed back
    (`data/pilot_runs/2026-11-16_135843_boot-game`, `CAREER-TUNE-BOOTA` at 2026 week 4).

    The frame is that run's own look. OCR put one glyph in the digit's cell, so the band reads the
    cell's pixels exactly as it does a dropped digit, and the header is a regular-season week."""
    frame = fixture_frame("hub_week4_mangled_0022")

    header = next(line for line in frame.lines if line.upper().startswith("2026"))
    assert header == "2026: WEEK a" and not re.search(r"20\d\d\W*WEEK\s*[0-9IL|!O]{1,2}\b", header.upper())
    assert header_band.anchor(frame)[0] is not None           # the mangled glyph anchors
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": 4}


def test_a_week_phase_with_a_mangled_digit_is_never_a_phase():
    """The old reader returned `{"phase": "WEEK A"}` for those words, which every caller reads as
    a postseason-style phase and stops on. With no pixels to read the cell from (a frame saved
    without its PNG) the answer is an **unproven WEEK header** — never a phase named `WEEK A`, and
    never None, which `_verify_loaded` accepted against any save (audit-c1 M-4342 N2)."""
    words = [{"text": "2026:", "box": [242, 144, 37, 16], "line": 0},
             {"text": "WEEK", "box": [283, 144, 36, 16], "line": 0},
             {"text": "a", "box": [322, 144, 7, 16], "line": 0}]
    assert jobs.read_header(Frame(None, words, ["2026: WEEK a"])) == {
        "year": 2026, "phase": "WEEK", "week": None}


def test_a_colon_header_is_band_read_now():
    """JR's 2026-12-10 decision (M-4373): a colon header whose digit word OCR dropped is read
    from the band like the period form, instead of being left unproven.

    The preseason hub draws the same `2027: WEEK 3` header, so the words never decide the phase:
    the band reads the digit cell's pixels, and `_verify_loaded` still compares against the save,
    which is the only thing that can say PRESEASON. The recheck's own synthetic shape (the mangled
    fixture's boxes over a frame that draws WEEK 4) reads 4, and the tracked `2026: WEEK` frame
    that draws a 4 reads 4 too."""
    png = str(FIXTURES / "hub_week4_mangled_0022.png")
    dropped = Frame(png, [{"text": "2026:", "box": [242, 144, 37, 16], "line": 0},
                          {"text": "WEEK", "box": [283, 144, 36, 16], "line": 0}],
                    ["2026: WEEK"])
    assert header_band.anchor(dropped) != (None, None)
    assert header_band.read_band_header(dropped) == {"year": 2026, "phase": "WEEK", "week": 4}
    assert jobs.read_header(dropped) == {"year": 2026, "phase": "WEEK", "week": 4}

    tracked = fixture_frame("hub_week_weekless_quit_0001")      # draws 2026 WEEK 4
    assert jobs.read_header(tracked) == {"year": 2026, "phase": "WEEK", "week": 4}


def test_a_colon_header_accepts_the_right_preseason_save_and_stops_on_a_wrong_week():
    """The 23 preseason hubs' shape: the header draws `2027: WEEK 3` and the save is PRESEASON.

    The band read makes the header a WEEK 3 read, but a PRESEASON save has no WEEK phase to
    compare, so the right save is accepted; a save at a different regular-season week is not the
    hub's save and stops (proved tile and unproved tile)."""
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_preseason_colon_0030")       # the p5loopd PRESEASON_2 stop
    head = jobs.read_header(frame)
    assert head == {"year": 2027, "phase": "WEEK", "week": 3}

    for proved in ("TUNE-X", ""):
        ok = []
        pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=proved,
                   stop=lambda msg, *a, **kw: ok.append(msg))
        jobs._verify_loaded(pilot, "CAREER-TUNE-X", Path("/nonexistent"), head=head,
                            disk={"year": 2027, "phase": "PRESEASON", "week": None})
        assert ok == [], (proved, ok)

        stopped = []
        pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=proved,
                   stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot, "CAREER-TUNE-X", Path("/nonexistent"), head=head,
                            disk={"year": 2027, "phase": "WEEK", "week": 17})
        assert stopped and stopped[0][1] is True, (proved, stopped)


def test_a_word_after_WEEK_is_a_sentence_not_a_digit_cell():
    """Only one single-character token may stand in the digit's cell: a real word after WEEK is a
    sentence (the sim overlay's, a news line's), and neither the anchor nor the band takes it."""
    png = str(FIXTURES / "hub_week4_mangled_0022.png")
    sentence = Frame(png, [{"text": "2026.", "box": [242, 144, 37, 16], "line": 0},
                           {"text": "WEEK", "box": [283, 144, 36, 16], "line": 0},
                           {"text": "OF", "box": [322, 144, 20, 16], "line": 0},
                           {"text": "FOOTBALL", "box": [346, 144, 70, 16], "line": 0}],
                     ["2026. WEEK OF FOOTBALL"])
    assert header_band.anchor(sentence) == (None, None)
    assert jobs.read_header(sentence) is None


# ---------------------------------------------------------------- LV1 [HIGH, recheck F1]
@pytest.mark.parametrize("name", ["hub_overlay_0168", "preseason_overlay_0016",
                                  "preseason_overlay_0015", "load_under_overlay_0149"])
def test_the_sim_overlay_sentence_is_never_a_week_header(name):
    """F1: `Simulating <year> <phase> Week N` is the overlay's own sentence, not the header.

    The first fix anchored on any OCR line carrying a year and the word `WEEK`, so it matched
    this sentence and template-matched the overlay's own digits: `Simulating 2027 Preseason
    Week 3` read as regular-season WEEK 3, and the week-17→18 advance read 17. None of these
    frames is a settled hub, so none of them reads at all — the caller waits for the next look.
    """
    assert jobs.read_header(fixture_frame(name)) is None


def test_a_hub_frame_still_under_the_overlay_is_not_read_as_the_week_before_it():
    """F1's live consequence: `2026-11-12_202623_sim-season`'s advance from week 17 came back on
    0167, a HUB_WEEKLY frame still under the overlay. The first fix read it as WEEK 17, so the
    next settled read (0169, `2026: WEEK 18`) equalled it and the season stopped Stuck with "the
    header didn't move the week off". A frame mid-advance is no read at all."""
    frame = fixture_frame("hub_under_overlay_0167")
    assert frame.has("WEEK 17") and frame.has("ADVANCING")      # the overlay really is on it
    assert jobs.read_header(frame) is None


def test_the_band_is_only_for_the_header_line_itself():
    """The anchor is not "a line with a year and the word Week": the year has to sit right before
    a bare `WEEK` that ends the line. A sentence with words between them, or a line where OCR did
    read the digit, anchors nothing — so the band can never take a number that is not the week."""
    png = str(FIXTURES / "hub_week_band_l3b_0001.png")
    sentence = Frame(png, [{"text": "Simulating", "box": [100, 890, 90, 20], "line": 0},
                           {"text": "2026", "box": [309, 903, 51, 16], "line": 0},
                           {"text": "Week", "box": [539, 903, 59, 16], "line": 0},
                           {"text": "17", "box": [601, 903, 20, 16], "line": 0}])
    assert header_band.anchor(sentence) == (None, None)
    assert header_band.read_band_header(sentence) is None

    read_digit = Frame(png, [{"text": "2026.", "box": [229, 147, 38, 16], "line": 0},
                             {"text": "WEEK", "box": [271, 147, 36, 16], "line": 0},
                             {"text": "3", "box": [311, 147, 6, 16], "line": 0}])
    assert header_band.anchor(read_digit) == (None, None)       # OCR's digit is believed
    assert jobs.read_header(read_digit) == {"year": 2026, "phase": "WEEK", "week": 3}


class Replay:
    """A pilot that replays saved looks in order (look/goto each take the next one)."""

    def __init__(self, names):
        self.names = list(names)
        self.seq = [(fixture_frame(name),
                     json.loads((FIXTURES / f"{name}.json").read_text())["screen"])
                    for name in self.names]
        self.i = -1
        self.unknown_limit = 3
        self.keys = []
        self.frame = self.screen = None

    def _next(self):
        self.i = min(self.i + 1, len(self.seq) - 1)
        self.frame, self.screen = self.seq[self.i]
        return self.frame, self.screen

    def look(self):
        return self._next()

    def goto(self, target, **kw):
        return self._next()[0]

    def press(self, key, **kw):
        self.keys.append(key)

    def stop(self, msg, kind):
        raise kind(msg)


def test_week_now_after_the_week17_advance_reads_week18_and_never_the_overlay():
    """The recheck's replay, end to end: the first look is the overlay (no read), the fallback
    look is the settled hub, `2026: WEEK 18`. Reading the overlay as 17 is the Stuck F1 names."""
    head = jobs._week_now(Replay(["hub_overlay_0168", "hub_week18_0169"]),
                          allow_unreadable=True)
    assert head == {"year": 2026, "phase": "WEEK", "week": 18}, head


# ---------------------------------------------------------------- LV2 [LOW]
def test_quit_from_the_saved_title_frame_does_not_stop_on_unknown(tmp_path, notices, monkeypatch):
    """LV2: the title (`OMADDEN±27 / PRESS ANY BUTTON / PROFILE UNAVAILABLE`) was uncatalogued, so
    `quit` saw 21 UNKNOWN looks, pressed nothing and stopped (exit 1).

    Driven from the audit's own saved words: the title classifies, and `quit` now walks JR's route
    off it (M-1413 §1) — PRESS ANY BUTTON to the main menu, then the catalogue to CURRENT
    FRANCHISES. Nothing is loaded, so `quit` stays false and Madden is not closed: the desktop
    exit (`EXIT MADDEN`'s YES) is never chosen.
    """
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    saved = json.loads((FIXTURES / "title_l0_0001.json").read_text())

    class SavedTitle(ScriptedMadden):
        """The audit's title frame until a key is pressed, then the catalog's own routing."""

        def call(self, cmd):
            if cmd[0] == "look" and self.screen == "TITLE_SCREEN":
                self.looks += 1
                return {"ok": True, "png": str(FIXTURES / saved["png"]), "size": [1920, 1080],
                        "words": saved["words"]}
            return super().call(cmd)

    fake = SavedTitle(CAT, start="TITLE_SCREEN", tiles=("TUNE-X",), out=lambda s: None)
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    out = jobs.quit_franchise(pilot)

    assert out["status"] == "ok", out                 # not "stopped" on UNKNOWN
    assert out["screen"] == "FRANCHISE_LIST" and out["quit"] is False and out["loaded"] is False
    assert out["quit_route"] == "title" and out["start_screen"] == "TITLE_SCREEN"
    assert "nothing loaded" in out["why"]
    assert fake.keys[0] == "space"                    # the title's PRESS ANY BUTTON

    # the saved words classify as the title, and the run recorded TITLE_SCREEN, not UNKNOWN
    assert classify(Frame(None, saved["words"], saved["lines"]), CAT) == "TITLE_SCREEN"
    steps = sorted((tmp_path / "steps").glob("*_*.json"))
    assert steps and json.loads(steps[0].read_text())["screen"] == "TITLE_SCREEN"
    assert UNKNOWN not in {json.loads(p.read_text())["screen"] for p in steps}


@pytest.mark.parametrize("name,what", [
    ("lv2_news_center", "the franchise-load News Center screen (O MADDEN021 / News Center)"),
    ("lv2_team_intro", "the team-intro load (CAROLINA PANTHERS / OMADDEN$)"),
    ("lv2_ingame_logo", "an in-game quit flow's logo frame (O MADDENOn)"),
])
def test_a_load_screen_that_draws_the_logo_is_not_the_title_screen(name, what):
    """F2: the `*MADDEN*` wildcard matched the load screens that draw the same logo — 37 of the
    65 frames it added — and `_sim_one_week` ends its wait on any screen but ADVANCE_MENU, so a
    logo frame ended a sim wait early. The title's own control (PRESS ANY BUTTON) or a logo OCR
    read as a clean whole word is what says "title" now."""
    assert classify(fixture_frame(name), CAT) != "TITLE_SCREEN", what


def test_the_title_still_reads_with_its_prompt_and_with_a_clean_logo():
    """The two shapes that ARE the title: the audit's frame with PRESS ANY BUTTON, and the older
    capture whose button sits below the captured client area (`MADDEN` alone) — the second one is
    why PRESS ANY BUTTON cannot be a hard requirement."""
    assert classify(fixture_frame("title_l0_0001"), CAT) == "TITLE_SCREEN"
    assert "PRESS ANY BUTTON" in fixture_frame("title_l0_0001").text
    assert classify(fixture_frame("lv2_title_no_button"), CAT) == "TITLE_SCREEN"
    assert "PRESS ANY BUTTON" not in fixture_frame("lv2_title_no_button").text


def test_every_frame_the_first_fix_reclassified_is_now_right():
    """The audit's own acceptance replay, offline: all 65 frames the first fix changed.

    The 28 that carry PRESS ANY BUTTON are the title; the other 37 (the News Center loads, the
    team intro, the in-game logo frames) are not. Counted here so a later catalog edit that
    re-widens the wildcard fails one named test instead of nothing."""
    rows = json.loads((FIXTURES / "lv2_changed_frames.json").read_text())
    assert len(rows) == 65, len(rows)
    titled = [r for r in rows if "PRESS ANY BUTTON" in " | ".join(r["lines"]).upper()]
    rest = [r for r in rows if r not in titled]
    assert len(titled) == 28 and len(rest) == 37, (len(titled), len(rest))
    for row in titled:
        assert classify(Frame(None, row["words"], row["lines"]), CAT) == "TITLE_SCREEN", row["file"]
    for row in rest:
        assert classify(Frame(None, row["words"], row["lines"]), CAT) != "TITLE_SCREEN", row["file"]


# ---------------------------------------------------------------- LV2 finding 1 (audit-11, HIGH)
def test_the_sim_overlay_frame_is_no_longer_the_title():
    """F1's second saved frame: a hub under `Simulating … ADVANCING TO NEXT WEEK` read as the title.

    `SIMULATING` and `ADVANCING` join TITLE_SCREEN's `none` list, so the overlay sentence alone
    settles it — no key can be pressed there."""
    frame = fixture_frame("load_under_overlay_0149")
    assert frame.has("ADVANCING") and frame.has("MADDEN")
    assert classify(frame, CAT) != "TITLE_SCREEN"


def test_the_easports_load_frame_still_reads_as_the_title_so_the_prompt_is_the_guard():
    """F1's first saved frame CANNOT be told apart by words: `EASPORTS / O MADDEN$27` carries the
    logo and none of the hub's words, so it still classifies TITLE_SCREEN (adding a word that
    excluded it would exclude a real title too). What stops the Space is `confirm_needs`: the
    frame has no PRESS ANY BUTTON / PROFILE UNAVAILABLE, so `confirm_on` refuses."""
    frame = fixture_frame("lv2_load_easports")
    assert classify(frame, CAT) == "TITLE_SCREEN"
    assert not frame.has("PRESS ANY BUTTON") and not frame.has("PROFILE UNAVAILABLE")
    spec = CAT["screens"]["TITLE_SCREEN"]
    assert spec["confirm_needs"] == ["PRESS ANY BUTTON", "PRESS BUTTON", "PROFILE UNAVAILABLE"]


class MisreadTitle(ScriptedMadden):
    """A loaded franchise whose first looks read as the pin's misread title frame.

    `frames` looks return `lv2_load_easports`' words; after that the fake behaves normally from
    `start`. `keys_at` records how many keys the run had pressed when the real screen came back."""

    def __init__(self, *args, frames=3, **kwargs):
        super().__init__(*args, **kwargs)
        self.misread = json.loads((FIXTURES / "lv2_load_easports.json").read_text())
        self.frames = frames
        self.keys_at = None

    def call(self, cmd):
        if cmd[0] == "look" and self.frames > 0:
            self.frames -= 1
            self.looks += 1
            if self.frames == 0:
                self.keys_at = len(self.keys)
            return {"ok": True, "png": None, "size": [1920, 1080], "words": self.misread["words"]}
        return super().call(cmd)


def test_quit_on_a_misread_title_never_presses_space_and_quits_the_franchise(tmp_path, notices, monkeypatch):
    """F1 (a): the audit's repro. `quit --franchise TUNE-X` on three load-frame looks and then
    HUB_WEEKLY used to press Space on the hub, walk Back > YES and quit the franchise while
    reporting `quit: false, loaded: false`.

    Now nothing is pressed while the frame is held (`_boot_holds`), the prompt guard means a
    logo-only frame gets no Space, and a hub behind it quit through the normal route — reported
    as `quit: true`, because that is what happened."""
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    fake = MisreadTitle(CAT, start="HUB_WEEKLY", tiles=("TUNE-X",), out=lambda s: None, frames=3)
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    out = jobs.quit_franchise(pilot, franchise="TUNE-X")

    assert fake.keys_at == 0, fake.keys                 # no key before the hub was really on screen
    assert out["status"] == "ok" and out["quit"] is True, out
    assert out["screen"] == "FRANCHISE_LIST" and out["franchise"] == "TUNE-X", out
    assert fake.screen == "FRANCHISE_LIST"
    assert all(entry["screen"] != "TITLE_SCREEN" for entry in fake.key_log if entry["name"] == "space"), \
        fake.key_log                                   # no Space was ever pressed on the misread frame


def test_leave_franchise_on_a_misread_title_quits_it_and_says_so(tmp_path, notices, monkeypatch):
    """F1 (b): the same repro through `_leave_franchise`, whose result was `quit: false` too."""
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    fake = MisreadTitle(CAT, start="HUB_GAMEDAY", tiles=("TUNE-X",), out=lambda s: None, frames=4)
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    pilot.look()                                       # the job reads the frame before it decides
    out = jobs._leave_franchise(pilot, "CAREER-TUNE-X")
    assert fake.keys_at == 0, fake.keys
    assert out["quit"] is True and out["quit_route"] == "route", out
    assert out["end_screen"] == "FRANCHISE_LIST", out


def test_quit_to_menu_on_a_non_tune_franchise_sends_no_key_before_the_hub(tmp_path, notices, monkeypatch):
    """F1 (c): `_quit_to_menu` dropped `allow_quit`, so its `_quit_now` stopped Forbidden after a
    blind Space on the hub. No key goes out before the screen is really classified."""
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    left, seen = [], {}
    monkeypatch.setattr(jobs, "_leave_to_main_menu", lambda pilot: left.append(pilot.screen) or "MAIN_MENU")
    real_quit_now = jobs._quit_now
    monkeypatch.setattr(jobs, "_quit_now",
                        lambda pilot, **kw: seen.update(real_quit_now(pilot, **kw)) or seen)
    fake = MisreadTitle(CAT, start="HUB_WEEKLY", tiles=("CAREER-MU2026",), out=lambda s: None, frames=3)
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    jobs._quit_to_menu(pilot, franchise="CAREER-MU2026")
    assert fake.keys_at == 0, fake.keys                 # nothing pressed on the misread frame
    assert seen["quit"] is True and seen["screen"] == "FRANCHISE_LIST", seen
    assert left == ["FRANCHISE_LIST"]


def test_a_logo_only_title_frame_gets_no_space_and_stops_truthfully(tmp_path, notices, monkeypatch):
    """F1 (3): the prompt is the evidence. A frame matching only on the logo (no PRESS ANY BUTTON,
    no PROFILE UNAVAILABLE) is not a screen to press into, so `quit` stops naming the missing
    prompt instead of sending Space and hoping — a real title whose button OCR missed stops the
    same way, truthfully, rather than pressing into whatever is really behind the logo."""
    monkeypatch.setattr(jobs, "watcher_running", lambda: False)
    fake = MisreadTitle(CAT, start="TITLE_SCREEN", tiles=("TUNE-X",), out=lambda s: None, frames=99)
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    out = jobs.quit_franchise(pilot)
    assert out["status"] == "stopped" and out["kind"] == Forbidden.kind, out
    assert "does not carry its own prompt" in out["reason"], out
    assert "space" not in fake.keys


# ------------------------------------------------ M-3661 / M-3662 / M-3658 A-F1
def test_frenzy_modal_garbled_advance_to_next_hour_reads_selected():
    """Real P5SH3 stop_01-4/0020: `ADVANCE TO NEXT HOIn` resolves to `ADVANCE TO NEXT HOUR`."""
    frame = fixture_frame("p5sh3_stop01_4_0020_modal")
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY_MODAL"
    spec = CAT["screens"]["LIVE_EVENT_FRENZY_MODAL"]
    hl = border_highlight(frame, spec["options"], aliases=spec.get("aliases"),
                          fuzzy=bool(spec.get("fuzzy_options")))
    assert hl == "ADVANCE TO NEXT HOUR", hl


def test_frenzy_modal_simulate_selected_still_reads_simulate():
    """Real modal frame with SIMULATE selected still reads SIMULATE."""
    frame = fixture_frame("frenzy_modal_simulate_0004")
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY_MODAL"
    spec = CAT["screens"]["LIVE_EVENT_FRENZY_MODAL"]
    hl = border_highlight(frame, spec["options"], aliases=spec.get("aliases"),
                          fuzzy=bool(spec.get("fuzzy_options")))
    assert hl == "SIMULATE", hl


@pytest.mark.parametrize("garbled", ["S", "NEXT"])
def test_frenzy_modal_ambiguous_reads_stay_unreadable(garbled):
    """Short or ambiguous OCR text on the selected row must stay unreadable (None)."""
    doc = json.loads((FIXTURES / "p5sh3_stop01_4_0020_modal.json").read_text())
    png = str(FIXTURES / doc["png"])
    # Replace the selected ADVANCE TO NEXT HOIn line with the ambiguous token at the same box.
    words = [w for w in doc["words"] if w.get("line") != 31]
    sel_boxes = [w["box"] for w in doc["words"] if w.get("line") == 31]
    x0 = min(b[0] for b in sel_boxes)
    y0 = min(b[1] for b in sel_boxes)
    x1 = max(b[0] + b[2] for b in sel_boxes)
    y1 = max(b[1] + b[3] for b in sel_boxes)
    words.append({"text": garbled, "box": [x0, y0, x1 - x0, y1 - y0], "line": 31})
    lines = [garbled if ln == "ADVANCE TO NEXT HOIn" else ln for ln in doc["lines"]]
    frame = Frame(png, words, lines, doc.get("size") or [1920, 1080])
    spec = CAT["screens"]["LIVE_EVENT_FRENZY_MODAL"]
    hl = border_highlight(frame, spec["options"], aliases=spec.get("aliases"),
                          fuzzy=bool(spec.get("fuzzy_options")))
    assert hl is None, (garbled, hl)


def test_ended_live_event_without_zero_hrs_reads_hub_weekly_not_frenzy():
    """M-3658 A-F1: 212320_quit/0002 (ended LIVE EVENT with unread 0 HRS) reads HUB_WEEKLY."""
    frame = fixture_frame("212320_quit_0002_hub_weekly")
    assert classify(frame, CAT) == "HUB_WEEKLY"
    assert CAT["screens"]["LIVE_EVENT_FRENZY"]["any"] == ["NEGOTIATE CONTRACT", "NEGO*"]


def test_frenzy_modal_multiple_fuzzy_lines_stays_unreadable():
    """M-3667 N1: multiple qualifying fuzzy lines for an option must return None."""
    doc = json.loads((FIXTURES / "p5sh3_stop01_4_0020_modal.json").read_text())
    png = str(FIXTURES / doc["png"])
    words = list(doc["words"])
    sel_words = [w for w in doc["words"] if w.get("line") == 31]
    max_line = max((w.get("line", 0) for w in words), default=0) + 1
    for w in sel_words:
        b = list(w["box"])
        b[1] = max(0, b[1] - 80)
        t = "HOI" if w["text"] == "HOIn" else w["text"]
        words.append({"text": t, "box": b, "line": max_line})
    lines = list(doc["lines"]) + ["ADVANCE TO NEXT HOI"]
    frame = Frame(png, words, lines, doc.get("size") or [1920, 1080])
    spec = CAT["screens"]["LIVE_EVENT_FRENZY_MODAL"]
    hl = border_highlight(frame, spec["options"], aliases=spec.get("aliases"),
                          fuzzy=bool(spec.get("fuzzy_options")))
    assert hl is None, hl


def test_live_event_frenzy_empty_pool_classifies_and_excludes_non_frenzy():
    """M-3724/M-3725, M-4316 NIT: empty-pool Free Agent Frenzy classifies as LIVE_EVENT_FRENZY."""
    doc = json.loads((FIXTURES / "pshd_stop01_4_0130_live_event_frenzy_empty.json").read_text())
    png = str(FIXTURES / "pshd_stop01_4_0130_live_event_frenzy_empty.png")
    frame = Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY"

    # bad25a1e's measured variant: the CPU backend splits the panel row into SEASON + RATINGS, and the
    # page read HUB_WEEKLY for it. It is checked in as words and lines only (classification reads no PNG).
    wndw = json.loads((FIXTURES / "wndw_stop08_0041_live_event_frenzy_empty.json").read_text())
    wndw_frame = Frame(None, wndw["words"], wndw["lines"], wndw.get("size") or [1920, 1080])
    assert classify(wndw_frame, CAT) == "LIVE_EVENT_FRENZY"

    # OHRS must not match LIVE_EVENT_FRENZY.
    ended = Frame(None, doc["words"], doc["lines"] + ["OHRS"], doc.get("size") or [1920, 1080])
    assert classify(ended, CAT) != "LIVE_EVENT_FRENZY"

    # Non-frenzy `No Players Available` screen (e.g. Coach Central / Free Agency) stays HUB_WEEKLY.
    non_frenzy = Frame(
        None,
        [],
        ["LIVE EVENT", "GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER", "COACH CENTRAL", "OPTIONS", "No Players Available"],
        [1920, 1080],
    )
    assert classify(non_frenzy, CAT) == "HUB_WEEKLY"


def test_live_event_frenzy_hours_10_20_40_not_excluded_by_none():
    """M-3730 F1: none=['OHRS'] must not match 10 HRS / 20 HRS / 40 HRS on empty or non-empty frenzy pages."""
    empty_doc = json.loads((FIXTURES / "pshd_stop01_4_0130_live_event_frenzy_empty.json").read_text())
    non_empty_lines = ["LIVE EVENT", "GAMEDAY", "WEEKLY HUB", "SALARY OVERVIEW", "DESIRED YEARS", "NEGOTIATE CONTRACT"]
    for hrs in ("10 HRS", "20 HRS", "40 HRS"):
        f_empty = Frame(None, empty_doc["words"], empty_doc["lines"] + [hrs], empty_doc.get("size") or [1920, 1080])
        assert classify(f_empty, CAT) == "LIVE_EVENT_FRENZY", hrs
        f_full = Frame(None, [], non_empty_lines + [hrs], [1920, 1080])
        assert classify(f_full, CAT) == "LIVE_EVENT_FRENZY", hrs


def test_empty_pool_hold_esc_opens_live_event_frenzy_modal():
    """M-3733: PSHD/stop_01-5/steps/0020 confirms hold-Esc from empty-pool frenzy opens LIVE_EVENT_FRENZY_MODAL."""
    doc = json.loads((FIXTURES / "pshd_stop01_5_0020_live_event_frenzy_modal.json").read_text())
    png = str(FIXTURES / "pshd_stop01_5_0020_live_event_frenzy_modal.png")
    frame = Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY_MODAL"


def test_preparing_game_with_clean_madden_word_stays_unknown_and_wait_menu_waits(tmp_path):
    """M-4138 Launch note / M-4141 / M-4142: PREPARING GAME / PLEASE STAND BY. with clean 'MADDEN'
    must classify UNKNOWN (PREPARING_GAME), not TITLE_SCREEN, so wait_menu waits for PRESS ANY
    BUTTON instead of failing Forbidden.
    """
    from tools.madden_pilot.screens import unknown_signature

    prep_lines = [
        "18", "MADDEN", "EA", "SPORTS",
        "Warning: Read Before Playing",
        "PREPARING GAME",
        "PLEASE STAND BY.",
        "C2026 ELECTRONIC ARTS INC.",
        "Frostbite",
    ]
    prep_frame = Frame(None, [{"text": w, "box": [100, 40 * i, 120, 30], "line": i}
                              for i, w in enumerate(prep_lines)], prep_lines, [1920, 1080])
    assert classify(prep_frame, CAT) == UNKNOWN
    sig, _ = unknown_signature(prep_frame, CAT)
    assert sig == "PREPARING_GAME"

    launch_step = (Path(__file__).resolve().parents[1] / "data" / "pilot_runs"
                   / "2026-12-08_185204_launch" / "steps" / "0001_TITLE_SCREEN.json")
    if launch_step.is_file():
        doc = json.loads(launch_step.read_text())
        real_frame = Frame(None, doc["words"], doc["lines"], doc.get("size"))
        assert classify(real_frame, CAT) == UNKNOWN
        real_sig, _ = unknown_signature(real_frame, CAT)
        assert real_sig == "PREPARING_GAME"

    class BootPrepMadden(ScriptedMadden):
        def __init__(self):
            super().__init__(CAT, start="TITLE_SCREEN", tiles=("TUNE-X",), out=lambda s: None)
            self._prep_looks = 2

        def call(self, cmd):
            if cmd[0] == "look" and self._prep_looks > 0:
                self._prep_looks -= 1
                self.looks += 1
                return {"ok": True, "png": None, "words": prep_frame.words,
                        "lines": prep_frame.lines, "size": [1920, 1080]}
            return super().call(cmd)

    fake = BootPrepMadden()
    t = [0.0]
    pilot = Pilot(CAT, tmp_path / "run", driver=fake, sleep=lambda s: t.__setitem__(0, t[0] + s),
                  clock=lambda: t[0])
    _, screen = jobs.wait_menu(pilot, timeout=30.0, poll=1.0, stall=0)
    assert screen in jobs.MENU_SCREENS
    assert any(entry["screen"] == "TITLE_SCREEN" and entry["name"] == "space"
               for entry in fake.key_log), fake.key_log


def test_a_logo_only_cold_boot_gets_one_bounded_blind_space(tmp_path):
    """MEASURED 2026-12-14 (fatigue probe block 1): after the 2026-12-08 update the boot splash draws
    the MADDEN 27 logo with no PRESS ANY BUTTON / FROSTBITE / ELECTRONIC ARTS line. It classifies
    TITLE_SCREEN on the MADDEN word and `confirm_on` refused it forever, so a launch this job started
    itself stalled on the splash.

    `wait_menu(cold_start=True)` — passed only by a launch that started the process itself — allows
    one bounded blind Space there. Without it (a game that was already running, where a saved frame
    from a loaded franchise can look like the title, audit-11 LV2 F1) the refusal stands.
    """
    logo_lines = ["EA", "SPORTS", "MADDEN", "27", "VRAM"]
    logo = Frame(None, [{"text": w, "box": [100, 40 * i, 120, 30], "line": i}
                        for i, w in enumerate(logo_lines)], logo_lines, [1920, 1080])
    assert classify(logo, CAT) == "TITLE_SCREEN"
    title_spec = (CAT.get("screens") or CAT)["TITLE_SCREEN"]
    assert not any(logo.has(w) for w in title_spec["confirm_needs"])

    class LogoMadden(ScriptedMadden):
        def __init__(self):
            super().__init__(CAT, start="TITLE_SCREEN", tiles=("TUNE-X",), out=lambda s: None)
            self._logo = 1

        def call(self, cmd):
            if cmd[0] == "look" and self._logo > 0:
                self._logo -= 1
                self.looks += 1
                return {"ok": True, "png": None, "words": logo.words,
                        "lines": logo.lines, "size": [1920, 1080]}
            return super().call(cmd)

    fake = LogoMadden()
    t = [0.0]
    pilot = Pilot(CAT, tmp_path / "run", driver=fake,
                  sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0])
    _, screen = jobs.wait_menu(pilot, timeout=30.0, poll=1.0, stall=0, cold_start=True)
    assert screen in jobs.MENU_SCREENS
    assert [e["name"] for e in fake.key_log].count("space") == 1, fake.key_log

    # The same frame on a game that was already running: no key, the refusal stands.
    fake2 = LogoMadden()
    t2 = [0.0]
    pilot2 = Pilot(CAT, tmp_path / "run2", driver=fake2,
                   sleep=lambda s: t2.__setitem__(0, t2[0] + s), clock=lambda: t2[0])
    with pytest.raises(jobs.PilotStop):
        jobs.wait_menu(pilot2, timeout=30.0, poll=1.0, stall=0)
    assert not [e for e in fake2.key_log if e["name"] == "space"], fake2.key_log


# ---------------------------------------------------------------- M-4299/M-4307 two-digit weeks
def test_a_two_digit_week_reads_correctly_from_the_header_band():
    """M-4299/M-4307 (a), M-4316 F2: the measured two-digit rereads, on tracked fixtures.

    The cpu-default run stopped at 2027 WEEK 11 because the band reread returned a confident
    **7** for 11 (the old crop started one pixel past the `WEEK` box and clipped the first digit),
    and the corpus measured 12 -> None, 13 -> 13, 15 -> 16. Each value now reads itself from the
    frame's own pixels, or refuses — never a confident wrong digit.

    The 15 fixture is the old `hub_week_2digit_16`: by eye (and by its own pixels) it draws
    **WEEK 15**, and the hole-count rule turned it into 16 on 28 real frames. The 16 fixture is a
    real 16 (`PROTORUNA/week_16/0023`), which the plain distance match reads correctly.
    """
    for value in (11, 12, 13, 15, 16, 18):
        frame = fixture_frame(f"hub_week_2digit_{value}")
        assert header_band.reread_week_digits(frame) == value, value
        assert header_band.reread_year_digits(frame) in (2026, 2027), value


def test_the_cpu_backends_truncated_week_token_is_never_a_confident_week():
    """M-4299/M-4307 (b), M-4316 F3: the cpu backend draws `2027: WEEK 1]` for `WEEK 11`.

    `_WEEK_RE` alone takes the `1` because the bracket ends the word, which is how the guard
    came to compare a real week 11 against a read week 1. The truncation is now refused as a
    week, and the header band reads the digit cell's own pixels: 11.

    With no PNG there is no band, and the line is still a **WEEK header with no week** — not
    `None`, which `_verify_loaded` accepted against any save (audit-cp M-4316 F3).
    """
    frame = fixture_frame("hub_week_2digit_11")
    header = next(line for line in frame.lines if line.upper().startswith("2027"))
    assert header == "2027: WEEK 1]"
    assert jobs._WEEK_RE.search(header.upper()).group(2) == "1"      # what the old read took
    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": 11}

    # With no PNG there is no band, so the truncated token reads a WEEK header with no week,
    # never a confident week 1 and never None.
    assert jobs.read_header(Frame(None, frame.words, frame.lines)) == {
        "year": 2027, "phase": "WEEK", "week": None}

    # A clean two-digit read is still believed exactly as before (no band involved).
    clean = Frame(None, [{"text": "2027:", "box": [225, 140, 44, 29], "line": 0},
                         {"text": "WEEK", "box": [269, 140, 40, 29], "line": 0},
                         {"text": "12", "box": [309, 140, 26, 29], "line": 0}],
                  ["2027: WEEK 12"])
    assert jobs.read_header(clean) == {"year": 2027, "phase": "WEEK", "week": 12}


@pytest.mark.parametrize("line", ["2027: WEEK 1'", '2027: WEEK 1"', "2027: WEEK 1*",
                                  "2027: WEEK 1>", "2027: WEEK 1<", "2027: WEEK 1[",
                                  "2027: WEEK 1 ]", "2027: WEEK 1 |", "2027: WEEK 1)"] )
def test_every_measured_cut_digit_shape_is_refused_as_a_week(line):
    """M-4316 NIT: `_WEEK_TRUNCATED` missed `1'` `1"` `1*` `1>` `1[` `1 ]` and `1 |` on real frames.

    A cut digit is any non-alphanumeric mark after the token (with any spacing before it). The
    line is a WEEK header with no week, so `_verify_loaded` refuses it rather than believing a 1.
    """
    words = [{"text": "2027:", "box": [225, 140, 44, 29], "line": 0},
             {"text": "WEEK", "box": [269, 140, 40, 29], "line": 0}]
    assert jobs._WEEK_TRUNCATED.search(line.upper()), line
    assert jobs.read_header(Frame(None, words, [line])) == {
        "year": 2027, "phase": "WEEK", "week": None}


@pytest.mark.parametrize("line", ["2027: WEEK 1", "2027: WEEK 1:", "2027: WEEK 1 PRESEASON",
                                  "2027: WEEK 1-"])
def test_a_punctuated_or_labelled_week_still_reads_its_own_digit(line):
    """The shapes audit-cp verified as clean reads stay clean: punctuation is not a cut glyph."""
    words = [{"text": "2027:", "box": [225, 140, 44, 29], "line": 0},
             {"text": "WEEK", "box": [269, 140, 40, 29], "line": 0},
             {"text": "1", "box": [309, 140, 8, 29], "line": 0}]
    assert not jobs._WEEK_TRUNCATED.search(line.upper()), line
    head = jobs.read_header(Frame(None, words, [line]))
    assert head is not None and head["phase"] == "WEEK"


def test_a_two_digit_week_is_never_settled_by_the_pixel_reread():
    """M-4307: `_verify_loaded` must not trust the band for a two-digit week.

    The frame draws 2026/13 (P5SH3 0028's pixels really are 13) while OCR read 18 and the save
    says 13: the old rule accepted it off the matching reread. A two-digit reread is the measured
    error itself, so the same shape now stops (`Stuck`, `safety=True`) even when it agrees.
    """
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_2digit_13")
    disk = {"year": 2026, "phase": "WEEK", "week": 13}
    assert header_band.reread_week_digits(frame) == 13
    assert not jobs._week_reread_trusted(disk)
    assert jobs._headers_agree({"year": 2026, "phase": "WEEK", "week": 18}, disk,
                               tile="TUNE-P5SH3", frame=frame) is False
    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-P5SH3",
               stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot, "CAREER-TUNE-P5SH3", Path("/nonexistent"), disk=disk)
    assert stopped and stopped[0][1] is True
    # M-4441 F3 tightened the read before the guard: a band that reads 13 beside OCR's 18 now
    # leaves the header itself unproven, so the stop is the unproven-week one rather than the
    # wrong-save one. Either way the save is never accepted on the band's word.
    assert ("wrong save" in stopped[0][0] or "no readable digit" in stopped[0][0]), stopped


# ------------------------------------------------- M-4316 F1: the digit box starts inside the glyph
def test_a_one_digit_week_is_not_read_as_one_when_the_digit_box_starts_inside_it():
    """M-4316 F1: the P6WINDOW frames whose drawn week is 3 or 9 and whose digit word starts inside it.

    The CPU OCR's digit box begins one pixel inside the first glyph on `week_03/0016` (box starts at
    x 313, the drawn 3 at 312), so a crop anchored on that box clipped the glyph: every upscale read
    **1**. The reread must give the true week or None — never 1.
    """
    for name, week in (("hub_week_3_p6window_0016", 3), ("hub_week_3_p6window_0017", 3),
                       ("hub_week_3_p6window_0018", 3), ("hub_week_3_p6window_w2_0027", 3),
                       ("hub_week_3_p6window_w2_0028", 3), ("hub_week_9_p6window_0016", 9)):
        frame = fixture_frame(name)
        assert header_band.reread_week_digits(frame) in (week, None), name
        assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": week}, name


def test_a_one_digit_reread_of_one_cannot_make_verify_loaded_accept_another_week():
    """M-4316 F1's harm: with the save at WEEK 1 the fix trusted a reread of 1 against a hub that
    draws WEEK 3, so `_verify_loaded` ACCEPTED the wrong save. It must stop."""
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_3_p6window_0016")
    head = jobs.read_header(frame)
    assert head == {"year": 2027, "phase": "WEEK", "week": 3}
    disk = {"year": 2027, "phase": "WEEK", "week": 1}
    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-P6WINDOW",
               stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot, "CAREER-TUNE-P6WINDOW", Path("/nonexistent"), disk=disk)
    assert stopped and "refusing to sim the wrong save" in stopped[0][0]
    assert stopped[0][1] is True
    # The save's own week is accepted, and nothing is invented for the other frames either.
    ok = []
    good = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-P6WINDOW",
              stop=lambda msg, *a, **kw: ok.append(msg))
    jobs._verify_loaded(good, "CAREER-TUNE-P6WINDOW", Path("/nonexistent"),
                        disk={"year": 2027, "phase": "WEEK", "week": 3})
    assert ok == []


# ------------------------------------- M-4316 F3: a WEEK header with no week proves nothing
def test_a_week_header_with_no_week_stops_verify_loaded():
    """M-4316 F3: `head=None` from a refused `1]` was accepted against a save at any week.

    With no band the line is still a WEEK header with no week, and `_verify_loaded` treats that as
    unproven — named tile or not — so a save at WEEK 5 stops instead of being driven.
    """
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_2digit_11")
    head = jobs.read_header(Frame(None, frame.words, frame.lines))
    assert head == {"year": 2027, "phase": "WEEK", "week": None}
    disk = {"year": 2027, "phase": "WEEK", "week": 5}
    for proved in ("TUNE-P6WINDOW", ""):
        stopped = []
        pilot = NS(dry_run=False, frame=Frame(None, frame.words, frame.lines),
                   tile_verified_this_run=proved,
                   stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot, "CAREER-TUNE-P6WINDOW", Path("/nonexistent"), head=head,
                            disk=disk)
        assert stopped, proved
        assert stopped[0][1] is True, proved


def test_a_week_token_never_becomes_a_phase_named_weeki():
    """M-4316 F3: `2027: WEEKI]` gave phase `WEEKI`, which `_headers_agree` compared as a different
    phase and so accepted against any week. A WEEK* token is the regular-season header, nothing else."""
    for token in ("2027: WEEKI]", "2027: WEEKl", "2027: WEEK1]", "2027: WEEKI"):
        words = [{"text": "2027:", "box": [225, 140, 44, 29], "line": 0},
                 {"text": token.split()[-1], "box": [269, 140, 40, 29], "line": 0}]
        head = jobs.read_header(Frame(None, words, [token]))
        assert head is None or head["phase"] == "WEEK", (token, head)
    # A truncated bracket token has no week to read: the line is a WEEK header with no week.
    for token in ("2027: WEEKI]", "2027: WEEK1]"):
        words = [{"text": "2027:", "box": [225, 140, 44, 29], "line": 0},
                 {"text": token.split()[-1], "box": [269, 140, 40, 29], "line": 0}]
        assert jobs.read_header(Frame(None, words, [token])) == {
            "year": 2027, "phase": "WEEK", "week": None}, token


# ------------------------------------- M-4342 N2: a drawn WEEK header is never read as None
@pytest.mark.parametrize("name,year", [
    ("hub_week_weekless_quit_0001", 2026),
    ("hub_week_weekless_p5sh3_0042", 2026),
    ("hub_week_weekless_p6reh_0031", 2026),
    ("hub_week_weekless_p6reh_0037", 2026),
    ("hub_week_weekless_p5loopd_0037", 2028),
    ("hub_week_weekless_p6window_0031", 2027),
])
def test_a_dropped_or_replaced_week_digit_never_reads_as_no_header(name, year):
    """M-4342 N2: the shapes audit-c1 measured on ~274 real frames.

    OCR gave a bare `2026: WEEK` (216), `WEEK/` (26), `WEEK]` (21), `WEEKU` (8) and `WEEKS` (3),
    the band could not prove a digit, and `read_header` returned None — which `_verify_loaded`
    treated as "no header" and accepted against a save at any week. The header is unproven, never
    absent: the read is a WEEK header with `week: None`, and `_verify_loaded` stops on it. Two of
    the tracked frames glue the year and the token into one OCR word (`2028:WEEKU`, `2027:WEEK`).
    The year is pinned per frame (the recheck's NIT): the fixture's own drawn year, not just "an
    int"."""
    from types import SimpleNamespace as NS

    frame = fixture_frame(name)
    head = jobs.read_header(frame)
    assert head is not None, name
    assert head["phase"] == "WEEK" and head["year"] == year, (name, head)
    assert head["week"] is None or isinstance(head["week"], int), (name, head)
    for proved in ("TUNE-X", ""):
        stopped = []
        pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=proved,
                   stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot, "CAREER-TUNE-X", Path("/nonexistent"),
                            disk={"year": 2026, "phase": "WEEK", "week": 17})
        assert stopped, (name, proved)
        assert stopped[0][1] is True, (name, proved)


def test_a_week_like_line_with_no_digit_is_a_week_header_and_a_sentence_is_not():
    """M-4342 N2's shape rule: `<year> WEEK<S>` as the header line is a WEEK header with no week;
    a news sentence that merely holds a year and the word WEEK is not the header."""
    year = {"text": "2026:", "box": [242, 144, 37, 16], "line": 0}
    week = {"text": "WEEK", "box": [283, 144, 36, 16], "line": 0}
    assert jobs.read_header(Frame(None, [year, week], ["2026: WEEK"])) == {
        "year": 2026, "phase": "WEEK", "week": None}
    sentence = [year, week,
                {"text": "OF", "box": [322, 144, 20, 16], "line": 0},
                {"text": "FOOTBALL", "box": [346, 144, 70, 16], "line": 0}]
    assert jobs.read_header(Frame(None, sentence, ["2026: WEEK OF FOOTBALL"])) is None


# ------------------------------------- M-4342 Y1: a header with no year word is a WEEK header
@pytest.mark.parametrize("name,drawn,year", [
    ("hub_week_yearless_0043_week3", 3, 2026),
    ("hub_week_yearless_0004_week4", 4, 2026),
    ("hub_week_yearless_001419_week1", 1, 2028),
    ("hub_week_yearless_232102_week17", 17, 2027),
    ("hub_week_yearless_0125_week7", 7, 2026),
])
def test_a_header_ocr_read_without_its_year_word_is_a_week_header_never_none(name, drawn, year):
    """M-4342 Y1 (HIGH, predates 2a9f427e): the header line OCR'd **without its year word**.

    Shapes measured on 247 real regular-season frames — `WEEK a` (64), `WEEK3`/`WEEK9` (46),
    `WEEK 99` (26), `WEEKS`, `WEEK99`, `WEEKII`, `WEEK 9`, `WEEK l]`, `WEEK I`, `WEEKI` — returned
    None from `read_header`, which `_verify_loaded` read as "no header on screen" and accepted at
    **any** week (36 of 36 wrong saves). The fixtures are five of the audit's own frames, cropped
    to their header rows: each is a WEEK header whose week is the drawn one or None — never the
    OCR token's digit — and whose year is read from the band's own pixels (JR's 2026-12-10
    decision, audit-c1 M-4391 R1), so the same week of another season can no longer load."""
    head = jobs.read_header(fixture_frame(name))
    assert head is not None, name
    assert head["phase"] == "WEEK" and head["year"] == year, (name, head)
    assert head["week"] in (drawn, None), (name, head)


def test_the_yearless_header_reads_its_digit_cell_and_never_the_ocr_digit():
    """Where a separate token sits in the digit cell, the band reads the cell's own pixels.

    `0125` is the frame that draws **7** while OCR read `1`: the read is 7, never 1. The glued
    `WEEK3` frame (`0043`) keeps its digit **inside** the OCR token, so the band cannot crop the
    cell and the week stays None — a person looks rather than a digit being invented."""
    assert jobs.read_header(fixture_frame("hub_week_yearless_0004_week4"))["week"] == 4
    assert jobs.read_header(fixture_frame("hub_week_yearless_001419_week1"))["week"] == 1
    assert jobs.read_header(fixture_frame("hub_week_yearless_232102_week17"))["week"] == 17
    assert jobs.read_header(fixture_frame("hub_week_yearless_0125_week7"))["week"] == 7
    assert jobs.read_header(fixture_frame("hub_week_yearless_0043_week3"))["week"] is None


def test_a_yearless_week_header_proves_its_own_season_and_stops_on_another():
    """M-4391 R1 (LOW, JR's decision: read the year from the band's pixels).

    `032218/0004` draws 2026 WEEK 4, and on the parent its read carried no year, so a **2028** WEEK 4
    save was accepted on both tile states — the 2026-11-10 incident shape, narrowed to "same week,
    another season". The header now proves its own year from the pixels: the right 2026 save is
    accepted and the 2028 one stops, proved and unproved."""
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_yearless_0004_week4")
    head = jobs.read_header(frame)
    assert head == {"year": 2026, "phase": "WEEK", "week": 4}, head
    for proved in ("TUNE-X", ""):
        stopped = []
        pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=proved,
                   stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot, "CAREER-TUNE-X", Path("/nonexistent"), head=head,
                            disk={"year": 2026, "phase": "WEEK", "week": 4})
        assert stopped == [], (proved, stopped)
        jobs._verify_loaded(pilot, "CAREER-TUNE-X", Path("/nonexistent"), head=head,
                            disk={"year": 2028, "phase": "WEEK", "week": 4})
        assert stopped and stopped[-1][1] is True, (proved, stopped)


@pytest.mark.parametrize("name,drawn", [
    ("hub_week_yearless_0043_week3", 3),
    ("hub_week_yearless_0004_week4", 4),
    ("hub_week_yearless_001419_week1", 1),
    ("hub_week_yearless_232102_week17", 17),
    ("hub_week_yearless_0125_week7", 7),
])
def test_a_yearless_week_header_stops_against_a_wrong_save(name, drawn):
    """Y1's harm: a wrong save at another week was accepted (36 of 36). It now stops, with the
    tile proved and unproved; the frame that draws 17 is checked against a WEEK 5 save."""
    from types import SimpleNamespace as NS

    frame = fixture_frame(name)
    head = jobs.read_header(frame)
    wrong = 5 if drawn == 17 else 17
    for proved in ("TUNE-X", ""):
        stopped = []
        pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=proved,
                   stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot, "CAREER-TUNE-X", Path("/nonexistent"), head=head,
                            disk={"year": None, "phase": "WEEK", "week": wrong})
        assert stopped, (name, proved)
        assert stopped[0][1] is True, (name, proved)


@pytest.mark.parametrize("name", ["hub_week_yearless_bye_0048",
                                  "hub_week_yearless_division_0408"])
def test_a_bare_week_word_is_never_a_regular_season_header(name):
    """A lone **bare** `WEEK` word is the BYE WEEK / DIVISIONAL WEEK header, not `WEEK N`, so it
    is never read as a regular-season week (the audit's 23 bare-`WEEK` frames)."""
    head = jobs.read_header(fixture_frame(name))
    assert not (head and head.get("phase") == "WEEK"), (name, head)


def test_a_draft_card_hub_header_is_unproven_never_none():
    """The DRAFT_CARD shape (`2026-12-07_075712`, `HUB_WEEKLY_DRAFT_CARD`): the header OCR read
    `WEEKI` — the year word dropped and the digit read as `I` — and `read_header` returned None,
    which accepted any save.

    The glued token keeps its cell unread, so the header is a WEEK header with no week: it stops
    against a regular-season save it cannot prove (the safe direction) and accepts a save at
    another phase, which is the caller's own read to make."""
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_draft_card_0002")
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": None}
    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-X",
               stop=lambda msg, *a, **kw: stopped.append(msg))
    jobs._verify_loaded(pilot, "CAREER-TUNE-X", Path("/nonexistent"),
                        disk={"year": 2026, "phase": "WEEK", "week": 1})
    assert stopped and "no readable digit" in stopped[0], stopped


# --------------------------------------------- M-4316 F4: a year-only slip at a two-digit week
def test_a_year_only_slip_at_a_two_digit_week_is_settled_by_the_year_reread():
    """M-4316 F4: `p5loop3`'s 2021/16 for a save at 2027/16 was accepted on the parent and stopped
    by the fix. The one-digit restriction is about a *week* disagreement; a year-only slip is
    settled by the year reread."""
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_2digit_11")          # pixels: 2027 WEEK 11
    head = {"year": 2021, "phase": "WEEK", "week": 11}
    disk = {"year": 2027, "phase": "WEEK", "week": 11}
    assert jobs._headers_agree(head, disk, tile="TUNE-P6WINDOW", frame=frame) is True
    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-P6WINDOW",
               stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot, "CAREER-TUNE-P6WINDOW", Path("/nonexistent"), head=head, disk=disk)
    assert stopped == []
    # A two-digit WEEK disagreement still stops even when both rereads agree with each other.
    assert jobs._headers_agree({"year": 2027, "phase": "WEEK", "week": 12}, disk,
                               tile="TUNE-P6WINDOW", frame=frame) is False


# ---------------------------- M-4403 R1-b: the ordinary OCR line's year is proved from the pixels
def test_the_ordinary_header_path_reads_its_year_from_the_pixels():
    """M-4403 R1-b (MED, JR's 2026-12-10 ruling: the pixel year everywhere).

    `2026-12-05_044928_quit/steps/0001_HUB_WEEKLY_DRAFT_CARD` draws `2026: WEEK 1` and Windows OCR
    reads the year word as `2028:`. `read_header` believed the OCR year, so a **2028** WEEK 1 save
    was accepted at the drawn week — one of 103 such frames, 55 of which accepted the wrong
    season's save on both tile states. The header's own year cell is on screen: the drawn year wins,
    the right 2026 save is accepted and the 2028 one stops, proved and unproved.
    """
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_ocr_year_044928_0001")
    # The assertion that must go red on the parent is the read below. `drawn_year` did not exist
    # there, so asserting it first failed with an AttributeError and hid the real difference
    # (audit-c1 M-4413 NIT).
    if hasattr(header_band, "drawn_year"):
        assert header_band.drawn_year(frame) == 2026
    assert any("2028" in str(w.get("text") or "") for w in frame.words)      # the OCR slip
    head = jobs.read_header(frame)
    assert head == {"year": 2026, "phase": "WEEK", "week": 1}, head
    for proved in ("TUNE-X", ""):
        stopped = []
        pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=proved,
                   stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot, "CAREER-TUNE-X", Path("/nonexistent"), head=head,
                            disk={"year": 2026, "phase": "WEEK", "week": 1})
        assert stopped == [], (proved, stopped)
        jobs._verify_loaded(pilot, "CAREER-TUNE-X", Path("/nonexistent"), head=head,
                            disk={"year": 2028, "phase": "WEEK", "week": 1})
        assert stopped and stopped[-1][1] is True, (proved, stopped)


# ---------------------------------------------------------------- M-4427 [HIGH, live]
def test_a_glued_header_is_read_from_the_tokens_own_cells():
    """M-4427: the header OCR glued into one word must still be proved from its own pixels.

    The P6-04 replay's 2027 WEEK 5 loads (2026-12-10) read the drawn `2027: WEEK 5` as ONE word
    `2027:WEEK6` on both OCR backends - glued, and with the digit misread 5 -> 6 - so
    `_anchor_words` found no separate `WEEK` word and `read_header` handed back an unproven WEEK
    header, which `_verify_loaded` stopped on. The token's own box holds both cells: the year at
    its left edge and the week digit at its right, read at two upscales that must agree.

    On the parent this test fails twice over: `read_header` returns week None (so the week-5 save
    is never accepted) and `read_glued_header` does not exist.
    """
    frame = fixture_frame("hub_week_glued_0005")
    assert any(str(w.get("text") or "") == "2027:WEEK6" for w in frame.words)   # the glued slip

    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": 5}
    # Both signals the guard can use are proved, from the same token's cells.
    assert header_band.drawn_year(frame) == 2027
    assert header_band.reread_year_digits(frame) == 2027
    assert header_band.reread_week_digits(frame) == 5
    assert header_band.read_band_header(frame) == {"year": 2027, "phase": "WEEK", "week": 5}

    # The save the guard is comparing against holds 2027 WEEK 5: accepted, on both tile states.
    from types import SimpleNamespace as NS

    for proved in ("TUNE-RPLY", ""):
        stopped = []
        pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=proved,
                   stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
        jobs._verify_loaded(pilot, "CAREER-TUNE-RPLY", Path("/nonexistent"),
                            disk={"year": 2027, "phase": "WEEK", "week": 5})
        assert stopped == [], (proved, stopped)


def test_a_glued_header_a_wrong_week_cannot_be_settled_or_simmed():
    """The glued read can only ever *prove* what is drawn: a disagreement still stops.

    The digit is read from the cell, so a save at another week is not settled by it - the same
    rule every other band read obeys (`_reread_settles` needs the save's own week).
    """
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_glued_0005")
    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-RPLY",
               stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot, "CAREER-TUNE-RPLY", Path("/nonexistent"),
                        disk={"year": 2027, "phase": "WEEK", "week": 6})
    assert stopped and "refusing to sim the wrong save" in stopped[0][0], stopped
    assert stopped[0][1] is True


def test_a_glued_token_box_bigger_than_its_glyphs_is_measured_as_drawn():
    """The CPU backend's token box for the same screen is 31 px tall around 16 px glyphs. The old
    reader measured the cells off that box and proved neither; the cells are measured from the
    drawn glyphs now, so the look proves the drawn week 5 - the same week as the winrt frame - and
    never OCR's glued digit 6.

    This is the conservative half kept: the new path may only turn a stop into a *correct* read,
    never into OCR's glued digit."""
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_glued_cpu_0005")
    assert any(str(w.get("text") or "") == "2027:WEEK6" for w in frame.words)
    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": 5}
    assert header_band.read_glued_header(frame)["week"] == 5

    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-RPLY",
               stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot, "CAREER-TUNE-RPLY", Path("/nonexistent"),
                        disk={"year": 2027, "phase": "WEEK", "week": 6})
    assert stopped and "refusing to sim the wrong save" in stopped[0][0], stopped
    assert stopped[0][1] is True


def test_only_a_glued_token_that_still_carries_its_digit_is_read_this_way():
    """The new shape is narrow: `YYYY:WEEK` with the digit OCR dropped is *not* it.

    A glued token with nothing after `WEEK` stays the documented no-read (its digit cell is inside
    the word, so the crop right of it sees nothing), and the ordinary two-word header
    (`2027:` + `WEEK` + a digit word) keeps its own band path. Widening either would be a new
    accept, and this fix must not add one.
    """
    png = str(FIXTURES / "hub_week_glued_0005.png")
    dropped = Frame(png, [{"text": "2027:WEEK", "box": [229, 147, 60, 16], "line": 0}],
                    ["2027:WEEK"])
    assert header_band.glued_token(dropped) is None
    assert header_band.read_glued_header(dropped) is None
    assert jobs.read_header(dropped) == {"year": 2027, "phase": "WEEK", "week": None}

    ordinary = Frame(png, [{"text": "2027:", "box": [229, 147, 37, 16], "line": 1},
                           {"text": "WEEK", "box": [270, 147, 36, 16], "line": 1}],
                     ["2027: WEEK"])
    assert header_band.glued_token(ordinary) is None
    # ... and the ordinary band path still reads the digit right of the `WEEK` word (this frame
    # draws 5; the crop is the same one that read 4 on the week-4 load of the same screen).
    assert header_band.read_band_header(ordinary) == {"year": 2027, "phase": "WEEK", "week": 5}


def test_a_week_word_that_carries_its_digits_reads_them_from_the_pixels():
    """M-4427, the two-digit half: `2027:` then `WEEKII` must read the drawn 11, not OCR's `II`.

    The 2027 WEEK 11 load of the replay (2026-12-10) read `2027:` as its own word and `WEEKII` for
    a drawn `2027: WEEK 11`. `_WEEK_RE` matches that token and translates `II` to 11 - which is
    OCR's digit, and a drawn 13 reads `WEEKII` just the same - so the week has to come from the
    pixels right of the `WEEK` letters, and the year from the pixels left of them.
    """
    frame = fixture_frame("hub_week_carried_0011")
    assert any(str(w.get("text") or "") == "WEEKII" for w in frame.words)     # the carried slip

    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": 11}
    assert header_band.drawn_year(frame) == 2027
    assert header_band.reread_year_digits(frame) == 2027
    assert header_band.reread_week_digits(frame) == 11
    assert header_band.read_carried_header(frame) == {"year": 2027, "phase": "WEEK", "week": 11}

    from types import SimpleNamespace as NS

    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-RPLY",
               stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot, "CAREER-TUNE-RPLY", Path("/nonexistent"),
                        disk={"year": 2027, "phase": "WEEK", "week": 11})
    assert stopped == [], stopped
    jobs._verify_loaded(pilot, "CAREER-TUNE-RPLY", Path("/nonexistent"),
                        disk={"year": 2027, "phase": "WEEK", "week": 13})
    assert stopped and "refusing to sim the wrong save" in stopped[0][0], stopped
    assert stopped[0][1] is True


def test_a_carried_digit_cell_that_cannot_be_read_stays_unproven():
    """The carried shape reads pixels or nothing: a cell over blank background is a stop."""
    png = str(FIXTURES / "hub_week_carried_0011.png")
    # the header's own year word, and a `WEEKII` token moved onto empty background
    blank = Frame(png, [{"text": "2027:", "box": [229, 147, 37, 16], "line": 1},
                        {"text": "WEEKII", "box": [960, 700, 48, 16], "line": 2}],
                  ["2027: WEEKII"])
    # out of the band box: not the header at all, so no carried read
    assert header_band.read_carried_header(blank) is None
    assert header_band.glued_token(blank) is None

    in_band = Frame(png, [{"text": "2027:", "box": [229, 147, 37, 16], "line": 1},
                          {"text": "WEEKII", "box": [1240, 147, 48, 16], "line": 1}],
                    ["2027: WEEKII"])
    assert header_band.read_carried_header(in_band)["week"] is None
    assert jobs.read_header(in_band) == {"year": 2027, "phase": "WEEK", "week": None}


# ------------------- M-4431 F1 / M-4436 F1-b / F2-b: the cells are measured from the drawn glyphs
def _verify_stops(frame, year, week, tile="TUNE-RPLY", save="CAREER-TUNE-RPLY"):
    """The stop reason `_verify_loaded` gives for `save`, or None when it accepts it.

    A non-empty `tile` is the pilot's proved tile and must name the same save that is requested
    (`jobs.tile_name(save)`), or the call silently exercises the unproved path instead (M-5471).
    Every refusal must be a safety `Stuck` stop.
    """
    from types import SimpleNamespace as NS

    if tile:
        assert tile == jobs.tile_name(save), (tile, save)
    stopped = []

    def stop(msg, kind=None, *, safety=False):
        assert kind is Stuck, (kind, msg)
        assert safety is True, (safety, msg)
        stopped.append(msg)

    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=tile, stop=stop)
    with contextlib.redirect_stdout(io.StringIO()):
        jobs._verify_loaded(pilot, save, Path("/nonexistent"),
                            disk={"year": year, "phase": "WEEK", "week": week})
    return stopped[0] if stopped else None


def test_a_glued_two_digit_week_is_read_whole_never_its_second_digit():
    """M-4431 F1 HIGH: `2027:WEEK17` was read as WEEK 7 — the token's last half only.

    The frame draws `2027: WEEK 17` (p5loopd `week_07-3/0035`); OCR glued the whole header into
    `2027:WEEK17`. The old week cell was the last 0.5 token heights of the token, so it saw only
    the trailing 7 and the 1-9 gate passed it: a 2027/W7 save was ACCEPTED on both tile states and
    the right 2027/W17 save STOPPED. The cell is now located from the drawn glyphs (the first
    blank column after `K`), so the two-digit week is read whole at two upscales that agree.
    """
    frame = fixture_frame("hub_week_glued_2digit_0017")
    assert any(str(w.get("text") or "") == "2027:WEEK17" for w in frame.words)   # the glued slip

    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": 17}
    assert header_band.reread_week_digits(frame) == 17
    assert header_band.reread_year_digits(frame) == 2027

    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(frame, 2027, 7, tile=proved) is not None, proved   # wrong week stops
        assert _verify_stops(frame, 2027, 17, tile=proved) is None, proved      # right week loads


def test_a_glued_token_whose_letter_reads_as_U_still_proves_its_drawn_week():
    """The same class with the week's second digit read as a letter: `2028:WEEKU` draws WEEK 14.

    p5loopd `week_13-3/0037`: the drawn `14` arrives as `WEEKU`, the old trim read its second
    digit (4) and a 2028/W4 save was accepted on both tile states.
    """
    frame = fixture_frame("hub_week_glued_2digit_0014")
    assert any(str(w.get("text") or "") == "2028:WEEKU" for w in frame.words)

    assert jobs.read_header(frame) == {"year": 2028, "phase": "WEEK", "week": 14}
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(frame, 2028, 4, tile=proved) is not None, proved
        assert _verify_stops(frame, 2028, 14, tile=proved) is None, proved


def test_a_carried_week_cell_is_measured_from_the_drawn_letters_not_the_ocr_box():
    """M-4436 F1-b HIGH: the letters cell was 2.3 × the OCR box height and landed a line down.

    The frame draws `2027: WEEK 11` (`P6WINDOW/week_10/0031`); OCR gave `2027:` and `WEEK11` with
    a 28 px box around ~16 px glyphs, so the 64 px letters cell ran past the drawn `11` onto the
    `(3-6-0)` below and read a confident 5. A 2027/W5 save was ACCEPTED on both tile states and
    the right 2027/W11 save STOPPED. The box ends at the drawn `K` now.
    """
    frame = fixture_frame("hub_week_carried_f1b_0011")
    assert any(str(w.get("text") or "") == "WEEK11" for w in frame.words)

    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": 11}
    assert header_band.reread_week_digits(frame) == 11
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(frame, 2027, 5, tile=proved) is not None, proved
        assert _verify_stops(frame, 2027, 11, tile=proved) is None, proved


def test_an_unreadable_pixel_year_leaves_the_carried_header_unproven():
    """M-4436 F2-b MED: the carried path fell back to the OCR year and still returned a proved week.

    JR's R1-b ruling (audit-c1 M-4413 F3) is that a real frame whose year cell cannot be read is
    unproven — the ordinary path already obeys it. The carried path kept the OCR year and returned
    the week as proved, so a frame whose year was never measured could still load a save.
    """
    frame = fixture_frame("hub_week_carried_f1b_0011")
    words = [dict(w) for w in frame.words]
    year = next(w for w in words if str(w.get("text") or "").startswith("2027"))
    year["box"] = [229, 147, 8, 16]          # only the first year digit is inside the box
    narrow = Frame(frame.png, words, frame.lines, frame.size)

    assert header_band.read_carried_header(narrow) == {"year": None, "phase": "WEEK",
                                                       "week": None}
    assert jobs.read_header(narrow) == {"year": None, "phase": "WEEK", "week": None}
    # ... and the same frame with its own year box still proves both cells
    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": 11}


# --------------------------------------------- M-4441 F3: a band week that disagrees is no read
def test_a_band_week_that_disagrees_with_the_ocr_week_leaves_the_header_unproven():
    """M-4441 F3 HIGH: `2028: WEEK 16` was logged as WEEK 18 and accepted.

    The frame draws `2028: WEEK 16` (RPLY `week_07-3/0020`) and OCR read `2028:` / `WEEK` / `18`;
    because the drawn year agreed with OCR's, the week was returned **unchecked**, a 2028/18 save
    was ACCEPTED on both tile states and the right 2028/16 save stopped. On every path that
    returns an OCR week the band reread is consulted now: a different week means the header is
    unproven, so both saves stop and a person looks. The band itself reads 16.
    """
    frame = fixture_frame("hub_week_band_disagree_0016")
    assert any(str(line) == "2028: WEEK 18" for line in frame.lines), frame.lines[:6]
    assert header_band.reread_week_digits(frame) == 16

    head = jobs.read_header(frame)
    assert head["phase"] == "WEEK" and head["week"] in (None, 16), head
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(frame, 2028, 18, tile=proved) is not None, proved


# ------------------------ M-4450 phase-from-tile: the stage strip never names the season phase
def test_a_stage_tile_never_names_the_phase():
    """orchestrator-19 M-4450 NEW MED: the walk logged PRO BOWL → RE-SIGN while the hub was on the
    Super Bowl week.

    RPLY `week_13/0039` draws the season's remaining stages as a strip
    (`NFCCHAMP | PRO BOWL | SUPERBOWL | STAFF WEEK | RE-SIGN WEEK`); `SUPERBOWL` OCR'd glued and
    the strip's `RE-SIGN WEEK` tile was read as the phase, so the season walk ended one stop early
    and the offseason loop simmed the Super Bowl. More than one phase label on a frame means none
    of them is the hub's own header, so the read is None and the stop comes from the save.
    """
    strip = fixture_frame("hub_stage_strip_0039")
    assert jobs.read_header(strip) is None
    # the same walk's Weekly Hub, whose own header IS the Super Bowl, still reads it
    header = fixture_frame("hub_stage_header_0033")
    assert jobs.read_header(header) == {"year": None, "phase": "SUPER BOWL", "week": None}


# ------------- M-4474 N1/N2: a box narrower than the drawn token never reads a cut week
def _with_box(name, text, width, height):
    """The fixture's frame with one OCR word's box resized at its top-left corner."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    words = [dict(w) for w in doc["words"]]
    target = next(w for w in words if str(w.get("text") or "") == text)
    x, y, w, h = target["box"][:4]
    target["box"] = [x, y, w * width, h * height]
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, words, doc["lines"], doc.get("size") or [1920, 1080])


def test_a_carried_box_narrower_than_its_digits_never_reads_the_trailing_one():
    """M-4474 N1 HIGH: the carried-path fallback read the last digit of a two-digit week.

    P6WINDOW `week_10/0031` draws `2027: WEEK 11` and OCR read `2027:` + `WEEK11`; when that
    token's box is narrower than the drawn text (39.2 x 16.8 on the audit's repro), the letters
    cell could not be measured and the old fallback placed the week at the box's right edge —
    inside the `11` — so the cell read the trailing `1` at both upscales and a **2027/W1 save was
    accepted on both tile states**. A real frame whose letters cannot be measured now proves no
    week: the header is unproven and the run stops.
    """
    narrow = _with_box("hub_week_carried_f1b_0011", "WEEK11", 39.2 / 49.0, 16.8 / 28.0)
    assert jobs.read_header(narrow) == {"year": 2027, "phase": "WEEK", "week": None}
    assert header_band.reread_week_digits(narrow) is None
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(narrow, 2027, 1, tile=proved) is not None, proved


def test_a_glued_box_that_ends_inside_the_week_reads_the_whole_week_or_nothing():
    """M-4474 N2 MED: a glued token whose OCR box ends inside the week read a truncated digit.

    `2027: WEEK 17` (p5loopd `week_07-3/0035`) arrives as one word `2027:WEEK17`; at ×0.6 width
    the box ends inside the `17` and the old fixed right edge cut the run after its first digit,
    so the cell read **11**. The token's right edge is now the first blank run one glyph high, so
    the drawn 17 is read whole; a box so short it cannot reach the digits proves nothing rather
    than a cut week. Either way an 11 save never loads.
    """
    cut = _with_box("hub_week_glued_2digit_0017", "2027:WEEK17", 0.6, 1.2)
    assert jobs.read_header(cut)["week"] in (None, 17)
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(cut, 2027, 11, tile=proved) is not None, proved

    short = _with_box("hub_week_glued_2digit_0017", "2027:WEEK17", 0.9, 0.6)
    assert jobs.read_header(short) == {"year": 2027, "phase": "WEEK", "week": None}
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(short, 2027, 11, tile=proved) is not None, proved


# ------------------- M-4474 N3: a phase comes only from the hub header's own position
def _measured_frame(lines, size=(1920, 1080)):
    """A frame from measured OCR lines: each line is its own list of (text, box) pairs."""
    words = [{"text": t, "box": list(b), "line": i}
             for i, line in enumerate(lines) for t, b in line]
    return Frame(None, words, [" ".join(t for t, _ in line) for line in lines], size)


def test_a_stage_strip_on_the_gameday_and_advance_screens_never_names_the_phase():
    """M-4474 N3 MED: 90 HUB_GAMEDAY and 133 ADVANCE_MENU frames read PRO BOWL from the stage strip.

    Both screens draw the postseason strip (`NFCCHAMP | PRO BOWL | SUPERBOWL`, at y≈0.19-0.21 and
    x/W 0.29 and further right) while the hub header — when there is one — is drawn at the top
    left (x/W ≤ 0.18). `PROTORUNC/week_15/0023` (HUB_GAMEDAY) and `p5sh2/week_18/0030`
    (ADVANCE_MENU) each read PRO BOWL at the boxed positions below; the phase is now taken only
    from the header's own position, so both give None and the stop comes from the save.
    """
    gameday = _measured_frame([[("NFCCHAMP", [917, 213, 92, 19])],
                               [("PRO", [1095, 208, 31, 18]), ("BOWL", [1131, 208, 47, 18])],
                               [("SUPERBOWL", [1245, 208, 103, 18])]])
    assert jobs.read_header(gameday) is None
    advance = _measured_frame([[("NFCCHAMP", [912, 231, 100, 20])],
                               [("PRO", [1105, 225, 34, 20]), ("BOWL", [1144, 225, 51, 20])],
                               [("SUPERBOWL", [1268, 225, 111, 20])]])
    assert jobs.read_header(advance) is None


def test_the_hub_header_position_still_names_the_phase_beside_a_strip():
    """P6REH `week_20/0032`'s STAFF header (x/W 0.179, y/H 0.235) still reads beside the strip.

    The header is the left-most line; a strip or news label further across the page is not a
    competing label on that header, so it is not what makes a frame ambiguous (M-4474 N3).
    """
    staff = _measured_frame([[("STAFF", [344, 254, 90, 36]), ("WEEK", [441, 254, 89, 36])],
                             [("SUPERBOWL", [1245, 208, 103, 18])]])
    assert jobs.read_header(staff) == {"year": None, "phase": "STAFF", "week": None}
    super_bowl = _measured_frame([[("SUPER", [229, 168, 65, 24]), ("BOWL", [299, 168, 60, 24])],
                                  [("NFCCHAMP", [917, 213, 92, 19])]])
    assert jobs.read_header(super_bowl) == {"year": None, "phase": "SUPER BOWL", "week": None}


# ------------------- M-4474 item 5 / JR 2026-12-11: the one-digit band settle
def test_a_one_digit_band_week_settles_a_proved_tile_and_a_two_digit_never_does():
    """JR's 2026-12-11 ruling (audit-c1 M-4474 item 5, M-4477): a one-digit band read stays a
    candidate for the proved-tile one-digit settle; a two-digit disagreement always stops.

    F3's null leaves 23 corpus frames where OCR read 1 for a drawn 7 and the band read 7 right;
    the parent settled them on the proved tile's one-digit reread and refusing them cost 23 right
    saves. `hub_week_one_digit_band_0007` is that shape (OCR WEEK 1, band 7, drawn 2026): its 7
    save now loads on a proved tile and still stops unproved, while 1 stops both ways. The drawn
    15 / OCR 16 frame is the two-digit shape and never settles (M-4299).
    """
    one = fixture_frame("hub_week_one_digit_band_0007")
    assert jobs.read_header(one) == {"year": 2026, "phase": "WEEK", "week": None}
    assert header_band.reread_week_digits(one) == 7
    assert _verify_stops(one, 2026, 7, tile="TUNE-RPLY") is None
    assert _verify_stops(one, 2026, 7, tile="") is not None
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(one, 2026, 1, tile=proved) is not None, proved

    two = fixture_frame("hub_week_2digit_15")
    assert jobs.read_header(two)["week"] is None and header_band.reread_week_digits(two) == 15
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(two, 2026, 15, tile=proved) is not None, proved
        assert _verify_stops(two, 2026, 16, tile=proved) is not None, proved


def _widened_week_box(name, factor):
    """`fixture_frame(name)` with the header `WEEK` word's box widened by `factor`, audit-cp's method.

    audit-cp's F1 repro (M-4514) widened the OCR WEEK box on the real frame — the same perturbation
    class as N1/N2 — because Windows OCR's box for this word runs 24-44 px wide on the corpus. The
    fixture keeps the real frame's words and boxes; only the test's own copy is widened."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    words = [dict(w) for w in doc["words"]]
    size = doc.get("size") or [1920, 1080]
    index = next(i for i, w in enumerate(words)
                 if str(w.get("text") or "").strip() == "WEEK" and w.get("box")
                 and w["box"][1] < 0.3 * size[1] and w["box"][0] < 700)
    x, y, w, h = words[index]["box"][:4]
    words[index]["box"] = [x, y, w * factor, h]
    return Frame(str(FIXTURES / doc["png"]), words, doc["lines"], size)


@pytest.mark.parametrize("name,factor,year,token,band,trailing", [
    ("hub_week_spaced_2digit_0011", 1.2, 2026, "II", 11, 1),     # p4tune 0110, drawn WEEK 11
    ("hub_week_spaced_2digit_0015", 1.2, 2026, "15", 15, 5),     # p5loop3 week_14/0036, drawn 15
    ("hub_week_spaced_2digit_0018", 1.2, 2026, "18", 18, 3),     # 2026-12-04_152748_quit/0002, drawn 18
    ("hub_week_spaced_2digit_0010", 1.4, 2027, "10", 10, 1),     # P6WINDOW week_10/0021, drawn 10
])
def test_a_spaced_two_digit_weeks_band_read_never_settles_a_wrong_one_digit_save(
        name, factor, year, token, band, trailing):
    """audit-cp M-4514 F1 HIGH: the one-digit settle trusted a spaced two-digit week's trailing digit.

    On a spaced header the band's week cell starts at the OCR WEEK box's right edge, so a box drawn
    1.2-1.4x wide starts the cell inside the first digit and the band reads only the second
    (drawn 11 -> 1, 15 -> 5, 18 -> 3/8, 10 -> 1). F3 correctly nulls the week (OCR and band
    disagree), and the proved-tile one-digit settle then trusted the band: 51 wrong accepts over
    12,666 perturbations on 47 real frames, all on the proved tile (the parent stopped every one).
    All 44 legitimate settles carry a one-glyph OCR token (`1` or `8`), so the settle now requires
    OCR's own week text to be one glyph; a two-glyph token stops for a person on both tiles.
    """
    frame = _widened_week_box(name, factor)
    assert jobs.read_header(frame) == {"year": year, "phase": "WEEK", "week": None}
    assert jobs._ocr_week_token(frame) == token
    assert not jobs._ocr_week_is_one_glyph(frame)
    assert header_band.reread_week_digits(frame) == trailing      # the cell cuts to the last digit
    assert header_band.reread_week_digits(frame) != band
    for tile in ("TUNE-RPLY", ""):
        # the wrong one-digit save the settle used to accept, and the drawn week's own save
        assert _verify_stops(frame, year, trailing, tile=tile) is not None, (name, tile, trailing)
        assert _verify_stops(frame, year, band, tile=tile) is not None, (name, tile, band)
    # the legitimately settled shape still carries one glyph and still loads its own week
    control = fixture_frame("hub_week_one_digit_band_0007")
    assert jobs._ocr_week_is_one_glyph(control)
    assert _verify_stops(control, 2026, 7, tile="TUNE-RPLY") is None


def test_a_widened_week_box_cannot_cut_a_one_digit_week_to_another_glyph():
    """audit-cp M-4514 F1, the one-glyph half: a drawn `2027: WEEK 8`, OCR `8`, band read `1`.

    The one-glyph gate alone does not cover this shape: OCR's token is a legitimate `8`, so the
    settle is allowed, and the OCR-box-anchored band cell starts inside the glyph and reads 1
    (the same widened box that cut a spaced two-digit week to its trailing digit). The settle now
    trusts the cell measured from the drawn K, so the 8 save still loads on a proved tile and a
    W1 save stops on both tiles. Three real p5sh2 frames (`week_07-2/0038-0040`) draw this shape.
    """
    frame = _widened_week_box("hub_week_spaced_1digit_0008", 1.2)
    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": None}
    assert jobs._ocr_week_token(frame) == "8" and jobs._ocr_week_is_one_glyph(frame)
    assert header_band.reread_week_digits(frame) == 1               # the box-anchored cell's cut
    assert header_band.reread_week_digits_measured(frame) == 8      # measured from the drawn K
    assert _verify_stops(frame, 2027, 1, tile="TUNE-RPLY") is not None
    assert _verify_stops(frame, 2027, 1, tile="") is not None
    # the frame IS the 8 header, so the measured cell settles its own save on the proved tile only
    assert _verify_stops(frame, 2027, 8, tile="TUNE-RPLY") is None
    assert _verify_stops(frame, 2027, 8, tile="") is not None


@pytest.mark.parametrize("name", ["hub_week_p6reh_w9_0031", "hub_week_p6reh3_w9_0019"])
def test_a_week_the_band_cannot_measure_stops_a_wrong_one_digit_save(name):
    """audit-cp M-4538 N1 HIGH: the settle's ordinary-reread fallback accepted a wrong save.

    P6REH `week_05/0031` and P6REH3 `week_08/0019` draw 2026 WEEK 9. With the OCR WEEK box ×1.2 the
    header carries no week (OCR's 9 and the band's cell disagree), the ordinary box-anchored reread
    cuts the drawn 9 to 1, and the read measured from the drawn K cannot be located (None). The
    settle's `trusted_week = measured if measured is not None else rw` then settled a 2026/W1 save
    on the proved tile; the unproved tile stopped. Measured None now means **no settle**: the W1
    save stops on both tiles, and so does the frame's own W9 save (a person looks). The control
    still settles: `hub_week_one_digit_band_0007`'s measurable cell reads its drawn 7 and loads.
    """
    frame = _widened_week_box(name, 1.2)
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": None}
    assert jobs._ocr_week_token(frame) == "9" and jobs._ocr_week_is_one_glyph(frame)
    assert header_band.reread_week_digits(frame) == 1              # the box-anchored cell's cut
    assert header_band.reread_week_digits_measured(frame) is None  # nothing measured from a drawn K
    for tile in ("TUNE-RPLY", ""):
        assert _verify_stops(frame, 2026, 1, tile=tile) is not None, (name, tile)
        assert _verify_stops(frame, 2026, 9, tile=tile) is not None, (name, tile)
    control = fixture_frame("hub_week_one_digit_band_0007")
    assert header_band.reread_week_digits_measured(control) == 7
    assert _verify_stops(control, 2026, 7, tile="TUNE-RPLY") is None
    assert _verify_stops(control, 2026, 7, tile="") is not None



# ------------------- M-4985: CPU OCR glues year+WEEK and leaves the week digit its own word
def _copy_frame(name, edit_words=None, lines=None):
    """The fixture frame with edited OCR words/lines; the PNG stays the fixture's own."""
    frame = fixture_frame(name)
    words = [dict(w) for w in frame.words]
    if edit_words is not None:
        edit_words(words)
    return Frame(frame.png, words, lines if lines is not None else frame.lines, frame.size)


@pytest.mark.parametrize("name,year,week", [
    ("glyph_2027_week_6_0016", 2027, 6),
    ("glyph_2027_week_7_0018", 2027, 7),
])
def test_a_glued_year_week_token_plus_a_separate_digit_word_is_read(name, year, week):
    """M-4985 (FATWINDOW4 2027 WEEK 6->7 block): OCR reads `2027:WEEK` + `6` on one line.

    The token ends at WEEK and the digit is a separate word; the old anchors refused any glued
    token with a word after it, so drawn_year was None and the right save stopped. The token now
    anchors the year cell and the adjacent digit word bounds the week cell, both proved from the
    drawn glyphs.
    """
    frame = fixture_frame(name)
    token = next(w for w in frame.words if str(w.get("text") or "") == f"{year}:WEEK")
    digit = next(w for w in frame.words if w["line"] == token["line"] and w is not token)
    assert digit["text"] == str(week)

    assert header_band.glued_token(frame) is token
    assert jobs.read_header(frame) == {"year": year, "phase": "WEEK", "week": week}
    assert header_band.drawn_year(frame) == year
    assert header_band.reread_year_digits(frame) == year
    assert header_band.reread_week_digits(frame) == week
    assert header_band.reread_week_digits_measured(frame) == week
    assert header_band.read_glued_header(frame) == {"year": year, "phase": "WEEK", "week": week}
    assert header_band.read_band_header(frame) == {"year": year, "phase": "WEEK", "week": week}

    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(frame, year, week, tile=proved) is None, proved
        assert _verify_stops(frame, year, week + 1, tile=proved) is not None, proved
        assert _verify_stops(frame, year - 1, week, tile=proved) is not None, proved


def test_a_mixed_glued_header_refuses_a_sentence_or_a_non_digit_word():
    """M-4985 refusals: two or more words after the token, or a non-digit word, is no header."""
    base = "glyph_2027_week_6_0016"

    def add_extra(words):
        words.append({"text": "EXTRA", "box": [335, 141, 40, 28], "line": 13})

    two = _copy_frame(base, add_extra)
    assert header_band.glued_token(two) is None
    assert header_band.anchor(two) == (None, None)
    assert header_band.read_glued_header(two) is None
    assert header_band.read_band_header(two) is None
    assert jobs.read_header(two)["week"] is None
    assert _verify_stops(two, 2027, 6) is not None

    def non_digit(words):
        for w in words:
            if w["line"] == 13 and w.get("text") == "6":
                w["text"] = "AT"

    word = _copy_frame(base, non_digit)
    assert header_band.glued_token(word) is None
    assert header_band.anchor(word) == (None, None)
    assert header_band.read_glued_header(word) is None
    assert header_band.read_band_header(word) is None
    assert jobs.read_header(word)["week"] is None
    assert _verify_stops(word, 2027, 6) is not None


def test_a_mixed_glued_header_refuses_a_far_or_other_line_digit():
    """M-4985 refusals: a digit far from the token, or on another line, is not its week cell."""
    base = "glyph_2027_week_6_0016"

    def far_digit(words):
        for w in words:
            if w["line"] == 13 and w.get("text") == "6":
                w["box"] = [390, 141, 9, 28]

    far = _copy_frame(base, far_digit)
    assert header_band.glued_token(far) is None
    assert header_band.anchor(far) == (None, None)
    assert header_band.read_glued_header(far) is None
    assert jobs.read_header(far)["week"] is None
    assert _verify_stops(far, 2027, 6) is not None

    def other_line(words):
        for w in words:
            if w["line"] == 13 and w.get("text") == "6":
                w["line"] = 14
                w["box"] = [309, 171, 9, 28]

    other = _copy_frame(base, other_line)
    assert header_band.glued_token(other) is None
    assert header_band.read_glued_header(other) is None
    assert jobs.read_header(other)["week"] is None
    assert _verify_stops(other, 2027, 6) is not None


def test_a_mixed_glued_header_digit_word_disagreeing_with_the_drawn_digit_is_refused():
    """M-4985 refusal: the OCR digit word must agree with the drawn cell it names."""
    def misread(words):
        for w in words:
            if w["line"] == 13 and w.get("text") == "6":
                w["text"] = "9"

    frame = _copy_frame("glyph_2027_week_6_0016", misread)
    assert jobs.read_header(frame) == {"year": 2027, "phase": "WEEK", "week": None}
    assert header_band.reread_week_digits(frame) == 6
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(frame, 2027, 9, tile=proved) is not None, proved
    # The proved tile may still settle the drawn week 6 from the pixels; the unproved tile stops.
    assert _verify_stops(frame, 2027, 6, tile="") is not None


def test_a_mixed_glued_header_whose_digit_cell_does_not_read_refuses_on_both_tiles(tmp_path):
    """M-4985 refusal: a digit word over a blank drawn cell proves nothing on either tile."""
    from PIL import Image, ImageDraw

    image = Image.open(FIXTURES / "glyph_2027_week_6_0016.png").convert("RGB")
    ImageDraw.Draw(image).rectangle((307, 142, 322, 167), fill=(0, 0, 0))
    png = tmp_path / "glyph_2027_week_6_blank_digit.png"
    image.save(png)

    frame = fixture_frame("glyph_2027_week_6_0016")
    blank = Frame(str(png), frame.words, frame.lines, frame.size)
    assert jobs.read_header(blank) == {"year": 2027, "phase": "WEEK", "week": None}
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(blank, 2027, 6, tile=proved) is not None, proved


def test_a_mixed_glued_header_with_a_blanked_year_cell_stays_unproven(tmp_path):
    """M-4985 refusal / R1-b: an unproven drawn year never settles a save."""
    from PIL import Image, ImageDraw

    image = Image.open(FIXTURES / "glyph_2027_week_6_0016.png").convert("RGB")
    ImageDraw.Draw(image).rectangle((226, 142, 262, 167), fill=(0, 0, 0))
    png = tmp_path / "glyph_2027_week_6_blank_year.png"
    image.save(png)

    frame = fixture_frame("glyph_2027_week_6_0016")
    blank = Frame(str(png), frame.words, frame.lines, frame.size)
    assert header_band.drawn_year(blank) is None
    assert jobs.read_header(blank)["week"] is None
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(blank, 2027, 6, tile=proved) is not None, proved


# ------------------- T-23: independent year/week signal on the header read (no false stops)
def _header_words_frame(name, year_text=None, week_text=None):
    """Synthetic OCR wording over the fixture's own drawn pixels (the pixel proof stays real)."""
    frame = fixture_frame(name)
    words = [dict(w) for w in frame.words]
    lines = list(frame.lines)
    hidx = next(i for i, w in enumerate(words)
                if re.fullmatch(r"20\d\d[.:,]", str(w.get("text") or "")))
    hline = words[hidx]["line"]
    if year_text is not None:
        words[hidx]["text"] = year_text
    if week_text is not None:
        for w in words:
            if w["line"] == hline and re.fullmatch(r"[0-9IL|!O]{1,2}",
                                                   str(w.get("text") or "")):
                w["text"] = week_text
    if 0 <= hline < len(lines):
        text = lines[hline]
        if year_text is not None:
            text = re.sub(r"20\d\d[.:,]?", year_text, text, count=1)
        if week_text is not None:
            text = re.sub(r"(WEEK\s*)\S+", lambda m: m.group(1) + week_text, text, count=1)
        lines[hline] = text
    return Frame(frame.png, words, lines, frame.size)


def test_t23_103_frame_class_restores_drawn_year_and_band_week_signal():
    """T-23: a 103-frame class look draws `2026: WEEK 1` but OCR reads `2028: WEEK 1`.

    The independent signal is restored on the live read: the drawn year wins and the band's own
    week corroborates OCR's 1. The right 2026 WEEK 1 save is accepted on both tiles and the wrong
    2028 one stops; a wrong week stops too. This is the false-stop class the loosened stop was
    trading away.
    """
    frame = fixture_frame("hub_week_ocr_year_044928_0001")
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": 1}
    assert header_band.drawn_year(frame) == 2026
    assert header_band.reread_week_digits(frame) == 1
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(frame, 2026, 1, tile=proved) is None, proved
        assert _verify_stops(frame, 2028, 1, tile=proved) is not None, proved
        assert _verify_stops(frame, 2026, 2, tile=proved) is not None, proved


def test_t23_drawn_two_digit_week_is_a_second_signal_but_not_a_false_stop():
    """T-23: pixels draw 2026 WEEK 13; synthetic OCR reads `2028: WEEK 13` (the same class).

    The band's two-digit 13 corroborates the OCR week and the drawn 2026 year replaces the
    misread one, so the right save loads and the wrong year/week saves stop on both tiles. The
    two-digit pixel read is used only to corroborate/refuse — it never settles a disagreement.
    """
    frame = _header_words_frame("hub_week_2digit_13", year_text="2028:", week_text="13")
    assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": 13}
    assert header_band.drawn_year(frame) == 2026
    assert header_band.reread_week_digits(frame) == 13
    for proved in ("TUNE-RPLY", ""):
        assert _verify_stops(frame, 2026, 13, tile=proved) is None, proved
        assert _verify_stops(frame, 2028, 13, tile=proved) is not None, proved
        assert _verify_stops(frame, 2026, 18, tile=proved) is not None, proved


def test_t23_true_wrong_week_and_wrong_year_mismatch_stops():
    """T-23 true mismatch: pixels draw 2026 WEEK 13 while OCR reads `2026: WEEK 18` (or both
    fields wrong). `read_header` leaves the week unproven, so neither a wrong-week save nor a
    wrong-year save loads on either tile."""
    wrong_week = _header_words_frame("hub_week_2digit_13", week_text="18")
    assert jobs.read_header(wrong_week) == {"year": 2026, "phase": "WEEK", "week": None}
    assert header_band.reread_week_digits(wrong_week) == 13
    for proved in ("TUNE-RPLY", ""):
        for save_year, save_week in ((2026, 18), (2026, 13), (2028, 13)):
            assert _verify_stops(wrong_week, save_year, save_week, tile=proved) is not None, (
                proved, save_year, save_week)

    both_wrong = _header_words_frame("hub_week_2digit_13", year_text="2028:", week_text="18")
    assert jobs.read_header(both_wrong) == {"year": 2026, "phase": "WEEK", "week": None}
    for proved in ("TUNE-RPLY", ""):
        for save_year, save_week in ((2028, 18), (2026, 18), (2026, 13)):
            assert _verify_stops(both_wrong, save_year, save_week, tile=proved) is not None, (
                proved, save_year, save_week)

    # A proven header with a real wrong-week or wrong-year disk save is refused directly too.
    proven = _header_words_frame("hub_week_2digit_13", year_text="2028:", week_text="13")
    assert jobs.read_header(proven) == {"year": 2026, "phase": "WEEK", "week": 13}
    assert jobs._headers_agree({"year": 2026, "phase": "WEEK", "week": 13},
                               {"year": 2026, "phase": "WEEK", "week": 18},
                               tile="TUNE-PSHD", frame=proven) is False
    assert jobs._headers_agree({"year": 2026, "phase": "WEEK", "week": 13},
                               {"year": 2028, "phase": "WEEK", "week": 13},
                               tile="TUNE-PSHD", frame=proven) is False


def test_t23_wek_short_word_reads_the_drawn_week_directly_never_the_ocr_digit():
    """T-23 LOW: the `WEK` fixture path recovers the drawn week from the pixels directly.

    `hub_week_12_0190` draws `2026: WEEK 12`; OCR read the short word `WEK` with the digit
    `18` (and either a matching or a wrong OCR year). Because the `WEK` box ends inside the
    drawn K, the band measures the cell from the drawn letters and reads the drawn 12 itself —
    there is no OCR-week comparison on this path. So 2026/W12 loads and 2026/W18 stops on both
    tile states. This pins the measured result of audit M-5471; the ordinary OCR-week path's
    W13/W18 disagreement still leaves the header unproven in the test above."""
    base = fixture_frame("hub_week_12_0190")
    year_word, _week_word, digit_word = header_band._anchor_words(base)
    assert year_word is not None and digit_word is not None
    for year_text in ("2026:", "2028:"):
        words = [dict(w) for w in base.words]
        words[base.words.index(year_word)]["text"] = year_text
        words[base.words.index(digit_word)]["text"] = "18"
        lines = [line.replace("2026: WEK 12", f"{year_text} WEK 18") for line in base.lines]
        frame = Frame(base.png, words, lines, base.size)
        assert any("WEK 18" in line for line in lines)
        assert jobs.read_header(frame) == {"year": 2026, "phase": "WEEK", "week": 12}
        assert header_band.drawn_year(frame) == 2026
        assert header_band.reread_week_digits(frame) == 12
        for proved in ("TUNE-PSHD", ""):
            assert _verify_stops(frame, 2026, 12, tile=proved, save="CAREER-TUNE-PSHD") is None, (
                year_text, proved)
            assert _verify_stops(frame, 2026, 18, tile=proved, save="CAREER-TUNE-PSHD") is not None, (
                year_text, proved)


def test_t23_explicit_head_reread_receipt_and_save_first_evidence_are_kept(capsys):
    """T-23 keeps the explicit `head` reread receipt and T-22's save-first load check intact."""
    from types import SimpleNamespace as NS

    frame = fixture_frame("hub_week_ocr_year_044928_0001")
    head_2028 = {"year": 2028, "phase": "WEEK", "week": 1}
    disk_2026 = {"year": 2026, "phase": "WEEK", "week": 1}
    stopped = []
    pilot = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-PSHD",
               stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
    jobs._verify_loaded(pilot, "CAREER-TUNE-PSHD", Path("/nonexistent"),
                        head=head_2028, disk=disk_2026)
    out = capsys.readouterr().out
    assert stopped == []
    assert "trusting disk 2026 WEEK 1 for OCR read 2028 WEEK 1" in out
    # Without the proved tile the same explicit-head disagreement still stops.
    stopped.clear()
    pilot.tile_verified_this_run = ""
    jobs._verify_loaded(pilot, "CAREER-TUNE-PSHD", Path("/nonexistent"),
                        head=head_2028, disk=disk_2026)
    assert stopped and stopped[0][1] is True

    # T-22 save-first load check: the hub read is returned as evidence only, never a stop.
    evidence_stops = []
    sf = NS(dry_run=False, frame=frame, tile_verified_this_run="TUNE-PSHD",
            loaded_franchise="TUNE-PSHD",
            stop=lambda msg, *a, **kw: evidence_stops.append(msg))
    out_sf = jobs._verify_loaded_save_first(sf, "CAREER-TUNE-PSHD",
                                            disk={"year": 2028, "phase": "WEEK", "week": 1})
    assert evidence_stops == []
    assert out_sf == {"hub_header": {"year": 2026, "phase": "WEEK", "week": 1},
                      "save_header": {"year": 2028, "phase": "WEEK", "week": 1}}


def test_t23_colon_band_path_unreadable_year_stays_unproven(tmp_path):
    """T-23: the colon/`WEK` band path trusted the OCR year when the drawn year cell did not
    read. A synthetic `2028: WEEK` line over the real 2026 WEEK 4 frame with its year cell
    blanked accepted a 2028 save on both tiles; it is now an unproven WEEK header and stops."""
    from PIL import Image, ImageDraw
    from types import SimpleNamespace as NS

    image = Image.open(FIXTURES / "hub_week4_mangled_0022.png").convert("RGB")
    ImageDraw.Draw(image).rectangle((238, 140, 281, 166), fill=(0, 0, 0))
    png = tmp_path / "colon_blank_year.png"
    image.save(png)
    frame = Frame(str(png),
                  [{"text": "2028:", "box": [242, 144, 37, 16], "line": 0},
                   {"text": "WEEK", "box": [283, 144, 36, 16], "line": 0}],
                  ["2028: WEEK"])
    assert header_band.anchor(frame) != (None, None)
    assert header_band.read_band_header(frame) == {
        "year": 2028, "phase": "WEEK", "week": None}
    assert jobs.read_header(frame) == {"year": 2028, "phase": "WEEK", "week": None}
    for proved in ("TUNE-PSHD", ""):
        for save_year, save_week in ((2028, 4), (2026, 4)):
            stopped = []
            pilot = NS(dry_run=False, frame=frame, tile_verified_this_run=proved,
                       stop=lambda msg, *a, **kw: stopped.append((msg, kw.get("safety"))))
            jobs._verify_loaded(pilot, "CAREER-TUNE-PSHD", Path("/nonexistent"),
                                disk={"year": save_year, "phase": "WEEK", "week": save_week})
            assert stopped and stopped[0][1] is True, (proved, save_year, save_week)
