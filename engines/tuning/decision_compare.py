"""
Decision comparison report for a simulated season (docs/CLOSE_OUT_CHECKLIST.md P3-07).

  python3 -m engines.tuning.decision_compare --dsn DSN --season 2026 [--targets PATH] [--out-dir DIR]

engines/tuning/compare.py scores a season's *stat* output against the real-NFL stat bands. This module scores
the *decisions* behind it against data/tuning/decision_targets.json, using the gates in
docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md:
  §1  how a gate is scored (band / median ± tolerance / rate ± relative tolerance; no silent pass)
  §2  A1-A7, the decided gates (career length, retirement age, head-coach changes, trades, team movement,
      draft by round, rookie usage)
  §4  the decisions with no dataset yet — listed as missing, never faked
  §5  the quantities rejected as gates — reported, never scored

Only the gates §2 marks as decided get a PASS/FAIL. A quantity the database cannot measure is NOT MEASURED with
a reason; that is a failure of the run's coverage, not a silent pass (the overall verdict is INCOMPLETE).

Mu-side sources, per gate:
  A1 career length         every career that had ended by the season: a retirement (player_retirements), or
                           two consecutive seasons with no signed-or-played player_seasons row and no later
                           signing, which reopens it (TUNING_ACCEPTANCE_THRESHOLDS.md §7 decision 11). A season
                           is signed-or-played when its row has a team_id (Signed/PracticeSquad) or the player
                           has games that season (season_stat_general, else player_stats): an offseason
                           FreeAgent capture keeps the same season number and nulls a played season's team, so
                           team_id alone is not enough. A retiree with no signed-or-played season still counts,
                           with the retirement-season row as the snapshot. Length is years_of_experience + 1
                           over those seasons, else their distinct count; the drafted cohort from
                           players.draft_round 1-7 (Madden's PLYR_DRAFTROUND, §7 decision 10), not
                           draft_class/draft_picks
  A2 retirement age        the age on the last signed-or-played season of that same cohort, or on the
                           retirement-season row for a retiree with neither (a retirement may be recorded a
                           year after it)
  A3 head-coach changes    coach_tenures (head coaches only; coordinator_tenures is a different role); the
                           between-seasons count is measured only when that season's hiring cycle ran
                           (coach_hot_seat rows exist); A3.midseason is a gate on the 3-season mean inside
                           0-3, per-season values reported, no per-season fail (JR 2026-12-11, M-4456)
  A4 trades                gm_trade_proposals APPROVED/EXECUTED; the in-season gate also needs the weekly
                           league office to have run (league_office_runs REGULAR_WEEK WRITTEN) and every
                           in-season trade-window week to carry a proposal or the weekly GM pass's own receipt
                           (gm_week_runs WRITTEN; a legacy season with no receipts falls back to
                           fantasy_projections, which the note then names — M-4451/M-4479), plus week 1 when
                           that season's week-1 run is WRITTEN, else the engine never saw that week and the
                           count is not a season's worth of decisions; an accepted exception JR recorded for
                           one database, window and week set (M-4449) scores the gate as
                           PASS (accepted exception) with the shortfall still listed; A4.offseason is a gate
                           on the 3-season mean 45-84 with each season at least 45, scored only when the
                           five-stage offseason engine left a receipt (M-4455)
  A5 team movement         each player's last in-season week team (`depth_charts` / `player_stats` weeks 1-23,
                           `JR > MU_COACH > player_stats > MADDEN`, falling back to `player_seasons.team_id`
                           only when neither has an in-season entry; JR 2026-12-01, M-3321) across two
                           consecutive seasons, with >= 8 games each (`season_stat_general`, else
                           `player_stats` games); the ledger's MOVED rows are not read. The tiers reported
                           BESIDE it (M-3319 / M-3331) split that same cohort's drafted players into
                           equal-mass OVR thirds (mean of the two seasons' `overall_rating`), compared by
                           `tier.moved / ranked.moved`, with `player_seasons.role` as the native axis when
                           populated — report only, and the A5 rule is untouched
  A6 draft by round        draft_prospects actual picks linked to players; "started season" = 8+ games
                           started at the player's own position — depth 1 in his own slot, in a week his team
                           played, in the chart in force for that team/week (per slot, the newest week <=
                           that week at which the slot has a player, JR > MU_COACH > MADDEN within it;
                           (Y-1, 24-30) before (Y, 31-32) before week 1; §7 decision 12), not a week in any slot
  A7 rookie usage          first-season games of drafted skill players, excluding linemen (no stat line)
  A7 companion (M-5047)    REPORT ONLY, Mu-side reference only: games with >= 10 downs, games started, mean
                           downs/game, and the share of 12+ game rookies with < 100 season downs, on the same
                           cohort from season_stat_general and game_stat_general; the cached nflverse history
                           has no snap counts or games started, so there is no real baseline, no target band
                           and no verdict, and no A7 or overall verdict changes
  A1.inflow (P3-06a)      report only: players entering the league in the season, split drafted/undrafted
                           (Madden's draft round; else the class's pick count when the class had at least
                           that many rookies, because then every bound pick must have entered; else the
                           split is unknown and both halves are None), and the roster bound
                           (signed-or-played slots / entrants) that sets what A1's population can produce.
  FA-1 free agency         three rows (FREE_AGENCY_RESOLUTION_DIAGNOSIS.md §5): FA-1a cross-team acceptance
                           (`contract_offers` ACCEPTED among `status <> 'OPEN'` joined to prior teams at
                           `relationship_roster_observations` `tick < 26`), FA-1b signings by OVR third
                           (`movement_tier_table`, drafted subset of all players observed at `tick < 26`
                           plus decided FA offerees; role axis unmeasured when `player_seasons.role` is NULL),
                           FA-1c in-season signings per team-game (players moving from NULL or absent to an
                           active Roster spot, plus cross-team PracticeSquad-to-active-Roster poaches —
                           `player_contracts` present when contract history exists, excluding PracticeSquad
                           additions, same-team promotions, and game-day elevations per JR 2026-12-02 M-3396 &
                           M-3411 — between consecutive `relationship_roster_observations` ticks 1–23, divided
                           by `2 * completed_games`; seasons with < 17 observation ticks, starting after tick 2,
                           with a tick gap > 2, or ending before tick 22 when playoff games are played are
                           `NOT MEASURED`; `REPORT ONLY` until cached PFR transaction logs exist in
                           `decision_targets`).

Per-season count gates (A3 between seasons, A4 in-season trades, A5 team movement) are scored on a season's
three consecutive-season mean, with each of those seasons also inside its band (TUNING_ACCEPTANCE_THRESHOLDS.md
§1 "3-season average" and §7 decision 4). A season counts only once it has been simulated (MIN_SEASON_GAMES).

Output: decisions_<season>.md + .json beside the stat report (data/tuning/seasons/<run>/ for a run database).
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
from dataclasses import dataclass, field

from engines.gm_direction import TRADE_DEADLINE_WEEK
from engines.relationship_producers.calendar import LAST_GAME_TICK
from engines.tuning import decision_targets as D

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
TARGETS_DEFAULT = os.path.join(ROOT, "data", "tuning", "decision_targets.json")
# JR's recorded gate exceptions (M-4449): read by `compare_decisions`, never inferred from the board.
EXCEPTIONS_DEFAULT = os.path.join(ROOT, "data", "tuning", "acceptance_exceptions.json")
SEASONS_DIR = os.path.join(ROOT, "data", "tuning", "seasons")

MIN_COHORT = D.MIN_COHORT                 # a group below this reports nothing rather than a misleading gate
TRADE_STATUSES = ("APPROVED", "EXECUTED")  # a proposal that became a deal
REGULAR_WEEKS = 18                        # the in-season window is Week 1 - the last game of the season
SEED_WEEK = 1                             # the week a tuning database is created at; the walk cannot plan it
OFFSEASON_WEEK = 24                       # the week the GM engine's five offseason stages run (gm_trade_engine)
OFFSEASON_STAGES = 5                      # `gm_trade_engine.OFFSEASON_STAGES`: post-SB, re-signing, FA, draft, preseason
WINDOW_SEASONS = 3                        # §1/§7 decision 4: a season's count is judged on a 3-season mean
MIN_SEASON_GAMES = 256                    # 32 x 17 / 2 = 272 regular games; 256 proves the season was played
REGULAR_SEASON_GAMES = 272                # 32 x 17 / 2 regular-season games
MIN_MOVEMENT_PLAYERS = 300                # A5: below this an eligibility cohort is noise (the real one is ~780)
MIN_TIER_MOVERS = 20                      # A5.shape: below this ranked-mover count a pair's share is noise
A4_SEASON_LO, A4_SEASON_HI = 3, 25        # §2 A4 / §7 decision 9: a single in-season trade count can wander this far
MEDIAN_TOL = 1.0                          # §7 decision 3: median +/-1 season
MEDIAN_TOL_LONG = 1.5                     # ... +/-1.5 for QB/K/P
AGE_TOL = 1.5                             # A2: median +/-1.5 years
SHARE_TOL = 0.10                          # shares +/-10 points
RATE_TOL = 0.20                           # rates +/-20% relative
ROOKIE_MEDIAN_TOL = 2.0                   # A7: median games +/-2
ROOKIE_MEANINGFUL_DOWNS = 10              # A7 companion: a game is meaningful with >= 10 downs
ROOKIE_LOW_DOWNS_CUTOFF = 100             # A7 companion: a 12+ game rookie under 100 season downs
LONG_MEDIAN_GROUPS = ("QB", "K", "P")
STARTED_SEASON_WEEKS = 8                  # §7 decision 12: a started season is 8+ games started at his position
STARTED_SOURCES = ("JR", "MU_COACH", "MADDEN")   # per slot JR > MU_COACH > MADDEN; MADDEN is the fallback
UNSIGNED_SEASONS_END_CAREER = 2           # §7 decision 11: two consecutive seasons with no signed-or-played row end it
FA_STAGES = ("FREE_AGENCY", "COMBINE")
FA_IN_SEASON_MIN_TICK = 1
FA_IN_SEASON_MAX_TICK = LAST_GAME_TICK
FA_IN_SEASON_MIN_TICKS = REGULAR_WEEKS - 1  # 17 of 23 in-season ticks (ticks 1–23, Super Bowl included)
FA_IN_SEASON_MAX_START_TICK = 2             # missing weeks 1–4 drops peak pickup volume
FA_IN_SEASON_MAX_GAP = 2                    # at most one missed tick between consecutive observations
FA_IN_SEASON_MIN_END_TICK = FA_IN_SEASON_MAX_TICK - FA_IN_SEASON_MAX_GAP + 1  # >= 22 when playoffs played
FA_PRIOR_TICK = 26                        # tick < 26 is the last roster observation before FREE_AGENCY (tick 26)

# Madden 27 positions -> decision_targets' position groups (D.group_of handles the nflverse spellings)
MU_GROUPS = {
    "QB": {"QB"}, "RB": {"HB", "FB", "RB"}, "WR": {"WR"}, "TE": {"TE"},
    "OL": {"LT", "LG", "C", "RG", "RT", "OT", "OG", "T", "G", "OL"},
    "DL": {"LE", "RE", "DT", "NT", "LEDG", "REDG", "DE", "DL"},
    "LB": {"LOLB", "MLB", "ROLB", "MIKE", "SAM", "WILL", "OLB", "ILB", "LB"},
    "DB": {"CB", "FS", "SS", "DB", "S"},
    "K": {"K"}, "P": {"P"},
}
# Madden's roster position -> the depth-chart slot that is that position. The defensive codes the roster uses
# (LEDG/REDG/MIKE/WILL/SAM) and RB map to the slot's name; every other position is its own slot name.
OWN_SLOT = {"LEDG": "LE", "REDG": "RE", "MIKE": "MLB", "WILL": "ROLB", "SAM": "LOLB", "RB": "HB"}
# the real rookie-usage cohort excludes linemen (they have no stat line)

PASS, FAIL = "PASS", "FAIL"
NOT_MEASURED, INCOMPLETE, REPORT_ONLY = "NOT MEASURED", "INCOMPLETE", "REPORT ONLY"

# TUNING_ACCEPTANCE_THRESHOLDS.md §4: decisions with no dataset yet. Listed, never computed.
# P3-06a's inflow is measured now (A1.inflow), so it is no longer listed here.
NOT_YET_COMPUTABLE = (
    ("GM changes per season", "owner_hiring / GM hot seat", "no open dataset; curate, or use HC changes as proxy"),
    ("Coordinator changes per season", "owner_hiring, coaching_tree_hiring",
     "no open dataset; same route"),
    ("Blockbuster trade rate", "MAX_BLOCKBUSTERS", "join trades.csv pfr_id to draft_picks.w_av or Pro Bowl honours"),
    ("Holdouts / public trade requests", "trade_requests, player leaks", "reported events only; a curated table"),
    ("Contract extensions per season", "contracts_engine", "nflverse contract data, not in the current cache"),
)
# §5: quantities that look like targets but are not gated, with what covers them instead.
REPORTED_NOT_GATED = (
    ("Win-loss records, playoff seeds, award winners",
     "outputs of every engine at once, and noisy; the league-shape and per-stat gates cover them"),
    ("Free-agent dollars per season",
     "derived from cap growth, market curves and structure; the team-movement rate covers the market"),
    ("Retirement announcement timing",
     "Mu decides retirements at one offseason stage by design; retirement age and career length cover it"),
)


def mu_group_of(position):
    """Mu's position group for a Madden 27 position (e.g. LEDG -> DL, MIKE -> LB), or None."""
    if not position:
        return None
    p = str(position).upper().strip()
    for grp, members in MU_GROUPS.items():
        if p in members:
            return grp
    return None


# ------------------------------------------------------------------ pure extractors

def coach_changes(tenures, season, midseason_fires=()):
    """Head-coach changes around `season` from (team_id, coach_id, start_season, end_season|None) rows.

    The first coach of a season is the earliest-starting tenure covering it, the last the latest (the same
    rule the real metric gets from the first and last game's coach). `midseason_fires` are the team ids the coach
    hot seat fired in season under `phase = 'MIDSEASON'` (engines/coach_hot_seat.midseason_seat, JR's rule of
    2026-11-17): his tenure closes at the season and his successor starts the next one, so there is no second
    tenure inside the season to count — the hot-seat decision is the mid-season change. Returns
      between_seasons  teams whose last coach of `season` is not the first coach of `season + 1` — the hires
                       the season's Black Monday and hiring cycle made — plus teams whose coach's tenure ends
                       in `season` with no successor hired yet (an unfilled vacancy is still a change)
      midseason        teams with two or more distinct head coaches inside `season`, plus the teams fired
                       mid-season by the coach hot seat
      teams            teams with a head coach in `season`
      vacancies        teams counted above whose successor had not been hired (a hiring cycle still running)
    """
    def covering(s):
        by_team = {}
        for team, coach, start, end in tenures:
            if start <= s and (end is None or end >= s):
                by_team.setdefault(team, []).append((start, coach, end))
        out = {}
        for t, rows in by_team.items():
            rows.sort()
            first, last = rows[0][1], rows[-1][1]
            out[t] = (first, last, rows[-1][2])
        return out

    cur, nxt = covering(season), covering(season + 1)
    between = vacancies = 0
    for t, (_first, last, last_end) in cur.items():
        if t in nxt:
            if last != nxt[t][0]:
                between += 1
        elif last_end == season:            # the coach left and no successor has been hired yet
            between += 1
            vacancies += 1
    mid = {t for t, (first, last, _end) in cur.items() if first != last}
    mid |= {t for t in midseason_fires if t in cur}
    return {"between_seasons": between, "midseason": len(mid), "teams": len(cur), "vacancies": vacancies}


def trade_counts(rows, season, last_week=REGULAR_WEEKS):
    """Approved trades in `season` from (season, week, status, trade_window) gm_trade_proposals rows.

    in_season is Weeks 1 - the season's last game (the §2 A4 gate, cutdown week excluded); offseason is
    every other approved row (OFFSEASON, DRAFT_DAY). `proposed` counts every row for the season, whatever
    its status, so a season where the engine barely ran is visible.
    """
    season_rows = [r for r in rows if r[0] == season]
    approved = [r for r in season_rows if r[2] in TRADE_STATUSES]
    in_season = [r for r in approved
                 if r[3] == "IN_SEASON" and 1 <= (r[1] or 0) <= last_week]
    offseason = [r for r in approved if r not in in_season]
    by_status = {}
    for r in season_rows:
        by_status[r[2]] = by_status.get(r[2], 0) + 1
    return {"in_season": len(in_season), "offseason": len(offseason), "all": len(approved),
            "proposed": len(season_rows), "by_status": by_status}


def _group_bands(pool):
    """{group: decision_targets.band} for every group with a cohort (small ones still report n)."""
    out = {}
    for grp in D.GROUP_ORDER:
        vals = pool.get(grp) or []
        if vals:
            out[grp] = D.band(vals)
    return out


def career_lengths(rows, drafted_ids):
    """Career lengths of retired players from (player_id, retired_season, row_season, position, yoe) rows.

    Length is seasons since debut: max(years_of_experience) + 1 when the save carries it (a veteran loaded
    at the 2026 start keeps his real length), else the number of distinct seasons the tuning database has.
    Returns {"drafted"|"all_players": {group: band}, "careers": n}.
    """
    by_player = {}
    for pid, retired, row_season, position, yoe in rows:
        e = by_player.setdefault(pid, {"retired": retired, "seasons": set(), "pos": None,
                                       "pos_season": None, "yoe": []})
        e["seasons"].add(row_season)
        if position and (e["pos_season"] is None or row_season >= e["pos_season"]):
            e["pos"], e["pos_season"] = position, row_season
        if yoe is not None:
            e["yoe"].append(yoe)
    pools = {"drafted": {}, "all_players": {}}
    for pid, e in by_player.items():
        length = (max(e["yoe"]) + 1) if e["yoe"] else len(e["seasons"])
        grp = mu_group_of(e["pos"])
        if not grp:
            continue
        pools["all_players"].setdefault(grp, []).append(length)
        if pid in drafted_ids:
            pools["drafted"].setdefault(grp, []).append(length)
    return {"drafted": _group_bands(pools["drafted"]),
            "all_players": _group_bands(pools["all_players"]),
            "careers": len(by_player)}


def retirement_ages(rows, drafted_ids):
    """Retirement ages from (player_id, retired_season, position, age|None) rows -> per-population bands."""
    pools = {"drafted": {}, "all_players": {}}
    n = 0
    for pid, _season, position, age in rows:
        grp = mu_group_of(position)
        if grp is None or age is None:
            continue
        n += 1
        pools["all_players"].setdefault(grp, []).append(float(age))
        if pid in drafted_ids:
            pools["drafted"].setdefault(grp, []).append(float(age))
    return {"drafted": _group_bands(pools["drafted"]),
            "all_players": _group_bands(pools["all_players"]),
            "n": n}


def movement_counts(rows):
    """Players changing teams between two consecutive seasons.

    rows: (player_id, season, team_id|None, games). Eligible = a team and >= 8 games in both seasons, the
    real metric's rule. Returns {"from_season", "to_season", "eligible", "moved", "rate"} or None when the
    rows don't hold exactly two seasons.
    """
    seasons = sorted({r[1] for r in rows})
    if len(seasons) != 2:
        return None
    lo, hi = seasons
    by = {}
    for pid, season, team, games in rows:
        by.setdefault(pid, {})[season] = (team, games or 0)
    eligible = moved = 0
    for seasons_by_team in by.values():
        a, b = seasons_by_team.get(lo), seasons_by_team.get(hi)
        if not a or not b:
            continue
        (ta, ga), (tb, gb) = a, b
        if ga >= 8 and gb >= 8 and ta and tb:
            eligible += 1
            if ta != tb:
                moved += 1
    return {"from_season": lo, "to_season": hi, "eligible": eligible, "moved": moved,
            "rate": round(moved / eligible, 4) if eligible else None}


def started_seasons(rows):
    """{player_id: set(seasons)} for seasons the player started at his own position.

    rows: (player_id, season, week, position_slot, own_slot, source). A season counts only when he was depth 1
    at his own slot in STARTED_SEASON_WEEKS (8) distinct weeks of the chart in force (TUNING_ACCEPTANCE_
    THRESHOLDS.md §7 decision 12): the reader resolves each slot JR > MU_COACH > MADDEN, so all three sources
    are eligible here. A returner or sub-package slot (KR, PR, 3DRB, SLWR, SUBLB, ...) is not his own
    position and never counts.
    """
    weeks = {}
    for pid, season, week, slot, own_slot, source in rows:
        if source not in STARTED_SOURCES or not own_slot or slot != own_slot:
            continue
        weeks.setdefault((pid, season), set()).add(week)
    out = {}
    for (pid, season), season_weeks in weeks.items():
        if len(season_weeks) >= STARTED_SEASON_WEEKS:
            out.setdefault(pid, set()).add(season)
    return out


def draft_outcomes(rows, started_seasons, through_season):
    """Draft outcomes by round from (player_id, draft_season, round, position, games) rows.

    Only classes with at least two seasons to establish are counted (draft_season <= through_season - 1).
    started_seasons: {player_id: set(seasons)} from started_seasons(): a season counts as started only when
    the player held his own position in 8+ weeks (depth_charts). Returns
    {round: {"n", "games_median", "share_started_2plus"}}.
    """
    by_round = {}
    for pid, draft_season, rnd, _position, games in rows:
        try:
            r = int(rnd)
        except (TypeError, ValueError):
            continue
        if not 1 <= r <= 7 or draft_season > through_season - 1:
            continue
        by_round.setdefault(r, []).append({"games": games or 0,
                                           "started": len(started_seasons.get(pid) or ())})
    out = {}
    for r, cohort in sorted(by_round.items()):
        games = [c["games"] for c in cohort]
        out[str(r)] = {"n": len(cohort), "games_median": D.band(games).get("median"),
                       "share_started_2plus": D.share_at_least([c["started"] for c in cohort], 2)}
    return out


