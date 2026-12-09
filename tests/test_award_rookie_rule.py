"""The season-aware rookie rule (M-4175 defect 5, M-4205 F1, M-4206 F4, M-4222 NEW-2, M-4237): `engines/rookie_rule.py`.

The unit half pins the rule's truth table (the `players.rookie_season` stamp first, the neighbouring-row fallback for
a player recorded before the stamp), the SQL fragment the award engine actually runs, the derivation of `STAT_FIELDS`
from `LINE_FIELDS` (M-4205 F3), the `stamp_rookie_season` write (once, never restamped, never from a finished-season
load) and NEW-C1's label/flag agreement. The integration half runs the real `LINE_SQL` through
`engines.award_candidates.candidates()` on a scratch PostgreSQL built from `db/init_db.sql`, with the four players
the audit's acceptance names — a real rookie of a post-offseason season (exp 1 on his row and on next season's), a
draftee parked on a roster row (exp 0/0, no games, no stats), a veteran, and an in-season exp-0 rookie with no
next-season row — plus a **stamped** real rookie whose rows an old offseason load had already advanced (exp 2/3, the
`madden_tune_p5_shadow` case NEW-A measured: the fallback turns him into a second-year player, the stamp does not).
The writer-tools half runs `newsroom.db_tools.get_defense_special_teams_leaders(rookies_only=True)` on the same kind
of scratch database and fails on `9799b51d` (M-4222 NEW-2: the tool was still on the raw `years_of_experience = 0`
test).

Run the integration half: python3 -m pytest -m integration tests/test_award_rookie_rule.py
"""
import json
import os
import pathlib
import uuid

import pytest

from engines import award_candidates as ac
from engines import rookie_rule
from engines.rookie_rule import experience_label, is_rookie, league_seasons

ROOT = pathlib.Path(__file__).resolve().parent.parent
ADMIN_DSN = os.environ.get("ADMIN_DATABASE_URL",
                           "host=localhost dbname=postgres user=postgres password=postgres")
SEASON = 2026


# ---------------------------------------------------------------------------------------------- the rule ---
@pytest.mark.parametrize("this_exp,next_exp,rookie,prior", [
    (1, 1, True, 0),        # a real rookie after an offseason load advanced his row
    (0, None, True, 0),     # a real rookie in season, before any next-season row exists
    (0, 0, False, -1),      # a draftee parked on a roster row
    (1, None, False, 1),    # exp 1 with no next-season row is a second-year player, never a rookie
    (2, 2, False, 1),       # second-year
    (4, 4, False, 3),       # veteran
    (None, None, False, None),   # unknown experience proves nothing
    (None, 0, False, -1),
    (5, None, False, 5),
])
def test_the_shared_rule_both_ways(this_exp, next_exp, rookie, prior):
    assert is_rookie(this_exp, next_exp) is rookie
    assert league_seasons(this_exp, next_exp) == prior


@pytest.mark.parametrize("season,rookie_season,prior", [
    (2026, 2026, 0),        # his first league season
    (2027, 2026, 1),        # second-year, whatever the stored rows say
    (2029, 2026, 3),        # fourth-year
    (2026, 2027, -1),       # a draftee read for a season before his first one
])
def test_the_stamp_decides_when_the_player_has_one(season, rookie_season, prior):
    """NEW-1 Option 1 / M-4235 NEW-A: the stamp is authoritative even when an old load advanced both rows (the
    p5_shadow case: a real 2026 rookie stored 2/3 read `1` from the fallback and was called second-year)."""
    assert league_seasons(2, 3, rookie_season, season) == prior
    assert is_rookie(2, 3, rookie_season, season) is (prior == 0)
    # the legacy formula with no stamp is exactly the neighbouring-row rule
    assert league_seasons(2, 3) == 2


