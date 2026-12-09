"""When a finished season's `player_seasons` row must stop moving (NEW-1 Option 1, M-4237).

A Madden save load is taken at the save's own stage: in season, or at one of the eight offseason stops. At an
offseason stop the save still reports the season that just finished (`season.calendar_year`, `season.stage`
`OffSeason`) while Madden has already advanced every player's age, years pro and roster to the coming year, so
lining that load up with `player_seasons` (season S) would replace the record of a played season with next year's
values — a 2026 rookie turned into a "second-year" player and a draftee parked on 2026 into its "rookie"
(engines/rookie_rule.py reads those rows; M-4222 NEW-1, M-4235 NEW-A).

A roster capture has no stage of its own: `pipeline/load_capture.py` loads it for `league_state`'s season, which is
the season that just finished while the league is in the offseason (`engines.gm_trade_engine.league_window`: week
23 with its Super Bowl COMPLETED, or week 24+, is the offseason; the Season scan is what moves the league on).

`season_is_finished` is the one test both loaders ask before writing age or years_of_experience into an existing
season row:

- the snapshot being loaded is at an offseason stop for that same season, or
- the league has moved past the season, or is in its offseason, or the last save load recorded an offseason stop
  for it (`snapshot_offseason_recorded`).

Age and years_of_experience are the frozen values: they are what that season was played with. The team and
`released_week` stay live, because the offseason league office reads the season-S rows as the live roster all
offseason and only learns a deal expired when the next load clears the team (M-4245 NEW-H1, JR option (a)).

A stretch of season that is still being played is never finished, so a trade, a capture or a re-load updates the
current season's team as before.

`record_offseason_stop` keeps `league_state` honest for every other reader: a save load at an offseason stop moves
the league's current season into its offseason week, so the SQL half of the rookie rule (`finished_season_sql`)
agrees with the Python half even when the Super Bowl capture was skipped (M-4257 F1).
"""


def _snapshot_season(snapshot):
    return (snapshot.get("season") or {}).get("calendar_year")


def snapshot_is_offseason(snapshot) -> bool:
    """True when the snapshot was read at an offseason stop (Madden has rolled past the season it reports).

    `season.stage` is `OffSeason` at every offseason stop and `PreSeason` once the new year's rosters are in place
    (the save's calendar year has already moved on then), so only `OffSeason` means the season it reports is over.
    """
    season = snapshot.get("season") or {}
    stage = str(season.get("stage") or "").strip().lower()
    if stage == "offseason":
        return True
    week_type = str(season.get("week_type") or "").strip().lower()
    return week_type == "offseason"


def league_season_is_finished(cur, season) -> bool:
    """True when `season` is over in the database: the league has moved past it, it is in the offseason, or the
    last save load recorded an offseason stop for it.

    The offseason test delegates to `engines.gm_trade_engine.league_window` (the one definition of the league's
    window), imported lazily: the loaders sit below it in the import order. A database without a `league_state` row
    (a fresh scratch database) has no league that has moved on, so nothing is finished.
    """
    cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1")
    row = cur.fetchone()
    if row is None:
        return False
    league_season = row[0]
    if season < league_season:
        return True
    if season > league_season:
        return False
    from engines.gm_trade_engine import league_window
    return league_window(cur)[2] == "OFFSEASON" or snapshot_offseason_recorded(cur, season)


def snapshot_offseason_recorded(cur, season) -> bool:
    """True when the last save load recorded for `season` was at an offseason stop (M-4245 NEW-L2).

    A roster capture has no stage of its own, so `load_capture` asks `league_state` — which can be stuck before
    week 23, or at week 23 before its Super Bowl game row is COMPLETED, and would then reopen a finished season's
    freeze and overwrite a played row with post-rollover values. `pipeline/load_save` writes one
    `player_career_counters` row per matched player with the load's own stage (`counter_position`: OFFSEASON for an
    offseason save, PRESEASON for a preseason one, the played week in season), so this is the snapshot stage the
    capture can read: the recorded OFFSEASON row can only come from a load that reported `season` over (a
    preseason save reports the new calendar year, and the Pro Bowl records PROBOWL). A database without that table,
    or one whose loads recorded no career totals, keeps the league_state-only test.
    """
    cur.execute("SELECT to_regclass('public.player_career_counters')")
    row = cur.fetchone()
    if not row or row[0] is None:
        return False
    cur.execute("SELECT 1 FROM player_career_counters WHERE season = %s AND stage = 'OFFSEASON' LIMIT 1",
                (season,))
    return cur.fetchone() is not None


