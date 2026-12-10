"""U3 (PILOT_SPEED_AND_UNKNOWNS_PLAN §2.6): the measured OCR folds and `nearest_screens`.

Offline only: every frame here is synthetic (a word list or a line list), no PC, no database, no
save. The folds are the ones measured in `data/pilot_runs` and named in `MADDEN_FAILURES.md`'s
`manage-rosier-hub` and `tile-not-found` rows:

* `OCR_WORD_ALIASES`, applied by `Frame.__init__` to whole words only — `ROSIERS` is not
  `ROSTERS` — with what OCR actually said kept in `frame.raw_lines`;
* `fold_glyphs`, used by `label_match` on a tile-name pattern (one with a digit and a `-`) and on
  nothing else, so `TUNE-NFI` reads as `TUNE-NF1` and `TUNE-UA` as `TUNE-U4` but a menu label is
  never folded.

`nearest_screens` is a diagnostic only: this file pins its arithmetic and the direction of its
ranking, and asserts that its docstring forbids using it to authorize a key (plan D3).

The R7 guard lives here too: no two clone names the repo records may fold to the same tile name.
"""
import json
from pathlib import Path

import pytest

from tools.madden_pilot import screens
from tools.madden_pilot.screens import (OCR_WORD_ALIASES, Frame, classify, fold_glyphs,
                                        label_match, load_catalog, nearest_screens)

CAT = load_catalog()
ALIASES = sorted(OCR_WORD_ALIASES.items())


# ----------------------------------------------------------------- the word aliases, whole words
@pytest.mark.parametrize("word,reading", ALIASES)
def test_each_alias_folds_its_whole_word(word, reading):
    """The measured misread becomes the real reading, and `raw_lines` still holds the misread."""
    frame = Frame(None, [{"text": word}])
    assert frame.lines == [reading]
    assert frame.has(reading), (word, reading)
    assert frame.raw_lines == [word]
    assert screens.norm(frame.raw_lines[0]) == screens.norm(word)


@pytest.mark.parametrize("word,reading", ALIASES)
def test_each_alias_leaves_a_longer_word_alone(word, reading):
    """Whole words only: `ROSIERS`, `RANCHISED` and friends are not the measured misread."""
    longer = f"{word}S"
    frame = Frame(None, [{"text": longer}])
    assert frame.lines == [longer]
    assert not frame.line_is(reading), (word, longer)
    assert frame.raw_lines == [longer]


def test_the_alias_folds_inside_a_line_but_not_inside_a_word():
    """A line is folded word by word, so the same sentence before and after reads the same."""
    frame = Frame(None, [], ["MANAGE ROSIER", "A ROSIERS SHIRT", "GAMEDAY MANAGE ROSIER"])
    assert frame.lines == ["MANAGE ROSTER", "A ROSIERS SHIRT", "GAMEDAY MANAGE ROSTER"]
    assert frame.raw_lines == ["MANAGE ROSIER", "A ROSIERS SHIRT", "GAMEDAY MANAGE ROSIER"]


def test_the_ocr_words_are_a_copy_so_the_caller_still_has_what_ocr_said():
    """Folding must not rewrite the driver's own list: the step file is written from it."""
    words = [{"text": "MANAGE", "box": [0, 0, 10, 10]}, {"text": "ROSIER", "box": [20, 0, 10, 10]}]
    frame = Frame(None, words)
    assert [w["text"] for w in words] == ["MANAGE", "ROSIER"]
    assert [w["text"] for w in frame.words] == ["MANAGE", "ROSTER"]
    assert frame.words[1]["box"] == [20, 0, 10, 10]


def test_the_space_lost_aliases_are_their_own_reading_not_a_substring_rule():
    """`ADVANCEWEEK`/`COACHCENTRAL` are the forms the classifier already met: folding them gives
    the two-word label, and the words either side of them are untouched."""
    glued = Frame(None, [{"text": "ADVANCEWEEK", "line": 0}, {"text": "PLAY", "line": 0},
                         {"text": "SEASON", "line": 0}, {"text": "GAME", "line": 0}])
    assert glued.has("ADVANCE WEEK") and glued.has("PLAY SEASON GAME")
    assert glued.lines == ["ADVANCE WEEK PLAY SEASON GAME"]
    assert glued.raw_lines == ["ADVANCEWEEK PLAY SEASON GAME"]
    not_an_alias = Frame(None, [{"text": "ADVANCEWEEKS"}])
    assert not_an_alias.lines == ["ADVANCEWEEKS"], "the whole word, not the prefix, was the alias"
    assert not not_an_alias.line_is("ADVANCE WEEK")


