"""
Offline progression fit (docs/done/MADDEN_PILOT_AND_TUNING_PLAN.md §2.4, S6).

  python3 -m engines.tuning.progression_fit <snapshot.json> [--seasons 5] [--budget 200] [--seed 0]
                                            [--out data/tuning/progression_fit.json] [--careers CSV] [--no-hold-shape]
                                            [--census]

Replays Project Mu's progression engine (engines/progression.py, its pure functions only: seed_player_ceiling,
compute_player_delta, upkeep_term, performance_term, simulated_performance, calibrate_league_term) over N seasons from a pc_save_reader snapshot league, scores the replayed league, and
searches the engine's module-level constants for a better score. It RECOMMENDS constants: it never writes
engines/progression.py (V2 core U7 owns that file). Patching is in memory, for one replay, and always restored.

replay(snapshot, seasons=5, params=None, seed=0, hold_shape=True, retain_players=False, fast_path=None,
       recompute_cut_line=False) -> league history
  League: every player on a real team (TeamIndex 0-31; not Draft, FreeAgent or Retired). OVR level only (the ratings
  layer, apply_ratings_progression, isn't replayed: the fit's targets are about OVR and careers).
  Each season, in the engine's own order (progression.run_simulation):
  1. Games (inputs the engine reads from the season just played), with seeded noise:
     - role: a team's best STARTER_SLOTS players per position group (by OVR) start;
     - games: starters get the snapshot's mean starter games of its last season, backups the backup mean (from
       GAMESPLAYED in season_stats; STARTER_GAMES / BACKUP_GAMES when the save has under ROLE_MIN_SAMPLE lines);
       in season 1 a player with his own last-season line keeps his own games; then +-1 noise;
     - missed time: with the snapshot's injured share (INJURY_SHARE when it has none) a player misses 1..10
       weeks; 8+ is IR.
  2. Performance: season 1 ranks the snapshot's last-season production (progression.production on the season's
     lines, plus seeded noise) inside each position group where the save has at least PROD_MIN_PLAYERS distinct
     lines; everyone else, and every later season, gets progression.simulated_performance (OVR plus noise, with
     All-Pro bonuses).
  3. Exits (simple, shared with the engine as progression.shape_exits_and_rookies). Everyone older than RETIRE_AGE
     (RETIRE_AGE_KP for K and P) retires. The rest leave by a draw keyed on the replayed season and the fit's seed
     on a hazard of age and OVR:
       h = EXIT_BASE + EXIT_PER_YEAR x max(0, age - EXIT_AGE) + CUT_HAZARD if he has 1+ years pro and an OVR below
           his position group's CUT_QUANTILE at the start (the snapshot; a release; the line is fixed there),
     scaled by one factor a season so the expected exits equal the snapshot's rookie class size (the save's own
     yearly inflow; at least the forced retirements). So how many leave is Madden's, and who leaves (old, or
     overtaken) follows the progression.
  4. Progression for everyone who stays: age + 1 (as run_simulation), compute_player_delta with the games, IR and
     missed weeks above, performance_term and upkeep_term, and the league-shape terms (calibrate_league_term on
     every staying player and every rookie, the target unscaled, as the engine does) holding the start's
     90+ count and mean OVR (hold_shape; off with hold_shape=False). Dev traits keep their
     labels, as run_simulation (the engine has no dev lottery since the receipt-driven progression). Years pro + 1.
  5. Rookies: each leaver is replaced by a rookie of his position group on his team, cloned from the snapshot's own
     rookie class (players with years_pro 0: OVR +-1, position, age, dev), so the league keeps its size and mix.

  retain_players=True additionally keeps, in every replayed season, one "player_seasons" record per player on the
  roster at that season's top (leavers included: they were assigned games that season) and one "exits_detail" record
  per leaver (forced=True marks the age cliff, where the engine's exit hazard is None; release=True marks the
  released-below-the-cut-line term of the hazard, so the exits split into release / hazard / forced exactly as
  engines/progression.py exit_hazard composes them). A generated rookie's "source_id" is the reference player's pgid
  he was cloned from, so a cohort can count its distinct sources (a K/P cohort clones one or two players). These are
  the cohorts the long-horizon fit scores (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.1); the default False returns
  exactly the previous shape. Games/starters are assigned at the season top, exits are drawn after them, leavers do
  not progress, and rookies are created at the season's end with years_pro 0, so a generated rookie's entry_season
  is the first sim_s whose top-of-roster record carries him and an exited player's last season is the sim_s at
  whose top he was last recorded (career length = last - entry + 1). A snapshot-origin player's entry_season is
  first_replay_season - years_pro, an approximation: seasons missed before the snapshot are invisible, so those
  cohorts are flagged and are not the primary career cohort.

  recompute_cut_line=False keeps the snapshot's fixed release cut line (today's behaviour). True (the long search
  driver's setting) recomputes it inside the patched block from the replay's own starting roster at the patched
  P.CUT_QUANTILE, so CUT_QUANTILE is a live tunable instead of a no-op (S10, plan §2.7); at the engine's current
  quantile the recomputed line equals the snapshot's, so current constants replay identically (test: hash equal).

fit(snapshot, budget=200, seed=0, long_scorer=None) -> {params, score_before, score_after, detail, ...}
  A coordinate search over TUNABLES (each constant or tuple element with a step and bounds): try +step then -step,
  keep a change only when the score drops; after a pass with no gain every step halves (integer steps stay >= 1);
  stops when the budget (replays) is spent or no step is left. Score (lower is better, 0 = on every target), the
  mean of two halves:
  - league shape: each replayed season against the snapshot's start, per position group (QB RB REC OL FRONT DB K P,
    groups with 10+ players): OVR p10 / p50 / p90 (tolerance SHAPE_TOL_OVR), the 90+ count (10% of the start, at
    least 2) and mean age (0.5 years); error = |sim - start| / tolerance, averaged;
  - career arcs, from data/history/nfl_careers_through_2025.csv (career totals, first and last season). The file is
    a cross-section: 1,713 of its 1,886 careers are still going in 2025 (the players of the 2026 rosters), so year-
    to-year retention read from it is survivor-biased (96-98%) and isn't scored. Both targets use the players active
    in its last season, by years pro (k = last season - first season; age ~ 22 + k), bands YEARS_BANDS:
      years_share  career length so far: each band's share of the active players (tolerance YEARS_TOL); the
                   replay's is each season's league after the draft
      games_rel    games in the k-th year, as the difference of mean career games between active careers of k+1 and
                   k seasons (C(k+1) - C(k)), relative to the best band (the decay shape, not the level: the CSV only
                   has players with stat lines); tolerance GAMES_TOL. The replay's value is the mean games of players
                   who played, by years pro, relative to its best band.
Writes data/tuning/progression_fit.json (params, score before and after, per-target detail, the search history) and
data/tuning/progression_fit.md (the report). Cost: one replay is about 8 s a season on a full league with the
full-roster league term on (3,236 players, p2g), so --budget 200 --seasons 5 runs about two hours.

long_scorer (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.5/§2.7, Wave 2): an optional callable that takes the retained
replay history and returns the combined evaluation dict (progression_long.combined_score does: score, shape_error,
long_error, gates, penalised, detail). Supplied, the search minimises that combined score instead of the two-half
score above, every evaluation replays with retain_players=True, and the result keeps both halves (score_*_shape,
score_*_long, detail_*_long) beside the objective's own score_before/score_after. It is injectable so this module
never imports progression_long at import time (no circular import) and a search driver or a test can pass its own.
None (the default) is exactly today's behaviour: same score, same detail, same history entries, same return keys.
The long-horizon search driver evaluates candidates as a parallel batch from one incumbent, so its acceptance
order differs from this sequential greedy path and its scores are not bit-comparable (plan R11).
"""
import argparse
import contextlib
import csv
import datetime as dt
import json
import os
import random
import re
import sys
import time
from collections import Counter, defaultdict

