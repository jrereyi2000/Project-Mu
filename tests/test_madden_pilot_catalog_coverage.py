"""builder-37 (2026-11-17): the unrecognised-screen corpus — the title's `SPORTS` reading and the
catalogued known-unknown signatures.

Offline only. Every frame is a saved look copied from `data/pilot_runs/` into
`tests/fixtures/pilot_unknowns/` (README there names each one); no PC, no database, no save.

The brief was the largest failure class in `data/pilot_runs`: **12 runs stopped with
`unrecognised screen for 21 looks`**. Replaying all 8,944 saved looks through today's catalog puts
**10 of the 12 runs' frames back on a catalogued screen** (builder-27's `*ROSTER*` hubs, the
ADVANCE_MENU, ACCOUNT_ERROR and `*MADDEN*` title work) and leaves two frames classes:

* the **title screen** whose OCR read the EA SPORTS roundel as `SPORTS` and none of the MADDEN word
  — a real screen with a real control, so it is a catalog **entry** (an `also` reading of
  `TITLE_SCREEN`: same pixels, same prompt, same exit, so `jobs.BOOT_SCREENS`, `quit`'s title route
  and the step engine need no new name);
* the **MADDEN load art** (`SPORTS` with no prompt) and the **sim overlay**
  (`Simulating … / ADVANCING TO NEXT WEEK`), which are loads with nothing to press — so they are
  **known-unknowns** (`catalog["unknowns"]`), named in the stop and the hand-back but still
  UNKNOWN, so no key can ever be pressed on one.

The tests below prove both halves, plus the safety properties that make them safe: a reading never
bypasses its screen's `none` list, a known-unknown never authorises a key, a classified screen is
never given a signature, and the 21-look budget is unchanged.
"""
import json
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import jobs, step_advance
from tools.madden_pilot.navigate import TAP_HOLD_S, Forbidden, Pilot, Stuck, Unknown
from tools.madden_pilot.screens import (UNKNOWN, Frame, classify, load_catalog, matches,
                                        unknown_signature)

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_unknowns"
CORPUS = Path(__file__).resolve().parents[1] / "data" / "pilot_runs"


def fixture_frame(name):
    """A saved look as `screens.Frame`: its own words, lines, size and (when kept) its own PNG."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, doc.get("words") or [], doc.get("lines") or [], doc.get("size"))


def words_frame(lines, png=None):
    words = []
    for i, line in enumerate(lines):
        for j, word in enumerate(str(line).split()):
            words.append({"text": word, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i})
    return Frame(png, words)


class _FrameDriver:
    """Shows one frame forever and records every key. No PC, no window."""

    def __init__(self, frame):
        self.frame, self.keys, self.looks = frame, [], 0

    def call(self, cmd):
        if cmd[0] == "look":
            self.looks += 1
            return {"ok": True, "words": self.frame.words, "lines": self.frame.lines,
                    "size": self.frame.size}
        if cmd[0] == "key":
            self.keys.append((cmd[cmd.index("--name") + 1], float(cmd[cmd.index("--hold") + 1])))
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}


@pytest.fixture(autouse=True)
def no_real_notice(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


def _pilot(tmp_path, frame, **kwargs):
    driver = _FrameDriver(frame)
    pilot = Pilot(CAT, tmp_path / "run", driver=driver, sleep=lambda s: None,
                  clock=lambda: 0.0, **kwargs)
    return pilot, driver


# ------------------------------------------------------- the title's SPORTS reading (the entry)
def test_the_title_whose_ocr_reads_sports_is_the_title():
    """The M-1801-era title on the frame where OCR read no MADDEN word at all (raw parent: UNKNOWN).

    `data/pilot_runs/2026-11-10_013439_sim-season/steps/0001_TITLE_SCREEN.png` is the first frame of
    one of the twelve 21-look runs: `SPORTS / PRESS ANY BUTTON`, which the `*MADDEN*` anchor cannot
    match."""
    frame = fixture_frame("title_sports_0001")
    assert frame.has("SPORTS") and not frame.has("MADDEN") and frame.has("PRESS ANY BUTTON")
    assert classify(frame, CAT) == "TITLE_SCREEN"


def test_the_shorter_prompt_reads_as_the_title_too():
    """The same reading with `PRESS BUTTON` (the prompt OCR sometimes truncates)."""
    frame = fixture_frame("title_sports_press_button_0001")
    assert frame.has("PRESS BUTTON") and not frame.has("PRESS ANY BUTTON")
    assert classify(frame, CAT) == "TITLE_SCREEN"


def test_the_title_reading_presses_one_tap_space_and_continues(tmp_path):
    """The title's control is its own prompt: one Space, the 0.08 s tap (not the in-game hold)."""
    pilot, driver = _pilot(tmp_path, fixture_frame("title_sports_0001"))
    assert pilot.look()[1] == "TITLE_SCREEN"
    pilot.confirm_on("TITLE_SCREEN", "PRESS ANY BUTTON")
    assert driver.keys == [("space", TAP_HOLD_S)], driver.keys


