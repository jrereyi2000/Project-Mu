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
        The HB-chart depth reads `depth_charts` at `source = 'MADDEN'` only; Mu's own chart
        (`source = 'MU_COACH'`) is not the save's chart and is excluded (`audit-cp` M-4829 N1).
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
  Carries    every team-season row also carries the absolute split behind the shares:
             `rb1_rushes`, `rb2_rushes` (0 when the room has one back), `rb3_rushes`
             (= `rb_rushes` - RB1 - RB2, floored at 0) and `rb_rushes`. The probe targets
             RB2 and RB3+ carries and the team total, not RB1's share (RB_ROTATION_MEASURE §5).
  WR1        context row, share of the team's WR receiving yards.
  Team-seasons need >= MIN_RUSH RB rush attempts to count (all sim and real team-seasons clear it).

Line completeness (audit-cp 6e665cbc F2, capped per M-4823). The save's game lines are NOT
complete. For every team-game the script compares the stored line carries (all positions) with the
team box score (`team_stats.rushing_attempts`) and reports the gap; and it restores a player whose
surviving `season_stats` carries exceed ALL the game-line carries stored for him in that season (a
wiped line: a retiree after a reload, or an un-ingested chunk of the season). The restore is keyed
on season+player, never on the season row's `team_id` (which a re-ingest rewrites to the player's
latest team), and is attributed to the only team the player has lines for in that season, else to
his season row's team when he has no lines at all. **A team-season's restored carries are capped at
that team-season's box-score gap** (`_allocate_fills`): the box score is what the team actually
ran, so more restorations than it is missing are a misattribution, not evidence. A lineless
player's carries go to his season-row team only if that team is still short, and are allocated
after every player the lines actually place on the team; whatever does not fit is reported as
unattributed, never invented. `sim` is the raw measurement; `sim_restored` is the corrected one.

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
# The weeks a regular-season save's depth chart covers. `chart_depth` reads these by default so the
# published 3.69 / 3.38 / 2.87 (weeks 1-18) do not move; the rotation probe passes the weeks its
# database actually holds, because a season-end save stores one chart at week 19 (M-4854 F4).
CHART_WEEKS = tuple(range(1, 19))

REAL_RB = {"RB", "FB", "HB"}
SIM_RB = {"HB", "FB"}

_INT = lambda value: int(value or 0)   # psql -tA prints NULL as an empty field


def _seasons_sql():
    return ", ".join(str(s) for s in SIM_SEASONS)


# team box-score carries per team-game (Madden's `rushing_attempts`: what the team actually ran)
SIM_BOX_SQL = """
SELECT g.season, t.abbreviation, g.id, ts.rushing_attempts
  FROM games g
  JOIN team_stats ts ON ts.game_id = g.id
  JOIN teams t ON t.name = ts.team_name
 WHERE g.game_type = 'REGULAR_SEASON' AND g.season IN ({seasons})
"""

# stored line carries per team-game, all positions
SIM_GAME_LINES_SQL = """
SELECT g.season, t.abbreviation, g.id, sum(ps.rush_attempts)
  FROM player_stats ps
  JOIN games g ON g.id = ps.game_id
  JOIN teams t ON t.id = ps.team_id
 WHERE g.game_type = 'REGULAR_SEASON' AND g.season IN ({seasons})
 GROUP BY 1, 2, 3
"""

# the surviving season rows (the only place a wiped player's carries remain) and every stored line
SIM_SEASON_ROW_SQL = """
SELECT s.season, s.player_id, t.abbreviation, s.rush_attempts, s.player_name, s.position
  FROM season_stats s
  LEFT JOIN teams t ON t.id = s.team_id
 WHERE s.season IN ({seasons}) AND s.position IN ('HB', 'FB')
"""

SIM_PLAYER_LINES_SQL = """
SELECT g.season, ps.player_id, t.abbreviation, sum(ps.rush_attempts)
  FROM player_stats ps
  JOIN games g ON g.id = ps.game_id
  JOIN teams t ON t.id = ps.team_id
 WHERE g.game_type = 'REGULAR_SEASON' AND g.season IN ({seasons})
 GROUP BY 1, 2, 3
"""

