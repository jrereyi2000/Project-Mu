"""Screen frames and classification for the Madden pilot (plan section 2.2).

A Frame is one screenshot plus its Windows OCR words. classify() names the screen from
catalog.json: the first screen (in catalog order) whose `all` words are all present, at least
one `any` word is present (when listed), no `none` word is present and every `line_is` phrase
is one whole OCR line; else "UNKNOWN".

Words are matched upper-case, punctuation-blind, on whole words inside one OCR line, so
"FRANCHISE" doesn't match "CURRENT FRANCHISES" and a phrase never spans two lines. A word written
with a fnmatch wildcard (`*MADDEN*`, the title screen's glued EA logo) matches one whole OCR word
through `_required`. `line_is` exists for a word that also appears inside a longer ticker line: the
receiving kickoff's standalone KICKOFF banner is not the same evidence as "(11:00 Q1) KICKOFF ON
CHI 35".

An entry may also carry `also`, a list of other measured OCR readings of the same screen; a
reading supplies only `all`/`any`, and the entry's own `none`/`line_is` stay enforced.

A floating window can cut the main menu's mode rail off at its own edge, leaving FRANCHISE as
`FRA`; a reading may then list that label under `clipped`, and `clipped_words` counts the token as
that word only while it is at least three letters, inside the label's first word and no other rail
label begins with it, with the rail itself on the frame. Nothing else in the frame's text is
folded, so the rest of the rail's evidence reads exactly as before.

`catalog["unknowns"]` is the other side of classification: frames that are recognised but are
deliberately not screens (a load, the sim overlay, another window, a blank capture).
`classify` still answers UNKNOWN for them and `unknown_signature` names them, so a stop says what
the frame was instead of handing back a bare UNKNOWN.

`extract_clock` reads the scorebug's quarter and game clock off the frame, either on one OCR
line, on two lines of the same row (quarter left, clock right) or stacked vertically (the
`HudFranchiseNative` layout, clock above the quarter word). `extract_time_words` reports the raw
non-ticker clock/quarter tokens so an agent can see the evidence even when the pairing fails.
Both ignore the bottom Broadcast Ticker, which is another game's clock.

Windows OCR also misreads a short list of whole words the same way every time it meets them.
`OCR_WORD_ALIASES` holds only the readings measured in a saved run; `Frame.__init__` applies it to
every OCR word and line (whole words only, never inside a longer word) and keeps what OCR actually
said in `frame.raw_lines`. `fold_glyphs` folds the digit/letter pairs OCR confuses in tile names
(`TUNE-NFI` for `TUNE-NF1`) and `label_match` uses it for those names alone. Neither fold is a
substring rule: nothing else about a frame's text changes.
"""
import fnmatch
import json
import re
from difflib import SequenceMatcher
from pathlib import Path

CATALOG = Path(__file__).with_name("catalog.json")
UNKNOWN = "UNKNOWN"

# Measured misreads only: each entry is a whole OCR word a saved run actually read, and the run it
# was read in. `Frame.__init__` folds them before anything matches (plan 2.6); `frame.raw_lines`
# keeps the original text.
OCR_WORD_ALIASES = {
    # data/pilot_runs/2026-11-10_024158_sim-season/steps/0115_UNKNOWN.json: the Weekly Hub's tab
    # row read the highlighted MANAGE ROSTER tab as MANAGE ROSIER (M-1865; MADDEN_FAILURES.md's
    # `manage-rosier-hub` row).
    "ROSIER": "ROSTER",
    # data/pilot_runs/2026-11-10_015728_sim-season/steps/0014_UNKNOWN.json: the GAMEDAY tab's
    # ADVANCE WEEK button with the space lost (P2-01, 2026-11-10).
    "ADVANCEWEEK": "ADVANCE WEEK",
    # data/pilot_runs/2026-11-10_015728_sim-season/steps/0014_UNKNOWN.json: the same frame's
    # COACH CENTRAL tab, space lost (P2-01, 2026-11-10).
    "COACHCENTRAL": "COACH CENTRAL",
    # data/tuning/seasons/p5loop3/stop_01/steps/0036_ADVANCE_MENU.json: the advance menu's FORCE
    # ADVANCE row read as one word on every frame of the STAFF-week advance (2026-12-01). Folded
    # here rather than only in the catalog's screen alias because `jobs._force_advance_offered` reads
    # the *frame*, and a single-user menu (READY TO ADVANCE / JUMP AHEAD / SIM TO MIDSEASON, no
    # FORCE row at all) must be told apart from it — p5loopd week 1, 2026-12-01.
    "FORCEAWANCE": "FORCE ADVANCE",
}
#
# `RANCHISE` -> `FRANCHISE` is measured too (data/pilot_runs/2026-11-13_192710_launch/steps/
# 0005_UNKNOWN.json, the main-menu mode rail with the F lost) but it is deliberately **not**
# folded: that lookup is the catalog's own `MAIN_MENU_OTHER_MODE` known-unknown, and the fold would
# turn it into a `MAIN_MENU` screen whose exit is `confirm FRANCHISE` — a key press on a panel the
# catalog says is not the Franchise page. Plan section 3 R7: the alias is dropped rather than
# forced, and tests/test_madden_pilot_catalog_coverage.py proves the frame's class is unchanged.

# The main menu's mode rail, spelled as the catalog's own screens spell it (MAIN_MENU's FRANCHISE /
# AUTHENTIC / PERSONA ENGINE / ONLINE LEAGUES, MAIN_MENU_RAIL's ULTIMATE TEAM / TEAM BUILDING /
# LIVE EVENTS / ONLINE PLAY). A window floating over the frame cuts the rail's words off at its own
# edge: on the 2026-12-14 fatigue frame (`data/pilot_runs/rail-miss-0007/pilot_2/steps/0007`) the
# Norton CyberCapture window's left edge sat at x=312 of 1920, so FRANCHISE read `FRA` and AUTHENTIC
# `AUTHE`, and the pixels behind the window still show the window, not the rail — unlike the hub
# week's drawn digit (header_band.py) no picture read can recover these words (M-4900). The token is
# the only evidence left, and `clipped_words` reads it as its label only while no other rail label
# begins with it.
RAIL_LABELS = ("AUTHENTIC", "FRANCHISE", "PERSONA ENGINE", "ONLINE LEAGUES", "ULTIMATE TEAM",
               "TEAM BUILDING", "LIVE EVENTS", "ONLINE PLAY")
RAIL_PREFIX_MIN = 3   # `FR` and `AU` (the same frame one look earlier) are no evidence of a label
RAIL_MIN_LABELS = 2   # the rail itself must be on the frame: one fragment could be any short word


# The glyph pairs Windows OCR confuses in the tile names Madden writes (TUNE-NF1 -> TUNE-NFI,
# TUNE-P4A -> TUNE-UA: MADDEN_FAILURES.md's `tile-not-found` row). Every pair reads letter -> digit,
# because the digit is the true reading of that position and OCR is the side that reads it as a
# letter. A clone name is *not* letters only — `TUNE-NF1` and `TUNE-P4A` each carry a digit (audit-c1
# L3 corrected the old "letters only" sentence here) — so the digit is fixed and the letter is the
# misread: I->1, L->1, O->0, S->5, B->8, Z->2, and A->4, the pair plan section 4's own tile example
# (`TUNE-UA` matches `TUNE-U4`) is written with. Applied to both sides of a tile-name comparison
# only; no other label is folded. **L->1 is the second half of the I/1 pair** (M-4299/M-4307): the
# winrt backend reads a capital I as its lowercase `l` (``TUNE-P6WlNDOW`` for ``TUNE-P6WINDOW``),
# `norm` upper-cases it to `L`, and without this fold the highlighted tile never matched and a load
# stopped before it pressed anything.
_GLYPH_FOLD = str.maketrans({"I": "1", "L": "1", "O": "0", "S": "5", "B": "8", "Z": "2",
                             "A": "4"})


def fold_glyphs(s):
    """Fold the glyphs OCR confuses in a tile name: I→1, L→1, O→0, S→5, B→8, Z→2, A→4.

    Use it on **both** sides of a tile-name comparison (`label_match` does), never as a general
    normalisation: `SO` and `50` are the same string after this, which is only safe where the
    catalog has already fixed the name's shape (a digit and a `-`, i.e. `TUNE-*`).
    """
    return str(s).translate(_GLYPH_FOLD)


def _fold_words(text):
    """`OCR_WORD_ALIASES` applied to whole words of one OCR text, leaving every other word alone.

    A word is an alphanumeric run, so `ROSIERS` and `FROSIER` are not folded (neither is an alias
    key); an alias whose value carries a space (`ADVANCE WEEK`) keeps it, and `norm` collapses the
    result back to one space wherever a line is compared.
    """
    return re.sub(r"[A-Za-z0-9]+",
                  lambda m: OCR_WORD_ALIASES.get(m.group(0).upper(), m.group(0)),
                  str(text))


