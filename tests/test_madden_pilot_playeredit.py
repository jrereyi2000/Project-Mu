"""builder-39 (2026-11-17): the guarded EDIT PLAYER / USER TEAMS route (Tier T's acceptance surface).

Offline only. Every frame is a saved capture copied into `tests/fixtures/pilot_playeredit/`
(README there names each one); no PC, no database, no save write.

The brief (M-1871 §2, from tier-t-live-3's M-1866/M-1868 and builder-37's M-1865 leftovers):

* **`HUB_OPTIONS → USER_TEAMS`** — catalogue the 32-user list and its `ACTIONS` menu, with
  **exactly one** allowed confirm (`SWITCH TO THIS CHARACTER`). Autopilot, league owner, cap
  penalties, commissioner and morale are live league state changes and must be **refused**.
* **`ROSTER_LIST → PLAYER_CARD → PLAYER_EDIT → APPEARANCE → HEAD`** — the 3D head Tier T was
  missing. Nothing on those screens is confirmable: no field edit, no SAVE, no TRIM.
* **`DONE EDITING`** — its default is `SAVE CHANGES`. The route must move to `DISCARD CHANGES`,
  read the border back, and only then press; an unreadable read is a stop, not a guess.
* two OCR anchors from M-1865: the hub's `MANAGE ROSIER` tab row and the `PROFILE UNAVAILABLE`
  boot frame (which is a load, **not** the title — see `EA_PROFILE_LOAD`).

The tests come in that order, and every one of them is red on the parent catalog: on the parent
these frames classify `UNKNOWN`, so no screen name, no allow-list and no Discard rule exist.
"""
import copy
import json
from pathlib import Path

import pipeline.notify
import pytest

from tools.madden_pilot import jobs, step_advance, vision_bench
from tools.madden_pilot.__main__ import ScriptedMadden
from tools.madden_pilot.navigate import TAP_HOLD_S, Forbidden, Pilot, Stuck, Unknown
from tools.madden_pilot.screens import (UNKNOWN, Frame, border_highlight, classify, load_catalog,
                                        unknown_signature)

CAT = load_catalog()
FIXTURES = Path(__file__).with_name("fixtures") / "pilot_playeredit"
CORPUS = Path(__file__).resolve().parents[1] / "data" / "pilot_runs"
# This batch's live captures (git-ignored, like the whole corpus) are the frames these entries were
# measured on, so the "no saved look is claimed" replay skips them and runs over the history.
# Two runs are this entry's own (M-1892): `builder-39`'s playeredit walk, and `tier-t-capture`'s
# 2026-11-17 route runs, which walk the same screens (`INJURY_LIST` → `PLAYER_CARD` →
# `PLAYER_EDIT` → `APPEARANCE`, plus `USER_TEAMS`/`USER_TEAM_ACTIONS`) by design. Any *other*
# saved look of these screens is still a regression, which is what the replay is for.
# `tier-t-unblock` (M-1898, builder-44's wave) is the same live session class: it loads a save for
# this route, so its own looks are this wave's captures too.
LIVE_MARKERS = ("2026-11-17_playeredit", "_tier_t_", "tier-t-unblock")


def _own_capture(run):
    """Whether `run` is one of this entry's own live captures, not a historical look."""
    return any(marker in run for marker in LIVE_MARKERS)

ROUTE_SCREENS = ("HUB_OPTIONS", "HUB_ROSTER", "USER_TEAMS", "USER_TEAM_ACTIONS", "INJURY_LIST",
                 "PLAYER_CARD", "PLAYER_EDIT", "PLAYER_EDIT_APPEARANCE", "PLAYER_EDIT_EXIT")
USER_ACTIONS = ("SWITCH TO THIS CHARACTER", "TOGGLE AUTOPILOT", "MAKE LEAGUE OWNER",
                "CLEAR CAP PENALTIES", "MAKE COMMISSIONER", "RAISE MORALE TO 50")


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
    """Shows a frame sequence and records every key. No PC, no window.

    `frames` is a list; the last one repeats. That is how the Discard rule is proved: the dialog
    arrives on the default (`SAVE CHANGES`), the pilot's one arrow is followed by the *moved*
    frame (`DISCARD CHANGES`), and only then may Space go in.
    """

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


# --------------------------------------------------------------- the screens classify
CLASSIFIED = [
    ("hub_options_user_settings", "HUB_OPTIONS"),
    ("hub_options_live", "HUB_OPTIONS"),
    ("hub_roster", "HUB_ROSTER"),
    ("injury_list", "INJURY_LIST"),
    ("user_teams_live", "USER_TEAMS"),
    ("hub_options_user_teams", "HUB_OPTIONS"),
    ("user_teams", "USER_TEAMS"),
    ("user_team_actions", "USER_TEAM_ACTIONS"),
    ("player_card_edit_selected", "PLAYER_CARD"),
    ("player_card_release_hover", "PLAYER_CARD"),
    ("player_edit_info", "PLAYER_EDIT"),
    ("player_edit_appearance_head", "PLAYER_EDIT_APPEARANCE"),
    ("player_edit_exit_default", "PLAYER_EDIT_EXIT"),
    ("player_edit_exit_discard", "PLAYER_EDIT_EXIT"),
]


@pytest.mark.parametrize("fixture,screen", CLASSIFIED)
def test_each_route_screen_classifies_on_its_own_saved_frame(fixture, screen):
    """Red on the parent: every one of these frames classified UNKNOWN (none of the names existed)."""
    assert screen in CAT["screens"], f"{screen} is not catalogued"
    assert classify(fixture_frame(fixture), CAT) == screen


def test_the_options_page_is_not_swallowed_by_the_hub_or_by_weekly():
    """HUB_OPTIONS is listed before HUB_OTHER and HUB_WEEKLY, so the OPTIONS tab is reachable.

    Both frames carry the tab row (`MANAGE ROSTER`, which HUB_WEEKLY anchors on through
    `*ROS*ER*`) and the GAMEDAY word, so only the catalog ORDER keeps them on their own page."""
    order = list(CAT["screens"])
    assert order.index("HUB_OPTIONS") < order.index("HUB_OTHER") < order.index("HUB_WEEKLY")
    assert classify(fixture_frame("hub_options_user_teams"), CAT) == "HUB_OPTIONS"


def test_the_actions_menu_is_listed_before_the_user_list_it_draws_over():
    """The ACTIONS modal leaves `LEGACY SCORE` and `SALARY CAP PEN` readable behind it."""
    order = list(CAT["screens"])
    assert order.index("USER_TEAM_ACTIONS") < order.index("USER_TEAMS")
    frame = fixture_frame("user_team_actions")
    assert frame.has("LEGACY SCORE") and frame.has("SALARY CAP PEN")
    assert classify(frame, CAT) == "USER_TEAM_ACTIONS"


def test_the_edit_dialog_is_listed_before_the_edit_screens_it_draws_over():
    order = list(CAT["screens"])
    assert order.index("PLAYER_EDIT_EXIT") < order.index("PLAYER_EDIT_APPEARANCE")
    assert order.index("PLAYER_EDIT_EXIT") < order.index("PLAYER_EDIT")


# ------------------------------------------------------- USER TEAMS: one allowed confirm
def test_the_actions_menu_allows_exactly_one_confirm():
    """`SWITCH TO THIS CHARACTER` and nothing else — the allow-list IS the guard."""
    assert CAT["screens"]["USER_TEAM_ACTIONS"]["confirm_ok"] == ["SWITCH TO THIS CHARACTER"]


@pytest.mark.parametrize("action", [a for a in USER_ACTIONS if a != "SWITCH TO THIS CHARACTER"])
def test_each_live_state_change_is_forbidden(tmp_path, action):
    """Autopilot / league owner / cap penalties / commissioner / morale: refused, never pressed.

    Red on the parent: the screen did not exist, so there was no allow-list to refuse with."""
    pilot, driver = _pilot(tmp_path, fixture_frame("user_team_actions"))
    pilot.look()
    with pytest.raises(Forbidden):
        pilot.confirm_on("USER_TEAM_ACTIONS", action)
    assert driver.keys == [], driver.keys


def test_switching_characters_is_the_one_press_the_menu_allows(tmp_path):
    """The allowed confirm really does press, once, with the border read on it first."""
    pilot, driver = _pilot(tmp_path, fixture_frame("user_team_actions"))
    pilot.look()
    pilot.confirm_on("USER_TEAM_ACTIONS", "SWITCH TO THIS CHARACTER")
    assert driver.keys == [("space", TAP_HOLD_S)], driver.keys


def test_a_fuzzy_action_label_is_still_refused(tmp_path):
    """The pattern match cannot be widened by a near miss (`SWITCH TO THIS CHARACTERS`)."""
    pilot, driver = _pilot(tmp_path, fixture_frame("user_team_actions"))
    pilot.look()
    with pytest.raises(Forbidden):
        pilot.confirm_on("USER_TEAM_ACTIONS", "MAKE LEAGUE OWNER SWITCH TO THIS CHARACTER")
    assert driver.keys == []


def test_the_menu_carries_no_exit_that_presses_a_change(tmp_path):
    """No route edge leaves the ACTIONS menu by confirming anything: switching ends the route."""
    spec = CAT["screens"]["USER_TEAM_ACTIONS"]
    steps = [step for edge in spec["exits"].values() for step in edge]
    assert steps == [["back", 1]], steps


def test_space_on_the_user_list_only_opens_the_row_it_names(tmp_path):
    """`USER_TEAMS` confirms the row the caller names (like CURRENT FRANCHISES' tile), never
    another row: the border must be read on that exact label first."""
    pilot, driver = _pilot(tmp_path, fixture_frame("user_teams"))
    pilot.look()
    assert pilot.highlighted(labels=["A. Reid", "J. Harbaugh"]) == "A. Reid"
    pilot.confirm_on("USER_TEAMS", "A. Reid")
    assert driver.presses == ["space"]
    assert CAT["screens"]["USER_TEAMS"]["forbidden_keys"] == ["e", "q"]


def test_the_user_list_refuses_a_press_when_the_border_is_on_another_row(tmp_path):
    """`confirm_ok` is a wildcard here, so the border read is what stops a wrong press."""
    pilot, driver = _pilot(tmp_path, fixture_frame("user_teams"))
    pilot.look()
    with pytest.raises(Stuck):
        pilot.confirm_on("USER_TEAMS", "J. Brady")
    assert driver.keys == [], driver.keys


