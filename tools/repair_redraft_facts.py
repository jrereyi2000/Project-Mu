"""Replay `league_office.record_written`'s UDFA redraft draft-fact sync for a pre-fix WRITTEN run (N3).

Reads `edits->'redraft'` from the specified `--run-id` in `league_office_runs`, maps `draft_pick` to
pick-within-round using the season's `DRAFT` `summary->'draft_plan'` (and maps `team_index` -> `team_id`
from the same plan), and updates `players.draft_round`, `draft_pick`, `draft_team_id` (or sets them to
NULL for `redraft.release`).

Dry-run by default; pass `--apply` to commit changes. Without a flag, `--apply` is only
allowed on `mu_scratch_*` databases; any other database requires `--allow-real-db <DB_NAME>`
matching `current_database()`.

  python3 -m tools.repair_redraft_facts --run-id 31 [--db madden_tune_pshd] [--apply --allow-real-db madden_tune_pshd]
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
import sys

import psycopg


def _resolve_dsn(db: str | None) -> str:
    if not db:
        return os.environ.get("DATABASE_URL", "host=localhost dbname=madden user=postgres password=postgres")
    if "=" in db or "://" in db:
        return db
    return f"host=localhost dbname={db} user=postgres password=postgres"


def _pick_in_round_map(draft_plan: list[dict]) -> tuple[dict[int, int], dict[int, dict], dict[int, int]]:
    """Return `(in_round_by_overall, plan_by_pgid, team_id_by_index)` from a stored `draft_plan`."""
    in_round_by_overall: dict[int, int] = {}
    round_seq: dict[int, int] = defaultdict(int)
    for pk in sorted(draft_plan, key=lambda x: int(x.get("overall_pick") or 0)):
        rnd = int(pk["round"])
        round_seq[rnd] += 1
        ov = int(pk.get("overall_pick") or 0)
        if ov:
            in_round_by_overall[ov] = round_seq[rnd]
    plan_by_pgid = {int(pk["pgid"]): pk for pk in draft_plan if pk.get("pgid") is not None}
    team_id_by_index: dict[int, int] = {}
    for pk in draft_plan:
        if pk.get("team_index") is not None and pk.get("team_id") is not None:
            team_id_by_index[int(pk["team_index"])] = int(pk["team_id"])
    return in_round_by_overall, plan_by_pgid, team_id_by_index


def repair_redraft_facts(cur, run_id: int, *, apply: bool = False, snapshot: dict | None = None) -> dict:
    """Replay redraft draft-fact updates for `league_office_runs.id = run_id`."""
    cur.execute(
        "SELECT id, season, stage, status, edits->'redraft' FROM league_office_runs WHERE id = %s",
        (run_id,),
    )
    row = cur.fetchone()
    if not row:
        raise RuntimeError(f"league_office_runs id={run_id} not found")
    _rid, season, stage, status, redraft = row
    if status != "WRITTEN":
        raise RuntimeError(f"run {run_id} has status {status!r}, expected 'WRITTEN'")
    if not redraft:
        raise RuntimeError(f"run {run_id} (stage={stage}) has no edits->'redraft'")

    cur.execute(
        """SELECT summary->'draft_plan'
           FROM league_office_runs
           WHERE season = %s AND stage = 'DRAFT' AND summary ? 'draft_plan'
           ORDER BY id DESC LIMIT 1""",
        (season,),
    )
    dp_row = cur.fetchone()
    draft_plan = (dp_row[0] if dp_row else None) or []
    in_round_by_overall, plan_by_pgid, team_id_by_index = _pick_in_round_map(draft_plan)
    if snapshot is not None:
        from pipeline.load_save import team_ids as ls_team_ids
        for t_idx, tid in ls_team_ids(cur, snapshot).items():
            team_id_by_index.setdefault(int(t_idx), int(tid))

    cur.execute(
        "SELECT madden_pgid, id, draft_round, draft_pick, draft_team_id, full_name "
        "FROM players WHERE madden_pgid IS NOT NULL"
    )
    by_pgid = {}
    for row in cur.fetchall():
        pgid, pid, dr, dp, dt = row[:5]
        full_name = row[5] if len(row) > 5 else None
        by_pgid[int(pgid)] = {
            "id": int(pid), "draft_round": dr, "draft_pick": dp, "draft_team_id": dt, "full_name": full_name,
        }

    updated = 0
    unchanged = 0
    missing_pgids: list[int] = []
    missing_teams: list[int] = []
    changes: list[dict] = []

    for entry in (redraft.get("reassign") or []) + (redraft.get("sign") or []):
        pgid = entry.get("pgid")
        if pgid is None:
            continue
        pgid = int(pgid)
        pinfo = by_pgid.get(pgid)
        if not pinfo:
            missing_pgids.append(pgid)
            continue

        pk = plan_by_pgid.get(pgid)
        d_round = int(entry["draft_round"]) if entry.get("draft_round") is not None else None
        if pk is not None and pk.get("pick_in_round") is not None:
            d_pick = int(pk["pick_in_round"])
        elif pk is not None and pk.get("overall_pick") is not None and int(pk["overall_pick"]) in in_round_by_overall:
            d_pick = in_round_by_overall[int(pk["overall_pick"])]
        elif entry.get("draft_pick") is not None and int(entry["draft_pick"]) in in_round_by_overall:
            d_pick = in_round_by_overall[int(entry["draft_pick"])]
        else:
            d_pick = int(entry["draft_pick"]) if entry.get("draft_pick") is not None else None

        t_idx = entry.get("team_index")
        d_team = pk.get("team_id") if pk is not None else None
        if d_team is None and t_idx is not None:
            d_team = team_id_by_index.get(int(t_idx))
        if d_team is None and t_idx is not None:
            missing_teams.append(int(t_idx))
        else:
            d_team = int(d_team) if d_team is not None else None

        current = (pinfo["draft_round"], pinfo["draft_pick"], pinfo["draft_team_id"])
        target = (d_round, d_pick, d_team)
        if current == target:
            unchanged += 1
            continue
        updated += 1
        changes.append({
            "pid": pinfo["id"],
            "pgid": pgid,
            "full_name": pinfo.get("full_name"),
            "old": [pinfo["draft_round"], pinfo["draft_pick"], pinfo["draft_team_id"]],
            "new": [d_round, d_pick, d_team],
        })
        if apply:
            cur.execute(
                "UPDATE players SET draft_round = %s, draft_pick = %s, draft_team_id = %s WHERE id = %s",
                (d_round, d_pick, d_team, pinfo["id"]),
            )

    released_cleared = 0
    released_already_null = 0
    for raw_g in redraft.get("release") or []:
        g = raw_g.get("pgid") if isinstance(raw_g, dict) else raw_g
        if g is None:
            continue
        g = int(g)
        pinfo = by_pgid.get(g)
        if not pinfo:
            missing_pgids.append(g)
            continue
        if pinfo["draft_round"] is None and pinfo["draft_pick"] is None and pinfo["draft_team_id"] is None:
            released_already_null += 1
            continue
        released_cleared += 1
        changes.append({
            "pid": pinfo["id"],
            "pgid": g,
            "full_name": pinfo.get("full_name"),
            "old": [pinfo["draft_round"], pinfo["draft_pick"], pinfo["draft_team_id"]],
            "new": [None, None, None],
        })
        if apply:
            cur.execute(
                "UPDATE players SET draft_round = NULL, draft_pick = NULL, draft_team_id = NULL WHERE id = %s",
                (pinfo["id"],),
            )

    return {
        "run_id": run_id,
        "season": season,
        "stage": stage,
        "applied": bool(apply),
        "updated": updated,
        "unchanged": unchanged,
        "released_cleared": released_cleared,
        "released_already_null": released_already_null,
        "missing_pgids": sorted(set(missing_pgids)),
        "missing_teams": sorted(set(missing_teams)),
        "changes": changes,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Replay UDFA redraft draft-fact sync for a WRITTEN run (N3).")
    ap.add_argument("--run-id", type=int, required=True, help="league_office_runs.id of the WRITTEN UDFA run")
    ap.add_argument("--db", default=None, help="PostgreSQL database name or DSN (defaults to DATABASE_URL)")
    ap.add_argument("--snapshot", default=None, help="Optional snapshot JSON path for team_index -> team_id mapping")
    ap.add_argument("--apply", action="store_true", help="Commit the updates (default is dry-run)")
    ap.add_argument(
        "--allow-real-db",
        default=None,
        metavar="DB_NAME",
        help="Required with --apply for non-mu_scratch_* databases; must equal current_database()",
    )
    args = ap.parse_args(argv)

    snapshot = None
    if args.snapshot:
        with open(args.snapshot) as fh:
            snapshot = json.load(fh)

    dsn = _resolve_dsn(args.db)
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            row = cur.fetchone()
            dbname = (row[0] if row and row[0] else None) or getattr(getattr(conn, "info", None), "dbname", None) or ""
            if (args.apply and not dbname.startswith("mu_scratch_")) or args.allow_real_db is not None:
                if args.allow_real_db != dbname:
                    print(
                        f"Refusing on {dbname!r}: --allow-real-db must equal {dbname!r} "
                        f"(only mu_scratch_* accepts --apply without it; got {args.allow_real_db!r}).",
                        file=sys.stderr,
                    )
                    conn.rollback()
                    return 2
            summary = repair_redraft_facts(cur, args.run_id, apply=args.apply, snapshot=snapshot)
        if args.apply:
            conn.commit()
        else:
            conn.rollback()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