# ---------------------------------------------------------------------- the tile-name glyph fold
def test_fold_glyphs_maps_the_measured_pairs():
    assert fold_glyphs("IOSBZ") == "10582"
    assert fold_glyphs("TUNE-NFI") == "TUNE-NF1"
    assert fold_glyphs("TUNE-UA") == "TUNE-U4", "the A/4 pair §4's tile example is written with"
    assert fold_glyphs("L") == "1", "the second half of the I/1 pair (M-4299, winrt's lower-case l)"
    assert fold_glyphs("tune-ua") == "tune-ua", "the fold is upper-case, like every comparison"


def test_a_winrt_tile_read_matches_through_the_l_for_I_fold():
    """M-4299/M-4307 (c): the winrt backend reads a title-case clone's capital I as lower-case `l`.

    `MU_PILOT_OCR=winrt` read `CAREER-TUNE-P6WINDOW`'s highlighted tile as ``TUNE-P6WlNDOW`` on
    the P6-04 route, so `highlighted()` answered None and the load stopped before it pressed
    anything. `norm` upper-cases the reading to `L`; folding `L -> 1` on both sides of the
    tile-name comparison is what makes it match, exactly as the I -> 1 pair already did.
    """
    assert label_match("TUNE-P6WlNDOW", "TUNE-P6WINDOW")
    assert label_match("TUNE-P6WLNDOW", "TUNE-P6WINDOW")      # norm's own upper-case read
    assert label_match("TUNE-P6WINDOW", "TUNE-P6WINDOW")      # and the clean read, unchanged

    real = (Path(__file__).resolve().parents[1] / "data" / "tuning" / "seasons" / "P6WINDOW"
            / "week_01-3" / "steps" / "0009_FRANCHISE_LIST.json")
    if real.is_file():
        doc = json.loads(real.read_text())
        frame = Frame(None, doc["words"], doc["lines"])
        assert frame.has("TUNE-P6WlNDOW"), "the saved frame's own reading"
        assert any(label_match(line, "TUNE-P6WINDOW") for line in frame.lines
                   if "P6W" in line.upper())


def test_a_tile_name_matches_through_the_fold():
    """`MADDEN_FAILURES.md`'s `tile-not-found` row: the two measured tile misreads.

    The fold is applied to the **pattern** only when the pattern carries a digit and a `-`, which
    is the catalog's own tile name; the reading on screen is folded to meet it. Folding is
    symmetric where both sides are text, but `TUNE-NFI` as a *pattern* is not a tile name, so the
    caller always names the tile the save actually has."""
    assert label_match("TUNE-NFI", "TUNE-NF1")
    assert label_match("TUNE-UA", "TUNE-U4")


def test_one_misread_does_not_match_every_tile():
    """`TUNE-UA` is `TUNE-U4`, not `TUNE-P4A`: the fold maps glyphs, it does not fuzz the name."""
    assert not label_match("TUNE-UA", "TUNE-P4A")
    assert not label_match("TUNE-NFI", "TUNE-NFA")
    assert label_match("TUNE-ANYTHING", "TUNE-*"), "a wildcard pattern is the test it always was"


def test_a_label_that_is_not_a_tile_name_is_not_folded():
    """Only a pattern with a digit and a `-` is a tile name; every other label compares as before."""
    assert label_match("MANAGE ROSTER", "MANAGE ROSTER")
    assert not label_match("ROSIER", "ROSTER"), "only the word alias folds that, not this"
    assert not label_match("PROFILE", "PR0FILE"), "no digit-and-dash shape, no fold"
    assert not label_match("MATCHUP-2", "MATCHUP-Z"), "a dash without a digit is not a tile name"


def test_no_catalog_label_stops_matching_itself():
    """R7's first half: folding both sides of a comparison is the identity for every catalog label,
    and no label that is not a tile name takes the new branch at all."""
    for screen, spec in CAT["screens"].items():
        for label in (spec.get("confirm_ok") or []) + list(spec.get("options") or []):
            assert label_match(label, label), (screen, label)


