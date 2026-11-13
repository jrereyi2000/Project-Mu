"""Records engine: checks a season of this league against the record book (PROJECT_SPEC §2.9).

The record book starts with real NFL history through 2025 (db/migrations/2026_10_26_nfl_records.sql: each franchise's
single-season record holders and the NFL's all-time top-10 lists), then the league's own record book for 2026–2035
(2026_10_28_league_record_book.sql, source 'BOOK'). This engine compares a league season with everything before it:

  - franchise records: a player's season (season_stats; defense and kicking from season_stat_lines, Madden's listed
    leaders only) or a team's season (regular-season games) that beats or ties
    its franchise's record;
  - NFL records and the all-time top 10: a season or a single game (player_stats) that would rank in the top 10.

`evaluate` only reads. `apply` stores the season's record rows with source 'LEAGUE' (it first deletes that season's
LEAGUE rows, so it can run after every week and the season's totals simply replace themselves). The recorded season
line always owns the record (JR, 2026-11-12, "the season line always owns the record"): a seeded BOOK row that
disagrees with the holder's own season line (`season_stats` / `season_stat_lines`, or `player_stats` for a game
category) is replaced by the recorded value before anything is ranked, so every surface that reads the book ranks
against the same value (`reconcile_mark_value`, used here, by `newsroom/db_tools.py`, `newsroom/social_desk.py`,
`newsroom/league_memory.py` and `server/history_api.py`). `apply` never writes over a record-book row: where the book
already carries that holder's mark for the season, it adds nothing and the reconcile on read owns the value (JR,
2026-11-12, M-0965 Q2). The report lists where the stats and the record book disagree. Old holders are never
removed: the first holder of a record stays a row, and the readers pick the best value.

  python3 -m engines.records_engine --season 2035            # report only
  python3 -m engines.records_engine --season 2035 --apply    # report and store
"""
import argparse
import collections
import json
import re

try:                     # imported lazily so the module (and its tests) load without a database driver
    import psycopg
except ImportError:      # pragma: no cover
    psycopg = None

REGULAR_SEASON_FINAL_WEEK = 18
GAMES_PER_SEASON = 17

# Season categories read from season_stats; single-game categories from player_stats.
PLAYER_STATS = {
    "pass_yards": "pass_yards", "pass_tds": "pass_tds", "rush_yards": "rush_yards", "rush_tds": "rush_tds",
    "receptions": "receptions", "rec_yards": "rec_yards", "rec_tds": "rec_tds",
    "scrimmage_tds": "COALESCE(rush_tds, 0) + COALESCE(rec_tds, 0)",
}
SEASON_PLAYER_CATEGORIES = {f"season_{k}": v for k, v in PLAYER_STATS.items()}
# Defense and kicking, from the Season Stats capture (season_stat_lines). Madden lists only each category's leaders
# (defenders by tackles), so a player without a listed line has unknown numbers: he gets no value, never a zero.
SEASON_DEFENSE_CATEGORIES = {
    "season_sacks": "def_sacks", "season_def_interceptions": "def_ints", "season_tackles": "def_tackles",
    "season_def_tds": "def_tds", "season_fgm": "kick_fgm", "season_fg_long": "kick_fg_long",
}
GAME_PLAYER_CATEGORIES = {
    "game_pass_yards": "ps.pass_yards", "game_pass_tds": "ps.pass_tds", "game_rush_yards": "ps.rush_yards",
    "game_rec_yards": "ps.rec_yards", "game_receptions": "ps.receptions",
    "game_scrimmage_tds": "COALESCE(ps.rush_tds, 0) + COALESCE(ps.rec_tds, 0)",
    "game_rush_tds": "ps.rush_tds", "game_rec_tds": "ps.rec_tds",
}
TEAM_CATEGORIES = ("season_team_wins", "season_team_points", "season_team_fewest_points_allowed")

# Evidence mode only (`include_zero`, used by `recorded_season_lines`): a combined total is known only when every
# part is recorded, so a NULL counter makes it unknown rather than 0. The event readers keep their COALESCE
# expression, where a NULL part simply adds nothing.
EVIDENCE_VALUES = {
    "season_scrimmage_tds": "rush_tds + rec_tds",
    "game_scrimmage_tds": "ps.rush_tds + ps.rec_tds",
}


def _evidence_value(categories, include_zero):
    """The value expressions a reader selects: the NULL-safe totals of `EVIDENCE_VALUES` in evidence mode, else
    the event readers' own expressions (key order kept, so a row's columns still line up with the categories)."""
    if not include_zero:
        return dict(categories)
    return {cat: EVIDENCE_VALUES.get(cat, expr) for cat, expr in categories.items()}


def _keeps_value(value, include_zero):
    """Whether a reader reports this value. Evidence mode keeps every non-NULL value, a recorded 0 included, so
    the book can tell an observed zero from a NULL (not listed) column; the event readers keep only a truthy
    candidate value, exactly as before (F7)."""
    return value is not None if include_zero else bool(value)


def tidy_name(name):
    """Imported rosters sometimes store names in capitals; records use normal case."""
    if not name or not name.isupper():
        return name

    def word(w):
        if w.rstrip(".") in ("II", "III", "IV", "V"):
            return w
        return "-".join("'".join(x[:1].upper() + x[1:].lower() for x in part.split("'")) for part in w.split("-"))
    return " ".join(word(w) for w in name.split())


def ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


# ------------------------------------------------------------------------------------------------- reading ---
RECORD_HOLDER_SEASON = re.compile(r"^(?P<name>.+?)\s*\((?P<season>\d{4})\)$")


def holder_season(mention):
    """('Trey'Mane Davis', 2035) from 'Trey'Mane Davis (2035)', else None (no verifiable season)."""
    match = RECORD_HOLDER_SEASON.match(str(mention or "").strip())
    return (match.group("name").strip(), int(match.group("season"))) if match else None


