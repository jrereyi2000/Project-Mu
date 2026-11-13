"""Head-coach profiles for the writer tools (newsroom/db_tools.py: get_coach_profile, get_team_context,
get_matchup_edges). PROJECT_SPEC §3.3a.

A coach's career totals are the latest `coach_seasons` snapshot before the article's season (totals at the end of
that season) plus every completed game his team played afterwards while he held the job (`coach_tenures`; one head
coach per team per season). This mirrors the `coach_records` view, but only counts games the article may see
(`visible(season, week)`), so a rerun of an old week never sees later results.
"""

import re

TIERS = ("Low", "Medium", "High")

TENDENCY_WORDS = {
    "pass_lean": {"High": "pass-heavy: throws more than the score calls for",
                  "Medium": "balanced run/pass mix",
                  "Low": "run-heavy: runs more than the score calls for"},
    "fourth_down_aggressiveness": {"High": "aggressive: goes for it on fourth down more than the score calls for",
                                   "Medium": "middle of the pack on fourth down",
                                   "Low": "conservative: goes for it on fourth down less than the score calls for"},
    "man_coverage": {"High": "man-heavy coverage",
                     "Medium": "mixes man and zone",
                     "Low": "zone-first coverage"},
}

TENDENCY_NOTE = ("Tendencies are Low / Medium / High against the league. Pass lean and fourth down are measured from "
                 "this league's results, allowing for the score; man coverage is the staff's real-world philosophy and isn't "
                 "measured here, so present it as reputation, not as what the defense has done. There is no blitz data. "
                 "Describe tendencies in words (\"a zone-first defense\"); never turn them into percentages or claim "
                 "how often anything happened in a specific game.")

MEASURED = ("pass_lean", "fourth_down_aggressiveness")
OBSERVED_COLS = {"pass_lean": "observed_pass_lean", "fourth_down_aggressiveness": "observed_fourth_down"}
REAL_WORLD_SOURCE = "real-world 2026 staff tendency; not yet measured in this league"
PHILOSOPHY_SOURCE = "real-world staff philosophy; not measured in this league"

# Stand-ins the offseason package creates when a coordinator leaves (newsroom/offseason_service.py): no real name.
PLACEHOLDER_COORDINATOR = re.compile(r" (Interim (OC|DC)|Offensive Lieutenant|Defensive Lieutenant)$")
UNNAMED_NOTE = "not named in league records; refer to him only by title and never supply a name"

REGULAR = "REGULAR_SEASON"
FULL_SEASON_GAMES = 17
# The first season of with-team records (JR 2026-10-27, docs/done/SEASON_CONTINUITY_PLAN.md D2/D12): every season from here
# has a coach_season_lines row once it's finished (2026-2034 from the history backfill, whose per-coach totals are the
# exact coach_seasons differences; 2035 on from the season archive). A tenure that began earlier counts from here.
RECORDS_FROM = 2026


def effective_tendencies(coach: dict) -> dict:
    """{key: (tier, source)} for the three tendencies, or None where there is no tier. Pass lean and fourth down use
    coach['observed'] ({key: (tier, source)} from fetch_observed) when present, else the coach's real-world tier."""
    observed = coach.get("observed") or {}
    out = {}
    for k in TENDENCY_WORDS:
        if k in MEASURED and observed.get(k):
            out[k] = observed[k]
        elif coach.get(k) in TIERS:
            out[k] = (coach[k], REAL_WORLD_SOURCE if k in MEASURED else PHILOSOPHY_SOURCE)
        else:
            out[k] = None
    return out


def describe_tendencies(coach: dict) -> dict:
    """{'pass_lean': 'High (pass-heavy: ...); measured in this league: ...', ...}; None where there is no tier."""
    return {k: (f"{v[0]} ({TENDENCY_WORDS[k][v[0]]}); {v[1]}" if v else None)
            for k, v in effective_tendencies(coach).items()}


def _result(game: dict, team_id: int):
    """'W' / 'L' / 'T' for team_id in a completed game."""
    mine, theirs = ((game["home_score"], game["away_score"]) if game["home_team_id"] == team_id
                    else (game["away_score"], game["home_score"]))
    return "W" if mine > theirs else "L" if mine < theirs else "T"


