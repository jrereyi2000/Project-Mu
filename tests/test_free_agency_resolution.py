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

from engines import contracts_engine as ce
from engines import free_agency_engine as fa
from engines import transactions_engine as te
from pipeline import league_office as lo
from tests.test_league_office import AZ, CHI, FP, SEASON, FakeCursor, FakeDeps, pid, plan, player, snapshot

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
    market_needs = lo.Deps.market_needs
    street_market = lo.Deps.street_market
    udfa_market = lo.Deps.udfa_market
    store_offers = lo.Deps.store_offers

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
    active_pids = {
        r[0] for r in cur.execute(
            "SELECT player_id FROM player_contracts WHERE season = %s AND status = 'ACTIVE'",
            (season,),
        ).fetchall()
    }
    snap_players = []
    pgid_map = {}
    for pid_row, pgid, tid, rel_wk, pos, ovr, age in rows:
        pgid_map[pid_row] = pgid
        on_team = tid is not None and rel_wk is None and tid in index
        if on_team:
            st = "Signed" if pid_row in active_pids else "PracticeSquad"
        else:
            st = "FreeAgent"
        snap_players.append(player(
            pgid,
            index[tid] if on_team else 32,
            status=st,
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
        deps.pending_moves = lo.Deps.pending_moves.__get__(deps, type(deps))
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
        # M-3307: with the offseason's 80-man limit wave 1's offer mix on this data no longer naturally yields a
        # COUNTER, so ACCEPTED is required and the COUNTERED shape is checked whenever one occurs (below).
        assert "ACCEPTED" in statuses1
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
        deps.pending_moves = lo.Deps.pending_moves.__get__(deps, type(deps))
        deps.pgid_map = lambda c: dict(pgid_map)
        deps.team_ids = lambda c, s: {i: t for t, i in index.items()}

        run_id = lo.run(cur, snap, save, "FREE_AGENCY", wave=2, seed=seed, deps=deps, out=[].append)
        status, error = cur.execute("SELECT status, error FROM league_office_runs WHERE id = %s",
                                    (run_id,)).fetchone()
        assert status == "WRITTEN", (status, error)

        upto_w2_open = cur.execute(
            "SELECT count(*) FROM contract_offers WHERE season = 2027 AND wave <= 2 "
            "AND from_user = false AND status = 'OPEN'"
        ).fetchone()[0]
        assert upto_w2_open == 0

        decided_open = cur.execute(
            """SELECT count(*) FROM contract_offers o
               WHERE o.season = 2027 AND o.status = 'OPEN'
                 AND EXISTS (SELECT 1 FROM contract_offers x
                             WHERE x.season = 2027 AND x.player_id = o.player_id
                               AND x.status NOT IN ('OPEN', 'EXPIRED'))"""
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


# ------------------------------------------------------------------ Fix 4 offline + real-PG tests ---
def test_in_season_street_market_runs_after_injuries_and_stores_offers():
    """Fix 4: in-season REGULAR_WEEK runs street_market after step_injuries (picking up newly opened IR spots),
    stores FREE_AGENT offers with non-None offer_index, and writes ACCEPTED/REFUSED + utility in record_written."""
    # CHI starts with 3 active players; DB reports 0 spots until step_injuries places pgid 1 on IR (+1 spot).
    inj_player = player(1, 0, pos="WR", ovr=75)
    inj_player["injury"] = {"status": "StrainedHamstring", "min_weeks": 6, "max_weeks": 6, "injured_reserve": False}
    fa_ok = player(4, 32, status="FreeAgent", pos="WR", ovr=76, age=25, years_pro=3)
    fa_missing_pgid = 999999
    snap = snapshot(players=[inj_player, player(2, 0, pos="QB", ovr=80), player(3, 1, pos="CB", ovr=78), fa_ok])

    class StreetDeps(FakeDeps):
        street_market = lo.Deps.street_market

        def market_needs(self, cur, season, target):
            return {CHI: {"needs": {"WR": 5}, "starter_ovr": {"WR": 70}, "roster_spots": 0,
                          "win_pct": 0.5, "direction": "CONTEND"},
                    AZ: {"needs": {"WR": 2}, "starter_ovr": {"WR": 70}, "roster_spots": 0,
                         "win_pct": 0.5, "direction": "REBUILD"}}

        def free_agent_pool(self, cur, season, target):
            return [
                {"id": pid(4), "group": "WR", "ovr": 76, "age": 25, "yoe": 3},
                {"id": fa_missing_pgid, "group": "WR", "ovr": 74, "age": 26, "yoe": 2},
            ]

    deps = StreetDeps(snap)
    p = plan("REGULAR_WEEK", snap, deps)
    assert [s["pgid"] for s in p["edits"]["sign"]] == [4]
    assert ("store_offers", [("FREE_AGENT", pid(4), CHI)]) in deps.calls
    assert len(p["db"]["offers"]) == 1
    rec = p["db"]["offers"][0]
    assert rec["status"] == "ACCEPTED" and rec["utility"] is not None
    assert p["summary"].get("street_signings") == 1

    cur = FakeCursor()
    lo.record_written(cur, p, 42)
    updates = [(s, a) for s, a in cur.sql if s.startswith("UPDATE contract_offers SET status = %s")]
    assert updates and updates[0][1][0] == "ACCEPTED" and updates[0][1][1] is not None


def test_udfa_stores_offers_with_utility_and_concrete_offer_index():
    """Fix 4: step_udfa stores UDFA offers in contract_offers (avoiding offer_index=None) and records outcomes."""
    players = [
        player(1, 0, pos="QB", ovr=80),
        player(30, 32, status="FreeAgent", years_pro=0, pos="WR", ovr=68),
    ]
    snap = snapshot("OffSeason", "OffSeason", 15, 10, players=players)

    class UdfaDeps(FakeDeps):
        udfa_market = lo.Deps.udfa_market

        def market_needs(self, cur, season, target):
            return {CHI: {"needs": {"WR": 5}, "starter_ovr": {"WR": 70}, "roster_spots": 3,
                          "win_pct": 0.5, "direction": "REBUILD"}}

    deps = UdfaDeps(snap)
    p = plan("UDFA", snap, deps)
    assert [s["pgid"] for s in p["edits"]["sign"]] == [30]
    assert ("store_offers", [("UDFA", pid(30), CHI)]) in deps.calls
    assert len(p["db"]["offers"]) == 1
    assert p["db"]["offers"][0]["status"] == "ACCEPTED"
    assert p["db"]["offers"][0]["utility"] is not None


def test_record_written_writes_released_week_and_clears_on_sign():
    """Fix 4: Mu's own releases set player_seasons.released_week (week in-season, 0 preseason, 24 offseason),
    leaving switch releases NULL, and signings clear released_week without clobbering offseason prior teams."""
    # In-season release + switch + sign
    p_in = {
        "db": {"pending": [], "charts": [], "injuries": [], "retirements": [], "offers": []},
        "stage": "REGULAR_WEEK",
        "season": SEASON,
        "week": 6,
        "calendar_year": SEASON,
        "edits": {
            "release": [2, 3],
            "sign": [{"pgid": 3, "team_index": 0, "list": "Roster", "switch": True},
                     {"pgid": 4, "team_index": 1, "list": "Roster"}],
        },
        "team_ids": {0: CHI, 1: AZ},
        "pid_by_pgid": {2: pid(2), 3: pid(3), 4: pid(4)},
    }
    cur = FakeCursor()
    lo.record_written(cur, p_in, 10)
    rel_sql = [(s, a) for s, a in cur.sql if "SET released_week = %s" in s]
    assert rel_sql and rel_sql[0][1] == (6, SEASON, [pid(2)])     # switch pgid 3 excluded
    sign_sql = [(s, a) for s, a in cur.sql if "SET team_id = %s, released_week = NULL" in s]
    assert [(a[0], a[2]) for _, a in sign_sql] == [(CHI, pid(3)), (AZ, pid(4))]

    # Cutdown release -> released_week = 0
    cur_cut = FakeCursor()
    lo.record_written(cur_cut, dict(p_in, stage="CUTDOWN", week=31, edits={"release": [2]}), 11)
    assert [(a[0], a[2]) for s, a in cur_cut.sql if "SET released_week = %s" in s] == [(0, [pid(2)])]

    # Offseason FA signing -> clears released_week only (never overwrites prior team_id)
    cur_fa = FakeCursor()
    lo.record_written(cur_fa, dict(p_in, stage="FREE_AGENCY", week=26,
                                   edits={"release": [2], "sign": [{"pgid": 4, "team_index": 1, "list": "Roster"}]}),
                      12)
    assert [(a[0], a[2]) for s, a in cur_fa.sql if "SET released_week = %s" in s] == [(24, [pid(2)])]
    assert any("SET released_week = NULL WHERE season = %s AND player_id = %s" in s and a == (SEASON, pid(4))
               for s, a in cur_fa.sql)


def test_personality_deps_exposes_street_market(monkeypatch):
    """PersonalityDeps.street_market passes contract_inputs under active mode and keeps baseline when off."""
    from engines import free_agency_engine as fae
    from tests import test_league_office_personality as tlop

    seen = []
    real_sm = fae.street_market

    def spy_sm(players, needs, seed, *, contract_inputs=None):
        seen.append(contract_inputs)
        return real_sm(players, needs, seed, contract_inputs=contract_inputs)

    monkeypatch.setattr(fae, "street_market", spy_sm)
    deps_off = tlop.BaseDeps(tlop.snap_modes())
    deps_off.begin_stage("REGULAR_WEEK", SEASON, 6, None, "seed")
    deps_off.street_market([], {}, "seed")

    deps_on = tlop.BaseDeps(tlop.snap_modes(contracts_ambition="active"))
    deps_on.begin_stage("REGULAR_WEEK", SEASON, 6, None, "seed")
    deps_on.street_market([{"id": pid(4), "group": "WR", "ovr": 75}], {}, "seed")
    assert seen[0] is None
    assert len(seen) >= 2 and seen[-1] is not None


def test_step_street_fa_skips_written_run_and_expires_stale_prior_offers():
    """M-3358 H1: league_office.step_street_fa is idempotent per (season, stage, week): skips if a WRITTEN
    league_office_runs row exists, and otherwise expires stale prior-attempt CPU offers before storing."""
    snap = snapshot(players=[player(1, 0, pos="QB", ovr=80), player(4, 32, status="FreeAgent", pos="WR", ovr=76)])

    class WrittenCursor(FakeCursor):
        def execute(self, sql, args=None):
            super().execute(sql, args)
            if "FROM league_office_runs" in " ".join(sql.split()) and "status = 'WRITTEN'" in sql:
                self._ret = (1,)

    class SpyDeps(FakeDeps):
        def market_needs(self, cur, season, target):
            self.calls.append(("market_needs", season, target))
            return {CHI: {"needs": {"WR": 5}, "roster_spots": 1}}

        def street_market(self, players, needs, seed):
            self.calls.append(("street_market",))
            return []

    deps_written = SpyDeps(snap)
    lo.plan_stage(WrittenCursor(), snap, "REGULAR_WEEK", "seed", deps=deps_written, source_fingerprint=FP)
    assert not any(c[0] in ("market_needs", "street_market", "store_offers") for c in deps_written.calls)

    cur_fresh = FakeCursor()
    deps_fresh = SpyDeps(snap)
    lo.plan_stage(cur_fresh, snap, "REGULAR_WEEK", "seed", deps=deps_fresh, source_fingerprint=FP)
    assert any(c[0] == "market_needs" for c in deps_fresh.calls)
    expire_sql = [(s, a) for s, a in cur_fresh.sql
                  if s.startswith("UPDATE contract_offers o SET status = 'EXPIRED'")]
    assert len(expire_sql) == 1
    assert expire_sql[0][1] == (SEASON, "REGULAR_WEEK", 4)


def test_record_written_sweeps_wave_le_current():
    """M-3352 L1: wave-end sweep uses wave <= current so undecided offers in the final wave (COMBINE wave 3)
    do not stay OPEN forever."""
    snap = snapshot("OffSeason", "OffSeason", 5, 4)
    offers = [{"team_id": CHI, "player_id": pid(4), "contract": _contract(), "offer_id": 501}]
    decisions = [{"player_id": pid(4), "team_id": CHI, "offer_index": 0, "status": "ACCEPT",
                  "utility": 0.85, "counter": None}]
    deps = FakeDeps(snap, cpu=offers, decisions=decisions)
    deps.signings_from_decisions = te.signings_from_decisions
    p = plan("COMBINE", snap, deps, wave=3)
    cur = FakeCursor()
    lo.record_written(cur, p, 55)
    sweeps = [(s, a) for s, a in cur.sql if "SET status = 'EXPIRED'" in s]
    assert len(sweeps) == 1
    assert "o.wave <= %s::smallint" in sweeps[0][0]
    assert sweeps[0][1] == (SEASON, [pid(4)], 3, "FREE_AGENCY", 3)


def test_record_written_cutdown_and_preseason_sweep_use_plan_season():
    """M-3352 L2: at CUTDOWN and PRESEASON, plan['calendar_year'] is season+1 while offers are stored under
    plan['season'], so offer_sweep must query plan['season']."""
    for stage, week_idx in (("CUTDOWN", 3), ("PRESEASON", 1)):
        snap = snapshot("PreSeason", "PreSeason", week_idx, year=SEASON + 1)
        deps = FakeDeps(snap, offers=[{
            "id": 901, "kind": "FREE_AGENT", "player_id": pid(4), "team_id": CHI,
            "years": 1, "total_value": 1_000_000, "bonus": 0, "guaranteed": 0,
        }])
        p = plan(stage, snap, deps)
        assert p["season"] == SEASON and p["calendar_year"] == SEASON + 1
        cur = FakeCursor()
        lo.record_written(cur, p, 77)
        sweeps = [(s, a) for s, a in cur.sql if "SET status = 'EXPIRED'" in s]
        assert len(sweeps) == 1
        assert sweeps[0][1][0] == SEASON
        assert pid(4) in sweeps[0][1][1]


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_in_season_street_fa_released_week_and_udfa_offers(tmp_path):
    """Fix 4 + M-3358 H1 on a real-PG scratch copy of madden_tune_p5loopd (season 2028 week 17):
    1. _p5loopd_fixture marks the 243 no-contract players PracticeSquad; market_needs(target=2028) uses MAX_ACTIVE=63.
    2. Step 7b alone (pipeline.weekly_engines.step_street_fa) stores 0 ACCEPTED / 0 offers.
    3. Seed-week order (Step 7b then lo.run(REGULAR_WEEK)) + replay idempotency:
       stale prior-attempt offers are expired, exactly 1 offer set is stored, 0 players ACCEPTED twice,
       every ACCEPTED player has player_seasons.team_id == offer.team_id + a save sign edit, and a second
       lo.run(REGULAR_WEEK) for week 17 skips step_street_fa cleanly.
    4. lo.run(UDFA) stores UDFA offers (stage=UDFA, kind=UDFA, utility non-null, 0 OPEN rows).
    """
    from pipeline import weekly_engines as wc

    conn, cur, snap, pgid_map, index, save = _p5loopd_fixture(tmp_path, season=2028)
    assert sum(1 for p in snap["players"] if p["status"] == "PracticeSquad") == 243
    snap["season"].update({"stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 16})
    orig_ir = set(te.fetch_ir(cur, 2028, week=17))
    rev_pgid = {v: k for k, v in pgid_map.items()}
    for p_dict in snap["players"]:
        if rev_pgid.get(p_dict["pgid"]) in orig_ir:
            p_dict["injury"] = {"status": "AchillesTear", "min_weeks": 0, "max_weeks": 0, "injured_reserve": True}
    # Force one extra release via a queued PENDING RELEASE move so released_week=17 is guaranteed even if all
    # rosters are <= MAX_ACTIVE.
    rel_target = next(p for p in snap["players"]
                      if p["status"] == "Signed" and not (p.get("injury") or {}).get("injured_reserve"))
    rel_pid = next(k for k, v in pgid_map.items() if v == rel_target["pgid"])
    rel_tid = next(t for t, i in index.items() if i == rel_target["team_index"])
    orig_ps = cur.execute(
        "SELECT id, team_id, released_week FROM player_seasons WHERE season = 2028"
    ).fetchall()
    orig_pc = cur.execute("SELECT id, status FROM player_contracts").fetchall()

    seed_lo = "fa-fix4-street-lo"
    seed_lo_replay = "fa-fix4-street-lo-replay"
    seed_wc = "fa-fix4-street-wc"
    seed_stale = "fa-fix4-street-stale"
    seed_udfa = "fa-fix4-udfa"
    run_ids = []
    pending_id = None
    try:
        # 1. Active-list spot gate opens spots on 2028 week 17
        league_2028 = te.fetch_league(cur, 2028, 2028, week=17)
        needs_2028 = te.market_needs(league_2028)
        assert any(n["roster_spots"] > 0 for n in needs_2028.values())

        # 2. Step 7b alone stores 0 ACCEPTED / 0 offers (even without a WRITTEN run)
        wc_dec = wc.step_street_fa(2028, week=17, dsn=scratch_dsn(), seed=seed_wc)
        assert wc_dec == []
        assert cur.execute(
            "SELECT count(*) FROM contract_offers WHERE season = 2028 AND stage = 'REGULAR_WEEK' "
            "AND week = 17 AND status = 'ACCEPTED'"
        ).fetchone()[0] == 0

        # Insert stale prior-attempt CPU offers (1 phantom ACCEPTED on an unsigned FA, 1 OPEN) with no WRITTEN run
        fa_row = cur.execute(
            """SELECT ps.player_id FROM player_seasons ps
               WHERE ps.season = 2028 AND ps.team_id IS NULL LIMIT 1"""
        ).fetchone()
        assert fa_row is not None
        stale_pid = fa_row[0]
        stale_tid = next(iter(index))
        cur.execute(
            """INSERT INTO contract_offers (season, stage, wave, kind, player_id, team_id, from_user, years,
                                            total_value, bonus, guaranteed, status, seed, week)
               VALUES (2028, 'REGULAR_WEEK', NULL, 'FREE_AGENT', %s, %s, false, 1, 1000000, 0, 0, 'ACCEPTED', %s, 17),
                      (2028, 'REGULAR_WEEK', NULL, 'FREE_AGENT', %s, %s, false, 1, 1000000, 0, 0, 'OPEN', %s, 17)""",
            (stale_pid, stale_tid, seed_stale, stale_pid, stale_tid, seed_stale),
        )
        conn.commit()

        # 3. lo.run(REGULAR_WEEK) runs street_market, expires stale prior offers, stores 1 offer set, and writes
        # released_week=17
        pending_id = cur.execute(
            "INSERT INTO franchise_pending_moves (team_id, kind, payload) VALUES (%s, 'RELEASE', %s::jsonb) "
            "RETURNING id", (rel_tid, json.dumps({"player_id": rel_pid})),
        ).fetchone()[0]
        conn.commit()

        deps = RealFaDeps(snap)
        deps.pending_moves = lo.Deps.pending_moves.__get__(deps, type(deps))
        deps.pgid_map = lambda c: dict(pgid_map)
        deps.team_ids = lambda c, s: {i: t for t, i in index.items()}

        rid_lo = lo.run(cur, snap, save, "REGULAR_WEEK", seed=seed_lo, deps=deps, out=[].append)
        run_ids.append(rid_lo)
        st, err, edits1, summary1 = cur.execute(
            "SELECT status, error, edits, summary FROM league_office_runs WHERE id = %s", (rid_lo,)
        ).fetchone()
        assert st == "WRITTEN", (st, err)
        assert (summary1 or {}).get("street_signings", 0) > 0

        # Stale phantom/OPEN rows from prior attempt must be EXPIRED
        stale_statuses = {
            r[0] for r in cur.execute(
                "SELECT status FROM contract_offers WHERE season = 2028 AND seed = %s", (seed_stale,)
            ).fetchall()
        }
        assert stale_statuses == {"EXPIRED"}

        street_rows = cur.execute(
            """SELECT player_id, team_id, stage, wave, kind, status, utility, week
               FROM contract_offers WHERE season = 2028 AND seed = %s""",
            (seed_lo,),
        ).fetchall()
        assert street_rows
        accepted_rows = [(pid_r, tid_r) for pid_r, tid_r, _, _, _, st_r, _, _ in street_rows if st_r == "ACCEPTED"]
        assert accepted_rows
        assert all(st_g == "REGULAR_WEEK" and wv is None and kd == "FREE_AGENT"
                   and st_r != "OPEN" and util is not None and wk == 17
                   for _, _, st_g, wv, kd, st_r, util, wk in street_rows)

        # 0 players ACCEPTED twice in week 17, and 0 OPEN rows left
        dup_acc = cur.execute(
            """SELECT player_id FROM contract_offers
               WHERE season = 2028 AND stage = 'REGULAR_WEEK' AND week = 17 AND status = 'ACCEPTED'
               GROUP BY player_id HAVING count(*) > 1"""
        ).fetchall()
        assert dup_acc == []
        assert cur.execute(
            "SELECT count(*) FROM contract_offers WHERE season = 2028 AND stage = 'REGULAR_WEEK' "
            "AND week = 17 AND from_user = false AND status = 'OPEN'"
        ).fetchone()[0] == 0

        # Every ACCEPTED offer has player_seasons.team_id == offer.team_id and a Roster sign edit in edits1
        sign_by_pgid = {s["pgid"]: s for s in (edits1 or {}).get("sign") or []}
        for acc_pid, acc_tid in accepted_rows:
            ps_tid, ps_rw = cur.execute(
                "SELECT team_id, released_week FROM player_seasons WHERE player_id = %s AND season = 2028",
                (acc_pid,),
            ).fetchone()
            assert ps_tid == acc_tid and ps_rw is None
            sign_edit = sign_by_pgid.get(pgid_map[acc_pid])
            assert sign_edit is not None and sign_edit["team_index"] == index[acc_tid]
            assert sign_edit.get("contract")

        got_rel_wk = cur.execute(
            "SELECT released_week FROM player_seasons WHERE player_id = %s AND season = 2028", (rel_pid,)
        ).fetchone()[0]
        assert got_rel_wk == 17

        # Replay lo.run(REGULAR_WEEK) on the same week -> idempotent (skips street FA, 0 new offers)
        rid_replay = lo.run(cur, snap, save, "REGULAR_WEEK", seed=seed_lo_replay, deps=deps, out=[].append)
        run_ids.append(rid_replay)
        st_r, err_r, summary_r = cur.execute(
            "SELECT status, error, summary FROM league_office_runs WHERE id = %s", (rid_replay,)
        ).fetchone()
        assert st_r == "WRITTEN", (st_r, err_r)
        assert (summary_r or {}).get("street_signings", 0) == 0
        assert cur.execute(
            "SELECT count(*) FROM contract_offers WHERE season = 2028 AND seed = %s", (seed_lo_replay,)
        ).fetchone()[0] == 0

        # 4. lo.run(UDFA) stores UDFA offers with kind='UDFA', stage='UDFA', utility non-null, 0 OPEN
        udfa_snap = snapshot("OffSeason", "OffSeason", 15, 10, year=2028, players=list(snap["players"]))
        for p_dict in udfa_snap["players"]:
            if p_dict["status"] == "FreeAgent":
                p_dict["years_pro"] = 0
        rid_udfa = lo.run(cur, udfa_snap, save, "UDFA", seed=seed_udfa, deps=deps, out=[].append)
        run_ids.append(rid_udfa)
        st_u, err_u = cur.execute("SELECT status, error FROM league_office_runs WHERE id = %s", (rid_udfa,)).fetchone()
        assert st_u == "WRITTEN", (st_u, err_u)
        udfa_rows = cur.execute(
            "SELECT stage, wave, kind, status, utility FROM contract_offers WHERE season = 2028 AND seed = %s",
            (seed_udfa,),
        ).fetchall()
        assert udfa_rows
        assert all(r[0] == "UDFA" and r[1] is None and r[2] == "UDFA" and r[3] != "OPEN" and r[4] is not None
                   for r in udfa_rows)
    finally:
        conn.rollback()
        cur.execute("DELETE FROM contract_offers WHERE season = 2028 AND seed IN (%s, %s, %s, %s, %s)",
                    (seed_lo, seed_lo_replay, seed_wc, seed_stale, seed_udfa))
        if pending_id is not None:
            cur.execute("DELETE FROM franchise_pending_moves WHERE id = %s", (pending_id,))
        for ps_id, tid, rw in orig_ps:
            cur.execute("UPDATE player_seasons SET team_id = %s, released_week = %s WHERE id = %s",
                        (tid, rw, ps_id))
        for pc_id, pc_st in orig_pc:
            cur.execute("UPDATE player_contracts SET status = %s WHERE id = %s AND status IS DISTINCT FROM %s",
                        (pc_st, pc_id, pc_st))
        for rid in run_ids:
            cur.execute("DELETE FROM league_office_runs WHERE id = %s", (rid,))
        conn.commit()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_combine_wave3_expires_undecided_cpu_offers_and_keeps_user_open(tmp_path):
    """M-3352 L1 on a real-PG scratch copy of madden_tune_p5loopd (season 2027 COMBINE wave 3):
    running COMBINE wave 3 expires every CPU OPEN offer in FREE_AGENCY (including wave 3 undecided offers),
    leaving 0 CPU OPEN rows while keeping JR's from_user=true OPEN offers OPEN."""
    conn, cur, snap, pgid_map, index, save = _p5loopd_fixture(tmp_path, season=2027)
    snap["season"].update({"stage": "OffSeason", "week_type": "OffSeason", "week_index": 5, "offseason_stage": 4})
    seed = "fa-res-combine-w3"
    seed_extra = "fa-res-combine-w3-extra"
    run_id = None
    orig = cur.execute("SELECT id, status FROM contract_offers WHERE season = 2027").fetchall()
    try:
        league = te.fetch_league(cur, 2027, te.target_season(2027, stage="FREE_AGENCY"))
        fas = te.free_agents(league)
        assert len(fas) >= 2
        undecided_pid = fas[-1]["id"]
        user_pid = fas[-2]["id"]
        tid = next(iter(index))
        cur.execute(
            """INSERT INTO contract_offers (season, stage, wave, kind, player_id, team_id, from_user, years,
                                            total_value, bonus, guaranteed, status, seed)
               VALUES (2027, 'FREE_AGENCY', 3, 'FREE_AGENT', %s, %s, false, 1, 1000000, 0, 0, 'OPEN', %s),
                      (2027, 'FREE_AGENCY', 3, 'FREE_AGENT', %s, %s, true, 1, 1000000, 0, 0, 'OPEN', %s)""",
            (undecided_pid, tid, seed_extra, user_pid, tid, seed_extra),
        )
        conn.commit()

        deps = RealFaDeps(snap)
        deps.pending_moves = lo.Deps.pending_moves.__get__(deps, type(deps))
        deps.pgid_map = lambda c: dict(pgid_map)
        deps.team_ids = lambda c, s: {i: t for t, i in index.items()}

        run_id = lo.run(cur, snap, save, "COMBINE", wave=3, seed=seed, deps=deps, out=[].append)
        st, err = cur.execute("SELECT status, error FROM league_office_runs WHERE id = %s", (run_id,)).fetchone()
        assert st == "WRITTEN", (st, err)

        cpu_w3_open = cur.execute(
            """SELECT count(*) FROM contract_offers
               WHERE season = 2027 AND stage = 'FREE_AGENCY' AND wave = 3
                 AND from_user = false AND status = 'OPEN'"""
        ).fetchone()[0]
        assert cpu_w3_open == 0

        cpu_all_open = cur.execute(
            """SELECT count(*) FROM contract_offers
               WHERE season = 2027 AND stage = 'FREE_AGENCY' AND from_user = false AND status = 'OPEN'"""
        ).fetchone()[0]
        assert cpu_all_open == 0

        user_open = cur.execute(
            """SELECT status FROM contract_offers
               WHERE season = 2027 AND seed = %s AND from_user = true""",
            (seed_extra,),
        ).fetchone()[0]
        assert user_open == "OPEN"
    finally:
        conn.rollback()
        cur.execute("DELETE FROM contract_offers WHERE season = 2027 AND seed IN (%s, %s)", (seed, seed_extra))
        for oid, st in orig:
            cur.execute("UPDATE contract_offers SET status = %s WHERE id = %s", (st, oid))
        if run_id is not None:
            cur.execute("DELETE FROM league_office_runs WHERE id = %s", (run_id,))
        conn.commit()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_in_season_practice_squad_promotions_demotions_and_limits(tmp_path):
    """M-3373 on a real-PG scratch copy of madden_tune_p5loopd (season 2028 week 17):
    - Real te.practice_squad (MAX_ACTIVE=63 excluding IR, PRACTICE_SQUAD_LIMIT=12) + pending PS_PROMOTE /
      PS_DEMOTE run inside lo.run(REGULAR_WEEK).
    - Proves: edits['lists'] carries both Roster (PS_PROMOTE, 1-yr minimum contract + PLYR_CAPSALARY) and
      PracticeSquad (PS_DEMOTE, no contract) moves; pending moves mark WRITTEN; every team ends <= 63 active
      (excluding IR) and <= 12 practice squad; no IR player is demoted; save_ps + ps_signs <= 12.
    """
    from collections import Counter

    conn, cur, snap, pgid_map, index, save = _p5loopd_fixture(tmp_path, season=2028)
    snap["season"].update({"stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 16})
    orig_ir = set(te.fetch_ir(cur, 2028, week=17))
    rev_pgid = {v: k for k, v in pgid_map.items()}
    for p_dict in snap["players"]:
        if rev_pgid.get(p_dict["pgid"]) in orig_ir:
            p_dict["injury"] = {"status": "AchillesTear", "min_weeks": 0, "max_weeks": 0, "injured_reserve": True}

    # Pick one team with < 12 PS players for a queued JR PS_DEMOTE and one PS player on another team for PS_PROMOTE
    ps_counts_by_idx = Counter(
        p["team_index"] for p in snap["players"] if p["status"] == "PracticeSquad" and p["team_index"] < 32
    )
    dem_idx = next(ti for ti in range(32) if ps_counts_by_idx[ti] < te.PRACTICE_SQUAD_LIMIT)
    dem_player = next(
        p for p in snap["players"]
        if p["team_index"] == dem_idx and p["status"] == "Signed" and not (p.get("injury") or {}).get("injured_reserve")
    )
    dem_pid = rev_pgid[dem_player["pgid"]]
    dem_tid = next(t for t, i in index.items() if i == dem_idx)

    prom_player = next(
        p for p in snap["players"]
        if p["team_index"] != dem_idx and p["status"] == "PracticeSquad" and p["team_index"] < 32
    )
    prom_pid = rev_pgid[prom_player["pgid"]]
    prom_tid = next(t for t, i in index.items() if i == prom_player["team_index"])
    prom_contract = te.make_contract(1_000_000, 1, "MINIMUM", 2028, bonus_share=0.0, guar_share=0.0)

    orig_ps = cur.execute("SELECT id, team_id, released_week FROM player_seasons WHERE season = 2028").fetchall()
    orig_pc = cur.execute("SELECT id, status FROM player_contracts").fetchall()
    seed = "ps-in-season-w17"
    run_id = None
    pending_ids = []
    try:
        pending_ids.append(cur.execute(
            "INSERT INTO franchise_pending_moves (team_id, kind, payload) VALUES (%s, 'PS_DEMOTE', %s::jsonb) RETURNING id",
            (dem_tid, json.dumps({"player_id": dem_pid})),
        ).fetchone()[0])
        pending_ids.append(cur.execute(
            "INSERT INTO franchise_pending_moves (team_id, kind, payload) VALUES (%s, 'PS_PROMOTE', %s::jsonb) RETURNING id",
            (prom_tid, json.dumps({"player_id": prom_pid, "contract": prom_contract})),
        ).fetchone()[0])
        conn.commit()

        class RealPsDeps(RealFaDeps):
            practice_squad = lo.Deps.practice_squad

        deps = RealPsDeps(snap)
        deps.pending_moves = lo.Deps.pending_moves.__get__(deps, type(deps))
        deps.pgid_map = lambda c: dict(pgid_map)
        deps.team_ids = lambda c, s: {i: t for t, i in index.items()}

        run_id = lo.run(cur, snap, save, "REGULAR_WEEK", seed=seed, deps=deps, out=[].append)
        st, err, edits, summary = cur.execute(
            "SELECT status, error, edits, summary FROM league_office_runs WHERE id = %s", (run_id,)
        ).fetchone()
        assert st == "WRITTEN", (st, err)

        pending_statuses = dict(cur.execute(
            "SELECT id, status FROM franchise_pending_moves WHERE id = ANY(%s)", (pending_ids,)
        ).fetchall())
        assert all(pending_statuses[i] == "WRITTEN" for i in pending_ids)

        lists = (edits or {}).get("lists") or []
        by_pgid = {item["pgid"]: item for item in lists}
        releases = set((edits or {}).get("release") or [])
        # Post-trade-deadline (week 17 > 8): every in-season PS_DEMOTE (JR pending + CPU) goes through waivers -> RELEASE
        assert dem_player["pgid"] in releases
        assert dem_player["pgid"] not in by_pgid
        assert by_pgid[prom_player["pgid"]]["list"] == "Roster"
        assert by_pgid[prom_player["pgid"]]["contract"]["Length"] == 1
        assert any(item["list"] == "Roster" and item["pgid"] != prom_player["pgid"] for item in lists)
        assert (summary or {}).get("practice_squad:PS_PROMOTE", 0) > 0
        assert (summary or {}).get("practice_squad:PS_DEMOTE", 0) == 0
        assert (summary or {}).get("practice_squad:RELEASE", 0) > 0
        # L1: summary counts accepted moves only, matching the written edits (1 pending PS_PROMOTE + 1 pending PS_DEMOTE release + CPU moves)
        assert summary["practice_squad:PS_PROMOTE"] == summary["list_to_roster"] - 1
        assert summary["practice_squad:RELEASE"] + summary.get("legality_release", 0) == summary["release"] - 1
        assert summary["practice_squad:SIGN"] == summary.get("sign_practice_squad", 0)

        # M-3396 (a): CPU in-season promotions carry week-17 prorated minimum salary (not full 1-year minimum)
        cpu_promos = [item for item in lists if item["list"] == "Roster" and item["pgid"] != prom_player["pgid"]]
        assert cpu_promos
        max_full_min_units = ce.minimum_salary(7, 255_400_000) // ce.MONEY_UNIT
        for item in cpu_promos:
            assert 0 < item["contract"]["SalaryYear0"] < max_full_min_units // 2

        players_edits = {pe["pgid"]: pe["set"] for pe in (edits or {}).get("players") or []}
        for item in lists:
            assert rev_pgid.get(item["pgid"]) not in orig_ir
            if item["list"] == "Roster":
                assert "PLYR_CAPSALARY" in players_edits.get(item["pgid"], {})

        # save_ps + ps_signs <= PRACTICE_SQUAD_LIMIT (save_writer.mjs planSign runs before planListChanges)
        signs = (edits or {}).get("sign") or []
        ps_sign_counts = Counter(s["team_index"] for s in signs if s["list"] == "PracticeSquad")
        for ti in range(32):
            if ps_sign_counts[ti]:
                assert ps_counts_by_idx[ti] + ps_sign_counts[ti] <= te.PRACTICE_SQUAD_LIMIT

        # Post-write active (excluding IR) <= MAX_ACTIVE (63) and practice squad <= PRACTICE_SQUAD_LIMIT (12)
        state_map = {
            pl["pgid"]: [pl["status"], pl["team_index"], bool((pl.get("injury") or {}).get("injured_reserve"))]
            for pl in snap["players"]
        }
        for g in (edits or {}).get("release") or []:
            state_map[g] = ["FreeAgent", 32, False]
        for s in signs:
            state_map[s["pgid"]] = ["Signed" if s["list"] == "Roster" else "PracticeSquad", s["team_index"], False]
        for l in lists:
            state_map[l["pgid"]] = ["Signed" if l["list"] == "Roster" else "PracticeSquad", l["team_index"], False]
        for pe in (edits or {}).get("players") or []:
            if "IsInjuredReserve" in (pe.get("set") or {}):
                state_map[pe["pgid"]][2] = bool(pe["set"]["IsInjuredReserve"])
        for ti in range(32):
            active_n = sum(1 for st_v, ti_v, ir_v in state_map.values() if ti_v == ti and st_v == "Signed" and not ir_v)
            ps_n = sum(1 for st_v, ti_v, _ in state_map.values() if ti_v == ti and st_v == "PracticeSquad")
            assert active_n <= te.MAX_ACTIVE
            assert ps_n <= te.PRACTICE_SQUAD_LIMIT
    finally:
        conn.rollback()
        cur.execute("DELETE FROM contract_offers WHERE season = 2028 AND seed = %s", (seed,))
        if pending_ids:
            cur.execute("DELETE FROM franchise_pending_moves WHERE id = ANY(%s)", (pending_ids,))
        for ps_id, tid, rw in orig_ps:
            cur.execute("UPDATE player_seasons SET team_id = %s, released_week = %s WHERE id = %s", (tid, rw, ps_id))
        for pc_id, pc_st in orig_pc:
            cur.execute("UPDATE player_contracts SET status = %s WHERE id = %s AND status IS DISTINCT FROM %s", (pc_st, pc_id, pc_st))
        if run_id is not None:
            cur.execute("DELETE FROM league_office_runs WHERE id = %s", (run_id,))
        conn.commit()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_omits_phantom_db_players_with_zero_refusals(tmp_path):
    """M-3395 M1 + L1 on a scratch copy of madden_tune_p5loopd:
    when DB on-team/no-contract players are absent from the save snapshot, _sync_practice_squad_league marks
    them GONE so 0 moves are refused with 'not in the save', no phantom pgid enters edits, and accepted counts
    equal written moves."""
    conn, cur, snap, pgid_map, index, save = _p5loopd_fixture(tmp_path, season=2028)
    snap["season"].update({"stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 16})
    phantom_pgids = {p["pgid"] for p in snap["players"] if p["status"] == "PracticeSquad"}
    phantom_pgids = set(sorted(phantom_pgids)[:20])
    snap["players"] = [p for p in snap["players"] if p["pgid"] not in phantom_pgids]

    orig_ps = cur.execute("SELECT id, team_id, released_week FROM player_seasons WHERE season = 2028").fetchall()
    orig_pc = cur.execute("SELECT id, status FROM player_contracts").fetchall()
    seed = "ps-m1-phantom-drop"
    run_id = None
    try:
        class RealPsDeps(RealFaDeps):
            practice_squad = lo.Deps.practice_squad

        deps = RealPsDeps(snap)
        deps.pending_moves = lo.Deps.pending_moves.__get__(deps, type(deps))
        deps.pgid_map = lambda c: dict(pgid_map)
        deps.team_ids = lambda c, s: {i: t for t, i in index.items()}

        reports = []
        run_id = lo.run(cur, snap, save, "REGULAR_WEEK", seed=seed, deps=deps, out=reports.append)
        st, err, edits, summary = cur.execute(
            "SELECT status, error, edits, summary FROM league_office_runs WHERE id = %s", (run_id,)
        ).fetchone()
        assert st == "WRITTEN", (st, err)
        warnings = json.loads(reports[-1]).get("warnings") or []
        assert not any("not in the save" in w or "refused" in w for w in warnings)
        written_pgids = (
            set((edits or {}).get("release") or [])
            | {x["pgid"] for x in (edits or {}).get("sign") or []}
            | {x["pgid"] for x in (edits or {}).get("lists") or []}
        )
        assert not (written_pgids & phantom_pgids)
        assert summary.get("practice_squad:SIGN", 0) == summary.get("sign_practice_squad", 0)
        assert summary.get("practice_squad:PS_PROMOTE", 0) == summary.get("list_to_roster", 0)
        assert summary.get("practice_squad:PS_DEMOTE", 0) == 0 == summary.get("list_to_practice_squad", 0)
        assert summary.get("practice_squad:RELEASE", 0) > 0
        assert summary["practice_squad:RELEASE"] + summary.get("legality_release", 0) == summary.get("release", 0)
    finally:
        conn.rollback()
        cur.execute("DELETE FROM contract_offers WHERE season = 2028 AND seed = %s", (seed,))
        for ps_id, tid, rw in orig_ps:
            cur.execute("UPDATE player_seasons SET team_id = %s, released_week = %s WHERE id = %s", (tid, rw, ps_id))
        for pc_id, pc_st in orig_pc:
            cur.execute("UPDATE player_contracts SET status = %s WHERE id = %s AND status IS DISTINCT FROM %s", (pc_st, pc_id, pc_st))
        if run_id is not None:
            cur.execute("DELETE FROM league_office_runs WHERE id = %s", (run_id,))
        conn.commit()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_real_snapshot_audit_w17_and_replay_guard(tmp_path):
    """M-3395 M1 / L1 / L2 + M-3396 + M-3407 H1 / M-3411 Q1-Q5 on CAREER-TUNE-P5LOOPD at seed 'audit-w17':
    - 0 'not in the save' refusals and 0 legality releases;
    - all 29 active-roster demotions at week 17 (> TRADE_DEADLINE_WEEK=8) go through waivers -> RELEASE;
    - 7 prorated PS_PROMOTE moves, 2 prorated street_signings, and 84 PS SIGN moves with accepted == written;
    - 0 teams with 0 active LS after week 17 cuts/moves;
    - replay on the same (season, REGULAR_WEEK, 17) hits the L2 WRITTEN guard with 0 PS moves;
    - original CAREER-TUNE-P5LOOPD sha256 is unchanged."""
    import hashlib
    import shutil
    from pathlib import Path

    p5loopd_src = Path(os.environ.get(
        "LEAGUE_OFFICE_P5LOOPD_SAVE",
        "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-P5LOOPD",
    ))
    if not p5loopd_src.exists():
        pytest.skip(f"real save not present at {p5loopd_src}")
    sha_before = hashlib.sha256(p5loopd_src.read_bytes()).hexdigest()
    save_copy = tmp_path / "CAREER-TUNE-P5LOOPD-COPY"
    shutil.copy2(p5loopd_src, save_copy)

    dsn = scratch_dsn()
    import psycopg
    conn = psycopg.connect(dsn)
    cur = conn.cursor()
    orig_ps = cur.execute("SELECT id, team_id, released_week FROM player_seasons WHERE season = 2028").fetchall()
    orig_pc = cur.execute("SELECT id, status FROM player_contracts").fetchall()
    run_ids = []
    seed = "audit-w17"
    seed_replay = "audit-w17-replay"
    try:
        snap = lo.Deps.read_snapshot(None, str(save_copy))
        snap["season"].update({"stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 16})
        state = lo.Deps.league_state(None, str(save_copy))

        class RealSavePsDeps(RealFaDeps):
            practice_squad = lo.Deps.practice_squad
            waivers = lo.Deps.waivers
            cutdown = lo.Deps.cutdown
            pgid_map = lo.Deps.pgid_map
            team_ids = lo.Deps.team_ids
            league_caps = lo.Deps.league_caps
            league_state = lo.Deps.league_state
            previous_injuries = lo.Deps.previous_injuries
            released_last_run = lo.Deps.released_last_run
            staff_depth_chart = lo.Deps.staff_depth_chart
            team_schemes = lo.Deps.team_schemes
            jr_charts = lo.Deps.jr_charts
            ps_without_contract = lo.Deps.ps_without_contract

        deps = RealSavePsDeps(snap)
        deps.state = state
        deps.prep_doc = {"players": [], "records": []}
        deps.pending_moves = lo.Deps.pending_moves.__get__(deps, type(deps))

        reports1 = []
        rid1 = lo.run(cur, snap, str(save_copy), "REGULAR_WEEK", seed=seed, deps=deps, out=reports1.append)
        run_ids.append(rid1)
        st1, err1, edits1, sum1 = cur.execute(
            "SELECT status, error, edits, summary FROM league_office_runs WHERE id = %s", (rid1,)
        ).fetchone()
        assert st1 == "WRITTEN", (st1, err1)
        warnings1 = json.loads(reports1[-1]).get("warnings") or []
        assert not any("not in the save" in w or "refused" in w for w in warnings1)
        assert sum1.get("legality_release", 0) == 0
        assert sum1.get("practice_squad:PS_DEMOTE", 0) == 0 == sum1.get("list_to_practice_squad", 0)
        assert sum1["practice_squad:RELEASE"] == 29 == sum1["release"]
        assert sum1["practice_squad:PS_PROMOTE"] == 7 == sum1["list_to_roster"]
        assert sum1["practice_squad:SIGN"] == 84 == sum1["sign_practice_squad"]
        assert sum1["street_signings"] == 2 == sum1["sign_roster"]
        promo_units = sorted(item["contract"]["SalaryYear0"] for item in (edits1 or {}).get("lists") or [] if item["list"] == "Roster")
        assert promo_units == [18, 21, 21, 22, 22, 23, 23]
        street_units = sorted(item["contract"]["SalaryYear0"] for item in (edits1 or {}).get("sign") or [] if item["list"] == "Roster")
        assert street_units == [21, 23]
        for item in (edits1 or {}).get("sign") or []:
            if item["list"] == "Roster":
                assert item["contract"]["BonusYear0"] == 0

        # M-3407 H1: every team keeps at least 1 active (non-IR) LS after week 17 cuts/moves
        post_state = {
            pl["pgid"]: [pl["status"], pl["team_index"], bool((pl.get("injury") or {}).get("injured_reserve")), pl["position"]]
            for pl in snap["players"]
        }
        for g in (edits1 or {}).get("release") or []:
            if g in post_state:
                post_state[g][0], post_state[g][1], post_state[g][2] = "FreeAgent", 32, False
        for s in (edits1 or {}).get("sign") or []:
            if s["pgid"] in post_state:
                post_state[s["pgid"]][0] = "Signed" if s["list"] == "Roster" else "PracticeSquad"
                post_state[s["pgid"]][1], post_state[s["pgid"]][2] = s["team_index"], False
        for item in (edits1 or {}).get("lists") or []:
            if item["pgid"] in post_state:
                post_state[item["pgid"]][0] = "Signed" if item["list"] == "Roster" else "PracticeSquad"
                post_state[item["pgid"]][1], post_state[item["pgid"]][2] = item["team_index"], False
        for pe in (edits1 or {}).get("players") or []:
            if "IsInjuredReserve" in (pe.get("set") or {}) and pe["pgid"] in post_state:
                post_state[pe["pgid"]][2] = bool(pe["set"]["IsInjuredReserve"])
        ls_zero = [
            ti for ti in range(32)
            if not any(st_v == "Signed" and ti_v == ti and not ir_v and pos_v == "LS"
                       for st_v, ti_v, ir_v, pos_v in post_state.values())
        ]
        assert ls_zero == []

        # L2: replay on the written snapshot for (season=2028, stage='REGULAR_WEEK', week=17) skips step_practice_squad
        snap2 = deps.read_snapshot(str(save_copy))
        by2 = {p["pgid"]: p for p in snap2["players"]}
        for item in (edits1 or {}).get("lists") or []:
            pl = by2[item["pgid"]]
            pl["status"] = "Signed" if item["list"] == "Roster" else "PracticeSquad"
            pl["team_index"] = item["team_index"]
        deps2 = RealSavePsDeps(snap2)
        deps2.state = state
        deps2.prep_doc = {"players": [], "records": []}
        deps2.pending_moves = lo.Deps.pending_moves.__get__(deps2, type(deps2))
        rid2 = lo.run(cur, snap2, str(save_copy), "REGULAR_WEEK", seed=seed_replay, deps=deps2, out=[].append)
        run_ids.append(rid2)
        st2, err2, edits2, sum2 = cur.execute(
            "SELECT status, error, edits, summary FROM league_office_runs WHERE id = %s", (rid2,)
        ).fetchone()
        assert st2 == "WRITTEN", (st2, err2)
        assert not (edits2 or {}).get("lists")
        assert not (edits2 or {}).get("sign")
        assert not (edits2 or {}).get("release")
        assert sum2.get("practice_squad:SIGN", 0) == 0
    finally:
        conn.rollback()
        cur.execute("DELETE FROM contract_offers WHERE season = 2028 AND seed IN (%s, %s)", (seed, seed_replay))
        for ps_id, tid, rw in orig_ps:
            cur.execute("UPDATE player_seasons SET team_id = %s, released_week = %s WHERE id = %s", (tid, rw, ps_id))
        for pc_id, pc_st in orig_pc:
            cur.execute("UPDATE player_contracts SET status = %s WHERE id = %s AND status IS DISTINCT FROM %s", (pc_st, pc_id, pc_st))
        for rid in run_ids:
            cur.execute("DELETE FROM league_office_runs WHERE id = %s", (rid,))
        conn.commit()
        conn.close()
    assert hashlib.sha256(p5loopd_src.read_bytes()).hexdigest() == sha_before


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_w17_written_reingest_to_w18_waiver_claims(tmp_path):
    """M-3407 M2 + M-3407 H1 + M-3411 L3 on real CAREER-TUNE-P5LOOPD:
    - Week 17 WRITTEN writes real save copy (0 teams with 0 active LS on read-back);
    - Re-ingesting the written save via load_save.load_snapshot preserves released players' RELEASED contracts;
    - Week 18 REGULAR_WEEK awards waiver_claims with non-None 1/18-prorated base salary and 0 bonus, and excludes
      each player's releasing from_team_id."""
    import hashlib
    import shutil
    from pathlib import Path
    import psycopg
    from pipeline import load_save

    p5loopd_src = Path(os.environ.get(
        "LEAGUE_OFFICE_P5LOOPD_SAVE",
        "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-P5LOOPD",
    ))
    if not p5loopd_src.exists():
        pytest.skip(f"real save not present at {p5loopd_src}")
    sha_before = hashlib.sha256(p5loopd_src.read_bytes()).hexdigest()
    save_copy = tmp_path / "CAREER-TUNE-P5LOOPD-W18"
    shutil.copy2(p5loopd_src, save_copy)

    class _NoCommitConn:
        def __init__(self, real):
            self._real = real

        def commit(self):
            pass

        def rollback(self):
            pass
        def close(self):
            pass

        def __getattr__(self, name):
            return getattr(self._real, name)

    class _NoCommitCur:
        def __init__(self, real, conn_proxy):
            self._real = real
            self.connection = conn_proxy

        def __getattr__(self, name):
            return getattr(self._real, name)

        def __iter__(self):
            return iter(self._real)

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = _NoCommitCur(conn.cursor(), _NoCommitConn(conn))
        snap17 = lo.Deps.read_snapshot(None, str(save_copy))
        snap17["season"].update({"stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 16})

        class RealWriteDeps(RealFaDeps):
            practice_squad = lo.Deps.practice_squad
            waivers = lo.Deps.waivers
            cutdown = lo.Deps.cutdown
            pgid_map = lo.Deps.pgid_map
            team_ids = lo.Deps.team_ids
            league_caps = lo.Deps.league_caps
            league_state = lo.Deps.league_state
            previous_injuries = lo.Deps.previous_injuries
            released_last_run = lo.Deps.released_last_run
            staff_depth_chart = lo.Deps.staff_depth_chart
            team_schemes = lo.Deps.team_schemes
            jr_charts = lo.Deps.jr_charts
            ps_without_contract = lo.Deps.ps_without_contract
            read_snapshot = lo.Deps.read_snapshot
            write_save = lo.Deps.write_save

        deps17 = RealWriteDeps(snap17)
        deps17.state = lo.Deps.league_state(None, str(save_copy))
        deps17.prep_doc = {"players": [], "records": []}
        deps17.pending_moves = lo.Deps.pending_moves.__get__(deps17, type(deps17))

        rid17 = lo.run(cur, snap17, str(save_copy), "REGULAR_WEEK", seed="audit-w17", deps=deps17, out=[].append)
        st17, err17, sum17 = cur.execute(
            "SELECT status, error, summary FROM league_office_runs WHERE id = %s", (rid17,)
        ).fetchone()
        assert st17 == "WRITTEN", (st17, err17)
        assert sum17["release"] == 29

        snap18 = lo.Deps.read_snapshot(None, str(save_copy))
        ls_zero = [
            ti for ti in range(32)
            if not any(p["team_index"] == ti and p["status"] == "Signed"
                       and not (p.get("injury") or {}).get("injured_reserve") and p["position"] == "LS"
                       for p in snap18["players"])
        ]
        assert ls_zero == []

        snap18["season"].update({"stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 17})
        load_save.load_snapshot(cur, snap18)

        rel_from_tid = dict(cur.execute(
            """SELECT c.player_id, c.team_id FROM player_contracts c
               JOIN player_seasons ps ON ps.player_id = c.player_id AND ps.season = c.season
               WHERE c.season = 2028 AND ps.released_week = 17 AND c.status = 'RELEASED'"""
        ).fetchall())
        assert len(rel_from_tid) == 29

        deps18 = RealWriteDeps(snap18)
        deps18.state = lo.Deps.league_state(None, str(save_copy))
        deps18.prep_doc = {"players": [], "records": []}
        deps18.pending_moves = lo.Deps.pending_moves.__get__(deps18, type(deps18))

        rid18 = lo.run(cur, snap18, str(save_copy), "REGULAR_WEEK", seed="audit-w18", deps=deps18, out=[].append)
        st18, err18, edits18, sum18 = cur.execute(
            "SELECT status, error, edits, summary FROM league_office_runs WHERE id = %s", (rid18,)
        ).fetchone()
        assert st18 == "WRITTEN", (st18, err18)
        assert (sum18 or {}).get("waivers:WAIVER_CLAIM", 0) > 0

        claim_rows = cur.execute(
            """SELECT wc.player_id, wc.team_id, wc.awarded, p.madden_pgid
               FROM waiver_claims wc
               JOIN players p ON p.id = wc.player_id
               WHERE wc.season = 2028 AND wc.week = 18"""
        ).fetchall()
        assert claim_rows
        awarded = [r for r in claim_rows if r[2]]
        assert len(awarded) == sum18["waivers:WAIVER_CLAIM"]
        assert all(r[1] != rel_from_tid[r[0]] for r in claim_rows if r[0] in rel_from_tid)

        signs_by_pgid = {s["pgid"]: s for s in (edits18 or {}).get("sign") or [] if s["list"] == "Roster"}
        for _, _, _, pgid in awarded:
            s = signs_by_pgid.get(pgid)
            assert s is not None
            assert s["contract"] is not None
            assert s["contract"]["BonusYear0"] == 0
            assert s["contract"]["SalaryYear0"] > 0
    finally:
        conn.rollback()
        conn.close()
    assert hashlib.sha256(p5loopd_src.read_bytes()).hexdigest() == sha_before


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_low1_failed_write_retry_does_not_duplicate_waiver_claims(tmp_path):
    """LOW-1 on real CAREER-TUNE-P5LOOPD:
    week-17 WRITTEN -> load_snapshot -> week-18 forced write failure (FAILED) -> week-18 retry (WRITTEN) ->
    week-18 replay (WRITTEN) leaves one exact set of waiver_claims rows (no 2x duplicate on retry)."""
    import shutil
    from pathlib import Path
    import psycopg
    from pipeline import load_save

    p5loopd_src = Path(os.environ.get(
        "LEAGUE_OFFICE_P5LOOPD_SAVE",
        "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-P5LOOPD",
    ))
    if not p5loopd_src.exists():
        pytest.skip(f"real save not present at {p5loopd_src}")
    save_copy = tmp_path / "CAREER-TUNE-P5LOOPD-RETRY"
    shutil.copy2(p5loopd_src, save_copy)

    conn = psycopg.connect(scratch_dsn())
    cur = conn.cursor()
    orig_ps = cur.execute("SELECT id, team_id, released_week FROM player_seasons WHERE season = 2028").fetchall()
    orig_max_ps = cur.execute("SELECT COALESCE(MAX(id), 0) FROM player_seasons").fetchone()[0]
    orig_pc = cur.execute("SELECT id, status FROM player_contracts").fetchall()
    orig_max_pc = cur.execute("SELECT COALESCE(MAX(id), 0) FROM player_contracts").fetchone()[0]
    orig_max_run = cur.execute("SELECT COALESCE(MAX(id), 0) FROM league_office_runs").fetchone()[0]
    try:
        snap17 = lo.Deps.read_snapshot(None, str(save_copy))
        snap17["season"].update({"stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 16})

        class RealRetryDeps(RealFaDeps):
            practice_squad = lo.Deps.practice_squad
            waivers = lo.Deps.waivers
            cutdown = lo.Deps.cutdown
            pgid_map = lo.Deps.pgid_map
            team_ids = lo.Deps.team_ids
            league_caps = lo.Deps.league_caps
            league_state = lo.Deps.league_state
            previous_injuries = lo.Deps.previous_injuries
            released_last_run = lo.Deps.released_last_run
            staff_depth_chart = lo.Deps.staff_depth_chart
            team_schemes = lo.Deps.team_schemes
            jr_charts = lo.Deps.jr_charts
            ps_without_contract = lo.Deps.ps_without_contract
            read_snapshot = lo.Deps.read_snapshot
            write_save = lo.Deps.write_save

        def make_deps(snap):
            d = RealRetryDeps(snap)
            d.state = lo.Deps.league_state(None, str(save_copy))
            d.prep_doc = {"players": [], "records": []}
            d.pending_moves = lo.Deps.pending_moves.__get__(d, type(d))
            return d

        rid17 = lo.run(cur, snap17, str(save_copy), "REGULAR_WEEK", seed="audit-w17",
                       deps=make_deps(snap17), out=[].append)
        assert cur.execute("SELECT status FROM league_office_runs WHERE id = %s", (rid17,)).fetchone()[0] == "WRITTEN"

        snap18 = lo.Deps.read_snapshot(None, str(save_copy))
        snap18["season"].update({"stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 17})
        load_save.load_snapshot(cur, snap18)
        conn.commit()

        # 1) Forced write failure in week 18
        deps_fail = make_deps(snap18)
        deps_fail.write_save = lambda s, e, o: (False, "forced save_writer failure")
        rid_fail = lo.run(cur, snap18, str(save_copy), "REGULAR_WEEK", seed="audit-w18",
                            deps=deps_fail, out=[].append)
        assert cur.execute("SELECT status FROM league_office_runs WHERE id = %s", (rid_fail,)).fetchone()[0] == "FAILED"
        fail_total, fail_awarded = cur.execute(
            "SELECT count(*), COALESCE(sum(awarded::int), 0) FROM waiver_claims WHERE season = 2028 AND week = 18"
        ).fetchone()
        assert fail_total > 0 and fail_awarded > 0

        # 2) Retry in week 18 succeeds: claims stay at single count (no doubling)
        rid_ok = lo.run(cur, snap18, str(save_copy), "REGULAR_WEEK", seed="audit-w18",
                        deps=make_deps(snap18), out=[].append)
        assert cur.execute("SELECT status FROM league_office_runs WHERE id = %s", (rid_ok,)).fetchone()[0] == "WRITTEN"
        ok_total, ok_awarded, ok_distinct = cur.execute(
            """SELECT count(*), COALESCE(sum(awarded::int), 0), count(DISTINCT (player_id, team_id))
               FROM waiver_claims WHERE season = 2028 AND week = 18"""
        ).fetchone()
        assert ok_total == fail_total == ok_distinct
        assert ok_awarded == fail_awarded

        # 3) Replay after WRITTEN skips waivers and keeps counts identical
        snap18_after = lo.Deps.read_snapshot(None, str(save_copy))
        snap18_after["season"].update({"stage": "NFLSeason", "week_type": "RegularSeason", "week_index": 17})
        rid_rep = lo.run(cur, snap18_after, str(save_copy), "REGULAR_WEEK", seed="audit-w18-replay",
                         deps=make_deps(snap18_after), out=[].append)
        assert cur.execute("SELECT status FROM league_office_runs WHERE id = %s", (rid_rep,)).fetchone()[0] == "WRITTEN"
        rep_total, rep_awarded = cur.execute(
            "SELECT count(*), COALESCE(sum(awarded::int), 0) FROM waiver_claims WHERE season = 2028 AND week = 18"
        ).fetchone()
        assert (rep_total, rep_awarded) == (ok_total, ok_awarded)
    finally:
        conn.rollback()
        cur.execute("DELETE FROM waiver_claims WHERE season = 2028 AND week = 18")
        cur.execute("DELETE FROM contract_offers WHERE season = 2028 AND seed IN ('audit-w17', 'audit-w18', 'audit-w18-replay')")
        cur.execute("DELETE FROM player_contract_years WHERE contract_id IN (SELECT id FROM player_contracts WHERE id > %s)", (orig_max_pc,))
        cur.execute("DELETE FROM player_contracts WHERE id > %s", (orig_max_pc,))
        cur.execute("DELETE FROM player_seasons WHERE id > %s", (orig_max_ps,))
        for ps_id, tid, rw in orig_ps:
            cur.execute("UPDATE player_seasons SET team_id = %s, released_week = %s WHERE id = %s", (tid, rw, ps_id))
        for pc_id, pc_st in orig_pc:
            cur.execute("UPDATE player_contracts SET status = %s WHERE id = %s AND status IS DISTINCT FROM %s", (pc_st, pc_id, pc_st))
        cur.execute("DELETE FROM league_office_runs WHERE id > %s", (orig_max_run,))
        conn.commit()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_low2_week8_vested_release_exempt_from_week9_waivers():
    """LOW-2 on real madden_tune_p5loopd: vested veterans released in week 8 (released_week = 8) are exempt
    when week 9 processes waivers, while non-vested week-8 releases still enter waivers."""
    import psycopg

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = conn.cursor()
        vets = [r[0] for r in cur.execute(
            """SELECT ps.player_id FROM player_seasons ps
               JOIN player_contracts c ON c.player_id = ps.player_id AND c.season = ps.season AND c.status = 'ACTIVE'
               WHERE ps.season = 2028 AND ps.released_week IS NULL AND ps.team_id IS NOT NULL
                 AND ps.years_of_experience >= 4 AND ps.overall_rating BETWEEN 72 AND 82
               ORDER BY ps.player_id LIMIT 10"""
        ).fetchall()]
        nonv = [r[0] for r in cur.execute(
            """SELECT ps.player_id FROM player_seasons ps
               JOIN player_contracts c ON c.player_id = ps.player_id AND c.season = ps.season AND c.status = 'ACTIVE'
               WHERE ps.season = 2028 AND ps.released_week IS NULL AND ps.team_id IS NOT NULL
                 AND ps.years_of_experience <= 2 AND ps.overall_rating BETWEEN 72 AND 82
               ORDER BY ps.player_id LIMIT 10"""
        ).fetchall()]
        assert vets and nonv
        all_rel = vets + nonv
        cur.execute("UPDATE player_seasons SET released_week = 8 WHERE season = 2028 AND player_id = ANY(%s)", (all_rel,))
        cur.execute("UPDATE player_contracts SET status = 'RELEASED' WHERE season = 2028 AND player_id = ANY(%s) AND status = 'ACTIVE'", (all_rel,))
        te.waivers(cur, 2028, 9, all_rel, "low2-probe")
        vet_claims = cur.execute(
            "SELECT count(*) FROM waiver_claims WHERE season = 2028 AND week = 9 AND player_id = ANY(%s)", (vets,)
        ).fetchone()[0]
        nonv_claims = cur.execute(
            "SELECT count(*) FROM waiver_claims WHERE season = 2028 AND week = 9 AND player_id = ANY(%s)", (nonv,)
        ).fetchone()[0]
        assert vet_claims == 0
        assert nonv_claims > 0
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_preseason_cutdown_week1_waivers_before_ps_chain(tmp_path):
    """MED-A (JR 1a/1b/1c) real-PG chain on a patched-season CAREER-TUNE-P5LOOPD copy:
    PRESEASON (no auto-trim; 1 non-vested + 1 vested pending release) ->
    CUTDOWN (PS_DEMOTE before cutdown; 0 non-vested PRESEASON/CUTDOWN cuts PS-signed before waivers; <=65 / <=12) ->
    REGULAR_WEEK w1 (waivers collect PRESEASON + CUTDOWN releases; vested get 0 claims; non-vested get waiver period
    before any PS signing; <=63 / <=12)."""
    import hashlib
    import shutil
    from pathlib import Path
    import psycopg
    from pipeline import load_save

    p5loopd_src = Path(os.environ.get(
        "LEAGUE_OFFICE_P5LOOPD_SAVE",
        "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-P5LOOPD",
    ))
    if not p5loopd_src.exists():
        pytest.skip(f"real save not present at {p5loopd_src}")
    sha_before = hashlib.sha256(p5loopd_src.read_bytes()).hexdigest()
    save_copy = tmp_path / "CAREER-TUNE-P5LOOPD-CHAIN"
    shutil.copy2(p5loopd_src, save_copy)

    class _NoCommitConn:
        def __init__(self, real):
            self._real = real

        def commit(self):
            pass

        def rollback(self):
            pass
        def close(self):
            pass

        def __getattr__(self, name):
            return getattr(self._real, name)

    class _NoCommitCur:
        def __init__(self, real, conn_proxy):
            self._real = real
            self.connection = conn_proxy

        def __getattr__(self, name):
            return getattr(self._real, name)

        def __iter__(self):
            return iter(self._real)

    def _patch_snap(snap, stage, week_type, week_index):
        snap["season"].update({
            "calendar_year": 2029,
            "stage": stage,
            "week_type": week_type,
            "week_index": week_index,
            "offseason_stage": None,
        })
        for pl in snap.get("players") or []:
            inj = pl.get("injury") or {}
            inj["injured_reserve"] = False
            pl["injury"] = inj
            pl["years_pro"] = int(pl.get("years_pro") or 0) + 1
        return snap

    class RealChainDeps(RealFaDeps):
        practice_squad = lo.Deps.practice_squad
        waivers = lo.Deps.waivers
        cutdown = lo.Deps.cutdown
        pgid_map = lo.Deps.pgid_map
        team_ids = lo.Deps.team_ids
        league_caps = lo.Deps.league_caps
        league_state = lo.Deps.league_state
        previous_injuries = lo.Deps.previous_injuries
        released_last_run = lo.Deps.released_last_run
        staff_depth_chart = lo.Deps.staff_depth_chart
        team_schemes = lo.Deps.team_schemes
        jr_charts = lo.Deps.jr_charts
        ps_without_contract = lo.Deps.ps_without_contract
        read_snapshot = lo.Deps.read_snapshot
        write_save = lo.Deps.write_save

        def __init__(self, snap, pending=()):
            super().__init__(snap)
            self.state = lo.Deps.league_state(None, str(save_copy))
            self.prep_doc = {"players": [], "records": []}
            self._pending = list(pending)

        def pending_moves(self, cur):
            return list(self._pending)

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = _NoCommitCur(conn.cursor(), _NoCommitConn(conn))
        snap0 = _patch_snap(lo.Deps.read_snapshot(None, str(save_copy)), "PreSeason", "PreSeason", 0)
        load_save.load_snapshot(cur, snap0)

        # Pick 1 non-vested (years_pro <= 2, overall >= 72) and 1 vested (years_pro >= 5, overall >= 72)
        # active non-QB/K/P/LS player to release via pending move at PRESEASON.
        pgid_to_pid = {g: p for p, g in lo.Deps.pgid_map(None, cur).items()}
        t_ids = lo.Deps.team_ids(None, cur, snap0)
        pre_nonv = next(
            pl for pl in snap0["players"]
            if pl.get("status") == "Signed" and 0 <= (pl.get("team_index") or 99) < 32
            and pl.get("position") not in ("QB", "K", "P", "LS")
            and 1 <= (pl.get("years_pro") or 0) <= 2 and (pl.get("overall") or 0) >= 72
            and pl["pgid"] in pgid_to_pid
        )
        pre_vet = next(
            pl for pl in snap0["players"]
            if pl.get("status") == "Signed" and 0 <= (pl.get("team_index") or 99) < 32
            and pl.get("position") not in ("QB", "K", "P", "LS")
            and (pl.get("years_pro") or 0) >= 5 and (pl.get("overall") or 0) >= 72
            and pl["pgid"] in pgid_to_pid and pl["pgid"] != pre_nonv["pgid"]
        )
        pending_pre = [
            {"id": 9001, "team_id": t_ids[pre_nonv["team_index"]], "kind": "RELEASE",
             "payload": {"player_id": pgid_to_pid[pre_nonv["pgid"]]}},
            {"id": 9002, "team_id": t_ids[pre_vet["team_index"]], "kind": "RELEASE",
             "payload": {"player_id": pgid_to_pid[pre_vet["pgid"]]}},
        ]

        # 1) PRESEASON: no roster trimming (only our 2 pending releases)
        rid_pre = lo.run(cur, snap0, str(save_copy), "PRESEASON", seed="chain-pre",
                         deps=RealChainDeps(snap0, pending_pre), out=[].append)
        st_pre, err_pre, edits_pre, sum_pre = cur.execute(
            "SELECT status, error, edits, summary FROM league_office_runs WHERE id = %s", (rid_pre,)
        ).fetchone()
        assert st_pre == "WRITTEN", (st_pre, err_pre)
        assert (sum_pre or {}).get("cutdown:RELEASE", 0) == 0
        assert set((edits_pre or {}).get("release") or []) == {pre_nonv["pgid"], pre_vet["pgid"]}

        # 2) CUTDOWN: PS_DEMOTE before cutdown; 0 non-vested PRESEASON/CUTDOWN cuts PS-signed before waivers;
        #    LOW-C: JR pending PS SIGN of unwaived non-vested PRESEASON cut is REFUSED with waiver note.
        snap_cut = _patch_snap(lo.Deps.read_snapshot(None, str(save_copy)), "PreSeason", "PreSeason", 3)
        load_save.load_snapshot(cur, snap_cut)
        pend_cut_id = cur.execute(
            """INSERT INTO franchise_pending_moves (team_id, kind, payload, status)
               VALUES (%s, 'SIGN', %s::jsonb, 'PENDING') RETURNING id""",
            (t_ids[pre_nonv["team_index"]],
             json.dumps({"player_id": pgid_to_pid[pre_nonv["pgid"]], "list": "PracticeSquad"})),
        ).fetchone()[0]
        rid_cut = lo.run(cur, snap_cut, str(save_copy), "CUTDOWN", seed="chain-cut",
                         deps=RealChainDeps(snap_cut, lo.Deps.pending_moves(None, cur)), out=[].append)
        st_cut, err_cut, edits_cut, sum_cut = cur.execute(
            "SELECT status, error, edits, summary FROM league_office_runs WHERE id = %s", (rid_cut,)
        ).fetchone()
        assert st_cut == "WRITTEN", (st_cut, err_cut)
        assert (sum_cut or {}).get("practice_squad:waiver_demotion", 0) > 0
        pend_st, pend_reason = cur.execute(
            "SELECT status, reason FROM franchise_pending_moves WHERE id = %s", (pend_cut_id,)
        ).fetchone()
        assert pend_st == "REFUSED"
        assert "on waivers until week 1" in (pend_reason or "")

        cut_releases = list((edits_cut or {}).get("release") or [])
        assert cut_releases
        by_pgid_cut = {pl["pgid"]: pl for pl in snap_cut["players"]}
        nonv_pgids = {pre_nonv["pgid"]} | {
            g for g in cut_releases if (by_pgid_cut[g].get("years_pro") or 0) < te.PS_VESTED_ACCRUED
        }
        vet_pgids = {pre_vet["pgid"]} | {
            g for g in cut_releases if (by_pgid_cut[g].get("years_pro") or 0) >= te.PS_VESTED_ACCRUED
        }
        assert nonv_pgids and vet_pgids
        cut_ps_signed = {s["pgid"] for s in ((edits_cut or {}).get("sign") or []) if s.get("list") == "PracticeSquad"}
        assert not (cut_ps_signed & nonv_pgids)

        snap_after_cut = _patch_snap(lo.Deps.read_snapshot(None, str(save_copy)), "PreSeason", "PreSeason", 3)
        for ti in range(32):
            act_n = sum(1 for pl in snap_after_cut["players"] if pl.get("team_index") == ti and pl.get("status") == "Signed")
            ps_n = sum(1 for pl in snap_after_cut["players"] if pl.get("team_index") == ti and pl.get("status") == "PracticeSquad")
            assert act_n <= te.ROSTER_LIMIT, (ti, act_n)
            assert ps_n <= te.PRACTICE_SQUAD_LIMIT, (ti, ps_n)

        # 3) REGULAR_WEEK w1: waivers collect PRESEASON + CUTDOWN releases; vested get 0 claims; non-vested get
        #    waiver period before any PS signing; MAX_ACTIVE=63 and PS<=12 hold.
        snap_w1 = _patch_snap(lo.Deps.read_snapshot(None, str(save_copy)), "NFLSeason", "RegularSeason", 0)
        load_save.load_snapshot(cur, snap_w1)
        rid_w1 = lo.run(cur, snap_w1, str(save_copy), "REGULAR_WEEK", seed="chain-w1",
                        deps=RealChainDeps(snap_w1), out=[].append)
        st_w1, err_w1, edits_w1, sum_w1 = cur.execute(
            "SELECT status, error, edits, summary FROM league_office_runs WHERE id = %s", (rid_w1,)
        ).fetchone()
        assert st_w1 == "WRITTEN", (st_w1, err_w1)
        assert (sum_w1 or {}).get("waiver_run") is True
        assert (sum_w1 or {}).get("waivers:WAIVER_CLAIM", 0) > 0

        nonv_pids = [pgid_to_pid[g] for g in nonv_pgids if g in pgid_to_pid]
        vet_pids = [pgid_to_pid[g] for g in vet_pgids if g in pgid_to_pid]
        vet_claims = cur.execute(
            "SELECT count(*) FROM waiver_claims WHERE season = 2029 AND week = 1 AND player_id = ANY(%s)",
            (vet_pids,),
        ).fetchone()[0]
        nonv_claims = cur.execute(
            "SELECT count(*) FROM waiver_claims WHERE season = 2029 AND week = 1 AND player_id = ANY(%s)",
            (nonv_pids,),
        ).fetchone()[0]
        pre_nonv_claims = cur.execute(
            "SELECT count(*) FROM waiver_claims WHERE season = 2029 AND week = 1 AND player_id = %s",
            (pgid_to_pid[pre_nonv["pgid"]],),
        ).fetchone()[0]
        assert vet_claims == 0
        assert nonv_claims > 0
        assert pre_nonv_claims > 0  # PRESEASON non-vested release was evaluated in week-1 waivers

        # Week-1's own new cuts must not be PS-signed in week 1 (they haven't cleared week-2 waivers yet)
        w1_new_cuts = set((edits_w1 or {}).get("release") or [])
        w1_ps_signed = {s["pgid"] for s in ((edits_w1 or {}).get("sign") or []) if s.get("list") == "PracticeSquad"}
        assert not (w1_ps_signed & w1_new_cuts)

        snap_after_w1 = lo.Deps.read_snapshot(None, str(save_copy))
        for ti in range(32):
            act_n = sum(1 for pl in snap_after_w1["players"]
                        if pl.get("team_index") == ti and pl.get("status") == "Signed"
                        and not (pl.get("injury") or {}).get("injured_reserve"))
            ps_n = sum(1 for pl in snap_after_w1["players"]
                       if pl.get("team_index") == ti and pl.get("status") == "PracticeSquad")
            assert act_n <= te.MAX_ACTIVE, (ti, act_n)
            assert ps_n <= te.PRACTICE_SQUAD_LIMIT, (ti, ps_n)
    finally:
        conn.rollback()
        conn.close()
    assert hashlib.sha256(p5loopd_src.read_bytes()).hexdigest() == sha_before


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_low_d_released_last_run_scoped_to_current_cycle():
    """LOW-D on real madden_tune_p5loopd as-is (newest WRITTEN = 2027 CUTDOWN, all 2028 runs FAILED):
    a 2028 week-17 run's released_last_run collects [] rather than stale 2027 cuts, while a 2028 week-1 run
    (immediately after 2027 CUTDOWN) still collects them."""
    import psycopg

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = conn.cursor()
        assert lo.Deps().released_last_run(cur, season=2028, stage="REGULAR_WEEK", week=17) == []
        assert len(lo.Deps().released_last_run(cur, season=2028, stage="REGULAR_WEEK", week=1)) > 0
    finally:
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_nit_t1_regular_week_17_ignores_stale_2027_cuts(tmp_path):
    """NIT-T1 (M-3456): running lo.run REGULAR_WEEK 17 on p5loopd as-is (newest WRITTEN = 2027 CUTDOWN)
    must pass cycle args so 2027 cuts are not fed into 2028 week-17 waivers."""
    import shutil
    from pathlib import Path
    import psycopg

    p5loopd_src = Path(os.environ.get(
        "LEAGUE_OFFICE_P5LOOPD_SAVE",
        "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-P5LOOPD",
    ))
    if not p5loopd_src.exists():
        pytest.skip(f"real save not present at {p5loopd_src}")
    save_copy = tmp_path / "CAREER-TUNE-P5LOOPD-NITT1"
    shutil.copy2(p5loopd_src, save_copy)

    class _NoCommitConn:
        def __init__(self, real):
            self._real = real
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def __getattr__(self, name):
            return getattr(self._real, name)

    class _NoCommitCur:
        def __init__(self, real, conn_proxy):
            self._real = real
            self.connection = conn_proxy
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def __getattr__(self, name):
            return getattr(self._real, name)
        def __iter__(self):
            return iter(self._real)

    class NitT1Deps(RealFaDeps):
        waivers = lo.Deps.waivers
        released_last_run = lo.Deps.released_last_run
        pgid_map = lo.Deps.pgid_map
        team_ids = lo.Deps.team_ids
        league_caps = lo.Deps.league_caps
        league_state = lo.Deps.league_state
        previous_injuries = lo.Deps.previous_injuries
        staff_depth_chart = lo.Deps.staff_depth_chart
        team_schemes = lo.Deps.team_schemes
        jr_charts = lo.Deps.jr_charts
        ps_without_contract = lo.Deps.ps_without_contract
        read_snapshot = lo.Deps.read_snapshot
        write_save = lo.Deps.write_save

        def __init__(self, snap):
            super().__init__(snap)
            self.state = lo.Deps.league_state(None, str(save_copy))
            self.waiver_calls = []
            self.released_calls = []

        def released_last_run(self, cur, season=None, stage=None, week=None):
            res = lo.Deps.released_last_run(self, cur, season=season, stage=stage, week=week)
            self.released_calls.append(((season, stage, week), list(res)))
            return res

        def waivers(self, cur, season, week, rel_pids, seed):
            self.waiver_calls.append(list(rel_pids))
            return lo.Deps.waivers(self, cur, season, week, rel_pids, seed)

        def prepare_progression(self, *a, **kw):
            return {"players": [], "records": []}, {"applied": 0}

        def madden_running(self):
            return False

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = _NoCommitCur(conn.cursor(), _NoCommitConn(conn))
        snap = lo.Deps.read_snapshot(None, str(save_copy))
        deps = NitT1Deps(snap)
        rid = lo.run(cur, snap, str(save_copy), "REGULAR_WEEK", seed="nit-t1-w17", deps=deps, out=[].append)
        assert deps.released_calls == [((2028, "REGULAR_WEEK", 17), [])], (
            f"expected cycle-scoped released_last_run call returning [], got {deps.released_calls}"
        )
        assert deps.waiver_calls == [], f"stale 2027 cuts leaked into waivers: {deps.waiver_calls}"
        assert lo.Deps.released_last_run(None, cur, season=2028, stage="REGULAR_WEEK", week=17) == []
        claims = cur.execute("SELECT count(*) FROM waiver_claims WHERE season = 2028 AND week = 17").fetchone()[0]
        assert claims == 0
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_low_g_udfa_uses_80_man_limit():
    """LOW-G (M-3456): UDFA market_needs uses roster_limit('UDFA') = 80, giving spots to teams under 80."""
    import psycopg

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = conn.cursor()
        league = te.fetch_league(cur, 2027, te.target_season(2027, stage="UDFA"))
        needs_80 = te.market_needs(league, limit=te.roster_limit("UDFA"))
        ctxs = te.contexts(league)
        expected_total = sum(
            max(0, 80 - ctx["roster_count"]) if ctx["cap_room"] >= te.ce.minimum_salary(0, ctx["cap"]) else 0
            for ctx in ctxs.values()
        )
        assert sum(n["roster_spots"] for n in needs_80.values()) == expected_total
        assert expected_total > 100

        seen_limit = []
        seen_needs = {}
        _team_index = {tid: i for i, tid in enumerate(sorted(league["teams"]))}
        class _UdfaPlan:
            season, target, stage, seed = 2027, te.target_season(2027, stage="UDFA"), "UDFA", "udfa-80"
            players = {999001: {"status": "FreeAgent", "years_pro": 0, "first_name": "Udfa",
                                "last_name": "Rookie", "position": "WR", "age": 22, "overall": 65}}
            team_index = _team_index
            snapshot = {"teams": [{"team_index": _team_index[tid],
                                   "roster": [p["id"] for p in league["players"].values()
                                              if p.get("team_id") == tid and p.get("status") == "Signed"]}
                                  for tid in sorted(league["teams"])]}
            counts = {"udfa_signings": 0}
            db = {"offers": []}
            def rosters(self):
                out = {idx: [] for idx in self.team_index.values()}
                for p in league["players"].values():
                    if p.get("status") == "Signed" and p.get("team_id") in self.team_index:
                        out[self.team_index[p["team_id"]]].append(p["id"])
                return out
            def step(self, name, fn, *a, **k):
                return fn(*a, **k)
            def pid(self, g):
                return 1
            def pgid(self, pid):
                return None
            def warn(self, msg):
                pass
        class _UdfaDeps:
            def market_needs(self, cur, season, target, limit=None):
                seen_limit.append(limit)
                return te.market_needs(league, limit=limit)
            def udfa_market(self, prospects, needs, seed):
                seen_needs.update(needs)
                return []
        lo.step_udfa(_UdfaPlan(), _UdfaDeps(), cur, "udfa-80")
        assert seen_limit == [80]
        assert sum(n["roster_spots"] for n in seen_needs.values()) == expected_total
    finally:
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_low_e_and_low_f_preseason_cutdown_week2_and_api(tmp_path):
    """LOW-E(a) + LOW-F (M-3456) on real CAREER-TUNE-P5LOOPD copy:
    1) PRESEASON JR release of a non-vested player -> CUTDOWN:
       - LOW-F: with league_state left at (2028, 17) by the loader, POST /moves/preview SIGN PracticeSquad
         returns legal=False ('on waivers until week 1') and POST /moves returns 409.
    2) REGULAR_WEEK w1 forced FAILED -> REGULAR_WEEK w2 WRITTEN:
       - LOW-E(a): w2 collects PRESEASON + CUTDOWN cuts and creates waiver_claims for the non-vested PRESEASON cut,
         with 0 non-vested cuts PS-signed before that."""
    import shutil
    from pathlib import Path
    import psycopg
    from fastapi.testclient import TestClient
    from pipeline import load_save
    from server import api, franchise_api as fa

    p5loopd_src = Path(os.environ.get(
        "LEAGUE_OFFICE_P5LOOPD_SAVE",
        "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves/CAREER-TUNE-P5LOOPD",
    ))
    if not p5loopd_src.exists():
        pytest.skip(f"real save not present at {p5loopd_src}")
    save_copy = tmp_path / "CAREER-TUNE-P5LOOPD-LOWEF"
    shutil.copy2(p5loopd_src, save_copy)

    def _patch_snap(snap, stage, week_type, week_index):
        snap["season"].update({
            "calendar_year": 2029, "stage": stage, "week_type": week_type,
            "week_index": week_index, "offseason_stage": None,
        })
        for pl in snap.get("players") or []:
            inj = pl.get("injury") or {}
            inj["injured_reserve"] = False
            pl["injury"] = inj
            pl["years_pro"] = int(pl.get("years_pro") or 0) + 1
        return snap

    class _NoCommitConn:
        def __init__(self, real):
            self._real = real
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def __getattr__(self, name):
            return getattr(self._real, name)

    class _NoCommitCur:
        def __init__(self, real, conn_proxy):
            self._real = real
            self.connection = conn_proxy
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def __getattr__(self, name):
            return getattr(self._real, name)
        def __iter__(self):
            return iter(self._real)

    class ChainDeps(RealFaDeps):
        accepted_offers = lo.Deps.accepted_offers
        practice_squad = lo.Deps.practice_squad
        waivers = lo.Deps.waivers
        cutdown = lo.Deps.cutdown
        pgid_map = lo.Deps.pgid_map
        team_ids = lo.Deps.team_ids
        league_caps = lo.Deps.league_caps
        league_state = lo.Deps.league_state
        previous_injuries = lo.Deps.previous_injuries
        released_last_run = lo.Deps.released_last_run
        staff_depth_chart = lo.Deps.staff_depth_chart
        team_schemes = lo.Deps.team_schemes
        jr_charts = lo.Deps.jr_charts
        ps_without_contract = lo.Deps.ps_without_contract
        read_snapshot = lo.Deps.read_snapshot
        write_save = lo.Deps.write_save

        def __init__(self, snap, pending=()):
            super().__init__(snap)
            self.state = lo.Deps.league_state(None, str(save_copy))
            self.prep_doc = {"players": [], "records": []}
            self._pending = list(pending)

        def pending_moves(self, cur):
            return list(self._pending)

        def madden_running(self):
            return False

        def prepare_progression(self, *a, **kw):
            return self.prep_doc, {"applied": 0}

    conn = psycopg.connect(scratch_dsn())
    try:
        real_cur = conn.cursor()
        cur = _NoCommitCur(real_cur, _NoCommitConn(conn))
        snap_pre = _patch_snap(lo.Deps.read_snapshot(None, str(save_copy)), "PreSeason", "PreSeason", 0)
        load_save.load_snapshot(cur, snap_pre)
        pgid_to_pid = {g: p for p, g in lo.Deps.pgid_map(None, cur).items()}
        idx_to_tid = lo.Deps.team_ids(None, cur, snap_pre)
        pre_nonv = next(
            pl for pl in snap_pre["players"]
            if pl.get("status") == "Signed" and 0 <= (pl.get("team_index") or -1) < 32
            and int(pl.get("years_pro") or 0) <= 1 and pl.get("pgid") in pgid_to_pid
            and pl.get("position") not in ("K", "P", "LS", "QB")
        )
        tid0 = idx_to_tid[pre_nonv["team_index"]]
        pre_pid = pgid_to_pid[pre_nonv["pgid"]]

        # 1) PRESEASON with JR non-vested release
        rid_pre = lo.run(cur, snap_pre, str(save_copy), "PRESEASON", seed="lowef-pre",
                         deps=ChainDeps(snap_pre, [{"id": 1, "team_id": tid0, "kind": "RELEASE",
                                                    "payload": {"player_id": pre_pid}}]), out=[].append)
        assert cur.execute("SELECT status FROM league_office_runs WHERE id = %s", (rid_pre,)).fetchone()[0] == "WRITTEN"

        # 2) CUTDOWN with an ACCEPTED JR offer for pre_pid (LOW-H: must be REFUSED, not signed)
        cur.execute("ALTER TABLE contract_offers ADD COLUMN IF NOT EXISTS reason TEXT")
        cur.execute("ALTER TABLE contract_offers DROP CONSTRAINT IF EXISTS contract_offers_status_check")
        cur.execute("""ALTER TABLE contract_offers ADD CONSTRAINT contract_offers_status_check
                       CHECK (status IN ('OPEN','ACCEPTED','REJECTED','COUNTERED','WITHDRAWN','EXPIRED','REFUSED'))""")
        cur.execute("""INSERT INTO contract_offers (season, stage, wave, kind, player_id, team_id, from_user,
                                                   years, total_value, bonus, guaranteed, status, seed, week)
                       VALUES (2028, 'CUTDOWN', NULL, 'FREE_AGENT', %s, %s, true, 1, 1200000, 0, 0, 'ACCEPTED',
                               'lowh-cut', 31)
                       RETURNING id""", (pre_pid, tid0))
        cut_offer_id = cur.fetchone()[0]
        snap_cut = _patch_snap(lo.Deps.read_snapshot(None, str(save_copy)), "PreSeason", "PreSeason", 3)
        load_save.load_snapshot(cur, snap_cut)
        rid_cut = lo.run(cur, snap_cut, str(save_copy), "CUTDOWN", seed="lowef-cut",
                         deps=ChainDeps(snap_cut), out=[].append)
        st_cut, sum_cut = cur.execute(
            "SELECT status, summary FROM league_office_runs WHERE id = %s", (rid_cut,)
        ).fetchone()
        assert st_cut == "WRITTEN"
        assert cut_offer_id not in ((sum_cut or {}).get("written_offer_ids") or [])
        off_st, off_reason = cur.execute(
            "SELECT status, reason FROM contract_offers WHERE id = %s", (cut_offer_id,)
        ).fetchone()
        assert off_st == "REFUSED" and "on waivers until week 1" in (off_reason or "")

        # LOW-F + LOW-H: league_state is still (2028, 17); API preview, POST /moves, and POST /offers must lock pre_pid
        abbr = cur.execute("SELECT abbreviation FROM teams WHERE id = %s", (tid0,)).fetchone()[0]
        orig_connect = fa._connect
        orig_req_user = fa.require_user_team
        try:
            fa._connect = lambda: _NoCommitConn(conn)
            fa.require_user_team = lambda team: None
            client = TestClient(api.app)
            pv = client.post(f"/api/franchise/{abbr}/moves/preview",
                             json={"kind": "SIGN", "payload": {"player_id": pre_pid, "list": "PracticeSquad"}})
            assert pv.status_code == 200, pv.text
            assert pv.json()["legal"] is False
            assert any("on waivers until week 1" in r for r in pv.json()["reasons"])
            mv = client.post(f"/api/franchise/{abbr}/moves",
                             json={"kind": "SIGN", "payload": {"player_id": pre_pid, "list": "PracticeSquad"}})
            assert mv.status_code == 409, mv.text
            of = client.post(f"/api/franchise/{abbr}/offers",
                             json={"player_id": pre_pid, "years": 1, "total_value": 1_200_000,
                                   "bonus": 0, "guaranteed": 0})
            assert of.status_code == 409, of.text
            assert "on waivers until week 1" in of.json()["detail"]
        finally:
            fa._connect = orig_connect
            fa.require_user_team = orig_req_user

        # 3) Week 1 forced FAILED
        snap_w1 = _patch_snap(lo.Deps.read_snapshot(None, str(save_copy)), "NFLSeason", "RegularSeason", 0)
        load_save.load_snapshot(cur, snap_w1)
        deps_w1 = ChainDeps(snap_w1)
        def _boom(*a, **kw):
            return False, "forced w1 failure"
        deps_w1.write_save = _boom
        rid_w1 = lo.run(cur, snap_w1, str(save_copy), "REGULAR_WEEK", seed="lowef-w1", deps=deps_w1, out=[].append)
        assert cur.execute("SELECT status FROM league_office_runs WHERE id = %s", (rid_w1,)).fetchone()[0] == "FAILED"

        # 4) Week 2 WRITTEN: LOW-E(a) collects PRESEASON + CUTDOWN cuts and waives pre_pid
        snap_w2 = _patch_snap(lo.Deps.read_snapshot(None, str(save_copy)), "NFLSeason", "RegularSeason", 1)
        load_save.load_snapshot(cur, snap_w2)
        rid_w2 = lo.run(cur, snap_w2, str(save_copy), "REGULAR_WEEK", seed="lowef-w2",
                         deps=ChainDeps(snap_w2), out=[].append)
        st_w2, err_w2, sum_w2 = cur.execute(
            "SELECT status, error, summary FROM league_office_runs WHERE id = %s", (rid_w2,)
        ).fetchone()
        assert st_w2 == "WRITTEN", (st_w2, err_w2)
        assert (sum_w2 or {}).get("waiver_run") is True
        w2_claims = cur.execute(
            "SELECT count(*) FROM waiver_claims WHERE season = 2029 AND week = 2 AND player_id = %s",
            (pre_pid,),
        ).fetchone()[0]
        assert w2_claims > 0
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_nit_t2_free_agency_countered_row_shape(tmp_path):
    """NIT-T2 (M-3456): real-PG FREE_AGENCY wave with a tight cap/offer produces a COUNTERED row with valid terms."""
    import psycopg

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = conn.cursor()
        league = te.fetch_league(cur, 2027, te.target_season(2027, stage="FREE_AGENCY"))
        fas = te.free_agents(league)
        top_fa = max(fas, key=lambda p: p.get("ovr") or 0)
        yrs = 2
        ask = te.asking_price(top_fa, league["fits"]["market"], top_fa.get("yoe"), te.league_cap(league))
        low_total = int(round(ask * 0.65)) * yrs
        offer = {
            "team_id": 1, "player_id": top_fa["id"], "years": yrs, "total_value": low_total,
            "bonus": int(round(low_total * 0.25)), "guaranteed": int(round(low_total * 0.40)),
            "projected_depth": 3, "stage": "FREE_AGENCY", "wave": 1,
        }
        decs = fa.run_wave([top_fa], [offer], 1, "nit-t2-counter")
        assert decs and decs[0]["status"] == "COUNTER"
        assert set(decs[0]["counter"]) == {"years", "total_value", "bonus", "guaranteed"}
    finally:
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_low_g2_and_in_season_low_h_api():
    """LOW-G2 + in-season LOW-H (M-3467) on real PG:
    1) With a WRITTEN FREE_AGENCY run, league_state at (2028, 17), and 70 active players on JR's team,
       POST /offers is NOT refused for roster size (uses 80).
    2) In-season POST /offers for an unwaived non-vested cut returns 409 ('on waivers until waivers clear')."""
    import psycopg
    from fastapi.testclient import TestClient
    from server import api, franchise_api as fa_api

    class _NoCommitConn:
        def __init__(self, real):
            self._real = real
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def __getattr__(self, name):
            return getattr(self._real, name)

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = conn.cursor()
        season, week = cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1").fetchone()
        tid, abbr = cur.execute("SELECT id, abbreviation FROM teams ORDER BY id LIMIT 1").fetchone()
        fa_pid = cur.execute("""SELECT ps.player_id FROM player_seasons ps
                                WHERE ps.season = %s AND ps.team_id IS NULL
                                ORDER BY ps.overall_rating DESC NULLS LAST LIMIT 1""", (season,)).fetchone()[0]
        nonv_pid, nonv_pgid = cur.execute("""SELECT ps.player_id, p.madden_pgid FROM player_seasons ps
                                             JOIN players p ON p.id = ps.player_id
                                             WHERE ps.season = %s AND ps.team_id IS NULL
                                               AND COALESCE(ps.years_of_experience, 0) <= 1 AND p.madden_pgid IS NOT NULL
                                             LIMIT 1""", (season,)).fetchone()
        # 1) LOW-G2: WRITTEN FREE_AGENCY run while league_state stays at (season, week), 70 active players
        cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, summary, edits)
                       VALUES (%s, 26, 'FREE_AGENCY', 'CAREER-TUNE-P5LOOPD', 'WRITTEN', '{}'::jsonb, '{}'::jsonb)""",
                    (season,))
        active_70 = [
            {"player_id": 900000 + i, "name": f"Active {i}", "position": "WR", "age": 24, "overall": 70,
             "yoe": 2, "archetype": "Deep Threat", "dev_trait": "Normal", "injury": None,
             "contract_row": {"id": 900000 + i, "player_id": 900000 + i, "team_id": tid, "season": season,
                              "length": 1, "years_remaining": 1, "total_value": 1_000_000, "bonus": 0,
                              "status": "ACTIVE", "contract_type": "MINIMUM", "guaranteed": 0,
                              "signed_season": season, "signed_week": None, "last_restructure_season": None,
                              "drafted_round": None, "years": {season: 1_000_000}}}
            for i in range(70)
        ]
        orig_connect = fa_api._connect
        orig_req = fa_api.require_user_team
        orig_roster = fa_api.roster_players
        try:
            fa_api._connect = lambda: _NoCommitConn(conn)
            fa_api.require_user_team = lambda team: None
            fa_api.roster_players = lambda c, t, s, w: active_70
            client = TestClient(api.app)
            ov = client.get(f"/api/franchise/{abbr}/overview")
            assert ov.status_code == 200 and ov.json()["roster_counts"]["limits"]["active"] == 80
            r_g2 = client.post(f"/api/franchise/{abbr}/offers",
                               json={"player_id": fa_pid, "years": 1, "total_value": 5_000_000,
                                     "bonus": 1_000_000, "guaranteed": 1_000_000})
            assert r_g2.status_code == 200, r_g2.text
        finally:
            fa_api._connect = orig_connect
            fa_api.require_user_team = orig_req
            fa_api.roster_players = orig_roster

        # 2) In-season LOW-H: WRITTEN REGULAR_WEEK run that released nonv_pgid
        cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, summary, edits)
                       VALUES (%s, %s, 'REGULAR_WEEK', 'CAREER-TUNE-P5LOOPD', 'WRITTEN', '{"waiver_run": true}'::jsonb,
                               %s::jsonb)""",
                    (season, week, json.dumps({"release": [nonv_pgid]})))
        try:
            fa_api._connect = lambda: _NoCommitConn(conn)
            fa_api.require_user_team = lambda team: None
            client = TestClient(api.app)
            r_h = client.post(f"/api/franchise/{abbr}/offers",
                              json={"player_id": nonv_pid, "years": 1, "total_value": 1_200_000,
                                    "bonus": 0, "guaranteed": 0})
            assert r_h.status_code == 409, r_h.text
            assert "on waivers until waivers clear" in r_h.json()["detail"]
        finally:
            fa_api._connect = orig_connect
            fa_api.require_user_team = orig_req
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_med1_low_g3_and_refused_offer_inbox_notice():
    """MED-1, LOW-G3, and JR REFUSED offer inbox notice on real Postgres (M-3477)."""
    import psycopg
    from fastapi.testclient import TestClient
    from server import api, franchise_api as fa_api

    class _NoCommitConn:
        def __init__(self, real):
            self._real = real
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def __getattr__(self, name):
            return getattr(self._real, name)

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = conn.cursor()
        season, week = cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1").fetchone()
        tid, abbr = cur.execute("SELECT id, abbreviation FROM teams ORDER BY id LIMIT 1").fetchone()
        ps_fa_pid = cur.execute("""SELECT ps.player_id FROM player_seasons ps
                                   WHERE ps.season = %s AND ps.team_id IS NULL
                                     AND COALESCE(ps.years_of_experience, 0) <= 2
                                   ORDER BY ps.overall_rating DESC NULLS LAST LIMIT 1""", (season,)).fetchone()[0]
        fa_pid = cur.execute("""SELECT ps.player_id FROM player_seasons ps
                                WHERE ps.season = %s AND ps.team_id IS NULL
                                ORDER BY ps.overall_rating DESC NULLS LAST LIMIT 1""", (season,)).fetchone()[0]
        active_70 = [
            {"player_id": 910000 + i, "name": f"Active {i}", "position": "WR", "age": 24, "overall": 70,
             "yoe": 2, "archetype": "Deep Threat", "dev_trait": "Normal", "injury": None,
             "contract_row": {"id": 910000 + i, "player_id": 910000 + i, "team_id": tid, "season": season,
                              "length": 1, "years_remaining": 1, "total_value": 1_000_000, "bonus": 0,
                              "status": "ACTIVE", "contract_type": "MINIMUM", "guaranteed": 0,
                              "signed_season": season, "signed_week": None, "last_restructure_season": None,
                              "drafted_round": None, "years": {season: 1_000_000}}}
            for i in range(70)
        ]

        orig_connect = fa_api._connect
        orig_req = fa_api.require_user_team
        orig_roster = fa_api.roster_players
        try:
            fa_api._connect = lambda: _NoCommitConn(conn)
            fa_api.require_user_team = lambda team: None
            fa_api.roster_players = lambda c, t, s, w: active_70
            client = TestClient(api.app)

            # 1) MED-1: at FREE_AGENCY (no season+1 player_seasons rows), PS SIGN preview returns 200 and POST queues
            cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, summary, edits)
                           VALUES (%s, 26, 'FREE_AGENCY', 'CAREER-TUNE-P5LOOPD', 'WRITTEN', '{}'::jsonb, '{}'::jsonb)""",
                        (season,))
            pv = client.post(f"/api/franchise/{abbr}/moves/preview",
                             json={"kind": "SIGN", "payload": {"player_id": ps_fa_pid, "list": "PracticeSquad"}})
            assert pv.status_code == 200, pv.text
            assert "legal" in pv.json()
            mv = client.post(f"/api/franchise/{abbr}/moves",
                             json={"kind": "SIGN", "payload": {"player_id": ps_fa_pid, "list": "PracticeSquad"}})
            assert mv.status_code == 200, mv.text

            # 2) LOW-G3: COMBINE and PRO_DAY each give 80 for limits.active and /offers
            for st, wk in (("COMBINE", 27), ("PRO_DAY", 28)):
                cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, summary, edits)
                               VALUES (%s, %s, %s, 'CAREER-TUNE-P5LOOPD', 'WRITTEN', '{}'::jsonb, '{}'::jsonb)""",
                            (season, wk, st))
                ov = client.get(f"/api/franchise/{abbr}/overview")
                assert ov.status_code == 200 and ov.json()["roster_counts"]["limits"]["active"] == 80, (st, ov.text)
                off = client.post(f"/api/franchise/{abbr}/offers",
                                  json={"player_id": fa_pid, "years": 1, "total_value": 5_000_000,
                                        "bonus": 1_000_000, "guaranteed": 1_000_000})
                assert off.status_code == 200, (st, off.text)

            # 3) MED-1 at CUTDOWN: uses season+1 rows when they exist (team_id=tid in season+1 overrides season's NULL)
            cur.execute("""INSERT INTO player_seasons (player_id, season, team_id, overall_rating, years_of_experience)
                           VALUES (%s, %s, NULL, 72, 1)
                           ON CONFLICT (player_id, season) DO NOTHING""", (ps_fa_pid, season + 1))
            cut_pid = cur.execute("""
                SELECT ps.player_id FROM player_seasons ps
                WHERE ps.season = %s AND ps.team_id IS NULL AND ps.player_id <> %s
                  AND COALESCE(ps.years_of_experience, 0) <= 2
                LIMIT 1
            """, (season, ps_fa_pid)).fetchone()[0]
            cur.execute("""INSERT INTO player_seasons (player_id, season, team_id, overall_rating, years_of_experience)
                           VALUES (%s, %s, %s, 70, 1)
                           ON CONFLICT (player_id, season) DO NOTHING""", (cut_pid, season + 1, tid))
            cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, summary, edits)
                           VALUES (%s, 31, 'CUTDOWN', 'CAREER-TUNE-P5LOOPD', 'WRITTEN', '{}'::jsonb, '{}'::jsonb)""",
                        (season,))
            pv_cut = client.post(f"/api/franchise/{abbr}/moves/preview",
                                 json={"kind": "SIGN", "payload": {"player_id": ps_fa_pid, "list": "PracticeSquad"}})
            assert pv_cut.status_code == 200, pv_cut.text
            pv_s1 = client.post(f"/api/franchise/{abbr}/moves/preview",
                                json={"kind": "SIGN", "payload": {"player_id": cut_pid, "list": "PracticeSquad"}})
            assert pv_s1.status_code == 200 and pv_s1.json()["legal"] is False, pv_s1.text
            assert "free agent" in " ".join(pv_s1.json()["reasons"]).lower()
        finally:
            fa_api._connect = orig_connect
            fa_api.require_user_team = orig_req
            fa_api.roster_players = orig_roster

        # 4) JR REFUSED offer inbox notice via record_written + inbox_api (LOW-1)
        oid = cur.execute("""INSERT INTO contract_offers
                             (season, stage, wave, kind, player_id, team_id, from_user, years,
                              total_value, bonus, guaranteed, utility, status, seed, week)
                             VALUES (%s, 'REGULAR_WEEK', 1, 'FREE_AGENT', %s, %s, true, 1,
                                     1200000, 0, 0, 1.0, 'ACCEPTED', 'test-seed', %s)
                             RETURNING id""", (season, ps_fa_pid, tid, week)).fetchone()[0]
        rid = cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, summary, edits)
                             VALUES (%s, %s, 'REGULAR_WEEK', 'CAREER-TUNE-P5LOOPD', 'WRITTEN', '{}'::jsonb, '{}'::jsonb)
                             RETURNING id""", (season, week)).fetchone()[0]
        plan = {
            "season": season, "calendar_year": season, "week": week, "stage": "REGULAR_WEEK",
            "edits": {}, "pid_by_pgid": {}, "team_ids": {},
            "db": {
                "pending": [], "charts": [], "injuries": [], "retirements": [],
                "engine_trades": [], "written_offer_ids": [], "resolved_offer_players": [],
                "offers": [{"id": oid, "user": True, "status": "REFUSED",
                            "reason": "Test Player is on waivers until waivers clear",
                            "team_id": tid, "player_id": ps_fa_pid, "player_name": "Test Player"}],
            },
        }
        lo.record_written(cur, plan, rid)
        lo.record_written(cur, plan, rid)
        threads = cur.execute("""SELECT id, status, unread, subject FROM inbox_threads
                                 WHERE team_id = %s AND kind = 'LEAGUE_OFFICE' AND source_ref = %s""",
                              (tid, f"offer_refused:{oid}")).fetchall()
        assert len(threads) == 1
        t_id, t_status, t_unread, t_subject = threads[0]
        assert t_status == "WAITING_JR" and t_unread is True and "Test Player" in t_subject
        msgs = cur.execute("SELECT body FROM inbox_messages WHERE thread_id = %s", (t_id,)).fetchall()
        assert len(msgs) == 1 and "waivers clear" in msgs[0][0]

        from engines.inbox import actors as inbox_actors
        from server import inbox_api
        orig_inb_connect = inbox_api._connect
        orig_inb_users = inbox_actors.user_teams
        try:
            inbox_api._connect = lambda: _NoCommitConn(conn)
            inbox_actors.user_teams = lambda: [abbr]
            client = TestClient(api.app)

            # Without a controlled persona, the inbox stays empty
            cur.execute("UPDATE controlled_personas SET active = FALSE WHERE team_id = %s", (tid,))
            empty_res = client.get(f"/api/franchise/{abbr}/inbox?status=OPEN")
            assert empty_res.status_code == 200 and empty_res.json()["threads"] == []

            # With a controlled GM, status=OPEN lists the LEAGUE_OFFICE notice
            gm_row = inbox_actors.current_gm(cur, tid)
            assert gm_row is not None
            inbox_actors.take_control(cur, abbr, "GM", str(gm_row["id"]))
            open_res = client.get(f"/api/franchise/{abbr}/inbox?status=OPEN")
            assert open_res.status_code == 200, open_res.text
            found = [t for t in open_res.json()["threads"] if t["id"] == t_id]
            assert len(found) == 1 and found[0]["kind"] == "LEAGUE_OFFICE"

            # Unknown option -> 400 (never 500); ACKNOWLEDGE -> 200 and closes; second reply -> 409
            bad_rep = client.post(f"/api/franchise/{abbr}/inbox/{t_id}/reply", json={"option_id": "BAD"})
            assert bad_rep.status_code == 400
            ack_rep = client.post(f"/api/franchise/{abbr}/inbox/{t_id}/reply", json={"option_id": "ACKNOWLEDGE"})
            assert ack_rep.status_code == 200 and ack_rep.json()["thread"]["status"] == "CLOSED"
            closed_rep = client.post(f"/api/franchise/{abbr}/inbox/{t_id}/reply", json={"option_id": "ACKNOWLEDGE"})
            assert closed_rep.status_code == 409
        finally:
            inbox_api._connect = orig_inb_connect
            inbox_actors.user_teams = orig_inb_users
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_refused_offer_notice_fallback_name_and_savepoint_isolation(monkeypatch, caplog):
    """LOW-2 / NIT-4 / NIT-6 on real Postgres: missing offer name/ids falls back to COALESCE(full_name, player_name),
    and a DB error inside the notice savepoint rolls back only the savepoint so later SQL and the offer UPDATE survive."""
    import psycopg
    from engines.inbox import store as inbox_store

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = conn.cursor()
        season, week = cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1").fetchone()
        tid = cur.execute("SELECT id FROM teams ORDER BY id LIMIT 1").fetchone()[0]
        pid, db_name = cur.execute("""
            SELECT p.id, COALESCE(p.full_name, p.player_name) FROM players p
            JOIN player_seasons ps ON ps.player_id = p.id AND ps.season = %s
            WHERE p.player_name IS NOT NULL AND p.player_name <> ''
            LIMIT 1
        """, (season,)).fetchone()
        oid1 = cur.execute("""INSERT INTO contract_offers
                              (season, stage, wave, kind, player_id, team_id, from_user, years,
                               total_value, bonus, guaranteed, utility, status, seed, week)
                              VALUES (%s, 'REGULAR_WEEK', 1, 'FREE_AGENT', %s, %s, true, 1,
                                      1200000, 0, 0, 1.0, 'ACCEPTED', 'test-seed-l2', %s)
                              RETURNING id""", (season, pid, tid, week)).fetchone()[0]
        rid1 = cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, summary, edits)
                              VALUES (%s, %s, 'REGULAR_WEEK', 'CAREER-TUNE-P5LOOPD', 'WRITTEN', '{}'::jsonb, '{}'::jsonb)
                              RETURNING id""", (season, week)).fetchone()[0]
        plan1 = {
            "season": season, "calendar_year": season, "week": week, "stage": "REGULAR_WEEK",
            "edits": {}, "pid_by_pgid": {}, "team_ids": {},
            "db": {
                "pending": [], "charts": [], "injuries": [], "retirements": [],
                "engine_trades": [], "written_offer_ids": [], "resolved_offer_players": [],
                "offers": [{"id": oid1, "user": True, "status": "REFUSED",
                            "reason": "on waivers until waivers clear"}],
            },
        }
        lo.record_written(cur, plan1, rid1)
        row = cur.execute("""SELECT subject FROM inbox_threads
                             WHERE team_id = %s AND kind = 'LEAGUE_OFFICE' AND source_ref = %s""",
                          (tid, f"offer_refused:{oid1}")).fetchone()
        assert row is not None and db_name in row[0]

        # Now make store.create_thread trigger a real DB error (aborts transaction unless SAVEPOINT rolls back).
        oid2 = cur.execute("""INSERT INTO contract_offers
                              (season, stage, wave, kind, player_id, team_id, from_user, years,
                               total_value, bonus, guaranteed, utility, status, seed, week)
                              VALUES (%s, 'REGULAR_WEEK', 1, 'FREE_AGENT', %s, %s, true, 1,
                                      1200000, 0, 0, 1.0, 'ACCEPTED', 'test-seed-l2b', %s)
                              RETURNING id""", (season, pid, tid, week)).fetchone()[0]
        rid2 = cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, summary, edits)
                              VALUES (%s, %s, 'REGULAR_WEEK', 'CAREER-TUNE-P5LOOPD', 'PLANNED', '{}'::jsonb, '{}'::jsonb)
                              RETURNING id""", (season, week)).fetchone()[0]
        monkeypatch.setattr(inbox_store, "create_thread", lambda c, *a, **kw: c.execute("SELECT 1/0"))
        plan2 = {
            "season": season, "calendar_year": season, "week": week, "stage": "REGULAR_WEEK",
            "edits": {}, "pid_by_pgid": {}, "team_ids": {},
            "db": {
                "pending": [], "charts": [], "injuries": [], "retirements": [],
                "engine_trades": [], "written_offer_ids": [], "resolved_offer_players": [],
                "offers": [{"id": oid2, "user": True, "status": "REFUSED",
                            "reason": "on waivers until waivers clear",
                            "team_id": tid, "player_id": pid, "player_name": db_name}],
            },
        }
        lo.record_written(cur, plan2, rid2)
        # Connection must still be usable (not InFailedSqlTransaction), offer UPDATE must survive, and run can finish WRITTEN.
        cur.execute("UPDATE league_office_runs SET status = 'WRITTEN' WHERE id = %s", (rid2,))
        run_status = cur.execute("SELECT status FROM league_office_runs WHERE id = %s", (rid2,)).fetchone()[0]
        offer_status = cur.execute("SELECT status FROM contract_offers WHERE id = %s", (oid2,)).fetchone()[0]
        assert run_status == "WRITTEN" and offer_status == "REFUSED"
        assert any("refused offer notice skipped" in r.message for r in caplog.records)
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* copy of madden_tune_p5loopd")
def test_p5loopd_refused_offer_notice_one_week_expiry():
    """LOW-3 / LOW-3b on real Postgres (M-3491, M-3497): a refused-offer notice stays in the Open list
    for one week only in real stop order (PRESEASON -> CUTDOWN -> week 1 -> week 2), and expires after
    the next stop."""
    import psycopg
    from fastapi.testclient import TestClient
    from engines.inbox import actors as inbox_actors
    from server import api, inbox_api

    class _NoCommitConn:
        def __init__(self, real):
            self._real = real
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def __getattr__(self, name):
            return getattr(self._real, name)

    conn = psycopg.connect(scratch_dsn())
    try:
        cur = conn.cursor()
        season, _ = cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1").fetchone()
        tid, abbr = cur.execute("SELECT id, abbreviation FROM teams ORDER BY id LIMIT 1").fetchone()
        pid = cur.execute("""SELECT ps.player_id FROM player_seasons ps
                             WHERE ps.season = %s AND ps.team_id IS NULL
                             ORDER BY ps.overall_rating DESC NULLS LAST LIMIT 1""", (season,)).fetchone()[0]

        gm_row = inbox_actors.current_gm(cur, tid)
        assert gm_row is not None

        orig_inb_connect = inbox_api._connect
        orig_inb_users = inbox_actors.user_teams
        try:
            inbox_api._connect = lambda: _NoCommitConn(conn)
            inbox_actors.user_teams = lambda: [abbr]
            inbox_actors.take_control(cur, abbr, "GM", str(gm_row["id"]))
            client = TestClient(api.app)

            def _emit(stage, wk, tag):
                oid = cur.execute("""INSERT INTO contract_offers
                                     (season, stage, wave, kind, player_id, team_id, from_user, years,
                                      total_value, bonus, guaranteed, utility, status, seed, week)
                                     VALUES (%s, %s, 1, 'FREE_AGENT', %s, %s, true, 1,
                                             1200000, 0, 0, 1.0, 'ACCEPTED', %s, %s)
                                     RETURNING id""", (season, stage, pid, tid, f"test-exp-{tag}", wk)).fetchone()[0]
                rid = cur.execute("""INSERT INTO league_office_runs (season, week, stage, save_name, status, summary, edits)
                                     VALUES (%s, %s, %s, 'CAREER-TUNE-P5LOOPD', 'WRITTEN', '{}'::jsonb, '{}'::jsonb)
                                     RETURNING id""", (season, wk, stage)).fetchone()[0]
                plan = {
                    "season": season, "calendar_year": season, "week": wk, "stage": stage,
                    "edits": {}, "pid_by_pgid": {}, "team_ids": {},
                    "db": {
                        "pending": [], "charts": [], "injuries": [], "retirements": [],
                        "engine_trades": [], "written_offer_ids": [], "resolved_offer_players": [],
                        "offers": [{"id": oid, "user": True, "status": "REFUSED",
                                    "reason": "on waivers until waivers clear",
                                    "team_id": tid, "player_id": pid, "player_name": "Expiry Test"}],
                    },
                }
                lo.record_written(cur, plan, rid)
                return cur.execute("""SELECT id, expires_season, expires_week FROM inbox_threads
                                      WHERE team_id = %s AND kind = 'LEAGUE_OFFICE' AND source_ref = %s""",
                                   (tid, f"offer_refused:{oid}")).fetchone()

            t_pre, es_pre, ew_pre = _emit("PRESEASON", 32, "pre")
            assert (es_pre, ew_pre) == (season, 32)
            t_cut, es_cut, ew_cut = _emit("CUTDOWN", 31, "cut")
            assert (es_cut, ew_cut) == (season + 1, 1)
            t_mid, es_mid, ew_mid = _emit("REGULAR_WEEK", 5, "mid")
            assert (es_mid, ew_mid) == (season, 6)

            def _open_ids(s, w):
                cur.execute("UPDATE league_state SET current_season = %s, current_week = %s WHERE id = 1", (s, w))
                res = client.get(f"/api/franchise/{abbr}/inbox?status=OPEN&limit=50")
                assert res.status_code == 200, res.text
                return {t["id"] for t in res.json()["threads"]}

            # Mid-season week 5 -> open at week 6, EXPIRED at week 7
            assert t_mid in _open_ids(season, 6)
            assert t_mid not in _open_ids(season, 7)
            assert cur.execute("SELECT status FROM inbox_threads WHERE id = %s", (t_mid,)).fetchone()[0] == "EXPIRED"

            # Real stop order: PRESEASON (season, 32) -> CUTDOWN (season, 31) -> week 1 (season+1, 1) -> week 2
            assert t_pre in _open_ids(season, 32)
            open_cut = _open_ids(season, 31)
            assert t_pre in open_cut and t_cut in open_cut
            open_w1 = _open_ids(season + 1, 1)
            assert t_cut in open_w1 and t_pre not in open_w1
            assert cur.execute("SELECT status FROM inbox_threads WHERE id = %s", (t_pre,)).fetchone()[0] == "EXPIRED"
            assert t_cut not in _open_ids(season + 1, 2)
            assert cur.execute("SELECT status FROM inbox_threads WHERE id = %s", (t_cut,)).fetchone()[0] == "EXPIRED"
        finally:
            inbox_api._connect = orig_inb_connect
            inbox_actors.user_teams = orig_inb_users
    finally:
        conn.rollback()
        conn.close()
