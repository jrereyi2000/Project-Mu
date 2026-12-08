"""Stacked scorebug clock OCR and the overlay-safe SUPERSIM_MENU (PILOT_STEP_ADVANCE_PLAN 2.4/4.2).

Offline only. Every fixture is a synthetic `screens.Frame` carrying the OCR words and boxes the
2026-11-13 halftime run (`data/pilot_runs/2026-11-13_halftime-v043/`) recorded, copied here so
the tests never read `data/` at run time:

* `REAL_0004_WORDS`/`REAL_0004_LINES` — `drive/steps/0004_UNKNOWN.json` verbatim: the
  `MU CHANNEL STARTUP PROBE` overlay over SUPERSIM_MENU, whose stacked scorebug read "10:48"
  above "1ST".
* `STACKED_WORDS` — the same HudFranchiseNative geometry with the plan's "7:42" above "1ST".
* `HORIZONTAL_WORDS` — S-1's pause frame ("2nd" and "2:54" on one row, beside the down marker),
  the pairing the reader already had.
* `KICKOFF_WORDS` — `watch-game2/steps/0019_GAME_KICKOFF_RECEIVE.json`'s scorebug: none.

`extract_clock` returns a dict (`quarter`, `clock`, `quarter_num`, `seconds`, `source`) and
`extract_time_words` the raw non-ticker tokens; both ignore the bottom Broadcast Ticker.
"""
import unittest

from tools.madden_pilot import screens
from tools.madden_pilot.screens import (UNKNOWN, Frame, classify, extract_clock,
                                        extract_time_words, load_catalog)

CATALOG = load_catalog()
SIZE = [1920, 1080]                 # the halftime run's captures


def frame(words=None, lines=None, size=SIZE):
    return Frame(None, words, lines, size)


def texts(words):
    return [w["text"] for w in words]


# ---------------------------------------------------------------- fixtures (real OCR payloads)
# drive/steps/0004_UNKNOWN.json, 2026-11-13 halftime-v043: the probe overlay over the super-sim
# menu. Top-left rows are obscured ("JUMP TO"); the scorebug and the lower panel read intact.
REAL_0004_WORDS = [
    {"text": 'WEEK', "box": [19, 1055, 56, 10], "line": 0},
    {"text": '10', "box": [81, 1055, 23, 10], "line": 0},
    {"text": 'CUSTOM', "box": [106, 96, 85, 24], "line": 1},
    {"text": 'PLAY', "box": [197, 96, 50, 24], "line": 1},
    {"text": 'OPTIONS', "box": [252, 96, 91, 24], "line": 1},
    {"text": 'JUMP', "box": [106, 211, 54, 24], "line": 2},
    {"text": 'TO', "box": [166, 211, 25, 24], "line": 2},
    {"text": 'CalendarYear', "box": [199, 239, 192, 26], "line": 3},
    {"text": 'CalendarMonth', "box": [185, 276, 218, 26], "line": 4},
    {"text": 'channel', "box": [289, 314, 112, 26], "line": 5},
    {"text": 'CBS', "box": [185, 354, 53, 24], "line": 6},
    {"text": 'layout', "box": [251, 352, 89, 34], "line": 6},
    {"text": 'flag', "box": [351, 352, 54, 34], "line": 6},
    {"text": 'InitialTimeOfOay', "box": [177, 390, 236, 34], "line": 7},
    {"text": 'HUO', "box": [268, 430, 53, 24], "line": 8},
    {"text": '(7-1)', "box": [343, 1050, 40, 18], "line": 9},
    {"text": 'VIEW', "box": [570, 95, 47, 20], "line": 10},
    {"text": 'HISTORY', "box": [701, 95, 74, 20], "line": 10},
    {"text": 'HANNE-LSTARTUP+ROBE', "box": [538, 122, 350, 24], "line": 11},
    {"text": 'YARDS.', "box": [1002, 176, 73, 24], "line": 12},
    {"text": '2026', "box": [732, 241, 70, 24], "line": 13},
    {"text": 'ILLEGAL', "box": [567, 267, 75, 24], "line": 14},
    {"text": 'YARD', "box": [793, 267, 52, 24], "line": 14},
    {"text": 'PENALTY', "box": [851, 267, 87, 24], "line": 14},
    {"text": 'AGAINST', "box": [942, 267, 89, 24], "line": 14},
    {"text": 'THE', "box": [1037, 267, 37, 24], "line": 14},
    {"text": 'OFFENSE.', "box": [1079, 267, 95, 24], "line": 14},
    {"text": '(11:00', "box": [568, 304, 44, 25], "line": 15},
    {"text": 'QI)', "box": [617, 304, 23, 27], "line": 15},
    {"text": 'KICKOFF', "box": [654, 306, 63, 21], "line": 15},
    {"text": 'ON', "box": [721, 306, 20, 21], "line": 15},
    {"text": 'CN35', "box": [746, 306, 52, 34], "line": 15},
    {"text": '13.0', "box": [740, 392, 52, 24], "line": 16},
    {"text": 'ScoreHud', "box": [625, 428, 137, 26], "line": 17},
    {"text": 'Standard', "box": [781, 428, 128, 26], "line": 17},
    {"text": 'BUFFALO', "box": [435, 1052, 115, 14], "line": 18},
    {"text": '(4-s)', "box": [850, 1050, 44, 18], "line": 19},
    {"text": '10:48', "box": [898, 918, 125, 29], "line": 20},
    {"text": '1ST', "box": [932, 958, 53, 23], "line": 21},
    {"text": 'NEW', "box": [944, 1052, 57, 14], "line": 22},
    {"text": 'VORK', "box": [1005, 1052, 69, 14], "line": 22},
    {"text": 'Sun', "box": [1309, 1052, 33, 15], "line": 23},
    {"text": '1:00', "box": [1348, 1052, 36, 15], "line": 23},
    {"text": 'PM', "box": [1391, 1052, 27, 15], "line": 23},
    {"text": 'EST', "box": [1425, 1052, 35, 15], "line": 23},
]

