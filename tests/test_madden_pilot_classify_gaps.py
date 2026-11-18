"""builder-42 (2026-11-17): the two measured classification gaps builder-39 left in M-1878.

Offline only. Every frame is a saved look copied from `data/pilot_runs/` into
`tests/fixtures/pilot_classify_gaps/` (the README there names each one); the `ROSTER`-row frame is
read from `tests/fixtures/pilot_playeredit/`, where builder-39 already saved it. No PC, no
database, no save.

**Gap 1 — a COACH CENTRAL page and one LEAGUE reading classified as `HUB_WEEKLY`.** The hub's
tab-row anchor (`*ROS*ER*`) is shared by every hub page and its `any` list takes any tab row's own
words, so two pages that are *not* the Weekly Hub matched it: the COACH CENTRAL page (9 saved
looks, `MY STAFF` / `STAFF PROGRESS` / `WEEKLY ABILITIES LOADOUT`) and the LEAGUE page on draft
week (2 looks, `NFL STANDINGS` / `LEAGUE TRANSACTIONS` / `LEAGUE HISTORY`). Both are named
`HUB_OTHER` by the catalog's own design — "the hub tabs that have no name of their own" — so the
fix tightens `HUB_WEEKLY`'s `none` list with those page words and gives `HUB_OTHER` the same words
plus an `also` reading for the weeks the `GAMEDAY` tab is replaced by `DRAFT`. It adds **no new
screen name**, because `jobs.HUBS` (the set a franchise load may land on) is not this batch's file
and `HUB_OTHER` is already in it: a load that lands on either page keeps working.

**Gap 2 — `ROSTER`'s selected label does not OCR.** The label cannot anchor a border read, so
builder-42 recorded the row as unreadable and the route as unmapped (M-1878) — superseded by
builder-44: the injury report can never show a healthy player (M-1892 FINDING A), so the row *is*
the route, and it is confirmed from the **selection rectangle between its two anchors**
(`row_anchors`: `ADJUST LINEUP` above, `CONTRACTS` below, measured 184-241 px on
`0013_HUB_ROSTER`). The decision is recorded in the catalog note and `MADDEN_PILOT.md`, and pinned
here: the label readers still stop, the geometry refuses a neighbour's border, and no other screen
gains an anchor. `tests/test_madden_pilot_rosterlist.py` proves the confirm itself.
"""
import glob
import json
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import jobs, step_advance
from tools.madden_pilot.navigate import Pilot, Stuck
from tools.madden_pilot.screens import (UNKNOWN, Frame, border_highlight, classify, load_catalog)

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_classify_gaps"
ROSTER_FIXTURES = Path(__file__).with_name("fixtures") / "pilot_playeredit"
CORPUS = Path(__file__).resolve().parents[1] / "data" / "pilot_runs"

# The two pages' own menu words: the COACH CENTRAL page's left rail + staff panel, and the LEAGUE
# page's menu. Each was measured on the saved looks (see the fixture table).
COACH_WORDS = ("MY STAFF", "STAFF PROGRESS", "WEEKLY ABILITIES LOADOUT", "STAFF ABILITIES",
               "TRAINER ABILITIES")
LEAGUE_WORDS = ("NFL STANDINGS", "LEAGUE TRANSACTIONS", "LEAGUE HISTORY")
PAGE_WORDS = COACH_WORDS + LEAGUE_WORDS