def test_the_title_reading_cannot_bypass_the_screens_exclusions():
    """An `also` reading carries only `all`/`any`: the screen's own `none` list is still enforced.

    A hub that happens to read `SPORTS` and a prompt word is not the title, and a frame that looks
    like the title but carries no prompt still gets no key."""
    hub = words_frame(["SPORTS", "PRESS BUTTON", "GAMEDAY", "MANAGE ROSTER", "ADVANCE WEEK"])
    assert classify(hub, CAT) != "TITLE_SCREEN"
    promptless = words_frame(["SPORTS", "MADDEN", "NEWS CENTER"])
    assert classify(promptless, CAT) == UNKNOWN


def test_a_promptless_title_frame_gets_no_key(tmp_path):
    """`confirm_needs` is what makes the entry safe: a logo-only frame classifies as the title but
    `confirm_on` refuses to press on it (audit-11 LV2 finding 1, unchanged by the new reading)."""
    pilot, driver = _pilot(tmp_path, words_frame(["MADDEN"]))
    assert pilot.look()[1] == "TITLE_SCREEN"
    with pytest.raises(Forbidden):
        pilot.confirm_on("TITLE_SCREEN", "PRESS ANY BUTTON")
    assert driver.keys == []


def test_the_title_reading_is_one_screen_not_a_new_name():
    """The reading changed no name, so the boot chain, `quit`'s title route and the step engine
    still know the screen: `jobs.BOOT_SCREENS` presses it without a `jobs.py` change."""
    assert "TITLE_SCREEN" in jobs.BOOT_SCREENS
    assert "TITLE_EA_SPORTS" not in CAT["screens"]
    assert any(reading.get("all") == ["*SPORTS*"] for reading in CAT["screens"]["TITLE_SCREEN"]["also"])


def test_a_stepped_session_on_the_title_is_told_to_press_its_prompt():
    """The step engine's own suggestion, from the screen this frame now classifies as.

    Red on the parent: the frame classified UNKNOWN, so the suggestion was `wait` and a stepped
    `quit` looked at the title forever."""
    screen = classify(fixture_frame("title_sports_0001"), CAT)
    suggestion = step_advance.suggest_next_step({"mode": "quit", "status": "handback"},
                                                {"screen": screen})
    assert suggestion == {"action": "confirm", "target": "PRESS ANY BUTTON"}, suggestion


# ------------------------------------------------------- the known-unknowns (the signatures)
KNOWN_UNKNOWNS = [
    ("load_art_0011", "MADDEN_LOAD_ART"),
    ("load_art_ports_0179", "MADDEN_LOAD_ART"),
    ("sim_advancing_0023", "SIM_ADVANCING"),
    ("news_load_0008", "NEWS_LOAD"),
    ("launcher_0001", "LAUNCHER_CONSOLE"),
    ("preparing_game_0003", "PREPARING_GAME"),
    ("probe_overlay_0001", "PROBE_OVERLAY"),
    ("main_menu_online_0001", "MAIN_MENU_OTHER_MODE"),
    ("practice_type_0001", "PRACTICE_TYPE"),
    ("stadium_card_0027", "OPENING_GRAPHICS"),
    ("desktop_0005", "DESKTOP_WINDOW"),
    ("menu_fragment_0005", "MENU_FRAGMENT"),
]


@pytest.mark.parametrize("fixture,signature", KNOWN_UNKNOWNS)
def test_each_known_unknown_names_its_own_saved_frame(fixture, signature):
    """Every verdict in `catalog["unknowns"]` is proved on the frame it was measured on."""
    frame = fixture_frame(fixture)
    assert classify(frame, CAT) == UNKNOWN, "a signature must never become a screen"
    name, entry = unknown_signature(frame, CAT)
    assert name == signature, (name, signature)
    assert entry["reason"] and entry["note"]


