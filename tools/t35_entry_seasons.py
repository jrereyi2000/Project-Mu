"""Real-NFL entry seasons and snapshot-origin resolution (T-35, gap a).

The tuning replay approximates a snapshot-origin player's entry season as
`first_replay_season - years_pro` (engines/tuning/progression_fit.py). That approximation is exact
when a player has been on a roster every season since his rookie year and later (too late) when
seasons are invisible to the snapshot (missed seasons, practice squads, late bloomers). T-35's gap
(a) is a real-NFL entry-season reference built from public nflverse data:

  players.csv        rookie_season (1974-2026), draft_year/round/pick/team, last_season, status
  draft_picks.csv    the drafted class (season, round, pick, team, gsis_id, ...)
  roster_<year>.csv  first season on a roster (2015-2025 cache), for cross-checking

This module is offline by default and writes only committed derived CSV/report files under
`data/history/` and `verify_output/`; it never touches a database. Raw nflverse files stay in the
git-ignored `data/history/.cache/` (nflverse-data, CC-BY-4.0; see
docs/reference/T35_DATA_GAPS_RESEARCH.md for sources, dates and licences).

Commands:
  python3 -m tools.t35_entry_seasons build [--min-season 2015]
      [--out data/history/nfl_entry_seasons.csv] [--report verify_output/t35/entry_seasons.md]
  python3 -m tools.t35_entry_seasons resolve <snapshot.json> [--season YEAR]
      [--out verify_output/t35/entry_seasons_resolve.csv]
      [--report verify_output/t35/entry_seasons_resolve.md]

`build` emits one row per real player with last or rookie season >= --min-season:
  gsis_id, display_name, position, position_group, rookie_season, draft_year, draft_round,
  draft_pick, draft_team, first_roster_season, last_season, status, entry_source

`resolve` links a pc_save_reader snapshot's players to the real table through
engines/nfl_history/link.py (the same matching/link review the nfl_history loader uses) and
quantifies the snapshot proxy against the real rookie season. It is read-only: it reports links
and misses, never writes a link or a database row.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

CACHE_DIR = os.path.join(ROOT, "data", "history", ".cache")
PLAYERS_CSV = "nflverse_players.csv"
DRAFT_CSV = "nflverse_draft_picks.csv"
ROSTERS_2026 = os.path.join(ROOT, "data", "history", "rosters_2026.csv")
DEFAULT_OUT = os.path.join(ROOT, "data", "history", "nfl_entry_seasons.csv")
DEFAULT_REPORT = os.path.join(ROOT, "verify_output", "t35", "entry_seasons.md")
DEFAULT_RESOLVE_CSV = os.path.join(ROOT, "verify_output", "t35", "entry_seasons_resolve.csv")
DEFAULT_RESOLVE_REPORT = os.path.join(ROOT, "verify_output", "t35", "entry_seasons_resolve.md")

ENTRY_COLUMNS = (
    "gsis_id", "display_name", "position", "position_group", "rookie_season", "draft_year",
    "draft_round", "draft_pick", "draft_team", "first_roster_season", "last_season", "status",
    "entry_source",
)


def _int(v, default=None):
    if v is None or str(v).strip() in ("", "NA", "None"):
        return default
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return default


def _text(v):
    if v is None:
        return None
    s = str(v).strip()
    return s if s and s.upper() != "NA" else None


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def first_roster_seasons(roster_rows):
    """{gsis_id: earliest roster season} from nflverse roster rows (season column)."""
    out = {}
    for r in roster_rows:
        g, s = _text(r.get("gsis_id")), _int(r.get("season"))
        if g and s is not None:
            out[g] = min(s, out.get(g, s))
    return out


def build_entry_index(players_rows, draft_rows, roster_first, min_season=2015):
    """One entry-season row per real player (last or rookie season >= min_season).

    `rookie_season` from nflverse players.csv is the primary real entry season (it is populated for
    every player in the 2026-12-17 release); draft_year and first roster season are carried as
    cross-checks and as fallbacks when a future release leaves rookie_season blank.
    """
    draft = {}
    for r in sorted(draft_rows, key=lambda x: (_int(x.get("season"), 0), _int(x.get("pick"), 0))):
        g = _text(r.get("gsis_id"))
        if g:
            draft[g] = r
    out = []
    for r in players_rows:
        gsis = _text(r.get("gsis_id"))
        if not gsis:
            continue
        rookie = _int(r.get("rookie_season"))
        draft_year = _int(r.get("draft_year"))
        first_roster = roster_first.get(gsis)
        last = _int(r.get("last_season"))
        if min_season is not None and max(x for x in (rookie or -1, last or -1) if x is not None) < min_season:
            continue
        dp = draft.get(gsis, {})
        if rookie is not None:
            entry, source = rookie, "rookie_season"
        elif draft_year is not None:
            entry, source = draft_year, "draft_year"
        elif first_roster is not None:
            entry, source = first_roster, "first_roster_season"
        else:
            entry, source = None, "unknown"
        out.append({
            "gsis_id": gsis,
            "display_name": _text(r.get("display_name")) or "",
            "position": _text(r.get("position")) or "",
            "position_group": _text(r.get("position_group")) or "",
            "rookie_season": entry,
            "draft_year": draft_year,
            "draft_round": _int(r.get("draft_round")) if _int(r.get("draft_round")) is not None
                           else _int(dp.get("round")),
            "draft_pick": _int(r.get("draft_pick")) if _int(r.get("draft_pick")) is not None
                          else _int(dp.get("pick")),
            "draft_team": _text(r.get("draft_team")) or _text(dp.get("team")),
            "first_roster_season": first_roster,
            "last_season": last,
            "status": _text(r.get("status")) or "",
            "entry_source": source,
        })
    out.sort(key=lambda x: (x["rookie_season"] if x["rookie_season"] is not None else 9999, x["display_name"]))
    return out


def write_entry_csv(rows, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(ENTRY_COLUMNS))
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in ENTRY_COLUMNS})


def summary(rows, players_rows):
    seasons = [r["rookie_season"] for r in rows if r["rookie_season"] is not None]
    src = collections.Counter(r["entry_source"] for r in rows)
    drafted = sum(1 for r in rows if r["draft_round"] in range(1, 8))
    exact_roster = sum(1 for r in rows
                       if r["first_roster_season"] is not None and r["rookie_season"] == r["first_roster_season"])
    with_roster = sum(1 for r in rows if r["first_roster_season"] is not None)
    return {
        "players_in_release": len(players_rows),
        "rows_committed": len(rows),
        "season_min": min(seasons) if seasons else None,
        "season_max": max(seasons) if seasons else None,
        "entry_sources": dict(src),
        "drafted_rounds_1_7": drafted,
        "rookie_equals_first_roster": exact_roster,
        "rookie_compared_to_roster": with_roster,
    }


def _normalized_people(players_rows):
    """players.csv dict rows -> the dict shape link.real_side expects (int seasons, height_in)."""
    from engines.nfl_history import link
    out = []
    for r in players_rows:
        out.append({
            "gsis_id": _text(r.get("gsis_id")),
            "display_name": _text(r.get("display_name")),
            "first_name": _text(r.get("first_name")),
            "last_name": _text(r.get("last_name")),
            "position": _text(r.get("position")),
            "espn_id": _text(r.get("espn_id")),
            "rookie_season": _int(r.get("rookie_season")),
            "last_season": _int(r.get("last_season")),
            "draft_year": _int(r.get("draft_year")),
            "college": _text(r.get("college_name")),
            "height_in": link._height(r.get("height")),
            "weight": _int(r.get("weight")),
        })
    return out


def snapshot_mu_players(snapshot, season=None):
    """MuPlayer objects for a pc_save_reader snapshot's non-Draft players (same fields link.match
    reads for database players: pgid, names, position, team abbreviation, years_pro, age, OVR, draft
    year from year_drafted, height, weight)."""
    from engines.nfl_history import link
    meta_season = (snapshot.get("season") or {}).get("calendar_year")
    cal = season or meta_season or 2026
    teams = {t.get("team_index"): _text(t.get("short_name")) for t in snapshot.get("teams") or []}
    out = []
    for p in snapshot.get("players") or []:
        if p.get("status") in ("Draft", "Created"):
            continue
        yd = p.get("year_drafted")
        draft = None
        if isinstance(yd, int):
            draft = yd if yd > 1900 else link.DRAFT_YEAR_BASE + yd
        pgid = p.get("pgid")
        if pgid is None:
            continue
        out.append(link.MuPlayer(
            player_id=int(pgid), pgid=int(pgid),
            first_name=_text(p.get("first_name")) or "",
            last_name=_text(p.get("last_name")) or "",
            position=_text(p.get("position")), team=teams.get(p.get("team_index")),
            years_of_experience=p.get("years_pro"), age=p.get("age"), overall=p.get("overall"),
            draft_year=draft, height_in=p.get("height_in"), weight=p.get("weight_lbs"),
            season=cal,
        ))
    return out, cal


def resolve_snapshot(snapshot, players_rows, rosters_2026_rows, overrides=(), season=None):
    """Match snapshot players to real people and compare proxy entry season with real rookie season.

    proxy_entry = snapshot season - years_pro (the replay's current approximation). diff =
    real rookie_season - proxy_entry (positive: proxy is earlier than reality, negative: the proxy
    is later, i.e. invisible seasons before the snapshot)."""
    from engines.nfl_history import link
    mu_players, cal = snapshot_mu_players(snapshot, season)
    people = link.real_side(_normalized_people(players_rows), rosters_2026_rows, season=cal)
    res = link.match(mu_players, people, overrides)
    by_gsis = {p.gsis_id: p for p in people}
    by_id = {m.player_id: m for m in mu_players}
    rows = []
    diffs = collections.Counter()
    for l in res.links:
        mu, rp = by_id[l["player_id"]], by_gsis.get(l["gsis_id"])
        if rp is None:
            continue
        proxy = None if mu.years_of_experience is None else cal - int(mu.years_of_experience)
        real = rp.rookie_season
        diff = None if (real is None or proxy is None) else real - proxy
        if diff is not None:
            diffs[diff] += 1
        rows.append({
            "pgid": mu.pgid, "full_name": mu.full_name, "position": mu.position or "",
            "team": mu.team or "", "years_pro": mu.years_of_experience,
            "proxy_entry": proxy, "real_rookie_season": real, "real_draft_year": rp.draft_year,
            "diff_real_minus_proxy": diff, "gsis_id": l["gsis_id"], "method": l.get("method"),
            "score": l.get("score"),
        })
    compared = [r for r in rows if r["diff_real_minus_proxy"] is not None]
    n = len(compared)
    exact = sum(1 for r in compared if r["diff_real_minus_proxy"] == 0)
    within1 = sum(1 for r in compared if abs(r["diff_real_minus_proxy"]) <= 1)
    return {
        "snapshot_season": cal,
        "players_in_snapshot": len(snapshot.get("players") or []),
        "mu_players": len(mu_players),
        "linked": len(res.links),
        "ambiguous": len(res.ambiguous),
        "fuzzy": len(res.fuzzy),
        "unmatched": len(res.unmatched),
        "compared": n,
        "exact": exact,
        "within1": within1,
        "exact_share": round(exact / n, 4) if n else None,
        "within1_share": round(within1 / n, 4) if n else None,
        "mean_diff": round(sum(r["diff_real_minus_proxy"] for r in compared) / n, 3) if n else None,
        "diff_histogram": dict(sorted(diffs.items())),
        "missed_seasons_ge_2": sum(1 for r in compared if r["diff_real_minus_proxy"] <= -2),
        "rows": rows,
        "unmatched_names": sorted(m.full_name for m in res.unmatched)[:50],
        "ambiguous_names": sorted({a["player"].full_name for a in res.ambiguous})[:50],
    }


def render_build_report(summary_doc):
    s = summary_doc
    lines = [
        "# T-35 entry-season table (real nflverse history)",
        "",
        f"- source: `data/history/.cache/{PLAYERS_CSV}` + `{DRAFT_CSV}` + `roster_*.csv` (nflverse-data CC-BY-4.0)",
        f"- real players in the release: **{s['players_in_release']:,}**; committed rows (min-selected): **{s['rows_committed']:,}**",
        f"- rookie seasons: **{s['season_min']}–{s['season_max']}**; entry source: {s['entry_sources']}",
        f"- drafted (round 1–7): **{s['drafted_rounds_1_7']:,}**; rookie_season == first roster season: "
        f"{s['rookie_equals_first_roster']}/{s['rookie_compared_to_roster']}",
    ]
    return "\n".join(lines) + "\n"


def render_resolve_report(doc):
    lines = [
        "# Snapshot entry-season resolution",
        "",
        f"- snapshot season: {doc['snapshot_season']}; snapshot players: {doc['players_in_snapshot']}; "
        f"non-Draft/Created: {doc['mu_players']}",
        f"- linked: **{doc['linked']}**; fuzzy: {doc['fuzzy']}; ambiguous: {doc['ambiguous']}; "
        f"unmatched: {doc['unmatched']}",
        f"- compared with real rookie season: **{doc['compared']}**; exact proxy: **{doc['exact']}** "
        f"({doc['exact_share']}); within ±1: {doc['within1']} ({doc['within1_share']}); "
        f"mean real−proxy: {doc['mean_diff']}; missed ≥2 seasons before the snapshot (proxy ≥2 years late): "
        f"{doc['missed_seasons_ge_2']}",
        f"- diff histogram: {doc['diff_histogram']}",
        "",
        "A positive diff means the snapshot proxy is earlier than the real rookie season; a negative diff means the "
        "proxy is later because seasons before the snapshot are invisible (missed seasons, late entrants, UDFAs).",
    ]
    return "\n".join(lines) + "\n"


def cmd_build(args):
    cache = args.cache_dir
    players = read_csv(os.path.join(cache, PLAYERS_CSV))
    draft = read_csv(os.path.join(cache, DRAFT_CSV))
    roster_rows = []
    for name in sorted(os.listdir(cache)):
        if name.startswith("nflverse_roster_") and name.endswith(".csv"):
            roster_rows.extend(read_csv(os.path.join(cache, name)))
    roster_first = first_roster_seasons(roster_rows)
    rows = build_entry_index(players, draft, roster_first, min_season=args.min_season)
    write_entry_csv(rows, args.out)
    doc = summary(rows, players)
    report = render_build_report(doc)
    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        f.write(report)
    doc["out"] = args.out
    print(json.dumps(doc, indent=2))
    return 0


def cmd_resolve(args):
    from engines.nfl_history import link
    with open(args.snapshot, encoding="utf-8") as f:
        snapshot = json.load(f)
    cache = args.cache_dir
    players = read_csv(os.path.join(cache, PLAYERS_CSV))
    rosters_2026 = read_csv(ROSTERS_2026) if os.path.exists(ROSTERS_2026) else []
    overrides = link.read_overrides(link.OVERRIDES_CSV)
    doc = resolve_snapshot(snapshot, players, rosters_2026, overrides, season=args.season)
    rows = doc.pop("rows")
    doc["snapshot"] = os.path.relpath(args.snapshot, ROOT)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        cols = ["pgid", "full_name", "position", "team", "years_pro", "proxy_entry", "real_rookie_season",
                "real_draft_year", "diff_real_minus_proxy", "gsis_id", "method", "score"]
        with open(args.out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow(r)
    if args.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2, default=str)
    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    with open(args.report, "w", encoding="utf-8") as f:
        f.write(render_resolve_report(doc))
    print(render_resolve_report(doc))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the committed entry-season CSV from the nflverse cache")
    b.add_argument("--cache-dir", default=CACHE_DIR)
    b.add_argument("--min-season", type=int, default=2015)
    b.add_argument("--out", default=DEFAULT_OUT)
    b.add_argument("--report", default=DEFAULT_REPORT)
    b.set_defaults(func=cmd_build)
    r = sub.add_parser("resolve", help="resolve a snapshot's players to real entry seasons (read-only)")
    r.add_argument("snapshot")
    r.add_argument("--season", type=int, default=None)
    r.add_argument("--cache-dir", default=CACHE_DIR)
    r.add_argument("--out", default=DEFAULT_RESOLVE_CSV)
    r.add_argument("--json-out", default=None)
    r.add_argument("--report", default=DEFAULT_RESOLVE_REPORT)
    r.set_defaults(func=cmd_resolve)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
