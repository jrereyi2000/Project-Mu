"""The hub header's week digit, read from the frame's own pixels when OCR drops it (P8-12 LV1).

The hub header reads ``2026. WEEK 3``. Windows OCR reaches the pilot as words, and the lone week
digit is the first thing it loses: on the 2026-11-13 live run the header read ``2026.`` and
``WEEK`` with no digit word on **1 of 6** looks in L1 and **0 of 10** looks across L3/L3b/L3c, so
``boot-game --to kickoff`` handed back on every try even though the digit was plainly on screen
(`data/audit_reports/audit-cp/p812-live/p812-live-d89e579.md`).

The digit is in the picture, so it is read from the picture — the frame's own saved PNG, no new
capture, no extra driver command:

* **The anchor is the frame's own OCR words, and the line has to BE the header.** The band is
  read only when one OCR line is exactly a year word (``2026`` / ``2026.`` / ``2026:``)
  immediately followed by a bare ``WEEK`` word and nothing after it, or the whole header glued
  into one word (``2028:WEEKU`` / ``2027:WEEK``), which is exactly the failed look. A three-letter
  ``WEK`` — the drawn four letters with the second ``E`` lost — counts as the ``WEEK`` word only
  on the header line's own measured band, and its week cell is measured from the drawn glyphs
  because OCR's ``WEK`` box ends inside the drawn ``K`` (the 2026-12-14 fatigue frame, M-4878).
  The colon
  form anchors too since JR's 2026-12-10 decision (M-4373); a glued token has its digit cell
  inside the word, so it anchors the header but yields no read. The digits are then the glyphs
  immediately right of the ``WEEK`` word — the cell measured at x 308-322, y 147-163 of the
  audit's 1920x1080 frames. A number elsewhere on the
  header (``2026``, the week number in a news line) is never the week, and a ``WEEK`` word that
  already carries its digit (``WEEK12``) is left to the existing reader, so this path cannot
  widen what counts as the week. **A sentence that merely holds a year and the word ``Week`` is
  not the header**, and a frame carrying the sim overlay is never read from its pixels at all
  (M-1395 LV1: the audit's fix anchored on ``Simulating 2026 Regular Season Week 17`` and read
  85 frames that are not the header — ``2027 Preseason Week 3`` as regular week 3, and a
  week-17→18 advance as week 17, which stopped a season Stuck).
* **The glyphs are matched against Madden's condensed numerals** — the ten digit images
  trained from the PS5 attribute captures (``tools/madden_pilot/attribute_digits.json``),
  the same numeral font the hub header draws.
* **The year is read the same way, from the cell left of ``WEEK``** (JR's 2026-12-10 decision,
  audit-c1 M-4391 R1): a header OCR read without its year word (247 real frames) or with a year
  digit misread (a drawn 2027 read as 2021) gets its year from the picture, and a cell that cannot
  be read leaves the header unproven, so the caller stops rather than accepting another season's
  save at the same week.
* **An unsure read is no read.** One or two glyphs, each with a best/second-best template
  distance ratio under ``AMBIGUOUS``, and a value of 1-18, or ``None`` and the caller hands back.
  A wrong week would send a run at another week's game, which is worse than a hand-back.

Everything here is offline and deterministic: the same PNG and words always give the same week.
The two saved frames in the audit's report are the test fixtures
(``tests/test_madden_pilot_lv_fixes.py``), and 404 more saved hub frames with a readable week in
their OCR agree with it.
"""
from __future__ import annotations

import json
import os
import re

AMBIGUOUS = 0.85          # best / second-best template distance above this: not sure, no read
INK = 150                 # grey level of the header's white numerals on the hub's dark band
REGULAR_WEEKS = 18        # a regular-season week is 1-18; anything else is not a week
GLYPH_MIN = 0.6           # a drawn glyph's ink is at least this many band heights tall
COLON_MAX = 0.8           # a colon/period's ink box is under this many band heights
CELL_GAP = 1.5            # a week's digit cell begins within this many band heights of the K
CELL_SLACK = 0.35         # px of slack past the drawn week digits, in band heights
# The proportional cells are the **no-picture fallback only** (a dry-run fake or an offline replay
# frame, never a live look): measured off the drawn glyphs is the only live reading (M-4431 F1,
# M-4436 F1-b).
GLUED_YEAR_SPAN = 2.2     # a glued token's year cell, in token heights (4 numerals + their colon)
GLUED_WEEK_TRIM = 0.5     # ... and its trailing week digit's left edge, in token heights
WEEK_LETTERS_SPAN = 2.3   # a `WEEK<digits>` token's `WEEK` letters, in token heights

_YEAR = re.compile(r"20\d\d[.:,]?")
_WEEK = re.compile(r"WEEK")
# OCR's measured three-letter form of the drawn `WEEK`: the second E is lost and the word reads
# `WEK` (the 2026-12-14 fatigue frame `0190_HUB_WEEKLY`, a drawn `2026: WEEK 12`). Only the word
# right after the year on the header's own line is accepted as this, and the week still comes
# from the drawn glyphs, so it cannot widen what counts as the week (M-4878).
_WEEK_SHORT = re.compile(r"WEK")
# A year and the WEEK token OCR glued into one word (`2028:WEEKU`, `2027:WEEK`), a real hub
# header whose digit cell W1 measures inside the token (M-4373/JR, 2026-12-10).
_GLUED_YEAR_WEEK = re.compile(r"20\d\d[.:,]?WEEK\S*")
# ... and the same token that still carries a trailing glyph in its digit cell (`2027:WEEK6`).
# Only that shape is read from the token's own cells: a glued `2027:WEEK` whose digit OCR dropped
# is the documented no-read (`_anchor_words`), and the shape `2027:` + `WEEK` as two words is the
# ordinary band path, never this one.
_GLUED_WITH_DIGIT = re.compile(r"20\d\d[.:,]?WEEK\S+")
# The mixed shape CPU OCR produces (FATWINDOW4 2027 WEEK 6, M-4985): the glued year+WEEK token
# ends at WEEK and the week digit is its own word on the same line (`2027:WEEK` + `6`). Only one
# adjacent 1-2 character digit word in the header's own band counts, and the drawn glyphs still
# prove both cells.
_GLUED_YEAR_WEEK_ONLY = re.compile(r"20\d\d[.:,]?WEEK")
_DIGIT_WORD = re.compile(r"[0-9IL|!O]{1,2}")
_DIGIT_ALIASES = str.maketrans({"I": "1", "L": "1", "|": "1", "!": "1", "O": "0"})
# A `WEEK` word that carries its digits (`WEEKII` for a drawn `WEEK 11`, `WEEK3`): the year is its
# own word, and the week's digit cell is right of the letters. Both are read from the pixels.
_WEEK_CARRIED = re.compile(r"WEEK\S+")
# The sim overlay's own sentence, never the header (M-1395 LV1).
OVERLAY_WORDS = ("SIMULATING", "ADVANCING")

TEMPLATES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "attribute_digits.json")
_TEMPLATES = None         # ({"0".."9": array}, (height, width)) once loaded, False if unavailable


def load_templates(path=TEMPLATES_PATH):
    """Load the numeral template grid from `path` as ({digit: array}, (height, width))."""
    import numpy as np
    with open(path) as fh:
        doc = json.load(fh)
    h, w = doc["size"]
    return {d: np.array(v, float).reshape(h, w) for d, v in doc["digits"].items()}, (h, w)


def templates():
    """Madden's numeral templates, or None when the local template file is unavailable."""
    global _TEMPLATES
    if _TEMPLATES is None:
        try:
            _TEMPLATES = load_templates()
        except Exception:
            _TEMPLATES = False
    return _TEMPLATES or None


