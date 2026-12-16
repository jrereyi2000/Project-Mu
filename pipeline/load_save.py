"""
Loads a save-reader snapshot (pipeline/save_reader/pc_save_reader.mjs) into the database in one transaction
(docs/done/PC_MIGRATION_PLAN.md §5.1). The PC replacement for load_capture.py: players are matched on
players.madden_pgid (Madden's Player.PresentationId), so there is no name matching and no OCR check.

  python3 -m pipeline.load_save captures/<run>/save.json [--season N] [--commit]
                               [--personality-manifest PATH --personality-review PATH]

Without --commit the load runs and reports, then rolls back. --season defaults to the save's calendar year; the
save's own franchise year picks which games and season rows belong to it (older years are history Madden kept).

Writes, for that season:
  players / player_seasons   every Signed, PracticeSquad or FreeAgent player (a pgid not yet stored gets a new
                             players row); team, position, age, OVR, experience, dev trait, archetype
  player_attributes          each player's 54 native ratings (Speed, Acceleration, etc.) as JSONB, only when they
                             changed: a season baseline row, then a row per in-season change (none expected)
  games                      regular-season and playoff games, scheduled and completed (preseason skipped)
  team_stats                 quarter and OT scores plus Madden's team box score (SeasonGame team stat cache:
                             yards, first downs, 3rd/4th downs, turnovers, red zone, penalties, possession) for
                             completed games; completions from the player lines once Madden links them (a save
                             without a box score falls back to line totals)
  player_stats, game_stat_*  per-game lines: a game the save has lines for has its stored lines replaced
                             for the players it still lists as live, while a retired (or purged) player's
                             stored lines are kept — a reload of an already-loaded season must not erase
                             them (Madden purges old weeks, so a game with no lines in this save keeps what
                             it has; audit-cp 6e665cbc F1)
  season_stats, season_stat_* season totals (a player traded mid-season is summed across teams)
  player_career_counters     reader_version >= 10: Madden's career stat totals at each weekly load, keyed by the
                             last played week the row's delta covers (stage PRESEASON/OFFSEASON/PROBOWL for loads
                             with no game week); raw JSONB fields plus games_played; player_week_counters /
                             player_season_counters turn load-to-load differences into the counters the advanced
                             metrics read
  player_contracts (+ years)  every rostered player's contract: the season's ACTIVE rows are superseded first
  team_cap_seasons           reader_version >= 5: each real team's Team Salary strip from the save's cap fields (checked
                             against the Panthers' Team Salary screen in CAREER-WEEK1, 2026-11-02; team_cap_values)
  injuries                   the save's injured players for the league's current week (that week's rows replaced)
  game_highlights            scoring plays from SeasonGame.ScoringSummaries (Madden keeps only recent weeks);
                             a game whose highlights came from a capture keeps them
  team_seasons               reader_version >= 5: each real team's Madden team ratings (Team.TEAM_RATINGOVR / OFF /
                             DEF) as team_ovr / off_ovr / def_ovr (the row is created when the season has none; wins,
                             losses and the OCR-only rank columns are left alone)
  draft_prospects            reader_version >= 5: the coming class (season + 1) from the save's prospects (status Draft,
                             in DraftPlayer.InitialDraftRank order: projected pick, round 1-7 then UDFA, position,
                             archetype, age, height, weight, the save's OVR and the college through
                             pipeline/colleges.py (Madden's college list), NULL when unknown), only when that class has
                             no board yet: a scanned or already loaded board is kept, so its ids, mock drafts and
                             scouting links never move
  scout_prospect_ids /       every load (once 2027_01_21_scouting_reports.sql is applied): the coming class's permanent
  scout_prospect_ratings     prospect IDs (engines/prospect_ids.py; report `prospect_ids`: allocated / renamed /
                             collisions) and each Draft-status player's native ratings by prospect_uid (hidden;
                             pipeline/prospect_ratings.py)
  persona_lifecycle_*        with --personality-manifest/--personality-review (docs/in_progress/
                             PERSONALITY_DRAFT_INTEGRATION_PLAN.md §2.4, personality/lifecycle_store.py): the reviewed
                             lifecycle manifest previewed from this exact snapshot is applied in the same transaction,
                             then verified aliases are bound (db-player by pgid, the board rows written by this load as
                             draft:<class>:<capture>, unique scout:<class> keys) and reviewed import handoffs. Without
                             them the load observes only: report `personality` counts the people still unbound
                             (`pending`); nothing personality-related is written
  depth_charts               reader_version >= 4: every real team's Madden depth chart (35 positions x 6, best
                             first) as source MADDEN for the save's current week (pgid -> player id through the
                             players loaded; empty slots and players not loaded are skipped)
  league_state               current week from the save (never moves back; only for the league's season or the
                             next one); a save at an offseason stop also moves the league's current season to its
                             offseason week (M-4257 F1), so the league is in the offseason even when no Super Bowl
                             load did, and with --commit a `captures` row (mode `save`) for the run

The report also carries, for reader_version >= 4, `league_settings` (the four progression / regression slider records'
values and the dev-trait regression flag, null while unknown) and `settings_warnings` (every slider value that isn't 0:
Project Mu runs progression itself and expects all four sliders at 0 for every position and age, LS included).

Save lines are stored as line_source CAPTURED, season rows as source CAPTURE and contracts as source SCAN: all are
real data read from Madden, which is what readers treat those values as.
"""
import argparse
from collections import defaultdict
import json
import logging
import os
import re
import sys

import psycopg

from pipeline.capture_matching import db_player_name, park_moved_season_stats
from pipeline.coach_link import link_staff
from pipeline.colleges import college_name
from pipeline.commentary_names import SUFFIX_PATTERN, drop_suffixes, strip_accents
from pipeline.contracts import insert_contract, supersede_active, upsert_team_cap
from pipeline import draft_board
from pipeline.draft_board import write_board
from pipeline.ingest_prospects import Prospect
from pipeline.prospect_ratings import store_prospect_ratings
from engines import prospect_ids
from engines import depth_chart_engine
from engines import rookie_rule
from engines.season_state import record_offseason_stop, season_is_finished, snapshot_is_offseason

DSN = os.environ.get("DATABASE_URL", "host=localhost dbname=madden user=postgres password=postgres")
log = logging.getLogger(__name__)


class LoadError(Exception):
    pass


# ------------------------------------------------------------------ mapping ----
FREE_AGENT_TEAM_INDEX = 32
LOADED_STATUSES = ("Signed", "PracticeSquad", "FreeAgent")
ROOKIE_STAMP_STATUSES = ("Signed", "PracticeSquad")   # a rostered player's first season (M-4245 NEW-L2)
TEAM_ABBR_ALIASES = {"ARI": "AZ"}          # Madden's short name -> teams.abbreviation where they differ

# Madden 27 positions -> Project Mu's. Madden's depth chart shows ROLB as WILL (checked on the PC, 2026-10-29), so
# LOLB is SAM.
POSITIONS = {"LE": "LEDG", "RE": "REDG", "MLB": "MIKE", "LOLB": "SAM", "ROLB": "WILL"}

# Madden 27's TraitDevelopment enum gives two names to each stored value: College_Impact = Star (1), College_Star =
# Superstar (2), College_Elite = XFactor (3) (schema M27_620_0; the library reads back the first name). So the
# College_ names are the NFL tiers, not a separate scale.
DEV_TRAITS = {"Normal": "Normal", "Star": "Star", "Superstar": "Superstar", "XFactor": "X-Factor", "Hidden": "Hidden",
              "College_Impact": "Star", "College_Star": "Superstar", "College_Elite": "X-Factor"}

ARCHETYPE_WORDS = {"MantoMan": "Man To Man", "SmallerSpeedRusher": "Speed Rusher"}

PLAYOFF_WEEKS = {"WildcardPlayoff": (19, "WILD_CARD"), "DivisionalPlayoff": (20, "DIVISIONAL"),
                 "ConferencePlayoff": (21, "CONFERENCE"), "SuperBowl": (23, "SUPER_BOWL")}
# The last played week before each playoff round (week 22 is the Pro Bowl, which has no stored game).
PLAYOFF_PREVIOUS = {19: 18, 20: 19, 21: 20, 23: 21}
# A game that has been played. Madden 27's schema names the tie status `Tied` (value 4, shared with
# `LastComplete_`), never `Tie`; the reader emits the schema's own name, and `Tie` stays for older
# snapshots (M-3147 M-1: a complete season with one tied game was voided at 271/272).
FINISHED = ("HomeWon", "AwayWon", "Tied", "Tie", "LastComplete_")

# U1's READER_VERSION: the first reader that puts `career_stats` on every player. Older snapshots write no
# player_career_counters rows (the career totals were never captured).
CAREER_COUNTERS_READER_VERSION = 10
# reader_version 12 is the first reader that puts `open_negotiation` on every player (M-4932).
PLAYER_NEGOTIATIONS_READER_VERSION = 12


def position(madden_pos):
    return POSITIONS.get(madden_pos, madden_pos)


def dev_trait(madden_dev):
    if not madden_dev:
        return None
    return DEV_TRAITS.get(madden_dev, madden_dev)


def archetype(player_type):
    """'HB_PowerBack' -> 'Power Back', 'CB_MantoMan' -> 'Man To Man'."""
    if not player_type or "_" not in player_type:
        return player_type
    word = player_type.split("_", 1)[1]
    if word in ARCHETYPE_WORDS:
        return ARCHETYPE_WORDS[word]
    out = ""
    for i, ch in enumerate(word):
        if ch.isupper() and i and not word[i - 1].isupper():
            out += " "
        out += ch
    return out


def height_text(inches):
    return f"{inches // 12}'{inches % 12}\"" if inches else None


def game_week(week_type, week_index):
    """(week, game_type) for a game Project Mu stores, or None (preseason, Pro Bowl)."""
    if week_type == "RegularSeason":
        return week_index + 1, "REGULAR_SEASON"
    return PLAYOFF_WEEKS.get(week_type)


# ---------------------------------------------------------------- stat lines ----
def _ratio(a, b, digits=1, scale=1):
    return round(scale * a / b, digits) if b else None


def passer_rating(comp, att, yds, td, ints):
    if not att:
        return None
    clamp = lambda x: max(0.0, min(2.375, x))
    a = clamp((comp / att - 0.3) * 5)
    b = clamp((yds / att - 3) * 0.25)
    c = clamp(td / att * 20)
    d = clamp(2.375 - ints / att * 25)
    return round((a + b + c + d) / 6 * 100, 1)


def offense_cols(s):
    v = {
        "completions": s.get("PASSCOMPLETED", 0), "pass_attempts": s.get("PASSATTEMPTS", 0),
        "pass_yards": s.get("PASSYARDS", 0), "pass_tds": s.get("PASSTDS", 0), "interceptions": s.get("PASSINTS", 0),
        "pass_long": s.get("PASSLONGEST", 0), "pass_sacks": s.get("PASSSACKED", 0),
        "rush_attempts": s.get("RUSHATTEMPTS", 0), "rush_yards": s.get("RUSHYARDS", 0), "rush_tds": s.get("RUSHTDS", 0),
        "fumb": s.get("RUSHFUMBLES", 0), "rush_btk": s.get("RUSHBROKENTACKLES", 0),
        "rush_yac": s.get("RUSHYARDSAFTER1STHIT", 0), "rush_long": s.get("RUSHLONGEST", 0),
        "receptions": s.get("RECEIVECATCHES", 0), "rec_yards": s.get("RECEIVEYARDS", 0), "rec_tds": s.get("RECEIVETDS", 0),
        "rec_rac": s.get("RECEIVEYARDSAFTER", 0), "rec_long": s.get("RECEIVELONGEST", 0),
        "rec_drops": s.get("RECEIVEDROPS", 0), "rush_20plus": s.get("RUSH20YARDRUNS", 0),
    }
    return v


def offense_rates(v):
    v["pass_comp_pct"] = _ratio(v["completions"], v["pass_attempts"], scale=100)
    v["pass_ypa"] = _ratio(v["pass_yards"], v["pass_attempts"])
    v["pass_rating"] = passer_rating(v["completions"], v["pass_attempts"], v["pass_yards"], v["pass_tds"], v["interceptions"])
    v["rush_avg"] = _ratio(v["rush_yards"], v["rush_attempts"])
    v["rec_avg"] = _ratio(v["rec_yards"], v["receptions"])
    v["rec_rac_avg"] = _ratio(v["rec_rac"], v["receptions"])
    return v


