"""server/history_api.py: the #records Record Book and #awards endpoints, and the player page's awards list. The ranking, badge and awards shaping tests
need no database; the endpoint tests only read the live one (skipped when Postgres is down) and write nothing.

Run this file only (the Napper tests write to the live database): python3 -m unittest tests.test_history_api"""
import json
import unittest
from contextlib import nullcontext

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engines import records_engine as R
from server import history_api as H


def reconciled_franchise_best(conn_or_cursor, abbr, category=None):
    """The best reconciled franchise mark per category from the raw tables, computed with the engine's helpers only
    (independent of the endpoint's own derivation). Takes a connection or an open cursor."""
    context = nullcontext(conn_or_cursor) if hasattr(conn_or_cursor, "fetchall") else conn_or_cursor.cursor()
    with context as cur:
        cur.execute("SELECT f.category, f.value, f.holder, f.season, f.source FROM franchise_records f "
                    "JOIN teams t ON t.id = f.team_id WHERE t.abbreviation = %s;", (abbr,))
        rows = cur.fetchall()
        cur.execute("SELECT category, better FROM record_categories;")
        better = dict(cur.fetchall())
        lines = R.recorded_season_lines(cur, {r[3] for r in rows if r[4] == "BOOK"})
    best = {}
    for cat, value, holder, season, source in rows:
        if category and cat != category:
            continue
        if source == "BOOK":
            value, _ = R.reconcile_mark_value(cat, value, holder, season, lines, better.get(cat))
        v = float(value)
        low = better.get(cat) == "LOW"
        best[cat] = (min if low else max)(best[cat], v) if cat in best else v
    return best


def mark(value, holder="A Player", season=2010, source="NFL", **kw):
    m = {"value": value, "holder": holder, "player_id": None, "team": "CAR", "season": season, "game_date": None,
         "source": source, "mu": H.is_mu(source, season), "in_progress": False}
    m.update(kw)
    return m


def cat(**kw):
    c = {"category": "season_pass_tds", "label": "Passing TDs in a season", "scope": "SEASON", "subject": "PLAYER",
         "better": "HIGH", "sort_order": 2, "coverage": "FULL", "season_type": "REGULAR"}
    c.update(kw)
    c["group"] = H.category_group(c)
    return c


class RankingTest(unittest.TestCase):
    def test_ties_share_a_rank(self):
        top = H.ranked([mark(7, "A"), mark(6, "B"), mark(7, "C"), mark(5, "D")], low=False)
        self.assertEqual([(m["holder"], m["rank"]) for m in top], [("A", 1), ("C", 1), ("B", 3), ("D", 4)])

    def test_low_is_better_for_fewest_points(self):
        top = H.ranked([mark(200), mark(165), mark(180)], low=True)
        self.assertEqual([m["value"] for m in top], [165, 180, 200])

    def test_cut_at_ten_keeps_ties_at_ten(self):
        marks = [mark(v) for v in range(20, 11, -1)] + [mark(11, "X"), mark(11, "Y"), mark(10)]
        top = H.ranked(marks, low=False)
        self.assertEqual(len(top), 11)
        self.assertTrue(all(m["rank"] <= 10 for m in top))

    def test_dedupe_same_season_on_both_lists(self):
        self.assertEqual(len(H.dedupe([mark(67, "G Crawford", 2035, "BOOK"), mark(67, "g crawford", 2035, "LEAGUE")])), 1)


class BadgeTest(unittest.TestCase):
    def test_mu_marks(self):
        self.assertTrue(H.is_mu("BOOK", 2029))
        self.assertTrue(H.is_mu("LEAGUE", 2036))
        self.assertFalse(H.is_mu("NFL", 2025))
        self.assertFalse(H.is_mu("BOOK", 2025))

    def test_in_progress_only_for_current_league_season(self):
        live = {"season": 2036, "week": 18, "in_progress": True}
        self.assertTrue(H.mark_in_progress("LEAGUE", 2036, live))
        self.assertFalse(H.mark_in_progress("LEAGUE", 2035, live))
        self.assertFalse(H.mark_in_progress("BOOK", 2036, live))
        self.assertFalse(H.mark_in_progress("LEAGUE", 2036, dict(live, in_progress=False)))

    def test_groups(self):
        self.assertEqual(cat()["group"], "SEASON")
        self.assertEqual(cat(category="rookie_game_pass_tds", scope="GAME")["group"], "ROOKIE")
        self.assertEqual(cat(category="super_bowl_pass_tds", scope="GAME", season_type="POSTSEASON")["group"], "SUPER_BOWL")
        self.assertEqual(cat(category="career_super_bowl_wins_coach", scope="CAREER", season_type="POSTSEASON")["group"],
                         "SUPER_BOWL")
        self.assertEqual(cat(category="career_postseason_pass_tds", scope="CAREER", season_type="POSTSEASON")["group"],
                         "CAREER")


