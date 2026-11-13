"""Unit tests for the records engine (engines/records_engine.py) and the record book seed. No database required.

Run: python3 -m unittest tests.test_records_engine
"""
import collections
import importlib.util
import os
import re
import unittest
from unittest import mock

from engines import records_engine as R

CATS = {
    "season_rec_tds": {"label": "Receiving TDs in a season", "scope": "SEASON", "subject": "PLAYER", "better": "HIGH"},
    "season_team_wins": {"label": "Wins in a season", "scope": "SEASON", "subject": "TEAM", "better": "HIGH"},
    "season_team_points": {"label": "Points scored in a season", "scope": "SEASON", "subject": "TEAM", "better": "HIGH"},
    "season_team_fewest_points_allowed": {"label": "Fewest points allowed", "scope": "SEASON", "subject": "TEAM", "better": "LOW"},
    "game_receptions": {"label": "Receptions in a game", "scope": "GAME", "subject": "PLAYER", "better": "HIGH"},
    "season_sacks": {"label": "Sacks in a season", "scope": "SEASON", "subject": "PLAYER", "better": "HIGH"},
    "season_fg_long": {"label": "Longest field goal in a season", "scope": "SEASON", "subject": "PLAYER", "better": "HIGH"},
}


def book(book_rows=(), book_categories=("season_rec_tds",)):
    franchise = collections.defaultdict(list)
    franchise[(11, "season_rec_tds")] = [(16.0, "Muhsin Muhammad", 2004)]
    franchise[(1, "season_rec_tds")] = [(23.0, "Randy Moss", 2007)]
    franchise[(11, "season_team_wins")] = [(15.0, "2015 Carolina Panthers", 2015)]
    franchise[(1, "season_team_wins")] = [(16.0, "2007 New England Patriots", 2007)]
    franchise[(11, "season_team_points")] = [(500.0, "2015 Carolina Panthers", 2015)]
    franchise[(1, "season_team_points")] = [(589.0, "2007 New England Patriots", 2007)]
    franchise[(11, "season_team_fewest_points_allowed")] = [(218.0, "1996 Carolina Panthers", 1996)]
    franchise[(1, "season_team_fewest_points_allowed")] = [(225.0, "2019 New England Patriots", 2019)]
    franchise[(11, "season_sacks")] = [(18.0, "Arvell Reese", 2031)]
    entries = {
        "season_rec_tds": [(23.0, "Randy Moss", 2007), (22.0, "Jerry Rice", 1987)] + [(18.0, f"P{i}", 2000 + i) for i in range(3)]
                          + [(17.0, f"Q{i}", 1990 + i) for i in range(10)],
        "game_receptions": [(21.0, "Brandon Marshall", 2009), (20.0, "Terrell Owens", 2000)] + [(16.0, f"R{i}", 2010 + i) for i in range(9)],
    }
    return {"categories": CATS, "franchise": franchise, "entries": entries,
            "teams": {11: {"abbr": "CAR", "name": "Carolina Panthers"}, 1: {"abbr": "NE", "name": "New England Patriots"}},
            "book_rows": list(book_rows), "book_entries": [], "book_categories": set(book_categories)}


def run(players=(), teams=None, games=(), book_rows=(), defense=()):
    with mock.patch.object(R, "load_book", return_value=book(book_rows)), \
            mock.patch.object(R, "season_player_values", return_value=list(players)), \
            mock.patch.object(R, "season_defense_values", return_value=list(defense)), \
            mock.patch.object(R, "team_seasons", return_value=teams or {}), \
            mock.patch.object(R, "game_player_values", return_value=list(games)):
        return R.evaluate(None, 2035)


def find(result, **kw):
    return [e for e in result["events"] if all(e.get(k) == v for k, v in kw.items())]


def apply_result(*events, book=(), book_entries=()):
    """A `evaluate` result shaped for `apply`: the events to store and the season's BOOK rows to protect."""
    return {"season": 2035, "events": [dict(e) for e in events],
            "book_keys": {"franchise": [(b["team_id"], b["category"], str(b["holder"] or "").casefold(), b["value"])
                                        for b in book],
                          "entries": [(b["team_id"], b["category"], str(b["holder"] or "").casefold(), b["value"])
                                      for b in book_entries]}}


class RecordingCursor:
    """A cursor that records its statements and reports one row stored per insert (or none, `store=False`)."""

    def __init__(self, store=True):
        self.store, self.statements, self.rowcount = store, [], 0

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        self.rowcount = 1 if self.store and sql.lstrip().upper().startswith("INSERT") else 0


class ScriptedCursor:
    """A cursor that answers a SELECT by the first script key found in its text, else no rows."""

    def __init__(self, script):
        self.script, self._rows, self.queries = script, [], []

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        self._rows = []
        for key, rows in self.script.items():
            if key in sql:
                self._rows = list(rows)
                return

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None


