"""M-1801 / M-1790: the Sunday Night Primetime pregame card, and the hub whose tab is highlighted.

Both are catalog defects, so both are offline: classification plus the one route the card has to
take (`jobs._open_game`'s unlabelled SELECT). No PC, no database.

Fixtures are the runs' own saved looks, copied verbatim from `data/pilot_runs/` (git-ignored) into
`tests/fixtures/pilot_card/` so the tests never read a run directory at run time. Only each JSON's
`png` path is rewritten to point at the copy.

* `primetime_card_0065.*` — `2026-11-16_140831_boot-game/steps/0065_UNKNOWN.*` (M-1801): the card
  after PLAY SEASON GAME, where the run stopped for 76.86 s and then handed back. Windows OCR read
  its top player ribbons, `OVR`, `85 Lions` and `PANTHERS 80` — **not** its BACK footer, not
  `SELECT`, not the `SUNDAY NIGHT PRIMETIME` plaque — so `GAME_PREGAME_PIVOT`'s `OVR` + `BACK`
  anchor could not match and the card read UNKNOWN.
* `hub_tab_highlighted_0001.*` — `2026-11-16_140206_quit/steps/0001_UNKNOWN.*` (M-1790): the
  loaded Weekly Hub with the WEEKLY HUB tab highlighted, which makes Windows OCR read
  `MANAGE ROSTER` as just `ROSTER`. `quit` spent three runs of 21 looks on it as UNKNOWN.

Every case here is red on the parent (`ab9127f2`): the card classified UNKNOWN (so `_open_game`
waited out its budget instead of pressing SELECT) and the hub classified UNKNOWN (so no route could
start). One case is the other direction — the pivot frames and the hub's other OCR spellings must
keep classifying exactly as they did.
"""
import json
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import jobs, step_advance
from tools.madden_pilot.__main__ import LOADING, ScriptedMadden
from tools.madden_pilot.navigate import GAME_HOLD_S, Forbidden, Pilot, Stuck
from tools.madden_pilot.screens import UNKNOWN, Frame, classify, load_catalog

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_card"

# The card's other catalogued reading, from a look where OCR did read the footer:
# data/pilot_runs/2026-11-14_074315_boot-game/steps/0021_GAME_PREGAME_PIVOT.json. Same screen, same
# pixels; only the footer's OCR differs. Kept inline (no PNG needed) so the two readings are
# pinned against each other in one place.
PIVOT_WORDS = ["X", "J.", "GIBBS", "OVR", "x", "A.", "ST.", "BROWN", "X", "A.", "HUTCHINSON",
               "D.", "BROWN", "J.", "HORN", "MADDEN", "D.", "LLOYD", "OVR", "85", "LIONS",
               "BACK", "PANTHERS", "80"]


def fixture_frame(name):
    """The saved look as a `screens.Frame`: its own words, lines, PNG and size."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, doc["words"], doc["lines"], doc.get("size") or [1800, 1012])


def words_frame(words):
    return Frame(None, [{"text": w, "line": 0} for w in words])
# ------------------------------------------------------- the primetime card (M-1801)
def test_the_saved_card_frame_classifies_as_the_primetime_card():
    """The 0065 frame is the presentation card, and the catalog now names it (raw parent: UNKNOWN)."""
    frame = fixture_frame("primetime_card_0065")
    assert "BACK" not in frame.text and "BACK" not in [w["text"] for w in frame.words]
    assert classify(frame, CAT) == "GAME_PREGAME_PRIMETIME"


def test_the_same_card_still_classifies_as_the_pivot_when_ocr_reads_back():
    """The card's other reading keeps its own entry, so a measured Back exit is not lost."""
    assert classify(words_frame(PIVOT_WORDS), CAT) == "GAME_PREGAME_PIVOT"


def test_the_card_is_not_the_title_even_when_the_plaque_logo_reads_madden():
    """Two of the 38 card frames in the corpus read `MADDEN` off the plaque and the title's
    `*MADDEN*` wildcard claimed them (`2026-11-16_140831_boot-game/steps/0040_TITLE_SCREEN`). The
    card is listed before TITLE_SCREEN, so the card wins and `quit` no longer presses PRESS ANY
    BUTTON on a loaded game."""
    words = ["X", "J.", "GIBBS", "ov", "85", "MADDEN", "OVR", "PANTHERS", "80"]
    assert classify(words_frame(words), CAT) == "GAME_PREGAME_PRIMETIME"