def norm(s):
    """Upper-case, keep letters, digits, & and -, collapse everything else to single spaces."""
    return " ".join(re.sub(r"[^A-Z0-9&\-]+", " ", str(s).upper()).split())


def label_match(label, pattern):
    """True when an on-screen label matches a catalog label or fnmatch pattern (TUNE-*).

    Windows OCR sometimes loses the space inside a two-word label ("ADVANCEWEEK",
    "COACHCENTRAL", P2-01 2026-11-10), so a multi-word label also matches its space-stripped form.

    A tile name (a pattern that carries a digit and a `-`, e.g. `TUNE-NF1`) is also compared with
    the glyphs OCR confuses folded on both sides (`fold_glyphs`: TUNE-NFI reads as TUNE-NF1,
    TUNE-UA as TUNE-U4, and TUNE-P6WINDOW as TUNE-P6WlNDOW on the winrt backend, whose lower-case
    `l` is the capital I). No other label is folded: a menu label has no digit-and-dash shape whose
    reading is already fixed, and folding it could only make two different labels the same.
    """
    pat = " ".join(re.sub(r"[^A-Z0-9&\-*?]+", " ", str(pattern).upper()).split())
    lab = norm(label)

    def hit(one, other):
        if fnmatch.fnmatchcase(one, other):
            return True
        if " " in other and not any(ch in other for ch in "*?["):
            return one.replace(" ", "") == other.replace(" ", "")
        return False

    if hit(lab, pat):
        return True
    if re.search(r"\d", pat) and "-" in pat:
        return hit(fold_glyphs(lab), fold_glyphs(pat))
    return False


def _union(boxes):
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    return [x0, y0, x1 - x0, y1 - y0]


def _norm_line(text):
    """Upper-case normalized line with standalone ``0 HRS`` / ``O HRS`` collapsed to ``0HRS``.

    Clean OCR splits ``0 HRS`` across two tokens, whereas ``catalog.json`` cannot match ``0 HRS``
    via ``Frame.has`` without hitting ``10 HRS`` / ``20 HRS``; folding only standalone
    ``[0O] HRS`` (not ``10 HRS`` / ``IO HRS`` or split ``1 0 HRS`` / ``I 0 HRS``) keeps
    live-vs-ended unambiguous.
    """
    normalized = norm(text)

    def _replace(match):
        prefix = normalized[:match.start()].rstrip()
        prev_tok = prefix.rsplit(" ", 1)[-1] if prefix else ""
        if prev_tok and re.fullmatch(r"[0-9OIL|]+", prev_tok):
            return match.group(0)
        return "0HRS"

    return re.sub(r"(?<![A-Z0-9])[0O]\s+HRS(?![A-Z0-9])", _replace, normalized)


class Frame:
    """One look: `png` path, OCR `words` ([{"text", "box": [x, y, w, h], "line"}]) and `lines`.

    `lines` defaults to the words grouped by their `line` index (or one line per word when no
    index is given). It may also be given as a list of strings.

    `OCR_WORD_ALIASES` is applied here, whole words only, to every word and line, so everything
    downstream (`has`, `find`, `line_is`, `classify`) sees the measured reading rather than the
    misread. `raw_lines` keeps the text exactly as OCR gave it, for a step file or a hand-back.
    """

    def __init__(self, png=None, words=None, lines=None, size=None):
        self.png = png
        self.size = size
        raw_words = [w if isinstance(w, dict) else {"text": str(w)} for w in (words or [])]
        self.words = []
        for w in raw_words:
            text = str(w.get("text") or "")
            folded = _fold_words(text)
            self.words.append(w if folded == text else {**w, "text": folded})
        groups = {}
        for i, w in enumerate(self.words):
            groups.setdefault(w.get("line", f"w{i}"), []).append(w)
        self._groups = list(groups.values())          # words per line, in OCR order
        if lines is None:
            raw_groups = {}
            for i, w in enumerate(raw_words):
                raw_groups.setdefault(w.get("line", f"w{i}"), []).append(w)
            self.raw_lines = [" ".join(str(w.get("text") or "") for w in g)
                              for g in raw_groups.values()]
            # The words are already folded, so their lines are too: folding again is a no-op.
            self.lines = [" ".join(str(w.get("text") or "") for w in g) for g in self._groups]
        else:
            self.raw_lines = [ln if isinstance(ln, str) else ln.get("text", "") for ln in lines]
            self.lines = [_fold_words(ln) for ln in self.raw_lines]
        self._norm_lines = [_norm_line(ln) for ln in self.lines]

    @property
    def text(self):
        """All lines, upper-cased, joined with ' | '."""
        return " | ".join(ln.upper() for ln in self.lines)

    def has(self, phrase):
        """True when `phrase` appears as whole words inside one OCR line.

        A multi-word phrase also matches when OCR dropped the space between its words
        ("ADVANCE WEEK" -> "ADVANCEWEEK"), which P2-01 met on the Madden hub.
        """
        p = norm(phrase)
        if not p:
            return False
        if any(f" {p} " in f" {ln} " for ln in self._norm_lines):
            return True
        if " " in p:
            compact = p.replace(" ", "")
            return any(compact in ln.replace(" ", "") for ln in self._norm_lines)
        return False

    def find_all(self, phrase):
        """Return ``[(box, exact_line), ...]`` for every match of `phrase` in reading order."""
        p = norm(phrase)
        if not p:
            return []
        matches: list[tuple[list[int], bool]] = []
        for g in self._groups:
            toks = [norm(w["text"]) for w in g]
            whole = " ".join(t for t in toks if t)
            for i in range(len(toks)):
                joined = ""
                for j in range(i, len(toks)):
                    joined = f"{joined} {toks[j]}".strip()
                    if (joined == p or (j == i and f" {p} " in f" {joined} ")
                            or (" " in p and joined.replace(" ", "") == p.replace(" ", ""))):
                        boxes = [w["box"] for w in g[i:j + 1] if w.get("box")]
                        if boxes:
                            matches.append((_union(boxes), whole == p))
                        break
                    if len(joined) >= len(p):
                        break
        return matches

    def find(self, phrase):
        """The [x, y, w, h] box of `phrase` (a run of consecutive OCR words on one line, or one
        word containing it). None when it isn't on screen or the words carry no boxes."""
        hits = self.find_all(phrase)
        return hits[0][0] if hits else None

    def lines_with_rows(self):
        """[(line text, centre y of its words or None)] in OCR order, for positional rules.

        `self.lines` is authoritative (a caller can pass lines without words); the row comes
        from the matching word group when there is one.
        """
        out = []
        for index, line in enumerate(self.lines):
            group = self._groups[index] if index < len(self._groups) else []
            centres = [float(w["box"][1]) + float(w["box"][3]) / 2
                       for w in group if w.get("box")]
            out.append((line, min(centres) if centres else None))
        return out

    def line_is(self, phrase):
        """True when one whole OCR line equals `phrase` (punctuation-blind)."""
        p = norm(phrase)
        return bool(p) and any(ln == p for ln in self._norm_lines)

    def near(self, phrase, other, max_px=300):
        """True when both are on screen and their box centres are within `max_px`."""
        a, b = self.find(phrase), self.find(other)
        if not a or not b:
            return False
        ax, ay = a[0] + a[2] / 2, a[1] + a[3] / 2
        bx, by = b[0] + b[2] / 2, b[1] + b[3] / 2
        return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 <= max_px


def load_catalog(path=None):
    """catalog.json as a dict; screens keep their file order (classification order)."""
    with open(path or CATALOG, encoding="utf-8") as f:
        return json.load(f)


def _required(frame, phrase):
    """One catalog word: a plain phrase through `Frame.has`, or a fnmatch pattern on one word.

    A pattern (any of `* ? [`) is for a word Windows OCR glues a glyph to or splits apart: the
    title screen's EA logo reads `OMADDEN±27` on the 2026-11-13 audit frame and `O MADDEN` on the
    2026-11-10 ones, so TITLE_SCREEN asks for `*MADDEN*`. It is matched whole-word against each
    OCR word (or a whole line when the frame has no words), never as a substring of a phrase, so
    a pattern can only say "some word looks like this". No other catalog word carries a
    wildcard, so every other screen matches exactly as before."""
    if not any(ch in phrase for ch in "*?["):
        return frame.has(phrase)
    pat = str(phrase).strip().upper()
    texts = [norm(w.get("text")) for w in frame.words if w.get("text")]
    if not texts:
        texts = [norm(line) for line in frame.lines]
    return any(fnmatch.fnmatchcase(text, pat) for text in texts if text)