class EvaluateTests(unittest.TestCase):
    def test_season_records_franchise_and_nfl(self):
        r = run(players=[("season_rec_tds", 11, 7, "Trey'Mane Davis", 27.0), ("season_rec_tds", 11, 8, "Isaiah Carson", 18.0)])
        fr = find(r, type="franchise_record")
        self.assertEqual([(e["holder"], e["result"]) for e in fr], [("Trey'Mane Davis", "broke")])   # only the season's best
        self.assertEqual(fr[0]["old_holders"], ["Muhsin Muhammad (2004)"])
        davis = find(r, type="top10", holder="Trey'Mane Davis")[0]
        self.assertEqual((davis["rank"], davis["result"]), (1, "broke"))
        carson = find(r, type="top10", holder="Isaiah Carson")[0]
        self.assertEqual((carson["rank"], carson["result"]), (4, "ranks"))             # behind Davis, Moss and Rice

    def test_ties_and_outside_the_top_10(self):
        r = run(players=[("season_rec_tds", 11, 7, "A", 16.0)])
        self.assertEqual(find(r, type="franchise_record")[0]["result"], "tied")
        self.assertFalse(find(r, type="top10"))                                        # 16 is 16th: not top 10

    def test_team_records_and_full_season_rule(self):
        teams = {11: {"games": 16, "wins": 16, "losses": 0, "ties": 0, "pf": 654, "pa": 216}}
        r = run(teams=teams)
        nfl = {e["category"]: e["result"] for e in find(r, type="nfl_record")}
        self.assertEqual(nfl, {"season_team_wins": "tied", "season_team_points": "broke"})
        self.assertFalse(r["complete"])
        self.assertFalse(find(r, category="season_team_fewest_points_allowed"))       # needs all 17 games
        teams[11]["games"] = 17
        r = run(teams=teams)
        self.assertTrue(r["complete"])
        self.assertEqual(find(r, type="franchise_record", category="season_team_fewest_points_allowed")[0]["result"], "broke")
        self.assertEqual(find(r, type="nfl_record", category="season_team_wins")[0]["holder"], "2035 Carolina Panthers")

    def test_single_games_rank_on_the_all_time_list(self):
        r = run(games=[("game_receptions", 11, 8, "Isaiah Carson", 16.0, 900, 14)])
        e = find(r, type="top10")[0]
        self.assertEqual((e["rank"], e["week"], e["game_id"]), (3, 14, 900))
        self.assertIn("3rd all time", R.format_report(r))

    def test_report(self):
        r = run(players=[("season_rec_tds", 11, 7, "Trey'Mane Davis", 27.0)],
                teams={11: {"games": 16, "wins": 16, "losses": 0, "ties": 0, "pf": 654, "pa": 216}})
        text = R.format_report(r)
        self.assertIn("regular season not finished", text)
        self.assertIn("Receiving TDs in a season: Trey'Mane Davis (Carolina Panthers), 27: broke Randy Moss (2007) (23)", text)
        self.assertIn("Wins in a season: Carolina Panthers (16-0), 16: tied 2007 New England Patriots (16)", text)

    def test_defense_and_kicking_seasons(self):
        r = run(defense=[("season_sacks", 11, 50, "Edge Rusher", 19.5), ("season_sacks", 11, 51, "Other End", 12.0),
                         ("season_fg_long", 11, 60, "Kicker", 61.0), ("season_tackles", 11, 52, "Mike", 150.0)])
        fr = find(r, type="franchise_record")
        self.assertEqual([(e["holder"], e["value"], e["result"]) for e in fr], [("Edge Rusher", 19.5, "broke")])
        self.assertEqual(fr[0]["old_holders"], ["Arvell Reese (2031)"])
        self.assertFalse(find(r, holder="Kicker"))                  # no history for longest FG yet: nothing to break
        self.assertFalse(find(r, holder="Mike"))                    # category not in record_categories yet: skipped

    def test_unlisted_defenders_have_no_value(self):
        cur = mock.MagicMock()
        cur.fetchall.return_value = [(11, 50, "EDGE RUSHER", 14.5, None, 40, 0, None, None),   # sacks, no INTs listed
                                     (11, 60, "Kicker", None, None, None, None, 30, 58)]
        vals = R.season_defense_values(cur, 2035)
        self.assertIn("season_stat_lines", cur.execute.call_args[0][0])
        self.assertEqual(sorted((c, h, v) for c, _, _, h, v in vals),
                         [("season_fg_long", "Kicker", 58.0), ("season_fgm", "Kicker", 30.0),
                          ("season_sacks", "Edge Rusher", 14.5), ("season_tackles", "Edge Rusher", 40.0)])

    def test_helpers(self):
        self.assertEqual(R.tidy_name("OMAR COOPER JR."), "Omar Cooper Jr.")
        self.assertEqual(R.ordinal(22), "22nd")