def test_new_character_is_a_forbidden_key_on_the_user_list(tmp_path):
    """E creates a character (`E NEW CHARACTER` in the footer): never pressed."""
    pilot, driver = _pilot(tmp_path, fixture_frame("user_teams"))
    pilot.look()
    with pytest.raises(Forbidden):
        pilot.press("e")
    assert driver.keys == []


# ------------------------------------------------ EDIT PLAYER: nothing is confirmable
@pytest.mark.parametrize("fixture,screen", [("player_edit_info", "PLAYER_EDIT"),
                                            ("player_edit_appearance_head", "PLAYER_EDIT_APPEARANCE")])
@pytest.mark.parametrize("label", ["SAVE CHANGES", "FIRST NAME", "HEAD", "PHYSIQUE", "SELECT",
                                   "TRIM", "CONTINUE"])
def test_nothing_on_the_edit_screens_can_be_confirmed(tmp_path, fixture, screen, label):
    """Every field, SAVE, TRIM and the head chooser are refused: `never_select` and an empty list."""
    pilot, driver = _pilot(tmp_path, fixture_frame(fixture))
    pilot.look()
    with pytest.raises(Forbidden):
        pilot.confirm_on(screen, label)
    assert driver.keys == [], driver.keys


def test_the_edit_screens_are_never_select_so_no_policy_can_lift_it():
    for screen in ("PLAYER_EDIT", "PLAYER_EDIT_APPEARANCE"):
        spec = CAT["screens"][screen]
        assert spec["never_select"] is True and spec["confirm_ok"] == []
    pilot_catalog = copy.deepcopy(CAT)
    driver = _FrameDriver([fixture_frame("player_edit_info")])
    pilot = Pilot(pilot_catalog, Path("/tmp") / "mu-b39-policy-run", driver=driver,
                  sleep=lambda s: None, clock=lambda: 0.0,
                  policy={"PLAYER_EDIT": ["SAVE CHANGES"]})
    pilot.look()
    assert pilot.confirm_ok("PLAYER_EDIT") == []
    with pytest.raises(Forbidden):
        pilot.confirm_on("PLAYER_EDIT", "SAVE CHANGES")
    assert driver.keys == []


def test_the_player_card_never_confirms_a_roster_change(tmp_path):
    """RELEASE / TRADE AWAY / ADD TO TRADE BLOCK are live roster writes and are not confirmable."""
    assert CAT["screens"]["PLAYER_CARD"]["confirm_ok"] == ["EDIT PLAYER"]
    for label in ("RELEASE", "TRADE AWAY", "ADD TO TRADE BLOCK", "REMOVE AS CAPTAIN"):
        pilot, driver = _pilot(tmp_path, fixture_frame("player_card_release_hover"))
        pilot.look()
        with pytest.raises(Forbidden):
            pilot.confirm_on("PLAYER_CARD", label)
        assert driver.keys == [], driver.keys


def test_the_player_card_needs_the_border_on_edit_player_before_space(tmp_path):
    """The 0028 frame's only bright rail row is the GOALS icon, so EDIT PLAYER is not confirmed."""
    pilot, driver = _pilot(tmp_path, fixture_frame("player_card_release_hover"))
    pilot.look()
    with pytest.raises(Stuck):
        pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert driver.keys == []
    pilot, driver = _pilot(tmp_path, fixture_frame("player_card_edit_selected"))
    pilot.look()
    pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert driver.presses == ["space"]


# ---------------------------------------------------------- DONE EDITING: discard, verified
def test_the_exit_dialog_defaults_to_save_and_save_is_never_confirmable(tmp_path):
    """The measured default is SAVE CHANGES (`0026.md`'s own border) and Space may not take it."""
    frame = fixture_frame("player_edit_exit_default")
    assert border_highlight(frame, CAT["screens"]["PLAYER_EDIT_EXIT"]["options"]) == "SAVE CHANGES"
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    with pytest.raises(Forbidden):
        pilot.confirm_on("PLAYER_EDIT_EXIT", "SAVE CHANGES")
    assert driver.keys == []


def test_the_route_moves_to_discard_and_only_then_presses(tmp_path):
    """The whole rule in one run: default frame, one arrow, the moved frame, then Space.

    Red on the parent: the dialog was UNKNOWN, so there was no discard route at all."""
    frames = [fixture_frame("player_edit_exit_default"), fixture_frame("player_edit_exit_discard")]
    pilot, driver = _pilot(tmp_path, frames)
    pilot.look()
    pilot.discard_changes()
    assert driver.keys == [("down", TAP_HOLD_S), ("space", TAP_HOLD_S)], driver.keys
    assert driver.looks >= 2      # the default frame, then the moved one


def test_the_route_never_presses_space_on_the_default_frame(tmp_path):
    """A driver that keeps showing SAVE CHANGES: the arrow moves, Space never lands on SAVE."""
    pilot, driver = _pilot(tmp_path, fixture_frame("player_edit_exit_default"))
    pilot.look()
    with pytest.raises(Stuck):
        pilot.discard_changes(limit=2)
    assert "space" not in driver.presses, driver.keys
    assert driver.presses and set(driver.presses) == {"down"}


def test_an_unreadable_selection_is_a_stop_not_a_guess(tmp_path):
    """No PNG (the reader can read nothing): no arrow, no Space, a stop naming the dialog.

    This is the case that must never fall back to "the default is probably fine": the default is
    SAVE CHANGES."""
    doc = json.loads((FIXTURES / "player_edit_exit_default.json").read_text())
    frame = Frame(None, doc["words"], doc["lines"], doc["size"])
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    with pytest.raises(Stuck):
        pilot.discard_changes()
    assert driver.keys == [], driver.keys


def test_the_dialog_route_is_the_catalogued_exit_to_the_card():
    """`goto PLAYER_CARD` from the dialog runs the discard step, not a bare Back."""
    steps = CAT["screens"]["PLAYER_EDIT_EXIT"]["exits"]["PLAYER_CARD"]
    assert steps == [["discard", 1]]


# ---------------------------------------------------------------- the tab route to OPTIONS
def test_the_options_page_is_a_hub_for_the_load_and_step_engines():
    """A load that lands on the OPTIONS tab is still a hub (it is one of the tab row's pages).

    Red on the parent in a different way: the name did not exist, and an uncatalogued page is what
    made `quit`/`boot-game` wait out their budgets (M-1790's class)."""
    assert "HUB_OPTIONS" in jobs.HUBS
    assert "HUB_OPTIONS" in step_advance.HUB_SCREENS


def test_the_manage_roster_page_is_a_hub_in_all_three_tables():
    """audit A1 HIGH-2: `HUB_ROSTER` was split out of `HUB_OTHER` and left out of every hub table.

    The split added `HUB_OPTIONS` to the three places a hub is named and forgot `HUB_ROSTER`, so
    every path that opens or lands on the MANAGE ROSTER page broke: `_load_franchise` waited 120 s
    for a hub that was on screen, `advance` refused it as "not a hub", `boot_game` skipped its
    "a franchise is already loaded" guard, `quit`/`wait_menu`/`_week_now` did not see a hub, and
    `vision_bench` lost the benchmark kind of 46 saved frames.

    Red on the parent: all three assertions.
    """
    assert "HUB_ROSTER" in jobs.HUBS
    assert "HUB_ROSTER" in step_advance.HUB_SCREENS
    assert vision_bench.KIND_BY_SCREEN["HUB_ROSTER"] == "hub"


def test_a_load_that_lands_on_the_manage_roster_page_is_recognised_as_a_hub(tmp_path):
    """`_load_franchise` waits for one of `HUBS`: on the page it waited out the whole 120 s.

    Red on the parent: `Stuck: waited 5s for [...], still on HUB_ROSTER`.
    """
    fake = ScriptedMadden(CAT, start="HUB_ROSTER", tiles=("TUNE-X",), out=lambda s: None)
    pilot = Pilot(CAT, tmp_path / "run", driver=fake, sleep=fake.sleep, clock=fake.clock,
                  highlight_reader=lambda frame, labels, spec: fake.highlight)
    _, screen = jobs.wait_known(pilot, list(jobs.HUBS), 5)
    assert screen == "HUB_ROSTER"


def test_user_teams_is_one_hop_from_the_options_page_and_its_only_confirm():
    """USER TEAMS is highlighted by position and confirmed by name; nothing else on the page is."""
    assert CAT["screens"]["HUB_OPTIONS"]["confirm_ok"] == ["USER TEAMS"]
    steps = CAT["screens"]["HUB_OPTIONS"]["exits"]["USER_TEAMS"]
    assert steps == [["highlight", "USER TEAMS"], ["confirm", "USER TEAMS"]]


def test_the_options_page_confirms_user_teams_off_the_moved_frame(tmp_path):
    frames = [fixture_frame("hub_options_user_settings"), fixture_frame("hub_options_user_teams")]
    pilot, driver = _pilot(tmp_path, frames)
    pilot.look()
    assert pilot.highlighted() == "USER SETTINGS"
    pilot.highlight("USER TEAMS")
    pilot.confirm_on("HUB_OPTIONS", "USER TEAMS")
    assert driver.presses == ["down", "space"], driver.keys


def test_the_route_from_the_user_list_back_is_backspace_not_a_switch():
    assert CAT["screens"]["USER_TEAMS"]["exits"] == {"HUB_OPTIONS": [["back", 1]]}
    assert CAT["screens"]["PLAYER_EDIT"]["exits"] == {"PLAYER_EDIT_EXIT": [["back", 1]]}
    assert CAT["screens"]["PLAYER_CARD"]["exits"]["INJURY_LIST"] == [["back", 1]]
    assert CAT["screens"]["PLAYER_EDIT_APPEARANCE"]["exits"] == {"PLAYER_EDIT_EXIT": [["back", 1]]}