# Madden's DEFTACKLES is solo tackles and ASSDEFTACKLES assists; the in-game box score's tackle column is their sum
# (checked on the PC, 2026-10-29). A sack is DLINESACKS plus half a sack per DLINEHALFSACK.
def defense_cols(s):
    solo, ast = s.get("DEFTACKLES", 0), s.get("ASSDEFTACKLES", 0)
    v = {
        "solo": solo, "assists": ast, "tackles": solo + ast, "tfl": s.get("DEFTACKLESFORLOSS", 0),
        "sacks": s.get("DLINESACKS", 0) + 0.5 * s.get("DLINEHALFSACK", 0), "ints": s.get("DSECINTS", 0),
        "int_yds": s.get("DSECINTRETURNYARDS", 0), "int_long": s.get("DSECINTLONGESTRETURN", 0),
        "deflections": s.get("DEFPASSDEFLECTIONS", 0), "forced_fumbles": s.get("DLINEFORCEDFUMBLES", 0),
        "fumble_recoveries": s.get("DLINEFUMBLERECOVERIES", 0), "fumble_yds": s.get("DLINEFUMBLERECOVERYYARDS", 0),
        "blocks": s.get("DLINEBLOCKS", 0), "safeties": s.get("DLINESAFETIES", 0),
        "tds": s.get("DSECINTTDS", 0) + s.get("DLINEFUMBLETDS", 0),
        "big_hits": s.get("BIGHITS", 0), "catches_allowed": s.get("CTHALLOWED", 0),
    }
    return v


def defense_rates(v):
    v["int_avg"] = _ratio(v["int_yds"], v["ints"])
    return v


def kicking_cols(s):
    return {
        "fgm": s.get("KICKFGMADE", 0), "fga": s.get("KICKFGATTEMPTS", 0), "fg_long": s.get("KICKFGLONGEST", 0),
        "fg_blocked": s.get("KICKFGBLOCKED", 0), "xpm": s.get("KICKEPMADE", 0), "xpa": s.get("KICKEPATTEMPTS", 0),
        "xp_blocked": s.get("KICKEPBLOCKED", 0),
        "fgm_29": s.get("KICKFGMADE29ORLESS", 0), "fga_29": s.get("KICKFGATTEMPTS29ORLESS", 0),
        "fgm_39": s.get("KICKFGMADE30TO39", 0), "fga_39": s.get("KICKFGATTEMPTS30TO39", 0),
        "fgm_49": s.get("KICKFGMADE40TO49", 0), "fga_49": s.get("KICKFGATTEMPTS40TO49", 0),
        "fgm_50": s.get("KICKFGMADE50ORMORE", 0), "fga_50": s.get("KICKFGATTEMPTS50ORMORE", 0),
        "kickoffs": s.get("KICKNUMKICKOFFS", 0), "touchbacks": s.get("KICKTOUCHBACKS", 0),
    }


def kicking_rates(v):
    v["fg_pct"] = _ratio(v["fgm"], v["fga"], scale=100)
    v["xp_pct"] = _ratio(v["xpm"], v["xpa"], scale=100)
    return v


def punting_cols(s):
    return {
        "punts": s.get("PUNTATTEMPTS", 0), "yards": s.get("PUNTYARDS", 0), "net_yards": s.get("PUNTNETYARDS", 0),
        "blocked": s.get("PUNTBLOCKED", 0), "inside_20": s.get("PUNTIN20", 0), "touchbacks": s.get("PUNTTOUCHBACKS", 0),
        "longest": s.get("PUNTLONGEST", 0),
    }


def punting_rates(v):
    v["average"] = _ratio(v["yards"], v["punts"])
    v["net_average"] = _ratio(v["net_yards"], v["punts"])
    return v


def return_cols(prefix):
    def cols(s):
        return {"returns": s.get(f"{prefix}ATTEMPTS", 0), "yards": s.get(f"{prefix}YARDS", 0),
                "tds": s.get(f"{prefix}TDS", 0), "longest": s.get(f"{prefix}LONGEST", 0)}
    return cols


def return_rates(v):
    v["average"] = _ratio(v["yards"], v["returns"])
    return v


def blocking_cols(s):
    return {"sacks_allowed": s.get("OLINESACKSALLOWED", 0), "pancakes": s.get("OLINEPANCAKES", 0)}


# (game table, season table, Madden fields -> columns, rates from the summed columns). Every Madden stat row is
# run through every group; a group whose columns are all zero for that row adds nothing.
GROUPS = {
    "offense": ("player_stats", "season_stats", offense_cols, offense_rates),
    "defense": ("game_stat_defense", "season_stat_defense", defense_cols, defense_rates),
    "kicking": ("game_stat_kicking", "season_stat_kicking", kicking_cols, kicking_rates),
    "punting": ("game_stat_punting", "season_stat_punting", punting_cols, punting_rates),
    "kickreturn": ("game_stat_kickreturn", "season_stat_kickreturn", return_cols("KRET"), return_rates),
    "puntreturn": ("game_stat_puntreturn", "season_stat_puntreturn", return_cols("PRET"), return_rates),
    "blocking": ("game_stat_blocking", "season_stat_blocking", blocking_cols, None),
}
LONGS = ("pass_long", "rush_long", "rec_long", "int_long", "fg_long", "longest")


def merge_into(acc, vals):
    """Sums counters and keeps the max of the longs (two Madden rows for one game or one season)."""
    for k, v in vals.items():
        if k in LONGS:
            acc[k] = max(acc.get(k, 0), v)
        else:
            acc[k] = acc.get(k, 0) + v
    return acc


def group_lines(rows):
    """Madden stat rows (one player, one game or one season) -> {group: columns} for the non-zero groups,
    plus downs_played / games_played / games_started taken as the max over the rows."""
    out, general = {}, {}
    for r in rows:
        s = r["stats"]
        for name, (_, _, cols, _) in GROUPS.items():
            vals = cols(s)
            if any(vals.values()):
                merge_into(out.setdefault(name, {}), vals)
        for src, col in (("DOWNSPLAYED", "downs_played"), ("GAMESPLAYED", "games_played"),
                         ("GAMESSTARTED", "games_started")):
            # Keep a present zero (a non-starter's GAMESSTARTED = 0), not just a positive count: games_started
            # and downs_played are counts, and NULL for a player who played reads as unknown (audit L3).
            if src in s and s[src] is not None:
                general[col] = max(general.get(col, 0), s[src])
    for name, vals in out.items():
        rates = GROUPS[name][3]
        if rates:
            rates(vals)
    # Drop an all-zero general group when the row carries no other stat group, so a bench player's empty stat
    # row does not add a zero box-score line.
    if general and (any(general.values()) or out):
        out["general"] = general
    return out


# --------------------------------------------------------------- contracts ----
# Madden money is in $10,000 units. A contract year's cap hit is SalaryYear[i] + BonusYear[i] (the bonus is
# already prorated per year), and CurrentYear is the index of this season: De'Von Achane's year 1 is 1050 + 327 =
# 1377 = his PLYR_CAPSALARY, $13.77M.
MONEY_UNIT = 10_000


def contract_values(c, season):
    """A snapshot contract -> insert_contract's keyword values (whole dollars). Cut penalty = the bonus still to be
    charged (it all accelerates on release); cut savings = this year's cap hit minus that penalty. Both are
    computed with that rule, not read from Madden."""
    length, cur_year = c["length"], c["current_year"]
    sal, bon = c["salary_by_year"], c["bonus_by_year"]
    hit = lambda i: (sal[i] if i < len(sal) else 0) + (bon[i] if i < len(bon) else 0)
    remaining = range(cur_year, length)
    penalty = sum(bon[i] for i in remaining if i < len(bon))
    return {
        "length": length,
        "years_remaining": max(length - cur_year, 0),
        "total_value": sum(hit(i) for i in range(length)) * MONEY_UNIT,
        "bonus": sum(bon[i] for i in range(length) if i < len(bon)) * MONEY_UNIT,
        "cut_penalty": penalty * MONEY_UNIT,
        "cut_savings": (hit(cur_year) - penalty) * MONEY_UNIT if cur_year < length else 0,
        "no_trade_clause": c.get("no_trade_clause", False),
        "incentive": None,
        "years": {season + i - cur_year: hit(i) * MONEY_UNIT for i in remaining},
    }


# ----------------------------------------------------------------- injuries ----
def words(enum_value):
    """'KneeACLSprain' -> 'KNEE ACL SPRAIN' (the injury report's upper-case style)."""
    out = ""
    for i, ch in enumerate(enum_value or ""):
        prev = enum_value[i - 1] if i else ""
        nxt = enum_value[i + 1] if i + 1 < len(enum_value) else ""
        if i and ch.isupper() and (prev.islower() or (nxt.islower() and prev.isupper())):
            out += " "
        out += ch
    return out.upper()


def injury_values(inj):
    """(injury_type, duration, weeks_remaining, is_ir) in the injury report's style ('WEEK TO WEEK', '2 - 4 WEEKS').
    A healed player Madden still has on IR has type Invalid_: no injury type."""
    lo, hi = max(inj.get("min_weeks") or 0, 0), max(inj.get("max_weeks") or 0, 0)
    if hi <= 1:
        duration, weeks = "WEEK TO WEEK", 1
    elif lo == hi:
        duration, weeks = f"{hi} WEEKS", hi
    else:
        duration, weeks = f"{lo} - {hi} WEEKS", hi
    kind = inj.get("type")
    return (words(kind) if kind and kind != "Invalid_" else None), duration, weeks, bool(inj.get("injured_reserve"))


# --------------------------------------------------------------- highlights ----
QUARTERS = {1: "Q1", 2: "Q2", 3: "Q3", 4: "Q4", 5: "OT"}
SCORE_TYPES = {6: "TOUCHDOWN", 7: "TOUCHDOWN", 8: "TOUCHDOWN", 3: "FIELD GOAL", 2: "SAFETY"}
CONVERSION_TYPES = {1: "EXTRA POINT", 2: "TWO-POINT CONVERSION"}


def scoring_highlights(game, home_abbr, away_abbr):
    """SeasonGame scoring summaries -> game_highlights plays (the shape engines/game_script_engine reads: quarter,
    clock, play_type, play, points, team, scoring). Madden sometimes counts a touchdown's conversion in the
    touchdown's row (0 -> 7) and sometimes only in the next row's score before, so the walk keeps a running score:
    any gap between it and a row's score before (or the final) is that side's conversion, at the previous play's
    time. The plays always add up to the final score."""
    plays = sorted(game.get("scoring_plays") or [], key=lambda p: (p["quarter"], -p["seconds_left"]))
    sides = (("home", home_abbr), ("away", away_abbr))
    running = {"home": 0, "away": 0}
    out, last = [], None

    def add(points, kind, at, abbr, conversion=False):
        quarter = QUARTERS.get(at["quarter"], "OT")
        clock = f"{at['seconds_left'] // 60}:{at['seconds_left'] % 60:02d}"
        out.append({"quarter": quarter, "clock": clock, "play_type": kind,
                    "play": f"{abbr} {kind}{' GOOD' if conversion else ''}", "points": points, "team": abbr,
                    "scoring": True, "source": "SAVE"})

    def catch_up(target, at):
        for side, abbr in sides:
            gap = target[side] - running[side]
            if gap > 0 and at is not None:
                add(gap, CONVERSION_TYPES.get(gap, "SCORE"), at, abbr, conversion=gap in CONVERSION_TYPES)
                running[side] = target[side]

    for p in plays:
        catch_up({"home": p["home_before"], "away": p["away_before"]}, last)
        for side, abbr in sides:
            pts = p[f"{side}_after"] - max(p[f"{side}_before"], running[side])
            if pts > 0:
                add(pts, SCORE_TYPES.get(pts, "SCORE"), p, abbr)
                running[side] += pts
        last = p
    catch_up({"home": game["home_score"], "away": game["away_score"]}, last)
    return out


# -------------------------------------------------------------------- load ----
def team_ids(cur, snapshot):
    cur.execute("SELECT abbreviation, id FROM teams")
    by_abbr = {a: i for a, i in cur.fetchall() if a}
    ids, missing = {}, []
    for t in snapshot["teams"]:
        if t["team_index"] >= FREE_AGENT_TEAM_INDEX:
            continue
        abbr = TEAM_ABBR_ALIASES.get(t["short_name"], t["short_name"])
        if abbr in by_abbr:
            ids[t["team_index"]] = by_abbr[abbr]
        else:
            missing.append(t["short_name"])
    if missing:
        raise LoadError(f"teams not in the teams table: {', '.join(missing)}")
    return ids


def draft_values(p, teams):
    """Madden's per-player draft facts as players columns: (draft_round, draft_pick, draft_team_id). The reader
    (v9) normalizes PLYR_DRAFTROUND 63 / PLYR_DRAFTPICK 511 / PLYR_DRAFTTEAM 0 to None; a snapshot from an older
    reader simply has no keys, which is all None. draft_team_index is a 0-31 TeamIndex."""
    team_index = p.get("draft_team_index")
    return p.get("draft_round"), p.get("draft_pick"), teams.get(team_index) if team_index is not None else None


_NON_DECOMPOSING_FOLD = str.maketrans({
    "ø": "o", "Ø": "O",
    "æ": "ae", "Æ": "AE",
    "ð": "d", "Ð": "D",
    "þ": "th", "Þ": "TH",
    "ß": "ss",
    "ł": "l", "Ł": "L",
})


def _explicit_suffix(name):
    """Return normalized trailing suffix ('JR', 'SR', 'II'..'V') if present, else ''."""
    if not name:
        return ""
    m = SUFFIX_PATTERN.search(str(name).strip())
    return re.sub(r"[^A-Z0-9]", "", m.group(1).upper()) if m else ""


