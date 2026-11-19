"""Live postgame press conference API (`/api/franchise/{abbr}/press*`) and the Press Room archive
(`/api/press*`; PRESS_CONFERENCE_PLAN §2.11, PRESSER_HISTORY_PLAN §2.2, PROJECT_SPEC §3.3y, §4.6c).

JR's podium: the Game Center reads his last game's presser, opens it, lets him pick a reporter, answer (or say
"no comment"), end it, review and edit his answers, then approve. AI coaches' closed pressers are readable
through ``/history``. Shapes are fixed by ``Mu_Network/src/types/press.ts``: ``Conference.team`` and
``Conference.opponent`` are abbreviations, ``score`` is the subject's side's line ("24-17"), ``result`` is
W/L/T, and a LIVE conference may carry ``hands``.

The routers are NOT mounted here (they are mounted in ``server/api.py``: ``router`` at ``/api/franchise`` and
``archive_router`` at ``/api/press``). Errors are FastAPI ``{"detail": string}``:
400 a bad body or an unraised hand, 403 an AI-controlled team, 404 an unknown team / conference / turn, 409 a
wrong state. Every request opens its own connection (psycopg's context commits on success); the judgments and
the beat wakeup on approve run in a background thread, and the request waits only for that thread's *outcome*
(both parts are database work that starts other work) so the two flags it returns are the truth, not a constant.
Approve commits its CLOSED transition *before* it dispatches that thread (P8-09): the parts run on their own
connections, which only see CLOSED once it is committed.
"""
import os
import threading

import psycopg
from fastapi import APIRouter, HTTPException
from psycopg.rows import dict_row
from pydantic import BaseModel

from newsroom import press_room

CONN_INFO = os.environ.get("DATABASE_URL", "host=localhost dbname=madden user=postgres password=postgres")
ABBR_ALIASES = {"ARI": "AZ", "CRD": "AZ", "WSH": "WAS", "WTC": "WAS"}

router = APIRouter(prefix="/api/franchise")
archive_router = APIRouter(prefix="/api/press")   # the Press Room archive and the shareable presser page


class PressStartIn(BaseModel):
    opening: str | None = None


class PressPickIn(BaseModel):
    agent_id: str


class PressAnswerIn(BaseModel):
    turn_id: int
    answer: str | None = None
    no_comment: bool | None = None


class PressEditTurnIn(BaseModel):
    answer: str | None = None
    on_record: bool | None = None


def _connect():
    return psycopg.connect(CONN_INFO)


def team_row(cur, abbr: str) -> dict:
    """The team by abbreviation (with the project's aliases), or 404."""
    clean = (abbr or "").upper().strip()
    cur.execute("/* q:api_team */ SELECT id, abbreviation, name FROM teams WHERE abbreviation IN (%s, %s)",
                (clean, ABBR_ALIASES.get(clean, clean)))
    row = cur.fetchone()
    if not row:
        raise HTTPException(404, f"Team '{abbr}' not found")
    return {"id": row[0], "abbr": row[1], "name": row[2]}


def league_state(cur):
    cur.execute("/* q:api_league */ SELECT current_season, current_week FROM league_state WHERE id = 1")
    row = cur.fetchone()
    if not row:
        raise HTTPException(409, "league_state has no row")
    return int(row[0]), int(row[1])


def _guard(call):
    """Run a press_room lifecycle call, translating its refusals to HTTP errors."""
    try:
        return call()
    except press_room.PressRoomError as exc:
        raise HTTPException(getattr(exc, "status", 409), str(exc)) from exc


def _owned_conference(cur, abbr: str, conference_id: int):
    """The team row and the conference row; 404 when the conference is missing or belongs to another team."""
    team = team_row(cur, abbr)
    row = press_room.get_conference_row(cur, conference_id)
    if row is None or int(row.get("team_id") or 0) != int(team["id"]):
        raise HTTPException(404, f"Press conference {conference_id} not found for {team['abbr']}")
    return team, row