def clipped_words(frame, labels=RAIL_LABELS, minimum=RAIL_PREFIX_MIN, min_labels=RAIL_MIN_LABELS):
    """{label: token} for each rail label whose own OCR word a floating window cut short.

    A token is a clipped reading of `label` only when all of these hold: it is one whole OCR word of
    letters, at least `minimum` long, strictly inside the label's **first word** (a token that is
    that whole word — `TEAM` beside the `TEAM PASS` strip — is not a cut word, it is another word
    that happens to begin the label), a case-blind prefix of it, and a prefix of **no other**
    label's first word in `labels` — `ONLINE` opens both ONLINE LEAGUES and ONLINE PLAY, so it is
    never read as either. A label whose whole word is on the frame is not returned (that frame does
    not need the reading), and the rail must be on the frame at all: fewer than `min_labels` rail
    labels, whole or clipped, is no read, because one short fragment could be any word.

    The result is evidence, never a decision: a screen that accepts one names the label in a
    reading's `clipped` list, and `matches` then counts that token as that one word, with the
    screen's own `none` and `line_is` still enforced. The frame's text is never rewritten — a fold
    would make `FRA` FRANCHISE everywhere, which is the R7 defect the aliases above refuse — and
    nothing here can authorise a key.
    """
    texts = [norm(w.get("text")) for w in frame.words if w.get("text")]
    if not texts:
        texts = [norm(line) for line in frame.lines]
    tokens = {t for t in texts if t.isalpha() and len(t) >= minimum}
    whole = {label for label in labels if frame.has(label)}
    out = {}
    for token in sorted(tokens):
        starts = [label for label in labels
                  if label.split()[0].startswith(token) and label.split()[0] != token]
        if len(starts) != 1 or starts[0] in whole:
            continue
        out.setdefault(starts[0], token)
    if len(whole) + len(out) < min_labels:
        return {}
    return out


def _reading(frame, spec, clipped=None):
    """One `all`/`any` requirement set: every `all` word and at least one `any` word, if any.

    `clipped` maps a label this reading lists under `clipped` to the token OCR read for it
    (`clipped_words`), so a rail word an overlay cut short still satisfies its own word and no
    other.
    """
    clipped = clipped or {}
    if not all(_required(frame, w) or w in clipped for w in spec.get("all", [])):
        return False
    anys = spec.get("any", [])
    return not anys or any(_required(frame, w) or w in clipped for w in anys)


def matches(frame, spec):
    """The screen's `none` and `line_is` hold, and its primary or any `also` reading holds.

    An `also` entry is another measured OCR reading of the same screen (TITLE_SCREEN's
    `SPORTS / PRESS ANY BUTTON` frames, 2026-11-17). It carries only `all`/`any`, plus the optional
    `clipped` list of rail labels whose cut-short word it accepts (`clipped_words`); the screen's
    own exclusions and whole-line rules are enforced for every reading, so a reading can only
    widen what the screen looks like, never what it is.
    """
    if any(_required(frame, w) for w in spec.get("none", [])):
        return False
    if not all(frame.line_is(w) for w in spec.get("line_is", [])):
        return False
    reads = None
    for reading in [spec, *(spec.get("also") or [])]:
        clipped = {}
        wanted = reading.get("clipped") or ()
        if wanted:
            reads = clipped_words(frame) if reads is None else reads
            clipped = {w: reads[w] for w in wanted if w in reads}
        if _reading(frame, reading, clipped):
            return True
    return False


def classify(frame, catalog):
    """The first catalog screen the frame matches, else UNKNOWN. A screen with neither
    `all` nor `any` words and no `also` reading never matches."""
    for name, spec in catalog["screens"].items():
        if not spec.get("all") and not spec.get("any") and not spec.get("also"):
            continue
        if matches(frame, spec):
            return name
    return UNKNOWN


def nearest_screens(frame, catalog, top=3):
    """The catalog screens a frame looks most like, best first: [{screen, score, matched, missing}].

    A diagnostic for a stop, a hand-back or the corpus miner — **no caller may use it to
    authorize a key**. It ranks how much of a screen's evidence a frame carries; it does not
    decide what the frame *is*. A screen that merely scores highest on an UNKNOWN frame has not
    been recognised by `classify`, and pressing a key on that guess is exactly what the catalog's
    guards exist to prevent. `navigate` may only put the list in a stop's `info` (plan 2.6, D3);
    nothing about a key press may read it.

    `score` is matched required words ÷ required words: every `all` word counts one, and an `any`
    group counts one more (matched when any of its words is present). A screen with an `also`
    reading is scored by its best reading, the way `matches` accepts the best one. Any hit from
    the screen's `none` list sets the score to 0 — the frame is evidence *against* that screen —
    and a screen with no requirements scores 0. `matched` and `missing` are the catalog words
    behind the score: the `all` words that were found, plus the one `any` word that was found;
    `missing` names every `all` word that was not, plus the `any` words when none was. Ties keep
    catalog order. `top=None` returns every screen. It does not read a clipped rail word
    (`clipped_words`): that is evidence only a screen reading listed under `clipped` may use, and a
    ranking must never be mistaken for one.
    """
    ranked = []
    for name, spec in catalog["screens"].items():
        blocked = any(_required(frame, w) for w in spec.get("none", []))
        best = None
        for reading in [spec, *(spec.get("also") or [])]:
            all_words = list(reading.get("all") or [])
            anys = list(reading.get("any") or [])
            required = len(all_words) + (1 if anys else 0)
            if not required:
                continue
            matched = [w for w in all_words if _required(frame, w)]
            hit_any = [w for w in anys if _required(frame, w)]
            missed = [w for w in all_words if w not in matched]
            if anys and not hit_any:
                missed += anys
            got = len(matched) + (1 if hit_any else 0)
            entry = {"screen": name,
                     "score": got / required,
                     "matched": matched + hit_any[:1],
                     "missing": missed}
            if best is None or entry["score"] > best["score"]:
                best = entry
        if best is None:
            continue
        if blocked:
            best["score"] = 0.0
        ranked.append(best)
    ranked.sort(key=lambda entry: -entry["score"])
    return ranked if top is None else ranked[:max(0, int(top))]


def unknown_signature(frame, catalog):
    """`(name, entry)` for the catalogued known-unknown this UNKNOWN frame matches, else `(None, None)`.

    `catalog["unknowns"]` holds the frames that are recognised but are deliberately **not**
    screens — a load, a sim overlay, another window, a blank capture — so `classify` still answers
    UNKNOWN for them and nothing can press a key on one. Naming them is what turns a bare
    `unrecognised screen for 21 looks` into a cause (`MADDEN_LOAD_ART`, `SIM_ADVANCING`, …): the
    pilot waits the same number of looks, and the stop/hand-back, `tools/madden_failures.py` and
    the next session all read what the frame actually was.

    An entry is matched with the same `matches()` a screen uses, plus `blank: true` for a frame
    with no OCR words and no lines at all (checked last, and never against a frame with text).
    The order of the block is the order of precedence; the first match wins.
    """
    for name, entry in (catalog.get("unknowns") or {}).items():
        if entry.get("blank"):
            if not frame.words and not any(str(line).strip() for line in frame.lines):
                return name, entry
            continue
        if matches(frame, entry):
            return name, entry
    return None, None


def _row_run(px, row, x_center, width, bright):
    """The contiguous bright run of `row` that contains (or is nearest to) `x_center`.

    Returns (start, end) as exclusive-end pixel indices, or None when the row has no bright
    pixel within a sane distance of the label. A filled selection is bright across its whole
    row, and an outlined one is bright on its border row; both are solid outside the text.
    """
    if row < 0:
        return None
    start = min(width - 1, max(0, int(x_center)))
    if not (0 <= start < width):
        return None
    if px[start, row] < bright:                      # nudge to the nearest bright pixel
        found = None
        for step in range(1, max(4, int(width * 0.08))):
            for candidate in (start - step, start + step):
                if 0 <= candidate < width and px[candidate, row] >= bright:
                    found = candidate
                    break
            if found is not None:
                break
        if found is None:
            return None
        start = found
    left = start
    while left > 0 and px[left - 1, row] >= bright:
        left -= 1
    right = start
    while right + 1 < width and px[right + 1, row] >= bright:
        right += 1
    return left, right + 1