class CardTest(unittest.TestCase):
    def test_previous_nfl_record_when_broken(self):
        top = H.ranked([mark(67, "Crawford", 2035, "BOOK"), mark(55, "Manning", 2013), mark(50, "Brady", 2007)], False)
        prev = H.previous_nfl_record(top, low=False)
        self.assertEqual((prev["holder"], prev["value"]), ("Manning", 55))
        self.assertEqual(H.record_result([top[0]], top, low=False), "broke")

    def test_tie_is_not_a_previous_record(self):
        top = H.ranked([mark(7, "Crawford", 2035, "BOOK"), mark(7, "Brees", 2015)], False)
        self.assertIsNone(H.previous_nfl_record(top, low=False))
        self.assertEqual(H.record_result([m for m in top if m["rank"] == 1], top, low=False), "tied")

    def test_nfl_record_has_no_result(self):
        top = H.ranked([mark(55, "Manning", 2013), mark(67, "Crawford", 2035, "BOOK")], False)
        self.assertIsNone(H.record_result([mark(55, "Manning", 2013)], top, low=False))

    def test_franchise_basis_without_a_list(self):
        c = H.build_category(cat(category="season_team_wins", subject="TEAM"), [],
                             [mark(17, "2035 Panthers", 2035, "LEAGUE"), mark(16, "2007 Patriots", 2007)], [], "all")
        self.assertEqual(c["basis"], "franchise")
        self.assertEqual(c["record"][0]["holder"], "2035 Panthers")
        self.assertEqual(c["result"], "broke")

    def test_mu_era_ranks_league_marks_from_both_lists(self):
        c = H.build_category(cat(), [mark(55, "Manning", 2013), mark(67, "Crawford", 2035, "BOOK")],
                             [mark(48, "Young", 2031, "BOOK"), mark(67, "Crawford", 2035, "LEAGUE")], [], "mu")
        self.assertEqual([(m["holder"], m["rank"]) for m in c["top10"]], [("Crawford", 1), ("Young", 2)])
        self.assertIsNone(c["previous_nfl_record"])

    def test_empty_category(self):
        self.assertIsNone(H.build_category(cat(), [], [], [], "mu"))
        self.assertEqual(H.build_category(cat(), [], [], [], "all")["record"], [])

    def test_num(self):
        self.assertEqual(H.num(30.5), 30.5)
        self.assertIsInstance(H.num(7.0), int)


def award(award_type, season, name, player_id=None, team="CAR", coach_id=None):
    return {"award_type": award_type, "season": season, "name": name, "player_id": player_id, "coach_id": coach_id,
            "position": None, "team": team}


