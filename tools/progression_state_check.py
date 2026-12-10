"""Report the players whose progression state is behind the season, read-only.

    python3 -m tools.progression_state_check --db madden_tune_p5loopd [--season 2028] [--json]

A weekly progression plan develops the save's whole roster, and `prepare_pass` refuses the plan when any one
of those players' `progression_player_state.application_season` is not the season being planned — behind it,
or ahead of it. That is correct — the weekly pass must not invent a player's annual targets — but one player
then refuses the season for everyone, so the plan names them all and this command says what to do about each.

The known shape (M-3285, 2026-12-01, `madden_tune_p5loopd` 2028): a veteran is out of the save at the
offseason stop, so the offseason pass never reconciles him, and in the new league year Madden gives his
PresentationId to a different, much younger player — while `players`, matched on the pgid, still holds the
veteran's row and his stored state. Each row here carries the evidence: his stored seasons' age and position,
and whether the age goes backwards between two of them, which one person's never does.

A state two or more seasons behind is caught up by the offseason pass itself since M-4344 NEW-1: an in-save
straggler gets a zero-development receipt that only moves his authoritative season forward, so this report
should be empty (or name only a player who entered the save after that pass) after an offseason stop. The one
in-save case it keeps naming is a player the save carries with no ratings at all: the pass cannot align or
catch up what it cannot rate, so it names him in `stale_skipped` and leaves him for a person or a later save.

`player_seasons` alone cannot say who blocks a plan: the plan refuses on the players in its own save snapshot,
so a row this command calls in season (the database has a `player_seasons` row for that season) need not be in
the save at all. It therefore counts every player whose state is not the season and can only **over**-count
against the plan, never miss one (M-3292 LOW-4).

Read-only: the connection is opened read-only and nothing is written. It refuses `madden_2036` (and the
server's own maintenance databases), and it never reads `DATABASE_URL`.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Iterable, Mapping, Sequence

from engines import progression_state as state

REFUSED_DATABASES = ("madden_2036", "postgres", "template0", "template1")
DEFAULT_DSN = "host=localhost dbname={db} user=postgres password=postgres"
EXIT_STALE = 3                      # a script can gate on "some player needs reconciling"
EXIT_USAGE = 2

HEADER = ("player_id", "pgid", "name", "state_at", "authoritative", "seasons", "evidence")


def reused_pgid(seasons: Sequence[Mapping[str, Any]]) -> tuple[bool, str]:
    """(is the pgid reused, the evidence) from a player's stored seasons, oldest first.

    A person never gets younger, so an age that falls from one stored season to a later one cannot be the
    same person: that is a PresentationId Madden recycled. Ages that are equal or rising say nothing, and a
    season with no age cannot answer — both are reported as not reused rather than guessed.
    """
    dated = [(row.get("season"), row.get("age")) for row in seasons if row.get("age") is not None]
    for (season, age), (next_season, next_age) in zip(dated, dated[1:]):
        if next_age < age:
            return True, f"age {age} in {season} falls to {next_age} in {next_season}"
    if not dated:
        return False, "no stored age"
    return False, "age never falls"


def describe_seasons(seasons: Sequence[Mapping[str, Any]]) -> str:
    """`2026 34 HB 71; 2027 22 QB 12` — each stored season's age, position and OVR."""
    parts = []
    for row in seasons:
        bits = [str(row.get("season"))]
        bits += [str(row[key]) for key in ("age", "position", "overall_rating") if row.get(key) is not None]
        parts.append(" ".join(bits))
    return "; ".join(parts) or "-"


def report_rows(players: Iterable[Mapping[str, Any]], application_season: int) -> list[dict]:
    """Shape the query's rows into the command's report, classifying each player off the season.

    `players` is `[{player_id, pgid, name, application_season, in_season, seasons: [{season, age, position,
    overall_rating}]}]`, seasons oldest first. A player whose state is not `application_season` — behind it or
    ahead of it — is returned (M-3292 LOW-4).
    """
    out = []
    for player in players:
        if int(player["application_season"]) == int(application_season):
            continue
        reused, why = reused_pgid(player.get("seasons") or [])
        out.append({"player_id": player["player_id"], "pgid": player.get("pgid"),
                    "name": player.get("name"), "state_at": player["application_season"],
                    "authoritative": application_season,
                    "in_save": bool(player.get("in_season")),
                    "seasons": describe_seasons(player.get("seasons") or []),
                    "reused_pgid": reused,
                    "evidence": ("pgid reused: " + why) if reused else why})
    return sorted(out, key=lambda row: (not row["in_save"], row["player_id"]))


def summary_lines(rows: Sequence[Mapping[str, Any]], *, database: str, season: int,
                  tracked: int | None = None, total: int | None = None) -> list[str]:
    """The command's text output: one table row per stale player and one closing line."""
    head = f"progression_state_check: {database} — authoritative season {season}"
    if tracked is not None:
        head += f", {tracked} player(s) with state"
    lines = [head]
    if not rows:
        lines.append("no player's state is off the season")
        return lines
    header = ("player_id", "pgid", "name", "state_at", "authoritative", "seasons", "evidence")
    widths = {name: max(len(name), *(len(str(row.get(name, ""))) for row in rows)) for name in header}
    lines.append("  ".join(name.ljust(widths[name]) for name in header))
    for row in rows:
        lines.append("  ".join(str(row.get(name, "")).ljust(widths[name]) for name in header))
    blocking = [row for row in rows if row.get("in_save")]
    reused = sum(1 for row in blocking if row.get("reused_pgid"))
    if total is not None and total > len(rows):
        lines.append(f"(showing the {len(rows)} in season {season}; {total - len(rows)} more are off it but "
                     f"have no row in it — pass --all to see every one)")
    if blocking:
        lines.append(f"{len(blocking)} player(s) in season {season} are not reconciled to it ({reused} with a "
                     f"reused pgid), and a weekly plan for {season} refuses while any of them is: reconcile "
                     f"each one's state to {season} first (the {season - 1}->{season} offseason reconciles a "
                     f"state at {season - 1}, and files a zero-development catch-up receipt for an in-save "
                     f"player two or more seasons behind) (M-3285, M-4344 NEW-1)")
    else:
        lines.append(f"none of the {len(rows)} player(s) off season {season} is in it, so no weekly plan for "
                     f"{season} is blocked by them")
    return lines


