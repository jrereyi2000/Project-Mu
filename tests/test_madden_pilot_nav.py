"""Madden pilot catalog and navigation (plan section 2.2) on synthetic OCR frames and a fake driver."""
import copy
import json
from pathlib import Path

import pytest

import pipeline.notify
from tools.madden_pilot import navigate
from tools.madden_pilot.navigate import Forbidden, Pilot, Stuck, Unknown
from tools.madden_pilot.screens import UNKNOWN, Frame, border_highlight, classify, label_match, load_catalog

CAT = load_catalog()

TABS = ["GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER", "COACH CENTRAL", "LEAGUE", "OPTIONS"]
SCREEN_LINES = {
    "FRANCHISE_LIST": ["CURRENT FRANCHISES", "ALLUSER-AUTOSAVE", "TUNE-SPIKE", "ALLUSER", "CREATE NEW LEAGUE",
                       "0 LEAGUES", "ACCEPT", "DELETE", "BACK"],
    "PROGRESSION_WARNING": ["CURRENT FRANCHISES", "PROGRESSION WARNING",
                            "Unable to connect to EA servers. You will not be able to earn progression towards",
                            "PROCEED WITHOUT PROGRESSION", "CANCEL", "SELECT"],
    "HUB_WEEKLY": TABS + ["2026. WEEK 1", "VS BEARS (0-0-0)", "BEARS WEEK", "Delegate", "CREATE SAVEPOINT", "BACK"],
    "HUB_GAMEDAY": TABS + ["MATCHUP", "WEEKLY STRATEGY", "ADVANCE WEEK", "PLAY SEASON GAME", "SELECT", "BACK"],
    "ADVANCE_MENU": TABS + ["READY TO ADVANCE", "FORCE ADVANCE", "STATUS REPORT", "NEXT WEEK", "JUMP AHEAD",
                            "SIM TO MIDSEASON", "ADVANCE WEEK", "PLAY SEASON GAME", "SELECT", "BACK"],
    "QUIT_CONFIRM": TABS + ["2026. WEEK 1", "WARNING", "Are you sure you want to quit?", "YES", "NO", "SELECT"],
    "COACH_PROGRESS": ["COACH PROGRESS", "LOADOUT PROGRESS", "UNLOCKS", "D. CANALES", "GOAL PROGRESSION",
                       "CONTINUE", "CLOSE"],
    "WEEKLY_RECAP": ["WEEKLY RECAP", "WEEKLY RECAP", "EARN YOUR SUNDAY"],
    "ROSTER_DECISION_PROMPT": ["PLACE ON INJURED RESERVE", "KEEP ON ACTIVE ROSTER", "ROSTER DECISION LOOMS",
                               "SELECT", "BACK"],
    "CHOOSE_TEAM": ["OFFLINE", "NFL PRESEASON ROSTER", "CHOOSE TEAM", "CUSTOMIZE", "JAGUARS", "RANDOM TEAM", "BACK"],
    "DELETE_CONFIRM": ["DELETE FRANCHISE", "Are you sure? This cannot be undone.", "YES", "NO"],
    "QUIT_GAME_CONFIRM": ["EXIT GAME", "Are you sure you want to exit the game?",
                          "YES - EXIT TO DESKTOP", "YES - EXIT TO MENU", "SELECT"],
    "GAME_PLAY_CALL": ["COACH SUGGESTIONS", "PLAYSHEETS", "FORMATION", "CONCEPT", "SELECT", "BACK"],
    "GAME_PREGAME_PIVOT": ["OVR", "AWAY", "HOME", "BACK", "SELECT"],
    "GAME_PREGAME_READY": ["READY", "VIEW SUPERSTAR X-FACTORS", "ADVANCED SETTINGS", "EDIT UNIFORMS", "BACK"],
    "GAME_KICKOFF": ["KICKOFF", "DEEP KICK", "PLACEMENT", "POWER SQUIB", "1st 11:00", "BACK"],
    "PAUSE_MENU": ["RESUME", "INSTANT REPLAY", "VIEW HIGHLIGHTS", "CALL TIMEOUT", "CHALLENGEPLAY", "SUPER SIM",
                   "CELEBRATIONS", "STATS", "COACHING", "OPTIONS", "QUIT GAME", "2nd", "2:54", "SELECT", "BACK"],
    "SUPERSIM_MENU": ["CUSTOM PLAY OPTIONS", "JUMP TO NEXT PLAY", "JUMP FORWARD", "SPEED: FAST", "BACK"],
    "SUPERSIM_JUMP_FORWARD": ["CHANGE OF POSSESSION", "NEXT QUARTER", "END OF GAME", "SELECT", "BACK"],
    "LOADING": [],
}
OPTIONS = {
    "FRANCHISE_LIST": (["ALLUSER-AUTOSAVE", "TUNE-SPIKE", "ALLUSER"], 0),
    "PROGRESSION_WARNING": (["PROCEED WITHOUT PROGRESSION", "CANCEL"], 0),
    "QUIT_CONFIRM": (["YES", "NO"], 1),
    "HUB_GAMEDAY": (["ADVANCE WEEK", "PLAY SEASON GAME"], 0),
    "ADVANCE_MENU": (["READY TO ADVANCE", "FORCE ADVANCE", "SIM TO MIDSEASON"], 0),
    "PAUSE_MENU": (["RESUME", "INSTANT REPLAY", "VIEW HIGHLIGHTS", "CALL TIMEOUT", "CHALLENGE PLAY", "SUPER",
                    "CELEBRATIONS", "STATS", "COACHING", "OPTIONS", "QUIT GAME"], 0),
    "SUPERSIM_MENU": (["CUSTOM PLAY OPTIONS", "JUMP TO NEXT PLAY", "JUMP FORWARD"], 0),
    "SUPERSIM_JUMP_FORWARD": (["CHANGE OF POSSESSION", "NEXT QUARTER", "END OF GAME"], 0),
    "QUIT_GAME_CONFIRM": (["YES - EXIT TO DESKTOP", "YES - EXIT TO MENU", "NO"], 2),
    "GAME_PREGAME_READY": (["READY", "VIEW SUPERSTAR X-FACTORS", "ADVANCED SETTINGS", "EDIT UNIFORMS"], 0),
}


def frame_of(lines, png=None):
    words = []
    for i, ln in enumerate(lines):
        for j, w in enumerate(ln.split()):
            words.append({"text": w, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i})
    return Frame(png, words)


class FakeMadden:
    """Moves between screens on key presses. `moves[(screen, key)]` is the next screen, or a
    function of the highlighted option; nav keys move the highlight along OPTIONS."""

    def __init__(self, screen="HUB_WEEKLY", moves=None, interrupts=None):
        self.screen, self.idx = None, 0
        self.go(screen)
        self.keys = []
        self.calls = []                                # every driver command, for argv assertions
        self.moves = dict(DEFAULT_MOVES if moves is None else moves)
        self.interrupts = interrupts or {}          # (screen, key) -> [screens to show first]
        self.queue = []

    def go(self, screen):
        self.screen = screen
        self.idx = OPTIONS.get(screen, ([], 0))[1]

    @property
    def options(self):
        return OPTIONS.get(self.screen, ([], 0))[0]

    @property
    def highlight(self):
        return self.options[self.idx] if self.options else None

    def call(self, cmd):
        self.calls.append(list(cmd))
        if cmd[0] == "look":
            out = cmd[cmd.index("--out") + 1]
            with open(out, "wb") as f:
                f.write(b"png")
            lines = SCREEN_LINES[self.screen]
            words = [w for w in frame_of(lines).words]
            return {"ok": True, "png": out, "size": [2560, 1440], "words": words}
        if cmd[0] == "key":
            key = cmd[cmd.index("--name") + 1]
            self.keys.append(key)
            for _ in range(int(cmd[cmd.index("--times") + 1]) if "--times" in cmd else 1):
                self.on_key(key)
            return {"ok": True}
        return {"ok": False, "error": "unknown command"}

    def on_key(self, key):
        if self.queue:
            self.go(self.queue.pop(0))
            return
        nav = {"down": 1, "right": 1, "up": -1, "left": -1}
        if key in nav and self.options:
            self.idx = max(0, min(len(self.options) - 1, self.idx + nav[key]))
            return
        k = (self.screen, key)
        if k in self.interrupts and self.interrupts[k]:
            first, *rest = self.interrupts.pop(k)
            self.go(first)
            self.queue = rest
            return
        nxt = self.moves.get(k)
        if callable(nxt):
            nxt = nxt(self.highlight)
        if nxt:
            self.go(nxt)


