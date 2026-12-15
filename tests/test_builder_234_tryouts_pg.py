"""M-4952 POSITION_TRYOUTS_PLAN fixes (F1-F8, F10-F11, F13, F19): real PostgreSQL built from db/init_db.sql.

The classes are the real 2027 class fixture (`tests/fixtures/scouting_class_2027_snapshot.json`, 389
prospects, extracted from the audit snapshot) and the real CFB 2027 class in tests/test_position_tryouts.py.
Every prospect is unlinked (draft_prospects.player_id NULL); the pgid lives only in the scouting tables.
Each test builds its own `mu_scratch_builder234_<hex>_test` database and drops it.
"""
import copy
import json
import logging
import os
import subprocess
import uuid

import pytest

from engines import position_tryouts as pt
from engines import prospect_ids as pi
from engines import scouting_engine as se
from engines import scouting_interviews as si
from engines import scouting_read as sr
from engines import scouting_value as sv
from pipeline import league_office as lo
from pipeline import load_save as ls
from pipeline import prospect_ratings as pr
from pipeline import save_tryouts
from pipeline import scouting_tryouts as st
from tools import draft_class_fit as fit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAP_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "scouting_class_2027_snapshot.json")
DRAFT_SEASON = 2027


def _psql(*args, stdin=None):
    try:
        return subprocess.run(["docker", "exec", "-i", "madden-db", "psql", "-U", "postgres", *args],
                              input=stdin, capture_output=True, check=False)
    except FileNotFoundError:
        return None