from engines import progression as P
from engines.progression import CUT_QUANTILE
from engines.trade_value import fit_aging
from engines.tuning import compare as C
from engines.tuning import targets as T
from pipeline.load_save import DEV_TRAITS, POSITIONS

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT_DIR = os.path.join(ROOT, "data", "tuning")
DEFAULT_OUT = os.path.join(OUT_DIR, "progression_fit.json")
CAREERS_CSV = os.path.join(ROOT, "data", "history", "nfl_careers_through_2025.csv")

REAL_TEAMS = 32
NOT_ROSTERED = ("Draft", "FreeAgent", "Retired")
SEASON_GAMES = 17

# roles and games
STARTER_SLOTS = {"QB": 1, "RB": 1, "REC": 4, "OL": 5, "FRONT": 7, "DB": 4, "K": 1, "P": 1}
STARTER_GAMES, BACKUP_GAMES = 16.0, 8.0     # used when the snapshot has under ROLE_MIN_SAMPLE lines for a role
ROLE_MIN_SAMPLE = 30
INJURY_SHARE = 0.11                         # used when the snapshot has no injured player
MISSED_WEEKS = (1, 10)
IR_WEEKS = 8
PROD_MIN_PLAYERS = 8

# exits (shared with the engine: engines/progression.py owns the rules and the projection)

# scoring
SHAPE_GROUPS = ("QB", "RB", "REC", "OL", "FRONT", "DB", "K", "P")
SHAPE_MIN_PLAYERS = 10
SHAPE_TOL_OVR = 2.0
COUNT90_TOL_FRAC, COUNT90_TOL_MIN = 0.10, 2.0
AGE_TOL = 0.5
YEARS_BANDS = ((0, 0, "0"), (1, 2, "1-2"), (3, 5, "3-5"), (6, 99, "6+"))
YEARS_TOL = 0.03
GAMES_TOL = 0.10
SHAPE_WEIGHT, CAREER_WEIGHT = 0.5, 0.5

# The constants the fit may move: (name, step, lo, hi). Names are engines/progression.py module constants, with
# [i] / [i][j] for tuple elements. Integer constants keep integer values.
TUNABLES = (
    ("AGE_BAND_OFFSET[0]", 0.2, -2.0, 1.0),
    ("AGE_BAND_OFFSET[1]", 0.2, -2.0, 1.0),
    ("AGE_BAND_OFFSET[2]", 0.2, -2.0, 1.0),
    ("AGE_BAND_OFFSET[3]", 0.2, -2.0, 1.0),
    ("AGE_BAND_OFFSET[4]", 0.2, -2.0, 1.0),
    ("AGE_BAND_OFFSET[5]", 0.2, -2.0, 1.0),
    ("PERF_WEIGHT", 0.25, 0.0, 2.0),
    ("UPKEEP_K", 0.1, 0.0, 1.5),
    ("BAND_GROWTH_PER_SPREAD[0][1]", 0.1, 0.0, 1.0),
    ("BAND_GROWTH_PER_SPREAD[1][1]", 0.1, 0.0, 1.0),
    ("BAND_GROWTH_PER_SPREAD[2][1]", 0.1, 0.0, 1.0),
    ("BAND_GROWTH_PER_SPREAD[3][1]", 0.1, 0.0, 1.0),
    ("BAND_ROOM_FULL", 1.0, 1.0, 8.0),
    ("LEAGUE_TERM_WEIGHT[0][1]", 0.1, 0.0, 1.5),
    ("LEAGUE_TERM_WEIGHT[1][1]", 0.1, 0.0, 1.5),
    ("LEAGUE_TERM_WEIGHT[2][1]", 0.1, 0.0, 1.5),
    ("LEAGUE_TERM_OVR_WEIGHT[0][1]", 0.1, 0.0, 1.5),
    ("LEAGUE_TERM_OVR_WEIGHT[1][1]", 0.1, 0.0, 1.5),
    ("LEAGUE_TERM_OVR_WEIGHT[2][1]", 0.1, 0.0, 1.5),
    ("STAR_OVR", 1, 82, 92),
    ("STAR_MAX_AGE", 1, 28, 35),
    ("MAX_SEASON_CHANGE", 1, 4, 10),
)

# The long-horizon search's tunables (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.7, U6): today's 22 progression constants
# plus the 7 exit constants the shared exit step (engines/progression.py shape_exits_and_rookies) reads. The exit
# entries are recommendations for the calibration projection only: applying one would change how the replay (and the
# live engine's league-shape projection) draw exits, never a real retirement (plan S9). Same shape as TUNABLES:
# (name, step, lo, hi), integer constants keep integer values.
LONG_TUNABLES = TUNABLES + (
    ("RETIRE_AGE", 1, 35, 40),          # int: the age cliff (RETIRE_AGE_KP for K and P)
    ("RETIRE_AGE_KP", 1, 38, 45),
    ("CUT_QUANTILE", 0.02, 0.02, 0.25),  # the release line's quantile (needs recompute_cut_line, S10)
    ("CUT_HAZARD", 0.1, 0.1, 1.2),       # the extra hazard below the release line
    ("EXIT_BASE", 0.01, 0.01, 0.12),     # base hazard
    ("EXIT_PER_YEAR", 0.01, 0.0, 0.15),  # hazard per year past EXIT_AGE
    ("EXIT_AGE", 1, 26, 33),             # int: the age the per-year hazard starts
)

# Behaviour-preserving replay micro-optimisation (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.6 item 1): the league-term
# calibration asks for 169 (dev, star) term pairs per staying player-season and only those two terms vary, so the
# replay precomputes compute_player_delta's pre-clamp base once at (0, 0) and reproduces each candidate locally.
# False — or replay(..., fast_path=False) — forces the plain engine call; hold_shape=False always does.
FAST_PATH = True


# ---------- params: read and patch engines/progression.py constants (in memory only) ----------

_KEY_RE = re.compile(r"^([A-Z][A-Z0-9_]*)((?:\[\d+\])*)$")


def _parse_key(key):
    m = _KEY_RE.match(key)
    if not m:
        raise KeyError(f"not a progression constant: {key!r}")
    name, idx = m.group(1), [int(i) for i in re.findall(r"\[(\d+)\]", m.group(2))]
    if not hasattr(P, name) or callable(getattr(P, name)):
        raise KeyError(f"engines.progression has no constant {name}")
    return name, idx