DEFAULT_MOVES = {
    ("FRANCHISE_LIST", "space"): lambda h: "PROGRESSION_WARNING",
    ("PROGRESSION_WARNING", "space"): lambda h: "HUB_WEEKLY" if h == "PROCEED WITHOUT PROGRESSION" else "FRANCHISE_LIST",
    ("HUB_WEEKLY", "z"): "HUB_GAMEDAY",
    ("HUB_WEEKLY", "backspace"): "QUIT_CONFIRM",
    ("HUB_GAMEDAY", "c"): "HUB_WEEKLY",
    ("HUB_GAMEDAY", "backspace"): "QUIT_CONFIRM",
    ("HUB_GAMEDAY", "space"): lambda h: "ADVANCE_MENU" if h == "ADVANCE WEEK" else "WEEKLY_RECAP",
    ("ADVANCE_MENU", "backspace"): "HUB_GAMEDAY",
    ("QUIT_CONFIRM", "space"): lambda h: "FRANCHISE_LIST" if h == "YES" else "HUB_WEEKLY",
    ("ROSTER_DECISION_PROMPT", "backspace"): "HUB_WEEKLY",
    ("COACH_PROGRESS", "space"): "HUB_WEEKLY",
    ("PAUSE_MENU", "space"): lambda h: {"SUPER": "SUPERSIM_MENU", "RESUME": "GAME_PLAY",
                                        "QUIT GAME": "QUIT_GAME_CONFIRM"}.get(h, "PAUSE_MENU"),
    ("QUIT_GAME_CONFIRM", "space"): lambda h: "FRANCHISE_LIST" if h == "YES - EXIT TO MENU" else "PAUSE_MENU",
    ("SUPERSIM_MENU", "space"): lambda h: "SUPERSIM_JUMP_FORWARD" if h == "JUMP FORWARD" else "SUPERSIM_MENU",
    ("SUPERSIM_MENU", "backspace"): "GAME_PLAY_CALL",
    ("GAME_PLAY_CALL", "esc"): "PAUSE_MENU",
    # a boot-game hand-over sits on the readiness screen; Back backs it out (measured 2026-11-12)
    ("GAME_PREGAME_READY", "backspace"): "GAME_PREGAME_PIVOT",
    ("GAME_PREGAME_PIVOT", "backspace"): "HUB_GAMEDAY",
    ("SUPERSIM_JUMP_FORWARD", "space"): lambda h: "SUPERSIM_MENU",
}


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += max(s, 0.01)


@pytest.fixture
def notices(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


def make_pilot(tmp_path, fake, catalog=CAT, **kw):
    clock = FakeClock()
    return Pilot(catalog, tmp_path, driver=fake, sleep=clock.sleep, clock=clock,
                 highlight_reader=lambda frame, labels, spec: fake.highlight, **kw)


def read_stop(tmp_path):
    return json.loads((tmp_path / "stop.json").read_text())


# ---------------------------------------------------------------- catalog / classify
def test_catalog_holds_spike_screens_and_pc_keys():
    assert CAT["keys"] == {"select": "space", "back": "backspace", "tab_prev": "z", "tab_next": "c",
                           "savepoint": "tab"}
    for name in ["CHOOSE_TEAM", "HUB_WEEKLY", "HUB_GAMEDAY", "ADVANCE_MENU", "QUIT_CONFIRM", "FRANCHISE_LIST",
                 "PROGRESSION_WARNING", "COACH_PROGRESS", "ROSTER_DECISION_PROMPT", "WEEKLY_RECAP", "MAIN_MENU"]:
        assert name in CAT["screens"], name
    s = CAT["screens"]
    assert s["MAIN_MENU"]["todo"] is False
    assert s["MAIN_MENU"]["confirm_ok"] == ["FRANCHISE"]
    assert s["WEEKLY_RECAP"]["wait_or_back"] is True
    assert "q" in s["FRANCHISE_LIST"]["forbidden_keys"]
    assert s["ROSTER_DECISION_PROMPT"]["forbidden_confirm"] and s["ROSTER_DECISION_PROMPT"]["never_select"]
    assert s["HUB_GAMEDAY"]["confirm_ok"] == ["ADVANCE WEEK"]
    for name, spec in s.items():
        assert spec.get("highlight") in (None, "border", "ocr_order"), name
        for target, steps in spec.get("exits", {}).items():
            assert target in s, (name, target)
            assert not s[target].get("no_route"), (name, target)
            for step in steps:
                assert step[0] in ("highlight", "confirm", "hold", "walk", "rail", "discard",
                                   "dismiss") or isinstance(step[1], int)
                if step[0] == "confirm":
                    assert any(label_match(step[1], ok) for ok in spec["confirm_ok"]), (name, step)


@pytest.mark.parametrize("name", [n for n in SCREEN_LINES if n != "LOADING"])
def test_classify_spike_screens(name):
    assert classify(frame_of(SCREEN_LINES[name]), CAT) == name


def test_the_draft_class_card_survives_garbled_ocr():
    # 2026-11-10 (p2g): Windows OCR read the headline as "ICHR OKIES / ILL WE SEE IN", so a
    # ROOKIES anchor missed the card, the advance was refused and the season sat on the hub.
    frame = frame_of(["GAMEDAY", "2026. WEEK I", "MANAGE ROSTER", "ICHR OKIES", "ILL WE SEE IN",
                      "APRIL'S DRAFT?", "Choose the type of draft class", "Delegate"])
    assert classify(frame, CAT) == "HUB_WEEKLY_DRAFT_CARD"


def test_the_incomplete_tasks_banner_wins_over_the_hub_behind_it():
    frame = frame_of(["WEEKLY HUB", "MANAGE ROSTER", "COACH CENTRAL", "INCOMPLETE WEEKLY TASKS",
                      "Choose this year's draft class before advancing.", "CLOSE"])
    assert classify(frame, CAT) == "INCOMPLETE_TASKS"


def test_classify_unknown_and_word_boundaries():
    assert classify(frame_of([]), CAT) == UNKNOWN
    assert classify(frame_of(["EA SPORTS", "LOADING"]), CAT) == UNKNOWN
    # "FRANCHISE" (main menu guess) never matches inside "CURRENT FRANCHISES"
    assert not frame_of(["CURRENT FRANCHISES"]).has("FRANCHISE")
    # phrases don't span OCR lines
    assert not frame_of(["NEXT", "WEEK"]).has("NEXT WEEK")


@pytest.mark.parametrize("phase", ["WILDCARD WEEK", "DIVISIONAL WEEK", "CONFERENCE CHAMPIONSHIP", "PRO BOWL",
                                    "SUPER BOWL", "STAFF WEEK"])
def test_classify_the_empty_postseason_hub_by_its_phase_word(phase):
    # 2026-11-10: the Divisional hub (no cards, the highlighted WEEKLY HUB tab unreadable by OCR)
    # stopped the season run as UNKNOWN because only WILDCARD/PRO BOWL/SUPER BOWL were listed.
    lines = ["GAMEDAY", "MANAGE ROSTER", "COACHCENTUL", "LEAGUE", "OPTIONS", phase]
    assert classify(frame_of(lines), CAT) == "HUB_WEEKLY"


def test_classify_a_hub_frame_that_lost_its_header_and_tab_label():
    # 2026-11-10: OCR dropped both the "2026. WEEK 10" header and the highlighted WEEKLY HUB
    # label, leaving only the tab row — the frame was UNKNOWN and stopped a season run.
    lines = ["GAMEDAY", "News Center", "MANAGE ROSTER", "COACH CENTRAL", "LEAGUE", "OPTIONS",
             "64/65", "BACK"]
    assert classify(frame_of(lines), CAT) == "HUB_WEEKLY"


def test_classify_the_bye_week_hub():
    # no matchup line and no week number: nothing else matches it, and goto used to spin on UNKNOWN
    lines = ["GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER", "COACH CENTRAL", "LEAGUE", "OPTIONS", "BYE WEEK", "BACK"]
    assert classify(frame_of(lines), CAT) == "HUB_BYE"


def test_classify_the_news_ticker_never_makes_a_weekly_hub_the_gameday_tab():
    # 2026-11-10: a blank Weekly Hub (cards not drawn) whose News Center ticker said "matchup"
    # classified as HUB_GAMEDAY; the pilot then pressed C to reach the Weekly Hub and landed on
    # MANAGE ROSTER, where it oscillated until it stopped.
    lines = TABS + ["2026. WEEK 10", "@ SAINTS (4-4-0)", "News Center",
                    "the matchup against J. Taylor and the Colts went south", "CREATE SAVEPOINT", "BACK"]
    assert classify(frame_of(lines), CAT) == "HUB_WEEKLY"


def test_classify_a_manage_roster_page_even_when_coach_central_is_garbled():
    # builder-39 (2026-11-17): the MANAGE ROSTER page has its own name now (HUB_ROSTER), so a walk
    # can tell it from the LEAGUE and COACH CENTRAL pages HUB_OTHER still covers; the garbled
    # COACHCENTUL on its tab row is irrelevant to either reading.
    lines = ["GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER", "COACHCENTUL", "LEAGUE", "OPTIONS",
             "ADJUST LINEUP", "ROSTER", "CONTRACTS", "DEPTH CHART", "TEAM SALARY", "BACK"]
    assert classify(frame_of(lines), CAT) == "HUB_ROSTER"


def test_classify_order_all_any_none():
    # GAMEDAY after a played week shows a WEEKLY RECAP tile: still the hub (none words)
    gameday = TABS + ["MATCHUP", "WEEKLY RECAP", "PLAY SEASON GAME", "ADVANCE WEEK"]
    assert classify(frame_of(gameday), CAT) == "HUB_GAMEDAY"
    # the progression dialog is drawn over CURRENT FRANCHISES: the more specific screen wins
    assert classify(frame_of(SCREEN_LINES["PROGRESSION_WARNING"]), CAT) == "PROGRESSION_WARNING"
    # the advance menu shows the hub tabs and ADVANCE WEEK too; it is listed first
    assert classify(frame_of(SCREEN_LINES["ADVANCE_MENU"]), CAT) == "ADVANCE_MENU"
    cat = {"screens": {
        "A": {"all": ["ONE", "TWO"], "any": ["X", "Y"], "none": ["NOPE"]},
        "B": {"all": ["ONE"]},
    }}
    assert classify(frame_of(["ONE", "TWO", "Y"]), cat) == "A"
    assert classify(frame_of(["ONE", "TWO"]), cat) == "B"            # no any word
    assert classify(frame_of(["ONE", "TWO", "X", "NOPE"]), cat) == "B"  # a none word
    assert classify(frame_of(["TWO", "X"]), cat) == UNKNOWN          # an all word missing
    cat["screens"] = dict(reversed(list(cat["screens"].items())))
    assert classify(frame_of(["ONE", "TWO", "Y"]), cat) == "B"       # order decides


def test_frame_text_find_near():
    f = frame_of(["Are you sure you want to quit?", "YES", "NO"])
    assert "ARE YOU SURE YOU WANT TO QUIT?" in f.text
    assert f.find("want to quit") == [580, 0, 340, 30]
    assert f.find("MAYBE") is None
    assert f.near("YES", "NO", max_px=50)
    assert not f.near("YES", "QUIT", max_px=50)
    assert Frame(None, [{"text": "x", "box": [0, 0, 1, 1], "line": 0}], lines=["CURRENT FRANCHISES"]).has(
        "CURRENT FRANCHISES")


def test_border_highlight_reads_white_outline(tmp_path):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (800, 400), (20, 20, 30))
    d = ImageDraw.Draw(img)
    d.rectangle([90, 90, 360, 160], outline=(255, 255, 255), width=3)  # border around ADVANCE WEEK
    png = tmp_path / "f.png"
    img.save(png)
    words = [{"text": "ADVANCE", "box": [100, 110, 120, 30], "line": 0},
             {"text": "WEEK", "box": [230, 110, 100, 30], "line": 0},
             {"text": "PLAY SEASON GAME", "box": [420, 110, 300, 30], "line": 1}]
    f = Frame(str(png), words)
    assert border_highlight(f, ["ADVANCE WEEK", "PLAY SEASON GAME"], reach=0.1) == "ADVANCE WEEK"
    assert border_highlight(Frame(None, words), ["ADVANCE WEEK"]) is None