@pytest.fixture
def pg():
    pytest.importorskip("psycopg")
    name = f"mu_scratch_builder234_{uuid.uuid4().hex[:10]}_test"
    made = _psql("-c", f'CREATE DATABASE "{name}"')
    if made is None or made.returncode != 0:
        pytest.skip("no Postgres container madden-db for scratch DB")
    with open(os.path.join(ROOT, "db", "init_db.sql"), "rb") as fh:
        loaded = _psql("-d", name, "-v", "ON_ERROR_STOP=1", stdin=fh.read())
    if loaded is None or loaded.returncode != 0:
        _psql("-c", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        pytest.skip(f"db/init_db.sql did not load into {name}")
    import psycopg
    conn = psycopg.connect(f"host=localhost dbname={name} user=postgres password=postgres")
    try:
        yield conn
    finally:
        conn.close()
        _psql("-c", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def load_snapshot():
    with open(SNAP_FIXTURE) as fh:
        return json.load(fh)


def seed_class(cur, snap, draft_season=DRAFT_SEASON, with_scout_ids=True, with_ratings=True):
    """Write draft_prospects (player_id NULL), scout_prospect_ids and scout_prospect_ratings for the snapshot."""
    players = {p["pgid"]: p for p in snap["players"]}
    for pick, entry in enumerate(snap["draft_class"], start=1):
        p = players[entry["pgid"]]
        mapped = ls.position(p["position"])
        cur.execute(
            """INSERT INTO draft_prospects (draft_season, projected_pick, full_name, position, college,
                   height_in, weight, age, ovr, archetype, player_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL)""",
            (draft_season, pick, f"{p['first_name']} {p['last_name']}".strip(), mapped,
             p.get("college") if isinstance(p.get("college"), str) else None, p.get("height_in"),
             p.get("weight_lbs"), p.get("age"), p.get("overall"),
             ls.archetype(p.get("archetype"))))
    if with_scout_ids:
        for p in snap["players"]:
            key = sv.prospect_key(draft_season, f"{p['first_name']} {p['last_name']}".strip(),
                                  ls.position(p["position"]))
            uid = str(pi.uid_from_birth_key(pi.birth_key(draft_season, p["pgid"], key)))
            cur.execute("""INSERT INTO scout_prospect_ids (prospect_uid, birth_key, draft_season, pgid,
                               prospect_key, status, first_seen)
                           VALUES (%s, %s, %s, %s, %s, 'OK', 'fixture')""",
                        (uid, pi.birth_key(draft_season, p["pgid"], key), draft_season, p["pgid"], key))
            if with_ratings and p.get("ratings"):
                cur.execute("""INSERT INTO scout_prospect_ratings (prospect_uid, draft_season, prospect_key, pgid,
                                   ratings, capture_folder)
                               VALUES (%s, %s, %s, %s, %s, 'fixture')""",
                            (uid, draft_season, key, p["pgid"], json.dumps(p["ratings"])))
    cur.execute("INSERT INTO league_state (id, current_season, current_week, shape_season) VALUES (1, 2026, 24, 2026) "
                "ON CONFLICT (id) DO UPDATE SET current_season = 2026, current_week = 24, shape_season = 2026")
    cur.connection.commit()


def seed_teams_and_gms(cur):
    for i in range(4):
        cur.execute("INSERT INTO teams (abbreviation, name, city) VALUES (%s, %s, %s) RETURNING id",
                    (f"T{i}", f"Team {i}", f"City {i}"))
        tid = cur.fetchone()[0]
        cur.execute("""INSERT INTO gm_profiles (team_id, gm_name, start_season, risk_appetite, aggressiveness,
                           pick_affinity, youth_bias, seed)
                       VALUES (%s, %s, 2020, 0.5, 0.5, 1.0, 0.0, 'seed')""", (tid, f"GM {i}"))
        cur.execute("INSERT INTO gm_team_seasons (team_id, season, direction, needs) VALUES (%s, %s, %s, %s)",
                    (tid, 2026, "RETOOL", json.dumps([{"group": "S", "score": 5.0}])))
    cur.connection.commit()


def apply_edits_to_snapshot(snap, edits):
    out = copy.deepcopy(snap)
    by = {p["pgid"]: p for p in out["players"]}
    for pgid, edit in edits.items():
        fields = edit["set"] if isinstance(edit, dict) and "set" in edit else edit
        if "Position" in fields:
            by[pgid]["position"] = fields["Position"]
        if "PlayerType" in fields:
            by[pgid]["archetype"] = fields["PlayerType"]
    return out


def step(cur, snap):
    plan = type("Plan", (), {})()
    plan.season = 2026
    plan.snapshot = snap
    plan.db = {}
    plan.edits = {}
    return lo.step_combine_tryouts(plan, cur), plan


def tryout_events(cur, draft_season=DRAFT_SEASON):
    cur.execute("""SELECT prospect_key, payload, headline, blurb, impact FROM scout_events
                   WHERE draft_season = %s AND kind = 'COMBINE'""", (draft_season,))
    out = []
    for key, payload, headline, blurb, impact in cur.fetchall():
        parsed = payload if isinstance(payload, dict) else json.loads(payload or "{}")
        if isinstance(parsed, dict) and ("from_position" in parsed or "to_position" in parsed):
            out.append({"key": key, "payload": parsed, "headline": headline, "blurb": blurb, "impact": impact})
    return out


# ------------------------------------------------------------------------- F1/F3 ----
def test_f1_f3_plan_edits_and_fit_on_real_schema_with_player_id_null(pg):
    cur = pg.cursor()
    snap = load_snapshot()
    seed_class(cur, snap)
    p = st.plan(cur, DRAFT_SEASON)
    snaps = snap["players"]
    assert len(p["rows"]) == len(snaps)
    assert all(r["pgid"] is not None for r in p["rows"])
    assert all(r["ratings"] for r in p["rows"])
    assert p["candidates"], "real 2027 class has tryout candidates"
    edits = save_tryouts.edits_for(p["candidates"], rows=p["rows"], log_fn=lambda *a: None)
    assert edits.refused == []
    assert len(edits) == len(p["candidates"])
    # F1: draft_class_fit reads player_seasons joined on season = draft_season, never players.dev_trait;
    # unlinked prospects have no dev trait (None), and a later season's trait is never used.
    cur.execute("INSERT INTO players (player_name) VALUES ('Linked Prospect') RETURNING id")
    pid = cur.fetchone()[0]
    cur.execute("""INSERT INTO draft_prospects (draft_season, projected_pick, full_name, position, player_id)
                   VALUES (2030, 1, 'Linked Prospect', 'CB', %s)""", (pid,))
    cur.execute("INSERT INTO player_seasons (player_id, season, dev_trait) VALUES (%s, 2030, 'Star')", (pid,))
    cur.execute("INSERT INTO player_seasons (player_id, season, dev_trait) VALUES (%s, 2031, 'Superstar')", (pid,))
    rows = fit.read_rows(pg, 2030)
    assert [(r["name"], r["dev_trait"]) for r in rows] == [("Linked Prospect", "Star")]
    rows27 = fit.read_rows(pg, DRAFT_SEASON)
    assert len(rows27) == len(snaps)
    assert all(r["dev_trait"] is None for r in rows27)


# -------------------------------------------------------------------------------- F2 ----
def test_f2_combine_step_records_with_no_scout_rows_and_after_step_23(pg):
    cur = pg.cursor()
    snap = load_snapshot()
    seed_class(cur, snap)
    cur.execute("SELECT count(*) FROM scout_prospects WHERE draft_season = %s", (DRAFT_SEASON,))
    assert cur.fetchone()[0] == 0
    cur.execute("SELECT count(*) FROM scout_runs WHERE draft_season = %s", (DRAFT_SEASON,))
    assert cur.fetchone()[0] == 0
    rep, plan = step(cur, snap)
    assert rep["refused"] == [] and rep["written"] == rep["candidates"] == rep["save_edits"] > 0
    cur.execute("SELECT step FROM scout_runs WHERE draft_season = %s ORDER BY 1", (DRAFT_SEASON,))
    assert 24 in {r[0] for r in cur.fetchall()}
    cur.execute("SELECT count(*) FROM scout_prospects WHERE draft_season = %s", (DRAFT_SEASON,))
    assert cur.fetchone()[0] == len(snap["players"])
    events = tryout_events(cur)
    assert len(events) == rep["written"]
    # F19: the board archetype moves with the position.
    cur.execute("""SELECT archetype FROM draft_prospects WHERE draft_season = %s AND position = 'SS'
                   ORDER BY full_name""", (DRAFT_SEASON,))
    moved_arch = {r[0] for r in cur.fetchall() if r[0]}
    assert moved_arch and all(a in {"Zone", "Hybrid", "Run Support"} for a in moved_arch)
    # Second database: the class already has step 23 stored, no step 24.
    with _second_scratch() as conn2:
        cur2 = conn2.cursor()
        seed_class(cur2, snap)
        se.init(cur2, DRAFT_SEASON, step=23, log=lambda *a: None)
        conn2.commit()
        se.run(cur2, DRAFT_SEASON, 23, log=lambda *a: None, extras=se.default_extras)
        conn2.commit()
        rep2, _ = step(cur2, snap)
        assert rep2["written"] == rep2["candidates"] > 0 and rep2["refused"] == []
        cur2.execute("SELECT step FROM scout_runs WHERE draft_season = %s ORDER BY 1", (DRAFT_SEASON,))
        steps = [r[0] for r in cur2.fetchall()]
        assert 23 in steps and 24 in steps
        assert len(tryout_events(cur2)) == rep2["written"]


# -------------------------------------------------------------------------------- F4/F6 ----
def test_f4_retry_carries_edits_and_f6_reapplies_a_reverted_board(pg):
    cur = pg.cursor()
    snap = load_snapshot()
    seed_class(cur, snap)
    rep, plan1 = step(cur, snap)
    pg.connection.commit()
    n = rep["written"]
    assert n == len(plan1.edits) == rep["candidates"] and n > 0
    assert len(tryout_events(cur)) == n
    # A refused write: the events/board were committed with the PREPARED operation, the save did not change.
    rep2, plan2 = step(cur, snap)
    assert rep2["written"] == 0 and rep2["save_edits"] == n and rep2["refused"] == []
    assert {g: e["set"] for g, e in plan2.edits.items()} == {g: e["set"] for g, e in plan1.edits.items()}
    assert len(tryout_events(cur)) == n                       # still one event each
    pg.connection.rollback()
    # A retry whose save already matches adds no edits and no events.
    snap2 = apply_edits_to_snapshot(snap, plan1.edits)
    rep3, plan3 = step(cur, snap2)
    assert rep3["written"] == 0 and rep3["save_edits"] == 0 and plan3.edits == {}
    assert len(tryout_events(cur)) == n
    # F6: the board is rewritten from the pre-move save; COMBINE re-applies only the stored tryouts.
    moved_before = {r[0] for r in _query(cur, "SELECT DISTINCT full_name FROM draft_prospects WHERE "
                                                  "draft_season = %s AND position = 'SS'", (DRAFT_SEASON,))}
    players = {p["pgid"]: p for p in snap["players"]}
    for entry in snap["draft_class"]:
        p = players[entry["pgid"]]
        cur.execute("UPDATE draft_prospects SET position = %s, ovr = %s, archetype = %s "
                    "WHERE draft_season = %s AND full_name = %s",
                    (ls.position(p["position"]), p["overall"], p["archetype"], DRAFT_SEASON,
                     f"{p['first_name']} {p['last_name']}".strip()))
    pg.connection.commit()
    rep4, plan4 = step(cur, snap)
    assert rep4.get("reapplied", 0) >= n
    assert rep4["save_edits"] == n and rep4["refused"] == []
    assert len(tryout_events(cur)) == n
    moved_after = {r[0] for r in _query(cur, "SELECT DISTINCT full_name FROM draft_prospects WHERE "
                                                 "draft_season = %s AND position = 'SS'", (DRAFT_SEASON,))}
    assert moved_after == moved_before
    # a prospect with no stored event is left alone: flipping one non-candidate CB to SS stays SS? (we only
    # compare that a non-event prospect's position was unchanged by the re-apply)
    untouched = next(entry for entry in snap["draft_class"]
                     if players[entry["pgid"]]["position"] == "CB"
                     and sv.prospect_key(DRAFT_SEASON, f"{players[entry['pgid']]['first_name']} "
                                          f"{players[entry['pgid']]['last_name']}".strip(), "CB")
                     not in {e["key"] for e in tryout_events(cur)})
    name = f"{players[untouched['pgid']]['first_name']} {players[untouched['pgid']]['last_name']}".strip()
    assert _query(cur, "SELECT position FROM draft_prospects WHERE draft_season = %s AND full_name = %s",
                  (DRAFT_SEASON, name))[0][0] == "CB"


# -------------------------------------------------------------------------------- F5 ----
def test_f5_reload_keeps_identity_interviews_final_reports_relink_and_replace(pg):
    cur = pg.cursor()
    snap = load_snapshot()
    seed_class(cur, snap)
    seed_teams_and_gms(cur)
    rep, plan = step(cur, snap)
    pg.connection.commit()
    n, moves = rep["written"], [c for c in plan.edits]
    assert n == len(plan.edits) and n > 0
    old_keys = {e["key"]: e["payload"]["_pgid"] for e in tryout_events(cur)}
    assert len(old_keys) == n
    # The save is written: apply the Position/PlayerType edits to the snapshot (what pc_save_reader reads back).
    snap2 = apply_edits_to_snapshot(snap, plan.edits)
    # The next load of the written save: ratings and board.
    report = {}
    pr.store_prospect_ratings(cur, snap2, DRAFT_SEASON, "AFTER", report)
    assert report["prospect_ids"]["renamed"] == 0
    report = {}
    ls.load_draft_class(cur, snap2, 2026, report, "AFTER")
    assert "kept the 2027 board" in report["draft_class"]
    pg.connection.commit()
    # Keys stayed the first-sight aliases in every scouting table.
    for key, pgid in old_keys.items():
        assert pi.key_for_pgid(cur, DRAFT_SEASON, pgid) == key
        assert _query(cur, "SELECT prospect_key FROM scout_prospects WHERE draft_season = %s AND prospect_key = %s",
                      (DRAFT_SEASON, key))
        assert _query(cur, "SELECT prospect_key FROM scout_prospect_ratings WHERE draft_season = %s AND pgid = %s",
                      (DRAFT_SEASON, pgid)) == [(key,)]
    # Still interview-eligible at the combine window.
    eligible = {e["prospect_key"] for e in si.eligible(cur, DRAFT_SEASON, 1)}
    assert set(old_keys) <= eligible
    # Steps 25-26: same scouting identity, a FINAL report for all 389 prospects.
    done = se.catch_up(cur, DRAFT_SEASON, 26, log=lambda *a: None, extras=se.default_extras)
    pg.connection.commit()
    assert done == [25, 26]
    count = _query(cur, "SELECT count(*) FROM scout_reports WHERE draft_season = %s AND edition = 'FINAL' "
                        "AND team_id IS NULL", (DRAFT_SEASON,))[0][0]
    assert count == 389
    for key in old_keys:
        assert _query(cur, "SELECT count(*) FROM scout_reports WHERE draft_season = %s AND edition = 'FINAL' "
                           "AND team_id IS NULL AND prospect_key = %s", (DRAFT_SEASON, key))[0][0] == 1
    # Relink reports 0 withdrawn and 0 new; init again adds no duplicate keys.
    rel = se.relink(cur, DRAFT_SEASON, log=lambda *a: None)
    assert rel["withdrawn"] == 0 and rel["new"] == 0 and rel["linked"] == 389
    se.init(cur, DRAFT_SEASON, log=lambda *a: None)
    assert _query(cur, "SELECT count(*) FROM scout_prospects WHERE draft_season = %s", (DRAFT_SEASON,))[0][0] == 389
    assert _query(cur, "SELECT count(*) FROM scout_prospects WHERE draft_season = %s AND prospect_key = ANY(%s)",
                  (DRAFT_SEASON, list(old_keys)))[0][0] == n
    # F11: run --replace step 24 keeps the tryout events.
    se.run(cur, DRAFT_SEASON, 24, replace=True, log=lambda *a: None, extras=se.default_extras)
    pg.connection.commit()
    assert len(tryout_events(cur)) == n


# ------------------------------------------------------------------------- F8 / F10 ----
def test_f8_public_events_text_and_f10_cause_and_impact(pg, monkeypatch):
    cur = pg.cursor()
    snap = load_snapshot()
    seed_class(cur, snap)
    seed_teams_and_gms(cur)
    rep, plan = step(cur, snap)
    pg.connection.commit()
    events = tryout_events(cur)
    assert events
    # F8: hidden fields stay in the payload under `_` and never leak through scouting_read.
    for ev in events:
        payload = ev["payload"]
        assert set(payload) >= {"from_position", "to_position"}
        assert {"_ovr_before", "_ovr_after", "_reason", "_thresholds"} <= set(payload)
        assert ev["headline"] and ev["blurb"]
        assert not any(ch.isdigit() for ch in ev["headline"] + ev["blurb"])
        assert "speed" not in (ev["headline"] + ev["blurb"]).lower()
        assert "ovr" not in (ev["headline"] + ev["blurb"]).lower()
        assert ev["impact"] is not None
    evs = sr.events_for(cur, DRAFT_SEASON, list({e["key"] for e in events}), step=24)
    tryouts = [e for rows in evs.values() for e in rows
               if e["kind"] == "COMBINE" and ("from_position" in (e.get("payload") or {})
                                              or "to_position" in (e.get("payload") or {}))]
    assert len(tryouts) == len(events)
    for e in tryouts:
        pub = e["payload"]
        assert set(pub) <= {"from_position", "to_position", "team_id"}
        assert not any(k.startswith("_") or k in ("ovr_before", "ovr_after", "reason", "thresholds")
                       for k in pub)
        text = (e["headline"] or "") + " " + (e["blurb"] or "")
        assert not any(ch.isdigit() for ch in text)
        assert "speed" not in text.lower() and "ovr" not in text.lower()
    # F10: step 25/26 consensus makes the moved prospect fall; the prior step's tryout event is its cause and
    # the step-24 top headline is the tryout (impact set).
    se.catch_up(cur, DRAFT_SEASON, 26, log=lambda *a: None, extras=se.default_extras)
    pg.connection.commit()
    monkeypatch.setattr(sr, "visible_step", lambda *a, **k: 25)
    rf = sr.risers_fallers(cur, 2026, limit=40, within=300)
    found = [r for r in rf["fallers"] if r["prospect_key"] in old_keys_for(events)]
    assert found, "a moved prospect is among the step-25 fallers"
    assert any(e["kind"] == "COMBINE" and "to_position" in (e.get("payload") or {}) for e in found[0]["events"])
    board = sr.consensus_board(cur, DRAFT_SEASON, step=24, limit=400)
    moved_keys = old_keys_for(events)
    row = next(r for r in board if r["prospect_key"] in moved_keys)
    assert row["top_headline"] and "combine" in row["top_headline"].lower()


def old_keys_for(events):
    return {e["key"] for e in events}



# ------------------------------------------------------------------------- F4 through run() ----
def test_f4_run_with_refusing_writer_then_retry_carries_the_edits(pg, monkeypatch, tmp_path):
    """F4 through the real league_office.run(): a refused writer leaves the events/board committed and the save
    unchanged; the retry adds the Position/PlayerType edits for every stored tryout and still one event each."""
    import copy as _copy
    from tests import test_league_office as tlo
    cur = pg.cursor()
    snap_fix = load_snapshot()
    seed_class(cur, snap_fix)
    seed_teams_and_gms(cur)
    p = st.plan(cur, DRAFT_SEASON)
    cands = {c["pgid"]: c for c in p["candidates"]}
    files = {x["pgid"]: x for x in snap_fix["players"]}
    players = [tlo.player(g, 32, status="Draft", pos="CB", ovr=files[g]["overall"], age=files[g]["age"],
                          years_pro=0, first=files[g]["first_name"], last=files[g]["last_name"],
                          ratings=files[g]["ratings"]) for g in cands]
    snap = tlo.snapshot("OffSeason", "OffSeason", 5, 4, players=players, year=2026)

    class Deps(tlo.FakeDeps):
        def _prepared(self, cur, fp):
            doc = _copy.deepcopy(self.prep_doc)
            return {"document": doc, "event_ids": list(self.event_ids), "source_fingerprint": fp,
                    "edits_hash": lo.canonical_hash(doc)}

        def progression_offseason(self, cur, snapshot, target_season, source_fingerprint):
            return self._prepared(cur, source_fingerprint)

        def progression_weekly(self, cur, season, week, snapshot, source_fingerprint):
            return self._prepared(cur, source_fingerprint)

        def progression_explain(self, cur, prepared):
            return []

        def progression_acknowledge(self, cur, prepared, output_snapshot, output_fingerprint):
            return [{"event_id": e} for e in prepared["event_ids"]]

    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"ORIGINAL SAVE")
    deps = Deps(snap)
    deps.snap, deps.cur = snap, cur
    deps.write_save = lambda sp, ep, op: (False, "simulated writer refusal")
    out = []
    run1 = lo.run(cur, snap, str(save), "COMBINE", deps=deps, wave=3, out=out.append)
    cur.execute("SELECT status, summary->'combine_tryouts' FROM league_office_runs WHERE id = %s", (run1,))
    status1, ct1 = cur.fetchone()
    assert status1 == "FAILED" and ct1["written"] == ct1["candidates"] and ct1["save_edits"] == ct1["candidates"]
    assert ct1["candidates"] == len(cands)
    assert len(tryout_events(cur)) == len(cands)
    assert save.read_bytes() == b"ORIGINAL SAVE"

    # The retry with a good writer carries the Position/PlayerType edits; the snapshot's save did not change.
    written = []

    def good_write(sp, ep, op):
        doc = json.load(open(ep))
        written.append(doc)
        with open(op, "wb") as fh:
            fh.write(b"WRITTEN COPY")
        return True, "ok"

    def read_snap(path):
        s2 = _copy.deepcopy(snap)
        by = {x["pgid"]: x for x in s2["players"]}
        for e in written[-1].get("players") or []:
            for k, v in (e.get("set") or {}).items():
                if k == "Position":
                    by[e["pgid"]]["position"] = v
                elif k == "PlayerType":
                    by[e["pgid"]]["archetype"] = v
        return s2

    deps2 = Deps(snap)
    deps2.snap, deps2.cur = snap, cur
    deps2.write_save, deps2.read_snapshot = good_write, read_snap
    out2 = []
    run2 = lo.run(cur, snap, str(save), "COMBINE", deps=deps2, wave=3, out=out2.append)
    cur.execute("SELECT status, summary->'combine_tryouts' FROM league_office_runs WHERE id = %s", (run2,))
    status2, ct2 = cur.fetchone()
    assert status2 == "WRITTEN" and ct2["save_edits"] == len(cands)
    edits = {e["pgid"]: e["set"] for e in written[-1]["players"]}
    assert set(edits) == set(cands)
    assert all(e == {"Position": c["to_position"], "PlayerType": e["PlayerType"]} for g, e in edits.items()
               for c in [cands[g]])
    assert len(tryout_events(cur)) == len(cands)          # still one event each


# ------------------------------------------------------------------------------- F13 ----
def test_f13_real_sql_error_raises_and_missing_ratings_warns(pg, caplog):
    cur = pg.cursor()
    snap = load_snapshot()
    seed_class(cur, snap)
    cur.execute("ALTER TABLE scout_prospect_ratings RENAME COLUMN ratings TO ratings_x")
    pg.connection.commit()
    with pytest.raises(Exception) as exc:
        st.plan(cur, DRAFT_SEASON)
    assert "ratings_x" in str(exc.value) or "ratings" in str(exc.value)
    pg.connection.rollback()
    # A class with CBs but no ratings rows warns instead of silently planning no tryouts.
    with _second_scratch() as conn2:
        cur2 = conn2.cursor()
        seed_class(cur2, snap, with_ratings=False)
        with caplog.at_level(logging.WARNING, logger="pipeline.scouting_tryouts"):
            p = st.plan(cur2, DRAFT_SEASON)
        assert not p["candidates"]
        assert any("none carries hidden ratings" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------- helpers ----
def _query(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchall()


class _second_scratch:
    """A second independent scratch database for a test that needs two clean states."""
    def __enter__(self):
        import psycopg
        self.name = f"mu_scratch_builder234_{uuid.uuid4().hex[:10]}_test"
        made = _psql("-c", f'CREATE DATABASE "{self.name}"')
        if made is None or made.returncode != 0:
            pytest.skip("no Postgres container madden-db for scratch DB")
        with open(os.path.join(ROOT, "db", "init_db.sql"), "rb") as fh:
            loaded = _psql("-d", self.name, "-v", "ON_ERROR_STOP=1", stdin=fh.read())
        if loaded is None or loaded.returncode != 0:
            _psql("-c", f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
            pytest.skip("db/init_db.sql did not load into the second scratch DB")
        self.conn = psycopg.connect(f"host=localhost dbname={self.name} user=postgres password=postgres")
        return self.conn

    def __exit__(self, *exc):
        self.conn.close()
        _psql("-c", f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
        return False