def get_param(key):
    name, idx = _parse_key(key)
    v = getattr(P, name)
    for i in idx:
        v = v[i]
    return v


def _with(container, idx, value):
    if not idx:
        return value
    items = list(container)
    items[idx[0]] = _with(items[idx[0]], idx[1:], value)
    return type(container)(items) if isinstance(container, tuple) else items


def _typed(old, value):
    if isinstance(old, bool):
        return bool(value)
    if isinstance(old, int):
        return int(round(value))
    return float(value) if isinstance(old, (int, float)) else value


@contextlib.contextmanager
def patched(params=None):
    """Sets engines/progression.py constants for the block ({"PERF_WEIGHT": 0.8, "AGE_BAND_OFFSET[3]": -0.1}) and
    restores every original value afterwards, even on an error. Never writes the module file."""
    originals = {}
    try:
        for key, value in (params or {}).items():
            name, idx = _parse_key(key)
            if name not in originals:
                originals[name] = getattr(P, name)
            current = getattr(P, name)
            old = current
            for i in idx:
                old = old[i]
            setattr(P, name, _with(current, idx, _typed(old, value)))
        yield
    finally:
        for name, value in originals.items():
            setattr(P, name, value)


# ---------- the snapshot league ----------

def perf_group(position):
    return next((g for g, members in P.PERF_GROUPS.items() if position in members), None)


def _quantile(values, q):
    return T.percentile(values, q * 100)


def _replay_cut_line(players):
    """The release cut line from a roster's own OVRs, by the shared step's group (P.shape_group on the engine
    position), at the *patched* P.CUT_QUANTILE — read at call time, never the module import's CUT_QUANTILE, because
    patched() rewrites the engine constant inside a search. Same rule and helper as league_from_snapshot's line, so
    with the engine's current quantile it reproduces that line exactly (S10 fix; plan §2.7)."""
    by_group = defaultdict(list)
    for p in players:
        by_group[P.shape_group(p.get("engine_position") or p.get("position"))].append(p["ovr"])
    return {g: _quantile(v, P.CUT_QUANTILE) for g, v in by_group.items()}


def _last_year(snapshot):
    """The franchise year whose season lines feed season 1: the latest year with lines, not the current one while
    its regular season is still being played."""
    s = snapshot.get("season", {})
    counts = Counter()
    for p in snapshot.get("players", []):
        for y in {r.get("stats", {}).get("SEAS_YEAR") for r in p.get("season_stats") or []}:
            if y is not None:
                counts[y] += 1
    years = sorted((y for y, n in counts.items() if n >= 1), reverse=True)
    current = s.get("franchise_year")
    in_progress = s.get("week_type") in ("PreSeason", "RegularSeason")
    for y in years:
        if y == current and in_progress:
            continue
        return y
    return None


def _production(group, rows):
    line = C._player_line(rows)
    line["games_played"] = max((r.get("stats", {}).get("GAMESPLAYED") or 0) for r in rows)
    line = T._with_rates(line)
    return P.production(group, line)


def _draft_fact(value):
    """Madden's draft facts as the save reader normalizes them (pipeline/save_reader/pc_save_reader.mjs draftFacts):
    a round/pick of 0, missing or null is undrafted/unset -> None."""
    if value is None:
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _sample_mean(values):
    return round(sum(values) / len(values), 2) if values else None


def league_from_snapshot(snapshot):
    """The replay's starting league from a pc_save_reader snapshot (see the module docstring). Players and the
    reference rookie class keep Madden's draft facts (draft_round/draft_pick, None when undrafted), the input the
    long fit's A6/drafted cohorts need (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.1, S5).

    `games_sample` exposes the role-games sample the replay's assigned games come from (U8 MED-2): `n` players
    with a last-season line, split starter/backup, each with its own count, the sample's own mean and the mean the
    replay actually uses (the sample mean, or STARTER_GAMES/BACKUP_GAMES below ROLE_MIN_SAMPLE). Those means feed
    **every** season's assigned games, not only season 1, so the sample size is a caveat on every cohort that
    reads games (A1/A6/A7 and the spike). The games model itself is unchanged."""
    year = _last_year(snapshot)
    players, injured = [], 0
    for p in snapshot.get("players", []):
        team = p.get("team_index")
        if team is None or team >= REAL_TEAMS or p.get("status") in NOT_ROSTERED or p.get("overall") is None:
            continue
        pos = p.get("position")
        rows = [r for r in p.get("season_stats") or [] if r.get("stats", {}).get("SEAS_YEAR") == year]
        group = perf_group(pos) or "OTHER"
        games = max((r.get("stats", {}).get("GAMESPLAYED") or 0) for r in rows) if rows else None
        prod = _production(group, rows) if rows and group != "OTHER" else None
        injured += (p.get("injury") or {}).get("status") == "Injured"
        players.append({"pid": int(p["pgid"]), "team": team, "position": pos, "engine_position": POSITIONS.get(pos, pos),
                        "group": group, "age": int(p.get("age") or 25), "ovr": int(p["overall"]),
                        "dev": DEV_TRAITS.get(p.get("dev_trait") or "Normal", "Normal"),
                        "years_pro": int(p.get("years_pro") or 0), "last_games": games, "last_prod": prod,
                        "draft_round": _draft_fact(p.get("draft_round")),
                        "draft_pick": _draft_fact(p.get("draft_pick"))})
    players.sort(key=lambda x: x["pid"])
    starters = _starters(players)
    role = {"starter": [], "backup": []}
    for p in players:
        if p["last_games"] is not None:
            role["starter" if starters[p["pid"]] else "backup"].append(p["last_games"])
    games = {"starter": sum(role["starter"]) / len(role["starter"]) if len(role["starter"]) >= ROLE_MIN_SAMPLE
             else STARTER_GAMES,
             "backup": sum(role["backup"]) / len(role["backup"]) if len(role["backup"]) >= ROLE_MIN_SAMPLE
             else BACKUP_GAMES}
    # The sample behind those means (U8 MED-2): how many players actually had a line in the snapshot's last season,
    # per role, and the mean each role would get from the sample alone. The replay uses `games` every season, so a
    # reader can see that a cohort's games rest on this sample rather than a per-season distribution.
    games_sample = {
        "n": len(role["starter"]) + len(role["backup"]), "players": len(players),
        "starter": {"n": len(role["starter"]), "sample_mean": _sample_mean(role["starter"]),
                    "mean": round(games["starter"], 2),
                    "measured": len(role["starter"]) >= ROLE_MIN_SAMPLE},
        "backup": {"n": len(role["backup"]), "sample_mean": _sample_mean(role["backup"]),
                   "mean": round(games["backup"], 2),
                   "measured": len(role["backup"]) >= ROLE_MIN_SAMPLE},
    }
    # The release cut line's keys are the shared step's groups (shape_group on the engine position; None for
    # positions outside PERF_GROUPS), so the fit and the live engine read the same line.
    by_group = defaultdict(list)
    for p in players:
        by_group[P.shape_group(p["engine_position"])].append(p["ovr"])
    # source_id is the reference player's own pgid: a stable identity for the class a generated rookie was cloned
    # from, so a cohort can count its distinct sources (U7 HIGH-3). The p5-02 class has one K and two P sources.
    rookies = [{"position": p["position"], "engine_position": p["engine_position"], "group": p["group"],
                "age": p["age"], "ovr": p["ovr"], "dev": p["dev"],
                "draft_round": p["draft_round"], "draft_pick": p["draft_pick"], "source_id": p["pid"]}
               for p in players if p["years_pro"] == 0]
    s = snapshot.get("season", {})
    return {"_league": True, "players": players, "rookies": rookies,
            "calendar_year": s.get("calendar_year") or 0, "last_year": year,
            "injury_share": injured / len(players) if injured and players else INJURY_SHARE,
            "games": {k: round(v, 2) for k, v in games.items()},
            "games_sample": games_sample,
            "cut_line": {g: _quantile(v, CUT_QUANTILE) for g, v in by_group.items()},
            "shape": league_shape(players)}