PREGAME_FIXTURES = Path(__file__).parent / "fixtures" / "pregame_ready"


def pregame_frame(name):
    """A saved GAME_PREGAME_READY frame (pixels plus that frame's Windows OCR), unedited."""
    base = PREGAME_FIXTURES / f"pregame_ready_{name}"
    data = json.loads(base.with_suffix(".json").read_text())
    return Frame(str(base.with_suffix(".png")), data.get("words") or [], data.get("lines") or [],
                 data.get("size"))


def test_pregame_ready_reads_the_fill_whose_edges_bleed_into_the_background():
    """M-1000 finding 2: the selected row's light fill merges with the bright background, so its
    top and bottom bands disagree on their left edge (0039: 421 vs 531). It is still one row's
    fill around the text and must be read, on every frame of the captured hand-over."""
    options = CAT["screens"]["GAME_PREGAME_READY"]["options"]
    assert border_highlight(pregame_frame("0039"), options) == "READY"
    assert border_highlight(pregame_frame("0040"), options) == "VIEW SUPERSTAR X-FACTORS"
    assert border_highlight(pregame_frame("0042"), options) == "EDIT UNIFORMS"
    assert border_highlight(pregame_frame("0044"), options) == "VIEW SUPERSTAR X-FACTORS"
    assert border_highlight(pregame_frame("0051"), options) == "ADVANCED SETTINGS"


class _NoPressDriver:
    """Fails the test at once if the pilot presses a key."""

    def call(self, cmd):
        raise AssertionError(f"unexpected driver call {cmd!r}")


def test_highlight_never_presses_when_neither_the_selection_nor_the_target_reads(tmp_path, notices):
    """M-1000 finding 2: 12 blind Downs moved the cursor onto ADVANCED SETTINGS, one Space from
    the settings menu. An unreadable selection and an unreadable target stop instead."""
    p = Pilot(CAT, tmp_path, driver=_NoPressDriver(), sleep=lambda s: None, clock=lambda: 0.0,
              highlight_reader=lambda frame, labels, spec: None)
    p.frame, p.screen, p.step = Frame(None, [], []), "GAME_PREGAME_READY", 1
    with pytest.raises(Stuck) as caught:
        p.highlight("READY")
    assert "unreadable" in str(caught.value) and "READY" in str(caught.value)
    assert read_stop(tmp_path)["kind"] == "Stuck"


def pregame_frame_with_no_selection(tmp_path):
    """The captured readiness frame with no row drawn as selected.

    0039 has READY selected; 0042 is the same screen one Down later, where READY and VIEW
    SUPERSTAR X-FACTORS are both unselected. Pasting 0042's row band over 0039's keeps every
    pixel a capture, leaves also READY's own OCR box, and removes the selection — the state the
    failing runs actually showed the reader (`border_highlight` returning None while READY's
    text read). No new screenshot is invented; both halves come from `tests/fixtures/pregame_ready/`.
    """
    captured = json.loads((PREGAME_FIXTURES / "pregame_ready_0039.json").read_text())
    band = (1080, 635, 1800, 845)               # READY's row and VIEW SUPERSTAR X-FACTORS'
    from PIL import Image
    with Image.open(PREGAME_FIXTURES / "pregame_ready_0039.png") as base, \
            Image.open(PREGAME_FIXTURES / "pregame_ready_0042.png") as donor:
        frame_png = base.convert("RGB")
        frame_png.paste(donor.convert("RGB").crop(band), band[:2])
    png = tmp_path / "pregame_ready_unselected.png"
    frame_png.save(png)
    return Frame(str(png), captured.get("words") or [], captured.get("lines") or [],
                 captured.get("size"))


