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
  into one word (``2028:WEEKU`` / ``2027:WEEK``), which is exactly the failed look. The colon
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
  ``pipeline.attribute_reader`` trained from the PS5 attribute captures
  (``pipeline/attribute_digits.json``), the same numeral font the hub header draws.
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

import re

AMBIGUOUS = 0.85          # best / second-best template distance above this: not sure, no read
INK = 150                 # grey level of the header's white numerals on the hub's dark band
REGULAR_WEEKS = 18        # a regular-season week is 1-18; anything else is not a week
GLUED_YEAR_SPAN = 2.2     # a glued token's year cell, in token heights (4 numerals + their colon)
GLUED_WEEK_TRIM = 0.5     # ... and its trailing week digit's left edge, in token heights
WEEK_LETTERS_SPAN = 2.3   # a `WEEK<digits>` token's `WEEK` letters, in token heights

_YEAR = re.compile(r"20\d\d[.:,]?")
_WEEK = re.compile(r"WEEK")
# A year and the WEEK token OCR glued into one word (`2028:WEEKU`, `2027:WEEK`), a real hub
# header whose digit cell W1 measures inside the token (M-4373/JR, 2026-12-10).
_GLUED_YEAR_WEEK = re.compile(r"20\d\d[.:,]?WEEK\S*")
# ... and the same token that still carries a trailing glyph in its digit cell (`2027:WEEK6`).
# Only that shape is read from the token's own cells: a glued `2027:WEEK` whose digit OCR dropped
# is the documented no-read (`_anchor_words`), and the shape `2027:` + `WEEK` as two words is the
# ordinary band path, never this one.
_GLUED_WITH_DIGIT = re.compile(r"20\d\d[.:,]?WEEK\S+")
# A `WEEK` word that carries its digits (`WEEKII` for a drawn `WEEK 11`, `WEEK3`): the year is its
# own word, and the week's digit cell is right of the letters. Both are read from the pixels.
_WEEK_CARRIED = re.compile(r"WEEK\S+")
# The sim overlay's own sentence, never the header (M-1395 LV1).
OVERLAY_WORDS = ("SIMULATING", "ADVANCING")

_TEMPLATES = None         # ({"0".."9": array}, (height, width)) once loaded, False if unavailable


def templates():
    """Madden's numeral templates, or None when the attribute reader's file is unavailable."""
    global _TEMPLATES
    if _TEMPLATES is None:
        try:
            from pipeline.attribute_reader import load_templates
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