def normalize_player_name(name):
    """Canonical full-name key for identity matching: strip accents, drop suffixes (Jr/Sr/II-V),
    casefold, map hyphens to spaces, remove punctuation, and collapse whitespace."""
    if not name:
        return ""
    s = str(name).strip().translate(_NON_DECOMPOSING_FOLD)
    s = strip_accents(s)
    s = drop_suffixes(s)
    s = s.casefold().replace("-", " ")
    s = re.sub(r"[^a-z0-9\s]", "", s)
    return " ".join(s.split())


def same_player_identity(db_player, snap_p, teams=None):
    """True when a DB `players` row and a snapshot player dict represent the same person.

    Madden reuses `PresentationId` (`pgid`) after a player retires/is purged (e.g. for a new `Draft` prospect),
    so `madden_pgid` alone is not lifetime-unique across seasons. Mismatches when the snapshot slot is
    now a `Draft` prospect, when the normalized full name differs, or when both raw names carry differing
    explicit suffixes (e.g. 'Sr' vs 'Jr'); draft facts (round/pick/team) are NOT a Pass 1 veto because
    Mu's UDFA redraft rewrites them in the save.
    """
    if snap_p.get("status") == "Draft":
        return False
    snap_full = f"{snap_p.get('first_name') or ''} {snap_p.get('last_name') or ''}".strip()
    db_full = (db_player.get("full_name") or "").strip()
    if db_full and snap_full:
        s_db, s_snap = _explicit_suffix(db_full), _explicit_suffix(snap_full)
        if s_db and s_snap and s_db != s_snap:
            return False
        if normalize_player_name(db_full) != normalize_player_name(snap_full):
            return False
    elif db_player.get("player_name") and snap_full:
        snap_short = normalize_player_name(
            db_player_name(snap_p.get("first_name") or "", snap_p.get("last_name") or "")
        )
        db_short = normalize_player_name(db_player["player_name"])
        if db_short != snap_short and db_short != normalize_player_name(snap_full):
            return False
    return True


def _resolve_pass2_rematches(cleared_rows, snapshot, by_pgid, teams, report):
    """Match cleared DB rows to unmapped snapshot players by normalized name.

    Requires unique on BOTH sides (exactly one cleared DB row and one unmapped snapshot player per
    normalized name); otherwise requires a unique `(draft_round, draft_pick)` (then `draft_team_id`)
    tie-break on both sides, else leaves unmatched with a warning.
    """
    reclaim_by_name = defaultdict(list)
    for info in cleared_rows:
        key = normalize_player_name(info["full_name"] or "")
        if key:
            reclaim_by_name[key].append(info)

    unmapped_by_name = defaultdict(list)
    for p in snapshot["players"]:
        if p["status"] not in LOADED_STATUSES:
            continue
        if by_pgid.get(p["pgid"]) is not None:
            continue
        full = f"{p['first_name']} {p['last_name']}".strip()
        key = normalize_player_name(full)
        if key:
            unmapped_by_name[key].append(p)

    rematch_by_pgid = {}
    warnings = []
    for norm_name, snap_cands in unmapped_by_name.items():
        db_cands = reclaim_by_name.get(norm_name) or []
        if not db_cands:
            continue
        if len(db_cands) == 1 and len(snap_cands) == 1:
            c, s = db_cands[0], snap_cands[0]
            snap_full = f"{s.get('first_name') or ''} {s.get('last_name') or ''}".strip()
            s_db, s_snap = _explicit_suffix(c.get("full_name") or ""), _explicit_suffix(snap_full)
            d_round, _d_pick, d_team = draft_values(s, teams)
            suffix_conflict = bool(s_db and s_snap and s_db != s_snap)
            draft_conflict = (
                (c.get("draft_round") is not None and d_round is not None and c.get("draft_round") != d_round)
                or (c.get("draft_team_id") is not None and d_team is not None and c.get("draft_team_id") != d_team)
            )
            if suffix_conflict or draft_conflict:
                why = "differing suffixes" if suffix_conflict else "differing draft round/team"
                msg = (
                    f"pgid reclaim refused for {norm_name!r} ({why}: db pid {c['id']} "
                    f"{c.get('full_name')!r}, snap pgid {s.get('pgid')} {snap_full!r})"
                )
                log.warning(msg)
                warnings.append(msg)
            elif same_player_identity(c, s, teams):
                rematch_by_pgid[s["pgid"]] = c
            continue

        matched_db_ids = set()
        unmatched_snaps = []
        for s in snap_cands:
            d_round, d_pick, d_team = draft_values(s, teams)
            db_avail = [c for c in db_cands if c["id"] not in matched_db_ids]
            db_tied = [c for c in db_avail if c["draft_round"] == d_round and c["draft_pick"] == d_pick]
            snap_tied = [sp for sp in snap_cands if draft_values(sp, teams)[:2] == (d_round, d_pick)]
            match = None
            if len(db_tied) == 1 and len(snap_tied) == 1:
                match = db_tied[0]
            elif (len(db_tied) > 1 or len(snap_tied) > 1) and d_team is not None:
                db_tied2 = [c for c in db_tied if c["draft_team_id"] == d_team]
                snap_tied2 = [sp for sp in snap_tied if draft_values(sp, teams)[2] == d_team]
                if len(db_tied2) == 1 and len(snap_tied2) == 1:
                    match = db_tied2[0]
            if match is not None and same_player_identity(match, s, teams):
                rematch_by_pgid[s["pgid"]] = match
                matched_db_ids.add(match["id"])
            else:
                unmatched_snaps.append(s)
        unmatched_db = [c for c in db_cands if c["id"] not in matched_db_ids]
        if unmatched_db and unmatched_snaps:
            msg = (
                f"pgid reclaim ambiguous for {norm_name!r} "
                f"(db_pids={[c['id'] for c in unmatched_db]}, "
                f"snap_pgids={[sp.get('pgid') for sp in unmatched_snaps]}); leaving unmatched"
            )
            log.warning(msg)
            warnings.append(msg)
    if warnings:
        report["reclaim_warnings"] = warnings
    return rematch_by_pgid


def load_players(cur, snapshot, season, teams, report):
    cur.execute(
        "SELECT id, player_name, full_name, madden_pgid, draft_round, draft_pick, draft_team_id "
        "FROM players WHERE madden_pgid IS NOT NULL"
    )
    by_pgid = {}
    db_by_id = {}
    for pid, pname, full_name, pgid, d_round, d_pick, d_team in cur.fetchall():
        info = {
            "id": pid, "player_name": pname, "full_name": full_name,
            "madden_pgid": pgid, "draft_round": d_round, "draft_pick": d_pick, "draft_team_id": d_team,
        }
        by_pgid[pgid] = info
        db_by_id[pid] = info

    # Pass 1: detect reused pgids across ALL snapshot players (including Draft/Retired) and clear stale links.
    # Group by pgid first so a Draft row sharing a pgid with a matching Retired row does not clear the Retired
    # holder's link while no LOADED_STATUSES player claims the pgid; once a LOADED_STATUSES player owns the pgid,
    # check against LOADED_STATUSES rows so the live newcomer clears the old holder and takes madden_pgid cleanly.
    snap_by_pgid = defaultdict(list)
    for p in snapshot["players"]:
        if p.get("status") == "Deleted":
            continue
        pgid = p.get("pgid")
        if pgid is not None:
            snap_by_pgid[pgid].append(p)

    cleared_pgids = 0
    cleared_rows = []
    for pgid, db_info in list(by_pgid.items()):
        rows = snap_by_pgid.get(pgid)
        if not rows:
            continue
        loaded_rows = [r for r in rows if r.get("status") in LOADED_STATUSES]
        check_rows = loaded_rows if loaded_rows else rows
        if any(same_player_identity(db_info, r, teams) for r in check_rows):
            continue
        cur.execute("UPDATE players SET madden_pgid = NULL WHERE id = %s", (db_info["id"],))
        db_info["madden_pgid"] = None
        del by_pgid[pgid]
        cleared_rows.append(db_info)
        cleared_pgids += 1

    rematch_by_pgid = _resolve_pass2_rematches(cleared_rows, snapshot, by_pgid, teams, report)

    # NEW-1 Option 1 (M-4237): a load taken at an offseason stop reports the season that just finished while Madden
    # has already rolled every player's age and years pro into the coming year. That season's row is a record of a
    # season played, so its age and years_of_experience are frozen here (engines/season_state.py). The team and
    # released_week stay live: the offseason league office reads the season-S rows as the live roster all offseason
    # and only learns a deal expired when the next load clears the team (M-4245 NEW-H1, JR option (a) 2026-12-09).
    finished = season_is_finished(cur, season, snapshot)
    report["finished_season"] = finished
    stamped = 0

    ids, created, created_ids, drafted, rematched = {}, 0, {}, 0, 0
    for p in snapshot["players"]:
        if p["status"] not in LOADED_STATUSES:
            continue
        db_info = by_pgid.get(p["pgid"])
        pid = db_info["id"] if db_info is not None else None
        draft_round, draft_pick, draft_team = draft_values(p, teams)
        full = f"{p['first_name']} {p['last_name']}".strip()
        if pid is None:
            reclaim = rematch_by_pgid.get(p["pgid"])
            if reclaim is not None:
                pid = reclaim["id"]
                cur.execute(
                    "UPDATE players SET madden_pgid = %s, height = %s, weight = %s, player_number = %s, "
                    "retired_season = NULL WHERE id = %s",
                    (p["pgid"], height_text(p["height_in"]), p["weight_lbs"], p["jersey"], pid),
                )
                reclaim["madden_pgid"] = p["pgid"]
                by_pgid[p["pgid"]] = reclaim
                rematched += 1
            else:
                cur.execute("INSERT INTO players (player_name, full_name, height, weight, player_number, origin, "
                            "madden_pgid, draft_round, draft_pick, draft_team_id) "
                            "VALUES (%s, %s, %s, %s, %s, 'SAVE', %s, %s, %s, %s) RETURNING id",
                            (db_player_name(p["first_name"], p["last_name"]), full, height_text(p["height_in"]),
                             p["weight_lbs"], p["jersey"], p["pgid"], draft_round, draft_pick, draft_team))
                pid = cur.fetchone()[0]
                created += 1
                created_ids[pid] = p["pgid"]
        else:
            # A roster row clears a captured retirement (SEASON_CONTINUITY_PLAN D8): he is playing again.
            cur.execute("UPDATE players SET height = %s, weight = %s, player_number = %s, retired_season = NULL "
                        "WHERE id = %s", (height_text(p["height_in"]), p["weight_lbs"], p["jersey"], pid))
        if draft_round is not None:
            drafted += 1
        team = teams.get(p["team_index"]) if p["status"] != "FreeAgent" else None
        cur.execute(
            "INSERT INTO player_seasons (player_id, team_id, season, position, age, overall_rating, "
            "years_of_experience, dev_trait, archetype) "
            "VALUES (%(pid)s, %(team)s, %(season)s, %(pos)s, %(age)s, %(ovr)s, %(exp)s, %(dev)s, %(arch)s) "
            "ON CONFLICT (player_id, season) DO UPDATE SET "
            # a finished season keeps the age and experience it was played with; its team and released_week stay
            # live so the offseason league office still sees the roster moves Madden made (M-4245 NEW-H1)
            "team_id = EXCLUDED.team_id, "
            "position = EXCLUDED.position, "
            "age = CASE WHEN %(frozen)s::boolean THEN player_seasons.age ELSE EXCLUDED.age END, "
            "overall_rating = EXCLUDED.overall_rating, "
            "years_of_experience = CASE WHEN %(frozen)s::boolean THEN player_seasons.years_of_experience "
            "                           ELSE EXCLUDED.years_of_experience END, "
            "dev_trait = EXCLUDED.dev_trait, archetype = EXCLUDED.archetype, "
            "released_week = CASE WHEN EXCLUDED.team_id IS NOT NULL THEN NULL "
            "                     ELSE player_seasons.released_week END",
            dict(pid=pid, team=team, season=season, pos=position(p["position"]), age=p["age"],
                 ovr=p["overall"], exp=p["years_pro"], dev=dev_trait(p["dev_trait"]),
                 arch=archetype(p["archetype"]), frozen=finished))
        # the stamp: this load first records him in this season at experience 0, and the season isn't over. A
        # rostered status counts (M-4245 NEW-L2), and so does an exp-0 free agent the save's own season line shows
        # playing in S (M-4257 F2): a rookie cut before the database's first stamping load is still that season's
        # rookie. An exp-0 free agent with no games in the line is never stamped (a draftee parked on a roster row),
        # and the roster captures carry no free agents at all.
        stamps = p["status"] in ROOKIE_STAMP_STATUSES or (
            p["status"] == "FreeAgent" and (season_games_played(p, snapshot["season"]["franchise_year"]) or 0) > 0)
        if stamps and rookie_rule.stamp_rookie_season(cur, pid, season, p["years_pro"], finished=finished):
            stamped += 1
        ids[p["pgid"]] = (pid, team, position(p["position"]), db_player_name(p["first_name"], p["last_name"]))
    # F3: a cleared pid that was not re-matched is gone from the save's active rosters; mark released and supersede
    # any ACTIVE contract for this season so it doesn't linger on a team roster or cap sheet. This runs on a finished
    # season's load too (M-4245 NEW-H1): a retired veteran's reused pgid is exactly when the old holder must go.
    unrematched_pids = [info["id"] for info in cleared_rows if info["madden_pgid"] is None]
    if unrematched_pids:
        cur.execute(
            "UPDATE player_seasons SET team_id = NULL, released_week = COALESCE(released_week, 0) "
            "WHERE season = %s AND player_id = ANY(%s::int[]) AND team_id IS NOT NULL",
            (season, unrematched_pids),
        )
        cur.execute(
            "UPDATE player_contracts SET status = 'SUPERSEDED' "
            "WHERE season = %s AND player_id = ANY(%s::int[]) AND status = 'ACTIVE'",
            (season, unrematched_pids),
        )
    report["players"] = len(ids)
    report["players_created"] = created
    report["players_created_ids"] = created_ids
    report["players_drafted"] = drafted                       # this snapshot's loaded players with a Madden draft round
    report["players_undrafted"] = len(ids) - drafted
    report["pgids_cleared"] = cleared_pgids
    report["pgids_rematched"] = rematched
    report["pgids_cleared_unrematched"] = len(unrematched_pids)
    report["pgids_cleared_unrematched_ids"] = unrematched_pids
    report["rookie_season_stamped"] = stamped
    return ids


