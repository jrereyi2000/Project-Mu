"""The weekly GM pass's receipt (`pipeline/weekly_capture.record_gm_week_run`, M-4479 F1).

`step_gm` swallows every exception and returns 0, and the week's fantasy projections are written before it, so
until `gm_week_runs` existed a killed or raising GM pass was indistinguishable from a quiet week (RPLY 2028 week 6,
audit-c1 M-4446 (b)). These tests pin: a successful pass records WRITTEN with its week and proposal count, a
raising pass records FAILED, a deliberate decline records SKIPPED, and a database without the table only logs.
"""
import os

import pytest

import pipeline.weekly_capture as wc


class _Cur:
    def __init__(self, table_exists=True):
        self._table_exists = table_exists
        self.queries = []

    def execute(self, sql, params=None):
        self.queries.append((sql, params))

    def fetchone(self):
        return (self._table_exists,)


class _Conn:
    def __init__(self, table_exists=True):
        self.cur = _Cur(table_exists)
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self.cur

    def commit(self):
        self.committed = True


def _fake_engine(monkeypatch, *, proposals=(), raises=None, window=(2028, 6, None), stage=None):
    """step_gm's dependencies, patched: one fake connection, a quiet signal read, and a run_week result or raise."""
    from engines import gm_trade_engine as gte
    conns = []

    def connect(*a, **k):
        conns.append(_Conn())
        return conns[-1]

    monkeypatch.setattr("psycopg.connect", connect)
    monkeypatch.setattr("engines.gm_llm.make_llm", lambda *a, **k: None)
    monkeypatch.setattr(wc, "trade_request_signals", lambda *a, **k: None)
    monkeypatch.setattr(wc, "notify", lambda *a, **k: None)
    monkeypatch.setattr(wc, "log", lambda *a, **k: None)
    monkeypatch.setattr(gte, "league_window", lambda cur: window)
    monkeypatch.setattr(gte, "read_stage", lambda cur, season: stage)

    def run_week(*a, **k):
        if raises:
            raise raises
        return {"proposals": list(proposals), "expired": [], "rechecked": []}

    monkeypatch.setattr(gte, "run_week", run_week)
    return conns


def _capture_receipts(monkeypatch):
    calls = []
    monkeypatch.setattr(wc, "record_gm_week_run",
                        lambda season, week, proposals, status, detail=None, log=None:
                        calls.append((season, week, proposals, status)))
    return calls


def test_a_finished_week_records_a_written_receipt_with_its_count(monkeypatch):
    _fake_engine(monkeypatch, proposals=[{"id": 1}, {"id": 2}], window=(2028, 6, "IN_SEASON"))
    calls = _capture_receipts(monkeypatch)
    assert wc.step_gm(2028) == 2
    assert calls == [(2028, 6, 2, "WRITTEN")]


def test_a_raising_week_records_a_failed_receipt_and_still_returns_zero(monkeypatch):
    """The failure stays swallowed (the run goes on, as before), but it leaves the week on record."""
    _fake_engine(monkeypatch, raises=RuntimeError("killed inside run_week"), window=(2028, 6, "IN_SEASON"))
    calls = _capture_receipts(monkeypatch)
    assert wc.step_gm(2028) == 0
    assert calls == [(2028, 6, 0, "FAILED")]


def test_an_offseason_stage_that_already_ran_records_a_skipped_receipt(monkeypatch):
    _fake_engine(monkeypatch, window=(2028, 24, "OFFSEASON"), stage=3)
    calls = _capture_receipts(monkeypatch)
    assert wc.step_gm(2028) == 0
    assert calls == [(2028, 24, 0, "SKIPPED")]


def test_a_receipt_write_never_stops_the_run(monkeypatch):
    """`record_gm_week_run` is evidence, not a step: a database without the migration only logs."""
    conn = _Conn(table_exists=False)
    messages = []
    monkeypatch.setattr("psycopg.connect", lambda *a, **k: conn)
    assert wc.record_gm_week_run(2028, 6, 0, "WRITTEN", log=messages.append) is None
    assert any("gm_week_runs migration isn't applied" in m for m in messages)

    def boom(*a, **k):
        raise RuntimeError("connection refused")

    monkeypatch.setattr("psycopg.connect", boom)
    messages.clear()
    assert wc.record_gm_week_run(2028, 6, 0, "WRITTEN", log=messages.append) is None
    assert any("GM week receipt skipped" in m for m in messages)


@pytest.mark.integration
def test_record_gm_week_run_upserts_a_row_in_postgres(monkeypatch):
    """The real SQL on real Postgres: one row per (season, week), replaced in place by a re-run. The fictional
    season 1904 is removed again afterwards, so the scratch database keeps no trace."""
    dsn = os.environ.get("MU_PROGRESSION_STATE_TEST_DSN")
    if not dsn:
        pytest.skip("explicit scratch DSN not supplied")
    import psycopg
    from pipeline import load_capture
    dbname = psycopg.conninfo.conninfo_to_dict(dsn).get("dbname", "")
    if "test" not in dbname and not dbname.startswith("mu_scratch_"):
        pytest.skip("the scratch database is not an explicitly named test database")
    with psycopg.connect(dsn) as conn:
        if not conn.cursor().execute("SELECT to_regclass('gm_week_runs') IS NOT NULL").fetchone()[0]:
            pytest.skip("the scratch database has not had 2027_03_07_gm_week_runs applied")
    monkeypatch.setattr(load_capture, "DSN", dsn)
    try:
        assert wc.record_gm_week_run(1904, 5, 3, "WRITTEN") is True
        assert wc.record_gm_week_run(1904, 5, 0, "FAILED", detail="killed") is True
        with psycopg.connect(dsn) as conn:
            cur = conn.cursor()
            cur.execute("SELECT proposals, status, detail FROM gm_week_runs WHERE season = 1904 AND week = 5")
            assert cur.fetchone() == (0, "FAILED", "killed")
            cur.execute("SELECT count(*) FROM gm_week_runs WHERE season = 1904")
            assert cur.fetchone()[0] == 1
    finally:
        with psycopg.connect(dsn) as conn:
            conn.execute("DELETE FROM gm_week_runs WHERE season = 1904")
