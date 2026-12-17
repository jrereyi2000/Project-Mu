"""Own-position snap-count "started" proxy from nflverse/PFR snap counts (T-35, gap b).

Real definition (docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md §A6, JR 2026-11-10): a started
season is one with **8+ games started at the player's own position** — depth 1 in his own
position's slot on the game's depth chart. The long-horizon replay has no depth charts; its current
proxy is a coarse-group top-slot starter plus 8 assigned games (`progression_long.py`, P1/P2 in
LONG_HORIZON_PROGRESSION_FIT_PLAN §2.2, where REC lumps WR+TE and FRONT lumps DL+LB).

This module builds a real own-position started metric from public PFR/nflverse weekly snap counts
(2015-2025 cached as `data/history/.cache/nflverse_snap_counts_<season>.csv`; PFR snap counts,
redistributed by nflverse-data, CC-BY-4.0):

  P1 (primary)  a player started a regular-season game when his snaps on his side of the ball
                (offense_snaps or defense_snaps, whichever he played) are at least 50% of his
                team's maximum snaps on that side in that game. This uses the player's season-static
                listed position on the snap row; it does NOT check which position he actually played
                in that game (so "own-position" means his listed position, not a per-game slot).
                A season is started when he has >=8 such REG games. Specialists (K, P, LS) are
                excluded from the calibration cohort because P1/P2 use only offence/defence snaps
                (they would read 0); the proxy does not model special-teams starts.
  P2 (sensitivity) own-position slot replay: within each team-game-side, rank players by side
                snaps inside their exact position code (`position`, first token of e.g. `G/T`) and
                count the top `SLOTS[position]` as starters when they also clear 35% of the team's
                side snaps. `SLOTS` is the observed base defensive/offensive slot shape
                (QB 1, RB 1, WR 2, TE 1, T 2, G 2, C 1; DE 2, DT 2, NT 1, LB 3, CB 2, FS 1, SS 1, S 1).

Calibration against PFR's own `draft_picks.seasons_started` for drafted classes 2015-2021
(non-specialists; see `verify_output/t35/started_proxy.md` for the current n): P1 is about 69%
exact / 92% within ±1 season, P2 about 70% exact / 92% within ±1; round 1-7 shares with 2+ started
seasons are within 5 points of target on every round. The research doc carries the exact figures;
no engine constant is changed here.

Commands:
  python3 -m tools.t35_started_proxy build [--seasons 2015-2025] [--classes 2015-2021]
      [--out data/history/nfl_started_proxy_2015_2025.csv]
      [--summary data/history/t35_started_proxy_by_round.csv]
      [--report verify_output/t35/started_proxy.md]
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import math
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, "data", "history", ".cache")
DEFAULT_OUT = os.path.join(ROOT, "data", "history", "nfl_started_proxy_2015_2025.csv")
DEFAULT_SUMMARY = os.path.join(ROOT, "data", "history", "t35_started_proxy_by_round.csv")
DEFAULT_REPORT = os.path.join(ROOT, "verify_output", "t35", "started_proxy.md")

SHARE_START = 0.50              # P1: >= 50% of team side snaps in the game
SLOT_MIN_SHARE = 0.35           # P2: slot-ranked starter must also clear 35% of side snaps
GAMES_STARTED_SEASON = 8        # JR: 8+ games started at own position
SPECIALIST_POSITIONS = {"K", "P", "LS"}
SLOTS = {
    "QB": 1, "RB": 1, "FB": 1, "HB": 1, "WR": 2, "TE": 1, "T": 2, "G": 2, "C": 1, "OL": 1,
    "DE": 2, "DT": 2, "NT": 1, "LB": 3, "CB": 2, "FS": 1, "SS": 1, "S": 1, "OLB": 2, "ILB": 2,
}
GROUP_ORDER = ("QB", "RB", "WR", "TE", "OL", "DL", "LB", "DB", "K", "P")
GROUPS = {
    "QB": {"QB"}, "RB": {"RB", "FB", "HB"}, "WR": {"WR"}, "TE": {"TE"},
    "OL": {"OT", "T", "OG", "G", "C", "OL"}, "DL": {"DE", "DT", "NT", "DL"},
    "LB": {"LB", "OLB", "ILB", "MLB"}, "DB": {"CB", "S", "SAF", "FS", "SS", "DB"},
    "K": {"K"}, "P": {"P"},
}


def _int(v, default=0):
    try:
        return int(float(v)) if v not in (None, "", "NA") else default
    except (TypeError, ValueError):
        return default


def _num(v):
    try:
        return float(v) if v not in (None, "", "NA") else 0.0
    except (TypeError, ValueError):
        return 0.0


def position_group(position):
    p = str(position or "").upper().strip().split("/")[0]
    for g, members in GROUPS.items():
        if p in members:
            return g
    return None


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def game_side_shares(rows):
    """Add side, snaps, share, p1_started, p2_started, position_group to REG snap-count rows.

    Pure: input rows are dicts from `nflverse_snap_counts_<season>.csv`; returns new dict rows.
    `rows` may span many seasons; grouping keys always include game_id (unique with season)."""
    reg = [r for r in rows if str(r.get("game_type") or "").upper() == "REG"]
    max_off, max_def = {}, {}
    for r in reg:
        key = (r.get("game_id"), r.get("team"))
        max_off[key] = max(max_off.get(key, 0.0), _num(r.get("offense_snaps")))
        max_def[key] = max(max_def.get(key, 0.0), _num(r.get("defense_snaps")))
    out = []
    for r in reg:
        off, de = _num(r.get("offense_snaps")), _num(r.get("defense_snaps"))
        snaps = max(off, de)
        if snaps <= 0:
            continue
        side = "D" if de > off else "O"
        key = (r.get("game_id"), r.get("team"))
        side_max = max_def.get(key, 0.0) if side == "D" else max_off.get(key, 0.0)
        share = (snaps / side_max) if side_max > 0 else 0.0
        pos = str(r.get("position") or "").split("/")[0].strip().upper()
        out.append({
            "season": _int(r.get("season")), "game_id": r.get("game_id"), "week": _int(r.get("week")),
            "team": r.get("team"), "pfr_player_id": r.get("pfr_player_id"), "player": r.get("player"),
            "position": pos, "position_group": position_group(pos), "side": side,
            "snaps": snaps, "share": round(share, 4),
        })
    # P2 slot rank within team-game-side-exact-position
    out.sort(key=lambda x: (x["game_id"], x["team"], x["side"], x["position"], -x["snaps"],
                            str(x["pfr_player_id"] or ""), str(x["player"] or "")))
    rank = collections.defaultdict(int)
    for r in out:
        k = (r["game_id"], r["team"], r["side"], r["position"])
        rank[k] += 1
        r["position_rank"] = rank[k]
        cap = SLOTS.get(r["position"], 1)
        r["p1_started"] = r["share"] >= SHARE_START
        r["p2_started"] = r["position_rank"] <= cap and r["share"] >= SLOT_MIN_SHARE
    return out


def player_season_started(game_rows):
    """Aggregate per (season, pfr_player_id): games with a snap, started games P1/P2, season started."""
    agg = {}
    for r in game_rows:
        pid = r.get("pfr_player_id")
        if not pid:
            continue
        key = (r["season"], pid)
        a = agg.setdefault(key, {
            "season": r["season"], "pfr_player_id": pid, "player": r.get("player") or "",
            "position": r.get("position") or "", "position_group": r.get("position_group") or "",
            "games_with_snap": 0, "started_games_p1": 0, "started_games_p2": 0,
        })
        a["games_with_snap"] += 1
        a["started_games_p1"] += int(r["p1_started"])
        a["started_games_p2"] += int(r["p2_started"])
    for a in agg.values():
        a["season_started_p1"] = a["started_games_p1"] >= GAMES_STARTED_SEASON
        a["season_started_p2"] = a["started_games_p2"] >= GAMES_STARTED_SEASON
    return agg


def player_totals(season_agg, seasons=None):
    """{pfr_player_id: {proxy_seasons_started_p1, proxy_seasons_started_p2, started_games_p1,
    started_games_p2, games_with_snap, position, player}} across the given seasons (all by default)."""
    out = {}
    for (season, pid), a in season_agg.items():
        if seasons is not None and season not in seasons:
            continue
        t = out.setdefault(pid, {
            "pfr_player_id": pid, "player": a["player"], "position": a["position"],
            "position_group": a["position_group"], "proxy_seasons_started_p1": 0,
            "proxy_seasons_started_p2": 0, "started_games_p1": 0, "started_games_p2": 0,
            "games_with_snap": 0,
        })
        t["proxy_seasons_started_p1"] += int(a["season_started_p1"])
        t["proxy_seasons_started_p2"] += int(a["season_started_p2"])
        t["started_games_p1"] += a["started_games_p1"]
        t["started_games_p2"] += a["started_games_p2"]
        t["games_with_snap"] += a["games_with_snap"]
    return out


def calibrate(draft_rows, totals, classes=(2015, 2021)):
    """Join drafted classes to proxy totals and score against PFR `seasons_started`."""
    lo, hi = classes
    rows = []
    specialists_excluded = 0
    for d in draft_rows:
        season = _int(d.get("season"))
        if not (lo <= season <= hi):
            continue
        if str(d.get("position") or "").upper().strip() in SPECIALIST_POSITIONS:
            specialists_excluded += 1
            continue
        pid = (d.get("pfr_player_id") or "").strip()
        t = totals.get(pid, {})
        target = _int(d.get("seasons_started"))
        p1 = int(t.get("proxy_seasons_started_p1", 0))
        p2 = int(t.get("proxy_seasons_started_p2", 0))
        rows.append({
            "draft_season": season, "round": _int(d.get("round")), "pick": _int(d.get("pick")),
            "team": d.get("team") or "", "gsis_id": d.get("gsis_id") or "",
            "pfr_player_id": pid, "player_name": d.get("pfr_player_name") or "",
            "position": d.get("position") or "", "target_seasons_started": target,
            "proxy_seasons_started_p1": p1, "proxy_seasons_started_p2": p2,
            "started_games_p1": int(t.get("started_games_p1", 0)),
            "started_games_p2": int(t.get("started_games_p2", 0)),
            "games_with_snap": int(t.get("games_with_snap", 0)),
            "in_snap_counts": bool(t),
        })
    n = len(rows)
    exact1 = sum(1 for r in rows if r["target_seasons_started"] == r["proxy_seasons_started_p1"])
    exact2 = sum(1 for r in rows if r["target_seasons_started"] == r["proxy_seasons_started_p2"])
    w1 = sum(1 for r in rows if abs(r["target_seasons_started"] - r["proxy_seasons_started_p1"]) <= 1)
    w2 = sum(1 for r in rows if abs(r["target_seasons_started"] - r["proxy_seasons_started_p2"]) <= 1)
    by_round = {}
    for rnd in range(1, 8):
        group = [r for r in rows if r["round"] == rnd]
        g = len(group)
        if not g:
            continue
        by_round[rnd] = {
            "round": rnd, "n": g,
            "target_share_2plus": round(sum(1 for r in group if r["target_seasons_started"] >= 2) / g, 4),
            "p1_share_2plus": round(sum(1 for r in group if r["proxy_seasons_started_p1"] >= 2) / g, 4),
            "p2_share_2plus": round(sum(1 for r in group if r["proxy_seasons_started_p2"] >= 2) / g, 4),
        }
    def corr(a, b):
        if len(a) < 2:
            return None
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        va = sum((x - ma) ** 2 for x in a)
        vb = sum((x - mb) ** 2 for x in b)
        if va <= 0 or vb <= 0:
            return None
        return round(sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb), 4)
    targets = [r["target_seasons_started"] for r in rows]
    return {
        "classes": [lo, hi], "n": n, "n_in_snap_counts": sum(1 for r in rows if r["in_snap_counts"]),
        "specialists_excluded": specialists_excluded,
        "p1_exact_share": round(exact1 / n, 4) if n else None,
        "p1_within1_share": round(w1 / n, 4) if n else None,
        "p1_mean_diff": round(sum(r["target_seasons_started"] - r["proxy_seasons_started_p1"] for r in rows) / n, 3) if n else None,
        "p1_corr": corr(targets, [r["proxy_seasons_started_p1"] for r in rows]),
        "p2_exact_share": round(exact2 / n, 4) if n else None,
        "p2_within1_share": round(w2 / n, 4) if n else None,
        "p2_mean_diff": round(sum(r["target_seasons_started"] - r["proxy_seasons_started_p2"] for r in rows) / n, 3) if n else None,
        "p2_corr": corr(targets, [r["proxy_seasons_started_p2"] for r in rows]),
        "by_round": [by_round[r] for r in sorted(by_round)],
        "rows": rows,
    }


def build_tables(draft_rows, snap_rows, classes=(2015, 2021), seasons=None):
    game_rows = game_side_shares(snap_rows)
    season_agg = player_season_started(game_rows)
    totals = player_totals(season_agg, seasons=seasons)
    cal = calibrate(draft_rows, totals, classes=classes)
    all_rows = []
    season_lo = min(seasons) if seasons else 2015
    season_hi = max(seasons) if seasons else 2026
    for d in draft_rows:
        ds = _int(d.get("season"))
        if not (season_lo <= ds <= season_hi):
            continue
        pid = (d.get("pfr_player_id") or "").strip()
        t = totals.get(pid, {})
        pos = str(d.get("position") or "")
        all_rows.append({
            "draft_season": ds, "round": _int(d.get("round")), "pick": _int(d.get("pick")),
            "team": d.get("team") or "", "gsis_id": d.get("gsis_id") or "",
            "pfr_player_id": pid, "player_name": d.get("pfr_player_name") or "",
            "position": pos,
            "target_seasons_started": _int(d.get("seasons_started")),
            "proxy_seasons_started_p1": int(t.get("proxy_seasons_started_p1", 0)),
            "proxy_seasons_started_p2": int(t.get("proxy_seasons_started_p2", 0)),
            "started_games_p1": int(t.get("started_games_p1", 0)),
            "started_games_p2": int(t.get("started_games_p2", 0)),
            "games_with_snap": int(t.get("games_with_snap", 0)),
            "in_calibration_class": (classes[0] <= ds <= classes[1]
                                     and pos.upper().strip() not in SPECIALIST_POSITIONS),
        })
    return cal, all_rows, season_agg


OUT_COLUMNS = (
    "draft_season", "round", "pick", "team", "gsis_id", "pfr_player_id", "player_name", "position",
    "target_seasons_started", "proxy_seasons_started_p1", "proxy_seasons_started_p2",
    "started_games_p1", "started_games_p2", "games_with_snap", "in_calibration_class",
)
SUMMARY_COLUMNS = ("round", "n", "target_share_2plus", "p1_share_2plus", "p2_share_2plus")


def write_csv(rows, path, cols):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(cols), lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in cols})


def render_report(cal, total_games_seasons):
    lines = [
        "# T-35 own-position snap-count started proxy",
        "",
        f"- source: cached nflverse/PFR snap counts 2015-2025 (REG) + draft_picks.csv (nflverse-data CC-BY-4.0)",
        f"- calibration cohort: drafted classes {cal['classes'][0]}-{cal['classes'][1]}, n={cal['n']} "
        f"({cal['n_in_snap_counts']} present in snap counts; specialists K/P/LS excluded: "
        f"{cal.get('specialists_excluded', 0)})",
        f"- P1 share≥{SHARE_START:.0%}: exact {cal['p1_exact_share']:.1%}, within ±1 {cal['p1_within1_share']:.1%}, "
        f"mean target−proxy {cal['p1_mean_diff']:+.2f}, corr {cal['p1_corr']}",
        f"- P2 own-position slot replay: exact {cal['p2_exact_share']:.1%}, within ±1 {cal['p2_within1_share']:.1%}, "
        f"mean target−proxy {cal['p2_mean_diff']:+.2f}, corr {cal['p2_corr']}",
        "",
        "| Round | n | target 2+ started | P1 2+ | P2 2+ |",
        "|---:|---:|---:|---:|---:|",
    ]
    for r in cal["by_round"]:
        lines.append(f"| {r['round']} | {r['n']} | {r['target_share_2plus']:.1%} | "
                     f"{r['p1_share_2plus']:.1%} | {r['p2_share_2plus']:.1%} |")
    lines += ["", f"Snap-count season rows: {total_games_seasons} player-seasons."]
    return "\n".join(lines) + "\n"


def cmd_build(args):
    lo, hi = (int(x) for x in args.seasons.split("-")) if "-" in args.seasons else (
        int(args.seasons), int(args.seasons))
    seasons = set(range(lo, hi + 1))
    snap_rows = []
    for s in range(lo, hi + 1):
        p = os.path.join(args.cache_dir, f"nflverse_snap_counts_{s}.csv")
        if not os.path.exists(p):
            raise SystemExit(f"missing cached snap counts: {p}")
        snap_rows.extend(read_csv(p))
    draft_rows = read_csv(os.path.join(args.cache_dir, "nflverse_draft_picks.csv"))
    classes = tuple(int(x) for x in args.classes.split("-")) if "-" in args.classes else (
        int(args.classes), int(args.classes))
    cal, rows, season_agg = build_tables(draft_rows, snap_rows, classes=classes, seasons=seasons)
    write_csv(rows, args.out, OUT_COLUMNS)
    write_csv(cal["by_round"], args.summary, SUMMARY_COLUMNS)
    report = render_report(cal, len(season_agg))
    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        f.write(report)
    doc = {k: v for k, v in cal.items() if k != "rows"}
    doc.update({"out": args.out, "summary": args.summary, "seasons": [lo, hi],
                "player_seasons": len(season_agg)})
    print(json.dumps(doc, indent=2))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the committed started-proxy CSV from cached snap counts")
    b.add_argument("--cache-dir", default=CACHE_DIR)
    b.add_argument("--seasons", default="2015-2025")
    b.add_argument("--classes", default="2015-2021")
    b.add_argument("--out", default=DEFAULT_OUT)
    b.add_argument("--summary", default=DEFAULT_SUMMARY)
    b.add_argument("--report", default=DEFAULT_REPORT)
    b.set_defaults(func=cmd_build)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