def load_player_negotiations(cur, snapshot, season, teams, players, report):
    """Store each player's live Madden contract negotiation (PersonaNegotiation Type MindsetConversation,
    Status Active; FreeAgentFrenzy rows are ignored, M-4949 F1) into player_negotiations for the GM trade engine
    (reader_version 12; M-4932). The season's rows are replaced on every load; a snapshot below reader_version 12
    or a database without the migration reports a skip and writes nothing, so an older snapshot still loads."""
    if snapshot.get("meta", {}).get("reader_version", 0) < PLAYER_NEGOTIATIONS_READER_VERSION:
        report["player_negotiations"] = f"reader_version < {PLAYER_NEGOTIATIONS_READER_VERSION}"
        return 0
    cur.execute("SELECT to_regclass('player_negotiations') IS NOT NULL")
    if not cur.fetchone()[0]:
        report["player_negotiations"] = "table missing"
        return 0
    cur.execute("DELETE FROM player_negotiations WHERE season = %s", (season,))
    n = 0
    for p in snapshot.get("players") or []:
        talk = p.get("open_negotiation")
        who = players.get(p.get("pgid"))
        if not talk or who is None or talk.get("type") != "MindsetConversation":
            continue
        team_index = talk.get("team_index")
        team_id = teams.get(team_index) if isinstance(team_index, int) else None
        cur.execute(
            "INSERT INTO player_negotiations (player_id, season, team_id, team_index, status, negotiation_type) "
            "VALUES (%s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (player_id, season) DO UPDATE SET team_id = EXCLUDED.team_id, "
            "team_index = EXCLUDED.team_index, status = EXCLUDED.status, "
            "negotiation_type = EXCLUDED.negotiation_type, observed_at = now()",
            (who[0], season, team_id, team_index, talk.get("status") or "Active", talk.get("type")),
        )
        n += 1
    report["player_negotiations"] = n
    return n


def load_player_draft_facts(cur, snapshot, teams, report):
    """Fill players.draft_round / draft_pick / draft_team_id from Madden's per-player fields (reader v9) for EVERY
    snapshot player that already has a players row, not only the roster statuses load_players writes: the A1/A2
    drafted cohort is careers that ENDED, and a Retired player never goes through load_players. A NULL column is
    filled; a stored value is never overwritten (the row may have been loaded before reader v9)."""
    cur.execute("SELECT madden_pgid, id, draft_round, draft_pick, draft_team_id, player_name, full_name "
                "FROM players WHERE madden_pgid IS NOT NULL")
    stored = {
        r[0]: (
            r[1],
            r[2],
            r[3],
            r[4],
            {"id": r[1], "draft_round": r[2], "draft_pick": r[3], "draft_team_id": r[4],
             "player_name": r[5], "full_name": r[6]},
        )
        for r in cur.fetchall()
    }
    filled = 0
    for p in snapshot.get("players") or []:
        old = stored.get(p["pgid"])
        if old is None or not same_player_identity(old[4], p, teams):
            continue
        draft_round, draft_pick, draft_team = draft_values(p, teams)
        if draft_round is None and draft_pick is None and draft_team is None:
            continue
        if not any(o is None and n is not None for o, n in zip(old[1:4], (draft_round, draft_pick, draft_team))):
            continue
        cur.execute("UPDATE players SET draft_round = COALESCE(draft_round, %s), draft_pick = COALESCE(draft_pick, %s), "
                    "draft_team_id = COALESCE(draft_team_id, %s) WHERE id = %s",
                    (draft_round, draft_pick, draft_team, old[0]))
        filled += 1
    report["players_draft_filled"] = filled


def retirement_season(snapshot, season):
    """The season a `Retired` player retired after. Madden marks retirement at the offseason start while the save
    still reports the season just finished, so that snapshot's own season is the retiring season; a player still
    `Retired` once the new preseason has started retired after the previous one."""
    wt = (snapshot.get("season") or {}).get("week_type") or (snapshot.get("season_info") or {}).get("week_type")
    return season - 1 if wt == "PreSeason" else season


def _match_unlinked_retiree(cands, snap_p, teams):
    """Pick the unique unlinked DB player matching a `Retired` snapshot row by identity, position, and draft facts."""
    full = f"{snap_p.get('first_name') or ''} {snap_p.get('last_name') or ''}".strip()
    s_snap = _explicit_suffix(full)
    d_round, d_pick, d_team = draft_values(snap_p, teams)
    snap_pos = position(snap_p["position"]) if snap_p.get("position") else None
    viable = []
    for c in cands:
        if not same_player_identity(c, snap_p, teams):
            continue
        s_db = _explicit_suffix(c.get("full_name") or "")
        if s_db and s_snap and s_db != s_snap:
            continue
        if c.get("position") and snap_pos and c["position"] != snap_pos:
            continue
        if c.get("draft_round") is not None and d_round is not None and c.get("draft_round") != d_round:
            continue
        if c.get("draft_pick") is not None and d_pick is not None and c.get("draft_pick") != d_pick:
            continue
        if c.get("draft_team_id") is not None and d_team is not None and c.get("draft_team_id") != d_team:
            continue
        viable.append(c)
    if len(viable) == 1:
        return viable[0]
    if len(viable) > 1:
        tied = [c for c in viable if c.get("draft_round") == d_round and c.get("draft_pick") == d_pick]
        if len(tied) == 1:
            return tied[0]
        if len(tied) > 1 and d_team is not None:
            tied2 = [c for c in tied if c.get("draft_team_id") == d_team]
            if len(tied2) == 1:
                return tied2[0]
            if len(tied2) > 1:
                tied = tied2
        pool = tied if len(tied) > 1 else viable
        if all(c.get("retired_season") is not None and c.get("madden_pgid") is None for c in pool):
            return min(pool, key=lambda c: c["id"])
    return None


def load_retirements(cur, snapshot, season, teams, report, capture_id=None):
    """Madden's native retirements from the save (SEASON_CONTINUITY_PLAN phase 2b): every Player row whose
    `ContractStatus` is `Retired` gets a `player_retirements` row for the season he retired after and
    `players.retired_season` set, so `engines/season_ledger.py` can label the boundary RETIRED. Idempotent: one row
    per (season, player); a later roster scan or signing clears `players.retired_season` (D8).

    Identity-checked against `same_player_identity`: when a `Retired` player's `pgid` was recycled onto another
    player, we never stamp `retired_season` onto that other player and instead match the retiree's retired or
    just-cleared unlinked DB row by identity/position/draft facts (one-to-one within a load, or insert once with
    `madden_pgid = NULL` and draft facts when no unlinked row exists). Returns the count."""
    all_players = snapshot.get("players") or []
    rows = [p for p in all_players if p.get("status") == "Retired"]
    if not rows:
        report["retirements"] = 0
        return 0
    cur.execute("SAVEPOINT _load_ret_cols")
    try:
        cur.execute(
            "SELECT p.id, p.player_name, p.full_name, p.madden_pgid, p.retired_season, "
            "p.draft_round, p.draft_pick, p.draft_team_id, "
            "(SELECT ps.position FROM player_seasons ps WHERE ps.player_id = p.id ORDER BY ps.season DESC LIMIT 1) "
            "FROM players p"
        )
        db_rows = cur.fetchall()
        cur.execute("RELEASE SAVEPOINT _load_ret_cols")
        has_draft_cols = True
    except Exception:
        cur.execute("ROLLBACK TO SAVEPOINT _load_ret_cols")
        cur.execute("RELEASE SAVEPOINT _load_ret_cols")
        cur.execute("SELECT id, player_name, full_name, madden_pgid, retired_season FROM players")
        db_rows = cur.fetchall()
        has_draft_cols = False
    just_cleared = set(report.get("pgids_cleared_unrematched_ids") or ())
    by_pgid = {}
    unlinked_by_name = defaultdict(list)
    already_retired = set()
    for row in db_rows:
        pid, pname, full_name, m_pgid, ret_season = row[:5]
        d_round, d_pick, d_team, pos = row[5:9] if has_draft_cols else (None, None, None, None)
        info = {
            "id": pid, "player_name": pname, "full_name": full_name, "madden_pgid": m_pgid,
            "retired_season": ret_season, "draft_round": d_round, "draft_pick": d_pick,
            "draft_team_id": d_team, "position": pos,
        }
        if m_pgid is not None:
            by_pgid[m_pgid] = info
        elif ret_season is not None or pid in just_cleared:
            key = normalize_player_name(full_name or pname or "")
            if key:
                unlinked_by_name[key].append(info)
        if ret_season is not None:
            already_retired.add(pid)
    live_pgids = {
        p.get("pgid") for p in all_players
        if p.get("pgid") is not None and p.get("status") not in ("Retired", "Deleted")
    }
    retired_after = retirement_season(snapshot, season)
    # A player Madden keeps `Retired` past the purge (Kelce, Rodgers in the G4 run) is still on the list every load;
    # without this he got a fresh row for each new season and the ledger labelled him RETIRED year after year. A
    # restored player has `players.retired_season` cleared (D8), so a genuine second retirement still counts.
    used_pids = set()
    count = 0
    for p in rows:
        pgid = p.get("pgid")
        full = f"{p['first_name']} {p['last_name']}".strip()
        short = db_player_name(p["first_name"], p["last_name"])
        db_info = by_pgid.get(pgid) if pgid is not None else None
        is_recycled = pgid is not None and (
            pgid in live_pgids or (db_info is not None and not same_player_identity(db_info, p, teams))
        )
        pid = None
        if db_info is not None and same_player_identity(db_info, p, teams):
            pid = db_info["id"]
        elif is_recycled:
            norm = normalize_player_name(full)
            cands = [c for c in unlinked_by_name.get(norm, ()) if c["id"] not in used_pids]
            if not cands:
                short_norm = normalize_player_name(short)
                if short_norm:
                    cands = [c for c in unlinked_by_name.get(short_norm, ()) if c["id"] not in used_pids]
            matched = _match_unlinked_retiree(cands, p, teams) if cands else None
            if matched is not None:
                pid = matched["id"]
        if pid is None:
            assign_pgid = pgid if (pgid is not None and pgid not in by_pgid and pgid not in live_pgids) else None
            d_round, d_pick, d_team = draft_values(p, teams)
            pos = position(p["position"]) if p.get("position") else None
            if has_draft_cols:
                cur.execute(
                    "INSERT INTO players (player_name, full_name, height, weight, player_number, origin, madden_pgid, "
                    "draft_round, draft_pick, draft_team_id) "
                    "VALUES (%s, %s, %s, %s, %s, 'SAVE', %s, %s, %s, %s) RETURNING id",
                    (short, full, height_text(p["height_in"]), p["weight_lbs"], p["jersey"], assign_pgid,
                     d_round, d_pick, d_team),
                )
            else:
                cur.execute(
                    "INSERT INTO players (player_name, full_name, height, weight, player_number, origin, madden_pgid) "
                    "VALUES (%s, %s, %s, %s, %s, 'SAVE', %s) RETURNING id",
                    (short, full, height_text(p["height_in"]), p["weight_lbs"], p["jersey"], assign_pgid),
                )
            pid = cur.fetchone()[0]
            new_info = {
                "id": pid, "player_name": short, "full_name": full, "madden_pgid": assign_pgid,
                "retired_season": retired_after, "draft_round": d_round, "draft_pick": d_pick,
                "draft_team_id": d_team, "position": pos,
            }
            if assign_pgid is not None:
                by_pgid[assign_pgid] = new_info
            else:
                norm = normalize_player_name(full)
                if norm:
                    unlinked_by_name[norm].append(new_info)
        used_pids.add(pid)
        if pid in already_retired:
            continue
        cur.execute("INSERT INTO player_retirements (season, player_id, player_name, position, team_id, capture_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (retired_after, pid, short, position(p["position"]),
                     teams.get(p.get("team_index")), capture_id))
        cur.execute("UPDATE players SET retired_season = %s "
                    "WHERE id = %s AND (retired_season IS NULL OR retired_season = %s)",
                    (retired_after, pid, retired_after))
        already_retired.add(pid)
        count += 1
    report["retirements"] = count
    return count


