"""The steering predicates that need no model: sim screen, possession, speed, crossing rules.

These are the `/steer` rules that can be decided from a single captured frame
(`tools/madden_pilot/sim.py`). The fixtures are real Windows OCR captures from the 2026-11-13
v0.43 halftime run (see `tests/fixtures/pilot_sim/README.md`), overlay garbage included;
the mid-play pause menu has no surviving capture and is built here from the words read on screen.

Every test fails on the parent, where `tools.madden_pilot.sim` does not exist.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.madden_pilot import sim
from tools.madden_pilot.screens import Frame

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pilot_sim"


def frame_from(name: str) -> Frame:
    data = json.loads((FIXTURES / name).read_text())
    return Frame(data.get("png"), data.get("words"), data.get("lines"), data.get("size"))


def frame_of(*words: str, size=(1920, 1080), boxes=None) -> Frame:
    """A frame from bare words; `boxes` maps a word to its [x, y, w, h]."""
    out = []
    for i, w in enumerate(words):
        entry = {"text": w, "line": 0}          # one OCR line, like a real footer or menu row
        if boxes and w in boxes:
            entry["box"] = boxes[w]
        out.append(entry)
    return Frame(None, out, None, size)


def lines_frame(rows, size=(1920, 1080), png=None) -> Frame:
    """A frame whose OCR lines sit where the real captures read them.

    `rows` is [(y, [text | (text, x), ...]), ...]: each row is one OCR line at that y, so a test
    can put an overlay line high on the frame and the footer at y 889 of 1080 (the measured
    position in `sim_live.json`).
    """
    words = []
    for i, (y, items) in enumerate(rows):
        x = 60.0
        for item in items:
            text, at = item if isinstance(item, tuple) else (item, x)
            words.append({"text": text, "line": i,
                          "box": [float(at), float(y), 12.0 * len(text), 22.0]})
            x = float(at) + 12.0 * len(text) + 8.0
    return Frame(png, words, None, size)


# --------------------------------------------------------------- which sim screen is up
def test_the_real_super_sim_menu_is_recognised():
    """This capture's footer did not OCR at all, so the speed is honestly unknown."""
    frame = frame_from("sim_menu.json")
    assert sim.sim_view(frame) == "sim_menu"
    assert sim.sim_speed(frame) is None


def test_the_real_live_sim_view_is_recognised_from_its_footer():
    """OCR drops the spaces in the footer (`JUMPTONEXTPLAY`) and reads `SPEED:` with no value."""
    frame = frame_from("sim_live.json")
    assert sim.sim_view(frame) == "sim_live"
    assert sim.ocr_looks_empty(frame) is False
    # "SPEED:" and "FAST" arrive as separate words, and the overlay's THEME_NORMAL must not win
    assert sim.sim_speed(frame) == "FAST"


def test_the_jump_forward_list_and_the_play_modes_are_told_apart():
    jump = frame_of("CHANGE OF POSSESSION", "NEXT QUARTER", "END OF GAME")
    modes = frame_of("PLAY KEY MOMENTS", "PLAY FULL GAME", "PLAY ALL OFFENSE", "PLAY ALL DEFENSE")
    assert sim.sim_view(jump) == "sim_jump"
    assert sim.sim_view(modes) == "play_modes"


def test_the_real_pause_menu_shows_super_sim():
    frame = frame_from("pause_with_super_sim.json")
    assert sim.sim_view(frame) == "pause"
    assert sim.pause_menu_has_supersim(frame) is True
    assert sim.paused_mid_play(frame) is False


def test_a_pause_menu_without_super_sim_is_a_mid_play_pause():
    """JR's rule: the sim menu only exists between plays, so its absence means a mid-play pause.

    No capture survived (see the fixtures README); these are the words read off the 07:18 frame:
    RESUME, CALL TIMEOUT, CHALLENGE PLAY, CELEBRATIONS, STATS, COACHING, OPTIONS, QUIT GAME.
    """
    frame = frame_of("RESUME", "CALL TIMEOUT", "CHALLENGE PLAY", "CELEBRATIONS",
                     "STATS", "COACHING", "OPTIONS", "QUIT GAME")
    assert sim.sim_view(frame) == "pause"
    assert sim.pause_menu_has_supersim(frame) is False
    assert sim.paused_mid_play(frame) is True