# The eleven saved looks the fix moves, and the page each belongs to. They are asserted to change
# class on the parent (they read HUB_WEEKLY there) and to be HUB_OTHER now.
MOVED = {
    "2026-11-10_130335_advance/steps/0013_HUB_WEEKLY.json": "COACH",
    "2026-11-10_drafttab3/steps/0002_HUB_WEEKLY.json": "COACH",
    "2026-11-17_playeredit_list/steps/0001_HUB_WEEKLY.json": "COACH",
    "2026-11-17_playeredit_ring/steps/0002_HUB_WEEKLY.json": "COACH",
    "2026-11-17_playeredit_tabs/steps/0005_HUB_WEEKLY.json": "COACH",
    "2026-11-17_playeredit_tabs/steps/0006_HUB_WEEKLY.json": "COACH",
    "2026-11-17_playeredit_tabs/steps/0021_HUB_WEEKLY.json": "COACH",
    "2026-11-17_playeredit_tabs/steps/0022_HUB_WEEKLY.json": "COACH",
    "2026-11-17_playeredit_teams/steps/0003_HUB_WEEKLY.json": "COACH",
    "2026-11-10_drafttab2/steps/0003_HUB_WEEKLY.json": "LEAGUE",
    "2026-11-10_drafttab3/steps/0001_HUB_WEEKLY.json": "LEAGUE",
}


def fixture_frame(name, root=FIXTURES):
    """A saved look as `screens.Frame`: its own words, lines, size and (when kept) its own PNG."""
    doc = json.loads((root / f"{name}.json").read_text())
    png = str(root / doc["png"]) if doc.get("png") else None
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
        self.frame, self.keys, self.presses, self.looks = frame, [], [], 0

    def call(self, cmd):
        if cmd[0] == "look":
            self.looks += 1
            return {"ok": True, "words": self.frame.words, "lines": self.frame.lines,
                    "size": self.frame.size}
        if cmd[0] == "key":
            name = cmd[cmd.index("--name") + 1]
            self.keys.append((name, float(cmd[cmd.index("--hold") + 1])))
            self.presses.append(name)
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


# ---------------------------------- gap 1: the COACH CENTRAL page is not the Weekly Hub
def test_the_coach_central_page_is_no_longer_the_weekly_hub():
    """`data/pilot_runs/2026-11-17_playeredit_list/steps/0001_HUB_WEEKLY.json`.

    A `GAMEDAY` tab row plus `MANAGE ROSTER` / `WEEKLY HUB` was enough for the hub's `any` list, so
    this whole page read `HUB_WEEKLY` on the parent even though the frame is `MY STAFF / ABILITIES
    / PLAYSHEETS / GOALS` and a coach-approval breakdown."""
    frame = fixture_frame("coach_central")
    assert frame.has("MY STAFF") and frame.has("STAFF PROGRESS")
    assert not frame.has("2026 WEEK") and not frame.has("VS")
    assert classify(frame, CAT) == "HUB_OTHER", "the coach page is a hub tab with no name of its own"
    assert classify(frame, CAT) != "HUB_WEEKLY"


def test_the_coach_central_page_on_draft_week_is_the_same_page():
    """`2026-11-10_drafttab3/steps/0002`: on draft week the `GAMEDAY` tab is `DRAFT`, so the page
    has no `GAMEDAY` word at all. It is still the same screen, which is what `also` is for."""
    frame = fixture_frame("coach_central_draft_week")
    assert frame.has("DRAFT") and not frame.has("GAMEDAY")
    assert frame.has("MY STAFF") and frame.has("STAFF PROGRESS")
    assert classify(frame, CAT) == "HUB_OTHER"


def test_the_coach_page_under_the_sim_overlay_is_still_the_coach_page():
    """`2026-11-10_130335_advance/steps/0013`: OCR splits `COACH APPROVAL` over four lines and
    glues `LIVEEVENT` / `A p p R OVA L`, so no heading anchor can be relied on — the page's rail
    word is what matches."""
    frame = fixture_frame("coach_central_sim_overlay")
    assert not frame.has("COACH APPROVAL")
    assert frame.has("MY STAFF")
    assert classify(frame, CAT) == "HUB_OTHER"


# ----------------------------------------------- gap 1: the LEAGUE page is not the Weekly Hub
def test_the_league_page_on_draft_week_is_no_longer_the_weekly_hub():
    """`2026-11-10_drafttab3/steps/0001`: the LEAGUE page (`NFL STANDINGS / SCHEDULE /
    STATS&AWARDS / LEAGUE TRANSACTIONS / LEAGUE HISTORY`) with `DRAFT` where `GAMEDAY` would be.
    The hub claimed it through `DRAFT` in its `any` list."""
    frame = fixture_frame("league_page_draft_week")
    assert frame.has("NFL STANDINGS") and frame.has("LEAGUE TRANSACTIONS")
    assert not frame.has("GAMEDAY") and frame.has("DRAFT")
    assert classify(frame, CAT) == "HUB_OTHER"
    assert classify(frame, CAT) != "HUB_WEEKLY"


