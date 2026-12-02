"""P5-11 shadow observability (docs/in_progress/P5_FEATURE_REPORTS_PLAN.md §2.3 items 1-2, §4, D5/D6):
`media_voters` ballots in shadow without a single `awards` write, the Week 19/22 trigger from
`run_weekly_engines` even on an articles-off run, and `scout_directors` counterfactual diffs recorded while the
live boards and reports stay exactly the directors=None write. Synthetic seasons, frozen fixtures and fake
cursors only; no DB, no LLM, no Madden.
"""
import csv
import json
import os
import re
from unittest import mock

import pytest

from engines import award_candidates as ac
from engines import scouting_boards as sb
from engines import scouting_engine as se
from newsroom import all_pro
from newsroom import award_ballots as ab
from pipeline import weekly_capture as wc

SEASON = 2026
AWARDS_SQL_WRITE = re.compile(r"\b(DELETE\s+FROM|INSERT\s+INTO|UPDATE)\s+awards\b", re.I)


# ------------------------------------------------------------------ media voters: shadow ballots ---

def award_candidates():
    """The six awards' candidates, shaped as engines/award_candidates.candidates returns them (no DB)."""
    positions = ["QB", "HB", "WR", "TE", "LEDG", "CB", "K", "P", "FS", "SS", "MIKE", "DT"]
    out = {}
    for award in ab.AWARDS:
        pool = []
        for i, pos in enumerate(positions):
            pool.append({"id": 100 + i, "name": f"Player {100 + i}", "team_id": 1 + (i % 8), "position": pos,
                         "metrics": {"production": 3.0 - 0.2 * i, "wins": 1.0 - 0.05 * i,
                                     "efficiency": 2.0 - 0.15 * i, "record_pace": 0.5}})
        out[award] = pool
    return out


def all_pro_candidates():
    """Every All-Pro slot's candidates: quota + 2 players each, distinct ids (no DB)."""
    out, pid = {}, 1000
    for slot, quota in all_pro.ALL_SLOT_QUOTAS.items():
        out[slot] = []
        for i in range(2 * quota + 2):
            pid += 1
            out[slot].append({"id": pid, "name": f"Pro {pid}", "team_id": 1 + (i % 8), "position": slot,
                              "base_score": 2.0 - 0.1 * i, "metrics": {"production": 1.2, "rating": 1.0}})
    return out


class BallotCursor:
    """The SQL `run_ballot_shadow` issues: savepoints, the switchboard read, to_regclass, the live `awards` read and
    the two upserts. Records every statement so a test can prove `awards` is only ever read."""

    def __init__(self, baseline=(), ready=True):
        self.baseline, self.ready = list(baseline), ready
        self.sql, self.executemany_calls = [], []
        self._last = (None, None)

    def execute(self, sql, params=None):
        self.sql.append((sql, params))
        self._last = (sql, params)

    def executemany(self, sql, rows):
        self.executemany_calls.append((sql, list(rows)))
        self._last = (sql, None)

    def fetchone(self):
        sql = self._last[0] or ""
        if "to_regclass" in sql:
            return (self.ready,)
        if "league_state" in sql:
            return (7,)
        return None

    def fetchall(self):
        sql = self._last[0] or ""
        if "FROM awards" in sql:
            return list(self.baseline)
        return []

    @property
    def award_writes(self):
        """Every statement (execute or executemany) that would DELETE, INSERT or UPDATE the live `awards` table."""
        return [s for s, _ in self.sql if AWARDS_SQL_WRITE.search(s or "")] + \
               [sql for sql, _ in self.executemany_calls if AWARDS_SQL_WRITE.search(sql or "")]


@pytest.fixture
def shadow_mode(monkeypatch):
    monkeypatch.setattr("personality.features.mode", lambda cur, league, feature: "shadow")
    monkeypatch.setattr(ac, "candidates", lambda cur, season, award: award_candidates()[award])
    monkeypatch.setattr(ac, "all_pro_candidates", lambda cur, season: all_pro_candidates())
    return "shadow"