# ------------------------------------------------------------------------------- database


def _connect(dsn: str):
    import psycopg                                    # lazy: the pure helpers never need a driver
    conn = psycopg.connect(dsn)
    if conn.info.dbname in REFUSED_DATABASES:
        conn.close()
        raise SystemExit(f"progression_state_check: refusing database {conn.info.dbname!r}")
    try:
        conn.read_only = True
    except Exception:                                 # noqa: BLE001 - an older driver: the rollback below covers it
        pass
    return conn


def _authoritative_season(cur, given: int | None) -> int:
    if given is not None:
        return int(given)
    # Each attempt gets its own savepoint: a failed statement aborts the transaction, and without the
    # rollback the fallback query could never run — it raised InFailedSqlTransaction, the exception was
    # swallowed, and "no season to check" was the only possible answer (M-3292 LOW-3).
    for sql in ("SELECT max(season) FROM player_seasons",
                "SELECT max(application_season) + 1 FROM progression_player_state"):
        cur.execute("SAVEPOINT progression_season_probe")
        try:
            cur.execute(sql)
            value = cur.fetchone()[0]
        except Exception:                             # noqa: BLE001 - a schema without the table
            cur.execute("ROLLBACK TO SAVEPOINT progression_season_probe")
            continue
        cur.execute("RELEASE SAVEPOINT progression_season_probe")
        if value is not None:
            return int(value)
    raise SystemExit("progression_state_check: no season to check; pass --season")


def _rows(cur, season: int) -> tuple[list[dict], int]:
    """(players whose state is not the season, count of players with state), 3 queries."""
    cur.execute("SELECT count(*) FROM progression_player_state")
    tracked = int(cur.fetchone()[0])
    cur.execute("SELECT player_id, application_season FROM progression_player_state "
                f"WHERE {state.STALE_STATE_CONDITION} ORDER BY player_id", (season,))
    stale = {int(pid): int(state_at) for pid, state_at in cur.fetchall()}
    if not stale:
        return [], tracked
    ids = sorted(stale)
    holes = ", ".join(["%s"] * len(ids))
    cur.execute("SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'players' AND table_schema = current_schema() "
                "AND column_name IN ('madden_pgid', 'player_name', 'full_name')")
    have = {name for (name,) in cur.fetchall()}
    names: dict[int, tuple] = {}
    if have & {"madden_pgid", "player_name", "full_name"}:
        name = ("COALESCE(full_name, player_name)" if {"full_name", "player_name"} <= have
                else "full_name" if "full_name" in have else "player_name" if "player_name" in have else "NULL")
        pgid = "madden_pgid" if "madden_pgid" in have else "NULL"
        cur.execute(f"SELECT id, {pgid}, {name} FROM players WHERE id IN ({holes})", tuple(ids))
        names = {int(pid): (pg, nm) for pid, pg, nm in cur.fetchall()}
    cur.execute("SELECT player_id, season, age, position, overall_rating FROM player_seasons "
                f"WHERE player_id IN ({holes}) ORDER BY player_id, season", tuple(ids))
    seasons: dict[int, list[dict]] = {}
    for pid, row_season, age, position, overall in cur.fetchall():
        seasons.setdefault(int(pid), []).append({"season": row_season, "age": age, "position": position,
                                                 "overall_rating": overall})
    players = []
    for pid, state_at in stale.items():
        pgid, name = names.get(pid, (None, None))
        rows = seasons.get(pid, [])
        players.append({"player_id": pid, "pgid": pgid, "name": name, "application_season": state_at,
                        "in_season": any(row["season"] == season for row in rows), "seasons": rows})
    return players, tracked


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--db", help="database name on the local server (postgres/postgres)")
    target.add_argument("--dsn", help="an explicit DSN; never DATABASE_URL")
    parser.add_argument("--season", type=int, help="the season the plan will develop "
                                                   "(default: the newest player_seasons season)")
    parser.add_argument("--all", action="store_true",
                        help="show every player off the season, not only those in it")
    parser.add_argument("--json", action="store_true", help="machine-readable report on stdout")
    args = parser.parse_args(argv)

    dsn = args.dsn or DEFAULT_DSN.format(db=args.db)
    database = args.db or (dsn.split("dbname=")[-1].split()[0] if "dbname=" in dsn else dsn)
    conn = _connect(dsn)
    try:
        with conn.cursor() as cur:
            season = _authoritative_season(cur, args.season)
            players, tracked = _rows(cur, season)
        conn.rollback()                                # read-only, but never leave a snapshot open
    finally:
        conn.close()
    rows = report_rows(players, season)
    shown = rows if args.all else [row for row in rows if row["in_save"]]
    if args.json:
        print(json.dumps({"database": database, "season": season, "tracked": tracked,
                          "stale": rows, "blocking": sum(1 for row in rows if row["in_save"])},
                         indent=1, sort_keys=True))
    else:
        for line in summary_lines(shown, database=database, season=season, tracked=tracked,
                                  total=len(rows)):
            print(line)
    return EXIT_STALE if any(row["in_save"] for row in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