def test_a_blank_capture_is_named_and_a_fragment_is_not():
    """`BLANK_FRAME` needs no words *and* no lines; a frame with one footer word is a fragment."""
    assert unknown_signature(Frame(None, [], []), CAT)[0] == "BLANK_FRAME"
    one_word = Frame(None, [{"text": "BACK", "line": 0}])
    assert unknown_signature(one_word, CAT)[0] == "MENU_FRAGMENT"
    assert unknown_signature(Frame(None, [], ["BACK"]), CAT)[0] == "MENU_FRAGMENT"


def test_a_classified_screen_is_never_given_a_signature():
    """The registry is only consulted for UNKNOWN: a hub is a hub, whatever words it also shows."""
    hub = words_frame(["GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER", "2026. WEEK 1", "VS BEARS (0-0-0)"])
    assert classify(hub, CAT) in ("HUB_WEEKLY", "HUB_GAMEDAY")
    assert unknown_signature(hub, CAT) == (None, None)


def test_a_known_unknown_can_never_authorise_a_key():
    """No entry carries a control, an exit, a confirm list or a key — it is a label for a frame,
    not a screen (the pilot's `confirm_on` can only ever find a catalog screen)."""
    for name, entry in CAT["unknowns"].items():
        for field in ("confirm_ok", "exits", "options", "forbidden_keys", "never_select"):
            assert field not in entry, (name, field)
    names = set(CAT["unknowns"])
    for lines in ([], ["SPORTS"], ["BACK"], ["NEWS CENTER", "BREAKING NEWS"]):
        assert classify(words_frame(lines), CAT) not in names


def test_the_split_roundel_is_the_same_load_art():
    """builder-61, 2026-11-18: `FAS PORTS` is the EASPORTS roundel read as two words.

    The card that re-opens out of `DONE EDITING` draws the MADDEN 27 load art for a frame or two;
    on tier-t-verdict's step 0179 Windows OCR split the logo (`FAS PORTS` plus a lone glyph), so
    the `*SPORTS*`/`*MADDEN*` readings missed it and the frame stayed unnamed. A standalone `PORTS`
    token is that reading and only that reading — every other saved look reads `SPORTS` or
    `EASPORTS` as one word.

    Red on the parent: UNKNOWN with no signature.
    """
    frame = fixture_frame("load_art_ports_0179")
    assert [word["text"] for word in frame.words] == ["FAS", "PORTS", "«o»"]
    assert classify(frame, CAT) == UNKNOWN
    name, entry = unknown_signature(frame, CAT)
    assert name == "MADDEN_LOAD_ART"
    assert entry["reason"] == CAT["unknowns"]["MADDEN_LOAD_ART"]["reason"]


@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_the_ports_reading_names_exactly_three_saved_frames():
    """The corpus count for the reading: this batch's card-reload frame plus two older loads.

    A `PORTS` token is not a licence to name a menu. Four saved looks carry the word: the three
    load-art frames gain the name, and the fourth is a live play-call screen (`POWER WING / PORTS
    & CONCEPT` over `COACH SUGGESTIONS`) — already classified, so the registry is never asked, and
    the entry's own `none` list (`COACH SUGGESTIONS`, `PLAYSHEETS`, `1ST`) would refuse it anyway.
    """
    import glob
    carriers, named = [], []
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*.json"))):
        doc = json.loads(Path(path).read_text())
        if not any((word.get("text") or "").strip().upper() == "PORTS"
                   for word in doc.get("words") or []):
            continue
        frame = Frame(doc.get("png"), doc.get("words") or [], doc.get("lines") or [],
                      doc.get("size"))
        carriers.append(path.split("/pilot_runs/")[1])
        if classify(frame, CAT) == UNKNOWN:
            named.append((path.split("/pilot_runs/")[1], unknown_signature(frame, CAT)[0]))
    assert len(carriers) == 4, carriers
    assert len(named) == 3, named
    assert all(name == "MADDEN_LOAD_ART" for _, name in named), named
    play_call = Frame(None, [{"text": "PORTS"}, {"text": "COACH SUGGESTIONS"},
                             {"text": "PLAYSHEETS"}])
    assert unknown_signature(play_call, CAT)[0] != "MADDEN_LOAD_ART"