def _shadow_call(cur, rows_sql):
    return next(rows for sql, rows in cur.executemany_calls if rows_sql in sql)


def test_run_ballot_shadow_writes_all_pro_ballots_and_shadow_winners(shadow_mode):
    cur = BallotCursor()
    res = ab.run_ballot_shadow(cur, SEASON, ab.SCOPE_ALL_PRO)
    assert res["scope"] == "ALL_PRO" and res["rows"] == 62
    ballots = _shadow_call(cur, "INSERT INTO award_ballots")
    assert len(ballots) == 20 * len(all_pro.ALL_SLOT_QUOTAS)
    assert {r[1] for r in ballots} == {"ALL_PRO:" + s for s in all_pro.ALL_SLOT_QUOTAS}
    assert all(r[4] == ab.BALLOT_VERSION and json.loads(r[3]) for r in ballots)
    rows = _shadow_call(cur, "INSERT INTO award_ballot_shadows")
    assert len(rows) == res["rows"] == 62
    assert {r[1] for r in rows} == {"ALL_PRO"}
    assert {r[2].split(":")[0] for r in rows} == set(ab.TEAM_LEVELS)
    assert all(r[4] and r[10] is None for r in rows)              # every selection has its shadow winner
    assert all(json.loads(r[11])["slot"] == r[6] for r in rows)   # the slot's whole vote, First and Second
    assert all(r[12] == ab.BALLOT_VERSION for r in rows)
    assert cur.award_writes == []                                 # the shadow path never writes `awards`


def test_run_ballot_shadow_writes_the_six_awards_and_differs_from_the_stored_winners(shadow_mode):
    cur = BallotCursor()
    res = ab.run_ballot_shadow(cur, SEASON, ab.SCOPE_AWARDS)
    assert res["scope"] == "AWARDS" and res["rows"] == 6
    assert len(_shadow_call(cur, "INSERT INTO award_ballots")) == 6 * 20
    rows = _shadow_call(cur, "INSERT INTO award_ballot_shadows")
    assert [r[2] for r in rows] == list(ab.AWARDS)
    assert all(r[10] is None for r in rows)                       # no `awards` row yet: differs unknown
    assert cur.award_writes == []

    # Second run with a baseline: MVP keeps the shadow winner (differs False) and OPOY does not (True).
    winners = {r[2]: r[3] for r in rows}
    other = next(c["id"] for c in award_candidates()["OPOY"] if str(c["id"]) != winners["OPOY"])
    with mock.patch("personality.features.mode", return_value="shadow"):
        cur2 = BallotCursor(baseline=[("MVP", None, int(winners["MVP"]), None),
                                      ("OPOY", None, int(other), None),
                                      ("COTY", None, None, 4242)])
        ab.run_ballot_shadow(cur2, SEASON, ab.SCOPE_AWARDS)
    rows2 = {r[2]: r for r in _shadow_call(cur2, "INSERT INTO award_ballot_shadows")}
    assert rows2["MVP"][9] == winners["MVP"] and rows2["MVP"][10] is False
    assert rows2["OPOY"][9] == str(other) and rows2["OPOY"][10] is True
    assert rows2["COTY"][9] == "4242" and rows2["COTY"][10] is True
    assert cur2.award_writes == []
    assert all(json.loads(rows2[a][11])[0]["points"] >= json.loads(rows2[a][11])[-1]["points"] for a in ab.AWARDS)


def test_run_ballot_shadow_is_idempotent_per_season_and_scope(shadow_mode):
    cur = BallotCursor()
    first = ab.run_ballot_shadow(cur, SEASON, ab.SCOPE_AWARDS)
    rows_a = _shadow_call(cur, "INSERT INTO award_ballot_shadows")
    second = ab.run_ballot_shadow(cur, SEASON, ab.SCOPE_AWARDS)
    rows_b = _shadow_call(cur, "INSERT INTO award_ballot_shadows")
    assert first["rows"] == second["rows"] == 6 and rows_a == rows_b
    upserts = [sql for sql, _ in cur.executemany_calls if "award_ballot_shadows" in sql]
    assert all("ON CONFLICT (season, scope, award_key) DO UPDATE" in sql for sql in upserts)
    assert cur.award_writes == []