def test_a_hub_frame_reading_ovr_is_never_the_card():
    """The card's `none` list has to carry the hub's own words: a hub frame can read OVR too (its
    player cards read `90 OVR`), and pressing a card's SELECT on a hub would open a card."""
    hub = ["z", "GAMEDAY", "SELECT", "MANAGE ROSTER", "C. WILLIAMS I QB",
           "90 OVR O PASS YARDS IO PASS TDS"]
    assert classify(words_frame(hub), CAT) == "HUB_GAMEDAY" or \
        classify(words_frame(hub), CAT) != "GAME_PREGAME_PRIMETIME"
    in_game = ["COACH SUGGESTIONS", "PLAYSHEETS", "OVR", "90"]
    assert classify(words_frame(in_game), CAT) != "GAME_PREGAME_PRIMETIME"


@pytest.mark.parametrize("word", ["OVERVIEW", "PERSONA", "GOALS", "PLAYER PROFILE",
                                  "PROGRESSION HISTORY"])
def test_a_player_card_frame_is_never_the_pregame_card(word):
    """audit-c1's LOW on `14adc0b2` (M-2438): the player card's own words are `none` here too.

    A PLAYER_CARD frame whose OCR happens to lose SPEED, BACK and MINDSET used to read as this
    card — a stop with no key rather than a danger, but a false class that hides a real card. Each
    of the five words is enough on its own; a card frame carrying any of them is PLAYER_CARD.
    """
    card = ["OVR", "PLAYER PROFILE", "CORE ATTRIBUTES", "EDIT PLAYER", word]
    assert classify(words_frame(card), CAT) == "PLAYER_CARD", word
    assert word in CAT["screens"]["GAME_PREGAME_PRIMETIME"]["none"], word


def test_the_player_cards_words_were_the_only_thing_keeping_a_card_out_of_this_entry():
    """The same frame under the parent catalog (`14adc0b2`) reads GAME_PREGAME_PRIMETIME: the
    five words are what moved it, not the card anchors."""
    import copy
    parent = copy.deepcopy(CAT)
    parent["screens"]["GAME_PREGAME_PRIMETIME"]["none"] = [
        w for w in parent["screens"]["GAME_PREGAME_PRIMETIME"]["none"]
        if w not in ("OVERVIEW", "PERSONA", "GOALS", "PLAYER PROFILE", "PROGRESSION HISTORY")]
    card = ["OVR", "PLAYER PROFILE", "CORE ATTRIBUTES", "EDIT PLAYER", "GOALS"]
    assert classify(words_frame(card), parent) == "GAME_PREGAME_PRIMETIME"
    assert classify(words_frame(card), CAT) == "PLAYER_CARD"


def test_a_card_frame_gets_the_held_press_not_a_tap():
    """`GAME_STATE_SCREENS` gives the in-game screens a 0.4 s hold; a tap never activates the
    card's unlabelled SELECT (the pivot got the same treatment, audit-h4 R2/R8)."""
    assert "GAME_PREGAME_PRIMETIME" in __import__(
        "tools.madden_pilot.navigate", fromlist=["x"]).GAME_STATE_SCREENS
    assert GAME_HOLD_S > 0.08


# ------------------------------------------------- the boot chain presses its SELECT
class PrimetimeMadden(ScriptedMadden):
    """The game-start chain as M-1801 met it: PLAY SEASON GAME opens the card, and the card's
    frame reads no BACK, so the chain stands on GAME_PREGAME_PRIMETIME, not the pivot."""

    def game_key(self, name, label, select):
        if name == select and self.screen == "HUB_GAMEDAY" and label == "PLAY SEASON GAME":
            self.pending = [LOADING]
            self.go("GAME_PREGAME_PRIMETIME")
            return True
        if name == select and self.screen == "GAME_PREGAME_PRIMETIME":
            self.pending = [LOADING]
            self.go("GAME_PREGAME_READY")
            return True
        return super().game_key(name, label, select)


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


def test_open_game_presses_select_on_the_card_and_reaches_ready(tmp_path, notices):
    """`_open_game` presses the card's unlabelled SELECT and continues to READY.

    Red on the parent: the wait list held GAME_PREGAME_PIVOT alone, the card's frame classified
    UNKNOWN, and the chain sat there until its budget ran out (M-1801's 76.86 s hand-back) without
    ever pressing anything."""
    fake = PrimetimeMadden(CAT, start="HUB_WEEKLY", tiles=["TUNE-X"], out=lambda s: None)
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    out = jobs.boot_game(pilot, save="CAREER-TUNE-X", folder=tmp_path / "none",
                         watcher=lambda: False, launch=False, franchise="TUNE-X")
    assert out["status"] == "ok", out
    assert out["screen"] == "GAME_PREGAME_READY", out
    presses = [(k["name"], k["screen"], k["hold"]) for k in fake.key_log]
    select = pilot.key_name("select")
    card = [press for press in presses if press[:2] == (select, "GAME_PREGAME_PRIMETIME")]
    assert card, presses
    # and it is the held press, not the 0.08 s tap a menu gets (the card's SELECT has no label)
    assert card[0][2] == GAME_HOLD_S, card
    assert out["screen_checks"][-1] == {"check": "pregame", "screen": "GAME_PREGAME_READY"}


