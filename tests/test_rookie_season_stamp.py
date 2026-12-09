"""NEW-1 Option 1 (M-4237): a finished season's row stops moving, and a player's first league season is stamped once.

Two halves:

* `engines/season_state.py` — the one "this season is over" test both loaders ask: a save snapshot at an offseason
  stop (`season.stage` OffSeason), or a league that has moved past the season or is in its offseason window
  (`engines.gm_trade_engine.league_window`: league week 23 with the Super Bowl COMPLETED, or week 24+).
* the real loaders on a scratch database built from `db/init_db.sql`, in the order a league actually runs:
  an in-season 2026 save load (the rookie is stamped 2026) -> the 2026 offseason save load carrying the coming
  class (the 2026 row keeps its team, age and experience, nothing is restamped, and the parked draftee is not
  stamped 2026) -> a 2027 in-season load (the draftee is stamped 2027) -> the 2027 offseason save load and a
  2027 roster capture (the 2027 row is frozen) -> a 2027 in-season roster capture (a trade still moves the team).
  The shared rule's SQL is then read back from the same database.

Fails on `44dd957a`: the offseason load overwrote the finished row's age, experience and team, there was no stamp,
and the rule read the advanced row as a second-year player.
"""
import csv
import os
import pathlib
import uuid

import pytest

from engines import rookie_rule
from engines import season_state

ROOT = pathlib.Path(__file__).resolve().parent.parent
ADMIN_DSN = os.environ.get("ADMIN_DATABASE_URL",
                           "host=localhost dbname=postgres user=postgres password=postgres")
S = 2026


# --------------------------------------------------------------------------- engines/season_state.py (unit) ---
class _Cur:
    def __init__(self, season=2026, week=1, super_bowl=False):
        self.state = (season, week)
        self.super_bowl = super_bowl
        self.calls = []

    def execute(self, sql, args=None):
        self.calls.append((sql, args))

    def fetchone(self):
        if "league_state" in self.calls[-1][0]:
            return self.state
        if "games" in self.calls[-1][0]:
            return (1,) if self.super_bowl else None
        return None


def test_a_snapshot_at_an_offseason_stop_reports_a_finished_season():
    offseason = {"season": {"calendar_year": 2026, "stage": "OffSeason", "week_type": "OffSeason"}}
    preseason = {"season": {"calendar_year": 2027, "stage": "PreSeason", "week_type": "PreSeason"}}
    in_season = {"season": {"calendar_year": 2026, "stage": "NFLSeason", "week_type": "RegularSeason"}}
    assert season_state.snapshot_is_offseason(offseason) is True
    assert season_state.snapshot_is_offseason(preseason) is False
    assert season_state.snapshot_is_offseason(in_season) is False
    assert season_state.snapshot_is_offseason({}) is False
    # only the season the snapshot itself reports is frozen by the snapshot's stage
    assert season_state.season_is_finished(_Cur(), 2026, offseason) is True
    assert season_state.season_is_finished(_Cur(), 2025, offseason) is True      # the league moved past 2025
    assert season_state.season_is_finished(_Cur(), 2027, offseason) is False     # the coming year is not finished


def test_the_league_state_is_the_fallback_for_a_capture_without_a_stage():
    assert season_state.league_season_is_finished(_Cur(2026, 24), 2026) is True          # an offseason stage week
    assert season_state.league_season_is_finished(_Cur(2026, 23, True), 2026) is True    # week 23, Super Bowl done
    assert season_state.league_season_is_finished(_Cur(2026, 23, False), 2026) is False  # week 23, not played yet
    assert season_state.league_season_is_finished(_Cur(2026, 12), 2026) is False         # in season
    assert season_state.league_season_is_finished(_Cur(2027, 1), 2026) is True           # moved on
    assert season_state.league_season_is_finished(_Cur(2026, 24), 2027) is False         # a year Madden has begun