def _crop_and_match(png, week_box, scale=1, digit_box=None):
    """Crop the week's digit cell and match templates; the `WEEK` word's box anchors it.

    The crop starts **just right of the `WEEK` word**, never at the OCR digit word's own left
    edge (audit-cp M-4316 F1). The CPU OCR's digit box is measured to begin *inside* the first
    glyph (`P6WINDOW/week_03/0016`: the box starts at x 313 while the drawn 3 starts at 312, and
    the same on five more P6WINDOW frames), so anchoring on it clipped the glyph and every
    upscale read `1` — a confident wrong week that `_verify_loaded` then trusted. The digit box
    is used only to **bound the right edge**: it can widen the cell when OCR's own word is wider
    than the fixed 2.6-height span, and never move the left edge into the glyph. With no digit
    word the cell is the same span, which is what holds two digits.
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
        return None                      # a frame saved without its PNG, or an unreadable one
    height = int(week_box[3])
    if height < 8:
        return None
    pixels = np.asarray(image).astype(int)
    x0 = int(week_box[0] + week_box[2]) + 1
    x1 = x0 + max(8, round(height * 2.6))
    if digit_box is not None:
        right = int(digit_box[0] + digit_box[2]) + max(2, round(height * 0.35))
        x1 = max(x1, right)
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


def digits_from_band(png, year_box, week_box, digit_box=None):
    """The week's digits from the grayscaled band right of `week_box`, or None.

    The cell starts just right of the ``WEEK`` word and runs about 2.6 digit heights; it is
    cropped, thresholded and matched at two upscales that must agree (`_week_digits`). `digit_box`
    is the OCR digit word's own box where the line carried one; it can only widen the cell's right
    edge — it never moves the left edge into the first glyph, which the CPU OCR's digit box is
    measured to straddle (M-4316 F1). Returns an int 1-18."""
    return _week_digits(png, week_box, digit_box=digit_box)


def _week_digits(png, week_box, digit_box=None):
    """The week's digits, read at two independent upscales that have to agree, or None.

    A single upscale can be confidently wrong in a way no ratio gate sees (M-4299/M-4307: the
    recheck's own crop read the corpus's drawn 15 as 16 on 28 real frames). Two upscales are
    therefore two readings, and a disagreement is no read; one `None` is a refusal too — an
    upscale that cannot decide is saying the cell is not clear. On the 3,984-frame header corpus
    the two agree on every frame that reads, and this agreement is the second signal that lets the
    plain distance match stand without a structural override (audit-cp M-4316 F2).
    """
    readings = [_crop_and_match(png, week_box, scale=scale, digit_box=digit_box)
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


def glued_cells(token):
    """(year cell, week cell) for a header OCR glued into one `YYYY:WEEK<glyph>` token.

    The token's own box holds both cells the ordinary path anchors separately: the four-digit year
    starts at its left edge, and the week's digit cell ends at its right edge. Both are measured in
    token heights: the year span is about 2.2 h (four condensed numerals and their colon), and the
    week cell is the last single digit, so the week crop starts `GLUED_WEEK_TRIM` h left of the
    token's right edge. The week word keeps the token's x/y/height so `_crop_and_match`'s "right of
    the week word" rule still lands on that trailing cell, and carries `glued_from` so the readers
    that must not treat it as a drawn `WEEK` word can tell it apart."""
    box = [float(v) for v in token["box"][:4]]
    x, y, width, height = box
    year = {"text": str(token.get("text") or ""), "line": token.get("line"),
            "box": [x, y, max(8.0, height * GLUED_YEAR_SPAN), height]}
    week = {"text": "WEEK", "line": token.get("line"), "glued_from": list(token["box"]),
            "box": [x, y, max(8.0, width - max(4.0, height * GLUED_WEEK_TRIM)), height]}
    return year, week


def glued_token(frame):
    """The frame's header line when OCR glued it into one `YYYY:WEEK<glyph>` token, else None.

    The measured shape (2026-12-10, the RPLY replay's 2027 WEEK 5 loads, four looks on two OCR
    backends): the whole header `2027: WEEK 5` arrives as ONE word `2027:WEEK6` - glued, and with
    its digit misread - so `_anchor_words` finds no separate `WEEK` word and every read that needs
    the digit cell returns nothing. The token is the header only when it is the band's own line:
    inside the measured band box (the same 0.10-0.23 height, 0.18 width gate as `_header_words`),
    nothing after it on its line, and no overlay."""
    if frame is None or overlay(frame):
        return None
    width, height = _frame_dimensions(frame)
    if not width or not height:
        return None
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    found = []
    for line in groups.values():
        words = sorted(line, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        for index, word in enumerate(words):
            if not _GLUED_WITH_DIGIT.fullmatch(str(word.get("text") or "").strip().upper()):
                continue
            if words[index + 1:]:
                continue              # a sentence after the token is not the header
            bx, by = float(word["box"][0]), float(word["box"][1])
            if not (0.10 <= by / height <= 0.23 and bx / width <= 0.18):
                continue
            found.append(word)
    return found[0] if len(found) == 1 else None


def carried_week_word(year_word, week_token, qualifies=True):
    """The `WEEK` letters' own box when the week word carries its digits (`WEEKII`), else None.

    The 2027 WEEK 11 load of the RPLY replay (2026-12-10) read `2027:` then `WEEKII`: the year its
    own word, and `WEEK` with `11` drawn **inside** the token as two narrow `I`s. `_WEEK_RE` in
    `read_header` still matches that line and would translate `II` to 11 - OCR's digit, not the
    drawn one (a drawn 13 reads `WEEKII` too) - so the week has to come from the pixels. The token's
    own left edge gives the `WEEK` letters (`WEEK_LETTERS_SPAN` heights, measured at 36 px for a
    16 px header on this screen), and the digit cell is what lies right of that box, which is
    exactly what the ordinary two-upscale match reads."""
    if not qualifies:
        return None
    try:
        box = [float(v) for v in week_token["box"][:4]]
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return {"text": "WEEK", "line": week_token.get("line"), "carried": True,
            "box": [box[0], box[1], max(8.0, box[3] * WEEK_LETTERS_SPAN), box[3]]}


def read_carried_header(frame):
    """{"year", "phase": "WEEK", "week"} when the `WEEK` word carries its digits, else None.

    None means the frame has no such header, so every other read path applies. Both cells are read
    from the frame's own pixels at two upscales that must agree - the week right of the `WEEK`
    letters, the year left of it - and one that cannot be proved is handed back as an unproven
    WEEK header, which is what `_verify_loaded` stops on.

    Measured (2027 WEEK 11, `data/tuning/seasons/RPLY/week_07/steps/0022_HUB_WEEKLY.png`): `11` and
    `2027` read at both upscales with a 2.3 h letters box (2.2-2.4 h all read 11; 2.0-2.1 h and
    2.5 h read nothing, so a wrong span is a stop, never a wrong week)."""
    year_word, week_word, _ = _header_words(frame)
    if week_word is None or not week_word.get("carried"):
        return None
    png = getattr(frame, "png", None)
    week = _week_digits(png, week_word["box"])
    drawn = _crop_and_match_year(png, year_word, scale=3)
    if drawn is None and year_word is not None:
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

    **One digit or no read.** The week is read from the token's trailing cell at two upscales that
    must agree, and only a value 1-9 is accepted: a glued two-digit week (`2027:WEEK12`) is the
    class `_week_digits`' own corpus measured wrong (M-4299: 16 -> 15), and no glued two-digit
    frame has been measured, so it stays unproven instead of being guessed. The year is the
    token's left cell, and a year the pixels cannot prove leaves the header unproven too (JR's
    R1-b ruling: a real frame's year is proved from its own pixels or the read is a stop).

    Measured on the RPLY frames (2027 WEEK 5, 1920x1080): week 5 and year 2027 read at both
    upscales; the CPU backend's token box on the same screen is 31 px tall and reads neither, so
    that look stays a stop - the conservative direction."""
    token = glued_token(frame)
    if token is None:
        return None
    year_cell, week_cell = glued_cells(token)
    png = getattr(frame, "png", None)
    week = _glued_week(png, week_cell)
    drawn = _crop_and_match_year(png, year_cell, scale=3)
    if week is None or drawn is None:
        match = re.match(r"(20\d\d)", str(token.get("text") or "").strip())
        return {"year": drawn if drawn is not None else (int(match.group(1)) if match else None),
                "phase": "WEEK", "week": None}
    return {"year": drawn, "phase": "WEEK", "week": week}