def rookie_usage(rows):
    """First-season games of drafted skill players from (player_id, draft_season, round, position, games)."""
    games = []
    for _pid, _draft_season, _round, position, g in rows:
        grp = mu_group_of(position)
        if grp is None or grp == "OL":
            continue
        games.append(g or 0)
    if not games:
        return {"n": 0}
    return {"n": len(games), "median_games": D.band(games).get("median"),
            "share_8plus": D.share_at_least(games, 8), "share_12plus": D.share_at_least(games, 12)}


def rookie_usage_companion(rows, snap_rows=None):
    """Mu-side companion to A7 (M-5047, REPORT ONLY): meaningful games, starts and downs per game.

    Uses the same cohort as `rookie_usage` (drafted skill players, linemen excluded). `snap_rows` maps
    (player_id, draft_season) to {"downs", "games_started", "meaningful_games", "pg_games"} from
    `read_rookie_snap_rows`; missing entries read as zero. This is reference only because the cached
    nflverse history has no per-rookie snap counts or games started, so there is no real baseline and no
    target band; nothing here is scored. Shares divide by the whole cohort (zero-game rookies included),
    mean downs per game by the rookies with at least one game.
    """
    snap_rows = snap_rows or {}
    cohort = []
    for pid, draft_season, _round, position, games in rows:
        grp = mu_group_of(position)
        if grp is None or grp == "OL":
            continue
        info = snap_rows.get((pid, draft_season)) or {}
        games = games or 0
        downs = info.get("downs")
        starts = info.get("games_started")
        meaningful = info.get("meaningful_games")
        cohort.append({
            "games": games,
            "downs": 0 if downs is None else downs,
            "games_started": 0 if starts is None else starts,
            "meaningful_games": 0 if meaningful is None else meaningful,
            "pg_games": info.get("pg_games"),
        })
    if not cohort:
        return {}
    n = len(cohort)
    played = [c for c in cohort if c["games"] > 0]
    meaningful = [c["meaningful_games"] for c in cohort]
    starts = [c["games_started"] for c in cohort]
    downs_per_game = [c["downs"] / c["games"] for c in played]
    twelve = [c for c in cohort if c["games"] >= 12]
    low_twelve = [c for c in twelve if c["downs"] < ROOKIE_LOW_DOWNS_CUTOFF]
    no_pg = sum(1 for c in cohort if c["games"] > 0 and c["pg_games"] == 0)
    return {
        "n": n,
        "games_threshold": ROOKIE_MEANINGFUL_DOWNS,
        "low_downs_cutoff": ROOKIE_LOW_DOWNS_CUTOFF,
        "n_with_games": len(played),
        "n_with_games_without_per_game": no_pg,
        "meaningful_games_mean": round(sum(meaningful) / n, 2),
        "n_meaningful_8plus": sum(1 for v in meaningful if v >= 8),
        "n_meaningful_12plus": sum(1 for v in meaningful if v >= 12),
        "share_meaningful_8plus": D.share_at_least(meaningful, 8),
        "share_meaningful_12plus": D.share_at_least(meaningful, 12),
        "mean_downs_per_game": (round(sum(downs_per_game) / len(downs_per_game), 2)
                                if downs_per_game else None),
        "mean_games_started": round(sum(starts) / n, 2),
        "n_started": sum(1 for v in starts if v > 0),
        "n_started_8plus": sum(1 for v in starts if v >= 8),
        "share_started": D.share_at_least(starts, 1),
        "share_started_8plus": D.share_at_least(starts, 8),
        "games_12plus_n": len(twelve),
        "games_12plus_under_100_downs_n": len(low_twelve),
        "share_12plus_under_100_downs": (len(low_twelve) / len(twelve) if twelve else None),
    }


def read_rookie_snap_rows(cur, rows):
    """Per-rookie season downs, games started and >=10-down game counts for A7's companion.

    Downs and games started come from `season_stat_general`, falling back to the per-game table when the
    season row is missing; meaningful games count completed regular-season `game_stat_general` rows with
    `downs_played >= ROOKIE_MEANINGFUL_DOWNS`. Returns None when the database has no `game_stat_general`
    table (older tuning copies), so the companion rows are omitted rather than faked.
    """
    keys = sorted({(r[0], r[1]) for r in rows if r[0] is not None and r[1] is not None})
    if not table_exists(cur, "game_stat_general"):
        return None
    if not keys:
        return {}
    pids = sorted({pid for pid, _season in keys})
    seasons = sorted({season for _pid, season in keys})
    found = {}
    for (pid, season, downs, starts, pg_downs, pg_starts, meaningful, pg_games) in _fetch(cur, """
        SELECT dp.player_id, dp.draft_season, g.downs_played, g.games_started,
               pg.downs, pg.starts, pg.meaningful_games, pg.pg_games
          FROM draft_prospects dp
          LEFT JOIN season_stat_general g
                 ON g.player_id = dp.player_id AND g.season = dp.draft_season
          LEFT JOIN (
              SELECT gsg.player_id, gm.season,
                     sum(COALESCE(gsg.downs_played, 0)) AS downs,
                     count(*) FILTER (WHERE COALESCE(gsg.games_started, 0) > 0) AS starts,
                     count(*) FILTER (WHERE COALESCE(gsg.downs_played, 0) >= %s) AS meaningful_games,
                     count(*) AS pg_games
                FROM game_stat_general gsg
                JOIN games gm ON gm.id = gsg.game_id
               WHERE gm.status = 'COMPLETED' AND gm.game_type = 'REGULAR_SEASON'
                 AND gm.season = ANY(%s)
               GROUP BY 1, 2
          ) pg ON pg.player_id = dp.player_id AND pg.season = dp.draft_season
         WHERE dp.player_id = ANY(%s) AND dp.draft_season = ANY(%s)""",
                        (ROOKIE_MEANINGFUL_DOWNS, seasons, pids, seasons)):
        if (pid, season) not in keys:
            continue
        found[(pid, season)] = {
            "downs": downs if downs is not None else (pg_downs or 0),
            "games_started": starts if starts is not None else (pg_starts or 0),
            "meaningful_games": meaningful or 0,
            "pg_games": pg_games or 0,
        }
    return found


def player_inflow(rows, slots=None, classes=None, picks=None, linked=None):
    """Players entering the league per season, split into drafted and undrafted (CLOSE_OUT P3-06a).

    rows: (player_id, first_season, years_of_experience, draft_round|None), one per player, where
    first_season is his first signed-or-played season (the A1 predicate).
    slots: {season: signed-or-played roster rows}, classes: {draft_season: class size}, picks:
    {draft_season: picks}, linked: {player_id: draft_season} for linked actual picks. A draft may enter
    in its own season only.

    `drafted` is exact when the save carries Madden's PLYR_DRAFTROUND (1-7) or the pick is linked to a
    player. An older database has neither (the pre-reader-v9 tuning copies), so the class's own pick count
    bounds it instead: the bound rests on the premise that a drafted player must enter, so it holds only
    while `rookies >= picks` (every slot was filled by an entrant); with fewer rookies than slots the premise
    has failed, both halves of the split are None and `split_source` is "bounded_inconsistent" rather than
    claiming "0 undrafted". `split_source` says which of the four it is. A season with no pick count at all
    reports 0 drafted of its rookies as "unknown": nothing was available to bound it. `picks` is the pick
    schedule's slot count unless the season also has rows with `used` true, in which case it counts only the
    picks actually made (read_player_inflow).
    `bound` is the arithmetic that bounds A1 — roster slots / entrants — never a gate.
    """
    by_season = {}
    for pid, season, yoe, draft_round in rows:
        if (yoe or 0) != 0:
            entry = by_season.setdefault(season, {"newcomers": 0, "rookies": 0, "drafted": 0,
                                                  "veteran_newcomers": 0})
            entry["newcomers"] += 1
            entry["veteran_newcomers"] += 1
            continue
        entry = by_season.setdefault(season, {"newcomers": 0, "rookies": 0, "drafted": 0,
                                              "veteran_newcomers": 0})
        entry["newcomers"] += 1
        entry["rookies"] += 1
        picked = (draft_round is not None and str(draft_round).strip().isdigit()
                  and 1 <= int(draft_round) <= 7)
        picked = picked or (pid in (linked or {}) and (linked or {})[pid] == season)
        if picked:
            entry["drafted"] += 1
    out = {}
    for season, entry in by_season.items():
        rookies = entry["rookies"]
        pick_count = (picks or {}).get(season)
        drafted = entry["drafted"]
        if drafted:
            source = "exact"
        elif not pick_count:
            source = "unknown"                       # no draft rounds and no pick schedule: nothing to bound
        elif rookies >= pick_count:
            drafted = pick_count                     # the premise holds: every bound pick must have entered
            source = "bounded"
        else:
            drafted = None                           # fewer rookies than slots: the premise has failed
            source = "bounded_inconsistent"
        slots_n = (slots or {}).get(season)
        out[season] = {
            "newcomers": entry["newcomers"], "rookies": rookies,
            "veteran_newcomers": entry["veteran_newcomers"],
            "drafted": drafted,
            "undrafted": rookies - drafted if drafted is not None else None,
            "class_size": (classes or {}).get(season), "picks": pick_count, "split_source": source,
            "roster_slots": slots_n, "seed": False,
            "bound": round(slots_n / entry["newcomers"], 2) if slots_n else None,
            "bound_53": round(32 * 53 / entry["newcomers"], 2),
        }
    return out


# ------------------------------------------------------------------ database reads

def _fetch(cur, sql, params=None):
    cur.execute(sql, params or ())
    return cur.fetchall()


def table_exists(cur, name):
    return bool(_fetch(cur, "SELECT to_regclass(%s) IS NOT NULL", (name,))[0][0])


def column_exists(cur, table, column):
    """Whether a table has a column: older tuning copies predate players.draft_round (reader v9)."""
    return bool(_fetch(cur, "SELECT count(*) FROM information_schema.columns "
                            "WHERE table_name = %s AND column_name = %s", (table, column))[0][0])


def read_drafted_ids(cur):
    """Players Madden records as drafted: players.draft_round 1-7 (PLYR_DRAFTROUND, reader v9 / load_save).
    Veterans get it from the save, so the cohort is not limited to players Mu drafted (§7 decision 10)."""
    return {r[0] for r in _fetch(cur, "SELECT id FROM players WHERE draft_round BETWEEN 1 AND 7")}


def read_season_summary(cur, season):
    """The row counts that say whether the season has enough data for the gates at all."""
    def one(sql, params=()):
        rows = _fetch(cur, sql, params)
        return rows[0][0] if rows else 0
    completed = one("SELECT count(*) FROM games WHERE season = %s AND status = 'COMPLETED'", (season,))
    regular_runs = one("SELECT count(DISTINCT week) FROM league_office_runs "
                       "WHERE season = %s AND stage = 'REGULAR_WEEK' "
                       "AND status = 'WRITTEN'", (season,))
    return {
        "completed_games": completed,
        "regular_weeks_run": regular_runs,
        "player_season_rows": one("SELECT count(*) FROM player_seasons WHERE season = %s", (season,)),
        "retirements": one("SELECT count(*) FROM player_retirements WHERE season <= %s", (season,)),
        "transitions": (one("SELECT count(*) FROM player_season_transitions WHERE to_season = %s", (season,))
                        if table_exists(cur, "player_season_transitions") else 0),
        "proposals": one("SELECT count(*) FROM gm_trade_proposals WHERE season = %s", (season,)),
        "picks_numbered": (one("SELECT count(*) FROM draft_picks "
                               "WHERE draft_season = %s AND overall_pick IS NOT NULL", (season + 1,))
                           if table_exists(cur, "draft_picks") else 0),
        "prospects_linked": (one("SELECT count(*) FROM draft_prospects "
                                 "WHERE player_id IS NOT NULL AND actual_pick IS NOT NULL")
                             if table_exists(cur, "draft_prospects") else 0),
    }


def read_season_facts(cur, seasons):
    """{season: {"completed_games", "regular_weeks_run", "regular_weeks"}} for the seasons asked for.

    A season is *simulated* when it has MIN_SEASON_GAMES completed games; the weekly engine has run a season
    when it has REGULAR_WEEKS DISTINCT REGULAR_WEEK runs with status WRITTEN (PLANNED is only the pre-write row).
    `regular_weeks` is which weeks those rows name, because "17 of 18" is a complete season when the one it
    lacks is the seed week and a shortfall when it is any other (`weekly_shortfall`).
    """
    seasons = sorted(set(seasons))
    if not seasons:
        return {}
    games = dict(_fetch(cur, "SELECT season, count(*) FROM games "
                              "WHERE status = 'COMPLETED' AND season = ANY(%s) GROUP BY 1", (seasons,)))
    weeks = dict(_fetch(cur, "SELECT season, count(DISTINCT week) FROM league_office_runs "
                             "WHERE stage = 'REGULAR_WEEK' AND status = 'WRITTEN' "
                             "AND season = ANY(%s) GROUP BY 1", (seasons,)))
    week_rows = _fetch(cur, "SELECT DISTINCT season, week FROM league_office_runs "
                            "WHERE stage = 'REGULAR_WEEK' AND status = 'WRITTEN' "
                            "AND season = ANY(%s)", (seasons,))
    by_season = {}
    for s, w in week_rows:
        if w is not None:
            by_season.setdefault(int(s), []).append(int(w))
    return {s: {"completed_games": int(games.get(s) or 0),
                "regular_weeks_run": int(weeks.get(s) or 0),
                "regular_weeks": sorted(by_season.get(s) or [])} for s in seasons}


def weekly_shortfall(entry):
    """None when a season's weekly league office ran the whole season it could run, else a short description.

    REGULAR_WEEKS weeks is a full season. **One short is the seed week**: a tuning database is created at the
    week its clone is at and that week is never planned — the `--auto-init` load that seeds the database runs
    before the neutral progression bootstrap the league office needs, and a repeat ingest of the same week is a
    no-op (TUNING_LEAGUE.md §6a, "Week 1 is not planned"). A season whose weeks are exactly SEED_WEEK+1..REGULAR_WEEKS
    is therefore complete in the only sense the walk can make it, and A4 counts it (JR, 2026-12-01, on p5loop3's
    2026 season: 17 of 18, weeks 2-18). Two short, or one short with any other week missing, is a week the office
    should have written and stays a shortfall.
    """
    run = int(entry.get("regular_weeks_run") or 0)
    weeks = entry.get("regular_weeks")
    if run >= REGULAR_WEEKS:
        return None
    if (run == REGULAR_WEEKS - 1 and weeks is not None
            and sorted(int(w) for w in weeks) == list(range(SEED_WEEK + 1, REGULAR_WEEKS + 1))):
        return None
    return f"{run} of {REGULAR_WEEKS} REGULAR_WEEK runs"


def read_trade_window_evidence(cur, seasons):
    """{season: {"proposal_weeks", "gm_week_weeks", "gm_week_failed", "gm_week_receipts",
    "receipt_weeks"}} — the per-week evidence the in-season trade window ran.

    A4 counts the trades the weekly GM engine proposed, and the league office's REGULAR_WEEK rows say the
    *office* ran a week, not that the weekly engine pass behind it finished. The RPLY run's 2028 week 6 is the
    case (audit-c1, M-4446 (b); M-4451): the ingest child was killed inside `run_weekly_engines` before
    `step_gm`, so that week holds no proposals, no transactions and no fantasy projections, yet its league
    office row is WRITTEN and a season that looked complete on 18 runs scored a trade count that never saw the
    week.

    `proposal_weeks` is every trade-window week `gm_trade_proposals` has a row for, whatever its status: a week
    the engine ran and turned down still carries the proposals its search raised.

    `gm_week_weeks` is every trade-window week `gm_week_runs` holds a receipt for with status `WRITTEN`
    (`2027_03_07_gm_week_runs.sql`, written by `pipeline.weekly_capture.step_gm` after its own commit). That
    receipt is the only artifact that says the GM pass finished: the week's fantasy projections are written
    *before* it, by `step_engines`. `gm_week_failed` is every week the pass recorded as `FAILED`, so the reason
    names the week instead of calling it evidence-less. `gm_week_receipts` is True when the season has any
    receipt row in the window at all: a season with none predates the table (or ran before it was applied) and
    keeps the legacy `fantasy_projections` fallback below, which the A4 note then names for what it is.

    `receipt_weeks` is that legacy fallback: every trade-window week the weekly engine pass left `fantasy_projections`
    for (roughly 790 rows a week), so a proposal-free week of an old season still counts — 2026's week 2 has
    projections and no proposal.

    Only Weeks SEED_WEEK+1..TRADE_DEADLINE_WEEK are read here, plus week 1 when the season's week-1
    REGULAR_WEEK run is WRITTEN (audit-c1 M-4464 F1b: week 1 trades are counted, so week 1 needs evidence when
    the walk planned it): the seed week is otherwise the week the walk cannot plan, and the in-season trade
    window closes at the deadline (`trade_window_shortfall`).
    """
    seasons = sorted(set(seasons))

    def blank():
        return {"proposal_weeks": [], "gm_week_weeks": [], "gm_week_failed": [], "gm_week_receipts": False,
                "receipt_weeks": []}

    out = {s: blank() for s in seasons}
    if not seasons:
        return out
    lo, hi = SEED_WEEK, TRADE_DEADLINE_WEEK
    for s, w in _fetch(cur, "SELECT DISTINCT season, week FROM gm_trade_proposals "
                            "WHERE season = ANY(%s) AND week BETWEEN %s AND %s", (seasons, lo, hi)):
        if w is not None:
            out.setdefault(int(s), blank())["proposal_weeks"].append(int(w))
    if table_exists(cur, "gm_week_runs"):
        for s, w, status in _fetch(cur, "SELECT season, week, status FROM gm_week_runs "
                                         "WHERE season = ANY(%s) AND week BETWEEN %s AND %s",
                                   (seasons, lo, hi)):
            if w is None:
                continue
            entry = out.setdefault(int(s), blank())
            entry["gm_week_receipts"] = True
            if status == "WRITTEN":
                entry["gm_week_weeks"].append(int(w))
            elif status == "FAILED":
                entry["gm_week_failed"].append(int(w))
    if table_exists(cur, "fantasy_projections"):
        for s, w in _fetch(cur, "SELECT DISTINCT season, week FROM fantasy_projections "
                                "WHERE season = ANY(%s) AND week BETWEEN %s AND %s", (seasons, lo, hi)):
            if w is not None:
                out.setdefault(int(s), blank())["receipt_weeks"].append(int(w))
    for entry in out.values():
        for key in ("proposal_weeks", "gm_week_weeks", "gm_week_failed", "receipt_weeks"):
            entry[key] = sorted(entry[key])
    return out


def _trade_window_required(entry):
    """The trade-window weeks `entry` must have evidence for: 2..deadline, plus week 1 when it was planned.

    Week 1 is required only when that season's week-1 REGULAR_WEEK run is WRITTEN (audit-c1 M-4464 F1b: the
    week-1 trades are counted, so a planned week 1 needs evidence); the seed week the walk cannot plan is
    otherwise not required.
    """
    required = list(range(SEED_WEEK + 1, TRADE_DEADLINE_WEEK + 1))
    if 1 in (entry.get("regular_weeks") or []):
        required = [1] + required
    return required


def trade_window_missing_weeks(entry):
    """The trade-window weeks `entry` has no evidence for, as a sorted list (`trade_window_shortfall`'s weeks).

    A week is covered by a proposal row (whatever its status), a `gm_week_runs` WRITTEN receipt, or — only in a
    season with no receipt rows at all, the legacy shape — a `fantasy_projections` receipt.
    """
    required = _trade_window_required(entry)
    covered = {int(w) for w in (entry.get("proposal_weeks") or [])}
    covered |= {int(w) for w in (entry.get("gm_week_weeks") or [])}
    if not entry.get("gm_week_receipts"):
        covered |= {int(w) for w in (entry.get("receipt_weeks") or [])}
    return [w for w in required if w not in covered]


def trade_window_shortfall(entry):
    """None when every in-season trade-window week left engine evidence, else a reason naming the weeks.

    `entry` carries the per-week fields from `read_trade_window_evidence` (`trade_window_missing_weeks` has the
    coverage rule). A missing week is a week the weekly engine pass did not finish, so the season's trade count
    is not a season's worth of decisions and the season cannot be scored by A4 (M-4451): the gate drops it and
    names the week, exactly as it drops a season whose league office never ran. A missing week the GM pass itself
    recorded as `FAILED` says so, with the receipt's status, rather than "no evidence". A synthetic entry with
    neither `proposal_weeks` nor `receipt_weeks` is fail-closed too — an older extract cannot prove the weeks ran.
    """
    if "proposal_weeks" not in entry and "receipt_weeks" not in entry:
        return "the extract carries no per-week trade-window evidence"
    missing = trade_window_missing_weeks(entry)
    if not missing:
        return None
    failed = {int(w) for w in (entry.get("gm_week_failed") or [])}
    failed_named = [w for w in missing if w in failed]
    uncovered = [w for w in missing if w not in failed]
    parts = []
    if failed_named:
        parts.append("the weekly GM pass failed in week" + ("s " if len(failed_named) > 1 else " ")
                     + ", ".join(str(w) for w in failed_named)
                     + " (gm_week_runs status FAILED)")
    if uncovered:
        parts.append("no proposals or weekly-engine receipt for week" + ("s " if len(uncovered) > 1 else " ")
                     + ", ".join(str(w) for w in uncovered))
    return "; ".join(parts)


def trade_window_note(entry):
    """The A4 note for a scored season whose evidence has a caveat, or "".

    A legacy season (no `gm_week_runs` rows at all) counts on `fantasy_projections`, which are written before the
    GM pass and so prove only that the engines ran: the weeks that rest on them alone are named, so a reader can
    tell 2026's week 2 from a week a receipt covers (M-4464 F1).
    """
    if entry.get("gm_week_receipts"):
        return ""
    proposals = {int(w) for w in (entry.get("proposal_weeks") or [])}
    failed = {int(w) for w in (entry.get("gm_week_failed") or [])}
    projections = {int(w) for w in (entry.get("receipt_weeks") or [])}
    projections_only = [w for w in _trade_window_required(entry)
                        if w not in proposals and w not in failed and w in projections]
    if not projections_only:
        return ""
    return ("no GM receipt for week" + ("s " if len(projections_only) > 1 else " ")
            + ", ".join(str(w) for w in projections_only)
            + " (the season predates gm_week_runs); those weeks count on fantasy projections alone")