def load_player_attributes(cur, snapshot, season, players, report, capture_folder=None):
    """Stores observed native ratings in player_attributes, but only when they changed.

    Observations can include form or Madden drift. They never update the independent
    progression_player_state permanent base; only a verified Mu write receipt can do that.

    Project Mu owns progression, so ratings should move once a year (the offseason progression write) plus
    for new players. A row is written when the player has no row for this season yet (flag native_save,
    the season baseline) or their ratings differ from their newest stored row (flag in_season_change);
    otherwise nothing is written. In-season changes are counted in the report: with Madden's XP sliders
    at 0 there should be none (PROGRESSION_PLAN.md phase A check 1). Comparison is against rows from other
    capture folders, so reloading a capture already stored rewrites its own row in place (same flag)."""
    folder = capture_folder or f"save_{season}"
    candidates = {}
    for p in snapshot["players"]:
        if p.get("status") not in LOADED_STATUSES:
            continue
        who = players.get(p["pgid"])
        ratings = p.get("ratings")
        if who is None or not ratings:
            continue
        candidates[who[0]] = (who, p, ratings)

    latest = {}
    if candidates:
        cur.execute("""
            SELECT DISTINCT ON (pa.player_id) pa.player_id, pa.season, pa.ratings FROM player_attributes pa
            LEFT JOIN player_attributes own ON own.player_id = pa.player_id AND own.capture_folder = %s
            WHERE pa.player_id = ANY(%s) AND pa.season <= %s AND pa.capture_folder <> %s
              AND (own.id IS NULL OR pa.id < own.id)      -- a reloaded capture compares with what came before it
            ORDER BY pa.player_id, pa.season DESC, pa.id DESC
        """, (folder, list(candidates), season, folder))
        latest = {pid: (s, r) for pid, s, r in cur.fetchall()}

    rows, unchanged, changed = [], 0, 0
    for pid, (who, p, ratings) in candidates.items():
        _, team, pos, _ = who
        prev = latest.get(pid)          # newest row from another capture: (season, ratings)
        if prev is None or prev[0] < season:
            flag = "native_save"
        elif prev[1] == ratings:
            unchanged += 1
            continue
        else:
            flag = "in_season_change"
            changed += 1
        rows.append((
            pid, season, team, folder, pos, p.get("age"),
            p.get("overall"), p.get("overall"), "ok", len(ratings),
            json.dumps(ratings), flag
        ))
    report["player_attributes"] = len(rows)
    report["player_attributes_unchanged"] = unchanged
    report["player_attributes_in_season_changes"] = changed
    if not rows:
        return
    cur.executemany("""
        INSERT INTO player_attributes (
            player_id, season, team_id, capture_folder, position, age,
            overall_rating, predicted_ovr, ovr_check, confirmed, ratings, flags
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (player_id, capture_folder) DO UPDATE SET
            season = EXCLUDED.season,
            team_id = EXCLUDED.team_id,
            position = EXCLUDED.position,
            age = EXCLUDED.age,
            overall_rating = EXCLUDED.overall_rating,
            predicted_ovr = EXCLUDED.predicted_ovr,
            ovr_check = EXCLUDED.ovr_check,
            confirmed = EXCLUDED.confirmed,
            ratings = EXCLUDED.ratings,
            flags = EXCLUDED.flags
    """, rows)


def load_games(cur, snapshot, season, teams, report):
    """Upserts this franchise year's games; returns {snapshot game key (reader `game_key`, else `row`): (game id, week,
    home id, away id, done, game)}."""
    year = snapshot["season"]["franchise_year"]
    games, completed = {}, 0
    for g in snapshot["games"]:
        wk = game_week(g["week_type"], g["week_index"])
        if g["franchise_year"] != year or wk is None:
            continue
        week, game_type = wk
        home, away = teams.get(g["home_team_index"]), teams.get(g["away_team_index"])
        if home is None or away is None:
            continue
        done = g["status"] in FINISHED
        cur.execute("SELECT id, status, home_score, away_score FROM games WHERE season = %s AND week = %s "
                    "AND home_team_id = %s AND away_team_id = %s", (season, week, home, away))
        row = cur.fetchone()
        if row is None:
            cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id, home_score, away_score, status, "
                        "game_type, excitement_index) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NULL) RETURNING id",
                        (season, week, home, away, g["home_score"] if done else 0, g["away_score"] if done else 0,
                         "COMPLETED" if done else "SCHEDULED", game_type))
            gid = cur.fetchone()[0]
        else:
            gid = row[0]
            changed = done and (row[1] != "COMPLETED" or (row[2], row[3]) != (g["home_score"], g["away_score"]))
            if changed:   # excitement_index NULL: the engines' only_missing pass re-scores the game
                cur.execute("UPDATE games SET home_score = %s, away_score = %s, status = 'COMPLETED', "
                            "excitement_index = NULL WHERE id = %s", (g["home_score"], g["away_score"], gid))
        completed += done
        # `game_key` (table id + row, reader v11) is unique across the SeasonGame tables Madden spreads a season
        # over; older snapshots carry only `row`, which is unique inside the one table they read.
        games[g.get("game_key", g["row"])] = (gid, week, home, away, done, g)
    report["games"] = len(games)
    report["games_completed"] = completed
    return games


def line_team(rows, snap_game, home, away, fallback):
    """The team a player's line counts for in a game: the side opposite the line's OpposingTeam (so a player traded
    since keeps the team they played for), else their current team."""
    opp = next((r["opponent_team_index"] for r in rows if r.get("opponent_team_index") is not None), None)
    if opp == snap_game["home_team_index"]:
        return away
    if opp == snap_game["away_team_index"]:
        return home
    return fallback


def load_game_lines(cur, snapshot, games, players, report):
    lines = {}            # (game id, player id) -> [madden rows]
    meta = {}
    for p in snapshot["players"]:
        if p.get("status") not in LOADED_STATUSES:
            continue
        who = players.get(p["pgid"])
        if who is None:
            continue
        for r in p["game_stats"]:
            g = games.get(r.get("game_row"))
            if g is None or not g[4]:
                continue
            lines.setdefault((g[0], who[0]), []).append(r)
            meta[(g[0], who[0])] = (who, g)
    game_ids = sorted({gid for gid, _ in lines})
    # The save is authoritative for the game lines of the players it still lists as live. A player who has
    # retired (or been purged) keeps the lines already stored: only LOADED_STATUSES players are re-inserted
    # here, so deleting a whole game's rows on a reload of a season that is already loaded erased every
    # retiree's game line (audit-cp 6e665cbc F1: 51 of 53 retirees with season stats lost all of theirs).
    live_ids = sorted({who[0] for p in snapshot["players"]
                       if p.get("status") in LOADED_STATUSES
                       and (who := players.get(p["pgid"])) is not None})
    if game_ids:
        for table in [v[0] for v in GROUPS.values()] + ["game_stat_general"]:
            if live_ids:
                # name-only legacy rows (player_id NULL) carry no identity to keep, and must go so the insert
                # below cannot collide with them on (game_id, player_name, position, team_id)
                cur.execute(f"DELETE FROM {table} WHERE game_id = ANY(%s) "
                            f"AND (player_id IS NULL OR player_id = ANY(%s))", (game_ids, live_ids))
            else:
                cur.execute(f"DELETE FROM {table} WHERE game_id = ANY(%s)", (game_ids,))
    n = 0
    for key, rows in lines.items():
        (pid, season_team, pos, name), g = meta[key]
        gid, _, home, away, _, snap_game = g
        team = line_team(rows, snap_game, home, away, season_team)
        for group, vals in group_lines(rows).items():
            table = "game_stat_general" if group == "general" else GROUPS[group][0]
            if table == "game_stat_general":
                vals = {k: vals[k] for k in ("downs_played", "games_started") if k in vals}
                if not vals:
                    continue
            cols = list(vals)
            if table == "player_stats":
                cur.execute(f"INSERT INTO player_stats (game_id, player_id, player_name, team_id, position, line_source, "
                            f"{', '.join(cols)}) VALUES (%s, %s, %s, %s, %s, 'CAPTURED', {', '.join(['%s'] * len(cols))})",
                            (gid, pid, name, team, pos, *[vals[c] for c in cols]))
            else:
                cur.execute(f"INSERT INTO {table} (game_id, player_id, team_id, position, {', '.join(cols)}) "
                            f"VALUES (%s, %s, %s, %s, {', '.join(['%s'] * len(cols))})",
                            (gid, pid, team, pos, *[vals[c] for c in cols]))
            n += 1
    report["game_line_rows"] = n
    report["games_with_lines"] = len(game_ids)
    return game_ids


# team_stats columns the box score screen doesn't show, summed from the team's player lines loaded for the game
TEAM_LINE_SUMS = {"passing_completions": "completions", "passing_attempts": "pass_attempts",
                  "passing_tds": "pass_tds", "rushing_attempts": "rush_attempts", "rushing_tds": "rush_tds"}


def team_line_totals(cur, game_id, team_id):
    """Attempts, completions and TDs for a captured game's team row, from its player_stats lines."""
    cur.execute(f"SELECT {', '.join(f'COALESCE(SUM({src}), 0)' for src in TEAM_LINE_SUMS.values())} "
                f"FROM player_stats WHERE game_id = %s AND team_id = %s", (game_id, team_id))
    return dict(zip(TEAM_LINE_SUMS, cur.fetchone()))


def team_box(ts):
    """A SeasonGame team stat cache (Madden's TeamStats row) -> team_stats columns. Passing yards are the passers'
    gross yards (OFFPASSYARDS equals the summed lines, sacks not taken off) and total_offense = passing + rushing;
    total_yards_gained adds return yards; red_zone_pct is trips ending in a TD or FG, as the captured box score had it."""
    rz_att, rz_td, rz_fg = ts.get("OFFREDZONES", 0), ts.get("OFFREDZONETDS", 0), ts.get("OFFREDZONEFGS", 0)
    return {
        "first_downs": ts.get("FIRSTDOWNS", 0), "total_offense": ts.get("OFFYARDS", 0),
        "total_yards_gained": ts.get("TOTALYARDS", 0),
        "total_plays": ts.get("RUSHATTEMPTS", 0) + ts.get("PASSATTEMPTS", 0) + ts.get("SACKSALLOWED", 0),
        "rushing_attempts": ts.get("RUSHATTEMPTS", 0), "rushing_yards": ts.get("OFFRUSHYARDS", 0),
        "rushing_tds": ts.get("RUSHTDS", 0), "passing_attempts": ts.get("PASSATTEMPTS", 0),
        "passing_yards": ts.get("OFFPASSYARDS", 0), "passing_tds": ts.get("PASSTDS", 0),
        "third_down_attempts": ts.get("THIRDDOWNS", 0), "third_down_conversions": ts.get("THIRDDOWNCONV", 0),
        "fourth_down_attempts": ts.get("FOURTHDOWNS", 0), "fourth_down_conversions": ts.get("FOURTHDOWNCONV", 0),
        "turnovers": ts.get("GIVEAWAYS", 0), "punt_return_yards": ts.get("PUNTRETURNYARDS", 0),
        "kick_return_yards": ts.get("KICKRETURNYARDS", 0),
        "two_point_conversions": ts.get("TWOPOINTCONVMADE", 0), "two_point_attempts": ts.get("TWOPOINTCONVATTEMPTS", 0),
        "red_zone_attempts": rz_att, "red_zone_tds": rz_td, "red_zone_fgs": rz_fg,
        "red_zone_pct": round(100 * (rz_td + rz_fg) / rz_att, 1) if rz_att else None,
        "penalties": ts.get("PENALTIES", 0), "penalty_yards": ts.get("PENALTYYARDS", 0),
        "time_of_possession_s": ts.get("POSSESSIONTIME", 0),
    }


def load_team_scores(cur, games, report):
    cur.execute("SELECT id, name FROM teams")
    names = dict(cur.fetchall())
    n = 0
    for gid, _, home, away, done, g in games.values():
        if not done:
            continue
        for tid, side in ((home, "home"), (away, "away")):
            q = g[f"{side}_quarters"]
            vals = {"score": g[f"{side}_score"], "q1": q[0], "q2": q[1], "q3": q[2], "q4": q[3], "ot": g[f"{side}_ot"]}
            lines = team_line_totals(cur, gid, tid)
            box = g.get(f"{side}_team_stats")
            if box:      # Madden's team box score; completions only come from the player lines, once Madden links them
                vals.update(team_box(box))
                if lines["passing_attempts"]:
                    vals["passing_completions"] = lines["passing_completions"]
            else:
                vals.update(lines)
            cols = list(vals)
            cur.execute(f"INSERT INTO team_stats (game_id, team_name, {', '.join(cols)}) VALUES (%s, %s, "
                        f"{', '.join(['%s'] * len(cols))}) ON CONFLICT (game_id, team_name) DO UPDATE SET "
                        + ", ".join(f"{c} = EXCLUDED.{c}" for c in cols), (gid, names[tid], *[vals[c] for c in cols]))
            n += 1
    report["team_stat_rows"] = n