def _covered_bands(px, start, step, height, x0, x1, bright, cover, width, limit=8):
    """Bands of consecutive rows near `start` that are bright across [x0, x1), outward.

    Used only for a tall selection rectangle whose top border is far from the label. Bounded to
    `limit` bands so an ordinary menu look does not scan the whole frame for every option.
    """
    def covers(row):
        if row < 0 or row >= height or x1 <= x0:
            return False
        lit = sum(1 for column in range(x0, x1) if px[column, row] >= bright)
        return lit / (x1 - x0) >= cover

    bands: list[list[int]] = []
    current: list[int] = []
    row = start
    while 0 <= row < height and len(bands) < limit:
        if covers(row):
            if current and abs(row - current[-1]) <= 4:
                current.append(row)
            else:
                if current:
                    bands.append(current)
                current = [row]
        elif current:
            bands.append(current)
            current = []
            if len(bands) >= limit:
                break
        row += step
    if current and len(bands) < limit:
        bands.append(current)
    return bands


def _band_run(px, band, center, width, bright):
    """The widest bright run around `center` on the band's edges (rounded corners vary)."""
    runs = [_row_run(px, row, center, width, bright) for row in (band[0], band[-1])]
    runs = [run for run in runs if run is not None]
    if not runs:
        return None
    return max(runs, key=lambda run: run[1] - run[0])


def _side_columns(px, rows, edge, width, bright, window):
    """True when a bright column joins `rows` just inside `edge`, i.e. a rectangle's side."""
    if not rows:
        return False
    for x in range(max(0, edge - window), min(width, edge + window + 1)):
        if sum(1 for row in rows if px[x, row] >= bright) / len(rows) >= 0.6:
            return True
    return False


