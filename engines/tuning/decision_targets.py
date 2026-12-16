"""
Real-NFL decision-rate targets for tuning Mu's decision engines (docs/CLOSE_OUT_CHECKLIST.md P0-2, P3-06).

  python3 -m engines.tuning.decision_targets [--seasons 2015-2025] [--refresh] [--out PATH]

engines/tuning/targets.py scores the *stat* output of a simulated season. This module scores the *decisions*
that produced it: how long careers last, at what age players retire, how often coaches change, how many trades
a season has (split in-season vs offseason), how much of the league changes teams, and what a draft pick turns
into. Without these there is no yardstick for "decisions reflect the real NFL".

Sources (nflverse releases through engines.history_backfill.sources._get and its cache, data/history/.cache/;
--refresh downloads again):
  rosters/roster_<season>.csv             who was on a roster, and with what status -> career length
  players/players.csv                     birth_date, position
  draft_picks/draft_picks.csv             who was drafted, pick outcomes (games, wAV, seasons started)
  schedules/games.csv                     home_coach / away_coach -> HC changes; game dates -> season windows
  trades/trades.csv                       every trade, one row per asset, grouped by trade_id
  stats_player/stats_player_reg_<season>.csv   games played (team movement)
  snap_counts/snap_counts_<season>.csv    PFR snap counts -> A7 rookie games appeared in
                                          (distinct REG games with any snap; source pfr_snap_counts)

Career length is measured two ways, and the difference matters:
  seasons_active  distinct seasons on a roster with an active status (ACT/RES/DEV/PUP/SUS/RSN/NWT), excluding
                  players whose only appearance that season was CUT. This is the definition that reproduces the
                  widely quoted "~3 year average NFL career": mean 3.4 over every player who appeared.
  seasons_any     every season on a roster, CUT included.
The population split is what explains the rest: the ~3-year figure is the *all players* mean, and it is dragged
down by undrafted churn (undrafted mean ~2 active seasons). Drafted players average ~6. Mu's rosters are built
mostly from draft classes: **P3-06a measured Mu's inflow on 2026-11-12** (`madden_tune_p2c`, 2027): 247 players
entered, 244 of them rookies, at least 224 drafted and at most 20 undrafted, so the drafted cohort is 92% of
Mu's rookie inflow and the drafted target stands. The module still reports all three populations so the caller
can check the split, not assume it.

Output: data/tuning/decision_targets.json  {"meta": {...}, "career_length": {...}, "retirement_age": {...},
"coach_changes": {...}, "trades": {...}, "team_movement": {...}, "draft_by_round": {...}, "rookie_usage": {...}}
and a markdown report beside it. `team_movement.tiers` (JR, 2026-12-01, M-3319 / M-3331) is the report-only
shape underneath A5: each season pair's drafted eligible players split into equal-mass quality thirds (career
wAV), compared by ranked movers only (`tier.moved / ranked.moved`), plus the unrated (no draft row) class on
its own line and the Pro Bowl honours axis, so a bench-heavy churn and a star exodus can be told apart. The
aggregate A5 rule is untouched.
"""
import argparse
import csv
import datetime as dt
import html as htmllib
import json
import os
import re
from html.parser import HTMLParser

from engines.history_backfill.sources import CACHE_DIR as HISTORY_CACHE_DIR, NFLVERSE, _get

OUT_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "data", "tuning")
DEFAULT_SEASONS = range(2015, 2026)
ROSTER_FIRST = 1999          # rosters are available from here; needed to count a career that began before 2015

# statuses that mean the player was actually on the roster that season (CUT excluded deliberately)
ACTIVE_STATUSES = frozenset({"ACT", "RES", "DEV", "PUP", "SUS", "RSN", "NWT"})

# nflverse position -> Mu's position group (Madden 27: LE/RE/DT, LOLB/MLB/ROLB, CB/FS/SS, K, P)
GROUPS = {
    "QB": {"QB"}, "RB": {"RB", "FB"}, "WR": {"WR"}, "TE": {"TE"},
    "OL": {"OT", "T", "OG", "G", "C", "OL"},
    "DL": {"DE", "DT", "NT", "DL"},
    "LB": {"LB", "OLB", "ILB", "MLB"},
    "DB": {"CB", "S", "SAF", "FS", "SS", "DB"},
    "K": {"K"}, "P": {"P"},
}
GROUP_ORDER = ("QB", "RB", "WR", "TE", "OL", "DL", "LB", "DB", "K", "P")
MIN_COHORT = 15          # a group with fewer players reports nothing rather than a misleading band


def group_of(position):
    """Mu position group for an nflverse position string, or None."""
    if not position:
        return None
    p = str(position).upper().strip()
    for grp, members in GROUPS.items():
        if p in members:
            return grp
    return None


def band(values, qs=(0.25, 0.5, 0.75, 0.9)):
    """Quartile band of a numeric list: {n, mean, p25, median, p75, p90}. None when too small."""
    vals = sorted(float(v) for v in values if v is not None)
    n = len(vals)
    if n < 2:
        return {"n": n}
    out = {"n": n, "mean": round(sum(vals) / n, 2)}
    for q in qs:
        idx = min(n - 1, max(0, int(round(q * (n - 1)))))
        key = "median" if q == 0.5 else f"p{int(q * 100)}"
        out[key] = round(vals[idx], 2)
    return out


def share_at_least(values, threshold):
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return None
    return round(sum(1 for v in vals if v >= threshold) / len(vals), 3)


# ---------------------------------------------------------------- A7 PFR snap-count games
# JR 2026-12-15 (M-5064): A7 measures games APPEARED IN. The old source (stats_player_reg.games)
# is nflfastR's stat-week count and undercounted games appeared in for 1,349/2,326 rookies
# (docs/reference/A7_SNAP_BASELINE.md, M-5053). A7 now counts distinct regular-season games with
# any recorded snap from the cached PFR snap-count CSVs (source pfr_snap_counts).
SNAP_GAMES_SOURCE = "pfr_snap_counts"
SNAP_GAME_DEFINITION = ("distinct regular-season (REG) games with any recorded snap "
                        "(offense_snaps + defense_snaps + st_snaps > 0)")


def pfr_game_counts_by_player(rows):
    """{pfr_player_id: distinct REG game count with any snap} from PFR snap-count rows."""
    games = {}
    for r in rows:
        if str(r.get("game_type") or "").upper() != "REG":
            continue
        pfr = r.get("pfr_player_id")
        game_id = r.get("game_id")
        if not pfr or not game_id:
            continue
        snaps = 0.0
        for key in ("offense_snaps", "defense_snaps", "st_snaps"):
            try:
                snaps += float(r.get(key) or 0)
            except (TypeError, ValueError):
                pass
        if snaps > 0:
            games.setdefault(str(pfr), set()).add(str(game_id))
    return {pfr: len(ids) for pfr, ids in games.items()}


def load_pfr_snap_games(seasons, path_fn):
    """{season: {pfr_player_id: distinct REG games with any snap}} from PFR snap-count CSVs."""
    out = {}
    for season in seasons:
        with open(path_fn(season), newline="", encoding="utf-8", errors="replace") as fh:
            out[season] = pfr_game_counts_by_player(csv.DictReader(fh))
    return out