def test_the_status_word_never_calls_a_parked_draftee_a_rookie():
    """M-4235 NEW-C1: `experience_label(0, 0)` said 'rookie' while `is_rookie(0, 0)` was False. The label that
    starts with 'rookie' is the rookie, and only then."""
    assert experience_label(0, 0) == "not yet in the league this season (incoming draftee)"
    assert experience_label(0, 0, 2027, 2026) == "not yet in the league this season (incoming draftee)"
    for case in [(1, 1), (0, None), (0, 0), (1, None), (2, 2), (4, 4), (None, None), (None, 0), (5, None),
                 (0, 0, 2026, 2026), (2, 3, 2028, 2026), (0, 0, 2028, 2026), (2, 3, 2025, 2026)]:
        args = case[:2]
        stamp, season = case[2:] if len(case) > 2 else (None, None)
        word = experience_label(*args, stamp, season)
        assert word.startswith("rookie") is is_rookie(*args, stamp, season), (case, word)


def test_the_award_query_uses_the_shared_fragment():
    """The engine's rookie flag is the shared SQL, not a hand-kept `years_of_experience = 0` (M-4205 F1)."""
    assert rookie_rule.rookie_sql(cur="ps", nxt="ps_next", ply="p") in ac.LINE_SQL
    assert rookie_rule.rookie_join_sql(cur="ps", nxt="ps_next") in ac.LINE_SQL
    # the neighbour formula and the parked-draftee guard are the fragment's, not a copy (M-4245 NEW-M1)
    assert rookie_rule.LEGACY_ROOKIE_SQL.format(cur="ps", nxt="ps_next") in ac.LINE_SQL
    assert "rp.rookie_season = ps.season" in ac.LINE_SQL
    # the stamp is read from the players row the query already joins, with the neighbour fallback beside it
    assert "p.rookie_season = ps.season" in ac.LINE_SQL


def test_stat_fields_are_derived_from_line_fields():
    """M-4205 F3: STAT_FIELDS is a view of LINE_FIELDS, so a new stat in LINE_SQL cannot be silently missed."""
    assert ac.STAT_FIELDS == ac.LINE_FIELDS[ac.LINE_FIELDS.index("pass_yards"):]
    assert len(ac.STAT_FIELDS) == 35
    assert ac.STAT_FIELDS[0] == "pass_yards" and ac.STAT_FIELDS[-1] == "sacks_allowed"


class _StampCursor:
    """A cursor that answers the stamp UPDATE the way psycopg does (`rowcount`)."""

    def __init__(self, rowcount=1):
        self.rowcount = rowcount
        self.calls = []

    def execute(self, sql, args):
        self.calls.append((sql, args))


def test_the_stamp_is_written_once_and_never_by_a_finished_season_load():
    """M-4237: an in-season load that first records a player at experience 0 stamps that season; an offseason load
    carrying the coming draft class does not, a player already stamped keeps his season (the WHERE clause), and a
    non-zero experience is never a first season."""
    cur = _StampCursor(rowcount=1)
    assert rookie_rule.stamp_rookie_season(cur, 7, SEASON, 0, finished=False) is True
    assert cur.calls == [(rookie_rule.ROOKIE_STAMP_SQL, (SEASON, 7))]
    assert "rookie_season IS NULL" in cur.calls[0][0]        # set once: a restamp is refused by the statement
    cur = _StampCursor(rowcount=0)
    assert rookie_rule.stamp_rookie_season(cur, 7, SEASON, 0, finished=False) is False   # already stamped
    cur = _StampCursor()
    assert rookie_rule.stamp_rookie_season(cur, 8, SEASON, 0, finished=True) is False    # offseason load
    assert rookie_rule.stamp_rookie_season(cur, 8, SEASON, 1, finished=False) is False   # not his first season
    assert cur.calls == []


# ---------------------------------------------------------------------------------------- real Postgres ---
def _scratch_dsn(name):
    return f"host=localhost dbname={name} user=postgres password=postgres connect_timeout=5"


def _drop_scratch(name):
    import psycopg
    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=3) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _make_scratch():
    """A fresh `mu_scratch_*` database built from db/init_db.sql; dropped by the caller."""
    import psycopg
    name = f"mu_scratch_rookie_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=3) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        with psycopg.connect(_scratch_dsn(name), autocommit=True) as conn:
            conn.execute((ROOT / "db" / "init_db.sql").read_text())
    except Exception:
        _drop_scratch(name)
        raise
    return name