@pytest.mark.parametrize("mode", ["off", "active"])
def test_run_ballot_shadow_does_nothing_outside_shadow(monkeypatch, mode):
    monkeypatch.setattr("personality.features.mode", lambda cur, league, feature: mode)
    cur = BallotCursor()
    assert ab.run_ballot_shadow(cur, SEASON, ab.SCOPE_AWARDS) is None
    assert cur.executemany_calls == [] and cur.award_writes == []


def test_run_ballot_shadow_skips_an_unmigrated_table(shadow_mode):
    cur = BallotCursor(ready=False)
    assert ab.run_ballot_shadow(cur, SEASON, ab.SCOPE_ALL_PRO) is None
    assert cur.executemany_calls == []


def test_run_ballot_shadow_rejects_an_unknown_scope(shadow_mode):
    with pytest.raises(ValueError):
        ab.run_ballot_shadow(BallotCursor(), SEASON, "FIRST_TEAM")


def test_the_pure_compute_halves_write_nothing(shadow_mode):
    cur = BallotCursor()
    awards = ab.compute_awards(cur, SEASON)
    all_pro_res = ab.compute_all_pro(cur, SEASON)
    assert set(awards) == {"tallies", "candidates", "ballots"} and set(all_pro_res) == {"teams", "candidates",
                                                                                        "ballots"}
    assert {r["id"] for r in all_pro_res["teams"]["first"]["QB"]} <= {c["id"] for c in all_pro_candidates()["QB"]}
    assert cur.executemany_calls == [] and cur.award_writes == []


# --------------------------------------------------------- media voters: the Week 19 / 22 trigger ---

class VoterCursor:
    """The reads `step_media_voters` makes: to_regclass for the two tables, the completed-game count and the
    already-recorded (season, scope) checks."""

    def __init__(self, ready=True, games=272, recorded=()):
        self.ready, self.games, self.recorded = ready, games, set(recorded)
        self.sql, self._last = [], (None, None)

    def execute(self, sql, params=None):
        self.sql.append((sql, params))
        self._last = (sql, params)

    def fetchone(self):
        sql, params = self._last
        if "to_regclass" in sql:
            return (self.ready,)
        if "count(*)" in sql:
            return (self.games,)
        if "FROM award_ballot_shadows" in sql:
            return (1,) if params[1] in self.recorded else None
        return None


class VoterConn:
    def __init__(self, cur):
        self.cur, self.commits, self.rollbacks = cur, 0, 0

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.commit()
        return False


@pytest.fixture
def scopes_run(monkeypatch):
    """Patch psycopg.connect and the ballot run; returns (calls, opened)."""
    calls = []
    state = {"cur": VoterCursor(), "mode": "shadow"}

    def fake_connect(dsn, *args, **kwargs):
        state["conn"] = VoterConn(state["cur"])
        return state["conn"]
    import psycopg
    monkeypatch.setattr(psycopg, "connect", fake_connect)
    monkeypatch.setattr(ab, "feature_mode", lambda cur: state["mode"])
    monkeypatch.setattr(ab, "run_ballot_shadow",
                        lambda cur, season, scope, voters=None: calls.append((season, scope)) or
                        {"scope": scope, "rows": 6, "ballots": 120})
    return calls, state


def test_step_media_voters_runs_all_pro_from_week_19_and_the_awards_from_week_22(scopes_run):
    calls, state = scopes_run
    assert wc.step_media_voters(SEASON, week=18) == []
    assert calls == []
    assert wc.step_media_voters(SEASON, week=19) == ["ALL_PRO"]
    assert calls == [(SEASON, "ALL_PRO")]
    calls.clear()
    assert wc.step_media_voters(SEASON, week=22) == ["ALL_PRO", "AWARDS"]
    assert calls == [(SEASON, "ALL_PRO"), (SEASON, "AWARDS")]


