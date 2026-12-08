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
from pipeline.snapshot_players import players_by_pgid


def expected_rookie_years_pro(snapshot, season):
    """Return expected `years_pro` for `season`'s draftees at `snapshot`'s stage, or raise if out of window.

    Rookies drafted in `season` have `years_pro == 0` from `DRAFT`/`UDFA` of `season` through `PRESEASON`/`CUTDOWN`
    and `REGULAR_WEEK`/`PLAYOFF_WEEK` of `season + 1`. At the `season + 1` offseason rollover (`OFFSEASON_START` through
    `DRAFT` of `season + 1`), Madden increments their `years_pro` to `1`. Any stage before `DRAFT` of `season` or
    at/after `UDFA` of `season + 1` (where a newer class exists) is outside the supported repair window and refused.
    """
    snap_season = snapshot.get("season") or {}
    cal_year = snap_season.get("calendar_year")
    if cal_year is None:
        raise RuntimeError("snapshot missing season.calendar_year")
    cal_year = int(cal_year)
    season = int(season)
    if cal_year < season:
        raise RuntimeError(f"save calendar_year {cal_year} is before season {season}")

    try:
        stage = lo.detect_stage(snapshot)
    except lo.StageError as exc:
        raise RuntimeError(f"cannot determine save stage for repair: {exc}") from exc

    if cal_year == season:
        if stage in (lo.DRAFT, lo.UDFA):
            return 0
        raise RuntimeError(f"stage {stage} at calendar_year {cal_year} is before draft season {season}")

    if cal_year == season + 1:
        if stage in (lo.PRESEASON, lo.CUTDOWN, lo.REGULAR_WEEK, lo.PLAYOFF_WEEK):
            return 0
        if stage in (lo.OFFSEASON_START, lo.RESIGN, lo.FREE_AGENCY, lo.COMBINE, lo.PRO_DAY, lo.DRAFT):
            return 1
        raise RuntimeError(
            f"stage {stage} at calendar_year {cal_year} is outside the supported repair window for season {season}"
        )

    raise RuntimeError(f"save calendar_year {cal_year} is past the supported repair window for season {season}")


def classify_release_candidates(players_by_pgid, mu_pgids, later_signed_pgids, class_set, expected_yp):
    """Classify non-Mu players into release list (round 1-7 draftees at `expected_yp`) and operator breakdown.

    Never releases undrafted `class_set` members. Shared by both `--dry-run` and apply paths.
    """
    release = []
    breakdown = {"drafted": {}, "undrafted": {}}
    for g, p in players_by_pgid.items():
        if g in mu_pgids or g in later_signed_pgids:
            continue
        if p.get("status") != "Signed":
            continue
        yp = int(p.get("years_pro") or 0)
        dr = p.get("draft_round")
        is_drafted = dr is not None and 1 <= int(dr) <= 7
        if is_drafted and yp == expected_yp:
            release.append(g)
        if g in class_set or (is_drafted and yp in (0, 1)):
            bucket = "drafted" if is_drafted else "undrafted"
            key = f"yp{yp}"
            breakdown[bucket][key] = breakdown[bucket].get(key, 0) + 1
    return release, breakdown


def build_repair_doc(cur, snapshot, season):
    """Build the `save_writer.mjs` redraft document for `season` from `league_office_runs`."""
    expected_yp = expected_rookie_years_pro(snapshot, season)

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
    players_by_pgid_map = players_by_pgid(snapshot, on_ambiguous="skip")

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
        in_round_by_overall = {}
        round_seq = {}
        for pk in sorted(draft_plan, key=lambda x: int(x.get("overall_pick") or 0)):
            rnd = int(pk["round"])
            round_seq[rnd] = round_seq.get(rnd, 0) + 1
            ov = int(pk.get("overall_pick") or 0)
            if ov:
                in_round_by_overall[ov] = round_seq[rnd]
        mu_picks = [
            {
                "pgid": int(pk["pgid"]),
                "team_index": int(pk["team_index"]),
                "draft_round": int(pk["round"]),
                "draft_pick": (
                    int(pk["pick_in_round"])
                    if pk.get("pick_in_round") is not None
                    else in_round_by_overall.get(int(pk.get("overall_pick") or 0), 1)
                ),
                "contract": dict(pk["block"]),
            }
            for pk in draft_plan
            if pk.get("pgid") is not None and pk.get("team_index") is not None
        ]
    elif legacy_signs:
        # Legacy runs wrote signings directly at DRAFT; reconstruct picks from `edits->'sign'` + `draft_picks`.
        mu_picks = []
        round_seq = {}
        for idx, s in enumerate(legacy_signs):
            g = int(s["pgid"])
            if idx < len(dp_rows):
                rnd, _ov = dp_rows[idx]
            else:
                rnd = min(7, (idx // 32) + 1)
            round_seq[rnd] = round_seq.get(rnd, 0) + 1
            pick = round_seq[rnd]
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
        p = players_by_pgid_map.get(pk["pgid"])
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

    release, breakdown = classify_release_candidates(
        players_by_pgid_map, mu_pgids, later_signed_pgids, class_set, expected_yp
    )

    return {
        "redraft": {"reassign": reassign, "sign": sign, "release": release},
        "activeRosterMax": 80,
        "_skipped": skipped,
        "_breakdown": breakdown,
    }


def repair_save(dsn, save_path, out_path, *, season, dry_run=False, overwrite_out=False):
    snap = lo.Deps.read_snapshot(None, save_path)
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            doc = build_repair_doc(cur, snap, season)
    skipped = doc.pop("_skipped", [])
    breakdown = doc.pop("_breakdown", {})
    if skipped:
        print(f"skipped {len(skipped)} missing/deleted pgids: {skipped}", file=sys.stderr)
    if dry_run:
        return {
            "dry_run": True,
            "before_integrity": snap.get("roster_integrity", {}).get("counts"),
            "reassign": len(doc["redraft"]["reassign"]),
            "sign": len(doc["redraft"]["sign"]),
            "release": len(doc["redraft"]["release"]),
            "breakdown": breakdown,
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
        "breakdown": breakdown,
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
