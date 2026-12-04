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
import glob
import json
import re
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import jobs, screens, step_advance
from tools.madden_pilot.navigate import TAP_HOLD_S, Forbidden, Pilot, Stuck, Unknown
from tools.madden_pilot.screens import (OCR_WORD_ALIASES, UNKNOWN, Frame, classify, load_catalog,
                                        matches, unknown_signature)

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_unknowns"
ALL_FIXTURES = Path(__file__).with_name("fixtures")
PLAYEREDIT = ALL_FIXTURES / "pilot_playeredit"
LOCKED = ALL_FIXTURES / "pilot_advance_locked"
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


# `2026-11-20_083743_sim-season/steps/0013_UNKNOWN.json` — the MADDEN load art with
# `FRANCHISE PATCHING / Patching the offline Franchise save file, please wait..` over it — is named
# by `unknowns.FRANCHISE_PATCHING_PROGRESS` (U4): a `wait` known-unknown with its own `max_s`, because
# `MADDEN_LOAD_ART`'s `none` list carries `FRANCHISE` by design and it is a load, not a screen.
# The set is empty on purpose: it is the assertion that no *new* unnamed PORTS frame appears.
UNNAMED_PORTS_LOADS = set()


@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_every_ports_reading_is_the_load_art_or_a_classified_screen():
    """The corpus property for the split roundel, not a count.

    Four saved looks carried the word when the reading was measured (builder-61, 2026-11-18): the
    three load-art frames gain the name and the fourth is a live play-call screen. The corpus keeps
    growing under live sessions, so the assertion is the thing the entry claims: a standalone
    `PORTS` token never names another known-unknown, a frame that is a catalogued screen is never
    named the load art, and every UNKNOWN carrier is either `MADDEN_LOAD_ART` or
    `FRANCHISE_PATCHING_PROGRESS`, with no unnamed one at all.

    `2026-11-20_083743_sim-season/steps/0013_UNKNOWN.json` is the same `FAS PORTS` load art with
    `FRANCHISE PATCHING / Patching the offline Franchise save file, please wait..` over it.
    `MADDEN_LOAD_ART` refuses it **by design** — its `none` list carries `FRANCHISE`, so the
    Franchise landing page can never be named a load — and it is a load, not a screen, so U4 names it
    with its own `wait` known-unknown with its own `max_s` instead of cataloguing it. `UNNAMED_PORTS_LOADS`
    is therefore empty, which is the assertion that no new unnamed PORTS frame has appeared.
    """
    carriers, unknown_frames, screened = [], [], []
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*.json"))):
        doc = json.loads(Path(path).read_text())
        if not any((word.get("text") or "").strip().upper() == "PORTS"
                   for word in doc.get("words") or []):
            continue
        frame = Frame(doc.get("png"), doc.get("words") or [], doc.get("lines") or [],
                      doc.get("size"))
        rel = path.split("/pilot_runs/")[1]
        carriers.append(rel)
        screen = classify(frame, CAT)
        if screen == UNKNOWN:
            unknown_frames.append((rel, unknown_signature(frame, CAT)[0]))
        else:
            screened.append((rel, screen, unknown_signature(frame, CAT)[0]))
    assert len(carriers) >= 4, carriers
    assert len(set(carriers)) == len(carriers), "one entry per saved look"
    loads = {rel for rel, name in unknown_frames if name == "MADDEN_LOAD_ART"}
    unnamed = sorted(rel for rel, name in unknown_frames if name is None)
    other = [(rel, name) for rel, name in unknown_frames
             if name not in (None, "MADDEN_LOAD_ART", "FRANCHISE_PATCHING_PROGRESS")]
    assert len(loads) >= 3, unknown_frames
    assert other == [], other
    assert unnamed == sorted(UNNAMED_PORTS_LOADS), unnamed
    assert screened, "the live play-call PORTS frame is still a classified screen"
    assert all(name != "MADDEN_LOAD_ART" for _, _, name in screened), screened
    play_call = Frame(None, [{"text": "PORTS"}, {"text": "COACH SUGGESTIONS"},
                             {"text": "PLAYSHEETS"}])
    assert unknown_signature(play_call, CAT)[0] != "MADDEN_LOAD_ART"