REAL_0004_LINES = [
    'WEEK 10',
    'CUSTOM PLAY OPTIONS',
    'JUMP TO',
    'CalendarYear',
    'CalendarMonth',
    'channel',
    'CBS layout flag',
    'InitialTimeOfOay',
    'HUO',
    '(7-1)',
    'VIEW HISTORY',
    'HANNE-LSTARTUP+ROBE',
    'YARDS.',
    '2026',
    'ILLEGAL YARD PENALTY AGAINST THE OFFENSE.',
    '(11:00 QI) KICKOFF ON CN35',
    '13.0',
    'ScoreHud Standard',
    'BUFFALO',
    '(4-s)',
    '10:48',
    '1ST',
    'NEW VORK',
    'Sun 1:00 PM EST',
]

# The stacked HudFranchiseNative scorebug of the plan (2.4): the clock above the quarter word,
# on the scorebug geometry the run's 0004/0012 frames measured, plus the play clock beside it
# and another game's clock in the Broadcast Ticker at the bottom.
STACKED_WORDS = [
    {"text": "WEEK", "box": [19, 1055, 56, 10], "line": 0},
    {"text": "10", "box": [81, 1055, 23, 10], "line": 0},
    {"text": ":40", "box": [1100, 918, 40, 25], "line": 1},
    {"text": "7:42", "box": [898, 918, 125, 29], "line": 2},
    {"text": "1ST", "box": [932, 958, 53, 23], "line": 3},
    {"text": "1ST", "box": [40, 1052, 40, 16], "line": 4},        # the ticker, another game
    {"text": "14:53", "box": [90, 1052, 50, 16], "line": 4},
]

# The dropped-digits variant (plan 4.2): Windows OCR lost "7:42" and read only "1ST".
DROPPED_WORDS = [
    {"text": "WEEK", "box": [19, 1055, 56, 10], "line": 0},
    {"text": "10", "box": [81, 1055, 23, 10], "line": 0},
    {"text": "1ST", "box": [932, 958, 53, 23], "line": 1},
    {"text": "1ST", "box": [40, 1052, 40, 16], "line": 2},
    {"text": "14:53", "box": [90, 1052, 50, 16], "line": 2},
]

TICKER_WORDS = [
    {"text": "1ST", "box": [40, 1052, 40, 16], "line": 0},
    {"text": "14:53", "box": [90, 1052, 50, 16], "line": 0},
]