def load_season_lines(cur, snapshot, season, players, report):
    year = snapshot["season"]["franchise_year"]
    ss_candidates = []
    pending = []
    for p in snapshot["players"]:
        if p.get("status") not in LOADED_STATUSES:
            continue
        who = players.get(p["pgid"])
        if who is None:
            continue
        rows = [r for r in p["season_stats"] if r["stats"].get("SEAS_YEAR") == year]
        if not rows:
            continue
        pid, team, pos, name = who
        full = f"{p['first_name']} {p['last_name']}".strip()
        for group, vals in group_lines(rows).items():
            if group == "general":
                table, vals = "season_stat_general", {k: vals[k] for k in ("games_played", "downs_played", "games_started")
                                                      if k in vals}
            else:
                table = GROUPS[group][1]
            if table == "season_stats":
                ss_candidates.append((pid, name, full or name, team, pos))
            pending.append((table, pid, team, pos, vals))
    if ss_candidates:
        cur.execute("SELECT player_id, player_name, team_id, position FROM season_stats WHERE season = %s", (season,))
        ss_names = park_moved_season_stats(cur, season, cur.fetchall(), ss_candidates)
    else:
        ss_names = {}
    n = 0
    for table, pid, team, pos, vals in pending:
        cols = list(vals)
        if table == "season_stats":
            cur.execute(f"INSERT INTO season_stats (season, player_id, player_name, team_id, position, source, "
                        f"{', '.join(cols)}) VALUES (%s, %s, %s, %s, %s, 'CAPTURE', {', '.join(['%s'] * len(cols))}) "
                        f"ON CONFLICT (season, player_id) WHERE player_id IS NOT NULL DO UPDATE SET "
                        f"team_id = EXCLUDED.team_id, position = EXCLUDED.position, player_name = EXCLUDED.player_name, "
                        + ", ".join(f"{c} = EXCLUDED.{c}" for c in cols),
                        (season, pid, ss_names[pid], team, pos, *[vals[c] for c in cols]))
        else:
            cur.execute(f"INSERT INTO {table} (season, player_id, team_id, position, source, {', '.join(cols)}) "
                        f"VALUES (%s, %s, %s, %s, 'CAPTURE', {', '.join(['%s'] * len(cols))}) "
                        f"ON CONFLICT (season, player_id) DO UPDATE SET team_id = EXCLUDED.team_id, "
                        f"position = EXCLUDED.position, "
                        + ", ".join(f"{c} = EXCLUDED.{c}" for c in cols),
                        (season, pid, team, pos, *[vals[c] for c in cols]))
        n += 1
    report["season_line_rows"] = n


def career_counter_values(career):
    """A snapshot player's `career_stats` ({table, stats}) -> (madden_table, counters, games_played), or None when
    it carries no counters. Only ints are stored: the views cast every key back to int, so a bool is not a counter."""
    career = career or {}
    counters = career.get("stats") or {}
    counters = {k: v for k, v in counters.items() if isinstance(v, int) and not isinstance(v, bool)}
    if not counters or not career.get("table"):
        return None
    return career["table"], counters, counters.get("GAMESPLAYED")


def season_games_played(player, franchise_year):
    """The games the save's own season line gives this player (the number load_season_lines stores in
    season_stat_general), or None when the save carries no season line for it. A career-counter row records it
    so player_week_counters judges the row by what its load knew, not by a season line a later load grew
    (db/migrations/2027_02_29_stats_counter_season_games.sql)."""
    rows = [r for r in player.get("season_stats") or []
            if (r.get("stats") or {}).get("SEAS_YEAR") == franchise_year]
    general = group_lines(rows).get("general") if rows else None
    return (general or {}).get("games_played")


def load_career_counters(cur, snapshot, season, players, capture_id, report):
    """One player_career_counters row per matched player per weekly load. Madden's career totals include real-NFL
    history, so each row is a high-water mark the player_week_counters view differences against the previous load
    (docs/done/MADDEN_STATS_INGEST_PLAN.md §2.3). A row's week is the last played week its delta covers, so a
    reload of the same week replaces its row; a load outside a playable week takes a stage/sentinel key
    (PRESEASON week 0, OFFSEASON week -1, PROBOWL week -2) that cannot collide with a real week. A row also records
    the season games this load's own season line gave the player (`season_games`, 2027_02_29) when the column
    exists, and a reload overwrites any legacy provenance (`season_games_source` / `season_games_bound`) with
    this load's own observation. A database without the migration reports `table missing` (or `stage column
    missing`) and writes nothing, so a load against an older schema still succeeds."""
    if snapshot.get("meta", {}).get("reader_version", 0) < CAREER_COUNTERS_READER_VERSION:
        report["career_counters"] = f"reader_version < {CAREER_COUNTERS_READER_VERSION}"
        return
    cur.execute("SELECT to_regclass('public.player_career_counters')")
    if cur.fetchone()[0] is None:
        report["career_counters"] = "table missing"
        return
    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'player_career_counters' "
                "AND column_name IN ('stage', 'load_seq', 'season_games', 'season_games_source', "
                "'season_games_bound')")
    have = {row[0] for row in cur.fetchall()}
    if not {"stage", "load_seq"} <= have:
        report["career_counters"] = "stage column missing (apply 2027_02_28_stats_loader_weeks)"
        return
    has_season_games = "season_games" in have
    # A reload replaces the row's provenance, not only its value: a column default applies on INSERT, never on
    # ON CONFLICT ... DO UPDATE, so an upgraded legacy row would keep claiming LEGACY_UNKNOWN (or LEGACY_ZERO)
    # and its bound over a load that has now observed the season's games (audit-5 stats2b P1). The load's own
    # observation is `LOAD` with no bound, and a database without the provenance columns keeps the plain path.
    has_provenance = has_season_games and {"season_games_source", "season_games_bound"} <= have
    columns = ["season_games"] if has_season_games else []
    if has_provenance:
        columns += ["season_games_source", "season_games_bound"]
    sql = ("INSERT INTO player_career_counters (season, week, stage, player_id, madden_table, counters, "
           "games_played, capture_id, read_at" + "".join(f", {name}" for name in columns) +
           ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s" + ", %s" * len(columns) + ") "
           "ON CONFLICT (season, week, player_id, stage) DO UPDATE SET madden_table = EXCLUDED.madden_table, "
           "counters = EXCLUDED.counters, games_played = EXCLUDED.games_played, "
           "capture_id = EXCLUDED.capture_id, read_at = EXCLUDED.read_at" +
           "".join(f", {name} = EXCLUDED.{name}" for name in columns) +
           ", load_seq = nextval('player_career_counters_load_seq')")
    stage, week = counter_position(snapshot)
    year = snapshot["season"]["franchise_year"]
    read_at = snapshot.get("meta", {}).get("read_at")
    n = 0
    for p in snapshot["players"]:
        if p.get("status") not in LOADED_STATUSES:
            continue
        who = players.get(p["pgid"])
        if who is None:
            continue
        vals = career_counter_values(p.get("career_stats"))
        if vals is None:
            continue
        table, counters, games_played = vals
        params = (season, week, stage, who[0], table, json.dumps(counters), games_played, capture_id, read_at)
        if has_season_games:
            params += (season_games_played(p, year),)
            if has_provenance:
                params += ("LOAD", None)
        cur.execute(sql, params)
        n += 1
    report["career_counter_rows"] = n
    report["career_counters"] = f"{n} rows (season {season} week {week} {stage})"


def load_contracts(cur, snapshot, season, players, report, capture_id=None):
    rows, differs = [], 0
    for p in snapshot["players"]:
        if p.get("status") not in LOADED_STATUSES:
            continue
        who = players.get(p["pgid"])
        if who is None or who[1] is None or not p.get("contract") or not p["contract"].get("length"):
            continue
        vals = contract_values(p["contract"], season)
        if vals["years"].get(season, 0) != (p.get("cap_salary") or 0) * MONEY_UNIT:
            differs += 1
        rows.append((who, vals))
    # Contracts in their first year (new signings, rookies) often disagree with Player.PLYR_CAPSALARY (0 or a
    # prorated amount); later years match it ~97% of the time. Madden's Team Salary screen shows the contract's own
    # number (checked on the PC, 2026-10-29), so that is what is stored; the disagreements are only counted.
    report["contracts_cap_hit_differs"] = differs
    team_ids_ = {who[1] for who, _ in rows}
    fa_pids = [who[0] for p in snapshot["players"]
               if p.get("status") in LOADED_STATUSES
               and (who := players.get(p["pgid"])) is not None and who[1] is None]
    if fa_pids:
        # Keep a released player's deal RELEASED (rather than letting supersede_active turn it SUPERSEDED) so
        # in-season waivers can price claims and exclude the releasing team across write -> re-ingest -> next week.
        cur.execute("""UPDATE player_contracts c SET status = 'RELEASED'
                       FROM player_seasons ps
                       WHERE c.season = %s AND c.status = 'ACTIVE'
                         AND c.player_id = ANY(%s::int[])
                         AND ps.player_id = c.player_id AND ps.season = c.season
                         AND ps.released_week IS NOT NULL""",
                    (season, fa_pids))
    report["contracts_superseded"] = supersede_active(cur, season, team_ids_, [who[0] for who, _ in rows])
    for (pid, team, _, _), vals in rows:
        insert_contract(cur, player_id=pid, team_id=team, season=season, source="SCAN", capture_id=capture_id, **vals)
    report["contracts"] = len(rows)


def load_injuries(cur, snapshot, season, week, players, report):
    if week is None:
        report["injuries"] = "skipped: the save isn't in a regular-season or playoff week"
        return
    cur.execute("DELETE FROM injuries WHERE season = %s AND week = %s", (season, week))
    n = 0
    for p in snapshot["players"]:
        if p.get("status") not in LOADED_STATUSES:
            continue
        who = players.get(p["pgid"])
        inj = p.get("injury") or {}
        if who is None or who[1] is None or (inj.get("status") == "Uninjured" and not inj.get("injured_reserve")):
            continue
        pid, team, pos, name = who
        injury_type, duration, weeks, is_ir = injury_values(inj)
        cur.execute("INSERT INTO injuries (season, week, team_id, player_id, player_name, position, ovr, injury_type, "
                    "duration, weeks_remaining, is_ir) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (season, week, team_id, player_name) DO UPDATE SET player_id = EXCLUDED.player_id, "
                    "position = EXCLUDED.position, ovr = EXCLUDED.ovr, injury_type = EXCLUDED.injury_type, "
                    "duration = EXCLUDED.duration, weeks_remaining = EXCLUDED.weeks_remaining, is_ir = EXCLUDED.is_ir, "
                    "captured_at = now()",
                    (season, week, team, pid, name, pos, p["overall"], injury_type, duration, weeks, is_ir))
        n += 1
    report["injuries"] = n


def load_highlights(cur, games, season, report):
    cur.execute("SELECT id, abbreviation FROM teams")
    abbr = dict(cur.fetchall())
    n = 0
    for gid, week, home, away, done, g in games.values():
        if not done or not g.get("scoring_plays"):
            continue
        cur.execute("SELECT highlights FROM game_highlights WHERE game_id = %s", (gid,))
        row = cur.fetchone()
        if row and row[0] and any(h.get("source") != "SAVE" for h in row[0]):
            continue              # captured highlights have real play text: keep them
        plays = scoring_highlights(g, abbr[home], abbr[away])
        cur.execute("INSERT INTO game_highlights (game_id, season, week, highlights) VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (game_id) DO UPDATE SET highlights = EXCLUDED.highlights, season = EXCLUDED.season, "
                    "week = EXCLUDED.week, created_at = now()", (gid, season, week, json.dumps(plays)))
        n += 1
    report["games_with_scoring_plays"] = n


DRAFTED_PICKS = 224                # 7 rounds x 32; later board slots are UDFA