# --------------------------------------- the create-character grid an overshoot can open
def test_the_team_grid_has_a_way_out_again(tmp_path):
    """M-1928 defect 3: one Down past USER_TEAMS' last row opens CHOOSE_TEAM, which had no exit.

    The exit is catalogued from tier-t-verdict's own frames — `0075_CHOOSE_TEAM` is the grid and
    `0076_HUB_WEEKLY` is the very next saved look — so one Backspace leaves the create-character
    flow for the hub. (An audit expected `USER_TEAMS`/`HUB_OPTIONS`; the frames say the hub. It
    does not matter for safety: nothing exits *into* this screen, so the edge is only ever a way
    out, and `goto` re-plans on whatever the press actually lands on.)

    Red on the parent: `exits` is `{}`, so `plan` answered None and `goto` stopped with no key.
    """
    assert classify(fixture_frame("choose_team_0075"), CAT) == "CHOOSE_TEAM"
    assert CAT["screens"]["CHOOSE_TEAM"]["exits"] == {"HUB_WEEKLY": [["back", 1]]}
    assert not [screen for screen, body in CAT["screens"].items()
                if "CHOOSE_TEAM" in (body.get("exits") or {})], "no route plans into the grid"
    pilot, driver = _pilot(tmp_path, [fixture_frame("choose_team_0075"),
                                      fixture_frame("hub_weekly_clean_ring")])
    pilot.goto("HUB_WEEKLY", timeout=30)
    assert driver.presses == ["backspace"], driver.presses
    assert pilot.screen == "HUB_WEEKLY"


def test_nothing_on_the_team_grid_can_pick_a_team(tmp_path):
    """Leaving is Backspace; choosing is the one thing this screen must never do.

    `confirm_ok` is empty and `forbidden_confirm` is set, so no policy can lift a Space, and E
    (Random Team) stays forbidden. This is the guard that must keep passing: the new exit beside
    it may not turn into a way to pick a team (it passed on the parent too — builder-39's rule is
    unchanged; only the exit is new).
    """
    spec = CAT["screens"]["CHOOSE_TEAM"]
    assert spec["confirm_ok"] == [] and spec["forbidden_confirm"] is True
    assert spec["forbidden_keys"] == ["e"]
    pilot, driver = _pilot(tmp_path, fixture_frame("choose_team_0075"))
    pilot.look()
    for label in ("RANDOM TEAM", "BACK", "CUSTOMIZE", "PANTHERS"):
        with pytest.raises(Forbidden):
            pilot.confirm_on("CHOOSE_TEAM", label)
    assert driver.keys == [], driver.keys


def test_the_card_that_stopped_on_its_rail_is_a_real_card_not_a_transient_frame():
    """M-1954 §5's follow-up, answered on the frame itself: step `0158` IS a player card.

    The saved look is `PLAYER_CARD` on its OVERVIEW tab (rail GOALS … EDIT PLAYER, PLAYER PROFILE,
    CORE ATTRIBUTES), so no anchor is added and none is missing — the class was right all along.
    What failed was the walk: the card opens with its rail's **GOALS** row selected, and
    `border_highlight` on the frame's own pixels reads GOALS, so the route's `EDIT PLAYER` is
    never credited and the guard refuses. The frame is pinned here so a future anchor change that
    loses the card would fail this test (builder-61, 2026-11-18).
    """
    frame = fixture_frame("player_card_goals_selected_0158")
    assert classify(frame, CAT) == "PLAYER_CARD"
    assert frame.has("GOALS") and frame.has("EDIT PLAYER") and frame.has("PLAYER PROFILE")
    assert border_highlight(frame, CAT["screens"]["PLAYER_CARD"]["options"],
                            aliases=CAT["screens"]["PLAYER_CARD"].get("aliases")) == "GOALS"


def test_the_stopped_card_presses_nothing(tmp_path):
    """And the guard's answer is the right one: no Space on a card whose rail it cannot verify."""
    pilot, driver = _pilot(tmp_path, fixture_frame("player_card_goals_selected_0158"))
    pilot.look()
    with pytest.raises(Stuck) as stop:
        pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert "GOALS" in str(stop.value)
    assert driver.keys == [], driver.keys


# ------------------------------------------------- the card's rail: eight rows, walked
# M-1986 left the `0158` stop open as a route: the card opens on GOALS and EDIT PLAYER is the
# eighth card, so the walk is seven presses — but steps 0157-0160 are four saved looks of the
# card still on GOALS, which is why the walk counts rows read off the frame, never its own keys.
# The seven landing frames below are `tier-t-verdict`'s own stepped walk (0161-0167), pinned so
# the grid can be replayed offline.
RAIL_SEQUENCE = ((2, "0161"), (3, "0162"), (4, "0163"), (5, "0164"), (6, "0165"), (7, "0166"),
                 (8, "0167"))


def rail_frames():
    """The walk's frames in order: GOALS on arrival (0158), then rows 2-8 (0161-0167)."""
    return [fixture_frame("player_card_goals_selected_0158")] + [
        fixture_frame(f"player_card_rail_row{row}_{step}") for row, step in RAIL_SEQUENCE]


def rail_band_of(name):
    """The selected card's outline on a saved frame, read by the pilot's own reader.

    The import is local on purpose: this file's older tests must still run against a parent that
    has no rail reader at all, so only the rail tests go red there.
    """
    from tools.madden_pilot.screens import rail_band
    return rail_band(fixture_frame(name), CAT["screens"]["PLAYER_CARD"]["rail"])


def test_the_card_rail_is_eight_measured_rows_on_one_91_px_grid():
    """The catalog's rail is the measured one: eight cards, first outline at 131, pitch 91.

    Red on the parent: there is no `rail` block at all, so no walk could be planned.
    """
    spec = CAT["screens"]["PLAYER_CARD"]
    rail = spec["rail"]
    assert rail["rows"] == spec["options"], "the rail's rows are the options, in order"
    assert len(rail["rows"]) == 8
    first = rail_band_of("player_card_goals_selected_0158")
    last = rail_band_of("player_card_rail_row8_0167")
    assert first == (131, 225), first
    assert last == (768, 862), last
    assert last[0] - first[0] == 7 * rail["pitch"] == 7 * 91
    assert last[1] - last[0] + 1 == rail["height"] == 95
    assert spec["exits"]["PLAYER_EDIT"][0] == ["rail", "EDIT PLAYER"]


@pytest.mark.parametrize("index,fixture", [
    (0, "player_card_goals_selected_0158"),
    *[(row - 1, f"player_card_rail_row{row}_{step}") for row, step in RAIL_SEQUENCE],
])
def test_each_rail_row_reads_off_its_own_outline(tmp_path, index, fixture):
    """Every one of the eight cards is named by the outline over it, in catalog order."""
    pilot, driver = _pilot(tmp_path, fixture_frame(fixture))
    pilot.look()
    rail = CAT["screens"]["PLAYER_CARD"]["rail"]
    assert pilot.rail_selected() == (index, rail["rows"][index])
    assert driver.keys == [], "a read is never a press"


@pytest.mark.parametrize("row,step", [(2, "0161"), (4, "0163"), (5, "0164")])
def test_three_rail_rows_read_only_by_their_outline(tmp_path, row, step):
    """The rows `border_highlight` cannot name: their labels wrap onto two OCR lines.

    `VIEW IN DEPTH CHART`, `REMOVE AS CAPTAIN` and `ADD TO TRADE BLOCK` have no single label box,
    so the border read answers None on 0161/0163/0164 — measured, not inferred: those are the
    frames where the walk moved and the label reader said nothing. The outline names them.
    """
    frame = fixture_frame(f"player_card_rail_row{row}_{step}")
    label = CAT["screens"]["PLAYER_CARD"]["rail"]["rows"][row - 1]
    assert border_highlight(frame, CAT["screens"]["PLAYER_CARD"]["options"],
                            aliases=CAT["screens"]["PLAYER_CARD"].get("aliases")) is None
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    assert pilot.rail_selected() == (row - 1, label)
    assert not frame.find(label), "the label really has no box on this frame"


def test_the_walk_starts_on_goals_and_lands_on_edit_player_with_the_read_back(tmp_path):
    """The route: seven verified Downs from GOALS, then the read-back, then exactly one Space.

    Red on the parent: `highlight` walked blind and the walk's own arrows were not credited, so
    the 0158 card could take no press at all. Green now: the frames say which row is outlined.
    """
    pilot, driver = _pilot(tmp_path, rail_frames())
    pilot.look()
    assert pilot.screen == "PLAYER_CARD"
    assert pilot.rail_selected() == (0, "GOALS"), "the card opens on its rail's first row"
    pilot.highlight("EDIT PLAYER")
    assert pilot.rail_selected() == (7, "EDIT PLAYER")
    assert driver.presses == ["down"] * 7, driver.keys
    pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert driver.presses == ["down"] * 7 + ["space"], driver.keys


def test_the_catalogued_exit_runs_the_rail_step_then_confirms(tmp_path):
    """`exits.PLAYER_EDIT` is the measured walk plus its confirm: the catalog is the route."""
    steps = CAT["screens"]["PLAYER_CARD"]["exits"]["PLAYER_EDIT"]
    assert steps == [["rail", "EDIT PLAYER"], ["confirm", "EDIT PLAYER"]], steps
    pilot, driver = _pilot(tmp_path, rail_frames())
    pilot.look()
    pilot._run_steps("PLAYER_CARD", steps)
    assert driver.presses == ["down"] * 7 + ["space"], driver.keys


def test_a_press_that_does_not_move_the_rail_is_retried_and_then_stops(tmp_path):
    """Steps 0157-0160 measured: the card can sit on GOALS through presses that change nothing.

    A walk that trusts its own count stops here with no Space; it does not assume the rows it
    meant to pass. One retry is allowed, and the retry is verified the same way.
    """
    pilot, driver = _pilot(tmp_path, fixture_frame("player_card_goals_selected_0158"))
    pilot.look()
    with pytest.raises(Stuck) as stop:
        pilot.rail_walk("EDIT PLAYER", tries=1)
    assert "did not move the rail off 'GOALS'" in str(stop.value), str(stop.value)
    assert driver.presses == ["down", "down"], driver.keys
    assert "space" not in driver.presses


def test_a_rail_read_that_skips_a_row_is_a_stop_not_a_guess(tmp_path):
    """One press may move the rail one row. A read two rows on is refused, never corrected."""
    pilot, driver = _pilot(tmp_path, [fixture_frame("player_card_goals_selected_0158"),
                                      fixture_frame("player_card_rail_row3_0162")])
    pilot.look()
    with pytest.raises(Stuck) as stop:
        pilot.rail_walk("EDIT PLAYER")
    assert "moved the rail from 'GOALS' to 'STATS & CONTRACTS'" in str(stop.value), str(stop.value)
    assert driver.presses == ["down"], driver.keys
    assert "space" not in driver.presses