def season_band(per_season):
    """{season: count} -> {lo, median, hi, mean, by_season} over the seasons present."""
    vals = [v for v in per_season.values() if v is not None]
    if not vals:
        return {}
    vals.sort()
    return {"lo": vals[0], "median": vals[len(vals) // 2], "hi": vals[-1],
            "mean": round(sum(vals) / len(vals), 4),
            "by_season": {str(k): v for k, v in sorted(per_season.items())}}


# ---------------------------------------------------------------- team movement by quality tier
# JR, 2026-12-01 (M-3319). A5 is one aggregate: every player with >= 8 games in both seasons who changed
# team counts the same, so a league that churns its bench and keeps its stars scores like one that moves its
# top players, and reaching 24.9 % by making backups movable is the failure the aggregate cannot see. The
# tiers below sit BESIDE that aggregate, never inside it: the A5 pass/fail rule is unchanged, and the tier
# tables are report-only. They live here because the tier *definitions* are a target decision; the Mu side
# (decision_compare.py) builds its own rows with the same helpers, which is what keeps the two sides'
# shapes comparable.
MOVEMENT_TIERS = ("top", "middle", "bench")
MOVEMENT_TIER_SHARE_TOL = 0.10     # the shape reading uses ±10 points, the tolerance of the other share gates
UNRATED = "unrated"


def pair_key(lo, hi):
    """The key a season pair is reported under, e.g. '2015-2016'."""
    return f"{lo}-{hi}"


def rank_thirds(quality, tier_names=MOVEMENT_TIERS):
    """{key: quality} -> ({key: tier}, [{"label", "n", "quality_lo", "quality_hi"}]), best first.

    **Equal-mass tiers.** The keys are sorted by quality (highest first; ties broken deterministically by
    player id — numeric ascending for ints, lexical for strings — so a rerun is identical) and cut into
    three parts, the remainder going to the best tiers. Equal mass is the point: it is what lets a Madden OVR
    and a career wAV — scales with no unit in common — be compared at all, because each side's tier holds the
    same *share* of its own ranked cohort. Because tied players can span a cut boundary, adjacent tiers'
    reported quality ranges can overlap at that cut value.
    """
    order = sorted(quality, key=lambda k: (-float(quality[k]), 0 if isinstance(k, int) else 1,
                                           k if isinstance(k, int) else str(k)))
    n = len(order)
    assigned, cuts = {}, []
    base, rem = divmod(n, len(tier_names))
    start = 0
    for i, name in enumerate(tier_names):
        size = base + (1 if i < rem else 0)
        members = order[start:start + size]
        start += size
        if not members:
            continue
        assigned.update({k: name for k in members})
        cuts.append({"label": name, "n": size,
                     "quality_lo": min(float(quality[k]) for k in members),
                     "quality_hi": max(float(quality[k]) for k in members)})
    return assigned, cuts


def _movement_row(label, eligible, moved, total, total_moved):
    """One row of a stratified table: counts, the rate, and the two shares that make it comparable."""
    return {"label": label, "eligible": eligible, "moved": moved,
            "rate": round(moved / eligible, 4) if eligible else None,
            "share_of_cohort": round(eligible / total, 4) if total else None,
            "share_of_movers": round(moved / total_moved, 4) if total_moved else None}


def movement_tier_table(eligible, quality):
    """The stratified shape of one season pair's movers, over its quality tiers.

    eligible: {player_key: moved (bool)} — the pair's eligible players, exactly the A5 rule's cohort, so
              `eligible` here is the same number the aggregate row reports.
    quality:  {player_key: number} — the quality the tiers rank on. A key missing from it (or mapped to
              None) cannot be ranked and is reported as its own `unrated` class beside the tiers, never
              forced into the bottom tier.

    Returns {"ranked", "tiers", "unrated"}. Every row carries `eligible`, `moved`, `rate`,
    `share_of_cohort` and `share_of_movers`. For the three quality tiers (`top`, `middle`, `bench`), both
    shares use the **ranked** denominator (`tier.eligible / ranked.eligible` and `tier.moved / ranked.moved`,
    JR 2026-12-01, M-3331 F2), so differences in unrated share between the real NFL and Mu never skew the
    tier comparison; `ranked` and `unrated` report their shares of the whole eligible cohort and total movers.
    """
    ranked = {k: float(q) for k, q in (quality or {}).items() if q is not None and k in eligible}
    assigned, cuts = rank_thirds(ranked)
    total = len(eligible)
    total_moved = sum(1 for moved in eligible.values() if moved)
    ranked_eligible = len(ranked)
    ranked_moved = sum(1 for k in assigned if eligible[k])
    tiers = []
    for cut in cuts:
        members = [k for k, tier in assigned.items() if tier == cut["label"]]
        moved = sum(1 for k in members if eligible[k])
        row = _movement_row(cut["label"], len(members), moved, ranked_eligible, ranked_moved)
        row["quality_lo"], row["quality_hi"] = cut["quality_lo"], cut["quality_hi"]
        tiers.append(row)
    unrated = [k for k in eligible if k not in assigned]
    unrated_moved = sum(1 for k in unrated if eligible[k])
    return {
        "ranked": _movement_row("ranked", ranked_eligible, ranked_moved, total, total_moved),
        "tiers": tiers,
        "unrated": _movement_row(UNRATED, len(unrated), unrated_moved, total, total_moved),
    }


def movement_strata(eligible, labels):
    """A native axis beside the tiers: {player_key: label} -> [{label, eligible, moved, rate, shares}].

    Mu's `player_seasons.role` and the real side's Pro Bowl honours are both a *native* axis — an observed
    class, not a percentile construction — so its groups are unequal by nature and are reported as they
    fall. Rows are ordered by size (the largest class first) so the biggest block reads first.
    """
    groups = {}
    for key, moved in eligible.items():
        groups.setdefault(labels.get(key) or "unrecorded", []).append(bool(moved))
    total, total_moved = len(eligible), sum(1 for moved in eligible.values() if moved)
    rows = [_movement_row(label, len(members), sum(1 for m in members if m), total, total_moved)
            for label, members in groups.items()]
    return sorted(rows, key=lambda r: (-r["eligible"], str(r["label"])))


def movement_shape(by_pair):
    """The per-tier share-of-movers band across the season pairs, so the shape has its own yardstick.

    by_pair: {pair_key: tier table}. Returns {tier_label: season_band of share_of_movers} — the real side's
    band is what a Mu league's shape is read against, pair by pair and in aggregate.
    """
    out = {}
    for table in by_pair.values():
        for row in table.get("tiers") or []:
            if row.get("share_of_movers") is not None:
                out.setdefault(row["label"], {})[table["pair"]] = row["share_of_movers"]
    return {label: season_band(vals) for label, vals in out.items()}


def real_movement_tiers(seasons, per_season_team, drafted):
    """{pair_key: tier table} for the real side: the shape beside A5, per season pair.

    seasons: the seasons to pair up. per_season_team: {season: {player: (team, games)}} — the same dict
    build_targets' aggregate reads, so the two cannot disagree about who was eligible. drafted:
    {player: {"w_av", "probowls"}} from draft_picks, the only source of either real quality axis.

    Eligibility is A5's rule (a team and >= 8 games in both seasons). The ranked cohort is the drafted
    eligible players, ranked on career wAV; the rest are the `unrated` class. The honours axis is reported
    beside the tiers. The aggregate is NOT computed here — nothing in this function can change A5.
    """
    out = {}
    for prev_s, cur_s in zip(seasons, seasons[1:]):
        before, after = per_season_team.get(prev_s) or {}, per_season_team.get(cur_s) or {}
        eligible = {}
        for gid, (team_b, games_b) in after.items():
            earlier = before.get(gid)
            if not earlier:
                continue
            team_a, games_a = earlier
            if games_a >= 8 and games_b >= 8 and team_a and team_b:
                eligible[gid] = team_a != team_b
        quality = {gid: drafted[gid]["w_av"] for gid in eligible if gid in drafted}
        honours = {gid: ("2+ Pro Bowls" if drafted[gid]["probowls"] >= 2
                         else "1 Pro Bowl" if drafted[gid]["probowls"] == 1 else "no Pro Bowl")
                   for gid in eligible if gid in drafted}
        table = movement_tier_table(eligible, quality)
        moved = sum(1 for value in eligible.values() if value)
        table.update({"pair": pair_key(prev_s, cur_s), "from_season": prev_s, "to_season": cur_s,
                      "eligible": len(eligible), "moved": moved,
                      "rate": round(moved / len(eligible), 4) if eligible else None,
                      "honours": movement_strata({gid: moved_ for gid, moved_ in eligible.items()
                                                  if gid in honours}, honours)})
        out[table["pair"]] = table
    return out


def pooled_strata(tables, key="tiers", include=()):
    """Sum a stratified axis over every pair: [{label, eligible, moved, rate, shares}] for the whole window.

    With the default `key="tiers"`, pools the three quality tiers over the **ranked** cohort/movers (`include=()`),
    matching `movement_tier_table` and `movement_shape`. `include` may name dict/list row keys (e.g.
    `key="ranked", include=("unrated",)` for coverage over the whole eligible cohort).
    """
    groups = {}
    for table in tables:
        raw = table.get(key)
        if isinstance(raw, dict):
            rows = [raw] if raw.get("eligible") else []
        else:
            rows = list(raw or [])
        for extra in include:
            row = table.get(extra)
            if isinstance(row, dict) and row.get("eligible"):
                rows.append(row)
            elif isinstance(row, list):
                rows.extend(r for r in row if r.get("eligible"))
        for row in rows:
            entry = groups.setdefault(row["label"], {"eligible": 0, "moved": 0})
            entry["eligible"] += row["eligible"]
            entry["moved"] += row["moved"]
    total = sum(e["eligible"] for e in groups.values())
    total_moved = sum(e["moved"] for e in groups.values())
    rows = [_movement_row(label, e["eligible"], e["moved"], total, total_moved)
            for label, e in groups.items()]
    return sorted(rows, key=lambda r: (-r["eligible"], str(r["label"])))


# ---------------------------------------------------------------- coaches

def coach_changes(games_rows, seasons):
    """Head-coach changes from per-game coach names.

    games_rows: iterable of (season, week, team, coach). Returns
      between_seasons  a new HC after the previous season, counted at the season he starts
      midseason        teams that used more than one HC inside a season
    """
    by_team = {}
    for season, week, team, coach in games_rows:
        if coach is None or team is None:
            continue
        by_team.setdefault((int(season), str(team)), []).append((int(week), str(coach)))

    season_coaches = {}
    for (season, team), rows in by_team.items():
        rows.sort()
        season_coaches[(season, team)] = (rows[0][1], rows[-1][1])

    between, midseason = {}, {}
    for (season, team), (first, last) in season_coaches.items():
        if first != last:
            midseason[season] = midseason.get(season, 0) + 1
        nxt = season_coaches.get((season + 1, team))
        if nxt is not None and nxt[0] != last:
            between[season + 1] = between.get(season + 1, 0) + 1

    seasons = set(seasons)
    return (season_band({s: between.get(s, 0) for s in seasons}),
            season_band({s: midseason.get(s, 0) for s in seasons}))


# ---------------------------------------------------------------- trades

def season_windows(game_rows):
    """{season: (first date, last date)} across every game type, from (season, gameday) rows."""
    out = {}
    for season, day in game_rows:
        if season is None or day is None:
            continue
        try:
            d = dt.date.fromisoformat(str(day)[:10])
        except ValueError:
            continue
        lo, hi = out.get(int(season), (d, d))
        out[int(season)] = (min(lo, d), max(hi, d))
    return out


def trade_counts(trade_rows, seasons, windows=None):
    """Trades per season from nflverse trades.csv rows (one row per asset).

    A trade is one trade_id. 'player' when any of its rows names a player (pfr_id).

    With `windows` ({season: (first game, last game)}) the trades are split by date:
      in_season  from the season's first game to its last game (Week 1 through the Super Bowl; the NFL's
                 deadline in early November means almost all of them fall in September-November)
      offseason  everything else (March free agency, the draft, and the September cutdown week before Week 1)

    The split matters: Mu's weekly trade engine runs during the season, and the real in-season rate is roughly
    a fifth of the offseason rate. Note that moving the in-season start from "first game" to "September 1"
    adds the cutdown-week trades — about 4 a season — which is enough to move the total by ~30%.
    """
    trades = {}
    for row in trade_rows:
        season = row.get("season")
        tid = row.get("trade_id")
        if season is None or tid is None:
            continue
        key = (int(float(season)), str(tid))
        entry = trades.setdefault(key, {"player": False, "date": None})
        if row.get("pfr_id"):
            entry["player"] = True
        day = row.get("trade_date")
        if day and (entry["date"] is None or str(day) < entry["date"]):
            entry["date"] = str(day)

    per, per_player, in_season, off_season = {}, {}, {}, {}
    for (season, _tid), entry in trades.items():
        per[season] = per.get(season, 0) + 1
        if entry["player"]:
            per_player[season] = per_player.get(season, 0) + 1
        if windows and entry["date"]:
            lo, hi = windows.get(season, (None, None))
            if lo is not None:
                try:
                    day = dt.date.fromisoformat(entry["date"][:10])
                except ValueError:
                    day = None
                if day is not None:
                    if lo <= day <= hi:
                        in_season[season] = in_season.get(season, 0) + 1
                    else:
                        off_season[season] = off_season.get(season, 0) + 1
    seasons = set(seasons)
    out = {"all": season_band({s: per.get(s, 0) for s in seasons}),
           "with_player": season_band({s: per_player.get(s, 0) for s in seasons})}
    if windows:
        out["in_season"] = season_band({s: in_season.get(s, 0) for s in seasons})
        out["offseason"] = season_band({s: off_season.get(s, 0) for s in seasons})
    return out


# ---------------------------------------------------------------- in-season signings (FA-1c, PFR offline cache)

PFR_SIGNING_RE = re.compile(r"\b(?:(?:re-)?signed|claimed)\b", re.IGNORECASE)
_PFR_PS_DET = r"(?:the\s+team's\s+|their\s+own\s+|their\s+|own\s+|the\s+|a\s+)"
_PFR_PS_TEAM_TO = r"(?:the\s+(?:(?-i:[A-Z])[A-Za-z'.-]*\s+|\d+ers\s+){1,3})"
PFR_PRACTICE_SQUAD_RE = re.compile(
    rf"\bto\s+(?:{_PFR_PS_DET}|{_PFR_PS_TEAM_TO})?practice\s+squad\b"
    rf"|\b(?:from|off)(?:\s+of)?\s+{_PFR_PS_DET}?practice\s+squad\b"
    r"(?!\s+of\s+(?:the\s+)?(?-i:[A-Z0-9]))",
    re.IGNORECASE,
)
PFR_FUTURE_RE = re.compile(r"\breserve/futures?\b|\bfutures?\s+(?:contract|deal)s?\b", re.IGNORECASE)
PFR_EXCLUDE_RE = re.compile(r"\bextensions?\b|restructur", re.IGNORECASE)
PFR_CLAIMED_PASSIVE_RE = re.compile(
    r"(?i:\b(?:was|were)\s+claimed\b)"
    r"|\b(?i:claimed)\b[^(,;]*?\bby\s+(?:(?i:the)\s+)?[A-Z0-9]"
)
PFR_CLAUSE_SPLIT_RE = re.compile(
    r";\s*|\s+and\s+(?=(?:re-)?signed\b|waived\b|released\b|placed\b|activated\b|claimed\b|traded\b|promoted\b|elevated\b|designated\b|cut\b)",
    re.IGNORECASE,
)
_PFR_TRAILING_PHRASE_RE = re.compile(
    r"\s+(?:to|off|from|via|for)\s+(?:a|an|the|their|one|two|three|four|five|\d|waivers|practice|active)\b.*$",
    re.IGNORECASE,
)
_PFR_LEADIN_RE = re.compile(r"^(?:[a-z0-9'\-]+\s+)+(?=[A-Z])")
_PFR_SEGMENT_SPLIT_RE = re.compile(
    r"(?:,\s*(?:and\s+)?|\s+and\s+)(?!(?:Jr\.?|Sr\.?|II|III|IV|V)\b)(?=(?:[a-z]+\s+)*[A-Z])"
)
_PFR_NAME_SUFFIX_RE = re.compile(r"^(?:Jr\.?|Sr\.?|II|III|IV|V)$")
_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
_DATE_TEXT_RE = re.compile(
    r"\b(January|Jan|February|Feb|March|Mar|April|Apr|May|June|Jun|July|Jul|"
    r"August|Aug|September|Sept|Sep|October|Oct|November|Nov|December|Dec)"
    r"\.?\s+(\d{1,2})(?:,\s*(\d{4}))?\b",
    re.IGNORECASE,
)
_DATE_SLASH_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_DATE_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_HTML_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)