def recorded_season_lines(cur, seasons):
    """{(category, season): [(player_id, holder, value)]} — the league's recorded lines for `seasons`.

    `season_stats` (players) and `season_stat_lines` (defense and kicking) are what the league actually played, so
    they are what a seeded BOOK row is checked against (JR, 2026-11-12: the season line always owns the record).
    This is the one loader every reader of the book uses, so `records_engine`, `newsroom/db_tools.py`,
    `newsroom/social_desk.py`, `newsroom/league_memory.py` and `server/history_api.py` compare the same values.

    Each category is checked against the source it is recorded from (JR, 2026-11-12, Q1): a `SEASON` category
    (`season_*`, `rookie_season_*`) against the player's season total, and a `GAME` category (`game_*`,
    `rookie_game_*`) against his best single game of that season, never a season total forced onto a game record.
    One lookup fills both keys from the same rows. A category with no recorded source (the record book's game
    defense categories, postseason rows) gets no line and keeps the book's value.

    Evidence is read with `include_zero`: a listed line's non-NULL 0 is what the holder recorded (no value in that
    category) and reconciles a seeded BOOK mark down to 0, while an absent row or a NULL column stays unknown and
    leaves the book's value alone (F7, M-1040)."""
    lines = collections.defaultdict(list)
    for season in sorted({int(s) for s in seasons if s}):
        for cat, _team_id, player_id, holder, value in (season_player_values(cur, season, include_zero=True) +
                                                        season_defense_values(cur, season, include_zero=True)):
            for key in (cat, f"rookie_{cat}"):
                lines[(key, season)].append((player_id, holder, float(value)))
        # A game record is one game: keep each player's best game of the season for a game category.
        best = {}
        for cat, _team_id, player_id, holder, value, _game_id, _week in game_player_values(
                cur, season, include_zero=True):
            for key in (cat, f"rookie_{cat}"):
                slot = (key, player_id if player_id is not None else str(holder or "").casefold())
                if slot not in best or float(value) > best[slot][2]:
                    best[slot] = (player_id, holder, float(value))
        for (key, _who), row in best.items():
            lines[(key, season)].append(row)
    return dict(lines)


def reconcile_recorded(book_value, recorded, names, better="HIGH"):
    """What a book mark's value becomes once its holder's recorded season line is checked, or None.

    `recorded` is the (category, season) slice of `recorded_season_lines`; `names` are the holder names the book
    lists for the mark. JR's rule (2026-11-12): the recorded season line always owns the record, in either
    direction — a book row below the line is raised and a book row above it is lowered (the earlier
    "never upgrade a tie" rule is gone). The value used is the best over every matched row (max for a HIGH record,
    min for a LOW one), so one co-holder's lower line can never lower the record and a partial or same-name row
    cannot stand in for it; `same_name_players` counts the player ids that share a matched name.

    None when the book lists no line for the mark, so the caller keeps the book's value."""
    wanted = {str(n).strip().casefold() for n in names or () if str(n or "").strip()}
    matches = [(pid, value) for pid, holder, value in recorded or ()
               if str(holder or "").strip().casefold() in wanted]
    if not matches:
        return None
    low = str(better or "HIGH").upper() == "LOW"
    return {"book_value": float(book_value) if book_value is not None else None,
            "recorded_value": (min if low else max)(value for _, value in matches),
            "same_name_players": len({pid for pid, _ in matches if pid is not None})}


def reconcile_mark_value(category, value, holder, season, lines, better="HIGH"):
    """(value, conflict) for one record-book row: the recorded line's value where the two disagree.

    `lines` is `recorded_season_lines`' mapping. The row keeps its value when there is no recorded line or the
    line agrees; otherwise it takes the recorded value and the conflict says what the book said. This is the
    single rule every surface uses (`load_book`, `newsroom/db_tools.get_record_book`,
    `server/history_api.fetch_marks`), so the page, the writer tools and the engine cannot disagree."""
    info = reconcile_recorded(value, lines.get((category, season), ()), [holder], better)
    if not info or info["recorded_value"] == float(value):
        return value, None
    return info["recorded_value"], info


def current_franchise(rows, better_by_cat, category=None):
    """`franchise_records_current` in Python: the current holder(s) of each franchise record, ties kept.

    `rows` are `franchise_records` rows already read through the recorded line, as dicts with at least `team_id`
    (or `team`) and `value`, and `category` unless the caller passes it (the page groups its marks by category
    already). The SQL view picks MAX/MIN over the *stored* values, so a seeded BOOK row the stored value loses to
    never reaches a reader and cannot be reconciled; deriving it here over the reconciled rows is JR's answer to
    M-0965 Q4 (2026-11-12) — no data migration, no new column, ties kept."""
    cat_of = (lambda r: category) if category else (lambda r: r["category"])

    def team_of(r):
        return r["team_id"] if r.get("team_id") is not None else r.get("team")

    best = {}
    for r in rows:
        key = (team_of(r), cat_of(r))
        lo = str(better_by_cat.get(cat_of(r), "HIGH")).upper() == "LOW"
        value = float(r["value"])
        if key not in best or (value < best[key] if lo else value > best[key]):
            best[key] = value
    return [r for r in rows if float(r["value"]) == best[(team_of(r), cat_of(r))]]


