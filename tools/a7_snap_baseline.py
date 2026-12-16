"""Real snap-count baseline for the A7 rookie-usage question (offline, read-only).

Report-only diagnostic for HANDOFF M-5053 (builder-241). It showed the old A7 real baseline
(nflverse `stats_player_reg_<season>.csv` `games`: n=2,326, median 9, 8+ 55.8%, 12+ 36.4%)
was nflfastR's stat-week count, not games appeared in. `decision_targets.py` now builds the
A7 target from PFR snap-count games (M-5064, source pfr_snap_counts: n=2,326, median 13,
8+ 69.1%, 12+ 54.4%), and this tool's `targets_check` verifies that target against the same
cached snap counts when its source is `pfr_snap_counts`. It downloads nflverse's PFR
snap-count release (2015-2025) into the same git-ignored cache `engines/tuning/targets.py` /
`decision_targets.py` use (`data/history/.cache`, names `nflverse_snap_counts_<season>.csv`)
and builds the real usage baseline:

  * games from PFR snap rows (distinct REG games with any snap) vs the A7 `stats_player_reg`
    games field;
  * snaps per game = offense_snaps + defense_snaps (primary), special teams (st_snaps) reported
    separately; total incl ST reported as a sensitivity;
  * meaningful games at snaps >= 10 (primary, mirrors the builder-240 Mu companion's
    downs_played >= 10; both per-game distributions have p25 ~5-6 and median ~18-22) and at a
    share of the team's offensive/defensive snaps >= 15% (~10 of ~66 side snaps per team-game;
    share >= 10% reported as a looser sensitivity);
  * mean snaps per game, 8+/12+ meaningful shares (zero-game rookies count as 0, the companion's
    denominator), share of 12+ game rookies with <100 offensive/defensive snaps (and <100 incl ST);
  * special teams-only appearances and ST snaps per game.

The Mu side is read read-only from a tuning database (default `madden_tune_fatwindc`) with the
same cohort and definitions as `engines/tuning/decision_compare.py`'s A7 companion: A7 games,
season_stat_general.downs_played, per-game game_stat_general downs >= 10 meaningful games,
mean downs per game, and 12+ game rookies with <100 season downs, for the 2027 class, the 2028
class and pooled 2027+2028. No engine, constant, frozen.json or database write.

Usage:
  .venv/bin/python -m tools.a7_snap_baseline [--db madden_tune_fatwindc]
      [--container madden-db] [--dsn DSN] [--seasons 2015-2025] [--mu-seasons 2027,2028]
      [--history-cache data/history/.cache] [--targets data/tuning/decision_targets.json]
      [--refresh] [--json PATH] [--md PATH]

Plain `python3` works too when `.venv` is absent: without psycopg the DB wrapper falls back to
`docker exec madden-db psql` (tools/rookie_usage_diagnosis.DB). `--no-download` refuses to fetch a
missing cache file.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
import urllib.request
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.rookie_usage_diagnosis import DB, group_of as mu_group_of

NFLVERSE = "https://github.com/nflverse/nflverse-data/releases/download"
DEFAULT_CACHE = os.path.join(ROOT, "data/history/.cache")
DEFAULT_TARGETS = os.path.join(ROOT, "data/tuning/decision_targets.json")
DEFAULT_DB = "madden_tune_fatwindc"
DEFAULT_CONTAINER = "madden-db"
DEFAULT_SEASONS = tuple(range(2015, 2026))
DEFAULT_MU_SEASONS = (2027, 2028)
GROUP_ORDER = ("QB", "RB", "WR", "TE", "DL", "LB", "DB", "K", "P")

# Same nflverse position -> group map as engines/tuning/decision_targets.GROUPS.
REAL_GROUPS = {
    "QB": {"QB"}, "RB": {"RB", "FB"}, "WR": {"WR"}, "TE": {"TE"},
    "OL": {"OT", "T", "OG", "G", "C", "OL"},
    "DL": {"DE", "DT", "NT", "DL"},
    "LB": {"LB", "OLB", "ILB", "MLB"},
    "DB": {"CB", "S", "SAF", "FS", "SS", "DB"},
    "K": {"K"}, "P": {"P"},
}

SNAP_MIN = 10                 # meaningful game: offense_snaps + defense_snaps >= 10
SNAP_SHARE_PRIMARY = 0.15     # ~10 of ~66 team side snaps per game
SNAP_SHARE_LOOSE = 0.10
LOW_SNAPS = 100               # season off+def snaps (or Mu downs) under 100
MU_MEANINGFUL_DOWNS = 10      # matches decision_compare.ROOKIE_MEANINGFUL_DOWNS


def real_group_of(position):
    p = str(position or "").upper().strip()
    for grp, members in REAL_GROUPS.items():
        if p in members:
            return grp
    return None


def _num(x):
    try:
        return float(x) if x not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


def median(values):
    vals = [v for v in values if v is not None]
    return float(statistics.median(vals)) if vals else None


def mean(values):
    vals = [float(v) for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def share(values, predicate):
    vals = list(values)
    return sum(1 for v in vals if predicate(v)) / len(vals) if vals else None


def quantile(values, q):
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    k = (len(vals) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def fmt_num(v, digits=1):
    if v is None:
        return "—"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return f"{v:.{digits}f}"


def fmt_med(v):
    if v is None:
        return "—"
    if isinstance(v, float) and abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.1f}"


def fmt_pct(v, digits=1):
    return "—" if v is None else f"{100.0 * v:.{digits}f}%"


def md_table(headers, rows):
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        out.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(out)


# ------------------------------------------------------------------ nflverse cache / real cohort

def _snap_cache(cache_dir, season, refresh=False, download=True):
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"nflverse_snap_counts_{season}.csv")
    if refresh or not os.path.exists(path):
        if not download:
            raise SystemExit(f"missing cache file {path} (without --no-download it is fetched)")
        url = f"{NFLVERSE}/snap_counts/snap_counts_{season}.csv"
        req = urllib.request.Request(url, headers={"User-Agent": "project-mu-a7-snap-baseline"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
        with open(path, "wb") as fh:
            fh.write(data)
    return path


def load_real_cohort(cache_dir, seasons, refresh=False, download=True):
    """Drafted skill picks 2015-2025, matching decision_targets.rookie_usage's cohort (n=2,326).

    Drafts: nflverse_draft_picks.csv (keyed by linked gsis_id like decision_targets' `drafted`
    dict); position from the pick or players.csv; group_of not None/OL and round 1-7. Games:
    nflverse_stats_player_reg_<season>.csv `games`, max per player-season (the existing A7 source).
    """
    players = {}
    with open(os.path.join(cache_dir, "nflverse_players.csv"), encoding="utf-8", errors="replace") as fh:
        for r in csv.DictReader(fh):
            gid = r.get("gsis_id")
            if gid:
                players[gid] = {"position": r.get("position"), "pfr": r.get("pfr_id"),
                                "name": r.get("display_name")}
    picks = {}
    with open(os.path.join(cache_dir, "nflverse_draft_picks.csv"),
              encoding="utf-8", errors="replace") as fh:
        for r in csv.DictReader(fh):
            gid = r.get("gsis_id")
            if not gid:
                continue
            try:
                season = int(float(r["season"])) if r.get("season") else None
                rnd = int(float(r["round"])) if r.get("round") else None
            except ValueError:
                continue
            if season is None:
                continue
            pos = r.get("position") or (players.get(gid) or {}).get("position")
            picks[gid] = {
                "id": gid, "season": season, "round": rnd, "position": pos,
                "group": real_group_of(pos),
                "pfr": (players.get(gid) or {}).get("pfr") or r.get("pfr_player_id"),
                "name": r.get("pfr_player_name") or (players.get(gid) or {}).get("name"),
            }
    per_season = {}
    for s in seasons:
        path = os.path.join(cache_dir, f"nflverse_stats_player_reg_{s}.csv")
        d = {}
        with open(path, encoding="utf-8", errors="replace") as fh:
            for r in csv.DictReader(fh):
                gid = r.get("player_id")
                if not gid:
                    continue
                try:
                    g = int(float(r["games"])) if r.get("games") else 0
                except ValueError:
                    g = 0
                prev = d.get(gid)
                d[gid] = (r.get("recent_team") or (prev[0] if prev else None),
                          max(g, prev[1] if prev else 0))
        per_season[s] = d
    rows = []
    for gid, rec in picks.items():
        s = rec["season"]
        if s not in seasons or rec["group"] in (None, "OL"):
            continue
        if rec["round"] not in range(1, 8):
            continue
        tm = per_season.get(s) or {}
        games = tm[gid][1] if gid in tm else 0
        rows.append(dict(rec, stats_games=games))
    return rows


def load_snap_counts(cache_dir, seasons, refresh=False, download=True):
    """{(pfr_id, season): [REG snap rows with any nonzero snap]} plus team side snaps."""
    snaps = defaultdict(list)
    allzero = 0
    team_snaps = {}
    for s in seasons:
        path = _snap_cache(cache_dir, s, refresh=refresh, download=download)
        with open(path, encoding="utf-8", errors="replace") as fh:
            for r in csv.DictReader(fh):
                if r.get("game_type") != "REG":
                    continue
                off, deff, st = (_num(r.get("offense_snaps")), _num(r.get("defense_snaps")),
                                 _num(r.get("st_snaps")))
                key = (r["game_id"], r.get("team"))
                ts = team_snaps.setdefault(key, {"off": 0.0, "def": 0.0})
                ts["off"] = max(ts["off"], off)
                ts["def"] = max(ts["def"], deff)
                pfr = r.get("pfr_player_id")
                if not pfr:
                    continue
                if off + deff + st <= 0:
                    allzero += 1
                    continue
                snaps[(pfr, int(r["season"]) if r.get("season") else s)].append(r)
    return snaps, team_snaps, allzero


def attach_real_snaps(cohort, snaps):
    rows = []
    for c in cohort:
        rs = snaps.get((c.get("pfr"), c["season"]), [])
        games = set()
        off = deff = st = 0.0
        mg10 = mg15 = mg_s10 = mg_s15 = mg_total10 = 0
        st_only = 0
        for r in rs:
            o = _num(r.get("offense_snaps")) + _num(r.get("defense_snaps"))
            s = _num(r.get("st_snaps"))
            games.add(r["game_id"])
            off += _num(r.get("offense_snaps"))
            deff += _num(r.get("defense_snaps"))
            st += s
            if o >= SNAP_MIN:
                mg10 += 1
            if o >= 15:
                mg15 += 1
            if o + s >= SNAP_MIN:
                mg_total10 += 1
            sh = _num(r.get("offense_pct")) + _num(r.get("defense_pct"))
            if sh >= SNAP_SHARE_LOOSE:
                mg_s10 += 1
            if sh >= SNAP_SHARE_PRIMARY:
                mg_s15 += 1
            if o == 0 and s > 0:
                st_only += 1
        od = off + deff
        sg = len(games)
        rows.append(dict(
            c, snap_games=sg, off=off, deff=deff, offdef=od, st=st, total=od + st,
            mg10=mg10, mg15=mg15, mg_total10=mg_total10, mg_s10=mg_s10, mg_s15=mg_s15,
            st_only=st_only,
            offdef_pg=(od / sg if sg else 0.0), st_pg=(st / sg if sg else 0.0),
            total_pg=((od + st) / sg if sg else 0.0),
        ))
    return rows


def summary(games):
    games = [int(g or 0) for g in games]
    return {
        "n": len(games), "median": median(games), "mean": round(mean(games), 2) if games else None,
        "zero_n": sum(1 for g in games if g == 0), "share_zero": share(games, lambda x: x == 0),
        "share_8plus": share(games, lambda x: x >= 8), "share_12plus": share(games, lambda x: x >= 12),
        "share_16plus": share(games, lambda x: x >= 16),
    }


def meaningful_summary(rows, field):
    vals = [r[field] for r in rows]
    return {
        "n": len(vals), "mean": round(mean(vals), 2) if vals else None,
        "n_8plus": sum(1 for v in vals if v >= 8), "share_8plus": share(vals, lambda x: x >= 8),
        "n_12plus": sum(1 for v in vals if v >= 12), "share_12plus": share(vals, lambda x: x >= 12),
    }


def by_group_rows(rows):
    out = []
    n = len(rows)
    for g in GROUP_ORDER:
        sub = [r for r in rows if r["group"] == g]
        if not sub:
            continue
        t12 = [r for r in sub if r["snap_games"] >= 12]
        out.append({
            "group": g, "n": len(sub), "share": len(sub) / n,
            "stat_median": median([r["stats_games"] for r in sub]),
            "snap_median": median([r["snap_games"] for r in sub]),
            "snap_8plus": share([r["snap_games"] for r in sub], lambda x: x >= 8),
            "snap_12plus": share([r["snap_games"] for r in sub], lambda x: x >= 12),
            "mg10_8plus": share([r["mg10"] for r in sub], lambda x: x >= 8),
            "mg10_12plus": share([r["mg10"] for r in sub], lambda x: x >= 12),
            "median_offdef_pg": median([r["offdef_pg"] for r in sub if r["snap_games"]]),
            "offdef_under_100_12plus": (share([r["offdef"] for r in t12], lambda x: x < LOW_SNAPS)
                                        if t12 else None),
        })
    return out


def by_round_rows(rows):
    out = []
    for label, fn in ([(f"R{i}", (lambda r, i=i: r["round"] == i)) for i in range(1, 8)]
                      + [("R1-2", lambda r: r["round"] <= 2), ("R3", lambda r: r["round"] == 3),
                         ("R4-7", lambda r: r["round"] >= 4)]):
        sub = [r for r in rows if fn(r)]
        if not sub:
            continue
        t12 = [r for r in sub if r["snap_games"] >= 12]
        out.append({
            "round": label, "n": len(sub),
            "stat_median": median([r["stats_games"] for r in sub]),
            "stat_12plus": share([r["stats_games"] for r in sub], lambda x: x >= 12),
            "snap_median": median([r["snap_games"] for r in sub]),
            "snap_8plus": share([r["snap_games"] for r in sub], lambda x: x >= 8),
            "snap_12plus": share([r["snap_games"] for r in sub], lambda x: x >= 12),
            "mg10_8plus": share([r["mg10"] for r in sub], lambda x: x >= 8),
            "mg10_12plus": share([r["mg10"] for r in sub], lambda x: x >= 12),
            "median_offdef_pg": median([r["offdef_pg"] for r in sub if r["snap_games"]]),
            "offdef_under_100_12plus": (share([r["offdef"] for r in t12], lambda x: x < LOW_SNAPS)
                                        if t12 else None),
        })
    return out


def real_metrics(rows, snaps, team_snaps, allzero, seasons):
    n = len(rows)
    played = [r for r in rows if r["snap_games"] > 0]
    nokp = [r for r in rows if r["group"] not in ("K", "P")]
    t12_snap = [r for r in rows if r["snap_games"] >= 12]
    t12_stat = [r for r in rows if r["stats_games"] >= 12]
    lower = sum(1 for r in rows if r["stats_games"] < r["snap_games"])
    equal = sum(1 for r in rows if r["stats_games"] == r["snap_games"])
    higher = sum(1 for r in rows if r["stats_games"] > r["snap_games"])
    nokp_lower = sum(1 for r in nokp if r["stats_games"] < r["snap_games"])
    nokp_equal = sum(1 for r in nokp if r["stats_games"] == r["snap_games"])
    nokp_higher = sum(1 for r in nokp if r["stats_games"] > r["snap_games"])
    game_od, game_tot, game_st = [], [], []
    for r in rows:
        rs = snaps.get((r.get("pfr"), r["season"]), [])
        for x in rs:
            o = _num(x.get("offense_snaps")) + _num(x.get("defense_snaps"))
            s = _num(x.get("st_snaps"))
            game_od.append(o)
            game_tot.append(o + s)
            game_st.append(s)
    missing = [r for r in rows if not snaps.get((r.get("pfr"), r["season"]))]
    team_off = [v["off"] for v in team_snaps.values() if v["off"] > 0]
    team_def = [v["def"] for v in team_snaps.values() if v["def"] > 0]
    return {
        "cohort": {
            "seasons": list(seasons), "n": n, "linked_pfr": sum(1 for r in rows if r.get("pfr")),
            "missing_snap_rows": len(missing),
            "missing_snap_rows_with_games": sum(1 for r in missing if r["stats_games"] > 0),
            "zero_stat_games_with_snap_rows": sum(1 for r in rows
                                                  if r["stats_games"] == 0 and r["snap_games"] > 0),
            "stat_games_without_snap_rows": sum(1 for r in rows
                                                if r["stats_games"] > 0 and r["snap_games"] == 0),
            "allzero_snap_rows_ignored": allzero,
            "stat_games_lower_than_snap": lower, "stat_games_equal_snap": equal,
            "stat_games_higher_than_snap": higher,
            "non_kp_n": len(nokp), "non_kp_lower": nokp_lower,
            "non_kp_equal": nokp_equal, "non_kp_higher": nokp_higher,
            "n_with_snap_games": len(played),
        },
        "games": {
            "stat_games": summary([r["stats_games"] for r in rows]),
            "snap_games": summary([r["snap_games"] for r in rows]),
            "non_kp_stat_games": summary([r["stats_games"] for r in nokp]),
            "non_kp_snap_games": summary([r["snap_games"] for r in nokp]),
        },
        "meaningful": {
            "snaps_ge_10": meaningful_summary(rows, "mg10"),
            "share_ge_15pct": meaningful_summary(rows, "mg_s15"),
            "share_ge_10pct": meaningful_summary(rows, "mg_s10"),
            "snaps_ge_15": meaningful_summary(rows, "mg15"),
            "total_snaps_ge_10": meaningful_summary(rows, "mg_total10"),
            "non_kp_snaps_ge_10": meaningful_summary(nokp, "mg10"),
        },
        "usage": {
            "n_snap_played": len(played),
            "mean_offdef_per_game": mean([r["offdef_pg"] for r in played]),
            "median_offdef_per_game": median([r["offdef_pg"] for r in played]),
            "mean_st_per_game": mean([r["st_pg"] for r in played]),
            "mean_total_per_game": mean([r["total_pg"] for r in played]),
            "median_season_offdef_snaps": median([r["offdef"] for r in rows]),
            "median_season_offdef_snaps_played": median([r["offdef"] for r in played]),
            "per_game_offdef": {"p25": quantile(game_od, 0.25), "median": median(game_od),
                                "p75": quantile(game_od, 0.75), "mean": mean(game_od)},
            "per_game_total": {"p25": quantile(game_tot, 0.25), "median": median(game_tot),
                               "p75": quantile(game_tot, 0.75), "mean": mean(game_tot)},
            "per_game_st": {"p25": quantile(game_st, 0.25), "median": median(game_st),
                            "p75": quantile(game_st, 0.75), "mean": mean(game_st)},
            "team_offense_snaps_per_game": {"n": len(team_off), "mean": mean(team_off),
                                            "median": median(team_off)},
            "team_defense_snaps_per_game": {"n": len(team_def), "mean": mean(team_def),
                                            "median": median(team_def)},
        },
        "low_snaps": {
            "snap_12plus_n": len(t12_snap),
            "snap_12plus_offdef_under_100_n": sum(1 for r in t12_snap if r["offdef"] < LOW_SNAPS),
            "snap_12plus_offdef_under_100_share": share([r["offdef"] for r in t12_snap],
                                                        lambda x: x < LOW_SNAPS),
            "snap_12plus_total_under_100_n": sum(1 for r in t12_snap if r["total"] < LOW_SNAPS),
            "snap_12plus_total_under_100_share": share([r["total"] for r in t12_snap],
                                                       lambda x: x < LOW_SNAPS),
            "stat_12plus_n": len(t12_stat),
            "stat_12plus_offdef_under_100_share": share([r["offdef"] for r in t12_stat],
                                                        lambda x: x < LOW_SNAPS),
        },
        "special_teams": {
            "st_only_games": sum(r["st_only"] for r in rows),
            "players_with_st_only_game": sum(1 for r in rows if r["st_only"] > 0),
            "st_12plus_low_offdef_n": sum(1 for r in t12_snap if r["offdef"] < LOW_SNAPS),
            "st_12plus_low_offdef_with_st": sum(1 for r in t12_snap
                                                if r["offdef"] < LOW_SNAPS and r["st"] > 0),
        },
        "by_group": by_group_rows(rows),
        "by_round": by_round_rows(rows),
    }


# ------------------------------------------------------------------ Mu (read-only)

def load_mu(db, seasons):
    season_sql = ", ".join(str(int(s)) for s in seasons)
    cohort = db.query(f"""
        SELECT dp.player_id, dp.draft_season, dp.actual_round, dp.position,
               COALESCE(g.games_played, pg.games, 0) AS games,
               g.games_played AS ssg_games, g.downs_played, g.games_started,
               pg2.downs AS pg_downs, pg2.starts AS pg_starts,
               pg2.meaningful_games AS pg_meaningful, pg2.pg_games AS pg_games
          FROM draft_prospects dp
          LEFT JOIN season_stat_general g
                 ON g.player_id = dp.player_id AND g.season = dp.draft_season
          LEFT JOIN (SELECT pst.player_id, gm.season, count(DISTINCT pst.game_id) AS games
                       FROM player_stats pst JOIN games gm ON gm.id = pst.game_id
                      GROUP BY 1, 2) pg
                 ON pg.player_id = dp.player_id AND pg.season = dp.draft_season
          LEFT JOIN (SELECT gsg.player_id, gm.season,
                            sum(COALESCE(gsg.downs_played, 0)) AS downs,
                            count(*) FILTER (WHERE COALESCE(gsg.games_started, 0) > 0) AS starts,
                            count(*) FILTER (WHERE COALESCE(gsg.downs_played, 0) >= {MU_MEANINGFUL_DOWNS}) AS meaningful_games,
                            count(*) AS pg_games
                       FROM game_stat_general gsg JOIN games gm ON gm.id = gsg.game_id
                      WHERE gm.status = 'COMPLETED' AND gm.game_type = 'REGULAR_SEASON'
                        AND gm.season IN ({season_sql})
                      GROUP BY 1, 2) pg2
                 ON pg2.player_id = dp.player_id AND pg2.season = dp.draft_season
         WHERE dp.player_id IS NOT NULL AND dp.actual_pick IS NOT NULL
           AND dp.draft_season IN ({season_sql})
         ORDER BY dp.draft_season, dp.actual_pick
    """)
    cohort = [r for r in cohort
              if str(r["actual_round"] if r["actual_round"] is not None else "").strip()
              in {str(i) for i in range(1, 8)}
              and mu_group_of(r["position"]) not in (None, "OL")]
    per_game = db.query(f"""
        SELECT gm.season, gm.week, gsg.player_id, gsg.downs_played
          FROM game_stat_general gsg JOIN games gm ON gm.id = gsg.game_id
         WHERE gm.status = 'COMPLETED' AND gm.game_type = 'REGULAR_SEASON'
           AND gm.season IN ({season_sql})
    """)
    weekly = defaultdict(dict)
    for r in per_game:
        weekly[(r["season"], r["player_id"])][r["week"]] = r["downs_played"] or 0
    rows = []
    for r in cohort:
        key = (r["draft_season"], r["player_id"])
        wd = weekly.get(key, {})
        downs = r["downs_played"] if r["downs_played"] is not None else (r["pg_downs"] or 0)
        starts = r["games_started"] if r["games_started"] is not None else (r["pg_starts"] or 0)
        rows.append({
            "player_id": r["player_id"], "draft_season": r["draft_season"],
            "round": int(float(r["actual_round"])), "position": r["position"],
            "group": mu_group_of(r["position"]), "games": r["games"] or 0,
            "downs": downs, "games_started": starts,
            "meaningful_games": sum(1 for v in wd.values() if v >= MU_MEANINGFUL_DOWNS),
            "pg_games": len(wd), "pg_downs": list(wd.values()),
        })
    return rows


def mu_metrics(rows, label):
    n = len(rows)
    games = [r["games"] for r in rows]
    downs = [r["downs"] for r in rows]
    mg = [r["meaningful_games"] for r in rows]
    played = [r for r in rows if r["games"] > 0]
    downs_pg = [r["downs"] / r["games"] for r in played]
    t12 = [r for r in rows if r["games"] >= 12]
    per_game = [d for r in rows for d in r["pg_downs"]]
    by_round = []
    for lab, fn in ([(f"R{i}", (lambda r, i=i: r["round"] == i)) for i in range(1, 8)]
                    + [("R1-2", lambda r: r["round"] <= 2), ("R3", lambda r: r["round"] == 3),
                       ("R4-7", lambda r: r["round"] >= 4)]):
        sub = [r for r in rows if fn(r)]
        if not sub:
            continue
        t12s = [r for r in sub if r["games"] >= 12]
        by_round.append({
            "round": lab, "n": len(sub),
            "games_median": median([r["games"] for r in sub]),
            "games_8plus": share([r["games"] for r in sub], lambda x: x >= 8),
            "games_12plus": share([r["games"] for r in sub], lambda x: x >= 12),
            "mg10_8plus": share([r["meaningful_games"] for r in sub], lambda x: x >= 8),
            "mg10_12plus": share([r["meaningful_games"] for r in sub], lambda x: x >= 12),
            "offdef_under_100_12plus": (share([r["downs"] for r in t12s], lambda x: x < LOW_SNAPS)
                                        if t12s else None),
        })
    return {
        "label": label, "n": n, "games": summary(games),
        "mean_downs": round(mean(downs), 1), "median_downs": median(downs),
        "meaningful_ge_10": meaningful_summary(
            [{"mg": r["meaningful_games"]} for r in rows], "mg"),
        "mean_downs_per_game": round(mean(downs_pg), 2) if downs_pg else None,
        "median_downs_per_game": median(downs_pg),
        "games_12plus_n": len(t12),
        "games_12plus_under_100_downs_n": sum(1 for r in t12 if r["downs"] < LOW_SNAPS),
        "games_12plus_under_100_downs_share": share([r["downs"] for r in t12],
                                                    lambda x: x < LOW_SNAPS),
        "per_game_downs": {"p25": quantile(per_game, 0.25), "median": median(per_game),
                           "p75": quantile(per_game, 0.75), "mean": mean(per_game)},
        "by_round": by_round,
    }


def mu_metrics_all(rows, seasons):
    out = {}
    for s in seasons:
        out[str(s)] = mu_metrics([r for r in rows if r["draft_season"] == s], str(s))
    out["pooled"] = mu_metrics(rows, "pooled")
    return out


# ------------------------------------------------------------------ report

def render_markdown(real, mu, targets_check):
    L = ["### Real cohort and snap coverage", ""]
    c = real["cohort"]
    L.append(f"Drafted skill picks {c['seasons'][0]}–{c['seasons'][-1]}: **n={c['n']}** "
             f"(linked pfr ids {c['linked_pfr']}); PFR snap rows missing for **{c['missing_snap_rows']}** "
             f"(all with A7 games 0: {c['missing_snap_rows_with_games'] == 0}); "
             f"stat games >0 but no snap rows: {c['stat_games_without_snap_rows']}; "
             f"stat games 0 but snap rows present (special-teams/no-stat games): "
             f"{c['zero_stat_games_with_snap_rows']}; all-zero snap rows ignored: {c['allzero_snap_rows_ignored']}.")
    L.append("")
    L.append(f"Games field vs games appeared in: `stats_player_reg.games` < PFR snap games for "
             f"**{c['stat_games_lower_than_snap']}**, equal for {c['stat_games_equal_snap']}, "
             f"higher for {c['stat_games_higher_than_snap']}. Excluding K/P (n={c['non_kp_n']}): "
             f"lower {c['non_kp_lower']}, equal {c['non_kp_equal']}, higher {c['non_kp_higher']}.")
    L += ["", "### Two real game definitions", ""]
    gh = ["cohort", "n", "median", "mean", "0g", "8+", "12+", "16+"]
    rows = []
    for key, lab in [("stat_games", "A7 stats_player_reg games"),
                     ("snap_games", "PFR snap-count games (any snap)"),
                     ("non_kp_stat_games", "A7 stat games, no K/P"),
                     ("non_kp_snap_games", "PFR snap games, no K/P")]:
        g = real["games"][key]
        rows.append([lab, g["n"], fmt_med(g["median"]), fmt_num(g["mean"], 2),
                     f"{g['zero_n']} ({fmt_pct(g['share_zero'])})",
                     fmt_pct(g["share_8plus"]), fmt_pct(g["share_12plus"]),
                     fmt_pct(g["share_16plus"])])
    L.append(md_table(gh, rows))
    t = targets_check
    L.append(f"\n`decision_targets.json` rookie_usage check: target n={t.get('n')}, "
             f"median={t.get('median_games')}, 8+={fmt_pct(t.get('share_8plus'))}, "
             f"12+={fmt_pct(t.get('share_12plus'))} (source {t.get('source')}) — recomputed A7 "
             f"{t.get('source')} baseline matches: **{t['matches']}**.")

    L += ["", "### Real usage metrics (PFR snaps)", ""]
    u = real["usage"]
    L.append(f"Snap-played rookies (n={u['n_snap_played']}): offense+defense snaps per game mean "
             f"**{fmt_num(u['mean_offdef_per_game'])}**, median **{fmt_med(u['median_offdef_per_game'])}**; "
             f"special teams mean **{fmt_num(u['mean_st_per_game'])}**/game; total incl ST mean "
             f"{fmt_num(u['mean_total_per_game'])}/game. Team snaps per team-game: offense mean "
             f"{fmt_num(u['team_offense_snaps_per_game']['mean'])} (median "
             f"{fmt_med(u['team_offense_snaps_per_game']['median'])}), defense mean "
             f"{fmt_num(u['team_defense_snaps_per_game']['mean'])}.")
    L.append(f"Per player-game snaps (all cohort player-games): "
             f"offense+defense p25={fmt_med(u['per_game_offdef']['p25'])}, median="
             f"{fmt_med(u['per_game_offdef']['median'])}, p75={fmt_med(u['per_game_offdef']['p75'])}, "
             f"mean={fmt_num(u['per_game_offdef']['mean'])}; total incl ST p25="
             f"{fmt_med(u['per_game_total']['p25'])}, median={fmt_med(u['per_game_total']['median'])}, "
             f"mean={fmt_num(u['per_game_total']['mean'])}; ST p25="
             f"{fmt_med(u['per_game_st']['p25'])}, median={fmt_med(u['per_game_st']['median'])}.")
    L.append(f"Season offense+defense snaps: median {fmt_med(u['median_season_offdef_snaps'])} (all), "
             f"{fmt_med(u['median_season_offdef_snaps_played'])} (snap-played).")
    mh = ["definition", "8+ n", "8+ share", "12+ n", "12+ share", "mean meaningful games"]
    mrows = []
    for key, lab in [("snaps_ge_10", "off+def snaps >= 10 (primary, mirrors 10 downs)"),
                     ("share_ge_15pct", "team side snap share >= 15% (~10 of 66)"),
                     ("share_ge_10pct", "team side snap share >= 10% (loose)"),
                     ("snaps_ge_15", "off+def snaps >= 15"),
                     ("total_snaps_ge_10", "total snaps incl ST >= 10"),
                     ("non_kp_snaps_ge_10", "off+def snaps >= 10, no K/P")]:
        m = real["meaningful"][key]
        mrows.append([lab, m["n_8plus"], fmt_pct(m["share_8plus"]), m["n_12plus"],
                      fmt_pct(m["share_12plus"]), fmt_num(m["mean"], 2)])
    L.append("")
    L.append(md_table(mh, mrows))
    ls = real["low_snaps"]
    L.append(f"\n12+ snap-game rookies (n={ls['snap_12plus_n']}): <100 offense+defense snaps "
             f"**{ls['snap_12plus_offdef_under_100_n']} ({fmt_pct(ls['snap_12plus_offdef_under_100_share'])})**; "
             f"<100 including ST {ls['snap_12plus_total_under_100_n']} "
             f"({fmt_pct(ls['snap_12plus_total_under_100_share'])}). 12+ stat-game rookies "
             f"(n={ls['stat_12plus_n']}): <100 off+def snaps "
             f"{fmt_pct(ls['stat_12plus_offdef_under_100_share'])}.")
    st = real["special_teams"]
    L.append(f"Special teams: {st['st_only_games']} ST-only player-games ({st['players_with_st_only_game']} "
             f"players with at least one); {st['st_12plus_low_offdef_n']} 12+ snap-game rookies have <100 "
             f"off+def snaps and {st['st_12plus_low_offdef_with_st']} of them have ST snaps.")

    L += ["", "### Real baseline by position group", ""]
    gh2 = ["group", "n (mix)", "stat med", "snap med", "snap 8+", "snap 12+", "mg10 8+",
           "mg10 12+", "med off+def/g", "12+ & <100 off+def"]
    rows = []
    for g in real["by_group"]:
        rows.append([g["group"], f"{g['n']} ({fmt_pct(g['share'])})", fmt_med(g["stat_median"]),
                     fmt_med(g["snap_median"]), fmt_pct(g["snap_8plus"]), fmt_pct(g["snap_12plus"]),
                     fmt_pct(g["mg10_8plus"]), fmt_pct(g["mg10_12plus"]),
                     fmt_med(g["median_offdef_pg"]), fmt_pct(g["offdef_under_100_12plus"])])
    L.append(md_table(gh2, rows))

    L += ["", "### Real baseline by draft round", ""]
    rh = ["round", "n", "stat med", "stat 12+", "snap med", "snap 8+", "snap 12+", "mg10 8+",
          "mg10 12+", "med off+def/g", "12+ & <100 off+def"]
    rows = []
    for g in real["by_round"]:
        rows.append([g["round"], g["n"], fmt_med(g["stat_median"]), fmt_pct(g["stat_12plus"]),
                     fmt_med(g["snap_median"]), fmt_pct(g["snap_8plus"]), fmt_pct(g["snap_12plus"]),
                     fmt_pct(g["mg10_8plus"]), fmt_pct(g["mg10_12plus"]),
                     fmt_med(g["median_offdef_pg"]), fmt_pct(g["offdef_under_100_12plus"])])
    L.append(md_table(rh, rows))

    if not mu:
        L += ["", "### Mu A7 cohort", "", "*Skipped (`--skip-mu`).*"]
        return "\n".join(L) + "\n"

    L += ["", "### Mu A7 cohort (read-only, madden_tune_fatwindc)", ""]
    mh = ["cohort", "n", "median games", "mean", "0g", "8+", "12+", "16+", "med downs",
          "mean mg(>=10)", "mg 8+", "mg 12+", "mean downs/g.c", "12+ <100 downs",
          "per-game downs p25/med/p75/mean"]
    rows = []
    for key in (list(mu.keys())):
        m = mu[key]
        g = m["games"]
        mg = m["meaningful_ge_10"]
        pg = m["per_game_downs"]
        rows.append([
            f"Mu {key}", m["n"], fmt_med(g["median"]), fmt_num(g["mean"], 2),
            f"{g['zero_n']} ({fmt_pct(g['share_zero'])})", fmt_pct(g["share_8plus"]),
            fmt_pct(g["share_12plus"]), fmt_pct(g["share_16plus"]), fmt_med(m["median_downs"]),
            fmt_num(mg["mean"], 2), fmt_pct(mg["share_8plus"]), fmt_pct(mg["share_12plus"]),
            fmt_num(m["mean_downs_per_game"], 2), fmt_pct(m["games_12plus_under_100_downs_share"]),
            f"{fmt_med(pg['p25'])}/{fmt_med(pg['median'])}/{fmt_med(pg['p75'])}/{fmt_num(pg['mean'], 1)}",
        ])
    L.append(md_table(mh, rows))

    L += ["", "### Mu A7 cohort by draft round (pooled)", ""]
    rh2 = ["round", "n", "median games", "games 8+", "games 12+", "mg10 8+", "mg10 12+",
           "12+ <100 downs"]
    rows = []
    for g in mu["pooled"]["by_round"]:
        rows.append([g["round"], g["n"], fmt_med(g["games_median"]), fmt_pct(g["games_8plus"]),
                     fmt_pct(g["games_12plus"]), fmt_pct(g["mg10_8plus"]),
                     fmt_pct(g["mg10_12plus"]), fmt_pct(g["offdef_under_100_12plus"])])
    L.append(md_table(rh2, rows))

    # Side by side headline
    rg, rs = real["games"]["stat_games"], real["games"]["snap_games"]
    rm = real["meaningful"]["snaps_ge_10"]
    rsh = real["meaningful"]["share_ge_15pct"]
    m27, m28, mp = mu["2027"], mu["2028"], mu["pooled"]
    L += ["", "### Side by side: does the gap survive?", ""]
    sh = ["metric", "Real 2015-2025", "Mu 2027", "Mu 2028", "Mu pooled", "Mu pooled - real"]
    def pp(a):
        return fmt_pct(a)
    def diff(a, b):
        return "—" if a is None or b is None else f"{100.0 * (a - b):+.1f} pts"
    rows = [
        ["A7 stat games 12+", pp(rg["share_12plus"]), pp(m27["games"]["share_12plus"]),
         pp(m28["games"]["share_12plus"]), pp(mp["games"]["share_12plus"]),
         diff(mp["games"]["share_12plus"], rg["share_12plus"])],
        ["PFR snap games 12+", pp(rs["share_12plus"]), pp(m27["games"]["share_12plus"]),
         pp(m28["games"]["share_12plus"]), pp(mp["games"]["share_12plus"]),
         diff(mp["games"]["share_12plus"], rs["share_12plus"])],
        ["PFR snap games 8+", pp(rs["share_8plus"]), pp(m27["games"]["share_8plus"]),
         pp(m28["games"]["share_8plus"]), pp(mp["games"]["share_8plus"]),
         diff(mp["games"]["share_8plus"], rs["share_8plus"])],
        ["median games (snap vs Mu)", fmt_med(rs["median"]), fmt_med(m27["games"]["median"]),
         fmt_med(m28["games"]["median"]), fmt_med(mp["games"]["median"]), "—"],
        ["PFR snap games 16+", pp(rs["share_16plus"]), pp(m27["games"]["share_16plus"]),
         pp(m28["games"]["share_16plus"]), pp(mp["games"]["share_16plus"]),
         diff(mp["games"]["share_16plus"], rs["share_16plus"])],
        ["meaningful (>=10) 8+", pp(rm["share_8plus"]), pp(m27["meaningful_ge_10"]["share_8plus"]),
         pp(m28["meaningful_ge_10"]["share_8plus"]), pp(mp["meaningful_ge_10"]["share_8plus"]),
         diff(mp["meaningful_ge_10"]["share_8plus"], rm["share_8plus"])],
        ["meaningful (>=10) 12+", pp(rm["share_12plus"]), pp(m27["meaningful_ge_10"]["share_12plus"]),
         pp(m28["meaningful_ge_10"]["share_12plus"]), pp(mp["meaningful_ge_10"]["share_12plus"]),
         diff(mp["meaningful_ge_10"]["share_12plus"], rm["share_12plus"])],
        ["mean meaningful games", fmt_num(rm["mean"], 2), fmt_num(m27["meaningful_ge_10"]["mean"], 2),
         fmt_num(m28["meaningful_ge_10"]["mean"], 2), fmt_num(mp["meaningful_ge_10"]["mean"], 2), "—"],
        ["share >=15% meaningful 8+/12+", f"{pp(rsh['share_8plus'])} / {pp(rsh['share_12plus'])}",
         "—", "—", "—", "—"],
        ["mean snaps/downs per game", fmt_num(u["mean_offdef_per_game"], 2),
         fmt_num(m27["mean_downs_per_game"], 2), fmt_num(m28["mean_downs_per_game"], 2),
         fmt_num(mp["mean_downs_per_game"], 2),
         "—"],
        ["12+ games, <100 snaps/downs", pp(ls["snap_12plus_offdef_under_100_share"]),
         pp(m27["games_12plus_under_100_downs_share"]), pp(m28["games_12plus_under_100_downs_share"]),
         pp(mp["games_12plus_under_100_downs_share"]),
         diff(mp["games_12plus_under_100_downs_share"],
              ls["snap_12plus_offdef_under_100_share"])],
    ]
    L.append(md_table(sh, rows))

    # Round-band decomposition of the meaningful 12+ gap, Mu cohort weights.
    real_round = {g["round"]: g for g in real["by_round"]}
    mu_round = {g["round"]: g for g in mu["pooled"]["by_round"]}
    bands = [("R1-2", lambda r: r["round"] <= 2), ("R3", lambda r: r["round"] == 3),
             ("R4-7", lambda r: r["round"] >= 4)]
    dec_rows = []
    total_gap = 100.0 * (mp["meaningful_ge_10"]["share_12plus"]
                         - rm["share_12plus"])
    for label, fn in bands:
        weight = mu_round[label]["n"] / mp["n"]
        mr = mu_round[label]["mg10_12plus"]
        rr = real_round[label]["mg10_12plus"]
        contrib = weight * (mr - rr) * 100
        dec_rows.append([label, fmt_pct(weight), fmt_pct(mr), fmt_pct(rr),
                         f"{contrib:+.1f} pts",
                         fmt_pct(contrib / total_gap) if abs(total_gap) > 1e-9 else "—"])
    L += ["", "### Round-band decomposition of the meaningful (>=10) 12+ gap", ""]
    L.append(md_table(["round band", "Mu weight", "Mu mg10 12+", "Real mg10 12+",
                       "weighted contribution", "share of total gap"], dec_rows))
    L.append(f"Total meaningful 12+ gap: Mu {fmt_pct(mp['meaningful_ge_10']['share_12plus'])} - real "
             f"{fmt_pct(rm['share_12plus'])} = {total_gap:+.1f} pts (old A7 12+ gap: "
             f"{100.0 * (mp['games']['share_12plus'] - rg['share_12plus']):+.1f} pts).")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Real PFR snap-count baseline for A7 rookie usage (offline, read-only).")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--container", default=DEFAULT_CONTAINER)
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"))
    ap.add_argument("--seasons", default=f"{DEFAULT_SEASONS[0]}-{DEFAULT_SEASONS[-1]}",
                    help="real draft seasons, e.g. 2015-2025")
    ap.add_argument("--mu-seasons", default=",".join(str(s) for s in DEFAULT_MU_SEASONS))
    ap.add_argument("--history-cache", default=DEFAULT_CACHE)
    ap.add_argument("--targets", default=DEFAULT_TARGETS)
    ap.add_argument("--refresh", action="store_true", help="download snap-count files again")
    ap.add_argument("--no-download", action="store_true", help="fail if a snap-count cache file is missing")
    ap.add_argument("--skip-mu", action="store_true", help="real baseline only (no database connection)")
    ap.add_argument("--json", dest="json_path")
    ap.add_argument("--md", dest="md_path")
    args = ap.parse_args(argv)
    if "-" in args.seasons:
        lo, hi = (int(x) for x in args.seasons.split("-", 1))
        seasons = tuple(range(lo, hi + 1))
    else:
        seasons = tuple(int(x) for x in args.seasons.split(",") if x.strip())
    mu_seasons = tuple(int(x) for x in args.mu_seasons.split(",") if x.strip())

    cohort = load_real_cohort(args.history_cache, seasons,
                              refresh=args.refresh, download=not args.no_download)
    snaps, team_snaps, allzero = load_snap_counts(args.history_cache, seasons, refresh=args.refresh,
                                                  download=not args.no_download)
    real_rows = attach_real_snaps(cohort, snaps)
    real = real_metrics(real_rows, snaps, team_snaps, allzero, seasons)
    target_doc = {}
    if args.targets and os.path.exists(args.targets):
        with open(args.targets, encoding="utf-8") as fh:
            target_doc = json.load(fh).get("rookie_usage") or {}
    target_source = target_doc.get("source") or "stats_player_reg"
    checked = real["games"]["snap_games"] if target_source == "pfr_snap_counts" else real["games"]["stat_games"]
    targets_check = {
        "source": target_source,
        "n": target_doc.get("n"), "median_games": target_doc.get("median_games"),
        "share_8plus": target_doc.get("share_8plus"), "share_12plus": target_doc.get("share_12plus"),
        "matches": all(
            target_doc.get(k) is not None
            and abs(float(target_doc[k]) - float(round(v, 3) if isinstance(v, float) else v)) < 1e-9
            for k, v in (("n", checked["n"]), ("median_games", checked["median"]),
                         ("share_8plus", checked["share_8plus"]), ("share_12plus", checked["share_12plus"]))
        ),
    }
    mu = {}
    if not args.skip_mu:
        with DB(args.db, args.container, args.dsn) as db:
            mu_rows = load_mu(db, mu_seasons)
        mu = mu_metrics_all(mu_rows, mu_seasons)

    markdown = render_markdown(real, mu, targets_check)
    print(markdown)
    result = {"real": real, "mu": mu, "targets_check": targets_check}
    if args.md_path:
        with open(args.md_path, "w", encoding="utf-8") as fh:
            fh.write(markdown)
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