def test_a_card_handback_tells_jr_to_press_space_and_not_back():
    """The hand-back's own guidance names the card and warns off its Back (M-1801: Back there
    simmed the week in memory)."""
    text = jobs.HANDBACK_NEXT["GAME_PREGAME_PRIMETIME"]
    assert "Space" in text and "Back" in text and "sims" in text


# ------------------------------------- no route takes the card's Back (audit-codex M-2000)
class _Still:
    """An inert driver: one saved frame, every key recorded, no PC, no window."""

    def __init__(self, frame):
        self.frame = frame
        self.keys, self.looks = [], 0

    def call(self, cmd):
        if cmd[0] == "look":
            self.looks += 1
            frame = self.frame
            return {"ok": True, "words": frame.words, "lines": frame.lines,
                    "size": frame.size, "png": frame.png}
        if cmd[0] == "key":
            self.keys.append(cmd[cmd.index("--name") + 1])
            return {"ok": True}
        if cmd[0] == "windows":
            return {"ok": True, "windows": []}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}


def _inert(tmp_path, frame):
    driver = _Still(frame)
    pilot = Pilot(CAT, tmp_path, driver=driver, sleep=lambda s: None, clock=lambda: 0.0)
    return pilot, driver


@pytest.mark.parametrize("reading", ["primetime_card_0065", "pivot_words"])
def test_no_route_leaves_the_pregame_card_by_its_back(tmp_path, reading):
    """audit-codex M-2000 on `a3d5f0da`: the card's automatic Back sims a week in memory.

    Both real readings of the card are replayed inertly — the saved 0065 frame, whose OCR read
    no BACK, and the same card's OCR with the footer read (`PIVOT_WORDS`). The measured hazard
    (M-1801: one Back made the hub come back WEEK 5, BYE, L 34-15) is the same press on either
    reading, because OCR reading a footer is not evidence of a different card. So neither entry
    has an exit, `plan` has no route off it, and `goto` stops with **zero keys**.

    Red on the parent: `exits` was `{HUB_GAMEDAY: [["back", 1]]}`, so `plan` emitted Back → hub →
    quit → YES and `goto` pressed it.
    """
    frame = fixture_frame(reading) if reading != "pivot_words" else words_frame(PIVOT_WORDS)
    pilot, driver = _inert(tmp_path / reading, frame)
    _, screen = pilot.look()
    assert screen in ("GAME_PREGAME_PRIMETIME", "GAME_PREGAME_PIVOT")
    assert CAT["screens"][screen]["exits"] == {}
    assert pilot.plan(screen, "HUB_GAMEDAY") is None
    assert pilot.plan(screen, "FRANCHISE_LIST") is None
    with pytest.raises(Stuck) as stop:
        pilot.goto("FRANCHISE_LIST")
    assert "no route" in str(stop.value), str(stop.value)
    assert driver.keys == [], driver.keys


def test_the_hand_over_backs_onto_the_card_once_and_no_further(tmp_path):
    """READY's one measured Back stays catalogued; nothing walks off the card it lands on.

    Red on the parent: the route continued through the card's Back, hub, quit and YES.
    """
    fake = PrimetimeMadden(CAT, start="GAME_PREGAME_READY", tiles=["TUNE-X"], out=lambda s: None)
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    assert pilot.plan("GAME_PREGAME_READY", "GAME_PREGAME_PIVOT") == [
        ("GAME_PREGAME_READY", "GAME_PREGAME_PIVOT", [["back", 1]])]
    assert pilot.plan("GAME_PREGAME_READY", "FRANCHISE_LIST") is None
    assert pilot.plan("GAME_PREGAME_READY", "HUB_GAMEDAY") is None
    with pytest.raises(Stuck):
        pilot.goto("FRANCHISE_LIST")
    assert fake.keys == [], fake.keys