def team_for_season(tenures: list, season: int):
    """The coach's team in `season`, from his tenures [{team_id, start_season, end_season}], or None."""
    for t in tenures:
        if t["start_season"] <= season and (t["end_season"] is None or season <= t["end_season"]):
            return t["team_id"]
    return None


def accumulate(snapshot: dict | None, tenures: list, games: list, through_season: int) -> dict | None:
    """Career totals: `snapshot` (a coach_seasons row as a dict, or None) plus the coach's games in later seasons up
    to `through_season`. `games` are completed, already-visible games (any teams) with season, week, game_type,
    home/away team ids and scores. A season adds a winning season once its 17-game regular season is complete."""
    if snapshot is None:
        return None
    tot = {k: snapshot[k] or 0 for k in ("career_wins", "career_losses", "career_ties", "winning_seasons",
                                         "playoff_wins", "playoff_losses", "super_bowl_wins", "super_bowl_losses")}
    by_season = {}
    for g in games:
        s = g["season"]
        if s <= snapshot["season"] or s > through_season:
            continue
        team = team_for_season(tenures, s)
        if team is None or team not in (g["home_team_id"], g["away_team_id"]):
            continue
        r = _result(g, team)
        if (g.get("game_type") or REGULAR) == REGULAR:
            tot[{"W": "career_wins", "L": "career_losses", "T": "career_ties"}[r]] += 1
            rec = by_season.setdefault(s, [0, 0, 0])
            rec["WLT".index(r)] += 1
        else:
            if r == "W":
                tot["playoff_wins"] += 1
            elif r == "L":
                tot["playoff_losses"] += 1
            if g.get("game_type") == "SUPER_BOWL" and r != "T":
                tot["super_bowl_wins" if r == "W" else "super_bowl_losses"] += 1
    tot["winning_seasons"] += sum(1 for w, l, t in by_season.values() if w + l + t >= FULL_SEASON_GAMES and w > l)
    return tot


def season_record(games: list, team_id: int, season: int) -> dict:
    """The team's regular-season and playoff record in `season` from the given (visible) games."""
    reg, post = [0, 0, 0], [0, 0, 0]
    for g in games:
        if g["season"] != season or team_id not in (g["home_team_id"], g["away_team_id"]):
            continue
        rec = reg if (g.get("game_type") or REGULAR) == REGULAR else post
        rec["WLT".index(_result(g, team_id))] += 1
    return {"regular_season": "-".join(map(str, reg if reg[2] else reg[:2])),
            "playoffs": "-".join(map(str, post[:2])) if any(post) else None}


def tenure_record(games: list, team_id: int, start_season: int, season: int) -> tuple:
    """(regular-season record, playoff record) for team_id over seasons start_season..season from the given (visible)
    games, as 'W-L' / 'W-L-T' and 'W-L' strings. Both are None unless every finished season of the tenure before
    `season` has its full regular season on record (coach_seasons snapshots are career totals, not per team, so they
    can't fill a gap). A tenure with no playoff games reads '0-0'."""
    tenure_games = [g for g in games if start_season <= g["season"] <= season
                    and team_id in (g["home_team_id"], g["away_team_id"])]
    reg = {s: sum(1 for g in tenure_games if g["season"] == s and (g["game_type"] or REGULAR) == REGULAR)
           for s in range(start_season, season)}
    if not all(n >= FULL_SEASON_GAMES for n in reg.values()):
        return None, None
    tally, post = [0, 0, 0], [0, 0, 0]
    for g in tenure_games:
        rec = tally if (g["game_type"] or REGULAR) == REGULAR else post
        rec["WLT".index(_result(g, team_id))] += 1
    return "-".join(map(str, tally if tally[2] else tally[:2])), f"{post[0]}-{post[1]}"