# S-1's pause frame (run/steps/0048_UNKNOWN.json): "2nd" and "2:54" on one row, and the down
# marker "1st & 35" beside them, which must never pair.
HORIZONTAL_WORDS = [
    {"text": "2nd", "box": [821, 288, 78, 22], "line": 13},
    {"text": "2:54", "box": [922, 288, 89, 22], "line": 17},
    {"text": "1st", "box": [1162, 288, 57, 22], "line": 23},
    {"text": "35", "box": [1269, 288, 50, 22], "line": 23},
]

# watch-game2/steps/0019_GAME_KICKOFF_RECEIVE.json: kickoff cards and "Kickoff" with no scorebug
# clock at all — the frame watch-game2 aborted on. "8:15" is the bottom ticker (another game).
KICKOFF_WORDS = [
    {"text": "KICK", "box": [140, 822, 35, 21], "line": 18},
    {"text": "Kickoff", "box": [1504, 414, 101, 20], "line": 21},
    {"text": "KICKRETURNNORMAL", "box": [745, 822, 169, 21], "line": 32},
    {"text": "Thurs", "box": [1325, 1052, 38, 15], "line": 25},
    {"text": "8:15", "box": [1367, 1052, 33, 15], "line": 25},
]


class StackedClockTest(unittest.TestCase):
    """Plan 2.4/4.2: the vertical scorebug reads, the dropped-digit frame still reports "1ST"."""

    def test_the_stacked_clock_pairs_the_word_above_the_quarter(self):
        read = extract_clock(frame(STACKED_WORDS))
        self.assertEqual(read, {"quarter": "1ST", "clock": "7:42", "quarter_num": 1,
                                "seconds": 462, "source": "ocr_vertical"})

    def test_the_stacked_clock_also_pairs_when_it_sits_below_the_quarter(self):
        below = frame([{"text": "1ST", "box": [932, 918, 53, 23], "line": 0},
                       {"text": "7:42", "box": [898, 958, 125, 29], "line": 1}])
        read = extract_clock(below)
        self.assertEqual((read["quarter"], read["seconds"], read["source"]),
                         ("1ST", 462, "ocr_vertical"))

    def test_the_read_keeps_read_game_clock_s_four_values(self):
        # jobs.read_game_clock delegates to this and unpacks (quarter, clock, q_num, seconds).
        read = extract_clock(frame(STACKED_WORDS))
        self.assertEqual((read["quarter"], read["clock"], read["quarter_num"], read["seconds"]),
                         ("1ST", "7:42", 1, 462))

    def test_the_halftime_run_s_real_stacked_scorebug_reads(self):
        # drive/steps/0004_UNKNOWN.json: "10:48" above "1ST" on the real boxes.
        read = extract_clock(frame(REAL_0004_WORDS, REAL_0004_LINES))
        self.assertEqual(read, {"quarter": "1ST", "clock": "10:48", "quarter_num": 1,
                                "seconds": 648, "source": "ocr_vertical"})

    def test_dropped_digits_leave_the_quarter_as_a_time_word(self):
        dropped = frame(DROPPED_WORDS)
        self.assertIsNone(extract_clock(dropped))
        self.assertEqual(texts(extract_time_words(dropped)), ["1ST"])

    def test_the_raw_time_words_carry_the_scorebug_evidence(self):
        words = extract_time_words(frame(STACKED_WORDS))
        self.assertEqual(texts(words), [":40", "7:42", "1ST"])
        for word in words:
            self.assertLess(word["row"], 0.965)          # none of them is the bottom ticker
        stacked = [w for w in words if w["text"] in ("7:42", "1ST")]
        for word in stacked:
            self.assertLess(abs(word["cx"] - 0.5), 0.08)
        # the play clock is never a game clock, however it is reported beside one.
        self.assertIsNone(extract_clock(frame([{"text": ":40", "box": [1100, 918, 40, 25]},
                                               {"text": "2ND", "box": [932, 958, 53, 23]}])))

    def test_a_clock_off_the_quarter_s_column_is_not_stacked(self):
        # 0.08 * 1920 = 153.6 px: 596 px to the left is not the same scorebug column.
        far = frame([{"text": "7:42", "box": [300, 918, 125, 29], "line": 0},
                     {"text": "1ST", "box": [932, 958, 53, 23], "line": 1}])
        self.assertIsNone(extract_clock(far))

    def test_a_clock_higher_than_a_quarter_is_not_stacked(self):
        too_long = frame([{"text": "20:00", "box": [898, 918, 125, 29], "line": 0},
                          {"text": "1ST", "box": [932, 958, 53, 23], "line": 1}])
        self.assertIsNone(extract_clock(too_long))

    def test_at_most_twelve_time_words_are_reported(self):
        many = [{"text": "1:11", "box": [900, 100 + 20 * i, 60, 16], "line": i}
                for i in range(15)]
        self.assertEqual(len(extract_time_words(frame(many))), 12)

    def test_a_clockless_kickoff_frame_reports_nothing(self):
        kickoff = frame(KICKOFF_WORDS)
        self.assertIsNone(extract_clock(kickoff))
        # the ticker's "8:15" is another game; the kickoff banner is still reported as evidence.
        self.assertEqual(texts(extract_time_words(kickoff)), ["Kickoff"])


