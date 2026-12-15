"""Combine position tryouts: the COMBINE event and the board move (pipeline/scouting_tryouts.py;
POSITION_TRYOUTS_PLAN.md §2.2-§2.3, U2).

Offline: an in-memory SQLite fixture with the scouting tables and a synthetic 2027-sized class (12 corners, 6
safeties). No PostgreSQL connection is opened.
"""
import json
import sqlite3

import pytest

from engines import scouting_events as sev
from engines import scouting_value as sv
from pipeline import scouting_tryouts as st

DRAFT_SEASON = 2027
STEP = 24

# One archetype per slot the rule uses: CB grade = Speed, SS grade = Tackle, FS grade = ZoneCoverage.
WEIGHTS = {
    "slots": {"CB": ["CB_Any"], "SS": ["SS_Any"], "FS": ["FS_Any"]},
    "archetypes": {
        "CB_Any": {"intercept": 0.0, "terms": {"Speed": [1.0, 0.0]}, "skills": ["Speed"]},
        "SS_Any": {"intercept": 0.0, "terms": {"Tackle": [1.0, 0.0]}, "skills": ["Tackle"]},
        "FS_Any": {"intercept": 0.0, "terms": {"ZoneCoverage": [1.0, 0.0]}, "skills": ["ZoneCoverage"]},
    },
}

# name, speed, weight, ovr, man, zone, tackle
CORNERS = [
    ("Corner A", 84, 178, 54, 76, 78, 70),   # slow -> candidate, FS 78
    ("Corner B", 85, 182, 56, 75, 60, 70),   # slow but man-heavy -> not
    ("Corner C", 87, 186, 57, 70, 72, 72),
    ("Corner D", 88, 190, 58, 70, 72, 72),
    ("Corner E", 89, 192, 59, 70, 72, 72),
    ("Corner F", 90, 194, 60, 70, 72, 72),
    ("Corner G", 90, 198, 61, 70, 72, 72),
    ("Corner H", 91, 202, 62, 70, 72, 85),   # heavy -> candidate, SS 85
    ("Corner I", 92, 206, 63, 68, 74, 76),   # heavy -> candidate, SS 76
    ("Corner J", 93, 208, 64, 70, 72, 72),   # heavy but above OVR cap
    ("Corner K", 94, 210, 65, 70, 72, 72),
    ("Corner L", 95, 214, 68, 70, 72, 72),
]
SAFETIES = [(f"Safety {chr(65 + i)}", 88, 204, 60) for i in range(6)]
EXPECTED_NAMES = ["Corner A", "Corner H", "Corner I"]

SCHEMA = """
CREATE TABLE players (id INTEGER PRIMARY KEY, player_name TEXT, madden_pgid INTEGER);
CREATE TABLE teams (id INTEGER PRIMARY KEY, abbreviation TEXT, name TEXT);
CREATE TABLE draft_prospects (
    id INTEGER PRIMARY KEY, draft_season INT, projected_pick INT, full_name TEXT, position TEXT,
    college TEXT, height_in INT, weight INT, age INT, ovr REAL, player_id INT, archetype TEXT
);
CREATE TABLE scout_runs (
    draft_season INT, step INT, season INT, week INT, stage INT, params TEXT, n_events INT,
    PRIMARY KEY (draft_season, step)
);
CREATE TABLE scout_prospects (
    id INTEGER PRIMARY KEY, draft_season INT, prospect_key TEXT, prospect_id INT,
    true_value REAL, true_rank INT, value_inputs TEXT, first_step INT, status TEXT, seed TEXT
);
CREATE TABLE scout_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, draft_season INT, step INT, prospect_key TEXT,
    kind TEXT CHECK (kind IN ('GAME', 'STORYLINE', 'DECLARE', 'AWARD', 'ALL_STAR', 'COMBINE',
                              'PRO_DAY', 'VISIT', 'MEDICAL', 'BUZZ')),
    team_id INT REFERENCES teams(id), payload TEXT, impact REAL, headline TEXT, blurb TEXT,
    text_source TEXT DEFAULT 'TEMPLATE' CHECK (text_source IN ('LLM', 'TEMPLATE')),
    seq INT DEFAULT 0,
    UNIQUE (draft_season, step, prospect_key, kind, seq),
    FOREIGN KEY (draft_season, step) REFERENCES scout_runs (draft_season, step) ON DELETE CASCADE
);
CREATE TABLE scout_prospect_ratings (
    draft_season INT, prospect_key TEXT, pgid INTEGER, ratings TEXT
);
CREATE TABLE player_attributes (
    id INTEGER PRIMARY KEY, player_id INT, season INT, overall_rating INT, ratings TEXT
);
CREATE TABLE gm_team_seasons (
    team_id INT, season INT, needs TEXT, PRIMARY KEY (team_id, season)
);
"""