def with_team_record(lines: dict, games: list, team_id: int, since: int, season: int) -> tuple:
    """(regular-season record, playoff record) with a team over seasons since..season, as 'W-L' / 'W-L-T' and 'W-L'.
    Each finished season (< season) comes from its coach_season_lines row (lines: {season: {wins, losses, ties,
    playoff_wins, playoff_losses}}), else from its games when the full regular season is there; the current season
    from `games` (already filtered to what the reader may see). (None, None) when a finished season has neither."""
    reg, post = [0, 0, 0], [0, 0]
    for s in range(since, season + 1):
        if s < season and s in lines:
            ln = lines[s]
            reg = [reg[0] + ln["wins"], reg[1] + ln["losses"], reg[2] + ln["ties"]]
            post = [post[0] + ln["playoff_wins"], post[1] + ln["playoff_losses"]]
            continue
        mine = [g for g in games if g["season"] == s and team_id in (g["home_team_id"], g["away_team_id"])]
        regular = [g for g in mine if (g.get("game_type") or REGULAR) == REGULAR]
        if s < season and len(regular) < FULL_SEASON_GAMES:
            return None, None
        for g in mine:
            r = _result(g, team_id)
            if (g.get("game_type") or REGULAR) == REGULAR:
                reg["WLT".index(r)] += 1
            elif r in ("W", "L"):
                post["WL".index(r)] += 1
    return "-".join(map(str, reg if reg[2] else reg[:2])), f"{post[0]}-{post[1]}"


def fetch_lines(cur, coach_id: int, team_id: int, since: int, season: int) -> dict:
    """{season: line} from coach_season_lines for the coach with the team, finished seasons since..season - 1
    ({} before the season archive migration)."""
    cur.execute("SELECT to_regclass('coach_season_lines') IS NOT NULL")
    if not cur.fetchone()[0]:
        return {}
    cur.execute("""SELECT season, wins, losses, ties, playoff_wins, playoff_losses FROM coach_season_lines
                   WHERE coach_id = %s AND team_id = %s AND season >= %s AND season < %s""",
                (coach_id, team_id, since, season))
    keys = ("wins", "losses", "ties", "playoff_wins", "playoff_losses")
    return {r[0]: dict(zip(keys, r[1:])) for r in cur.fetchall()}


def record_line(t: dict | None) -> dict | None:
    if t is None:
        return None
    w, l, ties = t["career_wins"], t["career_losses"], t["career_ties"]
    games = w + l + ties
    return {
        "regular_season": f"{w}-{l}" + (f"-{ties}" if ties else ""),
        "win_pct": round((w + 0.5 * ties) / games, 3) if games else None,
        "winning_seasons": t["winning_seasons"],
        "playoffs": f"{t['playoff_wins']}-{t['playoff_losses']}",
        "super_bowls": f"{t['super_bowl_wins']}-{t['super_bowl_losses']}",
    }


# --- database --------------------------------------------------------------------------------------------------

COACH_COLS = ("id", "coach_name", "slant", "offensive_scheme", "defensive_scheme", "pass_lean",
              "fourth_down_aggressiveness", "blitz_rate", "man_coverage")


def fetch_team_coach(cur, team_id: int, season: int) -> dict | None:
    """The team's head coach in `season` with his tenure start there."""
    cur.execute(f"""
        SELECT {', '.join('c.' + c for c in COACH_COLS)}, ct.start_season
        FROM coach_tenures ct JOIN coaches c ON c.id = ct.coach_id
        WHERE ct.team_id = %s AND ct.start_season <= %s AND COALESCE(ct.end_season, 9999) >= %s
        ORDER BY ct.start_season DESC, ct.coach_id DESC LIMIT 1
    """, (team_id, season, season))
    row = cur.fetchone()
    return dict(zip(COACH_COLS + ("start_season",), row)) if row else None


def fetch_observed(cur, team_id: int, season: int, coach_id: int) -> dict:
    """Measured pass lean and fourth down for the team (team_seasons, engines/tendency_engine.py): this season's tier,
    else last season's when the same coach ran the team, as {key: (tier, source)}."""
    cur.execute("""
        SELECT ts.season, ts.observed_pass_lean, ts.observed_fourth_down, ts.tendency_games
        FROM team_seasons ts
        WHERE ts.team_id = %s AND ts.season IN (%s, %s)
          AND EXISTS (SELECT 1 FROM coach_tenures ct WHERE ct.coach_id = %s AND ct.team_id = ts.team_id
                      AND ct.start_season <= ts.season AND COALESCE(ct.end_season, 9999) >= ts.season)
        ORDER BY ts.season DESC
    """, (team_id, season, season - 1, coach_id))
    out = {}
    for s, pass_lean, fourth, games in cur.fetchall():
        source = (f"measured in this league: {games} games this season" if s == season
                  else "measured in this league last season")
        for k, tier in (("pass_lean", pass_lean), ("fourth_down_aggressiveness", fourth)):
            if tier and k not in out:
                out[k] = (tier, source)
    return out