def league_holders(franchise_current, entries, cats, category=None):
    """`league_records` in Python: the league-wide record holder(s) per category, ties kept, over reconciled rows.

    Mirrors `db/init_db.sql`'s view (JR, 2026-11-12, M-0965 Q4): the candidates are the complete regular-season
    franchise records (`scope = 'SEASON'`, `coverage = 'FULL'`, `season_type = 'REGULAR'`) plus the top of each NFL
    list (`league_record_entries`), the best value per category wins, and one row per (category, holder, season) is
    kept. `cats` is `record_categories` by name; `category` says the rows carry no category field of their own.
    Ties at the best value are all returned."""
    cat_of = (lambda r: category) if category else (lambda r: r["category"])

    def best_of(rows):
        lo = str(cats.get(cat_of(rows[0]), {}).get("better", "HIGH")).upper() == "LOW"
        return (min if lo else max)(float(r["value"]) for r in rows)

    cands = [r for r in franchise_current
             if cats.get(cat_of(r), {}).get("scope") == "SEASON"
             and cats.get(cat_of(r), {}).get("coverage") == "FULL"
             and str(cats.get(cat_of(r), {}).get("season_type") or "REGULAR") == "REGULAR"]
    by_cat = collections.defaultdict(list)
    for e in entries:
        by_cat[cat_of(e)].append(e)
    for rows in by_cat.values():
        best = best_of(rows)
        cands.extend(e for e in rows if float(e["value"]) == best)
    by_cat = collections.defaultdict(list)
    for r in cands:
        by_cat[cat_of(r)].append(r)
    out = []
    for rows in by_cat.values():
        best = best_of(rows)
        seen = set()
        tied = sorted((r for r in rows if float(r["value"]) == best),
                      key=lambda r: (str(r["holder"] or ""), -(r["season"] or 0)))
        for r in tied:
            key = (cat_of(r), str(r["holder"] or "").casefold(), r["season"])
            if key not in seen:
                seen.add(key)
                out.append(r)
    return out


def load_book(cur, season):
    """Categories, franchise records and top-10 entries from before this season (the baseline the season is measured
    against), plus the record book's rows for this season (BOOK). A BOOK row from an earlier season is read through
    the holder's recorded season line (`reconcile_mark_value`), so the line owns the record here too."""
    cur.execute("SELECT category, label, scope, subject, better, coverage, COALESCE(season_type, 'REGULAR') FROM record_categories ORDER BY sort_order")
    cats = {r[0]: {"label": r[1], "scope": r[2], "subject": r[3], "better": r[4], "coverage": r[5], "season_type": r[6]}
            for r in cur.fetchall()}
    cur.execute("""SELECT DISTINCT season FROM franchise_records WHERE source = 'BOOK' AND season < %s
                   UNION SELECT DISTINCT season FROM league_record_entries WHERE source = 'BOOK' AND season < %s""",
                (season, season))
    lines = recorded_season_lines(cur, {r[0] for r in cur.fetchall()})
    corrections = []
    cur.execute("SELECT team_id, category, value, holder, season, source FROM franchise_records WHERE season <= %s", (season,))
    franchise, book_rows = collections.defaultdict(list), []
    for team_id, cat, value, holder, s, source in cur.fetchall():
        if s < season:
            value, conflict = reconcile_mark_value(cat, value, holder, s, lines, cats.get(cat, {}).get("better"))
            if conflict:
                corrections.append({"team_id": team_id, "category": cat, "holder": holder, "season": s, **conflict})
            franchise[(team_id, cat)].append((float(value), holder, s))
        elif source == "BOOK":
            book_rows.append({"team_id": team_id, "category": cat, "value": float(value), "holder": holder})
    cur.execute("SELECT category, value, holder, season, team_id, source FROM league_record_entries WHERE season <= %s", (season,))
    entries, book_entries = collections.defaultdict(list), []
    for cat, value, holder, s, team_id, source in cur.fetchall():
        if s < season:
            value, conflict = reconcile_mark_value(cat, value, holder, s, lines, cats.get(cat, {}).get("better"))
            if conflict:
                corrections.append({"team_id": team_id, "category": cat, "holder": holder, "season": s, **conflict})
            entries[cat].append((float(value), holder, s))
        elif source == "BOOK":
            book_entries.append({"team_id": team_id, "category": cat, "value": float(value), "holder": holder})
    cur.execute("SELECT DISTINCT category FROM franchise_records WHERE source = 'BOOK'")
    book_categories = {r[0] for r in cur.fetchall()}
    cur.execute("SELECT id, abbreviation, city, name FROM teams")
    teams = {r[0]: {"abbr": r[1], "name": f"{r[2]} {r[3]}"} for r in cur.fetchall()}
    # One correction per (category, holder, season): the same BOOK mark is read once from franchise_records
    # and once from league_record_entries, and the report would otherwise print every correction twice
    # (M-0965 N2).
    seen, unique = set(), []
    for correction in corrections:
        key = (correction.get("category"), str(correction.get("holder") or "").casefold(),
               correction.get("season"))
        if key not in seen:
            seen.add(key)
            unique.append(correction)
    corrections = unique
    return {"categories": cats, "franchise": franchise, "entries": entries, "teams": teams,
            "book_rows": book_rows, "book_entries": book_entries, "book_categories": book_categories,
            "corrections": corrections}


def season_player_values(cur, season, include_zero=False):
    """[(category, team_id, player_id, holder, value)] from season_stats.

    `include_zero` is the record book's evidence mode (`recorded_season_lines`): a listed season line's non-NULL 0
    is a recorded zero, not an unknown, so it is returned. Without it the reader keeps its event-candidate
    semantics (a value only)."""
    cols = ", ".join(f"{expr} AS {cat}"
                     for cat, expr in _evidence_value(SEASON_PLAYER_CATEGORIES, include_zero).items())
    cur.execute(f"""
        SELECT ss.team_id, ss.player_id, COALESCE(p.full_name, ss.player_name), {cols}
        FROM season_stats ss LEFT JOIN players p ON p.id = ss.player_id
        WHERE ss.season = %s AND ss.team_id IS NOT NULL
    """, (season,))
    out = []
    for row in cur.fetchall():
        team_id, player_id, name = row[0], row[1], tidy_name(row[2])
        for cat, value in zip(SEASON_PLAYER_CATEGORIES, row[3:]):
            if _keeps_value(value, include_zero):
                out.append((cat, team_id, player_id, name, float(value)))
    return out


