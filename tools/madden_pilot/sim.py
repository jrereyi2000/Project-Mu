"""Facts about a sim frame, and the steering predicates that can be decided from it.

`/steer` (`.claude/skills/steer/SKILL.md`) states the rules; this module is the part of them
that needs no judgement at all — the things that are simply true of one captured frame, so a
job can decide them without the model in the loop:

* **which sim screen is up** (`sim_view`) — the menu, the jump-forward list, the play-mode
  chooser, the live sim view, the pause menu, a penalty banner — matched on the words those
  screens print, which survive the research stack's overlay better than a whole-menu test;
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

SIM_MENU_ITEMS = ("CUSTOM PLAY OPTIONS", "JUMP TO NEXT PLAY", "JUMP FORWARD")
JUMP_ITEMS = ("CHANGE OF POSSESSION", "NEXT QUARTER", "END OF GAME")
PLAY_MODE_ITEMS = ("PLAY KEY MOMENTS", "PLAY FULL GAME", "PLAY ALL OFFENSE", "PLAY ALL DEFENSE")

STOP_BEFORE_S = 30          # JR: play-by-play from here, never a coarse sim
SMALL_ONLY_S = 90           # from here only one play per press, whatever quarter it is
EMPTY_WORDS = 3             # a usable frame has more words than this

DOWN_RE = re.compile(r"^(?:1ST|2ND|3RD|4TH)$", re.IGNORECASE)
SPEED_RE = re.compile(r"SPEED\s*:?\s*(FAST|NORMAL|SLOW)", re.IGNORECASE)
_AMP = "&"


def _words(frame):
    return list(getattr(frame, "words", []) or [])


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
    `FAST` on their own lines), so the words are joined in OCR order before matching. A frame
    whose footer did not OCR at all returns None — that is a fact about the frame, not a miss to
    guess at.
    """
    text = " ".join(str(w.get("text", "") if isinstance(w, dict) else w) for w in _words(frame))
    found = SPEED_RE.search(text)
    return found.group(1).upper() if found else None


def first_down_marker(frame):
    """The `1ST & 25`-style marker's box and text, or None.

    The down word and the ampersand can arrive as separate OCR words on one line, so both are
    looked up and their boxes joined.
    """
    words = _words(frame)
    for word in words:
        text = str(word.get("text", "") if isinstance(word, dict) else word).strip()
        if not DOWN_RE.match(text):
            continue
        line = word.get("line") if isinstance(word, dict) else None
        amp = None
        for other in words:
            if other is word or not isinstance(other, dict):
                continue
            if line is not None and other.get("line") != line:
                continue
            if _AMP in str(other.get("text", "")):
                amp = other
                break
        if amp is None:
            continue
        boxes = [b for b in (word.get("box"), amp.get("box")) if b and len(b) == 4]
        if not boxes:
            return {"text": f"{text} {amp.get('text', '')}".strip(), "box": None}
        x = min(float(b[0]) for b in boxes)
        y = min(float(b[1]) for b in boxes)
        right = max(float(b[0]) + float(b[2]) for b in boxes)
        bottom = max(float(b[1]) + float(b[3]) for b in boxes)
        return {"text": f"{text} {amp.get('text', '')}".strip(),
                "box": [x, y, right - x, bottom - y]}
    return None


def possession_side(frame) -> str | None:
    """`"left"` or `"right"`: which half of the scorebug the `1ST & xx` marker sits over.

    JR: "the team with the first-down marker above it has possession." The scorebug puts one
    team on each side of the screen's middle, so the marker's centre decides it without needing
    to read either team's name.
    """
    marker = first_down_marker(frame)
    if not marker or not marker.get("box"):
        return None
    box = marker["box"]
    centre = float(box[0]) + float(box[2]) / 2
    width = None
    size = getattr(frame, "size", None)
    if isinstance(size, (list, tuple)) and len(size) >= 1:
        try:
            width = float(size[0])
        except (TypeError, ValueError):
            width = None
    if not width:
        xs = [float(w["box"][0]) + float(w["box"][2]) for w in _words(frame)
              if isinstance(w, dict) and w.get("box") and len(w["box"]) == 4]
        width = max(xs) if xs else None
    if not width:
        return None
    return "left" if centre < width / 2 else "right"


