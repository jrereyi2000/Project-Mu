"""2028 RESIGN save-writer block (audit-c1 F1, M-5028) on the real RE-SIGN save and DB dump from the failure.

Restores `madden_tune_fatwindc_at_resign2028_fail.dump` (gm_offseason_state 2028 = 2, so GM stage 2 is skipped and
the same 14 APPROVED deals are replanned) into a `mu_scratch_resign2028_*` database, dry-runs the RESIGN plan on a
copy of the parked save (`80fef5a2…`), and asserts that the cumulative offseason roster check refuses only #415
(SEA 83 > 80), writes the other 13 deals, leaves every team at or below 80 and save_writer accepts the document with
roster_integrity I1-I6 = 0. Skips when the git-ignored fixtures in data/audit_reports/audit-resign2028/ are absent.
"""
from collections import Counter
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import uuid

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE_DIR = os.path.join(ROOT, "data", "audit_reports", "audit-resign2028")
DUMP = os.path.join(FIXTURE_DIR, "fixtures", "madden_tune_fatwindc_at_resign2028_fail.dump")
SAVE = os.path.join(FIXTURE_DIR, "fixtures", "CAREER-TUNE-FATWINDC.resign2028")
SNAPSHOT = os.path.join(FIXTURE_DIR, "snapshot_resign2028.json")


def _docker(*args, stdin=None):
    try:
        return subprocess.run(["docker", "exec", "-i", "madden-db", *args], stdin=stdin,
                              capture_output=True, check=False)
    except FileNotFoundError:
        return None


def _psql(*args, stdin=None):
    return _docker("psql", "-U", "postgres", *args, stdin=stdin)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@pytest.mark.skipif(not (os.path.exists(DUMP) and os.path.exists(SAVE) and os.path.exists(SNAPSHOT)),
                    reason=f"no 2028 RESIGN fixtures in {FIXTURE_DIR}")
def test_resign_plan_refuses_sea_overflow_and_writer_accepts():
    pytest.importorskip("psycopg")
    if shutil.which("docker") is None:
        pytest.skip("no docker for the madden-db scratch database")
    from pipeline import league_office as lo

    name = f"mu_scratch_resign2028_{uuid.uuid4().hex[:10]}_test"
    made = _psql("-c", f'CREATE DATABASE "{name}"')
    if made is None or made.returncode != 0:
        pytest.skip("no Postgres container madden-db for scratch DB")
    try:
        with open(DUMP, "rb") as fh:
            restored = _docker("pg_restore", "-U", "postgres", "-d", name, stdin=fh)
        if restored is None or restored.returncode != 0:
            pytest.skip(f"pg_restore failed: {(restored.stderr if restored else b'').decode()[-500:]}")
        import psycopg
        conn = psycopg.connect(f"host=localhost dbname={name} user=postgres password=postgres")
        try:
            with open(SNAPSHOT) as fh:
                snap = json.load(fh)
            with tempfile.TemporaryDirectory(prefix="mu-resign-roster-limit-") as tmp:
                save_copy = os.path.join(tmp, "CAREER-TUNE-FATWINDC.resign2028")
                shutil.copyfile(SAVE, save_copy)
                before_sha = _sha256(save_copy)
                out = []
                with conn.cursor() as cur:
                    run_id = lo.run(cur, snap, save_copy, stage="RESIGN", dry_run=True, out=out.append)
                assert run_id
                report = json.loads(out[-1])
                assert report["errors"] == []
                edits = report["edits"]
                assert _sha256(save_copy) == before_sha, "dry run leaves the save untouched"

                summary = report["summary"]
                assert summary["engine_trades_written"] == 13
                assert summary["engine_trades_failed_ids"] == [415]

                players = {p["pgid"]: p for p in snap["players"]}

                def is_ir(g):
                    return bool(((players.get(g) or {}).get("injury") or {}).get("injured_reserve"))

                def ars(t):
                    return sum(1 for g in t.get("roster") or [] if not is_ir(g))

                delta = Counter()
                for tr in edits.get("trade") or []:
                    for g in tr["pgids"]:
                        if not is_ir(g):
                            delta[tr["from_team_index"]] -= 1
                            delta[tr["to_team_index"]] += 1
                for r in edits.get("release") or []:
                    g = r["pgid"] if isinstance(r, dict) else r
                    p = players[g]
                    if p.get("status") == "Signed" and not is_ir(g):
                        delta[p["team_index"]] -= 1
                teams = {t["team_index"]: t for t in snap["teams"]
                         if t.get("team_index") is not None and t["team_index"] < 32}
                after = {ti: ars(t) + delta.get(ti, 0) for ti, t in teams.items()}
                over = {teams[ti]["short_name"]: n for ti, n in after.items() if n > 80}
                assert not over, f"teams over 80 after the write: {over}"
                sea = next(ti for ti, t in teams.items() if t["short_name"] == "SEA")
                assert after[sea] == 80, f"SEA ends at {after[sea]}, expected 80"

                edits_path = os.path.join(tmp, "edits.json")
                with open(edits_path, "w") as fh:
                    json.dump(edits, fh)
                out_save = os.path.join(tmp, "OUT-SAVE")
                node = shutil.which("node")
                assert node, "node is required for the save writer"
                written = subprocess.run(
                    [node, os.path.join(ROOT, "pipeline", "save_reader", "save_writer.mjs"),
                     save_copy, edits_path, "--out", out_save],
                    cwd=ROOT, capture_output=True, text=True, check=False)
                assert written.returncode == 0, written.stderr[-2000:] + written.stdout[-1000:]
                assert "written and read back" in (written.stdout + written.stderr)
                assert os.path.exists(out_save)

                snap_out = os.path.join(tmp, "out_snapshot.json")
                read = subprocess.run(
                    [node, os.path.join(ROOT, "pipeline", "save_reader", "pc_save_reader.mjs"),
                     out_save, "--out", snap_out],
                    cwd=ROOT, capture_output=True, text=True, check=False)
                assert read.returncode == 0, read.stderr[-2000:]
                with open(snap_out) as fh:
                    out_snap = json.load(fh)
                integrity = out_snap["roster_integrity"]
                assert integrity["ok"] is True, integrity.get("violations")
                counts = integrity.get("counts") or {}
                assert all(counts.get(f"I{i}", 0) == 0 for i in range(1, 7)), counts
                out_players = {p["pgid"]: p for p in out_snap["players"]}
                out_teams = {t["team_index"]: t for t in out_snap["teams"]
                             if t.get("team_index") is not None and t["team_index"] < 32}
                out_after = {ti: sum(1 for g in t.get("roster") or []
                                     if not ((out_players.get(g) or {}).get("injury") or {}).get("injured_reserve"))
                             for ti, t in out_teams.items()}
                assert max(out_after.values()) == 80 and out_after[sea] == 80
        finally:
            conn.close()
    finally:
        _psql("-c", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
