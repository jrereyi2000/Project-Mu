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
    """(digit, ratio) for one ink box, against the templates normalised to the template grid."""
    import numpy as np
    from PIL import Image
    entries, (height, width) = found
    image = Image.fromarray((glyph * 255).astype(np.uint8)).resize((width, height), Image.BILINEAR)
    sample = np.asarray(image) / 255.0
    distances = sorted((float(((sample - template) ** 2).sum()), digit)
                       for digit, template in entries.items())
    return distances[0][1], distances[0][0] / max(distances[1][0], 1e-9)


def _crop_and_match(png, week_box, scale=1):
    """Crop the digit cell right of `week_box` (upscaled by `scale` if > 1) and match templates."""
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
    gap = max(1, round(height * 0.15))
    x0 = int(week_box[0] + week_box[2]) + gap
    span = max(8, round(height * 2.6))
    y0 = int(week_box[1]) - round(height * 0.25)
    top, bottom = int(y0), int(week_box[1] + height + round(height * 0.25))
    try:
        crop = image.crop((x0, top, x0 + span, bottom))
        if scale > 1:
            crop = crop.resize((crop.width * scale, crop.height * scale), Image.BICUBIC)
        band = np.asarray(crop).astype(int)
    except Exception:
        return None
    if band.size == 0:
        return None
    scaled_h = height * scale
    runs = _runs(band > INK, max(6, round(scaled_h * 0.5)), round(scaled_h * 1.4))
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


def digits_from_band(png, year_box, week_box):
    """The week's digits from the grayscaled band right of `week_box`, or None.

    The cell is the space the digit occupies on the measured hub header (about 1.5 digit widths
    after ``WEEK``); it is cropped, thresholded and matched. Returns an int 1-18."""
    return _crop_and_match(png, week_box, scale=1)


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


def _find_header_words(frame):
    """(year_word, week_word) when `frame` is not an overlay and has one header-band `<year> WEEK` pair."""
    if frame is None or overlay(frame):
        return None, None
    width, height = _frame_dimensions(frame)
    if not width or not height:
        return None, None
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
            qualifying.append((word, words[index + 1]))
    if len(qualifying) != 1:
        return None, None
    return qualifying[0]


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
    y0 = max(0, int(box[1]) - round(height * 0.25))
    x1 = int(box[0] + box[2]) + 2
    y1 = int(box[1] + height + round(height * 0.25))
    try:
        crop = image.crop((x0, y0, x1, y1))
        if scale > 1:
            crop = crop.resize((crop.width * scale, crop.height * scale), Image.BICUBIC)
        band = np.asarray(crop).astype(int)
    except Exception:
        return None
    if band.size == 0:
        return None
    scaled_h = height * scale
    runs = _runs(band > INK, max(6, round(scaled_h * 0.72)), round(scaled_h * 1.4))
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
    """Re-read the hub header's week digits at 3x BICUBIC from the PNG as a second signal.

    Used by `_verify_loaded` and `_headers_agree` to verify any week OCR disagreement against the
    frame's own pixels (M-3707/M-3708) when `_find_header_words` finds a unique header-band
    `<year> WEEK` pair. Returns int 1-18, or None."""
    _, week_word = _find_header_words(frame)
    if week_word is None:
        return None
    return _crop_and_match(getattr(frame, "png", None), week_word["box"], scale=3)


def reread_year_digits(frame):
    """Re-read the hub header's 4-digit year at 3x BICUBIC from the PNG as a second signal.

    Used by `_verify_loaded` and `_headers_agree` to verify any year OCR disagreement against the
    frame's own pixels (M-3707/M-3708) when `_find_header_words` finds a unique header-band
    `<year> WEEK` pair. Returns int 2000-2099, or None."""
    year_word, _ = _find_header_words(frame)
    if year_word is None:
        return None
    return _crop_and_match_year(getattr(frame, "png", None), year_word, scale=3)


def read_band_header(frame):
    """{"year", "phase": "WEEK", "week"} read from the header band, or None.

    Only for the failed look `read_header` is documented on: a line that is the header and
    nothing else (the year word, then ``WEEK``) and no digit word — or one single mangled glyph
    where the digit is drawn (M-1790). Whatever is uncertain gives None, so the caller's
    hand-back and every other header path stay as they were."""
    year, week = anchor(frame)
    if year is None:
        return None
    week_number = digits_from_band(getattr(frame, "png", None), year["box"], week["box"])
    if week_number is None:
        return None
    return {"year": int(_YEAR.match(str(year["text"]).strip()).group(0).rstrip(".:,")),
            "phase": "WEEK", "week": week_number}