class RecordedLineTest(unittest.TestCase):
    """D2 (JR, 2026-11-12): the season line always owns the record, on the #records page too.

    The seeded BOOK row for Crawford's 2035 passing TDs says 67; the recorded 2035 line says 71. The page
    must rank the 2036 69 behind 71 exactly as the writer tools do (P8-04 F1)."""

    LINES = {("season_pass_tds", 2035): [(7, "George Crawford", 71.0)]}

    def test_a_book_mark_is_read_through_the_recorded_line(self):
        marks = {"season_pass_tds": [mark(67, "George Crawford", 2035, "BOOK")]}
        H.reconcile_marks((marks,), {"season_pass_tds": "HIGH"}, self.LINES)
        [m] = marks["season_pass_tds"]
        self.assertEqual((m["value"], m["book_value"], m["source"]), (71, 67, "BOOK"))
        self.assertEqual(m["recorded_conflict"]["recorded_value"], 71)

    def test_the_page_ranks_the_new_mark_where_the_writer_tools_do(self):
        marks = {"season_pass_tds": [mark(67, "George Crawford", 2035, "BOOK"),
                                     mark(69, "George Crawford", 2036, "LEAGUE")]}
        H.reconcile_marks((marks,), {"season_pass_tds": "HIGH"}, self.LINES)
        card = H.build_category(cat(), marks["season_pass_tds"], [], [], "all")
        self.assertEqual([(m["holder"], m["value"], m["rank"]) for m in card["top10"]],
                         [("George Crawford", 71, 1), ("George Crawford", 69, 2)])
        self.assertEqual(card["record"][0]["value"], 71)

    def test_an_agreeing_line_and_an_unrecorded_holder_keep_the_book_value(self):
        marks = {"season_pass_tds": [mark(71, "George Crawford", 2035, "BOOK")],
                 "season_team_wins": [mark(17, "2035 Carolina Panthers", 2035, "BOOK")]}
        H.reconcile_marks((marks,), {"season_pass_tds": "HIGH", "season_team_wins": "HIGH"}, self.LINES)
        self.assertEqual(marks["season_pass_tds"][0]["value"], 71)
        self.assertNotIn("book_value", marks["season_pass_tds"][0])
        self.assertNotIn("book_value", marks["season_team_wins"][0])

    def test_a_same_name_pair_is_reported_on_a_corrected_mark(self):
        marks = {"season_pass_tds": [mark(67, "George Crawford", 2035, "BOOK")]}
        lines = {("season_pass_tds", 2035): [(7, "George Crawford", 71.0), (9, "George Crawford", 64.0)]}
        H.reconcile_marks((marks,), {"season_pass_tds": "HIGH"}, lines)
        self.assertEqual(marks["season_pass_tds"][0]["value"], 71)
        self.assertEqual(marks["season_pass_tds"][0]["recorded_conflict"]["same_name_players"], 2)


class BookCursor:
    """Answers `fetch_marks`' three reads with tuple rows and a `description` (it reads the raw tables, not views)."""

    COLUMNS = {
        "FROM league_record_entries;": ("category", "value", "holder", "player_id", "team_id", "season", "game_date",
                                        "source"),
        "FROM franchise_records;": ("category", "value", "holder", "player_id", "team_id", "season", "game_date",
                                    "source"),
        "FROM record_categories;": ("category", "scope", "coverage", "season_type", "better"),
    }

    def __init__(self, entries=(), franchise=(), categories=()):
        self.tables = {"FROM league_record_entries;": list(entries), "FROM franchise_records;": list(franchise),
                       "FROM record_categories;": list(categories)}
        self.description, self._rows = [], []

    def execute(self, sql, params=()):
        for key, rows in self.tables.items():
            if key in sql:
                self._rows = rows
                self.description = [type("Column", (), {"name": c})() for c in self.COLUMNS[key]]
                return
        self._rows, self.description = [], []

    def fetchall(self):
        return list(self._rows)