def test_the_league_page_it_already_read_stays_where_it_was():
    """`2026-11-17_playeredit_ring/steps/0001`: the same page with its `GAMEDAY` tab readable was
    already `HUB_OTHER`. The fix must not move it (no churn on a working screen)."""
    frame = fixture_frame("league_page")
    assert frame.has("GAMEDAY") and frame.has("NFL STANDINGS")
    assert classify(frame, CAT) == "HUB_OTHER"


# ------------------------------------------------------------- gap 1: what must not move
def test_a_real_weekly_hub_is_still_the_weekly_hub():
    frame = fixture_frame("hub_weekly")
    assert frame.has("2026 WEEK") and frame.has("PRACTICE")
    assert classify(frame, CAT) == "HUB_WEEKLY"


def test_the_hub_refuses_both_pages_by_name():
    """The fix is the `none` list: a page word on the frame is enough to say it is not the hub."""
    none = CAT["screens"]["HUB_WEEKLY"]["none"]
    for word in PAGE_WORDS:
        assert word in none, word
    any_words = CAT["screens"]["HUB_OTHER"]["any"]
    for word in PAGE_WORDS:
        assert word in any_words, word


def test_a_hub_shaped_frame_carrying_a_page_word_is_not_the_weekly_hub():
    """The shape without any saved look: the tab row, a week header, and a coach-page rail word.

    Red on the parent: every word here is one the parent hub accepted, so it read `HUB_WEEKLY`."""
    frame = words_frame(["GAMEDAY", "MANAGE ROSTER", "COACH CENTRAL", "LEAGUE", "OPTIONS",
                         "2026 WEEK 3", "VS BEARS", "MY STAFF", "STAFF PROGRESS"])
    assert classify(frame, CAT) != "HUB_WEEKLY"
    same = words_frame(["GAMEDAY", "MANAGE ROSTER", "LEAGUE", "OPTIONS", "2026 WEEK 3",
                        "VS BEARS", "NFL STANDINGS"])
    assert classify(same, CAT) != "HUB_WEEKLY"


def test_a_page_word_only_says_which_page_it_is():
    """The words are each page's own menu, so neither page's frame carries the other's: a word
    that drifted onto both would over-claim."""
    coach = fixture_frame("coach_central")
    league = fixture_frame("league_page_draft_week")
    assert all(coach.has(w) is False for w in LEAGUE_WORDS)
    assert all(league.has(w) is False for w in COACH_WORDS)


def test_both_pages_stay_hubs_a_franchise_load_may_land_on():
    """`HUB_OTHER` is already in the load path's set and the step engine's, which is why the fix
    adds no screen name: a load that lands on either page is still a hub, not a 21-look stop."""
    assert "HUB_OTHER" in jobs.HUBS
    assert "HUB_OTHER" in step_advance.HUB_SCREENS


def test_the_page_a_load_lands_on_can_still_reach_the_hub():
    """A hub tab is left with Z (the measured ring), and nothing on it is confirmable.

    Both edges are the same one press: Z toward GAMEDAY, and — since builder-44 — Z one page left
    onto MANAGE ROSTER (`HUB_ROSTER`), which the ring reaches from COACH CENTRAL. Which page the
    load landed on is re-planned after the press, never assumed."""
    spec = CAT["screens"]["HUB_OTHER"]
    assert spec["confirm_ok"] == []
    steps = [step for edge in spec["exits"].values() for step in edge]
    assert steps == [["tab_prev", 1], ["tab_prev", 1]], steps
    assert set(spec["exits"]) == {"HUB_GAMEDAY", "HUB_ROSTER"}