def sim_view(frame) -> str | None:
    """Which in-game sim screen this frame is, matched on the words that screen prints.

    `"play_modes"` (PLAY KEY MOMENTS / PLAY FULL GAME / PLAY ALL OFFENSE / PLAY ALL DEFENSE),
    `"sim_jump"` (CHANGE OF POSSESSION / NEXT QUARTER / END OF GAME), `"sim_menu"`
    (CUSTOM PLAY OPTIONS / JUMP TO NEXT PLAY / JUMP FORWARD), `"sim_live"` (the animating sim
    view with its JUMP TO NEXT PLAY footer), `"pause"` (RESUME + QUIT GAME) or `"penalty"`
    (a FLAG banner or an ACCEPT/DECLINE prompt). None when it is none of them.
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
    if _has(frame, "FLAG") or (_has(frame, "ACCEPT") and _has(frame, "DECLINE")):
        return "penalty"
    return None


def pause_menu_has_supersim(frame) -> bool:
    """True when the pause menu shows the SUPER SIM row (OCR often reads only `SUPER`)."""
    return _has(frame, "SUPER SIM") or _has(frame, "SUPER")


def paused_mid_play(frame) -> bool:
    """True for a pause menu **without** SUPER SIM: JR's rule says the pause landed during a play.

    Super Sim only opens between plays, so the fix is resume → let that play end → pause again.
    """
    return sim_view(frame) == "pause" and not pause_menu_has_supersim(frame)


PLAY_CALL_WORDS = ("COACH SUGGESTIONS", "FORMATION", "PERSONALITY GROUP")
PREPLAY_WORDS = ("PREPLAY",)
KICKOFF_WORDS = ("KICKOFF",)
NOT_IN_GAME_WORDS = ("ADVANCE WEEK", "PLAY SEASON GAME", "CURRENT FRANCHISES", "WEEKLY HUB")


def game_state(frame) -> str | None:
    """Where a frame sits inside the game: one word test, no menu walk and no model.

    `"penalty"` (a FLAG banner or an ACCEPT/DECLINE prompt), `"play_call"` (the play-call grid),
    `"preplay"` (the offence is at the line: the one state where a held Space snaps the ball),
    `"kickoff"` (the KICKOFF banner before the kick), `"live"` (the scorebug with a down marker
    and neither of the above: a play is running or just ended), `"cutscene"` (too few words to be
    any UI — a replay, a broadcast transition, a huddle shot) and `"not_in_game"` (a hub, the
    franchise list). None when nothing matches.

    The cheap question a steering loop asks most often is "has the play ended?", and
    `framediff.changed(previous_hash, current_hash)` answers it without OCR at all; this is the
    slower confirmation, for when the loop actually has to act.
    """
    if _has(frame, "FLAG") or (_has(frame, "ACCEPT") and _has(frame, "DECLINE")):
        return "penalty"
    if any(_has(frame, w) for w in PLAY_CALL_WORDS):
        return "play_call"
    if any(_has(frame, w) for w in PREPLAY_WORDS):
        return "preplay"
    if any(_has(frame, w) for w in KICKOFF_WORDS) and not _has(frame, "RESUME"):
        return "kickoff"
    if any(_has(frame, w) for w in NOT_IN_GAME_WORDS):
        return "not_in_game"
    if first_down_marker(frame) is not None:
        return "live"
    if ocr_looks_empty(frame):
        return "cutscene"
    return None


def between_plays(frame) -> bool:
    """True when the game will take an in-game press: the play call, or the pre-snap state.

    This is the state SUPER SIM needs (JR: it only opens between plays), so a loop that wants the
    sim waits for this rather than for a clock reading.
    """
    return game_state(frame) in ("play_call", "preplay", "penalty")


def clock_stable(before, after) -> bool:
    """True when two reads name the same quarter and second — the ball is between plays.

    Used as the dead-ball gate for "resume, wait for that play to end, pause again"; a missing
    read on either side is not stability.
    """
    if not before or not after:
        return False
    return (before.get("quarter") == after.get("quarter")
            and before.get("seconds") == after.get("seconds"))


def sim_step_for(clock, quarter: int, stop_before_s: int = STOP_BEFORE_S,
                 small_only_s: int = SMALL_ONLY_S) -> str:
    """What the next sim press may be: `"coarse"`, `"small"` (one play) or `"stop"`.

    The crossing rule from `/steer`: a coarse step (`NEXT QUARTER`, `CHANGE OF POSSESSION`) can
    run through a quarter boundary, and a sim that crosses one never plays the broadcast segment
    that lives there. Inside the last `small_only_s` only one play per press is allowed, and at
    `stop_before_s` the sim stops and the run hands over to live play.
    """
    if not clock:
        return "stop"                       # no readable clock: never sim blind
    if int(clock.get("quarter") or 0) != int(quarter):
        return "coarse"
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