FIXTURE = """
INSERT INTO teams (id, name, city, abbreviation, conference, division) VALUES
    (1, 'Alpha', 'Alpha City', 'ALP', 'AFC', 'AFC East'),
    (2, 'Beta',  'Beta City',  'BET', 'NFC', 'NFC East');
INSERT INTO games (id, season, week, home_team_id, away_team_id, home_score, away_score, status, game_type) VALUES
    (1, {s}, 1, 1, 2, 24, 17, 'COMPLETED', 'REGULAR_SEASON');
INSERT INTO players (id, player_name, full_name, rookie_season) VALUES
    (1, 'Real Rook',     'Real Rookie',         {s}),
    (2, 'Parked Rook',   'Parked Draftee',      NULL),
    (3, 'Old Vet',       'Veteran Player',      NULL),
    (4, 'Season Rook',   'In Season Rookie',    {s}),
    (5, 'Real Def',      'Real Defender',       {s}),
    (6, 'Advanced Rook', 'Advanced Rookie',     {s});
-- season, player, team, position, ovr, years_of_experience  (the next-season row carries the offseason value)
-- player 6 is the NEW-A case: an old offseason load advanced BOTH his rows, so the fallback reads 2 / 3 -> 2, a
-- second-year player; his stamp says his first league season is {s}.
INSERT INTO player_seasons (player_id, season, team_id, position, overall_rating, years_of_experience) VALUES
    (1, {s}, 1, 'WR', 80, 1), (1, {n}, 1, 'WR', 80, 1),
    (2, {s}, 1, 'WR', 70, 0), (2, {n}, 1, 'WR', 70, 0),
    (3, {s}, 2, 'WR', 85, 4), (3, {n}, 2, 'WR', 85, 4),
    (4, {s}, 1, 'WR', 75, 0),
    (5, {s}, 2, 'LEDG', 82, 1), (5, {n}, 2, 'LEDG', 82, 1),
    (6, {s}, 1, 'WR', 78, 2), (6, {n}, 1, 'WR', 78, 3);
INSERT INTO season_stat_general (season, player_id, team_id, position, games_played, downs_played) VALUES
    ({s}, 1, 1, 'WR', 17, 900),
    ({s}, 3, 2, 'WR', 17, 950),
    ({s}, 4, 1, 'WR', 17, 800),
    ({s}, 5, 2, 'LEDG', 16, 800),
    ({s}, 6, 1, 'WR', 16, 820);
INSERT INTO season_stats (season, player_name, player_id, team_id, position, receptions, rec_yards, rec_tds) VALUES
    ({s}, 'Real Rook',     1, 1, 'WR', 80, 1100, 8),
    ({s}, 'Old Vet',       3, 2, 'WR', 90, 1300, 11),
    ({s}, 'Season Rook',   4, 1, 'WR', 60, 700, 4),
    ({s}, 'Advanced Rook', 6, 1, 'WR', 70, 950, 7);
INSERT INTO season_stat_defense (season, player_id, team_id, position, sacks, tackles, tfl) VALUES
    ({s}, 5, 2, 'LEDG', 12, 50, 15);
"""


@pytest.mark.integration
def test_candidates_through_line_sql_identify_the_real_rookies():
    import psycopg
    name = _make_scratch()
    try:
        with psycopg.connect(_scratch_dsn(name)) as conn:
            with conn.cursor() as cur:
                cur.execute(FIXTURE.format(s=SEASON, n=SEASON + 1))
                oroy = ac.candidates(cur, SEASON, "OROY")
                droy = ac.candidates(cur, SEASON, "DROY")
                cur.execute("ROLLBACK")
        oroy_names = {c["name"] for c in oroy}
        droy_names = {c["name"] for c in droy}
        # the real 2026 rookies (exp 1 on both rows, the in-season exp 0 one, and the stamped one whose rows an old
        # load advanced) are the pool;
        assert oroy_names == {"Real Rookie", "In Season Rookie", "Advanced Rookie"}, oroy_names
        assert droy_names == {"Real Defender"}, droy_names
        # the parked draftee (exp 0/0, no games, no stats) and the veteran are in neither pool
        assert "Parked Draftee" not in oroy_names | droy_names
        assert "Veteran Player" not in oroy_names | droy_names
        # every listed rookie has real production, and the order is the engine's base score
        assert oroy[0]["name"] == "Real Rookie"
        assert oroy[0]["games"] == 17 and droy[0]["games"] == 16
        # without his stamp the advanced rookie reads 2 / 3 -> second-year, which is why the fallback alone cannot
        # answer for a database an old offseason load touched (NEW-A)
        assert rookie_rule.league_seasons(2, 3) == 2
    finally:
        _drop_scratch(name)