class RecordedLineOwnsTheRecordTests(unittest.TestCase):
    """D2 (JR, 2026-11-12): the recorded season line always owns the record, on every engine surface.

    BOOK 2035 says George Crawford threw 67 passing TDs; the recorded 2035 season line says 71. A 2036 69
    is therefore a rank, not a record — in `evaluate`'s top 10 and in `find_records_broken_in_week`'s
    threshold alike."""

    BOOK_67 = [("season_pass_tds", 67.0, "George Crawford", 2035, 11, "BOOK")]

    def cursor(self, entries=None, cumulative=()):
        return ScriptedCursor({
            "SELECT DISTINCT season FROM franchise_records": [(2035,)],
            "SELECT DISTINCT category FROM franchise_records": [],
            "FROM league_record_entries": self.BOOK_67 if entries is None else entries,
            "FROM franchise_records WHERE season": [],
            "FROM record_categories": [("season_pass_tds", "Passing TDs in a season", "SEASON", "PLAYER", "HIGH",
                                        "FULL", "REGULAR")],
            "FROM teams": [(11, "CAR", "Carolina", "Panthers")],
            "SUM(CASE WHEN g.week < %s": list(cumulative),
        })

    def patches(self, current=69.0):
        def season_values(_cur, season, include_zero=False):
            if season == 2035:
                return [("season_pass_tds", 11, 7, "George Crawford", 71.0)]
            return [("season_pass_tds", 11, 7, "George Crawford", current)] if season == 2036 else []
        return mock.patch.object(R, "season_player_values", side_effect=season_values), \
            mock.patch.object(R, "season_defense_values", return_value=[])

    def test_load_book_reads_a_book_row_through_the_recorded_line(self):
        values, defense = self.patches()
        with values, defense:
            book = R.load_book(self.cursor(), 2036)
        self.assertEqual(book["entries"]["season_pass_tds"], [(71.0, "George Crawford", 2035)])
        self.assertEqual([(c["book_value"], c["recorded_value"]) for c in book["corrections"]], [(67.0, 71.0)])

    def test_a_correction_appears_once_when_both_tables_hold_the_same_book_row(self):
        """M-0965 N2: the same BOOK mark is read from franchise_records and league_record_entries, so the
        report listed every correction twice. One mark, one correction."""
        cur = ScriptedCursor({
            "SELECT DISTINCT season FROM franchise_records": [(2035,)],
            "SELECT DISTINCT category FROM franchise_records": [],
            "FROM franchise_records WHERE season": [(11, "season_pass_tds", 67.0, "George Crawford", 2035, "BOOK")],
            "FROM league_record_entries": [("season_pass_tds", 67.0, "George Crawford", 2035, 11, "BOOK")],
            "FROM record_categories": [("season_pass_tds", "Passing TDs in a season", "SEASON", "PLAYER", "HIGH",
                                        "FULL", "REGULAR")],
            "FROM teams": [(11, "CAR", "Carolina", "Panthers")],
        })
        values, defense = self.patches()
        with values, defense:
            book = R.load_book(cur, 2036)
        self.assertEqual(len(book["corrections"]), 1)
        self.assertEqual((book["corrections"][0]["book_value"], book["corrections"][0]["recorded_value"]),
                         (67.0, 71.0))
        # the franchise and league pools still carry the recorded value, so the dedupe is report-only
        self.assertEqual(book["franchise"][(11, "season_pass_tds")], [(71.0, "George Crawford", 2035)])
        self.assertEqual(book["entries"]["season_pass_tds"], [(71.0, "George Crawford", 2035)])

    def test_a_mark_below_the_recorded_line_ranks_instead_of_breaking_it(self):
        values, defense = self.patches()
        with values, defense, mock.patch.object(R, "team_seasons", return_value={}), \
                mock.patch.object(R, "game_player_values", return_value=[]):
            result = R.evaluate(self.cursor(), 2036)
        [top] = [e for e in result["events"] if e["type"] == "top10"]
        self.assertEqual((top["result"], top["nfl_record"], top["rank"]), ("ranks", 71, 2))
        self.assertEqual(top["nfl_record_holders"], ["George Crawford (2035)"])
        self.assertEqual(len(result["book_corrections"]), 1)
        self.assertIn("recorded 71", R.format_report(result))

    def test_a_recorded_line_that_matches_the_new_mark_keeps_it_tied(self):
        """The Davis 2035 case: BOOK 27, recorded 29, a 2036 29 is a tie."""
        cur = ScriptedCursor({
            "SELECT DISTINCT season FROM franchise_records": [(2035,)],
            "SELECT DISTINCT category FROM franchise_records": [],
            "FROM league_record_entries": [("season_rec_tds", 27.0, "Trey'Mane Davis", 2035, 11, "BOOK")],
            "FROM franchise_records WHERE season": [],
            "FROM record_categories": [("season_rec_tds", "Receiving TDs in a season", "SEASON", "PLAYER",
                                        "HIGH", "FULL", "REGULAR")],
            "FROM teams": [(11, "CAR", "Carolina", "Panthers")],
        })
        davis = lambda _cur, season, include_zero=False: [("season_rec_tds", 11, 7, "Trey'Mane Davis", 29.0)]
        with mock.patch.object(R, "season_player_values", side_effect=davis), \
                mock.patch.object(R, "season_defense_values", return_value=[]), \
                mock.patch.object(R, "team_seasons", return_value={}), \
                mock.patch.object(R, "game_player_values", return_value=[]):
            result = R.evaluate(cur, 2036)
        [top] = [e for e in result["events"] if e["type"] == "top10"]
        self.assertEqual((top["result"], top["nfl_record"]), ("tied", 29))

    def test_find_records_broken_in_week_uses_the_recorded_threshold(self):
        """Week 5: Crawford goes from 60 to 69. Against the BOOK 67 that is a broken record; against the
        recorded 71 it is not, so the slate expansion and press facts cannot call it one."""
        values, defense = self.patches()
        cur = self.cursor(cumulative=[(7, "George Crawford", 11, 60.0, 69.0)])
        with values, defense:
            self.assertEqual(R.find_records_broken_in_week(cur, 2036, 5), [])


