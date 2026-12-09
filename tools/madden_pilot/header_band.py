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
  immediately followed by a bare ``WEEK`` word and nothing after it, which is exactly the failed
  look. The digits are then the glyphs immediately right of the ``WEEK`` word — the cell
  measured at x 308-322, y 147-163 of the audit's 1920x1080 frames. A number elsewhere on the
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

_YEAR = re.compile(r"20\d\d[.:,]?")
_WEEK = re.compile(r"WEEK")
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


def anchor(frame):
    """(year word, WEEK word) when one OCR line IS the header, else (None, None).

    The line has to be the header and nothing else: a ``<year>`` word (``2026`` / ``2026.``)
    immediately followed by a bare ``WEEK`` word that is the line's last. ``2026. WEEK`` and
    ``2026 WEEK`` anchor; ``2026. WEEK 3`` does not (OCR read the digit, and `_WEEK_RE` has
    already taken it), and neither does a sentence that merely contains a year and ``Week`` —
    the sim overlay's ``Simulating 2026 Regular Season Week 17``, which the audit's fix took for
    the header and read the overlay's own digits from (M-1395 LV1). A frame holding the overlay
    anchors nothing at all.

    The colon form (``2027: WEEK``) does not anchor *on its own*, and that is deliberate: the
    preseason hub draws the same header, so a colon header with no digit word is left to the
    phase paths and the caller's save (``PRESEASON``), never read as regular-season week N — a
    ``--to week N`` started in the preseason must not see preseason week N as regular week N and
    stop early. Where OCR reads the digit, ``_WEEK_RE`` takes ``2026: WEEK 7`` as it always did.

    **A mangled digit still anchors** (M-1790, 2026-11-16): the live week-4 hub read its digit as
    ``a`` — ``2026: WEEK a`` — and OCR printed that one glyph in the digit's own cell, so the line
    is the header and the cell has a numeral in it. The words then carry the year, ``WEEK`` and one
    single-character token that is not a digit, which anchors (either separator) and the glyph is
    read from the pixels like a dropped one. A word of two or more characters there is a sentence,
    not a digit cell, and never anchors."""
    if overlay(frame):
        return None, None
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    for line in groups.values():
        words = sorted(line, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        for index, word in enumerate(words):
            if not _YEAR.fullmatch(str(word.get("text") or "").strip()):
                continue
            if index + 1 >= len(words):
                continue                      # a year with nothing after it is not the header
            if not _WEEK.fullmatch(str(words[index + 1].get("text") or "").strip().upper()):
                continue                      # ... the word right after it has to be WEEK
            rest = words[index + 2:]
            if not rest:
                if str(word.get("text") or "").strip().endswith(":"):
                    continue                  # the preseason guard: colon + no digit word
                return word, words[index + 1]     # the digit was dropped: the band's own job
            mangled = str(rest[0].get("text") or "").strip()
            if len(rest) != 1 or len(mangled) != 1 or mangled.isdigit():
                continue                  # a sentence after WEEK, or OCR did read the digit
            return word, words[index + 1]     # one mangled glyph in the digit cell (M-1790)
    return None, None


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

    The digit's **hole count** is a second, structural read (M-4299/M-4307). A glyph with one
    enclosed background region cannot be the `5` a bare distance match picks for it, and that is
    exactly the measured two-digit failure: on `PROTORUNA/week_14/steps/0038` the header's own
    `16` came back as `15` because the `6`'s loop scored 40 against the `5` template's 68. The
    candidate set is therefore every digit whose template has the same number of holes, and only
    the distance ranking inside that set is used; with no template of that hole count the whole
    set is kept (a drawn glyph may fill a small loop at this size)."""
    import numpy as np
    from PIL import Image
    entries, (height, width) = found
    image = Image.fromarray((glyph * 255).astype(np.uint8)).resize((width, height), Image.BILINEAR)
    sample = np.asarray(image) / 255.0
    distances = {digit: float(((sample - template) ** 2).sum())
                 for digit, template in entries.items()}
    ordered = sorted(distances.items(), key=lambda item: item[1])
    best_digit, best = ordered[0]
    runner_up = ordered[1][1] if len(ordered) > 1 else best
    ratio = best / max(runner_up, 1e-9)
    mine = _holes(sample > 0.5)
    same = [(digit, distance) for digit, distance in ordered
            if _template_holes(entries)[digit] == mine]
    if same and same[0][1] <= best * 2.0:
        # A hole-consistent digit within twice the best distance is the read: this is what turns
        # the measured 16 back into a 6 (the 5 scored 40, the 6 with its loop 68, both < 2x).
        return same[0][0], ratio
    return best_digit, ratio


_HOLES = {}


def _holes(mask):
    """The number of background regions of a glyph's ink mask that do not touch its border.

    One hole reads `0`/`6`/`9`, two read `8`, none read the rest. A 28x16 mask, so the flood fill
    is over a few hundred pixels; numpy only, because the pilot's Windows requirements carry no
    scipy.
    """
    import numpy as np
    ink = np.asarray(mask, dtype=bool)
    height, width = ink.shape
    seen = np.zeros_like(ink)
    inside = 0
    for y0 in range(height):
        for x0 in range(width):
            if ink[y0, x0] or seen[y0, x0]:
                continue
            stack = [(y0, x0)]
            seen[y0, x0] = True
            touches = False
            while stack:
                y, x = stack.pop()
                if y in (0, height - 1) or x in (0, width - 1):
                    touches = True
                for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                    if 0 <= ny < height and 0 <= nx < width and not ink[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            if not touches:
                inside += 1
    return inside


def _template_holes(entries):
    """Hole count per template digit, worked out once per template set."""
    key = id(entries)
    if key not in _HOLES:
        _HOLES[key] = {digit: _holes(template > 0.5) for digit, template in entries.items()}
    return _HOLES[key]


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

    `digit_box` is the OCR digit word's own box on the header line when the frame carries one. The
    crop then starts at that word's left edge, which is the only anchor that cannot clip a first
    digit — `P6WINDOW/week_11` draws `11` one pixel right of the `WEEK` box, so the old
    box-plus-gap crop started inside the first `1` and read `7` (M-4299). With no digit word the
    crop starts just right of `WEEK` and spans about 2.6 digit heights, which holds two digits.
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
    if digit_box is not None:
        x0 = max(0, int(digit_box[0]) - 1)
        x1 = int(digit_box[0] + digit_box[2]) + round(height * 1.1)
    else:
        x0 = int(week_box[0] + week_box[2]) + 1
        x1 = x0 + max(8, round(height * 2.6))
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

    The cell is the space the digit occupies on the measured hub header (about 1.5 digit widths
    after ``WEEK``); it is cropped, thresholded and matched at two upscales that must agree
    (`_week_digits`). `digit_box` is the OCR digit word's own box where the line carried one, so a
    clipped first digit is impossible. Returns an int 1-18."""
    return _week_digits(png, week_box, digit_box=digit_box)


def _week_digits(png, week_box, digit_box=None):
    """The week's digits, read at two independent upscales that have to agree, or None.

    A single upscale can be confidently wrong in a way no ratio gate sees (M-4299/M-4307): the
    corpus's `PROTORUNB/week_09/0022` reads `15` at 3x and `16` at 4x for a header that draws 16.
    Across all 1,201 saved hub frames with a readable header, 3x and 4x agree on 1,200 and
    disagree only on that frame, so their agreement is a second, independent reading and a
    disagreement is no read. One `None` is a refusal too — an upscale that cannot decide is
    saying the cell is not clear.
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


def _header_words(frame):
    """(year_word, week_word, digit_word) for the frame's one header-band `<year> WEEK [n]` line.

    `digit_word` is the OCR word in the digit cell, or None when OCR dropped the digit. Only the
    header line qualifies: the year word, then `WEEK`, both inside the band's own measured box,
    with at most one short word after them (M-1395 LV1's overlay is refused by `overlay`)."""
    if frame is None or overlay(frame):
        return None, None, None
    width, height = _frame_dimensions(frame)
    if not width or not height:
        return None, None, None
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    qualifying = []
    for line in groups.values():
        words = sorted(line, key=lambda w: (float(w["box"][0]), float(w["box"][1])))
        for index, word in enumerate(words[:-1]):
            if not _YEAR.fullmatch(str(word.get("text") or "").strip()):
                continue
            if not _WEEK.fullmatch(str(words[index + 1].get("text") or "").strip().upper()):
                continue
            bx, by = float(word["box"][0]), float(word["box"][1])
            if not (0.10 <= by / height <= 0.23 and bx / width <= 0.18):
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


def reread_week_digits(frame):
    """Re-read the hub header's week digits from the PNG as a second signal.

    Used by `_verify_loaded` and `_headers_agree` to verify any week OCR disagreement against the
    frame's own pixels (M-3707/M-3708) when `_header_words` finds a unique header-band
    `<year> WEEK [n]` line. The OCR digit word's own box anchors the crop when there is one, and
    two upscales have to agree (`_week_digits`). Returns int 1-18, or None."""
    _, week_word, digit_word = _header_words(frame)
    if week_word is None:
        return None
    return _week_digits(getattr(frame, "png", None), week_word["box"],
                        digit_box=digit_word["box"] if digit_word is not None else None)


def reread_year_digits(frame):
    """Re-read the hub header's 4-digit year at 3x BICUBIC from the PNG as a second signal.

    Used by `_verify_loaded` and `_headers_agree` to verify any year OCR disagreement against the
    frame's own pixels (M-3707/M-3708) when `_header_words` finds a unique header-band
    `<year> WEEK` pair. Returns int 2000-2099, or None."""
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
            if not _YEAR.fullmatch(str(word.get("text") or "").strip()):
                continue
            if index + 1 >= len(words):
                continue                      # a year with nothing after it is not the header
            if not _WEEK.fullmatch(str(words[index + 1].get("text") or "").strip().upper()):
                continue                      # ... the word right after it has to be WEEK
            rest = words[index + 2:]
            if not rest:
                if str(word.get("text") or "").strip().endswith(":"):
                    continue                  # the preseason guard: colon + no digit word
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
    header path stay as they were."""
    year, week, digit = _anchor_words(frame)
    if year is None:
        return None
    week_number = digits_from_band(getattr(frame, "png", None), year["box"], week["box"],
                                   digit_box=digit["box"] if digit is not None else None)
    if week_number is None:
        return None
    return {"year": int(_YEAR.match(str(year["text"]).strip()).group(0).rstrip(".:,")),
            "phase": "WEEK", "week": week_number}