SIM_CHART_POSITIONS_SQL = """
SELECT DISTINCT player_id, season, position FROM player_seasons WHERE season IN ({seasons})
"""

SIM_CHART_SQL = """
SELECT d.season, t.abbreviation, d.week, d.player_id
  FROM depth_charts d
  JOIN teams t ON t.id = d.team_id
 WHERE d.position_slot = 'HB' AND d.week IN ({weeks}) AND d.season IN ({seasons})
   AND d.source = 'MADDEN'
"""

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


def _query(db, sql, types, container="madden-db"):
    """Rows of a read-only sim query, through psycopg when present, else the dockerised psql."""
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
        rows.append(tuple(caster(part) for caster, part in zip(types, parts)))
    return rows


def _query_sim(db, container="madden-db"):
    """Rows of the sim game-line query, read-only."""
    sql = SIM_SQL.format(seasons=", ".join(str(s) for s in SIM_SEASONS))
    return _query(db, sql, (_INT, str, _INT, str, str, _INT, _INT, _INT, _INT, _INT), container)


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


def carry_split(rb_total, carries_sorted):
    """(RB1, RB2, RB3+) carries from the room's carries, largest first.

    `rb2` is 0 when the room has one back. `rb3+` is the rest of the team's RB carries and is
    never negative: a team-season whose lines are all it has reads 0, not a negative remainder.
    """
    rb1 = carries_sorted[0] if carries_sorted else 0
    rb2 = carries_sorted[1] if len(carries_sorted) > 1 else 0
    return rb1, rb2, max(0, rb_total - rb1 - rb2)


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
    rb1_rushes, rb2_rushes, rb3_rushes = carry_split(ra, [r["ra"] for r in ra_sorted])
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
        "rb1_rushes": rb1_rushes,
        "rb2_rushes": rb2_rushes,
        "rb3_rushes": rb3_rushes,
        "rb1_rec_name": rec_sorted[0]["name"] if rec_sorted else None,
        "rb1_rush_share": ra_sorted[0]["ra"] / ra,
        "rb2_rush_share": rb2_rushes / ra,
        "top2_rush_share": (ra_sorted[0]["ra"] + rb2_rushes) / ra,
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


def sim_rows(db):
    """The sim team-season rows and the per-player line rows they were built from."""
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
    return rows, grouped


def sim_team_seasons(db):
    return sim_rows(db)[0]


def _allocate_fills(players, gap):
    """Keep at most `gap` restored carries for one team-season; return (kept, excess).

    A box-score gap is the most a team-season's lines can be missing, so restoring more than the gap
    is a misattribution: a player with no lines at all is credited by guesswork, and the gap is the
    only budget that guesswork may spend. Players the stored lines actually place on this team are
    allocated first (`basis` "lines"), then the largest restorations, then player id — deterministic,
    independent of query order. A kept entry may be partial: the gap is a hard budget, and the
    remainder is returned in `excess` (reported as unattributed).
    """
    kept, excess, budget = [], [], max(0, gap)
    for f in sorted(players, key=lambda f: (0 if f.get("basis") == "lines" else 1,
                                           -f["carries"], f["player"] or 0)):
        take = min(f["carries"], budget)
        if take:
            kept.append(dict(f, carries=take))
            budget -= take
        if take < f["carries"]:
            excess.append({"player": f["player"], "name": f["name"], "position": f["position"],
                           "carries": f["carries"] - take,
                           "reason": "beyond the team-season's box-score gap"})
    return kept, excess