class ZeroValuedEvidenceTests(unittest.TestCase):
    """F7 (M-1040): a known recorded 0 is evidence and owns the mark; an absent line or a NULL column is unknown and
    keeps the seeded BOOK value. The event readers keep their candidate-only semantics, so a zero never becomes a
    record event."""

    def cursor(self, table, rows):
        """A cursor that answers the SELECT over `table` with `rows` and reports none for anything else."""
        class TableCursor:
            def __init__(self):
                self.queries = []

            def execute(self, sql, params=None):
                self.queries.append((sql, params))
                self._rows = rows if table in sql else []

            def fetchall(self):
                return list(self._rows)
        return TableCursor()

    def test_a_listed_season_zero_is_evidence_and_a_null_column_is_not(self):
        # (team, player, name, pass_yards, pass_tds, rush_yards, rush_tds, receptions, rec_yards, rec_tds, scrimmage_tds)
        row = (11, 7, "Zero Back", 0, None, 0, 0, 0, 0, 0, 0)
        values = R.season_player_values(self.cursor("FROM season_stats", [row]), 2035, include_zero=True)
        self.assertEqual(sorted(cat for cat, *_ in values),
                         sorted(["season_pass_yards", "season_rush_yards", "season_rush_tds", "season_receptions",
                                 "season_rec_yards", "season_rec_tds", "season_scrimmage_tds"]))
        self.assertEqual({value for *_, value in values}, {0.0})
        self.assertEqual(R.season_player_values(self.cursor("FROM season_stats", [row]), 2035), [])  # candidates only

    def test_a_listed_game_zero_is_evidence_and_a_null_column_is_not(self):
        # (team, player, name, game_id, week, pass_yards, pass_tds, rush_yards, rec_yards, receptions, scrimmage_tds,
        #  rush_tds, rec_tds)
        row = (11, 7, "Zero Back", 900, 4, 0, None, 0, 0, 0, 0, 0, 0)
        values = R.game_player_values(self.cursor("FROM player_stats", [row]), 2035, include_zero=True)
        self.assertEqual(sorted(cat for cat, *_ in values),
                         sorted(set(R.GAME_PLAYER_CATEGORIES) - {"game_pass_tds"}))
        self.assertEqual({v[4] for v in values}, {0.0})
        self.assertTrue(all((v[5], v[6]) == (900, 4) for v in values))          # the game travels with the line
        self.assertEqual(R.game_player_values(self.cursor("FROM player_stats", [row]), 2035), [])

    def test_a_combined_total_is_known_only_when_every_part_is(self):
        """Scrimmage TDs: evidence uses a plain sum (NULL when a part is unknown); the event reader keeps COALESCE."""
        row = (11, 7, "Zero Back", 900, 4, 0, 0, 0, 0, 0, 0, 0, 0)
        evidence = self.cursor("FROM player_stats", [row])
        R.game_player_values(evidence, 2035, include_zero=True)
        self.assertIn("ps.rush_tds + ps.rec_tds", evidence.queries[0][0])
        events = self.cursor("FROM player_stats", [row])
        R.game_player_values(events, 2035)
        self.assertIn("COALESCE(ps.rush_tds, 0) + COALESCE(ps.rec_tds, 0)", events.queries[0][0])
        season = self.cursor("FROM season_stats", [(11, 7, "Zero Back", 0, 0, 0, 0, 0, 0, 0, 0)])
        R.season_player_values(season, 2035, include_zero=True)
        self.assertIn("rush_tds + rec_tds", season.queries[0][0])

    def test_a_listed_defense_or_kicking_zero_is_evidence_but_an_unlisted_category_is_not(self):
        # (team, player, name, def_sacks, def_ints, def_tackles, def_tds, kick_fgm, kick_fg_long)
        row = (11, 50, "Edge", 0, None, 40, 0, None, None)
        values = {cat: value for cat, _t, _p, _h, value
                  in R.season_defense_values(self.cursor("FROM season_stat_lines", [row]), 2035, include_zero=True)}
        self.assertEqual(values, {"season_sacks": 0.0, "season_tackles": 40.0, "season_def_tds": 0.0})
        self.assertEqual([cat for cat, *_ in R.season_defense_values(
            self.cursor("FROM season_stat_lines", [row]), 2035)], ["season_tackles"])

    def test_the_evidence_loader_keeps_a_zero_and_the_best_game_still_wins(self):
        no_seasons = lambda _cur, _season, include_zero=False: []
        with mock.patch.object(R, "season_player_values", no_seasons), \
                mock.patch.object(R, "season_defense_values", no_seasons), \
                mock.patch.object(R, "game_player_values",
                                  lambda _cur, _season, include_zero=False:
                                  [("game_rush_tds", 11, 7, "Zero Back", 0.0, 900, 1),
                                   ("game_rush_tds", 11, 7, "Zero Back", 0.0, 901, 2)]):
            lines = R.recorded_season_lines(None, {2035})
        self.assertEqual(lines[("game_rush_tds", 2035)], [(7, "Zero Back", 0.0)])
        self.assertEqual(lines[("rookie_game_rush_tds", 2035)], [(7, "Zero Back", 0.0)])
        self.assertEqual(R.reconcile_mark_value("rookie_game_rush_tds", 3, "Zero Back", 2035, lines),
                         (0.0, {"book_value": 3.0, "recorded_value": 0.0, "same_name_players": 1}))
        with mock.patch.object(R, "season_player_values", no_seasons), \
                mock.patch.object(R, "season_defense_values", no_seasons), \
                mock.patch.object(R, "game_player_values",
                                  lambda _cur, _season, include_zero=False:
                                  [("game_rush_tds", 11, 7, "Zero Back", 0.0, 900, 1),
                                   ("game_rush_tds", 11, 7, "Zero Back", 1.0, 901, 2)]):
            lines = R.recorded_season_lines(None, {2035})
        self.assertEqual(R.reconcile_mark_value("game_rush_tds", 3, "Zero Back", 2035, lines)[0], 1.0)
        with mock.patch.object(R, "season_player_values", no_seasons), \
                mock.patch.object(R, "season_defense_values", no_seasons), \
                mock.patch.object(R, "game_player_values", lambda _cur, _season, include_zero=False: []):
            lines = R.recorded_season_lines(None, {2035})
        self.assertEqual(R.reconcile_mark_value("game_rush_tds", 3, "Zero Back", 2035, lines), (3, None))