def test_a_database_without_a_league_state_row_has_no_finished_season():
    class Empty(_Cur):
        def fetchone(self):
            return None
    assert season_state.league_season_is_finished(Empty(), 2026) is False


class _StateCur:
    """A cursor that answers the league_state read and records the statements run."""

    def __init__(self, row):
        self.row, self.calls = row, []

    def execute(self, sql, args=None):
        self.calls.append((sql, args))

    def fetchone(self):
        return self.row


def test_an_offseason_stop_moves_the_leagues_current_season_into_its_offseason():
    """M-4257 F1: with the Super Bowl capture skipped, league_state sat at week 18 and the SQL half of the rule
    counted the parked class as rookies. The load that records the stop moves the week instead."""
    moved = _StateCur((2026, 18))
    report = {}
    assert season_state.record_offseason_stop(moved, 2026, report) is True
    assert "UPDATE league_state" in moved.calls[-1][0] and moved.calls[-1][1] == (24,)
    assert report["league_state"] == "2026 week 18 -> 2026 week 24 (offseason stop)"
    # a week already in the offseason, another season and no league_state row leave it alone
    for row, season in [((2026, 24), 2026), ((2026, 25), 2026), ((2027, 5), 2026), (None, 2026),
                        ((2025, 12), 2026)]:
        cur = _StateCur(row)
        assert season_state.record_offseason_stop(cur, season) is False, row
        assert all("UPDATE" not in sql for sql, _ in cur.calls), row


# ------------------------------------------------------------------- the real loaders (scratch PostgreSQL) ---
def _dsn(name):
    return f"host=localhost dbname={name} user=postgres password=postgres connect_timeout=5"


def _make_scratch():
    import psycopg
    name = f"mu_scratch_stamp_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=3) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            conn.execute((ROOT / "db" / "init_db.sql").read_text())
    except Exception:
        _drop(name)
        raise
    return name


def _drop(name):
    import psycopg
    with psycopg.connect(ADMIN_DSN, autocommit=True, connect_timeout=3) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


TEAMS = 32                      # a roster capture refuses anything but the whole league
ROSTER_SIZE = 46                # inside load_capture.ROSTER_TEAMS_MIN..MAX


