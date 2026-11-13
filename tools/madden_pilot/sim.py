"""Facts about a sim frame, and the steering predicates that can be decided from it.

`/steer` (`.claude/skills/steer/SKILL.md`) states the rules; this module is the part of them
that needs no judgement at all — the things that are simply true of one captured frame, so a
job can decide them without the model in the loop:

* **which sim screen is up** (`sim_view`) — the menu, the jump-forward list, the play-mode
  chooser, the live sim view, the pause menu, a penalty banner — matched on the words those
  screens print, and on where those words sit: the research stack prints its own lines
  (`MU CHANNEL STARTUP PROBE`, `THEME NORMAL`, `CBS layout flag`) into every frame it saves, so a
  whole-frame word test reads the overlay as football (audit F1/F7, 2026-11-13);
* **whether SUPER SIM is reachable** (`pause_menu_has_supersim`, `paused_mid_play`) — JR's rule:
  the sim menu only exists *between* plays, so a pause menu without the row means the pause
  landed during a play;
* **whose ball it is** (`possession_side`) — the `1ST & xx` marker sits over the possessing
  team's side of the scorebug (JR);
* **the sim speed** (`sim_speed`) — the footer's `SPEED: FAST|NORMAL|SLOW`;
* **whether a frame is usable at all** (`ocr_looks_empty`) — Windows OCR returns an empty word
  list at random, and two of those frames stopped `watch-game --to halftime` on 2026-11-13;
* **whether the clock has settled** (`clock_stable`) and **what the next sim step may be**
  (`sim_step_for`) — the crossing rule: a coarse sim that can reach a quarter boundary must not
  be pressed inside the last minute.

Everything here reads a `screens.Frame` (or its `.words`) and returns a value; nothing presses
a key, opens the game or calls a model. `read_game_clock` stays where it is (`jobs.py`), because
the clock rules already live there.
"""
from __future__ import annotations

import re

from tools.madden_pilot.screens import TICKER_TOP, _frame_size, norm

SIM_MENU_ITEMS = ("CUSTOM PLAY OPTIONS", "JUMP TO NEXT PLAY", "JUMP FORWARD")
JUMP_ITEMS = ("CHANGE OF POSSESSION", "NEXT QUARTER", "END OF GAME")
PLAY_MODE_ITEMS = ("PLAY KEY MOMENTS", "PLAY FULL GAME", "PLAY ALL OFFENSE", "PLAY ALL DEFENSE")

STOP_BEFORE_S = 30          # JR: play-by-play from here, never a coarse sim
SMALL_ONLY_S = 90           # from here only one play per press, whatever quarter it is
EMPTY_WORDS = 3             # a usable frame has more words than this
OVERTIME_QUARTER = 5        # `jobs.read_game_clock` says "OT"; the sim counts it as Q5
# The scorebug's `1ST & xx` marker sits at y 864-867 of 1080 (0.80) in every one of the v0.43
# captures; the play-history rows top out at y 670 (0.62) and the pause stats at y 288 (0.27).
SCOREBUG_TOP = 0.75         # the marker's band, as a fraction of the frame height
FOOTER_TOP = 0.75           # the sim footer's `SPEED: FAST` (y 889 of 1080), same units
BANNER_WORDS = 4            # a banner is a short OCR line, never a paragraph

DOWN_RE = re.compile(r"^(?:1ST|2ND|3RD|4TH)$", re.IGNORECASE)
SPEED_RE = re.compile(r"SPEED\s*:?\s*(FAST|NORMAL|SLOW)", re.IGNORECASE)
SUPERSIM_RE = re.compile(r"\bSUPER(?:\s*SIM)?\b")
_AMP = "&"

