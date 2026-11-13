"""The hub header's week digit, read from the frame's own pixels when OCR drops it (P8-12 LV1).

The hub header reads ``2026. WEEK 3``. Windows OCR reaches the pilot as words, and the lone week
digit is the first thing it loses: on the 2026-11-13 live run the header read ``2026.`` and
``WEEK`` with no digit word on **1 of 6** looks in L1 and **0 of 10** looks across L3/L3b/L3c, so
``boot-game --to kickoff`` handed back on every try even though the digit was plainly on screen
(`data/audit_reports/audit-cp/p812-live/p812-live-d89e579.md`).

The digit is in the picture, so it is read from the picture — the frame's own saved PNG, no new
capture, no extra driver command:

* **The anchor is the frame's own OCR words.** The band is read only when one line carries the
  year word (``2026`` / ``2026.``) and a bare ``WEEK`` word, which is exactly the failed look.
  The digits are then the glyphs immediately right of the ``WEEK`` word — the cell measured at
  x 308-322, y 147-163 of the audit's 1920x1080 frames. A number elsewhere on the header
  (``2026``, the week number in a news line) is never the week, and a ``WEEK`` word that already
  carries its digit (``WEEK12``) is left to the existing reader, so this path cannot widen what
  counts as the week.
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

_YEAR = re.compile(r"20\d\d\.?")
_WEEK = re.compile(r"WEEK")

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


def anchor(frame):
    """(year word, WEEK word) from one of the frame's OCR lines, or (None, None).

    The year and the week word have to sit on the same OCR line: a hub frame also carries the
    year in a news line, and a ``WEEK`` inside a sentence is not the header.
    """
    groups = {}
    for word in getattr(frame, "words", []) or []:
        if word.get("box"):
            groups.setdefault(word.get("line"), []).append(word)
    for line in groups.values():
        year = next((w for w in line if _YEAR.fullmatch(str(w["text"]).strip())), None)
        week = next((w for w in line if _WEEK.fullmatch(str(w["text"]).strip().upper())), None)
        if year and week:
            return year, week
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


def digits_from_band(png, year_box, week_box):
    """The week's digits from the grayscaled band right of `week_box`, or None.

    The cell is the space the digit occupies on the measured hub header (about 1.5 digit widths
    after ``WEEK``); it is cropped, thresholded and matched. Returns an int 1-18."""
    found = None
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
        band = np.asarray(image.crop((x0, top, x0 + span, bottom))).astype(int)
    except Exception:
        return None
    if band.size == 0:
        return None
    runs = _runs(band > INK, max(6, round(height * 0.5)), round(height * 1.4))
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


def read_band_header(frame):
    """{"year", "phase": "WEEK", "week"} read from the header band, or None.

    Only for the failed look `read_header` is documented on: a line with the year and a bare
    ``WEEK`` and no digit word. Whatever is uncertain gives None, so the caller's hand-back and
    every other header path stay as they were."""
    year, week = anchor(frame)
    if year is None:
        return None
    week_number = digits_from_band(getattr(frame, "png", None), year["box"], week["box"])
    if week_number is None:
        return None
    return {"year": int(_YEAR.match(str(year["text"]).strip()).group(0).rstrip(".")),
            "phase": "WEEK", "week": week_number}