class TickerTest(unittest.TestCase):
    """F12: the bottom Broadcast Ticker is another game's clock and is never read."""

    def test_ticker_times_at_the_cutoff_are_rejected(self):
        ticker = frame(TICKER_WORDS)
        self.assertEqual(extract_time_words(ticker), [])
        self.assertIsNone(extract_clock(ticker))

    def test_a_stacked_read_ignores_the_ticker_below_it(self):
        # the real 0004 frame carries "Sun 1:00 PM EST" in the ticker; it must not appear.
        self.assertNotIn("1:00", texts(extract_time_words(frame(REAL_0004_WORDS,
                                                               REAL_0004_LINES))))
        self.assertNotIn("14:53", texts(extract_time_words(frame(STACKED_WORDS))))

    def test_a_genuine_low_scorebug_is_still_above_the_cutoff(self):
        # live_field_0049 placed the real scorebug at centre y 1033 of 1080 (0.956).
        words = [{"text": "10:56", "box": [1000, 1018, 80, 30], "line": 0},
                 {"text": "1ST", "box": [1090, 1018, 40, 30], "line": 0}]
        read = extract_clock(frame(words))
        self.assertIsNotNone(read)
        self.assertEqual(read["seconds"], 656)


class HorizontalClockTest(unittest.TestCase):
    """The pairing the reader already had (one line, or quarter left / clock right) still works."""

    def test_one_line_still_reads(self):
        read = extract_clock(frame(lines=["1st 10:21"]))
        self.assertEqual(read, {"quarter": "1ST", "clock": "10:21", "quarter_num": 1,
                                "seconds": 621, "source": "ocr_pair"})
        self.assertEqual(extract_clock(frame(lines=["4TH 15:00"]))["seconds"], 900)

    def test_a_quarter_and_its_clock_on_two_lines_of_one_row_pair(self):
        read = extract_clock(frame(HORIZONTAL_WORDS))
        self.assertEqual(read, {"quarter": "2ND", "clock": "2:54", "quarter_num": 2,
                                "seconds": 174, "source": "ocr_pair"})

    def test_a_partial_read_is_a_miss_not_a_wrong_clock(self):
        self.assertIsNone(extract_clock(frame(lines=["2ND 0:1"])))
        self.assertIsNone(extract_clock(frame(lines=[":40", "2ND"])))
        self.assertIsNone(extract_clock(None))

    def test_glued_quarter_and_clock_reads_on_one_line(self):
        """LOW-2: cpu_ocr glues quarter and clock (e.g. '1st10:57')."""
        read = extract_clock(frame(lines=["1st10:57"]))
        self.assertEqual(read, {"quarter": "1ST", "clock": "10:57", "quarter_num": 1,
                                "seconds": 657, "source": "ocr_pair"})
        self.assertEqual(extract_clock(frame(lines=["OT4:00"]))["seconds"], 240)
        self.assertIsNone(extract_clock(frame(lines=["1st35"])))


# ---------------------------------------------------------------- SUPERSIM_MENU under an overlay
# The plan's survey of drive/steps/0004..0018 (section 0.3 / 2.4): the probe overlay sat over the
# top-left rows and the lower Supersim panel read intact. These are the surveyed lines.
OVERLAY_LINES = [
    "WEEK 10",
    "CUSTOM PLAY OPTIONS",
    "JUMP TO NEWeeKType",
    "JUMP FOMatch",
    "CalendarYear",
    "CalendarMonth",
    "channel",
    "CBS layout flag",
    "InitialTimeOfDay",
    "HUD",
    "SPEED: FAST",
    "CANCEL SIM",
    "CHANGE SPEED",
    "SIM SETTINGS",
    "VIEW HISTORY",
    "QUIT",
]