# The research stack's overlay, which ships in every captured frame (`tests/fixtures/pilot_sim/`):
# `CBS layout flag` (3 of the 4 real fixtures), `MU CHANNEL STARTUP PROBE` / `CHANNELSTARTUP+ROBE`,
# `THEME NORMAL`. None of these words is football (audit F1, 2026-11-13).
OVERLAY_WORDS = frozenset({"CBS", "LAYOUT", "PROBE", "CHANNELSTARTUP", "THEME", "CHAN", "MU"})
# The overlay's kickoff rows (`KICKOFF LEFT`, `KICKOFF NORMAL`, `KICKOFF MIDDLE`, `KICKOFF RIGHT`)
# are alignment probes, not the pre-snap KICKOFF banner. `screens.py` draws the same line for its
# catalog: a ticker that mentions KICKOFF is not the banner either (audit F4).
KICKOFF_ALIGNMENT_WORDS = frozenset({"LEFT", "RIGHT", "MIDDLE", "NORMAL", "CENTER", "CENTRE"})


def _words(frame):
    return list(getattr(frame, "words", []) or [])


def _text(word) -> str:
    return str(word.get("text", "") if isinstance(word, dict) else word)


def _word_lines(frame):
    """The frame's words grouped into OCR lines, in OCR order, boxes included."""
    groups = {}
    for i, word in enumerate(_words(frame)):
        key = word.get("line", i) if isinstance(word, dict) else i
        groups.setdefault(key, []).append(word)
    return list(groups.values())


def _line_text(words) -> str:
    return norm(" ".join(_text(w) for w in words))


def _boxes(words):
    return [w["box"] for w in words
            if isinstance(w, dict) and w.get("box") and len(w.get("box")) == 4]


def _in_band(words, top, bottom, height) -> bool:
    """True when every boxed word sits inside [top, bottom) of the frame height.

    A word with no box, or a frame whose size cannot be read at all, cannot be placed, so it
    passes: this filter only ever rejects evidence it can prove is in the wrong band.
    """
    boxes = _boxes(words)
    if not boxes or not height:
        return True
    centres = [float(b[1]) + float(b[3]) / 2 for b in boxes]
    return top * height <= min(centres) and max(centres) < bottom * height


def _banner_line(frame, word: str, reject_words=OVERLAY_WORDS, limit: int = BANNER_WORDS) -> bool:
    """True when `word` starts a short OCR line that is a real banner, not the overlay.

    The overlay's own lines start with another word (`CBS layout flag`, `MU CHANNEL STARTUP
    PROBE`), so this rejects them by construction, and `reject_words` names the overlay
    vocabulary explicitly for the lines that do start with the banner word (`KICKOFF MIDDLE`).
    """
    for group in _word_lines(frame):
        tokens = _line_text(group).split()
        if not tokens or tokens[0] != word or len(tokens) > limit:
            continue
        if any(token in reject_words for token in tokens[1:]):
            continue
        return True
    return False


def _flag_prompt(frame) -> bool:
    """A real flag: an ACCEPT/DECLINE prompt, or a FLAG banner line that is not the overlay.

    `_has(frame, "FLAG")` was the whole test until 2026-11-13, and it matched the string `flag`
    inside `CBS layout flag` — so 3 of the 4 real fixtures read `"penalty"` (audit F1, M-1273).
    """
    if _has(frame, "ACCEPT") and _has(frame, "DECLINE"):
        return True
    return _banner_line(frame, "FLAG")


def _has(frame, phrase) -> bool:
    try:
        return bool(frame.has(phrase))
    except AttributeError:                       # a bare list of words still works
        return str(phrase).upper() in " ".join(
            str(w.get("text", "") if isinstance(w, dict) else w).upper() for w in frame)


def ocr_looks_empty(frame, minimum: int = EMPTY_WORDS) -> bool:
    """True when the frame carries too few words to be a real read (an OCR miss, not a state).

    `look` should re-capture on this rather than classify it: on 2026-11-13 two empty frames
    stopped a `watch-game --to halftime` run on screens that plainly showed their labels.
    """
    return len(_words(frame)) < int(minimum)