def draft_board_prospects(snapshot):
    """The save's coming class (reader_version >= 5) as draft board Prospects in Madden's board order
    (DraftPlayer.InitialDraftRank, then OVR). Empty for older snapshots."""
    players = {p["pgid"]: p for p in snapshot["players"] if p["status"] == "Draft"}
    rows = [(d, players[d["pgid"]]) for d in snapshot.get("draft_class") or [] if d["pgid"] in players]
    rows.sort(key=lambda dp: (dp[0]["initial_draft_rank"] is None, dp[0]["initial_draft_rank"] or 0, -(dp[1]["overall"] or 0)))
    out = []
    for pick, (_, p) in enumerate(rows, start=1):
        drafted = pick <= DRAFTED_PICKS
        out.append(Prospect(projected_pick=pick, full_name=f"{p['first_name']} {p['last_name']}".strip(),
                            position=position(p["position"]), college=college_name(p.get("college")),
                            height=height_text(p["height_in"]),
                            weight=p["weight_lbs"], age=p["age"], overall_rating=p["overall"],
                            archetype=archetype(p["archetype"]),
                            projected_round=str((pick - 1) // 32 + 1) if drafted else "UDFA",
                            round_pick=(pick - 1) % 32 + 1 if drafted else None, source_id=str(p["pgid"])))
    return out


def load_draft_class(cur, snapshot, season, report, capture_folder=None):
    """The coming class (season + 1) as its draft_prospects board, only when it has none: on PC there is no Draft
    Board scan, and a board already there (scanned, or loaded from an earlier save) is kept. Returns the Prospects
    written (each carrying its pgid as source_id, for the personality source mapping), or None when kept/empty."""
    prospects = draft_board_prospects(snapshot)
    if not prospects:
        return None
    draft_season = season + 1
    cur.execute("SELECT count(*) FROM draft_prospects WHERE draft_season = %s", (draft_season,))
    have = cur.fetchone()[0]
    if have:
        report["draft_class"] = f"kept the {draft_season} board ({have} prospects)"
        return None
    report["draft_prospects"] = write_board(cur, draft_season, prospects, source_capture=capture_folder or "save")
    report["draft_class"] = f"{draft_season} board loaded from the save"
    return prospects


def _pgid_bindings(cur, universe_id, namespace):
    """{pgid text: source_person_id} for the universe's open save-pgid bindings."""
    cur.execute("SELECT external_id, source_person_id FROM persona_lifecycle_bindings WHERE universe_id = %s "
                "AND role = 'player' AND namespace = %s AND valid_to IS NULL", (universe_id, namespace))
    return {ext: str(spid) for ext, spid in cur.fetchall()}


def load_personality(cur, snapshot, season, players, report, context=None, board=None, capture_folder=None):
    """Person lifecycle step (docs/done/PERSONALITY_DRAFT_INTEGRATION_PLAN.md §2.4), inside the load's
    transaction. context None = observe: reads only and reports report["personality"]["pending"] (loaded roster
    and class pgids with no lifecycle binding). context {"manifest", "review", "handoffs"?} = enforce: applies the
    reviewed manifest (it must have been previewed from this exact snapshot), binds db-player for every loaded
    player whose pgid is bound (same pgid lifetime: the players row was matched on madden_pgid), board IDs for a
    board written by this load (draft:<class>:<capture>, lifecycle-only), unique scout:<class> keys, and each
    handoff validate_handoff verifies. Any lifecycle conflict raises LoadError, which aborts the whole load. A name
    match never binds; a kept board is not mapped."""
    from personality import lifecycle as L, lifecycle_store as LS
    info = {"mode": "enforce" if context else "observe"}
    report["personality"] = info
    if not LS.available(cur):
        if context:
            raise LoadError("personality manifest given, but 2027_01_24_personality_lifecycle.sql isn't applied")
        info["status"] = "not installed"
        return info
    league = (snapshot.get("franchise") or {}).get("league_id")
    try:
        if context:
            manifest = context["manifest"]
            if manifest.get("input_hashes", {}).get("snapshot") != L.snapshot_sha256(snapshot):
                raise LoadError("personality manifest was previewed from a different snapshot: preview and review again")
            info["batch"] = LS.apply_lifecycle(cur, manifest, expected_hash=manifest.get("manifest_sha256"),
                                               review_receipt=context["review"])
            universe = manifest["universe"]
        else:
            universe = LS.universe_for_league(cur, league) if league is not None else None
        if universe is None:
            info["status"] = "no universe registered for this league"
            return info
        uid = universe["universe_id"]
        info["universe_id"] = uid
        bound = _pgid_bindings(cur, uid, L.pgid_namespace(universe))
        draft_season = season + 1
        class_pgids = [p["pgid"] for p in snapshot.get("players") or [] if p.get("status") == "Draft"
                       and p.get("pgid") is not None]
        info["pending"] = sum(1 for pgid in list(players) + class_pgids if str(pgid) not in bound)
        if not context:
            return info
        cutoff = context["manifest"]["cutoff"]
        stamp = {"batch_id": info["batch"]["batch_id"], "evidence": "same_pgid_lifetime"}
        counts = {"db_player": 0, "board": 0, "scout": 0}
        for pgid, (pid, *_rest) in sorted(players.items()):
            spid = bound.get(str(pgid))
            if spid:
                counts["db_player"] += len(LS.bind_person(cur, uid, "player", spid,
                                                          [{"namespace": "db-player", "external_id": str(pid)}],
                                                          cutoff=cutoff, receipt=stamp))
        if board:
            ids = draft_board.board_ids(cur, draft_season)
            capture = capture_folder or L.snapshot_sha256(snapshot)[:12]
            for p in board:
                spid, row = bound.get(p.source_id or ""), ids.get(p.projected_pick)
                if spid and row is not None:
                    counts["board"] += len(LS.bind_person(
                        cur, uid, "player", spid, [{"namespace": f"draft:{draft_season}:{capture}",
                                                     "external_id": str(row)}], cutoff=cutoff, receipt=stamp))
        else:
            info["board_aliases"] = "board kept or absent: board rows not mapped"
        for key, (prospect_uid, prospect_key, status) in sorted(prospect_ids.class_ids(cur, draft_season).items(),
                                                                key=lambda kv: str(kv[0])):
            spid = bound.get(str(key)) if isinstance(key, int) else None
            if spid and status == prospect_ids.OK:
                counts["scout"] += len(LS.bind_person(cur, uid, "player", spid,
                                                      [{"namespace": f"scout:{draft_season}", "external_id": prospect_key}],
                                                      cutoff=cutoff, receipt=stamp))
        handoffs = {"verified": 0, "pending": 0}
        if context.get("handoffs"):
            existing = LS.export_state(cur, uid)["bindings"]
            for candidate in context["handoffs"]:
                result = L.validate_handoff(candidate, existing)
                if result["status"] == "conflict":
                    raise LoadError(f"personality handoff conflict: {result['reason']}")
                if result["status"] == "verified":
                    LS.bind_person(cur, uid, candidate.get("role", "player"), result["source_person_id"],
                                   [candidate["to"]], cutoff=cutoff,
                                   receipt={"batch_id": info["batch"]["batch_id"],
                                            "evidence": candidate["evidence"], "receipt": candidate.get("receipt")})
                    handoffs["verified"] += 1
                else:
                    handoffs["pending"] += 1
        info.update(bound=counts, handoffs=handoffs)
        return info
    except L.LifecycleError as e:
        raise LoadError(f"personality: {e}")


CAP_ROOM_OFFSET = 160_000           # Team.SalCapCapRoom = cap space + 160000 (every team, CAREER-WEEK1)
ROOKIE_SCALE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "data", "scouting", "madden27_rookie_scale.json")
_ROOKIE_SCALE = None


def rookie_scale():
    """data/scouting/madden27_rookie_scale.json: {first_year_cap_hit: {slot: dollars}, reserve_factor,
    reference_league_cap}."""
    global _ROOKIE_SCALE
    if _ROOKIE_SCALE is None:
        with open(ROOKIE_SCALE_PATH) as fh:
            _ROOKIE_SCALE = json.load(fh)
    return _ROOKIE_SCALE


def rookie_reserve_estimate(slots, league_cap):
    """Madden's in-season estimate of next season's rookie reserve for a team holding these overall slots (1-224) in
    the coming draft: the slots' first-year cap hits x 1.016, scaled by this season's league cap against the 2026 cap
    the scale reproduces (CAREER-WEEK1, CAR, slots 19/51/83/114/115/179/194/211: $14.2M, its Team Salary screen),
    rounded to $10,000. A slot past 224 counts as 224."""
    sc = rookie_scale()
    hits = sum(sc["first_year_cap_hit"][str(min(max(int(s), 1), 224))] for s in slots)
    est = hits * sc["reserve_factor"] * league_cap / sc["reference_league_cap"]
    return int(round(est / MONEY_UNIT)) * MONEY_UNIT


def cap_season(snapshot: dict, season: int) -> int:
    """The league year the save's cap sheet belongs to: season + 1 during OffSeason, else season."""
    week_type = (snapshot.get("season_info") or {}).get("week_type") or (snapshot.get("season") or {}).get("week_type")
    return season + 1 if week_type == "OffSeason" else season


def team_cap_dollars(league_cap_units: int, team_cap: dict) -> dict:
    """Pure function converting $10k-unit snapshot fields to whole-dollar team_cap_seasons columns."""
    cap = league_cap_units * MONEY_UNIT
    rollover = int(team_cap["rollover"]) * MONEY_UNIT
    adjusted_cap = (league_cap_units + int(team_cap["rollover"]) + int(team_cap.get("cap_credits") or 0)) * MONEY_UNIT
    cap_space = int(team_cap["cap_room"]) * MONEY_UNIT
    cap_penalty = int(team_cap["cap_penalties"]) * MONEY_UNIT
    offers = int(team_cap.get("offers_reserve") or 0) * MONEY_UNIT
    total_spend = adjusted_cap - cap_space
    salaries = max(0, total_spend - cap_penalty - offers)
    out = {
        "cap": cap,
        "rollover": rollover,
        "adjusted_cap": adjusted_cap,
        "cap_space": cap_space,
        "salaries": salaries,
        "cap_penalty": cap_penalty,
        "total_spend": total_spend,
    }
    if int(team_cap.get("rookie_reserve") or 0) > 0:
        out["rookie_reserve_dollars"] = int(team_cap["rookie_reserve"]) * MONEY_UNIT
    return out


def team_cap_values(cap, slots=None):
    """A snapshot team's raw cap fields -> upsert_team_cap's values (whole dollars), as the Team Salary screen shows
    them (CAR, CAREER-WEEK1: cap $301M, 25 rollover $13.8M, adjusted cap $315M, cap space $11.7M, 26 salaries $279M,
    26 cap penalty $24.6M, 26 total spend $303M): salaries = SalCapRosterReserve, cap penalty = ThisYearCapPenalties,
    rollover = RolloverCap, cap space = SalCapCapRoom - 160000; adjusted cap = space + salaries + penalty and cap =
    adjusted cap - rollover - ThisYearCapCredits (credits add to a team's cap like rollover: the league cap comes out
    the same for all 32 teams, $301.2M in CAREER-WEEK1 and $331.3M in CAREER-GIANTS-AUTOSAVE's 2027, where five teams
    have credits). Next season's rookie reserve: Madden's own SalCapRookieReserve once it sets one (the offseason, from
    the Super Bowl to the draft: SalCapRookieCount > 0), else, in season, rookie_reserve_estimate over `slots` (the
    team's overall slots in the coming draft), else NULL."""
    salaries, penalty, rollover = cap["SalCapRosterReserve"], cap["ThisYearCapPenalties"], cap["RolloverCap"]
    space = cap["SalCapCapRoom"] - CAP_ROOM_OFFSET
    adjusted = space + salaries + penalty
    out = {k: v * MONEY_UNIT for k, v in {
        "cap": adjusted - rollover - cap.get("ThisYearCapCredits", 0), "rollover": rollover, "adjusted_cap": adjusted,
        "cap_space": space,
        "salaries": salaries, "cap_penalty": penalty, "total_spend": salaries + penalty}.items()}
    if cap.get("SalCapRookieCount"):
        out["next_rookie_reserve"] = cap.get("SalCapRookieReserve", 0) * MONEY_UNIT
    elif slots:
        out["next_rookie_reserve"] = rookie_reserve_estimate(slots, out["cap"])
    return out


def load_team_caps(cur, snapshot: dict, season: int, teams: dict, report: dict, capture_id=None) -> None:
    """Upserts 32 team_cap_seasons rows for cap_season(snapshot, season) on reader_version >= 6 snapshots.
    In season, the coming draft's slots (draft_picks with year_offset 0, pick_number + 1) feed the in-season
    rookie reserve estimate. In the offseason, Madden's own SalCapRookieReserve is saved."""
    salary_cap = snapshot.get("salary_cap")
    if not salary_cap or salary_cap.get("team_salary_cap") is None:
        return
    league_cap_units = int(salary_cap["team_salary_cap"])
    target_cap_season = cap_season(snapshot, season)
    is_offseason = (
        (snapshot.get("season_info") or {}).get("week_type") == "OffSeason"
        or (snapshot.get("season") or {}).get("week_type") == "OffSeason"
    )
    slots = {}
    if not is_offseason:
        for p in snapshot.get("draft_picks") or []:
            if p.get("year_offset") == 0 and p.get("current_team_index") is not None:
                slots.setdefault(p["current_team_index"], []).append(p["pick_number"] + 1)

    count = 0
    for team in snapshot.get("teams", []):
        tidx = team.get("team_index")
        tid = teams.get(tidx)
        cap_block = team.get("cap")
        if tid is None or not cap_block:
            continue
        vals = team_cap_dollars(league_cap_units, cap_block)
        if not is_offseason and slots.get(tidx):
            vals["next_rookie_reserve"] = rookie_reserve_estimate(slots[tidx], vals["cap"])
        upsert_team_cap(cur, tid, target_cap_season, vals, capture_id)
        if is_offseason and "rookie_reserve_dollars" in vals:
            cur.execute(
                "UPDATE team_cap_seasons SET next_rookie_reserve = %s WHERE team_id = %s AND season = %s",
                (vals["rookie_reserve_dollars"], tid, season),
            )
        count += 1
    if count:
        report["team_caps"] = count