def test_a_penalty_banner_is_its_own_view():
    assert sim.sim_view(frame_of("FLAG", "1ST & 44")) == "penalty"
    assert sim.sim_view(frame_of("PENALTY", "ACCEPT", "DECLINE")) == "penalty"


# --------------------------------------------------------------- possession
def test_possession_follows_the_first_down_marker():
    """JR: the team with the first-down marker above it has possession (scorebug half)."""
    left = frame_of("1ST", "&", "15", boxes={"1ST": [600, 900, 40, 20], "&": [645, 902, 14, 16]})
    right = frame_of("1ST", "&", "15", boxes={"1ST": [1220, 900, 40, 20], "&": [1265, 902, 14, 16]})
    assert sim.possession_side(left) == "left"
    assert sim.possession_side(right) == "right"


def test_the_real_frame_yields_a_marker_and_a_side():
    frame = frame_from("game_frame_with_marker.json")
    marker = sim.first_down_marker(frame)
    assert marker and "&" in marker["text"]
    assert sim.possession_side(frame) in ("left", "right")


def test_no_marker_means_no_possession_answer():
    assert sim.possession_side(frame_of("CAR", "7", "NO", "16")) is None


# --------------------------------------------------------------- empty OCR
def test_an_empty_ocr_frame_is_flagged_not_classified():
    assert sim.ocr_looks_empty(Frame(None, [], None, None)) is True
    assert sim.ocr_looks_empty(frame_of("READY")) is True          # too few words to trust
    assert sim.ocr_looks_empty(frame_of("READY", "VIEW", "EDIT", "BACK")) is False


# --------------------------------------------------------------- the crossing rules
def test_a_coarse_sim_is_refused_inside_the_last_minute():
    """A `CHANGE OF POSSESSION` can run through the boundary, so only one play per press here."""
    clock = {"quarter": 2, "seconds": 70}
    assert sim.sim_step_for(clock, quarter=2) == "small"
    assert sim.sim_step_for({"quarter": 2, "seconds": 25}, quarter=2) == "stop"
    assert sim.sim_step_for({"quarter": 2, "seconds": 240}, quarter=2) == "coarse"
    assert sim.sim_step_for({"quarter": 1, "seconds": 12}, quarter=2) == "coarse"
    assert sim.sim_step_for(None, quarter=2) == "stop"             # never sim blind


def test_an_unreadable_clock_stops_rather_than_guesses():
    assert sim.sim_step_for({}, quarter=2) == "stop"


def test_clock_stability_is_the_dead_ball_gate():
    a = {"quarter": 2, "seconds": 45}
    assert sim.clock_stable(a, dict(a)) is True
    assert sim.clock_stable(a, {"quarter": 2, "seconds": 44}) is False
    assert sim.clock_stable(a, None) is False
    assert sim.clock_stable(None, None) is False


def test_facts_gathers_everything_in_one_call():
    got = sim.facts(frame_from("sim_menu.json"))
    assert set(got) == {"empty_ocr", "view", "state", "speed", "possession", "marker",
                        "pause_has_supersim", "paused_mid_play"}
    assert got["view"] == "sim_menu" and got["speed"] is None


@pytest.mark.parametrize("name", ["sim_menu.json", "sim_live.json", "pause_with_super_sim.json",
                                  "game_frame_with_marker.json"])
def test_every_fixture_parses_and_reports_a_view_or_a_marker(name):
    frame = frame_from(name)
    assert sim.ocr_looks_empty(frame) is False
    assert sim.sim_view(frame) is not None or sim.first_down_marker(frame) is not None


# --------------------------------------------------------------- in game / pre-snap
def test_the_play_call_is_recognised_from_its_own_tabs():
    frame = frame_of("COACH SUGGESTIONS", "FORMATION", "PERSONALITY GROUP", "1ST", "&", "10")
    assert sim.game_state(frame) == "play_call"
    assert sim.between_plays(frame) is True