def _signed_by_jr(entry):
    """True when `entry` is a record JR signed: `accepted_by` exactly `JR` and an `M-<digits>` board decision.

    The same test guards both the file reader and the scorer (M-4495 N1, M-4528 N4): a record that cannot prove
    JR's authority is not an exception, however it reached the list.
    """
    return (isinstance(entry, dict) and entry.get("accepted_by") == "JR"
            and isinstance(entry.get("decision"), str) and re.fullmatch(r"M-\d+", entry["decision"]))


def read_acceptance_exceptions(path=None):
    """JR's recorded gate exceptions, from `data/tuning/acceptance_exceptions.json` (M-4449).

    Each entry is a gate exception JR accepted on the record: `gate` (the gate code, e.g. `A4.in_season`),
    `database` (the tuning database it was accepted on), `seasons` (the exact window), `missing` ({"<season>":
    [weeks]} the shortfall the acceptance covers), `decision` (the board message that records it), `accepted_by`,
    `accepted_on` and `note`.

    The record only ever comes from the tracked file: `run()` reads this path itself, and there is no CLI flag
    or public parameter that supplies another one (M-4495 N1), because an argument must never be able to assert
    JR's authority. A record also needs `accepted_by` exactly `JR` and a board decision id (`M-<digits>`); an
    entry missing either is not an exception at all. `path` is a module-level test seam, not a caller option.

    A missing or malformed file is no exceptions at all: an acceptance that cannot be read never becomes a pass
    (fail-closed), and an entry is only consulted for its own gate, database and season window
    (`accepted_exception`).
    """
    path = path or EXCEPTIONS_DEFAULT
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    entries = data.get("exceptions") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    return [e for e in entries
            if isinstance(e, dict) and e.get("gate") and e.get("seasons")
            and _signed_by_jr(e)]


def accepted_exception(exceptions, gate, database, seasons, missing_by_season):
    """The recorded entry that accepts exactly this shortfall, or None.

    Exact match only (JR, M-4449): the same gate, the same database (`None` never matches, because a database the
    report cannot name is not proven to be the one the acceptance was made on), the same season window, and each
    season's missing weeks equal to the recorded ones — a season the record does not list must have no shortfall,
    and an extra missing week in a listed season is outside the acceptance. An exception therefore never
    generalizes to another database, season or week. A record also has to prove JR's authority (`accepted_by`
    exactly `JR`, an `M-<digits>` decision) here as well as in the reader, so a caller that builds the list
    itself (`compare_decisions(acceptance=)`) cannot score a forged one (M-4528 N4).
    """
    if not exceptions or not database:
        return None
    want_seasons = sorted(int(s) for s in seasons)
    want_missing = {int(s): sorted(int(w) for w in weeks) for s, weeks in (missing_by_season or {}).items()}
    for entry in exceptions:
        if not _signed_by_jr(entry):
            continue
        if entry.get("gate") != gate or entry.get("database") != database:
            continue
        if sorted(int(s) for s in entry.get("seasons") or []) != want_seasons:
            continue
        recorded = {int(s): sorted(int(w) for w in weeks)
                    for s, weeks in (entry.get("missing") or {}).items()}
        if recorded != want_missing:
            continue
        return entry
    return None


def read_offseason_evidence(cur, seasons):
    """{season: {"offseason_stage", "offseason_stage_flags"}} — the evidence the offseason trade engine ran.

    The season walk runs the GM engine's five offseason stages at week 24 (post-Super Bowl, re-signing, free
    agency, draft, preseason). `gm_offseason_state.stage` is the engine's own receipt for the last stage it
    ran, and every proposal it raises carries a `stage:<n>` flag, so the stage numbers present in
    `gm_trade_proposals` are the per-stage evidence when the state table is missing. Both are read because
    A4.offseason gates a count: a season with no offseason trade could be a quiet engine or an engine that
    never ran, and only a receipt tells them apart (M-4455).
    """
    seasons = sorted(set(seasons))
    out = {s: {"offseason_stage": None, "offseason_stage_flags": []} for s in seasons}
    if not seasons:
        return out
    if table_exists(cur, "gm_offseason_state"):
        for s, stage in _fetch(cur, "SELECT season, stage FROM gm_offseason_state WHERE season = ANY(%s)",
                               (seasons,)):
            out.setdefault(int(s), {"offseason_stage": None, "offseason_stage_flags": []})["offseason_stage"] = (
                int(stage) if stage is not None else None)
    for s, flag in _fetch(cur, "SELECT DISTINCT season, flag FROM gm_trade_proposals, unnest(flags) AS flag "
                               "WHERE season = ANY(%s) AND week = %s AND flag LIKE 'stage:%%'",
                          (seasons, OFFSEASON_WEEK)):
        try:
            n = int(str(flag).split(":", 1)[1])
        except (IndexError, ValueError):
            continue
        out.setdefault(int(s), {"offseason_stage": None, "offseason_stage_flags": []})[
            "offseason_stage_flags"].append(n)
    for entry in out.values():
        entry["offseason_stage_flags"] = sorted(set(entry["offseason_stage_flags"]))
    return out


def offseason_shortfall(entry):
    """None when a season's offseason trade engine ran all five stages, else a reason it cannot be scored.

    `entry` carries `offseason_stage` and `offseason_stage_flags` from `read_offseason_evidence`. A stage
    receipt at or past the last stage proves the ordered stages 1-5 all ran; otherwise the stage flags must
    cover all five. Without either the season is named and left out of A4.offseason, so a season whose engine
    stopped early is never scored low as if it had simply made few trades (M-4455). Fail-closed when the
    extract carries neither field.
    """
    if "offseason_stage" not in entry and "offseason_stage_flags" not in entry:
        return "the extract carries no offseason stage evidence"
    stage = entry.get("offseason_stage")
    if stage is not None and int(stage) >= OFFSEASON_STAGES:
        return None
    flags = {int(n) for n in (entry.get("offseason_stage_flags") or [])}
    if flags >= set(range(1, OFFSEASON_STAGES + 1)):
        return None
    if stage is not None and int(stage) > 0:
        return f"the offseason engine stopped at stage {int(stage)} of {OFFSEASON_STAGES}"
    return f"the offseason engine left no stage receipt (stages seen: {sorted(flags) or 'none'})"


def read_hiring_cycle(cur, seasons):
    """{season: {"hot_seat_rows", "hc_hires", "midseason_fires"}} — the evidence that a season's hiring cycle ran.

    `coach_hot_seat` holds a row per team once Black Monday has decided (fired true or false), so any rows
    for a season prove the cycle ran; `staff_moves` HC HIRED rows are the hires it produced; `midseason_fires`
    lists the teams a `phase = 'MIDSEASON'` row fired while the season was under way (JR's rule, 2026-11-17). A
    season with no hot-seat rows (--no-offseason, or a walk that stopped before the offseason) cannot be scored.
    """
    seasons = sorted(set(seasons))
    out = {s: {"hot_seat_rows": 0, "hc_hires": 0, "midseason_fires": []} for s in seasons}
    if not seasons:
        return out
    if table_exists(cur, "coach_hot_seat"):
        for s, n in _fetch(cur, "SELECT season, count(*) FROM coach_hot_seat "
                                "WHERE season = ANY(%s) GROUP BY 1", (seasons,)):
            out.setdefault(s, {"hot_seat_rows": 0, "hc_hires": 0, "midseason_fires": []})["hot_seat_rows"] = int(n)
        for s, t in _fetch(cur, "SELECT season, team_id FROM coach_hot_seat "
                                "WHERE season = ANY(%s) AND phase = 'MIDSEASON' AND fired", (seasons,)):
            out.setdefault(s, {"hot_seat_rows": 0, "hc_hires": 0, "midseason_fires": []})["midseason_fires"].append(t)
    if table_exists(cur, "staff_moves"):
        for s, n in _fetch(cur, "SELECT season, count(*) FROM staff_moves "
                                "WHERE role = 'HC' AND action = 'HIRED' AND season = ANY(%s) GROUP BY 1",
                           (seasons,)):
            out.setdefault(s, {"hot_seat_rows": 0, "hc_hires": 0, "midseason_fires": []})["hc_hires"] = int(n)
    return out


def read_trade_rows(cur, seasons):
    """[(season, week, status, trade_window)] for the seasons given."""
    if not seasons:
        return []
    return _fetch(cur, "SELECT season, week, status, trade_window FROM gm_trade_proposals "
                       "WHERE season = ANY(%s)", (sorted(seasons),))


def read_last_weeks(cur, seasons):
    """{season: last game week} so a playoff-week trade still counts as in-season."""
    if not seasons:
        return {}
    return {s: int(w or REGULAR_WEEKS) for s, w in
            _fetch(cur, "SELECT season, max(week) FROM games WHERE season = ANY(%s) GROUP BY 1",
                   (sorted(seasons),))}


def read_games_played(cur, seasons):
    """[(player_id, season, team_id, games, overall_rating, role, draft_round)] for the seasons given.

    Team is each player's **last in-season week** (`week BETWEEN 1 AND 23`) from `depth_charts` and
    completed `player_stats` games (`JR > MU_COACH > player_stats > MADDEN` on same-week ties), falling
    back to `player_seasons.team_id` only when neither has an in-season record (M-3321, JR 2026-12-01).
    Offseason loads overwrite `player_seasons.team_id` with post-FA teams or NULL, while weeks 24-32 are
    offseason/preseason and excluded here. Games come from `season_stat_general` first, else distinct games
    in `player_stats`. The last three columns are what the A5 tiers rank on (M-3319): OVR, role, and
    Madden draft round.
    """
    if not seasons:
        return []
    return _fetch(cur, """
        WITH target_seasons AS (
            SELECT unnest(%s::int[]) AS season
        ),
        in_season_teams AS (
            SELECT DISTINCT ON (player_id, season) player_id, season, team_id
              FROM (
                  SELECT dc.player_id, dc.season, dc.team_id, dc.week,
                         CASE dc.source WHEN 'JR' THEN 0 WHEN 'MU_COACH' THEN 1 ELSE 3 END AS prio,
                         0 AS seq
                    FROM depth_charts dc
                    JOIN target_seasons ts ON ts.season = dc.season
                   WHERE dc.week BETWEEN 1 AND 23
                     AND dc.player_id IS NOT NULL
                     AND dc.team_id IS NOT NULL
                  UNION ALL
                  SELECT pst.player_id, gm.season, pst.team_id, gm.week,
                         2 AS prio,
                         pst.id AS seq
                    FROM player_stats pst
                    JOIN games gm ON gm.id = pst.game_id
                    JOIN target_seasons ts ON ts.season = gm.season
                   WHERE gm.week BETWEEN 1 AND 23
                     AND gm.status = 'COMPLETED'
                     AND pst.player_id IS NOT NULL
                     AND pst.team_id IS NOT NULL
              ) t
             ORDER BY player_id, season, week DESC, prio ASC, seq DESC
        )
        SELECT ps.player_id, ps.season, COALESCE(ist.team_id, ps.team_id) AS team_id,
               COALESCE(g.games_played, pg.games, 0) AS games,
               ps.overall_rating, ps.role, pl.draft_round
          FROM player_seasons ps
          JOIN target_seasons ts ON ts.season = ps.season
          LEFT JOIN in_season_teams ist
                 ON ist.player_id = ps.player_id AND ist.season = ps.season
          LEFT JOIN players pl ON pl.id = ps.player_id
          LEFT JOIN season_stat_general g
                 ON g.player_id = ps.player_id AND g.season = ps.season
          LEFT JOIN (SELECT pst.player_id, gm.season, count(DISTINCT pst.game_id) AS games
                       FROM player_stats pst JOIN games gm ON gm.id = pst.game_id
                      GROUP BY 1, 2) pg
                 ON pg.player_id = ps.player_id AND pg.season = ps.season""", (list(seasons),))


def _movement_row(row):
    """(player_id, season, team_id, games[, overall_rating, role, draft_round]) -> the 7 fields, padded.

    Tolerating 4-tuples keeps the older reader's rows (and any test that predates the tiers) usable: a row
    with no rating or draft round is reported as unrated rather than guessed at.
    """
    pid, season, team, games = row[:4]
    rating = row[4] if len(row) > 4 else None
    role = row[5] if len(row) > 5 else None
    draft_round = row[6] if len(row) > 6 else None
    try:
        draft_round = int(draft_round) if draft_round is not None else None
    except (TypeError, ValueError):
        draft_round = None
    return pid, season, team, games, rating, role, draft_round


def movement_tier_shape(rows):
    """The stratified shape of one season pair's movers: the quality thirds and the native role axis.

    rows: (player_id, season, team_id, games, overall_rating|None, role|None, draft_round|None). Eligibility
    is `movement_counts`' rule exactly — a team and >= 8 games in both seasons — so this table's `eligible`
    and `moved` are the ones the aggregate A5 row reports, and the tiers only split that same cohort.

    Quality is the mean of the two seasons' `player_seasons.overall_rating` (his standing across the move),
    ranked in equal-mass thirds among the **drafted** eligible players (`players.draft_round` 1-7), because
    the real side's tier can only rank players who have a draft row. A player with no rating, or no draft
    round, is reported in an `unrated` class, never forced into the bottom tier. `role` is Mu's own second
    axis: an observed class, unequal by nature, reported beside the tiers.

    Returns {"from_season", "to_season", "eligible", "moved", "rate", "quality", "roles", "ranked",
    "tiers", "unrated"} or None when the rows don't hold exactly two seasons.
    """
    seasons = sorted({r[1] for r in rows})
    if len(seasons) != 2:
        return None
    lo, hi = seasons
    by = {}
    for row in rows:
        pid, season, team, games, rating, role, draft_round = _movement_row(row)
        by.setdefault(pid, {})[season] = (team, games or 0, rating, role, draft_round)
    eligible, quality, roles = {}, {}, {}
    for pid, seen in by.items():
        before, after = seen.get(lo), seen.get(hi)
        if not before or not after:
            continue
        (team_a, games_a, rating_a, role_a, round_a) = before
        (team_b, games_b, rating_b, role_b, round_b) = after
        if not (games_a >= 8 and games_b >= 8 and team_a and team_b):
            continue
        eligible[pid] = team_a != team_b
        role = role_a or role_b
        roles[pid] = role if role else "unrecorded"
        drafted = any(r is not None and 1 <= r <= 7 for r in (round_a, round_b))
        ratings = [float(r) for r in (rating_a, rating_b) if r is not None]
        quality[pid] = (sum(ratings) / len(ratings)) if (drafted and ratings) else None
    table = D.movement_tier_table(eligible, quality)
    moved = sum(1 for value in eligible.values() if value)
    table.update({"from_season": lo, "to_season": hi, "pair": D.pair_key(lo, hi),
                  "eligible": len(eligible), "moved": moved,
                  "rate": round(moved / len(eligible), 4) if eligible else None,
                  "quality": "mean of the pair's two player_seasons.overall_rating",
                  "roles": D.movement_strata(eligible, roles)})
    return table


_MISSING = object()


def fa_acceptance_counts(offers, prior_teams, season, *, obs_present=None):
    """FA-1a cross-team acceptance in `season` from decided `contract_offers` (`status <> 'OPEN'`).

    offers: [(id, season, stage, wave, kind, player_id, team_id, status, from_user[, week])].
    prior_teams: {player_id: team_id|None} from relationship_roster_observations at tick < 26.
    Only decided FREE_AGENT offers in FREE_AGENCY / COMBINE are counted; OPEN rows are counted
    separately as `open_backlog` and never enter any denominator.
    """
    prior = prior_teams or {}
    obs_count = len(prior)
    has_obs = bool(obs_count) if obs_present is None else bool(obs_present)
    by_status = {}
    decided = accepted = open_backlog = 0
    cross_team = same_team = had_no_team = no_obs = 0
    for row in offers:
        _oid, s, stage, _wave, kind, pid, tid, status, _from_user = row[:9]
        if s != season or stage not in FA_STAGES or kind != "FREE_AGENT":
            continue
        if status == "OPEN":
            open_backlog += 1
            continue
        decided += 1
        by_status[status] = by_status.get(status, 0) + 1
        if status != "ACCEPTED":
            continue
        accepted += 1
        if not has_obs:
            no_obs += 1
            continue
        prev = prior.get(pid, _MISSING)
        if prev is _MISSING:
            no_obs += 1
        elif prev is None:
            had_no_team += 1
        elif prev == tid:
            same_team += 1
        else:
            cross_team += 1
    with_prior = cross_team + same_team
    return {
        "season": season,
        "decided": decided,
        "accepted": accepted,
        "cross_team": cross_team,
        "same_team": same_team,
        "had_no_team": had_no_team,
        "no_obs": no_obs,
        "open_backlog": open_backlog,
        "obs_count": obs_count,
        "by_status": by_status,
        "cross_team_share": (round(cross_team / accepted, 4) if accepted and has_obs else None),
        "prior_team_cross_share": (round(cross_team / with_prior, 4) if with_prior and has_obs else None),
    }


def fa_tier_shape(cohort_rows, offers, prior_teams, season):
    """FA-1b signings by quality tier for `season`, matching A5's `movement_tier_table` shape.

    cohort_rows: [(player_id, season, overall_rating|None, role|None, draft_round|None)].
    Returns None when `prior_teams` is empty (cannot resolve prior teams) or no cohort rows exist.
    A player counts as a mover when he has a decided (`status <> 'OPEN'`) ACCEPTED FREE_AGENT offer in
    FREE_AGENCY / COMBINE whose team differs from his tick < 26 team (including signing out of free agency).
    """
    prior = prior_teams or {}
    if not prior:
        return None
    moved_pids = set()
    for row in offers:
        _oid, s, stage, _wave, kind, pid, tid, status, _from_user = row[:9]
        if s != season or stage not in FA_STAGES or kind != "FREE_AGENT":
            continue
        if status == "OPEN" or status != "ACCEPTED" or pid is None:
            continue
        if pid not in prior or prior[pid] != tid:
            moved_pids.add(pid)
    eligible, quality, roles = {}, {}, {}
    for pid, s, ovr, role, draft_round in cohort_rows:
        if s != season or pid is None:
            continue
        eligible[pid] = pid in moved_pids
        roles[pid] = role if role else "unrecorded"
        try:
            dr = int(draft_round) if draft_round is not None else None
        except (TypeError, ValueError):
            dr = None
        drafted = dr is not None and 1 <= dr <= 7
        quality[pid] = float(ovr) if (drafted and ovr is not None) else None
    if not eligible:
        return None
    table = D.movement_tier_table(eligible, quality)
    moved = sum(1 for v in eligible.values() if v)
    table.update({
        "season": season,
        "pair": str(season),
        "eligible": len(eligible),
        "moved": moved,
        "rate": round(moved / len(eligible), 4) if eligible else None,
        "quality": "player_seasons.overall_rating (drafted subset of all tick < 26 observed players + FA offerees)",
        "roles": D.movement_strata(eligible, roles),
    })
    return table


def fa_in_season_counts(observations, season, completed_games, *, offers=None):
    """FA-1c in-season active-roster signings per team-game for `season` from `relationship_roster_observations`
    ticks 1–23.

    Counts players whose `team_id` transitions from NULL (or absent after the season's first observed tick)
    to an active-roster team (`is_active_roster` is True or unknown `None`; PracticeSquad rows with
    `is_active_roster=False` are excluded per JR 2026-12-02 M-3396), cross-team PracticeSquad-to-active-Roster
    poaches (`prev_active is False`, `tid != prev_tid`, `is_active is True` per JR M-3411), and within-tick
    active-roster waiver claims (`obs[5]` is True with `tid != prev_tid`, trades excluded per JR M-3429),
    between consecutive ticks in `[1, 23]`. Same-team PracticeSquad promotions remain excluded.
    Optional `offers` rows record diagnostic offer counts without entering the numerator.
    """
    by_tick_player = {}
    ticks_seen = set()
    for obs in observations or ():
        s, tick, pid, tid = obs[:4]
        is_active = obs[4] if len(obs) > 4 else None
        is_claim = bool(obs[5]) if len(obs) > 5 else False
        if s != season or tick is None or pid is None:
            continue
        t = int(tick)
        if not (FA_IN_SEASON_MIN_TICK <= t <= FA_IN_SEASON_MAX_TICK):
            continue
        ticks_seen.add(t)
        by_tick_player[(int(pid), t)] = (None if tid is None else int(tid), is_active, is_claim)

    ticks = sorted(ticks_seen)
    ticks_observed = len(ticks)
    max_gap = max((b - a for a, b in zip(ticks, ticks[1:])), default=0)
    null_to_team = absent_to_team = ps_poaches = waiver_claims = ps_excluded = 0
    if ticks_observed >= 2:
        min_tick = ticks[0]
        by_player = {}
        for (pid, t), state in sorted(by_tick_player.items()):
            by_player.setdefault(pid, []).append((t, state))
        for series in by_player.values():
            first_tick, (prev_tid, prev_active, _prev_claim) = series[0]
            if first_tick > min_tick and prev_tid is not None:
                if prev_active is False:
                    ps_excluded += 1
                else:
                    absent_to_team += 1
            for _t, (tid, is_active, is_claim) in series[1:]:
                if prev_tid is None and tid is not None:
                    if is_active is False:
                        ps_excluded += 1
                    else:
                        null_to_team += 1
                elif prev_tid is not None and tid is not None and tid != prev_tid:
                    if prev_active is False and is_active is True:
                        ps_poaches += 1
                    elif prev_active is not False and is_active is not False and is_claim:
                        waiver_claims += 1
                prev_tid, prev_active = tid, is_active

    signings = null_to_team + absent_to_team + ps_poaches + waiver_claims
    offers_decided = offers_accepted = offers_open_backlog = 0
    seen_offer_signings = set()
    for row in offers or ():
        oid, s, stage, _wave, _kind, pid, _tid, status, _from_user = row[:9]
        week = row[9] if len(row) > 9 else None
        if s != season or stage not in ("REGULAR_WEEK", "PLAYOFF_WEEK"):
            continue
        if status == "OPEN":
            offers_open_backlog += 1
            continue
        offers_decided += 1
        if status == "ACCEPTED":
            key = (week, pid) if pid is not None else (week, "oid", oid)
            if key not in seen_offer_signings:
                seen_offer_signings.add(key)
                offers_accepted += 1

    games = int(completed_games or 0)
    team_games = 2 * games
    has_observations = ticks_observed >= 2
    return {
        "season": season,
        "signings": signings,
        "null_to_team": null_to_team,
        "absent_to_team": absent_to_team,
        "ps_poaches": ps_poaches,
        "waiver_claims": waiver_claims,
        "ps_excluded": ps_excluded,
        "ticks_observed": ticks_observed,
        "min_tick": ticks[0] if ticks else None,
        "max_tick": ticks[-1] if ticks else None,
        "max_gap": max_gap,
        "has_observations": has_observations,
        "offers_decided": offers_decided,
        "offers_accepted": offers_accepted,
        "offers_open_backlog": offers_open_backlog,
        "completed_games": games,
        "team_games": team_games,
        "per_team_game": round(signings / team_games, 4) if (team_games > 0 and has_observations) else None,
    }


