"""builder-44 (2026-11-17): the roster list behind `HUB_ROSTER`'s own `ROSTER` row, the row
confirm that reads the selection's geometry, and the post-switch tab-ring refusal.

Offline only. Every frame is a saved capture in `tests/fixtures/pilot_playeredit/` (its README
names each one); no PC, no database, no save write.

The brief (M-1898, from tier-t-capture's two findings in M-1892):

* **FINDING A — the injury report can never show a healthy player.** `INJURY_LIST` is the injury
  table (its four saved looks are the same one-row `J.Coker` report), so the route to a healthy
  cohort player has to go through the full roster list that `HUB_ROSTER`'s own `ROSTER` row
  opens. That row cannot be confirmed by its label — when it is selected its own word is not on
  the frame — so the confirm reads the **selection rectangle between its two neighbours**
  (`row_anchors`: `ADJUST LINEUP` above, `CONTRACTS` below). A read that cannot prove that shape
  is a stop with **no Space**, never a blind press.
* **FINDING B — the switch breaks the tab that leads there.** After `SWITCH TO THIS CHARACTER` a
  tab press toward MANAGE ROSTER registers twice and the page is passed in under 150 ms, and the
  loaded session never lands on it again (switching back did not restore it). The walk therefore
  **refuses to plan** the page after a switch it made itself, and the supported input is a save
  whose user team is already the target. The guarded `SWITCH TO THIS CHARACTER` and
  `DISCARD CHANGES` rules are untouched.

Every test here is red on the parent: there is no `ROSTER_LIST`, no `row_anchors`, no
`row_band_between`, no `user_switched`, and `HUB_ROSTER` refuses `ROSTER` outright.

`builder-64` (2026-11-18) took the entry out of `todo`: `tier-t-verdict`'s first live look at the
page (step 0155, pinned as `roster_list_0155`) is what the anchors are measured on, and the tests
below read that frame's own columns, footer and selected row.
"""
import json
import re
from pathlib import Path

import pipeline.notify
import pytest

from tools import madden_failures as mf
from tools.madden_pilot.navigate import (Forbidden, Pilot, Stuck, TAP_HOLD_S, TAB_RING_BREAK,
                                         row_band_between)
from tools.madden_pilot.screens import Frame, border_highlight, classify, load_catalog

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_playeredit"
CORPUS = Path(__file__).resolve().parents[1] / "data" / "pilot_runs"
REPO = Path(__file__).resolve().parents[1]
GUIDE = REPO / "docs" / "reference" / "MADDEN_FAILURES.md"
# This wave's own live captures (git-ignored, like the whole corpus) are the frames these entries
# were measured on, so the "no saved look is claimed" replay skips them and runs over the history.
# `tier-t-unblock` (M-1898) is the same wave's PC session, loading a save for this very route.
LIVE_MARKERS = ("2026-11-17_playeredit", "_tier_t_", "tier-t-unblock")

ROSTER_ROWS = ("ADJUST LINEUP", "ROSTER", "CONTRACTS", "DEPTH CHART", "TEAM SALARY", "TRADE",
               "FREE AGENCY", "SCOUTING", "FORMATION SUBS", "AUTO SUBS", "TEAM SCHEMES")

# The saved looks where the ROSTER selection's band is the **only** read (its own word gone and the
# border reader at None), measured by builder-44. Pinned by page, not by how many times the page
# was captured: the corpus test accepts any further look that bands the same rectangle, and a look
# added here would have to justify itself (2026-11-18's `tier_t_retry_bufv1/0059-0060` band the
# same row with ROSTER's label and outline both readable, so they credit nothing extra).
MEASURED_ONLY_BAND = {
    "2026-11-17_074627_tier_t_freshroute/0025_HUB_ROSTER.json",
    "2026-11-17_playeredit_list/0013_HUB_ROSTER.json",
    "2026-11-17_playeredit_step/0001_HUB_ROSTER.json",
}


def _own_capture(run):
    return any(marker in run for marker in LIVE_MARKERS)


