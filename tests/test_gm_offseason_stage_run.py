"""`pipeline.league_office.run` with the GM agents' offseason stage, on real Postgres (audit-c1 F1/F2, M-3306).

The wiring tests (`test_gm_offseason_stage_wiring.py`) are monkeypatched fakes: they prove the stage map and the
hook, never that a run whose GM stage approves a deal reaches WRITTEN. It did not. `step_engine_trades` passed the
office's stage **name** into `gm_trade_engine.stale_reason`, which compares it with an int, so every APPROVED
offseason deal raised `TypeError`; `Plan.step` made it a plan error, `run()` rolled back and marked the run FAILED,
losing that stop's re-signings, FA wave, UDFA and cut-down writes.

These tests drive the whole `run()` path — the plan, `record_written` bookkeeping, the PREPARED/WRITTEN receipts and
every commit — on a real database, with only the engine's search faked (it needs books, valuations and a model): the
fake stage writes the same APPROVED `auto_approved` proposal row the real engine stores, so `Deps.engine_trades`
reads it back through the real reader and the real `stale_reason`.

They need a `mu_scratch_*` database with the franchise schema (a clone of a real franchise database) and skip
without one. They carry no `integration` marker on purpose: that marker is gated on the shared `madden_test` clone
(tests/conftest.py `pytest_runtest_setup`), and these rows must never be written to it — the database is named by
its own variable, and only a `mu_scratch_*` name is accepted:

    LEAGUE_OFFICE_GM_STAGE_TEST_DSN='host=localhost dbname=mu_scratch_x user=postgres password=postgres' \\
        pytest tests/test_gm_offseason_stage_run.py

Each test removes the rows it wrote and restores `league_state.current_week`; the first one executes its deal in
Mu's books through the real `record_written` (one player moves, as in a real write), which is why the database is a
scratch clone and not the `madden_test` one.
"""
import json
import os
import uuid

import pytest

from engines import gm_llm
from engines import gm_trade_engine as ge
from pipeline import league_office as lo

from tests.test_league_office import FakeDeps, player, snapshot

DSN_ENV = "LEAGUE_OFFICE_GM_STAGE_TEST_DSN"
WEEK = ge.OFFSEASON_WEEK         # 24: what an offseason scan leaves in league_state


def scratch_dsn():
    """The scratch DSN, or None. `mu_scratch_*` only: these tests write franchise rows."""
    dsn = os.environ.get(DSN_ENV)
    if not dsn or "dbname=" not in dsn:
        return None
    name = dsn.split("dbname=")[1].split()[0]
    return dsn if name.startswith("mu_scratch_") else None


class GmStageDeps(FakeDeps):
    """Every engine faked except the ones that must be real: the APPROVED-deal reader (the rows the stage wrote) and
    the database the run commits to (the driver's). `pgid_map` is set per test, so a real `players.id` maps to the
    pgid the save's snapshot knows."""

    engine_trades = lo.Deps.engine_trades              # the real reader, as in a real run

    def sync_team_caps(self, cur, season, cap_dollars):
        self.calls.append(("sync_team_caps", season, cap_dollars))     # a real write, nothing to do with the hook

    def retirement_window_inputs(self, cur, season):
        return None                                    # no retirement decision this write

    def progression_acknowledge(self, cur, prepared, output_snapshot, output_fingerprint):
        self.acks.append({"prepared": dict(prepared), "output_fingerprint": output_fingerprint})
        return [{"event_id": e} for e in prepared["event_ids"]]