class DerivedViewTest(unittest.TestCase):
    """JR's Q4 (M-0965 F1): `franchise_records_current` and `league_records` are derived over the reconciled rows, so
    one category gives one value per surface and a tied co-holder is never dropped.

    Forward: BOOK 67, recorded 71, league 69. Reverse: BOOK 75, recorded 71, an older BOOK 73 with no recorded line."""

    CATS = [("season_pass_tds", "SEASON", "FULL", "REGULAR", "HIGH"),
            ("season_rec_tds", "SEASON", "FULL", "REGULAR", "HIGH")]
    FORWARD_LINES = {("season_pass_tds", 2035): [(7, "George Crawford", 71.0)],
                     ("season_rec_tds", 2035): [(8, "Trey'Mane Davis", 29.0)]}

    def marks(self, entries, franchise, lines):
        from unittest import mock
        cur = BookCursor(entries=entries, franchise=franchise, categories=self.CATS)
        with mock.patch.object(H, "recorded_season_lines", return_value=lines):
            return H.fetch_marks(cur, {11: "CAR"}, {"season": 2036, "week": 1, "in_progress": False})

    def test_forward_the_record_is_the_recorded_value(self):
        entries = [("season_pass_tds", 67, "George Crawford", 7, 11, 2035, None, "BOOK"),
                   ("season_pass_tds", 69, "George Crawford", 7, 11, 2036, None, "LEAGUE"),
                   ("season_pass_tds", 55, "Peyton Manning", 1, 12, 2013, None, "NFL"),
                   ("season_rec_tds", 27, "Trey'Mane Davis", 8, 11, 2035, None, "BOOK"),
                   ("season_rec_tds", 29, "Trey'Mane Davis", 8, 11, 2036, None, "LEAGUE"),
                   ("season_rec_tds", 23, "Randy Moss", 2, 1, 2007, None, "NFL")]
        franchise = [r for r in entries if r[7] != "NFL"]
        got_entries, got_franchise, current, holders = self.marks(entries, franchise, self.FORWARD_LINES)
        self.assertEqual([(m["value"], m.get("book_value")) for m in got_entries["season_pass_tds"][:2]],
                         [(71, 67), (69, None)])
        self.assertEqual([(m["value"], m["season"]) for m in current["season_pass_tds"]], [(71, 2035)])
        self.assertEqual([(m["value"], m["holder"], m["season"]) for m in holders["season_pass_tds"]],
                         [(71, "George Crawford", 2035)])
        card = H.build_category(cat(), got_entries["season_pass_tds"], got_franchise["season_pass_tds"],
                                holders["season_pass_tds"], "all")
        self.assertEqual([(m["value"], m["rank"]) for m in card["top10"]], [(71, 1), (69, 2), (55, 3)])
        self.assertEqual([m["value"] for m in card["record"]], [71])
        self.assertEqual((card["result"], card["previous_nfl_record"]["value"]), ("broke", 55))
        self.assertEqual(sorted((m["value"], m["season"]) for m in holders["season_rec_tds"]), [(29, 2035), (29, 2036)])

    def test_reverse_the_recorded_value_is_not_masked_by_the_book(self):
        entries = [("season_pass_tds", 75, "George Crawford", 7, 11, 2035, None, "BOOK"),
                   ("season_pass_tds", 73, "Old QB", 9, 11, 2030, None, "BOOK"),
                   ("season_pass_tds", 69, "George Crawford", 7, 11, 2036, None, "LEAGUE"),
                   ("season_pass_tds", 55, "Peyton Manning", 1, 12, 2013, None, "NFL")]
        franchise = [r for r in entries if r[7] != "NFL"]
        got_entries, got_franchise, current, holders = self.marks(entries, franchise, self.FORWARD_LINES)
        self.assertEqual([(m["value"], m.get("book_value")) for m in got_franchise["season_pass_tds"][:2]],
                         [(71, 75), (73, None)])
        self.assertEqual([(m["value"], m["holder"], m["season"]) for m in current["season_pass_tds"]],
                         [(73, "Old QB", 2030)])
        self.assertEqual([(m["value"], m["holder"]) for m in holders["season_pass_tds"]], [(73, "Old QB")])
        card = H.build_category(cat(), got_entries["season_pass_tds"], got_franchise["season_pass_tds"],
                                holders["season_pass_tds"], "all")
        self.assertEqual([m["value"] for m in card["record"]], [73])
        self.assertEqual([(m["value"], m["rank"]) for m in card["top10"]], [(73, 1), (71, 2), (69, 3), (55, 4)])