def read_started_seasons(cur, season):
    """{player_id: set(seasons)} for seasons the player started at his own position (8+ games, chart in force).

    The chart in force is resolved per slot (JR's rulings, 2026-11-10/11). For each completed regular-season
    team-week and each slot, the candidate charts, oldest first, are the previous season's weeks 24-30
    (OFFSEASON_START through UDFA, stored under the old calendar year), then this season's weeks 31-32
    (cutdown and preseason, stored under the new year), then this season's weeks 1-23. The newest candidate
    week in which the slot has a depth-1, non-NULL player in any of JR / MU_COACH / MADDEN is the one in
    force, and at that week the slot resolves JR > MU_COACH > MADDEN; a newer MADDEN-only week therefore beats
    an older JR week. Candidate weeks after the team-week are ignored. The fallback carries across weeks: a
    slot left empty in the newest chart week keeps the starter from the newest earlier chart week that filled
    it (weeks 19-23 never reach a regular-season week, because a regular season ends by week 18).
    Offseason charts count for the next season only: (Y-1, 24-30) is part of Y's pre-week-1 history, ordered
    before (Y, 31-32) and week 1, and never credits a week in Y-1; there is no carry across more than one
    season boundary. Charts stored under the season with week 31 or 32 — that year's cutdown and preseason,
    which record_written files under the calendar year — sort before regular-season week 1. Every season
    through the report season is read in one call, because A6 counts started seasons across a career, not
    only in the report season. Only depth 1 is read. A week counts only when his team played a
    regular-season game that week: a start is a game (nflverse seasons_started), so a bye week's chart is not
    one. The player's own slot comes from his position that season (player_seasons), mapped with OWN_SLOT;
    depth 1 in a situational or returner slot is a week on that unit, not a start at his position. MADDEN is
    the chart read back from the save, the fallback when Mu has not set the slot.
    """
    rows = _fetch(cur, """
        WITH grid AS (
            SELECT DISTINCT g.season, g.week, t.team_id
              FROM games g
              CROSS JOIN LATERAL (VALUES (g.home_team_id), (g.away_team_id)) t(team_id)
             WHERE g.status = 'COMPLETED' AND g.game_type = 'REGULAR_SEASON' AND g.season <= %s
        ), chart_slots AS (
            SELECT team_id,
                   CASE WHEN week BETWEEN 24 AND 30 THEN season + 1 ELSE season END AS target_season,
                   CASE WHEN week BETWEEN 24 AND 30 THEN week - 200
                        WHEN week IN (31, 32) THEN week - 100
                        ELSE week END AS ord,
                   source, position_slot, player_id
              FROM depth_charts
             WHERE depth = 1 AND player_id IS NOT NULL
               AND source IN ('JR', 'MU_COACH', 'MADDEN')
               AND season <= %s AND week BETWEEN 1 AND 32
        ), slot1 AS (
            SELECT DISTINCT ON (gr.team_id, gr.season, gr.week, cs.position_slot)
                   gr.team_id, gr.season, gr.week, cs.position_slot, cs.player_id, cs.source
              FROM grid gr
              JOIN chart_slots cs
                ON cs.team_id = gr.team_id
               AND cs.target_season = gr.season
               AND cs.ord <= gr.week
             ORDER BY gr.team_id, gr.season, gr.week, cs.position_slot,
                      cs.ord DESC,
                      CASE cs.source WHEN 'JR' THEN 0 WHEN 'MU_COACH' THEN 1 ELSE 2 END
        )
        SELECT s.player_id, s.season, s.week, s.position_slot,
               CASE UPPER(ps.position) WHEN 'LEDG' THEN 'LE' WHEN 'REDG' THEN 'RE'
                    WHEN 'MIKE' THEN 'MLB' WHEN 'WILL' THEN 'ROLB' WHEN 'SAM' THEN 'LOLB'
                    WHEN 'RB' THEN 'HB' ELSE UPPER(ps.position) END AS own_slot,
               s.source
          FROM slot1 s
          JOIN player_seasons ps ON ps.player_id = s.player_id AND ps.season = s.season""",
                 (season, season))
    return started_seasons(rows)


def read_draft_rows(cur, season):
    """[(player_id, draft_season, round, position, games)] for linked actual picks with a round 1-7."""
    if not table_exists(cur, "draft_prospects"):
        return []
    rows = _fetch(cur, """
        SELECT dp.player_id, dp.draft_season, dp.actual_round, dp.position,
               COALESCE(g.games_played, pg.games, 0) AS games
          FROM draft_prospects dp
          LEFT JOIN season_stat_general g
                 ON g.player_id = dp.player_id AND g.season = dp.draft_season
          LEFT JOIN (SELECT pst.player_id, gm.season, count(DISTINCT pst.game_id) AS games
                       FROM player_stats pst JOIN games gm ON gm.id = pst.game_id
                      GROUP BY 1, 2) pg
                 ON pg.player_id = dp.player_id AND pg.season = dp.draft_season
         WHERE dp.player_id IS NOT NULL AND dp.actual_pick IS NOT NULL
           AND dp.draft_season <= %s""", (season,))
    return [r for r in rows if str(r[2] or "").strip() in {str(i) for i in range(1, 8)}]


def read_player_inflow(cur, seasons):
    """{season: inflow dict} from a Mu database (P3-06a, read-only).

    A newcomer enters in his first signed-or-played season (the A1 predicate). Drafted comes from
    `players.draft_round` 1-7 when the save has it (reader v9), else from a `draft_prospects` actual pick
    linked to the player; an older database has neither, and the class's own pick count bounds the split
    instead, and only while the class had at least that many rookies (`player_inflow`, `split_source` says
    which). `picks` is `draft_picks`' slot count for the season, or — when the season has any row with
    `used` true — only the picks actually made, so a seeded schedule is never mistaken for picks taken.
    Roster slots are that season's signed-or-played player_seasons rows, and `bound` = slots / newcomers is
    the arithmetic that bounds A1, never a gate.
    """
    seasons = sorted(set(seasons))
    if not seasons:
        return {"seasons": {}}
    has_round = column_exists(cur, "players", "draft_round")
    round_sql = "pl.draft_round" if has_round else "NULL"
    join = "LEFT JOIN players pl ON pl.id = s.player_id" if has_round else ""
    signed = """
            SELECT ps.player_id, ps.season, ps.years_of_experience
              FROM player_seasons ps
              LEFT JOIN season_stat_general g
                     ON g.player_id = ps.player_id AND g.season = ps.season
              LEFT JOIN (SELECT pst.player_id, gm.season, count(DISTINCT pst.game_id) AS games
                           FROM player_stats pst JOIN games gm ON gm.id = pst.game_id
                          GROUP BY 1, 2) pg
                     ON pg.player_id = ps.player_id AND pg.season = ps.season
             WHERE ps.player_id IS NOT NULL
               AND (ps.team_id IS NOT NULL OR COALESCE(g.games_played, pg.games, 0) > 0)"""
    rows = _fetch(cur, f"""
        WITH inflow_signed AS ({signed}
        ), firsts AS (
            SELECT player_id, min(season) AS first_season FROM inflow_signed GROUP BY 1
        )
        SELECT s.player_id, f.first_season, s.years_of_experience, {round_sql}
          FROM firsts f
          JOIN inflow_signed s ON s.player_id = f.player_id AND s.season = f.first_season
          {join}
         WHERE f.first_season = ANY(%s)""", (seasons,))
    slots = dict(_fetch(cur, f"""
        WITH inflow_signed AS ({signed}
        )
        SELECT season, count(*) FROM inflow_signed WHERE season = ANY(%s) GROUP BY 1""", (seasons,)))
    classes, picks, linked = {}, {}, {}
    if table_exists(cur, "draft_prospects"):
        classes = dict(_fetch(cur, "SELECT draft_season, count(*) FROM draft_prospects "
                                    "WHERE draft_season = ANY(%s) GROUP BY 1", (seasons,)))
        if column_exists(cur, "draft_prospects", "actual_pick"):
            linked = dict(_fetch(cur, "SELECT player_id, draft_season FROM draft_prospects "
                                      "WHERE player_id IS NOT NULL AND actual_pick IS NOT NULL "
                                      "AND draft_season = ANY(%s)", (seasons,)))
    if table_exists(cur, "draft_picks"):
        slots_by_season = dict(_fetch(cur, "SELECT draft_season, count(*) FROM draft_picks "
                                           "WHERE draft_season = ANY(%s) GROUP BY 1", (seasons,)))
        if column_exists(cur, "draft_picks", "used"):
            # `used` marks a pick actually made; a SEED/COMP row is a scheduled slot. Only a season that
            # has made picks counts them rather than the schedule, else the slot count stands in and the
            # bounded split carries its premise (player_inflow).
            made = dict(_fetch(cur, "SELECT draft_season, count(*) FROM draft_picks "
                                     "WHERE used AND draft_season = ANY(%s) GROUP BY 1", (seasons,)))
            picks = {season: made.get(season) or n for season, n in slots_by_season.items()}
        else:
            picks = slots_by_season
    out = player_inflow(rows, slots=slots, classes=classes, picks=picks, linked=linked)
    earliest = _fetch(cur, "SELECT min(season) FROM player_seasons")[0][0]
    for season, inf in out.items():
        inf["seed"] = season == earliest          # the league's initial load is not an inflow season
    return {"seasons": out}


# A career ends at a retirement, or after UNSIGNED_SEASONS_END_CAREER consecutive seasons with no signed-or-
# played player_seasons row and no later signing — a later signing reopens it (TUNING_ACCEPTANCE_THRESHOLDS.md
# §7 decision 11). A season is signed-or-played when its row has a team_id (Signed/PracticeSquad) or the player
# has games that season (season_stat_general, else player_stats): the offseason ingests keep the same season
# number, so a FreeAgent capture nulls a played season's team (pipeline/load_save.py; JR 2026-11-11). `ended`
# holds exactly one row per player: the endpoint is the retirement season when there is one (preferred over the
# unsigned inference) and the last signed-or-played season otherwise, while `last_season` is always the latest
# signed-or-played season at or before that endpoint, the common position/age snapshot both readers share — a
# retiree with no signed-or-played season at all keeps the retirement season as that snapshot row (JR
# 2026-11-11). A retirement keeps its own season only while no signed row follows it, and a signing after it
# reopens the career. Its second parameter is the cutoff `season - UNSIGNED_SEASONS_END_CAREER`.
_ENDED_CAREERS = """
WITH signed_seasons AS (
    SELECT ps.player_id, ps.season
      FROM player_seasons ps
      LEFT JOIN season_stat_general g
             ON g.player_id = ps.player_id AND g.season = ps.season
      LEFT JOIN (SELECT pst.player_id, gm.season, count(DISTINCT pst.game_id) AS games
                   FROM player_stats pst JOIN games gm ON gm.id = pst.game_id
                  GROUP BY 1, 2) pg
             ON pg.player_id = ps.player_id AND pg.season = ps.season
     WHERE ps.player_id IS NOT NULL
       AND (ps.team_id IS NOT NULL OR COALESCE(g.games_played, pg.games, 0) > 0)
     GROUP BY ps.player_id, ps.season
), last_active AS (
    SELECT player_id, max(season) AS last_season
      FROM signed_seasons
     GROUP BY player_id
), retired AS (
    SELECT player_id, max(season) AS end_season
      FROM player_retirements
     WHERE season <= %s AND player_id IS NOT NULL
     GROUP BY player_id
), ended AS (
    SELECT COALESCE(r.player_id, la.player_id) AS player_id,
           CASE WHEN r.end_season IS NOT NULL
                     AND COALESCE(la.last_season, r.end_season) <= r.end_season
                THEN r.end_season ELSE la.last_season END AS end_season,
           COALESCE(la.last_season, r.end_season) AS last_season
      FROM retired r
      FULL OUTER JOIN last_active la ON la.player_id = r.player_id
     WHERE (r.end_season IS NOT NULL
            AND COALESCE(la.last_season, r.end_season) <= r.end_season)
        OR (la.last_season IS NOT NULL AND la.last_season <= %s)
)
"""


def read_career_rows(cur, season):
    """[(player_id, end_season, row_season, position, yoe)] for every career ended by `season`.

    The population is retirements plus unsigned free agents (two consecutive seasons with no signed-or-played
    roster row), which is what the real A1/A2 cohort is; a signing after the gap reopens the career, so his
    last active season moves with it. `end_season` is the endpoint the career ended at (a retirement year can be
    later than the last signed-or-played season); `row_season` is normally a signed-or-played season at or
    before it, so a FreeAgent year with no team and no games cannot add years of experience or a position,
    while a played season whose team an offseason ingest nulled is kept; a retiree with neither falls back to
    his retirement-season row.
    """
    return _fetch(cur, _ENDED_CAREERS + """
        SELECT e.player_id, e.end_season, ps.season, ps.position, ps.years_of_experience
          FROM ended e
          JOIN signed_seasons ss ON ss.player_id = e.player_id AND ss.season <= e.end_season
          JOIN player_seasons ps ON ps.player_id = ss.player_id AND ps.season = ss.season
        UNION ALL
        SELECT e.player_id, e.end_season, ps.season, ps.position, ps.years_of_experience
          FROM ended e
          JOIN player_seasons ps ON ps.player_id = e.player_id AND ps.season = e.last_season
         WHERE NOT EXISTS (SELECT 1 FROM signed_seasons ss
                            WHERE ss.player_id = e.player_id AND ss.season <= e.end_season)
         ORDER BY 1, 3""",
                  (season, season - UNSIGNED_SEASONS_END_CAREER))


def read_retirement_rows(cur, season):
    """[(player_id, end_season, position, age)] for every career ended by `season` (the same population).

    Exactly one row per ended player: position and age come from his latest signed-or-played season (the
    shared `last_season`), not from the endpoint year, so a retirement recorded a year after the last roster
    snapshot still reports that snapshot's age. A retiree with no signed-or-played season at all is snapshotted
    from his retirement-season row (JR 2026-11-11).
    """
    return _fetch(cur, _ENDED_CAREERS + """
        SELECT e.player_id, e.end_season, ps.position, ps.age
          FROM ended e
          JOIN player_seasons ps ON ps.player_id = e.player_id AND ps.season = e.last_season""",
                  (season, season - UNSIGNED_SEASONS_END_CAREER))


def read_fa_prior_teams(cur, seasons):
    """{season: {player_id: team_id|None}} from the last observation before tick 26 in each season."""
    seasons = sorted(set(seasons))
    out = {s: {} for s in seasons}
    if not seasons or not table_exists(cur, "relationship_roster_observations"):
        return out
    has_stop = column_exists(cur, "relationship_roster_observations", "stop")
    stop_ord = ", stop DESC" if has_stop else ""
    rows = _fetch(cur, f"""
        SELECT DISTINCT ON (season, player_id) season, player_id, team_id
          FROM relationship_roster_observations
         WHERE season = ANY(%s) AND tick < %s AND player_id IS NOT NULL
         ORDER BY season, player_id, tick DESC{stop_ord}""",
                  (seasons, FA_PRIOR_TICK))
    for s, pid, tid in rows:
        out.setdefault(int(s), {})[int(pid)] = None if tid is None else int(tid)
    return out


def _read_fa_waiver_claim_keys(cur, seasons, candidates):
    """Identify which cross-team active-roster transitions `(s, pid, t0, prev_tid, t1, tid)` are
    within-tick waiver claims rather than trades, returning `{(season, t1, player_id)}`.

    Trades are excluded via `player_contracts.status = 'TRADED'`, `transactions.type = 'TRADED'`, or
    `gm_trade_proposals` (`APPROVED`/`EXECUTED`). Non-trade transitions count as waiver claims when the store
    records an awarded `waiver_claims` row, a `player_contracts.status = 'RELEASED'` row on `prev_tid`,
    `player_seasons.released_week` in `[t0, t1]`, or a `WRITTEN` `league_office_runs` release in `[t0, t1]`.
    """
    if not candidates:
        return set()

    traded_contracts = {}
    if table_exists(cur, "player_contracts"):
        has_cap = table_exists(cur, "captures")
        if has_cap:
            sql = """
                SELECT pc.season, pc.player_id, pc.team_id, c.week
                  FROM player_contracts pc
                  LEFT JOIN captures c ON c.id = pc.capture_id
                 WHERE pc.season = ANY(%s) AND pc.status = 'TRADED'
                   AND pc.player_id IS NOT NULL AND pc.team_id IS NOT NULL"""
        else:
            sql = """
                SELECT season, player_id, team_id, NULL::smallint
                  FROM player_contracts
                 WHERE season = ANY(%s) AND status = 'TRADED'
                   AND player_id IS NOT NULL AND team_id IS NOT NULL"""
        for s, pid, tid, wk in _fetch(cur, sql, (seasons,)):
            traded_contracts.setdefault((int(s), int(pid), int(tid)), []).append(
                None if wk is None else int(wk)
            )

    traded_txns = {}
    if table_exists(cur, "transactions"):
        for s, wk, pid, ftid, ttid in _fetch(cur, """
            SELECT season, week, player_id, from_team_id, to_team_id
              FROM transactions
             WHERE season = ANY(%s) AND type = 'TRADED'
               AND player_id IS NOT NULL AND from_team_id IS NOT NULL AND to_team_id IS NOT NULL""", (seasons,)):
            traded_txns.setdefault((int(s), int(pid), int(ftid), int(ttid)), []).append(
                None if wk is None else int(wk)
            )

    traded_proposals = {}
    if table_exists(cur, "gm_trade_proposals") and table_exists(cur, "gm_trade_assets"):
        for s, wk, pid in _fetch(cur, """
            SELECT p.season, p.week, a.player_id
              FROM gm_trade_proposals p
              JOIN gm_trade_assets a ON a.proposal_id = p.id
             WHERE p.season = ANY(%s) AND p.status IN ('APPROVED', 'EXECUTED')
               AND a.player_id IS NOT NULL""", (seasons,)):
            traded_proposals.setdefault((int(s), int(pid)), []).append(
                None if wk is None else int(wk)
            )

    awarded_claims = {}
    if table_exists(cur, "waiver_claims"):
        for s, wk, pid, tid in _fetch(cur, """
            SELECT season, week, player_id, team_id
              FROM waiver_claims
             WHERE season = ANY(%s) AND awarded = TRUE
               AND player_id IS NOT NULL AND team_id IS NOT NULL""", (seasons,)):
            awarded_claims.setdefault((int(s), int(pid), int(tid)), []).append(int(wk))

    released_contracts = {}
    if table_exists(cur, "player_contracts"):
        has_cap = table_exists(cur, "captures")
        if has_cap:
            sql = """
                SELECT pc.season, pc.player_id, pc.team_id, c.week
                  FROM player_contracts pc
                  LEFT JOIN captures c ON c.id = pc.capture_id
                 WHERE pc.season = ANY(%s) AND pc.status = 'RELEASED'
                   AND pc.player_id IS NOT NULL AND pc.team_id IS NOT NULL"""
        else:
            sql = """
                SELECT season, player_id, team_id, NULL::smallint
                  FROM player_contracts
                 WHERE season = ANY(%s) AND status = 'RELEASED'
                   AND player_id IS NOT NULL AND team_id IS NOT NULL"""
        for s, pid, tid, wk in _fetch(cur, sql, (seasons,)):
            released_contracts.setdefault((int(s), int(pid), int(tid)), []).append(
                None if wk is None else int(wk)
            )

    released_weeks = {}
    if table_exists(cur, "player_seasons") and column_exists(cur, "player_seasons", "released_week"):
        for s, pid, rw in _fetch(cur, """
            SELECT season, player_id, released_week
              FROM player_seasons
             WHERE season = ANY(%s) AND released_week IS NOT NULL AND player_id IS NOT NULL""", (seasons,)):
            released_weeks.setdefault((int(s), int(pid)), []).append(int(rw))

    office_releases = {}
    if (table_exists(cur, "league_office_runs") and table_exists(cur, "players")
            and column_exists(cur, "players", "madden_pgid")):
        raw_releases = _fetch(cur, """
            SELECT season, week, edits->'release'
              FROM league_office_runs
             WHERE season = ANY(%s) AND status = 'WRITTEN'
               AND week IS NOT NULL AND edits ? 'release'""", (seasons,))
        pgids = set()
        parsed_rows = []
        for s, wk, rels in raw_releases:
            if isinstance(rels, str):
                try:
                    rels = json.loads(rels)
                except ValueError:
                    rels = []
            if not isinstance(rels, list):
                continue
            row_pgids = []
            for g in rels:
                try:
                    gi = int(g)
                except (TypeError, ValueError):
                    continue
                pgids.add(gi)
                row_pgids.append(gi)
            if row_pgids:
                parsed_rows.append((int(s), int(wk), row_pgids))
        if pgids:
            pid_by_pgid = {
                int(pgid): int(pid)
                for pid, pgid in _fetch(
                    cur, "SELECT id, madden_pgid FROM players WHERE madden_pgid = ANY(%s)", (sorted(pgids),)
                )
            }
            for s, wk, row_pgids in parsed_rows:
                for g in row_pgids:
                    pid = pid_by_pgid.get(g)
                    if pid is not None:
                        office_releases.setdefault((s, pid), []).append(wk)

    claimed_keys = set()
    for s, pid, t0, prev_tid, t1, tid in candidates:
        is_trade = (
            any(w is None or (t0 - FA_IN_SEASON_MAX_GAP <= w <= t1)
                for w in traded_contracts.get((s, pid, prev_tid), ()))
            or any(w is None or (t0 <= w <= t1)
                   for w in traded_txns.get((s, pid, prev_tid, tid), ()))
            or any(w is None or (t0 <= w <= t1)
                   for w in traded_proposals.get((s, pid), ()))
        )
        if is_trade:
            continue
        is_claim = (
            any(t0 <= w <= t1 for w in awarded_claims.get((s, pid, tid), ()))
            or any(w is None or w <= t0 for w in released_contracts.get((s, pid, prev_tid), ()))
            or any(t0 <= rw <= t1 for rw in released_weeks.get((s, pid), ()))
            or any(t0 <= w <= t1 for w in office_releases.get((s, pid), ()))
        )
        if is_claim:
            claimed_keys.add((s, t1, pid))
    return claimed_keys


