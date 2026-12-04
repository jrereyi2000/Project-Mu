"""Tests for builder-119 fixes (G1 IR ARS delta, G2 I4 & season_loop guard, G3 repair_double_draft, G4 step_redraft warn)."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess

import pytest

from engines.tuning import season_loop
from pipeline import league_office as lo
from tools import repair_double_draft as rdd

MUBASE_PRISTINE = os.path.join("data", "baselines", "CAREER-MUBASE.pristine")
WRITER = os.path.join("pipeline", "save_reader", "save_writer.mjs")


def _run_writer(save_path, edits_doc, out_path, tmp_path):
    edits_path = tmp_path / "edits.json"
    edits_path.write_text(json.dumps(edits_doc))
    return subprocess.run(
        ["node", WRITER, save_path, str(edits_path), "--out", str(out_path), "--overwrite-out"],
        capture_output=True, text=True, check=False,
    )


def test_g1_ir_placement_nets_with_signing_and_release_ir_is_zero(tmp_path):
    if not shutil.which("node") or not os.path.exists(MUBASE_PRISTINE):
        pytest.skip("node or CAREER-MUBASE.pristine not available")
    snap = lo.Deps.read_snapshot(None, MUBASE_PRISTINE)
    assert snap["roster_integrity"]["counts"]["I4"] == 0

    # Pick team 0 (or any team with >=3 non-IR Signed players) and 3 FreeAgents.
    team0 = next(t for t in snap["teams"] if t["team_index"] == 0)
    non_ir = [
        p for p in snap["players"]
        if p.get("team_index") == 0 and p.get("status") == "Signed"
        and not (p.get("injury") or {}).get("injured_reserve")
    ][:3]
    fas = [p for p in snap["players"] if p.get("status") == "FreeAgent"][:3]
    assert len(non_ir) == 3 and len(fas) == 3

    # Find current ActiveRosterSize by reading team0's non-IR count on Roster:
    roster_set = set(team0["roster"])
    ir_before = sum(
        1 for p in snap["players"]
        if p["pgid"] in roster_set and (p.get("injury") or {}).get("injured_reserve")
    )
    current_ars = len(team0["roster"]) - ir_before

    # Placing 3 on IR (-3) + signing 3 (+3) at activeRosterMax == current_ars must succeed.
    out1 = tmp_path / "ir_sign.save"
    doc1 = {
        "players": [{"pgid": p["pgid"], "set": {"IsInjuredReserve": True}} for p in non_ir],
        "sign": [
            {"pgid": f["pgid"], "team_index": 0, "list": "Roster",
             "contract": {"Length": 1, "CurrentYear": 0, "SalaryYear0": 80, "BonusYear0": 0}}
            for f in fas
        ],
        "activeRosterMax": current_ars,
    }
    proc1 = _run_writer(MUBASE_PRISTINE, doc1, out1, tmp_path)
    assert proc1.returncode == 0, proc1.stderr or proc1.stdout
    after1 = lo.Deps.read_snapshot(None, str(out1))
    assert after1["roster_integrity"]["counts"]["I4"] == 0

    # Releasing an IR player must move ActiveRosterSize by 0 (so I4 remains 0).
    out2 = tmp_path / "release_ir.save"
    proc2 = _run_writer(str(out1), {"release": [non_ir[0]["pgid"]], "activeRosterMax": current_ars}, out2, tmp_path)
    assert proc2.returncode == 0, proc2.stderr or proc2.stdout
    after2 = lo.Deps.read_snapshot(None, str(out2))
    assert after2["roster_integrity"]["counts"]["I4"] == 0


def test_g2_verify_roster_integrity_warns_preexisting_raises_added(caplog):
    baseline = {"I1:100:2", "I4:0:-1"}
    with caplog.at_level(logging.WARNING):
        keys = season_loop.verify_roster_integrity(
            {"roster_integrity": {"ok": False, "violations": [
                {"key": "I1:100:2", "message": "I1: pgid 100 appears 2 times"},
                {"key": "I4:0:-1", "message": "I4: CHI delta -1"},
            ]}},
            baseline_keys=baseline,
        )
    assert keys == baseline
    assert "pre-existing violations" in caplog.text

    # Third listing (count 3) is NOT in baseline -> raises StepFailed.
    with pytest.raises(season_loop.StepFailed, match="roster_integrity failed"):
        season_loop.verify_roster_integrity(
            {"roster_integrity": {"ok": False, "violations": [
                {"key": "I1:100:3", "message": "I1: pgid 100 appears 3 times"},
            ]}},
            baseline_keys=baseline,
        )


def _psql(*args):
    try:
        return subprocess.run(
            ["docker", "exec", "-i", "madden-db", "psql", "-U", "postgres", *args],
            capture_output=True, text=True, check=False,
        )
    except FileNotFoundError:
        return None


def test_g3_repair_double_draft_real_pg_and_p5sh2_copy(tmp_path):
    """H4 / G3: real-PG scratch copy of madden_tune_p5sh2 + P5SH2.input copy releases only the 5 Madden-only picks."""
    psycopg = pytest.importorskip("psycopg")
    p5sh2_input = os.path.join("data", "audit_reports", "audit-cp", "recheck-e0af701", "save", "P5SH2.input")
    if not shutil.which("node") or not os.path.exists(p5sh2_input):
        pytest.skip("node or P5SH2.input not available")

    import uuid
    db_name = f"mu_scratch_h4_{uuid.uuid4().hex[:10]}_test"
    scratch_dsn = f"host=localhost dbname={db_name} user=postgres password=postgres"
    made = _psql("-c", f'CREATE DATABASE "{db_name}" TEMPLATE madden_tune_p5sh2')
    if made is None or made.returncode != 0:
        pytest.skip(f"could not clone madden_tune_p5sh2: {made and made.stderr.strip()}")

    try:
        save_copy = tmp_path / "P5SH2.copy"
        shutil.copyfile(p5sh2_input, save_copy)
        out_save = tmp_path / "P5SH2.repaired"

        res = rdd.repair_save(scratch_dsn, str(save_copy), str(out_save), season=2026)
        assert res["reassign"] == 237
        assert res["sign"] == 0
        assert res["release"] == 5
        assert res["skipped"] == [2116, 2032, 2320]

        snap_before = lo.Deps.read_snapshot(None, str(save_copy))
        with psycopg.connect(scratch_dsn, options="-c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                doc = rdd.build_repair_doc(cur, snap_before, 2026)
                assert sorted(doc["redraft"]["release"]) == [2001, 2034, 2051, 2163, 2172]
                with pytest.raises(RuntimeError, match="before season"):
                    rdd.build_repair_doc(cur, {"season": {"calendar_year": 2025}, "players": []}, 2026)

        snap_after = lo.Deps.read_snapshot(None, str(out_save))
        assert snap_after["roster_integrity"]["ok"] is True
        by_pgid = {p["pgid"]: p for p in snap_after["players"]}
        for pgid, team_idx in [(2241, 15), (2284, 25), (2305, 4), (2306, 0)]:
            assert by_pgid[pgid]["team_index"] == team_idx
            assert by_pgid[pgid]["status"] == "Signed"
        for pgid in [2001, 2034, 2051, 2163, 2172]:
            assert by_pgid[pgid]["team_index"] == 32
            assert by_pgid[pgid]["status"] == "FreeAgent"
    finally:
        _psql("-c", f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')


def test_g4_step_redraft_warns_when_no_plan():
    class _Plan:
        season = 2026
        def __init__(self):
            self.warnings = []
        def warn(self, msg):
            self.warnings.append(msg)

    class _Cur:
        def execute(self, sql, params=None):
            pass
        def fetchone(self):
            return None

    p = _Plan()
    assert lo.step_redraft(p, _Cur()) is None
    assert len(p.warnings) == 1 and "no stored draft_plan" in p.warnings[0]
