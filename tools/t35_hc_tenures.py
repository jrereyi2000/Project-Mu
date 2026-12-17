"""Head-coach tenures and hire outcomes from nflverse schedules (T-35, gap c, HC half).

Public source: cached nflverse `games.csv` (1999-2025; `home_coach`/`away_coach` on every game,
nflverse-data CC-BY-4.0). Builds:
  data/history/nfl_hc_team_seasons_1999_2025.csv  one row per (season, team, head coach) with
      games, W-L-T, first/last week and whether the team changed HC in the season
  data/history/nfl_hc_tenures_1999_2025.csv      one row per contiguous (team, coach) stint:
      start/end season, seasons, regular-season and playoff W-L, championships, mid-season
      start/end, retread flag (a prior HC stint anywhere), prior stint count, first-2-season win
      pct and playoff seasons — the hire-outcome side of hire quality
  verify_output/t35/hc_tenures.md and hc_summary.json  coverage, hires per season, retread and
      first-time shares, A3 between-season/mid-season change counts (same definitions as
      engines/tuning/decision_targets.coach_changes, cross-checked when its JSON is present).

Coordinator/GM tenures are the companion `tools/t35_wiki_staff.py` (Wikipedia staff tables); this
tool needs no network and writes only derived CSVs/reports. No database is touched.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, "data", "history", ".cache")
DEFAULT_TEAM_SEASONS = os.path.join(ROOT, "data", "history", "nfl_hc_team_seasons_1999_2025.csv")
DEFAULT_TENURES = os.path.join(ROOT, "data", "history", "nfl_hc_tenures_1999_2025.csv")
DEFAULT_REPORT = os.path.join(ROOT, "verify_output", "t35", "hc_tenures.md")
DEFAULT_JSON = os.path.join(ROOT, "verify_output", "t35", "hc_summary.json")
DEFAULT_TARGETS = os.path.join(ROOT, "data", "tuning", "decision_targets.json")

TEAM_SEASON_COLUMNS = (
    "season", "team", "coach", "games", "wins", "losses", "ties", "first_week", "last_week",
    "team_games", "midseason_change",
)
TENURE_COLUMNS = (
    "coach", "team", "start_season", "end_season", "seasons", "reg_games", "reg_wins", "reg_losses",
    "reg_ties", "win_pct", "playoff_games", "playoff_wins", "championships", "start_week", "end_week",
    "midseason_start", "midseason_end", "prior_hc_stints", "is_retread", "tenure_index",
    "first_hc_season", "first2_win_pct", "playoff_seasons",
)


def _int(v, default=None):
    try:
        return int(float(v)) if v not in (None, "", "NA") else default
    except (TypeError, ValueError):
        return default


def _float(v, default=0.0):
    try:
        return float(v) if v not in (None, "", "NA") else default
    except (TypeError, ValueError):
        return default


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def game_rows(games_rows, seasons=(1999, 2025)):
    """Flatten games.csv rows into one dict per team side."""
    out = []
    lo, hi = seasons
    for g in games_rows:
        season = _int(g.get("season"))
        if season is None or not (lo <= season <= hi):
            continue
        week = _int(g.get("week"), 0)
        gtype = (g.get("game_type") or "REG").upper()
        home, away = (g.get("home_team") or "").strip(), (g.get("away_team") or "").strip()
        hs, as_ = _int(g.get("home_score")), _int(g.get("away_score"))
        for team, opp, coach, pf, pa in (
            (home, away, g.get("home_coach"), hs, as_),
            (away, home, g.get("away_coach"), as_, hs),
        ):
            if not team or not str(coach or "").strip():
                continue
            if pf is None or pa is None:
                result = None
            elif pf > pa:
                result = "W"
            elif pf < pa:
                result = "L"
            else:
                result = "T"
            out.append({
                "season": season, "game_type": gtype, "week": week, "gameday": g.get("gameday"),
                "team": team, "opponent": opp, "coach": str(coach).strip(),
                "points_for": pf, "points_against": pa, "result": result,
            })
    return out


def team_season_coaches(sides):
    """REG rows -> per (season, team, coach) games/W-L-T/first-last week, and team-season changes."""
    reg = [r for r in sides if r["game_type"] == "REG" and r["result"] is not None]
    groups = collections.defaultdict(list)
    for r in reg:
        groups[(r["season"], r["team"])].append(r)
    rows = []
    for (season, team), games in sorted(groups.items()):
        by_coach = collections.defaultdict(list)
        for g in games:
            by_coach[g["coach"]].append(g)
        multi = len(by_coach) > 1
        for coach, gc in by_coach.items():
            rows.append({
                "season": season, "team": team, "coach": coach,
                "games": len(gc),
                "wins": sum(1 for g in gc if g["result"] == "W"),
                "losses": sum(1 for g in gc if g["result"] == "L"),
                "ties": sum(1 for g in gc if g["result"] == "T"),
                "first_week": min(g["week"] for g in gc),
                "last_week": max(g["week"] for g in gc),
                "team_games": len(games),
                "midseason_change": bool(multi),
            })
    rows.sort(key=lambda r: (r["season"], r["team"], r["first_week"], r["coach"]))
    return rows


def _stint_key(team, coach, season, last_end):
    return (team, coach, season - 1 == last_end)


def build_tenures(ts_rows, sides):
    """Merge contiguous (team, coach) seasons into stints and attach outcomes."""
    by_pair = collections.defaultdict(list)
    for r in ts_rows:
        by_pair[(r["team"], r["coach"])].append(r)
    reg_by_coach_team = collections.defaultdict(list)
    for s in sides:
        if s["game_type"] == "REG" and s["result"] is not None:
            reg_by_coach_team[(s["team"], s["coach"])].append(s)
    playoff_by_coach_team = collections.defaultdict(list)
    for s in sides:
        if s["game_type"] != "REG":
            playoff_by_coach_team[(s["team"], s["coach"])].append(s)
    # split each (team, coach) list into contiguous season runs
    stints = []
    for (team, coach), rows in by_pair.items():
        rows.sort(key=lambda r: r["season"])
        runs, cur = [], [rows[0]]
        for r in rows[1:]:
            if r["season"] == cur[-1]["season"] + 1:
                cur.append(r)
            else:
                runs.append(cur)
                cur = [r]
        runs.append(cur)
        for run in runs:
            seasons = [r["season"] for r in run]
            # mid-season end: coach's last week is before the team's final game that season
            last = run[-1]
            mid_end = False
            if last["midseason_change"] and last["last_week"] < last["team_games"]:
                # a later coach in the same team-season has a strictly later first week
                others = [r for r in ts_rows if r["season"] == last["season"] and r["team"] == team
                          and r["coach"] != coach and r["first_week"] > last["last_week"]]
                mid_end = bool(others)
            stints.append({
                "coach": coach, "team": team,
                "start_season": seasons[0], "end_season": seasons[-1], "seasons": len(seasons),
                "start_week": run[0]["first_week"], "end_week": last["last_week"],
                "midseason_start": run[0]["first_week"] > 1,
                "midseason_end": mid_end,
            })
    # order every coach's stints to count prior HC stints and assign tenure index
    by_coach = collections.defaultdict(list)
    for st in stints:
        by_coach[st["coach"]].append(st)
    for coach, sts in by_coach.items():
        sts.sort(key=lambda s: (s["start_season"], s["start_week"], s["team"]))
        for i, st in enumerate(sts):
            st["prior_hc_stints"] = i
            st["is_retread"] = i > 0
            st["tenure_index"] = i + 1
            st["first_hc_season"] = sts[0]["start_season"]
    out = []
    for st in sorted(stints, key=lambda s: (s["start_season"], s["team"], s["start_week"], s["coach"])):
        key = (st["team"], st["coach"])
        st_rows = [r for r in ts_rows if r["team"] == st["team"] and r["coach"] == st["coach"]
                   and st["start_season"] <= r["season"] <= st["end_season"]]
        games = sum(r["games"] for r in st_rows)
        wins = sum(r["wins"] for r in st_rows)
        losses = sum(r["losses"] for r in st_rows)
        ties = sum(r["ties"] for r in st_rows)
        po = [p for p in playoff_by_coach_team.get(key, [])
              if st["start_season"] <= p["season"] <= st["end_season"]]
        po_wins = sum(1 for p in po if p["result"] == "W")
        seasons_by_year = {r["season"]: r for r in st_rows}
        first2 = [seasons_by_year[s] for s in (st["start_season"], st["start_season"] + 1)
                  if s in seasons_by_year]
        f2_games = sum(r["games"] for r in first2)
        f2_wins = sum(r["wins"] for r in first2)
        playoff_years = len({p["season"] for p in po})
        st.update({
            "reg_games": games, "reg_wins": wins, "reg_losses": losses, "reg_ties": ties,
            "win_pct": round(wins / games, 4) if games else None,
            "playoff_games": len(po), "playoff_wins": po_wins,
            "championships": sum(1 for p in po if p["game_type"] == "SB" and p["result"] == "W"),
            "first2_win_pct": round(f2_wins / f2_games, 4) if f2_games else None,
            "playoff_seasons": playoff_years,
        })
        out.append(st)
    return out


def coach_changes(sides, seasons):
    """Same between-season/mid-season definitions as decision_targets.coach_changes."""
    by_team = {}
    for r in sides:
        if r["game_type"] != "REG":
            continue
        by_team.setdefault((r["season"], r["team"]), []).append((r["week"], r["coach"]))
    sc = {}
    for k, rows in by_team.items():
        rows.sort()
        sc[k] = (rows[0][1], rows[-1][1])
    between, mid = {}, {}
    for (season, team), (first, last) in sc.items():
        if first != last:
            mid[season] = mid.get(season, 0) + 1
        nxt = sc.get((season + 1, team))
        if nxt is not None and nxt[0] != last:
            between[season + 1] = between.get(season + 1, 0) + 1
    return {s: between.get(s, 0) for s in seasons}, {s: mid.get(s, 0) for s in seasons}


def summarize(ts_rows, tenures, sides, seasons):
    between, mid = coach_changes(sides, seasons)
    # the first season in the window is the initial observation (1999), not hires: hire outcomes use
    # every later season so the 1999 staff are not counted as 31 new hires
    hire_seasons = set(seasons) - {min(seasons)}
    hires = [t for t in tenures if t["start_season"] in hire_seasons]
    by_hire_season = {}
    for s in sorted(hire_seasons):
        hs = [t for t in hires if t["start_season"] == s]
        n = len(hs)
        by_hire_season[s] = {
            "hires": n,
            "midseason_hires": sum(1 for t in hs if t["midseason_start"]),
            "retread_hires": sum(1 for t in hs if t["is_retread"]),
            "retread_share": round(sum(1 for t in hs if t["is_retread"]) / n, 4) if n else None,
            "first_time_hires": sum(1 for t in hs if not t["is_retread"]),
        }
    completed = [t for t in tenures if t["end_season"] < max(seasons)]
    retread = [t for t in hires if t["is_retread"]]
    first = [t for t in hires if not t["is_retread"]]
    def mean(vals):
        vals = [v for v in vals if v is not None]
        return round(sum(vals) / len(vals), 4) if vals else None
    return {
        "seasons": [min(seasons), max(seasons)],
        "hire_window": [min(hire_seasons), max(hire_seasons)],
        "coaches": len({t["coach"] for t in tenures}),
        "stints": len(tenures),
        "hires_in_window": len(hires),
        "retread_hires": len(retread),
        "first_time_hires": len(first),
        "retread_share": round(len(retread) / len(hires), 4) if hires else None,
        "median_tenure_seasons_completed": (
            _median([t["seasons"] for t in completed]) if completed else None),
        "mean_first2_win_pct_retread": mean(t["first2_win_pct"] for t in retread),
        "mean_first2_win_pct_first_time": mean(t["first2_win_pct"] for t in first),
        "mean_tenure_seasons_retread": mean(t["seasons"] for t in retread),
        "mean_tenure_seasons_first_time": mean(t["seasons"] for t in first),
        "by_hire_season": by_hire_season,
        "between_seasons_changes": between,
        "midseason_changes": mid,
    }


def _median(vals):
    vals = sorted(vals)
    if not vals:
        return None
    n = len(vals)
    return vals[n // 2] if n % 2 else round((vals[n // 2 - 1] + vals[n // 2]) / 2, 2)


def write_csv(rows, path, cols):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(cols))
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in cols})


def render_report(doc):
    lines = [
        "# T-35 head-coach tenures and hire outcomes",
        "",
        f"- source: cached nflverse `games.csv` {doc['seasons'][0]}–{doc['seasons'][1]} "
        "(home_coach/away_coach; nflverse-data CC-BY-4.0)",
        f"- {doc['coaches']} head coaches, {doc['stints']} team-stints, {doc['hires_in_window']} hires "
        f"({doc['hire_window'][0]}–{doc['hire_window'][1]}; {doc['seasons'][0]} is the initial observation, not hires); "
        f"retread hires {doc['retread_hires']} ({doc['retread_share']:.1%}); first-time {doc['first_time_hires']}",
        f"- completed-stint median tenure {doc['median_tenure_seasons_completed']} seasons; "
        f"mean first-2-season win pct: retreads {doc['mean_first2_win_pct_retread']}, "
        f"first-time {doc['mean_first2_win_pct_first_time']}",
        "",
        "| Hire season | Hires | Mid-season | Retreads | Retread share | First-time | Between-season changes | Mid-season changes |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s, v in doc["by_hire_season"].items():
        lines.append(f"| {s} | {v['hires']} | {v['midseason_hires']} | {v['retread_hires']} | "
                     f"{(v['retread_share'] or 0):.1%} | {v['first_time_hires']} | "
                     f"{doc['between_seasons_changes'].get(s, 0)} | {doc['midseason_changes'].get(s, 0)} |")
    return "\n".join(lines) + "\n"


def cmd_build(args):
    games = read_csv(os.path.join(args.cache_dir, "nflverse_games.csv"))
    lo, hi = (int(x) for x in args.seasons.split("-"))
    seasons = list(range(lo, hi + 1))
    sides = game_rows(games, seasons=(lo, hi))
    ts = team_season_coaches(sides)
    tenures = build_tenures(ts, sides)
    write_csv(ts, args.team_seasons, TEAM_SEASON_COLUMNS)
    write_csv(tenures, args.tenures, TENURE_COLUMNS)
    doc = summarize(ts, tenures, sides, seasons)
    if os.path.exists(DEFAULT_TARGETS):
        try:
            targets = json.load(open(DEFAULT_TARGETS, encoding="utf-8")).get("coach_changes", {})
            tgt_between = targets.get("between_seasons", {}).get("by_season", {})
            tgt_mid = targets.get("midseason", {}).get("by_season", {})
            doc["targets_crosscheck"] = {
                "source": os.path.relpath(DEFAULT_TARGETS, ROOT),
                "between_seasons_match": all(
                    int(tgt_between.get(str(s), -1)) == doc["between_seasons_changes"].get(s, 0)
                    for s in seasons if str(s) in tgt_between),
                "midseason_match": all(
                    int(tgt_mid.get(str(s), -1)) == doc["midseason_changes"].get(s, 0)
                    for s in seasons if str(s) in tgt_mid),
            }
        except (ValueError, OSError, KeyError):
            pass
    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        f.write(render_report(doc))
    os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
    doc.update({"team_seasons": args.team_seasons, "tenures": args.tenures})
    print(json.dumps({k: v for k, v in doc.items() if k != "by_hire_season"}, indent=2))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build HC tenure/outcome CSVs from cached nflverse games")
    b.add_argument("--cache-dir", default=CACHE_DIR)
    b.add_argument("--seasons", default="1999-2025")
    b.add_argument("--team-seasons", default=DEFAULT_TEAM_SEASONS)
    b.add_argument("--tenures", default=DEFAULT_TENURES)
    b.add_argument("--report", default=DEFAULT_REPORT)
    b.add_argument("--json", default=DEFAULT_JSON)
    b.set_defaults(func=cmd_build)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