def read_fa_in_season_observations(cur, seasons):
    """[(season, tick, player_id, team_id)] (or 5/6-tuple with `is_active_roster: bool|None` and
    `is_waiver_claim: bool` when `player_contracts` / waiver-release history exist) for ticks 1–23
    (latest stop per season/tick/player)."""
    seasons = sorted(set(seasons))
    if not seasons or not table_exists(cur, "relationship_roster_observations"):
        return []
    has_stop = column_exists(cur, "relationship_roster_observations", "stop")
    stop_ord = ", stop DESC" if has_stop else ""
    obs = _fetch(cur, f"""
        SELECT DISTINCT ON (season, tick, player_id)
               season, tick, player_id, team_id
          FROM relationship_roster_observations
         WHERE season = ANY(%s)
           AND tick BETWEEN %s AND %s
           AND player_id IS NOT NULL
         ORDER BY season, tick, player_id{stop_ord}""",
                 (seasons, FA_IN_SEASON_MIN_TICK, FA_IN_SEASON_MAX_TICK))
    if not obs:
        return obs

    contracts_by_cap = {}
    cap_by_season_tick = {}
    if table_exists(cur, "player_contracts") and table_exists(cur, "captures"):
        caps = _fetch(cur, """
            SELECT id, season, week
              FROM captures
             WHERE season = ANY(%s)
             ORDER BY season, id""", (seasons,))
        caps_by_season = {}
        for cid, s, w in caps:
            caps_by_season.setdefault(int(s), []).append((int(cid), None if w is None else int(w)))
        for s, scaps in caps_by_season.items():
            for cid, w in scaps:
                if w is not None and FA_IN_SEASON_MIN_TICK <= w <= FA_IN_SEASON_MAX_TICK:
                    cap_by_season_tick[(s, w)] = cid
            if (s, 22) not in cap_by_season_tick:
                pre_ids = [cid for cid, w in scaps if w is not None and w <= 21]
                post_ids = [cid for cid, w in scaps if w is not None and w >= 23]
                lo_id = max(pre_ids) if pre_ids else None
                hi_id = min(post_ids) if post_ids else None
                if lo_id is not None:
                    pro_bowl = [cid for cid, w in scaps
                                if w is None and cid > lo_id and (hi_id is None or cid < hi_id)]
                    if pro_bowl:
                        cap_by_season_tick[(s, 22)] = pro_bowl[0]
        needed_caps = sorted(set(cap_by_season_tick.values()))
        if needed_caps:
            for cid, pid, tid in _fetch(cur, """
                SELECT capture_id, player_id, team_id
                  FROM player_contracts
                 WHERE capture_id = ANY(%s) AND player_id IS NOT NULL AND team_id IS NOT NULL""",
                                        (needed_caps,)):
                contracts_by_cap.setdefault(int(cid), set()).add((int(pid), int(tid)))

    base = []
    by_season_player = {}
    for s, t, pid, tid in obs:
        si, ti, pi = int(s), int(t), int(pid)
        ti_d = None if tid is None else int(tid)
        cid = cap_by_season_tick.get((si, ti))
        if contracts_by_cap and ti_d is not None and cid in contracts_by_cap:
            is_active = (pi, ti_d) in contracts_by_cap[cid]
        else:
            is_active = None
        base.append((si, ti, pi, ti_d, is_active))
        by_season_player.setdefault((si, pi), []).append((ti, ti_d, is_active))

    candidates = []
    for (si, pi), series in by_season_player.items():
        if len(series) < 2:
            continue
        series.sort(key=lambda r: r[0])
        for (t0, prev_tid, prev_active), (t1, tid, is_active) in zip(series, series[1:]):
            if (prev_tid is not None and tid is not None and tid != prev_tid
                    and prev_active is not False and is_active is not False):
                candidates.append((si, pi, t0, prev_tid, t1, tid))

    claimed_keys = _read_fa_waiver_claim_keys(cur, seasons, candidates)
    if not contracts_by_cap and not claimed_keys:
        return obs
    return [
        (si, ti, pi, ti_d, is_active, (si, ti, pi) in claimed_keys)
        for si, ti, pi, ti_d, is_active in base
    ]


def read_fa_last_game_weeks(cur, seasons):
    """{season: max_completed_game_week} for `FA-1c` end-of-window checks (NIT-E)."""
    seasons = sorted(set(seasons))
    if not seasons or not table_exists(cur, "games"):
        return {}
    return {
        int(s): int(w)
        for s, w in _fetch(
            cur,
            "SELECT season, max(week) FROM games "
            "WHERE status = 'COMPLETED' AND week IS NOT NULL AND season = ANY(%s) GROUP BY 1",
            (seasons,),
        )
        if w is not None
    }


def read_fa_offers(cur, seasons):
    """[(id, season, stage, wave, kind, player_id, team_id, status, from_user, week)] for the seasons given."""
    seasons = sorted(set(seasons))
    if not seasons or not table_exists(cur, "contract_offers"):
        return []
    week_sql = "week" if column_exists(cur, "contract_offers", "week") else "NULL::smallint AS week"
    return _fetch(cur, f"""
        SELECT id, season, stage, wave, kind, player_id, team_id, status, from_user, {week_sql}
          FROM contract_offers
         WHERE season = ANY(%s)
         ORDER BY season, id""", (seasons,))


def read_fa_cohort(cur, seasons):
    """[(player_id, season, overall_rating, role, draft_round)] for each season's tick < 26 FA cohort."""
    seasons = sorted(set(seasons))
    if not seasons or not table_exists(cur, "relationship_roster_observations"):
        return []
    has_offers = table_exists(cur, "contract_offers")
    has_round = column_exists(cur, "players", "draft_round")
    round_sql = "pl.draft_round" if has_round else "NULL"
    join_pl = "LEFT JOIN players pl ON pl.id = op.player_id" if has_round else ""
    offers_union = ("""
        UNION
        SELECT DISTINCT player_id, season
          FROM contract_offers
         WHERE season = ANY(%s) AND status <> 'OPEN'
           AND stage IN ('FREE_AGENCY', 'COMBINE') AND kind = 'FREE_AGENT'
           AND player_id IS NOT NULL""" if has_offers else "")
    params = (seasons, FA_PRIOR_TICK, seasons) if has_offers else (seasons, FA_PRIOR_TICK)
    return _fetch(cur, f"""
        WITH obs_players AS (
            SELECT DISTINCT player_id, season
              FROM relationship_roster_observations
             WHERE season = ANY(%s) AND tick < %s AND player_id IS NOT NULL{offers_union}
        )
        SELECT op.player_id, op.season, ps.overall_rating, ps.role, {round_sql}
          FROM obs_players op
          LEFT JOIN player_seasons ps ON ps.player_id = op.player_id AND ps.season = op.season
          {join_pl}""", params)


def extract(cur, season, league_current_season=None):
    """Every gate's observed value for `season`, as a plain JSON-able dict. Nothing is written.

    The per-season count gates read three consecutive seasons: `season - 2 … season` for A3/A4, and the three
    movement pairs `season - 3 → season - 2 … season - 1 → season` for A5. Each entry carries the facts that
    say whether that season can be scored at all (completed games, weekly league office runs, hot-seat rows).

    `movement_tiers` carries the same last pairs' quality shape (M-3319): the eligible cohort split into
    equal-mass OVR thirds plus the role axis. It is evidence beside A5, never inside it — `movement_pairs`
    is what the gate scores, and this function computes both from the one row set so they cannot disagree.
    """
    drafted_ids = read_drafted_ids(cur)
    tenures = _fetch(cur, "SELECT team_id, coach_id, start_season, end_season FROM coach_tenures")
    window = [season - WINDOW_SEASONS + 1 + i for i in range(WINDOW_SEASONS)]   # season-2, season-1, season
    movement_seasons = [season - WINDOW_SEASONS + i for i in range(WINDOW_SEASONS + 1)]
    facts = read_season_facts(cur, movement_seasons)
    hiring = read_hiring_cycle(cur, window)
    proposals = read_trade_rows(cur, window)
    trade_window = read_trade_window_evidence(cur, window)
    offseason = read_offseason_evidence(cur, window)
    last_weeks = read_last_weeks(cur, window)
    summary = read_season_summary(cur, season)
    draft_rows = read_draft_rows(cur, season)
    started = read_started_seasons(cur, season) if draft_rows else {}
    rookie_rows = [r for r in draft_rows if r[1] <= season]
    snap_rows = read_rookie_snap_rows(cur, rookie_rows) if rookie_rows else None
    rookie_companion = (rookie_usage_companion(rookie_rows, snap_rows)
                        if snap_rows is not None else {})

    cc_by_season = {}
    for s in window:
        entry = coach_changes(tenures, s, midseason_fires=(hiring.get(s) or {}).get("midseason_fires") or ())
        entry.update(hiring.get(s) or {})
        entry.update(facts.get(s) or {})
        cc_by_season[s] = entry

    trades_by_season = {}
    for s in window:
        entry = trade_counts(proposals, s, last_week=last_weeks.get(s, REGULAR_WEEKS))
        entry.update(facts.get(s) or {})
        entry.update(trade_window.get(s) or {})
        entry.update(offseason.get(s) or {})
        trades_by_season[s] = entry

    movement_rows = read_games_played(cur, movement_seasons)
    movement_pairs, movement_tiers = [], []
    for lo, hi in zip(movement_seasons, movement_seasons[1:]):
        pair_rows = [r for r in movement_rows if r[1] in (lo, hi)]
        mv = movement_counts([r[:4] for r in pair_rows])
        if mv:
            movement_pairs.append(mv)
        shape = movement_tier_shape(pair_rows)
        if shape:
            movement_tiers.append(shape)
    movement = movement_pairs[-1] if movement_pairs else None

    fa_offers = read_fa_offers(cur, window)
    fa_priors = read_fa_prior_teams(cur, window)
    fa_cohort = read_fa_cohort(cur, window)
    fa_in_obs = read_fa_in_season_observations(cur, window)
    fa_last_game_weeks = read_fa_last_game_weeks(cur, window)
    fa_acceptance, fa_tiers, fa_in_season = {}, [], {}
    for s in window:
        fa_acceptance[s] = fa_acceptance_counts(fa_offers, fa_priors.get(s) or {}, s)
        tier_tbl = fa_tier_shape(fa_cohort, fa_offers, fa_priors.get(s) or {}, s)
        if tier_tbl and fa_acceptance[s]["decided"] > 0:
            fa_tiers.append(tier_tbl)
        entry = fa_in_season_counts(
            fa_in_obs, s, (facts.get(s) or {}).get("completed_games", 0), offers=fa_offers,
        )
        entry.update(facts.get(s) or {})
        if s in fa_last_game_weeks:
            entry["last_game_week"] = fa_last_game_weeks[s]
        fa_in_season[s] = entry

    return {
        "season": season,
        "meta": {
            "extracted_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "league_current_season": league_current_season,
            "drafted_cohort": len(drafted_ids),
            "movement_pair": ((movement["from_season"], movement["to_season"]) if movement else None),
        },
        "coach_changes": dict(cc_by_season[season], by_season=cc_by_season),
        "trades": dict(trades_by_season[season], by_season=trades_by_season),
        "career_length": career_lengths(read_career_rows(cur, season), drafted_ids),
        "retirement_age": retirement_ages(read_retirement_rows(cur, season), drafted_ids),
        "team_movement": movement,
        "movement_pairs": movement_pairs,
        "team_movement_tiers": movement_tiers[-1] if movement_tiers else None,
        "movement_tiers": movement_tiers,
        "fa_resolution": {
            "acceptance": fa_acceptance,
            "tiers": fa_tiers,
            "in_season": fa_in_season,
        },
        "draft_by_round": draft_outcomes(draft_rows, started, season),
        "rookie_usage": rookie_usage(rookie_rows),
        "rookie_usage_companion": rookie_companion,
        "player_inflow": read_player_inflow(cur, [season]),
        "data": summary,
    }


# ------------------------------------------------------------------ scoring

@dataclass
class Gate:
    code: str
    title: str
    observed: object
    target: str
    verdict: str
    detail: str = ""

    def as_dict(self):
        return dict(self.__dict__)


@dataclass
class DecisionReport:
    season: int
    gates: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    reference: dict = field(default_factory=dict)
    overall: str = INCOMPLETE

    def counts(self):
        c = {PASS: 0, FAIL: 0, NOT_MEASURED: 0, INCOMPLETE: 0, REPORT_ONLY: 0}
        for g in self.gates:
            c[g.verdict] = c.get(g.verdict, 0) + 1
        return c

    def as_dict(self):
        return {"season": self.season, "overall": self.overall, "counts": self.counts(),
                "meta": self.meta, "gates": [g.as_dict() for g in self.gates], "reference": self.reference}


def _median_gate(code, title, obs, target_median, tol, missing_detail):
    if obs is None or "median" not in obs:
        return Gate(code, title, "—", f"{target_median:g} ± {tol:g}", NOT_MEASURED, missing_detail)
    if obs.get("n", 0) < MIN_COHORT:
        return Gate(code, title, f"{obs['median']:.1f} (n={obs['n']})", f"{target_median:g} ± {tol:g}",
                    NOT_MEASURED, f"cohort n={obs['n']} is below the {MIN_COHORT} minimum")
    ok = abs(obs["median"] - target_median) <= tol + 1e-9
    return Gate(code, title, f"{obs['median']:.1f} (n={obs['n']})", f"{target_median:g} ± {tol:g}",
                PASS if ok else FAIL, "")


def _pct(value):
    return "—" if value is None else f"{value:.0%}"


def _q(interval):
    """A tier's quality range for a report table: '47–184', or '—' when it has none."""
    lo, hi = (list(interval or []) + [None, None])[:2]
    if lo is None or hi is None:
        return "—"
    return f"{lo:g}–{hi:g}"


def _share_gate(code, title, obs, target_share, detail=""):
    if obs is None:
        return Gate(code, title, "—", f"{target_share:.0%} ± {SHARE_TOL:.0%}", NOT_MEASURED, detail)
    ok = abs(obs - target_share) <= SHARE_TOL + 1e-9
    return Gate(code, title, f"{obs:.0%}", f"{target_share:.0%} ± {SHARE_TOL:.0%}",
                PASS if ok else FAIL, detail)


def _shape_reading(delta, tol=None, *, ranked_moved=None, total_moved=None):
    """Plain-language reading of one pair's top-tier mover share against the real median (M-3319 / M-3331).

    `delta` is Mu's top third's share of ranked movers (`tier.moved / ranked.moved`) minus the real side's
    median, so a negative delta means the top third supplied fewer of Mu's ranked movers than it supplies in
    the real league: bench-heavy churn, the shape the aggregate gate cannot see. A positive delta is the
    opposite — stars moved more than real. Pairs with 0 ranked movers or fewer than `MIN_TIER_MOVERS` ranked
    movers are flagged explicitly instead of reading noise as a trend. Reported, never scored.
    """
    if delta is None:
        if ranked_moved == 0:
            return ("no movers" if not total_moved
                    else f"no ranked movers ({total_moved} unrated moved)")
        return "not measured (a side cannot be ranked)"
    if ranked_moved is not None and ranked_moved < MIN_TIER_MOVERS:
        return f"noise — too few movers ({ranked_moved} ranked movers, below {MIN_TIER_MOVERS})"
    tol = D.MOVEMENT_TIER_SHARE_TOL if tol is None else tol
    if delta < -tol:
        return "bench-heavy (the top third moves less than the real league)"
    if delta > tol:
        return "star-heavy (the top third moves more than the real league)"
    return "in line with the real shape"


def _series_key(key):
    return "→".join(str(part) for part in key) if isinstance(key, tuple) else str(key)


def _series_observed(series, fmt):
    """'mean (2024 5, 2025 4, 2026 5)', or '5, 6 (2 of 3 seasons)' for a partial window.

    A partial window never prints a mean: the mean band describes three seasons, so a one- or two-season
    average shown beside it invites the reader to take it as the figure the band scores (M-4211).
    """
    n = len(series)
    parts = ", ".join(f"{_series_key(k)} {fmt(v)}" for k, v in sorted(series.items()))
    if n == 1:
        return f"{fmt(next(iter(series.values())))} (1 of {WINDOW_SEASONS} seasons)"
    if n < WINDOW_SEASONS:
        return f"{parts} ({n} of {WINDOW_SEASONS} seasons)"
    return f"{fmt(sum(series.values()) / n)} (mean of {parts})"


def _band_missing(band):
    """True when a targets band is not a usable (lo, hi) pair.

    A band comes from the targets JSON through `b.get("lo")` / `b.get("hi")`, so a targets file missing a
    band (or one of its ends) reaches the gate as None. Reading `band[0]` then raised TypeError and killed the
    whole report (M-4223 LOW-2); the gate now scores that row NOT MEASURED with the reason instead.
    """
    return band is None or len(band) != 2 or band[0] is None or band[1] is None


def _dropped_season(entry):
    """A short reason a season cannot be scored by a 3-season gate, or None when it can (M-4306 F1 part 2).

    A window used to read "1 of 3 seasons" with no reason when a season was dropped for a thin schedule, which
    looks the same as a season that was never played. Every gate that skips a season on `completed_games` says so.
    A season with no games at all was never simulated (2025, a real-history season with no Mu games), so it says
    "not simulated" rather than borrowing the thin-schedule wording and its "needs 256" (M-4319 LOW-1).
    """
    games = int((entry or {}).get("completed_games") or 0)
    if games == 0:
        return "not simulated"
    if games < MIN_SEASON_GAMES:
        return f"only {games} completed games, needs {MIN_SEASON_GAMES}"
    return None


def _dropped_note(dropped):
    kept = [d for d in (dropped or []) if d]
    return ("left out of this gate: " + "; ".join(kept)) if kept else ""


def _three_season_gate(code, title, series, per_band, mean_band, target, *,
                       fmt=lambda v: f"{v:g}", missing_detail="", note="", dropped=(),
                       observed_suffix=""):
    """A per-season count gate scored on a 3-season mean with each season inside its band (§1, §7.4).

    series: {season: value} for the seasons that could be measured, oldest first. Each measured season is
    tested against `per_band` first, because that band is a per-season reading and applies to any window. The
    `mean_band` is a three-season statistic, so it is tested only once WINDOW_SEASONS are measured: a short
    window is INCOMPLETE, never scored on its own mean and never a pass (M-4211 — the mean test used to run
    before the window check, so a one-season window was read as a one-season mean and FAILed A4 22 against the
    mean band 5–21 although 22 sits inside the per-season band 3–25). PASS only when all WINDOW_SEASONS are
    measured, every one is inside `per_band` and the mean is inside `mean_band`; a measured season outside its
    band is FAIL. A band absent from the targets file scores NOT MEASURED with the reason, never a TypeError
    (M-4223 LOW-2). `observed_suffix` is appended to the observed reading (A4.in_season says there that a season
    was scored on a recorded exception, M-4449).
    """
    if not series:
        detail = missing_detail
        dropped_note = _dropped_note(dropped)
        if dropped_note:
            detail = f"{detail}; {dropped_note}" if detail else dropped_note
        return Gate(code, title, "—", target, NOT_MEASURED, detail)
    observed = _series_observed(series, fmt)
    if observed_suffix:
        observed = f"{observed} {observed_suffix}"
    if _band_missing(per_band):
        return Gate(code, title, observed, target, NOT_MEASURED,
                    "the targets file has no per-season band for this check"
                    + (f"; {missing_detail}" if missing_detail else ""))
    values = list(series.values())
    bad = [(s, v) for s, v in sorted(series.items())
           if not (per_band[0] - 1e-9 <= v <= per_band[1] + 1e-9)]
    if bad:
        verdict = FAIL
        detail = "outside the per-season band: " + ", ".join(f"{_series_key(s)} {fmt(v)}" for s, v in bad)
    elif len(values) < WINDOW_SEASONS:
        verdict = INCOMPLETE
        detail = (f"{len(values)} of {WINDOW_SEASONS} seasons; the gate needs three consecutive simulated "
                  "seasons")
    else:
        mean = sum(values) / len(values)
        if _band_missing(mean_band):
            return Gate(code, title, observed, target, NOT_MEASURED,
                        f"the targets file has no 3-season mean band for this check"
                        + (f"; {missing_detail}" if missing_detail else ""))
        if not (mean_band[0] - 1e-9 <= mean <= mean_band[1] + 1e-9):
            verdict = FAIL
            detail = (f"the {len(values)}-season mean {fmt(mean)} is outside "
                      f"{fmt(mean_band[0])}–{fmt(mean_band[1])}")
        else:
            verdict = PASS
            detail = ""
    if note:
        detail = f"{detail}; {note}" if detail else note
    dropped_note = _dropped_note(dropped)
    if dropped_note:
        detail = f"{detail}; {dropped_note}" if detail else dropped_note
    return Gate(code, title, observed, target, verdict, detail)