def test_an_unreadable_rail_is_a_stop_not_a_guess(tmp_path):
    """A look without its pixels proves nothing about the outline: no arrow, no Space."""
    doc = json.loads((FIXTURES / "player_card_goals_selected_0158.json").read_text())
    frame = Frame(None, doc["words"], doc["lines"], doc.get("size"))
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    with pytest.raises(Stuck) as stop:
        pilot.rail_walk("EDIT PLAYER")
    assert "rail's selection on PLAYER_CARD is unreadable" in str(stop.value), str(stop.value)
    assert driver.keys == [], driver.keys


# --------------------------------------------------- the two OCR anchors left by M-1865
def test_a_hub_whose_tab_row_reads_manage_rosier_is_a_hub():
    """`2026-11-10_024158_sim-season/steps/0115`: the tab row OCR'd MANAGE ROSIER, so the hub's
    own anchor missed and the run read UNKNOWN. Red on the parent: UNKNOWN."""
    frame = fixture_frame("hub_manage_rosier_0115")
    assert any("MANAGE ROSIER" in line for line in frame.raw_lines)
    # U3's fold (`OCR_WORD_ALIASES`) is what makes the folded reading the classified one: the
    # frame's own text now says MANAGE ROSTER, and the hub reads it through the ordinary word.
    assert frame.has("MANAGE ROSTER")
    assert classify(frame, CAT) == "HUB_WEEKLY"


@pytest.mark.parametrize("reading", ["ROSTER", "MANAGE ROSTER", "MANAGEROSTER", "ROSIER",
                                     "MANAGE ROSIER"])
def test_the_hub_anchor_still_reads_every_measured_tab_row(reading):
    """The wildcard widened by one measured misread, not into a general "any word with ROS"."""
    lines = ["GAMEDAY", reading, "COACH CENTRAL", "LEAGUE", "OPTIONS", "2026. WEEK 10",
             "@ SAINTS (4-4-0)", "BACK"]
    assert classify(words_frame(lines), CAT) == "HUB_WEEKLY"


def test_the_hub_anchor_does_not_become_a_general_ros_wildcard():
    """PROSPECTS, CROSS and a bare ROS are not a tab row word: the literal ER is required."""
    for word in ("PROSPECTS", "CROSS", "ROS", "FROST"):
        lines = ["GAMEDAY", word, "2026. WEEK 10", "@ SAINTS (4-4-0)", "BACK"]
        assert classify(words_frame(lines), CAT) != "HUB_WEEKLY", word


@pytest.mark.parametrize("fixture", ["profile_load_0026", "profile_load_0025", "profile_load_0015"])
def test_the_profile_unavailable_boot_frame_is_named_and_is_not_a_screen(fixture):
    """`PROFILE UNAVAILABLE` alone is the MADDEN boot art with the EA profile bar: a load.

    It is deliberately NOT a TITLE_SCREEN reading: the title's `confirm_needs` accepts
    `PROFILE UNAVAILABLE`, so a title reading would let one Space be pressed on a load (the
    audit-11 LV2 finding), and every hub carries that footer too. Red on the parent: plain
    UNKNOWN with no signature."""
    frame = fixture_frame(fixture)
    assert classify(frame, CAT) == UNKNOWN
    assert unknown_signature(frame, CAT)[0] == "EA_PROFILE_LOAD"
    assert "load" in unknown_signature(frame, CAT)[1]["reason"]


def test_a_hub_that_only_reads_the_profile_footer_is_not_named_the_load():
    """`2026-11-10_122848/0017` is a hub whose anchors all failed (`HOLD TO DELEGATE` footer).

    A signature that claimed it would hide a real anchor gap, so the exclusions keep it a
    MENU_FRAGMENT."""
    frame = fixture_frame("hub_footer_0017")
    assert unknown_signature(frame, CAT)[0] == "MENU_FRAGMENT"


def test_the_profile_footer_alone_never_makes_a_hub_the_load():
    """A hub frame (tab row + footer) is a hub whatever its footer says."""
    lines = ["GAMEDAY", "WEEKLY HUB", "MANAGE ROSTER", "LEAGUE", "OPTIONS", "2026. WEEK 10",
             "VS BEARS (0-0-0)", "PROFILE UNAVAILABLE"]
    frame = words_frame(lines)
    assert classify(frame, CAT) == "HUB_WEEKLY"
    assert unknown_signature(frame, CAT) == (None, None)


# ------------------------------------------------------------------ the safety invariants
def test_the_new_screens_are_menu_screens_so_they_tap():
    """The held-press rule is the same as everywhere on a hub: a menu tap, not the in-game hold."""
    for screen in ROUTE_SCREENS:
        pilot, _ = _pilot(Path("/tmp") / "mu-b39-hold", fixture_frame("user_teams"))
        assert pilot.hold_for(screen) == TAP_HOLD_S, screen


def test_no_new_entry_can_press_a_key_by_itself():
    """A confirm outside `confirm_on` is refused on every new screen; none is `forbidden`."""
    for screen in ROUTE_SCREENS:
        spec = CAT["screens"][screen]
        assert not spec.get("forbidden"), screen
        assert not spec.get("forbidden_confirm"), screen


def test_the_route_walks_from_the_options_page_to_the_head_and_back_out():
    """`plan()`: OPTIONS → USER TEAMS is one hop, and the edit screens route to the discard dialog.

    The full walk is proved live; this pins the graph the walk follows."""
    pilot, _ = _pilot(Path("/tmp") / "mu-b39-plan", fixture_frame("user_teams"))
    assert pilot.plan("HUB_OPTIONS", "USER_TEAMS") == [
        ("HUB_OPTIONS", "USER_TEAMS", [["highlight", "USER TEAMS"], ["confirm", "USER TEAMS"]])]
    assert pilot.plan("PLAYER_CARD", "PLAYER_EDIT") == [
        ("PLAYER_CARD", "PLAYER_EDIT", [["rail", "EDIT PLAYER"], ["confirm", "EDIT PLAYER"]])]
    assert pilot.plan("PLAYER_EDIT", "PLAYER_CARD") == [
        ("PLAYER_EDIT", "PLAYER_EDIT_EXIT", [["back", 1]]),
        ("PLAYER_EDIT_EXIT", "PLAYER_CARD", [["discard", 1]])]
    assert pilot.plan("PLAYER_EDIT_APPEARANCE", "PLAYER_CARD") == [
        ("PLAYER_EDIT_APPEARANCE", "PLAYER_EDIT_EXIT", [["back", 1]]),
        ("PLAYER_EDIT_EXIT", "PLAYER_CARD", [["discard", 1]])]


# ------------------------------------------- the corpus guard (skipped when runs are absent)
def _corpus_claimed_route_screens(root):
    """Saved looks under `root` that classify as a route screen, keyed by that screen.

    The replay is over the **history**: a frame the run itself recorded as one of these screens
    was captured *after* the catalog knew it (the pilot writes the classifier's own answer), so it
    is not a look the new entry could be shadowing. That structural rule is what keeps the guard
    from breaking on every future live run — `LIVE_MARKERS` only covers the runs named when the
    test was written, and `tier-t-unblock-session` already broke it once (audit A1 MED-2).
    """
    import glob
    claimed = {}
    for path in sorted(glob.glob(str(Path(root) / "*" / "steps" / "*.json"))):
        run = Path(path).parent.parent.name
        if _own_capture(run):                  # this entry's own captures, which do hold them
            continue
        doc = json.loads(Path(path).read_text())
        if doc.get("screen") in ROUTE_SCREENS:  # recorded as the screen: a post-catalog look
            continue
        frame = Frame(doc.get("png"), doc.get("words") or [], doc.get("lines") or [],
                      doc.get("size"))
        screen = classify(frame, CAT)
        if screen in ROUTE_SCREENS:
            claimed.setdefault(screen, []).append(f"{run}/{Path(path).name}")
    return claimed


@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_no_saved_look_in_the_corpus_is_claimed_by_a_new_screen():
    """The historical saved looks hold no frame of these screens, so none may classify as one.

    A frame the run recorded as one of `ROUTE_SCREENS` (the pilot writes its own classifier's
    answer) is a post-catalog look and is structurally skipped, so future live runs do not become
    regressions just because the catalog now knows their screens. Two historical exceptions remain
    measured and intended, both frames recorded before the catalog knew the page: `HUB_ROSTER`
    claims 7 looks in the 2026-11-10 `sim-season`/`advance` runs (recorded as `HUB_OTHER` or
    `HUB_GAMEDAY` then) and `HUB_OPTIONS` claims one (`2026-11-10_130335_advance/steps/0010`,
    recorded `HUB_OTHER`). Their exact files are pinned below so no other historical look can slip
    into the claim, and no other new entry claims a single historical look. This is the
    whole-corpus proof against the live `data/pilot_runs`."""
    claimed = _corpus_claimed_route_screens(CORPUS)
    assert set(claimed) == {"HUB_ROSTER", "HUB_OPTIONS"}, claimed
    assert claimed["HUB_ROSTER"] == [
        "2026-11-10_123555_sim-season/0134_HUB_GAMEDAY.json",
        "2026-11-10_123555_sim-season/0135_HUB_OTHER.json",
        "2026-11-10_123555_sim-season/0137_HUB_GAMEDAY.json",
        "2026-11-10_123555_sim-season/0138_HUB_GAMEDAY.json",
        "2026-11-10_123555_sim-season/0139_HUB_OTHER.json",
        "2026-11-10_123555_sim-season/0141_HUB_OTHER.json",
        "2026-11-10_130335_advance/0014_HUB_OTHER.json",
    ], claimed
    assert claimed["HUB_OPTIONS"] == ["2026-11-10_130335_advance/0010_HUB_OTHER.json"], claimed


