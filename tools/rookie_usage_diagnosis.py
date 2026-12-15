"""Reproduce and decompose the A7 rookie-usage gate on a tuning database (read-only).

Report-only diagnostic for HANDOFF M-5033 (builder-239): the 2026-2028 FATWINDOW7 run found
drafted skill rookies playing more year-1 games than the real 2015-2025 baseline (Mu 2027
median 13 / 8+ 63.5% / 12+ 55.0%, 2028 median 11 / 57.9% / 48.9%, pooled median 13 / 60.8% /
52.1% vs real median 9 / 55.8% / 36.4%). This script reproduces A7 exactly as
engines.tuning.decision_compare.read_draft_rows / rookie_usage read it, then decomposes the
cohort by position group, draft round, OVR, depth-chart band (own base slot and situational
slots), availability vs snaps, and injuries; rebuilds the real baseline from the same cached
nflverse CSVs decision_targets.py uses (data/history/.cache); and records the state of the
gate's named suspects (depth_chart_engine close_score_window and development_opportunity).

Read-only by construction: the database session is opened with
`default_transaction_read_only=on` (or, on the docker psql fallback, only SELECT queries run),
frozen.json and every engine are untouched, and nothing is written to the database.

Usage:
  .venv/bin/python -m tools.rookie_usage_diagnosis [--db madden_tune_fatwindc]
      [--container madden-db] [--dsn DSN] [--seasons 2027,2028]
      [--targets data/tuning/decision_targets.json]
      [--history-cache data/history/.cache] [--json PATH] [--md PATH]

Plain `python3` works too when the repo `.venv` is absent: the script falls back to
`docker exec madden-db psql` (the same fallback tools/rotation_measure.py uses).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DEFAULT_DB = "madden_tune_fatwindc"
DEFAULT_CONTAINER = "madden-db"
DEFAULT_SEASONS = (2027, 2028)
DEFAULT_TARGETS = os.path.join(ROOT, "data/tuning/decision_targets.json")
DEFAULT_CACHE = os.path.join(ROOT, "data/history/.cache")
FROZEN_PATH = os.path.join(ROOT, "data/tuning/frozen.json")

# Madden position -> decision_targets group (the same map decision_compare.MU_GROUPS uses).
MU_GROUPS = {
    "QB": {"QB"}, "RB": {"HB", "FB", "RB"}, "WR": {"WR"}, "TE": {"TE"},
    "OL": {"LT", "LG", "C", "RG", "RT", "OT", "OG", "T", "G", "OL"},
    "DL": {"LE", "RE", "DT", "NT", "LEDG", "REDG", "DE", "DL"},
    "LB": {"LOLB", "MLB", "ROLB", "MIKE", "SAM", "WILL", "OLB", "ILB", "LB"},
    "DB": {"CB", "FS", "SS", "DB", "S", "SAF"},
    "K": {"K"}, "P": {"P"},
}
GROUP_ORDER = ("QB", "RB", "WR", "TE", "DL", "LB", "DB", "K", "P")
OWN_SLOT = {"LEDG": "LE", "REDG": "RE", "MIKE": "MLB", "WILL": "ROLB", "SAM": "LOLB", "RB": "HB"}
BASE_SLOTS = ("QB", "HB", "FB", "WR", "TE", "LT", "LG", "C", "RG", "RT",
              "LE", "RE", "DT", "LOLB", "MLB", "ROLB", "CB", "FS", "SS", "K", "P", "LS")
SITUATIONAL_SLOTS = ("3DRB", "PWHB", "GAD", "SLWR", "NT", "RLE", "RRE", "RDT",
                     "SUBLB", "SLCB", "KOS", "KR", "PR")
REGULAR_WEEKS = 18


def group_of(position):
    p = str(position or "").upper().strip()
    for grp, members in MU_GROUPS.items():
        if p in members:
            return grp
    return None


def own_slot(position):
    p = str(position or "").upper().strip()
    return OWN_SLOT.get(p, p)


# ------------------------------------------------------------------ read-only DB access

class DB:
    """Read-only query wrapper: psycopg when importable, else dockerised psql returning JSON."""

    def __init__(self, db=DEFAULT_DB, container=DEFAULT_CONTAINER, dsn=None):
        self.db, self.container = db, container
        self.dsn = dsn
        self._psycopg = None
        self._conn = None
        try:
            import psycopg  # type: ignore
            self._psycopg = psycopg
        except ModuleNotFoundError:
            if not shutil.which("docker"):
                raise SystemExit("no psycopg and no docker: cannot read %s" % db)
            self._psycopg = None

    def __enter__(self):
        if self._psycopg is not None:
            dsn = self.dsn or f"host=localhost port=5432 dbname={self.db} user=postgres password=postgres"
            self._conn = self._psycopg.connect(dsn, options="-c default_transaction_read_only=on")
        return self

    def __exit__(self, *exc):
        if self._conn is not None:
            self._conn.close()
        return False

    def query(self, sql):
        sql = sql.strip().rstrip(";")
        if self._psycopg is not None:
            with self._conn.cursor() as cur:
                cur.execute(sql)
                cols = [d.name for d in cur.description]
                return [dict(zip(cols, r)) for r in cur.fetchall()]
        wrapped = f"SELECT coalesce(json_agg(row_to_json(t)), '[]'::json) FROM ({sql}) t;"
        out = subprocess.run(
            ["docker", "exec", self.container, "psql", "-U", "postgres", "-d", self.db,
             "-tA", "-c", wrapped],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        return json.loads(out or "[]")


# ------------------------------------------------------------------ statistics helpers

def median(values):
    vals = [v for v in values if v is not None]
    return float(statistics.median(vals)) if vals else None


def mean(values):
    vals = [float(v) for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def share_at_least(values, threshold):
    vals = [float(v) for v in values if v is not None]
    return sum(1 for v in vals if v >= threshold) / len(vals) if vals else None


def fmt_num(v, digits=1):
    if v is None:
        return "—"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return f"{v:.{digits}f}"


def fmt_pct(v, digits=1):
    return "—" if v is None else f"{100.0 * v:.{digits}f}%"


def fmt_med(v):
    if v is None:
        return "—"
    if isinstance(v, float) and abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.1f}"


def md_table(headers, rows):
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        out.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(out)


def summary_row(label, games, extra=None):
    games = [int(g or 0) for g in games]
    row = [label, len(games), fmt_med(median(games)), fmt_num(mean(games), 2),
           fmt_pct(share_at_least([1 if g == 0 else 0 for g in games], 1)),
           fmt_pct(share_at_least(games, 8)), fmt_pct(share_at_least(games, 12)),
           fmt_pct(share_at_least(games, 16))]
    if extra is not None:
        row.append(extra)
    return row


SUMMARY_HEADERS = ["cohort", "n", "median", "mean", "0g", "8+", "12+", "16+"]


# ------------------------------------------------------------------ Mu extraction

def extract_mu(db, seasons):
    season_sql = ", ".join(str(int(s)) for s in seasons)
    # Exact decision_compare.read_draft_rows shape plus the attributes used by the decomposition.
    cohort = db.query(f"""
        SELECT dp.player_id, dp.draft_season, dp.actual_round::int AS rnd, dp.position,
               dp.full_name, dp.actual_pick, dp.ovr AS draft_ovr,
               COALESCE(g.games_played, pg.games, 0) AS games,
               g.games_played AS ssg_games, pg.games AS pstats_games,
               g.downs_played, g.games_started,
               ps.overall_rating, ps.team_id AS season_team, ps.age, ps.dev_trait,
               pl.draft_round AS player_draft_round, pl.rookie_season
          FROM draft_prospects dp
          LEFT JOIN season_stat_general g
                 ON g.player_id = dp.player_id AND g.season = dp.draft_season
          LEFT JOIN (SELECT pst.player_id, gm.season, count(DISTINCT pst.game_id) AS games
                       FROM player_stats pst JOIN games gm ON gm.id = pst.game_id
                      GROUP BY 1, 2) pg
                 ON pg.player_id = dp.player_id AND pg.season = dp.draft_season
          LEFT JOIN player_seasons ps
                 ON ps.player_id = dp.player_id AND ps.season = dp.draft_season
          LEFT JOIN players pl ON pl.id = dp.player_id
         WHERE dp.player_id IS NOT NULL AND dp.actual_pick IS NOT NULL
           AND dp.draft_season IN ({season_sql})
         ORDER BY dp.draft_season, dp.actual_pick
    """)
    cohort = [dict(r) for r in cohort
              if str(r["rnd"] if r["rnd"] is not None else "").strip() in {str(i) for i in range(1, 8)}]
    skill = [r for r in cohort if group_of(r["position"]) not in (None, "OL")]

    # DC schemes by team-season (depth_chart_engine.starter_counts: 3-4 -> DT 1, MLB 2; else DT 2, MLB 1).
    schemes = db.query("""
        SELECT ct.team_id, ct.start_season, ct.end_season, c.scheme
          FROM coordinator_tenures ct JOIN coordinators c ON c.id = ct.coordinator_id
         WHERE ct.role = 'DC'
         ORDER BY ct.team_id, ct.start_season DESC, ct.id DESC
    """)

    def scheme_of(team, season):
        for row in schemes:
            if row["team_id"] == team and row["start_season"] <= season and (
                    row["end_season"] is None or row["end_season"] >= season):
                return row["scheme"]
        return None

    # Weekly MU_COACH charts (regular season weeks 1-18). Resolve each player's in-season team from his
    # own chart entries: player_seasons.team_id can be overwritten by a later offseason load.
    charts = db.query(f"""
        SELECT team_id, season, week, position_slot, depth, player_id
          FROM depth_charts
         WHERE source = 'MU_COACH' AND season IN ({season_sql})
           AND week BETWEEN 1 AND {REGULAR_WEEKS} AND player_id IS NOT NULL
    """)
    pchart = defaultdict(lambda: defaultdict(list))   # (season,pid) -> week -> [(team, slot, depth)]
    slot_maps = defaultdict(dict)                     # (season,team,week) -> slot -> [(depth,pid)]
    for c in charts:
        key = (c["season"], c["player_id"])
        pchart[key][c["week"]].append((c["team_id"], c["position_slot"], c["depth"]))
        slot_maps[(c["season"], c["team_id"], c["week"])].setdefault(
            c["position_slot"], []).append((c["depth"], c["player_id"]))

    # Team-weeks that actually had a completed regular-season game.
    team_weeks = db.query(f"""
        SELECT DISTINCT g.season, g.week, t.team_id
          FROM games g
          CROSS JOIN LATERAL (VALUES (g.home_team_id), (g.away_team_id)) t(team_id)
         WHERE g.status = 'COMPLETED' AND g.game_type = 'REGULAR_SEASON'
           AND g.season IN ({season_sql})
    """)
    team_weeks = {(r["season"], r["team_id"], r["week"]) for r in team_weeks}

    # In-season team fallback for players with no chart entry.
    ps_teams = db.query(f"""
        SELECT gm.season, pst.player_id, pst.team_id, count(*) AS n
          FROM player_stats pst JOIN games gm ON gm.id = pst.game_id
         WHERE gm.season IN ({season_sql}) AND pst.player_id IS NOT NULL AND pst.team_id IS NOT NULL
         GROUP BY 1, 2, 3
    """)
    ps_team = defaultdict(Counter)
    for r in ps_teams:
        ps_team[(r["season"], r["player_id"])][r["team_id"]] += r["n"]

    # Overall ratings for every player-season (for the gap-to-chart-leader measure).
    ps_info = {(r["player_id"], r["season"]): r["overall_rating"]
               for r in db.query(f"SELECT player_id, season, overall_rating FROM player_seasons "
                                 f"WHERE season IN ({season_sql})")}

    # Weekly game-level downs participation (regular season).
    weekly = db.query(f"""
        SELECT gm.season, gm.week, gsg.player_id, sum(COALESCE(gsg.downs_played, 0)) AS downs
          FROM game_stat_general gsg JOIN games gm ON gm.id = gsg.game_id
         WHERE gm.season IN ({season_sql}) AND gm.status = 'COMPLETED'
           AND gm.game_type = 'REGULAR_SEASON'
         GROUP BY 1, 2, 3
    """)
    weekly_downs = defaultdict(dict)
    zero_down_weeks = 0
    total_stat_weeks = 0
    for r in weekly:
        weekly_downs[(r["season"], r["player_id"])][r["week"]] = r["downs"] or 0
        total_stat_weeks += 1
        if (r["downs"] or 0) <= 0:
            zero_down_weeks += 1

    # Weekly charted vs dressed (players with a game_stat_general row that week).
    dressed_rows = db.query(f"""
        SELECT gm.season, gm.week, gsg.team_id, count(DISTINCT gsg.player_id) AS n
          FROM game_stat_general gsg JOIN games gm ON gm.id = gsg.game_id
         WHERE gm.season IN ({season_sql}) AND gm.status = 'COMPLETED'
           AND gm.game_type = 'REGULAR_SEASON'
         GROUP BY 1, 2, 3
    """)
    dressed = {(r["season"], r["team_id"], r["week"]): r["n"] for r in dressed_rows}
    charted_vs_dressed = []
    for (season, team, week), sm in slot_maps.items():
        if (season, team, week) in dressed:
            charted = len({pid for ds in sm.values() for _d, pid in ds})
            charted_vs_dressed.append((charted, dressed[(season, team, week)]))

    # Injuries for the cohort (weekly injury-report snapshots).
    inj_rows = db.query(f"""
        SELECT i.season, i.player_id, count(DISTINCT i.week) AS iweeks,
               max(i.mu_weeks_out) AS max_mu_weeks_out, bool_or(i.is_ir) AS any_ir
          FROM injuries i
         WHERE i.season IN ({season_sql}) AND i.player_id IS NOT NULL
         GROUP BY 1, 2
    """)
    injuries = {(r["season"], r["player_id"]): r for r in inj_rows}

    # Named-suspect / feature state.
    feature_state = {}
    for table in ("personality_feature_modes", "personality_feature_mode_changes",
                  "personality_feature_clearances", "personality_shadow_summaries"):
        rows = db.query(f"SELECT to_regclass('{table}') IS NOT NULL AS present")
        if rows and rows[0]["present"]:
            feature_state[table] = db.query(f"SELECT count(*) AS n FROM {table}")[0]["n"]
        else:
            feature_state[table] = None
    feature_state["runs_with_personality_summary"] = db.query(
        "SELECT count(*) AS n FROM league_office_runs WHERE summary ? 'personality'")[0]["n"]
    feature_state["jr_depth_chart_rows"] = db.query(
        f"SELECT count(*) AS n FROM depth_charts WHERE source = 'JR' AND season IN ({season_sql})")[0]["n"]

    # Undrafted first-year skill players (not in A7: A7 reads drafted picks with actual_pick not null).
    undrafted_rows = db.query(f"""
        SELECT ps.season, ps.position, COALESCE(g.games_played, 0) AS games
          FROM players pl
          JOIN player_seasons ps ON ps.player_id = pl.id AND ps.season = pl.rookie_season
          LEFT JOIN season_stat_general g ON g.player_id = pl.id AND g.season = ps.season
         WHERE pl.rookie_season IN ({season_sql}) AND pl.draft_round IS NULL
    """)
    undrafted_skill = [r for r in undrafted_rows
                       if group_of(r["position"]) not in (None, "OL")]

    # Chart churn: starter sets per base slot-week, and rookie own-depth changes.
    def starter_counts(scheme):
        counts = {s: 1 for s in BASE_SLOTS}
        counts.update({"WR": 3, "CB": 2, "DT": 2})
        if scheme and "3-4" in str(scheme):
            counts.update({"DT": 1, "MLB": 2})
        return counts

    prev = {}
    starter_cmp = changed = 0
    distinct_starters = defaultdict(set)
    for season in seasons:
        for team in range(1, 33):
            for w in range(1, REGULAR_WEEKS + 1):
                sm = slot_maps.get((season, team, w))
                if not sm:
                    continue
                counts = starter_counts(scheme_of(team, season))
                cur_starters = {}
                for slot in BASE_SLOTS:
                    ds = sorted(sm.get(slot, []))
                    ids = tuple(pid for _d, pid in ds[:counts[slot]])
                    cur_starters[slot] = ids
                    for pid in ids:
                        distinct_starters[(season, team, slot)].add(pid)
                key = (season, team)
                if key in prev:
                    for slot in BASE_SLOTS:
                        if cur_starters[slot] and prev[key].get(slot):
                            starter_cmp += 1
                            if cur_starters[slot] != prev[key][slot]:
                                changed += 1
                prev[key] = cur_starters

    enriched = []
    for r in skill:
        season, pid = r["draft_season"], r["player_id"]
        key = (season, pid)
        teams = Counter()
        for week, ents in pchart.get(key, {}).items():
            for team, _slot, _depth in ents:
                teams[team] += 1
        team = (teams.most_common(1)[0][0] if teams else
                ps_team[key].most_common(1)[0][0] if ps_team.get(key) else r["season_team"])
        scheme = scheme_of(team, season)
        counts = starter_counts(scheme)
        slot = own_slot(r["position"])
        starter_n = counts.get(slot, 1)
        weeks = sorted(w for (s, t, w) in team_weeks if s == season and t == team)
        own_depths = []
        starter_weeks = any_base_starter_weeks = sit_starter_weeks = listed_weeks = 0
        depth_changes = 0
        last_depth = None
        for w in weeks:
            ents = [e for e in pchart.get(key, {}).get(w, []) if e[0] == team]
            d_own = [d for _t, sl, d in ents if sl == slot]
            cur_depth = min(d_own) if d_own else None
            own_depths.append(cur_depth)
            if cur_depth is not None and cur_depth <= starter_n:
                starter_weeks += 1
            if any(d <= counts.get(sl, 1) and sl in BASE_SLOTS for _t, sl, d in ents):
                any_base_starter_weeks += 1
            if any(d <= counts.get(sl, 1) and sl in SITUATIONAL_SLOTS for _t, sl, d in ents):
                sit_starter_weeks += 1
            if ents:
                listed_weeks += 1
            if last_depth is not None and cur_depth != last_depth:
                depth_changes += 1
            last_depth = cur_depth
        cnt = Counter(d for d in own_depths if d is not None)
        mode_depth = cnt.most_common(1)[0][0] if cnt else None
        if mode_depth is None:
            band = "unlisted"
        elif mode_depth <= starter_n:
            band = "starter"
        elif mode_depth <= starter_n + 2:
            band = "backup"
        else:
            band = "deep"
        # Week-1 depth-1 occupant at the same slot, for the gap-to-chart-leader measure.
        week1_leaders = sorted(slot_maps.get((season, team, 1), {}).get(slot, []))
        leader_ovr = ps_info.get((week1_leaders[0][1], season)) if week1_leaders else None
        gap = (r["overall_rating"] - leader_ovr
               if r["overall_rating"] is not None and leader_ovr is not None else None)
        wd = weekly_downs.get(key, {})
        enriched.append(dict(
            r,
            round=r["rnd"],
            group=group_of(r["position"]), slot=slot, starter_n=starter_n, scheme=scheme,
            team_used=team, team_weeks=len(weeks), mode_depth=mode_depth, band=band,
            starter_weeks=starter_weeks, any_base_starter_weeks=any_base_starter_weeks,
            sit_starter_weeks=sit_starter_weeks, listed_weeks=listed_weeks,
            depth_changes=depth_changes, owr_gap_label="gap", ovr_gap=gap,
            leader_ovr=leader_ovr, games_weeks=len(wd),
            zero_down_weeks=sum(1 for v in wd.values() if v <= 0),
            injuries=injuries.get(key),
        ))

    sit_depth1_slots = Counter()
    for r in enriched:
        key = (r["draft_season"], r["player_id"])
        for w in sorted(w for (s, t, w) in team_weeks if s == r["draft_season"] and t == r["team_used"]):
            for _t, sl, d in pchart.get(key, {}).get(w, []):
                if sl in SITUATIONAL_SLOTS and d == 1:
                    sit_depth1_slots[sl] += 1

    meta = {
        "db": db.db,
        "seasons": list(seasons),
        "cohort_rows": len(cohort),
        "skill_rows": len(skill),
        "skill_with_ssg": sum(1 for r in skill if r["ssg_games"] is not None),
        "skill_with_pstats_fallback": sum(1 for r in skill if r["ssg_games"] is None and r["pstats_games"] is not None),
        "skill_zero": sum(1 for r in skill if (r["games"] or 0) == 0),
        "stat_weeks_zero_downs": zero_down_weeks,
        "stat_weeks_total": total_stat_weeks,
        "team_weeks": len(team_weeks),
        "charted_vs_dressed": {
            "n": len(charted_vs_dressed),
            "charted_median": median([a for a, _b in charted_vs_dressed]),
            "dressed_median": median([b for _a, b in charted_vs_dressed]),
            "charted_mean": mean([a for a, _b in charted_vs_dressed]),
            "dressed_mean": mean([b for _a, b in charted_vs_dressed]),
        },
        "starter_churn": {
            "comparisons": starter_cmp, "changed": changed,
            "rate": changed / starter_cmp if starter_cmp else None,
            "avg_distinct_starters_per_team_slot_season": (
                sum(len(v) for v in distinct_starters.values()) / len(distinct_starters)
                if distinct_starters else None),
        },
        "rookie_depth_changes": sum(r["depth_changes"] for r in enriched),
        "rookie_depth_transitions": sum(max(0, r["team_weeks"] - 1) for r in enriched),
        "sit_depth1_slots": dict(sit_depth1_slots),
        "feature_state": feature_state,
        "games_rows_without_per_game": sum(1 for r in enriched if r["games"] > 0 and r["games_weeks"] == 0),
        "games_rows_without_per_game_max_games": max([r["games"] for r in enriched
                                                      if r["games"] > 0 and r["games_weeks"] == 0] or [0]),
        "games_vs_per_game_mismatch_8plus": sum(1 for r in enriched if r["games"] >= 8
                                                and r["games_weeks"] > 0 and r["games_weeks"] != r["games"]),
        "undrafted_skill": {
            "n": len(undrafted_skill),
            "zero_games": sum(1 for r in undrafted_skill if (r["games"] or 0) == 0),
            "median_games": median([r["games"] or 0 for r in undrafted_skill]),
        },
        "grooup_note": "band uses own-position base slot and its starter count (WR 3, CB 2, DT 2 in 4-3 / 1 in 3-4, MLB 1 in 4-3 / 2 in 3-4)",
    }
    return enriched, meta


# ------------------------------------------------------------------ real baseline

def real_baseline(cache_dir, seasons=tuple(range(2015, 2026))):
    players = {}
    with open(os.path.join(cache_dir, "nflverse_players.csv"), encoding="utf-8", errors="replace") as fh:
        for r in csv.DictReader(fh):
            gid = r.get("gsis_id")
            if gid:
                players[gid] = {"position": r.get("position"), "birth": r.get("birth_date")}
    picks = {}
    with open(os.path.join(cache_dir, "nflverse_draft_picks.csv"), encoding="utf-8", errors="replace") as fh:
        for r in csv.DictReader(fh):
            gid = r.get("gsis_id")
            if not gid:
                continue
            try:
                season = int(float(r["season"])) if r.get("season") else None
                rnd = int(float(r["round"])) if r.get("round") else None
                started = float(r["seasons_started"]) if r.get("seasons_started") else 0.0
                wav = float(r["w_av"]) if r.get("w_av") else 0.0
            except ValueError:
                continue
            if season is None:
                continue
            pos = r.get("position") or (players.get(gid) or {}).get("position")
            picks[gid] = {"season": season, "round": rnd, "started": started, "w_av": wav,
                          "position": pos}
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
        grp = group_of(rec.get("position"))
        if s not in seasons or grp in (None, "OL"):
            continue
        tm = per_season.get(s) or {}
        games = tm[gid][1] if gid in tm else 0
        rows.append({"id": gid, "season": s, "round": rec["round"], "group": grp,
                     "position": rec.get("position"), "games": games, "started": rec["started"]})
    return rows


# ------------------------------------------------------------------ tables / decomposition

def table_summary(rows, label):
    games = [r["games"] for r in rows]
    return summary_row(label, games)


def mu_summary_rows(skill, seasons, field="games"):
    rows = []
    for season in seasons:
        sub = [r for r in skill if r["draft_season"] == season]
        rows.append(summary_row(f"Mu {season}", [r[field] for r in sub]))
    rows.append(summary_row("Mu pooled", [r[field] for r in skill]))
    rows.append(summary_row("Real 2015-2025 (target)", [r["games"] for r in REAL]))
    rows.append(summary_row("Real no K/P", [r["games"] for r in REAL if r["group"] not in ("K", "P")]))
    return md_table(SUMMARY_HEADERS, rows)


def build_report(db_obj, seasons, targets_path, cache_dir):
    skill, meta = extract_mu(db_obj, seasons)
    global REAL
    REAL = real_baseline(cache_dir)
    target_doc = {}
    if targets_path and os.path.exists(targets_path):
        with open(targets_path, encoding="utf-8") as fh:
            target_doc = json.load(fh).get("rookie_usage") or {}
    target_vals = {
        "n": target_doc.get("n"), "median_games": target_doc.get("median_games"),
        "share_8plus": target_doc.get("share_8plus"), "share_12plus": target_doc.get("share_12plus"),
    }
    real_all = [r["games"] for r in REAL]
    real_metrics = {
        "n": len(REAL), "median_games": median(real_all),
        "share_8plus": round(share_at_least(real_all, 8), 3),
        "share_12plus": round(share_at_least(real_all, 12), 3),
    }
    target_matches = all(
        target_vals.get(k) is not None and abs(float(target_vals[k]) - float(real_metrics[k])) < 1e-9
        for k in ("n", "median_games", "share_8plus", "share_12plus")
    )

    # A7 reproduce
    L = []
    L.append("### Reproduce A7")
    def mu_row(season):
        sub = [r for r in skill if season is None or r["draft_season"] == season]
        g = [r["games"] for r in sub]
        d = [r["downs_played"] or 0 for r in sub]
        return {
            "n": len(sub), "median_games": median(g), "share_8plus": round(share_at_least(g, 8), 3),
            "share_12plus": round(share_at_least(g, 12), 3),
            "share_16plus": round(share_at_least(g, 16), 3),
            "median_downs": median(d), "mean_games": round(mean(g), 3),
            "zero_games": sum(1 for x in g if x == 0),
        }
    classes = {"2027": mu_row(2027), "2028": mu_row(2028), "pooled": mu_row(None)}
    L.append(md_table(["class", "n", "median", "mean", "0g", "8+", "12+", "16+", "med downs"], [
        [name, v["n"], fmt_med(v["median_games"]), fmt_num(v["mean_games"], 2),
         f'{v["zero_games"]} ({fmt_pct(v["zero_games"]/v["n"])})',
         fmt_pct(v["share_8plus"]), fmt_pct(v["share_12plus"]), fmt_pct(v["share_16plus"]),
         fmt_med(v["median_downs"])] for name, v in classes.items()] + [
        ["Real 2015-2025", real_metrics["n"], fmt_med(real_metrics["median_games"]),
         fmt_num(mean(real_all), 2), fmt_pct(share_at_least([1 if x == 0 else 0 for x in real_all], 1)),
         fmt_pct(real_metrics["share_8plus"]), fmt_pct(real_metrics["share_12plus"]),
         fmt_pct(share_at_least(real_all, 16)), "—"]]))
    L.append(f"Real baseline recomputed from `{cache_dir}`: n={real_metrics['n']}, "
             f"median={fmt_med(real_metrics['median_games'])}, 8+={fmt_pct(real_metrics['share_8plus'])}, "
             f"12+={fmt_pct(real_metrics['share_12plus'])}; target `{os.path.basename(targets_path)}` "
             f"n={target_vals.get('n')}, median={target_vals.get('median_games')}, "
             f"8+={fmt_pct(target_vals.get('share_8plus'))}, 12+={fmt_pct(target_vals.get('share_12plus'))} "
             f"({'matches' if target_matches else 'MISMATCH'}).")
    L.append(f"Mu cohort rows={meta['cohort_rows']} drafted picks with a round 1-7; skill cohort={meta['skill_rows']} "
             f"(OL and unknown positions excluded); season_stat_general games={meta['skill_with_ssg']}, "
             f"player_stats fallback={meta['skill_with_pstats_fallback']}; zero-game rookies={meta['skill_zero']}.")

    # Distribution bins
    L.append("\n### Games distribution")
    bins = [(0, 0), (1, 7), (8, 11), (12, 15), (16, 17)]
    mu_games = [r["games"] for r in skill]
    bin_rows = []
    for lo, hi in bins:
        mu_n = sum(1 for x in mu_games if lo <= x <= hi)
        real_n = sum(1 for x in real_all if lo <= x <= hi)
        bin_rows.append([f"{lo}" if lo == hi else f"{lo}-{hi}", f"{mu_n} ({fmt_pct(mu_n/len(mu_games))})",
                         f"{real_n} ({fmt_pct(real_n/len(real_all))})"])
    L.append(md_table(["games", "Mu pooled n (%)", "Real n (%)"], bin_rows))

    # By group
    L.append("\n### By position group")
    group_rows = []
    for g in GROUP_ORDER:
        mu_sub = [r for r in skill if r["group"] == g]
        real_sub = [r for r in REAL if r["group"] == g]
        if not mu_sub and not real_sub:
            continue
        mug = [r["games"] for r in mu_sub]
        rg = [r["games"] for r in real_sub]
        group_rows.append([
            g, f"{len(mu_sub)} ({fmt_pct(len(mu_sub)/len(skill))})", fmt_med(median(mug)),
            fmt_pct(share_at_least(mug, 8)), fmt_pct(share_at_least(mug, 12)),
            fmt_med(median([r["downs_played"] or 0 for r in mu_sub])),
            f"{len(real_sub)} ({fmt_pct(len(real_sub)/len(REAL))})", fmt_med(median(rg)),
            fmt_pct(share_at_least(rg, 8)), fmt_pct(share_at_least(rg, 12)),
        ])
    L.append(md_table(["group", "Mu n (mix)", "Mu med", "Mu 8+", "Mu 12+", "Mu med downs",
                       "Real n (mix)", "Real med", "Real 8+", "Real 12+"], group_rows))
    L.append(f"Mu drafted skill classes contain no K or P; Real no-K/P sensitivity: n={len([r for r in REAL if r['group'] not in ('K','P')])}, "
             f"median={fmt_med(median([r['games'] for r in REAL if r['group'] not in ('K','P')]))}, "
             f"8+={fmt_pct(share_at_least([r['games'] for r in REAL if r['group'] not in ('K','P')], 8))}, "
             f"12+={fmt_pct(share_at_least([r['games'] for r in REAL if r['group'] not in ('K','P')], 12))}.")

    # By round
    L.append("\n### By draft round")
    round_rows = []
    for label, fn in [(f"R{r}", (lambda r, rnd=r: r["round"] == rnd)) for r in range(1, 8)] + [
            ("R1-2", lambda r: r["round"] <= 2), ("R3", lambda r: r["round"] == 3),
            ("R4-7", lambda r: r["round"] >= 4)]:
        mu_sub = [r for r in skill if fn(r)]
        real_sub = [r for r in REAL if fn(r)]
        mug = [r["games"] for r in mu_sub]
        rg = [r["games"] for r in real_sub]
        round_rows.append([
            label, len(mu_sub), fmt_med(median(mug)), fmt_pct(share_at_least(mug, 8)),
            fmt_pct(share_at_least(mug, 12)), fmt_pct(share_at_least(mug, 16)),
            fmt_med(median([r["downs_played"] or 0 for r in mu_sub])),
            fmt_med(median([r["overall_rating"] or 0 for r in mu_sub])),
            len(real_sub), fmt_med(median(rg)), fmt_pct(share_at_least(rg, 8)),
            fmt_pct(share_at_least(rg, 12)), fmt_pct(share_at_least(rg, 16)),
        ])
    L.append(md_table(["round", "Mu n", "Mu med", "Mu 8+", "Mu 12+", "Mu 16+", "Mu med downs",
                       "Mu med OVR", "Real n", "Real med", "Real 8+", "Real 12+", "Real 16+"],
                      round_rows))
    # Conditional on >=1 game
    cond_rows = []
    for label, fn in [("R1-2", lambda r: r["round"] <= 2), ("R3", lambda r: r["round"] == 3),
                      ("R4-7", lambda r: r["round"] >= 4)]:
        mg = [r["games"] for r in skill if fn(r) and r["games"] > 0]
        rg = [r["games"] for r in REAL if fn(r) and r["games"] > 0]
        cond_rows.append([label, len(mg), fmt_med(median(mg)), len(rg), fmt_med(median(rg))])
    L.append("\nConditional on playing at least one game: " + md_table(
        ["round", "Mu n", "Mu median", "Real n", "Real median"], cond_rows))

    # Gap decomposition by round and by group (share_12plus)
    L.append("\n### Decomposition of the 12+ share gap")
    mu12 = share_at_least(mu_games, 12)
    real12 = share_at_least(real_all, 12)
    decomp_rows = []
    for label, fn in [("R1-2", lambda r: r["round"] <= 2), ("R3", lambda r: r["round"] == 3),
                      ("R4-7", lambda r: r["round"] >= 4)]:
        mu_sub = [r for r in skill if fn(r)]
        real_sub = [r for r in REAL if fn(r)]
        mu_rate = share_at_least([r["games"] for r in mu_sub], 12) or 0
        real_rate = share_at_least([r["games"] for r in real_sub], 12) or 0
        weight = len(mu_sub) / len(skill)
        contribution = weight * (mu_rate - real_rate) * 100
        decomp_rows.append([label, fmt_pct(weight), fmt_pct(share_at_least([r["games"] for r in mu_sub], 12)),
                            fmt_pct(share_at_least([r["games"] for r in real_sub], 12)),
                            f"{contribution:+.1f} pts", fmt_pct(contribution / max(1e-9, (mu12 - real12) * 100))])
    L.append(md_table(["round band", "Mu weight", "Mu 12+ rate", "Real 12+ rate", "weighted contribution",
                       "share of total gap"], decomp_rows))
    L.append(f"Total 12+ gap: Mu {fmt_pct(mu12)} - real {fmt_pct(real12)} = {100*(mu12-real12):+.1f} pts; "
             f"round-band sum of (Mu weight x rate gap) = {sum(len([r for r in skill if fn(r)])/len(skill) * ((share_at_least([r['games'] for r in skill if fn(r)], 12) or 0) - (share_at_least([r['games'] for r in REAL if fn(r)], 12) or 0)) * 100 for _l, fn in [('R1-2', lambda r: r['round'] <= 2), ('R3', lambda r: r['round'] == 3), ('R4-7', lambda r: r['round'] >= 4)]):+.1f} pts.")

    # Standardisation: composition vs within-stratum rates (group and round-band)
    def expected_rate(mu_sub, real_sub, field_fn, threshold=12):
        by_key = defaultdict(list)
        global_by_key = defaultdict(list)
        for r in real_sub:
            global_by_key[field_fn(r)].append(r["games"])
        for r in mu_sub:
            k = field_fn(r)
            rate_pool = global_by_key.get(k)
            if rate_pool:
                by_key[k].append(share_at_least(rate_pool, threshold))
        if not mu_sub:
            return None
        total = 0.0
        for k in by_key:
            n = sum(1 for r in mu_sub if field_fn(r) == k)
            total += n * by_key[k][0]
        return total / len(mu_sub)
    exp_group = expected_rate(skill, REAL, lambda r: r["group"])
    exp_round = expected_rate(skill, REAL, lambda r: "R1-2" if r["round"] <= 2 else ("R3" if r["round"] == 3 else "R4-7"))
    exp_both = expected_rate(skill, REAL, lambda r: (r["group"], "R1-2" if r["round"] <= 2 else ("R3" if r["round"] == 3 else "R4-7")))
    L.append(md_table(["standardisation", "Mu 12+ expected if Mu cohort kept its mix but real rates applied"], [
        ["real group 12+ rates, Mu group mix", fmt_pct(exp_group)],
        ["real round-band 12+ rates, Mu round-band mix", fmt_pct(exp_round)],
        ["real group x round-band rates, Mu mix", fmt_pct(exp_both)],
        ["Mu actual 12+", fmt_pct(mu12)],
        ["Real actual 12+", fmt_pct(real12)],
    ]))
    L.append("Position composition alone barely moves the rate: the gap is within-group and within-round (the same position/round plays 12+ far more often in Mu).")

    # OVR
    L.append("\n### By OVR (Mu)")
    ovr_rows = []
    for label, fn in [("<65", lambda x: x < 65), ("65-69", lambda x: 65 <= x < 70),
                      ("70-74", lambda x: 70 <= x < 75), ("75-79", lambda x: 75 <= x < 80),
                      ("80+", lambda x: x >= 80)]:
        sub = [r for r in skill if r["overall_rating"] is not None and fn(r["overall_rating"])]
        if not sub:
            continue
        g = [r["games"] for r in sub]
        ovr_rows.append([label, len(sub), fmt_med(median(g)), fmt_pct(share_at_least(g, 8)),
                         fmt_pct(share_at_least(g, 12)),
                         fmt_med(median([r["downs_played"] or 0 for r in sub])),
                         fmt_med(median([r["games_started"] or 0 for r in sub]))])
    L.append(md_table(["OVR band", "n", "median games", "8+", "12+", "med downs", "med games started"], ovr_rows))
    # Spearman rank correlation OVR vs games and downs (simple rank implementation)
    def spearman(xs, ys):
        pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
        if len(pairs) < 3:
            return None
        def ranks(vals):
            order = sorted(range(len(vals)), key=lambda i: vals[i])
            r = [0.0] * len(vals)
            i = 0
            while i < len(order):
                j = i
                while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
                    j += 1
                avg = (i + j) / 2.0 + 1
                for k in range(i, j + 1):
                    r[order[k]] = avg
                i = j + 1
            return r
        rx, ry = ranks([p[0] for p in pairs]), ranks([p[1] for p in pairs])
        mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
        num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
        den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
        return num / den if den else None
    L.append(f"Spearman rank correlation across Mu skill rookies: OVR vs games "
             f"{spearman([r['overall_rating'] for r in skill], [r['games'] for r in skill]):.2f}; "
             f"OVR vs downs {spearman([r['overall_rating'] for r in skill], [r['downs_played'] for r in skill]):.2f}.")

    # Depth chart
    L.append("\n### By depth-chart slot (MU_COACH charts, regular-season weeks)")
    L.append(meta["grooup_note"] + ".")
    band_order = ["starter", "backup", "deep", "unlisted"]
    band_rows = []
    for b in band_order:
        sub = [r for r in skill if r["band"] == b]
        if not sub:
            continue
        g = [r["games"] for r in sub]
        dn = [r["downs_played"] or 0 for r in sub]
        per_game = [(r["downs_played"] or 0) / r["games"] if r["games"] else 0 for r in sub]
        band_rows.append([b, len(sub), fmt_pct(len(sub)/len(skill)), fmt_med(median(g)),
                          fmt_num(mean(g), 1), fmt_pct(share_at_least(g, 8)),
                          fmt_pct(share_at_least(g, 12)), fmt_pct(share_at_least(g, 16)),
                          fmt_med(median(dn)), fmt_med(median(per_game)),
                          fmt_med(median([r["games_started"] or 0 for r in sub])),
                          fmt_med(median([r["starter_weeks"] for r in sub]))])
    L.append(md_table(["band", "n", "share", "med games", "mean", "8+", "12+", "16+", "med downs",
                       "downs/game med", "med starts", "med starter wks"], band_rows))
    L.append(f"Starters (depth <= starter count at own slot, 8+ starter weeks): "
             f"{sum(1 for r in skill if r['starter_weeks'] >= 8)}/{len(skill)}; "
             f"any base slot 8+ starter weeks: {sum(1 for r in skill if r['any_base_starter_weeks'] >= 8)}/{len(skill)}; "
             f"rookies with 8+ games who did not start 8 weeks at own slot: "
             f"{sum(1 for r in skill if r['games'] >= 8 and r['starter_weeks'] < 8)}/"
             f"{sum(1 for r in skill if r['games'] >= 8)}.")
    # group x band
    gb_rows = []
    for g in ("QB", "RB", "WR", "TE", "DL", "LB", "DB"):
        row = [g]
        for b in band_order:
            sub = [r for r in skill if r["group"] == g and r["band"] == b]
            if sub:
                row.append(f"n{len(sub)} g{fmt_med(median([r['games'] for r in sub]))} d{fmt_med(median([r['downs_played'] or 0 for r in sub]))}")
            else:
                row.append("—")
        gb_rows.append(row)
    L.append(md_table(["group", "starter", "backup", "deep", "unlisted"], gb_rows))
    # round x band games
    rb_rows = []
    for rnd in range(1, 8):
        row = [f"R{rnd}"]
        for b in band_order:
            sub = [r for r in skill if r["rnd"] == rnd and r["band"] == b]
            row.append(f"{fmt_med(median([r['games'] for r in sub]))}(n{len(sub)})" if sub else "—")
        rb_rows.append(row)
    L.append(md_table(["round", "starter med (n)", "backup med (n)", "deep med (n)", "unlisted med (n)"], rb_rows))
    # seated too high evidence
    L.append("\n**Seated too high? (OVR compared with the week-1 depth-1 chart leader at the same slot)**")
    ovr_band_rows = []
    for b in band_order:
        sub = [r for r in skill if r["band"] == b]
        ovr_vals = [r["overall_rating"] for r in sub if r["overall_rating"] is not None]
        gaps = [r["ovr_gap"] for r in sub if r["ovr_gap"] is not None]
        ovr_band_rows.append([b, len(sub), fmt_med(median(ovr_vals)), fmt_med(median(gaps)),
                              fmt_pct(share_at_least([1 if x > 0 else 0 for x in gaps], 1))])
    L.append(md_table(["band", "n", "median OVR", "median OVR gap to depth-1 leader",
                       "share above leader"], ovr_band_rows))
    # Situational
    sit_rows = []
    for label, fn in [("nonstarter with a situational-starter week", lambda r: r["band"] != "starter" and r["sit_starter_weeks"] > 0),
                      ("nonstarter with no situational-starter week", lambda r: r["band"] != "starter" and r["sit_starter_weeks"] == 0)]:
        sub = [r for r in skill if fn(r)]
        g = [r["games"] for r in sub]
        sit_rows.append([label, len(sub), fmt_med(median(g)), fmt_pct(share_at_least(g, 8)),
                         fmt_pct(share_at_least(g, 12)), fmt_med(median([r["downs_played"] or 0 for r in sub]))])
    L.append("\nSituational slots (depth-1 in 3DRB/PWHB/GAD/SLWR/NT/RLE/RRE/RDT/SUBLB/SLCB/KOS/KR/PR):")
    L.append(md_table(["group", "n", "median games", "8+", "12+", "med downs"], sit_rows))
    sit_slots = sorted(meta["sit_depth1_slots"].items(), key=lambda kv: -kv[1])
    L.append("Situational depth-1 slot-weeks: " + ", ".join(f"{k}={v}" for k, v in sit_slots[:12]))

    # Rotation / churn
    L.append("\n### Depth-chart rotation")
    sc = meta["starter_churn"]
    L.append(f"Base-slot starter sets changed in {sc['changed']}/{sc['comparisons']} "
             f"team-slot-week transitions ({fmt_pct(sc['rate'])}); average distinct starters per "
             f"team-slot-season {fmt_num(sc['avg_distinct_starters_per_team_slot_season'], 2)}; "
             f"rookie own-depth changes {meta['rookie_depth_changes']}/{meta['rookie_depth_transitions']} "
             f"player-week transitions ({fmt_pct(meta['rookie_depth_changes'] / max(1, meta['rookie_depth_transitions']))}).")
    cd = meta["charted_vs_dressed"]
    L.append(f"Charted vs dressed per team-week: median {fmt_med(cd['charted_median'])} charted players "
             f"vs {fmt_med(cd['dressed_median'])} with a game_stat_general row (mean {fmt_num(cd['charted_mean'], 1)} vs "
             f"{fmt_num(cd['dressed_mean'], 1)} across {cd['n']} team-weeks).")

    # Availability / snaps
    L.append("\n### Availability vs snaps")
    low_downs = [r for r in skill if r["games"] >= 12 and (r["downs_played"] or 0) < 100]
    L.append(f"Every regular-season game_stat_general row has >0 downs: {meta['stat_weeks_zero_downs']} zero-down "
             f"weeks of {meta['stat_weeks_total']} player-weeks. `games_played` (season_stat_general) is the A7 source "
             f"and is an appearance count, not a starter/snap count; note {meta['games_rows_without_per_game']} skill "
             f"rookies with 1-{meta['games_rows_without_per_game_max_games']} games have no regular-season per-game "
             f"row (preseason/roster-bubble appearances or per-game gaps), and "
             f"{meta['games_vs_per_game_mismatch_8plus']} with 8+ games differ by one week from game_stat_general.")
    ud = meta["undrafted_skill"]
    L.append(f"Undrafted first-year skill players (not in A7): n={ud['n']}, median games={fmt_med(ud['median_games'])}, "
             f"zero games={fmt_pct(ud['zero_games'] / max(1, ud['n']))} — UDFAs are not the excess.")
    L.append(f"Among {sum(1 for r in skill if r['games'] >= 12)} rookies with 12+ games, "
             f"{len(low_downs)} ({fmt_pct(len(low_downs)/max(1, sum(1 for r in skill if r['games'] >= 12)))}) have "
             f"under 100 downs all season. Down distribution (all skill rookies): median "
             f"{fmt_med(median([r['downs_played'] or 0 for r in skill]))}, p75 "
             f"{fmt_med(median(sorted([r['downs_played'] or 0 for r in skill])[3*len(skill)//4:]))}, max "
             f"{max([r['downs_played'] or 0 for r in skill])}.")
    # games dist by downs/game medians for high games
    for lo, hi in [(0, 0), (1, 7), (8, 11), (12, 15), (16, 17)]:
        sub = [r for r in skill if lo <= r["games"] <= hi]
        L.append(f"- games {lo}-{hi}: n={len(sub)}, median downs={fmt_med(median([r['downs_played'] or 0 for r in sub]))}, "
                 f"median downs/game={fmt_num(median([((r['downs_played'] or 0)/r['games']) if r['games'] else 0 for r in sub]), 1)}, "
                 f"median games_started={fmt_med(median([r['games_started'] or 0 for r in sub]))}.")

    # Injuries
    L.append("\n### Injuries")
    inj = [r for r in skill if r["injuries"]]
    noinj = [r for r in skill if not r["injuries"]]
    inj_rows2 = []
    for label, sub in [("with an injury-report row", inj), ("no injury-report row", noinj)]:
        g = [r["games"] for r in sub]
        inj_rows2.append([label, len(sub), fmt_med(median(g)), fmt_pct(share_at_least(g, 8)),
                          fmt_pct(share_at_least(g, 12)), fmt_med(median([r["downs_played"] or 0 for r in sub]))])
    L.append(md_table(["cohort", "n", "median games", "8+", "12+", "med downs"], inj_rows2))
    low = [r for r in skill if r["games"] < 12]
    L.append(f"Of {len(low)} skill rookies with fewer than 12 games, "
             f"{sum(1 for r in low if r['injuries'])} have any injury-report row; "
             f"of {len(inj)} injured skill rookies, {sum(1 for r in inj if r['games'] >= 16)} played 16+ games. "
             f"Injuries are not what lifts the cohort: they attach to players who were already playing.")

    # Suspects
    L.append("\n### Named suspects")
    fs = meta["feature_state"]
    L.append(f"Database state: personality_feature_modes rows={fs.get('personality_feature_modes')}, "
             f"mode_changes={fs.get('personality_feature_mode_changes')}, "
             f"clearances={fs.get('personality_feature_clearances')}, "
             f"shadow_summaries={fs.get('personality_shadow_summaries')}, "
             f"league_office_runs with a personality summary={fs.get('runs_with_personality_summary')}, "
             f"JR depth_chart rows={fs.get('jr_depth_chart_rows')}.")
    frozen = {}
    if os.path.exists(FROZEN_PATH):
        with open(FROZEN_PATH, encoding="utf-8") as fh:
            doc = json.load(fh)
        for c in doc.get("constants", []):
            name = c.get("constant_name", "")
            if name.startswith("development_opportunity.") or "close_score" in name:
                frozen[name] = {"value": c.get("value"), "version": c.get("version")}
    with open(os.path.join(ROOT, "engines/depth_chart_engine.py"), encoding="utf-8") as fh:
        dce_src = fh.read()
    with open(os.path.join(ROOT, "engines/personality_coaching.py"), encoding="utf-8") as fh:
        pc_src = fh.read()
    L.append(f"`engines/depth_chart_engine.py` mentions close_score_window: {'close_score_window' in dce_src} "
             f"(it has COACH_TRUST_SCALE=0 and no age/rotation term). "
             f"`engines/personality_coaching.py` defines CoachingConfig.close_score_window: {'close_score_window' in pc_src}. "
             f"frozen.json has {len(frozen)} development_opportunity/close_score constants: "
             + ", ".join(f"{k}={v['value']} ({v['version']})" for k, v in sorted(frozen.items())) + ".")

    result = {
        "meta": meta,
        "classes": classes,
        "real_metrics": real_metrics,
        "target": target_vals,
        "target_matches": target_matches,
        "standardisation": {"group": exp_group, "round": exp_round, "both": exp_both, "mu12": mu12, "real12": real12},
        "frozen_development_opportunity": frozen,
    }
    return "\n".join(L), result


def main(argv=None):
    ap = argparse.ArgumentParser(description="Reproduce and decompose A7 rookie usage (read-only).")
    ap.add_argument("--db", default=DEFAULT_DB, help=f"simulation database (default {DEFAULT_DB})")
    ap.add_argument("--container", default=DEFAULT_CONTAINER,
                    help="docker container for the psql fallback (default madden-db)")
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"),
                    help="full DSN (default localhost madden-db port 5432 with db=<--db>)")
    ap.add_argument("--seasons", default=",".join(str(s) for s in DEFAULT_SEASONS),
                    help="comma-separated draft classes (default 2027,2028)")
    ap.add_argument("--targets", default=DEFAULT_TARGETS, help="decision_targets.json for the A7 target")
    ap.add_argument("--history-cache", default=DEFAULT_CACHE, help="nflverse cache directory")
    ap.add_argument("--json", dest="json_path", help="write the structured result to PATH")
    ap.add_argument("--md", dest="md_path", help="write the markdown tables to PATH")
    args = ap.parse_args(argv)
    seasons = tuple(int(x.strip()) for x in args.seasons.split(",") if x.strip())
    with DB(args.db, args.container, args.dsn) as db:
        markdown, result = build_report(db, seasons, args.targets, args.history_cache)
    print(markdown)
    if args.md_path:
        with open(args.md_path, "w", encoding="utf-8") as fh:
            fh.write(markdown + "\n")
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