class _FrozenMadden:
    """Serves one frozen frame and records every key it is asked to press."""

    def __init__(self, frame):
        self.frame, self.keys = frame, []

    def call(self, cmd):
        if cmd[0] == "look":
            out = Path(cmd[cmd.index("--out") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(Path(self.frame.png).read_bytes())
            return {"ok": True, "png": str(out), "size": self.frame.size,
                    "words": self.frame.words, "lines": self.frame.lines}
        if cmd[0] == "key":
            self.keys.append(cmd[cmd.index("--name") + 1])
            return {"ok": True}
        raise AssertionError(f"unexpected driver call {cmd!r}")


class _TwoFrameMadden:
    """Serves `before` until the first key, then `after`; records the keys."""

    def __init__(self, before, after):
        self.before, self.after, self.keys = before, after, []

    def call(self, cmd):
        if cmd[0] == "look":
            frame = self.after if self.keys else self.before
            out = Path(cmd[cmd.index("--out") + 1])
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(Path(frame.png).read_bytes())
            return {"ok": True, "png": str(out), "size": frame.size,
                    "words": frame.words, "lines": frame.lines}
        if cmd[0] == "key":
            self.keys.append(cmd[cmd.index("--name") + 1])
            return {"ok": True}
        raise AssertionError(f"unexpected driver call {cmd!r}")


QUIT_FIXTURES = Path(__file__).parent / "fixtures" / "quit_confirm"


def quit_frame(name):
    """A saved QUIT_CONFIRM frame (pixels plus that frame's Windows OCR), unedited."""
    base = QUIT_FIXTURES / f"quit_confirm_{name}"
    data = json.loads(base.with_suffix(".json").read_text())
    return Frame(str(base.with_suffix(".png")), data.get("words") or [], data.get("lines") or [],
                 data.get("size"))


def test_highlight_stops_before_the_first_arrow_when_only_the_selection_is_unreadable(tmp_path, notices):
    """M-1000 finding 2, the half the both-unreadable guard misses: READY's own box still OCRs,
    so the old loop pressed forward anyway and 12 Downs — not proof — ended the walk on
    ADVANCED SETTINGS. With the real detector reading no selection, `highlight` must press no
    key at all and hand back with the screen named."""
    frame = pregame_frame_with_no_selection(tmp_path)
    options = CAT["screens"]["GAME_PREGAME_READY"]["options"]
    assert frame.find("READY") is not None              # the target still reads ...
    assert border_highlight(frame, options) is None     # ... the selection does not
    driver = _FrozenMadden(frame)
    p = Pilot(CAT, tmp_path, driver=driver, sleep=lambda s: None, clock=lambda: 0.0)
    p.frame, p.screen, p.step = frame, "GAME_PREGAME_READY", 1
    with pytest.raises(Stuck) as caught:
        p.highlight("READY")
    assert "unreadable" in str(caught.value) and "GAME_PREGAME_READY" in str(caught.value)
    assert driver.keys == []                            # zero arrows, not "as few as possible"
    assert read_stop(tmp_path)["kind"] == "Stuck"


def test_highlight_reads_quit_confirm_no_by_geometry_and_presses_up_onto_yes(tmp_path, notices):
    """M-3760 / M-3777 F6: real frame 0003 drops NO from OCR while YES is read; dialog_button_highlight
    reads NO (not unreadable) and Pilot.highlight('YES') presses up once onto 0004 (YES)."""
    before, after = quit_frame("0003"), quit_frame("0004")
    options = CAT["screens"]["QUIT_CONFIRM"]["options"]
    assert "unreadable_selection" not in CAT["screens"]["QUIT_CONFIRM"]
    assert before.find("YES") is not None and before.find("NO") is None
    assert border_highlight(before, options) is None
    assert border_highlight(after, options) == "YES"
    driver = _TwoFrameMadden(before, after)
    p = Pilot(CAT, tmp_path, driver=driver, sleep=lambda s: None, clock=lambda: 0.0)
    p.frame, p.screen, p.step = before, "QUIT_CONFIRM", 1
    p.highlight("YES")
    assert driver.keys == ["up"]


def test_highlight_stops_stuck_when_quit_confirm_has_neither_ocr_nor_geometry(tmp_path, notices):
    """M-3777 F6: when both border_highlight and dialog_button_highlight fail AND 'YES' has no OCR box,
    Pilot.highlight('YES') stops Stuck with zero keys (never presses blind)."""
    words = [
        {"text": "WARNING", "box": [874, 700, 163, 43], "line": 0},
        {"text": "Are", "box": [795, 768, 38, 18], "line": 1},
        {"text": "you", "box": [839, 773, 37, 17], "line": 1},
        {"text": "sure", "box": [883, 774, 45, 14], "line": 1},
        {"text": "you", "box": [935, 775, 37, 17], "line": 1},
        {"text": "want", "box": [979, 773, 50, 17], "line": 1},
        {"text": "to", "box": [1036, 773, 20, 17], "line": 1},
        {"text": "quit?", "box": [1064, 774, 51, 21], "line": 1},
    ]
    fr = Frame(None, words, ["WARNING", "Are you sure you want to quit?"])
    driver = FakeMadden("QUIT_CONFIRM")
    p = Pilot(CAT, tmp_path, driver=driver, sleep=lambda s: None, clock=lambda: 0.0)
    p.frame, p.screen, p.step = fr, "QUIT_CONFIRM", 1
    with pytest.raises(Stuck, match="no on-screen box"):
        p.highlight("YES")
    assert driver.keys == []


def test_highlight_quit_confirm_falls_back_to_blind_down_when_both_readers_fail_but_yes_reads(tmp_path, notices):
    """M-3777 N4: when both border_highlight and dialog_button_highlight return None on QUIT_CONFIRM
    while 'YES' still has an OCR box, Pilot.highlight('YES') falls back to one blind down."""
    after = quit_frame("0004")
    options = CAT["screens"]["QUIT_CONFIRM"]["options"]
    words = [
        {"text": "WARNING", "box": [874, 700, 163, 43], "line": 0},
        {"text": "Are", "box": [795, 768, 38, 18], "line": 1},
        {"text": "you", "box": [839, 773, 37, 17], "line": 1},
        {"text": "sure", "box": [883, 774, 45, 14], "line": 1},
        {"text": "you", "box": [935, 775, 37, 17], "line": 1},
        {"text": "want", "box": [979, 773, 50, 17], "line": 1},
        {"text": "to", "box": [1036, 773, 20, 17], "line": 1},
        {"text": "quit?", "box": [1064, 774, 51, 21], "line": 1},
        {"text": "YES", "box": [935, 825, 45, 22], "line": 2},
    ]
    fr = Frame(None, words, ["WARNING", "Are you sure you want to quit?", "YES"])
    assert border_highlight(fr, options) is None
    assert fr.find("YES") is not None
    driver = _TwoFrameMadden(fr, after)
    p = Pilot(CAT, tmp_path, driver=driver, sleep=lambda s: None, clock=lambda: 0.0)
    p.frame, p.screen, p.step = fr, "QUIT_CONFIRM", 1
    p.highlight("YES")
    assert driver.keys == ["down"]


def test_highlight_still_reads_a_known_selection_and_moves_one_verified_press_at_a_time(tmp_path, notices):
    """The other callers' contract, unchanged: a readable selection is followed exactly as
    before, one arrow per verified read (jobs.py:931/934/1154/1390/2107/2476/2483, the catalog's
    [`highlight`] steps). Only an unreadable one is refused."""
    fake = FakeMadden("GAME_PREGAME_READY")
    p = make_pilot(tmp_path, fake)
    p.look()                                       # the pilot's own first read: READY selected
    p.highlight("ADVANCED SETTINGS")
    assert fake.keys == ["down", "down"]
    assert fake.highlight == "ADVANCED SETTINGS"
    p.highlight("READY")                           # and back up again, read from the frame
    assert fake.keys == ["down", "down", "up", "up"]
    assert fake.highlight == "READY"



# ---------------------------------------------------------------- look / press
def test_look_saves_steps(tmp_path, notices):
    p = make_pilot(tmp_path, FakeMadden("HUB_GAMEDAY"))
    frame, screen = p.look()
    assert screen == "HUB_GAMEDAY"
    assert (tmp_path / "steps" / "0001_HUB_GAMEDAY.png").exists()
    data = json.loads((tmp_path / "steps" / "0001_HUB_GAMEDAY.json").read_text())
    assert data["screen"] == "HUB_GAMEDAY" and "ADVANCE WEEK" in data["lines"]


def test_forbidden_keys_and_bare_space(tmp_path, notices):
    fake = FakeMadden("FRANCHISE_LIST")
    p = make_pilot(tmp_path, fake)
    p.look()
    with pytest.raises(Forbidden):
        p.press("q")
    assert "q" not in fake.keys
    assert read_stop(tmp_path)["kind"] == "Forbidden"
    with pytest.raises(Forbidden):
        p.press("select")
    with pytest.raises(Forbidden):
        p.press("space")
    assert fake.keys == []
    p.press("right")
    assert fake.keys == ["right"]


# ---------------------------------------------------------------- the in-game screens
def test_the_game_screens_are_catalogued_and_the_guards_hold():
    s = CAT["screens"]
    for name in ("GAME_PREGAME_PIVOT", "GAME_PREGAME_READY", "GAME_KICKOFF", "PAUSE_MENU",
                 "SUPERSIM_MENU", "SUPERSIM_JUMP_FORWARD"):
        assert name in s, name
    # starting a game is watch-game's own policy; the catalog still permits ADVANCE WEEK alone
    assert s["HUB_GAMEDAY"]["confirm_ok"] == ["ADVANCE WEEK"]
    # the pause menu's QUIT GAME is never a catalog confirm: only watch-game's own policy lifts it
    # for one run (JR, 2026-11-12), and Enter, which would also activate an item, is refused
    assert s["PAUSE_MENU"]["confirm_ok"] == ["RESUME", "SUPER", "SUPER SIM"]
    assert "QUIT GAME" not in s["PAUSE_MENU"]["confirm_ok"]
    assert "enter" in s["PAUSE_MENU"]["forbidden_keys"]
    # the confirmation that follows is its own screen, forbidden to every other job, and even
    # watch-game may only quit a TUNE-* franchise from it (the same guard QUIT_CONFIRM has)
    assert s["QUIT_GAME_CONFIRM"]["confirm_ok"] == ["YES - EXIT TO MENU"]
    assert s["QUIT_GAME_CONFIRM"]["forbidden_confirm"] is True
    assert s["QUIT_GAME_CONFIRM"]["quit_guard"] == "YES - EXIT TO MENU"
    assert s["QUIT_GAME_CONFIRM"]["default"] == "NO"
    assert s["QUIT_GAME_CONFIRM"]["highlight"] == "border"
    assert "GAME_KICKOFF_RECEIVE" in s and "GAME_PLAY_CALL" in s
    # the kick is a 1.5 s hold, not a tap: no label may start it
    assert s["GAME_KICKOFF"]["confirm_ok"] == []
    # the sim controls the job presses are allowed; END OF GAME and QUIT GAME are not
    assert s["SUPERSIM_MENU"]["confirm_ok"] == ["JUMP TO NEXT PLAY", "JUMP FORWARD"]
    assert s["SUPERSIM_JUMP_FORWARD"]["confirm_ok"] == ["CHANGE OF POSSESSION", "NEXT QUARTER"]
    assert s["GAME_PREGAME_READY"]["confirm_ok"] == ["READY"]
    # roster cards and the delete dialog keep their guards
    assert s["ROSTER_DECISION_PROMPT"]["never_select"] and s["ROSTER_DECISION_PROMPT"]["forbidden_confirm"]
    assert s["DELETE_CONFIRM"]["forbidden"]


def test_quit_game_is_never_confirmable_on_the_pause_menu(tmp_path, notices):
    fake = FakeMadden("PAUSE_MENU")
    p = make_pilot(tmp_path, fake)
    p.look()
    with pytest.raises(Forbidden):
        p.confirm_on("PAUSE_MENU", "QUIT GAME")
    with pytest.raises(Forbidden):
        p.press("enter")                       # Enter activates the highlighted item too
    assert fake.keys == [] and fake.screen == "PAUSE_MENU"
    p.highlight("SUPER")                       # RESUME + five Downs, read from the screen's rows
    assert p.highlighted() == "SUPER" and fake.highlight == "SUPER"
    p.confirm_on("PAUSE_MENU", "SUPER")
    assert fake.keys == ["down"] * 5 + ["space"]
    assert fake.screen == "SUPERSIM_MENU"


def test_progression_warning_backs_out_through_cancel_never_a_quit(tmp_path, notices):
    # D13 / M-1792 NEW-A: PROCEED WITHOUT PROGRESSION is the only confirm a load or a step
    # suggestion takes, and CANCEL is the catalogued back-out to CURRENT FRANCHISES. It has to
    # be a catalog confirm: with a single (Proceed) exit, plan()'s breadth-first search reached
    # FRANCHISE_LIST only through hub -> Back -> quit YES, which loads the franchise and then
    # quits it (writing `<save>-AUTOSAVE`) wherever the quit guard allows, and stops Forbidden
    # where it does not. Both labels stay in `options` because both are drawn, so the highlight
    # check still reads the border before the arrow.
    s = CAT["screens"]["PROGRESSION_WARNING"]
    assert s["confirm_ok"] == ["PROCEED WITHOUT PROGRESSION", "CANCEL"]
    assert s["options"] == ["PROCEED WITHOUT PROGRESSION", "CANCEL"]
    assert s["exits"]["FRANCHISE_LIST"] == [["highlight", "CANCEL"], ["confirm", "CANCEL"]]
    assert s["exits"]["HUB_WEEKLY"] == [["highlight", "PROCEED WITHOUT PROGRESSION"],
                                       ["confirm", "PROCEED WITHOUT PROGRESSION"]]
    plan = navigate.Pilot(CAT, tmp_path).plan("PROGRESSION_WARNING", "FRANCHISE_LIST")
    assert plan == [("PROGRESSION_WARNING", "FRANCHISE_LIST",
                     [["highlight", "CANCEL"], ["confirm", "CANCEL"]])], plan


@pytest.mark.parametrize("loaded,allow_quit", [(None, False), ("TUNE-SPIKE", False), ("ALLUSER", True)])
def test_the_progression_warning_route_back_is_down_then_space(tmp_path, notices, loaded, allow_quit):
    # The auditor's six repro lines (M-1792 NEW-A): every combination — nothing loaded, a loaded
    # TUNE clone, and a loaded franchise with the quit guard lifted — must leave the dialog the
    # same way: one Down to CANCEL and Space. The pre-fix catalog stopped `Forbidden` with
    # nothing loaded and pressed `space, backspace, up, space` (Proceed, hub, Back, quit YES)
    # with a franchise loaded; a quit is the one thing this route must never reach.
    fake = FakeMadden("PROGRESSION_WARNING")
    p = make_pilot(tmp_path, fake)
    p.loaded_franchise = loaded
    p.goto("FRANCHISE_LIST", allow_quit=allow_quit)
    assert fake.keys == ["down", "space"]
    assert fake.screen == "FRANCHISE_LIST"
    assert "backspace" not in fake.keys and "up" not in fake.keys
    # the list is what clears the loaded-franchise marker: the route ended there, so nothing
    # was loaded on the way and nothing had to be quit
    assert p.loaded_franchise is None
    assert not (tmp_path / "stop.json").exists()


def test_progression_warning_still_confirms_proceed_for_the_load_and_the_step(tmp_path, notices):
    # The other half of NEW-A: restoring CANCEL must not turn the load into a refusal or a
    # back-out. A walk to the hub confirms Proceed, and the stepped engine's own suggestion for
    # this screen names Proceed alone.
    from tools.madden_pilot import step_advance

    fake = FakeMadden("PROGRESSION_WARNING")
    p = make_pilot(tmp_path, fake)
    p.goto("HUB_WEEKLY")
    assert fake.keys == ["space"]
    assert fake.screen == "HUB_WEEKLY"
    assert step_advance.suggest_next_step({"mode": "advance"},
                                          {"screen": "PROGRESSION_WARNING"}) == {
        "action": "confirm", "target": "PROCEED WITHOUT PROGRESSION"}


def test_the_pause_menu_from_spike_s1_ocr_is_recognised():
    # the exact OCR lines of S-1's pause frame (run/steps/0048_UNKNOWN.json): INSTANT REPLAY and
    # VIEW HIGHLIGHTS did not read, CHALLENGE PLAY read as one word, SUPER SIM as one line
    lines = ["RESUME", "CALL TIMEOUT", "CHALLENGEPLAY", "SUPER SIM", "CELEBRATIONS", "STATS", "COACHING",
             "OPTIONS", "QUIT GAME", "E,XSPORTS", "KEY PLAYERS", "CALEB WILLIAMS", "TDS", "2nd", "YDS",
             "2:54", "STATS", "z", "COMPO/O", "53.3", "1st & 35", "ABILITIES", "SELECT", "BACK"]
    assert classify(frame_of(lines), CAT) == "PAUSE_MENU"


def test_the_pregame_pivot_never_matches_a_gameday_frame():
    # S-1's GAMEDAY frame carries both of the pivot's anchors (OVR and BACK)
    lines = TABS + ["HS", "OVR", "DEF", "WEEK 1", "CHICAGO", "BEARS", "ADVANCE WEEK", "PLAY SEASON GAME",
                    "SELECT", "BACK"]
    assert classify(frame_of(lines), CAT) == "HUB_GAMEDAY"


def test_the_supersim_screens_classify_even_over_the_scorebug():
    menu = ["CUSTOM PLAY OPTIONS", "JUMP TO NEXT PLAY", "JUMP FORWARD", "SPEED: FAST", "2nd", "2:54", ":40",
            "SELECT", "BACK"]
    assert classify(frame_of(menu), CAT) == "SUPERSIM_MENU"
    forward = ["CHANGE OF POSSESSION", "NEXT QUARTER", "END OF GAME", "2nd", "0:18", "SELECT", "BACK"]
    assert classify(frame_of(forward), CAT) == "SUPERSIM_JUMP_FORWARD"


def test_the_supersim_route_is_walkable_from_the_pause_menu(tmp_path, notices):
    fake = FakeMadden("PAUSE_MENU")
    p = make_pilot(tmp_path, fake)
    p.goto("SUPERSIM_JUMP_FORWARD")
    assert fake.screen == "SUPERSIM_JUMP_FORWARD"
    assert fake.keys == ["down"] * 5 + ["space"] + ["down"] * 2 + ["space"]
    p.highlight("NEXT QUARTER")                     # CHANGE OF POSSESSION + one Down
    p.confirm_on("SUPERSIM_JUMP_FORWARD", "NEXT QUARTER")
    assert fake.screen == "SUPERSIM_MENU"


def test_the_quit_game_confirmation_is_forbidden_without_the_jobs_policy(tmp_path, notices):
    fake = FakeMadden("QUIT_GAME_CONFIRM")
    p = make_pilot(tmp_path, fake)
    p.look()
    with pytest.raises(Forbidden):
        p.confirm_on("QUIT_GAME_CONFIRM", "YES - EXIT TO MENU")
    with pytest.raises(Forbidden):
        p.confirm_on("QUIT_GAME_CONFIRM", "NO")           # a no is never a catalog confirm
    with pytest.raises(Forbidden):
        p.confirm_on("QUIT_GAME_CONFIRM", "YES - EXIT TO DESKTOP")
    with pytest.raises(Forbidden):
        p.press("enter")
    assert fake.keys == [] and fake.screen == "QUIT_GAME_CONFIRM"
    # with the job's policy for this run the one allowed label works and reaches the list
    p.policy["QUIT_GAME_CONFIRM"] = ["YES - EXIT TO MENU"]
    p.loaded_franchise = "TUNE-SPIKE"
    p.highlight("YES - EXIT TO MENU")
    p.confirm_on("QUIT_GAME_CONFIRM", "YES - EXIT TO MENU")
    assert fake.screen == "FRANCHISE_LIST"


def test_the_quit_game_confirmation_still_refuses_a_non_tune_franchise(tmp_path, notices):
    fake = FakeMadden("QUIT_GAME_CONFIRM")
    p = make_pilot(tmp_path, fake, policy={"QUIT_GAME_CONFIRM": ["YES - EXIT TO MENU"]})
    p.look()
    p.loaded_franchise = "ALLUSER"
    with pytest.raises(Forbidden):
        p.confirm_on("QUIT_GAME_CONFIRM", "YES - EXIT TO MENU")
    assert "space" not in fake.keys
    assert "ALLUSER" in read_stop(tmp_path)["reason"]


def test_the_pause_menu_is_not_read_as_the_quit_game_confirmation():
    # the dialog is drawn over the pause list, whose words stay readable (S-1's EXIT MADDEN frame
    # keeps the landing page's): the dialog's own question is the discriminator
    dialog = ["EXIT GAME", "Are you sure you want to exit the game?",
              "YES - EXIT TO DESKTOP", "YES - EXIT TO MENU", "SELECT", "BACK"]
    assert classify(frame_of(dialog), CAT) == "QUIT_GAME_CONFIRM"
    pause = SCREEN_LINES["PAUSE_MENU"]
    assert classify(frame_of(pause), CAT) == "PAUSE_MENU"


def test_pause_menu_resume_returns_to_play(tmp_path, notices):
    fake = FakeMadden("PAUSE_MENU")
    p = make_pilot(tmp_path, fake)
    p.confirm_on("PAUSE_MENU", "RESUME")
    assert fake.screen == "GAME_PLAY" and fake.keys == ["space"]


# ---------------------------------------------------------------- confirm_on
def test_confirm_on_refuses_unlisted_labels(tmp_path, notices):
    fake = FakeMadden("HUB_GAMEDAY")
    p = make_pilot(tmp_path, fake)
    with pytest.raises(Forbidden):
        p.confirm_on("HUB_GAMEDAY", "PLAY SEASON GAME")
    assert "space" not in fake.keys
    p.confirm_on("HUB_GAMEDAY", "ADVANCE WEEK")
    assert fake.keys == ["space"] and fake.screen == "ADVANCE_MENU"


def test_confirm_on_needs_the_highlight_on_the_label(tmp_path, notices):
    fake = FakeMadden("HUB_GAMEDAY")
    fake.idx = 1                                     # focus on PLAY SEASON GAME
    p = make_pilot(tmp_path, fake)
    with pytest.raises(Stuck):
        p.confirm_on("HUB_GAMEDAY", "ADVANCE WEEK")
    assert fake.keys == []


def test_roster_prompt_never_selected_even_with_policy(tmp_path, notices):
    fake = FakeMadden("ROSTER_DECISION_PROMPT")
    p = make_pilot(tmp_path, fake, policy={"ROSTER_DECISION_PROMPT": ["KEEP ON ACTIVE ROSTER"]})
    with pytest.raises(Forbidden):
        p.confirm_on("ROSTER_DECISION_PROMPT", "KEEP ON ACTIVE ROSTER")
    assert fake.keys == []
    assert p.plan("HUB_WEEKLY", "ROSTER_DECISION_PROMPT") is None


def test_policy_lifts_forbidden_confirm(tmp_path, notices):
    cat = copy.deepcopy(CAT)
    cat["screens"]["ROSTER_DECISION_PROMPT"].pop("never_select")
    cat["screens"]["ROSTER_DECISION_PROMPT"]["options"] = ["PLACE ON INJURED RESERVE", "KEEP ON ACTIVE ROSTER"]
    fake = FakeMadden("ROSTER_DECISION_PROMPT")
    p = make_pilot(tmp_path, fake, catalog=cat)
    with pytest.raises(Forbidden):
        p.confirm_on("ROSTER_DECISION_PROMPT", "KEEP ON ACTIVE ROSTER")
    p2 = make_pilot(tmp_path, fake, catalog=cat, policy={"ROSTER_DECISION_PROMPT": ["KEEP ON ACTIVE ROSTER"]})
    p2.highlight_reader = lambda frame, labels, spec: "KEEP ON ACTIVE ROSTER"
    p2.confirm_on("ROSTER_DECISION_PROMPT", "KEEP ON ACTIVE ROSTER")
    assert fake.keys == ["space"]


def test_load_franchise_tracks_loaded_and_refuses_non_tune(tmp_path, notices):
    fake = FakeMadden("FRANCHISE_LIST")
    p = make_pilot(tmp_path, fake)
    p.look()
    with pytest.raises(Forbidden):
        p.confirm_on("FRANCHISE_LIST", "ALLUSER")
    p.highlight("TUNE-SPIKE")
    assert fake.highlight == "TUNE-SPIKE"
    p.confirm_on("FRANCHISE_LIST", "TUNE-SPIKE")
    assert p.loaded_franchise == "TUNE-SPIKE"
    p.goto("HUB_WEEKLY")
    assert fake.screen == "HUB_WEEKLY"


# ---------------------------------------------------------------- goto
def test_goto_plans_shortest_route(tmp_path, notices):
    p = make_pilot(tmp_path, FakeMadden())
    route = p.plan("HUB_WEEKLY", "ADVANCE_MENU")
    assert [(a, b) for a, b, _ in route] == [("HUB_WEEKLY", "HUB_GAMEDAY"), ("HUB_GAMEDAY", "ADVANCE_MENU")]
    assert p.plan("FRANCHISE_LIST", "HUB_WEEKLY") is None      # loading needs a franchise choice
    assert p.plan("HUB_WEEKLY", "HUB_WEEKLY") == []


def test_the_pregame_hand_over_is_refused_before_any_back(tmp_path, notices):
    """The measured route is retired: the second Back is the press that sims a week in memory.

    Measured 2026-11-12 (p4-03-ebx): one Back off READY reaches the pivot, one more reaches
    GAMEDAY, then Back > YES reaches the list. audit-codex's M-2000 (on `a3d5f0da`) showed what
    that second Back is: the card READY backs onto is the primetime presentation, and on
    2026-11-16 one Back from it made Madden **sim week 4 in memory** (hub came back WEEK 5 BYE,
    L 34-15 — M-1801). Windows OCR reading the card's BACK footer is not evidence of a different
    card, so the pivot's Back is not an exit any more (builder-64, 2026-11-18): the route to the
    franchise list is refused with **zero keys**, and the hand-over is left by hand — closing the
    game, never a quit that could persist the simmed week.

    The one measured safe press stays catalogued: READY backs out onto the card, once.
    """
    fake = FakeMadden("GAME_PREGAME_READY")
    p = make_pilot(tmp_path, fake)
    p.loaded_franchise = "TUNE-SPIKE"
    assert p.plan("GAME_PREGAME_READY", "GAME_PREGAME_PIVOT") == [
        ("GAME_PREGAME_READY", "GAME_PREGAME_PIVOT", [["back", 1]])]
    assert p.plan("GAME_PREGAME_READY", "FRANCHISE_LIST") is None
    assert p.plan("GAME_PREGAME_PIVOT", "HUB_GAMEDAY") is None
    assert p.plan("GAME_PREGAME_PRIMETIME", "HUB_GAMEDAY") is None
    with pytest.raises(Stuck) as stop:
        p.goto("FRANCHISE_LIST")
    assert "no route from GAME_PREGAME_READY to FRANCHISE_LIST" in str(stop.value), str(stop.value)
    assert fake.keys == [], fake.keys


def test_goto_walks_and_confirms_only_on_advance_week(tmp_path, notices):
    fake = FakeMadden("HUB_WEEKLY")
    p = make_pilot(tmp_path, fake)
    p.goto("ADVANCE_MENU")
    assert fake.screen == "ADVANCE_MENU"
    assert fake.keys == ["z", "space"]


def test_goto_moves_focus_to_advance_week_first(tmp_path, notices):
    fake = FakeMadden("HUB_GAMEDAY")
    fake.idx = 1
    p = make_pilot(tmp_path, fake)
    p.goto("ADVANCE_MENU")
    assert fake.keys == ["left", "space"]


def test_goto_replans_after_interrupt(tmp_path, notices):
    # Tab-next from GAMEDAY lands on the three COACH PROGRESS tabs first (after a sim)
    fake = FakeMadden("ADVANCE_MENU",
                      interrupts={("HUB_GAMEDAY", "c"): ["COACH_PROGRESS", "COACH_PROGRESS", "COACH_PROGRESS"]})
    p = make_pilot(tmp_path, fake)
    p.goto("HUB_WEEKLY")
    assert fake.screen == "HUB_WEEKLY"
    assert fake.keys == ["backspace", "c", "space", "space", "space"]


def test_goto_backs_out_of_weekly_recap_video(tmp_path, notices):
    fake = FakeMadden("WEEKLY_RECAP", interrupts={("WEEKLY_RECAP", "backspace"): ["LOADING", "LOADING"]})
    fake.moves[("LOADING", "backspace")] = "HUB_GAMEDAY"
    p = make_pilot(tmp_path, fake)
    p.goto("HUB_GAMEDAY")
    assert fake.screen == "HUB_GAMEDAY"
    assert set(fake.keys) == {"backspace"}


# ---------------------------------------------------------------- quit guard
def test_quit_refused_for_non_tune_franchise(tmp_path, notices):
    fake = FakeMadden("HUB_WEEKLY")
    p = make_pilot(tmp_path, fake)
    p.loaded_franchise = "ALLUSER"
    with pytest.raises(Forbidden):
        p.goto("FRANCHISE_LIST")
    assert fake.keys == []
    stop = read_stop(tmp_path)
    assert stop["kind"] == "Forbidden" and "ALLUSER" in stop["reason"]
    # landing on the dialog by hand doesn't help either
    fake.go("QUIT_CONFIRM")
    fake.idx = 0
    with pytest.raises(Forbidden):
        p.confirm_on("QUIT_CONFIRM", "YES")
    assert "space" not in fake.keys
    # NO is always fine
    fake.idx = 1
    p.confirm_on("QUIT_CONFIRM", "NO")
    assert fake.screen == "HUB_WEEKLY"


def test_quit_allowed_for_tune_or_explicit(tmp_path, notices):
    fake = FakeMadden("HUB_WEEKLY")
    p = make_pilot(tmp_path, fake)
    p.loaded_franchise = "TUNE-SPIKE"
    p.goto("FRANCHISE_LIST")
    assert fake.screen == "FRANCHISE_LIST"
    assert fake.keys == ["backspace", "up", "space"]

    fake2 = FakeMadden("HUB_WEEKLY")
    p2 = make_pilot(tmp_path / "b", fake2)
    p2.goto("FRANCHISE_LIST", allow_quit=True)
    assert fake2.screen == "FRANCHISE_LIST"
    assert p2.allow_quit is False                      # only for that goto


# ---------------------------------------------------------------- stops
def test_stuck_stop_writes_stop_json(tmp_path, notices):
    fake = FakeMadden("HUB_WEEKLY", moves={})          # Madden ignores every key
    p = make_pilot(tmp_path, fake)
    with pytest.raises(Stuck) as e:
        p.goto("HUB_GAMEDAY")
    stop = read_stop(tmp_path)
    assert stop["kind"] == "Stuck" and stop["screen"] == "HUB_WEEKLY"
    assert stop["screenshot"].endswith("_HUB_WEEKLY.png")
    assert e.value.info == stop
    assert len(notices) == 1 and "Stuck" in notices[0][0] and stop["screenshot"] in notices[0][0]


def test_wait_for_times_out_stuck(tmp_path, notices):
    p = make_pilot(tmp_path, FakeMadden("HUB_WEEKLY"))
    with pytest.raises(Stuck):
        p.wait_for(["ADVANCE_MENU"], timeout=5)
    assert read_stop(tmp_path)["kind"] == "Stuck"


def test_unknown_stop(tmp_path, notices):
    p = make_pilot(tmp_path, FakeMadden("LOADING"), unknown_limit=3)
    with pytest.raises(Unknown):
        p.goto("HUB_WEEKLY")
    stop = read_stop(tmp_path)
    assert stop["kind"] == "Unknown" and stop["screen"] == UNKNOWN
    assert len(notices) == 1


def test_forbidden_screen_stop(tmp_path, notices):
    fake = FakeMadden("DELETE_CONFIRM")
    p = make_pilot(tmp_path, fake)
    with pytest.raises(Forbidden):
        p.goto("HUB_WEEKLY")
    assert fake.keys == []
    stop = read_stop(tmp_path)
    assert stop["kind"] == "Forbidden" and stop["screen"] == "DELETE_CONFIRM"
    assert len(notices) == 1


def test_notice_failure_never_hides_the_stop(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("offline")
    monkeypatch.setattr(pipeline.notify, "notify", boom)
    p = make_pilot(tmp_path, FakeMadden("DELETE_CONFIRM"))
    with pytest.raises(Forbidden):
        p.look()
    assert (tmp_path / "stop.json").exists()


def test_driver_failure_is_a_stuck_stop(tmp_path, notices):
    class Broken:
        def call(self, cmd):
            return {"ok": False, "error": "Madden isn't foreground"}
    p = make_pilot(tmp_path, Broken())
    with pytest.raises(Stuck):
        p.look()
    assert "foreground" in read_stop(tmp_path)["reason"]


def test_ocr_order_reads_the_selected_row_and_never_the_shadow_index(tmp_path, notices):
    """F7: a tracked catalog index must not authorize Space; the frame's selection does."""
    cat = {"keys": CAT["keys"], "screens": {
        "MENU": {"all": ["MENU"], "options": ["A", "B", "C"], "default": "A", "nav": "vertical",
                 "highlight": "ocr_order", "confirm_ok": ["C"], "exits": {}}}}

    class Menu:
        def __init__(self):
            self.keys = []
            self.idx = 0

        def call(self, cmd):
            if cmd[0] == "key":
                name = cmd[cmd.index("--name") + 1]
                times = int(cmd[cmd.index("--times") + 1]) if "--times" in cmd else 1
                self.keys.append(name)
                for _ in range(times):
                    if name == "down":
                        self.idx = min(2, self.idx + 1)
                    elif name == "up":
                        self.idx = max(0, self.idx - 1)
            return {"ok": True, "words": frame_of(["MENU", "A", "B", "C"]).words}
    drv = Menu()
    clock = FakeClock()
    p = Pilot(cat, tmp_path, driver=drv, sleep=clock.sleep, clock=clock,
              highlight_reader=lambda frame, labels, spec: labels[drv.idx])
    p.look()
    assert p.highlighted() == "A"
    with pytest.raises(Stuck):
        p.confirm_on("MENU", "C")                      # highlight on A
    p.highlight("C")
    assert drv.keys == ["down", "down"]
    p.confirm_on("MENU", "C")
    assert drv.keys[-1] == "space"


def test_no_selection_evidence_stops_before_space(tmp_path, notices):
    """F7: when the selected row cannot be read, the shadow index is not enough."""
    cat = {"keys": CAT["keys"], "screens": {
        "MENU": {"all": ["MENU"], "options": ["A", "B", "C"], "default": "A", "nav": "vertical",
                 "highlight": "ocr_order", "confirm_ok": ["C"], "exits": {}}}}

    class Menu:
        def call(self, cmd):
            return {"ok": True, "words": frame_of(["MENU", "A", "B", "C"]).words}
    p = Pilot(cat, tmp_path, driver=Menu(), sleep=lambda _: None)
    p.look()
    assert p.highlighted() is None
    with pytest.raises(Stuck) as caught:
        p.confirm_on("MENU", "C")
    assert "not confirming" in str(caught.value)


def test_default_driver_is_lazy(monkeypatch, tmp_path):
    import sys
    import types
    mod = types.ModuleType("tools.madden_pilot.win")
    mod.call = lambda cmd, timeout=60: {"ok": True}
    monkeypatch.setitem(sys.modules, "tools.madden_pilot.win", mod)
    import tools.madden_pilot as pkg
    monkeypatch.setattr(pkg, "win", mod, raising=False)
    assert Pilot(CAT, tmp_path).driver is mod
    assert navigate.TITLE == "Madden NFL 27"


# --------------------------------------------------- the in-game held press (JR, 2026-11-13)
def test_an_in_game_press_is_a_held_press(tmp_path):
    """In-game a Space TAP only moves the highlight; activation and the snap need a hold."""
    fake = FakeMadden("GAME_PLAY_CALL")
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=lambda s: None)
    pilot.look()
    pilot.press("select", _confirm=True)
    key_cmd = [c for c in fake.calls if c[0] == "key"][-1]
    assert key_cmd[key_cmd.index("--hold") + 1] == str(navigate.GAME_HOLD_S)
    assert navigate.GAME_HOLD_S >= 0.35


def test_a_menu_press_stays_a_tap(tmp_path):
    fake = FakeMadden("HUB_GAMEDAY")
    pilot = Pilot(CAT, tmp_path, driver=fake, sleep=lambda s: None)
    pilot.look()
    pilot.press("down")
    key_cmd = [c for c in fake.calls if c[0] == "key"][-1]
    assert key_cmd[key_cmd.index("--hold") + 1] == str(navigate.TAP_HOLD_S)


class FrameScript:
    """Feeds scripted OCR frames to a real `Pilot`; the last one repeats when the list runs out."""

    def __init__(self, frames):
        self.frames = list(frames)
        self.calls = []

    def call(self, cmd):
        self.calls.append(list(cmd))
        if cmd[0] == "look":
            out = cmd[cmd.index("--out") + 1]
            Path(out).write_bytes(b"png")
            data = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
            return dict(data, ok=True, png=out)
        return {"ok": True}

    @property
    def holds(self):
        return [c[c.index("--hold") + 1] for c in self.calls if c[0] == "key"]


def _live_field():
    """The real live-field capture whose OCR matches no catalog screen (audit-h4's R8 frame)."""
    path = Path(__file__).resolve().parent / "fixtures" / "visual_mod_check" / "live_field_0049.json"
    data = json.loads(path.read_text())
    return {"words": data["words"], "lines": data.get("lines"), "size": data.get("size")}


def test_an_unknown_frame_on_a_fresh_session_keeps_the_held_press(tmp_path):
    """Audit-h4 R2/R8 (2026-11-13): a session's first look can already be the game — a replay
    wipe, a probe overlay, the pivot handing over — and it reads UNKNOWN. A tap there does
    nothing, so the held press is the default until a menu has actually been read."""
    drv = FrameScript([_live_field()])
    pilot = Pilot(CAT, tmp_path, driver=drv, sleep=lambda s: None)
    _, screen = pilot.look()
    assert screen == UNKNOWN and pilot.last_known is None
    pilot.press("esc")
    assert drv.holds[-1] == str(navigate.GAME_HOLD_S)


def test_the_pregame_pivot_and_an_unknown_after_it_take_the_held_press(tmp_path):
    """The pivot is the matchup screen a boot enters the game on: its only control is an
    OCR-less SELECT hint, and the frame it hands over to reads UNKNOWN (audit-h4 R2/R8)."""
    pivot = {"words": frame_of(SCREEN_LINES["GAME_PREGAME_PIVOT"]).words, "size": [2560, 1440]}
    drv = FrameScript([pivot, _live_field()])
    pilot = Pilot(CAT, tmp_path, driver=drv, sleep=lambda s: None)
    _, screen = pilot.look()
    assert screen == "GAME_PREGAME_PIVOT"
    pilot.press("down")
    assert drv.holds[-1] == str(navigate.GAME_HOLD_S)
    _, screen = pilot.look()
    assert screen == UNKNOWN and pilot.last_known == "GAME_PREGAME_PIVOT"
    pilot.press("esc")
    assert drv.holds[-1] == str(navigate.GAME_HOLD_S)


def test_an_empty_ocr_frame_is_re_captured_not_believed(tmp_path):
    """Windows OCR returns an empty word list at random; believing it reads a clear screen as UNKNOWN."""

    class Flaky(FakeMadden):
        def __init__(self):
            super().__init__("HUB_WEEKLY")
            self.looks = 0

        def call(self, cmd):
            if cmd[0] == "look":
                self.looks += 1
                if self.looks == 1:                    # the miss
                    self.calls.append(list(cmd))
                    out = cmd[cmd.index("--out") + 1]
                    with open(out, "wb") as f:
                        f.write(b"png")
                    return {"ok": True, "png": out, "size": [2560, 1440], "words": []}
            return super().call(cmd)

    flaky = Flaky()
    pilot = Pilot(CAT, tmp_path, driver=flaky, sleep=lambda s: None)
    frame, screen = pilot.look()
    assert screen == "HUB_WEEKLY"
    assert flaky.looks == 2
    assert [c for c in flaky.calls if c[0] == "look"][0][-1] == "--hash"   # the cheap fingerprint rides along


# --------------------------------------- the steering screens (M-1284 H1, H4; M-1273 F1)
# Real 2026-11-13 words: the live sim view's footer, a referee flag banner, and the play-mode
# chooser Q opens. They are catalogued now, so every in-game route must name them.
SCREEN_LINES["SIM_LIVE"] = ["MU CHANNEL STARTUP PROBE", "JUMPTONEXTPLAY", "SPEED: FAST",
                            "2ND", "10:24", "BACK OPTIONS"]
SCREEN_LINES["PENALTY"] = ["FLAG", "2ND", "10:24"]
SCREEN_LINES["GAME_PLAY_MODES"] = ["PLAY KEY MOMENTS", "PLAY FULL GAME", "PLAY ALL OFFENSE",
                                   "PLAY ALL DEFENSE", "SELECT", "BACK"]
OPTIONS["GAME_PLAY_MODES"] = (["PLAY KEY MOMENTS", "PLAY FULL GAME", "PLAY ALL OFFENSE",
                               "PLAY ALL DEFENSE"], 0)
DEFAULT_MOVES.update({
    ("SIM_LIVE", "esc"): "PAUSE_MENU",
    ("PENALTY", "esc"): "PAUSE_MENU",
    ("GAME_PLAY_MODES", "backspace"): "SIM_LIVE",
})


@pytest.mark.parametrize("screen,first", [("SIM_LIVE", "esc"), ("PENALTY", "esc"),
                                          ("GAME_PLAY_MODES", "backspace")])
def test_the_supersim_route_handles_the_screens_that_used_to_be_unknown(tmp_path, notices, screen, first):
    """M-1284 H1: SIM_LIVE and PENALTY used to read UNKNOWN and take Escape; the play-mode chooser
    is a menu Q opened, so Back closes it. None of them may stop the route."""
    from tools.madden_pilot import jobs

    fake = FakeMadden(screen)
    p = make_pilot(tmp_path, fake)
    p.look()
    jobs._supersim_menu(p)
    assert fake.keys[0] == first
    assert p.screen == "SUPERSIM_MENU"
    assert not (tmp_path / "stop.json").exists()
    # no football key and no play mode: the only Space is the pause menu's SUPER row
    assert "space" not in fake.keys[:-1] and fake.keys[-1] == "space"
    assert "PLAY ALL DEFENSE" not in " ".join(fake.keys)


def test_the_three_steering_screens_are_held_and_keep_enter_refused(tmp_path, notices):
    """M-1284 M4: every in-game press is a 0.4 s hold, and Enter is banned on all three."""
    for name in ("SIM_LIVE", "PENALTY", "GAME_PLAY_MODES"):
        fake = FakeMadden(name)
        p = make_pilot(tmp_path / name, fake)
        p.look()
        p.press("down")
        argv = fake.calls[-1]
        assert argv[argv.index("--hold") + 1] == "0.4", name
        with pytest.raises(Forbidden):
            p.press("enter")
        assert "enter" not in fake.keys


def test_an_unknown_frame_inside_the_game_keeps_the_held_press(tmp_path, notices):
    """A transition frame on the field is still the game: a tap there would do nothing."""
    fake = FakeMadden("GAME_PLAY_CALL")
    p = make_pilot(tmp_path, fake)
    p.look()
    p.screen = UNKNOWN                       # what the probe overlay or a replay reads as
    p.press("down")
    argv = fake.calls[-1]
    assert argv[argv.index("--hold") + 1] == "0.4"
    # ... and once the game is left, the tap comes back
    fake.go("HUB_WEEKLY")
    p.look()
    p.press("down")
    argv = fake.calls[-1]
    assert argv[argv.index("--hold") + 1] == "0.08"


def test_a_wait_that_times_out_in_play_is_an_unknown_miss_not_a_named_stop(tmp_path, notices):
    """M-1284 H1: wait_known's timeout kind flipped Stuck for a live frame; it is a miss."""
    from tools.madden_pilot import jobs

    fake = FakeMadden("SIM_LIVE")
    p = make_pilot(tmp_path, fake)
    with pytest.raises(Unknown):
        jobs.wait_known(p, ["PAUSE_MENU"], timeout=5, poll=1)
    assert json.loads((tmp_path / "stop.json").read_text())["kind"] == "Unknown"


def test_the_boundary_crossing_play_modes_and_penalty_are_not_confirmable():
    """M-1284 M5 (catalog half): no job may pick PLAY ALL DEFENSE or ACCEPT a penalty."""
    s = CAT["screens"]
    assert s["GAME_PLAY_MODES"]["confirm_ok"] == []
    assert "PLAY ALL DEFENSE" in s["GAME_PLAY_MODES"]["never_select"]
    assert "PLAY FULL GAME" in s["GAME_PLAY_MODES"]["never_select"]
    assert s["PENALTY"]["confirm_ok"] == []
    assert "ACCEPT" in s["PENALTY"]["never_select"]
    for name in ("SIM_LIVE", "PENALTY", "GAME_PLAY_MODES"):
        assert "enter" in s[name]["forbidden_keys"], name


def test_the_new_boot_and_resume_dialogs_are_catalogued():
    s = CAT["screens"]
    assert "EA_MUSIC" in s and "RESUME_GAME_PROMPT" in s
    # the EA TRAX menu is matched before TITLE_SCREEN (which used to swallow it on the logo)
    order = list(s)
    assert order.index("EA_MUSIC") < order.index("TITLE_SCREEN")
    music = classify(frame_of(["z", "a MUSIC", "FILTERS", "HELP", "93 SONGS", "MADDEN 27",
                               "93 'TIL INFINITY"]), CAT)
    assert music == "EA_MUSIC"
    resume = classify(frame_of(["FRANCHISE", "2nd QTR", "Would you like to resume your Franchise game?",
                                "WARNING:", "If you do not resume your game, all progress will be lost.",
                                "RESUME", "DELETE", "SELECT", "BACK"]), CAT)
    assert resume == "RESUME_GAME_PROMPT"
    assert s["RESUME_GAME_PROMPT"]["confirm_ok"] == []      # neither RESUME nor DELETE by a job


# ---------------------------------------------------------------- audit-11 F3 (07638d25)
class RetriedWindow(FakeMadden):
    """Reports the driver's own `window_retries`, and counts how often it is asked to look."""

    def __init__(self, *args, retries_on=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.retries_on = list(retries_on)
        self.looks = 0

    def call(self, cmd):
        out = super().call(cmd)
        if cmd[0] == "look":
            self.looks += 1
        if cmd[0] == "key" and self.retries_on:
            out = {**out, "window_retries": self.retries_on.pop(0)}
        return out


def test_a_retried_cursor_press_re_reads_the_screen_and_drops_the_cursor(tmp_path):
    """F3: a retried press lands on a window that was re-created under it — a load or a mode
    switch — so the screen and the highlight the pilot holds are stale. It looks again before the
    next action, and the cursor it never re-read is gone (a stale cursor would authorize the next
    arrow from the wrong row)."""
    fake = RetriedWindow("HUB_GAMEDAY", retries_on=[1])
    pilot = make_pilot(tmp_path, fake)
    pilot.look()
    pilot.cursor = 1
    fake.go("HUB_WEEKLY")                     # the re-created window is a different screen
    before = fake.looks
    pilot.press("right")
    assert fake.looks == before + 1           # it looked again on its own
    assert pilot.screen == "HUB_WEEKLY"       # the fresh read, not the pre-press guess
    assert pilot.cursor is None               # no stale highlight survives a retry


def test_space_is_never_retried_by_the_driver(tmp_path):
    """F3: the confirming key carries `--no-window-retry`, because Space on a re-created window
    would land on a screen nobody classified."""
    fake = RetriedWindow("HUB_GAMEDAY")
    pilot = make_pilot(tmp_path, fake)
    pilot.look()
    pilot.highlight("ADVANCE WEEK")
    pilot.confirm_on("HUB_GAMEDAY", "ADVANCE WEEK")
    keys = [c for c in fake.calls if c[0] == "key"]
    assert keys and "--no-window-retry" in keys[-1], keys


def test_an_unretried_cursor_press_leaves_the_screen_alone(tmp_path):
    """The guard: with no `window_retries` nothing is re-read and the cursor survives."""
    fake = RetriedWindow("HUB_GAMEDAY")
    pilot = make_pilot(tmp_path, fake)
    pilot.look()
    pilot.cursor = 1
    before = fake.looks
    pilot.press("right")
    assert fake.looks == before and pilot.cursor == 1


def test_goto_stops_stuck_on_two_screen_oscillation_loop(tmp_path, monkeypatch):
    """M-3940: a 2-screen oscillation (MAIN_MENU -> PROGRESSION_WARNING -> CANCEL -> MAIN_MENU)
    stops Stuck at stuck_limit instead of alternating until timeout."""
    monkeypatch.setitem(SCREEN_LINES, "MAIN_MENU",
                        ["FRANCHISE", "AUTHENTIC", "PERSONA ENGINE", "ONLINE LEAGUES"])
    moves = {
        ("MAIN_MENU", "space"): "PROGRESSION_WARNING",
        ("PROGRESSION_WARNING", "space"): lambda h: "MAIN_MENU" if h == "CANCEL" else "HUB_WEEKLY",
    }
    fake = FakeMadden("MAIN_MENU", moves=moves)
    pilot = make_pilot(tmp_path, fake)
    with pytest.raises(Stuck) as exc:
        pilot.goto("FRANCHISE_LIST", timeout=600)
    assert "oscillating" in str(exc.value)
    assert pilot.step == 13 and len(fake.keys) == 12, (
        f"expected oscillation stop on 5th MAIN_MENU visit (step 13, 12 keys), "
        f"got step={pilot.step}, keys={len(fake.keys)}"
    )