PRESS_EFFECTS_WAIT_S = 10.0
# The `close_effects` statuses that mean the judgments/memories/events are on: it ran them (`ok`), or an earlier
# run already did and nothing was duplicated (`already`). Any other status means they did not happen (P8-09).
EFFECTS_APPLIED_STATUSES = ("ok", "already")


class _EffectsRun:
    """One approve's two background parts and the outcome each actually reached.

    The worker thread writes a part's field only when that part ran to the end, collects a failure in `errors`, and
    sets `done` last. P8-09: the pair used to be a constant ``True, True``, so anything the thread's swallowed
    ``except`` ate still read as success in the response and in the approve notice.
    """

    def __init__(self):
        self.done = threading.Event()
        self.effects_started = False
        self.wakeup_started = False
        self.errors: list[str] = []


def _start_close_and_wakeup(conference_id: int, team: dict, season: int, week: int):
    """Run the judgments/memories/events, then the team beat wakeup, in a daemon thread.

    Returns ``(effects_started, wakeup_started, note)``. Each flag is True only when that part **ran and
    returned**: ``close_effects`` reporting ``ok`` or ``already`` (the effects applied now, or by an earlier run —
    nothing duplicated) for the judgments/memories/events, and a truthy ``maybe_start_team_wakeup`` for the beat
    (a refusal — `NEWSROOM_AUTO_LOCAL_WAKEUP` off, the week already has its Local Beat, the presser still holding
    the wakeup — is False with no note, because it is the designed answer, not a failure). `note` is None on a
    clean run, otherwise the sentence naming what failed or was still running when the request stopped waiting,
    and the same line goes to the log. A failed part still retries: the presser is already CLOSED and
    `_effects_pending_ids` re-runs the effects of a CLOSED presser whose `effects_applied` is false.

    Call this only after the presser's CLOSED transition is committed (P8-09): the parts run on their own
    connections, and under READ COMMITTED a worker dispatched on the request's open transaction reads the
    previous REVIEW row, so `close_effects` answers ``not_closed`` and the wakeup holds for a presser that is
    in fact closed.
    """
    run = _EffectsRun()

    def work():
        try:
            result = press_room.close_effects(CONN_INFO, conference_id, None)
            status = str((result.get("status") if isinstance(result, dict) else "") or "").strip().lower()
            if status in EFFECTS_APPLIED_STATUSES:
                run.effects_started = True
            else:
                # P8-09: a worker dispatched before the CLOSED commit read the previous REVIEW row and got
                # ``not_closed`` back, which the wrapper still reported as ``effects_started: true``.
                run.errors.append(f"press effects: close_effects returned {status or 'no status'!r}, "
                                  f"not applied")
        except Exception as exc:  # noqa: BLE001 - the presser is already CLOSED; effects can retry on the next run
            run.errors.append(f"press effects: {exc!r}")
        try:
            from server.api import maybe_start_team_wakeup
            # maybe_start_team_wakeup reads dict rows (it is written for server.api's dict_row pool); a default
            # tuple cursor raises TypeError here, so the wakeup never started.
            with psycopg.connect(CONN_INFO, row_factory=dict_row) as conn:
                with conn.cursor() as cur:
                    run.wakeup_started = bool(maybe_start_team_wakeup(cur, team["id"], season))
                conn.commit()
        except Exception as exc:  # noqa: BLE001 - U7 wires the wakeup; U6 alone simply skips it
            run.errors.append(f"beat wakeup: {exc!r}")
        finally:
            for error in run.errors:
                print(f"[press] {conference_id}: {error}", flush=True)
            run.done.set()

    thread = threading.Thread(target=work, name=f"press-effects-{conference_id}", daemon=True)
    thread.start()
    # The wait is bounded and the thread is a daemon: a hung database can never hold the approve request open, and
    # a part that hadn't finished is reported as such rather than claimed as started.
    if not run.done.wait(PRESS_EFFECTS_WAIT_S):
        note = f"press effects for {conference_id} still running after {PRESS_EFFECTS_WAIT_S:g}s"
        print(f"[press] {note}", flush=True)
        return False, False, note
    return run.effects_started, run.wakeup_started, ("; ".join(run.errors) or None)


