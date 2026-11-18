"""Press conference fact sheet and line checker (PRESS_CONFERENCE_PLAN §2.1, §2.3; PROJECT_SPEC §2.14, §3, §7.2).

`fact_sheet(cur, game_id)` builds the one frozen set of facts both pressers of a game share. Every number in it
comes from the engines or the database; a value the data does not record is ``None`` (never 0). `check_line`
guards a reporter's or coach's line against that sheet: scores, ``N <stat>`` phrases, records and streaks, playoff
standing, person names and event attributions. Ages, contract figures and historical claims are out of scope, and
opinions always pass.

Everything is read through the cursor the caller owns, except two readers that already own their connection
(`db_tools.get_game_box_score`, a LangChain tool) and `records_engine.find_records_broken_in_week`, which reads the
record book with many queries. Both are module-level names so callers and tests can replace them. The records reader
already ranks against the recorded season line where a seeded BOOK row disagrees (D2, 2026-11-12), so a press sheet
cannot call a mark broken that the writer tools rank.
"""
from __future__ import annotations

import math
import re
from engines.relationship_producers.rules import FIRING_LINE, HOT_SEAT_PRESSURE

from engines import game_script_engine
from engines.coach_profile import fetch_team_coach
from engines.records_engine import find_records_broken_in_week
from newsroom import db_tools
from newsroom import roster_moves as rm
from pipeline.mod_packs import broadcast_window

# db_tools' box-score reader is a LangChain StructuredTool; keep the plain function so `fact_sheet` can call it
# directly (tests patch this module-level name).
get_game_box_score = getattr(db_tools.get_game_box_score, "func", db_tools.get_game_box_score)

PLAYOFF_SEEDS = 7

# The real people in the press pool. A reporter may name himself (or a colleague) without the NAME check firing;
# these are the display names in newsroom/config/agent_accounts.json plus the two pool archetypes without accounts.
PUBLIC_FIGURES = (
    "Adam Schefter", "Emmanuel Acho", "Bill Barnwell", "Matthew Berry", "Jeffri Chadiha", "Ryan Clark",
    "Colin Cowherd", "Rich Eisen", "Kirk Herbstreit", "J.J. Watt", "KC Joyner", "Mina Kimes", "Pat McAfee",
    "Chad Johnson", "Dan Orlovsky", "Ian Rapoport", "Robert Griffin III", "Gregg Rosenthal", "Mike Sando",
    "Shannon Sharpe", "Bill Simmons", "Skip Bayless", "Stephen A. Smith", "The Athletic Staff", "Trey Wingo",
    "Field Yates", "Mel Kiper",
)

# Place names and quoted/unquoted company and broadcast names that are not people. Team names and cities are added
# from the sheet at check time.
PLACES = (
    "Kansas City", "New York", "Los Angeles", "San Francisco", "Tampa Bay", "Green Bay", "Las Vegas",
    "New Orleans", "New England", "Mexico City", "Rio de Janeiro", "Sao Paulo", "United States",
    "Great Britain", "East Rutherford", "Foxborough", "Jersey City", "St. Louis", "San Diego", "Oakland",
)
COMPANIES = (
    "Pro Football Focus", "Pro Football Talk", "The Athletic", "Sports Illustrated", "CBS Sports", "NFL Network",
    "FOX Sports", "Fox Sports", "The Ringer", "Bleacher Report", "USA Today", "Associated Press",
    "The Associated Press", "NFL Films", "Madden NFL", "Amazon Prime", "Paramount Plus", "Monday Night Football",
    "Sunday Night Football", "Thursday Night Football", "Super Bowl", "Pro Bowl", "Hall of Fame", "All-Pro",
    "Wild Card", "Divisional Round", "Conference Championship", "First Team", "Second Team",
)
# Capitalised football phrases that are not people.
FOOTBALL_PHRASES = (
    "West Coast", "Air Raid", "Run and Shoot", "Pro Style", "Zone Read", "Play Action", "Play-Action",
    "Two-Minute Drill", "Two Minute Drill", "Screen Pass", "Deep Ball", "Hail Mary", "Lambeau Leap",
    "Gatorade Bath", "Black Monday", "Monday Morning", "Time of Possession", "Locker Room", "Front Office",
    "Turnover Margin", "Special Teams", "Offensive Line", "Defensive Line", "Practice Squad", "Injury Report",
    "Depth Chart", "Game Plan", "Pass Rush", "Run Game", "Red Zone", "Goal Line", "First-Team", "Second-Team",
)
# Every club's full name, so a presser can mention another team without the NAME check firing.
NFL_TEAMS = (
    "Arizona Cardinals", "Atlanta Falcons", "Baltimore Ravens", "Buffalo Bills", "Carolina Panthers",
    "Chicago Bears", "Cincinnati Bengals", "Cleveland Browns", "Dallas Cowboys", "Denver Broncos", "Detroit Lions",
    "Green Bay Packers", "Houston Texans", "Indianapolis Colts", "Jacksonville Jaguars", "Kansas City Chiefs",
    "Las Vegas Raiders", "Los Angeles Chargers", "Los Angeles Rams", "Miami Dolphins", "Minnesota Vikings",
    "New England Patriots", "New Orleans Saints", "New York Giants", "New York Jets", "Philadelphia Eagles",
    "Pittsburgh Steelers", "San Francisco 49ers", "Seattle Seahawks", "Tampa Bay Buccaneers", "Tennessee Titans",
    "Washington Commanders",
)

# Canonical NFL team aliases for off-sheet record/score attribution (D26 / NEW-7).
_NFL_TEAM_ROWS = (
    ("ARI", "Arizona", "Cardinals", ("AZ",)),
    ("ATL", "Atlanta", "Falcons", ()),
    ("BAL", "Baltimore", "Ravens", ()),
    ("BUF", "Buffalo", "Bills", ()),
    ("CAR", "Carolina", "Panthers", ()),
    ("CHI", "Chicago", "Bears", ()),
    ("CIN", "Cincinnati", "Bengals", ()),
    ("CLE", "Cleveland", "Browns", ()),
    ("DAL", "Dallas", "Cowboys", ()),
    ("DEN", "Denver", "Broncos", ()),
    ("DET", "Detroit", "Lions", ()),
    ("GB", "Green Bay", "Packers", ()),
    ("HOU", "Houston", "Texans", ()),
    ("IND", "Indianapolis", "Colts", ()),
    ("JAX", "Jacksonville", "Jaguars", ("JAC",)),
    ("KC", "Kansas City", "Chiefs", ()),
    ("LV", "Las Vegas", "Raiders", ()),
    ("LAC", "Los Angeles", "Chargers", ()),
    ("LAR", "Los Angeles", "Rams", ("LA",)),
    ("MIA", "Miami", "Dolphins", ()),
    ("MIN", "Minnesota", "Vikings", ()),
    ("NE", "New England", "Patriots", ()),
    ("NO", "New Orleans", "Saints", ()),
    ("NYG", "New York", "Giants", ()),
    ("NYJ", "New York", "Jets", ()),
    ("PHI", "Philadelphia", "Eagles", ()),
    ("PIT", "Pittsburgh", "Steelers", ()),
    ("SF", "San Francisco", "49ers", ()),
    ("SEA", "Seattle", "Seahawks", ()),
    ("TB", "Tampa Bay", "Buccaneers", ("Bucs",)),
    ("TEN", "Tennessee", "Titans", ()),
    ("WAS", "Washington", "Commanders", ("WSH",)),
)
_NFL_ABBR_CANON = {abbr: abbr for abbr, _, _, _ in _NFL_TEAM_ROWS}
for _abbr, _, _, _extras in _NFL_TEAM_ROWS:
    for _ex in _extras:
        if _ex.isupper():
            _NFL_ABBR_CANON[_ex] = _abbr
_NFL_NAME_TO_ABBR = {}
for _abbr, _city, _nick, _extras in _NFL_TEAM_ROWS:
    _NFL_NAME_TO_ABBR[f"{_city} {_nick}".lower()] = _abbr
    _NFL_NAME_TO_ABBR[_nick.lower()] = _abbr
    for _ex in _extras:
        if not _ex.isupper():
            _NFL_NAME_TO_ABBR[_ex.lower()] = _abbr
    if _city not in ("New York", "Los Angeles"):
        _NFL_NAME_TO_ABBR[_city.lower()] = _abbr
_NFL_NAME_TO_ABBR["new york"] = "_AMBIGUOUS_NY"
_NFL_NAME_TO_ABBR["los angeles"] = "_AMBIGUOUS_LA"
_NFL_ABBR_RE = re.compile(r"\b(" + "|".join(sorted(_NFL_ABBR_CANON, key=len, reverse=True)) + r")\b")
_NFL_NAME_RE = re.compile(
    r"\b(" + "|".join(re.escape(n) for n in sorted(_NFL_NAME_TO_ABBR, key=len, reverse=True)) + r")\b",
    re.I,
)

# Capitalised words that open a phrase but are not a name.
NAME_STOPWORDS = {
    "the", "a", "an", "this", "that", "these", "those", "there", "here", "where", "when", "why", "how", "what",
    "who", "which", "whose", "we", "you", "they", "he", "she", "it", "i", "our", "your", "their", "his", "her",
    "its", "my", "and", "but", "so", "or", "if", "because", "as", "at", "by", "for", "from", "in", "into", "of",
    "on", "to", "with", "without", "about", "after", "before", "during", "over", "under", "since", "again", "also",
    "then", "now", "still", "just", "only", "even", "very", "really", "much", "more", "most", "some", "any",
    "all", "every", "each", "both", "either", "neither", "another", "other", "same", "different", "first",
    "second", "third", "fourth", "last", "next", "previous", "one", "two", "three", "four", "five", "six",
    "seven", "eight", "nine", "ten", "good", "great", "bad", "tough", "right", "sure", "yeah", "yep", "nope",
    "okay", "ok", "alright", "thanks", "thank", "sorry", "please", "absolutely", "exactly", "definitely",
    "probably", "maybe", "obviously", "honestly", "unfortunately", "fortunately", "basically", "actually",
    "look", "listen", "well", "no", "yes", "god", "coach", "head", "coordinator", "assistant", "offensive",
    "defensive", "special", "teams", "team", "general", "manager", "owner", "president", "mr", "mrs", "ms", "dr",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february",
    "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
    "christmas", "thanksgiving", "eve", "year", "years", "day", "days", "week", "weeks", "month", "months",
    "new", "last", "this", "next",
    "offense", "defense", "quarter", "half", "overtime", "red", "zone", "goal", "line", "field", "two-point",
    "two", "point", "points", "play", "game", "season", "week", "injury", "report", "depth", "chart",
    # Positions, titles and shorthand that open or sit beside a phrase without being a name: "QB Love",
    # "Coach Saleh", "veteran Brown" are one man each (audit-h Batch H B-1). They are stopwords, so `check_names`
    # also skips "QB Love" as an invented full name and `_short_name_ok` never reads one as a name half.
    "qb", "rb", "hb", "fb", "wr", "te", "ol", "ot", "og", "c", "dl", "de", "dt", "nt", "lb", "ilb", "olb", "mlb",
    "cb", "db", "fs", "ss", "k", "p", "ls", "ed", "edge", "s", "dc", "oc", "hc", "gm", "rookie", "vet", "veteran",
    "captain", "starter", "backup", "pro", "all-pro",
}

STANDARD_PLAYER_KEYS = (
    "pass_yards", "pass_tds", "interceptions", "rush_attempts", "rush_yards", "rush_tds", "receptions",
    "rec_yards", "rec_tds", "fumbles", "def_tackles", "sacks", "def_ints", "def_tds", "def_forced_fumbles",
    "def_fumble_recoveries", "kick_fgm", "kick_fga", "kick_xpm", "kick_xpa", "yards", "touchdowns",
)

# ------------------------------------------------------------------------------------------------ fact sheet ---
def fact_sheet(cur, game_id: int) -> dict:
    """The frozen fact sheet for one game (plan §2.3). Returns ``{}`` when the game is not found."""
    cur.execute("""
        SELECT g.id, g.season, g.week, COALESCE(g.game_type, 'REGULAR_SEASON'), g.game_time, g.status,
               g.home_team_id, ht.name, ht.city, ht.abbreviation, ht.conference, ht.division, g.home_score,
               g.away_team_id, at.name, at.city, at.abbreviation, at.conference, at.division, g.away_score
        FROM games g
        JOIN teams ht ON ht.id = g.home_team_id
        JOIN teams at ON at.id = g.away_team_id
        WHERE g.id = %s
    """, (game_id,))
    row = cur.fetchone()
    if not row:
        return {}

    (gid, season, week, game_type, game_time, status,
     home_id, home_name, home_city, home_abbr, home_conf, home_div, home_score,
     away_id, away_name, away_city, away_abbr, away_conf, away_div, away_score) = row

    home = {"id": home_id, "name": home_name, "city": home_city, "abbr": home_abbr,
            "conference": home_conf, "division": home_div, "home": True, "score": home_score}
    away = {"id": away_id, "name": away_name, "city": away_city, "abbr": away_abbr,
            "conference": away_conf, "division": away_div, "home": False, "score": away_score}
    team_by_id = {home["id"]: home, away["id"]: away}

    # Every completed game up to this week: records, streaks, standings and the league blocks all come from it.
    cur.execute("""
        SELECT id, week, game_type, home_team_id, away_team_id, home_score, away_score
        FROM games
        WHERE season = %s AND status = 'COMPLETED' AND week <= %s
        ORDER BY week, id
    """, (season, week))
    season_games = [dict(zip(("id", "week", "game_type", "home_team_id", "away_team_id",
                              "home_score", "away_score"), r)) for r in cur.fetchall()]

    cur.execute("SELECT id, name, city, abbreviation, conference, division FROM teams ORDER BY division, name")
    teams = [dict(zip(("id", "name", "city", "abbr", "conference", "division"), r)) for r in cur.fetchall()]

    team_stats = _team_stats(cur, game_id)
    ts_away = _stats_for(team_stats, away["name"])
    ts_home = _stats_for(team_stats, home["name"])
    quarter_scores = {away["abbr"]: _quarters(ts_away), home["abbr"]: _quarters(ts_home)}
    broadcast = broadcast_window(game_time, away.get("conference"))

    script = _load_script(cur, game_id)
    box = _box_score(game_id)

    records_before, records_after = _team_records(season_games, gid, (away["id"], home["id"]))
    division_place, conference_seed = _standings(teams, records_after)
    record_events = _records_for_week(cur, season, week)

    player_lines, team_aggs = _player_lines(cur, game_id, season, week, team_by_id)
    team_stats_list = []
    for team, ts, opp_ts in ((away, ts_away, ts_home), (home, ts_home, ts_away)):
        team_stats_list.append(_team_facts(
            cur, team, season, week, season_games, ts, opp_ts, player_lines, team_aggs,
            records_before, records_after, division_place, conference_seed, record_events))

    league = _league_block(season_games, teams, gid, week, records_after)

    game_block = {
        "id": gid, "season": season, "week": week, "game_type": game_type, "status": status,
        "game_time": game_time, "broadcast_window": broadcast,
        "home": _team_ref(home), "away": _team_ref(away),
        "final": {"home": home_score, "away": away_score},
        "quarter_scores": quarter_scores,
    }
    names = _collect_names(team_stats_list, player_lines, (away, home))
    numbers = _numbers_index(game_block, team_stats_list, player_lines)

    return {
        "game": game_block,
        "box": box,
        "script": _script_block(script),
        "teams": team_stats_list,
        "league": league,
        "names": names,
        "numbers": numbers,
    }


def _team_ref(team):
    return {"id": team["id"], "name": team["name"], "city": team.get("city"), "abbr": team["abbr"]}


def _box_score(game_id):
    try:
        box = get_game_box_score(game_id)
    except Exception:
        return None
    if not box or (isinstance(box, str) and box.startswith("Error:")):
        return None
    return box


def _load_script(cur, game_id):
    try:
        cur.execute("SELECT script FROM game_scripts WHERE game_id = %s", (game_id,))
        row = cur.fetchone()
        if row and row[0]:
            return row[0]
    except Exception:
        pass
    try:
        script, _ = game_script_engine.ensure_script(cur, game_id)
        return script
    except Exception:
        return None


def _script_block(script):
    summary = game_script_engine.script_summary(script) if script else {}
    script = script or {}
    return {
        "shape": script.get("shape"),
        "storyline": summary.get("storyline") or script.get("storyline"),
        "lead_changes": script.get("lead_changes"),
        "largest_lead": script.get("largest_lead"),
        "winner_deficit": script.get("winner_largest_deficit"),
        "key_moments": summary.get("key_moments") or [],
        "halftime": summary.get("halftime"),
        "winning_score": summary.get("winning_score"),
        "overtime": bool(summary.get("overtime") or script.get("overtime")),
    }


def _team_stats(cur, game_id):
    """{team_name: {...}} from team_stats. A missing table/rows reads as {}."""
    try:
        cur.execute("""
            SELECT team_name, total_offense, total_yards_gained, passing_yards, rushing_yards, turnovers,
                   q1, q2, q3, q4, ot
            FROM team_stats
            WHERE game_id = %s
            ORDER BY team_name
        """, (game_id,))
        rows = cur.fetchall()
    except Exception:
        return {}
    out = {}
    for r in rows:
        out[r[0]] = dict(zip(("team_name", "total_offense", "total_yards_gained", "passing_yards",
                              "rushing_yards", "turnovers", "q1", "q2", "q3", "q4", "ot"), r))
    return out


def _stats_for(team_stats, name):
    if name in team_stats:
        return team_stats[name]
    lower = (name or "").lower()
    for key, row in team_stats.items():
        if (key or "").lower() == lower:
            return row
    return None


def _quarters(ts):
    if not ts:
        return None
    vals = [ts.get("q1"), ts.get("q2"), ts.get("q3"), ts.get("q4")]
    if any(v is None for v in vals):
        return None
    out = list(vals)
    if ts.get("ot") is not None:
        out.append(ts["ot"])
    return out


