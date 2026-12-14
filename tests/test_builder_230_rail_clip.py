"""builder-230: the main menu's mode rail read short because a window covers it (M-4900).

The fatigue probe's `sim-season` run died on `0007`, one look after EXIT MADDEN?'s NO was taken
with Space: the main menu came up with its rail showing `AUTHE` (AUTHENTIC) and `FRA` (FRANCHISE),
classify answered UNKNOWN, `unknown_signature` named `MAIN_MENU_OTHER_MODE`, and a known-unknown
with `policy: handback` ended the repeat with nothing pressed.

The saved frame is copied verbatim into `tests/fixtures/pilot_lv/rail_clip_0007.*` (JSON + PNG, the
JSON's `png` path rewritten) so the tests never read a run directory. On the frame the rail's words
are cut at x=312 of 1920, which is the floating Norton CyberCapture window's own left edge: the
pixels behind it are the window, so — unlike the hub week's drawn digit (`header_band.py`) — no
picture read can recover the words. What is left is the token, and the fix accepts it only as
`clipped_words` allows: three letters or more, strictly inside the label's first word, a prefix of
no other rail label, with the rail itself on the frame, and only for the reading that also needs
all three Franchise card labels. `MAIN_MENU` never takes it, because its only exit presses the rail
tile, which a clipped label cannot verify (plan R7).
"""
import json
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import screens
from tools.madden_pilot.navigate import Forbidden, Pilot, Unknown
from tools.madden_pilot.screens import (Frame, UNKNOWN, classify, clipped_words, load_catalog,
                                        unknown_signature)

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_lv"
CORPUS = [Path(__file__).resolve().parents[1] / "data" / "pilot_runs",
          Path(__file__).resolve().parents[1] / "data" / "tuning"]


def fixture_doc(name="rail_clip_0007"):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def fixture_frame(name="rail_clip_0007"):
    """The saved look as a `screens.Frame`: its own words, lines, PNG and size."""
    doc = fixture_doc(name)
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, doc["words"], doc["lines"], doc.get("size") or [1920, 1080])


def words_frame(lines):
    words = []
    for i, line in enumerate(lines):
        for j, word in enumerate(str(line).split()):
            words.append({"text": word, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i})
    return Frame(None, words, lines, [1920, 1080])


def with_lines(*replacements):
    """The saved frame's lines with some of them swapped, so a test changes one reading only."""
    lines = list(fixture_doc()["lines"])
    for old, new in replacements:
        lines[lines.index(old)] = new
    return words_frame(lines)


class _FrameDriver:
    """Shows one frame forever and records every key. No PC, no window."""

    def __init__(self, frame):
        self.frame, self.keys = frame, []

    def call(self, cmd):
        if cmd[0] == "look":
            return {"ok": True, "words": self.frame.words, "lines": self.frame.lines,
                    "size": self.frame.size}
        if cmd[0] == "key":
            self.keys.append(cmd[cmd.index("--name") + 1])
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}


class _LandingDriver:
    """The saved clipped-rail frame; Right walks its cards and Space on CREATE / LOAD opens the list."""

    def __init__(self, frame):
        self.frame, self.keys, self.cards = frame, [], list(
            CAT["screens"]["FRANCHISE_LANDING"]["options"])
        self.idx = self.cards.index(CAT["screens"]["FRANCHISE_LANDING"]["default"])
        self.screen = "FRANCHISE_LANDING"

    @property
    def highlight(self):
        return self.cards[self.idx]

    def call(self, cmd):
        if cmd[0] == "look":
            if self.screen == "FRANCHISE_LIST":
                return {"ok": True, "lines": ["CURRENT FRANCHISES", "TUNE-FATBASE"],
                        "size": [1920, 1080]}
            return {"ok": True, "words": self.frame.words, "lines": self.frame.lines,
                    "size": self.frame.size}
        if cmd[0] == "key":
            key = cmd[cmd.index("--name") + 1]
            self.keys.append(key)
            if self.screen == "FRANCHISE_LANDING":
                if key == "right":
                    self.idx = min(len(self.cards) - 1, self.idx + 1)
                elif key == "space" and self.highlight == "CREATE / LOAD":
                    self.screen = "FRANCHISE_LIST"
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(seconds, 0.01)


@pytest.fixture(autouse=True)
def no_real_notice(monkeypatch):
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: True)


def make_pilot(tmp_path, driver, highlight=None):
    clock = _Clock()
    return Pilot(CAT, tmp_path, driver=driver, sleep=clock.sleep, clock=clock,
                 highlight_reader=highlight)


# --------------------------------------------------------------- the saved frame and its reading

