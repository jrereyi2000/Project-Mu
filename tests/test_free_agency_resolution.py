"""Free-agency resolution fixes 1-3 (docs/reference/FREE_AGENCY_RESOLUTION_DIAGNOSIS.md §6, M-3326):

1. `step_free_agency` / `record_written` store `utility` on every decided offer and `counter` on COUNTERED.
2. Wave-end sweep transitions `OPEN` -> `EXPIRED` on all remaining CPU offers for decided players,
   players resolved by any signing path, and earlier waves.
3. Refused `ACCEPT`s (from `sign_player` or missing `madden_pgid`) become `REFUSED` with `reason` recorded,
   never left `OPEN`.

Pure tests run offline with `FakeDeps` + `FakeCursor`. Real-PG tests run against a `mu_scratch_*` copy of
`madden_tune_p5loopd` when `LEAGUE_OFFICE_FA_TEST_DSN` is set, and roll back / clean up after themselves:

    LEAGUE_OFFICE_FA_TEST_DSN='host=localhost dbname=mu_scratch_fa_test user=postgres password=postgres' \\
        pytest tests/test_free_agency_resolution.py
"""
import json
import os

import pytest

from engines import free_agency_engine as fa
from engines import transactions_engine as te
from pipeline import league_office as lo
from tests.test_league_office import AZ, CHI, FakeCursor, FakeDeps, SEASON, pid, plan, player, snapshot

DSN_ENV = "LEAGUE_OFFICE_FA_TEST_DSN"


def scratch_dsn():
    dsn = os.environ.get(DSN_ENV)
    if not dsn or "dbname=" not in dsn:
        return None
    name = dsn.split("dbname=")[1].split()[0]
    return dsn if name.startswith("mu_scratch_") else None


def _contract(aav=3_000_000, years=2):
    return {"length": years, "current_year": 0, "salary_by_year": [aav] * years, "bonus_by_year": [0] * years}


# ------------------------------------------------------------------ pure unit tests ---
def test_step_free_agency_records_utility_counter_and_refused_pgid():
    """Fix 1 + Fix 3 (missing pgid): utility and counter reach db['offers'], missing pgid marks REFUSED."""
    snap = snapshot("OffSeason", "OffSeason", 3, 2)
    offers = [
        {"team_id": CHI, "player_id": pid(4), "contract": _contract(), "offer_id": 101},
        {"team_id": AZ, "player_id": pid(4), "contract": _contract(), "offer_id": 102},
        {"team_id": CHI, "player_id": pid(5), "contract": _contract(), "offer_id": 103},
        {"team_id": AZ, "player_id": 999999, "contract": _contract(), "offer_id": 104},
        {"team_id": CHI, "player_id": 888888, "contract": _contract(), "offer_id": 105},
    ]
    counter_terms = {"years": 3, "total_value": 12_000_000, "bonus": 3_000_000, "guaranteed": 6_000_000}
    decisions = [
        {"player_id": pid(4), "team_id": CHI, "offer_index": 0, "status": "ACCEPT",
         "utility": 0.8125, "counter": None},
        {"player_id": pid(5), "team_id": CHI, "offer_index": 2, "status": "COUNTER",
         "utility": 0.6543, "counter": counter_terms},
        {"player_id": 999999, "team_id": AZ, "offer_index": 3, "status": "ACCEPT",
         "utility": 0.7777, "counter": None},
        {"player_id": 888888, "team_id": CHI, "offer_index": 4, "status": "REJECT",
         "utility": 0.4321, "counter": None},
    ]
    deps = FakeDeps(snap, cpu=offers, decisions=decisions)
    deps.signings_from_decisions = te.signings_from_decisions
    p = plan("FREE_AGENCY", snap, deps, wave=2)
    by_id = {o["id"]: o for o in p["db"]["offers"]}

    assert by_id[101]["status"] == "ACCEPTED"
    assert by_id[101]["utility"] == pytest.approx(0.8125)
    assert by_id[103]["status"] == "COUNTERED"
    assert by_id[103]["utility"] == pytest.approx(0.6543)
    assert by_id[103]["counter"] == counter_terms
    assert by_id[104]["status"] == "REFUSED"
    assert "no madden_pgid" in by_id[104]["reason"]
    assert by_id[104]["utility"] == pytest.approx(0.7777)
    assert by_id[105]["status"] == "REJECTED"
    assert by_id[105]["utility"] == pytest.approx(0.4321)
    assert p["db"]["offer_sweep"] == {
        "stage": "FREE_AGENCY",
        "wave": 2,
        "decided": sorted([pid(4), pid(5), 888888, 999999]),
    }