def fetch_team_staff(cur, team_id: int, season: int) -> dict | None:
    """Returns head coach, OC, and DC for team in season, with effective unit schemes (§6.1)."""
    # 1. Fetch Head Coach (coaches + coach_tenures)
    hc = fetch_team_coach(cur, team_id, season)
    if not hc:
        return None
    hc["observed"] = fetch_observed(cur, team_id, season, hc["id"])

    # 2. Fetch Coordinators (coordinators + coordinator_tenures)
    cur.execute("""
        SELECT ct.role, c.coordinator_name, c.scheme, c.playbook, c.pass_lean, c.blitz_rate, c.man_coverage
        FROM coordinator_tenures ct
        JOIN coordinators c ON c.id = ct.coordinator_id
        WHERE ct.team_id = %s AND ct.start_season <= %s AND COALESCE(ct.end_season, 9999) >= %s
        ORDER BY ct.start_season, ct.id
    """, (team_id, season, season))
    coords = {}
    for r in cur.fetchall():  # latest tenure per role wins
        role = r[0]
        coord_dict = dict(zip(("role", "name", "scheme", "playbook", "pass_lean", "blitz_rate", "man_coverage"), r))
        if PLACEHOLDER_COORDINATOR.search(coord_dict["name"] or ""):
            coord_dict["name"] = None
            coord_dict["name_note"] = UNNAMED_NOTE
        coord_dict["coordinator_name"] = coord_dict["name"]
        coords[role] = coord_dict

    # 3. Resolve Effective Unit Schemes based on HC slant (§5.2, §6.1)
    slant = hc.get("slant") or "OFFENSIVE"
    oc = coords.get("OC")
    dc = coords.get("DC")

    if slant == "OFFENSIVE":
        effective_off_scheme = hc["offensive_scheme"]
        effective_def_scheme = (dc.get("scheme") if dc else None) or hc["defensive_scheme"]
    elif slant == "DEFENSIVE":
        effective_off_scheme = (oc.get("scheme") if oc else None) or hc["offensive_scheme"]
        effective_def_scheme = hc["defensive_scheme"]
    else:  # CEO
        effective_off_scheme = (oc.get("scheme") if oc else None) or hc["offensive_scheme"]
        effective_def_scheme = (dc.get("scheme") if dc else None) or hc["defensive_scheme"]

    staff = {
        "head_coach": hc,
        "offensive_coordinator": oc,
        "defensive_coordinator": dc,
        "effective_offense": effective_off_scheme,
        "effective_defense": effective_def_scheme,
        "staff_philosophy_summary": f"HC {hc['coach_name']} ({slant} slant) calling {effective_off_scheme} / DC coordinating {effective_def_scheme}",
    }

    # Populate top-level coach keys for backwards compatibility with legacy callers
    for k, v in hc.items():
        if k not in staff:
            staff[k] = v

    return staff


def league_staff_directory(cur, season: int) -> list[str]:
    """One line per team naming its head coach and coordinators in `season`, for the writer prompts. A head coach or
    coordinator fired after `season` (engines/coaching_carousel.py: Black Monday or a playoff exit) is marked fired;
    the hiring cycle's moves start next season, so they never show here."""
    fired, fired_coord = {}, set()
    cur.execute("SELECT to_regclass('coach_hot_seat') IS NOT NULL, to_regclass('coordinator_hot_seat') IS NOT NULL")
    has_hc, has_coord = cur.fetchone()
    if has_hc:
        cur.execute("SELECT team_id, coach_id, phase FROM coach_hot_seat WHERE season = %s AND fired", (season,))
        fired = {(t, c): p for t, c, p in cur.fetchall()}
    if has_coord:
        cur.execute("""SELECT h.team_id, h.role, c.coordinator_name FROM coordinator_hot_seat h
                       JOIN coordinators c ON c.id = h.coordinator_id WHERE h.season = %s AND h.fired""", (season,))
        fired_coord = set(cur.fetchall())
    cur.execute("SELECT id, city, name, abbreviation FROM teams ORDER BY city, name")
    lines = []
    for team_id, city, name, abbr in cur.fetchall():
        staff = fetch_team_staff(cur, team_id, season)
        if not staff:
            continue
        hc = staff["head_coach"]
        phase = fired.get((team_id, hc.get("id")))
        parts = [f"HC {hc['coach_name']}"
                 + (f" (fired on Black Monday after the {season} season)" if phase == "BLACK_MONDAY" else
                    f" (fired after the {season} playoffs)" if phase else "")]
        for role, key in (("OC", "offensive_coordinator"), ("DC", "defensive_coordinator")):
            coord = staff.get(key)
            if coord:
                parts.append(f"{role} {coord['name'] or 'unnamed'}"
                             + (f" (fired after the {season} season)" if (team_id, role, coord["name"]) in fired_coord
                                else ""))
        lines.append(f"{city} {name} ({abbr}): " + "; ".join(parts))
    return lines