def _team_rows():
    return [(i, f"TEAM{i:02d}", f"City{i:02d}", f"T{i:02d}", "AFC" if i <= TEAMS // 2 else "NFC", "AFC East")
            for i in range(1, TEAMS + 1)]


def _snapshot(season, stage, week_type, week_index, players, franchise_year=None):
    return {
        "meta": {"game_year": 27},
        "season": {"calendar_year": season, "franchise_year": 0 if franchise_year is None else franchise_year,
                   "week_index": week_index, "week_type": week_type, "stage": stage},
        "teams": [{"team_index": i - 1, "short_name": f"T{i:02d}"} for i in range(1, TEAMS + 1)]
                 + [{"team_index": 32, "short_name": "FA"}],
        "games": [],
        "players": players,
    }


def _player(pgid, first, last, pos, team_index, age, years_pro, status="Signed", overall=80):
    return {"pgid": pgid, "row": pgid, "first_name": first, "last_name": last, "position": pos,
            "archetype": "WR_Slot" if pos == "WR" else "QB_FieldGeneral", "status": status,
            "team_index": team_index, "age": age, "years_pro": years_pro, "jersey": 9, "height_in": 74,
            "weight_lbs": 210, "dev_trait": "College_Star", "overall": overall,
            "ratings": {"Speed": 85, "Awareness": 80}, "game_stats": [], "season_stats": [],
            "contract": None, "injury": {"status": "Uninjured", "injured_reserve": False}}


def _write_roster(folder, season, cards):
    """roster_cards.csv + roster_list.csv for a whole league: `cards` are (team, first, last, pos, age, exp, ovr)
    and the league is filled to ROSTER_SIZE a team with generated players."""
    os.makedirs(folder, exist_ok=True)
    fields = ["team", "row", "first", "last", "number", "position", "age", "height", "weight", "experience",
              "dev", "archetype", "role", "card_png"]
    rows, listed = [], []
    for team in range(1, TEAMS + 1):
        mine = [c for c in cards if c[0] == team]
        # letters only: the matcher keys on letters, so a numeric suffix would make every filler row the same player
        filler = [(team, "Fill", f"Fill{chr(65 + k // 26)}{chr(65 + k % 26)}", "WR", 25, 3, 70)
                  for k in range(ROSTER_SIZE - len(mine))]
        for n, (team_i, first, last, pos, age, exp, ovr) in enumerate(mine + filler, 1):
            rows.append({"team": f"TEAM{team_i:02d}", "row": n, "first": first, "last": last, "number": n,
                         "position": pos, "age": age, "height": "6'2\"", "weight": 210, "experience": exp,
                         "dev": "Normal", "archetype": "WR_Slot", "role": "", "card_png": f"c{n}.png"})
            listed.append({"TEAM": f"TEAM{team_i:02d}", "NAME": f"{first[:1]}.{last}", "POS": pos, "OVR": ovr})
    with open(os.path.join(folder, "roster_cards.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(folder, "roster_list.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["TEAM", "NAME", "POS", "OVR"])
        w.writeheader()
        w.writerows(listed)


def _season_row(cur, name, season):
    cur.execute("""SELECT ps.team_id, ps.age, ps.years_of_experience, p.rookie_season, t.abbreviation
                   FROM players p JOIN player_seasons ps ON ps.player_id = p.id
                   LEFT JOIN teams t ON t.id = ps.team_id
                   WHERE p.full_name = %s AND ps.season = %s""", (name, season))
    return cur.fetchone()


def _is_rookie_sql(cur, name, season):
    cur.execute(f"""SELECT {rookie_rule.rookie_sql(cur="ps", nxt="nxt", ply="p")}
                    FROM player_seasons ps JOIN players p ON p.id = ps.player_id
                    {rookie_rule.rookie_join_sql(cur="ps", nxt="nxt")}
                    WHERE p.full_name = %s AND ps.season = %s""", (name, season))
    return cur.fetchone()[0]


@pytest.mark.integration
def test_a_finished_season_is_frozen_and_a_rookie_is_stamped_once(tmp_path):
    import psycopg
    from pipeline import load_save as ls
    from pipeline import load_capture as lc

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            cur = conn.cursor()
            cur.executemany("INSERT INTO teams (id, name, city, abbreviation, conference, division) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", _team_rows())
            cur.execute("INSERT INTO league_state (id, current_season, current_week) VALUES (1, 2026, 1)")

            # --- in season 2026: a real rookie at experience 0, and a veteran ------------------------------------
            in_season = _snapshot(S, "NFLSeason", "RegularSeason", 1, [
                _player(900001, "Real", "Rookie", "WR", 0, 22, 0),
                _player(900002, "Old", "Veteran", "WR", 1, 29, 6),
            ])
            rep = ls.load_snapshot(cur, in_season, season=S)
            assert rep["finished_season"] is False, rep
            assert rep["rookie_season_stamped"] == 1, rep
            assert _season_row(cur, "Real Rookie", S) == (1, 22, 0, S, "T01")
            assert _season_row(cur, "Old Veteran", S) == (2, 29, 6, None, "T02")

            # --- the 2026 offseason: Madden has rolled age/exp/roster into 2027, and the coming class is parked on
            #     2026. Age and experience must not move and nothing is restamped; the team stays live so the
            #     offseason league office sees his current roster (M-4245 NEW-H1, JR option (a)); the draftee must
            #     not be stamped ---
            offseason = _snapshot(S, "OffSeason", "OffSeason", 0, [
                _player(900001, "Real", "Rookie", "WR", 1, 23, 1),        # exp 1, a year older, "traded"
                _player(900002, "Old", "Veteran", "WR", 1, 30, 7),
                _player(900003, "Next", "Draftee", "WR", 0, 22, 0),       # the coming class, parked on the 2026 row
            ])
            rep = ls.load_snapshot(cur, offseason, season=S)
            assert rep["finished_season"] is True, rep
            assert rep["rookie_season_stamped"] == 0, rep
            assert _season_row(cur, "Real Rookie", S) == (2, 22, 0, S, "T02")        # age/exp frozen, team live
            assert _season_row(cur, "Old Veteran", S) == (2, 29, 6, None, "T02")
            assert _season_row(cur, "Next Draftee", S) == (1, 22, 0, None, "T01")    # a row, but no 2026 stamp

            # a second offseason stop changes nothing either (the 8 stops each load a save)
            rep = ls.load_snapshot(cur, offseason, season=S)
            assert _season_row(cur, "Real Rookie", S) == (2, 22, 0, S, "T02")

            # --- the window between the rollover and the first S+1 row: the parked draftee has no 2027 row yet, so
            #     the fallback alone cannot tell him from an S rookie; the award pool still excludes him because a
            #     statless row with no games never becomes a candidate (M-4175 defect 1) -------------------------
            from engines import award_candidates as ac
            for award in ("OROY", "DROY"):
                names = {c["name"] for c in ac.candidates(cur, S, award)}
                assert "Next Draftee" not in names, (award, names)

            # --- in season 2027: the rookie is second-year, the former draftee is the rookie --------------------
            in_2027 = _snapshot(2027, "NFLSeason", "RegularSeason", 1, [
                _player(900001, "Real", "Rookie", "WR", 1, 23, 1),
                _player(900002, "Old", "Veteran", "WR", 1, 30, 7),
                _player(900003, "Next", "Draftee", "WR", 0, 22, 0),
            ], franchise_year=1)
            rep = ls.load_snapshot(cur, in_2027, season=2027)
            assert rep["finished_season"] is False, rep
            assert rep["rookie_season_stamped"] == 1, rep
            assert _season_row(cur, "Next Draftee", 2027) == (1, 22, 0, 2027, "T01")
            assert _season_row(cur, "Real Rookie", 2027) == (2, 23, 1, S, "T02")     # his stamp is still 2026

            # --- an in-season save load still records a trade: the season in progress is not frozen -----------
            moved = _snapshot(2027, "NFLSeason", "RegularSeason", 5, [
                _player(900001, "Real", "Rookie", "WR", 0, 23, 1),
                _player(900003, "Next", "Draftee", "WR", 0, 22, 0),
            ], franchise_year=1)
            rep = ls.load_snapshot(cur, moved, season=2027)
            assert rep["finished_season"] is False, rep
            assert _season_row(cur, "Real Rookie", 2027) == (1, 23, 1, S, "T01")     # the trade landed

            # --- the 2027 offseason freezes the 2027 row's age and experience, and its team stays live ----------
            offseason_2027 = _snapshot(2027, "OffSeason", "OffSeason", 0, [
                _player(900001, "Real", "Rookie", "WR", 1, 24, 2),
                _player(900003, "Next", "Draftee", "WR", 0, 23, 1),
            ], franchise_year=1)
            rep = ls.load_snapshot(cur, offseason_2027, season=2027)
            assert rep["finished_season"] is True, rep
            assert _season_row(cur, "Real Rookie", 2027) == (2, 23, 1, S, "T02")      # age/exp frozen, team live
            assert _season_row(cur, "Next Draftee", 2027) == (1, 22, 0, 2027, "T01")

            # --- a roster capture during the offseason: the same freeze, from league_state rather than a stage ---
            cur.execute("UPDATE league_state SET current_week = 24")       # the offseason, as league_window reads it
            folder = str(tmp_path / "offseason_roster")
            _write_roster(folder, 2027, [(1, "Real", "Rookie", "WR", 24, 2, 80),
                                         (1, "Next", "Draftee", "WR", 23, 1, 80),
                                         (2, "Old", "Veteran", "WR", 30, 7, 80)])
            report = {}
            assert lc.load_roster(cur, folder, 2027, report) == TEAMS * ROSTER_SIZE
            assert report["finished_season"] is True, report
            assert _season_row(cur, "Real Rookie", 2027) == (1, 23, 1, S, "T01")     # age/experience frozen
            assert _season_row(cur, "Next Draftee", 2027) == (1, 22, 0, 2027, "T01")
            assert report["team_changes"] >= 1, report                               # his 2027 team is live

            # --- an in-season roster capture still records a trade, and updates age and experience --------------
            cur.execute("UPDATE league_state SET current_week = 1")
            folder = str(tmp_path / "in_season_roster")
            _write_roster(folder, 2027, [(2, "Real", "Rookie", "WR", 24, 1, 80),
                                         (1, "Next", "Draftee", "WR", 22, 0, 80),
                                         (2, "Old", "Veteran", "WR", 30, 7, 80)])
            report = {}
            assert lc.load_roster(cur, folder, 2027, report) == TEAMS * ROSTER_SIZE
            assert report["finished_season"] is False, report
            assert _season_row(cur, "Real Rookie", 2027) == (2, 24, 1, S, "T02")     # the trade landed
            assert report["team_changes"] >= 1, report

            # --- the shared rule, read back from the same database ------------------------------------------------
            assert _is_rookie_sql(cur, "Real Rookie", S) is True
            assert _is_rookie_sql(cur, "Next Draftee", S) is False       # a 2027 player parked on 2026
            assert _is_rookie_sql(cur, "Real Rookie", 2027) is False     # second-year
            assert _is_rookie_sql(cur, "Next Draftee", 2027) is True
            assert _is_rookie_sql(cur, "Old Veteran", S) is False
            cur.execute("""SELECT full_name, rookie_season FROM players
                           WHERE full_name IN ('Real Rookie', 'Next Draftee', 'Old Veteran')""")
            assert dict(cur.fetchall()) == {"Next Draftee": 2027, "Old Veteran": None, "Real Rookie": S}
    finally:
        _drop(name)


# --------------------------------------------------------------- M-4245 NEW-M1 / NEW-L2 / NEW-H1 (builder-181) ---
@pytest.mark.integration
def test_the_rollover_window_does_not_make_a_parked_draftee_a_rookie(tmp_path):
    """M-4245 NEW-M1: between the rollover and the first S+1 row an unstamped exp-0 draftee has no next-season row,
    so the neighbour formula alone calls him a rookie of S. Once this database holds any 2026 stamp and 2026 is
    over, both the SQL and the Python rule read him as not yet in the league. Fails on 3965ea07."""
    import psycopg
    from pipeline import load_save as ls

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            cur = conn.cursor()
            cur.executemany("INSERT INTO teams (id, name, city, abbreviation, conference, division) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", _team_rows())
            cur.execute("INSERT INTO league_state (id, current_season, current_week) VALUES (1, 2026, 1)")

            in_season = _snapshot(S, "NFLSeason", "RegularSeason", 1, [
                _player(910001, "Real", "Rookie", "WR", 0, 22, 0),
            ])
            assert ls.load_snapshot(cur, in_season, season=S)["rookie_season_stamped"] == 1
            assert _is_rookie_sql(cur, "Real Rookie", S) is True

            offseason = _snapshot(S, "OffSeason", "OffSeason", 0, [
                _player(910001, "Real", "Rookie", "WR", 1, 23, 1),
                _player(910003, "Parked", "Draftee", "WR", 0, 22, 0),     # the coming class on the 2026 row
            ])
            assert ls.load_snapshot(cur, offseason, season=S)["finished_season"] is True
            # the league really is in its offseason (the offseason stop moved league_state to 24, M-4257 F1)
            cur.execute("UPDATE league_state SET current_week = 24")
            assert _season_row(cur, "Parked Draftee", S)[2] == 0           # exp 0, no 2027 row, no stamp
            assert _is_rookie_sql(cur, "Parked Draftee", S) is False       # 3965ea07 reads True here
            assert _is_rookie_sql(cur, "Real Rookie", S) is True           # his stamp still answers

            ctx = rookie_rule.season_context(cur, S)
            assert ctx == {"stamped": True, "finished": True}, ctx
            assert rookie_rule.is_rookie(0, None, None, S, ctx) is False
            assert (rookie_rule.experience_label(0, None, None, S, ctx)
                    == "not yet in the league this season (incoming draftee)")
            assert rookie_rule.is_rookie(0, None, S, S, ctx) is True

            # the first 2027 row ends the window: the parked draftee is stamped 2027 and is 2027's rookie
            in_2027 = _snapshot(2027, "NFLSeason", "RegularSeason", 1, [
                _player(910001, "Real", "Rookie", "WR", 1, 23, 1),
                _player(910003, "Parked", "Draftee", "WR", 0, 22, 0),
            ], franchise_year=1)
            assert ls.load_snapshot(cur, in_2027, season=2027)["rookie_season_stamped"] == 1
            assert _is_rookie_sql(cur, "Parked Draftee", 2027) is True
            assert _is_rookie_sql(cur, "Parked Draftee", S) is False
    finally:
        _drop(name)


@pytest.mark.integration
def test_an_exp_0_free_agent_is_not_stamped_and_a_recorded_offseason_stage_freezes_a_capture(tmp_path):
    """M-4245 NEW-L2: only a rostered status stamps (an exp-0 free agent who never plays must not make the season
    his first), and a capture reads the stage the last save load recorded, so a league_state stuck before week 23
    cannot reopen the freeze. Fails on 3965ea07 (both halves)."""
    import psycopg
    from pipeline import load_save as ls
    from pipeline import load_capture as lc

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            cur = conn.cursor()
            cur.executemany("INSERT INTO teams (id, name, city, abbreviation, conference, division) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", _team_rows())
            cur.execute("INSERT INTO league_state (id, current_season, current_week) VALUES (1, 2026, 22)")

            in_season = _snapshot(S, "NFLSeason", "RegularSeason", 1, [
                _player(900011, "Never", "Plays", "WR", 32, 22, 0, status="FreeAgent"),
            ])
            rep = ls.load_snapshot(cur, in_season, season=S)
            assert rep["finished_season"] is False, rep
            assert rep["rookie_season_stamped"] == 0, rep
            cur.execute("SELECT rookie_season FROM players WHERE full_name = 'Never Plays'")
            assert cur.fetchone()[0] is None

            # the save load at the offseason recorded the stage and moved the league into its offseason week; a
            # league_state left stuck before week 23 cannot reopen the freeze (the recorded stage alone holds it)
            cur.execute("UPDATE league_state SET current_week = 22")
            offseason = _snapshot(S, "OffSeason", "OffSeason", 0, [
                _player(900012, "Still", "Rostered", "WR", 1, 29, 6),
            ])
            assert ls.load_snapshot(cur, offseason, season=S)["finished_season"] is True
            cur.execute("SELECT current_week FROM league_state WHERE id = 1")
            assert cur.fetchone()[0] == 24                     # M-4257 F1: the stop moved the league into its offseason
            cur.execute("UPDATE league_state SET current_week = 22")   # put it back to prove the recorded stage
            cur.execute("SELECT id FROM players WHERE full_name = 'Still Rostered'")
            pid = cur.fetchone()[0]
            cur.execute("INSERT INTO player_career_counters (season, week, stage, player_id, madden_table, counters, "
                        "games_played) VALUES (%s, -1, 'OFFSEASON', %s, 'CareerOffensiveStats', '{}', 0)", (S, pid))
            assert season_state.snapshot_offseason_recorded(cur, S) is True
            assert season_state.league_season_is_finished(cur, S) is True   # week 22 alone would say False

            folder = str(tmp_path / "stuck_roster")
            _write_roster(folder, S, [(2, "Still", "Rostered", "WR", 31, 8, 80)])
            report = {}
            assert lc.load_roster(cur, folder, S, report) == TEAMS * ROSTER_SIZE
            assert report["finished_season"] is True, report
            assert _season_row(cur, "Still Rostered", S) == (2, 29, 6, None, "T02")   # age/exp frozen, team live
    finally:
        _drop(name)


@pytest.mark.integration
def test_an_offseason_load_hands_the_league_office_the_live_roster(tmp_path):
    """M-4245 NEW-H1 (JR option (a)): a veteran who turns FreeAgent in an offseason save must leave the season-S
    roster the offseason engines read, so he is in the free-agent pool and not on a team for trade value. Fails on
    3965ea07 (frozen team: 0 of Madden's free agents leave)."""
    import psycopg
    from pipeline import load_save as ls
    from engines import transactions_engine as te
    from engines import trade_value as tv

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            cur = conn.cursor()
            cur.executemany("INSERT INTO teams (id, name, city, abbreviation, conference, division) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", _team_rows())
            cur.execute("INSERT INTO league_state (id, current_season, current_week) VALUES (1, 2026, 1)")

            in_season = _snapshot(S, "NFLSeason", "RegularSeason", 10, [
                _player(900021, "Expiring", "Veteran", "WR", 1, 29, 6),
                _player(900022, "Staying", "Veteran", "WR", 1, 28, 5),
            ])
            ls.load_snapshot(cur, in_season, season=S)
            cur.execute("SELECT id FROM players WHERE full_name = 'Expiring Veteran'")
            expiring = cur.fetchone()[0]
            fa_before = {p["id"] for p in te.free_agents(te.fetch_league(cur, S, S + 1))}
            assert expiring not in fa_before

            # the deal expired: Madden reports him a FreeAgent at the offseason, with the coming year's age/exp
            offseason = _snapshot(S, "OffSeason", "OffSeason", 0, [
                _player(900021, "Expiring", "Veteran", "WR", 32, 30, 7, status="FreeAgent"),
                _player(900022, "Staying", "Veteran", "WR", 1, 29, 6),
            ])
            assert ls.load_snapshot(cur, offseason, season=S)["finished_season"] is True
            assert _season_row(cur, "Expiring Veteran", S) == (None, 29, 6, None, None)   # age/exp frozen

            league = te.fetch_league(cur, S, S + 1)
            fa_after = {p["id"] for p in te.free_agents(league)}
            assert expiring in fa_after, "the expired veteran must be in the offseason free-agent pool"
            assert expiring not in tv.read_players(cur, S), "he must not be on a team for trade value"
            rostered = [p for p in league["players"].values() if p.get("team_id") == 2]
            assert expiring not in {p["id"] for p in rostered}
    finally:
        _drop(name)


# ------------------------------------------------------- M-4257 F1 / F2 (builder-182): the twins and the cut rookie ---
@pytest.mark.integration
def test_the_finished_season_twins_agree_when_the_super_bowl_load_is_skipped(tmp_path):
    """M-4257 F1: a capture set that went week 18 -> offseason never moved `league_state` past week 18, so
    `finished_season_sql` called the season unfinished while `league_season_is_finished` said it was over. The SQL
    rule then counted the coming class, parked on the finished season's rows, as its rookies (738 vs 327 on the
    p6reh3 replay). An offseason save load now records the stop, and both halves count the same rookies. Fails on
    `b4a695cf` (the SQL half counts the parked draftee)."""
    import psycopg
    from pipeline import load_save as ls

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            cur = conn.cursor()
            cur.executemany("INSERT INTO teams (id, name, city, abbreviation, conference, division) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", _team_rows())
            cur.execute("INSERT INTO league_state (id, current_season, current_week) VALUES (1, 2026, 1)")

            week18 = _snapshot(S, "NFLSeason", "RegularSeason", 17, [   # week_index 17 is week 18
                _player(920001, "Real", "Rookie", "WR", 0, 22, 0),
            ])
            assert ls.load_snapshot(cur, week18, season=S)["finished_season"] is False
            cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1")
            assert cur.fetchone() == (S, 18)

            # the Super Bowl load was skipped: the next save is the offseason stop, carrying the coming class
            offseason = _snapshot(S, "OffSeason", "OffSeason", 0, [
                _player(920001, "Real", "Rookie", "WR", 1, 23, 1),
                _player(920003, "Parked", "Draftee", "WR", 0, 22, 0),
            ])
            rep = ls.load_snapshot(cur, offseason, season=S)
            assert rep["finished_season"] is True, rep
            cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1")
            assert cur.fetchone() == (S, 24)          # the stop moved the league into its offseason

            # both halves of the rule agree, row by row and in total
            assert season_state.league_season_is_finished(cur, S) is True
            cur.execute(f"SELECT {season_state.finished_season_sql('ps.season')} FROM player_seasons ps "
                        "WHERE ps.season = %s LIMIT 1", (S,))
            assert cur.fetchone()[0] is True
            cur.execute("""SELECT p.full_name, ps.years_of_experience, nxt.years_of_experience, p.rookie_season
                           FROM player_seasons ps JOIN players p ON p.id = ps.player_id
                           LEFT JOIN player_seasons nxt ON nxt.player_id = ps.player_id
                                                     AND nxt.season = ps.season + 1
                           WHERE ps.season = %s""", (S,))
            rows = cur.fetchall()
            ctx = rookie_rule.season_context(cur, S)
            python = {row[0]: rookie_rule.is_rookie(row[1], row[2], row[3], S, ctx) for row in rows}
            cur.execute(f"""SELECT p.full_name FROM player_seasons ps JOIN players p ON p.id = ps.player_id
                            {rookie_rule.rookie_join_sql(cur="ps", nxt="nxt")}
                            WHERE ps.season = %s AND {rookie_rule.rookie_sql(cur="ps", nxt="nxt", ply="p")}""", (S,))
            sql = {r[0] for r in cur.fetchall()}
            assert python == {"Real Rookie": True, "Parked Draftee": False}, python
            assert sql == {n for n, is_rookie in python.items() if is_rookie}, (sql, python)
    finally:
        _drop(name)


@pytest.mark.integration
def test_an_exp_0_free_agent_with_games_in_the_season_is_stamped(tmp_path):
    """M-4257 F2: a rookie cut before the database's first stamping load was never stamped, so after the rollover he
    read "not yet in the league". An exp-0 FreeAgent whose own season line shows games in S is stamped; one with no
    games stays unstamped (that is a draftee parked on a roster row). Fails on `b4a695cf` (0 stamped)."""
    import psycopg
    from pipeline import load_save as ls

    name = _make_scratch()
    try:
        with psycopg.connect(_dsn(name), autocommit=True) as conn:
            cur = conn.cursor()
            cur.executemany("INSERT INTO teams (id, name, city, abbreviation, conference, division) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", _team_rows())
            cur.execute("INSERT INTO league_state (id, current_season, current_week) VALUES (1, 2026, 18)")

            cut = _player(930001, "Cut", "Rookie", "WR", 32, 22, 0, status="FreeAgent")
            cut["season_stats"] = [{"stats": {"SEAS_YEAR": 0, "GAMESPLAYED": 11}}]   # he played 11 games in S
            never = _player(930002, "Never", "Played", "WR", 32, 22, 0, status="FreeAgent")
            rep = ls.load_snapshot(cur, _snapshot(S, "NFLSeason", "RegularSeason", 18, [cut, never]), season=S)
            assert rep["finished_season"] is False, rep
            assert rep["rookie_season_stamped"] == 1, rep
            cur.execute("SELECT full_name, rookie_season FROM players WHERE madden_pgid IN (930001, 930002)")
            assert dict(cur.fetchall()) == {"Cut Rookie": S, "Never Played": None}
            assert _is_rookie_sql(cur, "Cut Rookie", S) is True
    finally:
        _drop(name)