def class_rows():
    """The synthetic class as (name, position, pick, weight, age, ovr, ratings, pgid)."""
    rows = []
    pick = 1
    pgid = 9000
    for name, speed, weight, ovr, man, zone, tackle in CORNERS:
        ratings = {"Speed": speed, "ManCoverage": man, "ZoneCoverage": zone, "Tackle": tackle}
        rows.append((name, "CB", pick, weight, 22, ovr, ratings, pgid))
        pick += 1
        pgid += 1
    for name, speed, weight, ovr in SAFETIES:
        ratings = {"Speed": speed, "ManCoverage": 65, "ZoneCoverage": 75, "Tackle": 80}
        rows.append((name, "S", pick, weight, 22, ovr, ratings, pgid))
        pick += 1
        pgid += 1
    return rows


def make_db(with_needs=True, with_scout_runs=True, rows=None):
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    rows = class_rows() if rows is None else rows
    true_values = {}
    for i, (name, position, pick, weight, age, ovr, ratings, pgid) in enumerate(rows, start=1):
        conn.execute("INSERT INTO players (id, player_name, madden_pgid) VALUES (?, ?, ?)",
                     (i, name, pgid))
        conn.execute("""INSERT INTO draft_prospects (id, draft_season, projected_pick, full_name, position,
                           college, height_in, weight, age, ovr, player_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (i, DRAFT_SEASON, pick, name, position, "STATE", 71, weight, age, ovr, i))
        key = sv.prospect_key(DRAFT_SEASON, name, position)
        conn.execute("""INSERT INTO scout_prospect_ratings (draft_season, prospect_key, pgid, ratings)
                        VALUES (?, ?, ?, ?)""", (DRAFT_SEASON, key, pgid, json.dumps(ratings)))
        v, inputs = sv.true_value(ovr, position, age)
        true_values[key] = v
        conn.execute("""INSERT INTO scout_prospects (id, draft_season, prospect_key, prospect_id, true_value,
                           true_rank, value_inputs, first_step, status, seed)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?)""",
                     (i, DRAFT_SEASON, key, i, v, 0, json.dumps(inputs), 4, f"seed{i}"))
    ranks = sv.true_ranks(true_values)
    for key, rank in ranks.items():
        conn.execute("UPDATE scout_prospects SET true_rank = ? WHERE draft_season = ? AND prospect_key = ?",
                     (rank, DRAFT_SEASON, key))
    conn.execute("INSERT INTO teams (id, abbreviation, name) VALUES (10, 'AAA', 'Alphas'), "
                 "(20, 'BBB', 'Betas'), (30, 'CCC', 'Gammas')")
    if with_scout_runs:
        conn.execute("INSERT INTO scout_runs (draft_season, step, season, week, stage, params, n_events) "
                     "VALUES (?, ?, ?, ?, ?, '{}', 0)", (DRAFT_SEASON, STEP, DRAFT_SEASON - 1, 24, 1))
    if with_needs:
        needs = {
            10: [{"group": "CB", "score": 9.0}],
            20: [{"group": "S", "score": 8.5}],
            30: [{"group": "S", "score": 3.0}],
        }
        for tid, value in needs.items():
            conn.execute("INSERT INTO gm_team_seasons (team_id, season, needs) VALUES (?, ?, ?)",
                         (tid, DRAFT_SEASON - 1, json.dumps(value)))
    conn.commit()
    return conn, conn.cursor()


def snapshot(conn):
    """Every table's rows, so a read-only test can prove nothing changed."""
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables}


def events(cur):
    cur.execute("""SELECT id, draft_season, step, prospect_key, kind, team_id, payload, headline, blurb,
                          text_source, seq
                   FROM scout_events WHERE draft_season = ? AND kind = 'COMBINE' ORDER BY id""", (DRAFT_SEASON,))
    cols = ("id", "draft_season", "step", "prospect_key", "kind", "team_id", "payload", "headline", "blurb",
            "text_source", "seq")
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def ranks(cur):
    cur.execute("SELECT prospect_key, true_rank FROM scout_prospects WHERE draft_season = ?", (DRAFT_SEASON,))
    return dict(cur.fetchall())


def test_combine_step_is_the_combine_phase():
    step = st.combine_step(DRAFT_SEASON)
    assert step == STEP == 24
    assert sev.phase(step) == "COMBINE"
    assert st.combine_step(2028) == step