load_team_cap = load_team_caps


TEAM_RATING_COLUMNS = {"ovr": "team_ovr", "off": "off_ovr", "def": "def_ovr"}


def load_team_ratings(cur, snapshot, season, teams, report):
    """Madden's team ratings (reader_version >= 5, snapshot teams[].ratings) into team_seasons for the season. A PC
    franchise never has the PS5 Team Overalls OCR capture, so this is where team_ovr / off_ovr / def_ovr come from;
    older snapshots add nothing."""
    n = 0
    for t in snapshot["teams"]:
        tid, ratings = teams.get(t["team_index"]), t.get("ratings")
        if tid is None or not ratings:
            continue
        vals = {col: ratings.get(key) for key, col in TEAM_RATING_COLUMNS.items()}
        cols = list(vals)
        cur.execute(f"INSERT INTO team_seasons (team_id, season, {', '.join(cols)}) VALUES (%s, %s, "
                    f"{', '.join(['%s'] * len(cols))}) ON CONFLICT (team_id, season) DO UPDATE SET "
                    + ", ".join(f"{c} = EXCLUDED.{c}" for c in cols), (tid, season, *[vals[c] for c in cols]))
        n += 1
    if n:
        report["team_ratings"] = n


def load_depth_charts(cur, snapshot, season, week, teams, players, report):
    """The save's depth charts (reader_version >= 4) as depth_charts rows, source MADDEN, for (season, week). A team's
    MADDEN rows for that week are replaced (depth_chart_engine.store). A slot holding a pgid that wasn't loaded (a
    draft prospect, a deleted player) is skipped like an empty slot; positions outside POSITION_SLOTS are ignored."""
    charts = snapshot.get("depth_charts")
    if charts is None:
        return
    if week is None:
        report["depth_charts"] = "skipped: the save isn't in a regular-season or playoff week"
        return
    n_teams = n_rows = unknown = 0
    for entry in charts:
        team = teams.get(entry.get("team_index"))
        if team is None:
            continue
        chart = {}
        for slot, pgids in (entry.get("slots") or {}).items():
            if slot not in depth_chart_engine.POSITION_SLOTS:
                continue
            ids = []
            for pgid in list(pgids or [])[:depth_chart_engine.DEPTH]:
                who = players.get(pgid) if pgid is not None else None
                if pgid is not None and who is None:
                    unknown += 1
                ids.append(who[0] if who else None)
            chart[slot] = ids
            n_rows += sum(1 for i in ids if i is not None)
        depth_chart_engine.store(cur, team, season, week, chart, "MADDEN")
        n_teams += 1
    report["depth_charts"] = n_teams
    report["depth_chart_rows"] = n_rows
    report["depth_chart_unknown_players"] = unknown


SLIDER_KEYS = ("progression_by_age", "progression_by_position", "regression_by_age", "regression_by_position")


def slider_values(snapshot):
    """{slider key: {field: value} or None when the record wasn't found}, or None for a snapshot without
    league_settings (reader_version < 4)."""
    settings = snapshot.get("league_settings")
    if settings is None:
        return None
    sliders = settings.get("sliders") or {}
    return {k: (dict(sliders[k].get("values") or {}) if sliders.get(k) else None) for k in SLIDER_KEYS}


def nonzero_sliders(snapshot):
    """[(slider key, field, value)] for every slider value that isn't 0, and (key, None, None) for a slider record
    the reader didn't find. Empty for a snapshot without league_settings."""
    values = slider_values(snapshot)
    out = []
    for key in SLIDER_KEYS if values is not None else ():
        vals = values[key]
        if vals is None:
            out.append((key, None, None))
            continue
        out.extend((key, f, v) for f, v in vals.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v != 0)
    return out


def league_settings_report(snapshot, report):
    """Adds `league_settings` (slider values, dev-trait regression flag) and `settings_warnings` to the report for a
    reader_version >= 4 snapshot; older snapshots add nothing."""
    values = slider_values(snapshot)
    if values is None:
        return
    settings = snapshot["league_settings"]
    report["league_settings"] = {"sliders": values,
                                 "dev_trait_regression_field": settings.get("dev_trait_regression_field"),
                                 "dev_trait_regression_enabled": settings.get("dev_trait_regression_enabled")}
    report["settings_warnings"] = [
        f"{key}: slider record not found in the save" if field is None else
        f"{key}.{field} = {value} (Project Mu expects 0)" for key, field, value in nonzero_sliders(snapshot)]


def current_week(snapshot):
    """The save's current week in games.week numbering, or None outside the regular season and playoffs."""
    wk = game_week(snapshot["season"]["week_type"], snapshot["season"]["week_index"])
    return wk[0] if wk else None


def counter_position(snapshot):
    """(stage, week) for a career-counter row: the last played week the load's delta covers, not the save's
    current week. A save at regular-season week_index i has played through week i (0 when the season has not
    started); a playoff save has played through the previous round (18 before the wild card, 19/20/21 before the
    next rounds; the Pro Bowl at week 22 has no game). Loads outside a playable week use a sentinel week with a
    stage, so they cannot overwrite the preseason baseline: PRESEASON week 0, OFFSEASON week -1, PROBOWL week -2."""
    season = snapshot["season"]
    kind = season.get("week_type") or ""
    if kind == "RegularSeason":
        idx = season.get("week_index")
        if isinstance(idx, int) and idx > 0:
            return "WEEK", idx
        return "PRESEASON", 0
    if kind in PLAYOFF_WEEKS:
        return "WEEK", PLAYOFF_PREVIOUS[PLAYOFF_WEEKS[kind][0]]
    low = kind.lower()
    if "prob" in low:
        return "PROBOWL", -2
    if "off" in low:
        return "OFFSEASON", -1
    return "PRESEASON", 0


def update_league_state(cur, season, week, report):
    """Moves league_state to the save's week: never back, and only for the league's season or the next one (a test
    load as a far-off season leaves it alone)."""
    cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1")
    stored_season, stored_week = cur.fetchone()
    if week is None:
        report["league_state"] = f"kept {stored_season} week {stored_week}: no current week in the save"
    elif season == stored_season + 1 or (season == stored_season and week > stored_week):
        cur.execute("UPDATE league_state SET current_season = %s, current_week = %s WHERE id = 1", (season, week))
        report["league_state"] = f"{stored_season} week {stored_week} -> {season} week {week}"
    else:
        report["league_state"] = f"kept {stored_season} week {stored_week} (save: {season} week {week})"


def load_snapshot(cur, snapshot, season=None, capture_id=None, capture_folder=None, personality_context=None):
    """The whole load on an open cursor (the caller commits or rolls back). Returns the report. personality_context
    ({"manifest", "review", "handoffs"?}) applies a reviewed lifecycle manifest in the same transaction; without it
    the personality step only observes (load_personality)."""
    if snapshot.get("meta", {}).get("game_year") != 27:
        raise LoadError(f"not a Madden 27 snapshot: game_year {snapshot.get('meta', {}).get('game_year')}")
    season = season or snapshot["season"]["calendar_year"]
    report = {"season": season, "franchise_year": snapshot["season"]["franchise_year"],
              "save_week": {k: snapshot["season"][k] for k in ("week_type", "week_index", "stage")}}
    teams = team_ids(cur, snapshot)
    load_team_ratings(cur, snapshot, season, teams, report)
    players = load_players(cur, snapshot, season, teams, report)
    report["coach_link"] = link_staff(cur, snapshot, season)
    load_retirements(cur, snapshot, season, teams, report, capture_id)
    load_player_draft_facts(cur, snapshot, teams, report)
    load_player_negotiations(cur, snapshot, season, teams, players, report)
    load_player_attributes(cur, snapshot, season, players, report, capture_folder=capture_folder)
    games = load_games(cur, snapshot, season, teams, report)
    load_game_lines(cur, snapshot, games, players, report)
    load_team_scores(cur, games, report)
    load_season_lines(cur, snapshot, season, players, report)
    load_career_counters(cur, snapshot, season, players, capture_id, report)
    load_contracts(cur, snapshot, season, players, report, capture_id)
    load_team_caps(cur, snapshot, season, teams, report, capture_id)
    week = current_week(snapshot)
    report["current_week"] = week
    load_injuries(cur, snapshot, season, week, players, report)
    load_highlights(cur, games, season, report)
    load_depth_charts(cur, snapshot, season, week, teams, players, report)
    board = load_draft_class(cur, snapshot, season, report, capture_folder)
    report["prospect_ratings"] = store_prospect_ratings(cur, snapshot, season + 1, capture_folder or f"save_{season}",
                                                        report)
    load_personality(cur, snapshot, season, players, report, personality_context, board, capture_folder)
    league_settings_report(snapshot, report)
    update_league_state(cur, season, week, report)
    # an offseason stop is the league's offseason: move league_state there even when no Super Bowl load did, so the
    # SQL half of the rookie rule agrees with the Python half (M-4257 F1)
    if snapshot_is_offseason(snapshot):
        record_offseason_stop(cur, season, report)
    return report


REPORT_COUNTS = ("players", "players_created", "players_drafted", "players_undrafted", "players_draft_filled",
                 "retirements", "player_attributes", "player_attributes_unchanged",
                 "player_attributes_in_season_changes", "games", "games_completed", "game_line_rows", "team_stat_rows",
                 "season_line_rows", "contracts", "injuries", "games_with_scoring_plays", "depth_charts",
                 "depth_chart_rows", "team_ratings", "draft_prospects", "team_caps", "prospect_ratings",
                 "career_counter_rows", "player_negotiations")


def capture_row(cur, path, season, week):
    """The run's `captures` row (mode `save`, folder = the snapshot's directory name); a run already loaded is
    refused."""
    folder = os.path.basename(os.path.dirname(os.path.abspath(path)))
    cur.execute("SELECT id, status FROM captures WHERE folder = %s", (folder,))
    row = cur.fetchone()
    if row and row[1] == "loaded":
        raise LoadError(f"{folder} is already loaded")
    if row:
        cur.execute("UPDATE captures SET mode = 'save', season = %s, week = %s, error = NULL WHERE id = %s",
                    (season, week, row[0]))
        return row[0]
    cur.execute("INSERT INTO captures (folder, mode, season, week, status, extracted_at) "
                "VALUES (%s, 'save', %s, %s, 'extracted', now()) RETURNING id", (folder, season, week))
    return cur.fetchone()[0]


def personality_context(manifest_path=None, review_path=None):
    """--personality-manifest / --personality-review as a load_personality context (both or neither)."""
    if not manifest_path and not review_path:
        return None
    if not (manifest_path and review_path):
        raise LoadError("--personality-manifest and --personality-review go together")
    with open(manifest_path) as fh:
        manifest = json.load(fh)
    with open(review_path) as fh:
        review = json.load(fh)
    return {"manifest": manifest, "review": review, "handoffs": manifest.get("handoffs") or []}


def load(path, season=None, commit=False, personality=None):
    with open(path) as fh:
        snapshot = json.load(fh)
    folder = os.path.basename(os.path.dirname(os.path.abspath(path)))
    with psycopg.connect(DSN) as conn:
        cur = conn.cursor()
        cid = None
        if commit:
            cid = capture_row(cur, path, season or snapshot["season"]["calendar_year"], current_week(snapshot))
        report = load_snapshot(cur, snapshot, season, capture_id=cid, capture_folder=folder,
                               personality_context=personality)
        if commit:
            cur.execute("UPDATE captures SET status = 'loaded', loaded_at = now(), row_counts = %s WHERE id = %s",
                        (json.dumps({k: report[k] for k in REPORT_COUNTS if isinstance(report.get(k), int)}), cid))
            conn.commit()
        else:
            conn.rollback()
        report["committed"] = commit
        report["capture_id"] = cid
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("snapshot", help="JSON written by pipeline/save_reader/pc_save_reader.mjs")
    ap.add_argument("--season", type=int, help="season to load as (default: the save's calendar year)")
    ap.add_argument("--commit", action="store_true", help="write the load (default: run, report, roll back)")
    ap.add_argument("--personality-manifest", metavar="PATH",
                    help="reviewed lifecycle manifest previewed from this snapshot (tools/personality_inventory.py)")
    ap.add_argument("--personality-review", metavar="PATH", help="JR's review receipt naming the manifest's hash")
    a = ap.parse_args()
    try:
        report = load(a.snapshot, a.season, a.commit,
                      personality_context(a.personality_manifest, a.personality_review))
    except LoadError as e:
        print(f"LOAD STOPPED, nothing written: {e}")
        sys.exit(1)
    print(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