class RecordBookTests(unittest.TestCase):
    DAVIS = {"team_id": 11, "category": "season_rec_tds", "value": 27.0, "holder": "Trey'Mane Davis"}

    def test_book_confirms_the_stats(self):
        r = run(players=[("season_rec_tds", 11, 7, "Trey'Mane Davis", 27.0)], book_rows=[self.DAVIS])
        self.assertTrue(find(r, type="franchise_record")[0]["in_book"])
        self.assertEqual((r["book_only"], r["stats_only"]), ([], []))
        self.assertIn("entries and the stats agree", R.format_report(r))

    def test_disagreements(self):
        r = run(players=[("season_rec_tds", 11, 7, "Trey'Mane Davis", 15.0)], book_rows=[self.DAVIS])   # stats fall short
        self.assertEqual([b["holder"] for b in r["book_only"]], ["Trey'Mane Davis"])
        other = {"team_id": 1, "category": "season_team_wins", "value": 16.0, "holder": "x"}
        r = run(players=[("season_rec_tds", 11, 7, "A", 20.0)],
                teams={11: {"games": 17, "wins": 16, "losses": 1, "ties": 0, "pf": 400, "pa": 300}}, book_rows=[other])
        self.assertEqual([e["holder"] for e in r["stats_only"]], ["A"])          # the book tracks receiving TDs, not team wins
        self.assertIn("In the stats, not in the record book", R.format_report(r))

    def test_apply_never_writes_over_a_book_row(self):
        """M-0965 F3(a)/N1, JR's Q2: the book already carries this holder's mark for the season, so `apply` adds
        nothing and the reconcile on read owns the value. It must not UPDATE the sealed BOOK value either."""
        cur = RecordingCursor()
        stored = R.apply(cur, 2035, apply_result(dict(self.DAVIS, type="franchise_record", player_id=None, value=27),
                                                book=[self.DAVIS]))
        self.assertEqual((stored["franchise_rows"], stored["top10_rows"]), (0, 0))
        inserts = [sql for sql, _ in cur.statements if sql.lstrip().upper().startswith("INSERT")]
        self.assertEqual(inserts, [])
        self.assertFalse([sql for sql, _ in cur.statements if "SET value" in sql and "DO UPDATE" in sql])
        # the season's own LEAGUE rows are still cleared first, so a re-run replaces itself
        self.assertTrue(any("DELETE FROM franchise_records WHERE source = 'LEAGUE'" in sql for sql, _ in cur.statements))

    def test_apply_writes_a_league_row_for_a_different_holder_of_the_same_season(self):
        """The BOOK row blocks only that holder: another player's record in the same season is still stored, and
        the franchise upsert may only ever update a LEAGUE row."""
        other = dict(self.DAVIS, holder="Muhsin Muhammad", value=18.0)
        cur = RecordingCursor()
        stored = R.apply(cur, 2035, apply_result(dict(self.DAVIS, type="franchise_record", player_id=None, value=27), book=[other]))
        self.assertEqual(stored, {"franchise_rows": 1, "top10_rows": 0})
        franchise_insert = [sql for sql, params in cur.statements
                            if "INSERT INTO franchise_records" in sql][0]
        self.assertIn("WHERE franchise_records.source = 'LEAGUE'", franchise_insert)

    def test_apply_counts_rows_actually_stored_not_attempts(self):
        """M-0965 F3(a): the counts came back 22/7 while 18/5 rows existed, because `ON CONFLICT DO NOTHING` dropped
        rows that were still counted. The counts are the cursors' rowcounts."""
        event = {"type": "top10", "category": "season_pass_tds", "holder": "George Crawford", "team_id": 11,
                 "player_id": 7, "value": 71}
        cur = RecordingCursor(store=False)
        stored = R.apply(cur, 2035, apply_result(event))
        self.assertEqual(stored["top10_rows"], 0)                # attempted, refused by the unique index
        self.assertTrue(any("INSERT INTO league_record_entries" in sql for sql, _ in cur.statements))

    @unittest.skipUnless(R.psycopg is not None and importlib.util.find_spec("redis"), "needs psycopg and redis (db.db_handler)")
    @mock.patch("engines.records_engine.psycopg.connect")
    @mock.patch("db.db_handler.DatabaseHandler")
    def test_records_engine_class_calculate(self, mock_db_cls, mock_connect):
        mock_db = mock.MagicMock()
        mock_db.get_current_league_state.return_value = (2035, 18)
        mock_db.db_conn_info = "mock_conn_info"
        mock_db_cls.return_value = mock_db

        mock_conn = mock.MagicMock()
        mock_cur = mock.MagicMock()
        mock_connect.return_value.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur

        with mock.patch.object(R, "evaluate", return_value={"season": 2035, "events": [{"type": "franchise_record"}]}) as mock_eval, \
             mock.patch.object(R, "apply", return_value={"franchise_rows": 1, "top10_rows": 0}) as mock_apply:
            engine = R.RecordsEngine()
            result = engine.calculate(season=2035)

            mock_eval.assert_called_once_with(mock_cur, 2035)
            mock_apply.assert_called_once()
            self.assertEqual(result["stored"]["franchise_rows"], 1)
            mock_conn.commit.assert_called_once()