def test_a_live_run_that_records_the_new_screens_is_not_a_regression(tmp_path):
    """audit A1 MED-2 on a synthetic corpus: a post-catalog run is skipped, a historical one is not.

    Red on the parent: the guard only knew the run names hardcoded in `LIVE_MARKERS`, so the first
    run with a new name (`tier-t-unblock-session`) failed the suite by walking the route it was
    written to walk.
    """
    def write_run(name, screen, fixture="hub_roster"):
        steps = tmp_path / name / "steps"
        steps.mkdir(parents=True)
        doc = json.loads((FIXTURES / f"{fixture}.json").read_text())
        doc["screen"] = screen
        (steps / f"0001_{screen}.json").write_text(json.dumps(doc))

    write_run("2026-11-10_130335_advance", "HUB_OTHER")        # historical: recorded HUB_OTHER
    write_run("2030-01-01_120000_some-later-session", "HUB_ROSTER")
    claimed = _corpus_claimed_route_screens(tmp_path)
    assert claimed["HUB_ROSTER"] == ["2026-11-10_130335_advance/0001_HUB_OTHER.json"]


def test_the_second_measured_options_page_is_the_same_screen():
    """A 2026-11-10 run's OPTIONS page (recorded HUB_OTHER then) is the same page as `_nav/0029`."""
    frame = fixture_frame("hub_options_corpus_0010")
    assert frame.has("USER SETTINGS") and frame.has("USER TEAMS")
    assert classify(frame, CAT) == "HUB_OPTIONS"


@pytest.mark.skipif(not CORPUS.is_dir(), reason="data/pilot_runs is git-ignored and absent")
def test_the_corpus_replay_names_only_the_two_anchor_frames():
    """The anchor half of the corpus proof: exactly the one `MANAGE ROSIER` hub and the
    `PROFILE UNAVAILABLE` load frames change class, and nothing else gains a signature.

    Their counts are pinned (1 hub, 8 loads across 7 runs) — a widening that caught another frame
    would have to come with the frame that justified it, so the exact runs/files are named rather
    than only counted. Besides the four `boot-game` runs, three later runs saved more of the same
    EA profile boot art on a load/quit splash: `2026-12-01_071036_quit` (steps 0006–0007, the idle
    splash after QUIT_CONFIRM) and `2026-12-07_020716_advance` / `2026-12-08_m4158_item7` (step
    0004, the splash during a tile load); the older `sb22n_cyc_sim3` run is no longer in the
    corpus. The `MANAGE ROSIER` frames are selected on `frame.raw_lines`, because U3's fold
    rewrites the frame's own text to `MANAGE ROSTER` and `frame.has` would no longer find the
    misread."""
    import glob
    rosier, loads = [], []
    for path in sorted(glob.glob(str(CORPUS / "*" / "steps" / "*.json"))):
        run = path.split("/pilot_runs/")[1].split("/")[0]
        if _own_capture(run):
            continue
        doc = json.loads(Path(path).read_text())
        frame = Frame(doc.get("png"), doc.get("words") or [], doc.get("lines") or [],
                      doc.get("size"))
        if any("MANAGE ROSIER" in line for line in frame.raw_lines):
            rosier.append((path, classify(frame, CAT)))
        name, _ = unknown_signature(frame, CAT)
        if name == "EA_PROFILE_LOAD":
            loads.append(path)
    assert [screen for _, screen in rosier] == ["HUB_WEEKLY"], rosier
    assert len(loads) == 8, loads
    assert {path.split("/pilot_runs/")[1] for path in loads} == {
        "2026-11-12_210534_boot-game/steps/0026_UNKNOWN.json",
        "2026-11-12_231400_boot-game/steps/0025_UNKNOWN.json",
        "2026-11-16_135843_boot-game/steps/0015_UNKNOWN.json",
        "2026-11-21_060609_boot-game/steps/0009_UNKNOWN.json",
        "2026-12-01_071036_quit/steps/0006_UNKNOWN.json",
        "2026-12-01_071036_quit/steps/0007_UNKNOWN.json",
        "2026-12-07_020716_advance/steps/0004_UNKNOWN.json",
        "2026-12-08_m4158_item7/steps/0004_UNKNOWN.json",
    }, loads


# --------------------------------------------- the injury report is a list, not the pregame card
def test_the_injury_report_list_is_not_the_pregame_pivot():
    """On the parent catalog this frame read GAME_PREGAME_PIVOT, because a player list carries
    OVR and BACK — the pivot's two anchors — and `watch-game` would have pressed SELECT on a
    roster. Red on the parent: that is exactly what it returned."""
    frame = fixture_frame("injury_list")
    assert frame.has("OVR") and frame.has("BACK") and frame.has("VIEW PLAYER CARD")
    assert classify(frame, CAT) == "INJURY_LIST"
    order = list(CAT["screens"])
    assert order.index("INJURY_LIST") < order.index("GAME_PREGAME_PIVOT"), \
        "it must stay ahead of GAME_PREGAME_PIVOT"
    assert order[:2] == ["ROSTER_LIST", "INJURY_LIST"], order[:2]


def test_the_injury_list_confirms_only_the_row_it_names(tmp_path):
    """Space is `SELECT VIEW PLAYER CARD` on the selected row, so the row is the label to verify."""
    assert CAT["screens"]["INJURY_LIST"]["confirm_ok"] == ["*"]
    pilot, driver = _pilot(tmp_path, fixture_frame("injury_list"))
    pilot.look()
    assert pilot.highlighted(labels=["J.Coker"]) == "J.Coker"
    pilot.confirm_on("INJURY_LIST", "J.Coker")
    assert driver.presses == ["space"]
    pilot, driver = _pilot(tmp_path, fixture_frame("injury_list"))
    pilot.look()
    with pytest.raises(Stuck):
        pilot.confirm_on("INJURY_LIST", "Derrick Brown")      # a player who is not the selected row
    assert driver.keys == []


# ------------------------------------------------- the manage-roster page and its own row limits
def test_the_manage_roster_page_is_named_and_only_two_rows_are_confirmable():
    """HUB_OTHER called three pages the same thing; this one is MANAGE ROSTER (tab row MANAGEROSTER).

    The injury report and, since builder-44, the roster row (whose own label is unreadable while
    it is selected — confirmed from the selection rectangle between its neighbours, proved in
    `tests/test_madden_pilot_rosterlist.py`)."""
    frame = fixture_frame("hub_roster")
    assert frame.has("ADJUST LINEUP") and frame.has("MANAGEROSTER")
    assert classify(frame, CAT) == "HUB_ROSTER"
    assert CAT["screens"]["HUB_ROSTER"]["confirm_ok"] == ["INJURY REPORT", "ROSTER"]
    order = list(CAT["screens"])
    assert order.index("HUB_ROSTER") < order.index("HUB_OTHER") < order.index("HUB_WEEKLY")


def test_the_roster_row_is_not_readable_by_its_label_or_by_the_border_on_it():
    """The measured reason the label reader can never confirm ROSTER: when ROSTER is the selected
    row its own word is not on the frame at all, so `border_highlight` has nothing to anchor on.

    `hub_roster_roster_row` is the live frame captured while ROSTER was selected (the step between
    ADJUST LINEUP and CONTRACTS). builder-44's geometry read is what confirms it, and it is
    deliberately NOT this reader: `tests/test_madden_pilot_rosterlist.py` owns that proof."""
    doc = json.loads((FIXTURES / "hub_roster_roster_row.json").read_text())
    frame = Frame(str(FIXTURES / doc["png"]) if doc.get("png") else None,
                  doc.get("words") or [], doc.get("lines") or [], doc.get("size"))
    assert not frame.has("ROSTER")
    assert border_highlight(frame, ["ROSTER"]) is None
    assert border_highlight(frame, CAT["screens"]["HUB_ROSTER"]["options"]) is None


def test_walking_a_menu_to_a_row_that_never_reads_is_a_stop_with_no_space(tmp_path):
    """`walk_to` fixes the direction and re-reads; a label that never appears sends no key but the
    nav one, and never Space."""
    pilot, driver = _pilot(tmp_path, fixture_frame("hub_roster"))
    pilot.look()
    with pytest.raises(Stuck):
        pilot.walk_to("ROSTER", limit=3)
    assert driver.presses and set(driver.presses) == {"down"}, driver.keys


def test_walking_a_menu_stops_on_the_row_it_reaches(tmp_path):
    """One press at a time, and it stops as soon as the target reads."""
    frames = [fixture_frame("hub_roster")]
    pilot, driver = _pilot(tmp_path, frames)
    pilot.look()
    pilot.walk_to("ADJUST LINEUP", limit=3)      # already selected on this frame
    assert driver.keys == []


# ------------------------- the rail against a contradicting read and a backwards move (audit-c1)
def test_a_backwards_rail_move_is_a_stop_not_a_walk(tmp_path):
    """audit-c1 N4 on `03ce1778`: a Down that moved the rail **up** was accepted as a step.

    The saved frames are the card's own row 3 (0162) and row 2 (0161): one Down from row 3 lands
    on row 2, one row the wrong way. The old walk checked the *size* of the move, not its sign, so
    it kept pressing and burned its whole budget (18 Downs, no Space). Red on the parent.
    """
    pilot, driver = _pilot(tmp_path, [fixture_frame("player_card_rail_row3_0162"),
                                      fixture_frame("player_card_rail_row2_0161")])
    pilot.look()
    assert pilot.rail_selected() == (2, "STATS & CONTRACTS")
    with pytest.raises(Stuck) as stop:
        pilot.rail_walk("EDIT PLAYER")
    assert "wrong way" in str(stop.value), str(stop.value)
    assert driver.presses == ["down"], driver.keys
    assert "space" not in driver.presses


def test_a_border_read_the_rail_contradicts_stops_before_space(tmp_path):
    """audit-c1 N3 on `03ce1778`: the rail used to override a *contradicting* border read.

    case 2 of the auditor's `rail_probe.py`: the label reader says `RELEASE` on 0167 while the rail
    reads `EDIT PLAYER`, and the old fallback took the rail's word and pressed Space. Two reads of
    the same selection disagreeing is a stop with no key. Red on the parent (Space went in).
    """
    pilot, driver = _pilot(tmp_path, fixture_frame("player_card_rail_row8_0167"),
                           highlight_reader=lambda frame, labels, spec: "RELEASE")
    pilot.look()
    assert pilot.rail_selected() == (7, "EDIT PLAYER")
    with pytest.raises(Stuck) as stop:
        pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert "RELEASE" in str(stop.value) and "EDIT PLAYER" in str(stop.value), str(stop.value)
    assert driver.keys == [], driver.keys


