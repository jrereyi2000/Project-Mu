"""The pilot: look, press, wait and move between Madden screens (plan section 2.2).

    pilot = Pilot(load_catalog(), run_dir)        # driver defaults to tools.madden_pilot.win
    pilot.goto("HUB_GAMEDAY")
    pilot.confirm_on("HUB_GAMEDAY", "ADVANCE WEEK")

The driver is any object with `call(cmd: list[str]) -> dict` speaking win_agent's commands
(`look --title T --out PNG --ocr`, `key --name K --hold S --times N`). Every look is saved as
run_dir/steps/NNNN_<screen>.png (when the driver wrote it) and .json.

Safety rules:
- Space (keys.select) is only pressed by confirm_on, and only for a label in that screen's
  `confirm_ok` (or a policy given for it), with the highlight on that label when it can be read.
- `forbidden_keys` are never pressed on their screen; a `forbidden` screen stops the run on sight.
- Quitting a franchise (a screen's `quit_guard` label) writes <save>-AUTOSAVE, so it is refused
  unless the loaded franchise starts with TUNE- or allow_quit=True is passed.
Stops (Stuck, Unknown, Forbidden) write run_dir/stop.json and send an ntfy notice first.
"""
import contextlib
import datetime
import json
import os
import shutil
import sys
import time
from collections import deque
from pathlib import Path

from tools.madden_pilot.screens import (UNKNOWN, Frame, _frame_size, border_highlight,
                                        classify, dialog_button_highlight, label_match,
                                        landing_card_highlight, landing_card_read,
                                        menu_option_box, nearest_screens, norm,
                                        rail_band, readable_image, unknown_signature)
from tools.madden_pilot import sim, win

ROOT = Path(__file__).resolve().parents[2]
TITLE = "Madden NFL 27"
TUNE_PREFIX = "TUNE-"
_UNSET = object()
_CLEAR_LOADED_SCREENS = ("FRANCHISE_LIST", "MAIN_MENU", "MAIN_MENU_RAIL", "FRANCHISE_LANDING")

# JR (2026-11-13): in-game a Space TAP only moves the highlight; activation and the snap need a
# HELD press (0.4 s measured). Out of game the 0.08 s tap is right, so the default follows
# the screen. OCR_RETRIES covers Windows OCR returning an empty word list at random.
# JR (2026-11-30): "for both gaps the back button can be hit to get to a known screen". Two measured
# failures on PC-2 that day are the same shape — a flyout that stays up (`ADVANCE_MENU`'s FORCE
# ADVANCE, twice), and a chooser the catalog names but cannot press (`PRACTICE_TYPE`, a known-unknown
# with `policy: wait`). One Back leaves both, so one Back is worth more than a hand-back. Bounded: one
# recovery per screen per run, a whole run may take BACK_RECOVERY_KEEP, and a screen whose spec sets
# `no_back_recovery` never gets one. `ADVANCE_MENU` is named here because JR ruled (M-3116) that its
# Back is acceptable **after** the FORCE ADVANCE Space, which the ordinary confirm block forbids.
BACK_RECOVERY_SCREENS = ("ADVANCE_MENU",)
BACK_RECOVERY_KEEP = 2
# The hubs a `back_to` recovery must reach before the week walk resumes (JR M-3115: a Back on
# PRACTICE_TYPE returns to the weekly hub). A recognised screen that is not one of these is a
# hand-back, never a press (M-3137 N4).
WEEKLY_HUBS = ("HUB_WEEKLY", "HUB_GAMEDAY", "HUB_BYE", "HUB_OTHER", "HUB_OPTIONS", "HUB_ROSTER",
               "HUB_WEEKLY_DRAFT_CARD")
GAME_HOLD_S = 0.4
TAP_HOLD_S = 0.08
OCR_RETRIES = 2
GAME_STATE_SCREENS = ("GAME_PREGAME_PIVOT", "GAME_PREGAME_PRIMETIME",
                      "GAME_PREGAME_READY", "GAME_KICKOFF",
                      "GAME_KICKOFF_RECEIVE", "GAME_PLAY_CALL", "PAUSE_MENU", "SUPERSIM_MENU",
                      "SUPERSIM_JUMP_FORWARD",
                      # 2026-11-13 (M-1284 M4): the three screens the steering wiring added are
                      # in-game too - a tap there only moves a highlight or a sim cursor.
                      "SIM_LIVE", "PENALTY", "GAME_PLAY_MODES")
# GAME_PREGAME_PIVOT is the matchup screen a boot enters the game on: its only control is an
# OCR-less SELECT hint, so a tap there does nothing either (audit-h4 R2/R8, 2026-11-13).
# GAME_PREGAME_PRIMETIME is the same card on a frame where OCR did not read its BACK footer
# (M-1801, 2026-11-16), so it needs the same held press.

# ------------------------------------------------ hash-first looks and unknown screens
# PILOT_SPEED_AND_UNKNOWNS_PLAN §2.3-§2.5. A look whose picture is byte-identical (at the driver's
# 160x90 digest) to the previous one does not need OCR or a PNG write: the previous frame's words
# and classification are exactly what a fresh look would read, so they are reused and the step
# names the frame it repeats (`repeat_of`). HASH_FIRST is the one switch: set it False (or
# MU_PILOT_HASH_FIRST=0) and every look is a full saved OCR look again (plan R1, the spike's answer).
HASH_FIRST = True
HASH_FIRST_ENV = "MU_PILOT_HASH_FIRST"
# How many looks in a row may reuse one frame before a full OCR look is forced anyway: an OCR read
# is not free of risk (a re-read is what notices a misread) and a long frozen wait still ends.
OCR_REUSE_MAX = 3
# A frame the catalog does not recognise, whose picture *and* text have not changed for this long
# and this many looks, is frozen: it will not become a screen by waiting (plan §2.5, R3). 15 s is
# about five times the measured settle time per hop, and the fallback is a stop that presses nothing.
UNKNOWN_FROZEN_S = 15.0
UNKNOWN_FROZEN_MIN_LOOKS = 3


def hash_first_enabled(env=None):
    """Whether a look may reuse the previous picture: `HASH_FIRST`, off when `MU_PILOT_HASH_FIRST=0`.

    Read per look, not once at import, so a session can turn it off for one run (`MU_PILOT_HASH_FIRST=0`)
    without a code change, and a test can prove both directions."""
    env = os.environ if env is None else env
    raw = str(env.get(HASH_FIRST_ENV, "")).strip().lower()
    return bool(HASH_FIRST) and raw not in ("0", "false", "no", "off")


def transport_name():
    """The transport the last driver call used (`win.transport_info`), or None.

    Recorded on every step JSON (`plan §2.3`) and read by `idle` to decide whether a `wait_change` can
    be served at all. A driver that cannot answer reports nothing; it never ends a look."""
    try:
        return (win.transport_info() or {}).get("transport")
    except Exception:                         # noqa: BLE001 - a report never ends a run
        return None


def _add_timing(total, timing):
    """Add a driver's `timing_ms` (`{capture, ocr, save}`) into `total`, ignoring missing parts."""
    if not isinstance(timing, dict):
        return total
    for key in ("capture", "ocr", "save"):
        try:
            total[key] = round(float(total.get(key) or 0.0) + float(timing.get(key) or 0.0), 1)
        except (TypeError, ValueError):
            continue
    return total


def same_option(one, other):
    """One menu row under two labels: SUPER and SUPER SIM are the same catalog option."""
    if label_match(one, other) or label_match(other, one):
        return True
    supers = {"SUPER", "SUPER SIM"}
    return norm(one) in supers and norm(other) in supers


# ------------------------------------------------------ the rail's own words in the band
# `PLAYER_CARD`'s rail is **not fixed per player** (audit-c1 M-2438 F1). The catalog's eight rows
# were measured on Derrick Brown's card; Jalen Coker's card has seven, with MOVE TO / PRACTICE
# SQUAD where the catalog has ADD TO TRADE BLOCK and EDIT PLAYER one row higher
# (`data/pilot_runs/2026-11-17_playeredit_edit/steps/0001-0007`, measured 2026-11-17). The white
# outline proves *where* the selection sits on the grid; only the words inside that outline prove
# *which card* it is. So the outline may name a row only when that row's own label is inside the
# band, and a transaction card inside the band is always a stop: Space there would move the
# player (practice squad, IR, captain, sign, promote, release, trade, waive, cut, demote) instead
# of opening his edit screen. The words are a **guard**, not the only guard: the band is also an
# allow-list (audit-c1 N1 on `356ce017`), so a readable band that does not carry the label presses
# nothing even when the border reader claims it read that label — the deny-list only has to catch
# the readings the allow-list cannot see (a band that reads a transaction card *and* the label, or
# a reading whose words the label does not share).
RAIL_TRANSACTION_WORDS = ("MOVE TO", "PRACTICE SQUAD", "PLACE PLAYER ON IR", "PLACE ON IR",
                          "SET AS CAPTAIN", "REMOVE AS CAPTAIN", "ADD TO TRADE BLOCK",
                          "TRADE AWAY", "TRADEAWAY", "WAIVE", "CUT", "DEMOTE",
                          "SIGN", "RE-SIGN", "RESIGN", "PROMOTE", "RELEASE")
RAIL_WORD_MARGIN = 12       # px the rail's x column is widened for an OCR box's own edges


def rail_band_lines(frame, rail, band):
    """The rail's OCR text inside `band`, one joined string per OCR line, in OCR order.

    A word counts only when its own box lies **wholly inside** the band vertically and inside the
    rail's `x` column, so the card's right-hand text (PLAYER PROFILE, FOCUS: at x 166) is never
    read as a rail row. No pixels are needed: this is the words' own reading, not the outline's.
    """
    if frame is None or band is None:
        return []
    width, _ = _frame_size(frame)
    scale_x = (width / 1920.0) if width else 1.0
    try:
        x_spec = rail.get("x")
        if x_spec is not None:
            x0, x1 = (float(v) * scale_x for v in x_spec[:2])
        else:
            x0, x1 = 0.0, 1e9
        top, bottom = float(band[0]), float(band[1])
    except (TypeError, ValueError):
        return []
    margin = RAIL_WORD_MARGIN * scale_x
    groups = {}
    for word in getattr(frame, "words", None) or []:
        box = word.get("box")
        if not box or len(box) < 4:
            continue
        try:
            left, y, width, height = (float(v) for v in box[:4])
        except (TypeError, ValueError):
            continue
        if y < top or y + height > bottom:
            continue
        if left < x0 - margin or left + width > x1 + margin:
            continue
        groups.setdefault(word.get("line", len(groups)), []).append(word)
    return [" ".join(norm(w.get("text") or "") for w in line).strip() for line in groups.values()]


def _line_has_word(line, word):
    """Whether `word` reads inside one OCR line, whole-word, or with Windows OCR's lost spaces."""
    wanted = norm(word)
    if not wanted:
        return False
    if f" {wanted} " in f" {line} ":
        return True
    if " " not in wanted:
        return False
    compact, flat = wanted.replace(" ", ""), line.replace(" ", "")
    return compact in flat or (len(flat) >= 8 and flat in compact)


def rail_band_word(frame, rail, band, words=RAIL_TRANSACTION_WORDS):
    """The first transaction `words` entry inside the band's rail text, or None."""
    lines = [f" {line} " for line in rail_band_lines(frame, rail, band)]
    for word in words:
        if any(_line_has_word(line, word) for line in lines):
            return word
    return None


def rail_label_in_band(frame, rail, band, label):
    """Whether `label`'s own words read wholly inside the outlined band."""
    for line in rail_band_lines(frame, rail, band):
        if line and (label_match(line, label) or norm(label) in f" {line} "):
            return True
    return False


def rail_band_readable(frame, rail, band):
    """Whether the outlined band read any word at all — the allow-list's own precondition.

    A band that read nothing (no PNG, an outline off the frame, OCR that lost the card) proves
    nothing either way, so `confirm_on` keeps its older rule there: the border read decides. A
    band that *did* read is a positive statement about which card is outlined, and then only a
    label the band itself carries may be pressed (audit-c1 N1 on `356ce017`).
    """
    return any(line.strip() for line in rail_band_lines(frame, rail, band))


def rail_row_reads_as(spec, row, line):
    """Whether a rail row's OCR text is the catalog row, its measured aliases included."""
    text = norm(line)
    if not text:
        return False
    for reading in [row] + list((spec.get("aliases") or {}).get(row) or []):
        if label_match(text, reading) or norm(reading) in text:
            return True
    return False


def rail_layout_refusal(frame, spec):
    """Why the rail's visible labels are not `rail.rows` in order, or None when they are.

    The catalog's grid maps a pixel band to a row *number*; this is the read that says that row
    number still carries the catalog's card on **this** frame. A row with no readable label proves
    nothing either way and is skipped; every row that does read must be its own, in order.
    """
    rail = spec.get("rail") or {}
    rows = list(rail.get("rows") or [])
    if not rows or frame is None:
        return None
    _, frame_height = _frame_size(frame)
    scale_y = (frame_height / 1080.0) if frame_height else 1.0
    try:
        top, pitch = float(rail["top"]) * scale_y, float(rail["pitch"]) * scale_y
        height = float(rail.get("height") or 95) * scale_y
    except (KeyError, TypeError, ValueError):
        return None
    if pitch <= 0:
        return None
    for index, row in enumerate(rows):
        band = (top + pitch * index, top + pitch * index + height - 1)
        text = " ".join(rail_band_lines(frame, rail, band))
        if not text:
            continue
        if not rail_row_reads_as(spec, row, text):
            return (f"the rail's row {index + 1} is outlined at {int(band[0])}-{int(band[1])} but "
                    f"reads {text!r}, not {row!r}: this card's rail is not the catalogued one, so "
                    f"no row is walked and no key is pressed")
    return None