def season_defense_values(cur, season, include_zero=False):
    """[(category, team_id, player_id, holder, value)] for defense and kicking from season_stat_lines. Only players
    Madden lists in a category have a value there (NULL = not listed = unknown, so no entry); with `include_zero`
    a listed non-NULL 0 is returned as the recorded zero that it is (F7)."""
    cols = ", ".join(SEASON_DEFENSE_CATEGORIES.values())
    cur.execute(f"""
        SELECT team_id, player_id, COALESCE(full_name, player_name), {cols}
        FROM season_stat_lines
        WHERE season = %s AND team_id IS NOT NULL
          AND (def_tackles IS NOT NULL OR kick_fga IS NOT NULL)
    """, (season,))
    out = []
    for row in cur.fetchall():
        team_id, player_id, name = row[0], row[1], tidy_name(row[2])
        for cat, value in zip(SEASON_DEFENSE_CATEGORIES, row[3:]):
            if _keeps_value(value, include_zero):
                out.append((cat, team_id, player_id, name, float(value)))
    return out


def team_seasons(cur, season):
    """{team_id: {"games", "wins", "losses", "ties", "pf", "pa"}} from completed regular-season games."""
    cur.execute("""
        SELECT home_team_id, away_team_id, home_score, away_score FROM games
        WHERE season = %s AND status = 'COMPLETED' AND week <= %s AND COALESCE(game_type, 'REGULAR_SEASON') = 'REGULAR_SEASON'
    """, (season, REGULAR_SEASON_FINAL_WEEK))
    rec = collections.defaultdict(lambda: {"games": 0, "wins": 0, "losses": 0, "ties": 0, "pf": 0, "pa": 0})
    for home, away, hs, as_ in cur.fetchall():
        for team, pf, pa in ((home, hs, as_), (away, as_, hs)):
            r = rec[team]
            r["games"] += 1
            r["pf"] += pf
            r["pa"] += pa
            r["wins" if pf > pa else "losses" if pf < pa else "ties"] += 1
    return dict(rec)


def game_player_values(cur, season, include_zero=False):
    """[(category, team_id, player_id, holder, value, game_id, week)] for regular-season games. Player names in
    player_stats are abbreviated; the full name comes from the line's player_id. With `include_zero` every
    non-NULL value is returned, so a game line's recorded 0 is evidence while a NULL stays unknown (F7)."""
    cols = ", ".join(f"{expr} AS {cat}"
                     for cat, expr in _evidence_value(GAME_PLAYER_CATEGORIES, include_zero).items())
    cur.execute(f"""
        SELECT ps.team_id, ps.player_id, COALESCE(m.full_name, ps.player_name), ps.game_id, g.week, {cols}
        FROM player_stats ps
        JOIN games g ON g.id = ps.game_id
        LEFT JOIN players m ON m.id = ps.player_id
        WHERE g.season = %s AND g.status = 'COMPLETED' AND g.week <= %s
          AND COALESCE(g.game_type, 'REGULAR_SEASON') = 'REGULAR_SEASON'
    """, (season, REGULAR_SEASON_FINAL_WEEK))
    out = []
    for row in cur.fetchall():
        team_id, player_id, name, game_id, week = row[0], row[1], tidy_name(row[2]), row[3], row[4]
        for cat, value in zip(GAME_PLAYER_CATEGORIES, row[5:]):
            if _keeps_value(value, include_zero):
                out.append((cat, team_id, player_id, name, float(value), game_id, week))
    return out


# -------------------------------------------------------------------------------------------------- checks ---
def _better(a, b, low):
    return a < b if low else a > b


def _rank(value, entries, low):
    """1 + the number of entries strictly better than value (ties share the rank)."""
    return 1 + sum(1 for v, _, _ in entries if _better(v, value, low))


# Public names for other readers of the book (server/history_api.py): the same ranking rules as the engine.
better, rank = _better, _rank


def _num(v):
    return int(v) if float(v).is_integer() else v