# --------------------------------------------------------------------------------------------- endpoints
@router.get("/{abbr}/press")
def get_press(abbr: str):
    """The team's presser for its last game, plus the opponent's presser for the same game."""
    with _connect() as conn, conn.cursor() as cur:
        team = team_row(cur, abbr)
        season, _week = league_state(cur)
        cur.execute("/* q:api_last_game */ SELECT id, home_team_id, away_team_id FROM games "
                    "WHERE season = %s AND status = 'COMPLETED' AND (home_team_id = %s OR away_team_id = %s) "
                    "ORDER BY week DESC, id DESC LIMIT 1", (season, team["id"], team["id"]))
        game = cur.fetchone()
        if not game:
            return {"conference": None, "opponent_presser": None}
        game_id, home_id, away_id = game
        cur.execute("/* q:api_team_game_conference */ SELECT id FROM press_conferences "
                    "WHERE game_id = %s AND team_id = %s ORDER BY id LIMIT 1", (game_id, team["id"]))
        row = cur.fetchone()
        conference = press_room.build_conference(cur, row[0]) if row else None
        opponent_id = away_id if home_id == team["id"] else home_id
        cur.execute("/* q:api_team_game_conference */ SELECT id, status FROM press_conferences "
                    "WHERE game_id = %s AND team_id = %s ORDER BY id LIMIT 1", (game_id, opponent_id))
        other = cur.fetchone()
        return {"conference": conference,
                "opponent_presser": {"conference_id": other[0], "status": other[1]} if other else None}


@router.post("/{abbr}/press/{conference_id}/start")
def start_press(abbr: str, conference_id: int, body: PressStartIn | None = None):
    with _connect() as conn, conn.cursor() as cur:
        _owned_conference(cur, abbr, conference_id)
        opening = body.opening if body else None
        return _guard(lambda: press_room.start_user(cur, conference_id, opening))


@router.post("/{abbr}/press/{conference_id}/pick")
def pick_press(abbr: str, conference_id: int, body: PressPickIn):
    with _connect() as conn, conn.cursor() as cur:
        _owned_conference(cur, abbr, conference_id)
        question = _guard(lambda: press_room.pick_user(cur, conference_id, body.agent_id))
        return {"question": question}


@router.post("/{abbr}/press/{conference_id}/answer")
def answer_press(abbr: str, conference_id: int, body: PressAnswerIn):
    if (body.answer is None) == (not body.no_comment):
        raise HTTPException(400, "Send exactly one of answer or no_comment: true")
    with _connect() as conn, conn.cursor() as cur:
        _owned_conference(cur, abbr, conference_id)
        return _guard(lambda: press_room.answer_user(cur, conference_id, body.turn_id, body.answer,
                                                     bool(body.no_comment)))


@router.post("/{abbr}/press/{conference_id}/end")
def end_press(abbr: str, conference_id: int):
    with _connect() as conn, conn.cursor() as cur:
        _owned_conference(cur, abbr, conference_id)
        return _guard(lambda: press_room.end_user(cur, conference_id))


@router.put("/{abbr}/press/{conference_id}/turns/{turn_id}")
def edit_press_turn(abbr: str, conference_id: int, turn_id: int, body: PressEditTurnIn):
    with _connect() as conn, conn.cursor() as cur:
        _owned_conference(cur, abbr, conference_id)
        return _guard(lambda: press_room.edit_user(cur, conference_id, turn_id, body.answer, body.on_record))