class SeedTests(unittest.TestCase):
    PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "db", "migrations", "2026_10_26_nfl_records.sql")

    def test_every_team_has_every_season_record(self):
        with open(self.PATH) as f:
            sql = f.read()
        rows = re.findall(r"^\s+\('([A-Z]{2,3})', '(season_[a-z_]+)', ", sql, re.M)
        by_team = collections.defaultdict(set)
        for abbr, cat in rows:
            by_team[abbr].add(cat)
        self.assertEqual(len(by_team), 32)
        self.assertTrue(all(len(c) == 11 for c in by_team.values()), {t: len(c) for t, c in by_team.items()})

    def test_league_lists_cover_every_player_category(self):
        with open(self.PATH) as f:
            sql = f.read()
        cats = set(re.findall(r"^\s+\('((?:season|game)_[a-z_]+)', \d+, '", sql, re.M))
        self.assertEqual(len(cats), 14)



class DefenseKickingSeedTests(unittest.TestCase):
    PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "db", "migrations",
                        "2026_11_15_defense_kicking_history.sql")

    def test_every_team_has_sack_interception_and_field_goal_records(self):
        with open(self.PATH) as f:
            sql = f.read()
        rows = re.findall(r"^\s+\('([A-Z]{2,3})', '(season_[a-z_]+)', ", sql, re.M)
        by_cat = collections.defaultdict(set)
        for abbr, cat in rows:
            by_cat[cat].add(abbr)
        for cat in ("season_sacks", "season_def_interceptions", "season_fgm"):
            self.assertEqual(len(by_cat[cat]), 32, cat)
        self.assertIn("UPDATE record_categories SET coverage = 'FULL'", sql)


import pytest
import psycopg
from db.db_handler import DatabaseHandler


@pytest.mark.integration
class FindRecordsBrokenInWeekTests(unittest.TestCase):
    def test_find_records_broken_in_week(self):
        with psycopg.connect(DatabaseHandler().db_conn_info) as conn:
            with conn.cursor() as cur:
                # Week 1: No all-time records broken in week 1
                w1 = R.find_records_broken_in_week(cur, 2035, 1)
                self.assertEqual(len(w1), 0)

                # Week 6: Crawford ties single-game 7 pass TDs
                w6 = R.find_records_broken_in_week(cur, 2035, 6)
                self.assertTrue(any(e["holder"] == "George Crawford" and e["category"] == "game_pass_tds" and e["result"] == "tied" for e in w6))

                # Week 14: Crawford breaks single-season pass TDs (56)
                w14 = R.find_records_broken_in_week(cur, 2035, 14)
                self.assertTrue(any(e["holder"] == "George Crawford" and e["category"] == "season_pass_tds" and e["result"] == "broke" for e in w14))

                # Week 15: Davis ties single-season rec TDs (23)
                w15 = R.find_records_broken_in_week(cur, 2035, 15)
                self.assertTrue(any(e["holder"] == "Trey'Mane Davis" and e["category"] == "season_rec_tds" and e["result"] == "tied" for e in w15))

                # Week 16: Davis breaks single-season rec TDs (25)
                w16 = R.find_records_broken_in_week(cur, 2035, 16)
                self.assertTrue(any(e["holder"] == "Trey'Mane Davis" and e["category"] == "season_rec_tds" and e["result"] == "broke" for e in w16))

                # Week 17: Panthers break team points (654) and tie wins (16)
                w17 = R.find_records_broken_in_week(cur, 2035, 17)
                self.assertTrue(any("Panthers" in e["holder"] and e["category"] == "season_team_points" and e["result"] == "broke" for e in w17))
                self.assertTrue(any("Panthers" in e["holder"] and e["category"] == "season_team_wins" and e["result"] == "tied" for e in w17))

                # Week 18: Crawford breaks pass yards (5,497) and Panthers break wins (17)
                w18 = R.find_records_broken_in_week(cur, 2035, 18)
                self.assertTrue(any(e["holder"] == "George Crawford" and e["category"] == "season_pass_yards" and e["result"] == "broke" for e in w18))
                self.assertTrue(any("Panthers" in e["holder"] and e["category"] == "season_team_wins" and e["result"] == "broke" for e in w18))


@pytest.mark.integration
class PostseasonRecordsTests(unittest.TestCase):
    def test_postseason_categories_and_top10(self):
        with psycopg.connect(DatabaseHandler().db_conn_info) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM record_categories WHERE season_type = 'POSTSEASON'")
                count = cur.fetchone()[0]
                self.assertGreaterEqual(count, 39)

                # Check single-game, run, Super Bowl, and career categories in league_top10
                cur.execute("""
                    SELECT category, holder, value
                    FROM league_top10
                    WHERE category = 'postseason_game_pass_yards' AND rank = 1
                """)
                top_pass = cur.fetchone()
                self.assertIsNotNone(top_pass)
                self.assertEqual(top_pass[1], "Tom Brady")
                self.assertEqual(float(top_pass[2]), 505.0)

                cur.execute("""
                    SELECT category, holder, value
                    FROM league_top10
                    WHERE category = 'postseason_run_pass_yards' AND rank = 1
                """)
                top_run = cur.fetchone()
                self.assertIsNotNone(top_run)
                self.assertEqual(top_run[1], "Eli Manning")
                self.assertEqual(float(top_run[2]), 1219.0)

                cur.execute("""
                    SELECT category, holder, value
                    FROM league_top10
                    WHERE category = 'super_bowl_pass_tds' AND rank = 1
                """)
                top_sb_tds = cur.fetchone()
                self.assertIsNotNone(top_sb_tds)
                self.assertEqual(top_sb_tds[1], "Steve Young")
                self.assertEqual(float(top_sb_tds[2]), 6.0)

                cur.execute("""
                    SELECT category, holder, value
                    FROM league_top10
                    WHERE category = 'career_postseason_pass_yards' AND rank = 1
                """)
                top_career = cur.fetchone()
                self.assertIsNotNone(top_career)
                self.assertEqual(top_career[1], "Tom Brady")
                self.assertEqual(float(top_career[2]), 13049.0)

                cur.execute("""
                    SELECT category, holder, value
                    FROM league_records
                    WHERE category = 'career_postseason_rec_yards'
                """)
                top_rec = cur.fetchone()
                self.assertIsNotNone(top_rec)
                self.assertEqual(top_rec[1], "Jerry Rice")
                self.assertEqual(float(top_rec[2]), 2245.0)