def test_refused_signing_marks_offer_refused_with_reason_and_writes_update():
    """Fix 3 (sign_player refusal): a refused ACCEPT must not set skip=True; it writes REFUSED + reason."""
    snap = snapshot("OffSeason", "OffSeason", 2, 1)
    # pid(1) is Signed on CHI in the snapshot, so sign_player refuses with "is Signed, not a free agent"
    offers = [{"team_id": AZ, "player_id": pid(1), "contract": _contract(), "offer_id": 201}]
    decisions = [{"player_id": pid(1), "team_id": AZ, "offer_index": 0, "status": "ACCEPT",
                  "utility": 0.7901, "counter": None}]
    deps = FakeDeps(snap, cpu=offers, decisions=decisions)
    deps.signings_from_decisions = te.signings_from_decisions
    p = plan("FREE_AGENCY", snap, deps, wave=1)
    rec = p["db"]["offers"][0]
    assert rec["status"] == "REFUSED"
    assert rec.get("skip") is None
    assert "Signed" in rec["reason"]
    assert rec["utility"] == pytest.approx(0.7901)

    cur = FakeCursor()
    lo.record_written(cur, p, 88)
    updates = [(s, a) for s, a in cur.sql if s.startswith("UPDATE contract_offers SET status = %s")]
    assert len(updates) == 1
    assert updates[0][1][0] == "REFUSED"
    assert updates[0][1][1] == pytest.approx(0.7901)
    assert "Signed" in updates[0][1][3]
    assert updates[0][1][4] == 201
    sweeps = [(s, a) for s, a in cur.sql if "SET status = 'EXPIRED'" in s]
    assert len(sweeps) == 1
    assert sweeps[0][1] == (SEASON, [pid(1)], 1, "FREE_AGENCY", 1)


def test_record_written_sweeps_open_offers_and_round_trips_through_plan_record():
    """Fix 2: wave-end sweep fires in record_written and survives plan_record -> plan_from_record (--recover)."""
    snap = snapshot("OffSeason", "OffSeason", 3, 2)
    offers = [
        {"team_id": CHI, "player_id": pid(4), "contract": _contract(), "offer_id": 301},
        {"team_id": AZ, "player_id": pid(4), "contract": _contract(), "offer_id": 302},
    ]
    decisions = [{"player_id": pid(4), "team_id": CHI, "offer_index": 0, "status": "ACCEPT",
                  "utility": 0.85, "counter": None}]
    deps = FakeDeps(snap, cpu=offers, decisions=decisions)
    deps.signings_from_decisions = te.signings_from_decisions
    p = plan("FREE_AGENCY", snap, deps, wave=2)
    cur = FakeCursor()
    lo.record_written(cur, p, 99)
    sweeps = [(s, a) for s, a in cur.sql if "SET status = 'EXPIRED'" in s]
    assert len(sweeps) == 1
    assert sweeps[0][1][1] == [pid(4)]

    rec = json.loads(json.dumps(lo.plan_record(p), default=str))
    cur2 = FakeCursor()
    lo.record_written(cur2, lo.plan_from_record(rec, json.loads(json.dumps(p["edits"]))), 99)
    assert [x for x in cur2.sql if not x[0].startswith("SELECT")] == [
        x for x in cur.sql if not x[0].startswith("SELECT")
    ]


# ------------------------------------------------------------------ real Postgres (p5loopd scratch copy) ---
class RealFaDeps(FakeDeps):
    """Fake only the save / progression edges; use real transactions_engine + free_agency_engine + DB writes."""

    cpu_offers = lo.Deps.cpu_offers
    free_agent_pool = lo.Deps.free_agent_pool
    run_wave = lo.Deps.run_wave
    signings_from_decisions = lo.Deps.signings_from_decisions

    def sync_team_caps(self, cur, season, cap_dollars):
        self.calls.append(("sync_team_caps", season, cap_dollars))

    def retirement_window_inputs(self, cur, season):
        return None

    def progression_acknowledge(self, cur, prepared, output_snapshot, output_fingerprint):
        return [{"event_id": e} for e in prepared["event_ids"]]


