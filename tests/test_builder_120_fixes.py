"""Real-PG and real-save tests for builder-120 fixes (H2 expected_picks on lo.UDFA, H3 base-key violations)."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import uuid

import pytest

from engines.tuning import season_loop as sl
from pipeline import league_office as lo

MUBASE_PRISTINE = os.path.join("data", "baselines", "CAREER-MUBASE.pristine")


def _psql(*args, stdin=None):
    try:
        return subprocess.run(
            ["docker", "exec", "-i", "madden-db", "psql", "-U", "postgres", *args],
            input=stdin, capture_output=True, check=False,
        )
    except FileNotFoundError:
        return None


@pytest.fixture()
def scratch_pg():
    pytest.importorskip("psycopg")
    db_name = f"mu_scratch_b120_{uuid.uuid4().hex[:10]}_test"
    dsn = f"host=localhost dbname={db_name} user=postgres password=postgres"
    made = _psql("-c", f'CREATE DATABASE "{db_name}"')
    if made is None or made.returncode != 0:
        pytest.skip("no Postgres container madden-db for scratch DB")
    with open(os.path.join("db", "init_db.sql"), "rb") as fh:
        loaded = _psql("-d", db_name, "-v", "ON_ERROR_STOP=1", stdin=fh.read())
    if loaded is None or loaded.returncode != 0:
        _psql("-c", f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        pytest.skip(f"db/init_db.sql did not load into {db_name}")
    try:
        yield dsn
    finally:
        _psql("-c", f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')


def _walk_with_udfa_run(monkeypatch, tmp_path, dsn, save_src, draft_plan, udfa_status):
    import psycopg
    saves_dir = tmp_path / "saves"
    saves_dir.mkdir(parents=True, exist_ok=True)
    clone = saves_dir / sl.save_for("B120")
    shutil.copyfile(save_src, clone)

    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            """INSERT INTO league_office_runs (season, week, stage, save_name, status, edits, summary)
               VALUES (2099, 29, %s, 'B120', 'WRITTEN', '{}'::jsonb, %s::jsonb)""",
            (lo.DRAFT, json.dumps({"draft_plan": draft_plan})),
        )

    step = {"i": 0}
    monkeypatch.setattr(sl, "dsn_for", lambda run: dsn)
    monkeypatch.setattr(sl, "release", lambda *a, **k: {"status": "ok"})

    def fake_advance(*a, **k):
        step["i"] += 1
        return {"status": "ok", "to": {"phase": "WEEK" if step["i"] >= 1 else "OFFSEASON"}}

    def fake_ingest(*a, **k):
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(
                """INSERT INTO league_office_runs (season, week, stage, save_name, status, edits, summary)
                   VALUES (2099, 30, %s, 'B120', %s, '{}'::jsonb, '{}'::jsonb)""",
                (lo.UDFA, udfa_status),
            )

    monkeypatch.setattr(sl, "advance", fake_advance)
    monkeypatch.setattr(sl, "ingest", fake_ingest)
    return sl.walk_offseason("B120", saves_dir=str(saves_dir), max_stops=2)


def test_h2_expected_picks_triggers_on_written_udfa_and_skips_failed(monkeypatch, tmp_path, scratch_pg):
    if not shutil.which("node") or not os.path.exists(MUBASE_PRISTINE):
        pytest.skip("node or CAREER-MUBASE.pristine not available")
    snap = lo.Deps.read_snapshot(None, MUBASE_PRISTINE)
    signed = next(p for p in snap["players"] if p.get("status") == "Signed" and p.get("team_index") is not None)
    actual_team = signed["team_index"]
    wrong_team = (actual_team + 1) % 32

    # 1) Misplaced pick + WRITTEN UDFA -> raises StepFailed.
    with pytest.raises(sl.StepFailed, match="expected Signed on team"):
        _walk_with_udfa_run(
            monkeypatch, tmp_path / "bad", scratch_pg, MUBASE_PRISTINE,
            [{"pgid": signed["pgid"], "team_index": wrong_team}], "WRITTEN",
        )

    # 2) Misplaced pick + FAILED UDFA -> does not trigger check.
    stops_failed = _walk_with_udfa_run(
        monkeypatch, tmp_path / "failed", scratch_pg, MUBASE_PRISTINE,
        [{"pgid": signed["pgid"], "team_index": wrong_team}], "FAILED",
    )
    assert len(stops_failed) == 1

    # 3) Correct placement + WRITTEN UDFA -> passes.
    stops_ok = _walk_with_udfa_run(
        monkeypatch, tmp_path / "ok", scratch_pg, MUBASE_PRISTINE,
        [{"pgid": signed["pgid"], "team_index": actual_team}], "WRITTEN",
    )
    assert len(stops_ok) == 1


def test_h3_improving_violation_warns_worsening_raises(caplog):
    baseline = {"I4:0:2", "I1:100:3"}
    with caplog.at_level(logging.WARNING):
        keys = sl.verify_roster_integrity(
            {"roster_integrity": {"ok": False, "violations": [
                {"key": "I4:0:1", "message": "I4: CHI delta +1"},
                {"key": "I1:100:2", "message": "I1: pgid 100 appears 2 times"},
            ]}},
            baseline_keys=baseline,
        )
    assert keys == {"I4:0:1", "I1:100:2"}
    assert "pre-existing violations" in caplog.text

    with pytest.raises(sl.StepFailed, match="roster_integrity failed"):
        sl.verify_roster_integrity(
            {"roster_integrity": {"ok": False, "violations": [
                {"key": "I4:0:3", "message": "I4: CHI delta +3"},
            ]}},
            baseline_keys=baseline,
        )

    with pytest.raises(sl.StepFailed, match="roster_integrity failed"):
        sl.verify_roster_integrity(
            {"roster_integrity": {"ok": False, "violations": [
                {"key": "I1:100:4", "message": "I1: pgid 100 appears 4 times"},
            ]}},
            baseline_keys=baseline,
        )
