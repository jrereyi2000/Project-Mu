"""2027 UDFA save-writer block (audit-c1 F1/F2, M-4999/M-5000) on the real parked RECAP_UDFA save and DB dump.

Restores `madden_tune_fatwindc_at_udfa_fail.dump` into a `mu_scratch_udfa2027_*` database, dry-runs the UDFA plan on
a copy of the parked save, and asserts that the planner trims MIA to 80 without cutting a just-redrafted pgid, that
every team ends at or below 80 and the four Madden round-7 picks are signed as UDFA, and that save_writer accepts the
document. Skips when the git-ignored fixtures in data/audit_reports/audit-c1-udfa2027/ are absent.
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
FIXTURE_DIR = os.path.join(ROOT, "data", "audit_reports", "audit-c1-udfa2027")
DUMP = os.path.join(FIXTURE_DIR, "madden_tune_fatwindc_at_udfa_fail.dump")
SAVE = os.path.join(FIXTURE_DIR, "save", "CAREER-TUNE-FATWINDC")
SNAPSHOT = os.path.join(FIXTURE_DIR, "snapshot_recap_udfa.json")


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
                    reason=f"no 2027 UDFA fixtures in {FIXTURE_DIR}")
def test_udfa_plan_trims_mia_and_writer_accepts():
    pytest.importorskip("psycopg")
    if shutil.which("docker") is None:
        pytest.skip("no docker for the madden-db scratch database")
    from pipeline import league_office as lo

    name = f"mu_scratch_udfa2027_{uuid.uuid4().hex[:10]}_test"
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
            with tempfile.TemporaryDirectory(prefix="mu-udfa-roster-limit-") as tmp:
                save_copy = os.path.join(tmp, "CAREER-TUNE-FATWINDC")
                shutil.copyfile(SAVE, save_copy)
                before_sha = _sha256(save_copy)
                out = []
                with conn.cursor() as cur:
                    run_id = lo.run(cur, snap, save_copy, stage="UDFA", dry_run=True, out=out.append)
                assert run_id
                report = json.loads(out[-1])
                assert report["errors"] == []
                edits = report["edits"]
                assert _sha256(save_copy) == before_sha, "dry run leaves the save untouched"

                players = {p["pgid"]: p for p in snap["players"]}
                team_idx = {t["short_name"]: t["team_index"] for t in snap["teams"]}
                mia = team_idx["MIA"]
                pre_active = {}
                for t in snap["teams"]:
                    ti = t["team_index"]
                    if ti is None or ti >= 32:
                        continue
                    pre_active[ti] = sum(
                        1 for g in (t.get("roster") or [])
                        if players[g].get("status") == "Signed" and players[g].get("team_index") == ti
                        and not (players[g].get("injury") or {}).get("injured_reserve"))

                redraft = edits.get("redraft") or {}
                redrafted = {e["pgid"] for e in (redraft.get("reassign") or []) + (redraft.get("sign") or [])}
                delta = Counter()
                for e in (redraft.get("reassign") or []) + (redraft.get("sign") or []):
                    delta[e["team_index"]] += 1
                    old = players[e["pgid"]].get("team_index")
                    if old is not None and old < 32:
                        delta[old] -= 1
                for g in redraft.get("release") or []:
                    old = players[g].get("team_index")
                    if old is not None and old < 32:
                        delta[old] -= 1
                post_active = {ti: pre_active.get(ti, 0) + delta.get(ti, 0)
                               for ti in set(pre_active) | set(delta)}

                releases = edits.get("release") or []
                assert all(g not in redrafted for g in releases), "a just-redrafted pgid may never be trimmed"
                released_by_team = Counter(players[g].get("team_index") for g in releases)
                expected_mia = max(0, post_active.get(mia, 0) - 80)
                assert expected_mia == 2 and released_by_team[mia] == expected_mia
                assert [x["team_index"] for x in report["summary"].get("post_draft_trim") or []] == [mia] * 2

                sign_roster = [s for s in edits.get("sign") or [] if s.get("list") == "Roster"]
                signed_by_team = Counter(s["team_index"] for s in sign_roster)
                final = {ti: post_active.get(ti, 0) - released_by_team.get(ti, 0) + signed_by_team.get(ti, 0)
                         for ti in set(post_active) | set(signed_by_team)}
                over = {ti: n for ti, n in final.items() if n > 80}
                assert not over, f"teams over 80 after the write: {over}"
                assert final[mia] == 80
                sign_pgids = {s["pgid"] for s in sign_roster}
                assert {2615, 2495, 2592, 2745} <= sign_pgids
                assert len(sign_roster) == 157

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
        finally:
            conn.close()
    finally:
        _psql("-c", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