def _fixture(monkeypatch, tmp_path):
    """(conn, cur, deps, snap, save, calls, made, deal_hash, season, week) on a franchise-schema scratch
    database, or a skip. `made` is the labels `gm_llm.make_llm` was asked for (a dry run asks for none)."""
    dsn = scratch_dsn()
    if not dsn:
        pytest.skip(f"set {DSN_ENV} to a mu_scratch_* database with the franchise schema")
    import psycopg
    try:
        conn = psycopg.connect(dsn)
    except psycopg.OperationalError as e:               # Postgres down, or the DSN is wrong
        pytest.skip(f"no PostgreSQL at {DSN_ENV}: {e}")
    cur = conn.cursor()
    have = cur.execute("SELECT to_regclass('league_state') IS NOT NULL, "
                       "to_regclass('gm_trade_proposals') IS NOT NULL, "
                       "to_regclass('gm_trade_assets') IS NOT NULL, "
                       "to_regclass('gm_offseason_state') IS NOT NULL, "
                       "to_regclass('league_office_runs') IS NOT NULL").fetchone()
    if not all(have):
        conn.close()
        pytest.skip("the scratch database lacks the franchise or GM schema")
    row = cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1").fetchone()
    teams = [r[0] for r in cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2").fetchall()]
    who = cur.execute("SELECT p.id, p.madden_pgid FROM players p WHERE p.madden_pgid IS NOT NULL "
                      "ORDER BY p.id LIMIT 1").fetchone()
    if row is None or len(teams) < 2 or who is None:
        conn.close()
        pytest.skip("the scratch database has no league_state row, no two teams or no player with a madden_pgid")
    player_id, pgid = who
    season, week = row
    cur.execute("UPDATE league_state SET current_week = %s", (WEEK,))    # an offseason scan's week
    conn.commit()

    # the plan's season is the snapshot's calendar year; the hook's is league_state's, and the deals it stores carry
    # that one — so the two must be the same season for `Deps.engine_trades` to find them
    snap = snapshot(year=season, players=[player(pgid, 0)])
    deps = GmStageDeps(snap)
    save = tmp_path / "CAREER-TEST"
    save.write_bytes(b"INPUT SAVE")
    deal_hash = f"f1-{uuid.uuid4().hex}"
    calls = []

    def fake_run_week(cur, season, week, dry_run=False, llm=None, log=print, stage=None, **kw):
        """The one thing faked: the search. It stores what `gm_trade_engine.store` stores for an APPROVED CPU deal
        (with `expires_week = OFFSEASON_WEEK`) and records the stage the way the real `run_week` does."""
        gm_stage = stage or 1
        cur.execute("""INSERT INTO gm_trade_proposals (season, week, trade_window, trigger_kind, origin,
                           expires_week, team_a_id, team_b_id, legality, headline, rationale_a, rationale_b,
                           rationale_source, status, rumor_ok, flags, deal_hash, approved_at)
                       VALUES (%s, %s, 'OFFSEASON', 'NEED', 'ENGINE', %s, %s, %s, '{}', 'F1 deal', 'a', 'b',
                               'TEMPLATE', 'APPROVED', false, %s, %s, now()) RETURNING id""",
                    (season, week, week, teams[0], teams[1],
                     ["talks:1", "auto_approved", f"stage:{gm_stage}"], f"{deal_hash}-s{gm_stage}"))
        pid = cur.fetchone()[0]
        cur.execute("""INSERT INTO gm_trade_assets (proposal_id, from_team_id, to_team_id, asset_type, player_id)
                       VALUES (%s, %s, %s, 'PLAYER', %s)""", (pid, teams[0], teams[1], player_id))
        ge.write_stage(cur, season, gm_stage, 1)       # the real gm_offseason_state write (its `proposals` is a count)
        calls.append({"stage": gm_stage, "proposal": pid})
        return {"season": season, "week": week, "window": "OFFSEASON", "expired": [],
                "proposals": [{"id": pid}], "talks": {"agreed": [pid], "stalled": []},
                "budget": None, "triggers": {}, "rechecked": []}

    monkeypatch.setattr(ge, "run_week", fake_run_week)
    made = []
    monkeypatch.setattr(gm_llm, "make_llm", lambda label, **kw: made.append(label) or (label, "fake"))
    # the save's pgid for that database row, and its two team indexes for the two database teams
    deps.pgid_map = lambda cur: {player_id: pgid}
    deps.team_ids = lambda cur, snapshot: {0: teams[0], 1: teams[1]}
    return conn, cur, deps, snap, str(save), calls, made, deal_hash, season, week


def _cleanup(cur, run_ids, season, week):
    cur.execute("DELETE FROM gm_trade_proposals WHERE season = %s AND deal_hash LIKE %s", (season, "f1-%"))
    cur.execute("DELETE FROM gm_offseason_state WHERE season = %s", (season,))
    for rid in run_ids:
        cur.execute("DELETE FROM league_office_runs WHERE id = %s", (rid,))
    cur.execute("UPDATE league_state SET current_week = %s WHERE id = 1", (week,))


def _summary(cur, run_id):
    got = cur.execute("SELECT summary FROM league_office_runs WHERE id = %s", (run_id,)).fetchone()[0]
    return json.loads(got) if isinstance(got, str) else got


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* database")
def test_an_offseason_start_run_with_an_approved_deal_ends_written(monkeypatch, tmp_path):
    """F1: before the fix this run ended FAILED and its rows were rolled back."""
    conn, cur, deps, snap, save, calls, made, deal_hash, season, week = _fixture(monkeypatch, tmp_path)
    run_id = None
    try:
        out = []
        run_id = lo.run(cur, snap, save, "OFFSEASON_START", seed="f1", deps=deps, out=out.append)
        assert made == ["gm_rationale", "gm_talks"]              # a write builds the stage's two writers
        status, error = cur.execute("SELECT status, error FROM league_office_runs WHERE id = %s",
                                    (run_id,)).fetchone()
        assert status == "WRITTEN", (status, error)              # not FAILED: nothing rolled back
        assert [c["stage"] for c in calls] == [1]                # run() called the hook, which ran GM stage 1
        # the hook's rows survived the run's own commits, and the deal was planned by that same write
        assert cur.execute("SELECT stage FROM gm_offseason_state WHERE season = %s",
                           (season,)).fetchone()[0] == 1
        # the DB side of the deal ran too: `record_written` executed it in Mu's books
        assert cur.execute("SELECT status FROM gm_trade_proposals WHERE deal_hash = %s",
                           (f"{deal_hash}-s1",)).fetchone()[0] == "EXECUTED"
        summary = _summary(cur, run_id)
        assert summary["gm_stages"] == [1] and summary["engine_trades_written"] == 1
        assert json.loads(out[-1])["status"] == "WRITTEN"
        assert open(save, "rb").read() == b"WRITTEN COPY"        # the save was replaced
    finally:
        conn.rollback()
        _cleanup(cur, [run_id] if run_id else [], season, week)
        conn.commit()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* database")
def test_a_dry_run_plans_the_gm_stage_and_writes_no_row_of_it(monkeypatch, tmp_path):
    """F3.1: a dry run shows what a write would plan, and the office still commits no GM row."""
    conn, cur, deps, snap, save, calls, made, deal_hash, season, week = _fixture(monkeypatch, tmp_path)
    run_id = None
    try:
        run_id = lo.run(cur, snap, save, "OFFSEASON_START", dry_run=True, seed="f1", deps=deps, out=[].append)
        assert [c["stage"] for c in calls] == [1]                # the dry run planned the stage
        assert made == []                                        # ... and no model call was built for it
        assert cur.execute("SELECT status FROM league_office_runs WHERE id = %s",
                           (run_id,)).fetchone()[0] == "DRY_RUN"
        # nothing of the stage was committed: its stage row, its proposal and its deal are all gone
        assert cur.execute("SELECT count(*) FROM gm_offseason_state WHERE season = %s",
                           (season,)).fetchone()[0] == 0
        assert cur.execute("SELECT count(*) FROM gm_trade_proposals WHERE deal_hash = %s",
                           (deal_hash,)).fetchone()[0] == 0
        assert _summary(cur, run_id)["gm_stages"] == [1]         # ... and the plan shows what a write would do
        assert open(save, "rb").read() == b"INPUT SAVE"          # and no save was written
    finally:
        conn.rollback()
        _cleanup(cur, [run_id] if run_id else [], season, week)
        conn.commit()
        conn.close()


@pytest.mark.skipif(not scratch_dsn(), reason=f"set {DSN_ENV} to a mu_scratch_* database")
def test_a_free_agency_run_with_stored_expires_week_executes_its_stage3_deal(monkeypatch, tmp_path):
    """M-3315 F1b: FREE_AGENCY runs at plan.week 26 while stored deals carry expires_week = 24."""
    conn, cur, deps, snap, save, calls, made, deal_hash, season, week = _fixture(monkeypatch, tmp_path)
    run_id = None
    try:
        out = []
        run_id = lo.run(cur, snap, save, "FREE_AGENCY", seed="f1b", deps=deps, out=out.append)
        status, error = cur.execute("SELECT status, error FROM league_office_runs WHERE id = %s",
                                    (run_id,)).fetchone()
        assert status == "WRITTEN", (status, error)
        assert [c["stage"] for c in calls] == [1, 2, 3]
        s3_pid = cur.execute("SELECT id, status FROM gm_trade_proposals WHERE deal_hash = %s",
                             (f"{deal_hash}-s3",)).fetchone()
        assert s3_pid is not None and s3_pid[1] == "EXECUTED"
        summary = _summary(cur, run_id)
        assert summary["engine_trades_written"] == 1
        assert s3_pid[0] not in summary["engine_trades_expired"]
        assert len(summary["engine_trades_expired"]) == 2   # caught-up stages 1 and 2 expired at stage 3
    finally:
        conn.rollback()
        _cleanup(cur, [run_id] if run_id else [], season, week)
        conn.commit()
        conn.close()