def test_plan_finds_candidates_and_composition_and_writes_nothing():
    conn, cur = make_db()
    before = snapshot(conn)
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    assert set(p) == {"step", "rows", "candidates", "before", "after"}
    assert p["step"] == STEP
    assert len(p["rows"]) == 18
    assert all(r["ratings"] for r in p["rows"])
    assert [c["name"] for c in p["candidates"]] == EXPECTED_NAMES
    assert p["candidates"].total == 3 and p["candidates"].capped == 0
    assert p["before"]["CB"] == pytest.approx(12 / 18)
    assert p["before"]["S"] == pytest.approx(6 / 18)
    assert p["after"]["CB"] == pytest.approx(9 / 18)
    assert p["after"]["S"] == pytest.approx(9 / 18)
    assert snapshot(conn) == before


def test_record_apply_false_writes_nothing():
    conn, cur = make_db()
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    before = snapshot(conn)
    lines = []
    rep = st.record(cur, DRAFT_SEASON, p["step"], p["candidates"], apply=False, log=lines.append)
    assert rep == {"written": 0, "skipped_existing": 0, "moved": 0, "step": STEP}
    assert events(cur) == []
    assert snapshot(conn) == before
    assert lines == []


def test_record_apply_writes_events_payload_and_moves_the_board():
    conn, cur = make_db()
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    before_ranks = ranks(cur)
    key_a = sv.prospect_key(DRAFT_SEASON, "Corner A", "CB")
    key_l = sv.prospect_key(DRAFT_SEASON, "Corner L", "CB")
    assert before_ranks[key_a] == 18 and before_ranks[key_l] == 1
    runs_before = conn.execute("SELECT * FROM scout_runs ORDER BY 1, 2").fetchall()

    lines = []
    rep = st.record(cur, DRAFT_SEASON, p["step"], p["candidates"], apply=True, log=lines.append)
    conn.commit()
    assert rep == {"written": 3, "skipped_existing": 0, "moved": 3, "step": STEP}
    assert len(lines) == 3

    evs = events(cur)
    assert len(evs) == 3
    by_name = {c["name"]: c for c in p["candidates"]}
    for ev in evs:
        assert ev["draft_season"] == DRAFT_SEASON and ev["step"] == STEP and ev["kind"] == "COMBINE"
        assert ev["text_source"] == "TEMPLATE" and ev["seq"] == 0
        assert ev["team_id"] == 20                        # the Beta have the largest need at S
        payload = json.loads(ev["payload"])
        assert set(payload) == {"from_position", "to_position", "_ovr_before", "_ovr_after", "_reason",
                                "_thresholds", "_pgid", "_player_type", "team_id"}
        assert payload["from_position"] == "CB"
        assert payload["to_position"] in ("SS", "FS")
        assert payload["team_id"] == ev["team_id"] == 20
        assert payload["_thresholds"]["speed_floor"] == pytest.approx(85.2)
        assert payload["_thresholds"]["weight_floor"] == pytest.approx(200.4)
        assert payload["_thresholds"]["ovr_cap"] == pytest.approx(63.25)
        assert payload["_thresholds"]["n"] == 12
        name = next(n for n in by_name if sv.prospect_key(DRAFT_SEASON, n, "CB") == ev["prospect_key"])
        cand = by_name[name]
        assert payload["_ovr_before"] == cand["ovr_before"]
        assert payload["_ovr_after"] == cand["ovr_after"]
        assert payload["_reason"] == cand["reason"]
        assert payload["_pgid"] == cand["pgid"]
        assert payload["_player_type"] == cand["player_type"]
        assert name in ev["headline"] and name in ev["blurb"]
        assert "OVR" not in ev["headline"] and "OVR" not in ev["blurb"]

    # draft_prospects: the three candidates moved and took their new OVR; everybody else is unchanged.
    cur.execute("SELECT full_name, position, ovr FROM draft_prospects WHERE draft_season = ?", (DRAFT_SEASON,))
    board = {name: (pos, ovr) for name, pos, ovr in cur.fetchall()}
    assert board["Corner A"] == ("FS", 78)
    assert board["Corner H"] == ("SS", 85)
    assert board["Corner I"] == ("SS", 76)
    assert board["Corner B"] == ("CB", 56)
    assert board["Corner L"] == ("CB", 68)
    assert board["Safety A"] == ("S", 60)

    # scout_prospects: true_value moved with the new OVR/position and _rerank re-ordered true_rank.
    cur.execute("SELECT true_value, value_inputs FROM scout_prospects WHERE prospect_key = ?", (key_a,))
    tv, inputs = cur.fetchone()
    assert tv == pytest.approx(sv.true_value(78, "FS", 22)[0])
    assert json.loads(inputs)["position"] == "FS"
    after_ranks = ranks(cur)
    key_h = sv.prospect_key(DRAFT_SEASON, "Corner H", "CB")
    key_i = sv.prospect_key(DRAFT_SEASON, "Corner I", "CB")
    assert after_ranks[key_h] == 1
    assert after_ranks[key_a] == 2
    assert after_ranks[key_i] == 3
    assert after_ranks[key_l] == 4
    assert after_ranks[key_a] < before_ranks[key_a]

    # scout_runs is never touched.
    assert conn.execute("SELECT * FROM scout_runs ORDER BY 1, 2").fetchall() == runs_before