def _p5loopd_fixture(tmp_path, season=2028):
    dsn = scratch_dsn()
    if not dsn:
        pytest.skip(f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
    import psycopg
    try:
        conn = psycopg.connect(dsn)
    except psycopg.OperationalError as e:
        pytest.skip(f"no PostgreSQL at {DSN_ENV}: {e}")
    cur = conn.cursor()
    cols = {r[0] for r in cur.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='contract_offers'"
    ).fetchall()}
    if "reason" not in cols:
        conn.close()
        pytest.skip("apply 2027_03_05_contract_offer_refusal.sql to the scratch database first")
    teams = [r[0] for r in cur.execute("SELECT id FROM teams ORDER BY id").fetchall()]
    index = {t: i for i, t in enumerate(teams)}
    rows = cur.execute(
        """SELECT p.id, p.madden_pgid, ps.team_id, ps.released_week, ps.position, ps.overall_rating, ps.age
           FROM player_seasons ps
           JOIN players p ON p.id = ps.player_id
           WHERE ps.season = %s AND p.madden_pgid IS NOT NULL""",
        (season,),
    ).fetchall()
    if not rows:
        conn.close()
        pytest.skip(f"scratch DB has no season {season} player_seasons rows")
    snap_players = []
    pgid_map = {}
    for pid_row, pgid, tid, rel_wk, pos, ovr, age in rows:
        pgid_map[pid_row] = pgid
        on_team = tid is not None and rel_wk is None and tid in index
        snap_players.append(player(
            pgid,
            index[tid] if on_team else 32,
            status="Signed" if on_team else "FreeAgent",
            pos=pos or "WR",
            ovr=ovr or 70,
            age=age or 26,
        ))
    snap = snapshot("OffSeason", "OffSeason", 3, 2, year=season, players=snap_players)
    snap["teams"] = [{"team_index": i, "short_name": f"T{t}"} for t, i in index.items()]
    save = tmp_path / "CAREER-FA-TEST"
    save.write_bytes(b"INPUT SAVE")
    return conn, cur, snap, pgid_map, index, str(save)


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_wave_closes_every_decided_offer_and_records_utility_counter_and_refusal(tmp_path):
    """M-3326 on a scratch copy of madden_tune_p5loopd:
    - Real te.cpu_offers + real fa.run_wave + real lo.run() -> record_written on season 2027 wave 1 (which
      naturally produces ACCEPT and COUNTER) and wave 2 (with one ACCEPT player marked Signed in the snapshot
      so sign_player refuses it).
    - Proves: utility non-null on all decided rows, counter non-null on COUNTERED, REFUSED + reason on
      the refused ACCEPT, and OPEN count == 0 for every decided player after the wave.
    """
    conn, cur, snap, pgid_map, index, save = _p5loopd_fixture(tmp_path, season=2027)
    seed_w1 = "fa-res-w1"
    seed_w2 = "fa-res-w2"
    run_ids = []
    orig = cur.execute("SELECT id, status FROM contract_offers WHERE season = 2027").fetchall()
    try:
        deps = RealFaDeps(snap)
        deps.pgid_map = lambda c: dict(pgid_map)
        deps.team_ids = lambda c, s: {i: t for t, i in index.items()}

        # Wave 1: real te.cpu_offers + real fa.run_wave (no monkeypatching of run_wave) -> ACCEPT + COUNTER + EXPIRED
        rid1 = lo.run(cur, snap, save, "FREE_AGENCY", wave=1, seed=seed_w1, deps=deps, out=[].append)
        run_ids.append(rid1)
        st1, err1 = cur.execute("SELECT status, error FROM league_office_runs WHERE id = %s", (rid1,)).fetchone()
        assert st1 == "WRITTEN", (st1, err1)

        rows1 = cur.execute(
            """SELECT id, player_id, status, utility, counter, reason
               FROM contract_offers WHERE season = 2027 AND seed = %s ORDER BY id""",
            (seed_w1,),
        ).fetchall()
        assert rows1
        statuses1 = {r[2] for r in rows1}
        assert "ACCEPTED" in statuses1 and "COUNTERED" in statuses1
        decided1 = {r[1] for r in rows1 if r[2] != "OPEN"}
        assert [r for r in rows1 if r[1] in decided1 and r[2] == "OPEN"] == []
        for oid, pid_row, st, util, counter, reason in rows1:
            if st in ("ACCEPTED", "COUNTERED", "REJECTED", "REFUSED"):
                assert util is not None, (oid, st)
            if st == "COUNTERED":
                assert counter is not None and set(counter) == {"years", "total_value", "bonus", "guaranteed"}

        # Wave 2: preview real wave-2 ACCEPTs so we mark one ACCEPT player Signed in the snapshot -> REFUSED + reason
        league = te.fetch_league(cur, 2027, te.target_season(2027, stage="FREE_AGENCY"))
        preview_offers = te.plan_offers(league, "FREE_AGENCY", 2, seed_w2)
        preview_dec = fa.run_wave(te.free_agents(league), preview_offers, 2, seed_w2)
        accepts = [d for d in preview_dec if d["status"] == "ACCEPT"]
        assert len(accepts) >= 2
        refused_pid = accepts[0]["player_id"]
        refused_pgid = pgid_map[refused_pid]
        for p_dict in snap["players"]:
            if p_dict["pgid"] == refused_pgid:
                p_dict["status"] = "Signed"
                p_dict["team_index"] = 0
                break

        rid2 = lo.run(cur, snap, save, "FREE_AGENCY", wave=2, seed=seed_w2, deps=deps, out=[].append)
        run_ids.append(rid2)
        st2, err2 = cur.execute("SELECT status, error FROM league_office_runs WHERE id = %s", (rid2,)).fetchone()
        assert st2 == "WRITTEN", (st2, err2)

        rows2 = cur.execute(
            """SELECT id, player_id, status, utility, counter, reason
               FROM contract_offers WHERE season = 2027 AND seed = %s ORDER BY id""",
            (seed_w2,),
        ).fetchall()
        decided2 = {r[1] for r in rows2 if r[2] != "OPEN"}
        assert refused_pid in decided2
        assert [r for r in rows2 if r[1] in decided2 and r[2] == "OPEN"] == []
        refused_rows = [r for r in rows2 if r[1] == refused_pid and r[2] == "REFUSED"]
        assert len(refused_rows) == 1
        assert refused_rows[0][3] is not None
        assert refused_rows[0][5] and "Signed" in refused_rows[0][5]
    finally:
        conn.rollback()
        cur.execute("DELETE FROM contract_offers WHERE season = 2027 AND seed IN (%s, %s)", (seed_w1, seed_w2))
        for oid, st in orig:
            cur.execute("UPDATE contract_offers SET status = %s WHERE id = %s", (st, oid))
        for rid in run_ids:
            cur.execute("DELETE FROM league_office_runs WHERE id = %s", (rid,))
        conn.commit()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_wave2_sweep_expires_prior_wave_open_rows(tmp_path):
    """M-3326 / Fix 2: running wave 2 on season 2027 (which holds 184 pre-existing OPEN rows from 2027
    waves 1-3) sweeps wave-1 OPEN rows and leaves 0 OPEN rows for any decided player or earlier wave."""
    conn, cur, snap, pgid_map, index, save = _p5loopd_fixture(tmp_path, season=2027)
    seed = "fa-res-sweep-w2"
    run_id = None
    orig = cur.execute("SELECT id, status FROM contract_offers WHERE season = 2027").fetchall()
    try:
        before_open = sum(1 for _, st in orig if st == "OPEN")
        assert before_open > 0

        deps = RealFaDeps(snap)
        deps.pgid_map = lambda c: dict(pgid_map)
        deps.team_ids = lambda c, s: {i: t for t, i in index.items()}

        run_id = lo.run(cur, snap, save, "FREE_AGENCY", wave=2, seed=seed, deps=deps, out=[].append)
        status, error = cur.execute("SELECT status, error FROM league_office_runs WHERE id = %s",
                                    (run_id,)).fetchone()
        assert status == "WRITTEN", (status, error)

        wave1_open = cur.execute(
            "SELECT count(*) FROM contract_offers WHERE season = 2027 AND wave = 1 AND status = 'OPEN'"
        ).fetchone()[0]
        assert wave1_open == 0

        decided_open = cur.execute(
            """SELECT count(*) FROM contract_offers o
               WHERE o.season = 2027 AND o.status = 'OPEN'
                 AND EXISTS (SELECT 1 FROM contract_offers x
                             WHERE x.season = 2027 AND x.player_id = o.player_id AND x.status <> 'OPEN')"""
        ).fetchone()[0]
        assert decided_open == 0
    finally:
        conn.rollback()
        cur.execute("DELETE FROM contract_offers WHERE season = 2027 AND seed = %s", (seed,))
        for oid, st in orig:
            cur.execute("UPDATE contract_offers SET status = %s WHERE id = %s", (st, oid))
        if run_id is not None:
            cur.execute("DELETE FROM league_office_runs WHERE id = %s", (run_id,))
        conn.commit()
        conn.close()