def _starters(players):
    by = defaultdict(list)
    for p in players:
        by[(p["team"], p["group"])].append(p)
    out = {}
    for (_, group), ps in by.items():
        n = STARTER_SLOTS.get(group, 0)
        for i, p in enumerate(sorted(ps, key=lambda p: (-p["ovr"], p["pid"]))):
            out[p["pid"]] = i < n
    return out


def league_shape(players):
    n = len(players)
    by_group = defaultdict(list)
    for p in players:
        by_group[p["group"]].append(p["ovr"])
    groups = {}
    for g in SHAPE_GROUPS:
        vals = by_group.get(g, [])
        if vals:
            groups[g] = {"n": len(vals), "p10": round(_quantile(vals, 0.1), 2), "p50": round(_quantile(vals, 0.5), 2),
                         "p90": round(_quantile(vals, 0.9), 2), "mean": round(sum(vals) / len(vals), 2)}
    years = Counter(years_band(p["years_pro"]) for p in players)
    return {"players": n, "count_90_plus": sum(1 for p in players if p["ovr"] >= 90),
            "avg_ovr": round(sum(p["ovr"] for p in players) / n, 2) if n else 0.0,
            "avg_age": round(sum(p["age"] for p in players) / n, 2) if n else 0.0, "groups": groups,
            "years_share": {label: round(years[label] / n, 4) for _, _, label in YEARS_BANDS} if n else {}}


def years_band(years_pro):
    return next(label for lo, hi, label in YEARS_BANDS if lo <= (years_pro or 0) <= hi)


def snapshot_census(snapshot, path=None):
    """The snapshot census the long-horizon fit needs before its cohorts mean anything (plan §2.1, R3): total
    players, the replay's league size, the reference rookie class size, and draft-facts coverage on that class
    (rounds 1-7, per round, and undrafted/unset). Builds the league and never replays."""
    league = league_from_snapshot(snapshot)
    refs = league["rookies"]
    rounds = Counter(r.get("draft_round") for r in refs if r.get("draft_round") in range(1, 8))
    drafted = sum(rounds.values())
    return {"snapshot": path, "players_total": len(snapshot.get("players") or []),
            "rostered": len(league["players"]), "reference_rookies": len(refs),
            "draft_facts": {"drafted_1_7": drafted, "per_round": {str(i): rounds.get(i, 0) for i in range(1, 8)},
                            "undrafted_or_unset": len(refs) - drafted}}


# ---------- replay ----------

def _performance(roster, league, yr, sim_s, seed):
    """{pid: {score, awards, group}} for the season just played."""
    perf_season = sim_s - 1 + 7919 * seed
    view = [{"player_id": p["pid"], "position": p["position"], "ovr": p["ovr"]} for p in roster]
    perf = P.simulated_performance(view, perf_season)
    if yr == 1:
        rng = random.Random(f"fit-prod:{seed}")
        by_group = defaultdict(list)
        for p in roster:
            if p.get("last_prod") is not None:
                by_group[p["group"]].append(p)
        for group, ps in by_group.items():
            values = [p["last_prod"] for p in ps]
            if len(set(values)) < PROD_MIN_PLAYERS:
                continue
            sd = (sum((v - sum(values) / len(values)) ** 2 for v in values) / len(values)) ** 0.5 or 1.0
            ranked = sorted(ps, key=lambda p: (p["last_prod"] + rng.gauss(0.0, 0.1 * sd), p["pid"]))
            n = len(ranked)
            for i, p in enumerate(ranked):
                perf.setdefault(p["pid"], {"awards": 0.0, "notes": []})["score"] = round(2 * (i / (n - 1)) - 1, 3)
    for p in roster:
        if p["pid"] in perf:
            perf[p["pid"]]["group"] = p["group"]
    return perf


def replay(snapshot, seasons=5, params=None, seed=0, hold_shape=True, retain_players=False, fast_path=None,
           recompute_cut_line=False):
    """Replays engines/progression.py over `seasons` seasons from a snapshot (or a league_from_snapshot result).
    Deterministic for a seed. Returns {"start": shape, "seasons": [per-season shape, exits, retention and games by
    years pro, league terms], ...}. `retain_players=True` adds the per-season "player_seasons" and "exits_detail"
    records the long-horizon cohorts read (see the module docstring); False keeps today's return exactly.
    `fast_path` overrides the module FAST_PATH switch (None reads it): False forces the full engine call, and
    hold_shape=False always does because no calibration loop runs.
    `recompute_cut_line=True` recomputes the release cut line inside the patched block from the replay's own starting
    roster at the patched P.CUT_QUANTILE, so a CUT_QUANTILE patch really moves the release line (S10; plan §2.7).
    False (the default) passes the snapshot's fixed line and is byte-identical to the previous output."""
    league = snapshot if snapshot.get("_league") else league_from_snapshot(snapshot)
    with patched(params):
        return _replay(league, seasons, seed, hold_shape, retain_players, fast_path, recompute_cut_line)


def _forced_exit(player, cut_line):
    """True exactly when the exit hazard is None: the age cliff in engines/progression.py exit_hazard. Detected
    through the engine's own rule (the same group mapping the shared step uses), never a copy of the age test."""
    hazard = P.exit_hazard({"age": player["age"], "years_pro": player["years_pro"], "ovr": player["ovr"],
                            "group": P.shape_group(player.get("engine_position") or player.get("position"))},
                           {"cut_line": cut_line})
    return hazard is None


def _released(player, cut_line, forced=None):
    """True exactly when exit_hazard adds CUT_HAZARD: one or more years pro and an OVR below the player's group's
    release line. Same predicate as engines/progression.py exit_hazard's `released`, so the retained exit split
    (release / hazard / forced) cannot drift from the engine the replay runs (U7 HIGH-1).

    A FORCED exit (the age cliff, where the engine's hazard is None) is never also a release (U8 N1): the engine
    short-circuits on the age test before it reads the cut line, so counting such a player as a release put 3 of
    6,733 exits in two buckets. With this check release, hazard and forced partition the exits exactly."""
    group = P.shape_group(player.get("engine_position") or player.get("position"))
    age = player.get("age")
    if forced is None and age is not None:
        forced = P.exit_hazard({"age": age, "years_pro": player["years_pro"], "ovr": player["ovr"],
                                "group": group}, {"cut_line": cut_line}) is None
    if forced:
        return False
    cut = cut_line.get(group)
    return bool(player["years_pro"] >= 1 and cut is not None and player["ovr"] < cut)


