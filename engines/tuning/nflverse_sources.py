"""nflverse release CSV fetch + season-stat summing, shared by the tuning targets.

The tuning targets (engines/tuning/targets.py, engines/tuning/decision_targets.py) read
nflverse CSV releases through `_get`, cached under data/history/.cache/ (git-ignored);
`refresh=True` downloads again. `sum_career` folds nflverse stats_player rows into
season_stat_lines-style career sums.
"""
import os
import urllib.request

OUT_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "data", "history")
CACHE_DIR = os.path.join(OUT_DIR, ".cache")
NFLVERSE = "https://github.com/nflverse/nflverse-data/releases/download"

# nflverse stats_player column -> season_stat_lines column (sums only; longs, averages and rates aren't summable)
CAREER_COLUMNS = {
    "games": "games_played",
    "completions": "completions", "attempts": "pass_attempts", "passing_yards": "pass_yards",
    "passing_tds": "pass_tds", "passing_interceptions": "interceptions", "sacks_suffered": "pass_sacks",
    "carries": "rush_attempts", "rushing_yards": "rush_yards", "rushing_tds": "rush_tds",
    "fumbles_total": "fumb",
    "receptions": "receptions", "receiving_yards": "rec_yards", "receiving_tds": "rec_tds",
    "def_tackles_solo": "def_solo", "def_tackle_assists": "def_assists", "def_tackles_for_loss": "def_tfl",
    "def_sacks": "def_sacks", "def_interceptions": "def_ints", "def_interception_yards": "def_int_yds",
    "def_pass_defended": "def_deflections", "def_fumbles_forced": "def_forced_fumbles",
    "fumble_recovery_opp": "def_fumble_recoveries", "fumble_recovery_yards_opp": "def_fumble_yds",
    "def_safeties": "def_safeties", "def_tds": "def_tds",
    "fg_made": "kick_fgm", "fg_att": "kick_fga", "fg_blocked": "kick_fg_blocked",
    "pat_made": "kick_xpm", "pat_att": "kick_xpa", "pat_blocked": "kick_xp_blocked",
    "pt_att": "punt_punts", "pt_yards": "punt_yards", "pt_net_yards": "punt_net_yards",
    "pt_inside_20": "punt_inside_20", "pt_touchback": "punt_touchbacks", "pt_blocked": "punt_blocked",
    "kickoff_returns": "kr_returns", "kickoff_return_yards": "kr_yards",
    "punt_returns": "pr_returns", "punt_return_yards": "pr_yards",
}
# Madden's field-goal range columns: (made columns, missed columns) per range
FG_RANGES = {
    "29": (("fg_made_0_19", "fg_made_20_29"), ("fg_missed_0_19", "fg_missed_20_29")),
    "39": (("fg_made_30_39",), ("fg_missed_30_39",)),
    "49": (("fg_made_40_49",), ("fg_missed_40_49",)),
    "50": (("fg_made_50_59", "fg_made_60_"), ("fg_missed_50_59", "fg_missed_60_")),
}
CAREER_FIELDS = (["espn_id", "gsis_id", "player_id", "full_name", "first_season", "last_season", "seasons"]
                 + list(CAREER_COLUMNS.values()) + ["def_tackles"]
                 + [f"kick_{k}_{r}" for r in FG_RANGES for k in ("fgm", "fga")])


def _get(url, cache_name, refresh=False):
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, cache_name)
    if refresh or not os.path.exists(path):
        req = urllib.request.Request(url, headers={"User-Agent": "project-mu-history-backfill"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read()
        with open(path, "wb") as f:
            f.write(data)
    return path


def _num(v):
    try:
        return float(v) if v not in ("", "NA", None) else 0.0
    except ValueError:
        return 0.0


def sum_career(stat_rows):
    """stat_rows: nflverse stats_player rows for one player, any seasons. Returns the summed season_stat_lines
    columns plus first/last season and the number of seasons (pure)."""
    out = {col: 0.0 for col in CAREER_COLUMNS.values()}
    for r in (f"kick_{k}_{rng}" for rng in FG_RANGES for k in ("fgm", "fga")):
        out[r] = 0.0
    seasons = set()
    for row in stat_rows:
        seasons.add(int(row["season"]))
        for src, col in CAREER_COLUMNS.items():
            out[col] += _num(row.get(src))
        for rng, (made, missed) in FG_RANGES.items():
            m = sum(_num(row.get(c)) for c in made)
            out[f"kick_fgm_{rng}"] += m
            out[f"kick_fga_{rng}"] += m + sum(_num(row.get(c)) for c in missed)
    out["def_tackles"] = out["def_solo"] + out["def_assists"]
    out = {k: (int(v) if float(v).is_integer() else round(v, 1)) for k, v in out.items()}
    out["first_season"] = min(seasons) if seasons else None
    out["last_season"] = max(seasons) if seasons else None
    out["seasons"] = len(seasons)
    return out