def _parse_tx_date(text, season=None):
    """Parse a PFR transaction date string into dt.date, or None."""
    if not text:
        return None
    s = str(text).strip()
    m = _DATE_ISO_RE.search(s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = _DATE_SLASH_RE.search(s)
    if m:
        try:
            return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    m = _DATE_TEXT_RE.search(s)
    if m:
        month = _MONTHS[m.group(1).lower()]
        day = int(m.group(2))
        if m.group(3):
            year = int(m.group(3))
        elif season is not None:
            year = int(season) + (1 if month <= 7 else 0)
        else:
            return None
        try:
            return dt.date(year, month, day)
        except ValueError:
            return None
    return None


def _count_players_in_span(span):
    """Count distinct players named in a post-verb span (trailing phrases already stripped)."""
    if not span:
        return 1
    players = []
    for part in re.split(r",\s*(?:and\s+)?|\s+and\s+", span):
        token = _PFR_LEADIN_RE.sub("", part.strip(" ,.;:"))
        if not token or _PFR_NAME_SUFFIX_RE.match(token):
            continue
        if not token[0].isupper():
            continue
        players.append(token)
    return max(1, len(players))


def _count_clause_players(clause):
    """Count distinct players named in a single PFR signing/claim clause."""
    matches = list(PFR_SIGNING_RE.finditer(clause))
    if matches:
        span = clause[matches[-1].end():].strip(" ,.;:")
        segments = [seg.strip(" ,.;:") for seg in _PFR_SEGMENT_SPLIT_RE.split(span) if seg.strip(" ,.;:")]
        if len(segments) >= 2 and sum(1 for seg in segments if _PFR_TRAILING_PHRASE_RE.search(seg)) >= 2:
            total = 0
            for seg in segments:
                head = _PFR_TRAILING_PHRASE_RE.sub("", seg).strip(" ,.;:")
                if head:
                    total += _count_players_in_span(head)
            if total > 0:
                return total
    stripped = _PFR_TRAILING_PHRASE_RE.sub("", clause).strip(" ,.;:")
    matches = list(PFR_SIGNING_RE.finditer(stripped))
    if not matches:
        return 1
    span = stripped[matches[-1].end():].strip(" ,.;:")
    return _count_players_in_span(span)


def _segment_has_exclusion(text):
    return bool(
        PFR_PRACTICE_SQUAD_RE.search(text)
        or PFR_FUTURE_RE.search(text)
        or PFR_EXCLUDE_RE.search(text)
    )


def _count_mixed_clause_players(clause):
    """Handle clauses containing an exclusion phrase (e.g. mixed active-roster and practice-squad recipients)."""
    matches = list(PFR_SIGNING_RE.finditer(clause))
    if not matches:
        return 0
    span = clause[matches[-1].end():].strip(" ,.;:")
    if not span:
        return 0
    segments = [seg.strip(" ,.;:") for seg in _PFR_SEGMENT_SPLIT_RE.split(span) if seg.strip(" ,.;:")]
    if not segments:
        return 0
    phrases = []
    heads = []
    for seg in segments:
        m = _PFR_TRAILING_PHRASE_RE.search(seg)
        if m:
            phrases.append(m.group(0))
            heads.append(seg[:m.start()].strip(" ,.;:"))
        elif _segment_has_exclusion(seg):
            phrases.append(seg)
            heads.append("")
        else:
            phrases.append(None)
            heads.append(seg)
    # Propagate trailing phrases leftwards so "Signed A, B and C to the practice squad" excludes all three.
    carried = None
    for idx in range(len(phrases) - 1, -1, -1):
        if phrases[idx] is not None:
            carried = phrases[idx]
        else:
            phrases[idx] = carried
    if not any(p and _segment_has_exclusion(p) for p in phrases):
        return 0
    total = 0
    for head, phrase in zip(heads, phrases):
        if phrase and _segment_has_exclusion(phrase):
            continue
        if head:
            total += _count_players_in_span(head)
    return total


def is_active_roster_signing(description):
    """Count active-roster signings in a PFR transaction line (signed/re-signed, active-voice waiver claims,
    and cross-team practice-squad poaches; excludes practice-squad additions, same-team promotions, game-day
    elevations, reserve/futures deals, extensions, and restructures per JR's 2026-12-02 M-3396 & M-3411 rulings)."""
    if not description:
        return 0
    text = " ".join(str(description).split())
    count = 0
    for clause in PFR_CLAUSE_SPLIT_RE.split(text):
        c = clause.strip()
        if not c or not PFR_SIGNING_RE.search(c) or PFR_CLAIMED_PASSIVE_RE.search(c):
            continue
        if _segment_has_exclusion(c):
            count += _count_mixed_clause_players(c)
            continue
        count += _count_clause_players(c)
    return count


class _PFRTransactionsHTMLParser(HTMLParser):
    """Extracts (date_str, text) rows from PFR transaction pages (both table and ul.page_index layouts)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.table_rows = []
        self.list_entries = []
        self._skip = 0
        self._in_tr = False
        self._in_cell = False
        self._cell_parts = []
        self._cur_row = []
        self._in_li = False
        self._in_date_tag = False
        self._li_date = []
        self._in_p = False
        self._p_parts = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
            return
        if tag == "tr":
            self._in_tr = True
            self._cur_row = []
        elif self._in_tr and tag in ("th", "td"):
            self._in_cell = True
            self._cell_parts = []
        elif tag == "li":
            self._in_li = True
            self._li_date = []
        elif self._in_li and tag in ("span", "strong", "b") and not self._in_p:
            self._in_date_tag = True
        elif self._in_li and tag == "p":
            self._in_p = True
            self._p_parts = []
        elif tag == "p" and not self._in_li and not self._in_tr:
            cls = a.get("class") or ""
            if "tx" in cls or "transaction" in cls or not cls:
                self._in_p = True
                self._p_parts = []

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
            return
        if tag == "tr" and self._in_tr:
            if self._cur_row:
                self.table_rows.append(self._cur_row)
            self._in_tr = False
            self._cur_row = []
        elif self._in_tr and tag in ("th", "td") and self._in_cell:
            self._cur_row.append(" ".join("".join(self._cell_parts).split()))
            self._in_cell = False
            self._cell_parts = []
        elif self._in_li and tag in ("span", "strong", "b") and self._in_date_tag:
            self._in_date_tag = False
        elif tag == "p" and self._in_p:
            text = " ".join("".join(self._p_parts).split())
            if text:
                self.list_entries.append((" ".join("".join(self._li_date).split()), text))
            self._in_p = False
            self._p_parts = []
        elif tag == "li" and self._in_li:
            self._in_li = False
            self._in_date_tag = False
            self._li_date = []

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_cell:
            self._cell_parts.append(data)
        if self._in_p:
            self._p_parts.append(data)
        elif self._in_date_tag or (self._in_li and not self._in_p):
            self._li_date.append(data)


def parse_pfr_transactions(content, season, fmt="html"):
    """Parse cached PFR transaction HTML or CSV text -> [{"date": dt.date, "description": str}]."""
    out = []
    if fmt == "csv":
        reader = csv.DictReader(content.splitlines())
        for row in reader:
            norm = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k}
            d = _parse_tx_date(norm.get("date") or norm.get("tx_date"), season=season)
            desc = norm.get("transaction") or norm.get("description") or norm.get("desc") or norm.get("notes") or ""
            if d is not None and desc:
                out.append({"date": d, "description": desc})
        return out

    # Unwrap HTML comments (PFR places some tables inside <!-- ... -->)
    expanded = _HTML_COMMENT_RE.sub(lambda m: "\n" + m.group(1) + "\n", content)
    parser = _PFRTransactionsHTMLParser()
    parser.feed(htmllib.unescape(expanded))
    parser.close()

    for row in parser.table_rows:
        if len(row) < 2:
            continue
        d = _parse_tx_date(row[0], season=season)
        if d is None:
            continue
        desc = " ".join(c for c in row[1:] if c).strip()
        if desc:
            out.append({"date": d, "description": desc})

    for date_text, text in parser.list_entries:
        d = _parse_tx_date(date_text, season=season) or _parse_tx_date(text, season=season)
        if d is not None and text:
            out.append({"date": d, "description": text})
    out.sort(key=lambda r: r["date"])
    return out


def find_cached_pfr_transactions(seasons, search_dirs=None):
    """Locate locally cached PFR transaction files in `data/history/.cache/` or `data/tuning/`
    (never makes network requests). Returns {season: (path, fmt)}."""
    dirs = list(search_dirs) if search_dirs is not None else [HISTORY_CACHE_DIR, OUT_DIR]
    found = {}
    for s in seasons:
        for d in dirs:
            if not d:
                continue
            for ext, fmt in ((".html", "html"), (".htm", "html"), (".csv", "csv")):
                p = os.path.join(d, f"pfr_transactions_{s}{ext}")
                if os.path.isfile(p):
                    found[s] = (p, fmt)
                    break
            if s in found:
                break
    return found


def in_season_signing_counts(tx_by_season, seasons, windows, team_games_by_season):
    """Compute FA-1c real-NFL in-season signing rates from parsed PFR transactions (pure)."""
    per_signings, per_team_games, per_rate = {}, {}, {}
    for s in sorted(set(seasons)):
        if s not in tx_by_season:
            continue
        lo, hi = windows.get(s, (None, None))
        tg = int(team_games_by_season.get(s) or 0)
        if lo is None or tg <= 0:
            continue
        cnt = sum(is_active_roster_signing(tx.get("description"))
                  for tx in tx_by_season[s]
                  if tx.get("date") is not None and lo <= tx["date"] <= hi)
        per_signings[s] = cnt
        per_team_games[s] = tg
        per_rate[s] = round(cnt / tg, 4)

    rule = (
        "active-roster signings (signed / re-signed, active-voice waiver claims, and cross-team "
        "practice-squad poaches; excluding practice-squad additions, same-team promotions, game-day "
        "elevations, reserve/futures deals, extensions, and restructures) "
        "between first game and Super Bowl, divided by 2 * played games"
    )
    cached_seasons = sorted(per_rate)
    if not cached_seasons:
        return {
            "source": "Pro-Football-Reference transaction logs (not cached; automated fetch blocked by "
                      "Cloudflare HTTP 403 — place pfr_transactions_<season>.html in data/history/.cache/ "
                      "or data/tuning/ and re-run)",
            "available": False,
            "seasons_cached": [],
            "signings": {},
            "team_games": {"by_season": {str(s): int(team_games_by_season[s])
                                         for s in sorted(seasons) if team_games_by_season.get(s)}},
            "rate": {},
            "rule": rule,
        }
    return {
        "source": "Pro-Football-Reference cached transaction logs (data/history/.cache/ or data/tuning/)",
        "available": True,
        "seasons_cached": cached_seasons,
        "signings": season_band(per_signings),
        "team_games": season_band(per_team_games),
        "rate": season_band(per_rate),
        "rule": rule,
    }


# ---------------------------------------------------------------- careers

def player_careers(roster_rows):
    """{gsis_id: {active: set(season), any: set(season), pos: str}} from roster rows.

    roster_rows: iterable of dicts with gsis_id, season, status, position.
    """
    out = {}
    for row in roster_rows:
        gid = row.get("gsis_id")
        season = row.get("season")
        if not gid or season is None:
            continue
        try:
            s = int(float(season))
        except ValueError:
            continue
        e = out.setdefault(gid, {"active": set(), "any": set(), "pos": None})
        e["any"].add(s)
        if str(row.get("status") or "").upper() in ACTIVE_STATUSES:
            e["active"].add(s)
        if not e["pos"] and row.get("position"):
            e["pos"] = row["position"]
    return out


def career_tables(careers, drafted_ids, seasons):
    """{"all_players"|"drafted"|"undrafted": {group: band + share_10plus}} for careers ended inside the window."""
    lo_cut, hi_cut = min(seasons), max(seasons) - 1
    pools = {"all_players": {}, "drafted": {}, "undrafted": {}}
    for gid, c in careers.items():
        active = c["active"]
        if not active:
            continue
        last = max(active)
        if not (lo_cut <= last <= hi_cut):
            continue
        grp = group_of(c["pos"])
        if not grp:
            continue
        length = len(active)
        pools["all_players"].setdefault(grp, []).append(length)
        pool = "drafted" if gid in drafted_ids else "undrafted"
        pools[pool].setdefault(grp, []).append(length)
    career_length = {}
    for name, pool in pools.items():
        table = {}
        for grp in GROUP_ORDER:
            vals = pool.get(grp) or []
            if len(vals) < MIN_COHORT:
                continue
            b = band(vals)
            b["share_10plus"] = share_at_least(vals, 10)
            table[grp] = b
        career_length[name] = table
    return career_length


def retirement_ages(careers, players_by_id, seasons, drafted_ids):
    """{"all_players"|"drafted": {group: [age at last active season]}} for careers ended inside the window."""
    lo_cut, hi_cut = min(seasons), max(seasons) - 1
    out = {"all_players": {}, "drafted": {}}
    for gid, c in careers.items():
        active = c["active"]
        if not active:
            continue
        last = max(active)
        if not (lo_cut <= last <= hi_cut):
            continue
        grp = group_of(c["pos"])
        birth = (players_by_id.get(gid) or {}).get("birth")
        if not grp or not birth:
            continue
        try:
            age = (dt.date(last, 12, 31) - dt.date.fromisoformat(str(birth)[:10])).days / 365.25
        except ValueError:
            continue
        out["all_players"].setdefault(grp, []).append(age)
        if gid in drafted_ids:
            out["drafted"].setdefault(grp, []).append(age)
    return out


def cut_only_summary(careers, seasons):
    """How many players were on a roster but never with an active status, and what the mean looks like with them.

    This is the reconciliation with the widely quoted "average NFL career ~3 years": including players whose
    only roster appearance that year was CUT (never active) pulls the all-players mean down from ~4.2 to ~3.4.
    """
    lo_cut, hi_cut = min(seasons), max(seasons) - 1
    active_lengths, zeros = [], 0
    for c in careers.values():
        if c["active"]:
            if lo_cut <= max(c["active"]) <= hi_cut:
                active_lengths.append(len(c["active"]))
        elif c["any"]:
            if lo_cut <= max(c["any"]) <= hi_cut:
                zeros += 1
    n = len(active_lengths)
    if not n:
        return {}
    total = sum(active_lengths)
    return {"n_active": n, "cut_only": zeros,
            "mean_active_only": round(total / n, 2),
            "mean_including_cut_only": round(total / (n + zeros), 2),
            "share_cut_only": round(zeros / (n + zeros), 3)}


# ---------------------------------------------------------------- output

def build_targets(seasons=None, cache_refresh=False, pfr_dir=None):
    """Build the decision-target document. Reads nflverse CSVs through the shared cache and PFR logs offline."""
    seasons = list(seasons or DEFAULT_SEASONS)

    def path(release, name):
        # same cache naming as engines/tuning/targets.py, so files already downloaded are reused
        return _get(f"{NFLVERSE}/{release}/{name}", "nflverse_" + name, refresh=cache_refresh)

    def rows(p):
        with open(p, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    # --- games: coaches (regular season), season windows, and team-games for FA-1c
    all_games = rows(path("schedules", "games.csv"))
    windows = season_windows((r.get("season"), r.get("gameday")) for r in all_games)
    team_games_by_season = {}
    coach_rows = []
    for r in all_games:
        if not r.get("season"):
            continue
        s = int(r["season"])
        if s in seasons and r.get("game_type") in ("REG", "WC", "DIV", "CON", "SB"):
            played = "home_score" not in r or r.get("home_score") not in ("", "NA", None)
            if played:
                team_games_by_season[s] = team_games_by_season.get(s, 0) + 2
        if r.get("game_type") != "REG" or s > max(seasons):
            continue
        w = int(r.get("week") or 0)
        coach_rows.append((s, w, r.get("home_team"), r.get("home_coach")))
        coach_rows.append((s, w, r.get("away_team"), r.get("away_coach")))
    coach_between, coach_mid = coach_changes(coach_rows, seasons)

    # --- players: birth dates, positions and PFR ids
    players_by_id = {}
    for r in rows(path("players", "players.csv")):
        gid = r.get("gsis_id")
        if gid:
            players_by_id[gid] = {"birth": r.get("birth_date"), "position": r.get("position"),
                                  "pfr": r.get("pfr_id")}

    # --- drafted pool and pick outcomes
    picks = rows(path("draft_picks", "draft_picks.csv"))
    drafted = {}
    for r in picks:
        gid = r.get("gsis_id")
        try:
            season = int(float(r["season"])) if r.get("season") else None
            rnd = int(float(r["round"])) if r.get("round") else None
            games_n = int(float(r["games"])) if r.get("games") else 0
            started = float(r["seasons_started"]) if r.get("seasons_started") else 0
            wav = float(r["w_av"]) if r.get("w_av") else 0
            probowls = int(float(r["probowls"])) if r.get("probowls") else 0
        except ValueError:
            continue
        if not gid or season is None:
            continue
        drafted[gid] = {"round": rnd, "season": season, "games": games_n, "started": started, "w_av": wav,
                        "probowls": probowls,
                        "position": r.get("position") or (players_by_id.get(gid) or {}).get("position"),
                        "pfr": ((players_by_id.get(gid) or {}).get("pfr")
                                or r.get("pfr_player_id"))}

    # --- rosters: career length, the definition that reproduces the published "~3 years"
    def roster_rows():
        for s in range(min(ROSTER_FIRST, min(seasons)), max(seasons) + 1):
            yield from rows(path("rosters", f"roster_{s}.csv"))

    careers = player_careers(roster_rows())
    career_length = career_tables(careers, set(drafted), seasons)
    ages = retirement_ages(careers, players_by_id, seasons, set(drafted))
    retirement_age = {pop: {grp: band(ages[pop][grp]) for grp in GROUP_ORDER
                            if len(ages[pop].get(grp, [])) >= MIN_COHORT}
                      for pop in ages}
    cut_only = cut_only_summary(careers, seasons)

    # --- stats: team movement (year over year, players with >=8 games in both seasons) and rookie usage
    per_season_team = {}
    for s in seasons:
        d = {}
        for r in rows(path("stats_player", f"stats_player_reg_{s}.csv")):
            gid = r.get("player_id")
            if not gid:
                continue
            try:
                g = int(float(r["games"])) if r.get("games") else 0
            except ValueError:
                g = 0
            team, prev = r.get("recent_team"), d.get(gid)
            d[gid] = (team or (prev[0] if prev else None), max(g, prev[1] if prev else 0))
        per_season_team[s] = d

    movement_eligible, movement_moved = {}, {}
    for prev_s, cur_s in zip(seasons, seasons[1:]):
        before, after = per_season_team.get(prev_s) or {}, per_season_team.get(cur_s) or {}
        eligible = moved = 0
        for gid, (team_b, games_b) in after.items():
            pa = before.get(gid)
            if not pa:
                continue
            team_a, games_a = pa
            if games_a >= 8 and games_b >= 8 and team_a and team_b:
                eligible += 1
                if team_a != team_b:
                    moved += 1
        movement_eligible[cur_s] = eligible
        movement_moved[cur_s] = moved

    movement = season_band({s: (round(movement_moved[s] / movement_eligible[s], 3)
                                if movement_eligible.get(s) else None) for s in seasons[1:]})
    movement_players = season_band({s: movement_moved.get(s, 0) for s in seasons[1:]})
    movement_tier_pairs = real_movement_tiers(seasons, per_season_team, drafted)

    # --- rookie usage: games appeared in (PFR snap counts, any snap) in a rookie's first season,
    # skill positions only (linemen have no stat line), rounds 1-7, same A7 cohort as decision_compare.
    snap_games = load_pfr_snap_games(
        seasons, lambda s: path("snap_counts", f"snap_counts_{s}.csv"))
    rookie_game_pairs = []
    for gid, rec in drafted.items():
        s = rec["season"]
        if (s not in seasons or rec["round"] not in range(1, 8)
                or group_of(rec.get("position")) in (None, "OL")):
            continue
        rookie_game_pairs.append((snap_games.get(s, {}).get(rec.get("pfr"), 0), s))

    def _usage_stats(games):
        return {
            "n": len(games),
            "median_games": band(games).get("median"),
            "share_8plus": share_at_least(games, 8),
            "share_12plus": share_at_least(games, 12),
            "share_16plus": share_at_least(games, 16),
        }

    rookie_stats = _usage_stats([g for g, _s in rookie_game_pairs])
    recent_stats = _usage_stats([g for g, s in rookie_game_pairs if s >= 2021])
    rookie_usage = {
        **rookie_stats,
        "source": SNAP_GAMES_SOURCE,
        "games_definition": SNAP_GAME_DEFINITION,
    }

    # --- draft outcomes by round (classes with at least three seasons to establish)
    by_round = {}
    draft_lo, draft_hi = min(seasons), max(seasons) - 4
    for gid, d in drafted.items():
        r = d["round"]
        if r is None or r < 1 or r > 7 or not (draft_lo <= d["season"] <= draft_hi):
            continue
        e = by_round.setdefault(r, {"games": [], "w_av": [], "started": []})
        e["games"].append(d["games"])
        e["w_av"].append(d["w_av"])
        e["started"].append(d["started"])
    draft_by_round = {}
    for r, e in sorted(by_round.items()):
        gb, ab = band(e["games"]), band(e["w_av"])
        draft_by_round[str(r)] = {"n": len(e["games"]), "games": gb, "w_av": ab,
                                  "games_median": gb.get("median"), "w_av_median": ab.get("median"),
                                  "share_started_2plus": share_at_least(e["started"], 2)}

    # --- trades, split by whether they happen while the season is running
    trades = trade_counts(rows(path("trades", "trades.csv")), seasons, windows)

    # --- in-season signings per team-game (FA-1c, local PFR cache only; never fetched over network)
    search_dirs = [pfr_dir] if pfr_dir is not None else None
    pfr_files = find_cached_pfr_transactions(seasons, search_dirs=search_dirs)
    tx_by_season = {}
    for s, (pfr_path, fmt) in pfr_files.items():
        with open(pfr_path, encoding="utf-8", errors="replace") as fh:
            tx_by_season[s] = parse_pfr_transactions(fh.read(), s, fmt=fmt)
    in_season_signings = in_season_signing_counts(tx_by_season, seasons, windows, team_games_by_season)

    top_season = max(seasons)
    tier_tables = list(movement_tier_pairs.values())
    movement_tiers = {
        "quality": f"career wAV (draft_picks.w_av), through {top_season} (accepted real-NFL proxy; JR 2026-12-01)",
        "cohort": "eligible = >=8 games in both seasons and a team in each season (A5's own rule); ranked = "
                  "the eligible players with a draft_picks row, who carry a career wAV",
        "tier_rule": "equal-mass thirds of the ranked cohort by career wAV, best first (ties broken by player "
                     "id, so boundary wAV ranges can overlap); the unrated class is every eligible player "
                     "with no draft row, reported on its own line and never forced into the bottom tier",
        "comparison_rule": "compare each tier's share_of_movers over ranked movers only (tier.moved / "
                           "ranked.moved; JR 2026-12-01, M-3331 F2), not its per-tier rate and not divided "
                           "by total movers including unrated: OVR and wAV share no scale, and equal-mass "
                           "thirds over ranked movers keep the real and Mu baselines identical (~1/3 each)",
        "proxy_warning": "career wAV is a career measure, not a season one (accepted proxy, JR 2026-12-01): it "
                         f"reads a player's whole career through {top_season}, so a move followed by a strong "
                         "career is counted in the top tier, and the recent pairs are less settled for "
                         "players who arrived late",
        "by_pair": movement_tier_pairs,
        "shape": movement_shape(movement_tier_pairs),
        "pooled": {"tiers": pooled_strata(tier_tables),
                   "coverage": pooled_strata(tier_tables, key="ranked", include=("unrated",)),
                   "honours": pooled_strata(tier_tables, key="honours")},
    }

    return {
        "meta": {
            "source": "nflverse releases: rosters, players, draft_picks, schedules, trades, stats_player (reg), "
                      "snap_counts (pfr_snap_counts for A7 games)",
            "rookie_usage_source": {
                "source": SNAP_GAMES_SOURCE,
                "game_definition": SNAP_GAME_DEFINITION,
                "reproduce": "python3 -m tools.a7_snap_baseline --skip-mu",
                "season_sets": {
                    "full_2015_2025": {"seasons": [min(seasons), max(seasons)], **rookie_stats},
                    "recent_2021_2025": {"seasons": [2021, 2025], **recent_stats},
                    "note": "the target uses the full 2015-2025 cohort (M-5064); 2021-2025 is "
                            "reference only (2015-2020 are 16-game seasons, 2021-2025 17-game; "
                            "M-5066 F2, JR's call if changed)",
                },
            },
            "seasons": seasons,
            "career_window": f"careers ending {min(seasons)}-{max(seasons) - 1}",
            "career_definition": "distinct seasons on a roster with an active status (ACT/RES/DEV/PUP/SUS/RSN/NWT); "
                                 "CUT-only seasons excluded",
            "populations": "career_length reports all_players, drafted and undrafted; the ~3-year published "
                           "figure is the all_players mean, driven by undrafted churn; drafted players average ~6",
            "trade_split": "in_season = first game to last game of the season; offseason = March free agency, "
                           "the draft, and the September cutdown week before Week 1",
            "decisions": {
                "trade_split": "JR, 2026-11-08: the cutdown week counts as preseason, so in-season is Week 1 "
                               "through season end and the gate is 5-21 trades a season",
                "career_population": "JR, 2026-11-08: use the drafted cohort (median 5-6 seasons), for career "
                                     "length and retirement age alike. Confirmed by P3-06a (2026-11-12): Mu's "
                                     "2027 inflow on p2c was 247 entrants, 244 rookies, at least 224 drafted "
                                     "and at most 20 undrafted (92% drafted), roster bound 6.87-7.57 seasons, "
                                     "so the drafted cohort stands",
                "tolerances": "JR, 2026-11-08: median +/-1 season (+/-1.5 for QB/K/P); shares +/-10 points; "
                              "rates +/-20% relative",
                "averaging": "JR, 2026-11-08: per-season counts pass on a 3-season mean, and each season must "
                             "also sit inside the band",
                "scope": "JR, 2026-11-08: blockbusters, holdouts and the P3-06a inflow measurement are pre-2026 "
                         "scope; GM and coordinator changes are deferred to a post-2034 pass (no dataset; HC "
                         "changes act as the proxy for owner_hiring)",
                "status": "P0-2 settled; only the section-5 rejected-gate list awaits confirmation",
                "a5_tiers": "JR, 2026-12-01 (M-3319 / M-3331): A5 stays one aggregate gate on a rule that does not "
                            "change; the quality tiers are report-only evidence beside it, so a league that "
                            "churns its bench cannot read like one that moves its stars. Equal-mass thirds of "
                            "the ranked cohort (career wAV here, accepted proxy; mean OVR on the Mu side), "
                            "compared by tier.moved / ranked.moved (ranked movers only), with unrated reported "
                            "on its own line",
                "fa1": "JR, 2026-12-01 (M-3338 / M-3349): FA-1 measures free-agency resolution (FA-1a cross-team "
                       "acceptance, FA-1b signings by quality tier, FA-1c in-season signings per team-game). "
                       "FA-1c uses offline cached PFR transaction logs when present in data/history/.cache/ "
                       "(automated PFR fetch is blocked by Cloudflare HTTP 403), staying REPORT ONLY until cached",
            },
            "positions": {g: sorted(v) for g, v in GROUPS.items()},
        },
        "career_length": career_length,
        "career_length_reconciliation": cut_only,
        "retirement_age": retirement_age,
        "coach_changes": {"between_seasons": coach_between, "midseason": coach_mid},
        "trades": trades,
        "team_movement": {"rate": movement, "players": movement_players, "tiers": movement_tiers},
        "in_season_signings": in_season_signings,
        "draft_by_round": draft_by_round,
        "rookie_usage": rookie_usage,
    }


def report_markdown(doc):
    """Human-readable report of a decision-target document."""
    L = ["# Real-NFL decision targets", "",
         f"Source: {doc['meta']['source']}", f"Seasons: {doc['meta']['seasons'][0]}–{doc['meta']['seasons'][-1]}",
         f"Careers: {doc['meta']['career_window']}  ·  {doc['meta']['career_definition']}", ""]

    L += ["## Career length (seasons), by position", "",
          "The quoted '~3 year average career' is the **all players** figure; it is pulled down by undrafted "
          "churn. Drafted players average about twice that. Pick the population that matches who Mu puts on a "
          "roster.", "",
          "| Pos | all players med / mean | drafted med / mean | undrafted med / mean | 10+ (all) |",
          "|---|---:|---:|---:|---:|"]
    for grp in GROUP_ORDER:
        cells = []
        for pop in ("all_players", "drafted", "undrafted"):
            e = doc["career_length"][pop].get(grp) or {}
            cells.append(f"{e['median']:.0f} / {e['mean']:.1f}" if "median" in e else "—")
        allp = doc["career_length"]["all_players"].get(grp) or {}
        share = f"{allp['share_10plus']:.0%}" if "share_10plus" in allp else "—"
        L.append(f"| {grp} | " + " | ".join(cells) + f" | {share} |")

    rec = doc.get("career_length_reconciliation") or {}
    if rec.get("n_active"):
        L += ["", "### Reconciliation with the quoted ~3-year average", "",
              f"Players with at least one active season, careers ending in the window: **{rec['n_active']:,}**, "
              f"mean career **{rec['mean_active_only']}** seasons. Including the **{rec['cut_only']:,}** players "
              f"({rec['share_cut_only']:.0%}) whose only roster appearance was CUT, the mean falls to "
              f"**{rec['mean_including_cut_only']}** — which is the widely quoted figure. The difference is not "
              f"a data error: the quoted number counts everyone who ever signed, including camp bodies."]

    L += ["", "## Retirement age, by position (median; all players / drafted)", "",
          "| Pos | all players n | all median | drafted n | drafted median |",
          "|---|---:|---:|---:|---:|"]
    for grp in GROUP_ORDER:
        a = (doc["retirement_age"].get("all_players") or {}).get(grp) or {}
        d = (doc["retirement_age"].get("drafted") or {}).get(grp) or {}
        if "median" not in a:
            continue
        L.append(f"| {grp} | {a['n']} | {a['median']} | " +
                 (f"{d['n']} | {d['median']} |" if "median" in d else "— | — |"))

    for key, title in (("between_seasons", "Head-coach changes between seasons"),
                       ("midseason", "Teams with a mid-season head-coach change")):
        b = doc["coach_changes"][key]
        L += ["", f"## {title}", "",
              f"Band: **{b['lo']}–{b['hi']}** per season (median {b['median']}, mean {b['mean']})", "",
              "| Season | " + " | ".join(b["by_season"]) + " |",
              "|---|" + "---:|" * len(b["by_season"]),
              "| Count | " + " | ".join(str(v) for v in b["by_season"].values()) + " |"]

    for key, title in (("in_season", "Trades during the season (Week 1 → season end)"),
                       ("offseason", "Trades in the offseason (March, the draft, September cutdown)"),
                       ("with_player", "Trades involving a player, all year"),
                       ("all", "All trades, all year")):
        if key not in doc["trades"]:
            continue
        b = doc["trades"][key]
        L += ["", f"## {title}", "",
              f"Band: **{b['lo']}–{b['hi']}** per season (median {b['median']}, mean {b['mean']})", "",
              "| Season | " + " | ".join(b["by_season"]) + " |",
              "|---|" + "---:|" * len(b["by_season"]),
              "| Count | " + " | ".join(str(v) for v in b["by_season"].values()) + " |"]

    b = doc["team_movement"]["rate"]
    L += ["", "## Players changing teams (≥8 games both seasons)", "",
          f"Rate band: **{b['lo']:.1%}–{b['hi']:.1%}** (median {b['median']:.1%}); "
          f"about **{doc['team_movement']['players']['median']:.0f}** players a season", "",
          "| Season | " + " | ".join(b["by_season"]) + " |",
          "|---|" + "---:|" * len(b["by_season"]),
          "| Rate | " + " | ".join(f"{v:.1%}" for v in b["by_season"].values()) + " |"]

    t = doc["team_movement"].get("tiers") or {}
    if t.get("by_pair"):
        L += ["", "## Players changing teams, by quality tier (report only)", "",
              "The aggregate above is A5, and it stays the gate; this is the shape underneath it, because a "
              "league that churns its bench reads the same as one that moves its top players until the movers "
              "are split by quality.", "",
              f"- **Quality:** {t['quality']}. The real side has no Madden OVR, so its tier is Pro Football "
              "Reference AV, already read here for blockbusters — not the same scale as an OVR, and this table "
              "does not pretend it is.",
              f"- **Tiers:** {t['tier_rule']}.",
              f"- **Comparison rule:** {t['comparison_rule']}.",
              f"- **Proxy warning:** {t['proxy_warning']}.",
              f"- **Cohort:** {t['cohort']}.", "",
              "| Pair | rate | tier | wAV | eligible | moved | rate | share of cohort | share of movers |",
              "|---|---:|---|---:|---:|---:|---:|---:|---:|"]
        def _pct_s(v):
            return f"{v:.1%}" if v is not None else "—"

        for key, table in sorted(t["by_pair"].items()):
            for row in table["tiers"] + ([table["unrated"]] if table["unrated"]["eligible"] else []):
                q = (f"{row['quality_lo']:g}–{row['quality_hi']:g}" if "quality_lo" in row else "—")
                L.append(f"| {key} | {_pct_s(table.get('rate'))} | {row['label']} | {q} | {row['eligible']} | "
                         f"{row['moved']} | {_pct_s(row.get('rate'))} | {_pct_s(row.get('share_of_cohort'))} | "
                         f"{_pct_s(row.get('share_of_movers'))} |")
        L += ["", "*Tier shares (`top`, `middle`, `bench`) divide by the ranked cohort/movers; `unrated` divides "
                  "by the whole eligible cohort/movers. Equal-mass thirds break boundary wAV ties deterministically "
                  "by player id, so adjacent tier wAV ranges can overlap at a cut.*"]
        shape = t.get("shape") or {}
        if shape:
            L += ["", f"Across the {len(t['by_pair'])} pairs the top third supplied **"
                      f"{shape['top']['median']:.1%}** of the ranked movers (band {shape['top']['lo']:.1%}–"
                      f"{shape['top']['hi']:.1%}), the middle third {shape['middle']['median']:.1%} "
                      f"({shape['middle']['lo']:.1%}–{shape['middle']['hi']:.1%}) and the bench third "
                      f"{shape['bench']['median']:.1%} ({shape['bench']['lo']:.1%}–{shape['bench']['hi']:.1%}). "
                      "That is the real shape's yardstick: movement is close to quality-neutral, with each "
                      "ranked third supplying roughly a third of the ranked movers."]
        pooled = (t.get("pooled") or {}).get("honours") or []
        if pooled:
            L += ["", "### The same movement by Pro Bowl honours (native axis, pooled over the window)", "",
                  "An honours count is an observed class, not a percentile, so its groups are unequal; it is "
                  "reported beside the tiers, not in place of them. Both real axes come from "
                  "`draft_picks.csv`, so an undrafted Pro Bowler is missed — few enough to leave the shape "
                  "readable, and the unrated row above says how many eligible players have no draft row.", "",
                  "| honours | eligible | moved | rate | share of cohort | share of movers |",
                  "|---|---:|---:|---:|---:|---:|"]
            for row in pooled:
                L.append(f"| {row['label']} | {row['eligible']} | {row['moved']} | {_pct_s(row.get('rate'))} | "
                         f"{_pct_s(row.get('share_of_cohort'))} | {_pct_s(row.get('share_of_movers'))} |")


    L += ["", "## Draft by round", "",
          "| Round | n | median games | median wAV | share with 2+ started seasons |",
          "|---:|---:|---:|---:|---:|"]
    for r, e in doc["draft_by_round"].items():
        L.append(f"| {r} | {e['n']} | {e.get('games_median', '—')} | {e.get('w_av_median', '—')} | "
                 f"{e['share_started_2plus']:.0%} |")

    ru = doc.get("rookie_usage") or {}
    if ru.get("n"):
        L += ["", "## Rookie usage (first season, skill positions; PFR snap-count games)", "",
              f"n={ru['n']}  ·  median games {ru['median_games']}  ·  "
              f"share with 8+ games {ru['share_8plus']:.0%}  ·  12+ games {ru['share_12plus']:.0%}",
              "", f"Games source: `{ru.get('source', SNAP_GAMES_SOURCE)}` — "
              f"{ru.get('games_definition', SNAP_GAME_DEFINITION)}; drafted skill rookies, linemen excluded "
              "(same cohort as A7)."]

    iss = doc.get("in_season_signings") or {}
    if iss:
        L += ["", "## In-season signings per team-game (FA-1c, PFR)", "",
              f"- **Source:** {iss.get('source', '—')}",
              f"- **Rule:** {iss.get('rule', '—')}"]
        if iss.get("available") and (iss.get("rate") or {}).get("by_season"):
            rb = iss["rate"]
            sb = (iss.get("signings") or {}).get("by_season") or {}
            tb = (iss.get("team_games") or {}).get("by_season") or {}
            L += ["", f"Band: **{rb['lo']:.4f}–{rb['hi']:.4f}** per team-game "
                      f"(median {rb['median']:.4f}, mean {rb['mean']:.4f})", "",
                  "| Season | " + " | ".join(rb["by_season"]) + " |",
                  "|---|" + "---:|" * len(rb["by_season"]),
                  "| Signings | " + " | ".join(str(sb.get(s, "—")) for s in rb["by_season"]) + " |",
                  "| Team-games | " + " | ".join(str(tb.get(s, "—")) for s in rb["by_season"]) + " |",
                  "| Per team-game | " + " | ".join(f"{v:.4f}" for v in rb["by_season"].values()) + " |"]
        else:
            L += ["", "*No cached PFR transaction logs found on disk; FA-1c remains REPORT ONLY until "
                      "`pfr_transactions_<season>.html` files are placed in `data/history/.cache/` or `data/tuning/`.*"]
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m engines.tuning.decision_targets")
    ap.add_argument("--seasons", default=f"{DEFAULT_SEASONS[0]}-{DEFAULT_SEASONS[-1]}",
                    help="inclusive range, e.g. 2015-2025")
    ap.add_argument("--refresh", action="store_true", help="download the nflverse files again")
    ap.add_argument("--pfr-dir", default=None, help="directory containing cached pfr_transactions_<season>.html/.csv")
    ap.add_argument("--out", default=os.path.join(OUT_DIR, "decision_targets.json"))
    ap.add_argument("--report", default=os.path.join(OUT_DIR, "decision_targets.md"))
    a = ap.parse_args(argv)
    lo, hi = (int(x) for x in a.seasons.split("-"))
    doc = build_targets(range(lo, hi + 1), a.refresh, pfr_dir=a.pfr_dir)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
    with open(a.report, "w", encoding="utf-8") as fh:
        fh.write(report_markdown(doc))
    print(f"wrote {a.out}\nwrote {a.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