def _fast_new_ovr(ovr, age, base_raw, league_adj, star_adj):
    """compute_player_delta's new OVR for `league_adj`/`star_adj`, given its pre-clamp base at (0, 0).

    Mirrors engines/progression.py's league term and clamp/round block exactly (R8: this replication is pinned to the
    engine by tests/test_progression_fastpath.py). Every module constant is read at call time, never captured,
    because patched() rewrites them inside a search. `base_raw` is the full call's `unclamped_delta` at
    league_adj=0, star_adj=0; at zero terms the breakdown's league term still carries `upkeep`, so the base does."""
    raw = base_raw + league_adj * P.league_term_weight(age, ovr)
    if ovr >= P.STAR_OVR and age <= P.STAR_MAX_AGE:
        raw += star_adj
    if ovr >= 99:
        raw = min(0.0, raw)
    elif ovr >= 95:
        raw = min(1.0, max(-6.0, raw))
    elif age >= 32:
        raw = min(1.0, max(-8.0, raw))
    elif age >= 29:
        raw = min(2.0, max(-7.0, raw))
    elif age <= 24:
        raw = min(8.0, max(-4.0, raw))
    else:
        raw = min(6.0, max(-6.0, raw))
    raw = min(float(P.MAX_SEASON_CHANGE), max(float(-P.MAX_SEASON_CHANGE), raw))
    return max(P.OVR_MIN, min(P.OVR_MAX, int(round(ovr + raw))))


def _replay(league, seasons, seed, hold_shape, retain_players=False, fast_path=None, recompute_cut_line=False):
    aging = fit_aging([])
    roster = [dict(p) for p in league["players"]]
    base = league["shape"]
    size = len(roster)
    # S10: the snapshot's cut line is fixed, so a CUT_QUANTILE patch would be a no-op. The opt-in recomputes it once,
    # inside the patched block, from this replay's starting roster (identical to league["cut_line"] at the engine's
    # current quantile, so the default constants' replay is unchanged).
    cut_line = _replay_cut_line(roster) if recompute_cut_line else league["cut_line"]
    next_pid = 10_000_000 + max([p["pid"] for p in roster] + [0])
    # The calibration fast path only has work to do when the calibration loop runs (hold_shape); otherwise the
    # closure makes one full engine call per staying player and the switch changes nothing.
    use_fast = hold_shape and (FAST_PATH if fast_path is None else bool(fast_path))
    # Retained-history bookkeeping: where each pid came from and the first season he is on a roster. Snapshot
    # players get the approximate entry season (years pro back from the first replay season); a generated rookie's
    # entry is stamped at his first top-of-roster season (created at a season's end, years_pro 0).
    origins = {p["pid"]: "snapshot" for p in roster} if retain_players else {}
    entries = ({p["pid"]: league["calendar_year"] + 1 - p["years_pro"] for p in roster} if retain_players else {})
    history = []
    for yr in range(1, seasons + 1):
        sim_s = league["calendar_year"] + yr
        rng = random.Random(f"fit:{seed}:{sim_s}")
        starters = _starters(roster)
        perf = _performance(roster, league, yr, sim_s, seed)

        # 1. games
        games_by_band = defaultdict(lambda: [0, 0])
        inputs = {}
        for p in roster:
            starter = starters[p["pid"]]
            base_games = league["games"]["starter" if starter else "backup"]
            if yr == 1 and p.get("last_games") is not None:
                base_games = p["last_games"]
            base_games = max(0.0, min(SEASON_GAMES, base_games + rng.choice((-1, 0, 0, 1))))
            missed = rng.randint(*MISSED_WEEKS) if rng.random() < league["injury_share"] else 0
            games = int(round(max(0.0, base_games - missed)))
            if games > 0:
                b = games_by_band[years_band(p["years_pro"])]
                b[0] += games
                b[1] += 1
            inputs[p["pid"]] = {"starter": starter, "games": games, "missed": missed, "ir": missed >= IR_WEEKS,
                                "games_missed": (SEASON_GAMES - games) if starter else missed}

        # Retained per-player-season record: everyone on the roster at the season top, leavers included (they were
        # assigned games above). pre-progression OVR/age/years_pro, as the cohort extraction expects.
        player_seasons = []
        if retain_players:
            for p in roster:
                entry = entries.get(p["pid"])
                if entry is None:   # a generated rookie's first top-of-roster season
                    entry = sim_s
                    entries[p["pid"]] = entry
                player_seasons.append({
                    "pid": p["pid"], "season": sim_s, "age": p["age"], "ovr": p["ovr"],
                    "years_pro": p["years_pro"], "position": p["position"],
                    "engine_position": p.get("engine_position"), "group": p["group"], "team": p.get("team"),
                    "starter": bool(starters[p["pid"]]), "games": inputs[p["pid"]]["games"],
                    "draft_round": p.get("draft_round"), "draft_pick": p.get("draft_pick"),
                    "source_id": p.get("source_id"),
                    "origin": origins.get(p["pid"], "snapshot"), "entry_season": entry})

        # 3/5. exits and the coming class, shared with the engine so live and fit cannot drift. The draw is keyed on
        # the season being replayed and this replay's seed (the live engine keys its target season with seed 0).
        # The release cut line stays fixed at the snapshot and the snapshot's own rookie class is used; a snapshot
        # with no rookies falls back to a roster-shaped class, as the fit always did.
        reference_rookies = league["rookies"] or [
            {**{k: p[k] for k in ("position", "engine_position", "group", "age", "ovr", "dev")},
             "draft_round": p.get("draft_round"), "draft_pick": p.get("draft_pick"), "source_id": p["pid"]}
            for p in roster]
        compact = [{"pid": p["pid"], "position": p.get("engine_position") or p["position"],
                    "age": p["age"], "ovr": p["ovr"], "years_pro": p["years_pro"], "team": p.get("team")}
                   for p in roster]
        staying_compact, leaving_compact, rookie_sources = P.shape_exits_and_rookies(
            compact, reference_rookies, sim_s, seed=seed, cut_line=cut_line)
        staying_by_pid = {p["pid"]: p for p in roster}
        staying = [staying_by_pid[p["pid"]] for p in staying_compact]
        leaving = [staying_by_pid[p["pid"]] for p in leaving_compact]
        retention = defaultdict(lambda: [0, 0])
        staying_pids = {p["pid"] for p in staying}
        for p in roster:
            band = retention[years_band(p["years_pro"])]
            band[1] += 1
            band[0] += p["pid"] in staying_pids

        rookies = []
        for r in rookie_sources:
            src = r["source"]
            next_pid += 1
            if retain_players:
                origins[next_pid] = "generated"
            # {**src} carries Madden's draft facts from the reference rookie (draft_round/draft_pick, None when
            # undrafted) and its source_id, so a generated rookie inherits its source's draft facts and identity.
            rookies.append({**src, "pid": next_pid, "team": r["replaces"]["team"], "years_pro": 0,
                            "ovr": r["ovr"], "last_games": None, "last_prod": None,
                            "source_id": src.get("source_id", src.get("pgid"))})

        # Retained exit detail: one record per leaver that season; the season top already recorded his games. The
        # split is the engine's own: forced = the age cliff (hazard None), release = years_pro >= 1 and OVR below
        # his group's cut line (exit_hazard's CUT_HAZARD term), hazard = the age/OVR draw otherwise (U7 HIGH-1).
        exits_detail = []
        if retain_players:
            for p in leaving:
                exits_detail.append({
                    "pid": p["pid"], "season": sim_s, "age": p["age"], "ovr": p["ovr"],
                    "years_pro": p["years_pro"], "position": p["position"],
                    "engine_position": p.get("engine_position"), "group": p["group"],
                    "forced": _forced_exit(p, cut_line), "release": _released(p, cut_line)})

        # 4. progression
        prepared = {}
        for p in staying:
            i = inputs[p["pid"]]
            ceiling, _ = P.seed_player_ceiling(p["pid"], p["ovr"], p["age"] + 1, p["dev"])
            pf = perf.get(p["pid"])
            upkeep = P.upkeep_term(p["ovr"], (pf or {}).get("score"), i["games_missed"]) if hold_shape else 0.0
            prepared[p["pid"]] = (ceiling, P.performance_term(pf), upkeep, i)

        def _full_delta(p, dev, star):
            ceiling, perf_t, upkeep, i = prepared[p["pid"]]
            return P.compute_player_delta(
                player_id=p["pid"], position=p["engine_position"], age=p["age"] + 1, ovr=p["ovr"], dev_trait=p["dev"],
                ceiling=ceiling, games_played=i["games"], downs_played=None, is_starter=i["starter"],
                is_ir=i["ir"], injury_weeks=i["missed"], season=sim_s, aging_curves=aging, league_adj=dev,
                star_adj=star, performance=perf_t, upkeep=upkeep)

        bases = {}
        if use_fast:
            def progress(p, dev, star=0.0):
                base_raw = bases.get(p["pid"])
                if base_raw is None:
                    # Once per staying player-season: the full call at zero terms; only dev/star vary from here.
                    base_raw = _full_delta(p, 0.0, 0.0)[2]["unclamped_delta"]
                    bases[p["pid"]] = base_raw
                return _fast_new_ovr(p["ovr"], p["age"] + 1, base_raw, dev, star)
        else:
            def progress(p, dev, star=0.0):
                return _full_delta(p, dev, star)[1]

        terms = (0.0, 0.0)
        if hold_shape and staying:
            # Every staying player and every rookie, as the live engine calibrates it (JR, 2026-11-12, P3-04b):
            # the fit has to replay the engine that runs, not a stride sample of it. About five times the sample's
            # cost a replay; the reports of both now describe the same calibration.
            target = {"count_90_plus": base["count_90_plus"], "avg_ovr": base["avg_ovr"]}
            terms = P.calibrate_league_term(*P.league_shape_pool(staying, rookies), target, progress)[0]
        advanced = []
        for p in staying:
            new_ovr = progress(p, *terms)
            advanced.append({**p, "age": p["age"] + 1, "years_pro": p["years_pro"] + 1, "ovr": new_ovr,
                             "last_games": None, "last_prod": None})
        roster = sorted(advanced + rookies, key=lambda p: p["pid"])

        season = {"season": sim_s, "shape": league_shape(roster), "exits": len(leaving),
                  "rookies": len(rookies), "league_term": terms[0], "star_term": terms[1],
                  "retention": {k: list(v) for k, v in sorted(retention.items())},
                  "games": {k: list(v) for k, v in sorted(games_by_band.items())}}
        if retain_players:
            season["player_seasons"] = player_seasons
            season["exits_detail"] = exits_detail
        history.append(season)
        assert len(roster) == size
    return {"start": base, "seasons": history, "players": size, "calendar_year": league["calendar_year"],
            "seed": seed, "hold_shape": hold_shape, "role_games": league["games"],
            "injury_share": round(league["injury_share"], 4), "last_year": league["last_year"]}