def _team_records(season_games, game_id, team_ids):
    """({team_id: (w, l, t)}, {team_id: (w, l, t)}) before and after this game (regular season only).

    Every team that appears in a game gets a row, so division and conference standings see the whole league."""
    before = {t: [0, 0, 0] for t in team_ids}
    after = {t: [0, 0, 0] for t in team_ids}
    for g in season_games:
        if (g["game_type"] or "REGULAR_SEASON") != "REGULAR_SEASON":
            continue
        hs, as_ = g["home_score"], g["away_score"]
        if hs is None or as_ is None:
            continue
        for tid, pf, pa in ((g["home_team_id"], hs, as_), (g["away_team_id"], as_, hs)):
            before.setdefault(tid, [0, 0, 0])
            after.setdefault(tid, [0, 0, 0])
            idx = 0 if pf > pa else 1 if pf < pa else 2
            after[tid][idx] += 1
            if g["id"] != game_id:
                before[tid][idx] += 1
    return ({k: tuple(v) for k, v in before.items()}, {k: tuple(v) for k, v in after.items()})


def _record_text(rec):
    if rec is None:
        return None
    w, l, t = rec
    return f"{w}-{l}-{t}" if t else f"{w}-{l}"


def _standings(teams, records):
    """({team_id: division_place}, {team_id: conference_seed}) from the after-game regular-season records."""
    def pct(tid):
        w, l, t = records.get(tid, (0, 0, 0))
        played = w + l + t
        return (w + 0.5 * t) / played if played else 0.0

    by_div, by_conf = {}, {}
    for t in teams:
        by_div.setdefault(t["division"], []).append(t)
        by_conf.setdefault(t["conference"], []).append(t)
    place = {}
    for rows in by_div.values():
        rows = sorted(rows, key=lambda t: (pct(t["id"]), -t["id"]), reverse=True)
        for i, t in enumerate(rows, 1):
            place[t["id"]] = i
    seed = {}
    for rows in by_conf.values():
        rows = sorted(rows, key=lambda t: (pct(t["id"]), -t["id"]), reverse=True)
        for i, t in enumerate(rows, 1):
            seed[t["id"]] = i
    return place, seed


def _streak(season_games, team_id):
    games = [g for g in season_games if team_id in (g["home_team_id"], g["away_team_id"])
             and g["home_score"] is not None and g["away_score"] is not None]
    games.sort(key=lambda g: (g["week"], g["id"]))
    if not games:
        return {"type": None, "count": 0}
    last = games[-1]
    home = last["home_team_id"] == team_id
    win = (last["home_score"] > last["away_score"]) if home else (last["away_score"] > last["home_score"])
    tie = last["home_score"] == last["away_score"]
    kind = "T" if tie else ("W" if win else "L")
    count = 0
    for g in reversed(games):
        h = g["home_team_id"] == team_id
        if g["home_score"] == g["away_score"]:
            this = "T"
        else:
            this = "W" if ((g["home_score"] > g["away_score"]) == h) else "L"
        if this != kind:
            break
        count += 1
    return {"type": kind, "count": count}


def _team_facts(cur, team, season, week, season_games, ts, opponent_ts, player_lines, team_aggs,
                records_before, records_after, division_place, conference_seed, record_events):
    abbr = team["abbr"]
    players = [p for p in player_lines if p["team"] == abbr]
    agg = team_aggs.get(abbr, {})

    yards = None
    if ts:
        if ts.get("total_yards_gained") is not None:
            yards = ts["total_yards_gained"]
        elif ts.get("total_offense") is not None:
            yards = ts["total_offense"]
        elif ts.get("passing_yards") is not None and ts.get("rushing_yards") is not None:
            yards = ts["passing_yards"] + ts["rushing_yards"]
    line = {
        "yards": yards,
        "pass_yards": ts.get("passing_yards") if ts else None,
        "rush_yards": ts.get("rushing_yards") if ts else None,
        "turnovers": ts.get("turnovers") if ts else None,
        "takeaways": opponent_ts.get("turnovers") if opponent_ts else None,
        "sacks": agg.get("sacks"),
    }
    transactions, transaction_players = _transactions(cur, team["id"], season, week)

    return {
        "team_id": team["id"],
        "name": team["name"],
        "city": team.get("city"),
        "abbr": abbr,
        "conference": team.get("conference"),
        "division": team.get("division"),
        "home": bool(team.get("home")),
        "record_before": _record_text(records_before.get(team["id"])),
        "record_after": _record_text(records_after.get(team["id"])),
        "streak": _streak(season_games, team["id"]),
        "division_place": division_place.get(team["id"]),
        "conference_seed": conference_seed.get(team["id"]),
        "coach": _coach_facts(cur, team["id"], season),
        "line": line,
        "players": players,
        "injuries": _injuries(cur, team["id"], season, week),
        "transactions": transactions,
        "transaction_players": transaction_players,
        "records": [e for e in record_events if e.get("team_id") == team["id"]],
    }


def _coach_facts(cur, team_id, season):
    try:
        coach = fetch_team_coach(cur, team_id, season)
    except Exception:
        coach = None
    if not coach:
        return None
    start = coach.get("start_season")
    out = {
        "id": coach.get("id"),
        "name": coach.get("coach_name"),
        "tenure": (season - start + 1) if start else None,
        "with_team_since": start,
        "slant": coach.get("slant"),
        "schemes": {
            "offense": coach.get("offensive_scheme"),
            "defense": coach.get("defensive_scheme"),
        },
        "tendencies": {
            "pass_lean": coach.get("pass_lean"),
            "fourth_down_aggressiveness": coach.get("fourth_down_aggressiveness"),
            "man_coverage": coach.get("man_coverage"),
        },
        "hot_seat": None,
    }
    try:
        cur.execute("""
            SELECT score, fired, phase, inputs
            FROM coach_hot_seat
            WHERE season <= %s AND team_id = %s AND coach_id = %s
            ORDER BY season DESC, phase
            LIMIT 1
        """, (season, team_id, coach.get("id")))
        row = cur.fetchone()
    except Exception:
        row = None
    if row:
        score, fired, phase = row[0], bool(row[1]), row[2]
        # Every team gets a `coach_hot_seat` row each offseason, so a retained coach with a negative score is not
        # under pressure; only a fired coach or one past the producer rules' pressure share gets a line.
        if fired or float(score or 0.0) >= HOT_SEAT_PRESSURE * FIRING_LINE:
            verdict = "fired" if fired else "retained"
            line = f"Hot seat: score {float(score or 0.0):.2f}, {verdict}" + (f" ({phase})" if phase else "")
            out["hot_seat"] = {"score": float(score) if score is not None else None,
                               "fired": fired, "phase": phase, "line": line}
    return out


def _injuries(cur, team_id, season, week):
    """Injuries new this week: this week's report rows whose player was not on last week's report."""
    try:
        cur.execute("""
            SELECT week, player_name, position, injury_type, duration, weeks_remaining, is_ir
            FROM injuries
            WHERE season = %s AND team_id = %s AND week IN (%s, %s)
        """, (season, team_id, week, week - 1))
        rows = cur.fetchall()
    except Exception:
        return []
    current, before = [], set()
    for r in rows:
        _, name, position, injury_type, duration, weeks_remaining, is_ir = r
        if r[0] == week - 1:
            before.add(name)
        elif r[0] == week:
            current.append({"player_name": name, "position": position, "injury_type": injury_type,
                            "duration": duration, "weeks_remaining": weeks_remaining, "is_ir": bool(is_ir)})
    return [i for i in current
            if i["player_name"] not in before and ((i["injury_type"] or "").upper() != "NONE" or i["is_ir"])]


def _transactions(cur, team_id, season, week):
    """(this week's moves as roster_moves.move_line strings, the player names in them)."""
    try:
        cur.execute("""
            SELECT t.id, t.season, t.week, c.week, t.type, t.player_id, t.player_name, p.full_name, t.position,
                   t.from_team_id, t.to_team_id, ft.name, tt.name, t.contract_years, t.contract_value, t.flags,
                   t.raw_text
            FROM transactions t
            LEFT JOIN captures c ON c.id = t.capture_id
            LEFT JOIN players p ON p.id = t.player_id
            LEFT JOIN teams ft ON ft.id = t.from_team_id
            LEFT JOIN teams tt ON tt.id = t.to_team_id
            WHERE t.season = %s AND (t.from_team_id = %s OR t.to_team_id = %s)
            ORDER BY t.week DESC NULLS FIRST, t.id DESC
        """, (season, team_id, team_id))
        rows = [dict(zip(("id", "season", "week", "capture_week", "type", "player_id", "player_name",
                          "full_name", "position", "from_team_id", "to_team_id", "from_team", "to_team",
                          "contract_years", "contract_value", "flags", "raw_text"), r))
                for r in cur.fetchall()]
    except Exception:
        return [], []
    for r in rows:
        r["team"] = r.get("from_team") if r.get("type") == "RELEASED" else (r.get("to_team") or r.get("from_team"))
    try:
        rows = rm.new_this_week(rows, season, week)
    except Exception:
        rows = []
    out, names = [], []
    for r in rows:
        name = rm.display_name(r)
        if name and name != "Unknown player":
            names.append(name)
        try:
            out.append(rm.move_line(r, with_notable=False))
        except Exception:
            out.append(r.get("raw_text") or " ".join(x for x in (r.get("team"), r.get("type"), name) if x))
    return out, names


def _records_for_week(cur, season, week):
    try:
        return find_records_broken_in_week(cur, season, week) or []
    except Exception:
        return []


def _player_lines(cur, game_id, season, week, team_by_id):
    """({player entries}, {team abbr: aggregate line}) for everyone with a recorded line in this game."""
    entries = {}

    cur.execute("""
        SELECT ps.player_id, COALESCE(p.full_name, ps.player_name), ps.team_id, ps.position,
               ps.pass_yards, ps.pass_tds, ps.interceptions, ps.rush_attempts, ps.rush_yards, ps.rush_tds,
               ps.receptions, ps.rec_yards, ps.rec_tds, ps.fumb
        FROM player_stats ps
        LEFT JOIN players p ON p.id = ps.player_id
        WHERE ps.game_id = %s
        ORDER BY ps.team_id, ps.id
    """, (game_id,))
    offense_rows = cur.fetchall()
    for r in offense_rows:
        pid, name, tid, pos, py, ptd, ints, ra, ry, rtd, rec, recy, rectd, fumb = r
        team = team_by_id.get(tid)
        if not team or not name:
            continue
        key = pid if pid is not None else (tid, name)
        e = entries.setdefault(key, _empty_player(name, team["abbr"], pos, pid))
        e["line"].update({
            "pass_yards": py, "pass_tds": ptd, "interceptions": ints, "rush_attempts": ra,
            "rush_yards": ry, "rush_tds": rtd, "receptions": rec, "rec_yards": recy, "rec_tds": rectd,
            "fumbles": fumb,
        })

    cur.execute("""
        SELECT gl.team_id, gl.player_id, COALESCE(gl.full_name, gl.player_name), pse.position,
               gl.def_tackles, gl.def_sacks, gl.def_tfl, gl.def_ints, gl.def_forced_fumbles,
               gl.def_fumble_recoveries, gl.def_tds, gl.kick_fgm, gl.kick_fga, gl.kick_xpm, gl.kick_xpa
        FROM game_stat_lines gl
        LEFT JOIN player_seasons pse ON pse.player_id = gl.player_id AND pse.season = %s
        WHERE gl.game_id = %s AND gl.player_id IS NOT NULL
          AND (gl.def_tackles IS NOT NULL OR gl.kick_fga IS NOT NULL OR gl.kick_xpa IS NOT NULL)
        ORDER BY gl.team_id, gl.player_id
    """, (season, game_id))
    defense_rows = cur.fetchall()
    for r in defense_rows:
        tid, pid, name, pos, tackles, sacks, tfl, ints, ff, fr, dtd, fgm, fga, xpm, xpa = r
        team = team_by_id.get(tid)
        if not team or not name:
            continue
        e = entries.setdefault(pid if pid is not None else (tid, name),
                               _empty_player(name, team["abbr"], pos, pid))
        e["line"].update({
            "def_tackles": tackles, "sacks": _num(sacks), "def_tfl": tfl, "def_ints": ints,
            "def_forced_fumbles": ff, "def_fumble_recoveries": fr, "def_tds": dtd,
            "kick_fgm": fgm, "kick_fga": fga, "kick_xpm": xpm, "kick_xpa": xpa,
        })

    pids = [e["player_id"] for e in entries.values() if e["player_id"] is not None]
    averages = _averages(cur, season, week, pids)

    for key, e in entries.items():
        line = e["line"]
        line["yards"] = _sum_present(line.get("pass_yards"), line.get("rush_yards"), line.get("rec_yards"))
        line["touchdowns"] = _sum_present(line.get("pass_tds"), line.get("rush_tds"), line.get("rec_tds"),
                                          line.get("def_tds"))
        e["season_averages"] = averages.get(e["player_id"])

    out = [e for e in entries.values() if any(v is not None for v in e["line"].values())]

    aggs = {}
    for e in out:
        a = aggs.setdefault(e["team"], {})
        line = e["line"]
        for stat in ("pass_yards", "pass_tds", "interceptions", "rush_attempts", "rush_yards", "rush_tds",
                     "receptions", "rec_yards", "rec_tds", "def_tds", "def_ints", "kick_fgm"):
            _accumulate(a, stat, line.get(stat))
        _accumulate(a, "sacks", line.get("sacks"))
    for abbr, a in aggs.items():
        a["touchdowns"] = _sum_present(a.get("pass_tds"), a.get("rush_tds"), a.get("def_tds"))
        a["yards"] = _sum_present(a.get("pass_yards"), a.get("rush_yards"), a.get("rec_yards"))
        a["field_goals"] = a.get("kick_fgm")
        a["carries"] = a.get("rush_attempts")
        a["receptions"] = a.get("receptions")
        a["interceptions"] = a.get("interceptions")
    return out, aggs


def _empty_player(name, team, position, player_id):
    return {"player_id": player_id, "name": name, "position": position, "team": team,
            "line": {k: None for k in STANDARD_PLAYER_KEYS}, "season_averages": None}


def _averages(cur, season, week, pids):
    out = {}
    if not pids:
        return out
    cur.execute("""
        SELECT ps.player_id, COUNT(*),
               AVG(ps.pass_yards), AVG(ps.pass_tds), AVG(ps.interceptions), AVG(ps.rush_attempts),
               AVG(ps.rush_yards), AVG(ps.rush_tds), AVG(ps.receptions), AVG(ps.rec_yards), AVG(ps.rec_tds),
               AVG(ps.fumb)
        FROM player_stats ps
        JOIN games g ON g.id = ps.game_id
        WHERE g.season = %s AND g.week < %s AND g.status = 'COMPLETED'
          AND ps.player_id = ANY(%s)
        GROUP BY ps.player_id
    """, (season, week, pids))
    for r in cur.fetchall():
        pid, games = r[0], r[1]
        vals = r[2:]
        keys = ("pass_yards", "pass_tds", "interceptions", "rush_attempts", "rush_yards", "rush_tds",
                "receptions", "rec_yards", "rec_tds", "fumbles")
        out[pid] = {"games": games, **{k: _round(v) for k, v in zip(keys, vals)}}

    cur.execute("""
        SELECT gl.player_id, COUNT(*),
               AVG(gl.def_tackles), AVG(gl.def_sacks), AVG(gl.def_tfl), AVG(gl.def_ints),
               AVG(gl.def_forced_fumbles), AVG(gl.def_fumble_recoveries), AVG(gl.def_tds),
               AVG(gl.kick_fgm), AVG(gl.kick_fga), AVG(gl.kick_xpm), AVG(gl.kick_xpa)
        FROM game_stat_lines gl
        JOIN games g ON g.id = gl.game_id
        WHERE g.season = %s AND g.week < %s AND g.status = 'COMPLETED'
          AND gl.player_id = ANY(%s)
        GROUP BY gl.player_id
    """, (season, week, pids))
    keys = ("def_tackles", "sacks", "def_tfl", "def_ints", "def_forced_fumbles", "def_fumble_recoveries",
            "def_tds", "kick_fgm", "kick_fga", "kick_xpm", "kick_xpa")
    for r in cur.fetchall():
        pid, games = r[0], r[1]
        d = out.setdefault(pid, {"games": games})
        d.update({k: _round(v) for k, v in zip(keys, r[2:])})
        d["games"] = max(games, d.get("games") or 0)
    for d in out.values():
        d["yards"] = _sum_present(d.get("pass_yards"), d.get("rush_yards"), d.get("rec_yards"))
        d["touchdowns"] = _sum_present(d.get("pass_tds"), d.get("rush_tds"), d.get("rec_tds"), d.get("def_tds"))
        d["carries"] = d.get("rush_attempts")
        d["field_goals"] = d.get("kick_fgm")
    return out


def _league_block(season_games, teams, game_id, week, records_after):
    by_id = {t["id"]: t for t in teams}

    def pct(tid):
        w, l, t = records_after.get(tid, (0, 0, 0))
        played = w + l + t
        return (w + 0.5 * t) / played if played else 0.0

    other = []
    for g in season_games:
        if g["week"] != week or g["id"] == game_id:
            continue
        ht, at = by_id.get(g["home_team_id"]), by_id.get(g["away_team_id"])
        if not ht or not at or g["home_score"] is None or g["away_score"] is None:
            continue
        other.append(f"{at['abbr']} {g['away_score']}, {ht['abbr']} {g['home_score']}")

    ranked = sorted((t for t in teams if t["id"] in records_after),
                    key=lambda t: (pct(t["id"]), -t["id"]), reverse=True)
    top = []
    for t in ranked[:5]:
        top.append(f"{t['abbr']} {_record_text(records_after.get(t['id']))}")

    picture = None
    if week >= 10:
        picture = {}
        for conf in sorted({t["conference"] for t in teams if t.get("conference")}):
            rows = [t for t in ranked if t.get("conference") == conf]
            picture[conf] = [{"seed": i, "team": t["abbr"], "record": _record_text(records_after.get(t["id"]))}
                             for i, t in enumerate(rows[:PLAYOFF_SEEDS], 1)]

    return {"other_results": other, "top_standings": top, "playoff_picture": picture}


def _collect_names(team_facts, player_lines, game_teams):
    names = []
    seen = set()

    def add(name):
        if not name or name in seen:
            return
        seen.add(name)
        names.append(name)

    for tf in team_facts:
        coach = tf.get("coach") or {}
        add(coach.get("name"))
        for p in tf.get("players", []):
            add(p.get("name"))
        for inj in tf.get("injuries", []):
            add(inj.get("player_name"))
        for name in tf.get("transaction_players", []):
            add(name)
        for rec in tf.get("records", []):
            add(rec.get("holder"))
    for p in player_lines:
        add(p.get("name"))
    for fig in PUBLIC_FIGURES:
        add(fig)
    return names


