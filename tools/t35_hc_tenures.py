"""Head-coach tenures and hire outcomes from nflverse schedules (T-35, gap c, HC half).

Source: cached nflverse `games.csv` (1999-2025; `home_coach`/`away_coach` on every game,
nflverse-data CC-BY-4.0) plus the curated `data/history/nfl_hc_interim_overrides.csv` for
mid-season head-coach changes that the games.csv coach columns miss (2015-2025). The games.csv
coach columns are known stale for some in-season firings (for example 2015 MIA/TEN, 2016 LA,
2019 CAR, 2022 DEN, 2024 CHI/NO/NYJ, 2025 NYG/TEN); the overrides supply the interim's week
range from the cited team-season article. This is **not** an "exact" live transaction feed: it is
a curated, sourced reconstruction of the games.csv coach columns, and the A3 target
`decision_targets.coach_changes` reads the same stale games.csv columns for its mid-season count
(a pre-existing undercount, tracked separately from T-35).

Builds:
  data/history/nfl_hc_team_seasons_1999_2025.csv  one row per (season, team, head coach) with
      games, W-L-T, first/last week and whether the team changed HC in the season
  data/history/nfl_hc_tenures_1999_2025.csv      one row per contiguous (team, coach) stint:
      start/end season, seasons, regular-season and playoff W-L, championships, mid-season
      start/end, appointment type (full_time / interim / interim_converted), interim flag,
      hire season, retread flag and prior qualifying HC stint count, tenure index, first-2-season
      win% and playoff seasons. Retread = a prior full-time HC stint (including an interim converted
      to full-time), excluding short interims of 6 games or fewer; pre-1999 HC careers are seeded
      from `data/history/nfl_hc_pre1999_seed.csv`. Hires 2000-2005 carry
      `retread_window_complete=False` (left-censored window flag); the summary also prints the
      2006-2025-only retread share. Interims are excluded from full-time hires and retreads.
  verify_output/t35/hc_tenures.md and hc_summary.json  coverage, hires two ways (full-time vs
      interim appointments), retread and first-time shares, A3 between-season/mid-season change
      counts, a Wikipedia-HC vs games.csv cross-check, and a note when the A3 JSON matches the raw
      games.csv columns (circular, not an accuracy proof).

Teams are normalised across relocations (OAK->LV, SD->LAC, STL->LA) so a franchise's tenures join
the Wikipedia staff CSV and do not count a move as a new hire. Coordinator/GM tenures are the
companion `tools/t35_wiki_staff.py`; this tool needs no network and writes only derived
CSVs/reports. No database is touched.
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
DEFAULT_OVERRIDES = os.path.join(ROOT, "data", "history", "nfl_hc_interim_overrides.csv")
DEFAULT_PRE1999 = os.path.join(ROOT, "data", "history", "nfl_hc_pre1999_seed.csv")
DEFAULT_WIKI_STAFF = os.path.join(ROOT, "data", "history", "nfl_staff_2015_2025.csv")

RELOCATIONS = {"OAK": "LV", "SD": "LAC", "STL": "LA"}
SHORT_INTERIM_GAMES = 6

TEAM_SEASON_COLUMNS = (
    "season", "team", "coach", "games", "wins", "losses", "ties", "first_week", "last_week",
    "team_games", "midseason_change",
)
TENURE_COLUMNS = (
    "coach", "team", "start_season", "end_season", "seasons", "reg_games", "reg_wins", "reg_losses",
    "reg_ties", "win_pct", "playoff_games", "playoff_wins", "championships", "start_week", "end_week",
    "midseason_start", "midseason_end", "appointment_type", "is_interim", "hire_season",
    "retread_window_complete", "prior_hc_stints", "is_retread", "tenure_index",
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


def read_overrides(path=DEFAULT_OVERRIDES):
    if not path or not os.path.exists(path):
        return []
    out = []
    for row in read_csv(path):
        try:
            out.append({
                "season": int(row["season"]),
                "team": RELOCATIONS.get(row["team"].strip(), row["team"].strip()),
                "coach": row["coach"].strip(),
                "first_week": int(row["first_week"]),
                "last_week": int(row["last_week"]),
                "source": (row.get("source") or "").strip(),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def read_pre1999_seed(path=DEFAULT_PRE1999):
    if not path or not os.path.exists(path):
        return []
    out = []
    for row in read_csv(path):
        try:
            out.append({
                "coach": row["coach"].strip(),
                "team": RELOCATIONS.get(row["team"].strip(), row["team"].strip()),
                "start_season": int(row["start_season"]),
                "end_season": int(row["end_season"]),
                "source": (row.get("source") or "").strip(),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _team(code):
    code = (code or "").strip()
    return RELOCATIONS.get(code, code)


def game_rows(games_rows, seasons=(1999, 2025), overrides=None):
    """Flatten games.csv rows into one dict per team side, normalising relocated franchises and
    applying curated interim coach overrides for their week range (REG games)."""
    out = []
    lo, hi = seasons
    by_override = collections.defaultdict(list)
    for ov in overrides or []:
        by_override[(int(ov["season"]), _team(ov["team"]))].append(ov)
    for g in games_rows:
        season = _int(g.get("season"))
        if season is None or not (lo <= season <= hi):
            continue
        week = _int(g.get("week"), 0)
        gtype = (g.get("game_type") or "REG").upper()
        home, away = _team(g.get("home_team")), _team(g.get("away_team"))
        hs, as_ = _int(g.get("home_score")), _int(g.get("away_score"))
        for team, opp, coach, pf, pa in (
            (home, away, g.get("home_coach"), hs, as_),
            (away, home, g.get("away_coach"), as_, hs),
        ):
            if not team or not str(coach or "").strip():
                continue
            coach = str(coach).strip()
            if gtype == "REG":
                for ov in by_override.get((season, team), []):
                    if ov["first_week"] <= week <= ov["last_week"]:
                        coach = ov["coach"]
                        break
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
                "team": team, "opponent": opp, "coach": coach,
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


def _qualifies_as_hc_experience(st):
    """Prior full-time HC stint (or converted interim), plus interims longer than 6 games."""
    if not st["is_interim"]:
        return True
    return int(st.get("reg_games") or 0) > SHORT_INTERIM_GAMES


def build_tenures(ts_rows, sides, pre1999_seed=None):
    """Merge contiguous (team, coach) seasons into stints and attach outcomes/hire fields."""
    by_pair = collections.defaultdict(list)
    for r in ts_rows:
        by_pair[(r["team"], r["coach"])].append(r)
    playoff_by_coach_team = collections.defaultdict(list)
    for s in sides:
        if s["game_type"] != "REG":
            playoff_by_coach_team[(s["team"], s["coach"])].append(s)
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
            last = run[-1]
            mid_end = False
            if last["midseason_change"] and last["last_week"] < last["team_games"]:
                others = [r for r in ts_rows if r["season"] == last["season"] and r["team"] == team
                          and r["coach"] != coach and r["first_week"] > last["last_week"]]
                mid_end = bool(others)
            st = {
                "coach": coach, "team": team,
                "start_season": seasons[0], "end_season": seasons[-1], "seasons": len(seasons),
                "start_week": run[0]["first_week"], "end_week": last["last_week"],
                "midseason_start": run[0]["first_week"] > 1,
                "midseason_end": mid_end,
            }
            key = (team, coach)
            st_rows = [r for r in ts_rows if r["team"] == team and r["coach"] == coach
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
            if not st["midseason_start"]:
                appt = "full_time"
            elif st["end_season"] > st["start_season"]:
                appt = "interim_converted"
            else:
                appt = "interim"
            st.update({
                "reg_games": games, "reg_wins": wins, "reg_losses": losses, "reg_ties": ties,
                "win_pct": round(wins / games, 4) if games else None,
                "playoff_games": len(po), "playoff_wins": po_wins,
                "championships": sum(1 for p in po if p["game_type"] == "SB" and p["result"] == "W"),
                "first2_win_pct": round(f2_wins / f2_games, 4) if f2_games else None,
                "playoff_seasons": playoff_years,
                "appointment_type": appt,
                "is_interim": appt == "interim",
                "hire_season": (st["start_season"] + 1) if appt == "interim_converted" else st["start_season"],
            })
            st["retread_window_complete"] = st["hire_season"] > 2005
            stints.append(st)
    seeds = collections.defaultdict(list)
    for s in pre1999_seed or []:
        seeds[s["coach"]].append(s)
    by_coach = collections.defaultdict(list)
    for st in stints:
        by_coach[st["coach"]].append(st)
    for coach, sts in by_coach.items():
        sts.sort(key=lambda s: (s["start_season"], s["start_week"], s["team"]))
        for i, st in enumerate(sts):
            prior_qualifying = [x for x in sts[:i] if _qualifies_as_hc_experience(x)]
            prior_seed = [s for s in seeds.get(coach, []) if int(s["end_season"]) < st["start_season"]]
            st["prior_hc_stints"] = len(prior_qualifying) + len(prior_seed)
            st["is_retread"] = st["prior_hc_stints"] > 0
            st["tenure_index"] = i + 1
            st["first_hc_season"] = sts[0]["start_season"]
    return sorted(stints, key=lambda s: (s["start_season"], s["team"], s["start_week"], s["coach"]))


def coach_changes(sides, seasons):
    """Between-season/mid-season change counts on the (corrected) team-season coach sequence."""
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
    hire_seasons = set(seasons) - {min(seasons)}
    full_time_hires = [t for t in tenures
                       if t["appointment_type"] != "interim" and t["hire_season"] in hire_seasons]
    interim_appointments = [t for t in tenures
                            if t["appointment_type"] == "interim" and t["start_season"] in hire_seasons]
    by_hire_season = {}
    for s in sorted(hire_seasons):
        hs = [t for t in full_time_hires if t["hire_season"] == s]
        ia = [t for t in interim_appointments if t["start_season"] == s]
        n = len(hs)
        by_hire_season[s] = {
            "full_time_hires": n,
            "converted_interim_hires": sum(1 for t in hs if t["appointment_type"] == "interim_converted"),
            "interim_appointments": len(ia),
            "retread_hires": sum(1 for t in hs if t["is_retread"]),
            "retread_share": round(sum(1 for t in hs if t["is_retread"]) / n, 4) if n else None,
            "first_time_hires": sum(1 for t in hs if not t["is_retread"]),
        }
    completed = [t for t in tenures if t["end_season"] < max(seasons)]
    retread = [t for t in full_time_hires if t["is_retread"]]
    first = [t for t in full_time_hires if not t["is_retread"]]
    complete_window = [t for t in full_time_hires if t.get("retread_window_complete")]
    complete_retread = [t for t in complete_window if t["is_retread"]]
    def mean(vals):
        vals = [v for v in vals if v is not None]
        return round(sum(vals) / len(vals), 4) if vals else None
    return {
        "seasons": [min(seasons), max(seasons)],
        "hire_window": [min(hire_seasons), max(hire_seasons)],
        "coaches": len({t["coach"] for t in tenures}),
        "stints": len(tenures),
        "full_time_hires": len(full_time_hires),
        "converted_interim_hires": sum(1 for t in full_time_hires
                                       if t["appointment_type"] == "interim_converted"),
        "interim_appointments": len(interim_appointments),
        "retread_hires": len(retread),
        "first_time_hires": len(first),
        "retread_share": round(len(retread) / len(full_time_hires), 4) if full_time_hires else None,
        "retread_hires_2006_2025": len(complete_retread),
        "full_time_hires_2006_2025": len(complete_window),
        "retread_share_2006_2025": (round(len(complete_retread) / len(complete_window), 4)
                                    if complete_window else None),
        "retread_rule": ("prior full-time HC stint (including converted interim), excluding interims of "
                         f"{SHORT_INTERIM_GAMES} games or fewer; pre-1999 HC careers seeded from "
                         "nfl_hc_pre1999_seed.csv; 2000-2005 hires flagged retread_window_complete=False"),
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


def crosscheck_wiki(wiki_rows, raw_sides, corrected_sides, seasons):
    wa = set(seasons)
    wiki = collections.defaultdict(set)
    for r in wiki_rows:
        if r.get("role") == "HC":
            try:
                season = int(r["season"])
            except (KeyError, ValueError):
                continue
            if season in wa:
                wiki[(season, r["team"])].add(r["name"])
    wiki_seasons = {k[0] for k in wiki}
    def by_team(sides):
        out = collections.defaultdict(set)
        for s in sides:
            if s["game_type"] == "REG" and s["season"] in wiki_seasons:
                out[(s["season"], s["team"])].add(s["coach"])
        return out
    def diff(left, right):
        out = []
        for k in sorted(set(left) | set(right)):
            left_only = sorted(left.get(k, set()) - right.get(k, set()))
            right_only = sorted(right.get(k, set()) - left.get(k, set()))
            if left_only or right_only:
                out.append({"season": k[0], "team": k[1],
                            "wiki_only": left_only, "games_only": right_only})
        return out
    raw = by_team(raw_sides)
    corrected = by_team(corrected_sides)
    return {
        "raw_vs_wiki": diff(wiki, raw),
        "after_overrides_vs_wiki": diff(wiki, corrected),
    }


def write_csv(rows, path, cols):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(cols), lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in cols})


def render_report(doc):
    lines = [
        "# T-35 head-coach tenures and hire outcomes",
        "",
        f"- source: cached nflverse `games.csv` {doc['seasons'][0]}–{doc['seasons'][1]} "
        "(home_coach/away_coach; nflverse-data CC-BY-4.0) + curated "
        "`data/history/nfl_hc_interim_overrides.csv` for mid-season changes the coach columns miss; "
        "**not** an exact live transaction feed (games.csv coach columns are known stale for some "
        "in-season firings)",
        f"- {doc['coaches']} head coaches, {doc['stints']} team-stints; {doc['full_time_hires']} "
        f"full-time hires ({doc['hire_window'][0]}–{doc['hire_window'][1]}; {doc['seasons'][0]} is the "
        f"initial observation; converted interims {doc['converted_interim_hires']}) and "
        f"{doc['interim_appointments']} interim appointments (excluded from hires/retreads)",
        f"- retread hires {doc['retread_hires']} ({doc['retread_share']:.1%}); first-time {doc['first_time_hires']}; "
        f"2006–2025-only: {doc['retread_hires_2006_2025']}/{doc['full_time_hires_2006_2025']} "
        f"({(doc['retread_share_2006_2025'] or 0):.1%})",
        f"- retread rule: {doc['retread_rule']}",
        f"- completed-stint median tenure {doc['median_tenure_seasons_completed']} seasons; "
        f"mean first-2-season win pct: retreads {doc['mean_first2_win_pct_retread']}, "
        f"first-time {doc['mean_first2_win_pct_first_time']}",
        "",
        "| Hire season | Full-time hires | Converted interim | Interim appointments | Retreads | Retread share | First-time | Between-season changes | Mid-season changes |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s, v in doc["by_hire_season"].items():
        lines.append(f"| {s} | {v['full_time_hires']} | {v['converted_interim_hires']} | "
                     f"{v['interim_appointments']} | {v['retread_hires']} | "
                     f"{(v['retread_share'] or 0):.1%} | {v['first_time_hires']} | "
                     f"{doc['between_seasons_changes'].get(s, 0)} | {doc['midseason_changes'].get(s, 0)} |")
    wc = doc.get("wiki_crosscheck") or {}
    if wc:
        lines += ["", "## Wikipedia HC vs games.csv cross-check", ""]
        for label in ("raw_vs_wiki", "after_overrides_vs_wiki"):
            rows = wc.get(label) or []
            lines.append(f"- {label}: {len(rows)} differing team-seasons")
            for x in rows:
                lines.append(f"  - {x['season']} {x['team']}: wiki_only={x['wiki_only']} games_only={x['games_only']}")
    if doc.get("targets_crosscheck"):
        t = doc["targets_crosscheck"]
        lines += ["", f"- A3 `decision_targets.json` cross-check: between-season match {t.get('between_seasons_match')}, "
                      f"mid-season match {t.get('midseason_match')}. {t.get('note', '')}"]
    return "\n".join(lines) + "\n"


def cmd_build(args):
    games = read_csv(os.path.join(args.cache_dir, "nflverse_games.csv"))
    lo, hi = (int(x) for x in args.seasons.split("-"))
    seasons = list(range(lo, hi + 1))
    overrides = read_overrides(args.overrides)
    pre1999 = read_pre1999_seed(args.pre1999_seed)
    sides = game_rows(games, seasons=(lo, hi), overrides=overrides)
    ts = team_season_coaches(sides)
    tenures = build_tenures(ts, sides, pre1999_seed=pre1999)
    write_csv(ts, args.team_seasons, TEAM_SEASON_COLUMNS)
    write_csv(tenures, args.tenures, TENURE_COLUMNS)
    doc = summarize(ts, tenures, sides, seasons)
    doc["overrides_applied"] = len(overrides)
    doc["pre1999_seed_rows"] = len(pre1999)
    if args.wiki_staff and os.path.exists(args.wiki_staff):
        wiki_rows = read_csv(args.wiki_staff)
        raw_sides = game_rows(games, seasons=(lo, hi), overrides=None)
        doc["wiki_crosscheck"] = crosscheck_wiki(wiki_rows, raw_sides, sides, seasons)
        doc["wiki_crosscheck"]["source"] = os.path.relpath(args.wiki_staff, ROOT)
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
                "note": ("decision_targets.json reads the same stale games.csv coach columns for its "
                         "mid-season count; agreement is not an accuracy proof and the A3 mid-season target "
                         "is undercounted (pre-existing, M-5388 F2)"),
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
    b.add_argument("--overrides", default=DEFAULT_OVERRIDES)
    b.add_argument("--pre1999-seed", default=DEFAULT_PRE1999)
    b.add_argument("--wiki-staff", default=DEFAULT_WIKI_STAFF)
    b.set_defaults(func=cmd_build)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