def evaluate(cur, season):
    """Every record the season broke, tied or joined. Returns {"season", "complete", "games_played", "events"} where
    an event is {"type": "nfl_record" | "franchise_record" | "top10", "result": "broke" | "tied" | "ranks", ...}.

    Several players of the same season are measured against each other too: only the season's best can hold a
    franchise record, and the top-10 ranks count this season's other entries."""
    book = load_book(cur, season)
    cats, teams = book["categories"], book["teams"]
    low = lambda cat: cats[cat]["better"] == "LOW"
    holders_text = lambda rows, best: list(dict.fromkeys(
        h if h[:4].isdigit() else f"{h} ({s})" for v, h, s in rows if v == best))

    records = team_seasons(cur, season)
    complete = bool(records) and all(r["games"] >= GAMES_PER_SEASON for r in records.values())
    cands = [{"category": c, "team_id": t, "player_id": p, "holder": h, "value": v}
             for c, t, p, h, v in season_player_values(cur, season) + season_defense_values(cur, season)
             if c in cats]
    for team_id, r in records.items():
        rec = f"{r['wins']}-{r['losses']}" + (f"-{r['ties']}" if r["ties"] else "")
        values = {"season_team_wins": r["wins"], "season_team_points": r["pf"]}
        if r["games"] >= GAMES_PER_SEASON:                 # fewest points allowed needs a full season
            values["season_team_fewest_points_allowed"] = r["pa"]
        for cat, v in values.items():
            cands.append({"category": cat, "team_id": team_id, "player_id": None, "holder": f"{season} {teams[team_id]['name']}",
                          "value": float(v), "record": rec, "games": r["games"]})
    cands += [{"category": c, "team_id": t, "player_id": p, "holder": h, "value": v, "game_id": g, "week": w}
              for c, t, p, h, v, g, w in game_player_values(cur, season)]

    events = []
    base = lambda c: {k: c[k] for k in ("category", "team_id", "player_id", "holder") if k in c} | \
        {"label": cats[c["category"]]["label"], "team": teams[c["team_id"]]["name"], "value": _num(c["value"]),
         **{k: c[k] for k in ("record", "games", "game_id", "week") if k in c}}

    # Franchise records: the season's best for each team and category, against the franchise's history.
    by_team = collections.defaultdict(list)
    for c in cands:
        if (c["team_id"], c["category"]) in book["franchise"]:
            by_team[(c["team_id"], c["category"])].append(c)
    for (team_id, cat), group in by_team.items():
        old = book["franchise"][(team_id, cat)]
        best = (min if low(cat) else max)(v for v, _, _ in old)
        top = (min if low(cat) else max)(c["value"] for c in group)
        if not (_better(top, best, low(cat)) or top == best):
            continue
        for c in group:
            if c["value"] == top:
                events.append({"type": "franchise_record", "result": "broke" if top != best else "tied", **base(c),
                               "old_value": _num(best), "old_holders": holders_text(old, best)})

    # NFL all-time top 10 (players): rank among the existing entries and this season's other entries.
    by_cat = collections.defaultdict(list)
    for c in cands:
        if c["category"] in book["entries"]:
            by_cat[c["category"]].append(c)
    for cat, group in by_cat.items():
        entries = book["entries"][cat]
        best = (min if low(cat) else max)(v for v, _, _ in entries)
        for c in group:
            rank = _rank(c["value"], entries, low(cat)) + sum(1 for o in group if _better(o["value"], c["value"], low(cat)))
            if rank > 10:
                continue
            result = ("broke" if _better(c["value"], best, low(cat)) else "tied" if c["value"] == best else "ranks") \
                if rank == 1 else "ranks"
            events.append({"type": "top10", "result": result, "rank": rank, **base(c), "nfl_record": _num(best),
                           "nfl_record_holders": holders_text(entries, best)})

    # League-wide team records (computed: the best franchise record across teams).
    for cat in TEAM_CATEGORIES:
        rows = [(v, h, s) for (t, c), rs in book["franchise"].items() if c == cat for v, h, s in rs]
        group = [c for c in cands if c["category"] == cat]
        if not rows or not group:
            continue
        best = (min if low(cat) else max)(v for v, _, _ in rows)
        top = (min if low(cat) else max)(c["value"] for c in group)
        if _better(top, best, low(cat)) or top == best:
            for c in group:
                if c["value"] == top:
                    events.append({"type": "nfl_record", "result": "broke" if top != best else "tied", **base(c),
                                   "old_value": _num(best), "old_holders": holders_text(rows, best)})

    # The record book's rows for its own seasons are checked against the recorded lines in load_book (the season
    # line owns the record). Here: mark the events the book confirms and list what it has that the stats here don't
    # (different data, or a category the engine doesn't compute).
    book_rows, book_entries = book["book_rows"], book["book_entries"]
    found = {(e["team_id"], e["category"]) for e in events if e["type"] == "franchise_record"}
    for e in events:
        if e["type"] == "franchise_record":
            e["in_book"] = any(b["team_id"] == e["team_id"] and b["category"] == e["category"] for b in book_rows)
    # Only real disagreements: a book record the engine could have found (a category it computes, with an earlier
    # record to beat), and a broken record in a category the book tracks (the book lists records broken, not ties,
    # and has no team or combined-TD records).
    computed = set(SEASON_PLAYER_CATEGORIES) | set(SEASON_DEFENSE_CATEGORIES) | set(GAME_PLAYER_CATEGORIES) | set(TEAM_CATEGORIES)
    book_only = [{**b, "team": teams[b["team_id"]]["name"], "label": cats[b["category"]]["label"], "value": _num(b["value"])}
                 for b in book_rows if (b["team_id"], b["category"]) not in found
                 and b["category"] in computed and (b["team_id"], b["category"]) in book["franchise"]]
    stats_only = [e for e in events if e["type"] == "franchise_record" and book_rows and not e["in_book"]
                  and e["result"] == "broke" and e["category"] in book.get("book_categories", set())]

    order = {"nfl_record": 0, "top10": 1, "franchise_record": 2}
    events.sort(key=lambda e: (order[e["type"]], e.get("rank", 0), list(cats).index(e["category"]), -float(e["value"])))
    return {"season": season, "complete": complete, "games_played": {teams[t]["abbr"]: r["games"] for t, r in records.items()},
            "events": events, "book_only": book_only, "stats_only": stats_only, "book_checked": bool(book_rows),
            "book_corrections": book.get("corrections", []),
            "book_keys": {"franchise": sorted({(b["team_id"], b["category"], str(b["holder"] or "").casefold(), b["value"])
                                               for b in book_rows}),
                          "entries": sorted({(b["team_id"], b["category"], str(b["holder"] or "").casefold(), b["value"])
                                             for b in book_entries})}}