@router.post("/{abbr}/press/{conference_id}/approve")
def approve_press(abbr: str, conference_id: int):
    with _connect() as conn, conn.cursor() as cur:
        team, row = _owned_conference(cur, abbr, conference_id)
        conference = _guard(lambda: press_room.approve(cur, conference_id))
        # P8-09: the two background parts open their own connections, and READ COMMITTED only shows them the
        # REVIEW -> CLOSED transition once it is committed. Commit first, then dispatch: before this, the worker
        # read the previous REVIEW, `close_effects` answered "not_closed", the response still said
        # effects_started, and the wakeup held for a presser that was in fact closed.
        conn.commit()
    effects_started, wakeup_started, note = _start_close_and_wakeup(
        conference_id, team, int(row.get("season") or 0), int(row.get("week") or 0))
    return {"conference": conference, "effects_started": effects_started,
            "wakeup_started": wakeup_started, "effects_note": note}


@router.get("/{abbr}/press/history")
def press_history(abbr: str, season: int | None = None, week: int | None = None):
    """Any team's CLOSED pressers for a week (defaults to the league's current season and week)."""
    with _connect() as conn, conn.cursor() as cur:
        team_row(cur, abbr)
        current_season, current_week = league_state(cur)
        s = int(season if season is not None else current_season)
        w = int(week if week is not None else current_week)
        ids = press_room.history_ids(cur, s, w)
        return {"conferences": [press_room.build_conference(cur, cid) for cid in ids]}


# ---------------------------------------------------------------------------------------- press archive
@archive_router.get("/archive")
def press_archive(season: int | None = None, week: int | None = None, team: str | None = None):
    """Every CLOSED presser of a season as a light row (no transcripts), newest week first.

    Declared before ``/{conference_id}`` on purpose: "archive" would otherwise be parsed as a conference id."""
    with _connect() as conn, conn.cursor() as cur:
        team_hit = team_row(cur, team) if team else None
        current_season, _current_week = league_state(cur)
        s = int(season if season is not None else current_season)
        conferences = press_room.archive_rows(cur, s, week, team_hit["id"] if team_hit else None)
        # `weeks` is the season's own week list, computed before the week/team filters narrow the rows: the picker
        # must keep offering every week the season pressed in, or choosing week 3 would leave week 4 unreachable
        # without a detour through "All weeks" (PRESSER_HISTORY audit F4). The unfiltered request is reused.
        season_rows = conferences if week is None and team_hit is None else press_room.archive_rows(cur, s)
        weeks = sorted({int(row["week"]) for row in season_rows if row.get("week") is not None}, reverse=True)
        return {"season": s,
                "week": int(week) if week is not None else None,
                "team": team_hit["abbr"] if team_hit else None,
                "seasons": press_room.archive_seasons(cur),
                "weeks": weeks,
                "conferences": conferences,
                "count": len(conferences)}


@archive_router.get("/{conference_id}")
def press_conference(conference_id: int):
    """One CLOSED presser as the ``Conference`` shape, with the other team's presser for the same game."""
    with _connect() as conn, conn.cursor() as cur:
        row = press_room.get_conference_row(cur, conference_id)
        if row is None or str(row.get("status") or "").upper() != "CLOSED":
            raise HTTPException(404, f"Press conference {conference_id} not found")
        conference = press_room.build_conference(cur, conference_id)
        # A published presser always has an end reason: the archive reader falls back for a hand-edited or legacy
        # row (`archive_rows`), and the detail page must not disagree with its own row for the same conference
        # (PRESSER_HISTORY audit F5). Every CLOSED write path sets one; this only covers a row that predates them.
        if conference and not conference.get("end_reason"):
            conference["end_reason"] = "SUBJECT_ENDED"
        team_id = int(row.get("team_id") or 0)
        home_id = int(row.get("home_team_id") or 0)
        other_id = row.get("away_team_id") if team_id == home_id else row.get("home_team_id")
        cur.execute("/* q:api_game_conference */ SELECT id, status FROM press_conferences "
                    "WHERE game_id = %s AND team_id = %s ORDER BY id LIMIT 1", (row.get("game_id"), other_id))
        other = cur.fetchone()
        return {"conference": conference,
                "opponent": {"conference_id": other[0], "status": other[1]} if other else None}