# The same screen as it reads today, blocked out of the top-left rows entirely.
OCCLUDED_LINES = [
    "CUSTOM PLAY OPTIONS",
    "JUMP TO",
    "SELECT SPEED: FAST",
    "VIEW HISTORY",
    "BACK",
]

# drive/steps/0040_SUPERSIM_JUMP_FORWARD.json (2026-11-12 watch-game dry run), verbatim.
JUMP_FORWARD_LINES = ["CHANGE OF POSSESSION", "NEXT QUARTER", "END OF GAME", "2ND 15:00", ":40"]

# SUPERSIM_JUMP_FORWARD as the plan names its rows, so the `none` guard is tested both ways.
JUMP_FORWARD_PLAN_LINES = ["JUMP TO NEXT QUARTER", "JUMP TO END OF QUARTER",
                           "JUMP TO CHANGE OF POSSESSION", "SELECT", "BACK"]

# The play-call screen during supersim playback: the hint bar reads as one glued line, and it
# must never be named the super-sim menu (it would send a menu key into a live play call).
SIM_PLAYBACK_LINES = ["Themes", "CurrentTheme", "MU CHANNEL STARTUP PROBE",
                      "JUMPTONEXTPLAY SPEED: FAST OPTIONS", "10:24", "2ND&2", "RUN", "PASS"]


class SuperSimMenuTest(unittest.TestCase):
    """Plan 2.4/4.2: the menu classifies under the probe overlay, and never collides."""

    def test_the_halftime_run_frame_classifies_as_the_supersim_menu(self):
        # the exact lines of drive/steps/0004_UNKNOWN.json, which the run recorded as UNKNOWN.
        self.assertEqual(classify(frame(REAL_0004_WORDS, REAL_0004_LINES), CATALOG),
                         "SUPERSIM_MENU")

    def test_the_probe_overlay_frame_classifies_as_the_supersim_menu(self):
        self.assertEqual(classify(frame(lines=OVERLAY_LINES), CATALOG), "SUPERSIM_MENU")

    def test_the_occluded_menu_without_its_jump_rows_classifies(self):
        self.assertEqual(classify(frame(lines=OCCLUDED_LINES), CATALOG), "SUPERSIM_MENU")

    def test_the_jump_forward_modal_still_classifies_as_itself(self):
        self.assertEqual(classify(frame(lines=JUMP_FORWARD_LINES), CATALOG),
                         "SUPERSIM_JUMP_FORWARD")
        self.assertEqual(classify(frame(lines=JUMP_FORWARD_PLAN_LINES), CATALOG),
                         "SUPERSIM_JUMP_FORWARD")

    def test_the_sim_playback_overlay_is_the_live_sim_view(self):
        """Deliberately SIM_LIVE, not UNKNOWN (M-1284 H1): 6db47ce4 catalogued the animating sim
        view, and every in-game route now names it. The point this test still pins is that it is
        never the static menu or the jump list."""
        got = classify(frame(lines=SIM_PLAYBACK_LINES), CATALOG)
        self.assertNotIn(got, ("SUPERSIM_MENU", "SUPERSIM_JUMP_FORWARD"))
        self.assertEqual(got, "SIM_LIVE")

    def test_a_probe_overlay_line_is_never_a_penalty(self):
        """`CBS layout flag` used to match PENALTY's bare FLAG word (M-1284 H1/M-1273 F1)."""
        self.assertEqual(classify(frame(lines=["MU CHANNEL STARTUP PROBE", "CBS layout flag",
                                               "THEME_PRESEASON"]), CATALOG), UNKNOWN)

    def test_a_real_flag_banner_and_an_accept_prompt_are_penalties(self):
        self.assertEqual(classify(frame(lines=["FLAG"]), CATALOG), "PENALTY")
        self.assertEqual(classify(frame(lines=["ACCEPT", "DECLINE"]), CATALOG), "PENALTY")