@pytest.mark.integration
class ApplyOnABookSeasonTest(unittest.TestCase):
    """JR's Q2 on real Postgres (M-0965 F3a/N1): `--apply` on a book season writes no record-book row and its counts
    are the rows actually stored. Needs a `madden_2036`-style copy with BOOK rows for a played season; skipped when
    the database has none. Everything runs in one transaction and is rolled back."""

    BOOK_SNAPSHOT = ("id, team_id, category, value, holder, player_id, season, source")

    def test_two_applies_leave_every_book_row_byte_identical(self):
        with psycopg.connect(DatabaseHandler().db_conn_info) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT max(season) FROM franchise_records WHERE source = 'BOOK';")
                season = cur.fetchone()[0]
                if season is None:
                    self.skipTest("no BOOK rows on this database")
                before = self.snapshot(cur, season)
                self.assertTrue(before)
                stored = []
                for _ in range(2):
                    stored.append(R.apply(cur, season, R.evaluate(cur, season)))
                after = self.snapshot(cur, season)
                self.assertEqual(after, before)                      # no BOOK value, holder, id or source moved
                for run in stored:
                    self.assertEqual(run["franchise_rows"], self.league_rows(cur, "franchise_records", season)["n"])
                    self.assertEqual(run["top10_rows"], self.league_rows(cur, "league_record_entries", season)["n"])
                # a LEAGUE row never sits beside a BOOK row for the same team, category, holder and season
                cur.execute("""SELECT count(*) FROM franchise_records l JOIN franchise_records b
                                 ON b.team_id = l.team_id AND b.category = l.category AND b.holder = l.holder
                                AND b.season = l.season
                               WHERE l.source = 'LEAGUE' AND b.source = 'BOOK' AND l.season = %s;""", (season,))
                self.assertEqual(cur.fetchone()[0], 0)
                conn.rollback()

    def snapshot(self, cur, season):
        cur.execute(f"SELECT {self.BOOK_SNAPSHOT} FROM franchise_records WHERE source = 'BOOK' AND season = %s "
                    f"ORDER BY id;", (season,))
        franchise = cur.fetchall()
        cur.execute("SELECT id, category, value, holder, team_id, player_id, season, source "
                    "FROM league_record_entries WHERE source = 'BOOK' AND season = %s ORDER BY id;", (season,))
        return franchise, cur.fetchall()

    def league_rows(self, cur, table, season):
        cur.execute(f"SELECT count(*) FROM {table} WHERE source = 'LEAGUE' AND season = %s;", (season,))
        return {"n": cur.fetchone()[0]}