# --------------------------------------------------------- the newsroom writer tools (M-4222 NEW-2) ---
# `get_defense_special_teams_leaders(rookies_only=True)` is the tool documented "for Defensive Rookie of the
# Year", and `newsroom/fantasy_tools.py`'s draft board reads the same rule. Both were still on the raw
# `years_of_experience = 0` test on `9799b51d`, so on a post-offseason database they named the parked
# draftees and returned "No listed players" for the real rookie sack leaders.
WRITER_FIXTURE = """
INSERT INTO teams (id, name, city, abbreviation, conference, division) VALUES
    (1, 'Alpha', 'Alpha City', 'ALP', 'AFC', 'AFC East'),
    (2, 'Beta',  'Beta City',  'BET', 'NFC', 'NFC East');
INSERT INTO players (id, player_name, full_name, rookie_season) VALUES
    (1, 'Bailey',         'Bailey Rusher',      {s}),
    (2, 'Bain Jr.',       'Bain Junior',        {s}),
    (3, 'Season Rook',    'In Season Rookie',   {s}),
    (4, 'Parked Rook',    'Parked Draftee',     NULL),
    (5, 'Second Year',    'Second Year Edge',   NULL);
-- the same four states as FIXTURE, now with a sack line each: a real rookie after an offseason load (1/1),
-- a real rookie in season with no next-season row (0/None), a draftee parked on a roster row (0/0) and a
-- second-year player (2/2). The parked draftee leads every list on sacks, so the old `= 0` filter's
-- answer is unmistakable.
INSERT INTO player_seasons (player_id, season, team_id, position, overall_rating, years_of_experience) VALUES
    (1, {s}, 1, 'LEDG', 84, 1), (1, {n}, 1, 'LEDG', 84, 1),
    (2, {s}, 2, 'REDG', 83, 1), (2, {n}, 2, 'REDG', 83, 1),
    (3, {s}, 1, 'EDGE', 75, 0),
    (4, {s}, 2, 'LEDG', 70, 0), (4, {n}, 2, 'LEDG', 70, 0),
    (5, {s}, 1, 'REDG', 81, 2), (5, {n}, 1, 'REDG', 81, 2);
INSERT INTO season_stat_defense (season, player_id, team_id, position, tackles, sacks, tfl) VALUES
    ({s}, 1, 1, 'LEDG', 55, 12, 18),
    ({s}, 2, 2, 'REDG', 48, 11, 15),
    ({s}, 3, 1, 'EDGE', 30, 5, 8),
    ({s}, 4, 2, 'LEDG', 60, 13, 20),
    ({s}, 5, 1, 'REDG', 70, 14, 22);
"""