# ------------------------------------------------------------- the stop a run actually writes
def test_the_twenty_one_look_stop_names_the_load_art(tmp_path):
    """The 014233 run's own ending, with the cause named and the budget unchanged.

    Red on the parent: the reason was a bare `unrecognised screen for 21 looks`, so the hand-back
    said nothing about the frame being the MADDEN load art."""
    pilot, driver = _pilot(tmp_path, fixture_frame("load_art_0011"))
    with pytest.raises(Unknown) as caught:
        for _ in range(100):
            pilot.look()
    # The parent's 20-look budget: 21 pilot looks. (The driver is asked three times per look
    # because the frame carries fewer than `sim.EMPTY_WORDS` words, so `look` re-captures twice —
    # exactly what the real 014233 run did.)
    assert pilot.step == 21 and driver.looks == 63, (pilot.step, driver.looks)
    assert str(caught.value).startswith("unrecognised screen for 21 looks")
    assert "[MADDEN_LOAD_ART: " in str(caught.value)
    stop = json.loads((tmp_path / "run" / "stop.json").read_text())
    assert stop["unknown_signature"] == "MADDEN_LOAD_ART"
    assert "load art" in stop["unknown_reason"]
    assert stop["reason"] == str(caught.value)


def test_the_sim_overlay_stop_names_the_overlay(tmp_path):
    """The 022212 run's one left-over frame: the sim overlay, not a menu."""
    pilot, _ = _pilot(tmp_path, fixture_frame("sim_advancing_0023"))
    with pytest.raises(Unknown) as caught:
        for _ in range(100):
            pilot.look()
    assert "[SIM_ADVANCING: " in str(caught.value)
    stop = json.loads((tmp_path / "run" / "stop.json").read_text())
    assert stop["unknown_signature"] == "SIM_ADVANCING"


def test_a_stop_on_a_known_screen_carries_no_signature(tmp_path):
    """Only an UNKNOWN frame can be a known-unknown; a hub's stop is unchanged."""
    pilot, _ = _pilot(tmp_path, words_frame(["GAMEDAY", "MANAGE ROSTER", "ADVANCE WEEK",
                                             "PLAY SEASON GAME"]))
    pilot.look()
    with pytest.raises(Stuck):
        pilot.stop("no route from HUB_GAMEDAY to HUB_OTHER", kind=Stuck)
    stop = json.loads((tmp_path / "run" / "stop.json").read_text())
    assert "unknown_signature" not in stop
    assert "[" not in stop["reason"]


# ------------------------------------------- the corpus guard (skipped when the runs are absent)
TWELVE = ("2026-11-10_013439_sim-season", "2026-11-10_014049_sim-season",
          "2026-11-10_014233_sim-season", "2026-11-10_015921_quit",
          "2026-11-10_022212_sim-season", "2026-11-10_100733_sim-season",
          "2026-11-10_101342_sim-season", "2026-11-10_201039_quit",
          "2026-11-13_audit-cp_L0_quit", "2026-11-16_140206_quit",
          "2026-11-16_140257_quit", "2026-11-16_140551_quit")


@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_every_frame_left_in_the_twelve_runs_has_a_verdict():
    """The corpus proof: replay the twelve 21-look runs' own saved looks.

    Every frame is either a catalogued screen or carries one of the named signatures — there is no
    silent UNKNOWN left in the class this batch was about. (Frames whose OCR garbled a catalogued
    screen past its anchor, e.g. `MANAGE ROSIER`, are named in the doc as a residual and are not
    given a signature, because naming them would hide a real anchor gap.)"""
    import glob
    seen = {}
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*.json"))):
        run = path.split("/pilot_runs/")[1].split("/")[0]
        if run not in TWELVE:
            continue
        doc = json.loads(Path(path).read_text())
        frame = Frame(doc.get("png"), doc.get("words") or [], doc.get("lines") or [],
                      doc.get("size"))
        if classify(frame, CAT) != UNKNOWN:
            continue
        name, _ = unknown_signature(frame, CAT)
        assert name, f"{path} is UNKNOWN with no signature"
        seen.setdefault(name, 0)
        seen[name] += 1
    assert seen.get("MADDEN_LOAD_ART", 0) >= 21, seen      # 014233's 21 looks, plus 013439's two
    assert seen.get("SIM_ADVANCING", 0) >= 1, seen         # 022212's one left-over frame
    assert not set(seen) - set(CAT["unknowns"]), seen