def find_records_broken_in_week(cur, season: int, week: int) -> list[dict]:
    """Finds all NFL-wide all-time records broken or tied in a specific week of `season`.

    The thresholds come from `load_book`, so a BOOK row the holder's recorded season line contradicts is already
    replaced by the recorded value (the season line owns the record, JR 2026-11-12): the slate expansion and
    `newsroom/press_facts.py` cannot call a mark broken that the writer tools rank instead.

    Returns a list of event dicts:
      type: "nfl_record",
      scope: "game" | "season",
      result: "broke" | "tied",
      category, label, team_id, team, player_id, holder, value,
      old_value, old_holders, week, game_id, opponent_team_id, opponent_name
    """
    book = load_book(cur, season)
    cats, teams, entries = book["categories"], book["teams"], book["entries"]
    low = lambda cat: cats[cat]["better"] == "LOW"
    holders_text = lambda rows, best: list(dict.fromkeys(
        h if h[:4].isdigit() else f"{h} ({s})" for v, h, s in rows if v == best))

    broken_events = []

    # Helper to resolve game and opponent in that week
    def get_game_info(team_id):
        cur.execute("""
            SELECT id, home_team_id, away_team_id FROM games
            WHERE season = %s AND week = %s AND (home_team_id = %s OR away_team_id = %s)
            LIMIT 1;
        """, (season, week, team_id, team_id))
        row = cur.fetchone()
        if not row:
            return None, None, None
        gid, home_id, away_id = row
        opp_id = away_id if home_id == team_id else home_id
        opp_name = teams.get(opp_id, {}).get("name")
        return gid, opp_id, opp_name

    # 1. Single game records set in this week
    cur.execute("""
        SELECT ps.team_id, ps.player_id, COALESCE(p.full_name, ps.player_name), ps.game_id,
               g.home_team_id, g.away_team_id,
               ps.pass_yards, ps.pass_tds, ps.rush_yards, ps.rec_yards, ps.receptions,
               COALESCE(ps.rush_tds, 0) + COALESCE(ps.rec_tds, 0) as scrimmage_tds,
               ps.rush_tds, ps.rec_tds
        FROM player_stats ps
        JOIN games g ON g.id = ps.game_id
        LEFT JOIN players p ON p.id = ps.player_id
        WHERE g.season = %s AND g.week = %s AND g.status = 'COMPLETED'
          AND COALESCE(g.game_type, 'REGULAR_SEASON') = 'REGULAR_SEASON'
    """, (season, week))
    cols = ['game_pass_yards', 'game_pass_tds', 'game_rush_yards', 'game_rec_yards', 'game_receptions',
            'game_scrimmage_tds', 'game_rush_tds', 'game_rec_tds']
    for row in cur.fetchall():
        team_id, player_id, name, gid, home_id, away_id = row[0], row[1], tidy_name(row[2]), row[3], row[4], row[5]
        opp_id = away_id if home_id == team_id else home_id
        opp_name = teams.get(opp_id, {}).get("name")
        for cat, val in zip(cols, row[6:]):
            if val and cat in entries and entries[cat]:
                best = (min if low(cat) else max)(v for v, _, _ in entries[cat])
                is_broke = _better(val, best, low(cat))
                is_tied = (val == best)
                if is_broke or is_tied:
                    broken_events.append({
                        "type": "nfl_record",
                        "scope": "game",
                        "result": "broke" if is_broke else "tied",
                        "category": cat,
                        "label": cats[cat]["label"],
                        "team_id": team_id,
                        "team": teams.get(team_id, {}).get("name"),
                        "player_id": player_id,
                        "holder": name,
                        "value": _num(val),
                        "old_value": _num(best),
                        "old_holders": holders_text(entries[cat], best),
                        "week": week,
                        "game_id": gid,
                        "opponent_team_id": opp_id,
                        "opponent_name": opp_name,
                    })

    # 2. Player cumulative season records crossing the all-time threshold in this week
    for cat, expr in SEASON_PLAYER_CATEGORIES.items():
        if cat not in entries or not entries[cat]:
            continue
        best = (min if low(cat) else max)(v for v, _, _ in entries[cat])
        cur.execute(f"""
            SELECT ps.player_id, COALESCE(p.full_name, ps.player_name), ps.team_id,
                   SUM(CASE WHEN g.week < %s THEN {expr} ELSE 0 END) as prev_total,
                   SUM(CASE WHEN g.week <= %s THEN {expr} ELSE 0 END) as curr_total
            FROM player_stats ps
            JOIN games g ON g.id = ps.game_id
            LEFT JOIN players p ON p.id = ps.player_id
            WHERE g.season = %s AND g.week <= %s AND g.status = 'COMPLETED'
              AND COALESCE(g.game_type, 'REGULAR_SEASON') = 'REGULAR_SEASON'
            GROUP BY ps.player_id, p.full_name, ps.player_name, ps.team_id
        """, (week, week, season, week))
        for pid, pname, tid, prev_tot, curr_tot in cur.fetchall():
            prev_tot = float(prev_tot or 0)
            curr_tot = float(curr_tot or 0)
            is_tied = (prev_tot < best and curr_tot == best) if not low(cat) else (prev_tot > best and curr_tot == best)
            is_broke = (prev_tot <= best and curr_tot > best) if not low(cat) else (prev_tot >= best and curr_tot < best)
            if is_tied or is_broke:
                gid, opp_id, opp_name = get_game_info(tid)
                broken_events.append({
                    "type": "nfl_record",
                    "scope": "season",
                    "result": "broke" if is_broke else "tied",
                    "category": cat,
                    "label": cats[cat]["label"],
                    "team_id": tid,
                    "team": teams.get(tid, {}).get("name"),
                    "player_id": pid,
                    "holder": tidy_name(pname),
                    "value": _num(curr_tot),
                    "old_value": _num(best),
                    "old_holders": holders_text(entries[cat], best),
                    "week": week,
                    "game_id": gid,
                    "opponent_team_id": opp_id,
                    "opponent_name": opp_name,
                })

    # 3. Team season records crossing the all-time threshold in this week
    # season_team_points
    if "season_team_points" in cats:
        rows = [(v, h, s) for (t, c), rs in book["franchise"].items() if c == "season_team_points" for v, h, s in rs]
        if rows:
            best_pts = max(v for v, _, _ in rows)
            cur.execute("""
                WITH weekly_pts AS (
                    SELECT (CASE WHEN home_team_id = t.id THEN home_score ELSE away_score END) as pts,
                           week, t.id as team_id, t.name as team_name
                    FROM games g
                    JOIN teams t ON t.id IN (g.home_team_id, g.away_team_id)
                    WHERE g.season = %s AND g.week <= %s AND g.status = 'COMPLETED'
                      AND COALESCE(g.game_type, 'REGULAR_SEASON') = 'REGULAR_SEASON'
                )
                SELECT team_id, team_name,
                       SUM(CASE WHEN week < %s THEN pts ELSE 0 END) as prev_total,
                       SUM(CASE WHEN week <= %s THEN pts ELSE 0 END) as curr_total
                FROM weekly_pts
                GROUP BY team_id, team_name
            """, (season, week, week, week))
            for tid, tname, prev_tot, curr_tot in cur.fetchall():
                prev_tot = float(prev_tot or 0)
                curr_tot = float(curr_tot or 0)
                is_tied = (prev_tot < best_pts and curr_tot == best_pts)
                is_broke = (prev_tot <= best_pts and curr_tot > best_pts)
                if is_tied or is_broke:
                    gid, opp_id, opp_name = get_game_info(tid)
                    broken_events.append({
                        "type": "nfl_record",
                        "scope": "season",
                        "result": "broke" if is_broke else "tied",
                        "category": "season_team_points",
                        "label": cats["season_team_points"]["label"],
                        "team_id": tid,
                        "team": teams.get(tid, {}).get("name", tname),
                        "player_id": None,
                        "holder": f"{season} {teams.get(tid, {}).get('name', tname)}",
                        "value": _num(curr_tot),
                        "old_value": _num(best_pts),
                        "old_holders": holders_text(rows, best_pts),
                        "week": week,
                        "game_id": gid,
                        "opponent_team_id": opp_id,
                        "opponent_name": opp_name,
                    })

    # season_team_wins
    if "season_team_wins" in cats:
        rows = [(v, h, s) for (t, c), rs in book["franchise"].items() if c == "season_team_wins" for v, h, s in rs]
        if rows:
            best_wins = max(v for v, _, _ in rows)
            cur.execute("""
                WITH weekly_wins AS (
                    SELECT (CASE WHEN (home_team_id = t.id AND home_score > away_score)
                                   OR (away_team_id = t.id AND away_score > home_score) THEN 1 ELSE 0 END) as win,
                           week, t.id as team_id, t.name as team_name
                    FROM games g
                    JOIN teams t ON t.id IN (g.home_team_id, g.away_team_id)
                    WHERE g.season = %s AND g.week <= %s AND g.status = 'COMPLETED'
                      AND COALESCE(g.game_type, 'REGULAR_SEASON') = 'REGULAR_SEASON'
                )
                SELECT team_id, team_name,
                       SUM(CASE WHEN week < %s THEN win ELSE 0 END) as prev_total,
                       SUM(CASE WHEN week <= %s THEN win ELSE 0 END) as curr_total
                FROM weekly_wins
                GROUP BY team_id, team_name
            """, (season, week, week, week))
            for tid, tname, prev_tot, curr_tot in cur.fetchall():
                prev_tot = float(prev_tot or 0)
                curr_tot = float(curr_tot or 0)
                is_tied = (prev_tot < best_wins and curr_tot == best_wins)
                is_broke = (prev_tot <= best_wins and curr_tot > best_wins)
                if is_tied or is_broke:
                    gid, opp_id, opp_name = get_game_info(tid)
                    broken_events.append({
                        "type": "nfl_record",
                        "scope": "season",
                        "result": "broke" if is_broke else "tied",
                        "category": "season_team_wins",
                        "label": cats["season_team_wins"]["label"],
                        "team_id": tid,
                        "team": teams.get(tid, {}).get("name", tname),
                        "player_id": None,
                        "holder": f"{season} {teams.get(tid, {}).get('name', tname)}",
                        "value": _num(curr_tot),
                        "old_value": _num(best_wins),
                        "old_holders": holders_text(rows, best_wins),
                        "week": week,
                        "game_id": gid,
                        "opponent_team_id": opp_id,
                        "opponent_name": opp_name,
                    })

    # 4. At Week 18, check defense and kicking records from season_stat_lines
    if week == REGULAR_SEASON_FINAL_WEEK:
        for c, t, p, h, v in season_defense_values(cur, season):
            if c in entries and entries[c]:
                best = (min if low(c) else max)(val for val, _, _ in entries[c])
                is_broke = _better(v, best, low(c))
                is_tied = (v == best)
                if is_broke or is_tied:
                    gid, opp_id, opp_name = get_game_info(t)
                    broken_events.append({
                        "type": "nfl_record",
                        "scope": "season",
                        "result": "broke" if is_broke else "tied",
                        "category": c,
                        "label": cats[c]["label"],
                        "team_id": t,
                        "team": teams.get(t, {}).get("name"),
                        "player_id": p,
                        "holder": h,
                        "value": _num(v),
                        "old_value": _num(best),
                        "old_holders": holders_text(entries[c], best),
                        "week": week,
                        "game_id": gid,
                        "opponent_team_id": opp_id,
                        "opponent_name": opp_name,
                    })

    return broken_events