def test_step_media_voters_is_idempotent_per_season_and_scope(scopes_run):
    calls, state = scopes_run
    state["cur"].recorded = {"ALL_PRO", "AWARDS"}
    assert wc.step_media_voters(SEASON, week=23) == []
    assert calls == []
    state["cur"].recorded = {"ALL_PRO"}
    assert wc.step_media_voters(SEASON, week=22) == ["AWARDS"]
    assert calls == [(SEASON, "AWARDS")]


def test_step_media_voters_reads_the_league_week_when_none_is_given(scopes_run, monkeypatch):
    calls, _ = scopes_run
    monkeypatch.setattr(wc, "league_state", lambda: (SEASON, 22))
    assert wc.step_media_voters(SEASON) == ["ALL_PRO", "AWARDS"]
    assert calls == [(SEASON, "ALL_PRO"), (SEASON, "AWARDS")]


@pytest.mark.parametrize("mode", ["off", "active"])
def test_step_media_voters_leaves_off_and_active_on_todays_path(scopes_run, mode):
    calls, state = scopes_run
    state["mode"] = mode
    assert wc.step_media_voters(SEASON, week=22) == []
    assert calls == []


def test_step_media_voters_skips_without_the_migration_or_completed_games(scopes_run):
    calls, state = scopes_run
    state["cur"].ready = False
    assert wc.step_media_voters(SEASON, week=22) == []
    state["cur"].ready, state["cur"].games = True, 0
    assert wc.step_media_voters(SEASON, week=22) == []
    assert calls == []


def test_step_media_voters_kill_switch_and_failures_only_log(scopes_run, monkeypatch):
    calls, _ = scopes_run
    monkeypatch.setenv(wc.MEDIA_VOTERS_ENV, "off")
    assert wc.step_media_voters(SEASON, week=22) == []
    monkeypatch.delenv(wc.MEDIA_VOTERS_ENV)
    logs = []
    monkeypatch.setattr(wc, "log", logs.append)

    def boom(dsn, *a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr("psycopg.connect", boom)
    assert wc.step_media_voters(SEASON, week=22) == []
    assert any("Media voters skipped" in line and "db down" in line for line in logs)
    assert calls == []


def test_run_weekly_engines_triggers_the_media_voters_step_without_articles(monkeypatch):
    """`--no-articles` never reaches `step_articles`, but Step 7 (this function) still runs: the shadow ballots are
    wired there, after the regular engines, in the weekly/playoff/postgame modes only."""
    seen = []
    for name in ("step_engines", "step_gm", "step_inbox", "step_street_fa", "step_scouting", "step_season_archive",
                 "step_gm_hot_seat", "step_coach_hot_seat", "step_media_voters"):
        monkeypatch.setattr(wc, name, lambda season, _n=name: seen.append(_n))
    wc.run_weekly_engines(SEASON, mode="playoff", log_fn=lambda m: None)
    assert seen.index("step_media_voters") == seen.index("step_coach_hot_seat") + 1
    seen.clear()
    wc.run_weekly_engines(SEASON, mode="postgame", log_fn=lambda m: None)
    assert "step_media_voters" in seen
    seen.clear()
    wc.run_weekly_engines(SEASON, mode="games", log_fn=lambda m: None)
    assert "step_media_voters" not in seen


# ------------------------------------------------------------- scout directors: shadow diff rows ---
FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "draft_class_2037.csv")
DIRECTORS = [{"scout_id": 1, "team_id": 5, "name": "Al Director", "lens": "TAPE", "traits": ["TAPE_GRINDER"]},
             {"scout_id": 2, "team_id": 6, "name": "Bo Director", "lens": "FLOOR", "traits": ["FLOOR_SEEKER"]}]


def load_class():
    with open(FIXTURE) as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for k in ("id", "age", "ovr", "projected_pick", "height_in", "weight"):
            r[k] = int(r[k]) if r[k] not in ("", None) else None
    return se.build_class(rows, 2037, 4)


_STEP_21 = []


def step_21():
    """(class, consensus at step 21) once per test session: the seeded 2037 chain is deterministic but not cheap."""
    if not _STEP_21:
        cls = load_class()
        _STEP_21.append((cls, se.chain(cls, 4, 21, 2037)[21]))
    return _STEP_21[0]