def _numbers_index(game, team_facts, player_lines):
    numbers = []

    def add(stat, subject, value):
        if subject is None or value is None:
            return
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return
        numbers.append([stat, subject, value])

    final = game.get("final") or {}
    for side, score in (("home", final.get("home")), ("away", final.get("away"))):
        ref = game.get(side) or {}
        add("score", ref.get("abbr"), score)
        add(f"{side}_score", ref.get("abbr"), score)
    if final.get("home") is not None and final.get("away") is not None:
        margin = abs(final["home"] - final["away"])
        home_abbr = (game.get("home") or {}).get("abbr")
        away_abbr = (game.get("away") or {}).get("abbr")
        add("margin", home_abbr, margin)
        add("margin", away_abbr, margin)
        add("points_allowed", home_abbr, final["away"])
        add("points_allowed", away_abbr, final["home"])

    for tf in team_facts:
        abbr = tf["abbr"]
        line = tf.get("line") or {}
        for stat in ("yards", "pass_yards", "rush_yards", "turnovers", "takeaways", "sacks"):
            add(stat, abbr, line.get(stat))
        add("points", abbr, final.get("home") if tf.get("home") else final.get("away"))
        add("wins", abbr, _wins(tf.get("record_after")))
        add("losses", abbr, _losses(tf.get("record_after")))
        streak = tf.get("streak") or {}
        if streak.get("type") == "W":
            add("win_streak", abbr, streak.get("count"))
        if streak.get("type") == "L":
            add("loss_streak", abbr, streak.get("count"))
        add("division_place", abbr, tf.get("division_place"))
        add("conference_seed", abbr, tf.get("conference_seed"))
        for stat in ("interceptions", "touchdowns", "receptions", "carries", "field_goals"):
            add(stat, abbr, _team_agg(abbr, stat, player_lines))

    for p in player_lines:
        name = p.get("name")
        for stat, value in (p.get("line") or {}).items():
            add(stat, name, value)
        avg = p.get("season_averages") or {}
        for stat, value in avg.items():
            if stat != "games":
                add(f"season_{stat}_pg", name, value)
    return numbers


def _team_agg(abbr, stat, player_lines):
    """The team's aggregate for a checker stat, summed over its recorded player lines (None when none recorded)."""
    keys = {
        "interceptions": ("interceptions",), "touchdowns": ("pass_tds", "rush_tds", "def_tds"),
        "receptions": ("receptions",), "carries": ("rush_attempts",), "field_goals": ("kick_fgm",),
    }[stat]
    vals = []
    for p in player_lines:
        if p.get("team") != abbr:
            continue
        for k in keys:
            v = (p.get("line") or {}).get(k)
            if v is not None:
                vals.append(v)
    return sum(vals) if vals else None


def _wins(record):
    try:
        return int(str(record).split("-")[0])
    except (TypeError, ValueError):
        return None


def _losses(record):
    try:
        return int(str(record).split("-")[1])
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------ checker ---
def check_line(text: str, sheet: dict, speaker: str) -> list[dict]:
    """Every NUMBER, NAME and EVENT issue in `text` against `sheet` (plan §2.3). Opinions always pass."""
    if not text or not sheet:
        return []
    ctx = _CheckContext(sheet, speaker or "")
    issues = []
    issues += ctx.check_scores(text)
    issues += ctx.check_stat_phrases(text)
    issues += ctx.check_records(text)
    issues += ctx.check_standing(text)
    issues += ctx.check_names(text)
    issues += ctx.check_events(text)

    issues.sort(key=lambda i: (i["span"][0], i["span"][1], i["kind"]))
    out, seen = [], set()
    for issue in issues:
        key = (issue["kind"], tuple(issue["span"]), issue["claim"])
        if key not in seen:
            seen.add(key)
            out.append(issue)
    return out


def _norm(value):
    if not value:
        return ""
    value = re.sub(r"['’]s$", "", value.strip())
    value = re.sub(r"\b(?:Jr|Sr|II|III|IV)\.?$", "", value, flags=re.I).strip()
    value = value.replace(".", "")
    return re.sub(r"\s+", " ", value).lower()


def _last(value):
    norm = _norm(value)
    return norm.split()[-1] if norm else ""


def _words_between(text):
    return re.findall(r"[A-Za-z0-9'’]+", text)


def _issue(kind, start, end, claim, recorded):
    return {"kind": kind, "span": [start, end], "claim": claim, "recorded": recorded}