# ------------------------------------------------------- a selected row with no label
# Madden's left-rail menus draw the selection as a white outline (or a light fill) around the
# selected row, and on `HUB_ROSTER` the SELECTED row's own word does not OCR at all (measured
# 2026-11-17 on `data/pilot_runs/2026-11-17_playeredit_list/steps/0013_HUB_ROSTER.json`: the rail
# reads ADJUST LINEUP at y=139 and CONTRACTS at y=265 with nothing in the 52-px row between them).
# `screens.border_highlight` needs the label's own OCR box to anchor on, so it can only answer
# None there. The rectangle itself *is* readable, though: on that frame it is a bright band
# 184-241 px (58 px, one row's height) wholly inside the 126-px gap between the two anchors. The
# rule below reads exactly that and nothing else, so a selection on a NEIGHBOUR cannot be credited
# to the unreadable row: on 0012 and the ring's 0003 (ADJUST LINEUP selected) the same gap holds a
# 18-px sliver of that row's outline, and on 0014 (CONTRACTS selected) a 19-px sliver of its
# fill — both refused by the height rule, and 0015 (no rail row selected) holds nothing at all.

# ------------------------------------------------- a foreign window over the game
# `look` grabs Madden's client rect with mss, so it captures whatever is on top of it. On
# 2026-11-17 four launches handed back `UNKNOWN [MADDEN_LOAD_ART]` (`--load-stall` at 120, 243,
# 182 and 90 s) while the truth was EA's own full-screen `EA Splash Screen` sitting over Madden:
# OCR read the splash's MADDEN 27 promo art, which is the same words the load-art signature
# matches, and behind it the game was at PRESS ANY BUTTON every time
# (`data/pilot_runs/tier-t-unblock-frames/REPORT.md` FINDING 1, frames `01`/`03`/`09`). A frame
# that is another window's picture is no Madden screen at all, so the pilot names the covering
# window instead of blaming the load.
COVER_MIN_FRACTION = 0.5    # a foreign window covering this much of the client area is "covering"
GAME_EXE = "madden27.exe"   # the same filter `jobs._wait_window` and win_agent use


def rect_covered(inner, outer):
    """Fraction (0..1) of rect `inner` that rect `outer` covers; 0.0 for a degenerate rect.

    Rects are `[x, y, w, h]` in screen pixels, which is what win_agent's `windows` reports:
    `GetClientRect` + `ClientToScreen`, so a window's own rect IS its client area and the two are
    comparable without any border arithmetic.
    """
    try:
        ix, iy, iw, ih = (float(v) for v in inner[:4])
        ox, oy, ow, oh = (float(v) for v in outer[:4])
    except (TypeError, ValueError):
        return 0.0
    if iw <= 0 or ih <= 0 or ow <= 0 or oh <= 0:
        return 0.0
    left, top = max(ix, ox), max(iy, oy)
    right, bottom = min(ix + iw, ox + ow), min(iy + ih, oy + oh)
    if right <= left or bottom <= top:
        return 0.0
    return ((right - left) * (bottom - top)) / (iw * ih)


def _style_flag(window, name):
    """One `GWL_*STYLE` value as an int, or 0 when the driver did not report it.

    `win_agent._window_info` records `style` and `exstyle` as hex strings; a test's own window
    dict (and a driver too old to answer) may omit either. A missing style is "no claim", never a
    filter match — the same rule the rest of the probe keeps.
    """
    value = window.get(name)
    try:
        return int(str(value), 16) if isinstance(value, str) else int(value or 0)
    except (TypeError, ValueError):
        return 0


# A window that cannot take a click is not covering Madden, whatever its rect: it is drawn by the
# DWM but nothing can land in it, and Madden's own picture is still what `look` grabs (audit A2
# F3, M-1917). NVIDIA's `NVIDIA GeForce Overlay DT` is exactly that: full-screen, WS_DISABLED
# (`0x9c000000` = WS_POPUP | WS_VISIBLE | WS_DISABLED | WS_CLIPSIBLINGS) **and** layered +
# click-through, so it sat above the game permanently and stopped every changed frame.
WS_DISABLED = 0x08000000           # the window takes no input at all
WS_EX_TRANSPARENT = 0x00000020     # mouse clicks fall through to whatever is underneath
COVER_IGNORED_STYLES = ((WS_DISABLED, "style"), (WS_EX_TRANSPARENT, "exstyle"))


def _not_drawn_over_the_game(window):
    """True when `window` carries a style that says it cannot receive input (an overlay)."""
    return any(_style_flag(window, attr) & flag for flag, attr in COVER_IGNORED_STYLES)


def covering_window(windows, title=TITLE, minimum=COVER_MIN_FRACTION):
    """The foreign top-level window drawn over Madden's client area, or None.

    `windows` is win_agent's `windows` list: every visible top-level window with its title, pid,
    exe and client rect, **in EnumWindows order, which is topmost first**. A window listed before
    the game's own entry is therefore drawn over it; one listed after is behind it and covers
    nothing, however much their rects overlap. The game window itself and any other window of
    Madden's own process are skipped (a game's own hidden/re-created window is not a foreign one),
    as is a minimised window, which the DWM does not draw, and a **disabled or click-through**
    one (`WS_DISABLED`, `WS_EX_TRANSPARENT`): an overlay in that state cannot take a press and
    does not replace Madden's picture (audit A2 F3, M-1917's NVIDIA overlay). A real splash or
    dialog carries neither style, so `EA Splash Screen` is still named.

    The answer is a dict (`title`, `exe`, `pid`, `fraction`, `rect`, `game_rect`) only when the
    overlap reaches `minimum` of the client area — a tooltip, a notification or the taskbar strip
    never does, and a partly-covered frame below the threshold is still read as Madden's own
    (the measured captures are all-or-nothing: a full-screen 2560x1440 Qt splash). None means "no
    window I can name covers the game", never "the picture is fine".
    """
    rows = [w for w in (windows or []) if isinstance(w, dict)]
    if not rows:
        return None
    game, game_index = None, None
    for index, window in enumerate(rows):
        if str(window.get("exe") or "").lower() == GAME_EXE:
            game, game_index = window, index
            break
    if game is None:
        for index, window in enumerate(rows):
            if label_match(window.get("title") or "", title):
                game, game_index = window, index
                break
    if game is None or not game.get("rect"):
        return None                       # no game window in the list: nothing to compare against
    game_pid = game.get("pid")
    game_rect = list(game["rect"])
    for window in rows[:game_index]:      # topmost first: these are drawn ABOVE the game
        if window.get("minimized"):
            continue
        if game_pid is not None and window.get("pid") == game_pid:
            continue                      # the game's own window, not a foreign one
        if _not_drawn_over_the_game(window):
            continue                      # a disabled/click-through overlay: nothing under it
        fraction = rect_covered(game_rect, window.get("rect") or [])
        if fraction >= minimum:
            return {"title": str(window.get("title") or "(untitled window)"),
                    "exe": window.get("exe"), "pid": window.get("pid"),
                    "fraction": round(fraction, 3), "rect": list(window.get("rect") or []),
                    "game_rect": game_rect}
    return None


ROW_BAND_TOLERANCE = 24     # rows the fill and its border parts may be apart and still be one band
ROW_BAND_LOW = 0.6          # a selection band is one row tall: between this much ...
ROW_BAND_HIGH = 1.4         # ... and this much of the anchor pitch (the row between the anchors)
ROW_FILL_COVER = 0.85       # fraction of the anchors' own x-span a selection row must light up
ROW_BRIGHT = 170            # the same white threshold screens.border_highlight uses


def row_band_between(frame, above, below, bright=ROW_BRIGHT, cover=ROW_FILL_COVER,
                     gap=ROW_BAND_TOLERANCE):
    """`(top, bottom)` of the ONE selection rectangle wholly between two rail labels, else None.

    `above` and `below` are the two readable labels with exactly one row between them (the row
    whose own label is gone). The band must lie entirely inside that gap — so a neighbour's top
    or bottom border, which straddles its own label, is never inside — and be one row's height,
    where the pitch is measured from the two anchors themselves (no absolute pixel figure, so it
    holds at another resolution). Anything else — no image, one anchor missing, a gap with two
    bands or a band of the wrong height — returns None, and the caller stops without a key.
    """
    if frame is None or not getattr(frame, "png", None) or not Path(frame.png).exists():
        return None
    a, b = frame.find(above), frame.find(below)
    if not a or not b:
        return None
    top_edge, bottom_edge = float(a[1] + a[3]), float(b[1])
    if bottom_edge <= top_edge:
        return None
    try:
        from PIL import Image
        with Image.open(frame.png) as opened:
            img = opened.convert("L")
            width, height = img.size
            px = img.load()
    except Exception:                      # no image/Pillow: no geometry, so no press
        return None
    x0 = max(0, int(min(a[0], b[0])))
    x1 = min(width, int(max(a[0] + a[2], b[0] + b[2])))
    if x1 - x0 < 8:
        return None
    lit_rows = []
    for row in range(max(0, int(top_edge) + 1), min(height, int(bottom_edge))):
        lit = sum(1 for column in range(x0, x1) if px[column, row] >= bright)
        if lit / (x1 - x0) >= cover:
            lit_rows.append(row)
    bands: list[list[int]] = []
    for row in lit_rows:
        if bands and row - bands[-1][-1] <= gap:
            bands[-1].append(row)
        else:
            bands.append([row])
    if len(bands) != 1:
        return None
    band = bands[0]
    pitch = (bottom_edge - float(a[1])) / 2.0      # one row sits between the two anchors
    tall = band[-1] - band[0] + 1
    if not (ROW_BAND_LOW * pitch <= tall <= ROW_BAND_HIGH * pitch):
        return None
    return band[0], band[-1]


# The tab ring (measured 2026-11-17: GAMEDAY → WEEKLY HUB → MANAGE ROSTER → COACH CENTRAL →
# LEAGUE → OPTIONS). After an in-game `SWITCH TO THIS CHARACTER` a tab press toward MANAGE ROSTER
# registers twice and the page is passed in under 150 ms, and the page cannot be entered again for
# the rest of that loaded session — switching back to the other character did not restore it
# (tier-t-capture, board M-1892 FINDING B). A walk that re-anchors after every press cannot land
# on a page the ring has dropped, so the walk does not try: the supported input is a save whose
# user team is already the target (a separate live session persists one), and the pilot refuses
# to plan the page after a switch it made itself.
#
# The ring's clean-load edge is catalogued: `HUB_WEEKLY` → `HUB_ROSTER` on one `tab_next` (C),
# measured 2026-11-17 (`0148_HUB_WEEKLY` → `0149_HUB_ROSTER`, board M-1928 §5). That is the very
# press this break double-registers, which is why the refusal below gates it too: a plan may
# never use the edge once `user_switched` is set.
MANAGE_ROSTER_SCREENS = ("HUB_ROSTER", "ROSTER_LIST", "INJURY_LIST")
SWITCH_CHARACTER = "SWITCH TO THIS CHARACTER"
# The landing page's CONTINUE resumes whichever franchise was played last (it is the card the
# profile's own last-loaded save fills in), so the pilot's standing rule is that it never guesses:
# it is pressed only when the target is provable, by `continue_proof`'s two reads, and what the hub
# says afterwards is checked by `jobs.verify_continued` (JR approved the guarded press on
# 2026-11-17, board M-1907 option (a); the measured card is in M-1905 FINDING 2).
CONTINUE_SCREEN = "FRANCHISE_LANDING"
CONTINUE_LABEL = "CONTINUE"
TAB_RING_BREAK = (
    "refusing to plan {target} after SWITCH TO THIS CHARACTER: measured 2026-11-17 a tab press "
    "toward MANAGE ROSTER registers twice and the page is passed in under 150 ms, and the loaded "
    "session never lands on it again (M-1892 FINDING B). A save whose user team is already the "
    "target is the supported input — a separate session persists one — not a live switch.")


class PilotStop(Exception):
    """The run stopped; `info` is what was written to stop.json."""
    kind = "Stop"

    def __init__(self, reason, info=None):
        super().__init__(reason)
        self.reason = reason
        self.info = info or {}


class Stuck(PilotStop):
    kind = "Stuck"


class Unknown(PilotStop):
    kind = "Unknown"


class Forbidden(PilotStop):
    kind = "Forbidden"


def send_notice(message, title="Madden pilot"):
    """ntfy through pipeline.notify (as tools/commit_audit.py does); never raises."""
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from pipeline.notify import notify
        notify(message, title=title, priority="high", tags=("warning",))
    except Exception as e:  # a notice never hides the stop itself
        print(f"[pilot] notice not sent: {e}", flush=True)


def _process_check():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from pipeline.gpu_queue import process_check
    return process_check


def loaded_state_path(run_dir):
    """Where the pilot persists the last confirmed franchise tile across CLI processes."""
    override = os.environ.get("MU_PILOT_LOADED_FILE")
    if override:
        return Path(override)
    if win.under_test():
        return Path(run_dir).parent / ".loaded_franchise.json"
    return ROOT / "data" / "pilot_runs" / ".loaded_franchise.json"


_default_loaded_state_path = loaded_state_path


def _madden_identity(process_identity=None):
    if process_identity is not None:
        return process_identity()
    if win.under_test():
        return None
    return _process_check().madden_process_identity()


def write_loaded_franchise(path, tile, process_identity=None):
    """Persist `tile` and the current Madden process identity atomically."""
    if path is None:
        return
    tile_norm = norm(tile or "")
    if not tile_norm:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "tile": tile_norm,
        "time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "process": _madden_identity(process_identity),
    }
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=1))
    tmp.replace(target)


def clear_loaded_franchise(path):
    """Remove any persisted loaded-franchise record."""
    if path is None:
        return
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass


def read_loaded_franchise(path, process_identity=None):
    """Read the persisted franchise tile if it matches the running Madden instance."""
    if path is None:
        return None
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    tile = norm(data.get("tile") or "")
    if not tile:
        return None
    saved_proc = data.get("process")
    current_proc = _madden_identity(process_identity)
    if saved_proc is not None or current_proc is not None:
        if not _process_check().same_process_identity(saved_proc, current_proc):
            return None
    elif not win.under_test():
        return None
    return tile


class Pilot:
    def __init__(self, catalog, run_dir, driver=None, *, title=TITLE, policy=None, unknown_limit=20,
                 stuck_limit=3, highlight_reader=None, sleep=time.sleep, clock=time.monotonic,
                 initial_step=0, initial_last_known=None, initial_loaded_franchise=None,
                 initial_back_cleared=False, initial_back_cleared_on=None,
                 initial_back_recovered=None, initial_back_recoveries=None,
                 initial_week_recoveries=None, initial_back_to_pending=None,
                 loaded_state_path=_UNSET, process_identity=None):
        """policy: {screen: [labels]} extra confirm_ok labels; naming a `forbidden_confirm`
        screen here allows exactly those labels on it. highlight_reader(frame, labels, spec)
        overrides the screenshot reader for 'border' screens (tests).

        The `initial_*` keywords carry a stepped session's own state across CLI invocations
        (plan PILOT_STEP_ADVANCE_PLAN §2.1): the step counter numbers `steps/NNNN_*` on from the
        last call instead of overwriting it, and `last_known`/`loaded_franchise` come back from
        `run_dir/step_state.json`. `initial_back_cleared`/`initial_back_cleared_on` carry the
        confirm's Back block too, so a `step-do confirm` followed by a separate `step-do goto`
        cannot take a Back on the frozen advance frame (audit-cp F1 on `d051c438`, M-2527). Their
        defaults keep a single-process run exactly as it was: step 0, nothing known, nothing
        loaded, Back eligible."""
        if driver is None:
            from tools.madden_pilot import win as driver
        self.catalog = catalog
        self.screens = catalog["screens"]
        self.keys = catalog.get("keys", {})
        self.run_dir = Path(run_dir)
        self.driver = driver
        self.title = title
        # Which box this run is on, resolved once (win.machine_name: `MU_PILOT_MACHINE`, else the
        # host). Every artefact it writes names it — stop.json here, result.json/handback.json in
        # jobs — so a second box's runs can never be read as this one's.
        self.machine = win.machine_name()
        self.policy = policy or {}
        # Tile readings `_walk_to_tile` proved are a save's own tile on this run (M-3085):
        # {tile: [readings]}. Only the CURRENT FRANCHISES walk writes it, and only after its own
        # uniqueness proof, so `highlighted` may return the tile for that reading and nothing else.
        self.tile_aliases = {}
        self.unknown_limit = unknown_limit
        self.stuck_limit = stuck_limit
        self.highlight_reader = highlight_reader
        self.sleep = sleep
        self.clock = clock
        self.step = max(0, int(initial_step or 0))
        self.frame = None
        self.screen = None
        self.last_known = initial_last_known
        self.last_png = None
        self.last_digest = None            # the driver's 160x90 digest of the last picture read
        self.last_png_step = None          # the step whose PNG `frame.png` points at (reuse chain)
        self.reuse_run = 0                 # looks in a row that reused one picture (OCR_REUSE_MAX)
        # The frozen-unknown rule (plan §2.5): the picture/text key being tracked, when it started and
        # how many looks carried it; `_frozen_back_tried` is the one Back a frozen frame may take.
        self._frozen_key = None
        self._frozen_since = None
        self._frozen_looks = 0
        self._frozen_back_tried = False
        # A known-unknown with `policy: wait` has its own clock, separate from `unknown_limit`.
        self._policy_name = None
        self._policy_since = None
        # A caller that times a known-unknown frame itself (`jobs.wait_menu`'s `--load-stall`) can
        # say so, so the catalogued `max_s` does not fire first and lose its evidence (plan S6).
        self._defer_wait = 0
        # A **time** budget for UNKNOWN frames, set by `jobs.patience`: its own `seconds`, not a look
        # count, so an animated unknown's cheap early-returning loops cannot spend a timeout in about
        # half the wall time (audit-c1 L2). None keeps the plain look budget.
        self.unknown_budget_s = None
        self.unknown_budget_since = None
        # `recover_back` is set by `look` when a frozen unknown may take one Back; only the loops that
        # enter `recovering()` act on it, so an ordinary look can never press.
        self.recover_back = False
        # Set by a confirming Space (`_confirm=True`, which includes `dismiss`) and cleared only by
        # the next **fresh** look that recognises a screen other than the one the Space was pressed
        # on: a Back is only ever offered for a frame the pilot reached by waiting, never for one
        # that a confirm just started (an advance or a save transition, audit-c1 M1). `_back_cleared_on`
        # is that pressed-on screen, so a look that still reads it (the menu has not redrawn yet,
        # or a hash-first look reused the very frame) keeps Back off (audit-cp N1 on `1a6517c2`).
        # The stepped engine hydrates both from `step_state.json`, because it builds a fresh Pilot
        # per `step-do` call (audit-cp F1 on `d051c438`).
        self._back_cleared = bool(initial_back_cleared)
        self._back_cleared_on = initial_back_cleared_on
        # Every key this pilot sent, with its wall-clock time (`M-4891`, audit-cp M-4892): the
        # 2026-12-14 load bounced to FRANCHISE_LANDING and then to EXIT MADDEN? with no key the
        # pilot had pressed, and a run's steps held no record to tell a pilot key from a stray one.
        # Each entry also rides on the next step JSON (`_write_step`), and every key is appended to
        # `run_dir/keys.jsonl` as it is sent, so the last press before a stop is never lost.
        self.key_log = []
        self._keys_written = 0
        # JR 2026-11-30: every Back spent on a screen that would not clear, for the receipt, and the
        # screens already recovered from, so one screen never takes two (M-3112 F3). The stepped
        # engine hydrates both from `step_state.json` because it builds a fresh Pilot per call (F8).
        self.back_recoveries = list(initial_back_recoveries or [])
        self._back_recovered = set(initial_back_recovered or ())
        # The advance's week read and branch (M-3112 F7), carried across a stepped run's calls so a
        # hand-back after several `step-do`s still names every one (M-3137 N5).
        self.week_recoveries = list(initial_week_recoveries or [])
        # A catalog entry's `back_to` (PRACTICE_TYPE's `HUB_WEEKLY`, JR M-3115): after a Back is
        # spent on it, the next recognised screen must be a hub, or the run hands back (M-3137 N4).
        # The stepped engine hydrates it from `step_state.json`, because it builds a fresh Pilot per
        # `step-do` call and would otherwise forget which hub the Back was for (M-3157 L2).
        self._back_to_pending = initial_back_to_pending
        self.recovery_ok = False
        self._recovering = 0
        self.unknown_run = 0
        self._landing_2card_seen = None
        self._landing_2card_confirmed = None
        self.cursor = None                 # hint only: never authorizes a press (F7)
        self.process_identity = process_identity
        if loaded_state_path is _UNSET:
            self.loaded_state_path = _default_loaded_state_path(self.run_dir)
        elif loaded_state_path is not None:
            self.loaded_state_path = Path(loaded_state_path)
        else:
            self.loaded_state_path = None
        if initial_loaded_franchise is None and self.loaded_state_path is not None:
            self.loaded_franchise = read_loaded_franchise(
                self.loaded_state_path, process_identity=self.process_identity)
        else:
            self.loaded_franchise = initial_loaded_franchise
        self.allow_quit = False
        # True once THIS pilot has confirmed `SWITCH TO THIS CHARACTER`. It is session state, not
        # a setting: the switch is in memory in the game, so a new process cannot know about one
        # an earlier process made, and the ring break (`TAB_RING_BREAK`) is a property of the
        # loaded session, not of the file.
        self.user_switched = False
        # The read that allowed a CONTINUE press on FRANCHISE_LANDING, once one is made: the job or
        # step that issues it keeps it with the frame so the after-press check can say what it
        # relied on (M-1907 option (a)).
        self.continue_proof_used = None
        (self.run_dir / "steps").mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ basics
    def spec(self, screen=None):
        return self.screens.get(screen or self.screen) or {}

    def key_name(self, key):
        """A logical key (select, back, tab_next...) to the driver's key name."""
        return self.keys.get(key, key)

    def _call(self, cmd):
        try:
            out = self.driver.call(cmd)
        except PilotStop:
            raise
        except Exception as e:
            self.stop(f"driver failed on {cmd[0]}: {e}", Stuck)
        if not isinstance(out, dict) or not out.get("ok", False):
            self.stop(f"driver refused {cmd[0]}: {out}", Stuck)
        return out

    def covered(self):
        """The foreign window drawn over Madden's client area right now, or None.

        A read, never a press: the driver's own `windows` list (win_agent: title, pid, exe and
        client rect, topmost first). Every failure — a driver that cannot answer, a dry run's
        fake, an unreadable list — answers None, because "no readable window list" is not
        evidence that something covers the game, and a cover answer must never be invented.
        """
        try:
            out = self.driver.call(["windows"])
        except Exception:                     # noqa: BLE001 - a probe never ends a run by itself
            return None
        if not isinstance(out, dict) or out.get("ok") is False:
            return None
        try:
            return covering_window(out.get("windows") or [], title=self.title)
        except Exception:                     # noqa: BLE001 - a malformed list is no window list
            return None

    def _covered(self, frame, cover, started_at=None, timing=None):
        """Record a frame that is another window's picture and hand back naming that window.

        The frame is saved (as `NNNN_COVERED.png`/`.json`, so the evidence survives) and then the
        run stops with the window's own title and what to do about it. Nothing is classified, no
        known-unknown signature is read off the picture and `last_known` is left alone: the pixels
        belong to the other window, so every reading of them would be a reading of the wrong thing.
        """
        steps = self.run_dir / "steps"
        dst = steps / f"{self.step:04d}_COVERED.png"
        png = Path(frame.png)
        if png.exists():
            try:
                # A reused frame's PNG belongs to an earlier step: copy it, never move it (plan §2.3).
                if getattr(frame, "reused", False) or png.resolve().parent != steps.resolve():
                    shutil.copyfile(png, dst)
                else:
                    png.replace(dst)
                frame.png = str(dst)
            except OSError:
                pass
        (steps / f"{self.step:04d}_COVERED.json").write_text(json.dumps(
            {"step": self.step, "screen": "COVERED", "png": frame.png, "lines": frame.lines,
             "words": frame.words, "hash": getattr(frame, "hash", None), "cover": cover,
             "t": round(started_at if started_at is not None else time.time(), 3),
             "timing_ms": dict(timing or {"capture": 0.0, "ocr": 0.0, "save": 0.0}),
             "transport": transport_name(),
             "loaded_franchise": self.loaded_franchise}, indent=1))
        self.frame, self.screen, self.last_png = frame, UNKNOWN, frame.png
        who = cover.get("title") or "(untitled window)"
        exe = f" ({cover['exe']})" if cover.get("exe") else ""
        percent = int(round(float(cover.get("fraction") or 0) * 100))
        next_text = (f"close {who}{exe} (or wait for it to finish) and re-run: it, not Madden, is "
                     f"what the frame shows. If it is EA Desktop's launch helper showing an offline "
                     f"notice, dismiss that notice or close the helper, then check EA Desktop's "
                     f"connection — the game behind it was ready. The pilot pressed nothing.")
        self.stop(f"a foreign window covers the game: {who}{exe} covers {percent}% of Madden's "
                  f"client area, so this frame is that window's picture, not Madden's; the pilot "
                  f"pressed nothing more",
                  Stuck, read_signature=False,
                  info_extra={"cover": {**cover, "next": next_text}})

    def look(self, fresh=False):
        """Capture, OCR and classify one frame; saves the step. Returns (frame, screen).
        Stops on a forbidden screen, or after more than unknown_limit UNKNOWN looks in a row
        (unless the last known screen is a video that is being backed through).

        A frame that another window is drawn over is never believed (`COVER_MIN_FRACTION`,
        `covering_window`): the capture is Madden's client rect, so a foreign window on top of it
        supplies the pixels. The probe runs on the two frames where that can happen unseen — one
        that reads UNKNOWN (the measured false `MADDEN_LOAD_ART` hand-backs were a splash's promo
        art) and one whose picture changed (a window that has just appeared over the game) — and
        answers None without a second driver call on a steady run of recognised looks.

        **Hash-first (plan §2.3).** The full look always asks for `--ocr --digest --hash`. When the
        previous picture may be reused (`_reuse_ready`: it carried a digest, its screen is not a game
        state, fewer than `OCR_REUSE_MAX` looks in a row have reused it, `fresh` was not asked for
        and `hash_first_enabled()` is on), one cheap `--digest --no-save` look runs first. An equal
        digest reuses the earlier frame's words and classification and points `frame.png` at the
        earlier PNG — the picture is identical, so every read of it (the border, the cover probe,
        the frozen rule) sees exactly what a fresh OCR would — and the step carries `repeat_of`. A
        differing digest costs one cheap look and then one full one. A cheap look that fails at the
        driver never stops the run: it falls through to the full look.

        **Unknown screens (plan §2.5).** A known-unknown with `policy: handback` stops `Unknown` on
        sight; one with `policy: wait` waits out its own `max_s` instead of the look budget; an
        unrecognised frame with no signature is tracked by (digest, normalised lines) and is frozen
        once that has not changed for `UNKNOWN_FROZEN_MIN_LOOKS` looks and `UNKNOWN_FROZEN_S`
        seconds, which asks for one Back (`recover_back`, when the last known screen says
        `unknown_back` and a recovery loop is running) or stops. A changing UNKNOWN frame keeps
        today's `unknown_limit`/`patience` behaviour.
        """
        previous = self.screen if self.screen is not None else self.last_known
        self.step += 1
        steps = self.run_dir / "steps"
        out_png = steps / f"{self.step:04d}_look.png"
        started_at = time.time()
        timing = {"capture": 0.0, "ocr": 0.0, "save": 0.0}
        digest = None
        repeat_of = None
        frame = None
        if self._reuse_ready(fresh):
            cheap = self._cheap_look(out_png)
            if cheap is not None:
                digest = cheap.get("digest")
                _add_timing(timing, cheap.get("timing_ms"))
                if digest and digest == self.last_digest and self.frame is not None:
                    # Identical picture: the earlier frame's OCR IS this frame's OCR (D4).
                    frame = self.frame
                    frame.reused = True
                    repeat_of = self.last_png_step if self.last_png_step is not None else self.step - 1
                    self.reuse_run += 1
        if frame is None:
            self.reuse_run = 0
            frame, digest = self._capture(out_png, timing)
        classify_started = time.monotonic()
        screen = self.screen if repeat_of is not None else classify(frame, self.catalog)
        timing["classify"] = round((time.monotonic() - classify_started) * 1000.0, 1)
        pending = getattr(self, "_back_to_pending", None)
        if pending:
            if screen in WEEKLY_HUBS:
                self._back_to_pending = None          # the hub the Back had to reach
            elif screen != UNKNOWN:
                # JR M-3115: a Back on a `back_to` screen (PRACTICE_TYPE) has to land on a weekly
                # hub before the week walk resumes. A recognised screen that is not one is a
                # hand-back, not a press (M-3137 N4).
                self._back_to_pending = None
                self.stop(f"one Back from {previous} reached {screen}, not the {pending} hub it must "
                          f"reach, so the week cannot resume: handing back", Stuck)
        if screen == UNKNOWN or screen != previous:
            cover = self.covered()
            if cover:
                self._covered(frame, cover, started_at=started_at, timing=timing)
                return frame, UNKNOWN          # unreachable: `stop` always raises
        if repeat_of is None:
            png = Path(frame.png)
            dst = steps / f"{self.step:04d}_{screen}.png"
            if png.exists():
                try:
                    if png.resolve().parent == steps.resolve():
                        png.replace(dst)
                    else:
                        shutil.copyfile(png, dst)
                    frame.png = str(dst)
                except OSError:
                    pass
        if screen in _CLEAR_LOADED_SCREENS:
            self.loaded_franchise = None
            if self.loaded_state_path is not None and not getattr(self, "dry_run", False):
                clear_loaded_franchise(self.loaded_state_path)
        self._write_step(steps, frame, screen, started_at, timing, repeat_of)
        if screen != self.screen:
            opts = self.spec(screen).get("options") or []
            default = self.spec(screen).get("default")
            self.cursor = opts.index(default) if default in opts else (0 if opts else None)
        self.frame, self.screen, self.last_png = frame, screen, frame.png
        self.last_digest = digest
        if repeat_of is None:
            self.last_png_step = self.step
        if screen == UNKNOWN:
            self._unknown_look(frame, digest, self.clock())
        else:
            self.unknown_run = 0
            self._policy_name, self._policy_since = None, None
            self._forget_frozen()
            self.last_known = screen
            # A recognised screen is a frame the pilot may have waited for: Back eligibility is
            # restored only here, so a confirm that started a transition can never be undone by a
            # Back on the frozen frame it leaves behind (audit-c1 M1). It takes a **fresh** look
            # (never a hash-first reuse, whose picture is the one the Space was pressed on) of a
            # screen **other than** the confirmed-on one: `confirm_on` waits 1.0 s, and Madden often
            # has not drawn the transition yet, so the first look after a Space still reads the menu
            # it was pressed on — restoring Back there would hand the advance's frozen frame the
            # same Back the rule exists to prevent (audit-cp N1 on `1a6517c2`).
            if repeat_of is None and screen != self._back_cleared_on:
                self._back_cleared = False
                self._back_cleared_on = None
            # The time budget starts again at the first UNKNOWN after a recognised screen.
            self.unknown_budget_since = None
            if self.spec(screen).get("forbidden"):
                self.stop(f"forbidden screen {screen}", Forbidden)
        return frame, screen

    def _reuse_ready(self, fresh=False):
        """Whether the previous picture may be reused instead of OCR'd again (plan §2.3).

        Every condition is a safety one: a frame with no digest cannot be proved identical; a game
        state's clocks and scorebug always get fresh OCR; and the in-a-row cap means a run of reused
        frames ends itself, so a misread or a change too small for the 160x90 digest is re-read."""
        if fresh or not hash_first_enabled():
            return False
        if self.frame is None or self.screen is None or not self.last_digest:
            return False
        if self.reuse_run >= OCR_REUSE_MAX:
            return False
        if self.screen in GAME_STATE_SCREENS:
            return False
        if self.screen == UNKNOWN and self.last_known in GAME_STATE_SCREENS:
            return False
        return True

    def _cheap_look(self, out_png):
        """One `--digest --no-save` look: no OCR and no PNG write (plan §2.3). None on any trouble.

        A cheap look is an optimisation, never a frame: a driver that refuses the verb (an older
        agent), a connection that drops, or a reply that is not a dict all fall through to the full
        saved look, so nothing about hash-first can end a run."""
        try:
            out = self.driver.call(["look", "--title", self.title, "--out", str(out_png),
                                    "--digest", "--no-save"])
        except Exception:                     # noqa: BLE001 - an optimisation never ends a run
            return None
        if not isinstance(out, dict) or not out.get("ok", False):
            return None
        return out

    def _capture(self, out_png, timing):
        """One full, saved, OCR'd look; returns `(frame, digest)`. Re-captures an empty OCR read.

        Windows OCR returns an empty word list at random. Classifying that frame reads a screen that
        plainly shows its labels as UNKNOWN — it stopped `watch-game --to halftime` twice on
        2026-11-13 — so an empty read is re-captured, not believed. `--hash` stays the last argument:
        it is the cheap fingerprint that rides along in the same driver call."""
        digest, frame = None, None
        for attempt in range(OCR_RETRIES + 1):
            out = self._call(["look", "--title", self.title, "--out", str(out_png),
                              "--ocr", "--digest", "--hash"])
            _add_timing(timing, out.get("timing_ms"))
            digest = out.get("digest", digest)
            # the driver echoes the path it wrote, possibly in Windows form; prefer the WSL path asked for
            png_path = str(out_png) if out_png.exists() else (out.get("png") or str(out_png))
            frame = Frame(png_path, out.get("words", []), out.get("lines"), out.get("size"))
            frame.hash = out.get("hash")
            frame.ocr_backend = out.get("ocr_backend")
            if not sim.ocr_looks_empty(frame):
                break
            if attempt < OCR_RETRIES:
                self.sleep(0.2)
        return frame, digest

    def _write_step(self, steps, frame, screen, started_at, timing, repeat_of):
        """Write `steps/NNNN_<screen>.json`: the frame, its text, and how this look was served.

        `t` is unix seconds, `timing_ms` the driver's split plus `classify`, `transport` the path the
        driver call took (`daemon`, `bridge`, `spawn`), and `repeat_of` names the step whose PNG and
        OCR a reused look repeated (plan §2.3, D4). A reused look writes no PNG of its own."""
        doc = {"step": self.step, "screen": screen, "png": frame.png, "lines": frame.lines,
               "words": frame.words, "hash": getattr(frame, "hash", None),
               "loaded_franchise": self.loaded_franchise,
               "t": round(started_at, 3), "timing_ms": timing, "transport": transport_name()}
        if repeat_of is not None:
            doc["repeat_of"] = repeat_of
        ocr_backend = getattr(frame, "ocr_backend", None)
        if ocr_backend:
            doc["ocr_backend"] = ocr_backend
        keys = self.key_log[self._keys_written:]
        if keys:
            # The keys sent since the previous look, with their times (M-4891): a step right after
            # a tile's Space names that Space, so a press the pilot did not send can be ruled out.
            doc["keys"] = keys
        self._keys_written = len(self.key_log)
        (steps / f"{self.step:04d}_{screen}.json").write_text(json.dumps(doc, indent=1))

    # ------------------------------------------------------- unknown screens (plan §2.5)
    def _unknown_look(self, frame, digest, now):
        """The UNKNOWN half of `look`: known-unknown policies, then the frozen rule.

        A known-unknown with `policy: handback` stops at once. One with `policy: wait` has its own
        clock (`max_s`) and never counts towards the frozen rule or the look budget, so a load the
        catalog knows is a load gets its measured time instead of 20 looks. Any other UNKNOWN is
        tracked by (digest, normalised lines): unchanged for `UNKNOWN_FROZEN_MIN_LOOKS` looks and
        `UNKNOWN_FROZEN_S` seconds is frozen. A frozen frame takes one Back — only when the last
        known screen opts in (`unknown_back`) and the caller is a recovery loop (`recovering()`) —
        and otherwise stops, carrying `frozen` and the nearest catalog screens for diagnosis.
        Nothing any of this reads can authorize another key: `nearest_screens` only rides on a stop.
        """
        name, entry = unknown_signature(frame, self.catalog)
        policy = (entry or {}).get("policy")
        if policy == "handback":
            self.stop(f"a known-unknown frame ({name}) hands back on sight: nothing can be pressed "
                      f"on it, and waiting would only spend the run's budget",
                      Unknown, info_extra={"unknown_policy": "handback"})
        if policy == "wait":
            if name != self._policy_name or self._policy_since is None:
                self._policy_name, self._policy_since = name, now
            self._forget_frozen()
            self.unknown_run = 0
            max_s = entry.get("max_s")
            if max_s is not None and not self._defer_wait and now - self._policy_since >= float(max_s):
                waited = now - self._policy_since
                why = f"{name} did not clear in {float(max_s):.0f}s (waited {waited:.0f}s)"
                if entry.get("back_on_timeout") and self.back_recover(name, why):
                    # JR 2026-11-30 (M-3115): Back leaves this chooser for the weekly hub, so spend
                    # the one Back and let the caller's next look read where it landed. The press is
                    # made here and **not** followed by a look, so the policy clock restarts without
                    # a nested look and the caller re-routes from a fresh frame (audit-cp M-3112 F2).
                    self._policy_since = now
                    return
                self.stop(f"{name} did not clear after {waited:.0f}s (its catalogued wait is "
                          f"{float(max_s):.0f}s): the frame is still not a screen, so nothing was "
                          f"pressed", Unknown,
                          info_extra={"unknown_policy": "wait", "unknown_waited_s": round(waited, 1)})
            return
        self._policy_name, self._policy_since = None, None
        if entry is not None:
            # A known-unknown without a policy keeps today's budget and never freezes.
            self._forget_frozen()
            self.unknown_run += 1
            self._unknown_budget()
            return
        self._frozen_track(frame, digest, now)
        if self._frozen_ready(now):
            self._frozen_action(frame, now)
            return                             # `_frozen_action` either asked for a Back or stopped
        self.unknown_run += 1
        self._unknown_budget()

    def _unknown_budget(self):
        """The UNKNOWN budget: a time budget when `jobs.patience` set one, else `unknown_limit` looks.

        An animated unknown hands back after its own `seconds` however many looks that took, so a
        loop whose `idle` ends early cannot spend a 60 s timeout in ~31 s (audit-c1 L2). A video
        being backed through (`wait_or_back`) is never stopped by either budget."""
        if self.spec(self.last_known).get("wait_or_back"):
            return
        if self.unknown_budget_s is not None:
            now = self.clock()
            if self.unknown_budget_since is None:
                self.unknown_budget_since = now
            waited = max(0.0, now - self.unknown_budget_since)
            if waited >= float(self.unknown_budget_s):
                self.stop(f"unrecognised screen for {waited:.0f}s", Unknown)
            return
        if self.unknown_run > self.unknown_limit:
            self.stop(f"unrecognised screen for {self.unknown_run} looks", Unknown)

    def _frozen_track(self, frame, digest, now):
        """Track one UNKNOWN frame's picture and text; a change starts the clock again.

        A frame with no digest cannot be proved pixel-identical, so it is never tracked: the frozen
        rule only fires on evidence, and without one the frame keeps today's budget."""
        key = (digest, tuple(getattr(frame, "_norm_lines", ()) or ())) if digest else None
        if key is None:
            self._forget_frozen()
            return
        if key == self._frozen_key:
            self._frozen_looks += 1
            return
        self._frozen_key, self._frozen_since, self._frozen_looks = key, now, 1
        self._frozen_back_tried = False

    def _frozen_ready(self, now):
        """True when the tracked UNKNOWN frame has been unchanged long enough to call it frozen."""
        return (self._frozen_key is not None and self._frozen_since is not None
                and self._frozen_looks >= UNKNOWN_FROZEN_MIN_LOOKS
                and now - self._frozen_since >= UNKNOWN_FROZEN_S)

    def _frozen_action(self, frame, now):
        """One Back for a frozen frame when the catalog allows it, else the frozen stop.

        Back is offered only when the last known screen opts in (`unknown_back`), a recovery loop is
        running, this frozen frame has not had its one Back, **and** no confirming Space has been
        pressed since that screen was read (`_back_cleared`). A confirm starts an advance or a save,
        whose transition frames are static and unrecognised: before this rule one of them took a Back
        into an operation the game had already begun (audit-c1 M1, `jobs._sim_one_week`'s
        `confirm_on("ADVANCE_MENU", …)` then `wait_known`). Nothing can press on a transition now.
        `_back_cleared` survives a look that still reads the confirmed-on screen or a hash-first
        reuse, so the first look after a Space — which often still sees the menu, because Madden has
        not drawn the advance yet — cannot hand the transition its Back (audit-cp N1 on `1a6517c2`)."""
        elapsed = now - self._frozen_since
        if (self.spec(self.last_known).get("unknown_back") and self.recovery_ok
                and not self._frozen_back_tried and not self._back_cleared):
            # `unknown_back` says the last known screen's own Back is catalogued and lands on a known
            # parent; `recovery_ok` says the caller can act on the request. One Back, by the caller.
            self._frozen_back_tried = True
            self.recover_back = True
            return
        self.stop(f"frozen unrecognised screen for {elapsed:.0f}s (no change in picture or text)",
                  Unknown, info_extra={"frozen": True,
                                       "nearest": nearest_screens(frame, self.catalog)[:3]})

    def _forget_frozen(self):
        """Drop the frozen-frame tracking: a different picture, or a recognised screen."""
        self._frozen_key, self._frozen_since, self._frozen_looks = None, None, 0
        self._frozen_back_tried = False

    @contextlib.contextmanager
    def recovering(self):
        """Allow a frozen UNKNOWN to ask for one Back (plan §2.5).

        Only the three loops that can act on it enter this — `goto`, `jobs.wait_known` and
        `jobs.wait_menu` — so every other look (a `confirm_on`'s, a highlight's, a discard's) can
        never set `recover_back`, and nothing outside those loops presses on a frozen frame."""
        self._recovering += 1
        self.recovery_ok = True
        try:
            yield
        finally:
            self._recovering -= 1
            self.recovery_ok = self._recovering > 0

    def take_back(self, wait=1.0):
        """Act on a frozen UNKNOWN's one-Back request. True when a Back was pressed.

        The press goes through `press`, so `forbidden_keys` and the screen's own hold still apply;
        only the loops inside `recovering()` call this."""
        if not self.recover_back:
            return False
        self.recover_back = False
        self.press("back", wait=wait)
        return True

    # ------------------------------------------------------- a screen that will not clear
    def _back_recovery_allowed(self, screen, why=""):
        """Whether one Back may be spent on `screen` now; records the spend when it may.

        JR 2026-11-30 (M-3112 F3): one recovery per screen per run, and at most
        `BACK_RECOVERY_KEEP` a run. A screen whose own spec (or known-unknown entry) sets
        `no_back_recovery` never gets one (F4 — the spec lives under `catalog["screens"]`, which is
        `self.spec`, not the catalog's top level). `ADVANCE_MENU` is the one screen whose Back JR
        ruled acceptable **after** a confirming Space (M-3116, "choose option (b)"); every other
        recovery is refused while that confirm's block is up (`_back_cleared`), because the frame
        may be a transition an advance or a save has already begun (audit-c1 M1, M-3112 F5).
        """
        recovered = getattr(self, "_back_recovered", None)
        if recovered is None:
            recovered = self._back_recovered = set()
        if screen in recovered:
            return False
        if len(getattr(self, "back_recoveries", ()) or ()) >= BACK_RECOVERY_KEEP:
            return False
        entry = self.spec(screen) or ((self.catalog.get("unknowns") or {}).get(screen) or {})
        if entry.get("no_back_recovery"):
            return False
        if screen not in BACK_RECOVERY_SCREENS:
            if not entry.get("back_on_timeout"):
                return False
            if self._back_cleared:
                return False
        recovered.add(screen)
        self.back_recoveries.append({"from": screen, "why": why, "at": round(self.clock(), 1)})
        return True

    def back_recover(self, screen, why=""):
        """One Back on a screen that will not clear; True when it was pressed (JR 2026-11-30).

        The caller looks again itself, so a Back is never followed by a nested `look` (M-3112 F2).
        Every spend is on `back_recoveries`, which `stop()` and the job receipt carry (F7).
        """
        if not self._back_recovery_allowed(screen, why):
            return False
        entry = self.spec(screen) or ((self.catalog.get("unknowns") or {}).get(screen) or {})
        # JR M-3115: a Back on a screen whose entry names `back_to` must be followed by a look that
        # reads that hub before anything else is pressed. `look` enforces it (M-3137 N4).
        self._back_to_pending = entry.get("back_to")
        self.press("back")
        print(f"[pilot] back recovery: {screen} ({why})", flush=True)
        return True

    # -------------------------------------------------- change-driven waits (plan §2.4)
    def idle(self, poll=1.0):
        """Wait up to `poll` seconds, ending as soon as the picture changes (plan §2.4).

        With a digest and a daemon or bridge transport the driver's `wait_change` blocks on the
        picture, so a wait costs one capture instead of a full look; anything else sleeps. It never
        raises: a driver error falls back to `sleep(poll)`. `last_digest` is deliberately **not**
        updated with the changed digest — the next look must see the change and take the full saved
        path, never reuse OCR that belongs to the picture before the change."""
        poll = max(0.0, float(poll))
        digest = self.last_digest
        if digest and transport_name() in ("daemon", "bridge"):
            try:
                out = self.driver.call(["wait_change", "--title", self.title, "--digest", digest,
                                        "--timeout", str(poll)])
            except Exception:                 # noqa: BLE001 - an idle never ends a run
                out = None
            if isinstance(out, dict) and out.get("ok", False):
                return
        self.sleep(poll)

    def hold_for(self, screen=None):
        """The press length this screen needs: 0.4 s in game, the 0.08 s tap elsewhere.

        An UNKNOWN frame is the game unless a menu was the last screen read. A transition, a
        replay, a probe-overlaid frame and the very first look of a session (no `last_known` yet)
        all read as UNKNOWN, and a tap there does nothing, so they keep the held press
        (M-1284 M4; audit-h4 R2/R8, 2026-11-13, where a fresh `Pilot` and one leaving
        GAME_PREGAME_PIVOT still got 0.08). Leaving the game resets `last_known` to a menu, which
        returns it to the tap.
        """
        screen = self.screen if screen is None else screen
        if screen in GAME_STATE_SCREENS:
            return GAME_HOLD_S
        if screen == UNKNOWN and (self.last_known is None
                                  or self.last_known in GAME_STATE_SCREENS):
            return GAME_HOLD_S
        return TAP_HOLD_S

    def _log_key(self, name, hold, times, confirm, out):
        """Record one key the pilot actually sent (`M-4891`, audit-cp M-4892).

        `at` is wall-clock unix seconds and `since` the pilot clock, so a key can be lined up with
        the frame times in the step log; `screen` and `step` name where it went, `times` how many
        presses the driver was asked for, `confirm` a Space/dismiss pressed through `_confirm`, and
        `window_retries` a driver-level re-send. A key at the same moment that is NOT in here was
        not sent by this pilot. A log write never ends a run.
        """
        entry = {"at": round(time.time(), 3), "since": round(self.clock(), 1),
                 "step": self.step, "screen": self.screen, "key": name,
                 "hold": round(float(hold), 3), "times": int(times)}
        if confirm:
            entry["confirm"] = True
        if isinstance(out, dict) and out.get("window_retries"):
            entry["window_retries"] = out["window_retries"]
        self.key_log.append(entry)
        try:
            with (self.run_dir / "keys.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    def press(self, key, hold=None, wait=0.6, times=1, _confirm=False):
        """Press a logical or raw key. Refuses Space outside confirm_on and the current
        screen's forbidden_keys (a Forbidden stop).

        `hold` defaults by screen: `GAME_HOLD_S` (0.4 s) on the in-game screens, where a tap only
        moves the highlight and never activates a row or snaps the ball (JR, 2026-11-13), and the
        0.08 s tap everywhere else.
        """
        if self.screen is None:
            self.look()
        if hold is None:
            hold = self.hold_for()
        name = self.key_name(key)
        spec = self.spec()
        banned = {self.key_name(k).lower() for k in spec.get("forbidden_keys", [])}
        if name.lower() in banned or key.lower() in banned:
            self.stop(f"key {key!r} is forbidden on {self.screen}", Forbidden)
        if name == self.key_name("select") and not _confirm:
            self.stop(f"Space on {self.screen} outside confirm_on", Forbidden)
        if os.environ.get("MU_PILOT_TRACE"):
            print(f"[trace] press {name} hold={hold} times={times} on {self.screen}", flush=True)
        cmd = ["key", "--name", name, "--hold", str(hold), "--times", str(times)]
        if name == self.key_name("select"):
            # The confirming key is never re-sent: the driver retries a press whose window vanished
            # and came back, and that means a load or a mode switch, so the screen this Space was
            # meant for is not the one it would land on (audit-11 F3).
            cmd.append("--no-window-retry")
        if _confirm:
            # Cleared *before* the press is sent, so a press that errors after landing still counts:
            # whatever this Space started, a frozen frame after it never gets a Back (audit-c1 M1).
            # The screen it was pressed on is remembered too: only a fresh look that recognises a
            # different screen restores Back (audit-cp N1 on `1a6517c2`).
            self._back_cleared = True
            self._back_cleared_on = self.screen
        out = self._call(cmd)
        self._log_key(name, hold, times, _confirm, out)
        if out.get("window_retries"):
            # A cursor press that was retried did land on a re-created window: this pilot's idea of
            # the screen and of the highlight are both stale, so re-read before the next action.
            self.screen = None
            self.cursor = None
            self.look()
        if self.cursor is not None and spec.get("highlight") == "ocr_order":
            fwd, back = self._nav_keys(spec)
            n = len(spec.get("options") or [])
            if name == fwd:
                self.cursor = min(n - 1, self.cursor + times)
            elif name == back:
                self.cursor = max(0, self.cursor - times)
        self.sleep(wait)

    def wait_for(self, screens, timeout=10, poll=1.0):
        """Look until one of `screens` shows; a Stuck stop after `timeout` seconds."""
        screens = [screens] if isinstance(screens, str) else list(screens)
        end = self.clock() + timeout
        while True:
            frame, screen = self.look()
            if screen in screens:
                return frame, screen
            if self.clock() >= end:
                self.stop(f"waited {timeout}s for {screens}, still on {screen}", Stuck)
            self.idle(poll)

    # -------------------------------------------------------------- highlight
    @staticmethod
    def _nav_keys(spec):
        return ("down", "up") if spec.get("nav", "vertical") == "vertical" else ("right", "left")

    def highlighted(self, frame=None, screen=None, labels=None):
        """The highlighted option on this screen, or None when it can't be told.

        A border reading that `_walk_to_tile` proved is a tile's own name (M-3085) is returned as
        that tile, never as the raw reading: the walk records the proof with `tile_alias`, and
        `ocr_label` maps the reading back so a confirm's read-back compares like with like. Only
        CURRENT FRANCHISES has such tiles, so the mapping is applied there and nowhere else — a
        reading on another screen is that screen's own word (M-3107 LOW-1).
        """
        frame, screen = frame or self.frame, screen or self.screen
        spec = self.spec(screen)
        mode = spec.get("highlight")
        labels = labels or spec.get("options") or []
        tiles = screen == "FRANCHISE_LIST"
        if tiles:
            labels = self._tile_readings(labels)
        read = None
        if mode == "ocr_order":
            # The catalog's shadow index never authorizes a press (F7): read the actual
            # selected row from the frame, or the injected reader in a dry run/test.
            if self.highlight_reader:
                read = self.highlight_reader(frame, labels, spec)
            else:
                read = border_highlight(frame, labels, reach=spec.get("border_reach", 0.06),
                                        aliases=spec.get("aliases"),
                                        fuzzy=bool(spec.get("fuzzy_options")))
                if read is None and spec.get("dialog_buttons"):
                    read = dialog_button_highlight(frame, spec["dialog_buttons"])
                if read is None and spec.get("landing_cards"):
                    read = landing_card_highlight(frame)
        elif mode == "border":
            if self.highlight_reader:
                read = self.highlight_reader(frame, labels, spec)
            else:
                read = border_highlight(frame, labels, reach=spec.get("border_reach", 0.06),
                                        aliases=spec.get("aliases"),
                                        fuzzy=bool(spec.get("fuzzy_options")))
                if read is None and spec.get("dialog_buttons"):
                    read = dialog_button_highlight(frame, spec["dialog_buttons"])
                if read is None and spec.get("landing_cards"):
                    read = landing_card_highlight(frame)
                if read is None and spec.get("rail"):
                    # A rail whose card wraps its label onto two OCR lines has no single box for the
                    # border read; its outline is still readable as geometry (`rail_selected`). The
                    # outline is only allowed to *name* a row whose own words sit inside it, and a
                    # transaction card (practice squad, IR, release…) is never named as an option
                    # (audit-c1 M-2438 F1): the rail moves between players, so its geometry alone
                    # must not turn Space into a roster move.
                    band = rail_band(frame, spec["rail"])
                    row = self.rail_selected(frame)
                    if (row is not None and any(same_option(row[1], label) for label in labels)
                            and rail_band_word(frame, spec["rail"], band) is None
                            and rail_label_in_band(frame, spec["rail"], band, row[1])):
                        read = row[1]
        return None if read is None else (self.ocr_label(read) if tiles else read)

    def tile_alias(self, label, reading):
        """Record that `reading` is `label`'s own tile on this run (M-3085).

        CURRENT FRANCHISES drops a glyph from a tile name: `CAREER-TUNE-DSBV` read `TUNE-DSW` on
        every frame of a season (the `B` never read, the `V` read as `W`), and no glyph fold can
        recover a letter OCR never saw. `_walk_to_tile` resolves such a reading only when exactly
        one save fits and no other save reads its own name on the same frame; this is where it
        records that proof, so the confirm's own border read accepts the reading as the tile it
        resolved to and nothing else.
        """
        label, reading = norm(label), norm(reading)
        if not label or not reading or reading == label:
            return
        readings = self.tile_aliases.setdefault(label, [])
        if reading not in readings:
            readings.append(reading)

    def ocr_label(self, read):
        """`read` as the tile `tile_alias` proved it is, or `read` itself (M-3085)."""
        want = norm(read)
        for label, readings in self.tile_aliases.items():
            if want in readings:
                return label
        return read

    def _tile_readings(self, labels):
        """`labels` plus the proved readings of those labels, so their boxes can be found.

        `border_highlight` reads the border from the label's own OCR box; a tile whose name OCRs
        wrong has no box under the tile's name, so the proved reading supplies it. The read is
        still returned as the label (`ocr_label`), never as the reading.
        """
        if not self.tile_aliases:
            return labels
        out = list(labels)
        for label in labels:
            for reading in self.tile_aliases.get(norm(label)) or []:
                if reading not in out:
                    out.append(reading)
        return out

    def row_selected_between(self, above, below, frame=None):
        """True when one row's selection rectangle is wholly between the `above`/`below` labels.

        This is the read for a menu row whose own label does not OCR while it is selected (the
        measured `HUB_ROSTER` ROSTER row). It never presses: the caller still goes through
        `confirm_on`, whose allow-list decides whether the row may be confirmed at all.
        """
        return row_band_between(frame or self.frame, above, below) is not None

    def _row_confirm_ok(self, label, screen=None):
        """Whether `label` is selected by geometry because its own word is not on the frame.

        Only the composition the catalog measured: the screen lists `label` in `row_anchors` as
        the row between two other labels, the label's own OCR box is **absent** (if it reads, the
        ordinary border read decides and this never runs), and exactly one row-height selection
        rectangle sits inside that gap.
        """
        spec = self.spec(screen)
        anchors = (spec.get("row_anchors") or {}).get(label)
        if not anchors or len(anchors) != 2 or self.frame is None:
            return False
        if menu_option_box(self.frame, label, options=spec.get("options") or [],
                           aliases=spec.get("aliases"), nav=spec.get("nav", "vertical")) is not None:
            return False
        return self.row_selected_between(anchors[0], anchors[1])

    def rail_selected(self, frame=None, screen=None):
        """`(index, label)` of the row the screen's rail outline is on, or None.

        The screen must carry a catalog `rail` block (`PLAYER_CARD`'s eight cards). The outline is
        read from the frame's own pixels by `screens.rail_band`, then matched to the measured row
        grid: the first row's top, one row every `pitch` px, and a card-height band. A band that
        does not sit on that grid is an unreadable read (None), never the nearest row.
        """
        spec = self.spec(screen)
        rail = spec.get("rail")
        if not rail or not rail.get("rows"):
            return None
        frame = frame or self.frame
        band = rail_band(frame, rail)
        if band is None:
            return None
        _, frame_height = _frame_size(frame)
        scale_y = (frame_height / 1080.0) if frame_height else 1.0
        top = float(rail["top"]) * scale_y
        pitch = float(rail["pitch"]) * scale_y
        height = float(rail["height"]) * scale_y if rail.get("height") else float(band[1] - band[0] + 1)
        tol = float(rail.get("tolerance", 6)) * scale_y
        rows = list(rail["rows"])
        if pitch <= 0:
            return None
        index = round((band[0] - top) / pitch)
        if not 0 <= index < len(rows):
            return None
        if abs(band[0] - (top + index * pitch)) > tol:
            return None
        if abs((band[1] - band[0] + 1) - height) > tol:
            return None
        return index, rows[index]

    def _rail_band_now(self, screen, key=None):
        """Read the rail again after a press: `(index, label)`, re-reading once, else a stop.

        The same rule as `discard_changes`: an unreadable selection is a stop, never a guess, and
        one silent re-look is allowed in case the frame was mid-settle.
        """
        seen = self.rail_selected()
        if seen is None and self.frame is not None and self.frame.png:
            self.look()
            if self.screen != screen:
                self.stop(f"re-reading {screen}'s rail landed on {self.screen}", Stuck)
            seen = self.rail_selected()
        if seen is None:
            after = f" after pressing {key}" if key else ""
            self.stop(f"the rail's selection on {screen} is unreadable{after}; not pressing "
                      f"again", Stuck)
        return seen

    def rail_walk(self, label, tries=1, limit=None):
        """Walk the screen's measured rail onto `label`, one verified row per press.

        `PLAYER_CARD` opens with its rail's first card (`GOALS`) outlined and `EDIT PLAYER` is the
        eighth, so the route needs seven Down presses — but the live failure (M-1954 §5, step
        0158) is that the card can sit on GOALS through several presses that changed nothing, and
        a walk that trusts its own key count lands somewhere it did not verify. This walk counts
        in **rows read off the frame**, not presses:

        * the outline's row is read first; unreadable is a stop with no key (`rail_selected`);
        * each press is followed by a look and a read, and the read must move **exactly one** row
          **in the pressed direction** — a press that did nothing is retried (`tries`), a read that
          jumps two rows is a stop, and a read that moves the *other* way is a stop too, never a
          corrected guess (audit-c1 N4: a wrong-direction move used to be accepted, and the walk
          spent its whole budget pressing into it — 18 wasted Downs with no Space);
        * the walk stops only when the outline is read on `label`'s own row, so `confirm_on`'s
          read-back afterwards is the second proof, not the first;
        * the rail must be the catalogued one: every visible row label has to be `rail.rows`'s
          label for that row, in order (`rail_layout_refusal`). The grid maps pixels to a row
          *number*, and this card's rail is not fixed per player (Jalen Coker's held MOVE TO /
          PRACTICE SQUAD at k=4 and EDIT PLAYER at k=5 — 0-based, the fifth and sixth rows), so a
          row that reads as another card is a stop before any key — never a walk by row count.
        """
        screen = self.screen
        spec = self.spec()
        rail = spec.get("rail") or {}
        rows = list(rail.get("rows") or [])
        target = next((i for i, row in enumerate(rows) if same_option(row, label)), None)
        if target is None:
            self.stop(f"{label!r} is not one of {screen}'s rail rows ({', '.join(rows)})", Stuck)
        refusal = rail_layout_refusal(self.frame, spec)
        if refusal:
            self.stop(refusal, Stuck)
        fwd, back = self._nav_keys(spec)
        cur = self._rail_band_now(screen)
        budget = int(limit or (2 * len(rows) + 2))
        while cur[0] != target:
            key = fwd if target > cur[0] else back
            wanted = 1 if key == fwd else -1
            step = None
            for _ in range(int(tries) + 1):
                self.press(key)
                self.look()
                if self.screen != screen:
                    self.stop(f"walking the rail to {label} left {screen} for {self.screen}",
                              Stuck)
                refusal = rail_layout_refusal(self.frame, spec)
                if refusal:
                    self.stop(refusal, Stuck)
                moved = self._rail_band_now(screen, key)
                delta = moved[0] - cur[0]
                if delta == wanted:
                    step = moved
                    break
                if delta == -wanted:
                    self.stop(f"one {key} press moved the rail the wrong way, from {cur[1]!r} "
                              f"to {moved[1]!r} on {screen}; not walking on from a backwards "
                              f"move", Stuck)
                if delta:
                    self.stop(f"one {key} press moved the rail from {cur[1]!r} to {moved[1]!r}; "
                              f"not guessing which row it landed on", Stuck)
            if step is None:
                self.stop(f"pressing {key} {int(tries) + 1}x did not move the rail off {cur[1]!r}",
                          Stuck)
            cur = step
            budget -= 1
            if budget <= 0:
                self.stop(f"the rail walk did not reach {label} in {limit or 'its'} presses "
                          f"(read {cur[1]!r})", Stuck)
        return cur

    def walk_to(self, label, limit=None):
        """Press the screen's forward key until `label` reads as the selection; stop when it does.

        Some menus have rows whose own label OCRs in two lines, so the *current* row can read as
        a fragment and `highlight` then steps in the wrong direction (MEASURED 2026-11-17 on
        `HUB_ROSTER`, whose `AUTO SUBS` row reads `AUTO` while its neighbour reads `FORMATION` /
        `SUBS`; `highlight` ping-ponged between two rows there). The walk fixes the direction
        instead of reading it: one key, re-classify after every press, and stop the moment the
        target reads. Wrapping menus are fine (one lap reaches every row); a target that still
        does not read after a full lap plus a press is a stop, and no Space is sent.
        """
        screen = self.screen
        spec = self.spec()
        fwd, _ = self._nav_keys(spec)
        n = int(limit or (len(spec.get("options") or []) + 1))
        for _ in range(n):
            cur = self.highlighted()
            if cur is not None and same_option(cur, label):
                return
            self.press(fwd)
            self.look()
            if self.screen != screen:
                self.stop(f"walking the highlight to {label} left {screen} for {self.screen}",
                          Stuck)
        cur = self.highlighted()
        if cur is None or not same_option(cur, label):
            self.stop(f"couldn't walk the highlight to {label} on {screen} (read {cur!r})", Stuck)

    def highlight(self, label, limit=12):
        """Move the highlight onto `label` with the arrow keys along the screen's `nav` axis.

        A label whose own word vanishes while it is selected (`HUB_ROSTER`'s `ROSTER`, read by the
        selection rectangle between its anchors) counts as already highlighted when
        `_row_confirm_ok` proves it (audit A2 F1): the same read `confirm_on` makes, so the two can
        never disagree — without it the arrow moved the cursor correctly and the walk then stopped
        on the row it had just reached, with no Space ever sent.
        """
        screen = self.screen
        spec = self.spec()
        fwd, back = self._nav_keys(spec)
        opts = list(spec.get("options") or [])
        if spec.get("rail"):
            # The measured rail is walked by its own outline, one verified row per press
            # (`rail_walk`): the label read cannot follow three of `PLAYER_CARD`'s eight cards.
            return self.rail_walk(label, limit=limit)
        for _ in range(limit):
            labels = opts if any(label_match(label, o) for o in opts) else opts + [label]
            cur = self.highlighted(labels=labels)
            if cur is not None and same_option(cur, label):
                return
            if self._row_confirm_ok(label, screen):
                return
            if cur is None and spec.get("unreadable_selection") == "stop":
                # This screen says an unreadable selection is a dead end, not a starting point
                # (GAME_PREGAME_READY, M-1000 finding 2: READY's text read, the selection did
                # not, and 12 Downs — not proof — ended the walk on ADVANCED SETTINGS, one Space
                # from the settings menu). Re-read once without pressing in case the frame was
                # mid-settle, then stop with the screen named so the caller can hand back.
                if self.frame.png:
                    self.look()
                    if self.screen != screen:
                        self.stop(f"re-reading the highlight on {screen} landed on {self.screen}",
                                  Stuck)
                    cur = self.highlighted(labels=labels)
                    if cur is not None and same_option(cur, label):
                        return
                if cur is None:
                    self.stop(f"highlight on {screen} is unreadable; {label!r} is not shown "
                              f"selected and no key is pressed", Stuck)
            key = fwd
            nav = spec.get("nav", "vertical")
            aliases = spec.get("aliases")
            a = (menu_option_box(self.frame, cur, options=opts, aliases=aliases, nav=nav)
                 if cur else None)
            fallbacks = ("SUPER SIM",) if norm(label) == "SUPER" else ()
            b = menu_option_box(self.frame, label, options=opts, aliases=aliases, nav=nav,
                                fallback_phrases=fallbacks)
            if cur is None and b is None:
                # Neither the selection nor the target is readable: an arrow now is a blind
                # press onto whatever the cursor happens to sit on (M-1000 finding 2 left it on
                # ADVANCED SETTINGS, one Space from the settings menu). Stop instead.
                self.stop(f"highlight on {screen} is unreadable and {label!r} has no on-screen "
                          f"box; not pressing", Stuck)
            i = 1 if spec.get("nav", "vertical") == "vertical" else 0
            if a and b and a[i] != b[i]:
                key = fwd if b[i] > a[i] else back
            elif cur in opts and label in opts:
                key = fwd if opts.index(label) > opts.index(cur) else back
            self.press(key)
            self.look()
            if self.screen != screen:
                self.stop(f"moving the highlight to {label} left {screen} for {self.screen}", Stuck)
        self.stop(f"couldn't highlight {label} on {screen}", Stuck)

    # ---------------------------------------------------------------- confirm
    def continue_proof(self, target=None, frame=None):
        """The read that makes `CONTINUE` on FRANCHISE_LANDING provable for `target`, or None.

        `CONTINUE` resumes whichever franchise the profile played last, so pressing it on a guess
        could open and then sim a league nobody asked for. Two reads can make the target provable,
        and only these two (M-1907 option (a); the card is measured in M-1905 FINDING 2):

        * the **persisted tile record** (`loaded_state_path`, tied to this Madden process) names
          the same tile as `target` — a franchise this pilot itself confirmed loading;
        * the **landing card's own last-loaded label** reads the save's own name, its
          `<save>-AUTOSAVE`, or the save's tile name, on the frame in front of us.

        `target` is the save this session drives (`CAREER-TUNE-X`) or its tile (`TUNE-X`). A long
        clone's autosave is *truncated* by Madden (`CAREER-TUNE-PTUNE-FACE-AUTOSAVE`, M-1868), so
        it matches neither name and is not provable — the rule is a read, never a resemblance.
        Returns `{"source": "record"|"label", "tile": …, "recorded"/"label": …}` or None.
        """
        name = norm(target or "")
        if not name:
            return None
        tile = name[len("CAREER-"):] if name.startswith("CAREER-") else name
        recorded = self.loaded_franchise
        if self.loaded_state_path is not None:
            fresh = read_loaded_franchise(self.loaded_state_path,
                                          process_identity=self.process_identity)
            if fresh:
                recorded = fresh
        if recorded and norm(recorded) in (tile, name):
            return {"source": "record", "tile": tile, "recorded": norm(recorded)}
        frame = frame if frame is not None else self.frame
        if frame is not None:
            for label in (name, f"{name}-AUTOSAVE", tile):
                if frame.has(label):
                    return {"source": "label", "tile": tile, "label": norm(label)}
        return None

    def continue_refusal(self, target=None):
        """Why `CONTINUE` may not be pressed on this frame for `target`, or None when it may.

        The message names both reads it made, so a refused press says what was on the frame and
        what the record held instead of "not allowed": the caller can then take CREATE / LOAD and
        the save's own tile, which loads a known franchise rather than the profile's last one.
        """
        if self.screen != CONTINUE_SCREEN:
            return f"CONTINUE is pressable only on {CONTINUE_SCREEN}, not {self.screen}"
        if not target:
            return ("CONTINUE resumes whichever franchise was played last, so it needs the save "
                    "(or tile) the caller expects, and the pilot never guesses one")
        proof = self.continue_proof(target, frame=self.frame)
        if proof is None:
            recorded = norm(self.loaded_franchise or "") or "nothing"
            return (f"refusing CONTINUE for {target!r}: it resumes whichever franchise was played "
                    f"last, and neither read proves this one — the persisted tile record names "
                    f"{recorded} and the landing card's last-loaded label does not read "
                    f"{norm(target)} (nor its -AUTOSAVE). Take CREATE / LOAD and the save's own "
                    f"tile instead")
        self.continue_proof_used = proof
        return None

    def confirm_ok(self, screen):
        spec = self.spec(screen)
        extra = self.policy.get(screen, [])
        if spec.get("never_select"):
            return []
        if spec.get("forbidden_confirm"):
            return list(extra)
        return list(spec.get("confirm_ok", [])) + list(extra)

    def _quit_refused(self, screen, label):
        guard = self.spec(screen).get("quit_guard")
        if not guard or not label_match(label, guard):
            return None
        if self.allow_quit or norm(self.loaded_franchise or "").startswith(TUNE_PREFIX):
            return None
        return (f"refusing to quit franchise {self.loaded_franchise or '(unknown)'}: quitting writes "
                f"<save>-AUTOSAVE; only TUNE-* franchises quit without allow_quit=True")

    def confirm_on(self, screen, label, wait=1.0, continue_for=None):
        """Press Space on `screen` only if `label` is allowed there (confirm_ok or policy) and,
        where the highlight can be read, is the highlighted option. Anything else stops.

        A screen whose spec carries `confirm_needs` must also show one of those words on the frame
        before any Space: the title's PRESS ANY BUTTON prompt is what says a logo-only frame really
        is the title, so a saved frame from a loaded franchise (or a hub under the sim overlay) that
        only *looks* like the title gets no key at all (audit-11 LV2 finding 1).

        `continue_for` is FRANCHISE_LANDING's one addition (M-1907 option (a)): the save or tile the
        caller expects CONTINUE to resume. With it, CONTINUE is allowed **only** when
        `continue_refusal` finds one of its two proofs; without it CONTINUE is refused exactly as
        before. The proof travels on `self.continue_proof_used` for the caller's after-press check.

        A screen with a catalog `rail` reads the outline's band before Space: a transaction word
        inside it is a stop (the deny-list), and, when the band read anything at all, a `label` the
        band does not carry is a stop too (the allow-list, audit-c1 N1 on `356ce017`). An outline
        that **is** found but whose band read no words is a stop as well (audit-c1 M-2521's LOW):
        the frame then carries nothing that names the outlined card, so a border read from a box
        outside the outline cannot press. All of it runs before any border read, so neither a
        border misread nor the grid's row number can turn Space into a roster move.
        """
        if self.screen != screen:
            self.look()
        elif self.frame is not None and getattr(self.frame, "reused", False):
            # The border and rail reads come from the frame's PNG, and a reused frame's PNG is the
            # earlier look's picture. The 160x90 digest catches a 1-2 px outline move, but a 3x3
            # +40 blob was missed once, so the one press that changes state always reads a fresh
            # capture first (audit-c1 L1).
            self.look(fresh=True)
        if self.screen != screen:
            self.stop(f"confirm_on expected {screen}, on {self.screen}", Stuck)
        allowed = any(label_match(label, ok) for ok in self.confirm_ok(screen))
        if (not allowed and screen == CONTINUE_SCREEN and continue_for
                and same_option(label, CONTINUE_LABEL)):
            why = self.continue_refusal(continue_for)
            if why:
                self.stop(why, Forbidden)
            allowed = True
        if not allowed:
            self.stop(f"{label!r} isn't an allowed confirm on {screen}", Forbidden)
        refused = self._quit_refused(screen, label)
        if refused:
            self.stop(refused, Forbidden)
        spec = self.spec(screen)
        needs = spec.get("confirm_needs") or []
        if needs and (self.frame is None or not any(self.frame.has(word) for word in needs)):
            self.stop(f"{screen} does not carry its own prompt ({' / '.join(needs)}) on this frame, "
                      f"so {label!r} is not confirmed there", Forbidden)
        rail = spec.get("rail") or {}
        band = rail_band(self.frame, rail) if rail else None
        if rail:
            # **An outline whose band read nothing names no card** (audit-c1 M-2521's LOW).
            # `rail_band_readable` used to be only the allow-list's precondition, so an empty band
            # kept the older rule and a border read from a box *outside* the outline could press
            # Space over a card whose own words were lost. An outline found and unreadable is a
            # frame that proves nothing about which card is under it, and every legitimate press
            # frame carries a readable band, so this refuses with no key.
            if band is not None and not rail_band_readable(self.frame, rail, band):
                self.stop(f"{screen}'s rail outline was found ({int(band[0])}-{int(band[1])}) but "
                          f"its band read no words at all, so nothing proves which card {label!r} "
                          f"is; not pressing", Stuck)
            # The rail is not fixed per player (audit-c1 M-2438 F1): an outline on a card whose
            # own words are a roster transaction (MOVE TO / PRACTICE SQUAD, PLACE PLAYER ON IR,
            # SET AS CAPTAIN, REMOVE AS CAPTAIN, ADD TO TRADE BLOCK, TRADE AWAY, WAIVE, CUT,
            # DEMOTE, SIGN, RE-SIGN, PROMOTE, RELEASE) must never take Space, whatever row the
            # grid's arithmetic calls it.
            word = rail_band_word(self.frame, rail, band)
            if word is not None:
                self.stop(f"{screen}'s outlined rail card carries the transaction word {word!r} "
                          f"inside its band ({int(band[0])}-{int(band[1])}), so it is not the card "
                          f"{label!r} names; not pressing", Stuck)
            # **The band is an allow-list** (audit-c1 N1 on `356ce017`): when it read anything,
            # `label`'s own words have to be inside it before Space, whatever the border read
            # says. The border read used to keep the authority here, and a border misread as
            # EDIT PLAYER over a band holding TRADE AWAY pressed Space on a live roster move.
            # Every legitimate press frame carries the label in its band (0167, and Coker's
            # 0038/0007 with his own EDIT PLAYER outlined), so this refuses only compositions
            # whose two reads disagree. An unreadable band proves nothing and is left as before.
            if rail_band_readable(self.frame, rail, band) and not rail_label_in_band(
                    self.frame, rail, band, label):
                lines = " / ".join(line for line in rail_band_lines(self.frame, rail, band)
                                   if line)
                self.stop(f"{screen}'s outlined band ({int(band[0])}-{int(band[1])}) reads "
                          f"{lines!r} and does not carry {label!r}: the band is an allow-list, "
                          f"so {label!r} is not confirmed there", Stuck)
        # `confirm_needs_highlight` forces the border read on a screen whose confirmable row is a
        # live name rather than a catalog option (USER_TEAMS: the caller names the character and
        # the border must be on that row before Space opens its ACTIONS menu). Without it the read
        # is skipped when there are no `options`, which is how a wildcard allow-list would press.
        needs_highlight = bool(spec.get("confirm_needs_highlight")) or (
            spec.get("highlight") and (spec.get("options") or spec.get("loads_franchise")
                                      or self.policy.get(screen)))
        if needs_highlight:
            labels = list(spec.get("options") or [])
            if not any(label_match(label, o) for o in labels):
                labels.append(label)
            cur = self.highlighted(labels=labels)
            if (cur is None or not same_option(cur, label)) and self._row_confirm_ok(label, screen):
                # The row's own word is gone and its selection rectangle is the only thing on the
                # frame that says which row it is (`row_anchors`, measured on HUB_ROSTER). A
                # neighbour's border is never inside that gap, and an unreadable read is a stop.
                cur = label
            if (cur is None or not same_option(cur, label)) and spec.get("rail"):
                # The rail's own outline, on its measured row grid: the same read the walk used,
                # made again before Space so a frame that changed under the walk cannot be pressed.
                # **The border read keeps the authority** (audit-c1 N3): the rail is only a
                # fallback for a row the label reader cannot name (three of PLAYER_CARD's eight
                # cards wrap their label onto two OCR lines), so it can never override a border
                # that read a *different* row — RELEASE against a rail on EDIT PLAYER is two reads
                # of the same selection disagreeing, and that is a stop with no key. It does not
                # work the other way either (audit-c1 N1): a border that *does* name the label
                # over a band that reads something else never reaches here, because the band's
                # allow-list above already stopped the press.
                # **The name must be inside the outline** (audit-c1 M-2438 F1): the grid's row
                # number alone pinned Space to whatever card happened to sit there, and on a
                # player whose rail differs that was the practice-squad card. A label the band
                # does not carry is a stop, never a press.
                row = self.rail_selected()
                if row is not None and same_option(row[1], label):
                    if cur is not None and not same_option(cur, label):
                        self.stop(f"the border on {screen} reads {cur!r} but its rail reads "
                                  f"{row[1]!r}: two reads of the same selection disagree, so "
                                  f"{label!r} is not confirmed", Stuck)
                    if not rail_label_in_band(self.frame, rail, band, label):
                        self.stop(f"the rail outline on {screen} is on {row[1]!r}'s grid row, but "
                                  f"{label!r}'s own words are not inside the outlined band "
                                  f"({int(band[0])}-{int(band[1])}): the outline's geometry does not "
                                  f"name this card, so {label!r} is not confirmed", Stuck)
                    cur = label
            if cur is None or not same_option(cur, label):
                self.stop(f"highlight on {screen} is {cur!r}, not {label!r}; not confirming", Stuck)
        if screen == "MAIN_MENU" and label_match(label, "FRANCHISE") and not self.highlight_reader:
            # Real Madden draws the CONTINUE / CREATE / LOAD / SEARCH cards inline under FRANCHISE
            # even when Windows OCR drops the card labels; Space there clicks the selected card,
            # not a FRANCHISE tile, so only CREATE / LOAD (or an explicit FRANCHISE border) is safe.
            # Fail closed when the screenshot cannot be read (missing/corrupt PNG or no PIL)
            # instead of falling back to a blind Space.
            if not readable_image(self.frame):
                self.stop(f"screenshot on {screen} is unreadable; cannot verify FRANCHISE "
                          f"cards before confirming {label!r}", Stuck)
            card, card_src = landing_card_read(self.frame)
            confirmed = getattr(self, "_landing_2card_confirmed", None)
            self._landing_2card_confirmed = None
            if card is not None and card_src == "body_2card" and confirmed != (self.step, card):
                # Body-path 2-card (T T F) needs a second look to agree before pressing Space.
                first_card = card
                self.idle(1.0)
                _, screen2 = self.look(fresh=True)
                if screen2 != screen:
                    self.stop(f"re-reading {screen} landed on {screen2}; not confirming "
                              f"{label!r}", Stuck)
                if not readable_image(self.frame):
                    self.stop(f"screenshot on {screen} is unreadable; cannot verify FRANCHISE "
                              f"cards before confirming {label!r}", Stuck)
                card, card_src = landing_card_read(self.frame)
                if card_src == "body_2card" and card != first_card:
                    self.stop(f"two looks on {screen} disagreed on body_2card ({first_card!r} "
                              f"vs {card!r}); not confirming {label!r}", Stuck)
            if card is not None:
                if card != "CREATE / LOAD":
                    self.stop(f"MAIN_MENU already shows the Franchise cards with {card!r} "
                              f"highlighted; refusing confirm {label!r} (Space would press "
                              f"{card})", Stuck)
            elif border_highlight(self.frame, [label],
                                  reach=spec.get("border_reach", 0.06)) is None:
                self.stop(f"highlight on {screen} is unreadable and no CREATE / LOAD card is "
                          f"selected; not confirming {label!r}", Stuck)
        self.press("select", wait=wait, _confirm=True)
        if screen == "USER_TEAM_ACTIONS" and same_option(label, SWITCH_CHARACTER):
            # Recorded, not acted on: the guarded switch itself is unchanged. Its one measured
            # consequence is the tab ring (TAB_RING_BREAK), which `goto` then refuses to walk.
            self.user_switched = True
        if spec.get("loads_franchise"):
            self.loaded_franchise = norm(label)
            if self.loaded_state_path is not None and not getattr(self, "dry_run", False):
                write_loaded_franchise(self.loaded_state_path, self.loaded_franchise,
                                       process_identity=self.process_identity)
        return True

    # ------------------------------------------------------------------- goto
    def tab_refusal(self, target):
        """Why this walk may not plan `target` from a switched session, or None.

        The tab ring is the only way onto the MANAGE ROSTER page, and after this pilot confirmed
        `SWITCH TO THIS CHARACTER` the ring no longer carries that page (`TAB_RING_BREAK`, measured
        M-1892 FINDING B). A press is not a fix for a page the game has dropped, so the walk
        refuses before it sends one.
        """
        if self.user_switched and target in MANAGE_ROSTER_SCREENS:
            return TAB_RING_BREAK.format(target=target)
        return None

    def plan(self, start, target):
        """Shortest list of (screen, next_screen, steps) over the catalog's exits, or None.

        None also means "no route from here": `start == target` is the empty list, and a target
        the switched session's ring can no longer reach (MANAGE ROSTER) has no route either.
        """
        if start == target:
            return []
        if self.tab_refusal(target):
            return None
        if self.spec(target).get("no_route"):
            return None
        prev = {start: None}
        q = deque([start])
        while q:
            s = q.popleft()
            for nxt, steps in (self.spec(s).get("exits") or {}).items():
                if nxt in prev or nxt not in self.screens or self.spec(nxt).get("no_route"):
                    continue
                if self.tab_refusal(nxt):
                    # A hop *through* a page the switched ring dropped is no route either (audit
                    # A2 F2): checking only the target planned the walk across the broken tab.
                    continue
                prev[nxt] = (s, steps)
                if nxt == target:
                    path, cur = [], nxt
                    while prev[cur]:
                        s0, st = prev[cur]
                        path.append((s0, cur, st))
                        cur = s0
                    return path[::-1]
                q.append(nxt)
        return None

    def dismiss(self, screen=None):
        """Space on a dialog whose safe default is not OCR'd or not an allow-listed label (the
        exit prompt's NO, the MMC ACCOUNT ERROR's OK): the default is taken, not picked by name."""
        if screen and self.screen != screen:
            self.look()
        self.press(self.key_name("select"), _confirm=True)

    def discard_changes(self, screen="PLAYER_EDIT_EXIT", label="DISCARD CHANGES", limit=4):
        """Leave Madden's EDIT PLAYER dialog through DISCARD CHANGES, never through its default.

        The `DONE EDITING / Would you like to save your changes?` dialog highlights **SAVE
        CHANGES** on arrival (measured 2026-11-17, `_nav/0026.png`), so one Space is a save edit
        written into the franchise. Two frames of that dialog carry the SAME OCR text and differ
        only in which row is lit (`0026` / `0027`), so the only safe way across is the pixel border
        read: move onto DISCARD CHANGES, read the border back, and only then press.

        A selection that cannot be read is a stop, never a guess — there is no blind arrow and no
        blind Space here, because the one thing on this screen that must not be pressed sits under
        the cursor. `confirm_on` repeats the read before Space, so a frame that changes under the
        move is refused rather than confirmed.
        """
        if self.screen != screen:
            self.look()
        if self.screen != screen:
            self.stop(f"discard_changes expected {screen}, on {self.screen}", Stuck)
        cur = self.highlighted()
        if cur is None:
            # One re-read in case the frame was mid-settle (the same rule as unreadable_selection).
            if self.frame.png:
                self.look()
                if self.screen != screen:
                    self.stop(f"re-reading {screen} landed on {self.screen}", Stuck)
                cur = self.highlighted()
            if cur is None:
                self.stop(f"selection on {screen} is unreadable; {label!r} is not shown selected "
                          f"and no key is pressed (Space here defaults to SAVE CHANGES)", Stuck)
        if not same_option(cur, label):
            self.highlight(label, limit=limit)
        self.confirm_on(screen, label)
        return True

    def _run_steps(self, screen, steps):
        for step in steps:
            op, arg = step[0], step[1]
            if op == "highlight":
                self.highlight(arg)
            elif op == "walk":
                self.walk_to(arg)
            elif op == "rail":
                self.rail_walk(arg)
            elif op == "confirm":
                self.confirm_on(screen, arg)
            elif op == "hold":
                self.press(arg, hold=2.0, wait=1.5)
            elif op == "dismiss":
                self.dismiss()
            elif op == "discard":
                self.discard_changes(screen)
            else:
                self.press(op, times=int(arg))

    def goto(self, target, timeout=120, allow_quit=False, hop_timeout=30, poll=1.0,
             max_hops=None, landing_guard=None):
        """Walk the exits to `target`, re-planning from wherever each hop lands (interrupts
        included). Stuck when a screen won't let go or no route exists.

        `max_hops` bounds the walk to that many re-planned hops (`None` = only `timeout` bounds
        it), which is how the step engine's `goto --max-steps` runs this same walk instead of a
        second copy of it (audit M-1281 L2).

        `landing_guard` is an optional `(frame, screen)` callable run after the first look and
        after every hop's settle, before anything is planned from the screen it reached. It is how
        a caller hands back on a screen the walk must not spend a key on: the advance passes one
        that turns an `ADVANCE WEEK LOCKED` banner met *inside* the walk into the measured
        hand-back, instead of four Escape holds over GAMEDAY that clear nothing and then a timeout
        (2026-12-01, audit-c1 M-3297 LOW-8). The callable may raise, which ends the walk.

        The walk runs inside `recovering()`, so a frozen UNKNOWN whose last known screen carries
        `unknown_back` is answered with **one** Back (plan §2.5) — taken here, after the look
        returns, through the ordinary `press`, and only once per frozen frame.
        """
        self.allow_quit = allow_quit
        try:
            refused = self.tab_refusal(target)
            if refused:
                self.stop(refused, Forbidden, safety=True)
            end = self.clock() + timeout
            with self.recovering():
                self._landing_2card_seen = None
                self._landing_2card_confirmed = None
                frame, screen = self.look()
                if landing_guard is not None:
                    landing_guard(frame, screen)
                same, backs, prev, unknown_run, hops = 0, 0, None, 0, 0
                seen_screens, revisits = set(), {}
                while screen != target:
                    if self.recover_back:
                        self._landing_2card_seen = None
                        self.take_back(wait=poll)
                        frame, screen = self.look()
                        if landing_guard is not None:
                            landing_guard(frame, screen)
                        continue
                    if self.clock() >= end:
                        self.stop(f"goto {target} timed out on {screen}", Stuck)
                    if screen == UNKNOWN:
                        self._landing_2card_seen = None
                        video = self.spec(self.last_known)
                        if video.get("wait_or_back"):
                            # A video's frames are UNKNOWN every look; a screen whose OCR merely
                            # jittered is UNKNOWN for a frame or two. Back out only after four in a
                            # row, or a jittering hub spins into the quit dialog (P2, 2026-11-10).
                            unknown_run += 1
                            if unknown_run >= 4:
                                backs += 1
                                if backs > video.get("max_backs", 15):
                                    self.stop(f"{self.last_known} didn't end after {backs - 1} backs", Stuck)
                                self.press("back", wait=poll)
                                unknown_run = 0
                        else:
                            self.idle(poll)
                        frame, screen = self.look()
                        continue
                    unknown_run = 0
                    same = same + 1 if screen == prev else 0
                    if prev is not None and screen != prev and screen in seen_screens:
                        revisits[screen] = revisits.get(screen, 0) + 1
                        if revisits[screen] > self.spec(screen).get("repeat", 0) + self.stuck_limit:
                            self.stop(f"oscillating between {prev} and {screen} toward {target}",
                                      Stuck)
                    seen_screens.add(screen)
                    prev = screen
                    if same > self.spec(screen).get("repeat", 0) + self.stuck_limit:
                        self.stop(f"still on {screen} after {same} tries toward {target}", Stuck)
                    path = self.plan(screen, target)
                    if path is None:
                        self.stop(f"no route from {screen} to {target}", Stuck)
                    for s, _, steps in path:
                        for st in steps:
                            if st[0] == "confirm":
                                refused = self._quit_refused(s, st[1])
                                if refused:
                                    self.stop(refused, Forbidden)
                    _, nxt, steps = path[0]
                    if (screen == "MAIN_MENU" and nxt == "FRANCHISE_LANDING"
                            and target != "FRANCHISE_LANDING" and not self.highlight_reader):
                        if not readable_image(self.frame):
                            self.stop(f"screenshot on {screen} is unreadable; cannot verify "
                                      f"FRANCHISE cards toward {target}", Stuck)
                        card, card_src = landing_card_read(self.frame)
                        if card_src == "body_2card":
                            if self._landing_2card_seen != card:
                                # Body-path 2-card (T T F) needs a second look to agree before
                                # acting, guarding against a staged 3-card draw before slot 3 draws.
                                self._landing_2card_seen = card
                                self.idle(poll)
                                frame, screen = self.look(fresh=True)
                                if landing_guard is not None:
                                    landing_guard(frame, screen)
                                continue
                            self._landing_2card_seen = None
                            self._landing_2card_confirmed = (self.step, card)
                        else:
                            self._landing_2card_seen = None
                        if card in ("CONTINUE", "SEARCH"):
                            # OCR dropped the card words on FRANCHISE_LANDING; step onto
                            # CREATE / LOAD horizontally rather than letting confirm FRANCHISE
                            # press Space on CONTINUE (which opens PROGRESSION_WARNING).
                            self.press("right" if card == "CONTINUE" else "left")
                            hops += 1
                            frame, screen = self.look()
                            if landing_guard is not None:
                                landing_guard(frame, screen)
                            if max_hops is not None and hops >= int(max_hops) and screen != target:
                                self.stop(f"goto {target} took {hops} of {max_hops} allowed hops "
                                          f"and is on {screen}", Stuck)
                            continue
                        if card is None and border_highlight(
                                self.frame, ["FRANCHISE"],
                                reach=self.spec(screen).get("border_reach", 0.06)) is None:
                            # Transitional MAIN_MENU frame before the cards finish animating in:
                            # re-look (bounded by `same > stuck_limit` and `timeout`) instead of
                            # stopping Stuck on the first look.
                            self.idle(poll)
                            frame, screen = self.look(fresh=True)
                            if landing_guard is not None:
                                landing_guard(frame, screen)
                            continue
                    else:
                        self._landing_2card_seen = None
                    if self.spec(screen).get("wait_or_back"):
                        backs += 1
                    self._run_steps(screen, steps)
                    hops += 1
                    if max_hops is not None and hops >= int(max_hops):
                        frame, screen = self._settle(screen, hop_timeout, poll)
                        if landing_guard is not None:
                            landing_guard(frame, screen)
                        if screen != target:
                            self.stop(f"goto {target} took {hops} of {max_hops} allowed hops and is "
                                      f"on {screen}", Stuck)
                        break
                    frame, screen = self._settle(screen, hop_timeout, poll)
                    if landing_guard is not None:
                        landing_guard(frame, screen)
                return frame
        finally:
            self.allow_quit = False

    def _settle(self, left, timeout, poll):
        """Look until the screen isn't `left` (or a video's UNKNOWN frames), up to timeout."""
        end = self.clock() + timeout
        looks = 0
        while True:
            frame, screen = self.look()
            looks += 1
            if self.recover_back:
                return frame, screen           # the caller takes the one Back a frozen frame asked for
            if screen == left and self.spec(left).get("repeat") and looks >= 2:
                return frame, screen           # a multi-page screen: the next page looks the same
            if screen != left and (screen != UNKNOWN or self.spec(self.last_known).get("wait_or_back")):
                return frame, screen
            if self.clock() >= end:
                return frame, screen
            self.idle(poll)

    @contextlib.contextmanager
    def defer_unknown_wait(self):
        """Let a caller's own timer end a known-unknown frame instead of its `max_s` (plan S6).

        `jobs.wait_menu` samples the pre-menu frame and stops it at `--load-stall` seconds with the
        frame's own evidence (`load_stall` on the stop, and `boot-game`'s hand-back `next`). That rule
        is deliberately unchanged (plan S6), so while it is watching, a catalogued `wait` entry's own
        clock does not fire: both stops press nothing, so this only decides which one says why."""
        self._defer_wait += 1
        try:
            yield
        finally:
            self._defer_wait -= 1

    # ------------------------------------------------------------------- stop
    def stop(self, reason, kind=Stuck, safety=False, read_signature=True, info_extra=None):
        """Write run_dir/stop.json, send an ntfy notice, and raise `kind` (Stuck, Unknown,
        Forbidden).

        `safety=True` marks a refusal that is not an observation stop — a policy said no and the
        run must not carry on as if a screen was merely hard to pass. A batch run (`--auto`)
        treats it exactly like `Forbidden`: a stop, never a hand-back (M-1349 MED-1).

        A stop while the last frame is UNKNOWN names the frame's catalogued known-unknown
        signature, if it has one (`screens.unknown_signature`): the reason gains
        `[MADDEN_LOAD_ART: the MADDEN/EA SPORTS load art with no prompt; …]`, and stop.json also
        carries `unknown_signature` and `unknown_reason` as fields. Every artefact that copies
        the reason (`handback.json`'s, `result.json`'s) therefore names it too. What ends the wait is
        the entry's own `policy` (MADDEN_PILOT.md §3.1: `handback` stops at once, `wait` gets its
        `max_s` seconds), and a signature never authorizes a key (it is not
        a screen). The 2026-11-17 corpus replay is why: the twelve `unrecognised screen for 21
        looks` runs spent their budget on loads and overlays, and every one of them handed back a
        bare UNKNOWN that told the next session nothing.

        `read_signature=False` is the one frame whose pixels are not Madden's at all: a foreign window
        covers the client area (`_covered`), so the picture is read for no signature — calling it
        `MADDEN_LOAD_ART` when it is EA's splash is exactly the false hand-back this rule fixes.
        `info_extra` rides onto stop.json (the cover block, and whatever copies it).
        """
        signature = None
        if self.screen == UNKNOWN and read_signature:
            name, entry = unknown_signature(self.frame, self.catalog)
            if name:
                signature = (name, entry)
                reason = f"{reason} [{name}: {entry.get('reason') or 'a known-unknown frame'}]"
        info = {"kind": kind.kind, "reason": reason, "screen": self.screen, "last_known": self.last_known,
                "step": self.step, "screenshot": self.last_png, "loaded_franchise": self.loaded_franchise,
                "machine": self.machine,
                "time": datetime.datetime.now().isoformat(timespec="seconds")}
        if signature:
            info["unknown_signature"] = signature[0]
            info["unknown_reason"] = signature[1].get("reason")
        if getattr(self, "back_recoveries", None):
            # A stop that leaned on a Back says so, and which screens spent them (M-3112 F7).
            info["back_recoveries"] = self.back_recoveries
        if info_extra:
            info.update(info_extra)
        if safety:
            info["safety"] = True
        (self.run_dir / "stop.json").write_text(json.dumps(info, indent=1))
        send_notice(f"{kind.kind}: {reason}\nscreen {self.screen}, step {self.step}\n{self.last_png or ''}")
        raise kind(reason, info)