def fetch_previous_coach(cur, team_id: int, start_season: int):
    cur.execute("""
        SELECT c.coach_name, ct.start_season, ct.end_season
        FROM coach_tenures ct JOIN coaches c ON c.id = ct.coach_id
        WHERE ct.team_id = %s AND ct.end_season = %s
    """, (team_id, start_season - 1))
    row = cur.fetchone()
    return {"coach": row[0], "seasons": f"{row[1]}-{row[2]}"} if row else None


def fetch_tenures(cur, coach_id: int) -> list:
    cur.execute("SELECT team_id, start_season, end_season FROM coach_tenures WHERE coach_id = %s", (coach_id,))
    return [dict(zip(("team_id", "start_season", "end_season"), r)) for r in cur.fetchall()]


def fetch_snapshot(cur, coach_id: int, before_season: int) -> dict | None:
    """The coach's latest coach_seasons row from before `before_season`."""
    cols = ("season", "team_id", "career_wins", "career_losses", "career_ties", "winning_seasons",
            "playoff_wins", "playoff_losses", "super_bowl_wins", "super_bowl_losses")
    cur.execute(f"""
        SELECT {', '.join(cols)} FROM coach_seasons
        WHERE coach_id = %s AND season < %s ORDER BY season DESC LIMIT 1
    """, (coach_id, before_season))
    row = cur.fetchone()
    return dict(zip(cols, row)) if row else None


def fetch_games(cur, team_ids, first_season: int, last_season: int, visible) -> list:
    """Completed games involving any of team_ids in [first_season, last_season] that visible(season, week) allows."""
    cur.execute("""
        SELECT season, week, game_type, home_team_id, away_team_id, home_score, away_score
        FROM games
        WHERE status = 'COMPLETED' AND home_score IS NOT NULL AND away_score IS NOT NULL
          AND season BETWEEN %s AND %s AND (home_team_id = ANY(%s) OR away_team_id = ANY(%s))
    """, (first_season, last_season, list(team_ids), list(team_ids)))
    cols = ("season", "week", "game_type", "home_team_id", "away_team_id", "home_score", "away_score")
    return [g for g in (dict(zip(cols, r)) for r in cur.fetchall()) if visible(g["season"], g["week"])]


def coaching_tree_block(cur, name: str, season: int, season_over: bool) -> dict | None:
    """{label, line, mentors, proteges} for a coach (COACHING_TREES_PLAN §2.7), read through the season before
    `season` while it is being played and through `season` once it is over; None when there's nothing to say."""
    from engines import coaching_tree_facts
    ctx = coaching_tree_facts.tree_context(cur, name, through=season if season_over else season - 1)
    if ctx is None:
        return None
    return {"label": ctx["label"], "line": ctx["line"], "mentors": ctx["mentors"], "proteges": ctx["proteges"]}