class AwardsTest(unittest.TestCase):
    def test_super_bowl_from_the_winners_side(self):
        g = {"id": 9, "home_team_id": 31, "away_team_id": 11, "home_score": 6, "away_score": 59}
        sb = H.super_bowl(g, {31: "DEN", 11: "CAR"})
        self.assertEqual((sb["team"], sb["score"], sb["opponent"], sb["opponent_score"]), ("CAR", 59, "DEN", 6))
        self.assertIsNone(H.super_bowl(dict(g, home_score=None), {}))

    def test_coty_row_is_a_coach(self):
        a = H.shape_award({"award_type": "COTY", "season": 2035, "player_id": None, "player_name": None,
                           "position": None, "team_id": 11, "coach_id": 2, "coach_name": "Marcus Whitfield"}, {11: "CAR"})
        self.assertEqual((a["name"], a["coach_id"], a["player_id"], a["team"]), ("Marcus Whitfield", 2, None, "CAR"))

    def test_leaders_count_repeat_winners(self):
        rows = [award("MVP", 2034, "George Crawford", 325), award("MVP", 2035, "George Crawford", 325),
                award("OPOY", 2026, "CeeDee Lamb", team="DAL"), award("OPOY", 2027, "CeeDee Lamb", team="DAL"),
                award("DPOY", 2028, "Arvell Reese", 121, "NYG"), award("DPOY", 2029, "Arvell Reese", 121, "NYG"),
                award("DPOY", 2030, "Arvell Reese", 121, "NYG"), award("MVP", 2033, "Drake Maye", 906)]
        leaders = H.award_leaders(rows)
        self.assertEqual([(l["name"], l["award_type"], l["count"]) for l in leaders],
                         [("Arvell Reese", "DPOY", 3), ("George Crawford", "MVP", 2), ("CeeDee Lamb", "OPOY", 2)])
        self.assertEqual(leaders[1]["seasons"], [2034, 2035])

    def test_franchise_counts(self):
        seasons = [{"champion": {"team": "CAR"}, "awards": {"MVP": award("MVP", 2035, "G"), "COTY": None}},
                   {"champion": {"team": "BAL"}, "awards": {"MVP": award("MVP", 2033, "D", team="NE")}},
                   {"champion": None, "awards": {"MVP": award("MVP", 2036, "G")}}]
        self.assertEqual(H.franchise_counts(seasons), [{"team": "CAR", "titles": 1, "awards": 2},
                                                       {"team": "BAL", "titles": 1, "awards": 0},
                                                       {"team": "NE", "titles": 0, "awards": 1}])

    def test_all_pro_slot_order(self):
        rows = [{"id": 3, "position": "K", "player_name": "K", "player_id": 1, "team": "DAL"},
                {"id": 2, "position": "WR", "player_name": "W2", "player_id": 2, "team": "CAR"},
                {"id": 1, "position": "WR", "player_name": "W1", "player_id": 3, "team": "CAR"},
                {"id": 4, "position": "EDGE", "player_name": "E", "player_id": 4, "team": "MIA"},
                {"id": 5, "position": "QB", "player_name": "Q", "player_id": 5, "team": "CAR"}]
        team = H.all_pro_team(rows)
        self.assertEqual([(r["slot"], r["name"]) for r in team], [("QB", "Q"), ("WR", "W1"), ("WR", "W2"), ("EDGE", "E"), ("K", "K")])
        self.assertEqual([r["unit"] for r in team], ["OFFENSE", "OFFENSE", "OFFENSE", "DEFENSE", "SPECIAL_TEAMS"])


import pytest


class WatchTest(unittest.TestCase):
    CAT = {"category": "season_pass_yards", "label": "Passing yards in a season", "better": "HIGH"}
    BOOK = [(5477.0, "Peyton Manning", 2013), (5497.0, "George Crawford", 2035), (5497.0, "Matthew Stafford", 2021)]

    def test_leader_against_the_record(self):
        row = H.watch_category(self.CAT, self.BOOK, [(1, 10, "A", 3000.0), (2, 11, "B", 2500.0)], {1: 9, 2: 9}, {1: "CAR", 2: "DEN"})
        self.assertEqual(row["value"], 3000)
        self.assertEqual(row["leaders"], [{"holder": "A", "player_id": 10, "team": "CAR", "games": 9}])
        self.assertEqual(row["record"]["value"], 5497)
        self.assertEqual([h["holder"] for h in row["record"]["holders"]], ["George Crawford", "Matthew Stafford"])
        self.assertEqual(row["pct"], 54.6)
        self.assertEqual(row["pace_17"], 5667)
        self.assertTrue(row["on_pace"])
        self.assertEqual(row["rank"], 4)

    def test_tied_leaders_and_off_pace(self):
        row = H.watch_category(self.CAT, self.BOOK, [(2, 11, "B", 2000.0), (1, 10, "A", 2000.0)], {1: 9, 2: 10}, {1: "CAR", 2: "DEN"})
        self.assertEqual([l["holder"] for l in row["leaders"]], ["A", "B"])
        self.assertEqual(row["pace_17"], 3400)       # the leader with the most games sets the pace
        self.assertFalse(row["on_pace"])

    def test_longest_kick_has_no_pace(self):
        cat = {"category": "season_fg_long", "label": "Longest field goal in a season", "better": "HIGH"}
        row = H.watch_category(cat, [(68.0, "Cam Little", 2025)], [(1, 10, "K", 60.0)], {1: 5}, {1: "IND"})
        self.assertIsNone(row["pace_17"])
        self.assertFalse(row["on_pace"])

    def test_nothing_to_watch(self):
        self.assertIsNone(H.watch_category(self.CAT, self.BOOK, [], {}, {}))
        self.assertIsNone(H.watch_category(self.CAT, [], [(1, 10, "A", 300.0)], {1: 1}, {1: "CAR"}))