# ------------------------------------------------------------- the stop a run actually writes
def test_the_twenty_one_look_stop_names_the_load_art(tmp_path):
    """The 014233 run's own ending, with the cause named (plan U4: a load is a `wait`
    known-unknown, so its own 120 s clock ends it and the 20-look budget does not)."""
    pilot, driver = _pilot(tmp_path, fixture_frame("load_art_0011"))
    pilot.clock = lambda: pilot.step * 1.0             # one second per look, as a 1 s poll is
    with pytest.raises(Unknown) as caught:
        for _ in range(200):
            pilot.look()
    # One second a look: the entry's own `max_s` (120 s) ends it on look 121. (The driver is asked
    # three times per look because the frame carries fewer than `sim.EMPTY_WORDS` words, so `look`
    # re-captures twice — exactly what the real 014233 run did.)
    assert pilot.step == 121 and driver.looks == 363, (pilot.step, driver.looks)
    assert str(caught.value).startswith("MADDEN_LOAD_ART did not clear after 120s")
    assert "[MADDEN_LOAD_ART: " in str(caught.value)
    stop = json.loads((tmp_path / "run" / "stop.json").read_text())
    assert stop["unknown_signature"] == "MADDEN_LOAD_ART"
    assert stop["unknown_policy"] == "wait"
    assert "load art" in stop["unknown_reason"]
    assert stop["reason"] == str(caught.value)


def test_the_sim_overlay_stop_names_the_overlay(tmp_path):
    """The 022212 run's one left-over frame: the sim overlay, not a menu (its own 120 s wait)."""
    pilot, _ = _pilot(tmp_path, fixture_frame("sim_advancing_0023"))
    pilot.clock = lambda: pilot.step * 1.0             # one second per look, as a 1 s poll is
    with pytest.raises(Unknown) as caught:
        for _ in range(200):
            pilot.look()
    assert str(caught.value).startswith("SIM_ADVANCING did not clear after 120s")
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


# ------------------------------------------------ the OCR folds keep every frame's class (U3)
#
# `Frame.__init__` folds the measured misreads (`OCR_WORD_ALIASES`) before anything matches (plan
# §2.6). The fold is narrow — whole words only, four keys — and the guard is that no saved
# reference frame changes its screen because of it. A frame whose OCR carries none of the alias
# words cannot change at all: the fold rewrites nothing else.
ALIAS_TOKENS = re.compile(r"\b(?:" + "|".join(sorted(OCR_WORD_ALIASES)) + r")\b")


def fixture_docs():
    """Every saved reference frame under `tests/fixtures`: (path, png path or None, its JSON)."""
    out = []
    for path in sorted(glob.glob(str(ALL_FIXTURES / "**" / "*.json"), recursive=True)):
        doc = json.loads(Path(path).read_text())
        if not isinstance(doc, dict) or not ("words" in doc or "lines" in doc):
            continue
        root = Path(path).parent
        png = str(root / doc["png"]) if doc.get("png") else None
        out.append((path, png, doc))
    return out


def _doc_frame(png, doc):
    return Frame(png, doc.get("words") or [], doc.get("lines") or [], doc.get("size"))


def test_every_reference_frame_keeps_its_screen_after_folding(monkeypatch):
    """The §2.6 guard: re-classify every saved reference frame with and without the fold.

    "Without" is the module's own `OCR_WORD_ALIASES` emptied, so the comparison runs the real
    `Frame.__init__` on both sides — nothing is re-implemented here. Every fixture frame must keep
    its screen; a frame that is UNKNOWN on both sides must also keep its known-unknown signature,
    because a signature is the only name an UNKNOWN frame can carry (a stop reads it).
    """
    docs = fixture_docs()
    assert len(docs) >= 90, len(docs)
    real = dict(OCR_WORD_ALIASES)
    for path, png, doc in docs:
        monkeypatch.setattr(screens, "OCR_WORD_ALIASES", {})
        before = _doc_frame(png, doc)
        monkeypatch.setattr(screens, "OCR_WORD_ALIASES", real)
        after = _doc_frame(png, doc)
        assert classify(after, CAT) == classify(before, CAT), path
        assert after.raw_lines == before.raw_lines, path
        if classify(before, CAT) == UNKNOWN:
            assert unknown_signature(after, CAT)[0] == unknown_signature(before, CAT)[0], path