def sim_speed(frame) -> str | None:
    """`FAST`, `NORMAL` or `SLOW` from the sim footer, else None.

    The footer reads `SPEED: FAST` but OCR splits it into separate words (often `SPEED:` and
    `FAST` on their own lines). The speed is read from the footer band — y 889 of 1080 in the
    real `sim_live.json` capture — because an overlay or ticker line that says `SPEED NORMAL`
    otherwise wins on OCR order (audit F7, 2026-11-13). A frame whose footer did not OCR at all
    returns None: that is a fact about the frame, not a miss to guess at.
    """
    _, height = _frame_size(frame)
    for group in _word_lines(frame):
        found = SPEED_RE.search(_line_text(group))
        if found and _in_band(group, FOOTER_TOP, TICKER_TOP, height):
            return found.group(1).upper()
    return None


def _marker_candidates(frame):
    """Every down-word + ampersand pair on the frame, in OCR order, each with its joined box."""
    words = _words(frame)
    out = []
    for word in words:
        text = _text(word).strip()
        if not DOWN_RE.match(text):
            continue
        line = word.get("line") if isinstance(word, dict) else None
        amp = None
        for other in words:
            if other is word or not isinstance(other, dict):
                continue
            if line is not None and other.get("line") != line:
                continue
            if _AMP in _text(other):
                amp = other
                break
        if amp is None:
            continue
        pair = ((_boxes([word]) or [None])[0], (_boxes([amp]) or [None])[0])
        boxes = [b for b in pair if b]
        label = f"{text} {_text(amp)}".strip()
        if not boxes:
            out.append({"text": label, "box": None})
            continue
        x = min(float(b[0]) for b in boxes)
        y = min(float(b[1]) for b in boxes)
        right = max(float(b[0]) + float(b[2]) for b in boxes)
        bottom = max(float(b[1]) + float(b[3]) for b in boxes)
        out.append({"text": label, "box": [x, y, right - x, bottom - y]})
    return out


def first_down_marker(frame):
    """The scorebug's `1ST & 25`-style marker's box and text, or None.

    The down word and the ampersand can arrive as separate OCR words on one line, so both are
    looked up and their boxes joined. **Only the marker in the scorebug band counts**: a captured
    frame also carries the play-history rows (`4TH & 12 ON CAR 28` at y 579 of 1080 in
    `game_frame_with_marker.json`) and the pause menu's team stats (`2nd & 2` at y 288 in
    `pause_with_super_sim.json`), and taking the first down-plus-ampersand pair read a history
    row as possession and a pause menu as a live play (audit F2, 2026-11-13). The height comes
    from the frame or, once, from its saved PNG (`screens._frame_size`); with no readable size
    the lowest marker is used, because the scorebug is the bottom one on screen.
    """
    _, height = _frame_size(frame)
    candidates = _marker_candidates(frame)
    placed = [c for c in candidates if c.get("box")]
    if not placed:
        return candidates[0] if candidates else None
    if height:
        for candidate in placed:
            box = candidate["box"]
            centre = float(box[1]) + float(box[3]) / 2
            if SCOREBUG_TOP * height <= centre < TICKER_TOP * height:
                return candidate
        return None
    return max(placed, key=lambda c: float(c["box"][1]))


def possession_side(frame) -> str | None:
    """`"left"` or `"right"`: which half of the scorebug the `1ST & xx` marker sits over.

    JR: "the team with the first-down marker above it has possession." The scorebug puts one
    team on each side of the screen's middle, so the marker's centre decides it without needing
    to read either team's name — against the **frame's** width, from its size or its saved PNG.
    The rightmost OCR word's edge is not the middle: on a 1920-wide capture it read 1463 and
    called a left-half marker `"right"` (audit F2). With no readable width there is no side.
    """
    marker = first_down_marker(frame)
    if not marker or not marker.get("box"):
        return None
    width, _ = _frame_size(frame)
    if not width:
        return None
    centre = float(marker["box"][0]) + float(marker["box"][2]) / 2
    return "left" if centre < width / 2 else "right"