# ---------- targets ----------

def career_targets(path=CAREERS_CSV):
    """{"years_share": {band: share}, "games_rel": {band: share of the best band}, "games": {band: games},
    "retention_biased": {band: share} (reported only), "meta"} from the career-totals CSV (module docstring)."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    careers = []
    for r in rows:
        try:
            first, last = int(r["first_season"]), int(r["last_season"])
        except (KeyError, ValueError):
            continue
        careers.append((first, last - first + 1, float(r.get("games_played") or 0)))
    last_season = max(c[0] + c[1] - 1 for c in careers)
    active = [c for c in careers if c[0] + c[1] - 1 == last_season]
    years = Counter(years_band(span - 1) for _, span, _ in active)
    years_share = {label: round(years[label] / len(active), 4) for _, _, label in YEARS_BANDS} if active else {}
    retention = {}
    for lo, hi, label in YEARS_BANDS:
        num = den = 0
        for k in range(lo, min(hi, 20) + 1):
            for first, span, _ in careers:
                if first + k + 1 <= last_season and span >= k + 1:
                    den += 1
                    num += span >= k + 2
        if den:
            retention[label] = round(num / den, 4)
    by_span = defaultdict(list)
    for _, span, games in active:
        by_span[span].append(games)
    mean_c = {s: sum(v) / len(v) for s, v in by_span.items()}
    mean_c[0] = 0.0
    marginal = {k: mean_c[k + 1] - mean_c[k] for k in range(0, max(by_span)) if k + 1 in mean_c and k in mean_c}
    games = {}
    for lo, hi, label in YEARS_BANDS:
        vals = [v for k, v in marginal.items() if lo <= k <= hi]
        if vals:
            games[label] = round(sum(vals) / len(vals), 3)
    top = max(games.values()) if games else 1.0
    return {"years_share": years_share, "games": games,
            "games_rel": {k: round(v / top, 4) for k, v in games.items()} if top else {},
            "retention_biased": retention,
            "meta": {"source": os.path.relpath(path, ROOT) if os.path.isabs(path) else path,
                     "careers": len(careers), "active": len(active), "last_season": last_season}}


def _rel(d):
    top = max(d.values()) if d else 0
    return {k: v / top for k, v in d.items()} if top else {}


def score(history, careers):
    """(score, detail): lower is better; detail is [{key, sim, target, tol, error}] (shape errors averaged over the
    replayed seasons)."""
    start = history["start"]
    shape_errs = defaultdict(list)
    shape_sims = defaultdict(list)
    for s in history["seasons"]:
        sh = s["shape"]
        items = [("shape.count_90_plus", sh["count_90_plus"], start["count_90_plus"],
                  max(COUNT90_TOL_FRAC * start["count_90_plus"], COUNT90_TOL_MIN)),
                 ("shape.avg_age", sh["avg_age"], start["avg_age"], AGE_TOL)]
        for g, st in start["groups"].items():
            if st["n"] < SHAPE_MIN_PLAYERS or g not in sh["groups"]:
                continue
            for q in ("p10", "p50", "p90"):
                items.append((f"shape.{g}.{q}", sh["groups"][g][q], st[q], SHAPE_TOL_OVR))
        for key, sim, target, tol in items:
            shape_errs[key].append((abs(sim - target) / tol, target, tol))
            shape_sims[key].append(sim)
    detail = []
    for key, errs in shape_errs.items():
        detail.append({"key": key, "sim": round(sum(shape_sims[key]) / len(shape_sims[key]), 3),
                       "target": errs[0][1], "tol": errs[0][2],
                       "error": round(sum(e[0] for e in errs) / len(errs), 4)})
    games = defaultdict(lambda: [0, 0])
    for s in history["seasons"]:
        for k, (a, b) in s["games"].items():
            games[k][0] += a
            games[k][1] += b
    n_seasons = max(1, len(history["seasons"]))
    sim_years = {label: sum(s["shape"]["years_share"].get(label, 0.0) for s in history["seasons"]) / n_seasons
                 for _, _, label in YEARS_BANDS}
    sim_games = _rel({k: a / b for k, (a, b) in games.items() if b})
    career = []
    for label, target in careers.get("years_share", {}).items():
        if history["seasons"]:
            career.append({"key": f"career.years_share.{label}", "sim": round(sim_years[label], 4),
                           "target": target, "tol": YEARS_TOL,
                           "error": round(abs(sim_years[label] - target) / YEARS_TOL, 4)})
    for label, target in careers.get("games_rel", {}).items():
        if label in sim_games:
            career.append({"key": f"career.games_rel.{label}", "sim": round(sim_games[label], 4), "target": target,
                           "tol": GAMES_TOL, "error": round(abs(sim_games[label] - target) / GAMES_TOL, 4)})
    parts = []
    if detail:
        parts.append((SHAPE_WEIGHT, sum(d["error"] for d in detail) / len(detail)))
    if career:
        parts.append((CAREER_WEIGHT, sum(d["error"] for d in career) / len(career)))
    total = sum(w * v for w, v in parts) / sum(w for w, _ in parts) if parts else 0.0
    return round(total, 4), sorted(detail, key=lambda d: d["key"]) + career


# ---------- fit ----------

def _clamp(value, lo, hi, integer):
    value = max(lo, min(hi, value))
    return int(round(value)) if integer else round(value, 4)


def fit(snapshot, budget=200, seed=0, seasons=5, careers=None, tunables=None, start=None, hold_shape=True,
        long_scorer=None, log=None):
    """Coordinate search over `tunables` (default TUNABLES) from `start` (default: the engine's current constants).
    `budget` counts replays. Returns {params (recommended values that differ from the engine's), score_before,
    score_after, detail_before, detail_after, recommended, history, ...}.

    `long_scorer` is an optional callable `history -> combined evaluation` (progression_long.combined_score, or a
    test's own). None keeps today's behaviour exactly. Supplied, the search objective is the combined score,
    evaluations replay with retain_players=True, and score_before/score_after and detail_before/detail_after
    describe that objective while the old shape/career halves are kept in score_*_shape, score_*_long,
    detail_*_long and detail_*_legacy."""
    log = log or (lambda *_: None)
    league = snapshot if snapshot.get("_league") else league_from_snapshot(snapshot)
    careers = careers if careers is not None else career_targets()
    retain = long_scorer is not None
    if tunables is None:
        spec = list(TUNABLES)
    else:   # names from TUNABLES, or (name, step, lo, hi) tuples
        known = {t[0]: t for t in TUNABLES}
        spec = [known[t] if isinstance(t, str) else tuple(t) for t in tunables]
    engine = {name: get_param(name) for name, *_ in spec}
    current = {**engine, **(start or {})}
    steps = {name: step for name, step, *_ in spec}
    integer = {name: isinstance(engine[name], int) and not isinstance(engine[name], bool) for name, *_ in spec}
    bounds = {name: (lo, hi) for name, _, lo, hi in spec}
    evals = 0
    history = []

    def _objective(h):
        """(objective score, report-shaped detail rows, combined evaluation or None)."""
        if long_scorer is None:
            s, d = score(h, careers)
            return s, d, None
        combined = long_scorer(h)
        return combined["score"], _combined_rows(combined), combined

    def evaluate(params):
        nonlocal evals
        evals += 1
        h = replay(league, seasons, params, seed, hold_shape, retain_players=retain)
        s, d, extra = _objective(h)
        return s, d, h, extra

    t0 = time.time()
    best, detail_before, h_before, extra_before = evaluate(current)
    start_score = best
    log(f"start score {best:.4f} ({time.time() - t0:.1f}s a replay)")
    gains = defaultdict(float)
    while evals < budget:
        improved = False
        for name, *_ in spec:
            for sign in (1, -1):
                if evals >= budget:
                    break
                cand = _clamp(current[name] + sign * steps[name], *bounds[name], integer[name])
                if cand == current[name]:
                    continue
                s, _, _, cand_extra = evaluate({**current, name: cand})
                entry = {"eval": evals, "param": name, "value": cand, "score": s, "accepted": s < best - 1e-9}
                if retain:
                    entry.update({"shape_error": cand_extra["shape_error"], "long_error": cand_extra["long_error"],
                                  "penalised": list(cand_extra["penalised"]), "gates": cand_extra["gates"]})
                history.append(entry)
                if s < best - 1e-9:
                    log(f"[{evals}/{budget}] {name} {current[name]} -> {cand}: {best:.4f} -> {s:.4f}")
                    gains[name] += best - s
                    best, current[name], improved = s, cand, True
                    break
        if not improved:
            shrunk = False
            for name, step, *_ in spec:
                new = max(1, steps[name] // 2) if integer[name] else steps[name] / 2
                if new != steps[name] and (integer[name] or new >= step / 16):
                    steps[name], shrunk = new, True
            if not shrunk:
                break
    h_after = replay(league, seasons, current, seed, hold_shape, retain_players=retain)
    final_score, detail_after, extra_after = _objective(h_after)
    recommended = [{"param": name, "current": engine[name], "recommended": current[name],
                    "delta": round(current[name] - engine[name], 4), "gain": round(gains[name], 4)}
                   for name, *_ in spec if current[name] != engine[name]]
    recommended.sort(key=lambda r: (-r["gain"], r["param"]))
    result = {"params": {r["param"]: r["recommended"] for r in recommended},
              "engine_params": engine, "start_params": dict(start or {}),
              "score_before": start_score, "score_after": final_score,
              "detail_before": detail_before, "detail_after": detail_after,
              "recommended": recommended, "evaluations": evals, "budget": budget, "seasons": seasons, "seed": seed,
              "hold_shape": hold_shape, "history": history, "careers": careers,
              "league": {"players": len(league["players"]), "rookies": len(league["rookies"]),
                         "calendar_year": league["calendar_year"], "last_year": league["last_year"],
                         "role_games": league["games"], "injury_share": round(league["injury_share"], 4),
                         "start_shape": league["shape"]},
              "replay_after": h_after["seasons"]}
    if retain:
        # The combined objective is score_before/score_after above; the old halves and the raw gate detail stay
        # beside it so nothing from today's score is lost (and a report can print both).
        result.update({
            "combined": True,
            "score_before_shape": extra_before["shape_error"],
            "score_before_long": extra_before["long_error"],
            "score_before_legacy": extra_before["detail"].get("legacy_score"),
            "score_after_shape": extra_after["shape_error"],
            "score_after_long": extra_after["long_error"],
            "score_after_legacy": extra_after["detail"].get("legacy_score"),
            "detail_before_long": extra_before["gates"],
            "detail_after_long": extra_after["gates"],
            "detail_before_legacy": extra_before["detail"].get("legacy_rows") or [],
            "detail_after_legacy": extra_after["detail"].get("legacy_rows") or [],
            "penalised_before": list(extra_before["penalised"]),
            "penalised_after": list(extra_after["penalised"]),
        })
    return result


def _combined_rows(combined):
    """A combined evaluation as report-shaped rows: every legacy shape/career row plus one `long.<gate>` row per
    gate. A NOT MEASURED gate (no error) carries the fixed 2.0 the objective charges it, so the rows expose the
    terms the search actually minimised. The full gate records stay in the result's detail_*_long."""
    rows = list((combined.get("detail") or {}).get("legacy_rows") or [])
    for gate in combined.get("gates") or []:
        rows.append({"key": f"long.{gate['gate']}", "sim": gate.get("observed"), "target": gate.get("target"),
                     "tol": gate.get("tolerance"),
                     "error": gate["error"] if gate.get("error") is not None else 2.0,
                     "n": gate.get("n"), "status": gate.get("status")})
    return rows


# ---------- output ----------

def format_report(result, snapshot_path=None):
    lg = result["league"]
    lines = ["# Progression fit (recommendation only)", "",
             f"- Snapshot: `{snapshot_path or '-'}` ({lg['players']} rostered players, {lg['rookies']} rookies, "
             f"calendar year {lg['calendar_year']}; season-1 inputs from franchise year {lg['last_year']})",
             f"- Replay: {result['seasons']} seasons, seed {result['seed']}, league term "
             f"{'on' if result['hold_shape'] else 'off'}; role games {lg['role_games']}, injured share "
             f"{lg['injury_share']}",
             f"- Search: {result['evaluations']} of {result['budget']} replays",
             f"- **Score: {result['score_before']:.4f} before -> {result['score_after']:.4f} after** "
             "(0 = on every target; 1 = one tolerance off on average)", "",
             "These constants are a recommendation. Nothing was written to `engines/progression.py`; applying them is a "
             "follow-up for the progression owner (V2 core U7).", "",
             "## Recommended constants", ""]
    if result["recommended"]:
        lines += ["| constant | engine now | recommended | change | score gain |", "|---|---|---|---|---|"]
        lines += [f"| `{r['param']}` | {r['current']} | {r['recommended']} | {r['delta']:+g} | {r['gain']:.4f} |"
                  for r in result["recommended"]]
    else:
        lines.append("No change beat the engine's current constants within the budget.")
    before = {d["key"]: d for d in result["detail_before"]}
    lines += ["", "## Targets", "", "| target | goal | tol | before | after | error before | error after |",
              "|---|---|---|---|---|---|---|"]
    for d in result["detail_after"]:
        b = before.get(d["key"], {})
        lines.append(f"| `{d['key']}` | {d['target']} | {d['tol']:g} | {b.get('sim', '-')} | {d['sim']} | "
                     f"{b.get('error', 0):.2f} | {d['error']:.2f} |")
    lines += ["", "## Replayed league with the recommended constants", "",
              "| season | 90+ | mean OVR | mean age | exits | league term | star term |", "|---|---|---|---|---|---|---|",
              f"| start | {lg['start_shape']['count_90_plus']} | {lg['start_shape']['avg_ovr']} | "
              f"{lg['start_shape']['avg_age']} | - | - | - |"]
    for s in result["replay_after"]:
        sh = s["shape"]
        lines.append(f"| {s['season']} | {sh['count_90_plus']} | {sh['avg_ovr']} | {sh['avg_age']} | {s['exits']} | "
                     f"{s['league_term']:+g} | {s['star_term']:+g} |")
    c = result["careers"]
    lines += ["", f"Career targets from `{c['meta']['source']}` ({c['meta']['careers']} careers through "
              f"{c['meta']['last_season']}, {c['meta']['active']} active then): years-pro shares {c['years_share']}, "
              f"games in year k {c['games']}. Year-to-year retention from the same file ({c['retention_biased']}) is "
              "survivor-biased and not scored.", ""]
    return "\n".join(lines)


def write_fit(result, out=DEFAULT_OUT, snapshot_path=None):
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    payload = {"meta": {"built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                        "snapshot": snapshot_path, "applied": False,
                        "note": "recommendation only; engines/progression.py is not changed"},
               **{k: v for k, v in result.items() if k != "replay_after"}, "replay_after": result["replay_after"]}
    with open(out, "w") as f:
        json.dump(payload, f, indent=1, default=str)
    md = os.path.splitext(out)[0] + ".md"
    with open(md, "w") as f:
        f.write(format_report(result, snapshot_path))
    return out, md


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fit engines/progression.py constants offline against a snapshot league "
                                             "(recommends; never edits the engine).")
    ap.add_argument("snapshot", help="pc_save_reader.mjs output JSON")
    ap.add_argument("--seasons", type=int, default=5)
    ap.add_argument("--budget", type=int, default=200, help="replays the search may run")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=DEFAULT_OUT, help="fit JSON (the markdown report goes next to it)")
    ap.add_argument("--careers", default=CAREERS_CSV, help="career-totals CSV")
    ap.add_argument("--no-hold-shape", action="store_true", help="replay without the engine's league-shape term")
    ap.add_argument("--census", action="store_true",
                    help="print the snapshot census (players, reference rookies, draft-facts coverage) and exit")
    args = ap.parse_args(argv)
    with open(args.snapshot) as f:
        snapshot = json.load(f)
    if args.census:
        census = snapshot_census(snapshot, os.path.abspath(args.snapshot))
        d = census["draft_facts"]
        print(json.dumps(census, indent=1))
        print(f"census: {census['players_total']} players, {census['rostered']} rostered, "
              f"{census['reference_rookies']} reference rookies; draft rounds 1-7 on {d['drafted_1_7']} "
              f"({', '.join(f'R{k}:{v}' for k, v in d['per_round'].items())}), "
              f"{d['undrafted_or_unset']} undrafted/unset")
        return 0
    result = fit(snapshot, budget=args.budget, seed=args.seed, seasons=args.seasons,
                 careers=career_targets(args.careers), hold_shape=not args.no_hold_shape,
                 log=lambda m: print(m, file=sys.stderr, flush=True))
    out, md = write_fit(result, args.out, os.path.abspath(args.snapshot))
    print(f"score {result['score_before']:.4f} -> {result['score_after']:.4f} after {result['evaluations']} replays; "
          f"{len(result['recommended'])} constants recommended -> {out}, {md}")
    for r in result["recommended"][:5]:
        print(f"  {r['param']}: {r['current']} -> {r['recommended']} (gain {r['gain']:.4f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