@pytest.fixture
def extras_cursor():
    cur = mock.MagicMock()
    cur.fetchall.return_value = [(5, "AAA", "Alphas"), (6, "BBB", "Betas")]
    return cur


def run_extras(cur, step_21, mode=None, directors=None, dry_run=False, editions=None):
    cls, cons = step_21
    out = {"cls": cls, "cons": cons, "events": {}, "first_step": 4}
    if dry_run:
        out["dry_run"] = True
    if directors is not None:
        out["directors"], out["directors_mode"] = directors, mode
    ctxs = {tid: sb.team_context({"team_id": tid, "needs": []}) for tid in (5, 6)}
    signals = {p["key"]: {"athleticism": 60.0 + (i % 30), "production": 50.0 + (i % 40),
                          "flags": ["CONSISTENCY"] if i % 7 == 0 else [], "volatility": 0.1 * (i % 5)}
               for i, p in enumerate(cls)}

    def fake_edition(cls_, cons_, events, ratings, uids, step, first_step, draft_season, vols, directors=None,
                     team_keys=None, signals=None):
        editions.append({"directors": directors, "team_keys": team_keys})
        return [{"prospect_key": p["key"], "grade": 80.0, "team_id": None, "prospect_uid": p["key"],
                 "edition": "BOWLS"} for p in cls_[:40]]

    with mock.patch.object(se, "team_contexts", return_value=ctxs), \
         mock.patch.object(se, "stored_visits", return_value={}), \
         mock.patch.object(se, "volatility", return_value={}), \
         mock.patch.object(se, "_user_teams", return_value=[]), \
         mock.patch("engines.prospect_ids.class_ids", return_value={}), \
         mock.patch("engines.scouting_reports.load_ratings", return_value={}), \
         mock.patch("engines.scouting_reports.director_signals", return_value=signals), \
         mock.patch("engines.scouting_reports.build_edition", side_effect=fake_edition):
        se.default_extras(cur, out, 21, 2036)
    return out


def shadow_rows(cur):
    return [call.args[1] for call in cur.executemany.call_args_list
            if call.args and "scout_director_shadows" in (call.args[0] or "")]


def test_shadow_directors_keep_the_live_boards_and_reports_neutral(extras_cursor):
    neutral = run_extras(extras_cursor, step_21(), editions=[])
    editions = []
    shadow = run_extras(extras_cursor, step_21(), mode="shadow", directors=DIRECTORS, editions=editions)
    assert shadow["boards"] == neutral["boards"]                       # scout_team_boards is untouched
    assert shadow["reports"] == neutral["reports"]                     # scout_reports is untouched
    assert editions[-1]["directors"] is None and editions[-1]["team_keys"] is None
    rows = shadow_rows(extras_cursor)
    assert len(rows) == 1 and len(rows[0]) == 2                        # one row per team, one executemany
    by_team = {r[2]: r for r in rows[0]}
    assert set(by_team) == {5, 6}
    assert {r[10] for r in rows[0]} == {"TAPE", "FLOOR"}               # the lens the lean applied
    assert all(r[0] == 2037 and r[1] == 21 for r in rows[0])
    assert any(r[3] > 0 for r in rows[0])                              # rank shifts were computed
    assert all(r[7] > 0 for r in rows[0])                              # reports the lean would have moved
    assert all(r[8] is not None and 0 < r[8] <= 0.5 for r in rows[0])  # |board_bias| <= MAX_BIAS


def test_active_directors_still_lean_the_live_board_and_record_no_shadow(extras_cursor):
    neutral = run_extras(extras_cursor, step_21(), editions=[])
    editions = []
    active = run_extras(extras_cursor, step_21(), mode="active", directors=DIRECTORS, editions=editions)
    assert active["boards"] != neutral["boards"]
    assert editions[-1]["directors"] and len(editions[-1]["directors"]) == 2
    assert shadow_rows(extras_cursor) == []


def test_a_dry_run_records_no_director_shadows(extras_cursor):
    run_extras(extras_cursor, step_21(), mode="shadow", directors=DIRECTORS, dry_run=True, editions=[])
    assert shadow_rows(extras_cursor) == []


