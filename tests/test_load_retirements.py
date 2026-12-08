"""Retirements at the season boundary from the save (SEASON_CONTINUITY_PLAN phase 2b; CLOSE_OUT_CHECKLIST P1-26).

Offline: the load step runs on an in-memory SQLite fake with only the columns it reads and writes.
"""
import sqlite3

from pipeline import load_save as ls
from tests.test_inbox_store import FakeCursor


def _db():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.executescript("""
        CREATE TABLE players (id INTEGER PRIMARY KEY AUTOINCREMENT, player_name TEXT, full_name TEXT, height TEXT,
                              weight INT, player_number INT, origin TEXT, madden_pgid BIGINT,
                              retired_season INT);
        CREATE TABLE player_retirements (id INTEGER PRIMARY KEY AUTOINCREMENT, season INT, player_id INT,
                                         player_name TEXT, position TEXT, team_id INT, transaction_id INT,
                                         capture_id INT, flags TEXT);
        CREATE UNIQUE INDEX player_retirements_one ON player_retirements (season, player_id)
            WHERE player_id IS NOT NULL;
    """)
    conn.execute("INSERT INTO players (player_name, full_name, origin, madden_pgid) "
                 "VALUES ('J. Retiree', 'John Retiree', 'SAVE', 900001)")
    conn.execute("INSERT INTO players (player_name, full_name, origin, madden_pgid) "
                 "VALUES ('T. Passer', 'Tom Passer', 'SAVE', 900002)")
    return conn


SNAP = {"season": {"week_type": "OffSeason", "week_index": 1, "stage": 1}, "players": [
    {"pgid": 900001, "first_name": "John", "last_name": "Retiree", "status": "Retired", "position": "QB",
     "team_index": 0, "height_in": 74, "weight_lbs": 220, "jersey": 9},
    {"pgid": 900002, "first_name": "Tom", "last_name": "Passer", "status": "Signed", "position": "QB",
     "team_index": 0, "height_in": 74, "weight_lbs": 220, "jersey": 10},
    {"pgid": 900003, "first_name": "New", "last_name": "Rookie", "status": "Retired", "position": "WR",
     "team_index": 32, "height_in": 72, "weight_lbs": 200, "jersey": 11},
]}


def test_retirement_season_offseason_and_preseason():
    assert ls.retirement_season({"season": {"week_type": "OffSeason"}}, 2026) == 2026
    assert ls.retirement_season({"season": {"week_type": "PreSeason"}}, 2027) == 2026
    assert ls.retirement_season({"season": {"week_type": "RegularSeason"}}, 2026) == 2026


def test_retired_player_gets_a_row_and_retired_season():
    conn, cur = _db(), None
    cur = FakeCursor(conn)
    report = {}
    n = ls.load_retirements(cur, SNAP, 2026, {0: 100}, report, capture_id=7)
    assert n == 2 and report["retirements"] == 2
    cur.execute("SELECT season, player_id, player_name, position, team_id, capture_id FROM player_retirements "
                "ORDER BY player_id")
    rows = cur.fetchall()
    assert rows[0] == (2026, 1, "J. Retiree", "QB", 100, 7)
    assert rows[1][1] is not None and rows[1][2] == "N. Rookie" and rows[1][4] is None   # created, no team
    cur.execute("SELECT id, retired_season FROM players ORDER BY id")
    assert cur.fetchall() == [(1, 2026), (2, None), (3, 2026)]


def test_retirements_are_idempotent():
    cur = FakeCursor(_db())
    ls.load_retirements(cur, SNAP, 2026, {0: 100}, {})
    ls.load_retirements(cur, SNAP, 2026, {0: 100}, {})
    cur.execute("SELECT count(*) FROM player_retirements")
    assert cur.fetchone()[0] == 2


def test_no_retirements_reports_zero_and_writes_nothing():
    cur = FakeCursor(_db())
    report = {}
    snap = {"season": {"week_type": "OffSeason"}, "players": [SNAP["players"][1]]}
    assert ls.load_retirements(cur, snap, 2026, {0: 100}, report) == 0
    assert report["retirements"] == 0
    cur.execute("SELECT count(*) FROM player_retirements")
    assert cur.fetchone()[0] == 0