def record_offseason_stop(cur, season, report=None) -> bool:
    """Move `league_state` to its offseason week when a save load records an offseason stop for the league's current
    season (M-4257 F1). Returns True when it moved the week.

    An offseason stop reports the season that just finished and Madden has already rolled the rosters, but
    `league_state` only reached its offseason when a Super Bowl load moved it (week 23 with the game COMPLETED, or
    week 24). A capture set that skipped the Super Bowl load (week 18 straight to the offseason) left it at week 18,
    so `finished_season_sql` — the SQL half of the parked-draftee test — said the season was still being played while
    `league_season_is_finished` said it was over: the SQL rule counted the coming class, parked on the finished
    season's rows, as that season's rookies. Recording the stop here puts every reader of `league_state` (the trade
    window, the office's stages, the rookie rule) in the offseason the save is actually in.

    Only the league's own current season moves, and never back: a load for another season, or a week already in the
    offseason, leaves `league_state` alone.
    """
    from engines.gm_trade_engine import OFFSEASON_WEEK
    cur.execute("SELECT current_season, current_week FROM league_state WHERE id = 1")
    row = cur.fetchone()
    if row is None or row[0] != season or (row[1] is not None and row[1] >= OFFSEASON_WEEK):
        return False
    cur.execute("UPDATE league_state SET current_week = %s WHERE id = 1", (OFFSEASON_WEEK,))
    if report is not None:
        report["league_state"] = (f"{season} week {row[1]} -> {season} week {OFFSEASON_WEEK} "
                                  f"(offseason stop)")
    return True


def finished_season_sql(season_expr: str = "ps.season") -> str:
    """The SQL half of `league_season_is_finished`, for a query that reads a season's rows (M-4245 NEW-M1, M-4257 F1).

    `season_expr` is the season being read (for example `ps.season`). True when `league_state` has moved past it or
    is in its offseason window (`engines.gm_trade_engine.league_window`: week 23 with its Super Bowl COMPLETED, or
    week 24+). The recorded snapshot stage is not read here: `record_offseason_stop` moves `league_state` into that
    window on the load that records an offseason stop, so a query over a stored season finds the league there, and
    the two halves agree (the Python half still reads the stage as well, for a capture taken before the week moved).
    """
    from engines.gm_trade_engine import OFFSEASON_WEEK, SUPER_BOWL_WEEK
    return ("EXISTS (SELECT 1 FROM league_state ls WHERE ls.id = 1 AND ("
            f"ls.current_season > {season_expr} OR (ls.current_season = {season_expr} AND ("
            f"ls.current_week >= {OFFSEASON_WEEK} OR (ls.current_week = {SUPER_BOWL_WEEK} AND EXISTS ("
            f"SELECT 1 FROM games g WHERE g.season = {season_expr} AND g.week = {SUPER_BOWL_WEEK} "
            "AND g.status = 'COMPLETED'))))))")


def season_is_finished(cur, season, snapshot=None) -> bool:
    """True when `season`'s player_seasons row is a finished record the loaders must not overwrite (age and years
    of experience; the team and released_week stay live — M-4245 NEW-H1). `snapshot` is the save snapshot for a
    save load, None for a capture."""
    if snapshot is not None and _snapshot_season(snapshot) == season and snapshot_is_offseason(snapshot):
        return True
    return league_season_is_finished(cur, season)