def test_an_unmigrated_shadow_table_is_skipped_silently(extras_cursor):
    extras_cursor.fetchone.return_value = (False,)
    out = run_extras(extras_cursor, step_21(), mode="shadow", directors=DIRECTORS, editions=[])
    assert out["boards"] and shadow_rows(extras_cursor) == []


def test_director_shadow_row_measures_rank_moves_and_turnover():
    neutral = [(f"k{i}", 0.0, 0.0, 0.0, 0.0) for i in range(120)]
    leaned = list(neutral)
    leaned[0], leaned[1] = neutral[1], neutral[0]                      # two players swap 1st and 2nd
    leaned[30], leaned[40] = neutral[40], neutral[30]                  # one enters the top 32, one leaves it
    row = se.director_shadow_row(2037, 21, 5, "TAPE", neutral, leaned, [0.1, 0.3], None)
    assert row[:3] == (2037, 21, 5)
    assert row[3] == 10 and row[4] == pytest.approx((1 + 1 + 10 + 10) / 120, abs=1e-3)
    assert row[5] == 2 and row[6] == 0                                 # the top-32 window turned over once
    assert row[7] is None                                              # no report edition: not measured
    assert row[8] == 0.3 and row[9] == 0.2 and row[10] == "TAPE"


# ------------------------------------------------- real PostgreSQL: the PK, the baseline, the rollback ---
# The audit's F1, F5 and F6 are exactly the bugs a fake cursor hides: a duplicate primary key, a baseline that
# arrives after the step, and a transaction rollback across scopes. These tests build a `mu_scratch_p5fix_*`
# database from db/init_db.sql (never a franchise database), then use the real driver and the real tables.

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PG_CONTAINER = "madden-db"


def _psql(*args, stdin=None):
    import subprocess
    try:
        return subprocess.run(["docker", "exec", "-i", PG_CONTAINER, "psql", "-U", "postgres", *args],
                              input=stdin, capture_output=True)
    except FileNotFoundError:                                          # no docker on this machine
        return None