def test_no_two_recorded_clone_names_fold_to_the_same_tile():
    """R7's second half: a fold that merged two saves would load the wrong franchise.

    The list is every clone name this repo records (`CAREER-TUNE-*` in docs, tests and tools) as
    of M-4342's NIT: 163 names, refreshed from the M-4316 list — the six pinned names it dropped
    (TUNE-COACH, TUNE-G4, TUNE-G4SIGN, TUNE-NF2, TUNE-P2, TUNE-P2E) are back and the four
    trailing-dash regex artefacts (TUNE-G4-, TUNE-P2-, TUNE-PTUNE-, TUNE-PRES-R2SN-WEEK8-) are
    gone. The assertion is the property, so adding a name cannot silently collide.
    """
    names = sorted({
        "TUNE-2026", "TUNE-A", "TUNE-AUDIT10", "TUNE-AUDITF7", "TUNE-B", "TUNE-BASE26",
        "TUNE-BOOT26", "TUNE-BOOT26-AUTOSAVE", "TUNE-BOOTA", "TUNE-BOOTA-AUTOSAVE",
        "TUNE-BUF26", "TUNE-BUF26-AUTOSAVE", "TUNE-BUF27", "TUNE-BUF28", "TUNE-BUFFACE",
        "TUNE-BUFV1", "TUNE-CALIB", "TUNE-CAPBIG", "TUNE-CAPBIG-AUTOSAVE", "TUNE-CAPTINY",
        "TUNE-CHECK", "TUNE-CHECK-AUTOSAVE", "TUNE-CHK", "TUNE-CHK1", "TUNE-CHKA", "TUNE-CHKB",
        "TUNE-CHKB-AUTOSAVE", "TUNE-CHKC", "TUNE-CLI-AGAIN", "TUNE-CLI-OUT", "TUNE-COACH",
        "TUNE-COACH-AFTER-HC", "TUNE-COACH-BEFORE", "TUNE-COPY", "TUNE-CROP", "TUNE-DEMO",
        "TUNE-DSB", "TUNE-DSBT", "TUNE-DSBV", "TUNE-DSBX", "TUNE-DSXA", "TUNE-FC05",
        "TUNE-FC05-AUTOSAVE", "TUNE-FC06", "TUNE-FM22", "TUNE-FMBL", "TUNE-G4", "TUNE-G4-FAW1",
        "TUNE-G4-START", "TUNE-G4-UDFA", "TUNE-G4SIGN", "TUNE-G4SIGN-UDFA", "TUNE-H2A", "TUNE-H2B",
        "TUNE-HALF", "TUNE-HALF-AUTOSAVE", "TUNE-MBAS", "TUNE-MBAS-AUTOSAVE", "TUNE-MUSE",
        "TUNE-MUSE-B", "TUNE-NEW", "TUNE-NF", "TUNE-NF1", "TUNE-NF2", "TUNE-NFA", "TUNE-NFB",
        "TUNE-NOPE", "TUNE-OLD", "TUNE-OTHER", "TUNE-OTHER-AUTOSAVE", "TUNE-P2", "TUNE-P2-ACC",
        "TUNE-P2-ACC-AUTOSAVE", "TUNE-P2-BUF", "TUNE-P2-BUF-AUTOSAVE", "TUNE-P2-BUF2",
        "TUNE-P2-CAP", "TUNE-P2-FULL", "TUNE-P2-P5", "TUNE-P2-P5SHD", "TUNE-P2-PLAY",
        "TUNE-P2-SRC", "TUNE-P2A", "TUNE-P2B", "TUNE-P2B-CAPP", "TUNE-P2B-PRUNE",
        "TUNE-P2B-PRUNE-AUTOSAVE", "TUNE-P2C", "TUNE-P2E", "TUNE-P2F", "TUNE-P2G", "TUNE-P2H",
        "TUNE-P4", "TUNE-P4A", "TUNE-P4A-AUTOSAVE", "TUNE-P4TUNE", "TUNE-P5-02", "TUNE-P502",
        "TUNE-P5LOOP", "TUNE-P5LOOP3", "TUNE-P5LOOP4", "TUNE-P5LOOPD", "TUNE-P5LOOPD-AUTOSAVE",
        "TUNE-P5LOOPD-CHAIN", "TUNE-P5LOOPD-COPY", "TUNE-P5LOOPD-LOWEF", "TUNE-P5LOOPD-NITT1",
        "TUNE-P5LOOPD-RETRY", "TUNE-P5LOOPD-W18", "TUNE-P5SH2", "TUNE-P5SH3",
        "TUNE-P5SH3-AUTOSAVE", "TUNE-P5SHAD", "TUNE-P5_02", "TUNE-P6WINDOW", "TUNE-PARK",
        "TUNE-PARK2", "TUNE-PG", "TUNE-PORT1", "TUNE-PRES-R2CL", "TUNE-PRES-R2CL-AUTOSAVE",
        "TUNE-PRES-R2ID", "TUNE-PRES-R2ID-AUTOSAVE", "TUNE-PRES-R2SN",
        "TUNE-PRES-R2SN-AUTOSAVE", "TUNE-PRES-R3CF",
        "TUNE-PRES-R3CF-AUTOSAVE", "TUNE-PRESENTATI-AUTOSAVE", "TUNE-PRESENTATION-G0",
        "TUNE-PROTORUNC", "TUNE-PSHD", "TUNE-PTUNE", "TUNE-PTUNE-FACE-AUTOSAVE",
        "TUNE-PTUNE-FACES", "TUNE-RBPR", "TUNE-RBPT", "TUNE-RBPT-AUTOSAVE", "TUNE-RETIRE",
        "TUNE-RETSPIKE", "TUNE-RETSPIKE2", "TUNE-SB22", "TUNE-SB22-C", "TUNE-SB22N",
        "TUNE-SB22NB", "TUNE-SB22R", "TUNE-SB22R2", "TUNE-SPIKE", "TUNE-SPIKEB", "TUNE-SPIKEB2",
        "TUNE-SPIKEC", "TUNE-T", "TUNE-TEST", "TUNE-TEST-AUTOSAVE", "TUNE-TFLP", "TUNE-TURN",
        "TUNE-TURN-AUTOSAVE", "TUNE-UNIT", "TUNE-V043", "TUNE-WEEK1", "TUNE-X",
        "TUNE-X-AUTOSAVE", "TUNE-X-FACES", "TUNE-Y",
    })
    folded = {}
    for name in names:
        key = fold_glyphs(name)
        assert key not in folded, (name, folded.get(key))
        folded[key] = name