def test_a_second_run_writes_nothing():
    conn, cur = make_db()
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    st.record(cur, DRAFT_SEASON, p["step"], p["candidates"], apply=True, log=lambda *a: None)
    conn.commit()
    before = snapshot(conn)

    rep = st.record(cur, DRAFT_SEASON, p["step"], p["candidates"], apply=True, log=lambda *a: None)
    assert rep == {"written": 0, "skipped_existing": 3, "moved": 0, "step": STEP}
    assert snapshot(conn) == before
    assert len(events(cur)) == 3

    # The moved positions shift the class thresholds, so a fresh plan may propose another corner; the class's
    # existing tryout rows are the guard and the second plan+record still writes nothing.
    p2 = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    rep2 = st.record(cur, DRAFT_SEASON, p2["step"], p2["candidates"], apply=True, log=lambda *a: None)
    assert rep2 == {"written": 0, "skipped_existing": len(p2["candidates"]), "moved": 0, "step": STEP}
    assert snapshot(conn) == before


def test_an_existing_regular_combine_event_is_not_a_tryout_and_seq_avoids_it():
    conn, cur = make_db()
    key_a = sv.prospect_key(DRAFT_SEASON, "Corner A", "CB")
    cur.execute("""INSERT INTO scout_events (draft_season, step, prospect_key, kind, team_id, payload, headline,
                       blurb, text_source, seq)
                   VALUES (?, ?, ?, 'COMBINE', NULL, ?, 'Combine measurables', 'Ran drills', 'TEMPLATE', 0)""",
                (DRAFT_SEASON, STEP, key_a, json.dumps({"measurables": {"weight": 178}})))
    conn.commit()
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    rep = st.record(cur, DRAFT_SEASON, p["step"], p["candidates"], apply=True, log=lambda *a: None)
    conn.commit()
    assert rep["written"] == 3 and rep["skipped_existing"] == 0
    cur.execute("SELECT seq, payload FROM scout_events WHERE prospect_key = ? AND kind = 'COMBINE' ORDER BY seq",
                (key_a,))
    got = cur.fetchall()
    assert len(got) == 2 and [s for s, _ in got] == [0, 1]
    assert "from_position" in json.loads(got[1][1])

    rep2 = st.record(cur, DRAFT_SEASON, p["step"], p["candidates"], apply=True, log=lambda *a: None)
    assert rep2 == {"written": 0, "skipped_existing": 3, "moved": 0, "step": STEP}


def test_missing_team_needs_leave_team_id_none():
    conn, cur = make_db(with_needs=False)
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    rep = st.record(cur, DRAFT_SEASON, p["step"], p["candidates"], apply=True, log=lambda *a: None)
    conn.commit()
    assert rep["written"] == 3 and rep["written"] == len(p["candidates"])
    for ev in events(cur):
        assert ev["team_id"] is None
        assert json.loads(ev["payload"])["team_id"] is None


def test_class_with_no_candidates_writes_nothing():
    rows = []
    for i in range(6):
        speed = 90 + i
        ratings = {"Speed": speed, "ManCoverage": 70, "ZoneCoverage": 72, "Tackle": 72}
        # Every corner sits exactly on the class's 75th-percentile OVR cap: nothing is below it.
        rows.append((f"Fast Corner {chr(65 + i)}", "CB", i + 1, 178, 22, 70, ratings, 7000 + i))
    conn, cur = make_db(rows=rows)
    before = snapshot(conn)
    p = st.plan(cur, DRAFT_SEASON, weights=WEIGHTS)
    assert list(p["candidates"]) == []
    rep = st.record(cur, DRAFT_SEASON, p["step"], p["candidates"], apply=True, log=lambda *a: None)
    assert rep == {"written": 0, "skipped_existing": 0, "moved": 0, "step": STEP}
    assert snapshot(conn) == before
    assert conn.execute("SELECT count(*) FROM scout_events").fetchone()[0] == 0