def _enclosing_rectangle(px, up_band, down_band, left, right, bright, width):
    """True when `up_band` and `down_band` are the top and bottom edges of **one** rectangle.

    A closed panel is a rectangle, so a bright vertical border joins its two horizontal edges on
    the left and on the right. Two unrelated horizontal rules that happen to span the label (a
    popup's bottom rule above and a button outline below, the ADVANCE_MENU neighbour bleed of
    N1) have no such sides and are refused here. The side columns sit just inside the horizontal
    runs (rounded corners) and are sampled, so the cost is bounded by the pair's own height
    however tall the card is.
    """
    top, bottom = up_band[-1], down_band[0]
    if bottom - top <= 2:
        return False
    step = max(1, (bottom - top) // 48)
    rows = list(range(top + 1, bottom, step))
    window = max(3, int(width * 0.006))
    return (_side_columns(px, rows, left, width, bright, window)
            and _side_columns(px, rows, right, width, bright, window))


def _encloses(px, up_band, down_band, left, right, bright, width, height):
    """True when the two bands enclose one tall card/panel the label sits inside.

    Either the pair is a **closed shape** (bright sides join it, `_enclosing_rectangle`) or it
    spans at least a third of the frame's height. A card's own border is far outside `reach` by
    definition — that is why this fallback exists — while two rules that merely both span the
    label sit a text row or two apart: on ADVANCE_MENU the popup's bottom rule and the ADVANCE
    WEEK button's outline are 133-263 px apart at 1080p/1321p (0.12-0.20 of the height), and
    the measured cards are 642 px in FRANCHISE_LIST and 677 px in the draft-class panel (0.59
    and 0.63). The draft-class panel's own sides are dark, which is why height is also enough.
    """
    if down_band[0] - up_band[-1] >= height * 0.35:
        return True
    return _enclosing_rectangle(px, up_band, down_band, left, right, bright, width)


def _fuzzy_option_box(frame, label, labels, exact_boxes, min_ratio=0.75, min_margin=0.20):
    """Return the unique OCR line box matching `label` when exact/alias lookup missed.

    Only accepts a line >= 4 chars whose similarity to `label` is at least `min_ratio`
    and beats every other option in `labels` by at least `min_margin`, and never claims
    a line whose box overlaps an already-matched option.
    """
    target = norm(label)
    if len(target) < 4:
        return None
    norm_opts = [(opt, norm(opt)) for opt in labels]
    candidates = []
    for group in frame._groups:
        toks = [norm(w["text"]) for w in group if norm(w["text"])]
        line_norm = " ".join(toks)
        if len(line_norm) < 4:
            continue
        boxes = [w["box"] for w in group if w.get("box")]
        if not boxes:
            continue
        lbox = _union(boxes)
        lx0, ly0, lw, lh = (float(v) for v in lbox)
        lx1, ly1 = lx0 + lw, ly0 + lh
        if any(
            not (ex + ew <= lx0 or lx1 <= ex or ey + eh <= ly0 or ly1 <= ey)
            for _, (ex, ey, ew, eh) in exact_boxes
        ):
            continue
        scores = [(opt, SequenceMatcher(None, line_norm, onorm).ratio())
                  for opt, onorm in norm_opts if onorm]
        my_score = next((s for opt, s in scores if opt == label), 0.0)
        other_best = max((s for opt, s in scores if opt != label), default=0.0)
        if my_score >= min_ratio and my_score - other_best >= min_margin:
            candidates.append((my_score, lbox))
    if len(candidates) != 1:
        return None
    return candidates[0][1]


def _find_option_hits(frame, label, aliases=None, fallback_phrases=()):
    """Return valid ``[(box, exact_line), ...]`` matches for `label`, aliases, or fallback phrases."""
    hits = frame.find_all(label)
    if not hits and aliases:
        for reading in aliases.get(label) or []:
            hits = frame.find_all(reading)
            if hits:
                break
    if not hits and fallback_phrases:
        for phrase in fallback_phrases:
            hits = frame.find_all(phrase)
            if hits:
                break
    return [
        ((float(b[0]), float(b[1]), float(b[2]), float(b[3])), exact)
        for b, exact in hits if b and float(b[2]) > 0 and float(b[3]) > 0
    ]


def _menu_axis_anchor(raw_cands, nav, axis_dim, min_anchors):
    """Return `(axis_pos, tol)` when a strict majority (>= `min_anchors`) of single-hit options
    cluster along `nav` within `tol`, tolerating a stray header/tab hit outside the menu.
    """
    idx = 0 if nav == "vertical" else 1
    tol = max(40.0, 0.08 * float(axis_dim))
    coords = sorted(cands[0][0][idx] for _, cands in raw_cands if len(cands) == 1)
    if len(coords) < min_anchors:
        return None, tol
    best_cluster: list[float] = []
    for c in coords:
        cluster = [x for x in coords if abs(x - c) <= tol]
        if len(cluster) > len(best_cluster):
            best_cluster = cluster
    if len(best_cluster) >= min_anchors and len(best_cluster) * 2 > len(coords):
        return best_cluster[len(best_cluster) // 2], tol
    return None, tol


def _pick_option_box(cands, nav="vertical", axis_pos=None, tol=0.0, *, allow_unaligned=True):
    """Choose the menu box for one option from `cands`, preferring alignment then exact-line hits."""
    pool_cands = cands
    if axis_pos is not None:
        idx = 0 if nav == "vertical" else 1
        aligned = [(b, exact) for b, exact in cands if abs(b[idx] - axis_pos) <= tol]
        if aligned:
            pool_cands = aligned
        elif not allow_unaligned:
            return None
    exact_only = [b for b, exact in pool_cands if exact]
    pool = exact_only if exact_only else [b for b, _ in pool_cands]
    if len(pool) > 1 and axis_pos is not None:
        idx = 0 if nav == "vertical" else 1
        best_b = min(pool, key=lambda b: abs(b[idx] - axis_pos))
        if abs(best_b[idx] - axis_pos) <= tol:
            return best_b
    return pool[0]


def resolve_option_boxes(frame, labels, width, aliases=None, nav="vertical", min_anchors=3):
    """Resolve `[(label, box), ...]` and `missing` for menu `labels`, disambiguating repeats."""
    raw_cands: list[tuple[str, list[tuple[tuple[float, float, float, float], bool]]]] = []
    missing: list[str] = []
    for label in labels:
        valid = _find_option_hits(frame, label, aliases=aliases)
        if valid:
            raw_cands.append((label, valid))
        else:
            missing.append(label)
    axis_pos, tol = _menu_axis_anchor(raw_cands, nav, width, min_anchors)
    boxes = [
        (label, _pick_option_box(cands, nav=nav, axis_pos=axis_pos, tol=tol))
        for label, cands in raw_cands
    ]
    return boxes, missing


def menu_option_box(frame, label, *, options=(), aliases=None, nav="vertical", fallback_phrases=()):
    """The `[x, y, w, h]` box of `label` in the screen's menu region, or None.

    Uses `options` to locate the menu column (`nav="vertical"`) or row (`nav="horizontal"`), so a
    header/tab substring like `MANAGE ROSTER` (`y=30`) never hijacks `ROSTER` (`y=390`) on
    `HUB_ROSTER`. When the menu axis is known and every hit sits outside it, returns None.
    """
    if frame is None or not label:
        return None
    valid = _find_option_hits(frame, label, aliases=aliases, fallback_phrases=fallback_phrases)
    if not valid:
        return None
    width, height = _frame_size(frame)
    axis_dim = (width or 1920.0) if nav == "vertical" else (height or 1080.0)
    raw_cands = []
    for opt in options:
        opt_valid = _find_option_hits(frame, opt, aliases=aliases)
        if opt_valid:
            raw_cands.append((opt, opt_valid))
    axis_pos, tol = _menu_axis_anchor(raw_cands, nav, axis_dim, min_anchors=2)
    box = _pick_option_box(valid, nav=nav, axis_pos=axis_pos, tol=tol, allow_unaligned=False)
    return list(box) if box is not None else None


def border_highlight(frame, labels, reach=0.06, bright=170, cover=0.85, aliases=None, fuzzy=False):
    """The one label whose OCR box lies **inside** Madden's selection rectangle, or None.

    Madden marks the selected row either with a white outline around it or a light filled row
    behind it. The old reader took the brightest row within `reach` x height of a label and
    chose the nearest label, which handed the selected row's border to the *next* row when the
    selected row's own OCR text was truncated or missing (SUPERSIM_MENU's selected "JUMP TO
    NEXT PLAY" read as "JUMP TO NEXT"; the modal's selected NO is not read at all — F9/F11).
    Selection is now decided by geometry first:

    * bright rows within `reach` x height of a label are grouped into bands;
    * a band that vertically contains the label's box is a filled selection, and the label is
      inside it only when the band's bright run also spans the label horizontally;
    * two separate bands (one above, one below the label) are an outline, accepted only when
      both runs span the label and their left edges agree (the old "nearest bright row" could
      never tell these apart);
    * a tall card's far-apart top and bottom borders are paired only when both bands are thin
      border lines and the card's own side borders join them (a closed shape), so an unrelated
      rule above and a button outline below cannot be read as a card around a neighbour's row;
    * nothing bright, or a label outside every region, means "not selected" — the caller stops
      before Space rather than transferring a neighbour's border.

    `aliases` maps a catalog label to the other readings a screen has actually shown for the
    same row (an observed truncated label), so the row can still be recognized without letting
    any generic phrase match a different action.
    """
    if not frame.png or not Path(frame.png).exists():
        return None
    from PIL import Image
    with Image.open(frame.png) as opened:
        img = opened.convert("L")
        width, height = img.size
        px = img.load()
        span = max(4, int(height * reach))
        aliases = aliases or {}
        boxes, missing = resolve_option_boxes(frame, labels, width, aliases=aliases)
        if fuzzy and missing:
            exact_boxes = list(boxes)
            for label in missing:
                fbox = _fuzzy_option_box(frame, label, labels, exact_boxes)
                if fbox:
                    x, y, w, h = (float(v) for v in fbox)
                    if w > 0 and h > 0:
                        boxes.append((label, (x, y, w, h)))
        if not boxes:
            return None

        def covers(row, x0, x1):
            if row < 0 or row >= height or x1 <= x0:
                return False
            lit = sum(1 for column in range(x0, x1) if px[column, row] >= bright)
            return lit / (x1 - x0) >= cover

        hits: list[str] = []
        for label, (x, y, w, h) in boxes:
            x0, x1 = max(0, int(x)), min(width, int(x + w))
            if x1 <= x0:
                continue
            center = (x0 + x1) // 2
            rows = list(range(max(0, int(y) - span), max(0, int(y)))) + \
                list(range(min(height, int(y + h)), min(height, int(y + h) + span)))
            covered = [row for row in rows if covers(row, x0, x1)]
            bands: list[list[int]] = []
            for row in covered:
                if bands and row - bands[-1][-1] <= 4:
                    bands[-1].append(row)
                else:
                    bands.append([row])
            runs: list[tuple[int, int, int, int]] = []      # (top, bottom, run_left, run_right)
            for band in bands:
                for edge in (band[0], band[-1]):
                    run = _row_run(px, edge, center, width, bright)
                    if run is not None and run[0] <= x0 + 2 and run[1] >= x1 - 2:
                        runs.append((band[0], band[-1], run[0], run[1]))
                        break

            filled = any(top <= y + 2 and bottom >= y + h - 2 for top, bottom, *_ in runs)
            outlined = False
            above = [band for band in runs if band[1] <= y + 2]
            below = [band for band in runs if band[0] >= y + h - 2]
            # A row's selection rectangle is taller than its text (1080p: ~110 px vs 24 px).
            max_gap = max(6 * h, 0.10 * height)
            for up in above:
                for down in below:
                    gap = down[0] - up[1]
                    if gap < 0 or gap > max_gap:
                        continue
                    if abs(up[2] - down[2]) > max(24.0, 0.15 * w):
                        continue
                    # Require a closed rectangle around the row, or two unclipped horizontal border
                    # runs within max_gap (a fill clipped at `span` fails `not covers`, while rounded
                    # corners or occluded right edges on buttons still match).
                    if (_enclosing_rectangle(px, [up[0], up[1]], [down[0], down[1]],
                                             (up[2] + down[2]) // 2,
                                             (up[3] + down[3]) // 2,
                                             bright, width)
                            or (not covers(up[0] - 1, x0, x1)
                                and not covers(down[1] + 1, x0, x1))):
                        outlined = True
                        break
                if outlined:
                    break
            if not (filled or outlined):
                # A light fill behind the row's text surrounds it, so the rows just above and
                # just below the label are part of the same bright block and are both thick; the
                # text itself is the hole in the fill. The fill's left/right edges can merge with
                # a bright background behind the menu and then disagree between the two bands
                # (READY on GAME_PREGAME_READY reads 592 vs 1110 on one captured frame), so
                # thickness plus adjacency prove the fill where the run edges cannot. Thin bands
                # are an outline, or a neighbour's rule, and are left to the paths below.
                thick = max(8, int(height * 0.007))
                filled = any(
                    up[1] - up[0] + 1 >= thick and down[1] - down[0] + 1 >= thick
                    and -2 <= y - up[1] <= 8 and -2 <= down[0] - (y + h) <= 8
                    # One row's rectangle, not the light panel behind a table (HUB_WEEKLY's
                    # standings card reads Dallas this way if the block is unbounded).
                    and down[1] - up[0] + 1 <= max(3 * h, 2 * thick + h)
                    for up in above for down in below)
            if not (filled or outlined):
                # A tall portrait card (FRANCHISE_LIST's tiles are ~642 px at 1080p) has its
                # top border far outside `reach` of the name at the bottom of the card, and
                # the card's own artwork can produce nearer bright rows. Collect covered rows
                # outward on each side in bands (bounded), then pair a thin band above with a
                # thin band below: both runs must span the label, agree on BOTH edges, and be
                # joined by the card's own side borders. The thinness rule keeps a filled
                # selected row (ADVANCE_MENU's ~40-row white fill) from being an edge, and the
                # closed-shape rule keeps two unrelated horizontal rules that both span the
                # label (that fill's row above, the ADVANCE WEEK button's outline below) from
                # reading as a card (N1).
                edge_tol = max(6.0, 0.02 * width)
                thin = max(6, int(height * 0.006))
                above_bands = _covered_bands(px, int(y) - 1, -1, height, x0, x1,
                                             bright, cover, width)
                below_bands = _covered_bands(px, int(y + h), 1, height, x0, x1,
                                             bright, cover, width)
                for up_band in above_bands:
                    if len(up_band) > thin:
                        continue
                    up_run = _band_run(px, up_band, center, width, bright)
                    if not up_run or up_run[0] > x0 or up_run[1] < x1:
                        continue
                    for down_band in below_bands:
                        if len(down_band) > thin:
                            continue
                        down_run = _band_run(px, down_band, center, width, bright)
                        if not down_run or down_run[0] > x0 or down_run[1] < x1:
                            continue
                        if (abs(up_run[0] - down_run[0]) <= edge_tol
                                and abs(up_run[1] - down_run[1]) <= edge_tol
                                and _encloses(px, up_band, down_band,
                                              (up_run[0] + down_run[0]) // 2,
                                              (up_run[1] + down_run[1]) // 2,
                                              bright, width, height)):
                            outlined = True
                            break
                    if outlined:
                        break
            if filled or outlined:
                hits.append(label)

        distinct = list(dict.fromkeys(hits))
        return distinct[0] if len(distinct) == 1 else None


def dialog_button_highlight(frame, dialog_spec, bright=170, cover=0.85):
    """Read a centered dialog's selected button by geometry when button OCR text is missing.

    Anchors on `dialog_spec["anchor"]` (e.g. ``ARE YOU SURE YOU WANT TO QUIT``), scans the
    centered horizontal strip below it for a single bright filled button band, and accepts a
    result only when both the band count and the matching ``dy_min..dy_max`` option are unique.
    """
    if not dialog_spec or not frame.png or not Path(frame.png).exists():
        return None
    anchor_box = frame.find(dialog_spec.get("anchor") or "")
    if anchor_box is None:
        return None
    qbottom = float(anchor_box[1]) + float(anchor_box[3])
    options = dialog_spec.get("options") or []
    if not options:
        return None
    from PIL import Image
    with Image.open(frame.png) as opened:
        img = opened.convert("L")
        width, height = img.size
        px = img.load()
        cx = width // 2
        half_span = max(40, int(width * 0.08))
        x0, x1 = max(0, cx - half_span), min(width, cx + half_span)
        if x1 <= x0:
            return None
        y_lo = max(0, int(qbottom + 0.015 * width))
        y_hi = min(height, int(qbottom + 0.10 * width))
        bright_rows = [
            row for row in range(y_lo, y_hi)
            if sum(1 for col in range(x0, x1) if px[col, row] >= bright) / (x1 - x0) >= cover
        ]
        bands: list[list[int]] = []
        for row in bright_rows:
            if bands and row - bands[-1][-1] <= 4:
                bands[-1].append(row)
            else:
                bands.append([row])
        min_h, max_h = int(0.018 * width), int(0.045 * width)
        btn_bands = [b for b in bands if min_h <= (b[-1] - b[0] + 1) <= max_h]
        if len(btn_bands) != 1:
            return None
        band = btn_bands[0]
        dy = ((band[0] + band[-1]) / 2.0 - qbottom) / float(width)
        hits = [
            opt["label"] for opt in options
            if float(opt["dy_min"]) <= dy <= float(opt["dy_max"])
        ]
        return hits[0] if len(hits) == 1 else None


_LANDING_CARD_SLOTS = (
    ("CONTINUE", 0.05, 0.58),
    ("CREATE / LOAD", 0.76, 1.29),
    ("SEARCH", 1.47, 1.98),
)
_LANDING_TWO_CARD_NAMES = ("CREATE / LOAD", "SEARCH")
_LANDING_OCR_SLOT_RANGES = ((-0.02, 0.68), (0.69, 1.38), (1.39, 2.08))
_LANDING_ANCHOR_MIN_RATIO = 7.0
_LANDING_ANCHOR_MAX_RATIO = 12.0
_LANDING_CARD_MIN_NON_BLUE = 0.30
_LANDING_CARD_MIN_STD = 18.0
_LANDING_UNIFORM_MAX_STD = 5.0
_LANDING_TURF_GREEN_MIN = 0.15
_LANDING_TURF_NON_GREEN_MAX = 0.10
_LANDING_SLATE_MAX_STD = 10.0


def readable_image(frame):
    """True when `frame.png` exists on disk and opens as a valid raster image."""
    if frame is None or not frame.png or not Path(frame.png).exists():
        return False
    try:
        from PIL import Image
        with Image.open(frame.png) as opened:
            opened.verify()
        return True
    except Exception:                        # noqa: BLE001 - dummy/corrupt PNGs in tests
        return False


def _landing_ocr_slot_labels(frame, fx, fy, fw, fh):
    """Map landing slot index (0..2) -> card label from OCR words in the card-label band.

    Returns `{}` when OCR dropped all card words, or `None` when a single slot carries conflicting
    card labels.
    """
    fbot = fy + fh
    y_lo = fbot + 0.35 * fw
    y_hi = fbot + 0.72 * fw
    found: dict[int, set[str]] = {}
    for word in getattr(frame, "words", None) or []:
        box = word.get("box")
        if not box or len(box) < 4:
            continue
        wx, wy, ww, wh = (float(v) for v in box[:4])
        cy = wy + wh / 2.0
        if not (y_lo <= cy <= y_hi):
            continue
        tok = norm(word.get("text") or "")
        if not tok:
            continue
        if tok == "CONTINUE":
            label = "CONTINUE"
        elif tok == "SEARCH":
            label = "SEARCH"
        elif tok.startswith("CREATE") or tok == "LOAD":
            label = "CREATE / LOAD"
        else:
            continue
        rel = ((wx + ww / 2.0) - fx) / fw
        for idx, (r0, r1) in enumerate(_LANDING_OCR_SLOT_RANGES):
            if r0 <= rel <= r1:
                found.setdefault(idx, set()).add(label)
                break
    out: dict[int, str] = {}
    for idx, labels in found.items():
        if len(labels) != 1:
            return None
        out[idx] = next(iter(labels))
    return out


def _landing_slot_metrics(opened, fx, fy, fw, fh):
    """Sample `(non_blue_share, lum_std, green_share)` over each card body above the bottom bar."""
    rgb = opened.convert("RGB")
    width, height = rgb.size
    px = rgb.load()
    fbot = fy + fh
    y0 = max(0, int(fbot + 0.16 * fw))
    y1 = min(height, int(fbot + 0.44 * fw))
    if y1 <= y0:
        return None
    step = max(1, int(0.015 * fw))
    metrics = []
    for _, m0, m1 in _LANDING_CARD_SLOTS:
        x0 = max(0, int(fx + m0 * fw))
        x1 = min(width, int(fx + m1 * fw))
        if x1 <= x0:
            return None
        non_blue = 0
        green = 0
        lums = []
        tot = 0
        for row in range(y0, y1, step):
            for col in range(x0, x1, step):
                r, g, b = px[col, row]
                lums.append((r + g + b) / 3.0)
                if not (b > g + 25 and b > r + 45):
                    non_blue += 1
                if g > r + 15 and g > b + 15:
                    green += 1
                tot += 1
        mean = sum(lums) / tot
        std = (sum((v - mean) ** 2 for v in lums) / tot) ** 0.5
        metrics.append((non_blue / tot, std, green / tot))
    return metrics


def _landing_slot_card_stats(opened, fx, fy, fw, fh):
    """Sample `(non_blue_share, lum_std)` over each card body above the bottom bar."""
    metrics = _landing_slot_metrics(opened, fx, fy, fw, fh)
    if metrics is None:
        return None
    return [(nb, std) for nb, std, _ in metrics]


def _resolve_landing_card_with_source(slot_idx, frame, opened, fx, fy, fw, fh):
    """Resolve lit slot `slot_idx` to `(card_name, source)`, or `(None, None)`.

    `source` is `'ocr'`, `'body_3card'`, or `'body_2card'` so callers can require a second-look
    agreement before acting on a body-path 2-card `(T, T, F)` read.
    """
    ocr_slots = _landing_ocr_slot_labels(frame, fx, fy, fw, fh)
    if ocr_slots is None:
        return None, None
    if ocr_slots:
        three_ok = all(lbl == _LANDING_CARD_SLOTS[s][0] for s, lbl in ocr_slots.items())
        two_ok = all(s < 2 and lbl == _LANDING_TWO_CARD_NAMES[s] for s, lbl in ocr_slots.items())
        if three_ok and not two_ok:
            return _LANDING_CARD_SLOTS[slot_idx][0], "ocr"
        if two_ok and not three_ok:
            return (_LANDING_TWO_CARD_NAMES[slot_idx], "ocr") if slot_idx < 2 else (None, None)
        return None, None
    metrics = _landing_slot_metrics(opened, fx, fy, fw, fh)
    if metrics is None:
        return None, None
    if max(std for _, std, _ in metrics) < _LANDING_UNIFORM_MAX_STD:
        # Uniform or mid-fade canvas without card artwork fails safe to None.
        return None, None
    present = [
        nb >= _LANDING_CARD_MIN_NON_BLUE or std >= _LANDING_CARD_MIN_STD
        for nb, std, _ in metrics
    ]
    if present == [True, True, True]:
        return _LANDING_CARD_SLOTS[slot_idx][0], "body_3card"
    if present == [True, True, False]:
        # Staged 3-card draw before SEARCH appears has green turf CREATE / LOAD art in slot 2,
        # or a flat placeholder slate (nb >= 0.30, std < 10.0) before artwork loads.
        if (metrics[1][2] >= _LANDING_TURF_GREEN_MIN
                and metrics[0][2] < _LANDING_TURF_NON_GREEN_MAX):
            return None, None
        if any(nb >= _LANDING_CARD_MIN_NON_BLUE and std < _LANDING_SLATE_MAX_STD
               for nb, std, _ in metrics[:2]):
            return None, None
        return (_LANDING_TWO_CARD_NAMES[slot_idx], "body_2card") if slot_idx < 2 else (None, None)
    return None, None


def _resolve_landing_card(slot_idx, frame, opened, fx, fy, fw, fh):
    """Resolve lit slot `slot_idx` to its card name across 3-card and 2-card layouts, or None."""
    card, _ = _resolve_landing_card_with_source(slot_idx, frame, opened, fx, fy, fw, fh)
    return card


def landing_card_read(frame, bright=180):
    """Read `(card_name, source)` for the lit Franchise landing card (`None, None` if unsettled).

    Anchors on the `FRANCHISE` headline box (rejecting condensed/skewed anchors outside
    `7.0 <= fw / fh <= 12.0` so resolution and DPI scale drop out without shifting slots).
    Resolves the lit slot against both the 3-card (`CONTINUE`, `CREATE / LOAD`, `SEARCH`) and
    2-card (`GAME IN PROGRESS`: `CREATE / LOAD`, `SEARCH`, empty) layouts using OCR card words
    (`source='ocr'`) or card-body presence (`source='body_3card'|'body_2card'`); returns
    `(None, None)` whenever ambiguous, uniform, or unsettled.
    """
    if frame is None or not frame.png or not Path(frame.png).exists():
        return None, None
    fbox = frame.find("FRANCHISE")
    if fbox is None:
        return None, None
    try:
        fx, fy, fw, fh = (float(v) for v in fbox[:4])
    except (TypeError, ValueError):
        return None, None
    if fw <= 0 or fh <= 0 or not (_LANDING_ANCHOR_MIN_RATIO <= (fw / fh) <= _LANDING_ANCHOR_MAX_RATIO):
        return None, None
    try:
        from PIL import Image
        with Image.open(frame.png) as opened:
            img = opened.convert("L")
            width, height = img.size
            px = img.load()
            fbot = fy + fh
            y_lo = max(0, int(fbot + 0.45 * fw))
            y_hi = min(height, int(fbot + 0.62 * fw))
            if y_hi <= y_lo:
                return None, None
            min_thick = max(10, int(0.07 * fw))
            max_thick = max(min_thick + 4, int(0.15 * fw))
            lit_slots = []
            for idx, (_, m0, m1) in enumerate(_LANDING_CARD_SLOTS):
                cx0 = max(0, int(fx + m0 * fw))
                cx1 = min(width, int(fx + m1 * fw))
                # Check both text-free right strip (>=85%) and full width (>=65%, black label text).
                rx0 = max(cx0, int(fx + (m0 + 0.25) * fw))
                if cx1 <= rx0:
                    continue
                rows = [
                    row for row in range(y_lo, y_hi)
                    if (sum(1 for col in range(rx0, cx1) if px[col, row] >= bright) / (cx1 - rx0) >= 0.85
                        and sum(1 for col in range(cx0, cx1) if px[col, row] >= bright) / (cx1 - cx0) >= 0.65)
                ]
                bands: list[list[int]] = []
                for row in rows:
                    if bands and row - bands[-1][-1] <= 3:
                        bands[-1].append(row)
                    else:
                        bands.append([row])
                thick = [b for b in bands if min_thick <= (b[-1] - b[0] + 1) <= max_thick]
                if len(thick) == 1:
                    lit_slots.append(idx)
            if len(lit_slots) != 1:
                return None, None
            return _resolve_landing_card_with_source(lit_slots[0], frame, opened, fx, fy, fw, fh)
    except Exception:                        # noqa: BLE001 - dummy/unreadable image
        return None, None


def landing_card_highlight(frame, bright=180):
    """Read which Franchise landing card (`CONTINUE`, `CREATE / LOAD`, `SEARCH`) is selected
    by its white bottom bar when Windows OCR dropped the card labels."""
    card, _ = landing_card_read(frame, bright=bright)
    return card


def rail_band(frame, rail, tol=6):
    """The one selected card's outline on a vertical rail, as (top, bottom) pixel rows, or None.

    `PLAYER_CARD`'s left rail draws its eight cards as dark tiles and marks the selected one with
    a **white rounded outline** 94 px tall; the outline's own left and right borders are bright
    for the whole card, so a look at the rail's column (x 20-145 at 1080p) sees one continuous
    bright run exactly as tall as a card. Every unselected card contributes only its icon
    (~32 rows) and its label, which is why the run's height separates the two (measured
    2026-11-17 on `tier-t-verdict` steps 0157-0167: 131-225 GOALS, 222-316 …, 768-862
    EDIT PLAYER, one row every 91 px; the unselected rows' runs are 28-32 px).

    This is the read `border_highlight` cannot make: on this rail three of the eight cards
    (`VIEW IN DEPTH CHART`, `REMOVE AS CAPTAIN`, `ADD TO TRADE BLOCK`) wrap their label onto two
    OCR lines, so `Frame.find` has no single box to anchor a border read on and the reader answers
    None — the walk still moved past them, it just could not say so. The outline is the same
    evidence `border_highlight` starts from, read as geometry rather than through a label.

    Returns None when there is no bright card-height run, when two different runs qualify (an
    unreadable read, never a guess) or when the frame has no pixels. `rail` is the catalog's
    `rail` block: `x` (the column to scan), `bright`, `min_height` and an optional `tolerance`.
    """
    if not frame.png or not Path(frame.png).exists():
        return None
    try:
        from PIL import Image
        with Image.open(frame.png) as opened:
            img = opened.convert("L")
            px = img.load()
            width, height = img.size
    except Exception:                        # noqa: BLE001 - an unreadable image is no read
        return None
    x_spec = rail.get("x")
    scale_x = width / 1920.0
    scale_y = height / 1080.0
    if x_spec is not None:
        x0, x1 = (int(round(float(v) * scale_x)) for v in x_spec[:2])
    else:
        x0, x1 = 0, width
    x0, x1 = max(0, x0), min(width, x1)
    if x1 <= x0:
        return None
    bright = int(rail.get("bright", 200))
    tol_px = int(round(float(tol) * scale_y))
    minimum = int(round(float(rail.get("min_height", 60)) * scale_y))
    runs: list[list[int]] = []
    current: list[int] = []
    for row in range(height):
        lit = any(px[column, row] >= bright for column in range(x0, x1))
        if lit:
            if current and row - current[-1] <= 1:
                current.append(row)
            else:
                if current:
                    runs.append(current)
                current = [row]
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    spec_height = float(rail.get("height", 0) or 0)
    if spec_height > 0:
        height_px = spec_height * scale_y
        lo = max(minimum, int(round(height_px)) - tol_px)
        hi = int(round(height_px)) + tol_px
        tall = [run for run in runs if lo <= len(run) <= hi]
    else:
        tall = [run for run in runs if len(run) >= minimum]
    if len(tall) != 1:
        return None
    return tall[0][0], tall[0][-1]


# ---------------------------------------------------------------- the game clock (plan 2.4)
#
# The scorebug reads as one line ("1st 10:21") on most frames, as two lines of one row when
# OCR splits it ("2nd" and "2:54" beside each other, S-1's pause frame), and as a stacked
# layout on HudFranchiseNative, where the clock sits above the quarter word ("7:42" over
# "1ST", the 2026-11-13 halftime run's Q1 frame). The bottom Broadcast Ticker is another
# game's clock and is never read (F12), so everything at or below TICKER_TOP is ignored.

TICKER_TOP = 0.965             # the bottom Broadcast Ticker starts near here (fraction of height)
TIME_WORD_LIMIT = 12           # how many raw clock/quarter tokens a hand-back reports
HORIZONTAL_GAP = 250.0         # quarter -> clock gap in pixels on one row (S-1's measured reads)
VERTICAL_ALIGN = 0.08          # stacked pair: |dx| <= 0.08 * width, |dy| <= 0.08 * height
QUARTER_SECONDS = 15 * 60      # no game clock reads higher than a full quarter

_QUARTER_LABEL = {"1ST": "1ST", "IST": "1ST", "2ND": "2ND", "3RD": "3RD", "4TH": "4TH",
                  "OT": "OT"}
_QUARTER_NUM = {"1ST": 1, "IST": 1, "2ND": 2, "3RD": 3, "4TH": 4, "OT": "OT"}
_QUARTER_LINE_RE = re.compile(
    r"\b(1ST|IST|2ND|3RD|4TH|OT)(?:\b|(?=\d{1,2}\s*[:;.]\s*\d{2}(?!\d)))"
)
_CLOCK_RE = re.compile(r"(\d{1,2})\s*[:;.]\s*(\d{2})(?!\d)")
_TIME_WORD_RE = re.compile(
    r"\d{1,2}:\d{2}|:\d{2}|^(1ST|2ND|3RD|4TH|OT|HALF|FINAL|KICKOFF)$")


def _frame_size(frame):
    """(width, height) in pixels from the look's own size or (once) the saved PNG.

    (None, None) when neither is available, which turns the positional rules off: without a
    height there is no ticker cutoff, and without both there is no vertical alignment.
    """
    try:
        if frame.size and len(frame.size) >= 2:
            return float(frame.size[0]), float(frame.size[1])
    except (TypeError, ValueError):
        pass
    if frame.png:
        try:
            from PIL import Image
            with Image.open(frame.png) as opened:
                frame.size = [opened.width, opened.height]
                return float(opened.width), float(opened.height)
        except Exception:                    # no image/Pillow: no positional rule
            return None, None
    return None, None


def _centre(box):
    """The (cx, cy) pixel centre of an OCR box."""
    return float(box[0]) + float(box[2]) / 2.0, float(box[1]) + float(box[3]) / 2.0


def _clock_read(quarter, minutes, seconds, source):
    """One clock reading in the shape the pilot reports (plan 2.1's `clock` object)."""
    label = _QUARTER_LABEL[quarter]
    return {"quarter": label,
            "clock": f"{int(minutes)}:{int(seconds):02d}",
            "quarter_num": _QUARTER_NUM[label],
            "seconds": int(minutes) * 60 + int(seconds),
            "source": source}


def extract_time_words(frame, ticker_top=TICKER_TOP):
    """Up to `TIME_WORD_LIMIT` clock/quarter OCR tokens: [{"text", "row", "cx"}, ...].

    Raw evidence for `handback.json`: the tokens matching
    `\\d{1,2}:\\d{2}|:\\d{2}|1ST|2ND|3RD|4TH|OT|HALF|FINAL|KICKOFF`, in OCR order, with `row` and
    `cx` as fractions of the frame (None when the token carries no box or the size is unknown).
    The token is matched case-insensitively (`Kickoff` is the kickoff banner) but reported
    exactly as OCR read it.
    Tokens whose centre is at or below `ticker_top` of the height are the bottom Broadcast
    Ticker — another game — and are dropped. "1ST" only, with the digits OCR missed, is still
    reported: that is how the calling agent knows the scorebug is there and unreadable.
    """
    if frame is None:
        return []
    width, height = _frame_size(frame)
    out = []
    for word in frame.words:
        text = str(word.get("text") or "").strip()
        if not _TIME_WORD_RE.fullmatch(text.upper()):
            continue
        row = cx = None
        box = word.get("box")
        if box:
            px, py = _centre(box)
            if height:
                row = py / height
                if row >= ticker_top:
                    continue
            if width:
                cx = px / width
        out.append({"text": text,
                    "row": None if row is None else round(row, 3),
                    "cx": None if cx is None else round(cx, 3)})
        if len(out) >= TIME_WORD_LIMIT:
            break
    return out


def _line_clocks(frame):
    """Clock candidates read from a whole OCR line ("2 : 12"), each with the line's union box.

    Windows OCR splits the scorebug clock into three words — `2`, `:` and `12` — on real frames
    (six of the 2026-11-13 halftime run's, e.g. `halftime-v043/drive/steps/0001_SUPERSIM_MENU`
    and `0023_GAME_KICKOFF_RECEIVE`), and no single word then matches `_CLOCK_RE`. A whole line
    that reads as one clock is therefore a candidate too (audit M-1281 L4).

    Only a line whose **whole** text is a clock counts, so the separator is always there: digits
    with no separator (`2 13`) stay a miss, and a play-history row (`(2:50`) never matches.
    """
    out = []
    groups = getattr(frame, "_groups", [])
    for index, line in enumerate(frame.lines):
        found = _CLOCK_RE.fullmatch(str(line).strip())
        if not found:
            continue
        group = groups[index] if index < len(groups) else []
        boxes = [w["box"] for w in group if w.get("box")]
        if boxes:
            out.append((found.group(1), found.group(2), _union(boxes)))
    return out


def game_clock(read):
    """`jobs.read_game_clock`'s `{"quarter", "seconds"}` dict from an `extract_clock` read.

    `extract_clock` carries the on-screen word in `quarter` ("1ST") and the number that drives
    the game in `quarter_num`; `jobs.read_game_clock`'s callers compare `quarter` against a
    number (`jobs.py`'s halftime loop: `clock["quarter"] == 2`) and run `int(...)` on it, so the
    two are **not** the same field. This helper is the mapping, in one place, so a caller cannot
    pass the label where the number belongs (audit M-1281 M10). None for anything unreadable.
    """
    if not isinstance(read, dict):
        return None
    quarter, seconds = read.get("quarter_num"), read.get("seconds")
    if quarter is None or seconds is None:
        return None
    try:
        return {"quarter": quarter if quarter == "OT" else int(quarter),
                "seconds": int(seconds)}
    except (TypeError, ValueError):
        return None


def extract_clock(frame, ticker_top=TICKER_TOP):
    """The scorebug's game clock: {"quarter", "clock", "quarter_num", "seconds", "source"} or None.

    `quarter` is the on-screen word ("1ST", "OT"), `quarter_num` the number that drives the
    game (`1`-`4`, or "OT"), `clock` the "M:SS" text and `seconds` the same clock in seconds.
    `source` says which pairing read it: "ocr_pair" for one line ("1st 10:21") or a quarter
    with its clock to its right on the same row (S-1's pause frame: "2nd" then "2:54"), and
    "ocr_vertical" for the stacked `HudFranchiseNative` scorebug, where the clock sits above
    (or below) the quarter word and their centres line up within 0.08 of the frame in each axis
    (plan 2.4). The horizontal path is tried first, so every frame that read before reads the
    same; the vertical path needs the frame size and a clock no higher than a full quarter. In
    that vertical pass a whole line that reads as one clock ("2 : 12", OCR's three-word split)
    is a clock candidate as well as a single word (`_line_clocks`, audit L4).

    The play clock (":40") is never a clock: it has no digits before the separator, and a clock
    is never read without a quarter word beside it. OCR digits are not guessed at, so "O:18" is
    a miss rather than a wrong 0:18 — the caller stops instead. Rows in the bottom
    `ticker_top` band are the Broadcast Ticker and belong to another game (F12).

    This dict is **not** `jobs.read_game_clock`'s return value: that one is `{"quarter": 1-4 or
    "OT", "seconds": s}`, with the number in `quarter`, and every jobs caller relies on it
    (`clock["quarter"] == 2`, `int(clock["quarter"])`). Use `game_clock(read)` for that shape;
    `read["quarter"]` here is the on-screen label and cannot stand in for it (audit M10).
    """
    if frame is None:
        return None
    width, height = _frame_size(frame)
    cutoff = height * ticker_top if height else None

    def in_ticker(box):
        if cutoff is None or not box:
            return False
        return _centre(box)[1] >= cutoff

    for line, row_y in frame.lines_with_rows():
        if cutoff is not None and row_y is not None and row_y >= cutoff:
            continue
        up = str(line).upper()
        quarter = _QUARTER_LINE_RE.search(up)
        if not quarter:
            continue
        clock = _CLOCK_RE.search(up, quarter.end())
        if clock:
            return _clock_read(quarter.group(1), clock.group(1), clock.group(2), "ocr_pair")

    words = [(str(w.get("text") or "").upper().strip(), w.get("box")) for w in frame.words]
    words = [(text, box) for text, box in words if box and not in_ticker(box)]
    quarters = [(text, box) for text, box in words if text in _QUARTER_NUM]
    clocks = [(text, box) for text, box in words if _CLOCK_RE.fullmatch(text)]

    best = None
    for qtext, qbox in quarters:
        qx, qy = _centre(qbox)
        qw, qh = float(qbox[2]), float(qbox[3])
        for ctext, cbox in clocks:
            cx, cy = _centre(cbox)
            gap = float(cbox[0]) - (float(qbox[0]) + qw)
            same_row = abs(cy - qy) <= max(qh, float(cbox[3]))
            if not (same_row and 0 <= gap <= HORIZONTAL_GAP):
                continue
            if best is None or gap < best[0]:
                m, s = _CLOCK_RE.fullmatch(ctext).groups()
                best = (gap, _clock_read(qtext, m, s, "ocr_pair"))
    if best:
        return best[1]

    if width and height:
        limit_x, limit_y = VERTICAL_ALIGN * width, VERTICAL_ALIGN * height
        stacked = None
        # A clock OCR split into its digits and separator ("2", ":", "12") is still a clock when
        # the whole line reads as one (audit L4); its union box stands in for the word box.
        for minutes, seconds, box in _line_clocks(frame):
            if not in_ticker(box):
                clocks.append((f"{int(minutes)}:{int(seconds):02d}", box))
        for qtext, qbox in quarters:
            qx, qy = _centre(qbox)
            for ctext, cbox in clocks:
                m, s = _CLOCK_RE.fullmatch(ctext).groups()
                if int(m) * 60 + int(s) > QUARTER_SECONDS:
                    continue
                cx, cy = _centre(cbox)
                dx, dy = abs(qx - cx), abs(qy - cy)
                if dx <= limit_x and dy <= limit_y:
                    distance = dx * dx + dy * dy
                    if stacked is None or distance < stacked[0]:
                        stacked = (distance, _clock_read(qtext, m, s, "ocr_vertical"))
        if stacked:
            return stacked[1]
    return None