# ------------------------------------------------------------------------- nearest_screens (§2.6)
def _catalog(*screens_):
    return {"screens": {name: spec for name, spec in screens_}}


def test_nearest_screens_ranks_the_screen_whose_evidence_is_almost_all_there():
    """One missing word leaves the true screen on top: 3 of 4 required, against a rival's 1 of 3."""
    catalog = _catalog(
        ("TRUE_SCREEN", {"all": ["ALPHA", "BRAVO", "CHARLIE"], "any": ["DELTA", "ECHO"]}),
        ("RIVAL", {"all": ["ALPHA", "ZULU"], "any": ["YANKEE"]}),
    )
    frame = Frame(None, [{"text": "ALPHA"}, {"text": "BRAVO"}, {"text": "DELTA"}])
    ranked = nearest_screens(frame, catalog)
    assert [entry["screen"] for entry in ranked] == ["TRUE_SCREEN", "RIVAL"]
    top = ranked[0]
    assert top["score"] == pytest.approx(3 / 4)
    assert top["missing"] == ["CHARLIE"]
    assert set(top["matched"]) == {"ALPHA", "BRAVO", "DELTA"}
    assert ranked[1]["score"] == pytest.approx(1 / 3)


def test_nearest_screens_scores_a_none_hit_zero():
    """A `none` word is evidence against the screen, whatever else the frame carries."""
    catalog = _catalog(
        ("BLOCKED", {"all": ["ALPHA"], "none": ["BRAVO"]}),
        ("OPEN", {"all": ["ALPHA"]}),
    )
    frame = Frame(None, [{"text": "ALPHA"}, {"text": "BRAVO"}])
    ranked = nearest_screens(frame, catalog)
    scores = {entry["screen"]: entry["score"] for entry in ranked}
    assert scores == {"OPEN": 1.0, "BLOCKED": 0.0}


def test_nearest_screens_honours_top_and_scores_an_any_group_once():
    """`top` bounds the list; an `any` group contributes one to both sides of the score."""
    catalog = _catalog(
        ("ONE", {"all": ["ALPHA"], "any": ["DELTA", "ECHO"]}),
        ("TWO", {"all": ["ALPHA", "BRAVO"]}),
    )
    frame = Frame(None, [{"text": "ALPHA"}, {"text": "ECHO"}])
    only = nearest_screens(frame, catalog, top=1)
    assert [entry["screen"] for entry in only] == ["ONE"]
    assert only[0]["score"] == pytest.approx(2 / 2)
    assert nearest_screens(frame, catalog, top=None)[1]["score"] == pytest.approx(1 / 2)


def test_nearest_screens_is_a_diagnostic_and_may_not_authorize_a_key():
    """Plan D3: the list goes in a stop's `info`; nothing about a press may read it."""
    doc = nearest_screens.__doc__ or ""
    assert "may use it to authorize a key" in " ".join(doc.split())
    for key in ("screen", "score", "matched", "missing"):
        assert key in doc, key


def test_a_saved_frame_still_classifies_as_before_the_fold():
    """The fold is narrow enough that the whole catalog still reads a plain frame the same way."""
    frame = Frame(None, [{"text": "GAMEDAY"}, {"text": "MANAGE ROSTER"}, {"text": "ADVANCE WEEK"},
                         {"text": "2026. WEEK 10"}, {"text": "BACK"}])
    assert frame.has("ADVANCE WEEK") and frame.has("MANAGE ROSTER")
    assert classify(frame, CAT) in ("HUB_GAMEDAY", "HUB_WEEKLY")