def overlay(frame):
    """True when the frame carries the sim overlay rather than a settled hub (M-1395 LV1).

    While Madden sims a week it draws its own sentence over the hub — ``Simulating 2026 Regular
    Season Week 17`` / ``ADVANCING TO NEXT WEEK`` — and the header underneath is mid-transition.
    Nothing on such a frame is read: not the band (the sentence has a year and a ``Week`` too,
    and the audit's fix took its digits), and not the hub header either (jobs.read_header calls
    this first), so the caller waits for the next settled look, as the parent did.
    """
    for text in _texts(frame):
        up = str(text).upper()
        if any(word in up for word in OVERLAY_WORDS):
            return True
    return False


def _texts(frame):
    """Every OCR string on the frame: its words and its lines (either may be the only copy)."""
    out = [str(w.get("text") or "") for w in getattr(frame, "words", []) or []]
    out += [str(line) for line in getattr(frame, "lines", []) or []]
    return out


def _runs(mask, min_h, max_w):
    """The glyph runs of one header cell, left to right, each cropped to its own ink box.

    A run taller than `min_h` and no wider than `max_w` is one glyph. A wider run is cut at its
    thinnest middle column (two digits that touch, as ``10`` can at 1920x1080); each half is kept
    only when it has ink of its own."""
    cols = mask.any(0)
    out, x, n = [], 0, len(cols)
    while x < n:
        if not cols[x]:
            x += 1
            continue
        start = x
        while x < n and cols[x]:
            x += 1
        part = mask[:, start:x]
        rows = [_ for _ in range(part.shape[0]) if part[_, :].any()]
        if not rows:
            continue
        if rows[-1] - rows[0] + 1 < min_h:
            continue
        if x - start > max_w:
            width = x - start
            profile = part.sum(0)
            lo, hi = max(1, int(width * 0.35)), max(2, int(width * 0.65))
            cut = lo + int(profile[lo:hi].argmin())
            for offset, piece in ((start, part[:, :cut]), (start + cut + 1, part[:, cut + 1:])):
                piece_rows = [_ for _ in range(piece.shape[0]) if piece[_, :].any()]
                if not piece_rows:
                    continue
                out.append((offset, piece[piece_rows[0]:piece_rows[-1] + 1]))
            continue
        out.append((start, part[rows[0]:rows[-1] + 1]))
    return out


def _match(glyph, found):
    """(digit, ratio) for one ink box, against the templates normalised to the template grid.

    A **plain distance match**, with no structural override (audit-cp M-4316 F2). A hole-count
    rule was measured to turn the corpus's 15 into 16 on 28 real frames while its one claimed
    repair — `PROTORUNA/week_14/0038` — was a frame that draws 15 and that the parent already read
    correctly; the cited `16 -> 15` failure did not exist. Ranking by distance alone is the
    behaviour the parent's 3,858 correct reads came from, and the two-upscale agreement in
    `_week_digits` is the second signal that guards it.
    """
    import numpy as np
    from PIL import Image
    entries, (height, width) = found
    image = Image.fromarray((glyph * 255).astype(np.uint8)).resize((width, height), Image.BILINEAR)
    sample = np.asarray(image) / 255.0
    distances = sorted((float(((sample - template) ** 2).sum()), digit)
                       for digit, template in entries.items())
    return distances[0][1], distances[0][0] / max(distances[1][0], 1e-9)


def _ink_row_band(pixels, x0, x1, y0, y1, mid):
    """The block of contiguous ink rows in `[y0, y1)` that holds row `mid` (else the nearest one).

    The OCR word box is generous: on `P6WINDOW/week_11/steps/0019` the `1]` box is 29 px tall while
    the glyphs are 16, and its bottom reaches into the headline below the header. `_runs` splits by
    column only, so a column that carries ink on both lines became one tall "glyph" and the cell
    read `7` for `11` (M-4299). The header is one line, so the crop is cut to the ink block the
    `WEEK` word's own middle row sits in."""
    rows = [row for row in range(max(0, int(y0)), int(y1))
            if (pixels[row, max(0, int(x0)):int(x1)] > INK).any()]
    if not rows:
        return None
    blocks, current = [], [rows[0]]
    for row in rows[1:]:
        if row == current[-1] + 1:
            current.append(row)
        else:
            blocks.append(current)
            current = [row]
    blocks.append(current)

    def distance(block):
        if block[0] <= mid <= block[-1]:
            return 0
        return min(abs(block[0] - mid), abs(block[-1] - mid))

    return min(blocks, key=distance)


def _pixels(png):
    """The frame's PNG as grayscale int pixels, or None when it is missing or unreadable."""
    if not png:
        return None
    try:
        import numpy as np
        from PIL import Image
        with Image.open(png) as image:
            return np.asarray(image.convert("L")).astype(int)
    except Exception:
        return None


def _line_band(pixels, x0, x1, top, height):
    """(first, last) ink rows of the line the box's own middle row sits in, or None.

    Only the contiguous ink block that holds that row counts, so a box that straddles two lines
    is refused instead of snapped to the nearest block (M-4436's suffix), and a box taller than
    the glyphs (the CPU backend's 31 px box around 16 px glyphs, or the 28 px box of F1-b) still
    finds the one line it holds."""
    rows = [row for row in range(max(0, int(top)), int(top + height))
            if (pixels[row, max(0, int(x0)):int(x1)] > INK).any()]
    if not rows:
        return None
    blocks, current = [], [rows[0]]
    for row in rows[1:]:
        if row == current[-1] + 1:
            current.append(row)
        else:
            blocks.append(current)
            current = [row]
    blocks.append(current)
    mid = int(top) + height / 2.0
    hit = [block for block in blocks if block[0] <= mid <= block[-1]]
    return (hit[0][0], hit[0][-1]) if len(hit) == 1 else None


def _column_runs(pixels, x0, x1, band):
    """[(start, end)] ink-column runs of the header line, left to right."""
    left = max(0, int(x0))
    mask = pixels[band[0]:band[-1] + 1, left:int(x1)] > INK
    if not mask.size:
        return []
    cols = mask.any(0)
    out, start = [], None
    for index, filled in enumerate(cols):
        if filled and start is None:
            start = index
        elif not filled and start is not None:
            out.append((left + start, left + index - 1))
            start = None
    if start is not None:
        out.append((left + start, left + len(cols) - 1))
    return out


def _run_height(pixels, run, band):
    """One run's own ink height inside the band."""
    sub = pixels[band[0]:band[-1] + 1, max(0, run[0]):run[1] + 1] > INK
    rows = [row for row in range(sub.shape[0]) if sub[row].any()]
    return (rows[-1] - rows[0] + 1) if rows else 0


def _token_right_edge(pixels, right, band):
    """The column just past the token's last glyph, found by the line's own blank after it.

    The OCR box can be narrower than the text it names (M-4474 N2: `2027:WEEK17` measured at ×0.6
    width ends inside the `17`, and a fixed edge there cut the run after its first digit, so the
    cell read 11). The token is the line's **last** content (both callers refuse a token with a
    word after it), so its end is the first blank run at least one glyph height wide: the gaps
    between glyphs, and the space between the letters and the week, are all much narrower. None
    when no such blank is found within a few token widths — the caller hands back rather than
    reading a cut digit.
    """
    band_h = band[-1] - band[0] + 1
    blank_needed = max(8, band_h)
    limit = min(int(pixels.shape[1]), int(right) + max(96, 6 * band_h))
    x = max(0, int(right))
    blank = 0
    while x < limit:
        if (pixels[band[0]:band[-1] + 1, x] > INK).any():
            blank = 0
        else:
            blank += 1
            if blank >= blank_needed:
                return x - blank + 1
        x += 1
    return None