def test_the_manage_rosier_hub_frame_is_its_hub_and_the_fold_reads_it_plainly():
    """`data/pilot_runs/2026-11-10_024158_sim-season/steps/0115`: the frame behind the
    `manage-rosier-hub` row.

    It is a `HUB_WEEKLY` look, not a new screen. Two readings get there: the catalog's tab-row
    wildcard `*ROS*ER*` (builder-39) still matches the raw `ROSIER`, and the fold now reads the
    tab row as `MANAGE ROSTER` so every other anchor on the frame sees the ordinary word too. The
    misread is still in `raw_lines`, so a step file or a hand-back can show what OCR said.
    """
    doc = json.loads((PLAYEREDIT / "hub_manage_rosier_0115.json").read_text())
    frame = _doc_frame(None, doc)
    assert any("ROSIER" in line for line in frame.raw_lines), frame.raw_lines
    assert not any("ROSIER" in line for line in frame.lines), frame.lines
    assert frame.has("MANAGE ROSTER")
    assert classify(frame, CAT) == "HUB_WEEKLY"


@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_every_corpus_frame_that_carries_an_alias_word_keeps_its_screen(monkeypatch):
    """The same guard over the run corpus, for every frame the fold can reach.

    Only a frame carrying one of the alias words as a whole word can change; the filter is that
    word, so the replay stays a second rather than the whole corpus's half minute. The two frames
    that do change a *signature* are both classified `CHOOSE_TEAM` (their tab row reads `NFL
    PRESEASON ROSTER`, which is now refused by `MENU_FRAGMENT`'s own `none` list) — a signature is
    never consulted for a classified screen, and their screen is unchanged.
    """
    real = dict(OCR_WORD_ALIASES)
    checked = 0
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*.json"))):
        doc = json.loads(Path(path).read_text())
        text = " ".join([str(word.get("text") or "") for word in doc.get("words") or []]
                        + [str(line) for line in doc.get("lines") or []]).upper()
        if not ALIAS_TOKENS.search(text):
            continue
        checked += 1
        monkeypatch.setattr(screens, "OCR_WORD_ALIASES", {})
        before = _doc_frame(doc.get("png"), doc)
        monkeypatch.setattr(screens, "OCR_WORD_ALIASES", real)
        after = _doc_frame(doc.get("png"), doc)
        assert classify(after, CAT) == classify(before, CAT), path
        if classify(before, CAT) == UNKNOWN:
            assert unknown_signature(after, CAT)[0] == unknown_signature(before, CAT)[0], path
    assert checked > 0, "the alias words were measured on saved looks"


# ------------------------------------------- the free-agency live event (M-3245 B, 2026-12-01)
#
# `ADVANCE WEEK LOCKED` is one screen over two page backgrounds, and it has no button: the bottom
# bar reads SELECT and neither captured frame carries an OK. The measured clear is the LIVE EVENT
# tab's own modal — hold Escape, SIMULATE TO END OF FRENZY, OK — which the run's driver did by hand
# five times (`data/tuning/seasons/p5loop3/stop_02|03|05`). The catalog used to give the banner a
# phantom `OK` and an exit back onto the tab ring, so `goto ADVANCE_MENU` pressed Space on a frame
# with no OK, wandered the hubs and timed out (`reason: goto ADVANCE_MENU timed out on HUB_OTHER`).
def locked_frame(name):
    """One vendored live-event look as `screens.Frame` (README beside the fixtures names each)."""
    return _doc_frame(None, json.loads((LOCKED / f"{name}.json").read_text()))


def test_the_free_agency_banner_is_its_own_screen_over_the_live_event_page():
    """`p5loop3` stop 2 step 0112: the banner over the LIVE EVENT tab in 2026 free agency.

    Red on the parent M-3245 B report, not on this catalog: the frame was already ADVANCE_LOCKED
    here. The test is the frame evidence for the entry the other tests pin."""
    frame = locked_frame("advance_locked_p5loop3_0112")
    assert frame.has("ADVANCE WEEK LOCKED") and frame.has("LIVE EVENT")
    assert frame.has("NFL COMBINE") and frame.has("TOP PROSPECTS")
    assert classify(frame, CAT) == "ADVANCE_LOCKED"


def test_the_same_banner_over_the_standings_is_the_same_screen():
    """`2026-11-10_liveevent3` step 0001: the banner over STANDINGS (`NFC SOUTH`).

    One screen, two page backgrounds — the note says so, and neither background gets a Space."""
    frame = locked_frame("advance_locked_standings_0001")
    assert frame.has("NFC SOUTH") and frame.has("VIEW STANDINGS")
    assert classify(frame, CAT) == "ADVANCE_LOCKED"