@pytest.mark.integration
class EndpointTest(unittest.TestCase):
    TABLES = ("record_categories", "league_record_entries", "franchise_records", "awards")

    def setUp(self):
        app = FastAPI()
        app.include_router(H.router)
        self.client = TestClient(app)
        self.conn = psycopg.connect(H.CONN_INFO)

    def tearDown(self):
        self.conn.close()

    def counts(self):
        with self.conn.cursor() as cur:
            out = {}
            for t in self.TABLES:
                cur.execute(f"SELECT count(*) FROM {t};")
                out[t] = cur.fetchone()[0]
            return out

    def query(self, sql, params=()):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def test_every_category_returns(self):
        before = self.counts()
        reg = self.client.get("/api/records").json()["categories"]
        post = self.client.get("/api/records?season_type=POSTSEASON").json()["categories"]
        total = self.query("SELECT count(*) FROM record_categories;")[0][0]
        self.assertEqual(len(reg) + len(post), total)
        self.assertEqual(self.counts(), before)          # read-only

    def test_a_records_mark_is_its_top_ranks_value(self):
        """I1 (M-0965 F1): an all-time list card's `record` is the top 10's rank-1 set, ties included. The old test
        compared the card to the raw `league_records` view, which dropped a BOOK row the line corrects and therefore
        encoded the defect."""
        cards = {c["category"]: c for c in self.client.get("/api/records").json()["categories"]}
        for category, card in cards.items():
            if card["basis"] != "nfl_list" or not card["top10"]:
                continue
            first = [(m["holder"], m["value"], m["season"]) for m in card["top10"] if m["rank"] == 1]
            record = [(m["holder"], m["value"], m["season"]) for m in card["record"]]
            self.assertEqual(sorted(record), sorted(first), category)

    def test_franchise_matches_the_reconciled_current(self):
        """I2: every /franchise/CAR row is the best mark in the raw `franchise_records`, read through the holder's
        recorded line (the view ranked the stored values, so a corrected BOOK row could not appear)."""
        data = self.client.get("/api/records/franchise/car").json()
        self.assertEqual(data["team"]["abbreviation"], "CAR")
        best = reconciled_franchise_best(self.conn, "CAR")
        self.assertGreater(len(data["records"]), 0)
        for row in data["records"]:
            values = {float(m["value"]) for m in row["record"]}
            self.assertEqual(values, {best[row["category"]]}, row["category"])

    def test_record_book_tool_matches_the_reconciled_franchise_record(self):
        """I3: `get_record_book`'s franchise section is the same reconciled mark, every tied holder listed
        (M-0965 F2: `fetchone()` dropped a co-holder)."""
        from newsroom import db_tools as D
        best = reconciled_franchise_best(self.conn, "CAR")
        for category in ("season_pass_tds", "season_rec_tds"):
            if category not in best:
                continue
            out = json.loads(D.get_record_book.func(category=category, team_identifier="CAR", season=2036))
            [block] = [c for c in out["categories"] if c["category"] == category]
            self.assertEqual(float(block["franchise_record"]["value"]), best[category])
            values = {float(h["value"]) for h in block["franchise_record"]["co_holders"]}
            self.assertEqual(values, {best[category]})

    def test_social_desk_reads_the_reconciled_book(self):
        """F4 (Q3): the desk's record book ranks the recorded value, so a corrected BOOK row cannot be posted as a
        break against its own seeded number."""
        from newsroom import social_desk as S
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM league_record_entries WHERE source = 'BOOK';")
            if not cur.fetchone()[0]:
                self.skipTest("no BOOK rows on this database")
            book = S.load_record_book(cur, 2036)
            cur.execute("SELECT category, better FROM record_categories;")
            better = dict(cur.fetchall())
            cur.execute("SELECT team_id, category, value, holder, season FROM franchise_records "
                        "WHERE source = 'BOOK' AND season < 2036;")
            rows = cur.fetchall()
            self.assertTrue(rows)
            lines = R.recorded_season_lines(cur, {r[4] for r in rows})
            for team_id, category, value, holder, season in rows:
                want, _conflict = R.reconcile_mark_value(category, value, holder, season, lines, better.get(category))
                self.assertIn((float(want), holder, season), book["franchise"][(team_id, category)])
                self.assertIn((float(want), holder, season), book["league"][category])

    def test_unknown_team_and_category(self):
        self.assertEqual(self.client.get("/api/records/franchise/zzz").status_code, 404)
        self.assertEqual(self.client.get("/api/records/category/nope").status_code, 404)

    def test_category_detail(self):
        data = self.client.get("/api/records/category/season_pass_yards").json()
        self.assertTrue(all(m["rank"] <= 10 for m in data["top10"]))
        self.assertTrue(all(m["mu"] and m["rank"] > 10 for m in data["mu_outside_top10"]))
        self.assertGreater(len(data["franchise_records"]), 0)

    def test_awards(self):
        before = self.counts()
        data = self.client.get("/api/awards").json()
        sbs = self.query("SELECT count(*) FROM games WHERE game_type = 'SUPER_BOWL' AND status = 'COMPLETED';")[0][0]
        self.assertEqual(sum(1 for s in data["seasons"] if s["champion"]), sbs)
        stored = self.query("SELECT count(*) FROM awards WHERE award_type = ANY(%s);", (list(H.AWARD_TYPES),))[0][0]
        self.assertEqual(sum(1 for s in data["seasons"] for a in s["awards"].values() if a), stored)
        self.assertEqual([s["season"] for s in data["seasons"]], sorted((s["season"] for s in data["seasons"]), reverse=True))
        self.assertEqual(self.counts(), before)

    def test_all_pro(self):
        data = self.client.get("/api/awards/all-pro").json()
        if not data["seasons_available"]:
            self.skipTest("no All-Pro teams stored")
        stored = self.query("SELECT count(*) FROM awards WHERE season = %s AND award_type LIKE '%%All-Pro';",
                            (data["season"],))[0][0]
        self.assertEqual(len(data["first_team"]) + len(data["second_team"]), stored)
        slots = [H.SLOT_ORDER.index(r["slot"]) for r in data["first_team"] if r["slot"] in H.SLOT_ORDER]
        self.assertEqual(slots, sorted(slots))
        empty = self.client.get("/api/awards/all-pro?season=1999").json()
        self.assertEqual((empty["first_team"], empty["second_team"]), ([], []))

    def test_franchise_titles(self):
        titles = self.client.get("/api/records/franchise/car").json()["titles"]
        want = self.query("SELECT count(*) FROM games g JOIN teams t ON t.abbreviation = 'CAR' "
                          "WHERE g.game_type = 'SUPER_BOWL' AND g.status = 'COMPLETED' AND ("
                          "(g.home_team_id = t.id AND g.home_score > g.away_score) OR "
                          "(g.away_team_id = t.id AND g.away_score > g.home_score));")[0][0]
        self.assertEqual(len(titles), want)
        self.assertTrue(all(t["score"] > t["opponent_score"] for t in titles))

    def test_player_awards_on_both_cursor_kinds(self):
        row = self.query("SELECT player_id, count(*) FROM awards WHERE player_id IS NOT NULL "
                         "GROUP BY 1 ORDER BY 2 DESC LIMIT 1;")
        if not row:
            self.skipTest("no player awards stored")
        pid, n = row[0]
        with self.conn.cursor() as cur:
            plain = H.fetch_player_awards(cur, pid)
        with self.conn.cursor(row_factory=dict_row) as cur:
            as_dicts = H.fetch_player_awards(cur, pid)
        self.assertEqual(len(plain), n)
        self.assertEqual(plain, as_dicts)
        self.assertEqual([a["season"] for a in plain], sorted((a["season"] for a in plain), reverse=True))

    def test_record_watch_only_in_season(self):
        before = self.counts()
        body = self.client.get("/api/records/watch").json()
        season = body["season"]
        live = bool(self.query("SELECT 1 FROM games WHERE season = %s AND game_type = 'REGULAR_SEASON' "
                               "AND status IS DISTINCT FROM 'COMPLETED' LIMIT 1;", (season,)))
        self.assertEqual(body["in_progress"], live)
        if not live:
            self.assertEqual(body["categories"], [])
        for row in body["categories"]:
            self.assertTrue(row["leaders"])
            self.assertGreater(row["record"]["value"], 0)
        self.assertEqual(self.client.get("/api/records/watch?season=2035").json()["categories"], [])
        self.assertEqual(self.counts(), before)


if __name__ == "__main__":
    unittest.main()