def test_the_rail_still_names_a_row_its_label_reader_cannot(tmp_path):
    """The fallback is not removed, only demoted **and** made to prove its name (M-2438 F1).

    With the border read unreadable (0161/0163/0164 wrap their labels onto two OCR lines) the
    outline is the only read there is, so `confirm_on` still takes it — but only for a row whose
    own words sit **inside** the outlined band. On 0167 the band 768-862 carries `EDIT PLAYER`,
    so this is the in-band half and it still presses; the out-of-band half is the next test.
    """
    frame = fixture_frame("player_card_rail_row8_0167")
    pilot, driver = _pilot(tmp_path, frame, highlight_reader=lambda f, labels, spec: None)
    pilot.look()
    assert pilot.rail_selected() == (7, "EDIT PLAYER")
    pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert driver.presses == ["space"], driver.keys


def rail_frame_with_edit_player_moved_out_of_the_band():
    """0167 with `EDIT PLAYER`'s own words moved up into row 2's band, the outline untouched.

    The grid still maps the white outline to row 8 (the PNG is the saved look), and the frame
    still carries the words `EDIT PLAYER` somewhere, so `confirm_needs` passes: this is the exact
    composition where only the band's own reading can tell that the outline is not on that card.
    """
    doc = json.loads((FIXTURES / "player_card_rail_row8_0167.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    words = []
    for word in doc.get("words") or []:
        if str(word.get("text", "")).upper() in ("EDIT", "PLAYER") and 800 < word["box"][1] < 860:
            word = {**word, "box": [word["box"][0], 300, word["box"][2], word["box"][3]]}
        words.append(word)
    return Frame(png, words, doc.get("lines") or [], doc.get("size"))


def test_the_rail_fallback_names_a_row_only_inside_the_outlined_band(tmp_path):
    """audit-c1 M-2438 F1: the outline's row *number* is not a name. With `EDIT PLAYER`'s words
    on the frame but outside the band, `confirm_on` stops with no key.

    Moving those words out leaves the band with **no** words at all, which audit-c1 M-2521's LOW
    now refuses one read earlier ("read no words at all"); the frame is stopped either way, and
    the band never names the row.
    """
    frame = rail_frame_with_edit_player_moved_out_of_the_band()
    assert frame.has("EDIT PLAYER"), "the words are on the frame; only the band lacks them"
    pilot, driver = _pilot(tmp_path, frame, highlight_reader=lambda f, labels, spec: None)
    pilot.look()
    assert pilot.screen == "PLAYER_CARD"
    assert pilot.rail_selected() == (7, "EDIT PLAYER")
    assert pilot.highlighted() is None
    with pytest.raises(Stuck) as stop:
        pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert "read no words at all" in str(stop.value), str(stop.value)
    assert driver.keys == [], driver.keys


def practice_squad_card_frame():
    """The auditor's repro (`ps_repro.py`, `data/audit_reports/audit-c1/cardrail-14adc0b/`).

    Fixture `player_card_rail_row8_0167` with the outlined slot relabelled as the two-line
    practice-squad card measured on Jalen Coker's rail, and `EDIT PLAYER` removed. The PNG still
    shows the row-8 outline, so the grid still calls that row `EDIT PLAYER`.
    """
    doc = json.loads((FIXTURES / "player_card_rail_row8_0167.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    words = [w for w in doc.get("words") or []
             if not (str(w.get("text", "")).upper() in ("EDIT", "PLAYER")
                     and w["box"][0] < 300 and 800 < w["box"][1] < 860)]
    line = max((w.get("line", 0) for w in words), default=0) + 1
    words += [{"text": "MOVE", "box": [58, 812, 20, 10], "line": line},
              {"text": "TO", "box": [80, 812, 18, 10], "line": line},
              {"text": "PRACTICE", "box": [39, 826, 45, 13], "line": line + 1},
              {"text": "SQUAD", "box": [86, 826, 33, 13], "line": line + 1}]
    lines = [ln for ln in (doc.get("lines") or [])
             if (ln if isinstance(ln, str) else ln.get("text")) != "EDIT PLAYER"]
    lines += ["MOVE TO", "PRACTICE SQUAD"]
    return Frame(png, words, lines, doc.get("size"))


def test_the_practice_squad_card_repro_takes_no_space(tmp_path):
    """The audit's repro, pinned: no `EDIT PLAYER` inside the band, a practice-squad card there.

    Red on `1a6517c2`: `rail_selected` said `(7, 'EDIT PLAYER')`, `highlighted()` said
    `EDIT PLAYER` and `confirm_on` pressed Space — a roster move. Green now: the frame is
    PLAYER_CARD, nothing in the band names EDIT PLAYER, and no key is sent.
    """
    frame = practice_squad_card_frame()
    assert not frame.has("EDIT PLAYER") and frame.has("PRACTICE SQUAD")
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    assert pilot.screen == "PLAYER_CARD"
    assert pilot.rail_selected() == (7, "EDIT PLAYER"), "the outline still maps to the 8th row"
    assert pilot.highlighted() is None, "the band does not carry EDIT PLAYER"
    with pytest.raises((Stuck, Forbidden)):
        pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert driver.keys == [], driver.keys


def test_a_transaction_card_inside_the_band_forces_a_stop(tmp_path):
    """M-2438 F1's stop words: PRACTICE SQUAD inside the outlined band is a stop even when
    EDIT PLAYER's own words are on the frame and in the band's row."""
    doc = json.loads((FIXTURES / "player_card_rail_row8_0167.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    line = max((w.get("line", 0) for w in doc.get("words") or []), default=0) + 1
    words = list(doc.get("words") or []) + [
        {"text": "PRACTICE", "box": [39, 812, 45, 13], "line": line},
        {"text": "SQUAD", "box": [86, 812, 33, 13], "line": line}]
    frame = Frame(png, words, doc.get("lines") or [], doc.get("size"))
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    assert pilot.screen == "PLAYER_CARD" and frame.has("EDIT PLAYER")
    assert pilot.rail_selected() == (7, "EDIT PLAYER")
    with pytest.raises(Stuck) as stop:
        pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert "PRACTICE SQUAD" in str(stop.value), str(stop.value)
    assert driver.keys == [], driver.keys


def card_frame_with_band_only(*band_words):
    """0167 with `band_words` as the outlined band's only text and EDIT PLAYER moved out of it.

    The outline is untouched (the PNG is the saved look) and EDIT PLAYER's own words still sit on
    the frame, at row 2's height, so `confirm_needs` passes and the grid still calls the outlined
    row EDIT PLAYER: only the band's own reading can tell which card is under the outline.
    """
    doc = json.loads((FIXTURES / "player_card_rail_row8_0167.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    line = max((w.get("line", 0) for w in doc.get("words") or []), default=0) + 1
    words = [w for w in doc.get("words") or []
             if not (str(w.get("text", "")).upper() in ("EDIT", "PLAYER")
                     and 800 < w["box"][1] < 860)]
    words += [{"text": "EDIT", "box": [45, 300, 26, 12], "line": line + 1},
              {"text": "PLAYER", "box": [75, 300, 41, 12], "line": line + 1}]
    words += [{"text": text, "box": [40 + i * 30, 828, 25, 12], "line": line}
              for i, text in enumerate(band_words)]
    return Frame(png, words, doc.get("lines") or [], doc.get("size")), " ".join(band_words)


@pytest.mark.parametrize("band_words", [
    ("TRADE", "AWAY"),
    ("TRADEAWAY",),                 # the measured lost-space reading of TRADE AWAY
    ("ADD", "TO", "TRADE", "BLOCK"),
    ("ADDTOTRADEBLOCK",),
    ("REMOVE", "AS", "CAPTAIN"),
    ("REMOVEAS", "CAPTAIN"),        # the measured Coker reading of REMOVE AS CAPTAIN
    ("WAIVE",),
    ("CUT",),
    ("PLACE", "ON", "IR"),
    ("PLACE", "PLAYER", "ON", "IR"),
    ("DEMOTE",),
    ("RE-SIGN",),
    ("RESIGN",),                    # the same word with the hyphen lost
])
def test_a_trade_or_roster_card_in_the_band_stops_under_any_border_read(tmp_path, band_words):
    """audit-c1 N1 on `356ce017`: a border misread as EDIT PLAYER used to press Space here.

    The band holds only the transaction card (TRADE AWAY, ADD TO TRADE BLOCK, REMOVE AS CAPTAIN,
    WAIVE, CUT, PLACE ON IR, DEMOTE, RE-SIGN — the words the deny-list was missing), the border
    reader is told to answer EDIT PLAYER, and the frame still carries EDIT PLAYER elsewhere, so
    only the band's own reading can stop the press. Red on `356ce017`: `PRESSED ['space']`.
    """
    frame, band_text = card_frame_with_band_only(*band_words)
    assert frame.has("EDIT PLAYER"), "the words are on the frame; only the band lacks them"
    for reader in ("EDIT PLAYER", None):
        pilot, driver = _pilot(tmp_path, frame,
                               highlight_reader=lambda f, labels, spec, r=reader: r)
        pilot.look()
        assert pilot.screen == "PLAYER_CARD"
        with pytest.raises(Stuck) as stop:
            pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
        assert driver.keys == [], driver.keys
        assert "carries the transaction word" in str(stop.value), (band_text, str(stop.value))


@pytest.mark.parametrize("band_words", [("GOALS",), ("STATS", "&", "CONTRACTS"),
                                        ("VIEW", "IN", "DEPTH", "CHART")])
def test_the_outlined_band_is_an_allow_list_whatever_the_border_reads(tmp_path, band_words):
    """audit-c1 N1's fix, not just its word list: the band is an **allow-list**.

    Delete every transaction word from the frame and the rule still holds: a readable band that
    does not carry EDIT PLAYER's own words takes no Space, whatever the border read says. Before
    the fix the band was only consulted when the border read could not name the label, so an
    injected EDIT PLAYER was enough to press Space over `GOALS`. Red on `356ce017`.
    """
    frame, band_text = card_frame_with_band_only(*band_words)
    pilot, driver = _pilot(tmp_path, frame,
                           highlight_reader=lambda f, labels, spec: "EDIT PLAYER")
    pilot.look()
    assert pilot.screen == "PLAYER_CARD"
    assert pilot.rail_selected() == (7, "EDIT PLAYER"), "the grid still calls the row EDIT PLAYER"
    with pytest.raises(Stuck) as stop:
        pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert "allow-list" in str(stop.value), str(stop.value)
    assert "does not carry 'EDIT PLAYER'" in str(stop.value), str(stop.value)
    assert driver.keys == [], driver.keys


def test_an_outlined_band_that_read_nothing_is_a_stop(tmp_path):
    """audit-c1 M-2521's LOW: an outline **is** found but its band's OCR is empty.

    `rail_band_readable` was only the allow-list's precondition, so a band that read nothing kept
    the older rule: the border read decided, and a border naming EDIT PLAYER from a box *outside*
    the outline pressed Space over a card whose own words were lost. It takes two faults at once,
    but the outline found and unreadable is exactly the case where nothing proves which card it
    is, so it now refuses with no key — 0167 with its band's words stripped and EDIT PLAYER moved
    to y 300 (the border reader is told to answer EDIT PLAYER, so only the band can stop it).
    Red before the fix: `driver.presses == ['space']`.
    """
    from tools.madden_pilot.navigate import rail_band_readable
    from tools.madden_pilot.screens import rail_band as band_of

    frame, _ = card_frame_with_band_only()
    assert frame.has("EDIT PLAYER"), "the words are on the frame, outside the outline"
    spec = CAT["screens"]["PLAYER_CARD"]
    band = band_of(frame, spec["rail"])
    assert band is not None, "the outline is still found on 0167"
    assert not rail_band_readable(frame, spec["rail"], band), "the band's OCR is empty"
    for reader in ("EDIT PLAYER", None):
        pilot, driver = _pilot(tmp_path, frame,
                               highlight_reader=lambda f, labels, s, r=reader: r)
        pilot.look()
        assert pilot.screen == "PLAYER_CARD"
        assert pilot.rail_selected() == (7, "EDIT PLAYER"), "the grid still calls it EDIT PLAYER"
        with pytest.raises(Stuck) as stop:
            pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
        assert "read no words" in str(stop.value), str(stop.value)
        assert driver.keys == [], driver.keys


def test_the_allow_list_still_presses_the_band_that_carries_edit_player(tmp_path):
    """The other half: 0167's own band is written EDIT PLAYER, so the allow-list lets it through.

    Both border reads that may legitimately arrive on that frame press exactly once — including
    the injected EDIT PLAYER — so the rule refuses compositions, not cards.
    """
    frame = fixture_frame("player_card_rail_row8_0167")
    for reader in (None, "EDIT PLAYER"):
        pilot, driver = _pilot(tmp_path, frame,
                               highlight_reader=lambda f, labels, spec, r=reader: r)
        pilot.look()
        pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
        assert driver.presses == ["space"], driver.keys


def test_the_deny_list_still_stops_a_band_that_also_reads_edit_player(tmp_path):
    """Both guards are live, and this is the composition that needs the deny-list.

    A band whose OCR gives EDIT PLAYER *and* TRADE AWAY (a wrapped neighbouring row, a stray
    reading) passes the allow-list and must still be refused: a roster move that also carries the
    words EDIT PLAYER is exactly the case the word list is for. audit-c1's `adv.py` case (i).
    """
    doc = json.loads((FIXTURES / "player_card_rail_row8_0167.json").read_text())
    png = str(FIXTURES / doc["png"]) if doc.get("png") else None
    line = max((w.get("line", 0) for w in doc.get("words") or []), default=0) + 1
    words = list(doc.get("words") or []) + [
        {"text": "TRADE", "box": [40, 790, 26, 12], "line": line},
        {"text": "AWAY", "box": [70, 790, 26, 12], "line": line}]
    frame = Frame(png, words, doc.get("lines") or [], doc.get("size"))
    pilot, driver = _pilot(tmp_path, frame,
                           highlight_reader=lambda f, labels, spec: "EDIT PLAYER")
    pilot.look()
    assert frame.has("EDIT PLAYER"), "EDIT PLAYER is still in the band, so the allow-list passes"
    with pytest.raises(Stuck) as stop:
        pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert "transaction word 'TRADE AWAY'" in str(stop.value), str(stop.value)
    assert driver.keys == [], driver.keys


COKER_CARD_LOOKS = (
    CORPUS / "2026-11-17_074627_tier_t_freshroute" / "steps" / "0038_PLAYER_CARD.json",
    CORPUS / "2026-11-17_playeredit_edit" / "steps" / "0007_PLAYER_CARD.json",
)

@pytest.mark.skipif(not all(p.is_file() for p in COKER_CARD_LOOKS),
                    reason="data/pilot_runs is git-ignored and absent")
@pytest.mark.parametrize("path", COKER_CARD_LOOKS, ids=("freshroute-0038", "playeredit-0007"))
def test_cokers_own_edit_player_card_still_presses(tmp_path, path):
    """The allow-list must not re-refuse a rail the *grid* misnames (audit-c1 N1's own check).

    Coker's seven-card rail puts EDIT PLAYER at k=5, where the catalog's grid names TRADE AWAY, so
    `rail_selected` reads `(5, 'TRADE AWAY')` — but the band under that outline is written EDIT
    PLAYER and the border read names it too. Both of the auditor's live frames must still press
    exactly once; a rule that refused on the row number would break the card the route exists for.
    """
    doc = json.loads(path.read_text())
    png = path.with_suffix(".png")
    frame = Frame(str(png), doc.get("words") or [], doc.get("lines") or [], doc.get("size"))
    pilot, driver = _pilot(tmp_path, frame)
    pilot.look()
    assert pilot.screen == "PLAYER_CARD"
    assert pilot.rail_selected() == (5, "TRADE AWAY"), "the grid misnames Coker's EDIT PLAYER row"
    from tools.madden_pilot.navigate import rail_label_in_band
    from tools.madden_pilot.screens import rail_band as band_of
    spec = CAT["screens"]["PLAYER_CARD"]
    band = band_of(frame, spec["rail"])
    assert rail_label_in_band(frame, spec["rail"], band, "EDIT PLAYER"), band
    pilot.confirm_on("PLAYER_CARD", "EDIT PLAYER")
    assert driver.presses == ["space"], driver.keys


def test_rail_walk_refuses_a_rail_that_is_not_the_catalogued_one(tmp_path):
    """M-2438 F1's layout rule: the card's rail is not fixed per player, so a row that reads as
    another card is a stop **before any key** — never a walk by row count."""
    pilot, driver = _pilot(tmp_path, practice_squad_card_frame())
    pilot.look()
    with pytest.raises(Stuck) as stop:
        pilot.rail_walk("EDIT PLAYER")
    assert "row 8" in str(stop.value) and "not the catalogued one" in str(stop.value), str(stop.value)
    assert "PRACTICE SQUAD" in str(stop.value), str(stop.value)
    assert driver.keys == [], driver.keys


COKER_RAIL = CORPUS / "2026-11-17_playeredit_edit" / "steps" / "0002_PLAYER_CARD.json"


@pytest.mark.skipif(not COKER_RAIL.is_file(),
                    reason="data/pilot_runs is git-ignored and absent")
def test_the_real_coker_card_rail_is_refused_offline(tmp_path):
    """The measured different rail (M-2438 F1): Jalen Coker's seven cards, MOVE TO / PRACTICE
    SQUAD at k=4 (0-based; the fifth row) and EDIT PLAYER at k=5. The catalog's grid cannot name
    that rail, so the walk stops with no key.

    `0002` is the walk's arrival frame; `0006`'s outline is on the practice-squad card itself.
    """
    doc = json.loads(COKER_RAIL.read_text())
    png = doc.get("png") or str(COKER_RAIL.with_suffix(".png"))
    if not Path(png).exists():
        png = str(COKER_RAIL.with_suffix(".png"))
    pilot, driver = _pilot(tmp_path, Frame(png, doc.get("words") or [], doc.get("lines") or [],
                                           doc.get("size")))
    pilot.look()
    assert pilot.screen == "PLAYER_CARD"
    with pytest.raises(Stuck) as stop:
        pilot.rail_walk("EDIT PLAYER")
    assert "not the catalogued one" in str(stop.value), str(stop.value)
    assert "SET AS" in str(stop.value), str(stop.value)
    assert driver.keys == [], driver.keys


def test_hub_roster_highlight_ignores_manage_roster_tab_and_selects_menu_row(tmp_path):
    """M-4138 Finding A / M-4141 / M-4142: Pilot.highlight('ROSTER') on HUB_ROSTER must target the
    left-menu ROSTER row (x~58, y=390), never the top tab bar's MANAGE ROSTER (x=682, y=30), and
    _row_confirm_ok must still confirm ROSTER when its own menu word vanishes while MANAGE ROSTER
    remains readable.
    """
    from tools.madden_pilot.screens import menu_option_box

    base_words = [
        {"text": "GAMEDAY", "box": [240, 30, 120, 48], "line": 0},
        {"text": "WEEKLY", "box": [380, 30, 110, 48], "line": 1},
        {"text": "HUB", "box": [498, 30, 60, 48], "line": 1},
        {"text": "MANAGE", "box": [572, 30, 104, 50], "line": 2},
        {"text": "ROSTER", "box": [682, 30, 110, 50], "line": 2},
        {"text": "ADJUST", "box": [60, 298, 94, 48], "line": 3},
        {"text": "LINEUP", "box": [162, 298, 94, 48], "line": 3},
        {"text": "ROSTER", "box": [58, 390, 104, 52], "line": 4},
        {"text": "CONTRACTS", "box": [58, 482, 144, 48], "line": 5},
        {"text": "DEPTH", "box": [58, 574, 88, 48], "line": 6},
        {"text": "CHART", "box": [152, 574, 88, 48], "line": 6},
        {"text": "TEAM", "box": [58, 666, 76, 48], "line": 7},
        {"text": "SALARY", "box": [140, 666, 98, 48], "line": 7},
        {"text": "INJURY", "box": [58, 758, 94, 48], "line": 8},
        {"text": "REPORT", "box": [158, 758, 98, 48], "line": 8},
        {"text": "TRADE", "box": [58, 850, 86, 48], "line": 9},
        {"text": "TEAM", "box": [58, 942, 76, 48], "line": 10},
        {"text": "SCHEMES", "box": [140, 942, 118, 48], "line": 10},
    ]
    from PIL import Image
    png_on_adjust = tmp_path / "adjust.png"
    img = Image.new("L", (2882, 1623), 20)
    px = img.load()
    # White filled band over ADJUST LINEUP (y=290..356)
    for y in range(290, 356):
        for x in range(48, 300):
            px[x, y] = 240
    img.save(png_on_adjust)

    png_on_roster = tmp_path / "roster.png"
    img2 = Image.new("L", (2882, 1623), 20)
    px2 = img2.load()
    # White filled band over ROSTER (y=382..448)
    for y in range(382, 448):
        for x in range(48, 300):
            px2[x, y] = 240
    img2.save(png_on_roster)

    f_adjust = Frame(str(png_on_adjust), base_words, size=[2882, 1623])
    f_roster = Frame(str(png_on_roster), base_words, size=[2882, 1623])
    spec_hr = CAT["screens"]["HUB_ROSTER"]
    box = menu_option_box(f_adjust, "ROSTER", options=spec_hr["options"], aliases=spec_hr["aliases"])
    assert box == [58.0, 390.0, 104.0, 52.0], box

    pilot, driver = _pilot(tmp_path / "p1", [f_adjust, f_roster])
    pilot.look()
    pilot.highlight("ROSTER")
    assert driver.presses == ["down"], driver.keys

    # Also when ROSTER vanishes from the left menu while MANAGE ROSTER stays in the tab bar,
    # _row_confirm_ok must ignore MANAGE ROSTER and confirm via the selection band between anchors.
    vanished_words = [w for w in base_words if not (w["line"] == 4 and w["text"] == "ROSTER")]
    f_vanished = Frame(str(png_on_roster), vanished_words, size=[2882, 1623])
    pilot2, driver2 = _pilot(tmp_path / "p2", f_vanished)
    pilot2.look()
    assert pilot2._row_confirm_ok("ROSTER", "HUB_ROSTER") is True
    pilot2.highlight("ROSTER")
    assert driver2.presses == [], driver2.keys

    # Check other highlight() callers with duplicate/substring screen text:
    # 1. PAUSE_MENU: SUPER vs SUPER BOWL ticker below
    pause_words = [
        {"text": "RESUME", "box": [100, 100, 100, 30], "line": 0},
        {"text": "SUPER", "box": [100, 200, 100, 30], "line": 1},
        {"text": "QUIT", "box": [100, 300, 60, 30], "line": 2},
        {"text": "GAME", "box": [168, 300, 60, 30], "line": 2},
        {"text": "SUPER", "box": [600, 50, 90, 24], "line": 3},
        {"text": "BOWL", "box": [700, 50, 80, 24], "line": 3},
    ]
    f_pause = Frame(None, pause_words, size=[1920, 1080])
    assert menu_option_box(f_pause, "SUPER", options=CAT["screens"]["PAUSE_MENU"]["options"]) == [100.0, 200.0, 100.0, 30.0]

    # 2. HUB_OPTIONS: OPTIONS tab vs GAME OPTIONS menu row
    opt_words = [
        {"text": "OPTIONS", "box": [1100, 30, 110, 30], "line": 0},
        {"text": "USER", "box": [43, 255, 60, 20], "line": 1},
        {"text": "SETTINGS", "box": [110, 255, 90, 20], "line": 1},
        {"text": "LEAGUE", "box": [43, 317, 80, 21], "line": 2},
        {"text": "SETTINGS", "box": [130, 317, 90, 21], "line": 2},
        {"text": "GAME", "box": [43, 369, 60, 21], "line": 3},
        {"text": "OPTIONS", "box": [110, 369, 90, 21], "line": 3},
    ]
    f_opt = Frame(None, opt_words, size=[1920, 1080])
    assert menu_option_box(f_opt, "GAME OPTIONS", options=CAT["screens"]["HUB_OPTIONS"]["options"]) == [43.0, 369.0, 157.0, 21.0]

    # 3. FRANCHISE_LANDING (horizontal): CREATE / LOAD
    land_words = [
        {"text": "CONTINUE", "box": [172, 866, 103, 24], "line": 0},
        {"text": "CREATE", "box": [607, 854, 65, 24], "line": 1},
        {"text": "/", "box": [674, 854, 8, 24], "line": 1},
        {"text": "LOAD", "box": [684, 854, 40, 24], "line": 1},
        {"text": "SEARCH", "box": [1042, 855, 60, 21], "line": 2},
    ]
    f_land = Frame(None, land_words, size=[1920, 1080])
    assert menu_option_box(f_land, "CREATE / LOAD", options=CAT["screens"]["FRANCHISE_LANDING"]["options"], nav="horizontal") == [607.0, 854.0, 117.0, 24.0]

    # Real item7_r2 trace frames when data/pilot_runs is present:
    r2_dir = CORPUS / "2026-12-08_cpu_ocr_item7_r2" / "steps"
    if (r2_dir / "0019_HUB_ROSTER.json").is_file():
        d19 = json.loads((r2_dir / "0019_HUB_ROSTER.json").read_text())
        fr19 = Frame(str(r2_dir / "0019_HUB_ROSTER.png"), d19["words"], d19["lines"])
        assert menu_option_box(fr19, "ROSTER", options=spec_hr["options"], aliases=spec_hr["aliases"]) == [58.0, 390.0, 100.0, 50.0]
        p_real, d_real = _pilot(tmp_path / "p_real", [fr19, f_roster])
        p_real.look()
        p_real.highlight("ROSTER")
        assert d_real.presses == ["down"], d_real.keys


def test_player_card_rail_scales_to_2882x1623_synthetic_and_real_corpus(tmp_path):
    """M-4138 Finding B / M-4141 / M-4142: rail_band, rail_layout_refusal, rail_selected, and
    rail_walk scale 1080p rail geometry to frame size (2882x1623) while ignoring off-height blocks.
    """
    from PIL import Image
    from tools.madden_pilot.navigate import rail_layout_refusal
    from tools.madden_pilot.screens import rail_band as band_of

    w, h = 2882, 1623
    sy = h / 1080.0
    png = tmp_path / "card_2882.png"
    img = Image.new("L", (w, h), 20)
    px = img.load()
    # Scaled GOALS outline at 2882x1623: rows 198..340 (143 px tall) inside scaled x=[30, 218]
    for y in range(198, 341):
        px[38, y] = 240
        px[205, y] = 240
    for x in range(38, 206):
        px[x, 198] = 240
        px[x, 340] = 240
    # Spurious 120-px solid white block at y=1419..1538 (like item7_r5): must NOT confuse rail_band
    for y in range(1419, 1539):
        for x in range(0, 250):
            px[x, y] = 240
    img.save(png)

    words = [
        {"text": "PLAYER", "box": [248, 482, 136, 36], "line": 0},
        {"text": "PROFILE", "box": [392, 482, 142, 36], "line": 0},
        {"text": "GOALS", "box": [94, 278, 60, 36], "line": 1},
        {"text": "VEW", "box": [62, 406, 34, 34], "line": 2},
        {"text": "INDEPTH", "box": [102, 406, 72, 34], "line": 2},
        {"text": "CHART", "box": [92, 430, 50, 30], "line": 3},
        {"text": "STATS", "box": [84, 542, 50, 34], "line": 4},
        {"text": "&", "box": [140, 542, 10, 34], "line": 4},
        {"text": "CONTRACTS", "box": [62, 562, 108, 34], "line": 5},
        {"text": "REMOVE", "box": [78, 678, 56, 34], "line": 6},
        {"text": "AS", "box": [140, 678, 22, 34], "line": 6},
        {"text": "CAAPTAIN", "box": [80, 700, 78, 34], "line": 7},
        {"text": "ADD", "box": [60, 815, 34, 34], "line": 8},
        {"text": "TO", "box": [100, 815, 22, 34], "line": 8},
        {"text": "TRADE", "box": [122, 815, 50, 34], "line": 8},
        {"text": "BLOCK", "box": [94, 841, 46, 28], "line": 9},
        {"text": "TRADE", "box": [70, 963, 54, 36], "line": 10},
        {"text": "AWAY", "box": [124, 963, 48, 36], "line": 10},
        {"text": "RELEASE", "box": [88, 1097, 66, 38], "line": 11},
        {"text": "EDIT", "box": [74, 1235, 32, 36], "line": 12},
        {"text": "PLAYER", "box": [116, 1235, 50, 36], "line": 12},
    ]
    frame = Frame(str(png), words, size=[w, h])
    spec_pc = CAT["screens"]["PLAYER_CARD"]
    assert abs(sy - 1.502777) < 1e-4
    assert band_of(frame, spec_pc["rail"]) == (198, 340)
    assert rail_layout_refusal(frame, spec_pc) is None
    pilot, _ = _pilot(tmp_path / "syn", frame)
    pilot.look()
    assert pilot.rail_selected() == (0, "GOALS")

    # Real 2882x1623 corpus frames from item7_r5 and item7_r6 when data/pilot_runs is present:
    r5_card = CORPUS / "2026-12-08_cpu_ocr_item7_r5" / "steps" / "0002_PLAYER_CARD.json"
    if r5_card.is_file():
        d5 = json.loads(r5_card.read_text())
        f5 = Frame(str(r5_card.with_suffix(".png")), d5["words"], d5["lines"])
        assert band_of(f5, spec_pc["rail"]) == (198, 340)
        assert rail_layout_refusal(f5, spec_pc) is None
        p5, _ = _pilot(tmp_path / "r5", f5)
        p5.look()
        assert p5.rail_selected() == (0, "GOALS")

    r6_dir = CORPUS / "2026-12-08_cpu_ocr_item7_r6" / "steps"
    r6_cards = [r6_dir / f"000{k}_PLAYER_CARD.json" for k in range(1, 9)]
    if all(p.is_file() for p in r6_cards):
        frames6 = []
        for p in r6_cards:
            dk = json.loads(p.read_text())
            frames6.append(Frame(str(p.with_suffix(".png")), dk["words"], dk["lines"]))
        p6, d6 = _pilot(tmp_path / "r6", frames6)
        p6.look()
        assert p6.rail_selected() == (0, "GOALS")
        p6.rail_walk("EDIT PLAYER")
        assert p6.rail_selected() == (7, "EDIT PLAYER")
        p6.confirm_on("PLAYER_CARD", "EDIT PLAYER")
        assert d6.presses == ["down"] * 7 + ["space"], d6.keys


