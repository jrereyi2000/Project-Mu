"""The season-aware rookie rule, in one place (M-4175 defect 5, M-4205 F1, M-4206 F4, M-4222 NEW-2, M-4237).

`player_seasons.years_of_experience` is a capture-time snapshot. An offseason load (`pipeline/load_save.py`,
`pipeline/load_capture.py`) used to upsert `player_seasons` and overwrite `years_of_experience` with the coming
year's value while the league season was still the one it had just finished, so a real rookie of season S ended up
carrying exp 1 on his S row, a draftee parked on a roster row carried exp 0, and no single stored number could
decide "rookie"; the `years_of_experience = 0` test emptied the 2026 OROY/DROY pools.

Two things fix it at the source (NEW-1 Option 1, M-4237):

1. **The loaders freeze a finished season's row.** Once a season's games are over, its `player_seasons` team, age
   and years_of_experience are what that season was — never Madden's post-rollover values (`engines/season_state.py`
   decides "finished"; both loaders apply it). A season in progress still updates freely, so a trade moves the
   current season's team.
2. **`players.rookie_season` is stamped once.** The first load that records a player in a season with experience 0
   and is not a finished-season load writes that season (`stamp_rookie_season`); it is never overwritten or
   restamped. An offseason load carrying the coming draft class therefore never stamps a parked draftee.

The rule itself:

    rookie in season S  <=>  players.rookie_season = S        (stamped players)

A player recorded before the stamp existed keeps the legacy fallback, which is the neighbouring-row formula and is
also right for every row the loaders now freeze:

    rookie in season S  <=>  COALESCE(next_season.years_of_experience - 1,
                                      this_season.years_of_experience) = 0

- a real rookie after an offseason load: S exp 1, S+1 exp 1 -> 1 - 1 = 0 -> rookie;
- a real rookie in season (no S+1 row yet): exp 0 -> 0 -> rookie;
- a draftee parked on an S row (S exp 0, S+1 exp 0): 0 - 1 = -1 -> not a rookie; a stamped draftee read for a
  season before his first one reads `rookie_season > season` -> not a rookie, and his label says so;
- a second-year player (2/2): 1 -> not a rookie; a veteran (4/4): 3 -> not a rookie;
- unknown experience (NULL on both rows): NULL -> not a rookie, since nothing proves he is one.

`rookie_sql` / `rookie_join_sql` are the SQL forms: `{cur}` is this season's `player_seasons` alias (the row for
season S), `{nxt}` the alias of the LEFT JOIN that adds season S+1's row, and `{ply}` the `players` alias the stamp
is read from. The next-season join is 1:1 (`player_seasons` is unique on player_id, season), so it never
multiplies rows.
"""

# SQL fragments. Usage:
#   JOIN players p ON p.id = ps.player_id
#   LEFT JOIN player_seasons nxt ON nxt.player_id = ps.player_id AND nxt.season = ps.season + 1
#   ... WHERE <rookie_sql(cur="ps", nxt="nxt", ply="p")>
ROOKIE_JOIN_SQL = ("LEFT JOIN player_seasons {nxt} ON {nxt}.player_id = {cur}.player_id "
                   "AND {nxt}.season = {cur}.season + 1")

# The formula a player recorded before `players.rookie_season` existed still uses (and every frozen row agrees with).
LEGACY_ROOKIE_SQL = "COALESCE({nxt}.years_of_experience - 1, {cur}.years_of_experience) = 0"

# Written once by the first in-season load that records a player with experience 0 (never overwritten or restamped).
ROOKIE_STAMP_SQL = "UPDATE players SET rookie_season = %s WHERE id = %s AND rookie_season IS NULL"

# The same rule for a prompt or a tool result: prose the fact gate and the award-race tool both carry.
ROOKIE_RULE = (
    "A player is a rookie in a season when that season is his first in the league. Mu stamps that season once on "
    "the player (rookie_season) and a finished season's experience is frozen after its games, so read the status "
    "word or the rookie label rather than a single stored years_of_experience: a stored 1 can be a real rookie of "
    "an older season and a stored 0 can be a drafted player parked on a roster row "
    "(rookie <=> the player's rookie_season is this season, else COALESCE(next season's years_of_experience - 1, "
    "this season's years_of_experience) = 0).")


def rookie_join_sql(cur: str = "ps", nxt: str = "nxt") -> str:
    """The LEFT JOIN that adds season S+1's row for the rule (`cur`/`nxt` are table aliases)."""
    return ROOKIE_JOIN_SQL.format(cur=cur, nxt=nxt)


def rookie_sql(cur: str = "ps", nxt: str = "nxt", ply: str = "p") -> str:
    """The rookie predicate: the player's stamp when he has one, else the neighbouring-row fallback.

    `cur` is this season's `player_seasons` alias, `nxt` the next season's and `ply` the joined `players` alias.
    """
    return (f"COALESCE({ply}.rookie_season = {cur}.season, "
            + LEGACY_ROOKIE_SQL.format(cur=cur, nxt=nxt) + ")")


def stamp_rookie_season(cur, player_id, season, years_of_experience, *, finished: bool) -> bool:
    """Record `season` as the player's first league season, once. Returns True when a stamp was written.

    Only a load that is not a finished-season load may stamp (`finished` is the loader's own
    `engines.season_state.season_is_finished`): an offseason load carries the coming draft class at experience 0 on
    the season that just ended, and stamping it would call a parked draftee that season's rookie. A player already
    stamped keeps his first season.
    """
    if finished or years_of_experience != 0 or season is None:
        return False
    cur.execute(ROOKIE_STAMP_SQL, (season, player_id))
    return cur.rowcount == 1


def league_seasons(this_exp, next_exp, rookie_season=None, season=None):
    """Completed league seasons before season S, by the shared rule: 0 means a rookie in S.

    Negative means the player had not entered the league in S (an incoming draftee). `rookie_season` and `season`
    are the stamp and the season being read; without them (a player recorded before the stamp) the neighbour rows
    decide.
    """
    if rookie_season is not None and season is not None:
        return season - rookie_season
    if next_exp is not None:
        return next_exp - 1
    return this_exp


def is_rookie(this_exp, next_exp, rookie_season=None, season=None) -> bool:
    """True when season S is the player's first league season (the Python twin of `rookie_sql`)."""
    return league_seasons(this_exp, next_exp, rookie_season, season) == 0


def experience_label(this_exp, next_exp, rookie_season=None, season=None) -> str:
    """The status word for a tool result: 'rookie', 'second-year', 'veteran (n seasons in the league)',
    'not yet in the league this season (incoming draftee)' or 'experience unknown' — his seasons in the league
    counting the one being played. Exactly one of these words starts with 'rookie', and only when `is_rookie` is
    True (M-4235 NEW-C1: a negative count is a draftee parked on a roster row, never a rookie)."""
    n = league_seasons(this_exp, next_exp, rookie_season, season)
    if n is None:
        return "experience unknown"
    if n < 0:
        return "not yet in the league this season (incoming draftee)"
    if n == 0:
        return "rookie (first league season)"
    if n == 1:
        return "second-year"
    return f"veteran ({n + 1} seasons in the league)"