@pytest.mark.integration
def test_the_leaders_tool_filters_and_labels_rookies_by_the_shared_rule(monkeypatch):
    """M-4222 NEW-2: the DROY leaders tool lists the real rookies, never the parked draftee.

    Acceptance on `madden_tune_p6reh3` 2026 sacks is Bailey (12) then Bain Jr. (11); the fixture keeps the
    same shape. On `9799b51d` this returns the parked draftee and the in-season rookie only, and prints a raw
    "exp 0" label, so every assertion here fails on the parent.
    """
    from newsroom import db_tools
    import psycopg
    name = _make_scratch()
    try:
        with psycopg.connect(_scratch_dsn(name)) as conn:
            with conn.cursor() as cur:
                cur.execute(WRITER_FIXTURE.format(s=SEASON, n=SEASON + 1))
            conn.commit()
        monkeypatch.setattr(db_tools, "db", type("DB", (), {"db_conn_info": _scratch_dsn(name)})())
        rookies = json.loads(db_tools.get_defense_special_teams_leaders(
            category="sacks", limit=10, season=SEASON, rookies_only=True))
        everyone = json.loads(db_tools.get_defense_special_teams_leaders(
            category="sacks", limit=10, season=SEASON, rookies_only=False))
    finally:
        _drop_scratch(name)
    lines = rookies["leaders"]
    assert rookies["rookies_only"] is True
    assert [line.split(" (ID")[0] for line in lines] == [
        "1. Bailey Rusher", "2. Bain Junior", "3. In Season Rookie"], lines
    assert "rookie (first league season)" in lines[0]      # 1/1 after the offseason load
    assert "rookie (first league season)" in lines[2]      # 0/None in season
    text = json.dumps(rookies)
    assert "Parked Draftee" not in text and "Second Year Edge" not in text
    # the same statement, unfiltered: the second-year player leads and is labelled second-year, so the
    # filter is the shared rule and not the data
    assert everyone["leaders"][0].startswith("1. Second Year Edge")
    assert "second-year" in everyone["leaders"][0]


# ----------------------------------- the five-year player context and the top-rated experience label (M-4257) ---
# NEW-B: `_build_five_year_player_context` ran its arc on the raw stored experience (so an in-season second-year with
# exp 1 read "Rookie Baseline Season") and on position labels the data does not carry (LEDG/REDG/MIKE/WILL/SAM were
# not DE/MLB/OLB, so an edge's primary average was 0 and he too read "Rookie Baseline Season"). NEW-C2:
# `get_top_rated_players` printed the raw `exp` number. Both read the shared rule now.
DOSSIER_FIXTURE = """
INSERT INTO league_state (id, current_season, current_week) VALUES (1, {s}, 18);
INSERT INTO teams (id, name, city, abbreviation, conference, division) VALUES
    (1, 'Alpha', 'Alpha City', 'ALP', 'AFC', 'AFC East'),
    (2, 'Beta',  'Beta City',  'BET', 'NFC', 'NFC East');
INSERT INTO players (id, player_name, full_name, rookie_season) VALUES
    (1, 'Vance',  'Rio Vance',         NULL),
    (2, 'Hutch',  'Aidan Hutchinson',  NULL),
    (3, 'Rook',   'First Year Rookie', {s}),
    (4, 'Parked', 'Parked Draftee',    NULL);
-- (exp, next exp, stamp) per player: Vance is an in-season second-year (1, no S+1 row), Hutchinson a veteran LEDG
-- (4/4), the rookie an in-season exp-0 (0, none, stamped) and the draftee parked on the S row (0/0).
INSERT INTO player_seasons (player_id, season, team_id, position, overall_rating, age, years_of_experience) VALUES
    (1, {s}, 1, 'QB',   86, 24, 1),
    (2, {s}, 2, 'LEDG', 88, 28, 4), (2, {n}, 2, 'LEDG', 88, 28, 4),
    (3, {s}, 1, 'WR',   70, 22, 0),
    (4, {s}, 2, 'WR',   68, 22, 0), (4, {n}, 2, 'WR', 68, 22, 0);
-- a prior season each for the two veterans, so the arc has a baseline to compare against
INSERT INTO player_seasons (player_id, season, team_id, position, overall_rating, age, years_of_experience) VALUES
    (1, {p}, 1, 'QB',   83, 23, 0),
    (2, {p}, 2, 'LEDG', 85, 27, 3);
INSERT INTO season_stats (season, player_name, player_id, team_id, position, pass_yards, pass_tds, interceptions) VALUES
    ({p}, 'Vance', 1, 1, 'QB', 3200, 25, 10),
    ({s}, 'Vance', 1, 1, 'QB', 2400, 18, 8);
INSERT INTO season_stat_general (season, player_id, team_id, position, games_played) VALUES
    ({p}, 1, 1, 'QB', 17), ({s}, 1, 1, 'QB', 15),
    ({p}, 2, 2, 'LEDG', 17), ({s}, 2, 2, 'LEDG', 14);
INSERT INTO season_stat_defense (season, player_id, team_id, position, tackles, sacks, tfl) VALUES
    ({p}, 2, 2, 'LEDG', 50, 11, 14),
    ({s}, 2, 2, 'LEDG', 40, 9, 12);
"""