def apply(cur, season, result):
    """Stores the season's record rows (source 'LEAGUE'), replacing any stored earlier for the same season.

    It never writes over a record-book (BOOK) row (JR, 2026-11-12, M-0965 Q2): where the book already carries that
    holder's mark for the season — agreeing with the recorded line or not — nothing is added, and the reconcile on
    read (`reconcile_mark_value`) owns the value. A BOOK row for a *different* holder of the same season does not
    block the league's row. The returned counts are rows actually stored (`cur.rowcount`), not attempts: the
    entries insert is `ON CONFLICT DO NOTHING` and the franchise upsert only updates a LEAGUE row."""
    book_f, book_e = set(), set()
    for team_id, cat, holder, _value in result["book_keys"]["franchise"]:
        book_f.add((team_id, cat, str(holder or "").casefold()))
    for _team_id, cat, holder, _value in result["book_keys"]["entries"]:
        book_e.add((cat, str(holder or "").casefold()))
    cur.execute("DELETE FROM franchise_records WHERE source = 'LEAGUE' AND season = %s", (season,))
    cur.execute("DELETE FROM league_record_entries WHERE source = 'LEAGUE' AND season = %s", (season,))
    n_f = n_l = 0
    for e in result["events"]:
        key = (e["team_id"], e["category"])
        holder = str(e["holder"] or "").casefold()
        if e["type"] == "franchise_record" and key + (holder,) not in book_f:
            cur.execute("""INSERT INTO franchise_records (team_id, category, value, holder, player_id, season, source)
                           VALUES (%s, %s, %s, %s, %s, %s, 'LEAGUE') ON CONFLICT (team_id, category, holder, season)
                           DO UPDATE SET value = EXCLUDED.value, player_id = EXCLUDED.player_id
                           WHERE franchise_records.source = 'LEAGUE'""",
                        (e["team_id"], e["category"], e["value"], e["holder"], e["player_id"], season))
            n_f += max(cur.rowcount, 0)
        elif e["type"] == "top10" and (e["category"], holder) not in book_e:
            cur.execute("""INSERT INTO league_record_entries (category, value, holder, team_id, player_id, season, game_id, source)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, 'LEAGUE') ON CONFLICT DO NOTHING""",
                        (e["category"], e["value"], e["holder"], e["team_id"], e["player_id"], season, e.get("game_id")))
            n_l += max(cur.rowcount, 0)
    return {"franchise_rows": n_f, "top10_rows": n_l}