def line_restore(db, grouped):
    """Compare the stored game lines with the box score, and restore carries the lines provably lost.

    Returns ({team-season: {...correction}}, summary). A player-season is "provably lost" when his
    surviving `season_stats` carries exceed ALL the game-line carries stored for him that season; the
    difference is attributed to the only team he has lines for that season, or to his season row's team
    when he has no lines at all (a retiree whose lines a reload wiped). Each team-season's restored
    total is then capped at its box-score gap (`_allocate_fills`); the excess is reported as
    unattributed and left alone.
    """
    seasons = _seasons_sql()
    box = {(s, team, gid): ra or 0
           for s, team, gid, ra in _query(db, SIM_BOX_SQL.format(seasons=seasons), (_INT, str, _INT, _INT))}
    game_lines = {(s, team, gid): ra or 0
                  for s, team, gid, ra in _query(db, SIM_GAME_LINES_SQL.format(seasons=seasons),
                                                 (_INT, str, _INT, _INT))}
    season_rows = _query(db, SIM_SEASON_ROW_SQL.format(seasons=seasons), (_INT, _INT, str, _INT, str, str))
    lines_by_team, player_total = {}, {}
    for s, pid, team, ra in _query(db, SIM_PLAYER_LINES_SQL.format(seasons=seasons), (_INT, _INT, str, _INT)):
        lines_by_team.setdefault((s, pid), {})[team] = ra or 0
        player_total[(s, pid)] = player_total.get((s, pid), 0) + (ra or 0)

    fills, unattributed = {}, []
    for s, pid, team, ra, name, pos in season_rows:
        missing = (ra or 0) - player_total.get((s, pid), 0)
        if missing <= 0:
            continue
        observed = lines_by_team.get((s, pid), {})
        basis = "lines"
        if observed:
            target = next(iter(observed)) if len(observed) == 1 else (team if team in observed else None)
            if target is None:
                unattributed.append({"season": s, "player": pid, "name": name, "carries": missing,
                                     "reason": "lines on several teams"})
                continue
        else:
            target = team
            basis = "season-row team"
        if not target:
            unattributed.append({"season": s, "player": pid, "name": name, "carries": missing,
                                 "reason": "no team"})
            continue
        fills.setdefault((s, target), []).append({"player": pid, "name": name, "position": pos,
                                                 "carries": missing, "basis": basis})

    correction = {}
    incomplete = []
    for key, players in grouped.items():
        season, team = key
        box_total = sum(ra for (s, t, _), ra in box.items() if (s, t) == key)
        line_total = sum(ra for (s, t, _), ra in game_lines.items() if (s, t) == key)
        gap = box_total - line_total
        restored, excess = _allocate_fills(fills.get(key, []), gap)
        for e in excess:
            unattributed.append(dict(e, season=season, team=team))
        restored_carries = sum(f["carries"] for f in restored)
        if restored_carries > max(0, gap):   # the cap is the invariant the report rests on
            raise AssertionError(f"restored {restored_carries} carries on a team-season with gap {gap}")
        correction[key] = {
            "box_ra": box_total,
            "line_ra": line_total,
            "gap": gap,
            "restored": restored,
            "restored_carries": restored_carries,
            "unattributed_carries": max(0, gap) - restored_carries,
            "games": len({gid for (s, t, gid) in box if (s, t) == key}),
        }
        if box_total != line_total:
            incomplete.append({"season": season, "team": team,
                               "box_ra": box_total, "line_ra": line_total, "gap": gap,
                               "restored_carries": restored_carries,
                               "unattributed_carries": correction[key]["unattributed_carries"]})
    by_season = {}
    for season in SIM_SEASONS:
        games = {k: v for k, v in box.items() if k[0] == season}
        lines = sum(game_lines.get(k, 0) for k in games)
        by_season[str(season)] = {
            "team_games": len(games),
            "box_carries": sum(games.values()),
            "line_carries": lines,
            "gap": sum(games.values()) - lines,
            "team_games_with_a_gap": sum(1 for k, v in games.items() if v != game_lines.get(k, 0)),
            "team_games_with_no_line": sum(1 for k, v in games.items() if v > 0 and not game_lines.get(k, 0)),
        }
    restorable = sum(f["carries"] for fl in fills.values() for f in fl)
    restored_total = sum(c["restored_carries"] for c in correction.values())
    summary = {
        "by_season": by_season,
        "players_restored": sum(len(c["restored"]) for c in correction.values()),
        "carries_restored": restored_total,
        "team_seasons_restored": sum(1 for c in correction.values() if c["restored"]),
        "carries_restorable": restorable,
        "carries_capped_off": restorable - restored_total,
        "unattributed": unattributed,
        "unattributed_carries": sum(u["carries"] for u in unattributed),
        "incomplete_team_seasons": incomplete,
    }
    return correction, summary