@pytest.mark.integration
class ZeroValuedEvidenceOnRealPostgresTests(unittest.TestCase):
    """F7 (M-1040) on real Postgres, in one transaction that is rolled back.

    A controlled fixture: a holder with a BOOK mark of 3, seventeen completed regular-season games and one game line
    each. Seventeen listed 0s are evidence and reconcile the mark to 0; a single 1 makes the best game 1; no line or
    a NULL counter leaves the book at 3. Season, rookie-season, defense and kicking follow the same rule, and the
    #records page (`history_api.fetch_marks`) shows the reconciled zero."""

    SEASON = 2099
    HOLDER = "Zz Zero Evidence"
    GAME_CATEGORY = "rookie_game_rush_tds"

    def test_a_recorded_zero_owns_the_mark_and_an_unknown_line_does_not(self):
        from server import history_api as H
        with psycopg.connect(DatabaseHandler().db_conn_info) as conn:
            cur = conn.cursor()
            try:
                cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2;")
                team_id, other_id = [r[0] for r in cur.fetchall()]
                player_id = self.player(cur, self.HOLDER)
                self.game_lines(cur, player_id, team_id, other_id)
                self.book_row(cur, player_id, team_id)

                lines = R.recorded_season_lines(cur, {self.SEASON})
                self.assertEqual(R.reconcile_mark_value(self.GAME_CATEGORY, 3, self.HOLDER, self.SEASON, lines),
                                 (0.0, {"book_value": 3.0, "recorded_value": 0.0, "same_name_players": 1}))

                # The page ranks the same zero, next to the book's 3.
                cur.execute("SELECT id, abbreviation FROM teams;")
                abbrs = dict(cur.fetchall())
                entries, _franchise, _current, _holders = H.fetch_marks(
                    cur, abbrs, {"season": self.SEASON, "week": 1, "in_progress": False})
                [mark] = [m for m in entries[self.GAME_CATEGORY] if m["season"] == self.SEASON]
                self.assertEqual((mark["value"], mark["book_value"]), (0, 3))
                self.assertEqual(mark["recorded_conflict"],
                                 {"book_value": 3, "recorded_value": 0,
                                  "source": "season_stats / season_stat_lines"})

                # One game with a rushing TD is the best game; the season's seventeen zeros are not summed.
                cur.execute("UPDATE player_stats SET rush_tds = 1 WHERE player_id = %s AND game_id = ("
                            "SELECT min(game_id) FROM player_stats WHERE player_id = %s);", (player_id, player_id))
                lines = R.recorded_season_lines(cur, {self.SEASON})
                self.assertEqual(R.reconcile_mark_value(self.GAME_CATEGORY, 3, self.HOLDER, self.SEASON, lines)[0],
                                 1.0)

                # A NULL counter is not listed: unknown, so the book keeps its value.
                cur.execute("UPDATE player_stats SET rush_tds = NULL WHERE player_id = %s;", (player_id,))
                lines = R.recorded_season_lines(cur, {self.SEASON})
                self.assertEqual(R.reconcile_mark_value(self.GAME_CATEGORY, 3, self.HOLDER, self.SEASON, lines),
                                 (3, None))

                # No game line at all is just as unknown.
                cur.execute("DELETE FROM player_stats WHERE player_id = %s;", (player_id,))
                lines = R.recorded_season_lines(cur, {self.SEASON})
                self.assertEqual(R.reconcile_mark_value(self.GAME_CATEGORY, 3, self.HOLDER, self.SEASON, lines),
                                 (3, None))

                # Season and rookie-season: a listed 0 owns both keys; a NULL column is unknown.
                cur.execute("INSERT INTO season_stats (season, player_name, player_id, team_id, position, rush_tds) "
                            "VALUES (%s, %s, %s, %s, 'HB', 0);", (self.SEASON, "Z. Evidence", player_id, team_id))
                lines = R.recorded_season_lines(cur, {self.SEASON})
                for cat in ("season_rush_tds", "rookie_season_rush_tds"):
                    self.assertEqual(R.reconcile_mark_value(cat, 3, self.HOLDER, self.SEASON, lines)[0], 0.0, cat)
                cur.execute("UPDATE season_stats SET rush_tds = NULL WHERE player_id = %s;", (player_id,))
                lines = R.recorded_season_lines(cur, {self.SEASON})
                for cat in ("season_rush_tds", "rookie_season_rush_tds"):
                    self.assertEqual(R.reconcile_mark_value(cat, 3, self.HOLDER, self.SEASON, lines), (3, None), cat)

                # Defense and kicking: the category's qualifying source row is listed, its 0 is evidence; an
                # unlisted column (no INT, no longest field goal) stays unknown, and so does an unlisted player.
                self.listed_season(cur, player_id, team_id)
                defender = self.player(cur, "Zz Zero Defender")
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, %s, %s, 'EDGE');", (defender, self.SEASON, team_id))
                cur.execute("INSERT INTO season_stat_defense (season, player_id, team_id, position, tackles, sacks, "
                            "ints, tds) VALUES (%s, %s, %s, 'EDGE', 40, 0, NULL, 0);",
                            (self.SEASON, defender, team_id))
                cur.execute("INSERT INTO season_stat_kicking (season, player_id, team_id, position, fga, fgm, "
                            "fg_long) VALUES (%s, %s, %s, 'K', 30, 0, NULL);",
                            (self.SEASON, defender, team_id))
                lines = R.recorded_season_lines(cur, {self.SEASON})
                for cat in ("season_sacks", "season_def_tds", "season_fgm"):
                    self.assertEqual(R.reconcile_mark_value(cat, 3, "Zz Zero Defender", self.SEASON, lines)[0], 0.0,
                                     cat)
                for cat in ("season_def_interceptions", "season_fg_long"):
                    self.assertEqual(R.reconcile_mark_value(cat, 3, "Zz Zero Defender", self.SEASON, lines), (3, None),
                                     cat)
                self.assertEqual(R.reconcile_mark_value("season_sacks", 3, self.HOLDER, self.SEASON, lines), (3, None),
                                 "a player with no defense row is unknown, not zero")
            finally:
                conn.rollback()

    def player(self, cur, full_name):
        cur.execute("INSERT INTO players (player_name, full_name) VALUES (%s, %s) RETURNING id;",
                    (full_name, full_name))
        return cur.fetchone()[0]

    def game_lines(self, cur, player_id, team_id, other_id):
        """Seventeen completed regular-season games (weeks 1-17) and one all-zero game line for the player."""
        for week in range(1, 18):
            cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id, home_score, away_score, "
                        "status, game_type) VALUES (%s, %s, %s, %s, 20, 17, 'COMPLETED', 'REGULAR_SEASON') "
                        "RETURNING id;", (self.SEASON, week, team_id, other_id))
            game_id = cur.fetchone()[0]
            cur.execute("INSERT INTO player_stats (game_id, player_name, player_id, team_id, position, rush_tds) "
                        "VALUES (%s, 'Z. Evidence', %s, %s, 'HB', 0);", (game_id, player_id, team_id))

    def book_row(self, cur, player_id, team_id):
        cur.execute("INSERT INTO league_record_entries (category, value, holder, team_id, player_id, season, source) "
                    "VALUES (%s, 3, %s, %s, %s, %s, 'BOOK');",
                    (self.GAME_CATEGORY, self.HOLDER, team_id, player_id, self.SEASON))

    def listed_season(self, cur, player_id, team_id):
        """The `player_seasons` row `season_stat_lines` needs to join a listed player's season line."""
        cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) VALUES (%s, %s, %s, 'HB');",
                    (player_id, self.SEASON, team_id))


if __name__ == "__main__":
    unittest.main()