def _token_cells(png, box, letters_at_left):
    """(year runs, WEEK letter runs, week digit runs, band) for a header token, or None.

    Every cell is located from the **drawn glyphs**, never from a fraction of the OCR box:

    * M-4431 F1: the glued week cell was the last 0.5 token heights of the token, so a drawn
      two-digit week showed only its second digit (`WEEK 17` read 7, `WEEK 14` read 4).
    * M-4436 F1-b: the carried letters cell was 2.3 × the OCR box height, so a 28 px box around
      16 px glyphs ran past the drawn `11` onto the line below and read 5.

    The line is the ink block holding the box's own middle row. Its glyph runs are read left to
    right: the year is the four runs before the drawn `WEEK` letters (a colon run separates them
    when it is drawn), the letters are `W E E K` (the two E's are one glyph, and both the W and
    the K are wider), and the week cell starts at the first blank column after the K. Anything
    that does not parse this way is None, so the caller hands back rather than guesses."""
    pixels = _pixels(png)
    if pixels is None:
        return None
    try:
        x, y, width, height = [float(v) for v in box[:4]]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if height < 8:
        return None
    # A token's OCR box can start inside its first glyph: the W of a carried `WEEK<digits>`
    # starts up to 4 px left of its box (`2027:` + `WEEK11`, box x 273 on a drawn W at 270), and
    # the week digits can sit past the box's right edge. The left edge is walked back only
    # through adjacent ink, so a preceding glyph (the year's colon) is never swallowed.
    right = x + width + max(12.0, round(height * 1.6))
    band = _line_band(pixels, x, right, y, height)
    if band is None:
        return None
    band_h = band[-1] - band[0] + 1
    # The box can end inside the drawn week (M-4474 N2): extend to the token's own blank column so
    # a cut run never reads as a shorter week (`2027:WEEK17` read 11 through a ×0.6-wide box).
    right = _token_right_edge(pixels, right, band)
    if right is None:
        return None
    left = int(x)
    floor = max(0, int(x - max(6.0, height * 0.6)))
    while left > floor and (pixels[band[0]:band[-1] + 1, left - 1] > INK).any():
        left -= 1
    runs = _column_runs(pixels, left, right, band)
    if not runs:
        return None
    if letters_at_left:
        year, letters, digits = [], runs[:4], runs[4:]
    else:
        colon = None
        for index, run in enumerate(runs[:7]):
            narrow = run[1] - run[0] + 1 <= 0.5 * band_h
            short = _run_height(pixels, run, band) < COLON_MAX * band_h
            if narrow and short:
                colon = index
                break
        if colon is not None:
            year, letters, digits = runs[:colon], runs[colon + 1:colon + 5], runs[colon + 5:]
        else:
            year, letters, digits = runs[:4], runs[4:8], runs[8:]
        if len(year) != 4:
            return None
    if len(letters) != 4:
        return None
    heights = [_run_height(pixels, run, band) for run in letters]
    widths = [run[1] - run[0] + 1 for run in letters]
    if any(height < GLYPH_MIN * band_h for height in heights):
        return None
    if (abs(widths[1] - widths[2]) > 0.3 * max(widths[1], widths[2])
            or widths[0] < widths[1] or widths[3] < widths[1]):
        return None                     # W E E K: the two E's are one glyph; W and K are wider
    cell = []
    for run in digits:
        if not cell:
            if run[0] - letters[-1][1] > CELL_GAP * band_h:
                return None             # nothing is drawn in the week's digit cell
            cell.append(run)
            continue
        if run[0] - cell[-1][1] > CELL_GAP * band_h:
            break                       # the next word is not this week
        cell.append(run)
        if len(cell) == 2:
            break
    if not cell:
        return None
    if any(_run_height(pixels, run, band) < GLYPH_MIN * band_h for run in cell):
        return None
    return year, letters, cell, band


def _crop_and_match(png, week_box, scale=1, digit_box=None, limit=None, left=None):
    """Crop the week's digit cell and match templates; the `WEEK` word's box anchors it.

    The crop starts **just right of the `WEEK` word**, never at the OCR digit word's own left
    edge (audit-cp M-4316 F1). The CPU OCR's digit box is measured to begin *inside* the first
    glyph (`P6WINDOW/week_03/0016`: the box starts at x 313 while the drawn 3 starts at 312, and
    the same on five more P6WINDOW frames), so anchoring on it clipped the glyph and every
    upscale read `1` — a confident wrong week that `_verify_loaded` then trusted. The digit box
    is used only to **bound the right edge**: it can widen the cell when OCR's own word is wider
    than the fixed 2.6-height span, and never move the left edge into the glyph. With no digit
    word the cell is the same span, which is what holds two digits.

    `left` is a measured cell start from the drawn glyphs (audit-cp M-4514 F1): the first blank
    column after the drawn `K`. The OCR WEEK box can be drawn wider than the word, and its right
    edge then starts inside the first digit (a widened box read a drawn 8 as 1 and a spaced
    `WEEK 11` as 1); the measured start reads the whole week instead. None keeps the box's edge.

    `limit` is the cell's right edge when the caller measured it from the drawn glyphs (the
    glued/carried paths, M-4431/M-4436): the cell then ends past the last drawn digit and never
    runs into the next word on the line. It can only narrow the span, never widen it."""
    if not png:
        return None
    found = templates()
    if found is None:
        return None
    try:
        import numpy as np
        from PIL import Image
        image = Image.open(png).convert("L")
    except Exception:
        return None                      # a frame saved without its PNG, or an unreadable one
    height = int(week_box[3])
    if height < 8:
        return None
    pixels = np.asarray(image).astype(int)
    x0 = int(week_box[0] + week_box[2]) + 1
    if left is not None:
        x0 = int(left)
    x1 = x0 + max(8, round(height * 2.6))
    if digit_box is not None:
        right = int(digit_box[0] + digit_box[2]) + max(2, round(height * 0.35))
        x1 = max(x1, right)
    if limit is not None:
        x1 = max(x0 + 4, min(x1, int(limit)))
    top = int(week_box[1])
    band = _ink_row_band(pixels, x0, x1, top, int(top + height), int(top + height / 2))
    if band is None:
        return None
    try:
        crop = image.crop((x0, band[0], x1, band[-1] + 1))
        if scale > 1:
            crop = crop.resize((crop.width * scale, crop.height * scale), Image.BICUBIC)
        glyphs = np.asarray(crop).astype(int)
    except Exception:
        return None
    if glyphs.size == 0:
        return None
    scaled_h = (band[-1] - band[0] + 1) * scale
    runs = _runs(glyphs > INK, max(6, round(scaled_h * 0.5)), round(scaled_h * 1.4))
    if not runs or len(runs) > 2:
        return None
    digits, ratios = "", []
    for _, glyph in runs:
        digit, ratio = _match(glyph, found)
        digits += digit
        ratios.append(ratio)
    if not digits.isdigit() or not 1 <= int(digits) <= REGULAR_WEEKS:
        return None
    if any(ratio > AMBIGUOUS for ratio in ratios):
        return None                      # not sure enough: never guess the week
    return int(digits)


def digits_from_band(png, year_box, week_box, digit_box=None, limit=None):
    """The week's digits from the grayscaled band right of `week_box`, or None.

    The cell starts just right of the ``WEEK`` word and runs about 2.6 digit heights; it is
    cropped, thresholded and matched at two upscales that must agree (`_week_digits`). `digit_box`
    is the OCR digit word's own box where the line carried one; it can only widen the cell's right
    edge — it never moves the left edge into the first glyph, which the CPU OCR's digit box is
    measured to straddle (M-4316 F1). `limit` caps the cell's right edge at the drawn glyphs' own
    end where the caller measured them. Returns an int 1-18."""
    return _week_digits(png, week_box, digit_box=digit_box, limit=limit)


