"""The season-aware rookie rule (M-4175 defect 5, M-4205 F1, M-4206 F4): `engines/rookie_rule.py`.

The unit half pins the rule's truth table, the SQL fragment the award engine actually runs, and the derivation of
`STAT_FIELDS` from `LINE_FIELDS` (M-4205 F3). The integration half runs the real `LINE_SQL` through
`engines.award_candidates.candidates()` on a scratch PostgreSQL built from `db/init_db.sql`, with the four players
the audit's acceptance names: a real rookie of a post-offseason season (exp 1 on his row and on next season's), a
draftee parked on a roster row (exp 0/0, no games, no stats), a veteran, and an in-season exp-0 rookie with no
next-season row. It fails on `533a03dd` (the real rookie is missing from the pool there).

Run the integration half: python3 -m pytest -m integration tests/test_award_rookie_rule.py
"""
import os
import pathlib
import uuid

import pytest

from engines import award_candidates as ac
from engines.rookie_rule import is_rookie, league_seasons, ROOKIE_JOIN_SQL, ROOKIE_SQL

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


def test_the_award_query_uses_the_shared_fragment():
    """The engine's rookie flag is the shared SQL, not a hand-kept `years_of_experience = 0` (M-4205 F1)."""
    assert ROOKIE_SQL.format(cur="ps", nxt="ps_next") in ac.LINE_SQL
    assert ROOKIE_JOIN_SQL.format(cur="ps", nxt="ps_next") in ac.LINE_SQL
    assert "years_of_experience = 0" not in ac.LINE_SQL


def test_stat_fields_are_derived_from_line_fields():
    """M-4205 F3: STAT_FIELDS is a view of LINE_FIELDS, so a new stat in LINE_SQL cannot be silently missed."""
    assert ac.STAT_FIELDS == ac.LINE_FIELDS[ac.LINE_FIELDS.index("pass_yards"):]
    assert len(ac.STAT_FIELDS) == 35
    assert ac.STAT_FIELDS[0] == "pass_yards" and ac.STAT_FIELDS[-1] == "sacks_allowed"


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
INSERT INTO players (id, player_name, full_name) VALUES
    (1, 'Real Rook',     'Real Rookie'),
    (2, 'Parked Rook',   'Parked Draftee'),
    (3, 'Old Vet',       'Veteran Player'),
    (4, 'Season Rook',   'In Season Rookie'),
    (5, 'Real Def',      'Real Defender');
-- season, player, team, position, ovr, years_of_experience  (the next-season row carries the offseason value)
INSERT INTO player_seasons (player_id, season, team_id, position, overall_rating, years_of_experience) VALUES
    (1, {s}, 1, 'WR', 80, 1), (1, {n}, 1, 'WR', 80, 1),
    (2, {s}, 1, 'WR', 70, 0), (2, {n}, 1, 'WR', 70, 0),
    (3, {s}, 2, 'WR', 85, 4), (3, {n}, 2, 'WR', 85, 4),
    (4, {s}, 1, 'WR', 75, 0),
    (5, {s}, 2, 'LEDG', 82, 1), (5, {n}, 2, 'LEDG', 82, 1);
INSERT INTO season_stat_general (season, player_id, team_id, position, games_played, downs_played) VALUES
    ({s}, 1, 1, 'WR', 17, 900),
    ({s}, 3, 2, 'WR', 17, 950),
    ({s}, 4, 1, 'WR', 17, 800),
    ({s}, 5, 2, 'LEDG', 16, 800);
INSERT INTO season_stats (season, player_name, player_id, team_id, position, receptions, rec_yards, rec_tds) VALUES
    ({s}, 'Real Rook',   1, 1, 'WR', 80, 1100, 8),
    ({s}, 'Old Vet',     3, 2, 'WR', 90, 1300, 11),
    ({s}, 'Season Rook', 4, 1, 'WR', 60, 700, 4);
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
        # the real 2026 rookies (exp 1 on both rows, and the in-season exp 0 one) are the pool;
        assert oroy_names == {"Real Rookie", "In Season Rookie"}, oroy_names
        assert droy_names == {"Real Defender"}, droy_names
        # the parked draftee (exp 0/0, no games, no stats) and the veteran are in neither pool
        assert "Parked Draftee" not in oroy_names | droy_names
        assert "Veteran Player" not in oroy_names | droy_names
        # every listed rookie has real production, and the order is the engine's base score
        assert oroy[0]["name"] == "Real Rookie"
        assert oroy[0]["games"] == 17 and droy[0]["games"] == 16
    finally:
        _drop_scratch(name)
