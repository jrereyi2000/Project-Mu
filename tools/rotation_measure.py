#!/usr/bin/env python3
"""Measure within-team RB share (rotation) for the simulated league against real NFL 2015-2025.

Report: docs/reference/RB_ROTATION_MEASURE.md (measurement only; no tuning, no engine behaviour).

    python3 -m tools.rotation_measure [--json PATH] [--md PATH] [--db madden_tune_rply]

Sources, exactly as stated in the report:
  Sim   Postgres `madden_tune_rply` (this box's docker `madden-db`): the P6-04 RPLY dress-rehearsal
        window, saves walked on the shipped `Mu Base` pack (p4-final supersim). Per-team numbers come
        from `player_stats` game lines (regular season only) joined to `games`, NOT from
        `season_stats`: `pipeline/load_save.py:1217-1223` overwrites a past season row's `team_id`
        with the player's team at the latest re-ingest, and the module docstring
        (`pipeline/load_save.py:24`) says a traded player's line is summed across teams, so the
        season table cannot attribute a team-season. `downs_played` comes from `game_stat_general`.
        Both are read-only SELECTs; no scratch database is created.
  Real  The same nflverse release `engines/tuning/targets.py` uses, from its on-disk cache:
        data/history/.cache/nflverse_stats_player_reg_<season>.csv (2015-2025), regular season,
        one row per player-season (`recent_team`, `position`, `carries`, `receptions`,
        `receiving_yards`). Nothing is downloaded.

Metric (per team-season, regular season):
  RB group   players whose most-played position for that team-season is HB/FB (sim: Madden's HB/FB;
             real: nflverse RB/FB/HB).
  RB1/RB2    the group's top two by the metric. Shares are of the team's RB group total:
             rush attempts, receptions, and (sim only) downs played.
  WR1        context row, share of the team's WR receiving yards.
  Team-seasons need >= MIN_RUSH RB rush attempts to count (all sim and real team-seasons clear it).

Percentiles use linear interpolation (the numpy default, as `engines.tuning.targets.percentile`).
"""
import argparse
import csv
import json
import os
import shutil
import subprocess

REAL_CACHE = os.path.join(os.path.dirname(__file__), "..", "data", "history", ".cache")
REAL_SEASONS = range(2015, 2026)
SIM_SEASONS = (2026, 2027, 2028)
MIN_RUSH = 100

REAL_RB = {"RB", "FB", "HB"}
SIM_RB = {"HB", "FB"}

SIM_SQL = """
WITH lines AS (
    SELECT g.season, ps.team_id, ps.player_id, ps.player_name, ps.position,
           sum(ps.rush_attempts) AS ra, sum(ps.receptions) AS rec, sum(ps.rec_yards) AS recy,
           count(*) AS games
      FROM player_stats ps
      JOIN games g ON g.id = ps.game_id
     WHERE g.game_type = 'REGULAR_SEASON' AND g.season IN ({seasons})
     GROUP BY 1, 2, 3, 4, 5
), downs AS (
    SELECT g.season, gs.team_id, gs.player_id, sum(gs.downs_played) AS dp
      FROM game_stat_general gs
      JOIN games g ON g.id = gs.game_id
     WHERE g.game_type = 'REGULAR_SEASON' AND g.season IN ({seasons})
     GROUP BY 1, 2, 3
)
SELECT l.season, t.abbreviation, l.player_id, l.player_name, l.position, l.ra, l.rec, l.recy,
       coalesce(d.dp, 0) AS dp, l.games
  FROM lines l
  JOIN teams t ON t.id = l.team_id
  LEFT JOIN downs d ON d.season = l.season AND d.team_id = l.team_id AND d.player_id = l.player_id
 ORDER BY l.season, t.abbreviation, l.player_id
"""


