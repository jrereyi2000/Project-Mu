"""The season-aware rookie rule, in one place (M-4175 defect 5, M-4205 F1, M-4206 F4).

`player_seasons.years_of_experience` is a capture-time snapshot, and an offseason load
(`pipeline/load_save.py`, `pipeline/load_capture.py`) upserts `player_seasons` on (player_id, season) and
overwrites `years_of_experience` with next year's value while the league season is still the season it just
finished. So on a post-offseason database a real rookie of season S carries exp 1 on his S row (an in-season
database carries exp 0), and a draftee parked on a roster row carries exp 0 — no single stored number can
decide "rookie", and the `years_of_experience = 0` test emptied the 2026 OROY/DROY pools.

One rule, shared by the award candidates (`engines/award_candidates.py` `LINE_SQL`), the newsroom's award
race (`newsroom/db_tools.py`), the Agent Wire rookie topic (`newsroom/social_desk.py` `rookies()`) and the
fact gate's status-word rubric (`newsroom/fact_gate.py`), so they can never drift:

    rookie in season S  <=>  COALESCE(next_season.years_of_experience - 1,
                                      this_season.years_of_experience) = 0

- a real rookie after an offseason load: S exp 1, S+1 exp 1 -> 1 - 1 = 0 -> rookie;
- a real rookie in season (no S+1 row yet): exp 0 -> 0 -> rookie;
- a draftee parked on an S row (S exp 0, S+1 exp 0): 0 - 1 = -1 -> not a rookie;
- a second-year player (2/2): 1 -> not a rookie; a veteran (4/4): 3 -> not a rookie;
- unknown experience (NULL on both rows): NULL -> not a rookie, since nothing proves he is one.

`ROOKIE_SQL` / `ROOKIE_JOIN_SQL` are format templates: `{cur}` is this season's `player_seasons` alias (the
row for season S) and `{nxt}` the alias of the LEFT JOIN that adds season S+1's row; the join is 1:1
(`player_seasons` is unique on player_id, season), so it never multiplies rows.
"""

# SQL fragments. Usage:
#   LEFT JOIN player_seasons nxt ON nxt.player_id = ps.player_id AND nxt.season = ps.season + 1
#   ... WHERE <ROOKIE_SQL with cur="ps", nxt="nxt">
ROOKIE_SQL = "COALESCE({nxt}.years_of_experience - 1, {cur}.years_of_experience) = 0"
ROOKIE_JOIN_SQL = ("LEFT JOIN player_seasons {nxt} ON {nxt}.player_id = {cur}.player_id "
                   "AND {nxt}.season = {cur}.season + 1")

# The same rule for a prompt or a tool result: prose the fact gate and the award-race tool both carry.
ROOKIE_RULE = (
    "A player is a rookie in a season when that season is his first in the league. The league's season rows "
    "can be advanced by an offseason load, so a stored years_of_experience of 1 can be a rookie and a stored "
    "0 can be a draftee parked on a roster row: decide a status word from the evidence's own rookie label or "
    "the neighbouring season's row, never from one stored number alone "
    "(rookie <=> COALESCE(next season's years_of_experience - 1, this season's years_of_experience) = 0).")


def league_seasons(this_exp, next_exp):
    """Completed league seasons before season S, by the shared rule: 0 means a rookie in S."""
    if next_exp is not None:
        return next_exp - 1
    return this_exp


def is_rookie(this_exp, next_exp) -> bool:
    """True when season S is the player's first league season (the Python twin of ROOKIE_SQL)."""
    return league_seasons(this_exp, next_exp) == 0


def experience_label(this_exp, next_exp) -> str:
    """The status word for a tool result: 'rookie', 'second-year', 'veteran (n seasons in the league)', or
    'experience unknown' — his seasons in the league counting the one being played."""
    n = league_seasons(this_exp, next_exp)
    if n is None:
        return "experience unknown"
    if n <= 0:
        return "rookie (first league season)"
    if n == 1:
        return "second-year"
    return f"veteran ({n + 1} seasons in the league)"