def test_the_pre_snap_state_is_its_own_state():
    """The offence at the line, hints `Subs` / `Preplay`: the one state a held Space snaps."""
    frame = frame_of("Subs", "Preplay", "1ST", "&", "10")
    assert sim.game_state(frame) == "preplay"
    assert sim.between_plays(frame) is True


def test_a_running_play_is_live_not_a_menu():
    frame = frame_of("1ST", "&", "10", "013.05")          # a down marker, no play-call grid
    assert sim.game_state(frame) == "live"
    assert sim.between_plays(frame) is False


def test_a_cut_scene_is_few_words_and_not_live():
    assert sim.game_state(frame_of("SAINTS")) == "cutscene"
    assert sim.between_plays(frame_of("SAINTS")) is False


def test_the_hub_is_not_in_game():
    assert sim.game_state(frame_of("ADVANCE WEEK", "PLAY SEASON GAME")) == "not_in_game"


def test_a_real_kickoff_frame_is_its_own_state():
    frame = Frame(None, [{"text": "KICKOFF", "line": 0}, {"text": "11:00", "line": 0},
                         {"text": "3RD", "line": 0}], None, (1920, 1080))
    assert sim.game_state(frame) == "kickoff"


# ------------------------------------------- the research overlay is not football (F1, M-1273)
# The stack prints `MU CHANNEL STARTUP PROBE`, `THEME NORMAL` and `CBS layout flag` into every
# frame it captures, so `flag` in `CBS layout flag` read as a penalty banner on 3 of the 4 real
# fixtures. (name -> the view, state and marker each real frame must give.)
PROBE_FIXTURES = {
    "sim_menu.json": ("sim_menu", "live", "1ST &"),
    "sim_live.json": ("sim_live", None, None),
    "game_frame_with_marker.json": ("sim_menu", "live", "1ST &"),
    "pause_with_super_sim.json": ("pause", None, None),
}


@pytest.mark.parametrize("name", sorted(PROBE_FIXTURES))
def test_the_research_overlay_is_never_a_penalty(name):
    """`CBS layout flag` read as a FLAG banner on every fixture that carries the overlay."""
    frame = frame_from(name)
    view, state, marker = PROBE_FIXTURES[name]
    assert sim.sim_view(frame) == view
    assert sim.game_state(frame) == state
    assert sim.between_plays(frame) is False
    assert (sim.first_down_marker(frame) or {}).get("text") == marker


def test_a_play_frame_under_the_overlay_is_live_not_a_penalty():
    """A live frame the overlay sits on: no view matches, and the scorebug still reads live."""
    frame = lines_frame([(122, ["MU", "CHANNEL", "STARTUP", "PROBE"]),
                         (352, ["CBS", "layout", "flag"]),
                         (864, ["1ST", "&", "15"])])
    assert sim.sim_view(frame) is None
    assert sim.game_state(frame) == "live"


def test_a_real_penalty_prompt_and_banner_are_still_penalties():
    prompt = frame_of("PENALTY", "ACCEPT", "DECLINE", "1ST", "&", "10")
    assert sim.game_state(prompt) == "penalty"
    assert sim.sim_view(prompt) == "penalty"
    banner = frame_of("FLAG", "HOLDING", "ON", "OFFENSE")
    assert sim.game_state(banner) == "penalty"
    assert sim.sim_view(banner) == "penalty"


def test_between_plays_is_false_during_a_penalty():
    """A stopped clock during a penalty is still "during", not between plays (JR's /steer rule)."""
    frame = frame_of("FLAG", "1ST & 44")
    assert sim.game_state(frame) == "penalty"
    assert sim.between_plays(frame) is False


# ------------------------------------------- the marker is the scorebug's (F2, M-1273)
def test_the_scorebug_marker_is_the_one_in_the_scorebug_band():
    """The history row `4TH & 12 ON CAR 28` sits at y 579; the scorebug's `1ST &` at y 864."""
    frame = frame_from("game_frame_with_marker.json")
    marker = sim.first_down_marker(frame)
    assert marker["text"] == "1ST &"
    assert marker["box"][1] >= 0.75 * 1080
    assert sim.possession_side(frame) == "left"