def _week_digits(png, week_box, digit_box=None, limit=None, left=None):
    """The week's digits, read at two independent upscales that have to agree, or None.

    A single upscale can be confidently wrong in a way no ratio gate sees (M-4299/M-4307: the
    recheck's own crop read the corpus's drawn 15 as 16 on 28 real frames). Two upscales are
    therefore two readings, and a disagreement is no read; one `None` is a refusal too — an
    upscale that cannot decide is saying the cell is not clear. On the 3,984-frame header corpus
    the two agree on every frame that reads, and this agreement is the second signal that lets the
    plain distance match stand without a structural override (audit-cp M-4316 F2)."""
    readings = [_crop_and_match(png, week_box, scale=scale, digit_box=digit_box, limit=limit, left=left)
                for scale in (3, 4)]
    if readings[0] is None or readings[0] != readings[1]:
        return None
    return readings[0]


def _frame_dimensions(frame):
    """(width, height) from `frame.png` or `frame.size`, else (None, None)."""
    png = getattr(frame, "png", None)
    if png:
        try:
            from PIL import Image
            with Image.open(png) as img:
                w, h = img.size
            if w > 0 and h > 0:
                return float(w), float(h)
        except Exception:
            pass
    size = getattr(frame, "size", None)
    if size and len(size) == 2 and size[0] > 0 and size[1] > 0:
        return float(size[0]), float(size[1])
    return None, None


def glued_cells(token, png=None):
    """(year cell, week cell) for a header OCR glued into one `YYYY:WEEK<glyph>` token.

    Both cells are **measured from the drawn glyphs** where the frame's picture can be read
    (M-4431 F1): the year cell ends at the last drawn year digit, and the week cell ends at the
    drawn `K`, so `_crop_and_match`'s "right of the week word" rule lands on the first digit of
    the week and not on a fixed trim of the token (`GLUED_WEEK_TRIM` h saw only the second digit of
    a drawn two-digit week). The week word keeps `glued_from` so the readers that must not treat
    it as a drawn `WEEK` word can tell it apart.

    The proportional cells are the fallback only for a frame with no readable picture (a dry-run
    fake or an offline replay), which is never a live look: the year span is about 2.2 h and the
    trailing week digit starts 0.5 h left of the token's right edge."""
    box = [float(v) for v in token["box"][:4]]
    x, y, width, height = box
    cells = _token_cells(png, box, letters_at_left=False)
    if cells is not None:
        year_runs, letter_runs, digit_runs, band = cells
        year = {"text": str(token.get("text") or ""), "line": token.get("line"),
                "box": [year_runs[0][0], band[0],
                        year_runs[-1][1] - year_runs[0][0] + 1, band[-1] - band[0] + 1]}
        week = {"text": "WEEK", "line": token.get("line"), "glued_from": list(token["box"]),
                "box": [letter_runs[0][0], band[0],
                        letter_runs[-1][1] - letter_runs[0][0] + 1, band[-1] - band[0] + 1],
                "right": digit_runs[-1][1] + 1 + max(2, round((band[-1] - band[0] + 1) * CELL_SLACK))}
        return year, week
    if _pixels(png) is not None:
        # A real frame whose token cells cannot be measured proves nothing (M-4474 N2): the
        # proportional cells are the no-picture fallback only, and from a real picture they start
        # inside the drawn week (a ×0.6-wide `2027:WEEK17` box read the trailing 11). The caller
        # hands back an unproven WEEK header and `_verify_loaded` stops, never a cut digit.
        return None
    year = {"text": str(token.get("text") or ""), "line": token.get("line"),
            "box": [x, y, max(8.0, height * GLUED_YEAR_SPAN), height]}
    week = {"text": "WEEK", "line": token.get("line"), "glued_from": list(token["box"]),
            "box": [x, y, max(8.0, width - max(4.0, height * GLUED_WEEK_TRIM)), height]}
    return year, week


def _glued_digit_partner(word, following, width, height):
    """The one adjacent 1-2 digit word after a glued `YYYY:WEEK` token, or None.

    The mixed shape (FATWINDOW4 `2027:WEEK` + `6`, M-4985) is the header only when the token ends
    at WEEK, exactly one word follows it on the same line, that word is 1-2 digits (aliases
    allowed), both sit in the header's own band and overlap vertically, and the digit sits within
    about one glyph gap of the token's right edge. A sentence, a word after it, a far-off number
    or another line's digit proves nothing, so every refusal the anchors kept still holds."""
    if not _GLUED_YEAR_WEEK_ONLY.fullmatch(str(word.get("text") or "").strip().upper()):
        return None
    if len(following) != 1:
        return None
    digit = following[0]
    text = str(digit.get("text") or "").strip().upper()
    if not _DIGIT_WORD.fullmatch(text):
        return None
    try:
        bx, by, bw, bh = [float(v) for v in word["box"][:4]]
        dx, dy, dw, dh = [float(v) for v in digit["box"][:4]]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if not (width and height and 0.10 <= by / height <= 0.23 and bx / width <= 0.18):
        return None
    gap = dx - (bx + bw)
    if not (-2.0 <= gap <= max(8.0, 0.5 * bh)):
        return None
    if min(by + bh, dy + dh) - max(by, dy) <= 0:
        return None
    return digit