@pytest.fixture(scope="module")
def pg():
    """A fresh mu_scratch_p5fix_* database from db/init_db.sql, dropped at the end; skipped without Postgres."""
    import uuid
    name = f"mu_scratch_p5fix_{uuid.uuid4().hex[:10]}"
    out = _psql("-c", f'CREATE DATABASE "{name}"')
    if out is None or out.returncode != 0:
        pytest.skip(f"no Postgres container {PG_CONTAINER} for the real-database tests")
    loaded = _psql("-d", name, "-v", "ON_ERROR_STOP=1", stdin=open(os.path.join(ROOT, "db", "init_db.sql"), "rb").read())
    if loaded.returncode != 0:
        _psql("-c", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        pytest.skip(f"db/init_db.sql did not load into {name}")
    psycopg = pytest.importorskip("psycopg")
    dsn = f"host=localhost dbname={name} user=postgres password=postgres"
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("INSERT INTO league_state (id, current_season, madden_league_id) VALUES (1, 2026, 777)")
        conn.execute("INSERT INTO personality_feature_modes (league_id, feature, mode, version, set_by) "
                     "VALUES (777, 'media_voters', 'shadow', 'v1', 'test')")
        conn.execute("INSERT INTO teams (id, name, abbreviation) VALUES (1, 'Alpha', 'AAA'), (2, 'Beta', 'BBB')")
        conn.execute("INSERT INTO games (season, week, home_team_id, away_team_id, status) "
                     "VALUES (2026, 1, 1, 2, 'COMPLETED')")
    yield dsn
    _psql("-c", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def clean_ballot_tables(pg):
    """Each real-database ballot test starts from no shadow rows, no ballots and no `awards` baseline."""
    psycopg = pytest.importorskip("psycopg")
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute("TRUNCATE award_ballot_shadows, award_ballots, awards")
        conn.execute("DELETE FROM players WHERE id >= 10000")
    return pg


def _synthetic_all_pro():
    """The 62 All-Pro selections and 20 ballots, shaped as compute_all_pro returns them, with candidates for the
    names map. Ids are synthetic; no `players` row is needed for a shadow winner."""
    first, second, candidates, ballots = {}, {}, {}, []
    pid = 10_000
    for team in (first, second):
        for slot, quota in all_pro.ALL_SLOT_QUOTAS.items():
            candidates[slot] = candidates.get(slot) or []
            team[slot] = []
            for n in range(quota):
                pid += 1
                candidates[slot].append({"id": pid, "name": f"{slot} {pid}", "team_id": 1 + (pid % 8),
                                         "position": slot})
                team[slot].append({"id": pid, "votes": 20 - n})
    for v in range(20):
        ballots.append({"voter": f"V{v}", "slots": {slot: [e["id"] for e in team[slot]]
                                                    for team in (first, second) for slot in all_pro.ALL_SLOT_QUOTAS}})
    return {"candidates": candidates, "teams": {"first": first, "second": second}, "ballots": ballots}


def _run_all_pro(monkeypatch, dsn, res):
    psycopg = pytest.importorskip("psycopg")
    monkeypatch.setattr(ab, "compute_all_pro", lambda cur, season, voters=None: res)
    conn = psycopg.connect(dsn)
    cur = conn.cursor()
    out = ab.run_ballot_shadow(cur, SEASON, ab.SCOPE_ALL_PRO)
    conn.commit()
    return conn, cur, out


def test_real_db_f1_all_pro_stores_62_rows_with_distinct_selections(clean_ballot_tables, monkeypatch):
    res = _synthetic_all_pro()
    conn, cur, out = _run_all_pro(monkeypatch, clean_ballot_tables, res)
    try:
        assert out == {"scope": "ALL_PRO", "rows": 62, "ballots": 20 * len(all_pro.ALL_SLOT_QUOTAS)}
        cur.execute("SELECT count(*) FROM award_ballot_shadows WHERE season = %s AND scope = 'ALL_PRO'", (SEASON,))
        assert cur.fetchone()[0] == 62 == out["rows"]
        # Three First-Team WR selections survive on three distinct keys and three distinct winners.
        cur.execute("SELECT award_key, winner_id FROM award_ballot_shadows WHERE season = %s AND scope = 'ALL_PRO' "
                    "AND award_key LIKE %s ORDER BY award_key", (SEASON, "First Team All-Pro:WR:%"))
        rows = cur.fetchall()
        assert len(rows) == 3 and len({r[0] for r in rows}) == 3 and len({r[1] for r in rows}) == 3
        assert [r[0] for r in rows] == [f"First Team All-Pro:WR:{n}" for n in (1, 2, 3)]
        # A replay replaces the same keys: still 62, never 124.
        again = ab.run_ballot_shadow(cur, SEASON, ab.SCOPE_ALL_PRO)
        conn.commit()
        assert again["rows"] == 62
        cur.execute("SELECT count(*) FROM award_ballot_shadows WHERE season = %s AND scope = 'ALL_PRO'", (SEASON,))
        assert cur.fetchone()[0] == 62
    finally:
        conn.close()


def test_real_db_f1_all_pro_diff_is_order_independent(clean_ballot_tables, monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    res = _synthetic_all_pro()
    first_wr = [e["id"] for e in res["teams"]["first"]["WR"]]
    conn = psycopg.connect(clean_ballot_tables)
    cur = conn.cursor()
    # Three real baseline WRs, stored in a different order from the shadow tally, under two team-less players.
    for pid in first_wr:
        cur.execute("INSERT INTO players (id, player_name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (pid, f"Baseline WR {pid}"))
    for pid in reversed(first_wr):
        cur.execute("INSERT INTO awards (season, award_type, position, player_id, player_name) "
                    "VALUES (%s, 'First Team All-Pro', 'WR', %s, %s)", (SEASON, pid, f"Baseline WR {pid}"))
    conn.commit()
    monkeypatch.setattr(ab, "compute_all_pro", lambda cur_, season, voters=None: res)
    out = ab.run_ballot_shadow(cur, SEASON, ab.SCOPE_ALL_PRO)
    conn.commit()
    try:
        assert out["rows"] == 62
        cur.execute("SELECT award_key, differs, baseline_winner_id FROM award_ballot_shadows "
                    "WHERE season = %s AND scope = 'ALL_PRO' AND award_key LIKE %s ORDER BY award_key",
                    (SEASON, "First Team All-Pro:WR:%"))
        rows = cur.fetchall()
        assert [r[1] for r in rows] == [False, False, False]            # every shadow WR is one of the three
        assert {r[2] for r in rows} == {str(pid) for pid in first_wr}
    finally:
        conn.close()


def test_real_db_f5_a_later_ingest_fills_the_all_pro_baseline(clean_ballot_tables, monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    from pipeline import load_capture
    res = _synthetic_all_pro()
    monkeypatch.setattr(ab, "compute_all_pro", lambda cur, season, voters=None: res)
    monkeypatch.setattr(load_capture, "DSN", clean_ballot_tables)
    # Week 19: no `awards` baseline exists yet, so every row is recorded with differs NULL.
    assert wc.step_media_voters(SEASON, week=19) == ["ALL_PRO"]
    conn = psycopg.connect(clean_ballot_tables)
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM award_ballot_shadows WHERE season = %s AND differs IS NULL", (SEASON,))
    assert cur.fetchone()[0] == 62
    # Step 8 of the same week writes the All-Pro article's baseline, after the shadow step ran.
    first_wr = [e["id"] for e in res["teams"]["first"]["WR"]]
    for pid in first_wr:
        cur.execute("INSERT INTO players (id, player_name) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (pid, f"Baseline WR {pid}"))
        cur.execute("INSERT INTO awards (season, award_type, position, player_id, player_name) "
                    "VALUES (%s, 'First Team All-Pro', 'WR', %s, %s)", (SEASON, pid, f"Baseline WR {pid}"))
    conn.commit()
    conn.close()
    # Week 20: the scope is no longer due, so only the baseline refresh can fill it.
    assert wc.step_media_voters(SEASON, week=20) == []
    conn = psycopg.connect(clean_ballot_tables)
    cur = conn.cursor()
    cur.execute("SELECT award_key, differs, baseline_winner_id FROM award_ballot_shadows "
                "WHERE season = %s AND scope = 'ALL_PRO' AND award_key LIKE %s", (SEASON, "First Team All-Pro:WR:%"))
    rows = cur.fetchall()
    assert len(rows) == 3 and all(r[1] is False for r in rows) and all(r[2] is not None for r in rows)
    cur.execute("SELECT count(*) FROM award_ballot_shadows WHERE season = %s AND scope = 'ALL_PRO' "
                "AND differs IS NULL", (SEASON,))
    assert cur.fetchone()[0] == 62 - 3                                  # only the untouched slots stay NULL
    conn.close()


def test_real_db_f6_an_awards_failure_keeps_the_all_pro_rows(clean_ballot_tables, monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    from pipeline import load_capture
    res = _synthetic_all_pro()
    real = ab.run_ballot_shadow

    def flaky(cur, season, scope, voters=None):
        if scope == ab.SCOPE_AWARDS:
            raise RuntimeError("AWARDS forced to fail")
        return real(cur, season, scope, voters)

    monkeypatch.setattr(ab, "run_ballot_shadow", flaky)
    monkeypatch.setattr(ab, "compute_all_pro", lambda cur, season, voters=None: res)
    monkeypatch.setattr(load_capture, "DSN", clean_ballot_tables)
    assert wc.step_media_voters(SEASON, week=22) == ["ALL_PRO"]
    conn = psycopg.connect(clean_ballot_tables)
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM award_ballot_shadows WHERE season = %s AND scope = 'ALL_PRO'", (SEASON,))
    assert cur.fetchone()[0] == 62                                      # the AWARDS rollback did not reach it
    cur.execute("SELECT count(*) FROM award_ballot_shadows WHERE season = %s AND scope = 'AWARDS'", (SEASON,))
    assert cur.fetchone()[0] == 0
    conn.close()