def sim_view(frame) -> str | None:
    """Which in-game sim screen this frame is, matched on the words that screen prints.

    `"play_modes"` (PLAY KEY MOMENTS / PLAY FULL GAME / PLAY ALL OFFENSE / PLAY ALL DEFENSE),
    `"sim_jump"` (CHANGE OF POSSESSION / NEXT QUARTER / END OF GAME), `"sim_menu"`
    (CUSTOM PLAY OPTIONS / JUMP TO NEXT PLAY / JUMP FORWARD), `"sim_live"` (the animating sim
    view with its JUMP TO NEXT PLAY footer), `"pause"` (RESUME + QUIT GAME) or `"penalty"`
    (an ACCEPT/DECLINE prompt, or a FLAG banner line that is not the research overlay). None when
    it is none of them.
    """
    if _has(frame, "PLAY ALL DEFENSE") or _has(frame, "PLAY FULL GAME") or _has(frame, "PLAY KEY MOMENTS"):
        return "play_modes"
    if _has(frame, "CHANGE OF POSSESSION") and _has(frame, "NEXT QUARTER"):
        return "sim_jump"
    if _has(frame, "CUSTOM PLAY OPTIONS") or (_has(frame, "JUMP TO NEXT PLAY") and _has(frame, "JUMP FORWARD")):
        return "sim_menu"
    if _has(frame, "JUMPTONEXTPLAY") or (_has(frame, "JUMP TO NEXT PLAY") and _has(frame, "SPEED")):
        return "sim_live"
    if _has(frame, "RESUME") and _has(frame, "QUIT GAME"):
        return "pause"
    if _flag_prompt(frame):
        return "penalty"
    return None


def pause_menu_has_supersim(frame) -> bool:
    """True when the pause menu shows the SUPER SIM row (OCR often reads only `SUPER`).

    The row is the menu's own: it is a short line in the left half of the frame (`SUPER SIM` at
    x 87 of the real `pause_with_super_sim.json`). A `SUPER` over the ticker or in the research
    overlay is not the row, and matching it read a mid-play pause as a usable one (audit F7,
    2026-11-13).
    """
    width, _ = _frame_size(frame)
    for group in _word_lines(frame):
        text = _line_text(group)
        if not SUPERSIM_RE.search(text) or len(text.split()) > 3:
            continue
        boxes = _boxes(group)
        if boxes and width and min(float(b[0]) + float(b[2]) / 2 for b in boxes) >= width / 2:
            continue
        return True
    return False


def paused_mid_play(frame) -> bool:
    """True for a pause menu **without** SUPER SIM: JR's rule says the pause landed during a play.

    Super Sim only opens between plays, so the fix is resume → let that play end → pause again.
    """
    return sim_view(frame) == "pause" and not pause_menu_has_supersim(frame)


PLAY_CALL_WORDS = ("COACH SUGGESTIONS", "FORMATION", "PERSONNEL GROUP")
PREPLAY_WORDS = ("PREPLAY",)
NOT_IN_GAME_WORDS = ("ADVANCE WEEK", "PLAY SEASON GAME", "CURRENT FRANCHISES", "WEEKLY HUB")


def game_state(frame) -> str | None:
    """Where a frame sits inside the game: one word test, no menu walk and no model.

    `"penalty"` (an ACCEPT/DECLINE prompt, or a FLAG banner line that is not the overlay),
    `"play_call"` (the play-call grid), `"preplay"` (the offence is at the line: the one state
    where a held Space snaps the ball), `"kickoff"` (the KICKOFF banner before the kick), `"live"`
    (the scorebug with a down marker and neither of the above: a play is running or just ended),
    `"cutscene"` (a sparse frame too thin to be any UI — a replay, a broadcast transition, a
    huddle shot) and `"not_in_game"` (a hub, the franchise list). None when nothing matches.

    An **empty** word list is not a cutscene: Windows OCR returns one at random and two of those
    frames stopped `watch-game --to halftime` on 2026-11-13, so zero words means "no read" (audit
    F4). A `KICKOFF` that only appears inside a longer line — a broadcast ticker, the overlay's
    `KICKOFF MIDDLE` alignment rows — is not the banner either (`screens.py`'s own rule).

    The cheap question a steering loop asks most often is "has the play ended?", and
    `framediff.changed(previous_hash, current_hash)` answers it without OCR at all; this is the
    slower confirmation, for when the loop actually has to act.
    """
    if _flag_prompt(frame):
        return "penalty"
    if any(_has(frame, w) for w in PLAY_CALL_WORDS):
        return "play_call"
    if any(_has(frame, w) for w in PREPLAY_WORDS):
        return "preplay"
    if (_banner_line(frame, "KICKOFF", reject_words=KICKOFF_ALIGNMENT_WORDS)
            and not _has(frame, "RESUME")):
        return "kickoff"
    if any(_has(frame, w) for w in NOT_IN_GAME_WORDS):
        return "not_in_game"
    if first_down_marker(frame) is not None:
        return "live"
    if not _words(frame):
        return None                       # an OCR miss, not a state (2026-11-13, F4)
    if ocr_looks_empty(frame):
        return "cutscene"
    return None