def _fa1c_unmeasured_reason(entry):
    """Return a short reason when an in-season observation entry lacks FA-1c coverage, else None."""
    ticks_obs = int(entry.get("ticks_observed") or 0)
    if ticks_obs < FA_IN_SEASON_MIN_TICKS:
        return f"{ticks_obs} of {FA_IN_SEASON_MAX_TICK} ticks"
    min_t = entry.get("min_tick")
    if min_t is not None and int(min_t) > FA_IN_SEASON_MAX_START_TICK:
        return f"starts at tick {min_t} > {FA_IN_SEASON_MAX_START_TICK}"
    max_gap = entry.get("max_gap")
    if max_gap is not None and int(max_gap) > FA_IN_SEASON_MAX_GAP:
        return f"max tick gap {max_gap} > {FA_IN_SEASON_MAX_GAP}"
    max_t = entry.get("max_tick")
    games = int(entry.get("completed_games") or 0)
    last_game_week = entry.get("last_game_week")
    if last_game_week is not None:
        last_played_tick = int(last_game_week)
    elif games > 284:
        last_played_tick = FA_IN_SEASON_MAX_TICK
    elif games > 282:
        last_played_tick = 21
    elif games > 278:
        last_played_tick = 20
    elif games > REGULAR_SEASON_GAMES:
        last_played_tick = 19
    else:
        last_played_tick = None
    if last_played_tick is not None and last_played_tick > REGULAR_WEEKS and max_t is not None:
        min_end = last_played_tick - FA_IN_SEASON_MAX_GAP + 1
        if int(max_t) < min_end:
            return f"ends at tick {max_t} < {min_end}"
    return None


def _build_tier_shape_rows(tables, real_shape, min_cohort=MIN_MOVEMENT_PLAYERS):
    """Build per-pair/per-season tier shape comparison rows against `real_shape`."""
    real_top_median = ((real_shape.get("top") or {}).get("median"))
    shape_pairs, mu_tables = [], []
    for table in tables or ():
        if not (table.get("eligible") or 0):
            continue
        pair = table.get("pair") or (
            str(table["season"]) if "season" in table
            else D.pair_key(table.get("from_season"), table.get("to_season"))
        )
        ranked_row = table.get("ranked") or {}
        ranked_eligible = ranked_row.get("eligible") or 0
        ranked_moved = ranked_row.get("moved") or 0
        total_moved = table.get("moved") or 0
        row = {
            "pair": pair,
            "mu": table,
            "small_cohort": (table.get("eligible") or 0) < min_cohort,
            "ranked_eligible": ranked_eligible,
            "ranked_moved": ranked_moved,
            "small_movers": 0 < ranked_moved < MIN_TIER_MOVERS,
            "tiers": [],
        }
        for tier in table.get("tiers") or []:
            band = real_shape.get(tier["label"]) or {}
            share = tier.get("share_of_movers")
            median = band.get("median")
            row["tiers"].append({
                "label": tier["label"],
                "mu_eligible": tier.get("eligible"),
                "mu_moved": tier.get("moved"),
                "mu_rate": tier.get("rate"),
                "mu_share": share,
                "real_band": [band.get("lo"), band.get("hi")],
                "real_median": median,
                "delta": (share - median) if None not in (share, median) else None,
            })
        top = next((t for t in row["tiers"] if t["label"] == "top"), {})
        can_rank = bool(row["tiers"]) and real_top_median is not None
        row["reading"] = _shape_reading(
            top.get("delta"),
            ranked_moved=(ranked_moved if can_rank else None),
            total_moved=total_moved,
        )
        shape_pairs.append(row)
        mu_tables.append(table)
    return shape_pairs, mu_tables


def _tier_shape_gate(code, title, shape_pairs, real_top_median, empty_detail, target, *,
                     extra_detail="", unit="pair(s)"):
    """Format a REPORT_ONLY tier-shape Gate from `_build_tier_shape_rows` output."""
    if not shape_pairs:
        detail = empty_detail + (f"; {extra_detail}" if extra_detail else "")
        return Gate(code, title, "—", target, REPORT_ONLY, detail)
    rankable = [row for row in shape_pairs if row["tiers"] and row["tiers"][0]["delta"] is not None]
    readable = [row for row in rankable if not row["small_movers"]]
    unrankable = [row for row in shape_pairs if not (row["tiers"] and real_top_median is not None)]
    if readable and real_top_median is not None:
        mean_top = sum(row["tiers"][0]["mu_share"] for row in readable) / len(readable)
        observed_text = (f"top third {mean_top:.0%} of ranked movers vs the real median "
                         f"{real_top_median:.0%} over {len(readable)} {unit}")
    elif rankable:
        observed_text = ("— (too few ranked movers: "
                         + ", ".join(f"{r['pair']} n={r['ranked_moved']}" for r in rankable) + ")")
    elif any(r["tiers"] and real_top_median is not None and r["ranked_moved"] == 0 for r in shape_pairs):
        observed_text = "— (0 ranked movers)"
    else:
        observed_text = "— (no pair ranked on both sides)"
    detail = ("; ".join(f"{row['pair']} {row['reading']}" for row in shape_pairs)
              + (f"; {len(unrankable)} {unit} not rankable on one side" if unrankable else "")
              + (f"; {extra_detail}" if extra_detail else ""))
    return Gate(code, title, observed_text, target, REPORT_ONLY, detail)