@pytest.mark.parametrize("fixture", ["coach_central", "coach_central_draft_week",
                                     "league_page_draft_week", "league_page"])
def test_no_page_the_fix_touches_can_press_space(tmp_path, fixture):
    """Hop cost only: `confirm_ok` is empty, so no policy and no route can press here."""
    pilot, driver = _pilot(tmp_path, fixture_frame(fixture))
    screen = pilot.look()[1]
    assert screen == "HUB_OTHER"
    assert pilot.confirm_ok(screen) == []
    assert driver.keys == []


def test_the_page_can_reach_the_weekly_hub_in_two_presses(tmp_path):
    """The gap's real cost: the hub used to think it was already on the Weekly Hub and did nothing.
    Now the page is one Z from GAMEDAY and GAMEDAY is one C from the Weekly Hub."""
    pilot, _ = _pilot(tmp_path, fixture_frame("coach_central"))
    assert pilot.plan("HUB_OTHER", "HUB_WEEKLY") == [
        ("HUB_OTHER", "HUB_GAMEDAY", [["tab_prev", 1]]),
        ("HUB_GAMEDAY", "HUB_WEEKLY", [["tab_next", 1]])]
    assert pilot.plan("HUB_OTHER", "HUB_GAMEDAY") == [
        ("HUB_OTHER", "HUB_GAMEDAY", [["tab_prev", 1]])]


# --------------------------------------- gap 2: the ROSTER row, decided and pinned
def test_the_roster_decision_is_recorded_where_a_route_writer_reads_it():
    """The decision (builder-44, 2026-11-17): the row's LABEL cannot be read, so its selection is
    read from the rectangle between its two anchors, and that is what opens `ROSTER_LIST`.

    builder-42's "the route does not need it" (M-1878) is superseded: the injury report can never
    show a healthy player (M-1892 FINDING A), so the row is the route. Red on the parent: the note
    said the row could not be confirmed at all."""
    note = CAT["screens"]["HUB_ROSTER"]["note"]
    assert "not by its label" in note
    assert "row_anchors" in note and "ROSTER_LIST" in note
    assert "0013_HUB_ROSTER" in note, "the measured frame is named"
    assert "52-px" in note, "the row's geometry is recorded for whoever needs it"
    assert "184-241" in note, "the measured selection rectangle is recorded"


def test_only_the_roster_row_is_confirmable_by_geometry():
    """One screen, one row, and no other: the anchors are on HUB_ROSTER's own ROSTER."""
    for name, spec in CAT["screens"].items():
        anchors = spec.get("row_anchors") or {}
        if name != "HUB_ROSTER":
            assert anchors == {}, (name, anchors)
            assert "ROSTER" not in (spec.get("confirm_ok") or []), name
    assert CAT["screens"]["HUB_ROSTER"]["row_anchors"] == {
        "ROSTER": ["ADJUST LINEUP", "CONTRACTS"]}
    assert CAT["screens"]["HUB_ROSTER"]["confirm_ok"] == ["INJURY REPORT", "ROSTER"]
    # The row is read by geometry, so it may only be walked to or highlighted on the one screen
    # whose `row_anchors` maps it: `Pilot.highlight` refuses a row it cannot prove selected, and
    # the geometry is that proof (audit A2 F1). Nowhere else may a step name it at all.
    for name, spec in CAT["screens"].items():
        assert "ROSTER" not in (spec.get("aliases") or {}), name
        for edge in (spec.get("exits") or {}).values():
            for step in edge:
                if step[0] in ("walk", "highlight") and str(step[1]).upper() == "ROSTER":
                    assert name == "HUB_ROSTER", (name, step)
                    assert (spec.get("row_anchors") or {}).get("ROSTER"), (name, step)