def between_plays(frame) -> bool:
    """True when the game will take an in-game press: the play call, or the pre-snap state.

    This is the state SUPER SIM needs (JR: it only opens between plays), so a loop that wants the
    sim waits for this rather than for a clock reading. A penalty is **not** between plays: the
    clock is stopped during one, but the game is still "during" it, and no caller presses a
    football key into a penalty prompt (`/steer`, JR 2026-11-13).
    """
    return game_state(frame) in ("play_call", "preplay")


def clock_stable(before, after) -> bool:
    """True when two reads name the same quarter and second — the ball is between plays.

    Used as the dead-ball gate for "resume, wait for that play to end, pause again"; a missing
    read on either side is not stability.
    """
    if not before or not after:
        return False
    return (before.get("quarter") == after.get("quarter")
            and before.get("seconds") == after.get("seconds"))


def _quarter_of(value):
    """A clock's quarter as a number: `5` for a read of `"OT"`, None when it is unreadable.

    `jobs.read_game_clock` returns the on-screen quarter — `1`-`4`, or the string `"OT"` — so
    `int(clock["quarter"])` raised `ValueError` in overtime until 2026-11-13 (audit F3).
    """
    if value is None or value == "":
        return None
    text = str(value).strip().upper()
    if text in ("OT", "OT5"):
        return OVERTIME_QUARTER
    try:
        return int(text)
    except ValueError:
        return None


def sim_step_for(clock, quarter, stop_before_s: int = STOP_BEFORE_S,
                 small_only_s: int = SMALL_ONLY_S) -> str:
    """What the next sim press may be: `"coarse"`, `"small"` (one play) or `"stop"`.

    The crossing rule from `/steer`: a coarse step (`NEXT QUARTER`, `CHANGE OF POSSESSION`) can
    run through a quarter boundary, and a sim that crosses one never plays the broadcast segment
    that lives there. Inside the last `small_only_s` only one play per press is allowed, and at
    `stop_before_s` the sim stops and the run hands over to live play.

    An unreadable clock or quarter is a stop, never a guess: `quarter=None` used to read as 0 and
    returned `"coarse"` for any clock, and a clock already **past** the target quarter (Q3 with a
    Q2 target) used to return `"coarse"` too — a press with nothing left to sim (audit F3,
    2026-11-13).
    """
    if not clock:
        return "stop"                       # no readable clock: never sim blind
    have, want = _quarter_of(clock.get("quarter")), _quarter_of(quarter)
    if have is None or want is None:
        return "stop"                       # an unreadable quarter is not a licence to sim
    if have > want:
        return "stop"                       # the clock is past the target: nothing left to sim
    if have < want:
        return "coarse"                     # far out: a coarse step cannot skip the target
    seconds = int(clock.get("seconds") or 0)
    if seconds <= int(stop_before_s):
        return "stop"
    if seconds <= int(small_only_s):
        return "small"
    return "coarse"


def facts(frame) -> dict:
    """Every fact this module can read from one frame, for a job's log line or a decision."""
    return {"empty_ocr": ocr_looks_empty(frame), "view": sim_view(frame),
            "state": game_state(frame), "speed": sim_speed(frame),
            "possession": possession_side(frame),
            "marker": (first_down_marker(frame) or {}).get("text"),
            "pause_has_supersim": pause_menu_has_supersim(frame),
            "paused_mid_play": paused_mid_play(frame)}