def test_a_player_madden_keeps_retired_is_not_recorded_again():
    """B7 (chunk 9): Kelce and Rodgers stay `Retired` after the purge, so every load of a later season recorded him
    retiring again (for a season that had not ended) and the ledger labelled him RETIRED year after year."""
    cur = FakeCursor(_db())
    assert ls.load_retirements(cur, SNAP, 2026, {0: 100}, {}) == 2
    later = dict(SNAP, season={"week_type": "RegularSeason", "week_index": 5})
    assert ls.load_retirements(cur, later, 2027, {0: 100}, {}) == 0        # already retired: no new row
    cur.execute("SELECT count(*) FROM player_retirements")
    assert cur.fetchone()[0] == 2


def test_recycled_pgid_does_not_stamp_live_player_or_duplicate_retiree():
    """F1: when a live player holds a retired player's old pgid, load_retirements never stamps the live
    player retired and matches an unlinked retiree row by identity (or inserts once with madden_pgid=NULL)."""
    for live_first in (True, False):
        conn = _db()
        cur = FakeCursor(conn)
        # Player 1 (John Retiree) lost madden_pgid (cleared on live promotion) and already retired in 2026.
        conn.execute("UPDATE players SET madden_pgid = NULL, retired_season = 2026 WHERE id = 1")
        conn.execute(
            "INSERT INTO player_retirements (season, player_id, player_name, position) VALUES (2026, 1, 'J. Retiree', 'QB')"
        )
        # Live newcomer Julian Felix now holds pgid 900001 in DB and snapshot.
        conn.execute(
            "INSERT INTO players (player_name, full_name, origin, madden_pgid) VALUES ('J. Felix', 'Julian Felix', 'SAVE', 900001)"
        )
        live = {"pgid": 900001, "first_name": "Julian", "last_name": "Felix", "status": "Signed", "position": "HB",
                "team_index": 0, "height_in": 71, "weight_lbs": 205, "jersey": 25}
        retired = {"pgid": 900001, "first_name": "John", "last_name": "Retiree", "status": "Retired", "position": "QB",
                   "team_index": 32, "height_in": 74, "weight_lbs": 220, "jersey": 9}
        # Also include an unrecorded recycled retiree whose DB row never existed before.
        live2 = {"pgid": 900002, "first_name": "Tom", "last_name": "Passer", "status": "Signed", "position": "QB",
                 "team_index": 0, "height_in": 74, "weight_lbs": 220, "jersey": 10}
        new_ret = {"pgid": 900002, "first_name": "Old", "last_name": "Timer", "status": "Retired", "position": "DT",
                   "team_index": 32, "height_in": 75, "weight_lbs": 310, "jersey": 98}
        players = [live, retired, live2, new_ret] if live_first else [retired, live, new_ret, live2]
        snap = {"season": {"week_type": "RegularSeason", "week_index": 1}, "players": players}

        n1 = ls.load_retirements(cur, snap, 2027, {0: 100}, {})
        assert n1 == 1
        n2 = ls.load_retirements(cur, snap, 2027, {0: 100}, {})
        assert n2 == 0
        # Live players (Felix id=3, Passer id=2) keep retired_season NULL and have zero retirement rows.
        cur.execute("SELECT id, full_name, madden_pgid, retired_season FROM players ORDER BY id")
        rows = cur.fetchall()
        assert rows[0] == (1, "John Retiree", None, 2026)
        assert rows[1] == (2, "Tom Passer", 900002, None)
        assert rows[2] == (3, "Julian Felix", 900001, None)
        assert rows[3][1:] == ("Old Timer", None, 2027)
        cur.execute("SELECT player_id, season FROM player_retirements ORDER BY id")
        assert cur.fetchall() == [(1, 2026), (rows[3][0], 2027)]