def compare_decisions(observed, targets, *, acceptance=None, database=None):
    """Score a season's observed decisions against the 2015-2025 targets. Pure.

    The per-season count gates read `by_season` / `movement_pairs` from extract(): a season is judged on its
    three consecutive-season mean with each season also inside its band, and a partially measured window is
    INCOMPLETE rather than a pass.

    `acceptance` is JR's recorded gate exceptions (`read_acceptance_exceptions`) and `database` the tuning
    database the observation came from; together they let an exception JR accepted on the record (M-4449) score
    the gate it names, with the accepted shortfall still listed. No acceptance, or one that does not match exactly,
    changes nothing: the gate stays INCOMPLETE/FAIL as its evidence says.
    """
    season = observed["season"]
    gates = []
    meta = dict(observed.get("meta") or {})
    meta["target_seasons"] = (targets.get("meta") or {}).get("seasons")
    meta["data"] = observed.get("data") or {}

    # A1 career length, drafted cohort, per group (§2 A1 / §7 decision 2)
    cl = observed["career_length"]
    drafted_cl = cl.get("drafted") or {}
    cohort_n = meta.get("drafted_cohort", 0)
    missing = ("no player has a Madden draft round (players.draft_round 1-7: reload a save with reader v9 so "
               "Madden's PLYR_DRAFTROUND reaches the database), so the drafted cohort is empty" if not cohort_n
               else f"no drafted career has ended in this database (cohort n={cohort_n})")
    for grp in D.GROUP_ORDER:
        tgt = ((targets.get("career_length") or {}).get("drafted") or {}).get(grp) or {}
        if "median" not in tgt:
            continue
        tol = MEDIAN_TOL_LONG if grp in LONG_MEDIAN_GROUPS else MEDIAN_TOL
        gates.append(_median_gate(f"A1.{grp}", f"Career length, {grp} (seasons)", drafted_cl.get(grp),
                                  tgt["median"], tol, missing))

    # A2 retirement age, drafted cohort, per group
    ra = observed["retirement_age"]
    drafted_ra = ra.get("drafted") or {}
    for grp in D.GROUP_ORDER:
        tgt = ((targets.get("retirement_age") or {}).get("drafted") or {}).get(grp) or {}
        if "median" not in tgt:
            continue
        gates.append(_median_gate(f"A2.{grp}", f"Retirement age, {grp}", drafted_ra.get(grp),
                                  tgt["median"], AGE_TOL, missing))

    # A1.inflow (P3-06a) — the entrants that arithmetically bound A1. Report only: it chooses no gate.
    inf = ((observed.get("player_inflow") or {}).get("seasons") or {}).get(season)
    if inf and inf.get("newcomers") and not inf.get("seed"):
        bound = (f"roster bound {inf['bound']:.2f} seasons on {inf['roster_slots']} signed-or-played rows; "
                 f"{inf['bound_53']:.2f} at 32 x 53"
                 if inf.get("bound") is not None else
                 f"roster bound {inf['bound_53']:.2f} at 32 x 53 (no signed-or-played roster rows)")
        if inf.get("drafted") is not None:
            split = (f"{inf['drafted']} drafted, {inf['undrafted']} undrafted, {inf['split_source']}")
        else:
            # the bounded premise failed (fewer rookies than pick slots): say so, never "0 undrafted"
            split = (f"draft split unknown; {inf['picks']} picks for {inf['rookies']} rookies, "
                     f"{inf['split_source']}")
        gates.append(Gate("A1.inflow", "Players entering the league (report only)",
                          f"{inf['newcomers']} ({split})", "— (report only)", REPORT_ONLY, bound))
    elif inf and inf.get("seed"):
        gates.append(Gate("A1.inflow", "Players entering the league (report only)",
                          f"{inf['newcomers']} (seed season)", "— (report only)", REPORT_ONLY,
                          "the league's initial load, not an inflow season"))
    else:
        gates.append(Gate("A1.inflow", "Players entering the league (report only)", "—",
                          "— (report only)", REPORT_ONLY,
                          "no player entered the league this season (no signed-or-played player_seasons rows)"))

    # A3 head-coach changes — three consecutive seasons, each inside the band (§1, §7 decision 4)
    cc = observed["coach_changes"]
    tcc = (targets.get("coach_changes") or {})
    b = tcc.get("between_seasons") or {}
    m = tcc.get("midseason") or {}
    cc_by = cc.get("by_season") or {}
    between_series, mid_series = {}, {}
    dropped_cc = []
    for s, entry in cc_by.items():
        dropped = _dropped_season(entry)
        if dropped:
            dropped_cc.append(f"{s} ({dropped})")
            continue
        if not entry.get("teams"):
            dropped_cc.append(f"{s} (no team rows)")
            continue
        mid_series[s] = entry.get("midseason", 0)
        if entry.get("hot_seat_rows"):
            between_series[s] = entry.get("between_seasons", 0)
    no_season = not mid_series
    if no_season:
        missing_cc = (f"none of seasons {min(cc_by) if cc_by else season}-{max(cc_by) if cc_by else season} "
                      f"has a simulated season ({MIN_SEASON_GAMES}+ completed games)")
    elif not between_series:
        missing_cc = ("the hiring cycle has not run for the simulated season(s): no coach_hot_seat rows "
                      "(--no-offseason, or the walk stopped before Black Monday)")
    else:
        missing_cc = ""
    vacancies = sum(entry.get("vacancies", 0) for entry in cc_by.values())
    vac_note = (f"{vacancies} coach change(s) had no successor hired yet and are counted as changes"
                if vacancies else "")
    gates.append(_three_season_gate(
        "A3.between_seasons", "HC changes between seasons", between_series,
        (b.get("lo"), b.get("hi")), (b.get("lo"), b.get("hi")),
        f"{b.get('lo')}–{b.get('hi')} each season and on the 3-season mean",
        missing_detail=missing_cc, note=vac_note, dropped=dropped_cc))
    # A3.midseason is a gate on the 3-season mean inside the 0-3 band (JR, 2026-12-11, relayed by
    # orchestrator-19 M-4456): per-season values are reported but a single hot season never fails the gate while
    # the mean holds. The count measures the coach hot seat's MIDSEASON phase (coach_hot_seat.midseason_seat,
    # JR's rule of 2026-11-17) plus any second tenure inside the season.
    gates.append(_three_season_gate(
        "A3.midseason", "Teams with a mid-season HC change",
        mid_series, (0, float("inf")), (m.get("lo"), m.get("hi")),
        f"mean {m.get('lo')}–{m.get('hi')}; per-season values reported, no per-season fail",
        missing_detail=("no simulated season to measure" if no_season else missing_cc),
        dropped=dropped_cc))

    # A4 trades — gated only when the weekly league office actually ran, on three consecutive seasons
    tr = observed["trades"]
    ttr = (targets.get("trades") or {}).get("in_season") or {}
    weeks = (observed.get("data") or {}).get("regular_weeks_run", 0)
    trade_series, no_weekly, seed_week, dropped_tr, engine_gaps = {}, [], [], [], []
    gap_weeks = {}                      # season -> weeks with no trade-window evidence (M-4451/M-4479)
    trade_notes = []                    # weeks a season counts on projections alone (legacy shape)
    for s, entry in (tr.get("by_season") or {}).items():
        dropped = _dropped_season(entry)
        if dropped:
            dropped_tr.append(f"{s} ({dropped})")
            continue
        short = weekly_shortfall(entry)
        if short:
            no_weekly.append(f"{s} ({short})")
            continue
        gap = trade_window_shortfall(entry)
        if gap:
            engine_gaps.append(f"{s} ({gap})")
            gap_weeks[int(s)] = trade_window_missing_weeks(entry)
            continue
        if int(entry.get("regular_weeks_run") or 0) < REGULAR_WEEKS:
            seed_week.append(s)                 # weeks 2..18: the seed week is the only one missing
        note = trade_window_note(entry)
        if note:
            trade_notes.append(f"{_series_key(s)}: {note}")
        trade_series[s] = entry.get("in_season", 0)
    # JR's recorded acceptance of a shortfall (M-4449, option (a) of audit-c1 M-4464): an exception that matches
    # this gate, this database and this exact season window recovers the seasons it names, and the accepted weeks
    # stay in the note. The shortfall's own text stays beside it too (M-4495 N2), so the row is a pass with its
    # caveat on the record, never a silent one. Nothing else is touched, so a different database, window or week
    # is unchanged.
    accepted = None
    if gap_weeks:
        accepted = accepted_exception(acceptance or [], "A4.in_season", database,
                                      sorted((tr.get("by_season") or {}).keys()), gap_weeks)
        if accepted:
            for s, entry in sorted((tr.get("by_season") or {}).items()):
                if int(s) in gap_weeks:
                    trade_series[s] = entry.get("in_season", 0)
                    note = trade_window_note(entry)
                    if note:
                        trade_notes.append(f"{_series_key(s)}: {note}")
    if not trade_series:
        run_note = (f"no season in the window had a regular season the weekly league office ran in full "
                    f"({weeks} of {REGULAR_WEEKS} regular-season weeks in this one), so the trade engine never "
                    f"saw the whole season")
        if engine_gaps and not no_weekly:
            run_note = (f"no season in the window carried trade-window evidence for every week its weekly "
                        f"league office ran ({weeks} of {REGULAR_WEEKS} regular-season weeks in this one), so "
                        f"the trade engine never saw a whole season")
        detail = (f"{run_note}; the gate needs three consecutive seasons of {REGULAR_WEEKS - 1}–"
                  f"{REGULAR_WEEKS} REGULAR_WEEK runs, week {SEED_WEEK} being the seed week the walk cannot plan")
        if engine_gaps:
            detail += ("; the weekly engine left no trade-window evidence for "
                       + ", ".join(engine_gaps))
        if dropped_tr:
            detail += "; " + _dropped_note(dropped_tr)
        gates.append(Gate("A4.in_season", "In-season trades (Week 1 → season end)", "—",
                          f"{A4_SEASON_LO}–{A4_SEASON_HI} each season; mean {ttr.get('lo')}–{ttr.get('hi')}",
                          NOT_MEASURED, detail))
    else:
        notes = []
        if no_weekly:
            notes.append("seasons short of a planned regular season: " + ", ".join(no_weekly))
        if engine_gaps:
            notes.append("the weekly engine left no trade-window evidence for " + ", ".join(engine_gaps))
        if accepted:
            weeks_note = "; ".join(
                f"{_series_key(s)} week" + ("s " if len(ws) > 1 else " ") + ", ".join(str(w) for w in ws)
                for s, ws in sorted(gap_weeks.items()))
            by = accepted.get("accepted_by") or "JR"
            on = accepted.get("accepted_on")
            notes.append(f"accepted exception ({accepted.get('decision') or 'unrecorded'}, "
                         f"{by}{' ' + on if on else ''}): {weeks_note} — "
                         f"{accepted.get('note') or 'accepted on record'}")
        if trade_notes:
            notes.append("; ".join(trade_notes))
        if seed_week:
            notes.append(f"counted with {REGULAR_WEEKS - 1} of {REGULAR_WEEKS} weeks, week {SEED_WEEK} being the "
                         f"seed week the walk cannot plan: {', '.join(str(s) for s in sorted(seed_week))}")
        gates.append(_three_season_gate(
            "A4.in_season", "In-season trades (Week 1 → season end)", trade_series,
            (A4_SEASON_LO, A4_SEASON_HI), (ttr.get("lo"), ttr.get("hi")),
            f"{A4_SEASON_LO}–{A4_SEASON_HI} each season; mean {ttr.get('lo')}–{ttr.get('hi')}",
            missing_detail="the weekly league office has not run a full regular season",
            note="; ".join(notes), dropped=dropped_tr,
            observed_suffix=(f"(accepted exception, {accepted.get('decision') or 'unrecorded'})"
                             if accepted else "")))
    # A4.offseason is a gate on the 3-season mean inside the real observed range, each season at or above the
    # real observed minimum (JR, 2026-12-11, relayed by orchestrator-19 M-4455): the mean carries the upper
    # bound, so one season above the real high does not fail an in-range mean. A season is scored only when its
    # five-stage offseason engine left a receipt, so an engine that stopped early is named, never scored low.
    toff = (targets.get("trades") or {}).get("offseason") or {}
    off_series, off_gaps, dropped_off = {}, [], []
    for s, entry in (tr.get("by_season") or {}).items():
        dropped = _dropped_season(entry)
        if dropped:
            dropped_off.append(f"{s} ({dropped})")
            continue
        gap = offseason_shortfall(entry)
        if gap:
            off_gaps.append(f"{s} ({gap})")
            continue
        off_series[s] = entry.get("offseason", 0)
    off_lo, off_hi = toff.get("lo"), toff.get("hi")
    off_notes = []
    if off_gaps:
        off_notes.append("seasons the offseason engine did not run every stage for: " + ", ".join(off_gaps))
    # A window with no scored season still names why each season dropped and how far its engine got (M-4464
    # F2): the generic reason alone hides "2026 stopped at stage 3 of 5", which is the one fact a reader needs.
    off_missing = "no window season had all five offseason stages run"
    if not off_series and off_notes:
        off_missing = f"{off_missing}; {off_notes[0]}"
    gates.append(_three_season_gate(
        "A4.offseason", "Offseason trades (the offseason each season follows)", off_series,
        (off_lo, float("inf")), (off_lo, off_hi),
        f"at least {off_lo} each season; mean {off_lo}–{off_hi}",
        missing_detail=off_missing,
        note="; ".join(off_notes), dropped=dropped_off))

    # A5 players changing teams — three consecutive season pairs, each inside the published band
    tmv = (targets.get("team_movement") or {}).get("rate") or {}
    median = tmv.get("median") or 0.249
    mean_lo, mean_hi = median * (1 - RATE_TOL), median * (1 + RATE_TOL)
    per_lo, per_hi = tmv.get("lo") or mean_lo, tmv.get("hi") or mean_hi
    movement_series, small_cohorts = {}, []
    for mv in observed.get("movement_pairs") or []:
        if not mv or mv.get("rate") is None:
            continue
        if mv.get("eligible", 0) < MIN_MOVEMENT_PLAYERS:
            small_cohorts.append(f"{mv['from_season']}→{mv['to_season']} n={mv['eligible']}")
            continue
        movement_series[(mv["from_season"], mv["to_season"])] = mv["rate"]
    if not movement_series:
        detail = ("no consecutive simulated seasons with >= 8 games on both sides "
                  "(last in-season week team from depth_charts / player_stats, fallback player_seasons)")
        if small_cohorts:
            detail += (f"; the eligible cohort is below {MIN_MOVEMENT_PLAYERS} players ("
                       + ", ".join(small_cohorts) + ")")
        gates.append(Gate("A5", "Established players changing teams", "—",
                          f"mean ±{RATE_TOL:.0%} of {median:.1%}; each season {per_lo:.1%}–{per_hi:.1%}",
                          NOT_MEASURED, detail))
    else:
        gates.append(_three_season_gate(
            "A5", "Established players changing teams", movement_series,
            (per_lo, per_hi), (mean_lo, mean_hi),
            f"mean within ±{RATE_TOL:.0%} of {median:.1%}; each season {per_lo:.1%}–{per_hi:.1%}",
            fmt=lambda v: f"{v:.1%}",
            missing_detail=(f"the eligible cohort is below {MIN_MOVEMENT_PLAYERS} players"
                            + (f" ({', '.join(small_cohorts)})" if small_cohorts else ""))))

    # A5 by quality tier — report only (JR, 2026-12-01, M-3319). The aggregate gate above keeps its rule
    # exactly: this is the shape underneath it, so a league that churns its bench cannot read like one that
    # moves its top players. It is always REPORT_ONLY, never NOT MEASURED, so a database that cannot rank
    # players cannot change a verdict by leaving the evidence out.
    ttiers = (targets.get("team_movement") or {}).get("tiers") or {}
    real_shape = ttiers.get("shape") or {}       # the real per-pair tables are in decision_targets.json
    real_top_median = ((real_shape.get("top") or {}).get("median"))
    # the real side's own cut points, so the OVR ranges in this report sit beside wAV ones where a reader
    # can see them: the median of the lowest wAV that still made each tier across the real pairs
    real_cuts = {}
    for table in (ttiers.get("by_pair") or {}).values():
        for tier in table.get("tiers") or []:
            if tier.get("quality_lo") is not None:
                real_cuts.setdefault(tier["label"], []).append(tier["quality_lo"])
    real_cuts = {label: D.band(vals).get("median") for label, vals in real_cuts.items()}
    shape_pairs, mu_tables = _build_tier_shape_rows(observed.get("movement_tiers") or [], real_shape)
    empty_shape_detail = (
        "this report predates the tier rows: it holds no movement_tiers, so the movers cannot be "
        "split by quality — rerun decision_compare against the database to measure them"
        if "movement_tiers" not in observed else
        "no consecutive simulated seasons with players rated in both (player_seasons.overall_rating "
        "and players.draft_round), so the movers cannot be split by quality"
    )
    gates.append(_tier_shape_gate(
        "A5.shape", "Established players changing teams, by quality tier (report only)",
        shape_pairs, real_top_median, empty_shape_detail,
        "the real side's share of ranked movers in each tier ±10 points",
    ))

    # FA-1 free-agency resolution (FREE_AGENCY_RESOLUTION_DIAGNOSIS.md §5, M-3349)
    fa_obs = observed.get("fa_resolution") or {}
    fa_acc_by_s = fa_obs.get("acceptance") or {}
    fa_acc_measured = [(s, e) for s, e in sorted(fa_acc_by_s.items())
                       if e.get("decided", 0) > 0 and e.get("obs_count", 0) > 0 and e.get("accepted", 0) > 0]
    total_decided = sum(e.get("decided", 0) for e in fa_acc_by_s.values())
    total_acc = sum(e.get("accepted", 0) for e in fa_acc_by_s.values())
    total_cross = sum(e.get("cross_team", 0) for e in fa_acc_by_s.values())
    total_same = sum(e.get("same_team", 0) for e in fa_acc_by_s.values())
    total_no_team = sum(e.get("had_no_team", 0) for e in fa_acc_by_s.values())
    total_no_obs = sum(e.get("no_obs", 0) for e in fa_acc_by_s.values())
    total_open_fa = sum(e.get("open_backlog", 0) for e in fa_acc_by_s.values())
    total_obs_rows = sum(e.get("obs_count", 0) for e in fa_acc_by_s.values())
    pooled_cross_share = round(total_cross / total_acc, 4) if (total_acc and total_obs_rows) else None
    pooled_prior_share = (round(total_cross / (total_cross + total_same), 4)
                          if (total_cross + total_same) and total_obs_rows else None)
    if fa_acc_measured:
        m_cross = sum(e["cross_team"] for _, e in fa_acc_measured)
        m_acc = sum(e["accepted"] for _, e in fa_acc_measured)
        m_share = m_cross / m_acc
        per_s = ", ".join(f"{s} {e['cross_team_share']:.1%}" for s, e in fa_acc_measured)
        fa1a_obs = f"{m_share:.1%} ({m_cross}/{m_acc}; {per_s})"
        fa1a_detail = (f"same team {total_same}, had no prior team {total_no_team}, "
                       f"{total_decided} decided offers")
        if total_open_fa:
            fa1a_detail += f"; {total_open_fa} OPEN backlog excluded"
    elif total_decided > 0 and total_obs_rows == 0:
        fa1a_obs = "—"
        fa1a_detail = "no relationship_roster_observations at tick < 26 to resolve prior teams"
    else:
        fa1a_obs = "—"
        fa1a_detail = ("no decided free-agency offers (status <> 'OPEN') in window"
                       + (f"; {total_open_fa} OPEN backlog excluded" if total_open_fa else ""))
    gates.append(Gate("FA-1a", "FA cross-team acceptance (report only)",
                      fa1a_obs, "— (report only; no real offer log)", REPORT_ONLY, fa1a_detail))

    fa_shape_pairs, fa_tables = _build_tier_shape_rows(fa_obs.get("tiers") or [], real_shape)
    fa_pooled_roles = D.pooled_strata(fa_tables, key="roles")
    fa_roles_measured = any(r.get("label") != "unrecorded" for r in fa_pooled_roles)
    fa_role_note = ("" if not fa_tables or fa_roles_measured
                    else "role axis: unmeasured (player_seasons.role is NULL)")
    fa1b_empty = ("no decided free-agency signings with tick < 26 prior observations and rated drafted players"
                  if fa_obs else "report predates FA-1 rows — rerun decision_compare against the database")
    gates.append(_tier_shape_gate(
        "FA-1b", "FA signings by quality tier (report only)",
        fa_shape_pairs, real_top_median, fa1b_empty,
        "the real side's share of ranked movers in each tier ±10 points (report only)",
        extra_detail=fa_role_note, unit="season(s)",
    ))

    fa_in_by_s = fa_obs.get("in_season") or {}
    tfa_c = targets.get("in_season_signings") or {}
    tfa_rate = tfa_c.get("rate") or {}
    has_pfr_target = bool(tfa_c.get("available") and tfa_rate.get("median") is not None)
    fa_c_series, fa_c_no_obs, fa_c_dropped = {}, [], []
    for s, entry in sorted(fa_in_by_s.items()):
        dropped = _dropped_season(entry)
        if dropped:
            # A thin or unplayed season was never measurable; it is not an observation-tick shortfall (M-4319 LOW-2).
            fa_c_dropped.append(f"{s} ({dropped})")
            continue
        if not entry.get("team_games"):
            fa_c_no_obs.append(f"{s} (no team_games)")
            continue
        reason = _fa1c_unmeasured_reason(entry)
        if reason:
            fa_c_no_obs.append(f"{s} ({reason})")
            continue
        if entry.get("per_team_game") is not None:
            fa_c_series[s] = entry["per_team_game"]
    tick_win = f"ticks {FA_IN_SEASON_MIN_TICK}–{FA_IN_SEASON_MAX_TICK}"
    fa1c_note = (
        f"seasons with too few or gapped in-season roster observation ticks (need ≥ {FA_IN_SEASON_MIN_TICKS} of "
        f"{FA_IN_SEASON_MAX_TICK} in {tick_win}, start tick ≤ {FA_IN_SEASON_MAX_START_TICK}, "
        f"max gap ≤ {FA_IN_SEASON_MAX_GAP}, and end tick ≥ {FA_IN_SEASON_MIN_END_TICK} when playoffs played; "
        f"NOT MEASURED): " + ", ".join(fa_c_no_obs)
        if fa_c_no_obs else ""
    )
    if not has_pfr_target:
        fa1c_obs = _series_observed(fa_c_series, lambda v: f"{v:.4f}") if fa_c_series else "—"
        if fa_c_series:
            fa1c_detail = "PFR transaction logs not cached in data/history/.cache/ or data/tuning/ (report only)"
        elif fa_c_no_obs:
            fa1c_detail = f"insufficient in-season roster observations ({tick_win}); PFR transaction logs not cached"
        else:
            fa1c_detail = f"no simulated season with in-season roster observations ({tick_win}); PFR transaction logs not cached"
        if fa1c_note:
            fa1c_detail += "; " + fa1c_note
        if fa_c_dropped:
            fa1c_detail += "; " + _dropped_note(fa_c_dropped)
        gates.append(Gate("FA-1c", "In-season signings per team-game (report only)",
                          fa1c_obs, "— (report only; PFR transactions not cached)",
                          REPORT_ONLY, fa1c_detail))
    else:
        fa1c_med = tfa_rate["median"]
        fa1c_mean_lo, fa1c_mean_hi = fa1c_med * (1 - RATE_TOL), fa1c_med * (1 + RATE_TOL)
        fa1c_per_lo = tfa_rate.get("lo") if tfa_rate.get("lo") is not None else fa1c_mean_lo
        fa1c_per_hi = tfa_rate.get("hi") if tfa_rate.get("hi") is not None else fa1c_mean_hi
        fa1c_missing = (
            fa1c_note if fa_c_no_obs
            else f"no simulated season has in-season roster observations ({tick_win})"
        )
        gates.append(_three_season_gate(
            "FA-1c", "In-season signings per team-game", fa_c_series,
            (fa1c_per_lo, fa1c_per_hi), (fa1c_mean_lo, fa1c_mean_hi),
            f"mean within ±{RATE_TOL:.0%} of {fa1c_med:.4f}; each season {fa1c_per_lo:.4f}–{fa1c_per_hi:.4f}",
            fmt=lambda v: f"{v:.4f}",
            missing_detail=fa1c_missing,
            note=fa1c_note, dropped=fa_c_dropped,
        ))

    # A6 draft by round
    dbr = observed["draft_by_round"]
    tdbr = targets.get("draft_by_round") or {}
    measured = []
    for r in range(1, 8):
        tgt = (tdbr.get(str(r)) or {}).get("share_started_2plus")
        obs = (dbr.get(str(r)) or {})
        if tgt is None:
            continue
        if "share_started_2plus" not in obs or obs.get("n", 0) < MIN_COHORT:
            gates.append(Gate(f"A6.round{r}", f"Draft round {r}: 2+ started seasons", "—",
                              f"{tgt:.0%} ± {SHARE_TOL:.0%}", NOT_MEASURED,
                              "no linked drafted class with 2+ seasons in this database (a started season is "
                              f"{STARTED_SEASON_WEEKS}+ games started at the player's own position, in a week "
                              "his team played)"))
            continue
        gate = _share_gate(f"A6.round{r}", f"Draft round {r}: 2+ started seasons",
                           obs["share_started_2plus"], tgt, f"n={obs['n']}")
        gates.append(gate)
        measured.append((r, obs["share_started_2plus"]))
    if len(measured) >= 2:
        drops = all(measured[i][1] >= measured[i + 1][1] - 1e-9 for i in range(len(measured) - 1))
        gates.append(Gate("A6.monotonic", "Draft rounds decline monotonically",
                          " → ".join(f"R{r} {v:.0%}" for r, v in measured), "non-increasing",
                          PASS if drops else FAIL, ""))
    else:
        gates.append(Gate("A6.monotonic", "Draft rounds decline monotonically", "—", "non-increasing",
                          NOT_MEASURED, "fewer than two measured rounds"))

    # A7 rookie usage
    ru = observed["rookie_usage"]
    tru = targets.get("rookie_usage") or {}
    if ru.get("n", 0) < MIN_COHORT:
        for key, title, target in (
                ("median_games", "Rookie games (median)",
                 f"{tru.get('median_games')} ± {ROOKIE_MEDIAN_TOL:g}"),
                ("share_8plus", "Rookies with 8+ games",
                 f"{_pct(tru.get('share_8plus'))} ± {SHARE_TOL:.0%}"),
                ("share_12plus", "Rookies with 12+ games",
                 f"{_pct(tru.get('share_12plus'))} ± {SHARE_TOL:.0%}")):
            gates.append(Gate(f"A7.{key}", title, "—", target, NOT_MEASURED,
                              "no linked drafted skill rookies in this database"))
    else:
        gates.append(Gate("A7.median_games", "Rookie games (median)", f"{ru['median_games']:g}",
                          f"{tru.get('median_games')} ± {ROOKIE_MEDIAN_TOL:g}",
                          PASS if abs(ru["median_games"] - tru["median_games"]) <= ROOKIE_MEDIAN_TOL
                          else FAIL, f"n={ru['n']}"))
        gates.append(_share_gate("A7.share_8plus", "Rookies with 8+ games", ru["share_8plus"],
                                 tru.get("share_8plus"), f"n={ru['n']}"))
        gates.append(_share_gate("A7.share_12plus", "Rookies with 12+ games", ru["share_12plus"],
                                 tru.get("share_12plus"), f"n={ru['n']}"))

    # A7 companion (M-5047): meaningful usage on the same cohort. REPORT ONLY, reference only — the cached
    # nflverse history carries no per-rookie snap counts or games started, so there is no real baseline,
    # no target band and no verdict, and these rows never change an A7 verdict or the overall verdict.
    ru_comp = observed.get("rookie_usage_companion") or {}
    if ru_comp.get("n"):
        n_comp = ru_comp["n"]
        threshold = ru_comp.get("games_threshold", ROOKIE_MEANINGFUL_DOWNS)
        no_real = "— (Mu-side reference only; no real baseline)"
        gates.append(Gate(
            "A7.meaningful_games",
            f"Rookie games with {threshold}+ downs (report only)",
            f"8+ {ru_comp['share_meaningful_8plus']:.1%} · 12+ "
            f"{ru_comp['share_meaningful_12plus']:.1%} · mean {ru_comp['meaningful_games_mean']:.2f} "
            f"(n={n_comp})",
            no_real, REPORT_ONLY,
            f"completed regular-season games with downs_played >= {threshold}; threshold sits above the "
            "deep/token range and below the diagnosis' backup-band median 15.6 downs/game "
            f"({ru_comp['n_meaningful_8plus']}/{n_comp} with 8+, "
            f"{ru_comp['n_meaningful_12plus']}/{n_comp} with 12+; per-game table missing for "
            f"{ru_comp.get('n_with_games_without_per_game', 0)} rookies with games)"))
        gates.append(Gate(
            "A7.games_started", "Rookie games started (report only)",
            f"mean {ru_comp['mean_games_started']:.2f} · started {ru_comp['share_started']:.1%} · 8+ starts "
            f"{ru_comp['share_started_8plus']:.1%} (n={n_comp})",
            no_real, REPORT_ONLY,
            f"season_stat_general.games_started (Madden GAMESSTARTED), mean over all {n_comp} rookies "
            f"including zero-game; {ru_comp['n_started']}/{n_comp} started at least once, "
            f"{ru_comp['n_started_8plus']}/{n_comp} started 8+"))
        mean_dpg = ru_comp.get("mean_downs_per_game")
        gates.append(Gate(
            "A7.mean_downs_per_game", "Rookie mean downs per game (report only)",
            (f"{mean_dpg:.2f} (n={ru_comp.get('n_with_games', 0)} with games)"
             if mean_dpg is not None else "— (no rookie played a game)"),
            no_real, REPORT_ONLY,
            "mean of season_stat_general.downs_played / games_played over the "
            f"{ru_comp.get('n_with_games', 0)} rookies with at least one game; zero-game rookies excluded"))
        low_n = ru_comp.get("games_12plus_under_100_downs_n", 0)
        g12_n = ru_comp.get("games_12plus_n", 0)
        low_share = ru_comp.get("share_12plus_under_100_downs")
        gates.append(Gate(
            "A7.share_12plus_under_100_downs",
            "Rookies with 12+ games and <100 season downs (report only)",
            (f"{low_share:.1%} ({low_n}/{g12_n})" if low_share is not None
             else "— (no rookie played 12+ games)"),
            no_real, REPORT_ONLY,
            "share of A7's 12+ game rookies with regular-season downs_played below "
            f"{ru_comp.get('low_downs_cutoff', ROOKIE_LOW_DOWNS_CUTOFF)} "
            "(season_stat_general.downs_played); some per-game rows are missing for short-appearance rookies"))

    verdicts = {g.verdict for g in gates}
    if FAIL in verdicts:
        overall = FAIL
    elif NOT_MEASURED in verdicts or INCOMPLETE in verdicts:
        overall = INCOMPLETE
    else:
        overall = PASS

    mu_pooled_roles = D.pooled_strata(mu_tables, key="roles")
    mu_roles_measured = any(r.get("label") != "unrecorded" for r in mu_pooled_roles)
    reference = {
        "career_length_all_players": cl.get("all_players") or {},
        "retirement_age_all_players": ra.get("all_players") or {},
        "careers_measured": cl.get("careers"),
        "retirements_measured": ra.get("n"),
        "all_trades": tr.get("all"),
        "proposals": tr.get("proposed"),
        "proposals_by_status": tr.get("by_status") or {},
        "player_inflow": inf,
        "rookie_usage_companion": ru_comp,
        "movement_tiers": {
            "pairs": shape_pairs,
            "rule": {key: ttiers.get(key) for key in
                     ("quality", "cohort", "tier_rule", "comparison_rule", "proxy_warning")},
            "mu_quality": ("mean of the pair's two player_seasons.overall_rating, over the drafted eligible "
                           "players (players.draft_round 1-7); team is each player's last in-season week "
                           "team (depth_charts / player_stats weeks 1-23, fallback player_seasons.team_id)"),
            "real_shape": ttiers.get("shape") or {},
            "real_cuts": real_cuts,
            "real_pooled": ttiers.get("pooled") or {},
            "mu_pooled_tiers": D.pooled_strata(mu_tables),
            "mu_pooled_coverage": D.pooled_strata(mu_tables, key="ranked", include=("unrated",)),
            "mu_pooled_roles": mu_pooled_roles,
            "mu_roles_measured": mu_roles_measured,
            "share_tol": D.MOVEMENT_TIER_SHARE_TOL,
            "min_movers": MIN_TIER_MOVERS,
            "small_cohort": [row["pair"] for row in shape_pairs if row["small_cohort"]],
            "small_movers": [row["pair"] for row in shape_pairs if row["small_movers"]],
        },
        "fa_resolution": {
            "acceptance_by_season": fa_acc_by_s,
            "acceptance_pooled": {
                "decided": total_decided,
                "accepted": total_acc,
                "cross_team": total_cross,
                "same_team": total_same,
                "had_no_team": total_no_team,
                "no_obs": total_no_obs,
                "open_backlog": total_open_fa,
                "cross_team_share": pooled_cross_share,
                "prior_team_cross_share": pooled_prior_share,
            },
            "tiers": fa_shape_pairs,
            "mu_pooled_tiers": D.pooled_strata(fa_tables),
            "mu_pooled_coverage": D.pooled_strata(fa_tables, key="ranked", include=("unrated",)),
            "mu_pooled_roles": fa_pooled_roles,
            "mu_roles_measured": fa_roles_measured,
            "in_season_by_season": fa_in_by_s,
            "pfr_target_available": has_pfr_target,
        },
    }
    return DecisionReport(season=season, gates=gates, meta=meta, reference=reference, overall=overall)


# ------------------------------------------------------------------ report

def _mark(verdict):
    return {PASS: "✓", FAIL: "✗", NOT_MEASURED: "—", INCOMPLETE: "◐", REPORT_ONLY: "·"}.get(verdict, "?")