def test_the_banner_carries_no_select_and_no_phantom_ok():
    """No captured frame reads an `OK`, so the entry must not offer one, and Space is refused.

    Red on `main`: `confirm_ok: ["OK"]`, `options: ["OK"]`, `default: "OK"`, so the walk pressed
    Space blind on a frame whose only bottom-bar word is SELECT."""
    spec = CAT["screens"]["ADVANCE_LOCKED"]
    assert spec["confirm_ok"] == [], spec["confirm_ok"]
    assert spec.get("never_select") is True, spec
    assert not spec.get("options"), spec.get("options")
    assert not spec.get("default"), spec.get("default")


def test_space_on_the_banner_is_refused_without_a_key(tmp_path):
    """The behaviour behind the fields: `confirm_on` refuses even the phantom label."""
    pilot, driver = _pilot(tmp_path, locked_frame("advance_locked_p5loop3_0112"))
    assert pilot.look()[1] == "ADVANCE_LOCKED"
    with pytest.raises(Forbidden):
        pilot.confirm_on("ADVANCE_LOCKED", "OK")
    assert driver.keys == [], driver.keys


def test_the_banner_plans_through_the_frenzy_modal_not_the_tab_ring(tmp_path):
    """`goto ADVANCE_MENU` from the banner: first hop is the modal, never a tab press.

    Red on `main`: the first hop was `ADVANCE_LOCKED -> LIVE_EVENT_FRENZY` via
    `[['confirm', 'OK'], ['tab_prev', 1]]` — a Space on a label no frame carries, then a Z back
    onto the hub ring, which is the wander the p5loop3 runs recorded."""
    pilot, _ = _pilot(tmp_path, locked_frame("advance_locked_p5loop3_0112"))
    path = pilot.plan("ADVANCE_LOCKED", "ADVANCE_MENU")
    assert path, "no route from ADVANCE_LOCKED to ADVANCE_MENU"
    screen, nxt, steps = path[0]
    assert (screen, nxt) == ("ADVANCE_LOCKED", "LIVE_EVENT_FRENZY_MODAL"), path
    assert steps == [["hold", "esc"]], steps
    assert all(hop[1] != "HUB_WEEKLY" for hop in path), path
    assert path[-1][1] == "ADVANCE_MENU", path


def test_the_frenzy_modal_is_one_screen_in_the_udfa_period_too():
    """`2026-11-10_udfa` step 0002: the same modal during the UDFA event after the draft."""
    frame = locked_frame("live_event_frenzy_modal_udfa_0002")
    assert frame.has("ADVANCE FREE AGENT FRENZY") and frame.has("SIMULATE")
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY_MODAL"


# ------------------------------- the modal whose title OCR dropped (M-3270 HIGH-2, 2026-12-01)
#
# On every frame of `p5loopd` stop_01-2 (324) and stop_04 (334) the open modal's title read
# `ADVANCE FRENZY`: OCR dropped `FREE AGENT`. The entry anchored on the full title, so the modal
# never matched and the free-agent board drawn *behind* it (`SALARY OVERVIEW`, `DESIRED YEARS`,
# `DESIRED APY`) was taken for the page — which is why the pilot re-pressed hold-Escape against an
# open modal and timed out (`goto FRANCHISE_LIST timed out on LIVE_EVENT_FRENZY`).
def test_the_modal_whose_title_dropped_free_agent_is_the_modal():
    """`stop_01-2` step 0101 — the frame every look of that stop looked like.

    Red at `70f98ad8`: it classified `LIVE_EVENT_FRENZY`, the board behind the modal."""
    frame = locked_frame("live_event_frenzy_modal_misread_0101")
    assert not frame.has("ADVANCE FREE AGENT FRENZY")
    assert frame.has("ADVANCE FRENZY") and frame.has("CURRENTLY ON HOUR")
    assert frame.has("ADVANCE TO NEXT HOUR") and frame.has("CANCEL")
    # The board behind it is on the same frame: it shows *through* the modal, so it may not be
    # used as an exclusion, only as the reading the modal must beat.
    assert frame.has("SALARY OVERVIEW") and frame.has("DESIRED YEARS")
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY_MODAL"