def coach_profile(cur, team_id: int, season: int, visible, awards_visible: bool) -> dict | None:
    """Everything a writer needs about the team's head coach in `season`. `awards_visible`: whether this season's
    awards (decided after the season) may be shown."""
    staff = fetch_team_staff(cur, team_id, season)
    if not staff:
        return None
    coach = staff.get("head_coach") or staff
    tenures = fetch_tenures(cur, coach["id"])
    snapshot = fetch_snapshot(cur, coach["id"], season)
    first = min([snapshot["season"] + 1 if snapshot else season] + [t["start_season"] for t in tenures])
    games = fetch_games(cur, {t["team_id"] for t in tenures}, first, season, visible)
    career = accumulate(snapshot, tenures, games, season)

    start = coach["start_season"]
    since = max(start, RECORDS_FROM)
    with_team, playoffs_with_team = with_team_record(fetch_lines(cur, coach["id"], team_id, since, season),
                                                     games, team_id, since, season)
    sb = [g for g in games if start <= g["season"] <= season and g["game_type"] == "SUPER_BOWL"
          and team_id in (g["home_team_id"], g["away_team_id"])]

    cur.execute("""
        SELECT season FROM awards WHERE award_type = 'COTY' AND coach_id = %s AND (season < %s OR %s)
        ORDER BY season
    """, (coach["id"], season, awards_visible))
    coty = [r[0] for r in cur.fetchall()]
    tree = coaching_tree_block(cur, coach["coach_name"], season, awards_visible)

    out = {
        "coach": coach["coach_name"],
        "slant": coach.get("slant", "OFFENSIVE"),
        "season_with_team": season - start + 1,
        "with_team_since": start,
        "replaced": fetch_previous_coach(cur, team_id, start),
        "schemes": {
            "offense": staff.get("effective_offense") or coach["offensive_scheme"],
            "defensive_front": staff.get("effective_defense") or coach["defensive_scheme"],
        },
        "offensive_coordinator": staff.get("offensive_coordinator"),
        "defensive_coordinator": staff.get("defensive_coordinator"),
        "staff_philosophy_summary": staff.get("staff_philosophy_summary"),
        "tendencies": describe_tendencies(coach),
        "this_season": season_record(games, team_id, season),
        "record_with_team": with_team,
        "playoff_record_with_team": playoffs_with_team,
        "record_with_team_since": since if with_team is not None else None,
        "career": record_line(career),
        "career_scope": "since joining this league" if snapshot and _mu_era_only(cur, coach["id"], snapshot["season"])
                        else "full career",
        "super_bowls_with_team": [f"{g['season']} {'won' if _result(g, team_id) == 'W' else 'lost'}" for g in
                                  sorted(sb, key=lambda g: g["season"])],
        "coach_of_the_year": coty,
        "note": TENDENCY_NOTE + (" record_with_team is the regular season only; playoff_record_with_team is his "
                                 "postseason wins and losses with this team over the same seasons (Super Bowls "
                                 "included), both counted from record_with_team_since (when it is later than "
                                 "with_team_since, the tenure began before 2026, the first season with records: "
                                 "say 'since <year>'). career_scope 'since joining this league' means his earlier career isn't "
                                 "recorded; never fill it in." if with_team is not None else
                                 " record_with_team and playoff_record_with_team are null when an earlier season of "
                                 "this tenure isn't on record."),
    }
    if tree is not None:
        out["coaching_tree"] = tree
    return out


def _mu_era_only(cur, coach_id: int, snapshot_season: int) -> bool:
    """True when the coach's snapshot counts only his seasons in this league (coach_seasons.mu_era_only, the season
    archive's carousel hires; False before that migration)."""
    cur.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'coach_seasons' AND column_name = 'mu_era_only'")
    if not cur.fetchone():
        return False
    cur.execute("SELECT mu_era_only FROM coach_seasons WHERE coach_id = %s AND season = %s", (coach_id, snapshot_season))
    r = cur.fetchone()
    return bool(r and r[0])


def staff_matchup(off_coach: dict | None, def_coach: dict | None) -> dict | None:
    """One offense-vs-defense coaching line for get_matchup_edges."""
    if not off_coach or not def_coach:
        return None

    off_hc = off_coach.get("head_coach", off_coach)
    def_hc = def_coach.get("head_coach", def_coach)

    off_scheme = off_coach.get("effective_offense") or off_hc.get("offensive_scheme")
    def_scheme = def_coach.get("effective_defense") or def_hc.get("defensive_scheme")

    o, d = effective_tendencies(off_hc), effective_tendencies(def_hc)

    def short(key, v):
        if not v:
            return "n/a"
        label = TENDENCY_WORDS[key][v[0]].split(":")[0]
        return f"{v[0]} ({label}; {'measured' if v[1].startswith('measured') else 'reputation'})"

    return {
        "offense": f"{off_hc['coach_name']}: {off_scheme}, pass lean "
                   f"{short('pass_lean', o['pass_lean'])}, fourth down "
                   f"{short('fourth_down_aggressiveness', o['fourth_down_aggressiveness'])}",
        "defense": f"{def_hc['coach_name']}: {def_scheme} front, "
                   f"coverage {short('man_coverage', d['man_coverage'])}",
    }
