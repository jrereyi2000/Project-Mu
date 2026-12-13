"""Read-only A5 mover decomposition: prints the table published in
`docs/reference/A4_OFFSEASON_GENERATION.md` §6a.

M-4761 F4: the published mover table could not be reproduced from the saved evidence scripts (the SQL lived
only in a session log). This script is that query, committed, so the table prints from the repository.

A5 counts a player once per pair when he has a team and >= 8 games in both seasons (M-3321's last in-season
team). Each mover is then attributed to the Mu record that explains the move, in this order:

  * Mu signing -> new team: a `sign` edit in `league_office_runs` whose destination team is the player's new
    team, written in the pair's run season or earlier (`season <= hi`). The edits carry Madden's TeamIndex, so
    the index is mapped through the save snapshot's own team list when one is on disk, else through Madden
    27's fixed Teams-table order (constant below). SEE the script's note on that map.
  * Mu trade: any `TRADED` row in `transactions` inside the pair window (season lo..hi), any direction, among
    movers who were not signed to their new team. A trade only counts in the window because a move between
    the lo and hi teams is caused by a deal made in one of those two league years.
  * Madden / no record: everything else (Madden's own CPU movement).

Expected output on `madden_tune_rply` (M-4761, M-4765):

    2026 -> 2027   eligible 1,172   movers 255   rate 21.8%   sign 163  trade 37  madden 55
    2027 -> 2028   eligible 1,232   movers 174   rate 14.1%   sign 109  trade 26  madden 39

The contract-status table in the same section (established players still expiring, 619 -> 338) is audit-cp's
recount at the RE-SIGN stop (M-4761) and is not printed here.

Read-only by construction: the connection asks PostgreSQL for a read-only transaction.

Usage:
    python3 tests/a5_mover_table.py --db madden_tune_rply
    python3 tests/a5_mover_table.py --db madden_tune_rply --pairs 2026-2027,2027-2028 --json
    python3 tests/a5_mover_table.py --db madden_tune_rply --snapshot data/tuning/seasons/RPLY/stop_03/post_ingest_snapshot.json
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import psycopg  # noqa: E402

from engines.tuning import decision_compare as dc  # noqa: E402
from pipeline.load_save import TEAM_ABBR_ALIASES  # noqa: E402

# Madden 27's Teams-table order (TeamIndex -> short name), as the save reader reports it. It is the game's
# table order, not the database's; `team_index_map` prefers a save snapshot when one is on disk and only falls
# back to this constant.
MADDEN_27_TEAM_ORDER = (
    ("CHI", 0), ("CIN", 1), ("BUF", 2), ("DEN", 3), ("CLE", 4), ("TB", 5), ("AZ", 6), ("LAC", 7),
    ("KC", 8), ("IND", 9), ("DAL", 10), ("MIA", 11), ("PHI", 12), ("ATL", 13), ("SF", 14), ("NYG", 15),
    ("JAX", 16), ("NYJ", 17), ("DET", 18), ("GB", 19), ("CAR", 20), ("NE", 21), ("LV", 22), ("LAR", 23),
    ("BAL", 24), ("WAS", 25), ("NO", 26), ("SEA", 27), ("PIT", 28), ("TEN", 29), ("MIN", 30), ("HOU", 31),
)


def connect(db: str) -> psycopg.Connection:
    dsn = f"host={os.environ.get('PGHOST', 'localhost')} dbname={db} user=postgres password=postgres"
    return psycopg.connect(dsn, options="-c default_transaction_read_only=on")


def team_index_map(cur, snapshot: str | None) -> tuple[dict[int, int], str]:
    """TeamIndex -> teams.id, from the given snapshot or the first one found under data/tuning/seasons/."""
    cur.execute("SELECT abbreviation, id FROM teams")
    by_abbr = {a: i for a, i in cur.fetchall() if a}
    candidates = [snapshot] if snapshot else sorted(
        glob.glob(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "data", "tuning", "seasons", "*", "stop_*", "post_ingest_snapshot.json")))
    for path in candidates:
        if not path or not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as fh:
            snap = json.load(fh)
        out = {}
        for t in snap.get("teams", []):
            abbr = TEAM_ABBR_ALIASES.get(t.get("short_name"), t.get("short_name"))
            if t.get("team_index") is not None and abbr in by_abbr:
                out[int(t["team_index"])] = by_abbr[abbr]
        if len(out) == 32:
            return out, path
    return {i: by_abbr[TEAM_ABBR_ALIASES.get(a, a)] for a, i in MADDEN_27_TEAM_ORDER
            if TEAM_ABBR_ALIASES.get(a, a) in by_abbr}, "Madden 27 Teams-table order (constant)"


def player_ids(cur) -> tuple[dict[int, int], dict[int, str]]:
    cur.execute("SELECT id, madden_pgid FROM players WHERE madden_pgid IS NOT NULL")
    rows = cur.fetchall()
    return {pg: i for i, pg in rows}, {i: pg for i, pg in rows}


def read_inputs(cur, pg2id):
    cur.execute("SELECT season, edits FROM league_office_runs")
    signs = collections.defaultdict(list)
    for season, edits in cur.fetchall():
        for s in (edits or {}).get("sign") or []:
            signs[pg2id.get(s.get("pgid"))].append((season, s.get("team_index")))
    cur.execute("SELECT player_id, season FROM transactions WHERE type = 'TRADED'")
    trades = collections.defaultdict(set)
    for pid, season in cur.fetchall():
        trades[pid].add(season)
    return signs, trades


def mover_rows(cur, lo: int, hi: int):
    rows = dc.read_games_played(cur, [lo, hi])
    by = collections.defaultdict(dict)
    for pid, season, team, games, _rating, _role, _dr in rows:
        by[pid][season] = (team, games or 0)
    eligible = 0
    movers = []
    for pid, seasons in by.items():
        a, b = seasons.get(lo), seasons.get(hi)
        if not a or not b:
            continue
        (team_lo, games_lo), (team_hi, games_hi) = a, b
        if games_lo >= 8 and games_hi >= 8 and team_lo and team_hi:
            eligible += 1
            if team_lo != team_hi:
                movers.append((pid, team_lo, team_hi))
    return eligible, movers


def decompose(cur, lo: int, hi: int, team_map, pg2id):
    eligible, movers = mover_rows(cur, lo, hi)
    signs, trades = read_inputs(cur, pg2id)
    kinds = collections.Counter()
    for pid, _team_lo, team_hi in movers:
        signed_to_new = any(season is not None and season <= hi and team_map.get(idx) == team_hi
                            for season, idx in signs.get(pid, []))
        traded_in_window = any(lo <= season <= hi for season in trades.get(pid, ()))
        if signed_to_new:
            kinds["sign"] += 1
        elif traded_in_window:
            kinds["trade"] += 1
        else:
            kinds["madden"] += 1
    return {
        "lo": lo,
        "hi": hi,
        "eligible": eligible,
        "movers": len(movers),
        "rate": round(100.0 * len(movers) / eligible, 1) if eligible else 0.0,
        "sign": kinds["sign"],
        "trade": kinds["trade"],
        "madden": kinds["madden"],
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", required=True, help="evidence database, read-only (for example madden_tune_rply)")
    ap.add_argument("--pairs", default="2026-2027,2027-2028",
                    help="comma list of lo-hi pairs (default 2026-2027,2027-2028)")
    ap.add_argument("--snapshot", help="save snapshot holding the TeamIndex map (default: first found)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of the table")
    args = ap.parse_args(argv)

    pairs = []
    for spec in args.pairs.split(","):
        lo, hi = spec.strip().split("-")
        pairs.append((int(lo), int(hi)))

    conn = connect(args.db)
    try:
        cur = conn.cursor()
        team_map, source = team_index_map(cur, args.snapshot)
        pg2id, _ = player_ids(cur)
        out = [decompose(cur, lo, hi, team_map, pg2id) for lo, hi in pairs]
    finally:
        conn.close()

    if args.json:
        print(json.dumps({"db": args.db, "team_index_map": source, "pairs": out}, indent=1))
        return 0

    print(f"db {args.db}; TeamIndex map: {source}")
    print(f"{'pair':>11}  {'eligible':>8}  {'movers':>6}  {'rate':>6}  {'sign':>5}  {'trade':>5}  {'madden':>6}")
    for r in out:
        print(f"{r['lo']:>4}->{r['hi']:<4}  {r['eligible']:>8,}  {r['movers']:>6,}  {r['rate']:>5.1f}%"
              f"  {r['sign']:>5}  {r['trade']:>5}  {r['madden']:>6}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