class SpacedClockTest(unittest.TestCase):
    """Audit M-1281 L4: OCR split the clock into `2`, `:` and `12` on six real frames."""

    # data/pilot_runs/2026-11-13_halftime-v043/drive/steps/0001_SUPERSIM_MENU.json, verbatim
    # (the scorebug words and lines; the play history above it is left out).
    SPACED_WORDS = [
        {"text": "1ST", "box": [655, 488, 26, 21], "line": 16},
        {"text": "4TH", "box": [655, 579, 30, 21], "line": 18},
        {"text": "12", "box": [705, 579, 16, 21], "line": 18},
        {"text": "3", "box": [773, 917, 54, 69], "line": 24},
        {"text": "2", "box": [908, 918, 26, 29], "line": 27},
        {"text": ":", "box": [941, 921, 10, 23], "line": 27},
        {"text": "12", "box": [957, 918, 55, 29], "line": 27},
        {"text": "2ND", "box": [927, 958, 63, 23], "line": 28},
        {"text": "4:05", "box": [1348, 1052, 39, 15], "line": 30},
    ]
    SPACED_LINES = ["1ST ON", "4TH & 12 ON CAR 28", "3", "2 : 12", "2ND",
                    "Sun 4:05 PM EST"]

    # 0023_GAME_KICKOFF_RECEIVE.json: the receiving kickoff's scorebug, same split.
    RECEIVE_WORDS = [
        {"text": "10", "box": [898, 918, 52, 29], "line": 16},
        {"text": ":", "box": [956, 921, 9, 23], "line": 16},
        {"text": "59", "box": [971, 918, 50, 29], "line": 16},
        {"text": "1ST", "box": [932, 958, 53, 23], "line": 19},
        {"text": "1:00", "box": [1348, 1052, 36, 15], "line": 22},
    ]

    def test_the_spaced_scorebug_reads_its_clock(self):
        read = extract_clock(frame(self.SPACED_WORDS, self.SPACED_LINES))
        self.assertEqual(read, {"quarter": "2ND", "clock": "2:12", "quarter_num": 2,
                                "seconds": 132, "source": "ocr_vertical"})

    def test_the_receiving_kickoff_frame_reads_its_clock(self):
        read = extract_clock(frame(self.RECEIVE_WORDS, ["10 : 59", "1ST", "Sun 1:00 PM EST"]))
        self.assertEqual((read["quarter"], read["seconds"], read["source"]),
                         ("1ST", 659, "ocr_vertical"))

    def test_digits_with_no_separator_are_never_joined(self):
        words = [{"text": "2", "box": [908, 918, 26, 29], "line": 0},
                 {"text": "13", "box": [957, 918, 55, 29], "line": 0},
                 {"text": "2ND", "box": [927, 958, 63, 23], "line": 1}]
        self.assertIsNone(extract_clock(frame(words, ["2 13", "2ND"])))

    def test_a_play_clock_split_the_same_way_is_still_not_a_clock(self):
        words = [{"text": ":", "box": [941, 921, 10, 23], "line": 0},
                 {"text": "40", "box": [957, 918, 55, 29], "line": 0},
                 {"text": "2ND", "box": [927, 958, 63, 23], "line": 1}]
        self.assertIsNone(extract_clock(frame(words, [": 40", "2ND"])))


class GameClockHelperTest(unittest.TestCase):
    """Audit M-1281 M10: `read_game_clock`'s dict is not `extract_clock`'s, and the helper is."""

    def test_the_helper_is_read_game_clock_s_shape(self):
        from tools.madden_pilot import jobs
        for words, lines in ((STACKED_WORDS, None), (HORIZONTAL_WORDS, None),
                             (REAL_0004_WORDS, REAL_0004_LINES)):
            with self.subTest(words=words[0]["text"]):
                here = frame(words, lines)
                read = extract_clock(here)
                self.assertEqual(screens.game_clock(read), jobs.read_game_clock(here))
                self.assertEqual(set(screens.game_clock(read)), {"quarter", "seconds"})

    def test_the_quarter_is_the_number_not_the_label(self):
        read = extract_clock(frame(STACKED_WORDS))
        self.assertEqual(read["quarter"], "1ST")
        self.assertEqual(screens.game_clock(read), {"quarter": 1, "seconds": 462})

    def test_overtime_and_a_miss(self):
        read = extract_clock(frame(lines=["OT 4:00"]))
        self.assertEqual(screens.game_clock(read), {"quarter": "OT", "seconds": 240})
        self.assertIsNone(screens.game_clock(None))
        self.assertIsNone(screens.game_clock({"quarter": "1ST", "seconds": None}))


if __name__ == "__main__":
    unittest.main()