def test_unlinked_retiree_match_only_on_recycled_retired_candidates_and_one_to_one():
    """M-4073 NEW-3: unlinked match never touches unrecycled pgids or active unlinked namesakes, and keeps
    two same-name retirees on recycled pgids distinct (one-to-one within a load)."""
    conn = _db()
    cur = FakeCursor(conn)
    # Player 1 (John Retiree) is unlinked and NOT retired (retired_season=NULL) — must not match unrecycled 900777.
    conn.execute("UPDATE players SET madden_pgid = NULL, retired_season = NULL WHERE id = 1")
    unrecycled = {"pgid": 900777, "first_name": "John", "last_name": "Retiree", "status": "Retired", "position": "DT",
                  "team_index": 32, "height_in": 74, "weight_lbs": 290, "jersey": 91}
    snap_a = {"season": {"week_type": "RegularSeason", "week_index": 1}, "players": [unrecycled]}
    assert ls.load_retirements(cur, snap_a, 2027, {0: 100}, {}) == 1
    cur.execute("SELECT id, madden_pgid, retired_season FROM players WHERE id = 1")
    assert cur.fetchone() == (1, None, None)

    # Case B: two same-name retirees on recycled pgids must stay 2 distinct rows across two loads.
    conn.execute("INSERT INTO players (player_name, full_name, origin, madden_pgid) VALUES ('L. Two', 'Live Two', 'SAVE', 900802)")
    l1 = {"pgid": 900002, "first_name": "Tom", "last_name": "Passer", "status": "Signed", "position": "QB",
          "team_index": 0, "height_in": 74, "weight_lbs": 220, "jersey": 10}
    l2 = {"pgid": 900802, "first_name": "Live", "last_name": "Two", "status": "Signed", "position": "QB",
          "team_index": 0, "height_in": 74, "weight_lbs": 220, "jersey": 12}
    r1 = {"pgid": 900002, "first_name": "Chris", "last_name": "Jones", "status": "Retired", "position": "DT",
          "team_index": 32, "height_in": 78, "weight_lbs": 310, "jersey": 95}
    r2 = {"pgid": 900802, "first_name": "Chris", "last_name": "Jones", "status": "Retired", "position": "WR",
          "team_index": 32, "height_in": 73, "weight_lbs": 205, "jersey": 85}
    snap_b = {"season": {"week_type": "RegularSeason", "week_index": 1}, "players": [l1, l2, r1, r2]}
    assert ls.load_retirements(cur, snap_b, 2027, {0: 100}, {}) == 2
    cur.execute("SELECT count(*) FROM players WHERE full_name = 'Chris Jones'")
    assert cur.fetchone()[0] == 2


def test_same_name_same_pos_undrafted_recycled_pgid_retirees_are_idempotent():
    """M-4088 F-B: two same-name, same-position undrafted retirees on recycled pgids stay 2 rows across 3 loads,
    and _match_unlinked_retiree never breaks ties when an unretired (just-cleared) candidate is involved."""
    conn = _db()
    cur = FakeCursor(conn)
    conn.execute("INSERT INTO players (player_name, full_name, origin, madden_pgid) VALUES ('L. One', 'Live One', 'SAVE', 900901)")
    conn.execute("INSERT INTO players (player_name, full_name, origin, madden_pgid) VALUES ('L. Two', 'Live Two', 'SAVE', 900902)")
    l1 = {"pgid": 900901, "first_name": "Live", "last_name": "One", "status": "Signed", "position": "QB",
          "team_index": 0, "height_in": 74, "weight_lbs": 220, "jersey": 10}
    l2 = {"pgid": 900902, "first_name": "Live", "last_name": "Two", "status": "Signed", "position": "QB",
          "team_index": 0, "height_in": 74, "weight_lbs": 220, "jersey": 12}
    r1 = {"pgid": 900901, "first_name": "Chris", "last_name": "Jones", "status": "Retired", "position": "DT",
          "team_index": 32, "height_in": 78, "weight_lbs": 310, "jersey": 95}
    r2 = {"pgid": 900902, "first_name": "Chris", "last_name": "Jones", "status": "Retired", "position": "DT",
          "team_index": 32, "height_in": 77, "weight_lbs": 305, "jersey": 96}
    snap = {"season": {"week_type": "RegularSeason", "week_index": 1}, "players": [l1, l2, r1, r2]}

    assert ls.load_retirements(cur, snap, 2027, {0: 100}, {}) == 2
    assert ls.load_retirements(cur, snap, 2027, {0: 100}, {}) == 0
    assert ls.load_retirements(cur, snap, 2027, {0: 100}, {}) == 0
    cur.execute("SELECT count(*) FROM players WHERE full_name = 'Chris Jones'")
    assert cur.fetchone()[0] == 2
    cur.execute("SELECT count(*) FROM player_retirements WHERE player_name = 'C. Jones'")
    assert cur.fetchone()[0] == 2

    # Unretired (just-cleared) candidate in a tie must still return None rather than guessing.
    cands_mixed = [
        {"id": 10, "full_name": "Chris Jones", "player_name": "C. Jones", "madden_pgid": None,
         "retired_season": 2026, "draft_round": None, "draft_pick": None, "draft_team_id": None, "position": "DT"},
        {"id": 11, "full_name": "Chris Jones", "player_name": "C. Jones", "madden_pgid": None,
         "retired_season": None, "draft_round": None, "draft_pick": None, "draft_team_id": None, "position": "DT"},
    ]
    assert ls._match_unlinked_retiree(cands_mixed, r1, {0: 100}) is None