def test_the_saved_frame_is_the_franchise_landing(tmp_path):
    """Red on the parent: UNKNOWN, which `_unknown_look` turns into the `MAIN_MENU_OTHER_MODE`
    hand-back and ends the run with nothing pressed. `unknown_signature` is only consulted for an
    UNKNOWN frame, so the screen alone is the proof that the hand-back is gone."""
    frame = fixture_frame()
    assert "FRA" in frame.lines and "AUTHE" in frame.lines
    assert classify(frame, CAT) == "FRANCHISE_LANDING"
    assert clipped_words(frame) == {"AUTHENTIC": "AUTHE", "FRANCHISE": "FRA"}
    driver = _FrameDriver(frame)
    pilot = make_pilot(tmp_path, driver)
    assert pilot.look()[1] == "FRANCHISE_LANDING"
    assert driver.keys == []


def test_the_clipped_token_is_evidence_only_never_a_fold():
    """The frame's own text is unchanged: `FRA` is not FRANCHISE anywhere but in the reading, so
    every other rule (a rail tile confirm, the known-unknown's own `RANCHISE` word) reads as before.
    """
    frame = fixture_frame()
    assert frame.has("FRANCHISE") is False
    assert frame.raw_lines[frame.lines.index("FRA")] == "FRA"
    assert screens.OCR_WORD_ALIASES.get("FRA") is None


def test_the_primary_landing_reading_is_unchanged_for_a_whole_word():
    """The new `also` reading cannot widen the old one: a normal `FRANCHISE` + CONTINUE frame is
    still the landing, and the clipped reading needs more than the primary does."""
    assert classify(with_lines(("FRA", "FRANCHISE"), ("AUTHE", "AUTHENTIC")), CAT) == "FRANCHISE_LANDING"
    only_one_card = [line for line in fixture_doc()["lines"]
                     if line not in ("CREATE/LOAD", "SEARCH")]
    assert classify(words_frame(only_one_card), CAT) == UNKNOWN


def test_the_landing_needs_every_card_word_beside_the_clipped_one():
    """`FRA` alone (or with one card) proves nothing: only the three drawn card labels together
    with the clipped rail word make this page."""
    assert classify(with_lines(("SEARCH", "BACK")), CAT) == UNKNOWN
    assert classify(with_lines(("CREATE/LOAD", "BACK")), CAT) == UNKNOWN
    assert classify(with_lines(("CONTINUE", "BACK")), CAT) == UNKNOWN


@pytest.mark.parametrize("old,new", [
    ("AUTHE", "AU"),          # under the three-letter minimum
    ("FRA", "FR"),            # ... the same frame one look earlier read exactly this
])
def test_a_too_short_token_is_no_rail_word(old, new):
    """Below the measured minimum the token is no evidence of a label at all."""
    frame = with_lines((old, new))
    assert new not in clipped_words(frame).values()
    assert classify(frame, CAT) == UNKNOWN


def test_a_longer_unambiguous_fragment_is_still_read():
    """The rule is the prefix, not a length: `FRANCH` is six letters and opens no other rail label,
    so it is the clipped FRANCHISE just as `FRA` is."""
    frame = with_lines(("FRA", "FRANCH"))
    assert clipped_words(frame)["FRANCHISE"] == "FRANCH"
    assert classify(frame, CAT) == "FRANCHISE_LANDING"


def test_the_rail_itself_must_be_on_the_frame():
    """One short fragment could be any word, so a single clipped rail label is no read: the
    measured frame carries two (AUTHENTIC and FRANCHISE) and reads both."""
    frame = with_lines(("AUTHE", "BACK"))
    assert clipped_words(frame) == {}
    assert classify(frame, CAT) == UNKNOWN


def test_a_token_that_is_a_labels_whole_word_is_not_a_clipped_read():
    """`TEAM` beside the header's `TEAM PASS` strip is another word, not TEAM BUILDING cut short —
    otherwise every landing frame would claim a rail word it never showed."""
    frame = with_lines(("AUTHE", "TEAM"), ("FRA", "LIVE"))
    Clipped = clipped_words(frame)
    assert "TEAM BUILDING" not in Clipped and "LIVE EVENTS" not in Clipped


def test_an_ambiguous_prefix_names_no_label():
    """ONLINE opens both ONLINE LEAGUES and ONLINE PLAY, so it is never read as either."""
    frame = with_lines(("AUTHE", "ONLINE"))
    assert "ONLINE LEAGUES" not in clipped_words(frame)
    assert "ONLINE PLAY" not in clipped_words(frame)