def test_quit_on_the_card_stops_before_the_autosave(tmp_path, notices):
    """The job that would take the Back is `quit`: it stops where it stands, pressing nothing.

    A stop (`status: stopped`) is the job's honest answer here — the safe way out of a card that
    has simmed a week in memory is to close Madden, not to quit it and write the autosave.
    """
    fake = PrimetimeMadden(CAT, start="GAME_PREGAME_PRIMETIME", tiles=["TUNE-X"], out=lambda s: None)
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    out = jobs.quit_franchise(pilot)
    assert out["status"] == "stopped", out
    assert "no route from GAME_PREGAME_PRIMETIME to FRANCHISE_LIST" in out["reason"], out
    assert fake.keys == [], fake.keys
    assert fake.screen == "GAME_PREGAME_PRIMETIME"

# --------------------------------------------------------- the highlighted-tab hub (M-1790)
def test_a_loaded_hub_classifies_with_its_tab_highlighted():
    """The observed M-1790 frame: `ROSTER`, not `MANAGE ROSTER` (raw parent: UNKNOWN)."""
    frame = fixture_frame("hub_tab_highlighted_0001")
    assert frame.has("ROSTER") and not frame.has("MANAGE ROSTER")
    assert classify(frame, CAT) == "HUB_WEEKLY"


def test_the_hubs_other_ocr_spellings_still_classify():
    """The tab-row word is a wildcard now, so all three readings are one screen: the full label,
    the highlighted-tab truncation, and the glued word OCR also produced."""
    page = ["GAMEDAY", "WEEK", "VS LIONS (1-2-0)"]
    for spelling in ("MANAGE ROSTER", "ROSTER", "MANAGEROSTER"):
        assert classify(words_frame([spelling] + page), CAT) == "HUB_WEEKLY", spelling


def test_the_classified_hub_is_a_hub_a_route_can_start_from():
    """`quit` and every job's `goto` need the screen to be one of the hubs; an UNKNOWN hub is a
    screen a run cannot leave (the M-1790 defect)."""
    screen = classify(fixture_frame("hub_tab_highlighted_0001"), CAT)
    assert screen in jobs.HUBS


def test_a_stepped_session_is_told_to_press_the_cards_select():
    """`step-do`'s own suggestion, so a stepped watch-game handed back on the card is not told to
    look at it again forever (parent: the card has no entry, so the suggestion is a plain look)."""
    state = {"mode": "watch-game", "status": "handback", "target": "kickoff", "save": "CAREER-TUNE-X"}
    suggestion = step_advance.suggest_next_step(state, {"screen": "GAME_PREGAME_PRIMETIME"})
    assert suggestion == {"action": "confirm", "allow_space": True, "on_words": ["OVR"]}
    # its words never include BACK: on the card Back sims the game in memory (M-1801)
    assert "BACK" not in suggestion["on_words"]
    assert "GAME_PREGAME_PRIMETIME" in step_advance.ALLOW_SPACE_SCREENS


# ------------------------------- the card refuses its own Back (audit-c1 N1, M-2056 MED)
@pytest.mark.parametrize("reading", ["primetime_card_0065", "pivot_words"])
def test_every_key_path_off_the_card_is_refused_not_pressed(tmp_path, reading):
    """`back` is on both card entries' `forbidden_keys`, so no caller can press it here.

    audit-c1 N1 on `03ce1778`: `jobs._leave_to_main_menu` (`spike-end`'s default exit for a
    franchise it cannot name) pressed up to three blind Backs on this card, and one Back here
    simmed the week in memory (M-1801). Red on the parent: both readings took three backspaces.
    """
    frame = fixture_frame(reading) if reading != "pivot_words" else words_frame(PIVOT_WORDS)
    pilot, driver = _inert(tmp_path / reading, frame)
    _, screen = pilot.look()
    assert screen in ("GAME_PREGAME_PRIMETIME", "GAME_PREGAME_PIVOT")
    assert CAT["screens"][screen]["forbidden_keys"] == ["back"], screen
    with pytest.raises(Forbidden):
        pilot.press("back")
    with pytest.raises(Forbidden):
        jobs._leave_to_main_menu(pilot)
    assert driver.keys == [], driver.keys


def test_the_card_names_why_its_back_is_forbidden():
    """The catalog says it in words too, so the next reader does not re-add the exit."""
    for screen in ("GAME_PREGAME_PIVOT", "GAME_PREGAME_PRIMETIME"):
        note = CAT["screens"][screen]["note"]
        assert "forbidden_keys" in note and "back" in note.lower(), screen
        assert "measured Back exit" not in note, screen