def test_the_second_misread_modal_frame_is_the_modal_too():
    """`stop_04` step 0166, saved under the run's own `HUB_WEEKLY` label: 334 frames of that stop
    read this way and the run ended `goto FRANCHISE_LIST timed out on HUB_WEEKLY`."""
    frame = locked_frame("live_event_frenzy_modal_misread_0166")
    assert frame.has("ADVANCE FRENZY") and frame.has("SIMULATE")
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY_MODAL"


def test_the_misread_modals_button_is_still_found_by_the_single_word_simulate():
    """OCR reads `SIMULATE ENO OF FRENZY`, and `SIMULATE` is still **its own word with its own
    box**, which is what the border read and the confirm need (the catalog's note anchors both on
    the single word)."""
    frame = locked_frame("live_event_frenzy_modal_misread_0101")
    box = frame.find("SIMULATE")
    assert box is not None and box[2] < 120, box                  # one button, not the whole line
    assert frame.find("ADVANCE TO NEXT HOUR")[1] < box[1] < frame.find("CANCEL")[1]
    spec = CAT["screens"]["LIVE_EVENT_FRENZY_MODAL"]
    assert spec["exits"]["HUB_GAMEDAY"] == [["highlight", "SIMULATE"], ["confirm", "SIMULATE"]]
    assert spec["default"] == "ADVANCE TO NEXT HOUR"


def test_the_modal_is_still_ahead_of_the_live_page_in_catalog_order():
    """The board behind the modal must never win: catalog order is the tie-break."""
    names = list(CAT["screens"])
    assert names.index("LIVE_EVENT_FRENZY_MODAL") < names.index("LIVE_EVENT_FRENZY")
    assert not CAT["screens"]["LIVE_EVENT_FRENZY_MODAL"]["none"]


def test_the_live_board_is_still_the_live_page_and_not_the_modal():
    """`stop_01-5` step 0019: the tab with `FREE AGENT FRENZY / IO HRS / ADVANCE HOUR` on it."""
    frame = locked_frame("live_event_frenzy_board_0019")
    assert frame.has("FREE AGENT FRENZY") and frame.has("ADVANCE HOUR")
    assert not frame.has("ADVANCE TO NEXT HOUR")
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY"


# ---------------------- the live page's tab exits (M-3270 HIGH-1a, shape (2), 2026-12-01)
def test_the_live_frenzy_page_plans_through_the_modal_and_never_a_tab(tmp_path):
    """`plan(LIVE_EVENT_FRENZY, ADVANCE_MENU)` ends the event through the modal.

    Red at `70f98ad8`: the plan was `tab_next -> HUB_GAMEDAY -> ADVANCE WEEK` — one hop, so the
    BFS took it over the modal's two — and pressed ADVANCE WEEK while the event was live, which is
    the `ADVANCE WEEK LOCKED` banner over GAMEDAY (`p5loopd` stop_01-5/-6, 240 and 316 frames)."""
    pilot, _ = _pilot(tmp_path, locked_frame("live_event_frenzy_board_0019"))
    path = pilot.plan("LIVE_EVENT_FRENZY", "ADVANCE_MENU")
    assert path, "no route from the live page to ADVANCE_MENU"
    steps = [step for _, _, hop in path for step in hop]
    assert ("LIVE_EVENT_FRENZY", "LIVE_EVENT_FRENZY_MODAL") in [(a, b) for a, b, _ in path], path
    assert ["confirm", "SIMULATE"] in steps, steps
    assert not [s for s in steps if s[0] in ("tab_prev", "tab_next")], steps
    assert path[-1][1] == "ADVANCE_MENU", path


def test_the_live_page_keeps_no_tab_exit_at_all():
    """The page's only exit is the modal, and the ring edge *onto* it stays for the walk."""
    exits = CAT["screens"]["LIVE_EVENT_FRENZY"]["exits"]
    assert exits == {"LIVE_EVENT_FRENZY_MODAL": [["hold", "esc"]]}, exits
    assert CAT["screens"]["HUB_GAMEDAY"]["exits"]["LIVE_EVENT_FRENZY"] == [["tab_prev", 1]]