def test_main_menu_does_not_take_the_clipped_word():
    """The rail's tile exit is `confirm FRANCHISE`, and a clipped label cannot verify a tile.

    A rail frame with the clipped word and no cards stays UNKNOWN, so no plan and no confirm can
    reach the mode tile from it — the R7 refusal the aliases keep (plan section 3)."""
    frame = with_lines(("CONTINUE", "BACK"), ("CREATE/LOAD", "SELECT"),
                       ("SEARCH", "BACK"))
    assert classify(frame, CAT) == UNKNOWN
    assert unknown_signature(frame, CAT)[0] == "MAIN_MENU_OTHER_MODE"
    assert "clipped" not in CAT["screens"]["MAIN_MENU"]
    assert all("clipped" not in reading
               for reading in [CAT["screens"]["MAIN_MENU"], *CAT["screens"]["MAIN_MENU"].get("also", [])])
    for name, spec in CAT["screens"].items():
        readings = [spec, *(spec.get("also") or [])]
        if any(reading.get("clipped") for reading in readings):
            assert name == "FRANCHISE_LANDING", name


# --------------------------------------------------------------- the hand-back that killed the run

def test_no_readable_rail_word_still_hands_back_with_no_key(tmp_path):
    """A rail frame that carries no readable rail word is still refused, never guessed: the pilot
    stops Unknown on the known-unknown and presses nothing (the path that ended the repeat)."""
    frame = with_lines(("FRA", "FR"), ("AUTHE", "AU"))
    assert classify(frame, CAT) == UNKNOWN
    assert unknown_signature(frame, CAT)[0] == "MAIN_MENU_OTHER_MODE"
    assert frame.text.count("FRANCHISE") == 0 and frame.words
    driver = _FrameDriver(frame)
    pilot = make_pilot(tmp_path, driver)
    with pytest.raises(Unknown):
        pilot.look()
    assert driver.keys == []


def test_a_cardless_rail_frame_hands_back_with_no_key(tmp_path):
    """The same refusal when the rail is readable-but-clipped and the cards are not."""
    frame = with_lines(("CONTINUE", "BACK"), ("CREATE/LOAD", "SELECT"), ("SEARCH", "BACK"))
    driver = _FrameDriver(frame)
    pilot = make_pilot(tmp_path, driver)
    with pytest.raises(Unknown):
        pilot.look()
    assert driver.keys == []


# --------------------------------------------------------------- what the fix has to enable

def test_the_load_route_is_walked_with_verified_presses(tmp_path):
    """From the clipped frame the list is reached the way the catalog says: move onto CREATE / LOAD
    (the card the border reader sees) and press Space on it. No blind press exists on this path."""
    driver = _LandingDriver(fixture_frame())
    pilot = make_pilot(tmp_path, driver, highlight=lambda frame, labels, spec: driver.highlight)
    assert pilot.look()[1] == "FRANCHISE_LANDING"
    pilot.goto("FRANCHISE_LIST")
    assert driver.keys == ["right", "space"]
    assert driver.screen == "FRANCHISE_LIST"
    assert pilot.screen == "FRANCHISE_LIST"


def test_the_landing_confirm_still_refuses_any_other_card(tmp_path):
    """CONTINUE is never confirmed by the load route, clipped rail or not."""
    driver = _LandingDriver(fixture_frame())
    pilot = make_pilot(tmp_path, driver, highlight=lambda frame, labels, spec: driver.highlight)
    pilot.look()
    with pytest.raises(Forbidden):
        pilot.confirm_on("FRANCHISE_LANDING", "CONTINUE")
    assert driver.keys == []


# --------------------------------------------------------------- the corpus guard

@pytest.mark.skipif(not all(path.is_dir() for path in CORPUS), reason="the run corpus is git-ignored")
def test_no_other_saved_look_reads_a_clipped_rail_word():
    """Corpus-wide, the reading is reached by exactly the two copies of the measured frame.

    Every saved step file is replayed through `clipped_words`; a frame it reads can only be the
    fatigue run's `0007` (kept in `data/pilot_runs/rail-miss-0007` and in the tuning run it came
    from), so no other frame's class can move."""
    seen = {}
    for root in CORPUS:
        for path in root.glob("**/steps/*.json"):
            try:
                doc = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(doc, dict) or not doc.get("lines"):
                continue
            reads = clipped_words(Frame(None, doc.get("words") or [], doc["lines"]))
            if reads:
                seen[str(path.relative_to(root.parent))] = reads
    assert seen == {
        "pilot_runs/rail-miss-0007/pilot_2/steps/0007_UNKNOWN.json":
            {"AUTHENTIC": "AUTHE", "FRANCHISE": "FRA"},
        "tuning/runs/fatigue-base/iter_000/pilot_2/steps/0007_UNKNOWN.json":
            {"AUTHENTIC": "AUTHE", "FRANCHISE": "FRA"},
    }, seen