# ----------------------------------------------------------------------------------------------------- CLI ---
def format_report(result) -> str:
    ev = result["events"]
    played = result["games_played"].values()
    out = [f"Records set in the {result['season']} season" +
           ("" if result["complete"] else f" (regular season not finished: {min(played, default=0)}–{max(played, default=0)} "
                                          f"of {GAMES_PER_SEASON} games played)")]
    num = lambda v: f"{v:,}" if isinstance(v, int) else str(v)

    def who(e):
        if e["holder"][:4].isdigit():                       # a team season
            return f"{e['team']} ({e['record']})"
        return f"{e['holder']} ({e['team']}" + (f", Week {e['week']}" if e.get("week") else "") + ")"

    nfl = [e for e in ev if e["type"] == "nfl_record" or (e["type"] == "top10" and e["result"] in ("broke", "tied"))]
    out.append("\nNFL records:")
    out += [f"  {e['label']}: {who(e)}, {num(e['value'])}: {'broke' if e['result'] == 'broke' else 'tied'} "
            f"{', '.join(e.get('old_holders') or e.get('nfl_record_holders'))} ({num(e.get('old_value', e.get('nfl_record')))})"
            for e in nfl] or ["  none"]
    top = [e for e in ev if e["type"] == "top10" and e["result"] == "ranks"]
    out.append("\nNFL all-time top 10 (also past the old record when it says so):")
    out += [f"  {e['label']}: {who(e)}, {num(e['value'])}: {ordinal(e['rank'])} all time"
            + (" (also past the old record)" if (e["value"] > e["nfl_record"]) else "") for e in top] or ["  none"]
    by_team = collections.defaultdict(list)
    for e in ev:
        if e["type"] == "franchise_record":
            by_team[e["team"]].append(e)
    out.append("\nFranchise records:")
    for team in sorted(by_team):
        out.append(f"  {team}")
        out += [f"    {e['label']}: " + (e["record"] if e["holder"][:4].isdigit() else e["holder"]) +
                f", {num(e['value'])}: {'broke' if e['result'] == 'broke' else 'tied'} {', '.join(e['old_holders'])} ({num(e['old_value'])})"
                for e in by_team[team]]
    if not by_team:
        out.append("  none")
    if result.get("book_checked") and not (result.get("book_only") or result.get("stats_only")):
        out.append(f"\nThe record book's {result['season']} entries and the stats agree.")
    if result.get("book_corrections"):
        out.append("\nThe recorded season line owns the book where the two disagree:")
        out += [f"  {b['category']}, {b['holder']} ({b['season']}): book {num(_num(b['book_value']))}, "
                f"recorded {num(_num(b['recorded_value']))}" for b in result["book_corrections"]]
    if result.get("book_only") or result.get("stats_only"):
        out.append("\nWhere the record book and the stats disagree:")
        out += [f"  In the record book, not in the stats: {b['team']}, {b['label']}: {b['holder']}, {num(b['value'])}"
                for b in result.get("book_only", [])]
        out += [f"  In the stats, not in the record book: {e['team']}, {e['label']}: "
                + (e["record"] if e["holder"][:4].isdigit() else e["holder"]) + f", {num(e['value'])}"
                for e in result.get("stats_only", [])]
    return "\n".join(out)


def run(season: int | None = None, apply_changes: bool = True, conn_info: str | None = None) -> dict:
    """Run the records engine for `season` (default: league_state.current_season).
    Evaluates the season against the record book and, if apply_changes=True, stores
    any new franchise records and all-time top-10 rows (source 'LEAGUE').
    """
    from db.db_handler import DatabaseHandler
    db = DatabaseHandler(db_conn_info=conn_info)
    if season is None:
        season = db.get_current_league_state()[0]

    with psycopg.connect(db.db_conn_info) as conn:
        with conn.cursor() as cur:
            result = evaluate(cur, season)
            if apply_changes:
                stored = apply(cur, season, result)
                conn.commit()
                result["stored"] = stored
    return result


class RecordsEngine:
    def __init__(self, db_conn_info: str | None = None):
        self.db_conn_info = db_conn_info

    def calculate(self, season: int | None = None, apply_changes: bool = True) -> dict:
        result = run(season=season, apply_changes=apply_changes, conn_info=self.db_conn_info)
        stored_info = ""
        if apply_changes and "stored" in result:
            stored = result["stored"]
            stored_info = f" ({stored['franchise_rows']} franchise rows, {stored['top10_rows']} top-10 rows stored)"
        print(f"Records evaluated for {result['season']}: {len(result['events'])} events{stored_info}")
        return result


def main():
    ap = argparse.ArgumentParser(description="Check a league season against the record book.")
    ap.add_argument("--season", type=int, required=True)
    ap.add_argument("--apply", action="store_true", help="store the season's records (source LEAGUE)")
    ap.add_argument("--json", help="also write the events to this file")
    args = ap.parse_args()

    from db.db_handler import DatabaseHandler
    with psycopg.connect(DatabaseHandler().db_conn_info) as conn:
        with conn.cursor() as cur:
            result = evaluate(cur, args.season)
            print(format_report(result))
            if args.apply:
                print(f"\nStored: {apply(cur, args.season, result)}")
                conn.commit()
    if args.json:
        with open(args.json, "w") as f:
            json.dump(result, f, indent=1, default=str)


if __name__ == "__main__":
    main()