def chart_depth(db, weeks=CHART_WEEKS):
    """Madden's own HB chart: who it lists at HB, and how many of them are actually running backs.

    A chart lists six players a team-week at `position_slot = 'HB'`, but the slots are padded with
    receivers, so the six is not six running backs (audit-cp M-4823 F4). Each listed player is
    classified by his season position in `player_seasons`; distinct players per team-week.

    Only Madden's own chart is read (`depth_charts.source = 'MADDEN'`). `depth_charts` also holds
    Project Mu's own chart (`source = 'MU_COACH'`), which is not the save's chart and would inflate
    every count when merged (audit-cp M-4829 N1: 3.76 / 3.45 / 2.95 merged against 3.69 / 3.38 /
    2.87 for Madden alone).

    `weeks` is the chart range read: the regular season's 1-18 by default (unchanged, so the
    published figures stay), and the rotation probe passes the weeks its database actually holds —
    a season-end save stores a single chart at week 19, which the default range never sees
    (audit-cp M-4854 F4)."""
    seasons = _seasons_sql()
    week_list = ", ".join(str(int(w)) for w in weeks)
    position = {(pid, s): pos for pid, s, pos in
                _query(db, SIM_CHART_POSITIONS_SQL.format(seasons=seasons), (_INT, _INT, str))}
    per_week = {}
    for season, team, week, pid in _query(db, SIM_CHART_SQL.format(seasons=seasons, weeks=week_list),
                                          (_INT, str, _INT, _INT)):
        per_week.setdefault((season, team, week), set()).add(pid)
    out = {}
    for season in SIM_SEASONS:
        week_pids = [pids for (s, _team, _week), pids in per_week.items() if s == season]
        counts = [sum(1 for pid in pids if position.get((pid, season)) == "HB") for pids in week_pids]
        entries = [pid for pids in week_pids for pid in pids]
        by_team = {}
        for (s, team, _week), pids in per_week.items():
            if s == season:
                by_team.setdefault(team, set()).update(
                    pid for pid in pids if position.get((pid, season)) == "HB")
        out[str(season)] = {
            "team_weeks": len(week_pids),
            "chart_entries": len(entries),
            "chart_entries_not_hb": sum(1 for pid in entries if position.get((pid, season)) != "HB"),
            "hb_per_team_week_mean": round(sum(counts) / len(counts), 2) if counts else None,
            "hb_per_team_week_median": percentile(counts, 0.5) if counts else None,
            "one_hb_team_weeks": sum(1 for c in counts if c == 1),
            "zero_hb_team_weeks": sum(1 for c in counts if c == 0),
            "hb_per_team_season_mean": (round(sum(len(v) for v in by_team.values()) / len(by_team), 2)
                                        if by_team else None),
        }
    return out


def restored_shares(share, grouped_rows, correction):
    """The team-season's rush shares after restoring the provably missing lines."""
    rb = [dict(p) for p in group_rows(grouped_rows)]
    by_id = {p["player"]: p for p in rb}
    for f in correction.get((share["season"], share["team"]), {}).get("restored", []):
        if f["player"] in by_id:
            by_id[f["player"]]["ra"] += f["carries"]
        else:
            by_id[f["player"]] = {"player": f["player"], "name": f["name"], "position": f["position"],
                                  "ra": f["carries"], "rec": 0, "recy": 0, "dp": 0, "games": 0}
    rb_total = sum(p["ra"] for p in by_id.values())
    srt = sorted(by_id.values(), key=lambda p: p["ra"], reverse=True)
    if not rb_total:
        return {}
    rb1_rushes, rb2_rushes, rb3_rushes = carry_split(rb_total, [p["ra"] for p in srt])
    return {
        "rb1_name": srt[0]["name"],
        "rb1_rushes": rb1_rushes,
        "rb2_rushes": rb2_rushes,
        "rb3_rushes": rb3_rushes,
        "rb_rushes": rb_total,
        "rb1_rush_share": srt[0]["ra"] / rb_total,
        "rb2_rush_share": rb2_rushes / rb_total,
        "top2_rush_share": (srt[0]["ra"] + rb2_rushes) / rb_total,
        "n_rb_used": sum(1 for p in by_id.values() if p["ra"] > 0),
        "n_rb_50plus": sum(1 for p in by_id.values() if p["ra"] >= 50),
    }