# ------------------- the page the clear lands on: the LIVE EVENT tab after the event (M-3297
# NEW-HIGH-1, 2026-12-01). `f6fad7ce` removed LIVE_EVENT_FRENZY's tab exits believing no
# post-event frame existed; quit2/quit3, week_01-48, stop_03-5, stop_01-3 and three 12-01 quits
# held 900 of them. Every test below is red at `f6fad7ce`, where the page classified
# LIVE_EVENT_FRENZY and its only exit was hold-Esc, which does nothing there.
def test_the_post_event_page_is_its_own_screen():
    """`week_01-48` 0031: the landing after OK on FREE AGENT FRENZY ENDED.

    Red at `f6fad7ce`: `LIVE_EVENT_FRENZY`, whose only exit was hold-Escape — 309 frames of it in
    `stop_01-3` and 292 in `2026-12-01_063809_quit`, both ending 'goto FRANCHISE_LIST timed out'."""
    frame = locked_frame("live_event_page_ended_week_01_48_0031")
    assert frame.has("SALARY OVERVIEW") and frame.has("DESIRED YEARS")
    assert frame.has("OHRS") and frame.has("FREE AGENT FRENZY")
    assert not frame.has("ADVANCE HOUR")                  # the button a live page carries
    assert jobs._live_event_hours(frame) == 0
    assert classify(frame, CAT) == "LIVE_EVENT_PAGE_ENDED"


def test_the_post_event_page_a_run_starts_on_is_the_same_screen():
    """`quit3` 0001: the same tab, read on a run that started there (its C was the only way off)."""
    frame = locked_frame("live_event_page_ended_quit3_0001")
    assert jobs._live_event_hours(frame) == 0
    assert classify(frame, CAT) == "LIVE_EVENT_PAGE_ENDED"


def test_the_live_page_is_still_the_live_page_and_not_the_post_event_one():
    """`stop_01-5` 0019 reads `IO HRS` (10 hours): the board and the tab word are on both pages, so
    the count is what separates them, and the live page must keep classifying as itself.

    A guard against the whole `any` list the note first proposed: `O HRS` matches inside `IO HRS`
    and `0 HRS` inside `10 HRS` (`Frame.has` drops the space for a multi-word phrase), so the entry
    anchors on the one measured token, `OHRS`."""
    frame = locked_frame("live_event_frenzy_board_0019")
    assert jobs._live_event_hours(frame) == 10
    assert frame.has("SALARY OVERVIEW") and frame.has("DESIRED YEARS")
    assert not frame.has("OHRS")
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY"


def test_the_post_event_page_plans_to_advance_week_through_c_and_never_escape(tmp_path):
    """`plan(LIVE_EVENT_PAGE_ENDED, ADVANCE_MENU)`: two tab presses and ADVANCE WEEK.

    Red at `f6fad7ce`: no such screen, and from `LIVE_EVENT_FRENZY` the only plan was the modal's
    hold-Escape — which does nothing on the 0-hour page, so the walk timed out there."""
    pilot, _ = _pilot(tmp_path, locked_frame("live_event_page_ended_week_01_48_0031"))
    path = pilot.plan("LIVE_EVENT_PAGE_ENDED", "ADVANCE_MENU")
    assert path, "no route from the post-event page to ADVANCE_MENU"
    assert path[0] == ("LIVE_EVENT_PAGE_ENDED", "HUB_GAMEDAY", [["tab_next", 1]]), path
    assert path[-1] == ("HUB_GAMEDAY", "ADVANCE_MENU",
                        [["highlight", "ADVANCE WEEK"], ["confirm", "ADVANCE WEEK"]]), path
    steps = [step for _, _, hop in path for step in hop]
    assert ["hold", "esc"] not in steps, steps
    assert not [s for s in steps if s[0] == "tab_prev"], steps


def test_the_post_event_page_keeps_the_two_measured_tab_exits():
    """C reaches GAMEDAY (week_01-48, stop_03-5, quit2, quit3, `071036_quit`) and Z reaches the
    OPTIONS page (`2026-12-01_064643_quit` 0001 → 0003). Nothing else is an edge."""
    exits = CAT["screens"]["LIVE_EVENT_PAGE_ENDED"]["exits"]
    assert exits == {"HUB_GAMEDAY": [["tab_next", 1]], "HUB_OPTIONS": [["tab_prev", 1]]}, exits
    assert CAT["screens"]["LIVE_EVENT_PAGE_ENDED"]["confirm_ok"] == []
    assert CAT["screens"]["LIVE_EVENT_PAGE_ENDED"]["never_select"] is True
    # The hub's Z lands on whichever LIVE EVENT page the event's state gives; the first edge stays
    # the live one, and `goto` re-plans from the page it actually reached.
    gameday = list(CAT["screens"]["HUB_GAMEDAY"]["exits"])
    assert gameday.index("LIVE_EVENT_FRENZY") < gameday.index("LIVE_EVENT_PAGE_ENDED"), gameday


