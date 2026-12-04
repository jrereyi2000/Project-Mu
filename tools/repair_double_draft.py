"""Repair a tuning save damaged by the double draft (M-3557, M-3566: p5sh2, p5loop3, p2g).

Reads the DRAFT run's planned picks from `league_office_runs` (either `summary->'draft_plan'` from the new flow
or `edits->'sign'` from legacy runs before M-3557), diffs them against the current save snapshot, and writes a
repaired save copy via `save_writer.mjs` using the `redraft` op so all I1-I5 roster invariants hold.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile

import psycopg

from pipeline import league_office as lo


def build_repair_doc(cur, snapshot, season):
    """Build the `save_writer.mjs` redraft document for `season` from `league_office_runs`."""
    snap_cal_year = (snapshot.get("season") or {}).get("calendar_year")
    if snap_cal_year is not None and int(snap_cal_year) < int(season):
        raise RuntimeError(f"save calendar_year {snap_cal_year} is before season {season}")

    cur.execute(
        """SELECT id, summary->'draft_plan', summary->'draft_class_pgids', edits->'sign'
           FROM league_office_runs
           WHERE season = %s AND stage = 'DRAFT' AND status = 'WRITTEN'
           ORDER BY id DESC LIMIT 1""",
        (season,),
    )
    row = cur.fetchone()
    if not row:
        raise RuntimeError(f"no WRITTEN DRAFT run found for season {season}")
    draft_run_id, draft_plan, class_pgids, legacy_signs = row
    players_by_pgid = {p["pgid"]: p for p in snapshot.get("players") or [] if p.get("pgid") is not None}

    cur.execute(
        """SELECT edits->'sign', edits->'lists'
           FROM league_office_runs
           WHERE id > %s AND status = 'WRITTEN'
           ORDER BY id""",
        (draft_run_id,),
    )
    later_signed_pgids = set()
    for signs_edit, lists_edit in cur.fetchall():
        for s in signs_edit or ():
            if isinstance(s, dict) and s.get("pgid") is not None:
                later_signed_pgids.add(int(s["pgid"]))
        for lc in lists_edit or ():
            if isinstance(lc, dict) and lc.get("pgid") is not None:
                later_signed_pgids.add(int(lc["pgid"]))

    cur.execute(
        "SELECT round, overall_pick FROM draft_picks WHERE draft_season = %s ORDER BY overall_pick",
        (int(season) + 1,),
    )
    dp_rows = [(int(r[0]), int(r[1])) for r in cur.fetchall()]

    if draft_plan:
        mu_picks = [
            {
                "pgid": int(pk["pgid"]),
                "team_index": int(pk["team_index"]),
                "draft_round": int(pk["round"]),
                "draft_pick": int(pk["overall_pick"]),
                "contract": dict(pk["block"]),
            }
            for pk in draft_plan
            if pk.get("pgid") is not None and pk.get("team_index") is not None
        ]
    elif legacy_signs:
        # Legacy runs wrote signings directly at DRAFT; reconstruct picks from `edits->'sign'` + `draft_picks`.
        mu_picks = []
        for idx, s in enumerate(legacy_signs):
            g = int(s["pgid"])
            if idx < len(dp_rows):
                rnd, pick = dp_rows[idx]
            else:
                rnd = min(7, (idx // 32) + 1)
                pick = idx + 1
            mu_picks.append({
                "pgid": g,
                "team_index": int(s["team_index"]),
                "draft_round": rnd,
                "draft_pick": pick,
                "contract": dict(s["contract"]),
            })
    else:
        raise RuntimeError(f"DRAFT run for season {season} has neither draft_plan nor legacy sign edits")

    mu_pgids = {pk["pgid"] for pk in mu_picks}
    class_set = set(int(x) for x in (class_pgids or ()))
    reassign, sign, release, skipped = [], [], [], []
    for pk in mu_picks:
        p = players_by_pgid.get(pk["pgid"])
        if not p:
            skipped.append(pk["pgid"])
            continue
        existing_contract = p.get("contract")
        if isinstance(existing_contract, dict) and existing_contract.get("current_year") is not None:
            length = max(1, int(pk["contract"].get("Length", 1)))
            pk["contract"]["CurrentYear"] = min(int(existing_contract["current_year"]), length - 1)
        if p.get("status") in ("Draft", "FreeAgent"):
            sign.append(pk)
        else:
            reassign.append(pk)

    elapsed = max(0, int(snap_cal_year) - int(season)) if snap_cal_year is not None else 0
    for g, p in players_by_pgid.items():
        if g in mu_pgids or g in later_signed_pgids:
            continue
        in_class = g in class_set or (
            p.get("status") == "Signed"
            and (p.get("years_pro") or 0) == elapsed
            and p.get("draft_round") is not None
            and 1 <= int(p["draft_round"]) <= 7
        )
        if in_class and p.get("status") not in ("Draft", "FreeAgent"):
            release.append(g)

    return {
        "redraft": {"reassign": reassign, "sign": sign, "release": release},
        "activeRosterMax": 80,
        "_skipped": skipped,
    }


def repair_save(dsn, save_path, out_path, *, season, dry_run=False, overwrite_out=False):
    snap = lo.Deps.read_snapshot(None, save_path)
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            doc = build_repair_doc(cur, snap, season)
    skipped = doc.pop("_skipped", [])
    if skipped:
        print(f"skipped {len(skipped)} missing/deleted pgids: {skipped}", file=sys.stderr)
    if dry_run:
        return {
            "dry_run": True,
            "before_integrity": snap.get("roster_integrity", {}).get("counts"),
            "reassign": len(doc["redraft"]["reassign"]),
            "sign": len(doc["redraft"]["sign"]),
            "release": len(doc["redraft"]["release"]),
            "skipped": skipped,
        }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(doc, fh)
        edits_path = fh.name
    try:
        cmd = ["node", lo.WRITER, save_path, edits_path, "--out", out_path]
        if overwrite_out:
            cmd.append("--overwrite-out")
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"save_writer failed: {proc.stderr or proc.stdout}")
    finally:
        if os.path.exists(edits_path):
            os.unlink(edits_path)
    after = lo.Deps.read_snapshot(None, out_path)
    return {
        "dry_run": False,
        "out": out_path,
        "before_integrity": snap.get("roster_integrity", {}).get("counts"),
        "after_integrity": after.get("roster_integrity", {}).get("counts"),
        "reassign": len(doc["redraft"]["reassign"]),
        "sign": len(doc["redraft"]["sign"]),
        "release": len(doc["redraft"]["release"]),
        "skipped": skipped,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dsn", required=True)
    ap.add_argument("--save", required=True)
    ap.add_argument("--out")
    ap.add_argument("--season", type=int, required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--overwrite-out", action="store_true")
    args = ap.parse_args(argv)
    if not args.dry_run and not args.out:
        ap.error("--out is required unless --dry-run is set")
    res = repair_save(args.dsn, args.save, args.out, season=args.season, dry_run=args.dry_run,
                      overwrite_out=args.overwrite_out)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
