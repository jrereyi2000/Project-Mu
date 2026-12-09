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

`season_is_finished` is the one test both loaders ask before writing age, years_of_experience or team into an
existing season row:

- the snapshot being loaded is at an offseason stop for that same season, or
- the league has moved past the season, or is in its offseason.

A stretch of season that is still being played is never finished, so a trade, a capture or a re-load updates the
current season's team as before.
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
    """True when `season` is over in the database: the league has moved past it, or it is in the offseason.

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
    return league_window(cur)[2] == "OFFSEASON"


def season_is_finished(cur, season, snapshot=None) -> bool:
    """True when `season`'s player_seasons row is a finished record the loaders must not overwrite (age, years of
    experience, team). `snapshot` is the save snapshot for a save load, None for a capture."""
    if snapshot is not None and _snapshot_season(snapshot) == season and snapshot_is_offseason(snapshot):
        return True
    return league_season_is_finished(cur, season)