class _CheckContext:
    def __init__(self, sheet, speaker):
        self.sheet = sheet
        self.speaker = speaker
        self.teams = sheet.get("teams") or []
        self.game = sheet.get("game") or {}
        self.numbers = {}
        # The numbers the coach's own earlier pressers handed the model (COUNTERPART_MEMORY_PLAN §5 U3, corrected
        # by audit-cp M-1538 F2). `numbers` keeps its own (stat, subject) shape and the `last_presser` rows stay
        # for the records; but a bare value is not enough to answer a claim: the same figure can be a score, a
        # stat or a record. So each remembered number keeps its kind — a score pair as `memory_scores`, an
        # `N <stat>` phrase as `memory_stats` — read from the quotes `counterpart_memory.history_sheet_keys` puts
        # on the sheet, and a claim is only answered by its own kind, only when the line points back at the
        # earlier presser, and never when it is a record.
        self.memory_scores = set()
        self.memory_stats = set()
        # D32: the week each remembered quote was said, so an explicit "in week N" in a callback must name it.
        # Fuzzy phrases ("last week", "the opener") stay unverified.
        self.memory_score_weeks = {}
        self.memory_stat_weeks = {}
        for row in sheet.get("numbers") or []:
            try:
                stat, subject, value = row
            except (TypeError, ValueError):
                continue
            if value is not None:
                self.numbers[(stat, subject)] = value

        self.person_by_norm = {}
        self.person_by_last = {}
        for t in self.teams:
            coach = t.get("coach") or {}
            if coach.get("name"):
                self._register_person(coach["name"], {"kind": "coach", "team": t, "name": coach["name"]})
            for p in t.get("players") or []:
                self._register_person(p.get("name"), {"kind": "player", "team": t, "player": p,
                                                      "name": p.get("name")})
        # A first name is a usable stat subject only when it names exactly one person on the sheet, so two Joshes
        # fall back to their full names instead of being checked against whichever Josh was registered first.
        self.person_by_first = self._first_names()

        self.known_names = set()
        for name in sheet.get("names") or []:
            self.known_names.add(_norm(name))
        for fig in PUBLIC_FIGURES:
            self.known_names.add(_norm(fig))
        if speaker:
            self.known_names.add(_norm(speaker))

        self.team_terms = {}
        self.on_sheet_abbrs = set()
        for t in self.teams:
            if t.get("abbr"):
                self.on_sheet_abbrs.add(_NFL_ABBR_CANON.get(t["abbr"].upper(), t["abbr"].upper()))
            for value in (t.get("abbr"), t.get("name"), t.get("city"), _city_name(t)):
                if value:
                    self.team_terms[_norm(value)] = t

        league = sheet.get("league") or {}
        self.off_sheet_records = {}
        for entry in league.get("top_standings") or []:
            m = re.match(r"^\s*([A-Z]{2,4})\s+(\d{1,2}-\d{1,2}(?:-\d{1,2})?)\s*$", str(entry or ""))
            if m:
                abbr = _NFL_ABBR_CANON.get(m.group(1).upper(), m.group(1).upper())
                if abbr not in self.on_sheet_abbrs:
                    self.off_sheet_records[abbr] = m.group(2)
        for rows in (league.get("playoff_picture") or {}).values():
            for row in rows or []:
                abbr = _NFL_ABBR_CANON.get(str(row.get("team") or "").upper(), str(row.get("team") or "").upper())
                rec = row.get("record")
                if abbr and rec and abbr not in self.on_sheet_abbrs:
                    self.off_sheet_records.setdefault(abbr, str(rec))
        self.other_results = []
        for entry in league.get("other_results") or []:
            m = re.match(r"^\s*([A-Z]{2,4})\s+(\d{1,3})\s*,\s*([A-Z]{2,4})\s+(\d{1,3})\s*$", str(entry or ""))
            if m:
                t1 = _NFL_ABBR_CANON.get(m.group(1).upper(), m.group(1).upper())
                t2 = _NFL_ABBR_CANON.get(m.group(3).upper(), m.group(3).upper())
                s1, s2 = int(m.group(2)), int(m.group(4))
                self.other_results.append((t1, t2, {(s1, s2), (s2, s1)}))

        self.place_terms = {_norm(p) for p in PLACES} | {_norm(c) for c in COMPANIES}
        self.place_terms |= {_norm(t) for t in NFL_TEAMS} | {_norm(t) for t in FOOTBALL_PHRASES}
        self.place_terms |= set(self.team_terms)

        self.record_pairs = set()
        for t in self.teams:
            for record in (t.get("record_before"), t.get("record_after")):
                if record:
                    self.record_pairs.add(str(record))

        self.person_pattern, self.person_map = self._person_matcher()
        self.team_pattern, self.team_map = self._team_matcher()

        # The remembered numbers, keyed by (subject, prefixed stat, value) once the person matcher exists: a
        # remembered stat can only answer the same man (or team) with the same verb, so "ran for 138" cannot be
        # answered by "threw for 138" or by another player's 138 (audit-cp M-1550 F2).
        for quote in (sheet.get("memory") or {}).get("quotes") or []:
            text = quote.get("text", "") if isinstance(quote, dict) else str(quote or "")
            raw_week = quote.get("week") if isinstance(quote, dict) else None
            quote_week = raw_week if isinstance(raw_week, int) and not isinstance(raw_week, bool) else None
            if isinstance(quote, dict) and quote.get("off_record"):
                # D30 + JR 2026-11-17 (M-1828, audit-c1 MED-1): the coach may not repeat or refer to his own
                # off-the-record remark on the record, so an off-record quote supports no callback at all — no
                # score, no stat, whatever it said.
                continue
            for m in re.finditer(r"\b(\d{1,3})\s*(?:-|–|—|to)\s*(\d{1,3})\b", text):
                a, b = int(m.group(1)), int(m.group(2))
                if a > 100 or b > 100:
                    continue
                self.memory_scores.add((a, b))
                self.memory_scores.add((b, a))
                if quote_week is not None:
                    self.memory_score_weeks.setdefault((a, b), set()).add(quote_week)
                    self.memory_score_weeks.setdefault((b, a), set()).add(quote_week)
            for m in self.STAT_RE.finditer(text):
                stat = _stat_key(m.group(2))
                if stat:
                    value = float(m.group(1))
                    subject = self._resolve_memory_subject(text, m.start())
                    if subject is not None:
                        sent_start = self._sentence_start(text, m.start())
                        sent_end = self._sentence_end(text, m.end())
                        before_ctx, local_ctx = self._stat_claim_context(text, m, sent_start, sent_end)
                        key = (self._memory_subject_key(subject),
                               self._memory_stat_key(stat, before_ctx, local_ctx,
                                                     self._stat_speaks_average(text, sent_start, m.start(),
                                                                               sent_end, m.end())), value)
                        self.memory_stats.add(key)
                        if quote_week is not None:
                            self.memory_stat_weeks.setdefault(key, set()).add(quote_week)

    def _register_person(self, name, subject):
        if not name:
            return
        self.person_by_norm.setdefault(_norm(name), subject)
        last = _last(name)
        if len(last) >= 3:
            self.person_by_last.setdefault(last, subject)

    def _first_names(self):
        """{first name: subject} for first names exactly one person on the sheet has (plan §2.4, S4)."""
        by_first = {}
        for norm, subject in self.person_by_norm.items():
            parts = norm.split()
            if len(parts) < 2:
                continue
            by_first.setdefault(parts[0], []).append(subject)
        return {first: subjects[0] for first, subjects in by_first.items() if len(subjects) == 1}

    def _person_matcher(self):
        names = {}
        for norm, subject in self.person_by_norm.items():
            if len(norm.split()) >= 2:
                names[norm] = subject
        for last, subject in self.person_by_last.items():
            names.setdefault(last, subject)
        for first, subject in self.person_by_first.items():
            names.setdefault(first, subject)
        if not names:
            return None, {}
        pattern = re.compile(r"\b(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
                             + r")\b", re.I)
        return pattern, {_norm(k): v for k, v in names.items()}

    def _team_matcher(self):
        if not self.team_terms:
            return None, {}
        pattern = re.compile(r"\b(" + "|".join(re.escape(n) for n in sorted(self.team_terms, key=len, reverse=True))
                             + r")\b", re.I)
        return pattern, self.team_terms

    # -- subject resolution ----------------------------------------------------------------------------------
    _WILL_FOLLOW_RE = re.compile(
        r"^\s+(?:that|this|these|those|we|you|it|he|she|they|there|here|the|a|an|our|my|your|his|her|their|"
        r"be|have|not|never|also|still|ever|just|only|all|any|some|no|everyone|everybody|everything|"
        r"someone|somebody|something|anyone|anybody|anything|nothing|nobody)\b", re.I)
    _TEAM_GROUP_RE = re.compile(
        r"^\s+and\s+(?:the\s+|his\s+|our\s+|this\s+|that\s+)?(?:offense|defense|team|unit|group)\b", re.I)
    _PRONOUN_RE = re.compile(
        r"\b(we|us|our|ours|ourselves|he|him|his|himself|they|them|their|theirs|themselves)\b", re.I)

    # Lowercase abbreviations that keep a sentence running ("vs.", "no.", "approx.", "etc.", "e.g.", "i.e.").
    _LOW_ABBREV_RE = re.compile(r"^(?:vs|no|approx|etc|e\.g|i\.e)\.?$", re.I)

    @classmethod
    def _is_abbrev(cls, token):
        token = token.lstrip("(\"'“‘[")
        stripped = token.rstrip(".")
        return bool(re.fullmatch(r"(?:[A-Z]\.){1,3}", token) or cls._LOW_ABBREV_RE.match(stripped) or (
            len(stripped) <= 3 and stripped[:1].isupper() and any(c.islower() for c in stripped)))

    @classmethod
    def _sentence_start(cls, text, pos):
        start = 0
        for m in re.finditer(r"[.!?](?=\s|$)", text[:pos]):
            if m.group(0) in ("!", "?"):
                start = m.end()
                continue
            token = text[:m.end()].rsplit(None, 1)[-1]
            if not cls._is_abbrev(token):
                start = m.end()
        return start

    @classmethod
    def _sentence_end(cls, text, pos):
        for m in re.finditer(r"[.!?](?=\s|$)", text[pos:]):
            if m.group(0) in ("!", "?"):
                return pos + m.start()
            token = text[:pos + m.end()].rsplit(None, 1)[-1]
            if not cls._is_abbrev(token):
                return pos + m.start()
        return len(text)

    def _subject_before_with_end(self, text, pos, window=6, start=None):
        sent_start = self._sentence_start(text, pos) if start is None else start
        best = None
        if self.person_pattern:
            for m in self.person_pattern.finditer(text, sent_start, pos):
                # A name in a coach's or GM's line is capitalised. A lowercase match is the common word ("will",
                # "mark", "bill"), not the man, so it must not become the stat's subject.
                if not m.group(0)[:1].isupper():
                    continue
                if len(_words_between(text[m.end():pos])) > window:
                    continue
                norm = _norm(m.group(0))
                if norm == "will" and self._WILL_FOLLOW_RE.match(text[m.end():]):
                    continue
                # A full name outranks a first or last name ending at the same place ("Tua Tagovailoa" over "Tua"),
                # and a one-word match the sentence contradicts (Derrick Henry keyed to Derrick Brown) is no match
                # at all (M-1747 INF-4).
                subj = self.person_map.get(norm)
                if not self._short_name_ok(text, m.start(), m.end(), subj or {}, norm):
                    continue
                rank = (m.end(), len(norm.split()) >= 2)
                if best is None or rank > best[0]:
                    best = (rank, subj)
        team_hit = None
        if self.team_pattern:
            for m in self.team_pattern.finditer(text, sent_start, pos):
                if len(_words_between(text[m.end():pos])) > window:
                    continue
                if team_hit is None or m.end() > team_hit[0]:
                    team_hit = (m.end(), self.team_map.get(_norm(m.group(0))))
        if team_hit and (best is None or team_hit[0] >= best[0][0]):
            return ({"kind": "team", "team": team_hit[1]} if team_hit[1] else None), team_hit[0]
        if best:
            subject = best[1]
            if subject and subject.get("team") and self._TEAM_GROUP_RE.match(text[best[0][0]:pos]):
                return {"kind": "team", "team": subject["team"]}, best[0][0]
            return subject, best[0][0]
        return None, None

    def _subject_before(self, text, pos, window=6):
        return self._subject_before_with_end(text, pos, window=window)[0]

    _NAME_TAIL_RE = re.compile(r"\s+([A-Z][\w'’.-]*)")
    _NAME_HEAD_RE = re.compile(r"([A-Z][\w'’.-]*)\s*$")

    def _name_stop_token(self, token):
        """True for a capitalised word that sits beside a name without being one of its halves.

        "And Love", "But Love", "Then Love", "Sunday Love", "Honestly Love", "QB Love" and "Coach Saleh" are all
        one man's name, not a conflicting first name: a conjunction, adverb, day, position or title next to a
        surname (or a first name) is the sentence's own word (audit-h Batch H B-1)."""
        norm = _norm(token)
        if not norm:
            return True
        return (norm in NAME_STOPWORDS or norm in self._LEADING_NAME_VERBS or norm in self.place_terms
                or norm in self._NFL_TEAM_PARTS)

    def _name_half_conflicts(self, token, halves):
        """True when the word beside a one-word match is a DIFFERENT name half ("Derrick Henry", not Brown)."""
        norm = _norm(token)
        if not norm or norm in halves:
            return False
        return not self._name_stop_token(token)

    def _short_name_ok(self, text, start, end, subject, matched):
        """False when the sentence's own words contradict a first- or surname-only match (M-1747 INF-4).

        Roster names collide: the real sheets carry Derrick Brown and Mike Jackson, so "Derrick Henry ran for
        138" used to key the wrong man — by his shared first name or his shared surname — and the coach's
        earlier words were remembered against a player the quote never named. A one-word match is refused when
        the sentence supplies the missing half of a full name and that half is a DIFFERENT name: "Derrick Henry"
        is not Derrick Brown, "Lamar Jackson" is not Mike Jackson. An explicit full-name match is untouched, and
        so is a bare surname with no first name beside it ("Henry ran for 138" stays ambiguous rather than
        borrowed).

        A neighbour that is not a name half at all never counts as one: "And Love threw for 219" is Love's own
        line, and "QB Love" / "Coach Saleh" name the same man as "Love" / "Saleh" (audit-h Batch H B-1)."""
        words = _norm(subject.get("name") or matched).split()
        if len(words) < 2:
            return True
        norm = _norm(matched)
        if " " in norm:
            return True
        if norm == words[0]:                                   # a first name: the next word is its surname
            tail = self._NAME_TAIL_RE.match(text, end)
            return not (tail and self._name_half_conflicts(tail.group(1), words[1:]))
        if norm == words[-1]:                                  # a surname: the word before it is its first name
            head = self._NAME_HEAD_RE.search(text, 0, start)
            return not (head and self._name_half_conflicts(head.group(1), words[:-1]))
        return True

    def _last_person_in(self, text, start, end, kinds=None):
        if not self.person_pattern or start >= end:
            return None
        best = None
        for m in self.person_pattern.finditer(text, start, end):
            if not m.group(0)[:1].isupper():
                continue
            norm = _norm(m.group(0))
            if norm == "will" and self._WILL_FOLLOW_RE.match(text[m.end():]):
                continue
            subj = self.person_map.get(norm)
            if not self._short_name_ok(text, m.start(), m.end(), subj or {}, norm):
                continue
            if kinds and subj and subj.get("kind") not in kinds:
                continue
            rank = (m.end(), len(norm.split()) >= 2)
            if best is None or rank > best[0]:
                best = (rank, subj)
        return best[1] if best else None

    def _last_team_in(self, text, start, end):
        if not self.team_pattern or start >= end:
            return None
        best = None
        for m in self.team_pattern.finditer(text, start, end):
            if not m.group(0)[:1].isupper():
                continue
            if best is None or m.end() > best[0]:
                best = (m.end(), self.team_map.get(_norm(m.group(0))))
        if best and best[1]:
            return {"kind": "team", "team": best[1]}
        return None

    def _resolve_subject(self, text, pos):
        """Resolve an explicit subject in the current sentence, else follow pronouns before `pos`."""
        subject = self._subject_before(text, pos)
        if subject is not None:
            return subject
        sent_start = self._sentence_start(text, pos)
        pronouns = list(self._PRONOUN_RE.finditer(text, sent_start, pos))
        if not pronouns:
            team = self._default_team()
            return {"kind": "team", "team": team} if team else None
        last_pron = pronouns[-1]
        pron = last_pron.group(1).lower()
        if pron in ("we", "us", "our", "ours", "ourselves"):
            team = self._default_team()
            return {"kind": "team", "team": team} if team else None
        pron_start = last_pron.start()
        prev_sent_start = None
        if sent_start > 0:
            prev_end = sent_start
            while prev_end > 0 and text[prev_end - 1] in ".!? \t\n\r":
                prev_end -= 1
            prev_sent_start = self._sentence_start(text, prev_end)
        if pron in ("he", "him", "his", "himself"):
            # R4: "he" only resolves to a player, never a coach/analyst, so "Matt LaFleur said. He ran …"
            # points at the player, not the coach's team total.
            person = self._last_person_in(text, sent_start, pron_start, kinds={"player"})
            if person is None and prev_sent_start is not None:
                person = self._last_person_in(text, prev_sent_start, sent_start, kinds={"player"})
            return person
        team_subj = self._last_team_in(text, sent_start, pron_start)
        if team_subj is None and prev_sent_start is not None:
            team_subj = self._last_team_in(text, prev_sent_start, sent_start)
        if team_subj is not None:
            return team_subj
        # R2: a first-person group antecedent ("my/our/the <group>") makes a coach's "they/them" mean his own
        # unit, not tonight's opponent — unless a third-person pronoun (them/they/their) intervenes. Bare
        # "the <group>" only counts when it is not preceded by they/them/their in the same sentence, not
        # preceded by an opposing preposition (at/against/into/over/past/through/on/behind), and not followed by
        # "of", "across", "on the other", or "over there".
        spk_team = self._speaker_team()
        if spk_team:
            if prev_sent_start is not None:
                seg = text[prev_sent_start:pron_start]
                seg_sent_split = sent_start - prev_sent_start
            else:
                seg = text[sent_start:pron_start]
                seg_sent_split = 0
            group_matches = []
            for gm in re.finditer(
                r"\b(my|our|the)\s+(?:offense|defense|line|team|guys|unit|group|d-line|o-line|secondary|front)\b",
                seg, re.I,
            ):
                if gm.group(1).lower() == "the":
                    gm_sent_start = seg_sent_split if gm.start() >= seg_sent_split else 0
                    before_gm = seg[gm_sent_start:gm.start()]
                    after_gm = seg[gm.end():]
                    if re.search(r"\b(?:they|them|their)\b", before_gm, re.I):
                        continue
                    if re.search(r"\b(?:at|against|into|over|past|through|on|behind|to|for|with|from|around)\s+$",
                                 before_gm, re.I):
                        continue
                    if re.match(r"^\s*(?:of\b|across\b|on\s+the\s+other\b|over\s+there\b)", after_gm, re.I):
                        continue
                    before_clause = re.split(r"[,;:]|\b(?:and|but|so)\b", before_gm, flags=re.I)[-1].strip()
                    if before_clause and re.search(r"\b(?:we|i|you|they|he|she)\s+\w+", before_clause, re.I):
                        # NEW-3b: the complement predicate verb is tested FIRST, so "I thought the defense,
                        # honestly, was great", "I thought the defense in the second half was great" and "I thought
                        # the defense up front was great" are the coach's own unit however the group is punctuated.
                        # Two skip branches follow: without a complement verb the group after a subject+verb is that
                        # verb's object ("We challenged the defense to step up", "We hit the defense hard",
                        # "We attacked the defense early"), and even with one a bare object-lookahead skips it.
                        if not re.search(
                            r"\b(?:thought|think|felt|feel|said|say|saw|see|heard|hear|knew|know|"
                            r"believed|believe|noticed|notice|realized|realize|hoped|hope|"
                            r"watched|watch|(?:loved|liked|hated|watched|saw)\s+how)(?:\s+that)?\s*$",
                            before_clause, re.I,
                        ):
                            continue
                        if re.match(
                            r"^\s*(?:$|[.,;:!?—–-]|"
                            r"(?:in|on|at|to|for|with|from|by|of|off|out|around|away|back|down|over|under|"
                            r"through|into|onto|across|against|about|before|after|during|until|up|"
                            r"the|a|an|this|that|these|those|my|our|their|his|her|its)\b)",
                            after_gm, re.I,
                        ) and not re.search(
                            r"\b(?:was|were|is|are|had|has|have|played|responded|flew|looked|stepped|held|"
                            r"stopped|tackled|covered|rushed|attacked|swarmed|battled|came|kept|stayed)\b",
                            re.split(r"[.;:!?]", after_gm, maxsplit=1)[0], re.I,
                        ):
                            continue
                group_matches.append(gm)
            if group_matches:
                between = seg[group_matches[-1].end():]
                if not re.search(r"\b(?:them|they|their)\b", between, re.I):
                    return {"kind": "team", "team": spk_team}
        if spk_team and len(self.teams) == 2:
            opp = [t for t in self.teams if t is not spk_team]
            if len(opp) == 1:
                return {"kind": "team", "team": opp[0]}
        return None

    def _resolve_stat_subject(self, text, pos):
        subject = self._resolve_subject(text, pos)
        if subject and subject.get("kind") == "coach":
            return {"kind": "team", "team": subject.get("team")}
        if subject is None:
            # R3: an unresolved he/him/his or they/them/their pronoun must still be checked — against the union
            # of every player's value for he, both teams for they — so impossible numbers flag.
            sent_start = self._sentence_start(text, pos)
            pronouns = list(self._PRONOUN_RE.finditer(text, sent_start, pos))
            if pronouns:
                pron = pronouns[-1].group(1).lower()
                if pron in ("he", "him", "his", "himself"):
                    return {"kind": "unresolved", "pronoun": "he"}
                if pron in ("they", "them", "their", "theirs", "themselves"):
                    return {"kind": "unresolved", "pronoun": "they"}
        return subject

    _CLAUSE_BOUNDARY_RE = re.compile(r"[;,]|\b(?:and|but|so)\b", re.I)
    _COORD_STAT_VERB_RE = re.compile(
        r"^\s*(?:ran|rushed|threw|passed|had|caught|scored|posted|tallied|finished|averaged|went|completed)\b", re.I)
    _CONCESSIVE_OUR_RE = re.compile(
        r"^(?:\s+[\w'’-]+){1,5}?\s+(?:(?:has|have|had)\s+)?(?:only\s+|just\s+)?"
        r"(?:gave\s+up|give\s+up|given\s+up|allowed|surrendered|(?:was|were|got)\s+(?:gashed|torched))\b", re.I)
    _CONCESSIVE_WE_RE = re.compile(
        r"^\s*(?:['’]ve\s+|have\s+|had\s+)?(?:only\s+|just\s+)?"
        r"(?:gave\s+up|give\s+up|given\s+up|allowed|surrendered|(?:was|were|got)\s+(?:gashed|torched))\b", re.I)
    # NEW-4b: a first-person clause that reports a loss reads as the opponent's game, so a coordinated name in the
    # next clause is not the coach's own man ("We lost and Patrick Mahomes threw for 300 yards").
    _COORD_LOSS_RE = re.compile(
        r"\b(?:lost|lose|losing|loss|lost again|fell|dropped|came\s+up\s+short|didn'?t\s+win|"
        r"couldn'?t\s+win|got\s+beat|were\s+beaten)\b", re.I)
    _QUOTE_MASK_RE = re.compile(
        r'"[^"]*(?:"|$)'
        r'|“[^”]*(?:”|$)'
        r"|(?<!\w)'(?!\d|(?:til|em|cause|bout|twas|round)\b|n(?:\b|['’]))(?:[^']|(?<=\w)'(?=\w))*(?:'(?!\w)|$)"
        r"|(?<!\w)‘(?!\d|(?:til|em|cause|bout|twas|round)\b|n(?:\b|['’]))(?:[^’]|(?<=\w)’(?=\w))*(?:’(?!\w)|$)",
        re.I,
    )
    _APPOSITIVE_RE = re.compile(
        r",\s*(?:our|his|their|my|the|a|an)\s+"
        r"(?!(?:[\w'’-]+\s+)*(?:gave|give|given|allowed|surrendered|ran|rushed|threw|passed|had|got|"
        r"was|were|did|played|scored|won|lost)\b)"
        r"(?:[a-z'’-]+\s+){0,2}[a-z'’-]+\s*,",
        re.I,
    )
    _SUBJ_PRONOUN_RE = re.compile(r"\b(we|they|he)\b", re.I)
    _UNROSTERED_SUBJ_RE = re.compile(
        r"\b([A-Z][A-Za-z'’.-]+\s+[A-Z][A-Za-z'’.-]+)\s+"
        r"(?:had|has|got|recorded|posted|tallied|finished\s+with|ran|rushed|threw|passed|caught|scored)\b"
    )
    _UNROSTERED_NON_NAMES = frozenset({
        "the", "a", "an", "this", "that", "these", "those", "our", "my", "your", "their", "his", "her", "its",
        "last", "next", "first", "second", "third", "fourth", "week", "game", "quarter", "half", "season",
        "opener", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
        "coach", "head", "coordinator", "assistant", "manager", "owner", "president",
        "stadium", "field", "bowl", "center", "arena", "park", "dome",
        "super", "pro", "all", "champions", "hall", "fame", "league", "conference", "division",
    })
    _PUBLIC_FIGURES_NORM = frozenset(_norm(p) for p in PUBLIC_FIGURES)

    def _has_first_person_anchor(self, sent_unquoted):
        if re.search(r"\b(?:against|on|over)\s+(?:us|our\b)", sent_unquoted, re.I):
            return False
        if re.search(r"\b(?:for|with)\s+us\b", sent_unquoted, re.I):
            return True
        for wm in re.finditer(r"\bwe\b", sent_unquoted, re.I):
            if not self._CONCESSIVE_WE_RE.match(sent_unquoted[wm.end():]):
                return True
        for om in re.finditer(r"\bour\b", sent_unquoted, re.I):
            if not self._CONCESSIVE_OUR_RE.match(sent_unquoted[om.end():]):
                return True
        return False

    # A stat under a modal is a prediction or a counterfactual, not something the coach reported happening:
    # "We knew Travis Kelce would have 4 sacks" never made it a fact (F3), so nothing is stored for it.
    _MODAL_PREDICTION_RE = re.compile(
        r"\b(?:would|could|should|might|may|will)\s+(?:not\s+)?"
        r"(?:have|had|be|get|score|sack|run|rush|throw|pass|catch|win|lose|finish)\b", re.I)
    # A quotation the coach attributes to himself is his own words: "'We ran for 138 yards,' I told them",
    # '"We ran for 138 yards," is what I said', 'I said it then: "we ran for 138 yards."' (Q1–Q3).
    _SELF_QUOTE_ATTR_RE = re.compile(
        r"\bI\s+(?:told|said|asked|wrote|answered|put\s+it)\b|\bis\s+what\s+I\s+said\b|"
        r"\bwhat\s+I\s+(?:said|told)\b", re.I)
    # The reporting verbs a quotation's attribution can use, and the words that are not a speaker.
    _QUOTE_REPORT_VERB_RE = re.compile(
        r"\b(?:said|says|say|told|tells|tell|asked|asks|ask|wrote|writes|write|mentioned|mentions|"
        r"answered|answers)\b", re.I)
    _REPORT_ADVERB_RE = re.compile(
        r"^(?:also|just|then|now|today|tonight|yesterday|earlier|later|again|still|only|even|recently|once)$",
        re.I)
    _REPORT_OBJECT_RE = re.compile(r"^(?:me|us|him|her|them|you)$", re.I)
    _SUBJECT_PRONOUNS = frozenset({
        "i", "we", "our", "my", "he", "she", "they", "their", "them", "it", "its", "you", "your", "his", "her",
        "him",
    })
    # A quote's attribution lives in the clause that touches it, across at most the comma between them.
    _ATTR_CLAUSE_BREAK_RE = re.compile(
        r"[,;:.!?]|\b(?:and|but|so|though|although|while|which|who|because)\b", re.I)
    _ATTR_LEAD_RE = re.compile(r"^[\s'\"”’‘,;:—–-]+")
    _ATTR_TRAIL_RE = re.compile(r"[\s'\"“”‘’,;:—–-]+$")

    def _quote_attribution(self, sent, quote_match):
        """The words that tag this quote: the clause right after it (past the comma) and the one right before.

        A sentence may say who said what in several clauses; only the attribution that touches the quotation
        owns it, so "He said ‹quote› and I said nothing" is his words, not the coach's (audit-h Batch C MED-1)."""
        after = self._ATTR_LEAD_RE.sub("", sent[quote_match.end():])
        after = self._ATTR_CLAUSE_BREAK_RE.split(after, 1)[0]
        before = self._ATTR_TRAIL_RE.sub("", sent[:quote_match.start()])
        before = self._ATTR_CLAUSE_BREAK_RE.split(before)[-1]
        return f"{before} {after}"

    def _reporting_subject(self, window, verb_start):
        """The subject of the reporting verb ending at `verb_start`, or None.

        The nearest word before the verb decides it, so "told me" (an object pronoun) still looks back to the
        verb's real subject and "is what I said" resolves to "I"; a proper name takes its own first name too
        ("Arthur Smith"). This is what lets a quotation's owner be read off the attribution that touches it
        instead of any "I" further away in the sentence (audit-h Batch C MED-1)."""
        words = [m.group(0) for m in re.finditer(r"[A-Za-z][\w'’.-]*", window[:verb_start])]
        tokens = []
        for token in reversed(words):
            if self._REPORT_ADVERB_RE.match(token):
                continue
            if not tokens and self._REPORT_OBJECT_RE.match(token):
                continue
            if tokens and token[:1].islower() and token.lower() not in self._SUBJECT_PRONOUNS:
                break
            tokens.append(token)
            if len(tokens) >= 3:
                break
        if not tokens:
            return None
        nearest = tokens[0]
        low = nearest.lower()
        if low in self._SUBJECT_PRONOUNS or not nearest[:1].isupper():
            return low
        name = [nearest]
        for token in tokens[1:]:
            if token[:1].isupper() and _norm(token) not in NAME_STOPWORDS:
                name.insert(0, token)
            else:
                break
        return " ".join(name)

    def _other_quote_speaker(self, window):
        """True when an attribution touching the quote names someone other than the coach.

        A proper name counts as much as a pronoun or a role ("Arthur Smith said", "their coach said"), so a
        nested or distant "I told them" cannot adopt someone else's quotation (audit-h Batch C MED-1)."""
        for vm in self._QUOTE_REPORT_VERB_RE.finditer(window):
            subject = self._reporting_subject(window, vm.start())
            if subject and subject not in ("i", "we", "our", "my", "us"):
                return True
        return False

    def _quote_is_self_attributed(self, sent, quote_match):
        """True when a quoted span quotes the coach's own words (first person, attributed to him in the sentence)."""
        if not re.search(r"\b(?:we|our|my|I)\b", quote_match.group(0), re.I):
            return False
        window = self._quote_attribution(sent, quote_match)
        if self._other_quote_speaker(window):
            return False
        return bool(self._SELF_QUOTE_ATTR_RE.search(window))

    def _resolve_memory_subject(self, text, pos):
        """Resolve a stat's subject for a memory quote (COUNTERPART_MEMORY_PLAN §5 U3, audit-c1 N8).

        A memory quote is the same coach's own earlier words, so it can only be checked against a subject the
        quote itself names: an explicit person or team in the same clause (with a window wide enough for a
        coordinated verb, so "Bryce Young threw for 300 and ran for 138" keys Bryce Young, and appositives
        like ", our quarterback," do not split the clause), an unrostered two-word capitalised subject right
        before a stat verb when the sentence carries a non-concessive first-person anchor and no
        "against/on/over us|our" (keyed to the speaker's default team per N6), or a first-person subject pronoun
        ("we"/clause-initial "our <noun>" with a non-concessive verb). It never uses the opponent or bare
        default-team fallbacks, because an earlier week's "they" is that week's opponent, not tonight's."""
        sent_start = self._sentence_start(text, pos)
        sent_end = self._sentence_end(text, pos)
        sent_full = text[sent_start:sent_end]
        rel_pos = pos - sent_start
        quoted_own = None
        for qm in self._QUOTE_MASK_RE.finditer(sent_full):
            if qm.start() <= rel_pos < qm.end():
                if not self._quote_is_self_attributed(sent_full, qm):
                    return None
                # The coach's own quoted words ("'We ran for 138 yards,' I told them") are his words: they are
                # normalised like unquoted text instead of being masked away (Q1–Q3) — but only THAT quotation:
                # another quote later in the sentence stays masked and cannot lend its subject or its numbers
                # (audit-h Batch C MED-1).
                quoted_own = qm
                break
        # Mask quoted spans (straight and curly, preserving contractions and elisions) and appositive
        # comma-pairs so neither steals clause boundaries or subjects.
        sent_slice = text[sent_start:pos]
        unquoted = self._QUOTE_MASK_RE.sub(lambda m: " " * len(m.group(0)), sent_slice)
        if quoted_own is not None:
            own_end = min(len(sent_slice), quoted_own.end())
            if own_end > quoted_own.start():
                unquoted = (unquoted[:quoted_own.start()] + sent_slice[quoted_own.start():own_end]
                            + unquoted[own_end:])
        masked_sent = self._APPOSITIVE_RE.sub(lambda m: " " * len(m.group(0)), unquoted)

        # Find the start of the current clause (ignoring `and <stat_verb>` for coordinated predicates).
        clause_rel_start = 0
        last_bound = None
        for bm in self._CLAUSE_BOUNDARY_RE.finditer(masked_sent):
            if bm.group(0).lower() == "and" and self._COORD_STAT_VERB_RE.match(masked_sent[bm.end():]):
                continue
            clause_rel_start = bm.end()
            last_bound = bm
        clause_start = sent_start + clause_rel_start
        clause_text = masked_sent[clause_rel_start:]

        if self._MODAL_PREDICTION_RE.search(clause_text):
            return None

        # Explicit subject in the clause wins if it ends at or after the last subject pronoun (we|they|he).
        subj_pronouns = list(self._SUBJ_PRONOUN_RE.finditer(clause_text))
        last_subj_pron_end = clause_rel_start + subj_pronouns[-1].end() if subj_pronouns else clause_rel_start
        subject, subj_end = self._subject_before_with_end(
            masked_sent, len(masked_sent), window=12, start=clause_rel_start
        )
        if subject is not None and subj_end >= last_subj_pron_end:
            return subject

        pronouns = list(self._PRONOUN_RE.finditer(clause_text))
        for pm in reversed(pronouns):
            pron = pm.group(1).lower()
            if pron in ("us", "ours", "ourselves"):
                continue
            if pron == "our":
                if re.search(r"\w", clause_text[:pm.start()]):
                    continue
                if self._CONCESSIVE_OUR_RE.match(clause_text[pm.end():]):
                    return None
                team = self._default_team()
                return {"kind": "team", "team": team} if team else None
            if pron == "we":
                if self._CONCESSIVE_WE_RE.match(clause_text[pm.end():]):
                    return None
                team = self._default_team()
                return {"kind": "team", "team": team} if team else None
            if pron in ("he", "him", "his", "himself"):
                pron_start = clause_start + pm.start()
                person = self._last_person_in(text, sent_start, pron_start, kinds={"player"})
                if person is None:
                    prev_end = sent_start
                    while prev_end > 0 and text[prev_end - 1] in ".!? \t\n\r":
                        prev_end -= 1
                    if prev_end > 0:
                        person = self._last_person_in(text, self._sentence_start(text, prev_end), sent_start,
                                                      kinds={"player"})
                return person
            # they/them/their/theirs/themselves — earlier week's opponent or ambiguous; do not store.
            return None

        # N6 / NEW-4 / NEW-4b: an unrostered two-word capitalised subject right before a stat verb resolves to the
        # speaker's default team only when the STAT'S OWN CLAUSE carries a non-concessive first-person anchor
        # (e.g. "for us", "Our line had ...", "we ran ...") and no opposing "against/on/over us|our". A first-person
        # word in another clause does not carry: "We lost and Patrick Mahomes threw for 300 yards" is not the
        # speaker's passing total. The one exception is the coordinated first-person clause the plan locks
        # (M-1589): a clause led by "we"/"our" and joined by a bare "and" carries across ("We won 24-17 and Otis
        # Jones had 4 sacks"), unless that clause reports a loss — "We lost and Mahomes threw for 300" reads as
        # the opponent, not the coach's own man.
        sent_masked_full = self._APPOSITIVE_RE.sub(
            lambda m: " " * len(m.group(0)),
            self._QUOTE_MASK_RE.sub(lambda m: " " * len(m.group(0)), sent_full),
        )
        clause_end = len(sent_masked_full)
        for bm in self._CLAUSE_BOUNDARY_RE.finditer(sent_masked_full, rel_pos):
            if bm.group(0).lower() == "and" and self._COORD_STAT_VERB_RE.match(sent_masked_full[bm.end():]):
                continue
            clause_end = bm.start()
            break
        clause_span = sent_masked_full[clause_rel_start:clause_end]
        anchor = self._has_first_person_anchor(clause_span)
        if not anchor and last_bound is not None and last_bound.group(0).lower() == "and":
            prev_end = 0
            for bm in self._CLAUSE_BOUNDARY_RE.finditer(sent_masked_full[:last_bound.start()]):
                if bm.group(0).lower() == "and" and self._COORD_STAT_VERB_RE.match(sent_masked_full[bm.end():]):
                    continue
                prev_end = bm.end()
            prev_clause = sent_masked_full[prev_end:last_bound.start()]
            if re.match(r"^\s*(?:we|our|my)\b", prev_clause, re.I) \
                    and not self._COORD_LOSS_RE.search(prev_clause):
                anchor = self._has_first_person_anchor(prev_clause)
        if not subj_pronouns and anchor:
            for um in self._UNROSTERED_SUBJ_RE.finditer(clause_text):
                cand = um.group(1)
                norm = _norm(cand)
                parts = norm.split()
                if len(parts) == 2 and norm not in self.place_terms and norm not in self._PUBLIC_FIGURES_NORM \
                        and not any(w in self._UNROSTERED_NON_NAMES for w in parts):
                    team = self._default_team()
                    return {"kind": "team", "team": team} if team else None
        return None

    def _speaker_team(self):
        norm = _norm(self.speaker)
        last = _last(self.speaker)
        for t in self.teams:
            coach = t.get("coach") or {}
            if coach.get("name") and (norm == _norm(coach["name"]) or (last and last == _last(coach["name"]))):
                return t
        return None

    def _default_team(self):
        team = self._speaker_team()
        if team:
            return team
        for t in self.teams:
            if t.get("home"):
                return t
        return self.teams[0] if self.teams else None

    def _resolve_team(self, text, pos):
        subject = self._resolve_subject(text, pos)
        if not subject:
            return None
        if subject.get("kind") == "team":
            return subject["team"]
        return subject.get("team")

    def _value(self, subject, aliases, want=None):
        """The recorded value for the first alias that has one — or, when `want` is given, an alias whose value is
        exactly it. A player's line carries 0 for every stat he did not record, so without `want` a bare
        "84 yards" resolved to `pass_yards: 0` and a true line failed (VOICE_REGISTER_AND_FACT_GATE_PLAN U5)."""
        if not subject:
            return None
        if subject.get("kind") == "team":
            key = subject["team"].get("abbr")
        else:
            key = subject.get("name")
        first = None
        for stat in aliases:
            value = self.numbers.get((stat, key))
            if value is None:
                continue
            if want is not None and float(value) == float(want):
                return value
            if first is None:
                first = value
        return first

    def _any_player_value(self, stat, claim, per_game=False):
        """True when any player on the sheet recorded `claim` for `stat` (R3's union check for "he").

        An average compares by the average rule, never by exact equality: "He is averaging 1 sack a game" has
        to answer a 1.5 season average just as the named-subject path does (audit-h Batch C C-2)."""
        for t in self.teams:
            for p in t.get("players") or []:
                v = self.numbers.get((stat, p.get("name")))
                if v is not None and _claim_matches(claim, v, per_game=per_game):
                    return True
        return False

    def _any_team_value(self, stat, claim, per_game=False):
        """True when either team recorded `claim` for `stat` (R3's union check for "they"), by the same rule."""
        for t in self.teams:
            v = self.numbers.get((stat, t.get("abbr")))
            if v is not None and _claim_matches(claim, v, per_game=per_game):
                return True
        return False

    # -- the coach's own earlier pressers (COUNTERPART_MEMORY_PLAN §5 U3, audit-cp M-1538 F2) -----------------
    # A line that points back at an earlier presser, and the words that date a claim to tonight. The memory block
    # quotes the coach's own words, so a callback may repeat its numbers; a present-day claim is checked against
    # tonight's sheet like any other, and a record is never answered from memory.
    # A bare "I said" / "I told" is not a past cue: it must point at an earlier presser by naming a date, an
    # "after", an "in week N" or a "that one/game" (audit-cp M-1550 F2). "in week N" is handled separately in
    # `_memory_callback` so the current week reads as present, not past.
    _PAST_CUE = re.compile(
        r"\b(?:last (?:week|time|month|season|year|game|night|presser|answer|one)|earlier|previously|back then|"
        r"that (?:one|game|day|night|week|season|presser)|the week before|my last (?:presser|answer|word)|"
        r"years? ago|at the time)\b"
        r"|\b(?:(?:as|like)\s+)?i(?:['’]d\s+(?:said|told)|\s+(?:said|told|mentioned|was asked|had said|had told))"
        r"(?:\s+(?:to\s+)?(?:you(?:\s+guys)?|him|her|them|everyone|everybody|reporters|folks|the\s+(?:room|media|press)))?"
        r"(?=\s+(?:last\b|in week\b|after\s+(?:(?:the\s+)?(?:opener|season|presser)|last\b|week\s*\d+)))", re.I)
    _WEEK_WORDS = {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
        "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
        "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    }
    _WEEK_PAST = re.compile(
        r"\b(?:in|after|since|from)\s+week\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen)\b", re.I)
    _PRESENT_DAY = re.compile(
        r"\b(?:tonight|today|this (?:week|game|afternoon|evening|season|one)|right now|so far)\b", re.I)

    def _memory_subject_key(self, subject):
        """The (subject, prefixed stat, value) key's subject: a player or coach by name, a team by abbr."""
        if not subject:
            return None
        if subject.get("kind") == "team":
            return subject["team"].get("abbr")
        return subject.get("name")

    @staticmethod
    def _stat_claim_context(text, m, sent_start, sent_end):
        before_ctx = text[max(sent_start, m.start() - 40):m.start()].lower()
        after_mod = re.match(r"^\s+(passing|rushing|receiving)\b", text[m.end():sent_end], re.I)
        local_ctx = m.group(0).lower() + (f" {after_mod.group(1).lower()}" if after_mod else "")
        return before_ctx, local_ctx

    @staticmethod
    def _prefixed_stat(stat, category):
        """The verb's specific stat ("pass_yards", "rush_yards", "rec_yards") for a yards/touchdowns claim, so a
        remembered "ran for 138" does not answer a "threw for 138" (audit-cp M-1550 F2)."""
        if stat == "yards":
            return {"pass": "pass_yards", "rush": "rush_yards", "rec": "rec_yards"}.get(category, "yards")
        if stat == "touchdowns":
            return {"pass": "pass_tds", "rush": "rush_tds", "rec": "rec_tds"}.get(category, "touchdowns")
        return stat

    @classmethod
    def _memory_stat_key(cls, stat, before_ctx, local_ctx, per_game=False):
        """The unified stat key of a remembered `N <stat>` phrase: the verb's own stat, and the `season_<stat>_pg`
        key when the quote itself speaks an average ("Tua averaged 2 sacks"), so the recall path and the sheet
        path agree about what kind of number it was (M-1747 INF-5)."""
        key = cls._prefixed_stat(stat, _stat_category(before_ctx, local_ctx))
        if per_game:
            key = f"season_{key}_pg"
        return key

    # A per-game average is spoken as "averaging N", "N per game" or "N a game". The bare "a game" only counts
    # when nothing in front of it makes it a game the stat happened IN: "350 yards in a game we lost" is a season
    # total, not an average (audit-h Batch C C-1).
    _AVERAGE_WORD_RE = re.compile(r"\baverag\w*\b|\bper\s+(?:game|contest)\b", re.I)
    _A_GAME_RE = re.compile(r"\b(?:a|an)\s+(?:game|contest)\b", re.I)
    _GAME_EVENT_BEFORE_RE = re.compile(
        r"(?:\b(?:in|into|at|on|of|for|from|during|after|before|through|won|lost|played|plays?|had|has|have|"
        r"was|were|is|are|this|that|these|those|one|the|every|each|any|another|same|a|an)\s+)$", re.I)

    @classmethod
    def _stat_speaks_average(cls, text, sent_start, claim_start, sent_end, claim_end, width=25):
        """True when the claim's own words speak a per-game average ("averaging", "a game", "per contest").

        The same window `check_stat_phrases` has always used for the sheet's per-game aliases, now shared with
        the recall path's key so a remembered average and a claimed average cannot disagree (M-1747 INF-5).

        "a game" counts only when it is not the game the stat happened in: "Tua threw for 350 yards in a game we
        lost" is a season total, and keying it as a per-game average broke the recall symmetry both ways
        (audit-h Batch C C-1)."""
        around = text[max(sent_start, claim_start - width):min(sent_end, claim_end + width)]
        if cls._AVERAGE_WORD_RE.search(around):
            return True
        for m in cls._A_GAME_RE.finditer(around):
            if not cls._GAME_EVENT_BEFORE_RE.search(around[:m.start()]):
                return True
        return False

    def _remembered_keys(self, subject_key, stat_key, n, per_game=False):
        """Every remembered key a claim answers: the exact one, and (for an average) each averaged key whose
        spoken number the claim repeats, so a coach who said "averaging 1.5" last week and "averaging 2.0" the
        week before is answered at either week and at both whole numbers (M-1747 INF-5, audit-h Batch C C-3)."""
        if subject_key is None:
            return []
        keys = []
        exact = (subject_key, stat_key, n)
        if exact in self.memory_stats:
            keys.append(exact)
        if per_game:
            for key in self.memory_stats:
                if key not in keys and key[0] == subject_key and key[1] == stat_key and \
                        _claim_matches(n, key[2], per_game=True):
                    keys.append(key)
        return keys

    def _remembered_weeks(self, keys):
        """Every week one of the remembered keys was said in (empty when the sheet dates none of them)."""
        weeks = set()
        for key in keys:
            weeks |= set(self.memory_stat_weeks.get(key) or ())
        return weeks

    def _memory_callback(self, text, start, end, quote_weeks=None):
        """True when the claim points back at an earlier presser and is not dated to tonight.

        The remembered numbers are the coach's own words from an earlier podium, so "last week I said 138 yards"
        may repeat them; "138 yards today" may not — it is a claim about tonight and is checked against tonight's
        sheet like any other (audit-cp M-1538 F2). The window is bound to the claim's own sentence, so a cue in a
        neighbouring sentence ("We won 24-17. Like I said last week, the defense travels.") is not a callback, and
        "in week <current>" or a future week reads as non-past, not a memory quote (audit-cp M-1550 F2).

        D32: an EXPLICIT numeric week ("in week N", "after week N") must name the week the remembered quote was
        actually said — a week-1 quote cannot be introduced as "in week 12" (`quote_weeks` is that key's weeks).
        A fuzzy phrase ("last week", "the opener", "after the bye") stays unverified colour.
        """
        sent_begin = self._sentence_start(text, start)
        sent_end = self._sentence_end(text, end)
        window = text[max(sent_begin, start - 70):min(sent_end, end + 40)]
        if self._PRESENT_DAY.search(window):
            return False
        raw_week = self.game.get("week")
        current_week = raw_week if isinstance(raw_week, int) and not isinstance(raw_week, bool) else None
        week_nums = [
            int(m.group(1)) if m.group(1).isdigit() else self._WEEK_WORDS[m.group(1).lower()]
            for m in self._WEEK_PAST.finditer(window)
        ]
        # An "in week N" for the current or a future week is never a memory callback: only a strictly earlier
        # week reads as past (audit-c1 N5).
        if current_week is not None and any(n >= current_week for n in week_nums):
            return False
        # D32: a named week the quote was not said in is a fact error, not a callback.
        if week_nums and quote_weeks and not any(n in quote_weeks for n in week_nums):
            return False
        if self._PAST_CUE.search(window):
            return True
        return any(current_week is None or n < current_week for n in week_nums)

    # -- scores ----------------------------------------------------------------------------------------------
    _PARENTHETICAL_WE_RE = re.compile(
        r",\s*(?:(?:as|like|so|though|which|who|when|if|since|while)\s+)?(?:we|i|you|they)\b[^,]{0,40},",
        re.I,
    )
    _SCORE_PAIR_RE = re.compile(r"\b(\d{1,3})\s*(?:-|–|—|to)\s*(\d{1,3})\b")
    _NON_SCORE_BEFORE_RE = re.compile(r"\b(record|start(?:ed)?|starting)\b", re.I)
    _NON_SCORE_AFTER_RE = re.compile(
        r"^\s+(?:record|start(?:ed)?|weeks?|week|days?|day|years?|year|round|pick|half|quarter|"
        r"minutes?|seconds?|games?|wins?|losses?|points?|defense|front|scheme|"
        r"in the (?:division|conference|playoffs)|at home|on the road|against)\b",
        re.I,
    )
    _VENUE_AFTER_RE = re.compile(r"^\s+(?:at\s+home|on\s+the\s+road)\b", re.I)

    def _off_sheet_teams_in_spans(self, text, start, end):
        """Return [(match_start, match_end, canonical_abbr), ...] for off-sheet NFL teams in text[start:end]."""
        person_spans = []
        if self.person_pattern:
            for pm in self.person_pattern.finditer(text, start, end):
                if pm.group(0)[:1].isupper():
                    person_spans.append((pm.start(), pm.end()))

        hits = []
        for m in _NFL_NAME_RE.finditer(text, start, end):
            tok = m.group(0)
            if not (tok[:1].isupper() or tok.startswith("49")):
                continue
            abbr = _NFL_NAME_TO_ABBR.get(tok.lower())
            if not abbr or abbr in self.on_sheet_abbrs:
                continue
            if abbr == "_AMBIGUOUS_NY" and ("NYG" in self.on_sheet_abbrs or "NYJ" in self.on_sheet_abbrs):
                continue
            if abbr == "_AMBIGUOUS_LA" and ("LAC" in self.on_sheet_abbrs or "LAR" in self.on_sheet_abbrs):
                continue
            # Don't mistake a player's surname (e.g. "Malik Washington") for an off-sheet city.
            if " " not in tok and any(ps <= m.start() and m.end() <= pe for ps, pe in person_spans):
                continue
            hits.append((m.start(), m.end(), abbr))
        for m in _NFL_ABBR_RE.finditer(text, start, end):
            tok = m.group(0)
            if not tok.isupper():
                continue
            abbr = _NFL_ABBR_CANON.get(tok, tok)
            if abbr not in self.on_sheet_abbrs:
                hits.append((m.start(), m.end(), abbr))
        hits.sort(key=lambda h: h[1])
        return hits

    def _off_sheet_teams_in(self, text, start, end):
        """Return [(match_end, canonical_abbr), ...] for off-sheet NFL teams in text[start:end]."""
        return [(e, abbr) for _, e, abbr in self._off_sheet_teams_in_spans(text, start, end)]

    def _score_pin_target(self, text, pos, sent_start, first_person, third_person):
        """Return ('off_sheet', abbr) or ('team', team_dict_or_None) for a score/record span at `pos`."""
        spk_team = self._speaker_team()
        sent_slice = text[sent_start:pos]
        masked = self._PARENTHETICAL_WE_RE.sub(lambda m: " " * len(m.group(0)), sent_slice)
        clause_rel = 0
        for bm in self._CLAUSE_BOUNDARY_RE.finditer(masked):
            clause_rel = bm.end()

        subj, subj_end = self._subject_before_with_end(masked, len(masked), window=12, start=clause_rel)

        # NEW-9: only an off-sheet NFL team in the CLAUSE SUBJECT position pins the claim to the league. A city
        # after a preposition ("in Detroit", "back in Houston", "since Denver"), an opponent in the verb's object
        # slot ("Philadelphia beat Tennessee") or a verb phrase ("the Bucs beat Cleveland") is the venue or the
        # opponent, not the team the numbers are about; leaving it unpinned falls through to the speaker's team
        # (D26) or to a resolved on-sheet team instead of skipping every check.
        off_subject = None
        for hit_start, hit_end, abbr in self._off_sheet_teams_in_spans(masked, clause_rel, len(masked)):
            before_hit = masked[clause_rel:hit_start]
            if not re.match(r"^\s*(?:(?:the|a|an|that|this|these|those)\s+)?$", before_hit, re.I):
                continue
            if re.search(r"\b(?:we(?:'re| are)|our record)\b", masked[hit_end:], re.I):
                continue               # "Green Bay ... and we're 2-0" — the first-person cue wins
            off_subject = (hit_end, abbr)
            break

        if off_subject is not None:
            return "off_sheet", off_subject[1]

        if subj is not None:
            if not re.search(r"\b(?:we|us|our)\b", masked[subj_end:], re.I):
                return "team", subj.get("team")
            return "team", spk_team

        if first_person:
            return "team", spk_team
        if third_person:
            # Check for an off-sheet team in the current/previous sentence when no on-sheet team is named.
            if not self._last_team_in(text, sent_start, pos):
                prev_end = sent_start
                while prev_end > 0 and text[prev_end - 1] in ".!? \t\n\r":
                    prev_end -= 1
                prev_start = self._sentence_start(text, prev_end) if prev_end > 0 else sent_start
                if not (prev_end > 0 and self._last_team_in(text, prev_start, sent_start)):
                    sent_off = self._off_sheet_teams_in(text, prev_start, pos)
                    if sent_off:
                        return "off_sheet", sent_off[-1][1]
            return "team", self._resolve_team(text, pos)
        return "team", spk_team

    def check_scores(self, text):
        out = []
        final_pairs, partial_by_period = self._recorded_scores()
        sent_cache = {}
        for m in self._SCORE_PAIR_RE.finditer(text):
            a, b = int(m.group(1)), int(m.group(2))
            if a > 100 or b > 100:
                continue
            before = text[max(0, m.start() - 40):m.start()]
            after = text[m.end():m.end() + 30]
            if self._NON_SCORE_BEFORE_RE.search(before) or self._NON_SCORE_AFTER_RE.match(after):
                # "8-1 at home" is a home record; "30-22 at home" is a score (T10), so the bare venue words
                # only disambiguate a record-sized pair.
                if not (self._VENUE_AFTER_RE.match(after) and (a > 20 or b > 20)):
                    continue                      # the record check owns this span
            if m.group(0).replace(" ", "").replace("to", "-") in ("3-4", "4-3") and \
                    re.search(r"^\s+(?:defense|front|scheme)\b", after, re.I):
                continue
            sent_start = self._sentence_start(text, m.start())
            sent_end = self._sentence_end(text, m.end())
            first_person = bool(re.search(r"\b(?:we(?:'re| are)|our record)\b", before, re.I))
            third_person = bool(re.search(r"\b(?:now|stand|standing|their record|they(?:'re| are))\b", before, re.I))
            record_like = first_person or third_person
            pin_kind, pin_val = self._score_pin_target(text, m.start(), sent_start, first_person, third_person)
            pinned_team = pin_val if pin_kind == "team" else None

            if pin_kind == "off_sheet" and a <= 20 and b <= 20:
                off_rec = self.off_sheet_records.get(pin_val)
                if off_rec is not None and f"{a}-{b}" == off_rec:
                    continue
                # NEW-9: an off-sheet team with no league row must not end the check (`continue` swallowed
                # "Detroit is now 5-0"); it falls through to `league.other_results` and then to the issue.

            if record_like and pin_kind == "team" and a <= 20 and b <= 20:
                recorded = {pinned_team.get("record_before"), pinned_team.get("record_after")} if pinned_team else set()
                recorded.discard(None)
                if f"{a}-{b}" in recorded:
                    continue
                # A record cue with an identified team must match that team's record or a recorded game/period
                # score ("we're down 17-3 at the half"), never record_pairs across other teams. Only an
                # unresolved team (pinned_team is None, e.g. speakerless/neutral) falls back to record_pairs.
            if not final_pairs:
                continue
            if not record_like and (a, b) in self.memory_scores and \
                    self._memory_callback(text, m.start(), m.end(),
                                          self.memory_score_weeks.get((a, b))):
                # An earlier presser's own score, quoted as a callback: both numbers came from the memory block in
                # one pair, the line points back at that presser, and it is not a record
                # (COUNTERPART_MEMORY_PLAN §5 U3; audit-cp M-1538 F2). An explicit "in week N" must name the
                # week the quote was said (D32).
                continue
            if (a, b) in final_pairs or (b, a) in final_pairs:
                # A "we won/lost N-M" carrying the game's own final score must have the speaker's side right:
                # the losing coach claiming "we won 30-22" is the same fact error a wrong score is (T10).
                if self._score_result_wrong_side(text, m.start(), sent_start, a, b):
                    out.append(_issue("NUMBER", m.start(), m.end(), m.group(0), self._score_text()))
                continue
            if self.other_results:
                off_in_sent = {abbr for _, abbr in self._off_sheet_teams_in(text, sent_start, sent_end)}
                pin_abbr = pin_val if pin_kind == "off_sheet" else None
                # NEW-9: when the claim is pinned to an off-sheet team, only a result involving THAT team answers
                # it ("the Bucs beat Cleveland 41-14" is TB's result, not any row that names either club).
                if (off_in_sent or pin_abbr) and any(
                    ((a, b) in pairs and (pin_abbr in (t1, t2) if pin_abbr else (t1 in off_in_sent or t2 in off_in_sent)))
                    for t1, t2, pairs in self.other_results
                ):
                    continue
            period = self._score_period(text, m.start(), m.end(), sent_start=sent_start, sent_end=sent_end,
                                        sent_cache=sent_cache)
            if period and ((a, b) in partial_by_period.get(period, ()) or
                           (b, a) in partial_by_period.get(period, ())):
                # A half/quarter/3-quarter pair is a real period score only when the bound clause or an
                # unobstructed cue in the sentence names that exact period ("we led 23-9 after three").
                continue
            # D26: a cue-less record ("get to 2-0") when _speaker_team() is known checks ONLY that team's own
            # records, never record_pairs across other teams. Unresolved speakers (pinned_team is None) still
            # fall back to record_pairs across the sheet; off-sheet NFL teams check league standings (never speaker).
            if a <= 20 and b <= 20 and pin_kind == "team":
                if pinned_team is not None:
                    pinned_rec = {pinned_team.get("record_before"), pinned_team.get("record_after")}
                    pinned_rec.discard(None)
                    if f"{a}-{b}" in pinned_rec:
                        continue
                elif f"{a}-{b}" in self.record_pairs:
                    continue
            out.append(_issue("NUMBER", m.start(), m.end(), m.group(0), self._score_text()))
        return out

    # T10: the number's own clause says the coach won or lost this pair, so the speaker's side of the game's own
    # final score decides whether the claim is true ("In Detroit we won 30-22" from the coach who lost 22-30).
    # The claim's own clause only: a previous clause's "lost" is not this pair's, a negated or counterfactual verb
    # ("we didn't lose, we won", "we could have lost this one, but we won") says nothing about the result, and the
    # ordinary ways of saying you won are as much a claim as "won" (audit-h Batch C MED-2).
    _SCORE_WON_RE = re.compile(
        r"\b(?:we|our)\b[^.;!?]{0,25}?\b(?:won|win|beats?|beat|victory|defeated?|topped|edged|prevailed|"
        r"came\s+out\s+on\s+top)\b", re.I)
    _SCORE_LOST_RE = re.compile(
        r"\b(?:we|our)\b[^.;!?]{0,25}?\b(?:lost|lose|losing|fell|dropped|were\s+beaten)\b", re.I)
    _SCORE_SIDE_CLAUSE_RE = re.compile(r"[,;:]|\b(?:and|but|so|though|although|while|however)\b", re.I)
    _SCORE_NEGATION_RE = re.compile(
        r"\b(?:not|never|didn'?t|did\s+not|doesn'?t|does\s+not|don'?t|do\s+not|couldn'?t|could\s+not|"
        r"wouldn'?t|would\s+not|shouldn'?t|should\s+not|could\s+have|could'?ve|would\s+have|would'?ve|"
        r"might\s+have|might'?ve|almost|nearly)\b", re.I)

    # A coach writes the apostrophe his keyboard gives him, so a contraction is read straight or curly: "We
    # didn’t win 30-22" is as negated as "We didn't win 30-22" (audit-h Batch C MED-2).
    _APOSTROPHE_RE = re.compile(r"[’‘`´]")

    def _score_side_claim(self, clause, pattern):
        """True when the claim's own clause says it and does not negate or hedge the verb."""
        clause = self._APOSTROPHE_RE.sub("'", clause)
        found = False
        for m in pattern.finditer(clause):
            if self._SCORE_NEGATION_RE.search(clause[:m.end()]):
                continue
            found = True
        return found

    # A subjectless predicate inherits the subject of the nearest clause that has one, so "We played hard and won
    # 30-22" is the coach's claim; a clause with its own subject ("they beat us 30-22", "Green Bay won") is never
    # carried into (audit-h Batch C MED-2).
    _SCORE_SUBJECT_RE = re.compile(
        r"^\s*(?P<subj>we|our|my|i|they|them|their|he|she|it|its|us|you)\b", re.I)
    _SCORE_NAME_SUBJECT_RE = re.compile(r"^\s*([A-Z][\w'’.-]*)")

    def _score_side_subject(self, clause, sentence_initial=False):
        """"first" for a first-person subject, "other" for anyone else, None for a subjectless predicate.

        A capitalised word opening the sentence may be the verb itself ("Ran out the clock, and won"), so only a
        mid-sentence capitalised word is read as a name."""
        clause = self._APOSTROPHE_RE.sub("'", clause or "")
        m = self._SCORE_SUBJECT_RE.match(clause)
        if m:
            return "first" if m.group("subj").lower() in ("we", "our", "my", "i") else "other"
        if not sentence_initial:
            m = self._SCORE_NAME_SUBJECT_RE.match(clause)
            if m and _norm(m.group(1)) not in NAME_STOPWORDS:
                return "other"
        return None

    def _score_side_clause(self, text, claim_start, sent_start):
        """The claim's own clause, with a subjectless predicate given the first-person subject it inherits."""
        parts = [part for part in self._SCORE_SIDE_CLAUSE_RE.split(text[sent_start:claim_start]) if part.strip()]
        clause = parts[-1] if parts else ""
        if self._score_side_subject(clause, sentence_initial=len(parts) <= 1) is None:
            for index in range(len(parts) - 2, -1, -1):
                subject = self._score_side_subject(parts[index], sentence_initial=index == 0)
                if subject == "first":
                    return f"we {clause}"
                if subject == "other":
                    break
        return clause

    def _score_result_wrong_side(self, text, claim_start, sent_start, a, b):
        """True when the clause says the speaker won/lost a pair that is the game's final score the other way."""
        clause = self._score_side_clause(text, claim_start, sent_start)
        won = self._score_side_claim(clause, self._SCORE_WON_RE)
        lost = self._score_side_claim(clause, self._SCORE_LOST_RE)
        if not (won or lost) or a == b:
            return False
        spk = self._speaker_team()
        home_abbr = (self.game.get("home") or {}).get("abbr")
        away_abbr = (self.game.get("away") or {}).get("abbr")
        final = self.game.get("final") or {}
        hs, as_ = final.get("home"), final.get("away")
        if spk is None or hs is None or as_ is None:
            return False
        if (a, b) == (as_, hs):
            away_score, home_score = a, b
        elif (a, b) == (hs, as_):
            away_score, home_score = b, a
        else:
            return False
        if spk.get("abbr") == home_abbr:
            mine, theirs = home_score, away_score
        elif spk.get("abbr") == away_abbr:
            mine, theirs = away_score, home_score
        else:
            return False
        return (won and mine < theirs) or (lost and mine > theirs)

    # NEW-2b: a bare count ("after one/two/three") is a period only when the clause ends there (end of sentence,
    # a punctuation mark, or a clause join such as "and"/"but"/"so") or the count is followed by quarter(s),
    # half/halves — a whitelist, so "after two field goals", "after two touchdowns", "after two scores", "after
    # one touchdown", "after two picks" and "after two series" stay non-periods instead of reading as halftime.
    _PERIOD_COUNT_LOOKAHEAD = (
        r"(?=\s*(?:$|[.,;:!?—–)]|\b(?:and|but|so)\b|\b(?:quarters?|half|halves)\b))"
    )
    # Q1 (the first quarter) also accepts a bare "one", but "one half" is halftime, never the first quarter.
    _Q1_COUNT_LOOKAHEAD = r"(?=\s*(?:$|[.,;:!?—–)]|\b(?:and|but|so)\b|\bquarters?\b))"
    _SCORE_PERIOD_RULES = (
        ("H1", re.compile(
            r"\b(?:(?:at|into|going\s+into)\s+(?:the\s+)?half|(?<!after\s)halftime|the\s+break|intermission|"
            r"the\s+locker\s+room|(?:first|1st)\s+half|"
            r"(?:after|through|at\s+the\s+end\s+of)\s+(?:(?:the\s+)?(?:second|2nd)(?:\s+quarter)?|two|"
            r"the\s+first\s+half)" + _PERIOD_COUNT_LOOKAHEAD + r")\b",
            re.I)),
        ("H2", re.compile(r"\b(?:(?:second|2nd)\s+half|after\s+halftime)\b", re.I)),
        ("3Q", re.compile(
            r"\b(?:(?:after|through|at\s+the\s+end\s+of)\s+(?:(?:the\s+)?(?:third|3rd)(?:\s+quarters?)?|three)"
            + _PERIOD_COUNT_LOOKAHEAD + r"|"
            r"(?:going|heading)\s+into\s+the\s+fourth(?:\s+quarter)?)\b", re.I)),
        ("Q1", re.compile(
            r"\b(?:(?:in|won|lost)\s+the\s+(?:first|1st)\s+quarter|"
            r"(?:after|through|at\s+the\s+end\s+of)\s+(?:(?:the\s+)?(?:first|1st)(?:\s+quarter)?|one)"
            + _Q1_COUNT_LOOKAHEAD + r")\b", re.I)),
        ("Q2", re.compile(r"\b(?:in|won|lost)\s+the\s+(?:second|2nd)\s+quarter\b", re.I)),
        ("Q3", re.compile(r"\b(?:in|won|lost)\s+the\s+(?:third|3rd)\s+quarter\b", re.I)),
        ("Q4", re.compile(r"\b(?:in|won|lost)\s+the\s+(?:fourth|4th)\s+quarter\b", re.I)),
    )
    _SCORE_CLAUSE_SPLIT_RE = re.compile(r"[,;]|\b(?:and|but)\b", re.I)

    def _sentence_score_info(self, text, sent_start, sent_end):
        sent = text[sent_start:sent_end]
        clauses = []
        pos = 0
        prev_sep = None
        for bm in self._SCORE_CLAUSE_SPLIT_RE.finditer(sent):
            clauses.append((pos, bm.start(), prev_sep))
            pos = bm.end()
            prev_sep = bm.group(0)
        clauses.append((pos, len(sent), prev_sep))

        def clause_of(s, e):
            return next((i for i, (cs, ce, _) in enumerate(clauses) if cs <= s and e <= ce), None)

        cues = []
        for order, (period, rx) in enumerate(self._SCORE_PERIOD_RULES):
            for cm in rx.finditer(sent):
                cues.append((cm.start(), cm.end(), clause_of(cm.start(), cm.end()), order, period))

        scores = []
        for sm in self._SCORE_PAIR_RE.finditer(sent):
            a, b = int(sm.group(1)), int(sm.group(2))
            if a > 100 or b > 100:
                continue
            s_before = sent[max(0, sm.start() - 40):sm.start()]
            s_after = sent[sm.end():sm.end() + 30]
            if self._NON_SCORE_BEFORE_RE.search(s_before) or self._NON_SCORE_AFTER_RE.match(s_after):
                continue
            scores.append((sm.start(), sm.end(), clause_of(sm.start(), sm.end())))

        return clauses, cues, scores

    def _score_period(self, text, start, end, sent_start=None, sent_end=None, sent_cache=None):
        """Return the period key (H1, H2, Q1–Q4, 3Q) bound to the score in its clause or unobstructed sentence."""
        if sent_start is None:
            sent_start = self._sentence_start(text, start)
        if sent_end is None:
            sent_end = self._sentence_end(text, end)
        key = (sent_start, sent_end)
        if sent_cache is not None and key in sent_cache:
            clauses, cues, scores = sent_cache[key]
        else:
            clauses, cues, scores = self._sentence_score_info(text, sent_start, sent_end)
            if sent_cache is not None:
                sent_cache[key] = (clauses, cues, scores)

        rel_start, rel_end = start - sent_start, end - sent_start
        idx = next((i for i, (cs, ce, _) in enumerate(clauses) if cs <= rel_start and rel_end <= ce), None)
        if idx is None:
            return None

        best = None
        for cm_start, cm_end, cm_idx, order, period in cues:
            if cm_idx != idx:
                continue
            if cm_end <= rel_start:
                dist, after_score = rel_start - cm_end, False
            elif cm_start >= rel_end:
                dist, after_score = cm_start - rel_end, True
            else:
                dist, after_score = 0, False
            rank = (dist, not after_score, order)
            if best is None or rank < best[0]:
                best = (rank, period)
        if best is not None:
            return best[1]

        # Sentence-wide fallback (NEW-1): take the nearest cue in the sentence whose clause holds no other
        # score pair and where no other score pair lies between the cue and this score.
        other_scores = [(ss, se, s_idx) for ss, se, s_idx in scores if (ss, se) != (rel_start, rel_end)]
        for cm_start, cm_end, cm_idx, order, period in cues:
            if any(s_idx == cm_idx for _, _, s_idx in other_scores):
                continue
            lo = min(cm_end, rel_start)
            hi = max(cm_start, rel_end)
            if any(lo <= ss and se <= hi for ss, se, _ in other_scores):
                continue
            if cm_end <= rel_start:
                dist, after_score = rel_start - cm_end, False
            else:
                dist, after_score = cm_start - rel_end, True
            rank = (dist, not after_score, order)
            if best is None or rank < best[0]:
                best = (rank, period)
        return best[1] if best is not None else None

    _PERIOD_RE = re.compile(
        r"\b(?:"
        r"(?P<after_halftime>after\s+halftime)|"
        r"(?P<half_ord>first|1st|second|2nd)\s+half|"
        r"(?P<half_bare>half(?:time)?)|"
        r"(?P<three_q>three\s+quarters)|"
        r"(?P<q_ord>first|1st|second|2nd|third|3rd|fourth|4th)\s+quarter|"
        r"q(?P<q_num>[1-4])"
        r")\b",
        re.I,
    )
    _FOLLOW_BOUNDARY_RE = re.compile(
        r"[,;:\n—]|\b(?:and|but|or|while|before|since|until|though|although|when|once)\b|\bafter\b(?!\s+halftime\b)",
        re.I,
    )
    _FOLLOW_PREFIX_RE = re.compile(
        r"^\s*(?:(?:right|early|late|alone|all|just|only|total)\s+)*"
        r"(?:in|during|for|of|through|by(?:\s+the\s+end\s+of)?|at(?:\s+the\s+end\s+of)?)\s+(?:the\s+)?",
        re.I,
    )
    _OPEN_CLAUSE_SPLIT_RE = re.compile(
        r"[;:—]|\b(?:and|but|or|while|though|although|when|once)\b",
        re.I,
    )
    _OPEN_PREFIX_RE = re.compile(
        r"^\s*(?:(?:in|during|for|through|by(?:\s+the\s+end\s+of)?|at(?:\s+the\s+end\s+of)?)\s+)?(?:the\s+)?",
        re.I,
    )

    _CUMULATIVE_PREFIX_RE = re.compile(r"\b(?:through|by|at)\b", re.I)

    def _bound_period(self, text, claim_start, claim_end, sent_start, sent_end):
        """Return `(period_match, cumulative)` for the `_PERIOD_RE` directly attached to a points claim.

        `cumulative` is True when the attached prefix means a running total (through, by (the end of), at) so the
        claim must be checked against the sum to that period, not the period alone (audit-hydrogen R5)."""
        after = text[claim_end:min(sent_end, claim_end + 40)]
        boundary = self._FOLLOW_BOUNDARY_RE.search(after)
        clause_after = after[:boundary.start()] if boundary else after
        if re.match(r"^\s*after\s+halftime\b", clause_after, re.I):
            m = self._PERIOD_RE.search(clause_after)
            if m:
                return m, False
        pm = self._FOLLOW_PREFIX_RE.match(clause_after)
        if pm:
            m = self._PERIOD_RE.match(clause_after, pm.end())
            if m:
                return m, bool(self._CUMULATIVE_PREFIX_RE.search(clause_after[:pm.end()]))

        before = text[sent_start:claim_start]
        splits = list(self._OPEN_CLAUSE_SPLIT_RE.finditer(before))
        clause_before = before[splits[-1].end():] if splits else before
        pm = self._OPEN_PREFIX_RE.match(clause_before)
        if pm:
            m = self._PERIOD_RE.match(clause_before, pm.end())
            if m and re.fullmatch(r"(?:\s*,)?[^,]*", clause_before[m.end():]):
                return m, bool(self._CUMULATIVE_PREFIX_RE.search(clause_before[:pm.end()]))
        return None, False

    def _period_points(self, subject, text, claim_start, claim_end, sent_start, sent_end):
        """Points for the half or quarter directly bound to a points claim, or None if unbound/unrecorded."""
        abbr = ((subject or {}).get("team") or {}).get("abbr")
        series = (self.game.get("quarter_scores") or {}).get(abbr) or []
        if len(series) < 4:
            return None
        m, cumulative = self._bound_period(text, claim_start, claim_end, sent_start, sent_end)
        if not m:
            return None
        if m.group("after_halftime"):
            return sum(series[2:4])
        half_ord = (m.group("half_ord") or "").lower()
        if half_ord in ("first", "1st") or m.group("half_bare"):
            return sum(series[0:2])
        if half_ord in ("second", "2nd"):
            return sum(series[0:4]) if cumulative else sum(series[2:4])
        if m.group("three_q"):
            return sum(series[0:3])
        q_ord = (m.group("q_ord") or "").lower()
        q_num = m.group("q_num")
        q_map = {"first": 0, "1st": 0, "1": 0, "second": 1, "2nd": 1, "2": 1,
                 "third": 2, "3rd": 2, "3": 2, "fourth": 3, "4th": 3, "4": 3}
        idx = q_map.get(q_ord or q_num)
        if idx is None:
            return None
        return sum(series[0:idx + 1]) if cumulative else series[idx]

    def _recorded_scores(self):
        """(final_pairs, partial_by_period). The final score is always allowed; a half, quarter or 3-quarter
        pair is allowed only when the same sentence names that exact period (audit-hydrogen R1)."""
        scores = set()
        home = (self.game.get("home") or {}).get("abbr")
        away = (self.game.get("away") or {}).get("abbr")
        final = self.game.get("final") or {}
        hs, as_ = final.get("home"), final.get("away")
        if hs is not None and as_ is not None:
            scores.add((hs, as_))
            scores.add((as_, hs))
        qs = self.game.get("quarter_scores") or {}
        series = [qs.get(home) or [], qs.get(away) or []]
        partial = {}
        if all(len(s) >= 4 for s in series):
            for key, start, stop in (
                ("H1", 0, 2), ("H2", 2, 4),
                ("Q1", 0, 1), ("Q2", 1, 2), ("Q3", 2, 3), ("Q4", 3, 4),
                ("3Q", 0, 3),
            ):
                sums = [sum(s[start:stop]) for s in series]
                partial[key] = {(sums[0], sums[1]), (sums[1], sums[0])}
        return scores, partial

    def _score_text(self):
        final = self.game.get("final") or {}
        home = (self.game.get("home") or {}).get("abbr")
        away = (self.game.get("away") or {}).get("abbr")
        if final.get("home") is None or final.get("away") is None:
            return None
        return f"{away} {final['away']}-{final['home']} {home}"

    # -- N <stat> --------------------------------------------------------------------------------------------
    STAT_RE = re.compile(
        r"(?<![\d.])(\d{1,3}(?:\.\d)?)\s+(?:(?:straight|consecutive)\s+)?"
        r"(?:(?:receiving|rushing|passing|total|offensive|scrimmage)\s+)?"
        r"(yards?|touchdowns?|tds?|interceptions?|ints?|picks?|sacks?|turnovers?|giveaways?|takeaways?|"
        r"catches?|receptions?|carries?|carry|field\s+goals?|fgs?|points?|wins?|losses?)\b", re.I)
    STREAK_RE = re.compile(
        r"\b(\d{1,2})\s+(?:straight|consecutive)\s+(wins|losses)\b|"
        r"\b(\d{1,2})\s+(wins|losses)\s+in\s+a\s+row\b|"
        r"\b(?:won|lost)\s+(\d{1,2})\s+straight\b|"
        r"\b(\d{1,2})[\s-]game\s+(winning|losing)\s+streak\b", re.I)

    def check_stat_phrases(self, text):
        out = []
        streak_spans = []
        for m in self.STREAK_RE.finditer(text):
            streak_spans.append((m.start(), m.end()))
            n = next(int(g) for g in m.groups() if g and g.isdigit())
            if "losing" in m.group(0).lower() or "loss" in m.group(0).lower() or "lost" in m.group(0).lower():
                team_aliases = ["loss_streak"]
            else:
                team_aliases = ["win_streak"]
            team = self._resolve_team(text, m.start())
            value = self._value({"kind": "team", "team": team}, team_aliases) if team else None
            if value is None:
                continue
            if n not in (int(value), round(float(value))):
                out.append(_issue("NUMBER", m.start(), m.end(), m.group(0), value))

        for m in self.STAT_RE.finditer(text):
            if any(s <= m.start() < e for s, e in streak_spans):
                continue
            n = float(m.group(1))
            stat = _stat_key(m.group(2))
            if not stat:
                continue
            subject = self._resolve_stat_subject(text, m.start())
            sent_start = self._sentence_start(text, m.start())
            sent_end = self._sentence_end(text, m.end())
            before_ctx, local_ctx = self._stat_claim_context(text, m, sent_start, sent_end)
            cat = _stat_category(before_ctx, local_ctx)
            prefixed = self._prefixed_stat(stat, cat)
            # The memory key is the claim's kind of number (a stat, or an average when the claim speaks one),
            # exactly as the quote's own phrase was keyed when it was remembered (M-1747 INF-5).
            per_game = self._stat_speaks_average(text, sent_start, m.start(), sent_end, m.end())
            memory_keys = self._remembered_keys(
                self._memory_subject_key(subject),
                self._memory_stat_key(stat, before_ctx, local_ctx, per_game),
                n, per_game)
            if memory_keys and self._memory_callback(
                    text, m.start(), m.end(), self._remembered_weeks(memory_keys) or None):
                # A number and stat the coach's own earlier answer quoted, in a line pointing back at it: a
                # callback, not an invention (COUNTERPART_MEMORY_PLAN §5 U3; audit-cp M-1538 F2). An explicit
                # "in week N" must name the week the quote was said (D32), so every key that answers the number
                # contributes its week: two quotes in different weeks may hold the same averaged integer
                # (audit-h Batch C C-3).
                continue
            if subject is not None and subject.get("kind") == "unresolved":
                # R3: an unresolved pronoun is checked against the union — every player for "he", both teams
                # for "they" — so an impossible number is flagged even without a named subject. An average is
                # checked against the season average with the same rule every average takes (audit-h C-2).
                stat_key = f"season_{prefixed}_pg" if per_game else prefixed
                if subject["pronoun"] == "he":
                    if not self._any_player_value(stat_key, n, per_game=per_game):
                        out.append(_issue("NUMBER", m.start(), m.end(), m.group(0), None))
                else:
                    if not self._any_team_value(stat_key, n, per_game=per_game):
                        out.append(_issue("NUMBER", m.start(), m.end(), m.group(0), None))
                continue
            if not subject:
                continue
            stat_context = f"{before_ctx} {local_ctx}" if stat in ("yards", "touchdowns") else before_ctx
            aliases, narrowed = _aliases(stat, stat_context, subject.get("kind"),
                                         per_game=per_game, with_narrowed=True, category=cat)
            want = n if (subject.get("kind") == "player" and not narrowed) else None
            value = self._value(subject, aliases, want=want)
            if stat == "points" and subject.get("kind") == "team" and aliases in (["points"], ["points_allowed", "points"]):
                period_subject = subject
                if self._coordinated_first_person_points(text, m.start(), sent_start, m.end(), sent_end):
                    # H3 / NEW-5 / NEW-6: the number's own predicate is the coach's ("… and scored 30 points"),
                    # so a `held <object>` in the earlier clause did not hold these points and its object is not
                    # this number's subject: the speaker scored them. A `held <target> to N` that owns its own
                    # number (same clause) is untouched by this branch.
                    subject = {"kind": "team", "team": self._default_team()} if self._default_team() else subject
                    period_subject = subject
                    aliases = ["points"]
                    value = self._value(subject, aliases)
                elif self._passive_points_tail(text, m.end(), sent_end):
                    # "had 30 points put up on us": the opponent scored those points, so the number is the
                    # speaker's points allowed, not his own score (audit-h Batch C MED-3).
                    aliases = ["points_allowed", "points"]
                    value = self._value(subject, aliases)
                # Active "held <target> to N" fixes both subject and metric: the held target owns those points
                # (either period or full-game), rather than the target's own points_allowed or R2's holder.
                held_subj = self._held_target(text, m.start(), sent_start)
                if held_subj is not None:
                    subject = held_subj
                    period_subject = held_subj
                    aliases = ["points"]
                    value = self._value(subject, aliases)
                elif aliases[0] == "points_allowed" and len(self.teams) == 2:
                    opp = [t for t in self.teams if t is not subject.get("team")]
                    period_subject = {"kind": "team", "team": opp[0]} if len(opp) == 1 else None
                if period_subject is not None:
                    period_pts = self._period_points(period_subject, text, m.start(), m.end(), sent_start, sent_end)
                    if period_pts is not None:
                        if float(period_pts) != n:
                            out.append(_issue("NUMBER", m.start(), m.end(), m.group(0), period_pts))
                        continue
            if value is None:
                if subject.get("kind") == "player":
                    out.append(_issue("NUMBER", m.start(), m.end(), m.group(0), None))
                continue
            if stat == "yards" and subject.get("kind") == "player" and not narrowed and \
                    re.search(r"\btotal\b", text[max(sent_start, m.start() - 25):min(sent_end, m.end() + 25)].lower()):
                total = sum(self.numbers.get((k, subject.get("name"))) or 0
                            for k in ("pass_yards", "rush_yards", "rec_yards"))
                if total and float(total) == n:
                    continue
            # A per-game average is spoken as a whole number ("averaging 2 sacks" for 1.5), so a whole-number
            # claim takes the average truncated or rounded up, and an exact decimal claim compares to 1 decimal:
            # one rule for every average stat, the same one the recall path uses (M-1747 INF-5).
            if not _claim_matches(n, value, per_game):
                out.append(_issue("NUMBER", m.start(), m.end(), m.group(0), value))
        return out

    # A coordinated first-person predicate that scores points: the `and <verb>` clause the number sits in hangs
    # from a first-person clause ("We held them out of the end zone and scored 30 points"). A comma or a full
    # clause break before it means the number has its own subject and this does not apply.
    _POINTS_SCORE_VERB_RE = re.compile(
        r"^\s*(?:scored|posted|put\s+up|tallied|finished\s+with|had|won|beat)\b", re.I)
    _CLAUSE_SPLIT_RE = re.compile(r"[,;:]|\b(?:and|but|so)\b", re.I)
    # A passive tail says the OPPONENT scored the number: "had 30 points put up on us", "had 22 hung on us".
    _PASSIVE_POINTS_TAIL_RE = re.compile(
        r"^\s*(?:[\w'’-]+\s+){0,3}?(?:put\s+up\s+(?:on|against)\s+us|scored\s+(?:on|against)\s+us|"
        r"hung\s+(?:on|against|by)\s+us|dropped\s+(?:on|against|by)\s+us|allowed\b)", re.I)
    # The subject a clause opens with decides whose predicate the chained clause is.
    _POINTS_CLAUSE_SUBJECT_RE = re.compile(
        r"^\s*(?:(?:and|but|so|then)\s+)?(?P<subj>we|our|my|they|them|their|he|she|it|its)\b", re.I)
    _POINTS_NAMED_SUBJECT_RE = re.compile(r"^\s*(?:(?:and|but|so|then)\s+)?([A-Z][\w'’.-]*)")

    def _points_clause_subject(self, clause):
        """"first" for a first-person subject, "other" for anyone named, None for a subjectless clause.

        A team or a man named at the start of a clause is a new subject, so "…, then Green Bay got settled and
        scored 22 points" is Green Bay's number, not the coach's, even after a first-person `we held them`
        (audit-h Batch C MED-3)."""
        m = self._POINTS_CLAUSE_SUBJECT_RE.match(clause)
        if m:
            return "first" if m.group("subj").lower() in ("we", "our", "my") else "other"
        named = self._POINTS_NAMED_SUBJECT_RE.match(clause)
        if named and _norm(named.group(1)) not in NAME_STOPWORDS:
            return "other"
        return None

    def _coordinated_first_person_points(self, text, claim_start, sent_start, claim_end=None, sent_end=None):
        """True when the number's own clause is a first-person scoring predicate hanging from a `we/our` clause.

        H3: "We held them out of the end zone and scored 30 points" — the coach scored those points, so neither
        the earlier `held` (its clause names the opponent) nor that clause's object pronoun owns them. The chain
        runs back through every clause of the sentence until a clause's own subject settles it, so a middle clause
        with no subject ("…, stayed disciplined, and scored 30 points") is not a wall; a clause that names a new
        subject — a team after "then", say — ends the chain with the predicate his, not the coach's; and a passive
        tail after the number says the other side scored it, so `had` in "had 30 points put up on us" is nobody's
        claim (audit-h Batch C MED-3).
        """
        if claim_end is not None and sent_end is not None and \
                self._passive_points_tail(text, claim_end, sent_end):
            return False
        parts = [p for p in self._CLAUSE_SPLIT_RE.split(text[sent_start:claim_start]) if p.strip()]
        if len(parts) < 2:
            return False
        own = parts[-1]
        if not self._POINTS_SCORE_VERB_RE.match(own):
            return False
        for prev in reversed(parts[:-1]):
            subject = self._points_clause_subject(prev)
            if subject is None:
                continue
            return subject == "first"
        return False

    @classmethod
    def _passive_points_tail(cls, text, claim_end, sent_end):
        """True when the words after the number say the opponent scored it ("put up on us", "scored on us")."""
        return bool(cls._PASSIVE_POINTS_TAIL_RE.match(text[claim_end:sent_end]))

    def _held_target(self, text, claim_start, sent_start):
        """Resolve `<target>` to a team dict in active `held/holding <target> to N`; None otherwise."""
        win_start = max(sent_start, claim_start - 50)
        seg = text[win_start:claim_start]
        held_matches = list(re.finditer(r"\b(?:held|holding)\b", seg, re.I))
        if not held_matches:
            return None
        hm = held_matches[-1]
        if hm.group(0).lower() == "held" and re.search(
            r"\b(?:were|was|got|been|being)\s+$", seg[:hm.start()], re.I
        ):
            return None
        tm = re.match(
            r"\s+([^,.;!?]+?)\s+to(?:\s+(?:just|only|under|about))?\s*$",
            seg[hm.end():], re.I,
        )
        if not tm:
            return None
        target_phrase = tm.group(1).strip()
        if re.match(
            r"^(?:opponents?|opposing|teams?|offenses?|everyone|people|everybody|any|all|other)\b",
            target_phrase, re.I,
        ):
            return None
        abs_t_start = win_start + hm.end() + tm.start(1)
        abs_t_end = win_start + hm.end() + tm.end(1)
        team_subj = self._last_team_in(text, abs_t_start, abs_t_end)
        if team_subj is not None:
            return team_subj
        if re.match(r"^(?:us|me|ourselves|our\b)", target_phrase, re.I):
            spk = self._default_team()
            return {"kind": "team", "team": spk} if spk else None
        if re.match(r"^(?:them|him|her|themselves|their|that|those|it)\b", target_phrase, re.I):
            abs_hm_start = win_start + hm.start()
            before_clause = re.split(
                r"[,;:]|\b(?:and|but|so)\b", text[sent_start:abs_hm_start], flags=re.I
            )[-1]
            if re.search(r"\b(?:we|our|my)\b", before_clause, re.I):
                holder = self._default_team()
            else:
                holder_subj = self._last_team_in(text, sent_start, abs_hm_start)
                if holder_subj is None:
                    resolved = self._resolve_stat_subject(text, abs_hm_start)
                    holder_subj = resolved if resolved and resolved.get("kind") == "team" else None
                holder = holder_subj.get("team") if holder_subj else self._default_team()
            if holder is not None and len(self.teams) == 2:
                opp = [t for t in self.teams if t is not holder]
                if len(opp) == 1:
                    return {"kind": "team", "team": opp[0]}
        return None

    # -- records and standing -------------------------------------------------------------------------------
    def check_records(self, text):
        out = []
        for m in re.finditer(r"\b(\d{1,2})\s*-\s*(\d{1,2})\b", text):
            a, b = int(m.group(1)), int(m.group(2))
            if a > 20 or b > 20:
                continue
            before = text[max(0, m.start() - 40):m.start()]
            after = text[m.end():m.end() + 25]
            if not (re.search(r"\b(record|start(?:ed)?|starting|start)\b", before, re.I)
                    or re.search(r"^\s+(?:record|start)\b", after, re.I)):
                continue
            sent_start = self._sentence_start(text, m.start())
            first_person = bool(re.search(
                r"\b(?:our|my)\s+(?:record|start)\b|\bwe\s+(?:started|start)\b", before, re.I
            ))
            third_person = bool(re.search(r"\b(?:they(?:'re|\s+are|\s+were)?|their)\b", before, re.I))
            pin_kind, pin_val = self._score_pin_target(text, m.start(), sent_start, first_person, third_person)
            if pin_kind == "off_sheet":
                rec = self.off_sheet_records.get(pin_val)
                if rec and f"{a}-{b}" != rec:
                    out.append(_issue("NUMBER", m.start(), m.end(), m.group(0), rec))
                continue
            team = pin_val
            if not team:
                continue
            recorded = {team.get("record_before"), team.get("record_after")}
            recorded.discard(None)
            if f"{a}-{b}" not in recorded:
                out.append(_issue("NUMBER", m.start(), m.end(), m.group(0),
                                  team.get("record_after") or team.get("record_before")))
        return out

    def check_standing(self, text):
        out = []
        for m in re.finditer(r"\bfirst place\b", text, re.I):
            team = self._resolve_team(text, m.start())
            if not team or team.get("division_place") is None:
                continue
            if team["division_place"] != 1:
                out.append(_issue("EVENT", m.start(), m.end(), m.group(0),
                                  f"division place {team['division_place']}"))
        for m in re.finditer(r"\bin the playoffs\b", text, re.I):
            team = self._resolve_team(text, m.start())
            if not team or team.get("conference_seed") is None:
                continue
            if team["conference_seed"] > PLAYOFF_SEEDS:
                out.append(_issue("EVENT", m.start(), m.end(), m.group(0),
                                  f"conference seed {team['conference_seed']}"))
        return out

    # -- names -----------------------------------------------------------------------------------------------
    _LEADING_NAME_VERBS = frozenset({
        "acknowledge", "applaud", "ask", "back", "beat", "bench", "blame", "blitz", "block", "call",
        "check", "commend", "congratulate", "contain", "cover", "credit", "criticize", "cut",
        "defeat", "defend", "double", "doubt", "draft", "expect", "fault", "feed", "find", "follow",
        "forget", "get", "give", "guard", "halt", "hand", "handle", "help", "hit", "honor", "honour",
        "keep", "kick", "know", "leave", "let", "limit", "make", "match", "miss", "need", "offer",
        "pay", "play", "praise", "pressure", "protect", "punt", "put", "remember", "remind", "respect",
        "sack", "salute", "see", "send", "shadow", "show", "shut", "sign", "sit", "slow", "start",
        "stop", "support", "tackle", "take", "target", "tell", "thank", "trade", "trust", "use",
        "visit", "want", "warn", "watch", "welcome", "wish",
    })
    _NFL_TEAM_PARTS = frozenset(
        part for team in NFL_TEAMS for part in (_norm(team.rsplit(" ", 1)[0]), _norm(team.rsplit(" ", 1)[1]))
    )

    def check_names(self, text):
        out, accepted, candidates = [], [], []
        for candidate in _capitalised_candidates(text):
            words, start, end = candidate
            words = _strip_titles(words)
            if len(words) < 2:
                continue
            norm = _norm(" ".join(w for w, _, _ in words))
            if not norm:
                continue
            start = words[0][1]
            end = words[-1][2]
            if _inside_quotes(text, start):
                continue
            if norm in self.known_names or norm in self.person_by_norm or norm in self.place_terms:
                accepted.append((start, end))
                continue
            if any(_norm(w) in NAME_STOPWORDS for w, _, _ in words):
                continue
            # Only a known leading verb followed by a known person/place ("Credit Breece", "Give Miami") is a
            # verb-plus-name phrase rather than an invented full name ("Josh Allen", "Dallas Goedert").
            first = _norm(words[0][0])
            rest = _norm(" ".join(w for w, _, _ in words[1:]))
            if first in self._LEADING_NAME_VERBS and rest and (
                    rest in self.place_terms or rest in self._NFL_TEAM_PARTS or rest in self.known_names
                    or rest in self.person_by_norm or rest in self.person_by_first
                    or rest in self.person_by_last):
                continue
            candidates.append((start, end, text[start:end]))
        # A known 3-word name also yields its 2-word sub-windows ("Amon-Ra St.", "St. Brown"), and a verb before a
        # name yields "Give Maxx": flag only a window that does not overlap an accepted name's span (plan §2.4, S3).
        for start, end, claim in candidates:
            if any(start < a_end and a_start < end for a_start, a_end in accepted):
                continue
            out.append(_issue("NAME", start, end, claim, None))
        return out

    # -- events ----------------------------------------------------------------------------------------------
    EVENT_RE = re.compile(
        r"(?<![\w'’])([A-Z][\w'’.-]*(?:\s+[A-Z][\w'’.-]*){0,2})['’]s\s+"
        r"(touchdowns?|interceptions?|picks?|fumbles?|sacks?)\b")

    def _event_name(self, text, m):
        """The name inside an EVENT_RE match, with leading stopwords/titles/verbs peeled off.

        `EVENT_RE` takes up to three capitalised words before `'s`, so "But Jordan Love's interceptions" and
        "On Sunday Love's fumbles" carry the sentence's own opener; the name is what is left once those are
        peeled off (audit-h Batch H B-2). `_event_subject` then decides whether the remaining words name a roster
        man or someone whose name merely shares a half."""
        raw = m.group(1)
        base = m.start(1)
        tokens = [(t.group(0), base + t.start(), base + t.end())
                  for t in re.finditer(r"[A-Z][\w'’.-]*", raw)]
        while tokens and self._name_stop_token(tokens[0][0]):
            tokens.pop(0)
        if not tokens:
            return None
        return " ".join(t for t, _, _ in tokens)

    def _event_subject(self, name):
        """The player an event phrase names, or None.

        A roster name captured whole answers directly. Otherwise the captured words must be the tail of that
        roster name — a bare surname ("Love") or a multi-token suffix ("St. Brown" of Amon-Ra St. Brown) — and
        never a conflicting prefix: "Justin Love" beside Jordan Love and "Lamar Jackson" beside Darrell
        Jackson Jr. name other men, so their interceptions are not the roster man's (audit-h Batch H B-2)."""
        norm = _norm(name)
        subject = self.person_by_norm.get(norm)
        if subject is not None:
            return subject
        subject = self.person_by_last.get(_last(name))
        if subject is None:
            return None
        have = norm.split()
        want = _norm(subject.get("name") or "").split()
        if not have or len(have) > len(want) or want[-len(have):] != have:
            return None
        return subject

    def check_events(self, text):
        out = []
        for m in self.EVENT_RE.finditer(text):
            name = self._event_name(text, m)
            if name is None:
                continue
            event = m.group(2).lower()
            subject = self._event_subject(name)
            if not subject or subject.get("kind") != "player":
                continue
            line = subject["player"].get("line") or {}
            if event.startswith("touchdown"):
                keys = ("touchdowns", "pass_tds", "rush_tds", "rec_tds", "def_tds")
            elif event.startswith("interception") or event.startswith("pick"):
                keys = ("interceptions", "def_ints")
            elif event.startswith("fumble"):
                keys = ("fumbles", "def_forced_fumbles", "def_fumble_recoveries")
            else:
                keys = ("sacks",)
            values = [line.get(k) for k in keys if line.get(k) is not None]
            if not values:
                continue
            if max(values) <= 0:
                out.append(_issue("EVENT", m.start(), m.end(), m.group(0), max(values)))
        return out


def _capitalised_candidates(text):
    """Runs of 2-3 capitalised words (whitespace-separated), each as [(word, start, end), ...]."""
    tokens = [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[A-Za-z][A-Za-z'’.-]*", text)]
    runs, current = [], []
    for token in tokens:
        if current:
            gap = text[current[-1][2]:token[1]]
            if gap and not re.fullmatch(r"\s+", gap):
                runs.append(current)
                current = []
            # A full stop after a word longer than an abbreviation ends the sentence, not a name: "…Buffalo.
            # Credit to them…" is not a man called "Buffalo. Credit" (U5). "St." / "Jr." / "T.J." keep going.
            elif _ends_sentence(current[-1][0]) and not _is_abbreviation(current[-1][0]):
                runs.append(current)
                current = []
        if _is_capitalised(token[0]):
            current.append(token)
        else:
            if current:
                runs.append(current)
            current = []
    if current:
        runs.append(current)

    out = []
    for run in runs:
        for i in range(len(run)):
            for n in (2, 3):
                if i + n <= len(run):
                    words = run[i:i + n]
                    out.append((words, words[0][1], words[-1][2]))
    return out


def _is_abbreviation(word):
    """A short capitalised word with a full stop: a title or initials (St., Jr., T.J.), never a sentence end."""
    stripped = (word or "").rstrip(".")
    return (word or "").endswith(".") and len(stripped) <= 3


def _ends_sentence(word):
    return (word or "").endswith(".")


def _is_capitalised(word):
    if not word:
        return False
    if word[0].isupper() and any(c.islower() for c in word):
        return True
    # initials: A. / J.J.
    return bool(re.fullmatch(r"(?:[A-Z]\.){1,3}", word))


def _strip_titles(words):
    while words:
        first = _norm(words[0][0])
        if first in ("head", "coach", "coordinator", "assistant", "offensive", "defensive", "special",
                     "general", "manager", "owner", "president", "mr", "mrs", "ms", "dr"):
            words = words[1:]
            # "Head Coach" is two titles
            continue
        break
    return words


def _inside_quotes(text, pos):
    """True when `pos` sits inside a double-quote pair (straight or curly). Single apostrophes are possessives."""
    for open_q, close_q in (('"', '"'), ("“", "”")):
        prefix = text[:pos]
        if open_q == close_q:
            if prefix.count(open_q) % 2:
                return True
        elif prefix.count(open_q) > prefix.count(close_q):
            return True
    return False


def _stat_key(word):
    w = re.sub(r"\s+", " ", word.lower().strip())
    if w.startswith("yard"):
        return "yards"
    if w in ("touchdown", "touchdowns", "td", "tds"):
        return "touchdowns"
    if w in ("interception", "interceptions", "int", "ints", "pick", "picks"):
        return "interceptions"
    if w in ("sack", "sacks"):
        return "sacks"
    if w in ("turnover", "turnovers", "giveaway", "giveaways"):
        return "turnovers"
    if w in ("takeaway", "takeaways"):
        return "takeaways"
    if w in ("catch", "catches", "reception", "receptions"):
        return "receptions"
    if w in ("carry", "carries"):
        return "carries"
    if w in ("field goal", "field goals", "fg", "fgs"):
        return "field_goals"
    if w in ("point", "points"):
        return "points"
    if w in ("win", "wins"):
        return "wins"
    if w in ("loss", "losses"):
        return "losses"
    return None


_STAT_CATEGORY_RE = re.compile(
    r"\b(?:"
    r"(?P<pass>threw|throw|throwing|pass|passing)|"
    r"(?P<rush>ran|run|running|rush|rushing)|"
    r"(?P<rec>caught|catch|catches|reception|receptions|rec|receiving)"
    r")\b",
    re.I,
)


def _stat_category(before_ctx, local_ctx=""):
    """Return 'pass', 'rush', or 'rec', preferring inline/trailing modifiers then the nearest preceding verb."""
    if local_ctx:
        m = _STAT_CATEGORY_RE.search(local_ctx)
        if m:
            return m.lastgroup
    matches = list(_STAT_CATEGORY_RE.finditer(before_ctx))
    return matches[-1].lastgroup if matches else None


def _aliases(stat, context, kind, per_game=False, with_narrowed=False, category=None):
    narrowed = False
    if stat in ("yards", "touchdowns") and category is None:
        category = _stat_category(context)
    if stat == "yards":
        if category == "pass":
            aliases, narrowed = ["pass_yards", "yards"], True
        elif category == "rush":
            aliases, narrowed = ["rush_yards", "yards"], True
        elif category == "rec":
            aliases, narrowed = ["rec_yards", "yards"], True
        elif kind == "team":
            aliases = ["yards", "pass_yards", "rush_yards", "rec_yards"]
        else:
            aliases = ["pass_yards", "rush_yards", "rec_yards", "yards"]
    elif stat == "touchdowns":
        if category == "pass":
            aliases, narrowed = ["pass_tds", "touchdowns"], True
        elif category == "rush":
            aliases, narrowed = ["rush_tds", "touchdowns"], True
        elif category == "rec":
            aliases, narrowed = ["rec_tds", "touchdowns"], True
        else:
            aliases = ["touchdowns", "pass_tds", "rush_tds", "rec_tds", "def_tds"]
    elif stat == "interceptions":
        aliases = ["interceptions", "def_ints"]
    elif stat == "sacks":
        aliases = ["sacks"]
    elif stat == "turnovers":
        aliases = ["turnovers"]
    elif stat == "takeaways":
        aliases = ["takeaways"]
    elif stat == "receptions":
        aliases = ["receptions"]
    elif stat == "carries":
        aliases = ["carries", "rush_attempts"]
    elif stat == "field_goals":
        aliases = ["field_goals", "kick_fgm"]
    elif stat == "points":
        passive_held = bool(re.search(r"\b(?:were|was|got|been|being)\s+held\b", context))
        # "held on to win by 8" and "held serve" are not holding claims: the bare `held` in them must not map a
        # following `N points` to points_allowed (NEW-5/NEW-6 keep `held <target> to N` and the passive forms).
        holding = bool(re.search(r"\bheld\b(?!\s+(?:on|onto|serve|the\s+lead|the\s+ball)\b)", context))
        if (re.search(r"\b(?:holding|allow|allowed|gave\s+up|give\s+up|giving\s+up)\b", context)
                or (holding and not passive_held)):
            out = ["points_allowed", "points"]
            return (out, False) if with_narrowed else out
        if re.search(r"\b(?:won|lost|win|lose|winning|losing)\s+by\b|\bby\s*$", context):
            out = ["margin", "points"]
            return (out, False) if with_narrowed else out
        aliases = ["points"]
    elif stat == "wins":
        aliases = ["wins"]
    elif stat == "losses":
        aliases = ["losses"]
    else:
        return ([], False) if with_narrowed else []
    if per_game:
        aliases = [f"season_{a}_pg" for a in aliases]
    return (aliases, narrowed) if with_narrowed else aliases


def _city_name(team):
    if team.get("city") and team.get("name"):
        return f"{team['city']} {team['name']}"
    return None


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def _round(value):
    if value is None:
        return None
    return round(float(value), 1)


def _averaged_values(value):
    """The values a spoken average claim may carry for a recorded average (M-1747 INF-5).

    A coach speaks an average as a whole number — "averaging 2 sacks" for 1.5 — so a whole-number claim matches
    the average truncated (`floor`) or rounded UP (`ceil`), the same rule in both directions and for every
    average stat; `round()` is not used, because banker's rounding made 1.5 take 1 and 2 while 0.5 took 0 and
    flagged the 1. An exact decimal claim keeps comparing to one decimal place.
    """
    v = float(value)
    return {float(math.floor(v)), float(math.ceil(v)), round(v, 1)}


def _claim_matches(claim, value, per_game=False):
    """True when a spoken number is the recorded value: exact for a recorded stat, the average rule for a
    per-game average. One function so the recall path and the sheet path cannot disagree (M-1747 INF-5)."""
    n = float(claim)
    if not per_game:
        return round(float(value), 1) == n
    if n.is_integer():
        return n in _averaged_values(value)
    return round(float(value), 1) == n



def _sum_present(*values):
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _accumulate(target, key, value):
    if value is None:
        return
    target[key] = (target.get(key) or 0) + value