def group_rows(players):
    mode = _mode_position(players)
    return [p for p in players if mode.get(p["player"]) in SIM_RB]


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
CARRY_KEYS = ("rb1_rushes", "rb2_rushes", "rb3_rushes", "rb_rushes")   # the probe's targets


def summarize(real, sim, restored=None, completeness=None):
    out = {"real": {}, "sim": {}}
    for key in KEYS:
        out["real"][key] = distribution([r[key] for r in real])
        out["sim"][key] = distribution([r[key] for r in sim])
    for key in SIM_ONLY:
        out["sim"][key] = distribution([r.get(key) for r in sim])
    if restored is not None:
        out["sim_restored"] = {
            key: distribution([r.get(key) for r in restored])
            for key in ("rb1_rush_share", "rb2_rush_share", "top2_rush_share")
        }
        out["sim_restored"]["share_top2_ge_95pct"] = round(
            sum(1 for r in restored if r["top2_rush_share"] >= 0.95) / len(restored), 4) if restored else None
        out["sim_restored"]["share_rb1_ge_80pct"] = round(
            sum(1 for r in restored if r["rb1_rush_share"] >= 0.80) / len(restored), 4) if restored else None
        out["sim_restored"]["share_only_one_50plus"] = round(
            sum(1 for r in restored if r["n_rb_50plus"] <= 1) / len(restored), 4) if restored else None
        out["sim_restored"]["share_three_50plus"] = round(
            sum(1 for r in restored if r["n_rb_50plus"] >= 3) / len(restored), 4) if restored else None
        out["sim_restored"]["n_rb_used"] = distribution([r.get("n_rb_used") for r in restored]) if restored else None
        for key in CARRY_KEYS:
            out["sim_restored"][key] = distribution([r.get(key) for r in restored]) if restored else None
    if completeness is not None:
        out["completeness"] = completeness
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
    for key in ("n_rb_group", "n_rb_used", "n_rb_50plus", "n_rb_rec_used") + CARRY_KEYS:
        out["real"][key] = distribution([r[key] for r in real])
        out["sim"][key] = distribution([r[key] for r in sim])
    out["real"]["share_only_one_50plus"] = round(
        sum(1 for r in real if r["n_rb_50plus"] <= 1) / len(real), 4)
    out["sim"]["share_only_one_50plus"] = round(
        sum(1 for r in sim if r["n_rb_50plus"] <= 1) / len(sim), 4)
    out["sim"]["worst_rb1"] = [
        {k: r[k] for k in ("season", "team", "rb1_name", "rb1_rushes", "rb2_rushes", "rb3_rushes",
                           "rb_rushes", "rb1_rush_share", "top2_rush_share", "rb1_rec_share")}
        for r in sorted(sim, key=lambda r: r["rb1_rush_share"])[:10]
    ]
    out["sim"]["highest_rb1"] = [
        {k: r[k] for k in ("season", "team", "rb1_name", "rb1_rushes", "rb2_rushes", "rb3_rushes",
                           "rb_rushes", "rb1_rush_share", "top2_rush_share", "rb1_rec_share")}
        for r in sorted(sim, key=lambda r: r["rb1_rush_share"], reverse=True)[:10]
    ]
    if restored is not None:
        out["sim_restored"]["highest_rb1"] = [
            {k: r[k] for k in ("season", "team", "rb1_name", "rb1_rushes", "rb2_rushes", "rb3_rushes",
                               "rb_rushes", "rb1_rush_share", "top2_rush_share")}
            for r in sorted(restored, key=lambda r: r["rb1_rush_share"], reverse=True)[:10]
        ]
        out["sim_restored"]["worst_rb1"] = [
            {k: r[k] for k in ("season", "team", "rb1_name", "rb1_rushes", "rb2_rushes", "rb3_rushes",
                               "rb_rushes", "rb1_rush_share", "top2_rush_share")}
            for r in sorted(restored, key=lambda r: r["rb1_rush_share"])[:10]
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
    lines += ["", "| carries per team-season | real n | real median | real IQR | sim n | sim median | sim IQR |",
              "|---|---|---|---|---|---|---|"]
    carries = {"rb1_rushes": "RB1 carries", "rb2_rushes": "RB2 carries",
               "rb3_rushes": "RB3+ carries", "rb_rushes": "team RB carries"}
    for key, label in carries.items():
        r = summary["real"].get(key)
        s = summary["sim"].get(key)
        r_med = f"{r['median']:.1f}" if r else "—"
        r_iqr = f"{r['p25']:.1f} – {r['p75']:.1f}" if r else "—"
        s_med = f"{s['median']:.1f}" if s else "—"
        s_iqr = f"{s['p25']:.1f} – {s['p75']:.1f}" if s else "—"
        lines.append(f"| {label} | {r['n'] if r else 0} | {r_med} | {r_iqr} | "
                     f"{s['n'] if s else 0} | {s_med} | {s_iqr} |")
    comp = summary.get("completeness")
    if comp and comp.get("by_season"):
        lines += ["", "Line completeness (box-score carries vs stored line carries):", "",
                  "| season | team-games | box carries | line carries | gap | team-games with a gap | with no line |",
                  "|---|---|---|---|---|---|---|"]
        for season, c in comp["by_season"].items():
            lines.append(f"| {season} | {c['team_games']} | {c['box_carries']} | {c['line_carries']} | "
                         f"{c['gap']} | {c['team_games_with_a_gap']} | {c['team_games_with_no_line']} |")
        restored = summary.get("sim_restored")
        if restored:
            lines += ["", f"Restored: {comp['players_restored']} player-seasons, {comp['carries_restored']} carries, "
                          f"{comp['unattributed_carries']} carries unattributable. "
                          f"RB1 rush share, restored: {fmt(restored['rb1_rush_share']['median'])} "
                          f"(IQR {fmt(restored['rb1_rush_share']['p25'])} – {fmt(restored['rb1_rush_share']['p75'])}); "
                          f"top-2 {fmt(restored['top2_rush_share']['median'])}."]
    depth = summary.get("depth")
    if depth:
        lines += ["", "HB-chart depth (Madden's `position_slot = 'HB'`, weeks 1–18, distinct players whose "
                      "season position is HB):", "",
                  "| season | team-weeks | HBs a team-week (mean) | median | one-HB team-weeks | "
                  "chart entries that are not HBs |",
                  "|---|---|---|---|---|---|"]
        for season, c in depth.items():
            lines.append(f"| {season} | {c['team_weeks']} | {c['hb_per_team_week_mean']} | "
                         f"{c['hb_per_team_week_median']} | {c['one_hb_team_weeks']} | "
                         f"{c['chart_entries_not_hb']} of {c['chart_entries']} |")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default="madden_tune_rply", help="sim Postgres database (read-only)")
    ap.add_argument("--container", default="madden-db", help="docker container holding that database")
    ap.add_argument("--json", help="write the full measurement as JSON here")
    ap.add_argument("--md", help="write the Markdown summary tables here")
    ap.add_argument("--no-restore", action="store_true",
                    help="skip the completeness pass and the provable-line restore (raw measurement only)")
    args = ap.parse_args(argv)

    real = real_team_seasons()
    sim, grouped = sim_rows(args.db)
    restored, completeness = [], None
    if not args.no_restore:
        correction, completeness = line_restore(args.db, grouped)
        for r in sim:
            fixed = restored_shares(r, grouped[(r["season"], r["team"])], correction)
            r.update({f"box_ra": correction[(r["season"], r["team"])]["box_ra"],
                      f"line_ra": correction[(r["season"], r["team"])]["line_ra"],
                      f"line_gap": correction[(r["season"], r["team"])]["gap"],
                      f"restored_carries": correction[(r["season"], r["team"])]["restored_carries"],
                      f"unattributed_carries": correction[(r["season"], r["team"])]["unattributed_carries"]})
            if fixed:
                restored.append(dict(r, **fixed))
    summary = summarize(real, sim, restored or None, completeness)
    summary["depth"] = chart_depth(args.db)

    print(json.dumps(summary, indent=2))
    if args.json:
        with open(args.json, "w") as f:
            json.dump({"summary": summary, "real": real, "sim": sim, "sim_restored": restored}, f, indent=2)
    if args.md:
        with open(args.md, "w") as f:
            f.write(markdown(summary) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