def format_report(report):
    seasons = report.meta.get("target_seasons") or []
    band = f"{seasons[0]}–{seasons[-1]}" if seasons else "target"
    c = report.counts()
    lines = [f"# Decision comparison: season {report.season}", ""]
    lines.append(f"- Real-NFL targets: {band} (`engines/tuning/decision_targets.py`). "
                 f"Gates: `docs/reference/TUNING_ACCEPTANCE_THRESHOLDS.md` §1–§2.")
    lines.append(f"- **Verdict: {report.overall}** — {c[PASS]} pass, {c[FAIL]} fail, "
                 f"{c[INCOMPLETE]} incomplete, {c[NOT_MEASURED]} not measured.")
    if report.overall == INCOMPLETE:
        lines.append("- INCOMPLETE is not a pass: a gate with no data in Mu's output is a failure of coverage "
                     "(`TUNING_ACCEPTANCE_THRESHOLDS.md` §1, no silent pass). The reasons are below.")
    lines += ["", "## Gates (§2, decided)", "",
              "| gate | observed | real target | verdict |", "|---|---|---|---|"]
    for g in report.gates:
        lines.append(f"| {g.code} · {g.title} | {g.observed} | {g.target} | {_mark(g.verdict)} {g.verdict} |")

    ru_comp = report.reference.get("rookie_usage_companion") or {}
    if ru_comp.get("n"):
        threshold = ru_comp.get("games_threshold", ROOKIE_MEANINGFUL_DOWNS)
        lines += ["", "## A7 companion: meaningful usage (report only, Mu-side)", "",
                  "The A7 gate above stays on `games_played` (any appearance). These rows read the same cohort "
                  "from `game_stat_general` and `season_stat_general`; they are **reference only**. The cached "
                  "nflverse history has no per-rookie snap counts or games started, so there is no real "
                  "baseline, no target band and no verdict, and nothing here can change A7 or the overall "
                  "verdict.", "",
                  f"- **Meaningful game:** a completed regular-season game with `downs_played >= {threshold}`. "
                  f"The diagnosis' deep band averaged 5.1 downs/game and its backup band 15.6, so {threshold} "
                  "sits above token/special-teams appearances and below the backup band.",
                  f"- **Cohort:** the A7 cohort (n={ru_comp['n']}); shares divide by the whole cohort "
                  f"(zero-game rookies included), mean downs per game divides by the "
                  f"{ru_comp.get('n_with_games', 0)} rookies with at least one game.",
                  f"- **Caveat:** {ru_comp.get('n_with_games_without_per_game', 0)} rookies with games have no "
                  "regular-season per-game `game_stat_general` row (short appearances), so they count as zero "
                  "meaningful games; games started is Madden's `games_started`, not chart starter-weeks."]

    mt = report.reference.get("movement_tiers") or {}
    if mt.get("pairs"):
        rule, shape = mt.get("rule") or {}, mt.get("real_shape") or {}
        lines += ["", "## A5 by quality tier (report only)", "",
                  "The A5 row above is one number, and it stays the gate. Every eligible player who changed "
                  "team counts the same in it, so a league that churns its bench scores like one that moves "
                  "its top players. These rows split **the same eligible cohort** by quality. Nothing here is "
                  "scored, and nothing here can change the A5 verdict.", "",
                  f"- **Real quality:** {rule.get('quality')}. The real side has no Madden OVR, so its tier "
                  "is Pro Football Reference AV, not an OVR — different scale, different meaning, and this "
                  "table does not pretend otherwise.",
                  f"- **Mu quality:** {mt.get('mu_quality')}.",
                  f"- **Tiers:** {rule.get('tier_rule')}",
                  f"- **Comparison rule:** {rule.get('comparison_rule')}. Real pairs run 2015→2025 and a "
                  "simulated league's run somewhere else, so a Mu pair is read against the **real shape's "
                  "per-tier band and median**, not against a real year with the same number.",
                  f"- **Proxy warning:** {rule.get('proxy_warning')}",
                  f"- **Cohort:** {rule.get('cohort')}"]
        if shape.get("top"):
            tol_pts = int(round(D.MOVEMENT_TIER_SHARE_TOL * 100))
            lines += ["", f"A good result is a top-tier **share of ranked movers** within ±"
                      f"{tol_pts} points of the real median ({shape['top']['median']:.0%}), "
                      f"inside the real per-pair band of {shape['top']['lo']:.0%}–{shape['top']['hi']:.0%} — "
                      "because the real league moves its top third at close to its one-third share of the "
                      "ranked cohort. A **false pass** is the aggregate inside its band while the top third's "
                      "share of ranked movers falls away from the real side (bench-only churn, stars pinned) "
                      "or rises above it (stars churned): both meet the aggregate and only this table shows "
                      "them."]
        lines += ["", "| pair | tier | OVR range | eligible | moved | rate | share of cohort | "
                  "share of movers |", "|---|---|---:|---:|---:|---:|---:|---:|"]
        has_tie_overlap = False
        for row in mt["pairs"]:
            mu = row["mu"]
            mu_tiers = mu.get("tiers") or []
            for idx in range(len(mu_tiers) - 1):
                if mu_tiers[idx].get("quality_lo") == mu_tiers[idx + 1].get("quality_hi"):
                    has_tie_overlap = True
            for tier in mu_tiers:
                q = [tier.get("quality_lo"), tier.get("quality_hi")]
                lines.append(
                    f"| {row['pair']} | {tier['label']} | {_q(q)} | {tier['eligible']} | "
                    f"{tier['moved']} | {_pct(tier['rate'])} | {_pct(tier.get('share_of_cohort'))} | "
                    f"{_pct(tier.get('share_of_movers'))} |")
            if (mu.get("unrated") or {}).get("eligible"):
                u = mu["unrated"]
                lines.append(f"| {row['pair']} | unrated | no draft round or no rating | {u['eligible']} | "
                             f"{u['moved']} | {_pct(u['rate'])} | {_pct(u['share_of_cohort'])} | "
                             f"{_pct(u['share_of_movers'])} |")
        lines += ["", "*Tier shares (`top`, `middle`, `bench`) divide by the ranked cohort/movers "
                  "(`tier.moved / ranked.moved`); `unrated` divides by the whole eligible cohort/movers.*"]
        if has_tie_overlap:
            lines.append("*Note: equal-mass thirds split tied OVR values deterministically by player id, so "
                         "adjacent tier OVR ranges can overlap at a cut boundary.*")
        if shape:
            lines += ["", "The real yardstick, per tier (2015–2025): the wAV floor each tier began at (the "
                      "median of the lowest career AV that still made it), its share of the cohort, the "
                      "per-pair band and median of its share of ranked movers, and the pooled share (`unrated` "
                      "shows its share of the total eligible cohort and total movers). Read the wAV "
                      "floor against the OVR range above: they are not the same scale and this table does "
                      "not claim they are. The real side's own per-pair counts are in "
                      "`data/tuning/decision_targets.md` (and its JSON).", "",
                      "| tier | real wAV floor | real cohort share | real per-pair band | real median | "
                      "real pooled |", "|---|---:|---:|---|---:|---:|"]
            real_pooled = mt.get("real_pooled") or {}
            pooled = {row["label"]: row for row in real_pooled.get("tiers") or []}
            coverage = {row["label"]: row for row in real_pooled.get("coverage") or []}
            for label in ("top", "middle", "bench", "unrated"):
                band = shape.get(label) or {}
                pool = (coverage.get(label) if label == D.UNRATED and D.UNRATED in coverage
                        else pooled.get(label)) or {}
                if not band and not pool:
                    continue
                span = (f"{_pct(band.get('lo'))}–{_pct(band.get('hi'))}"
                        if band.get("lo") is not None else "—")
                floor = mt.get("real_cuts") or {}
                cut = f"{floor[label]:g}" if floor.get(label) is not None else "—"
                lines.append(f"| {label} | {cut} | {_pct(pool.get('share_of_cohort'))} | {span} | "
                             f"{_pct(band.get('median'))} | {_pct(pool.get('share_of_movers'))} |")
        lines += ["", "Reading, pair by pair (Mu's top third against the real median):", ""]
        for row in mt["pairs"]:
            top = row["tiers"][0] if row["tiers"] else {}
            ranked_moved = row.get("ranked_moved")
            ranked_elig = row.get("ranked_eligible")
            small = (" — **small cohort**: fewer than " + str(MIN_MOVEMENT_PLAYERS) +
                     " eligible, read as noise") if row.get("small_cohort") else ""
            if not row["tiers"]:
                lines.append(f"- **{row['pair']}**: {row['reading']}{small}")
            elif ranked_moved == 0:
                lines.append(f"- **{row['pair']}**: {row['reading']} — 0 of {ranked_elig} ranked players "
                             f"moved{small}")
            else:
                lines.append(f"- **{row['pair']}**: {row['reading']} — the top third supplied "
                             f"{top.get('mu_moved', 0)}/{ranked_moved} ranked movers "
                             f"({_pct(top.get('mu_share'))}) against a real median of "
                             f"{_pct(top.get('real_median'))}{small}")
        pooled_roles = mt.get("mu_pooled_roles") or []
        if pooled_roles:
            roles_measured = mt.get("mu_roles_measured")
            if roles_measured is None:
                roles_measured = any(r.get("label") != "unrecorded" for r in pooled_roles)
            lines += ["", "### Mu's own second axis: the roster role", ""]
            if not roles_measured:
                lines.append("role axis: not measured (`player_seasons.role` is NULL across these seasons).")
            else:
                lines += ["`player_seasons.role` is an observed class, not a percentile, so its groups are "
                          "unequal; it is reported beside the tiers, over every pair in the window.", "",
                          "| role | eligible | moved | rate | share of cohort | share of movers |",
                          "|---|---:|---:|---:|---:|---:|"]
                for row in pooled_roles:
                    lines.append(f"| {row['label']} | {row['eligible']} | {row['moved']} | {_pct(row['rate'])} | "
                                 f"{_pct(row['share_of_cohort'])} | {_pct(row['share_of_movers'])} |")
        pooled_honours = (mt.get("real_pooled") or {}).get("honours") or []
        if pooled_honours:
            lines += ["", "### The real side's own second axis: Pro Bowl honours", "",
                      "Pooled over the real 2015–2025 pairs. An honours count is an observed class too, so its "
                      "groups are unequal; `draft_picks.csv` covers drafted players only, which is why an "
                      "undrafted Pro Bowler is missed.", "",
                      "| honours | eligible | moved | rate | share of cohort | share of movers |",
                      "|---|---:|---:|---:|---:|---:|"]
            for row in pooled_honours:
                lines.append(f"| {row['label']} | {row['eligible']} | {row['moved']} | {_pct(row['rate'])} | "
                             f"{_pct(row['share_of_cohort'])} | {_pct(row['share_of_movers'])} |")

    fa = report.reference.get("fa_resolution") or {}
    acc_by_s = {s: e for s, e in (fa.get("acceptance_by_season") or {}).items()
                if e.get("decided", 0) or e.get("open_backlog", 0)}
    fa_tiers = fa.get("tiers") or []
    fa_in_s = {s: e for s, e in (fa.get("in_season_by_season") or {}).items()
               if e.get("completed_games", 0) or e.get("ticks_observed", 0)
               or e.get("decided", 0) or e.get("open_backlog", 0)}
    if acc_by_s or fa_tiers or fa_in_s:
        lines += ["", "## FA-1: Free-agency resolution", "",
                  "FA-1a/FA-1b read decided offseason offers only (`status <> 'OPEN'`), joining against each "
                  "player's last `relationship_roster_observations` row at `tick < 26`; FA-1c counts in-season "
                  "active-roster pickups (`NULL`/absent to active Roster plus cross-team PracticeSquad poaches; "
                  "PracticeSquad additions and same-team promotions excluded) across "
                  f"consecutive `relationship_roster_observations` ticks {FA_IN_SEASON_MIN_TICK}–{FA_IN_SEASON_MAX_TICK}."]
        if acc_by_s:
            lines += ["", "### FA-1a Cross-team acceptance", "",
                      "| season | decided | accepted | cross-team | same-team | had no team | OPEN excluded | "
                      "cross-team share | prior-team cross share |",
                      "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
            for s in sorted(acc_by_s):
                e = acc_by_s[s]
                lines.append(
                    f"| {s} | {e.get('decided', 0)} | {e.get('accepted', 0)} | {e.get('cross_team', 0)} | "
                    f"{e.get('same_team', 0)} | {e.get('had_no_team', 0)} | {e.get('open_backlog', 0)} | "
                    f"{_pct(e.get('cross_team_share'))} | {_pct(e.get('prior_team_cross_share'))} |"
                )
        if fa_tiers:
            lines += ["", "### FA-1b Signings by quality tier (report only)", "",
                      "| season | tier | OVR range | eligible | moved | rate | share of cohort | share of movers |",
                      "|---|---|---:|---:|---:|---:|---:|---:|"]
            fa_tie_overlap = False
            for row in fa_tiers:
                mu = row["mu"]
                mu_tiers = mu.get("tiers") or []
                for idx in range(len(mu_tiers) - 1):
                    if mu_tiers[idx].get("quality_lo") == mu_tiers[idx + 1].get("quality_hi"):
                        fa_tie_overlap = True
                for tier in mu_tiers:
                    q = [tier.get("quality_lo"), tier.get("quality_hi")]
                    lines.append(
                        f"| {row['pair']} | {tier['label']} | {_q(q)} | {tier['eligible']} | "
                        f"{tier['moved']} | {_pct(tier['rate'])} | {_pct(tier.get('share_of_cohort'))} | "
                        f"{_pct(tier.get('share_of_movers'))} |"
                    )
                if (mu.get("unrated") or {}).get("eligible"):
                    u = mu["unrated"]
                    lines.append(
                        f"| {row['pair']} | unrated | no draft round or no rating | {u['eligible']} | "
                        f"{u['moved']} | {_pct(u['rate'])} | {_pct(u['share_of_cohort'])} | "
                        f"{_pct(u['share_of_movers'])} |"
                    )
            if fa_tie_overlap:
                lines += ["", "*Note: equal-mass thirds split tied OVR values deterministically by player id, "
                              "so adjacent tier OVR ranges can overlap at a cut boundary.*"]
            lines += ["", "Reading, season by season (FA-1b top third against the real A5 shape median):", ""]
            for row in fa_tiers:
                top = row["tiers"][0] if row["tiers"] else {}
                ranked_moved = row.get("ranked_moved") or 0
                ranked_elig = row.get("ranked_eligible") or 0
                if not row["tiers"]:
                    lines.append(f"- **{row['pair']}**: {row['reading']}")
                elif ranked_moved == 0:
                    lines.append(f"- **{row['pair']}**: {row['reading']} — 0 of {ranked_elig} ranked players moved")
                else:
                    lines.append(f"- **{row['pair']}**: {row['reading']} — top third supplied "
                                 f"{top.get('mu_moved', 0)}/{ranked_moved} ranked movers "
                                 f"({_pct(top.get('mu_share'))}) vs real median {_pct(top.get('real_median'))}")
            fa_roles = fa.get("mu_pooled_roles") or []
            if fa_roles:
                lines += ["", "#### FA-1b roster role axis", ""]
                if not fa.get("mu_roles_measured"):
                    lines.append("role axis: unmeasured (`player_seasons.role` is NULL across these seasons).")
                else:
                    lines += ["| role | eligible | moved | rate | share of cohort | share of movers |",
                              "|---|---:|---:|---:|---:|---:|"]
                    for row in fa_roles:
                        lines.append(
                            f"| {row['label']} | {row['eligible']} | {row['moved']} | {_pct(row['rate'])} | "
                            f"{_pct(row['share_of_cohort'])} | {_pct(row['share_of_movers'])} |"
                        )
        if fa_in_s:
            lines += ["", "### FA-1c In-season signings per team-game", "",
                      "Counts players whose `team_id` goes from NULL or absent to an active Roster spot, "
                      "cross-team PracticeSquad-to-active-Roster poaches, and within-tick active-roster waiver "
                      "claims (PracticeSquad additions, same-team promotions, game-day elevations, and trades "
                      "excluded) between consecutive `relationship_roster_observations` ticks "
                      f"{FA_IN_SEASON_MIN_TICK}–{FA_IN_SEASON_MAX_TICK} "
                      "(both Mu-driven and Madden-driven active-roster pickups).", "",
                      "| season | signings | obs ticks | completed games | team-games | per team-game |",
                      "|---|---:|---:|---:|---:|---:|"]
            no_obs_seasons = []
            for s in sorted(fa_in_s):
                e = fa_in_s[s]
                ticks_obs = int(e.get("ticks_observed") or 0)
                reason = _fa1c_unmeasured_reason(e)
                if reason:
                    no_obs_seasons.append(f"{s} ({reason})")
                ptg = f"{e['per_team_game']:.4f}" if e.get("per_team_game") is not None else "—"
                lines.append(
                    f"| {s} | {e.get('signings', 0)} | {ticks_obs} | {e.get('completed_games', 0)} | "
                    f"{e.get('team_games', 0)} | {ptg} |"
                )
            if no_obs_seasons:
                lines += ["", "*Seasons with incomplete in-season observation coverage (NOT MEASURED): "
                              + ", ".join(no_obs_seasons) + ".*"]
            if not fa.get("pfr_target_available"):
                lines += ["", "*Real-NFL PFR transaction baseline not cached on disk; FA-1c stays REPORT ONLY.*"]

    reasons = [g for g in report.gates if g.verdict in (NOT_MEASURED, INCOMPLETE) and g.detail]
    if reasons:
        lines += ["", "## Not measured, and why", ""]
        lines += [f"- **{g.code}** {g.title}: {g.detail}" for g in reasons]

    # A gate that scored can still carry a caveat that must stay visible (a week counted on projections alone,
    # or JR's recorded acceptance of a shortfall, M-4449). Only the gates not already printed above.
    caveats = [g for g in report.gates if g.verdict == PASS and g.detail]
    if caveats:
        lines += ["", "## Caveats on scored gates", ""]
        lines += [f"- **{g.code}** {g.title}: {g.detail}" for g in caveats]

    ref = report.reference
    if ref.get("player_inflow"):
        inf = ref["player_inflow"]
        if inf.get("seed"):
            lines += ["", "## Player inflow (P3-06a, report only)", "",
                      f"Season {report.season} is the league's **initial load** ({inf['newcomers']} players "
                      "signed or played), not an inflow season; the measurement starts with the next "
                      "season's class."]
        else:
            bound = (f"roster bound {inf['bound']:.2f} seasons on {inf['roster_slots']} signed-or-played rows "
                     f"({inf['bound_53']:.2f} at 32 x 53)" if inf.get("bound") is not None
                     else f"roster bound {inf['bound_53']:.2f} at 32 x 53")
            if inf.get("drafted") is not None:
                split = (f"{inf['drafted']} drafted, {inf['undrafted']} undrafted "
                         f"(split {inf['split_source']}; class {inf['class_size']}, picks {inf['picks']})")
            else:
                split = (f"the draft split is **unknown** ({inf['split_source']}): {inf['picks']} pick "
                         f"slots for {inf['rookies']} rookies (class {inf['class_size']})")
            lines += ["", "## Player inflow (P3-06a, report only)", "",
                      f"**{inf['newcomers']} players entered the league in season {report.season}**: "
                      f"{split}, {inf['veteran_newcomers']} veterans first seen that season.",
                      f"{bound}. This is the arithmetic that bounds A1, not a gate: career length is "
                      "roster slots / entrants, so the drafted cohort's 5-6 season median needs this inflow "
                      "to leave room for it."]

    if ref.get("career_length_all_players"):
        lines += ["", "## Reference, not gated (all-players cohort)", "",
                  "The decided career-length and retirement-age gates use the **drafted** cohort. The "
                  "all-players column is the published floor (`TUNING_ACCEPTANCE_THRESHOLDS.md` §0.2).", "",
                  "| group | career length (median, n) | retirement age (median, n) |", "|---|---:|---:|"]
        all_cl = ref.get("career_length_all_players") or {}
        all_ra = ref.get("retirement_age_all_players") or {}
        for grp in D.GROUP_ORDER:
            a, b = all_cl.get(grp) or {}, all_ra.get(grp) or {}
            if "median" not in a and "median" not in b:
                continue
            ca = f"{a['median']:.1f} ({a['n']})" if "median" in a else "—"
            cb = f"{b['median']:.1f} ({b['n']})" if "median" in b else "—"
            lines.append(f"| {grp} | {ca} | {cb} |")

    d = report.meta.get("data") or {}
    if d:
        lines += ["", "## What the run held", "",
                  "| item | count |", "|---|---:|"]
        for key, label in (("completed_games", "completed games in the season"),
                           ("regular_weeks_run", "regular-season weeks the league office ran"),
                           ("player_season_rows", "player_seasons rows for the season"),
                           ("retirements", "retirements up to the season"),
                           ("transitions", "player_season_transitions rows for the next season"),
                           ("proposals", "gm_trade_proposals rows for the season"),
                           ("picks_numbered", "coming-draft picks with an overall number"),
                           ("prospects_linked", "draft prospects linked to a player")):
            if key in d:
                lines.append(f"| {label} | {d[key]:,} |")
        if d.get("regular_weeks_run", 0) < REGULAR_WEEKS:
            lines += ["", f"These gates read the weekly league office's own `REGULAR_WEEK` writes, and two "
                      f"things leave that record short: a season can be counted with {REGULAR_WEEKS - 1} of "
                      f"{REGULAR_WEEKS} weeks, week {SEED_WEEK} being the seed week the walk cannot plan, and "
                      f"the gate needs three consecutive simulated seasons, so a window of fewer than "
                      f"{WINDOW_SEASONS} stays INCOMPLETE, never a pass (the gate's own line above says which "
                      f"applies)."]

    lines += ["", "## Not yet computable (`TUNING_ACCEPTANCE_THRESHOLDS.md` §4)", "",
              "Listed, not faked:", "", "| decision | why it matters | how to get it |", "|---|---|---|"]
    lines += [f"| {a} | {b} | {c} |" for a, b, c in NOT_YET_COMPUTABLE]

    lines += ["", "## Reported, not gated (§5)", "",
              "These look like targets but cannot tell you which engine to fix; they are reported only.", "",
              "| quantity | why it is not a gate |", "|---|---|"]
    lines += [f"| {a} | {b} |" for a, b in REPORTED_NOT_GATED]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ CLI

def default_out_dir(dsn):
    """data/tuning/seasons/<run>/ for a madden_tune_<run> database, else data/tuning."""
    try:
        from psycopg.conninfo import conninfo_to_dict
        db = (conninfo_to_dict(dsn).get("dbname") or "").lower()
    except Exception:                                   # noqa: BLE001 - a malformed DSN belongs to connect
        db = ""
    if db.startswith("madden_tune_"):
        return os.path.join(SEASONS_DIR, db[len("madden_tune_"):])
    return os.path.join(ROOT, "data", "tuning")


def _database_name(cur):
    """The database the connection is open on (`connection.info.dbname`), or None.

    The connection is the authority, never the DSN text (db/migrate.py's rule): a recorded acceptance is matched
    to the database the read actually came from.
    """
    try:
        return cur.connection.info.dbname
    except Exception:  # noqa: BLE001 - a fake or exposed cursor has no database name; no exception is applied
        return None


def run(dsn, season, *, targets_path=None, out_dir=None, connect=None, write=True):
    """Extract, score and (by default) write decisions_<season>.md/.json. Returns the written paths and report."""
    targets_path = targets_path or TARGETS_DEFAULT
    if not os.path.exists(targets_path):
        raise FileNotFoundError(f"no decision targets at {targets_path}: build them with "
                                "python3 -m engines.tuning.decision_targets")
    with open(targets_path, encoding="utf-8") as fh:
        targets = json.load(fh)
    connect = connect or connect_read_only
    with connect(dsn) as conn:
        cur = conn.cursor()
        rows = _fetch(cur, "SELECT current_season FROM league_state WHERE id = 1")
        league_season = rows[0][0] if rows else None
        database = _database_name(cur)
        observed = extract(cur, season, league_season)
    report = compare_decisions(observed, targets,
                               acceptance=read_acceptance_exceptions(), database=database)
    out = {"report": report, "observed": observed, "paths": {}}
    if write:
        out_dir = out_dir or default_out_dir(dsn)
        os.makedirs(out_dir, exist_ok=True)
        md_path = os.path.join(out_dir, f"decisions_{season}.md")
        json_path = os.path.join(out_dir, f"decisions_{season}.json")
        with open(md_path, "w", encoding="utf-8") as fh:
            fh.write(format_report(report))
        with open(json_path, "w", encoding="utf-8") as fh:
            json.dump({"report": report.as_dict(), "observed": observed}, fh, indent=1, default=str)
        out["paths"] = {"md": md_path, "json": json_path}
    return out


def connect_read_only(dsn):
    """A read-only session: the report may be pointed at any database and never writes to it."""
    import psycopg
    return psycopg.connect(dsn, options="-c default_transaction_read_only=on")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Score a tuning season's decisions against the real-NFL targets.")
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"),
                    help="a tuning database, e.g. host=localhost dbname=madden_tune_p2g user=postgres "
                         "password=postgres")
    ap.add_argument("--season", type=int, required=True, help="the season just played (a league year)")
    ap.add_argument("--targets", default=TARGETS_DEFAULT, help="decision targets JSON")
    ap.add_argument("--out-dir", help="default: beside the stat report for a madden_tune_* database")
    ap.add_argument("--json", action="store_true", help="print the JSON report instead of the markdown")
    ap.add_argument("--no-write", action="store_true", help="print only; write no files")
    args = ap.parse_args(argv)
    if not args.dsn:
        print("no --dsn and no DATABASE_URL", file=sys.stderr)
        return 2
    try:
        out = run(args.dsn, args.season, targets_path=args.targets, out_dir=args.out_dir,
                  write=not args.no_write)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 2
    except Exception as e:                          # noqa: BLE001 - a DSN that won't connect is a clean error
        try:
            import psycopg
            if isinstance(e, psycopg.Error):
                print(f"cannot read {args.dsn}: {e}", file=sys.stderr)
                return 3
        except ImportError:
            pass
        raise
    if args.json:
        print(json.dumps({"report": out["report"].as_dict(), "observed": out["observed"]},
                         indent=1, default=str))
    else:
        print(format_report(out["report"]), end="")
    if out["paths"]:
        print(f"\nwrote {out['paths']['md']}\nwrote {out['paths']['json']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