def test_the_post_event_page_sits_ahead_of_the_live_page_in_catalog_order():
    """Catalog order is the tie-break: the modal must still beat both, and the 0-hour reading must
    beat the live page's tab word (it shares the board and the headline)."""
    names = list(CAT["screens"])
    assert names.index("LIVE_EVENT_FRENZY_MODAL") < names.index("LIVE_EVENT_PAGE_ENDED")
    assert names.index("LIVE_EVENT_PAGE_ENDED") < names.index("LIVE_EVENT_FRENZY")


def test_no_other_saved_look_matches_the_post_event_page():
    """The board anchors are required: `OHRS` alone is on 58 GAMEDAY, 8 WEEKLY, 3 OTHER, 1 ROSTER
    and 1 OPTIONS frame (the tab caption is drawn on every hub page), and none of them carries
    `SALARY OVERVIEW` + `DESIRED YEARS`. A full corpus replay reclassifies exactly the 900 frames
    of the post-event page and nothing else."""
    hub = locked_frame("live_event_hub_after_event_quit3_0003")
    assert hub.has("OHRS") and not hub.has("SALARY OVERVIEW")
    assert classify(hub, CAT) == "HUB_GAMEDAY"
    live_week = locked_frame("live_event_week_hub_gameday_p5loop3_0038")
    assert not live_week.has("SALARY OVERVIEW")
    assert classify(live_week, CAT) == "HUB_GAMEDAY"


def test_live_event_frenzy_matches_salairy_umlaut_ocr_and_plans_from_hub_roster(tmp_path):
    """P5SH3/stop_04 (M-3651): Windows OCR read `SALÄRY OVERVIEW` on all 20 frames of the live
    event tab, so `LIVE_EVENT_FRENZY` fell through to `HUB_WEEKLY` and `goto LIVE_EVENT_FRENZY`
    from `HUB_ROSTER` looped until timeout."""
    from tools.madden_pilot import screens
    frame = screens.Frame(
        lines=["UVEEVENT", "GAMEDAY", "WEEKLYHUB", "MANAGEROSTER", "OPTIONS",
               "SAL\u00c4RY OVERVIEW", "DESIRED YEARS", "NEGOTIATE CONTRACT \u2022", "ADVANCE HOU"],
        words=[{"text": "SAL\u00c4RY", "box": [1, 1, 1, 1], "line": 5},
               {"text": "OVERVIEW", "box": [2, 1, 1, 1], "line": 5}],
    )
    assert classify(frame, CAT) == "LIVE_EVENT_FRENZY"
    ended = screens.Frame(
        lines=["LIVEEVENT", "GAMEDAY", "WEEKLYHUB", "MANAGEROSTER", "OPTIONS",
               "SAL\u00c4RY OVERVIEW", "DESIRED YEARS", "OHRS"],
        words=[{"text": "SAL\u00c4RY", "box": [1, 1, 1, 1], "line": 5},
               {"text": "OVERVIEW", "box": [2, 1, 1, 1], "line": 5}],
    )
    assert classify(ended, CAT) == "LIVE_EVENT_PAGE_ENDED"
    pilot, _ = _pilot(tmp_path, frame)
    path = pilot.plan("HUB_ROSTER", "LIVE_EVENT_FRENZY")
    assert path is not None
    assert [(a, b) for a, b, _ in path] == [
        ("HUB_ROSTER", "HUB_WEEKLY"),
        ("HUB_WEEKLY", "HUB_GAMEDAY"),
        ("HUB_GAMEDAY", "LIVE_EVENT_FRENZY"),
    ], path


# ------------------------------- the advance's own landing frame (M-3276 HIGH-2, M-3282 HIGH-2)
def test_the_hub_frame_that_started_the_autosave_defect_reads_the_next_week():
    """`p5loopd/week_02` step 0030: written one second before the run's stop, reading `WEEK 3`
    while the hub frame the run judged read `WEEK 2` — the save had moved and the named save
    had not."""
    head = jobs.read_header(locked_frame("hub_week_3_p5loopd_0030"))
    assert (head["year"], head["phase"], head["week"]) == (2026, "WEEK", 3), head