def _glued_week(png, week_cell):
    """The glued token's trailing week digit, at two upscales that agree; 1-9 only."""
    reads = [_crop_and_match(png, week_cell["box"], scale=scale) for scale in (3, 4)]
    if reads[0] is None or reads[0] != reads[1]:
        return None
    return reads[0] if 1 <= reads[0] <= 9 else None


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
        year_cell, week_cell = glued_cells(glued)
        return year_cell, week_cell, None
    qualifying = []
    for line in groups.values():
        words = sorted(line, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        for index, word in enumerate(words[:-1]):
            if not _YEAR.fullmatch(str(word.get("text") or "").strip()):
                continue
            nxt = str(words[index + 1].get("text") or "").strip()
            carried = carried_week_word(word, words[index + 1],
                                        _WEEK_CARRIED.fullmatch(nxt.upper())
                                        and not nxt.upper().startswith("WEEKLY")
                                        and nxt == nxt.upper() and not words[index + 2:])
            bx, by = float(word["box"][0]), float(word["box"][1])
            if not (0.10 <= by / height <= 0.23 and bx / width <= 0.18):
                continue
            if carried is not None:
                qualifying.append((word, carried, None))
                continue
            if not _WEEK.fullmatch(nxt.upper()):
                continue
            rest = words[index + 2:]
            if len(rest) > 1:
                continue
            if len(rest) == 1 and len(str(rest[0].get("text") or "").strip()) > 2:
                continue
            qualifying.append((word, words[index + 1], rest[0] if rest else None))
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
    the colon path falls back to the OCR year there; both read nothing on 114. It reads the year on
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
    x0 = max(0, x1 - round(height * 4.4))
    if x1 - x0 < height * 2:
        return None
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
    if not runs:
        return None
    # The year cell is the contiguous run of glyphs next to `WEEK`; anything further left is the
    # card/tab label, separated by a wider gap than the digits' own.
    gap = max(2, round(height * 0.35)) * scale
    cell = [runs[-1]]
    for offset, glyph in reversed(runs[:-1]):
        if cell[0][0] - (offset + glyph.shape[1]) > gap:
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
    if week_word is None:
        return None
    return _week_digits(getattr(frame, "png", None), week_word["box"],
                        digit_box=digit_word["box"] if digit_word is not None else None)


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
                if words[index + 1:]:
                    continue              # a sentence after the token is not the header
                return word, word, None
            if not _YEAR.fullmatch(text):
                continue
            if index + 1 >= len(words):
                continue                      # a year with nothing after it is not the header
            if not _WEEK.fullmatch(str(words[index + 1].get("text") or "").strip().upper()):
                continue                      # ... the word right after it has to be WEEK
            rest = words[index + 2:]
            if not rest:
                return word, words[index + 1], None   # the digit was dropped: the band's own job
            mangled = str(rest[0].get("text") or "").strip()
            if len(rest) != 1:
                continue                  # a sentence after WEEK, or OCR did read the digit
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
    header's own year cell is the word the anchor found, read by `_crop_and_match_year`."""
    year, week, digit = _anchor_words(frame)
    if year is None:
        return None
    if year is week:
        # A glued `2028:WEEKU` / `2027:WEEK` / `2027:WEEK6` token: the digit cell is inside the
        # token, so the crop right of it reads nothing. Measured cells (`glued_cells`) are read
        # instead — the year at the token's left, the week at its right - and anything unproved
        # stays no read (2026-12-10, the RPLY replay's WEEK 5 loads).
        return read_glued_header(frame)
    week_number = digits_from_band(getattr(frame, "png", None), year["box"], week["box"],
                                   digit_box=digit["box"] if digit is not None else None)
    if week_number is None:
        return None
    drawn = _crop_and_match_year(getattr(frame, "png", None), year, scale=3)
    if drawn is None:
        drawn = int(_YEAR.match(str(year["text"]).strip()).group(0).rstrip(".:,"))
    return {"year": drawn, "phase": "WEEK", "week": week_number}