def test_the_pause_stats_row_is_not_a_first_down_marker():
    """The pause menu's team stats read `2nd & 2` at y 288: that is not the scorebug."""
    frame = frame_from("pause_with_super_sim.json")
    assert sim.first_down_marker(frame) is None
    assert sim.possession_side(frame) is None


def test_possession_without_a_frame_width_says_nothing():
    """The rightmost word's edge (1463 px of a 1920 capture) is not the frame's middle (F2)."""
    frame = lines_frame([(864, [("1ST", 750.0), ("&", 795.0)]),
                         (1052, [("EST", 1400.0)])], size=None)
    assert sim.first_down_marker(frame)["text"] == "1ST &"
    assert sim.possession_side(frame) is None


# ------------------------------------------- the crossing rules are total (F3, M-1273)
def test_the_overtime_quarter_is_read_not_raised():
    """`jobs.read_game_clock` returns the quarter `"OT"`; it used to raise ValueError here."""
    assert sim.sim_step_for({"quarter": "OT", "seconds": 200}, quarter=4) == "stop"
    assert sim.sim_step_for({"quarter": "OT", "seconds": 45}, quarter="OT") == "small"
    assert sim.sim_step_for({"quarter": "OT", "seconds": 200}, quarter="OT") == "coarse"


def test_a_clock_past_the_target_stops_instead_of_simming():
    """A Q2 target with the clock already in Q3 has nothing left to sim: stop, don't go coarse."""
    assert sim.sim_step_for({"quarter": 3, "seconds": 200}, quarter=2) == "stop"


def test_an_unreadable_quarter_stops_instead_of_guessing():
    """`quarter=None` used to read as 0 and return "coarse" for any clock."""
    assert sim.sim_step_for({"quarter": 2, "seconds": 200}, quarter=None) == "stop"
    assert sim.sim_step_for({"quarter": None, "seconds": 200}, quarter=2) == "stop"


# ------------------------------------------- an OCR miss is not a state (F4, M-1273)
def test_an_empty_word_list_is_not_a_cutscene():
    """Zero words is an OCR miss, not a state: two of those frames stopped --to halftime."""
    blank = Frame(None, [], None, None)
    assert sim.game_state(blank) is None
    assert sim.between_plays(blank) is False


def test_the_play_call_tab_is_personnel_not_personality():
    """The real tab reads `PERSONNEL GROUP` (v0.43 `0001_GAME_PLAY_CALL` capture)."""
    frame = frame_of("PLAYTYPE", "PLAYER", "PERSONNEL", "GROUP", "1ST", "&", "10")
    assert sim.game_state(frame) == "play_call"


def test_a_line_that_mentions_kickoff_is_not_the_kickoff_banner():
    """`screens.py` draws the same line for its catalog: a ticker mention is not a banner."""
    ticker = frame_of("(11:00 Q1)", "KICKOFF", "ON", "CHI", "35", "1ST", "&", "10")
    assert sim.game_state(ticker) == "live"
    # the overlay's own alignment rows (`KICKOFF LEFT` / `NORMAL` / `MIDDLE`) are not a banner
    overlay = frame_of("KICKOFF", "MIDDLE", "3RD", "DOWN", "13", "0:30")
    assert sim.game_state(overlay) != "kickoff"


# ------------------------------------------- the footer is the footer (F7, M-1273)
def test_the_speed_comes_from_the_footer_not_the_overlay():
    """The footer's `SPEED: FAST` sits at y 889 of 1080; an overlay line high up must not win."""
    frame = lines_frame([(165, ["THEME", "SPEED", "NORMAL"]),
                         (889, ["JUMPTONEXTPLAY", "SPEED:", "FAST", "OPTIONS"])])
    assert sim.sim_speed(frame) == "FAST"


def test_super_sim_is_the_menu_row_not_a_ticker_word():
    """The row is short and in the left half; a `SUPER` over the ticker is not the row."""
    ticker = lines_frame([(84, ["RESUME"]), (407, ["QUIT", "GAME"]),
                          (1043, [("SUPER", 1500.0)])])
    assert sim.pause_menu_has_supersim(ticker) is False
    menu = lines_frame([(84, ["RESUME"]), (170, ["SUPER", "SIM"]), (407, ["QUIT", "GAME"])])
    assert sim.pause_menu_has_supersim(menu) is True