def test_the_selected_roster_frame_carries_its_neighbours_and_no_label():
    """`2026-11-17_playeredit_list/steps/0013`: on the one look where ROSTER is the selection, the
    rail reads `ADJUST LINEUP` (y=139) and `CONTRACTS` (y=265) and **nothing** in the 52-px row
    between them. That gap is what the geometry reads (via `row_anchors`); the label reader still
    cannot, and is still allowed to say so."""
    frame = fixture_frame("hub_roster_roster_row", ROSTER_FIXTURES)
    assert frame.has("ADJUST LINEUP") and frame.has("CONTRACTS")
    assert not frame.has("ROSTER")
    assert border_highlight(frame, ["ROSTER"]) is None
    assert border_highlight(frame, CAT["screens"]["HUB_ROSTER"]["options"]) is None

    def top(label):
        return min(w["box"][1] for w in frame.words if w["text"] == label)

    assert top("CONTRACTS") - top("ADJUST") == 126      # two rows: the selection sits between them


def test_a_failed_roster_read_is_a_stop_and_never_a_press(tmp_path):
    """`walk_to` sends only the nav key, and stops instead of confirming a row it could not read."""
    pilot, driver = _pilot(tmp_path, fixture_frame("hub_roster", ROSTER_FIXTURES))
    pilot.look()
    with pytest.raises(Stuck):
        pilot.walk_to("ROSTER", limit=3)
    assert driver.presses and set(driver.presses) == {"down"}, driver.keys


# ------------------------------------------- the corpus replay (skipped without the runs)
@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_every_page_frame_in_the_corpus_is_one_of_the_two_pages():
    """Replay every saved look: a page-word frame belongs to the coach or the league page, never
    to the Weekly Hub.

    At the measurement (9,081 looks, 2026-11-17) exactly **11** frames moved — the 11 named in
    `MOVED`. The corpus keeps growing under live sessions (tier-t-capture's ring walks land on both
    pages), and every frame they add is the same two pages; the assertion is therefore the
    property, not a count: each named frame is its page and `HUB_OTHER`, every other page-word
    frame is `HUB_OTHER` too, and none is UNKNOWN."""
    seen = {}
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*.json"))):
        rel = path.split("/pilot_runs/")[1]
        doc = json.loads(Path(path).read_text())
        frame = Frame(None, doc.get("words") or [], doc.get("lines") or [], doc.get("size"))
        if not any(frame.has(word) for word in PAGE_WORDS):
            continue
        side = "COACH" if any(frame.has(w) for w in COACH_WORDS) else "LEAGUE"
        seen[rel] = (side, classify(frame, CAT))
    assert len(seen) >= 21, sorted(seen)
    assert set(MOVED) <= set(seen), sorted(set(MOVED) - set(seen))
    for rel, side in MOVED.items():
        assert seen[rel] == (side, "HUB_OTHER"), (rel, seen[rel])
    wrong = {rel: got for rel, got in seen.items() if got[1] != "HUB_OTHER"}
    assert wrong == {}, wrong


@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
@pytest.mark.parametrize("rel", sorted(MOVED))
def test_each_moved_frame_is_the_page_it_belongs_to(rel):
    """The eleven frames one by one: each is its own page's `HUB_OTHER`, and none is UNKNOWN."""
    doc = json.loads((CORPUS / rel).read_text())
    frame = Frame(None, doc.get("words") or [], doc.get("lines") or [], doc.get("size"))
    side = MOVED[rel]
    words = COACH_WORDS if side == "COACH" else LEAGUE_WORDS
    assert any(frame.has(word) for word in words), rel
    assert classify(frame, CAT) == "HUB_OTHER"
    assert classify(frame, CAT) != UNKNOWN


@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_every_weekly_hub_frame_in_the_corpus_is_still_a_hub():
    """The other direction: a frame the catalog calls `HUB_WEEKLY` carries no page word, so the
    `none` list never takes a real Weekly Hub look."""
    bad = []
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*.json"))):
        doc = json.loads(Path(path).read_text())
        frame = Frame(None, doc.get("words") or [], doc.get("lines") or [], doc.get("size"))
        if classify(frame, CAT) == "HUB_WEEKLY" and any(frame.has(w) for w in PAGE_WORDS):
            bad.append(path)
    assert bad == []