@pytest.mark.integration
def test_the_five_year_context_is_never_a_rookie_baseline_for_a_non_rookie(monkeypatch):
    """M-4257 NEW-B: an in-season exp-1 quarterback with a prior line and an LEDG veteran are never "Rookie Baseline
    Season", and the position map reaches the edge's averages. Fails on `b4a695cf` (both read "Rookie Baseline
    Season": the exp <= 1 test and the unmapped LEDG)."""
    from newsroom import db_tools
    import psycopg
    name = _make_scratch()
    try:
        with psycopg.connect(_scratch_dsn(name)) as conn:
            with conn.cursor() as cur:
                cur.execute(DOSSIER_FIXTURE.format(s=SEASON, p=SEASON - 1, n=SEASON + 1))
            conn.commit()
        monkeypatch.setattr(db_tools, "db", type("DB", (), {"db_conn_info": _scratch_dsn(name)})())
        qb = json.loads(db_tools.get_player_season_stats.invoke("Rio Vance"))
        edge = json.loads(db_tools.get_player_season_stats.invoke("Aidan Hutchinson"))
        rookie = json.loads(db_tools.get_player_season_stats.invoke("First Year Rookie"))
        parked = json.loads(db_tools.get_player_season_stats.invoke("Parked Draftee"))
    finally:
        _drop_scratch(name)
    assert qb["experience"] == "second-year", qb["experience"]
    assert qb["career_arc_assessment"] != "Rookie Baseline Season", qb["career_arc_assessment"]
    assert "avg_pass_yds" in qb["five_year_per_season_averages"]
    # the LEDG veteran's line is read as an edge's: tackles and sacks, never the fall-through "no baseline"
    assert "avg_sacks" in edge["five_year_per_season_averages"], edge["five_year_per_season_averages"]
    assert edge["career_arc_assessment"] != "Rookie Baseline Season", edge["career_arc_assessment"]
    # the label still exists for the two players it describes, and only for them
    assert rookie["career_arc_assessment"] == "Rookie Baseline Season"
    assert parked["career_arc_assessment"] == "No Prior Baseline Recorded"


@pytest.mark.integration
def test_the_top_rated_tool_prints_the_shared_experience_label(monkeypatch):
    """M-4257 NEW-C2: `get_top_rated_players` printed the raw stored exp, so a real rookie after an offseason load
    read "exp 1" and a parked draftee "exp 0". It carries the shared label now, like the other writer tools. Fails
    on `b4a695cf`."""
    from newsroom import db_tools
    import psycopg
    name = _make_scratch()
    try:
        with psycopg.connect(_scratch_dsn(name)) as conn:
            with conn.cursor() as cur:
                cur.execute(DOSSIER_FIXTURE.format(s=SEASON, p=SEASON - 1, n=SEASON + 1))
            conn.commit()
        monkeypatch.setattr(db_tools, "db", type("DB", (), {"db_conn_info": _scratch_dsn(name)})())
        payload = json.loads(db_tools.get_top_rated_players(limit=10, season=SEASON))
    finally:
        _drop_scratch(name)
    lines = payload["players"]
    by_name = {line.split(" (ID")[0].split(". ", 1)[1]: line for line in lines}
    assert "second-year" in by_name["Rio Vance"], by_name["Rio Vance"]          # exp 1, no S+1 row
    assert "veteran (4 seasons in the league)" in by_name["Aidan Hutchinson"], by_name["Aidan Hutchinson"]
    assert "rookie (first league season)" in by_name["First Year Rookie"]
    assert "not yet in the league this season (incoming draftee)" in by_name["Parked Draftee"]
    assert "exp 1 " not in json.dumps(payload) and "exp 0 " not in json.dumps(payload)