def _query_sim(db, container="madden-db"):
    """Rows of the sim game-line query, read-only, through psycopg or the dockerised psql."""
    sql = SIM_SQL.format(seasons=", ".join(str(s) for s in SIM_SEASONS))
    try:
        import psycopg  # type: ignore
    except ModuleNotFoundError:
        psycopg = None
    if psycopg is not None:
        dsn = os.environ.get("MU_ROTATION_DSN", f"host=localhost port=5432 dbname={db} "
                                                "user=postgres password=postgres")
        with psycopg.connect(dsn, options="-c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                return [tuple(r) for r in cur.fetchall()]
    if shutil.which("docker") is None:
        raise SystemExit("no psycopg and no docker: cannot read the sim database")
    out = subprocess.run(
        ["docker", "exec", container, "psql", "-U", "postgres", "-d", db, "-tA", "-F", "|", "-c", sql],
        check=True, capture_output=True, text=True,
    ).stdout
    rows = []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("|")
        rows.append((int(parts[0]), parts[1], int(parts[2]), parts[3], parts[4],
                     int(parts[5] or 0), int(parts[6] or 0), int(parts[7] or 0),
                     int(parts[8] or 0), int(parts[9] or 0)))
    return rows


def percentile(values, q):
    """Linear-interpolated percentile (numpy's default) of a list."""
    s = sorted(values)
    if not s:
        return None
    if len(s) == 1:
        return float(s[0])
    k = (len(s) - 1) * q
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def distribution(values):
    values = [v for v in values if v is not None]
    if not values:
        return None
    return {
        "n": len(values),
        "median": round(percentile(values, 0.5), 4),
        "p25": round(percentile(values, 0.25), 4),
        "p75": round(percentile(values, 0.75), 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "mean": round(sum(values) / len(values), 4),
    }


def _mode_position(rows):
    """{player: position with the most games} inside one team-season."""
    counts = {}
    for r in rows:
        counts.setdefault(r["player"], {})
        counts[r["player"]][r["position"]] = counts[r["player"]].get(r["position"], 0) + r["games"]
    return {p: max(c.items(), key=lambda kv: kv[1])[0] for p, c in counts.items()}


def team_season_shares(season, team, rows, rb_positions, has_downs):
    """One team-season -> shares, or None when the RB group has fewer than MIN_RUSH attempts."""
    mode = _mode_position(rows)
    rb = [r for r in rows if mode.get(r["player"]) in rb_positions]
    wr = [r for r in rows if mode.get(r["player"]) == "WR"]
    ra = sum(r["ra"] for r in rb)
    rec = sum(r["rec"] for r in rb)
    if ra < MIN_RUSH:
        return None
    ra_sorted = sorted(rb, key=lambda r: r["ra"], reverse=True)
    rec_sorted = sorted(rb, key=lambda r: r["rec"], reverse=True)
    top = lambda rs, k: rs[k] if len(rs) > k else None
    out = {
        "season": season,
        "team": team,
        "rb_rushes": ra,
        "rb_receptions": rec,
        "n_rb_group": len(rb),
        "n_rb_used": sum(1 for r in rb if r["ra"] > 0),
        "n_rb_50plus": sum(1 for r in rb if r["ra"] >= 50),
        "n_rb_rec_used": sum(1 for r in rb if r["rec"] > 0),
        "rb1_name": ra_sorted[0]["name"],
        "rb1_rushes": ra_sorted[0]["ra"],
        "rb1_rec_name": rec_sorted[0]["name"] if rec_sorted else None,
        "rb1_rush_share": ra_sorted[0]["ra"] / ra,
        "rb2_rush_share": (top(ra_sorted, 1) or {"ra": 0})["ra"] / ra,
        "top2_rush_share": (ra_sorted[0]["ra"] + (top(ra_sorted, 1) or {"ra": 0})["ra"]) / ra,
        "rb1_rec_share": (rec_sorted[0]["rec"] / rec) if rec else None,
        "rb2_rec_share": ((top(rec_sorted, 1) or {"rec": 0})["rec"] / rec) if rec else None,
        "top2_rec_share": ((rec_sorted[0]["rec"] + (top(rec_sorted, 1) or {"rec": 0})["rec"]) / rec)
                          if rec else None,
        "wr_rec_yards": sum(r["recy"] for r in wr),
        "wr1_rec_yards_share": (max((r["recy"] for r in wr), default=0) / sum(r["recy"] for r in wr))
                               if sum(r["recy"] for r in wr) else None,
    }
    if has_downs:
        dp = sum(r["dp"] for r in rb)
        dp_sorted = sorted(rb, key=lambda r: r["dp"], reverse=True)
        out["rb_downs"] = dp
        out["rb1_downs_share"] = (dp_sorted[0]["dp"] / dp) if dp else None
        out["top2_downs_share"] = ((dp_sorted[0]["dp"] + (top(dp_sorted, 1) or {"dp": 0})["dp"]) / dp) \
                                  if dp else None
    return out


def sim_team_seasons(db):
    raw = _query_sim(db)
    grouped = {}
    for season, team, player_id, name, position, ra, rec, recy, dp, games in raw:
        grouped.setdefault((season, team), []).append(
            {"player": player_id, "name": name, "position": position, "ra": ra, "rec": rec,
             "recy": recy, "dp": dp, "games": games})
    rows = []
    for (season, team), players in sorted(grouped.items()):
        share = team_season_shares(season, team, players, SIM_RB, has_downs=True)
        if share:
            rows.append(share)
    return rows


def real_team_seasons():
    rows = []
    for season in REAL_SEASONS:
        path = os.path.join(REAL_CACHE, f"nflverse_stats_player_reg_{season}.csv")
        grouped = {}
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                if (r.get("season_type") or "REG") not in ("REG", ""):
                    continue
                team = (r.get("recent_team") or "").strip()
                if not team or team in ("FA", "N/A"):
                    continue
                def num(key):
                    try:
                        return int(float(r.get(key) or 0))
                    except ValueError:
                        return 0
                grouped.setdefault((season, team), []).append(
                    {"player": r["player_id"], "name": r.get("player_display_name") or r["player_name"],
                     "position": r.get("position") or "", "ra": num("carries"),
                     "rec": num("receptions"), "recy": num("receiving_yards"), "dp": 0, "games": 1})
        for (s, team), players in sorted(grouped.items()):
            share = team_season_shares(s, team, players, REAL_RB, has_downs=False)
            if share:
                rows.append(share)
    return rows


KEYS = ("rb1_rush_share", "rb2_rush_share", "top2_rush_share",
        "rb1_rec_share", "rb2_rec_share", "top2_rec_share", "wr1_rec_yards_share")
SIM_ONLY = ("rb1_downs_share", "top2_downs_share")


def summarize(real, sim):
    out = {"real": {}, "sim": {}}
    for key in KEYS:
        out["real"][key] = distribution([r[key] for r in real])
        out["sim"][key] = distribution([r[key] for r in sim])
    for key in SIM_ONLY:
        out["sim"][key] = distribution([r.get(key) for r in sim])
    out["real"]["by_season"] = {
        str(s): {k: distribution([r[k] for r in real if r["season"] == s]) for k in KEYS}
        for s in sorted({r["season"] for r in real})
    }
    out["sim"]["by_season"] = {
        str(s): {k: distribution([r[k] for r in sim if r["season"] == s])
                 for k in KEYS + SIM_ONLY}
        for s in sorted({r["season"] for r in sim})
    }
    out["counts"] = {"real_team_seasons": len(real), "sim_team_seasons": len(sim),
                     "real_seasons": sorted({r["season"] for r in real}),
                     "sim_seasons": sorted({r["season"] for r in sim})}
    out["real"]["share_rb1_ge_80pct"] = round(
        sum(1 for r in real if r["rb1_rush_share"] >= 0.80) / len(real), 4)
    out["sim"]["share_rb1_ge_80pct"] = round(
        sum(1 for r in sim if r["rb1_rush_share"] >= 0.80) / len(sim), 4)
    out["real"]["share_top2_ge_95pct"] = round(
        sum(1 for r in real if r["top2_rush_share"] >= 0.95) / len(real), 4)
    out["sim"]["share_top2_ge_95pct"] = round(
        sum(1 for r in sim if r["top2_rush_share"] >= 0.95) / len(sim), 4)
    for key in ("n_rb_group", "n_rb_used", "n_rb_50plus", "n_rb_rec_used", "rb_rushes"):
        out["real"][key] = distribution([r[key] for r in real])
        out["sim"][key] = distribution([r[key] for r in sim])
    out["real"]["share_only_one_50plus"] = round(
        sum(1 for r in real if r["n_rb_50plus"] <= 1) / len(real), 4)
    out["sim"]["share_only_one_50plus"] = round(
        sum(1 for r in sim if r["n_rb_50plus"] <= 1) / len(sim), 4)
    out["sim"]["worst_rb1"] = [
        {k: r[k] for k in ("season", "team", "rb1_name", "rb1_rushes", "rb_rushes",
                           "rb1_rush_share", "top2_rush_share", "rb1_rec_share")}
        for r in sorted(sim, key=lambda r: r["rb1_rush_share"])[:10]
    ]
    out["sim"]["highest_rb1"] = [
        {k: r[k] for k in ("season", "team", "rb1_name", "rb1_rushes", "rb_rushes",
                           "rb1_rush_share", "top2_rush_share", "rb1_rec_share")}
        for r in sorted(sim, key=lambda r: r["rb1_rush_share"], reverse=True)[:10]
    ]
    return out


def fmt(value, digits=1):
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def markdown(summary):
    lines = ["| metric | real n | real median | real IQR | sim n | sim median | sim IQR |",
             "|---|---|---|---|---|---|---|"]
    labels = {
        "rb1_rush_share": "RB1 share of team RB rush attempts",
        "rb2_rush_share": "RB2 share of team RB rush attempts",
        "top2_rush_share": "top-2 share of team RB rush attempts",
        "rb1_rec_share": "RB1 share of team RB receptions",
        "rb2_rec_share": "RB2 share of team RB receptions",
        "top2_rec_share": "top-2 share of team RB receptions",
        "wr1_rec_yards_share": "WR1 share of team WR receiving yards",
        "rb1_downs_share": "RB1 share of team RB downs played (sim only)",
        "top2_downs_share": "top-2 share of team RB downs played (sim only)",
    }
    for key, label in labels.items():
        r = summary["real"].get(key)
        s = summary["sim"].get(key)
        r_med = fmt(r["median"]) if r else "—"
        r_iqr = f"{fmt(r['p25'])} – {fmt(r['p75'])}" if r else "—"
        s_med = fmt(s["median"]) if s else "—"
        s_iqr = f"{fmt(s['p25'])} – {fmt(s['p75'])}" if s else "—"
        lines.append(f"| {label} | {r['n'] if r else 0} | {r_med} | {r_iqr} | "
                     f"{s['n'] if s else 0} | {s_med} | {s_iqr} |")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default="madden_tune_rply", help="sim Postgres database (read-only)")
    ap.add_argument("--container", default="madden-db", help="docker container holding that database")
    ap.add_argument("--json", help="write the full measurement as JSON here")
    ap.add_argument("--md", help="write the Markdown summary tables here")
    args = ap.parse_args(argv)

    real = real_team_seasons()
    sim = sim_team_seasons(args.db)
    summary = summarize(real, sim)

    print(json.dumps(summary, indent=2))
    if args.json:
        with open(args.json, "w") as f:
            json.dump({"summary": summary, "real": real, "sim": sim}, f, indent=2)
    if args.md:
        with open(args.md, "w") as f:
            f.write(markdown(summary) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