def _glued_pair(frame):
    """(token, digit word or None) for the frame's glued header token, else (None, None).

    Two accepted shapes: the whole header in one word carrying its digit (`2027:WEEK6`), with
    nothing after it, and the mixed CPU shape whose token ends at WEEK followed by exactly one
    adjacent digit word on the same line (`2027:WEEK` + `6`, M-4985). Both are gated to the
    header's own measured band."""
    if frame is None or overlay(frame):
        return None, None
    width, height = _frame_dimensions(frame)
    if not width or not height:
        return None, None
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    found = []
    for line in groups.values():
        words = sorted(line, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        for index, word in enumerate(words):
            text = str(word.get("text") or "").strip().upper()
            if _GLUED_WITH_DIGIT.fullmatch(text):
                if words[index + 1:]:
                    continue          # a sentence after the token is not the header
                bx, by = float(word["box"][0]), float(word["box"][1])
                if not (0.10 <= by / height <= 0.23 and bx / width <= 0.18):
                    continue
                found.append((word, None))
                continue
            digit = _glued_digit_partner(word, words[index + 1:], width, height)
            if digit is not None:
                found.append((word, digit))
    return found[0] if len(found) == 1 else (None, None)


def glued_token(frame):
    """The frame's header line when OCR glued it into one `YYYY:WEEK<glyph>` token, else None.

    The measured shape (2026-12-10, the RPLY replay's 2027 WEEK 5 loads, four looks on two OCR
    backends): the whole header `2027: WEEK 5` arrives as ONE word `2027:WEEK6` - glued, and with
    its digit misread - so `_anchor_words` finds no separate `WEEK` word and every read that needs
    the digit cell returns nothing. The mixed CPU shape `2027:WEEK` + `6` on one line (M-4985)
    qualifies too when the single adjacent digit word is in the header band. The token is the
    header only when it is the band's own line: inside the measured band box (the same 0.10-0.23
    height, 0.18 width gate as `_header_words`), nothing after it on its line, and no overlay."""
    token, _digit = _glued_pair(frame)
    return token


def carried_week_word(week_token, qualifies=True, png=None):
    """The `WEEK` letters' own box when the week word carries its digits (`WEEKII`), else None.

    The 2027 WEEK 11 load of the RPLY replay (2026-12-10) read `2027:` then `WEEKII`: the year its
    own word, and `WEEK` with `11` drawn **inside** the token as two narrow `I`s. `_WEEK_RE` in
    `read_header` still matches that line and would translate `II` to 11 - OCR's digit, not the
    drawn one (a drawn 13 reads `WEEKII` too) - so the week has to come from the pixels.

    The box is the **drawn** `WEEK` letters, measured from the frame's picture: it ends at the
    drawn `K`, so the cell right of it is the whole drawn week (`11`, not the 2.3 × OCR-box-height
    slice that ran onto the line below and read 5, M-4436 F1-b). A frame with no readable picture
    (never a live look) keeps the proportional span."""
    if not qualifies:
        return None
    try:
        box = [float(v) for v in week_token["box"][:4]]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    cells = _token_cells(png, box, letters_at_left=True)
    if cells is not None:
        _year_runs, letter_runs, digit_runs, band = cells
        return {"text": "WEEK", "line": week_token.get("line"), "carried": True,
                "box": [letter_runs[0][0], band[0],
                        letter_runs[-1][1] - letter_runs[0][0] + 1, band[-1] - band[0] + 1],
                "right": digit_runs[-1][1] + 1
                + max(2, round((band[-1] - band[0] + 1) * CELL_SLACK))}
    if _pixels(png) is not None:
        # A live look whose letters cannot be measured proves nothing (M-4474 N1): the OCR box's
        # own right edge can fall inside the drawn digits when the box is narrower than the text
        # (`WEEK11` in a 39 px box over a drawn `WEEK 11`), and a cell cropped from there read the
        # trailing digit as the week at both upscales (a 2027/W1 save was accepted on both tiles).
        # The header stays a carried WEEK header with no week, which `_verify_loaded` stops on.
        return {"text": "WEEK", "line": week_token.get("line"), "carried": True,
                "unproven": True, "box": [box[0], box[1], max(1.0, box[2]), box[3]]}
    return {"text": "WEEK", "line": week_token.get("line"), "carried": True,
            "box": [box[0], box[1], max(8.0, box[3] * WEEK_LETTERS_SPAN), box[3]]}


def read_carried_header(frame):
    """{"year", "phase": "WEEK", "week"} when the `WEEK` word carries its digits, else None.

    None means the frame has no such header, so every other read path applies. Both cells are read
    from the frame's own pixels at two upscales that must agree - the week right of the drawn
    `WEEK` letters, the year left of it - and one that cannot be proved is handed back as an
    unproven WEEK header, which is what `_verify_loaded` stops on.

    **A year the pixels cannot prove leaves the header unproven** (JR's R1-b ruling, audit-c1
    M-4436 F2-b): the OCR year word is no stand-in on a real frame whose picture exists, exactly as
    the ordinary path has it. A frame with no picture (a dry-run fake or an offline replay) keeps
    the OCR year, the audit's own no-PNG class."""
    year_word, week_word, _ = _header_words(frame)
    if week_word is None or not week_word.get("carried"):
        return None
    png = getattr(frame, "png", None)
    # A carried token whose drawn letters could not be measured on a real frame proves no week
    # (M-4474 N1): the OCR box's edge can sit inside the digits, so a cell from there is a cut
    # read, never a week. The header is handed back unproven and `_verify_loaded` stops.
    week = None if week_word.get("unproven") else _week_digits(
        png, week_word["box"], limit=week_word.get("right"))
    drawn = _crop_and_match_year(png, year_word, scale=3)
    if drawn is None and year_word is not None and not (png and has_picture(frame)):
        try:
            drawn = int(_YEAR.match(str(year_word.get("text") or "").strip()).group(0).rstrip(".:,"))
        except (AttributeError, ValueError, TypeError):
            drawn = None
    if week is None or drawn is None:
        return {"year": drawn, "phase": "WEEK", "week": None}
    return {"year": drawn, "phase": "WEEK", "week": week}


def read_glued_header(frame):
    """{"year", "phase": "WEEK", "week"} for a glued `YYYY:WEEK<glyph>` header, or None.

    None means the frame has no glued header token, so every other read path applies. A glued
    token whose cells do not prove is handed back as an **unproven** WEEK header (`week: None`,
    the OCR year where it has one), which is what `_verify_loaded` stops on - the same contract as
    the colon and weekless band reads.

    **Every cell is measured from the drawn glyphs** (M-4431 F1): the week cell starts at the first
    blank column after the drawn `K`, so a drawn two-digit week is read whole at two upscales that
    must agree (a fixed trim of the token read only its second digit: 17 as 7, 14 as 4, and
    accepted a save at that wrong week). A week the cell cannot prove stays unproven, never a
    guessed digit, and the year is the drawn year cell - a year the pixels cannot prove leaves the
    header unproven too (JR's R1-b ruling).

    Measured (1920x1080, both OCR backends): `2027:WEEK17` reads 17 and `2028:WEEKU` reads 14 at
    both upscales, and the same screen's 16 px header reads 5; the CPU backend's 31 px token box is
    measured the same way, so its look proves the drawn week rather than stopping on the box."""
    token, digit_word = _glued_pair(frame)
    if token is None:
        return None
    png = getattr(frame, "png", None)
    cells = glued_cells(token, png)
    if cells is None:
        match = re.match(r"(20\d\d)", str(token.get("text") or "").strip())
        return {"year": int(match.group(1)) if match else None, "phase": "WEEK", "week": None}
    year_cell, week_cell = cells
    week = _week_digits(png, week_cell["box"],
                        digit_box=digit_word["box"] if digit_word is not None else None,
                        limit=week_cell.get("right"))
    drawn = _crop_and_match_year(png, year_cell, scale=3)
    if digit_word is not None and week is not None:
        # The mixed shape carries its OCR digit as its own word, so the pixel reread still has to
        # agree with it (ordinary path, M-4441 F3): a digit word that says another week than the
        # drawn cell proves nothing and the header is handed back unproven.
        ocr_digit = str(digit_word.get("text") or "").strip().upper().translate(_DIGIT_ALIASES)
        if not ocr_digit.isdigit() or int(ocr_digit) != week:
            week = None
    if week is None or drawn is None:
        match = re.match(r"(20\d\d)", str(token.get("text") or "").strip())
        return {"year": drawn if drawn is not None else (int(match.group(1)) if match else None),
                "phase": "WEEK", "week": None}
    return {"year": drawn, "phase": "WEEK", "week": week}


def _glued_week(png, week_cell):
    """The glued token's drawn week, at two upscales that agree; 1-18, else None."""
    week = _week_digits(png, week_cell["box"], limit=week_cell.get("right"))
    return week if week is not None and 1 <= week <= REGULAR_WEEKS else None


def _header_words(frame):
    """(year_word, week_word, digit_word) for the frame's one header-band `<year> WEEK [n]` line.

    `digit_word` is the OCR word in the digit cell, or None when OCR dropped the digit. Only the
    header line qualifies: the year word, then `WEEK`, both inside the band's own measured box,
    with at most one short word after them (M-1395 LV1's overlay is refused by `overlay`).
    A header OCR glued into one `YYYY:WEEK<glyph>` token qualifies too, and is handed back as its
    two measured cells (`glued_cells`): the year cell from the token's left edge, the week cell
    from its right edge (the week word carries `glued_from`, the token's own box)."""
    if frame is None or overlay(frame):
        return None, None, None
    width, height = _frame_dimensions(frame)
    if not width or not height:
        return None, None, None
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    glued = glued_token(frame)
    if glued is not None:
        cells = glued_cells(glued, getattr(frame, "png", None))
        if cells is None:
            return None, None, None
        year_cell, week_cell = cells
        return year_cell, week_cell, None
    qualifying = []
    for line in groups.values():
        words = sorted(line, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        for index, word in enumerate(words[:-1]):
            if not _YEAR.fullmatch(str(word.get("text") or "").strip()):
                continue
            nxt = str(words[index + 1].get("text") or "").strip()
            carried = carried_week_word(words[index + 1],
                                        _WEEK_CARRIED.fullmatch(nxt.upper())
                                        and not nxt.upper().startswith("WEEKLY")
                                        and nxt == nxt.upper() and not words[index + 2:],
                                        png=getattr(frame, "png", None))
            bx, by = float(word["box"][0]), float(word["box"][1])
            if not (0.10 <= by / height <= 0.23 and bx / width <= 0.18):
                continue
            if carried is not None:
                qualifying.append((word, carried, None))
                continue
            if not (_WEEK.fullmatch(nxt.upper()) or _WEEK_SHORT.fullmatch(nxt.upper())):
                continue
            rest = words[index + 2:]
            if len(rest) > 1:
                continue
            if len(rest) == 1 and len(str(rest[0].get("text") or "").strip()) > 2:
                continue
            week_word = words[index + 1]
            if _WEEK_SHORT.fullmatch(nxt.upper()):
                # The drawn letters are 4 runs even when OCR reads `WEK`; the cell is measured from
                # them by `reread_week_digits` (M-4878).
                week_word = {**week_word, "short": True}
            qualifying.append((word, week_word, rest[0] if rest else None))
    if len(qualifying) != 1:
        return None, None, None
    return qualifying[0]


def _find_header_words(frame):
    """(year_word, week_word) when `frame` is the header band's own line (digit word not needed)."""
    year, week, _ = _header_words(frame)
    return year, week


def _crop_and_match_year(png, year_word, scale=3):
    """Crop the 4-digit year cell in `year_word` (upscaled by `scale`) and match templates."""
    if not png:
        return None
    found = templates()
    if found is None:
        return None
    box = year_word["box"]
    height = int(box[3])
    if height < 8:
        return None
    try:
        import numpy as np
        from PIL import Image
        image = Image.open(png).convert("L")
    except Exception:
        return None
    x0 = max(0, int(box[0]) - 2)
    y0 = int(box[1])
    x1 = int(box[0] + box[2]) + 2
    pixels = np.asarray(image).astype(int)
    band = _ink_row_band(pixels, x0, x1, y0, int(y0 + height), int(y0 + height / 2))
    if band is None:
        return None
    try:
        crop = image.crop((x0, band[0], x1, band[-1] + 1))
        if scale > 1:
            crop = crop.resize((crop.width * scale, crop.height * scale), Image.BICUBIC)
        glyphs = np.asarray(crop).astype(int)
    except Exception:
        return None
    if glyphs.size == 0:
        return None
    scaled_h = (band[-1] - band[0] + 1) * scale
    runs = _runs(glyphs > INK, max(6, round(scaled_h * 0.72)), round(scaled_h * 1.4))
    text = str(year_word.get("text") or "").strip()
    if len(runs) == 5 and text[-1:] in ".:,":
        runs = runs[:4]
    if len(runs) != 4:
        return None
    digits, ratios = "", []
    for _, glyph in runs:
        digit, ratio = _match(glyph, found)
        digits += digit
        ratios.append(ratio)
    if not digits.isdigit() or not 2000 <= int(digits) <= 2099:
        return None
    if any(ratio > AMBIGUOUS for ratio in ratios):
        return None
    return int(digits)


def year_from_band(png, week_box, scale=3):
    """The hub header's 4-digit year read from the pixels **left of the `WEEK` word**, or None.

    The year is drawn in the same condensed numerals as the week (``2027: WEEK 3``), and OCR can
    drop it entirely — the 247 yearless header frames of M-4342 Y1 — or read one of its digits
    wrong (``2021`` for a drawn ``2027``, p5loop3). The cell is found from the header line's own
    geometry, never from an OCR digit: the crop ends just left of the ``WEEK`` word, runs about
    4.4 character heights back, is cut to the ink row the ``WEEK`` word sits in, and its glyph runs
    are taken from the right **as one contiguous cell** — the digits and their colon/period are
    separated by a couple of pixels, while the card or tab label further left is a wider gap away.

    Four glyph runs are matched against Madden's numerals at `scale`; a fifth run is dropped only
    when it is a period/colon (well under half the width of the digits). An unsure glyph or a run
    count other than four is **no read** (audit-c1 M-4391 R1: the year has to be proved from the
    pixels, or the caller stops — a wrong year would accept another season's save).

    Checked on the audit's 4,105-frame header corpus: wherever **both** this function and
    `_crop_and_match_year` (the OCR year word's own box) read, they read the same year — 3,922
    frames, 0 disagreements; on another 69 frames the year word reads and this cell does not, so
    the colon path falls back to the OCR year there when the frame has no readable picture (a
    real look's unreadable year is unproven, R1-b, T-23); both read nothing on 114. It reads the year on
    all five yearless Y1 fixtures (2026, 2026, 2028, 2027, 2026), which have no year word at all.
    """
    if not png:
        return None
    found = templates()
    if found is None:
        return None
    try:
        import numpy as np
        from PIL import Image
        image = Image.open(png).convert("L")
    except Exception:
        return None
    height = int(week_box[3])
    if height < 8:
        return None
    pixels = np.asarray(image).astype(int)
    x1 = int(week_box[0]) - max(1, round(height * 0.12))
    top = int(week_box[1])
    # The line is found over the `WEEK` word's own columns. The year crop's 4.4-height span can
    # reach a decoration left of the year (the hub's vertical stroke at x≈199) that bridges the
    # header line and the line below, and the merged band then reads the year digits together with
    # the next line's glyphs (the 2026-12-14 fatigue frame `0019_HUB_WEEKLY_DRAFT_CARD`, a drawn
    # `2026: WEEK 1` whose year read failed, M-4878). The `WEEK` word is on the header line by
    # definition, so its own columns give that line's ink rows.
    band = _ink_row_band(pixels, int(week_box[0]), int(week_box[0] + week_box[2]),
                         top, int(top + height), int(top + height / 2))
    x0 = max(0, x1 - round(height * 4.4))
    if band is None:
        band = _ink_row_band(pixels, x0, x1, top, int(top + height), int(top + height / 2))
    if band is None:
        return None
    if x1 - x0 < height * 2:
        return None
    try:
        crop = image.crop((x0, band[0], x1, band[-1] + 1))
        if scale > 1:
            crop = crop.resize((crop.width * scale, crop.height * scale), Image.BICUBIC)
        glyphs = np.asarray(crop).astype(int)
    except Exception:
        return None
    if glyphs.size == 0:
        return None
    scaled_h = (band[-1] - band[0] + 1) * scale
    runs = _runs(glyphs > INK, max(6, round(scaled_h * 0.5)), round(scaled_h * 1.4))
    if not runs:
        return None
    # The year cell is the contiguous run of glyphs next to `WEEK`; anything further left is the
    # card/tab label, separated by a wider gap than the digits' own. A gap **at least** the
    # threshold separates too: on the 2026-12-14 FATWINDOW2 Week 4 frame (M-4948) the CPU backend's
    # 28 px OCR box round a 16 px glyph gave a 10 px threshold, and the bright left header graphic
    # at x145..218 ends exactly 10 px before the first drawn year digit at x229. The strict `>`
    # merged it into the year cell (6 runs, no read); the equality case is that separator.
    gap = max(2, round(height * 0.35)) * scale
    cell = [runs[-1]]
    for offset, glyph in reversed(runs[:-1]):
        if cell[0][0] - (offset + glyph.shape[1]) >= gap:
            break
        cell.insert(0, (offset, glyph))
    if len(cell) == 5:
        widths = [glyph.shape[1] for _, glyph in cell]
        if widths[-1] * 2 < max(widths[:-1]):
            cell = cell[:-1]                  # the period/colon after the year
    if len(cell) != 4:
        return None
    digits, ratios = "", []
    for _, glyph in cell:
        digit, ratio = _match(glyph, found)
        digits += digit
        ratios.append(ratio)
    if not digits.isdigit() or not 2000 <= int(digits) <= 2099:
        return None
    if any(ratio > AMBIGUOUS for ratio in ratios):
        return None
    return int(digits)


def has_picture(frame):
    """True when the frame's own PNG is on disk and a picture PIL can open.

    The ordinary path uses this to tell a **real look** — whose year cell failing to read leaves
    the header unproven (JR's R1-b ruling, audit-c1 M-4413 F3) — from a synthetic or offline frame
    (a dry-run fake, a replay with no PNG, a test's stub bytes) that keeps the OCR-year fallback.
    A missing path, a stub file or an unreadable image is not a picture."""
    png = getattr(frame, "png", None)
    if not png:
        return False
    try:
        from PIL import Image
        with Image.open(png) as image:
            image.verify()
        return True
    except Exception:
        return False


def header_ink(frame):
    r"""The brightest gray (0-255) inside the OCR boxes of the hub header line, or None.

    The header line is the one OCR line carrying a ``20\d\d`` year token and ``WEEK`` (case
    insensitive). Its words' boxes form one union rectangle; the max grayscale pixel in that
    rectangle is the line's ink. A dim mid-transition hub fade (FATWINDOW6 2028 WEEK 16, max
    grey 123) is below `INK` 150 while a settled hub header is 255; a fixed header cell cannot
    be used because `HUB_GAMEDAY` draws its header elsewhere.

    None when there is no such line, or no PNG / unreadable picture (a dry-run fake or replay
    with no picture has no ink to judge). Pure, reads only the frame's PNG."""
    png = getattr(frame, "png", None)
    if not png:
        return None
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    line_words = None
    for words in groups.values():
        ordered = sorted(words, key=lambda w: float(w["box"][0]))
        text = " ".join(str(w.get("text") or "") for w in ordered).upper()
        if re.search(r"20\d\d", text) and "WEEK" in text:
            line_words = ordered
            break
    if not line_words:
        return None
    pixels = _pixels(png)
    if pixels is None or not getattr(pixels, "size", 0):
        return None
    try:
        x0 = int(min(float(w["box"][0]) for w in line_words))
        y0 = int(min(float(w["box"][1]) for w in line_words))
        x1 = int(max(float(w["box"][0]) + float(w["box"][2]) for w in line_words))
        y1 = int(max(float(w["box"][1]) + float(w["box"][3]) for w in line_words))
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    height, width = pixels.shape[:2]
    x0, x1 = max(0, x0), min(width, x1)
    y0, y1 = max(0, y0), min(height, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    return int(pixels[y0:y1, x0:x1].max())


def header_dim(frame):
    """True when the header line is dim: its ink exists and is below `INK` (`header_ink`)."""
    ink = header_ink(frame)
    return ink is not None and ink < INK


def drawn_year(frame):
    """The hub header's 4-digit year read from the pixels **of its own line**, or None.

    For the ordinary OCR path: `read_header`'s first read is a line whose year *and* week digit
    OCR both read (`2028: WEEK 1`), so nothing looked at the picture. The year word is what OCR
    misreads — 103 of the corpus's frames draw 2026 and read `2028:` (55 of them then accepted a
    2028 save at the drawn week) and 50 draw 2027 and read `2021:` — so the drawn year wins
    wherever the cell can be read (JR's 2026-12-10 decision, audit-c1 M-4403 R1-b);
    `year_from_band` reads all 153 of those frames correctly. `None` is "the cell did not read":
    the ordinary caller now leaves the header unproven (`week: None`, a stop) on a real frame
    whose PNG exists (JR's R1-b ruling, audit-c1 M-4413 F3), and keeps the OCR year only for a
    frame with no PNG (a dry-run fake or an offline replay). The colon band path still falls back
    to the OCR year for its own reads.
    """
    _, week = _find_header_words(frame)
    if week is None:
        return None
    if week.get("glued_from"):
        # A glued token's week cell is a measured slice of the token, not a drawn `WEEK` word, so
        # its year is the token's own left cell rather than the pixels left of that slice.
        year, _week = _find_header_words(frame)
        return _crop_and_match_year(getattr(frame, "png", None), year, scale=3)
    return year_from_band(getattr(frame, "png", None), week["box"])


def reread_week_digits(frame):
    """Re-read the hub header's week digits from the PNG as a second signal.

    Used by `_verify_loaded` and `_headers_agree` to verify any week OCR disagreement against the
    frame's own pixels (M-3707/M-3708) when `_header_words` finds a unique header-band
    `<year> WEEK [n]` line. The crop starts just right of the ``WEEK`` word; the OCR digit word's
    own box, where the line carried one, only bounds the cell's right edge (M-4316 F1). Two
    upscales have to agree (`_week_digits`). Returns int 1-18, or None."""
    _, week_word, digit_word = _header_words(frame)
    if week_word is None or week_word.get("unproven"):
        return None
    if week_word.get("short"):
        # `WEK`: the OCR box ends inside the drawn K, so the cell is measured from the drawn
        # letters (M-4878) — the same cell `read_band_header` reads.
        png = getattr(frame, "png", None)
        cells = _token_cells(png, week_word["box"], letters_at_left=True)
        if cells is None:
            return None
        _year_runs, letters, digit_runs, band = cells
        left = letters[-1][1] + 1
        limit = digit_runs[-1][1] + 1 + max(2, round((band[-1] - band[0] + 1) * CELL_SLACK))
        return _week_digits(png, week_word["box"],
                            digit_box=digit_word["box"] if digit_word is not None else None,
                            limit=limit, left=left)
    return _week_digits(getattr(frame, "png", None), week_word["box"],
                        digit_box=digit_word["box"] if digit_word is not None else None,
                        limit=week_word.get("right"))


def _drawn_week_cell_left(png, week_box):
    """The first pixel column after the drawn `WEEK` word's `K`, or None.

    Located by the same glyph-run parse the glued/carried cells use (`_token_cells`, letters at
    the left), so the start never depends on how wide OCR drew the WEEK box. None when the frame's
    PNG cannot be read or the drawn letters do not parse."""
    cells = _token_cells(png, week_box, letters_at_left=True)
    if cells is None:
        return None
    _year, letters, _digits, _band = cells
    return letters[-1][1] + 1


def reread_week_digits_measured(frame):
    """The header week re-read with the digit cell starting at the drawn `K`'s blank column.

    audit-cp M-4514 F1: the ordinary cell starts at the OCR WEEK box's right edge, so a WEEK box
    drawn 1.2-1.4x wide starts the cell inside the first digit — a spaced two-digit week reads
    only its trailing digit (11->1, 15->5, 18->3) and a drawn one-digit 8 read 1. `read_header`
    correctly nulls the week when that band disagrees with OCR, but the proved-tile one-digit
    settle then trusted the band against a wrong save. This is the settle's second signal only
    (`reread_week_digits` stays the measured corpus read for every other caller): the cell starts
    at the first blank after the drawn K, as M-4431 does for glued tokens. Returns int 1-18, or
    None when the drawn glyphs cannot be measured or the two upscales disagree.
    """
    _, week_word, digit_word = _header_words(frame)
    if week_word is None or week_word.get("unproven"):
        return None
    png = getattr(frame, "png", None)
    left = _drawn_week_cell_left(png, week_word["box"])
    if left is None:
        return None
    return _week_digits(png, week_word["box"], digit_box=digit_word["box"] if digit_word is not None else None,
                        limit=week_word.get("right"), left=left)


def reread_year_digits(frame):
    """Re-read the hub header's 4-digit year at 3x BICUBIC from the PNG as a second signal.

    Used by `_verify_loaded` and `_headers_agree` to verify any year OCR disagreement against the
    frame's own pixels (M-3707/M-3708) when `_header_words` finds a unique header-band
    `<year> WEEK` pair. Returns int 2000-2099, or None.

    **The year read errs toward a stop** (audit-cp M-4316 L1): the parent read 16 `d48` frames as
    `2025` for a drawn `2026`, which only ever made `_verify_loaded` refuse a year it could not
    prove — a false stop, never a wrong load. On this reader those same frames read 2026 (audit-c1
    M-4342 N3: the 2025 reading belonged to the parent, and the earlier "86 frames that now read"
    figure is not reproduced). It stays as measured rather than being loosened."""
    year_word, _, _ = _header_words(frame)
    if year_word is None:
        return None
    return _crop_and_match_year(getattr(frame, "png", None), year_word, scale=3)


def _anchor_words(frame):
    """(year word, WEEK word, digit word) when one OCR line IS the header, else three Nones.

    `digit_word` is the token OCR drew in the digit cell: None when it dropped the digit, and the
    token itself when it is one mangled glyph (M-1790) or a glyph pair whose box is one digit cell
    wide — the measured ``1]`` for ``11`` (M-4299), which is OCR's truncated second digit and not a
    week of its own."""
    if overlay(frame):
        return None, None, None
    width, height = _frame_dimensions(frame)
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    for line in groups.values():
        words = sorted(line, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        for index, word in enumerate(words):
            text = str(word.get("text") or "").strip()
            if _GLUED_YEAR_WEEK.fullmatch(text.upper()):
                # The whole header is one OCR word: year, WEEK and the mangled/glued digit cell.
                # Anchoring it keeps the header read a WEEK header (never a phase or no header);
                # the crop right of the token cannot see a digit drawn inside it, so no read.
                if _GLUED_WITH_DIGIT.fullmatch(text.upper()):
                    if words[index + 1:]:
                        continue          # a sentence after the token is not the header
                    return word, word, None
                digit = _glued_digit_partner(word, words[index + 1:], width, height)
                if digit is not None:
                    # `2027:WEEK` + `6` (M-4985): the token anchors the year, the adjacent digit
                    # word is its own week cell; anything else after the token is refused.
                    return word, word, digit
                if not words[index + 1:]:
                    return word, word, None
                continue
            if not _YEAR.fullmatch(text):
                continue
            if index + 1 >= len(words):
                continue                      # a year with nothing after it is not the header
            nxt = str(words[index + 1].get("text") or "").strip().upper()
            if not (_WEEK.fullmatch(nxt) or _WEEK_SHORT.fullmatch(nxt)):
                continue                      # ... the word right after it has to be WEEK (or WEK)
            rest = words[index + 2:]
            if not rest:
                return word, words[index + 1], None   # the digit was dropped: the band's own job
            mangled = str(rest[0].get("text") or "").strip()
            if len(rest) != 1:
                continue                  # a sentence after WEEK, or OCR did read the digit
            if _WEEK_SHORT.fullmatch(nxt):
                # OCR's three-letter `WEK` box ends inside the drawn K, so the ordinary cell would
                # start on the K's last column (M-4878). The digits are still handed on as the
                # cell's bound, but `read_band_header` reads them from the drawn glyphs, never from
                # the OCR token. Only the header band's own line counts: a `WEK` in a card or a
                # ticker is not the hub header.
                width, height = _frame_dimensions(frame)
                try:
                    bx, by = float(word["box"][0]), float(word["box"][1])
                except (KeyError, IndexError, TypeError, ValueError):
                    continue
                if not (width and height and 0.10 <= by / height <= 0.23 and bx / width <= 0.18):
                    continue
                return word, {**words[index + 1], "short": True}, rest[0]
            if len(mangled) == 1 and not mangled.isdigit():
                return word, words[index + 1], rest[0]   # one mangled glyph (M-1790)
            if (len(mangled) == 2 and not any(ch.isalnum() for ch in mangled[1:])
                    and _one_digit_cell(rest[0], words[index + 1])):
                # ``1]`` / ``L]``: the second digit OCR drew as a bracket, in one digit-wide box.
                return word, words[index + 1], rest[0]
    return None, None, None


def _one_digit_cell(word, week_word):
    """True when `word`'s box is no wider than about one digit of the header's own size."""
    try:
        width = float(word["box"][2])
        height = float(week_word["box"][3])
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    return height >= 6 and width <= height * 1.7


def anchor(frame):
    """(year word, WEEK word) when one OCR line IS the header, else (None, None)."""
    year, week, _ = _anchor_words(frame)
    return year, week


def read_band_header(frame):
    """{"year", "phase": "WEEK", "week"} read from the header band, or None.

    Only for the failed look `read_header` is documented on: a line that is the header and
    nothing else (the year word, then ``WEEK``) and no digit word — or one mangled glyph where the
    digit is drawn (M-1790), or the measured two-character truncation ``1]`` whose box is one digit
    cell wide (M-4299). Whatever is uncertain gives None, so the caller's hand-back and every other
    header path stay as they were.

    **The year is read from the pixels too** (JR's decision, 2026-12-10, audit-c1 M-4391 R1): the
    hub's year glyphs are on screen next to the week's, and OCR misreads them — ``2021`` for a
    drawn ``2027`` on 14 of the corpus's colon frames, ``2028:`` for a drawn 2026 on 62 more — so
    the drawn year wins and the OCR token is only the fallback when the cell cannot be read. The
    header's own year cell is the word the anchor found, read by `_crop_and_match_year`.

    **On a real look an unreadable pixel year leaves the header unproven** (JR's R1-b ruling,
    audit-c1 M-4413 F3 / M-4436 F2-b, T-23): the colon/`WEK` band path used to keep the OCR year
    and its proved band week here, so a synthetic `2028:` + `WEEK` header over a real 2026 frame
    with a blank year cell accepted a 2028 save on both tiles. The OCR year is now the fallback
    only for a frame with no readable picture (the audit's no-PNG class)."""
    year, week, digit = _anchor_words(frame)
    if year is None:
        return None
    if year is week:
        # A glued `2028:WEEKU` / `2027:WEEK` / `2027:WEEK6` token: the digit cell is inside the
        # token, so the crop right of it reads nothing. Measured cells (`glued_cells`) are read
        # instead — the year at the token's left, the week at its right - and anything unproved
        # stays no read (2026-12-10, the RPLY replay's WEEK 5 loads).
        return read_glued_header(frame)
    week_number = None
    png = getattr(frame, "png", None)
    if week.get("short"):
        # OCR read the drawn `WEEK` as `WEK` (the second E lost) and its box ends inside the drawn
        # K, on the header line: the ordinary cell would start on the K's last column and see a
        # third glyph run (M-4878). The drawn letters give the cell instead — the first blank
        # column after the K, ending past the drawn digits — exactly as the glued/carried cells
        # do, so a drawn `12` reads 12 and never a cut digit.
        cells = _token_cells(png, week["box"], letters_at_left=True)
        if cells is not None:
            _year_runs, letters, digit_runs, band = cells
            left = letters[-1][1] + 1
            limit = digit_runs[-1][1] + 1 + max(2, round((band[-1] - band[0] + 1) * CELL_SLACK))
            week_number = _week_digits(png, week["box"],
                                       digit_box=digit["box"] if digit is not None else None,
                                       limit=limit, left=left)
    else:
        week_number = digits_from_band(png, year["box"], week["box"],
                                       digit_box=digit["box"] if digit is not None else None)
    if week_number is None:
        return None
    png = getattr(frame, "png", None)
    drawn = _crop_and_match_year(png, year, scale=3)
    try:
        ocr_year = int(_YEAR.match(str(year["text"]).strip()).group(0).rstrip(".:,"))
    except (AttributeError, TypeError, ValueError):
        ocr_year = None
    if drawn is None:
        if png and has_picture(frame):
            # JR's R1-b ruling (audit-c1 M-4413 F3 / M-4436 F2-b, T-23): a real look whose year
            # cell cannot be proved leaves the whole header unproven — never the OCR year beside
            # a proved band week, which could accept another season's save. The OCR year stays
            # in the unproven read as evidence; a frame with no readable picture keeps it as the
            # audit's no-PNG fallback.
            return {"year": ocr_year, "phase": "WEEK", "week": None}
        drawn = ocr_year
    return {"year": drawn, "phase": "WEEK", "week": week_number}