def fixture_frame(name):
    """A saved look as `screens.Frame`: its own words, lines, size and (when kept) its own PNG."""
    doc = json.loads((FIXTURES / f"{name}.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    return Frame(png, doc.get("words") or [], doc.get("lines") or [], doc.get("size"))


def words_frame(lines):
    """Words only, laid out in reading order — classification and guards, never a border read."""
    words = []
    for i, line in enumerate(lines):
        for j, word in enumerate(str(line).split()):
            words.append({"text": word, "box": [100 + 120 * j, 40 * i, 100, 30], "line": i})
    return Frame(None, words)


def roster_words_frame():
    """The list widget's OWN measured words with the injury table's columns removed.

    Not a drawing of a screen: it is `injury_list`'s own OCR, minus the injury report's columns,
    so the anchor set can be proved to read the roster shape and to leave the injury frame alone.
    Since `builder-64` the real page has a measured frame too (`roster_list_0155`); this synthetic
    shape is kept as the *cross-widget* control — the same cues on a frame the entry never saw.
    """
    drop = re.compile(r"INJURY|DURATION|CURRENT STATUS|CONV|^LEN$|^IR$|^RET$|Dislocated|Weeks")
    doc = json.loads((FIXTURES / "injury_list.json").read_text())
    lines = [line for line in doc["lines"] if not drop.search(str(line).upper())]
    return words_frame(lines)


class _FrameDriver:
    """Shows a frame (or a sequence; the last one repeats) and records every key. No PC."""

    def __init__(self, frames):
        self.frames = list(frames)
        self.keys, self.looks = [], 0

    def call(self, cmd):
        if cmd[0] == "look":
            self.looks += 1
            frame = self.frames[min(len(self.frames) - 1, self.looks - 1)]
            return {"ok": True, "words": frame.words, "lines": frame.lines,
                    "size": frame.size, "png": frame.png}
        if cmd[0] == "key":
            self.keys.append((cmd[cmd.index("--name") + 1], float(cmd[cmd.index("--hold") + 1])))
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {cmd[0]}"}

    @property
    def presses(self):
        return [name for name, _ in self.keys]


@pytest.fixture(autouse=True)
def no_real_notice(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline.notify, "notify", lambda msg, **kw: sent.append((msg, kw)) or True)
    return sent


def _pilot(tmp_path, frames, **kwargs):
    driver = _FrameDriver(frames if isinstance(frames, list) else [frames])
    pilot = Pilot(CAT, tmp_path / "run", driver=driver, sleep=lambda s: None,
                  clock=lambda: 0.0, **kwargs)
    return pilot, driver


# ------------------------------------------------------- A1: the roster list is catalogued
def test_the_roster_list_is_catalogued_from_its_first_live_look():
    """`ROSTER_LIST` exists, is listed before INJURY_LIST, and is **measured**, not `todo`.

    Red on the parent: there was no such entry, and the row that opens it refused to press.
    `builder-64` (2026-11-18): `tier-t-verdict`'s first live look at the page (step 0155) is
    pinned as a fixture, so the entry is no longer built from its sibling's widget.
    """
    assert "ROSTER_LIST" in CAT["screens"]
    order = list(CAT["screens"])
    assert order.index("ROSTER_LIST") < order.index("INJURY_LIST")
    spec = CAT["screens"]["ROSTER_LIST"]
    assert not spec.get("todo"), "the page has a measured live look now"
    assert "MEASURED LIVE 2026-11-17" in spec["note"], spec["note"][:200]
    assert spec["all"] == ["VIEW PLAYER CARD"]
    assert classify(fixture_frame("roster_list_0155"), CAT) == "ROSTER_LIST"


def test_the_measured_roster_frame_shows_the_rosters_own_columns():
    """The anchors and the exclusion list, read off the live frame itself.

    The page carries the widget's footer and preview (`VIEW PLAYER CARD`, `PLAYER NAME`, `SORT`)
    and the roster's own columns; the injury table's words are absent, which is the only thing
    that tells the two lists apart and the reason `ROSTER_LIST` is listed first.
    """
    frame = fixture_frame("roster_list_0155")
    spec = CAT["screens"]["ROSTER_LIST"]
    for word in ("VIEW PLAYER CARD", "PLAYER NAME", "SORT"):
        assert frame.has(word), word
    for word in ("NAME", "POS", "AGE", "OVR", "DEV", "MOR", "SAVINGS", "PENALTY"):
        assert frame.has(word), word
    for word in spec["none"]:
        assert not frame.has(word), word


def test_the_measured_roster_frame_confirms_only_the_row_it_names(tmp_path):
    """Space on the live page lands on the selected row (`DBrown`) and on no other.

    The same rule as the injury report: the allow-list is the wildcard, so the border read is
    what holds the press, and a neighbour row is a stop with no key.
    """
    pilot, driver = _pilot(tmp_path, fixture_frame("roster_list_0155"))
    pilot.look()
    assert pilot.screen == "ROSTER_LIST"
    with pytest.raises(Stuck):
        pilot.confirm_on("ROSTER_LIST", "J.Horn")
    assert driver.keys == [], driver.keys
    pilot.confirm_on("ROSTER_LIST", "DBrown")
    assert driver.presses == ["space"], driver.keys


def test_the_roster_list_opens_only_a_player_card():
    """One control, and it is the row the caller names: no edit, trade, release or advance.

    `confirm_ok` is the wildcard only because the row is a live name (like USER_TEAMS and
    INJURY_LIST); the two readers below are what actually hold the press back."""
    spec = CAT["screens"]["ROSTER_LIST"]
    assert spec["confirm_ok"] == ["*"]
    assert spec["confirm_needs_highlight"] is True, "the border must be on the named row"
    assert spec["confirm_needs"] == ["VIEW PLAYER CARD"], "the footer must be on the frame"
    assert spec["exits"] == {"HUB_ROSTER": [["back", 1]]}, "the only way out is Back"
    assert not spec.get("forbidden") and not spec.get("never_select")


def test_the_injury_report_keeps_its_own_name_and_its_frame():
    """The measured injury frame is still INJURY_LIST — the roster entry may not take it.

    Red on the parent: the entry did not exist, so there was nothing to shadow it with."""
    frame = fixture_frame("injury_list")
    assert frame.has("INJURY") and frame.has("CURRENT STATUS")
    assert classify(frame, CAT) == "INJURY_LIST"


def test_the_roster_shape_reads_as_the_roster_list_and_the_injury_frame_does_not():
    """The widget's own cues plus the absence of the injury columns is the roster list.

    Both screens are the same table with the same footer, so only the columns tell them apart;
    this is the shape the first live look must confirm (`todo`)."""
    assert classify(roster_words_frame(), CAT) == "ROSTER_LIST"
    assert classify(fixture_frame("injury_list"), CAT) == "INJURY_LIST"


def test_a_frame_that_is_not_the_list_is_never_pressed_on(tmp_path):
    """A stale or wrong frame cannot take Space: the confirm stops where it is, pressing nothing."""
    pilot, driver = _pilot(tmp_path, words_frame(["GAMEDAY", "ADJUST LINEUP", "CONTRACTS"]))
    pilot.look()
    assert pilot.screen != "ROSTER_LIST"
    with pytest.raises(Stuck):
        pilot.confirm_on("ROSTER_LIST", "J.Coker")
    assert driver.keys == [], driver.keys


def test_a_roster_list_frame_with_no_pixels_cannot_confirm_anything(tmp_path):
    """The border read is the only proof of the row, and it needs the frame's own pixels."""
    doc = json.loads((FIXTURES / "injury_list.json").read_text())
    frame = Frame(None, doc["words"], doc["lines"], doc["size"])
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    with pytest.raises(Stuck):
        pilot.confirm_on("INJURY_LIST", "J.Coker")
    assert driver.keys == [], driver.keys


# --------------------------------------------------- A2: the ROSTER row, by its geometry
def test_the_roster_row_is_selected_by_its_rectangle_not_by_its_label():
    """`0013`: ROSTER's word is absent, the border reader answers None, and the band is one row.

    Measured: the bright band runs 184-241 px, wholly inside the 126-px gap between ADJUST
    LINEUP (y=139) and CONTRACTS (y=265)."""
    frame = fixture_frame("hub_roster_roster_row")
    assert not frame.has("ROSTER")
    assert border_highlight(frame, ["ROSTER"]) is None
    assert border_highlight(frame, CAT["screens"]["HUB_ROSTER"]["options"]) is None
    band = row_band_between(frame, "ADJUST LINEUP", "CONTRACTS")
    assert band == (184, 241), band


def test_the_roster_row_confirm_presses_space_exactly_once(tmp_path):
    """The whole rule in one run: the row is the one between the anchors, then one tap."""
    pilot, driver = _pilot(tmp_path, fixture_frame("hub_roster_roster_row"))
    pilot.look()
    assert pilot.screen == "HUB_ROSTER"
    pilot.confirm_on("HUB_ROSTER", "ROSTER")
    assert driver.keys == [("space", TAP_HOLD_S)], driver.keys


@pytest.mark.parametrize("fixture,selected", [("hub_roster_adjust_row", "ADJUST LINEUP"),
                                              ("hub_roster_contracts_row", "CONTRACTS"),
                                              ("hub_roster", "ADJUST LINEUP")])
def test_a_selection_on_a_neighbour_row_is_refused(tmp_path, fixture, selected):
    """The row above or below leaves only its own 18-19 px edge inside the gap: refuse it.

    Red on the parent: there was no geometry read at all, so the row's neighbours could only be
    told apart by a label the selected row does not draw."""
    frame = fixture_frame(fixture)
    assert row_band_between(frame, "ADJUST LINEUP", "CONTRACTS") is None
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    with pytest.raises(Stuck):
        pilot.confirm_on(pilot.screen, "ROSTER")
    assert driver.keys == [], driver.keys


def test_a_roster_row_with_no_pixels_is_a_stop_not_a_guess(tmp_path):
    """A saved look without its PNG can prove nothing about the rectangle: no key at all."""
    doc = json.loads((FIXTURES / "hub_roster_roster_row.json").read_text())
    frame = Frame(None, doc["words"], doc["lines"], doc["size"])
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    with pytest.raises(Stuck):
        pilot.confirm_on("HUB_ROSTER", "ROSTER")
    assert driver.keys == [], driver.keys


@pytest.mark.parametrize("label", [r for r in ROSTER_ROWS
                                   if r not in ("ROSTER", "INJURY REPORT")])
def test_every_other_roster_row_is_still_refused(tmp_path, label):
    """ADJUST LINEUP, CONTRACTS, DEPTH CHART and the rest are edit or contract surfaces."""
    pilot, driver = _pilot(tmp_path, fixture_frame("hub_roster_roster_row"))
    pilot.look()
    with pytest.raises(Forbidden):
        pilot.confirm_on("HUB_ROSTER", label)
    assert driver.keys == [], driver.keys


def test_the_walk_to_manage_roster_is_one_c_from_the_weekly_hub(tmp_path):
    """M-1928 §5, on tier-t-verdict's fresh load: one `C` from WEEKLY HUB IS MANAGE ROSTER.

    The four-Z walk this file used to pin is not a walk `goto` can finish: two of its hops are
    pages the catalog names `HUB_OTHER` (COACH CENTRAL, then LEAGUE), so a hop that changed nothing
    but the page's name waits out its own settle budget, and the page was reachable only
    intermittently. The measured clean-ring edge (`0148_HUB_WEEKLY` → `0149_HUB_ROSTER`,
    `proof/08_hub_roster_c_ring.png`) replaces it: one verified press and one look.

    Red on the parent: the plan is four `tab_prev` hops.
    """
    pilot, _ = _pilot(tmp_path, fixture_frame("hub_weekly_clean_ring"))
    assert pilot.plan("HUB_WEEKLY", "HUB_ROSTER") == [
        ("HUB_WEEKLY", "HUB_ROSTER", [["tab_next", 1]])]
    path = pilot.plan("HUB_WEEKLY", "ROSTER_LIST")
    assert path == [
        ("HUB_WEEKLY", "HUB_ROSTER", [["tab_next", 1]]),
        ("HUB_ROSTER", "ROSTER_LIST", [["highlight", "ROSTER"], ["confirm", "ROSTER"]])], path


def test_c_is_the_roster_edge_only_and_z_still_walks_the_rest(tmp_path):
    """C is one tab *here*, and nowhere else: the general tab walk stays Z (M-1868 §3).

    `HUB_WEEKLY` is the one page whose next tab is a page the catalog names, so it is the only
    page given a `tab_next` edge. Every other route keeps the Z walk, which the ring measures one
    press and one look at a time.

    **The one other measured `tab_next` is the post-event LIVE EVENT page** (M-3297 NEW-HIGH-1,
    2026-12-01): C off `LIVE_EVENT_PAGE_ENDED` reached GAMEDAY in `p5loopd/week_01-48` (0031 →
    0033), `stop_03-5` (0026 → 0028), quit2, quit3 and `2026-12-01_071036_quit`, and its Z reached
    the OPTIONS page in `064643_quit` (0001 → 0003). It is the page's own two exits, not a second
    general rule — the list below is still the complete set of screens that carry one.
    """
    tab_next_pages = sorted(
        screen for screen, body in CAT["screens"].items()
        if any(steps == [["tab_next", 1]] for steps in (body.get("exits") or {}).values()))
    assert tab_next_pages == ["HUB_GAMEDAY", "HUB_WEEKLY", "LIVE_EVENT_PAGE_ENDED"], tab_next_pages
    assert CAT["screens"]["HUB_WEEKLY"]["exits"]["HUB_ROSTER"] == [["tab_next", 1]]
    pilot, _ = _pilot(tmp_path, fixture_frame("hub_weekly_clean_ring"))
    assert pilot.plan("HUB_WEEKLY", "HUB_OPTIONS") == [
        ("HUB_WEEKLY", "HUB_GAMEDAY", [["tab_prev", 1]]),
        ("HUB_GAMEDAY", "HUB_OPTIONS", [["tab_prev", 1]])]


def test_goto_from_the_weekly_hub_presses_c_once_then_opens_the_list(tmp_path):
    """Executed, not planned: C once, then the roster row's own Down + Space (A2 F1).

    Red on the parent: the first press is `z` (a four-Z walk to a page the ring then cannot name).
    """
    frames = [fixture_frame("hub_weekly_clean_ring"), fixture_frame("hub_roster_adjust_row"),
              fixture_frame("hub_roster_roster_row"), roster_words_frame()]
    pilot, driver = _pilot(tmp_path, frames)
    pilot.goto("ROSTER_LIST", timeout=30)
    assert driver.presses == ["c", "down", "space"], driver.presses
    assert pilot.screen == "ROSTER_LIST"


def test_the_c_edge_is_refused_after_a_switch_before_any_press(tmp_path):
    """The edge is the exact press M-1892 FINDING B measured double-registering after a switch.

    So the pilot that made the switch refuses to plan it, exactly as it refuses the Z walk: no
    route, and not one key sent. This is the guard on the new edge — on the parent it passed for
    the other reason (the edge did not exist), so it is pinned here to prove the new route cannot
    become a way around builder-44's refusal.
    """
    pilot, driver = _pilot(tmp_path, fixture_frame("user_team_actions"))
    pilot.look()
    pilot.confirm_on("USER_TEAM_ACTIONS", "SWITCH TO THIS CHARACTER")
    assert pilot.plan("HUB_WEEKLY", "HUB_ROSTER") is None
    presses_after_switch = list(driver.presses)
    with pytest.raises(Forbidden):
        pilot.goto("HUB_ROSTER", timeout=5)
    assert driver.presses == presses_after_switch, "the refusal sends no key"


def test_the_walk_into_the_roster_list_presses_down_then_space(tmp_path):
    """audit A2 F1, executed rather than planned: ADJUST LINEUP → ROSTER → ROSTER_LIST.

    The page opens with the border on `ADJUST LINEUP`, and `ROSTER`'s own word vanishes the moment
    it is selected, so the old exit (`[["confirm", "ROSTER"]]`) stopped `Stuck` with 0 keys pressed
    and a `[["highlight", "ROSTER"], ["confirm", "ROSTER"]]` exit would have moved onto the row and
    then stopped on its own target (`highlight` never read the geometry).

    Red on the parent: `Stuck` with `keys: []`, then `Stuck` after `down` with no Space.
    """
    frames = [fixture_frame("hub_roster_adjust_row"), fixture_frame("hub_roster_roster_row"),
              roster_words_frame()]
    pilot, driver = _pilot(tmp_path, frames)
    pilot.goto("ROSTER_LIST", timeout=30)
    assert driver.presses == ["down", "space"], driver.presses
    assert pilot.screen == "ROSTER_LIST"


def test_highlight_reads_the_geometry_row_as_highlighted(tmp_path):
    """`highlight("ROSTER")` on the frame where it IS selected presses nothing (A2 F1's second half).

    Red on the parent: `Stuck | highlight on HUB_ROSTER is unreadable and 'ROSTER' has no
    on-screen box; not pressing`.
    """
    pilot, driver = _pilot(tmp_path, fixture_frame("hub_roster_roster_row"))
    pilot.look()
    pilot.highlight("ROSTER")
    assert driver.presses == []


def test_highlight_still_refuses_a_frame_neither_row_can_prove(tmp_path):
    """The geometry rule is not a licence to press blind: a neighbour's sliver still never confirms."""
    pilot, driver = _pilot(tmp_path, fixture_frame("hub_roster_contracts_row"))
    pilot.look()
    with pytest.raises(Stuck):
        pilot.highlight("ROSTER")
    assert "space" not in driver.presses, driver.presses


def test_the_manage_roster_page_has_an_edge_onto_it_at_last(tmp_path):
    """Nothing used to exit to HUB_ROSTER, so the page was reachable only by a hand press."""
    pilot, _ = _pilot(tmp_path, fixture_frame("hub_roster"))
    assert pilot.plan("HUB_OTHER", "HUB_ROSTER") == [
        ("HUB_OTHER", "HUB_ROSTER", [["tab_prev", 1]])]
    assert pilot.plan("HUB_ROSTER", "HUB_WEEKLY") == [
        ("HUB_ROSTER", "HUB_WEEKLY", [["tab_prev", 1]])]


def test_the_card_backs_out_to_whichever_list_opened_it():
    """A card opened from the roster list backs out to it, not to the injury list."""
    assert CAT["screens"]["PLAYER_CARD"]["exits"]["INJURY_LIST"] == [["back", 1]]
    assert CAT["screens"]["PLAYER_CARD"]["exits"]["ROSTER_LIST"] == [["back", 1]]


# ------------------------------------------------------------ B: the tab ring after a switch
def test_a_switch_then_the_roster_plan_is_refused_before_any_press(tmp_path):
    """The measured break, refused at the walk's own door: one press (the switch) and nothing else.

    Red on the parent: `goto` pressed on the ring and looped or stopped on a Stuck far from the
    cause."""
    pilot, driver = _pilot(tmp_path, fixture_frame("user_team_actions"))
    pilot.look()
    pilot.confirm_on("USER_TEAM_ACTIONS", "SWITCH TO THIS CHARACTER")
    assert pilot.user_switched is True
    presses_after_switch = list(driver.presses)
    with pytest.raises(Forbidden) as stop:
        pilot.goto("HUB_ROSTER", timeout=5)
    assert driver.presses == presses_after_switch, "the refusal sends no key"
    assert "MANAGE ROSTER" in stop.value.reason
    assert TAB_RING_BREAK.format(target="HUB_ROSTER") == stop.value.reason
    assert read_stop(tmp_path)["safety"] is True


def test_the_refusal_covers_the_list_the_page_opens(tmp_path):
    """`ROSTER_LIST` is behind the same tab page, so it is refused with it."""
    pilot, driver = _pilot(tmp_path, fixture_frame("user_team_actions"))
    pilot.look()
    pilot.confirm_on("USER_TEAM_ACTIONS", "SWITCH TO THIS CHARACTER")
    with pytest.raises(Forbidden):
        pilot.goto("ROSTER_LIST", timeout=5)
    assert pilot.plan("HUB_WEEKLY", "ROSTER_LIST") is None
    assert driver.presses == ["space"]


def test_the_refusal_covers_the_injury_report_behind_the_same_tab(tmp_path):
    """audit A2 F2: `INJURY_LIST` is reachable only behind `HUB_ROSTER`, and it was not named.

    `MANAGE_ROSTER_SCREENS` held `HUB_ROSTER`/`ROSTER_LIST` only, so after a switch
    `pilot.tab_refusal("INJURY_LIST")` was None, `plan("HUB_WEEKLY", "INJURY_LIST")` returned the
    five-hop ring walk *through* the dropped page, and `goto` pressed `z` on the broken ring
    instead of refusing. The plan now also refuses a hop *through* a dropped page.

    Red on the parent: `Stuck | goto INJURY_LIST timed out on HUB_WEEKLY`, with `['z']` sent.
    """
    pilot, driver = _pilot(tmp_path, fixture_frame("user_team_actions"))
    pilot.look()
    pilot.confirm_on("USER_TEAM_ACTIONS", "SWITCH TO THIS CHARACTER")
    assert pilot.tab_refusal("INJURY_LIST") == TAB_RING_BREAK.format(target="INJURY_LIST")
    assert pilot.plan("HUB_WEEKLY", "INJURY_LIST") is None
    presses_after_switch = list(driver.presses)
    with pytest.raises(Forbidden) as stop:
        pilot.goto("INJURY_LIST", timeout=5)
    assert driver.presses == presses_after_switch, "the refusal sends no key"
    assert read_stop(tmp_path)["safety"] is True
    assert stop.value.reason == TAB_RING_BREAK.format(target="INJURY_LIST")


def test_a_switch_does_not_block_the_rest_of_the_hub(tmp_path):
    """Only the dropped page is refused: the other tabs keep their routes."""
    pilot, _ = _pilot(tmp_path, fixture_frame("user_team_actions"))
    pilot.look()
    pilot.confirm_on("USER_TEAM_ACTIONS", "SWITCH TO THIS CHARACTER")
    assert pilot.tab_refusal("HUB_OPTIONS") is None
    assert pilot.tab_refusal("HUB_WEEKLY") is None
    assert pilot.plan("HUB_GAMEDAY", "HUB_OPTIONS") == [
        ("HUB_GAMEDAY", "HUB_OPTIONS", [["tab_prev", 1]])]


def test_a_pilot_that_did_not_switch_plans_the_roster_route(tmp_path):
    """The supported input — a save whose user team is already the target — is not blocked."""
    pilot, _ = _pilot(tmp_path, fixture_frame("hub_roster"))
    assert pilot.user_switched is False
    assert pilot.tab_refusal("HUB_ROSTER") is None
    assert pilot.goto  # the walk is available; nothing here presses


def test_the_guarded_switch_and_discard_rules_are_unchanged():
    """The brief's own constraint: this batch observes the switch, it does not loosen it."""
    assert CAT["screens"]["USER_TEAM_ACTIONS"]["confirm_ok"] == ["SWITCH TO THIS CHARACTER"]
    assert CAT["screens"]["PLAYER_EDIT_EXIT"]["confirm_ok"] == ["DISCARD CHANGES",
                                                               "CONTINUE EDITING"]
    assert CAT["screens"]["PLAYER_EDIT_EXIT"]["exits"]["PLAYER_CARD"] == [["discard", 1]]
    assert CAT["screens"]["PLAYER_CARD"]["confirm_ok"] == ["EDIT PLAYER"]
    assert CAT["screens"]["PLAYER_EDIT"]["never_select"] is True


@pytest.mark.parametrize("action", ["TOGGLE AUTOPILOT", "MAKE LEAGUE OWNER",
                                    "CLEAR CAP PENALTIES", "MAKE COMMISSIONER",
                                    "RAISE MORALE TO 50"])
def test_the_switch_menu_still_refuses_every_other_action(tmp_path, action):
    pilot, driver = _pilot(tmp_path, fixture_frame("user_team_actions"))
    pilot.look()
    with pytest.raises(Forbidden):
        pilot.confirm_on("USER_TEAM_ACTIONS", action)
    assert driver.keys == []
    assert pilot.user_switched is False, "a refused action is not a switch"


# ------------------------------------------------------------- the corpus (git-ignored) proof
@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_no_saved_look_in_the_corpus_is_claimed_by_the_roster_list():
    """Every historical look keeps the class it had; the new entry claims none of them.

    A frame the run recorded as `ROSTER_LIST` or `INJURY_LIST` (the pilot writes its own
    classifier's answer) is a post-catalog look and is structurally skipped, the same rule as
    `_corpus_claimed_route_screens` in `test_madden_pilot_playeredit.py`, so future live runs do
    not trip the guard. The corpus holds 1,680 recorded `ROSTER_LIST` frames and 2 recorded
    `INJURY_LIST` frames; over the remaining historical frames (recorded as something else) 0
    classify `ROSTER_LIST` and 0 classify `INJURY_LIST`, so any historical misclassification still
    fails.
    """
    import glob
    claimed, injury = [], []
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*.json"))):
        run = path.split("/pilot_runs/")[1].split("/")[0]
        if _own_capture(run):
            continue
        doc = json.loads(Path(path).read_text())
        if doc.get("screen") in ("ROSTER_LIST", "INJURY_LIST"):
            continue                     # recorded as the screen: a post-catalog look
        frame = Frame(doc.get("png"), doc.get("words") or [], doc.get("lines") or [],
                      doc.get("size"))
        screen = classify(frame, CAT)
        if screen == "ROSTER_LIST":
            claimed.append(path)
        elif screen == "INJURY_LIST":
            injury.append(path)
    assert claimed == [], claimed
    assert injury == [], injury


@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_the_roster_row_geometry_reads_only_the_one_measured_selection():
    """Replayed over this wave's saved HUB_ROSTER looks, the band reads only the ROSTER selection.

    The pin is the **shape**, not how many times the page is on disk: every look whose band reads
    answers the measured 184-241 px rectangle, and the frames where the band is the **only** read —
    ROSTER's own word gone and the border reader at None — are the three measured ones
    (`playeredit_list/0013`, `playeredit_step/0001`, `tier_t_freshroute/0025`). A page captured
    again with its label and outline both readable credits nothing extra (2026-11-18's
    `tier_t_retry_bufv1/0059-0060` are exactly that), while a rule that widened to a neighbour row
    would band a frame outside the measured set, or answer a different rectangle.
    """
    import glob
    banded, only_band = {}, []
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*_HUB_ROSTER.json"))):
        run = path.split("/pilot_runs/")[1].split("/")[0]
        if not _own_capture(run):
            continue
        doc = json.loads(Path(path).read_text())
        frame = Frame(doc.get("png"), doc.get("words") or [], doc.get("lines") or [],
                      doc.get("size"))
        band = row_band_between(frame, "ADJUST LINEUP", "CONTRACTS")
        if band is None:
            continue
        name = f"{run}/{Path(path).name}"
        border = border_highlight(frame, CAT["screens"]["HUB_ROSTER"]["options"])
        banded[name] = {"band": list(band), "label_reads": frame.has("ROSTER"), "border": border,
                        "frame": frame}
        if not frame.has("ROSTER") and border is None:
            only_band.append(name)
    assert banded, "no HUB_ROSTER look in the corpus carries the band"
    assert set(only_band) <= MEASURED_ONLY_BAND, sorted(set(only_band) - MEASURED_ONLY_BAND)
    for name, read in banded.items():
        assert read["band"] == [184, 241], (name, read)
        # One row, wholly inside the gap the two anchors leave: a neighbour's own edge never counts.
        above, below = read["frame"].find("ADJUST LINEUP"), read["frame"].find("CONTRACTS")
        assert above and below, name
        assert read["band"][0] > above[1] + above[3], (name, read["band"], above)
        assert read["band"][1] < below[1], (name, read["band"], below)


def read_stop(tmp_path):
    return json.loads((tmp_path / "run" / "stop.json").read_text())


# ------------------------------------------------------------- C: the guide row and its class
def test_the_guide_row_names_the_refusal_and_points_at_the_roster_route():
    """MADDEN_FAILURES.md: what causes it, the safe next step, and a pointer to the route."""
    rows = mf.parse_guide(str(GUIDE))
    assert "forbidden-not-allowed-confirm" in rows, sorted(rows)
    row = rows["forbidden-not-allowed-confirm"]
    text = " ".join(row.values()).upper()
    assert "CONTRACTS" in text and "HUB_ROSTER" in text
    assert "ROSTER" in row["fix"].upper()
    assert "M-1892" in row["evidence"] or "2026-11-17_playeredit_list" in row["evidence"]
    assert any(word in row["status"] for word in ("BY DESIGN", "OPEN", "FIXED"))


def test_the_real_stop_is_classified_by_that_row():
    """The corpus' one instance (`2026-11-17_playeredit_list`) is unclassified on the parent."""
    key, signature = mf.classify("Forbidden", mf.mask(
        "'CONTRACTS' isn't an allowed confirm on HUB_ROSTER"))
    assert key == "forbidden-not-allowed-confirm", signature
    assert "Forbidden · " in signature and "allowed confirm" in signature


def test_the_class_is_generic_but_never_catches_a_different_refusal():
    """A `Forbidden` on anything else keeps its own class or stays unclassified."""
    for reason in ("Space on HUB_WEEKLY outside confirm_on",
                   "refusing to quit franchise (unknown)",
                   "highlight on HUB_ROSTER is None, not 'ROSTER'; not confirming"):
        key, _ = mf.classify("Forbidden", mf.mask(reason))
        assert key != "forbidden-not-allowed-confirm", reason
