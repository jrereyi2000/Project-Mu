"""Combine position tryouts: the COMBINE scouting event and the board move
(docs/done/POSITION_TRYOUTS_PLAN.md §2.2-§2.3; PROJECT_SPEC §3.3g).

The rule lives in engines/position_tryouts.py. This module reads a draft class from the real schema
(draft_prospects, the scouting tables and player_attributes as a fallback for a linked player; `players.dev_trait`
is not read, F1), plans the tryout candidates, and records each tryout as one `scout_events` row:

  kind = 'COMBINE', step = the class's combine step (24; see combine_step), payload =
  {from_position, to_position, team_id, _ovr_before, _ovr_after, _reason, _thresholds, _pgid, _player_type}.

The hidden payload keys (`_` prefix) are stripped by engines.scouting_read; the public payload carries only the
positions and the team (F8). With apply=True it also writes the board move: draft_prospects.position / ovr /
archetype to the new position and grade, the hidden scout_prospects true value and inputs to the new grade, then
scouting_engine._rerank to recompute true_rank (D3), and the event's hidden impact (the true-rank change, F10).
Before the first insert it brings the class up to the combine step (`ensure_combine_step`, F2). The rows are the
idempotency guard: a prospect with an existing COMBINE tryout event is skipped, so a second run writes nothing.
It writes no table other than scout_events, draft_prospects, scout_prospects and (through ensure_combine_step) the
scouting engine's own step rows, never commits or rolls back the caller's transaction.

The key at first sight (F5, option a) is kept: `_read_rows`, `prospect_ids` and `scouting_engine` resolve a known
pgid to its stored alias instead of deriving a new one from a moved position. `stored_tryouts` and
`reapply_stored` let the COMBINE stage compare the stored tryouts against the save snapshot on every run and
re-apply a stored move to a reverted board (F4, F6, D7).
"""
import json
import logging
import sqlite3

from engines import ovr_weights
from engines import position_tryouts as pt
from engines import scouting_engine as se
from engines import scouting_value as sv

# league_office.STAGE_WEEKS maps the COMBINE stage to league-state week 27. scouting_engine.step_for uses
# `23 + stage` whenever an offseason stage is given, and its own combine phase is step 24 (scouting_events.PHASES
# COMBINE = range(24, 25), scouting_interviews.COMBINE_STEP = 24). Stage 1 is the engine offseason stage whose
# stored step is 24; passing Madden's CurrentOffseasonStage 4 (`OFFSEASON_STOPS` (5, 4) Combine) would yield 27,
# the draft step (STEP_DRAFT), and no stage at all clamps week 27 to 23 (OFFSEASON_BASE).
LEAGUE_COMBINE_WEEK = 27
COMBINE_SCOUTING_STAGE = 1
DEFAULT_FAMILY = "cb_s"
SAFETY_POSITIONS = ("S", "SS", "FS")

log_mod = logging.getLogger(__name__)


# ------------------------------------------------------------------ helpers ----
def _is_sqlite(cur):
    return isinstance(cur, sqlite3.Cursor) or type(cur).__module__.split(".")[0] in ("sqlite3", "_sqlite3")


def _ph(cur):
    """`?` for a sqlite cursor (tests), `%s` for psycopg (the database)."""
    return "?" if _is_sqlite(cur) else "%s"


def _json(value):
    if isinstance(value, (str, bytes, bytearray)):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _table_exists(cur, name):
    """Whether an optional table exists, without running the query that reads it (F13: a renamed column must
    raise, never be hidden as an empty table)."""
    if _is_sqlite(cur):
        cur.execute("SELECT count(*) FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?", (name,))
        return bool(cur.fetchone()[0])
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (name,))
    row = cur.fetchone()
    if row is None:                 # a minimal fake cursor that did not answer the catalog query (tests)
        return True
    return bool(row[0])


def tables_installed(cur):
    """The scouting tables a tryout needs exist (the scouting migration is applied)."""
    return all(_table_exists(cur, table) for table in ("scout_events", "scout_runs", "scout_prospects"))


def _to_word(position):
    return "safety" if str(position or "").upper() in SAFETY_POSITIONS else str(position or "").lower()


def _archetype_word(player_type):
    """'S_Zone' -> 'Zone', 'CB_MantoMan' -> 'Man To Man', the same words pipeline.load_save.archetype stores
    in draft_prospects.archetype (F19)."""
    from pipeline.load_save import archetype as load_archetype
    return load_archetype(player_type)


def _rerank(cur, draft_season):
    """Re-rank the class with engines.scouting_engine._rerank. The engine's SQL uses Postgres UPDATE ... FROM and
    %s placeholders; on the sqlite test fixture run the same row_number ordering in sqlite syntax."""
    if not _is_sqlite(cur):
        se._rerank(cur, draft_season)
        return
    ph = _ph(cur)
    cur.execute(
        f"""UPDATE scout_prospects
            SET true_rank = (
                SELECT r.rk FROM (
                    SELECT id, row_number() OVER (ORDER BY true_value DESC, prospect_key) AS rk
                    FROM scout_prospects
                    WHERE draft_season = {ph} AND status <> 'WITHDRAWN') r
                WHERE r.id = scout_prospects.id)
            WHERE draft_season = {ph} AND status <> 'WITHDRAWN'""",
        (draft_season, draft_season))


def ensure_combine_step(cur, draft_season, step, log=None):
    """Bring the class up to the combine scouting step before recording a tryout, so scout_events' FK to
    scout_runs(draft_season, step) holds (F2). A class with no scouting rows is initialized at the combine step;
    one with earlier steps caught up in order. Never inserts a bare scout_runs row: run() would then treat the
    step as stored and the combine would never be generated. Sqlite fixtures already carry the step row; a
    database without the scouting migration is left alone (the caller skips tryouts)."""
    if _is_sqlite(cur):
        return True
    if not tables_installed(cur):
        return False
    say = log if log is not None else (lambda *a: None)
    stored = se.stored_steps(cur, draft_season)
    if step in stored:
        return True
    cur.execute(f"SELECT count(*) FROM scout_prospects WHERE draft_season = {_ph(cur)}", (draft_season,))
    if not cur.fetchone()[0]:
        se.init(cur, draft_season, step=step, log=say)
    se.catch_up(cur, draft_season, step, log=say, extras=se.default_extras)
    return True


# -------------------------------------------------------------------- rows ----
def _read_rows(cur, draft_season):
    """The class's row dicts in engines.position_tryouts shape, read-only. Real schema: draft_prospects left
    joined to players only for a linked player's PGID, the hidden ratings from scout_prospect_ratings and the
    permanent alias from scout_prospect_ids/scout_prospects; `players.dev_trait` is never read (F1; the trait is
    on player_seasons) and the pgid comes from the scouting tables when player_id is NULL (F3). A known pgid keeps
    its stored prospect_key alias (F5 option a); a moved board row resolves back to the key it had at first sight."""
    ph = _ph(cur)
    cur.execute(f"""SELECT d.id, d.full_name, d.position, d.projected_pick, d.ovr, d.height_in, d.weight,
                           d.age, d.player_id, p.madden_pgid
                    FROM draft_prospects d LEFT JOIN players p ON p.id = d.player_id
                    WHERE d.draft_season = {ph}
                    ORDER BY d.id""", (draft_season,))
    prospects = cur.fetchall()

    ratings_by_key, ratings_by_pgid, pgid_by_key = {}, {}, {}
    if _table_exists(cur, "scout_prospect_ratings"):
        cur.execute(f"SELECT prospect_key, pgid, ratings FROM scout_prospect_ratings WHERE draft_season = {ph}",
                    (draft_season,))
        for key, pgid, ratings in cur.fetchall():
            parsed = _json(ratings)
            if key and pgid is not None:
                pgid_by_key.setdefault(key, int(pgid))
            if isinstance(parsed, dict) and parsed:
                if key:
                    ratings_by_key.setdefault(key, parsed)
                if pgid is not None:
                    ratings_by_pgid[int(pgid)] = parsed

    key_by_pgid, ids_pgid_by_key = {}, {}
    if _table_exists(cur, "scout_prospect_ids"):
        cur.execute(f"SELECT prospect_key, pgid, key_history FROM scout_prospect_ids WHERE draft_season = {ph}",
                    (draft_season,))
        for key, pgid, history in cur.fetchall():
            if key and pgid is not None:
                ids_pgid_by_key.setdefault(key, int(pgid))
                key_by_pgid[int(pgid)] = key
            for old in (_json(history) or []):
                if isinstance(old, dict) and old.get("prospect_key") and pgid is not None:
                    ids_pgid_by_key.setdefault(old["prospect_key"], int(pgid))

    stored_key_by_board_id = {}
    if _table_exists(cur, "scout_prospects"):
        cur.execute(f"""SELECT prospect_id, prospect_key FROM scout_prospects
                        WHERE draft_season = {ph} AND prospect_id IS NOT NULL""", (draft_season,))
        for prospect_id, key in cur.fetchall():
            stored_key_by_board_id.setdefault(prospect_id, key)

    tryout_key_by_name = {}
    if _table_exists(cur, "scout_events"):
        cur.execute(f"SELECT prospect_key, payload FROM scout_events WHERE draft_season = {ph} AND kind = 'COMBINE'",
                    (draft_season,))
        for key, payload in cur.fetchall():
            parsed = _json(payload) or {}
            if isinstance(parsed, dict) and ("from_position" in parsed or "to_position" in parsed):
                parts = str(key or "").split(":")
                if len(parts) >= 3:
                    tryout_key_by_name.setdefault(parts[1], set()).add(key)

    player_ids = sorted({r[8] for r in prospects if r[8] is not None})
    attr_ratings, attr_ovr = {}, {}
    if player_ids and _table_exists(cur, "player_attributes"):
        marks = ",".join(ph for _ in player_ids)
        cur.execute(f"""SELECT player_id, ratings, overall_rating FROM player_attributes
                        WHERE player_id IN ({marks}) ORDER BY season DESC, id DESC""", tuple(player_ids))
        for pid, ratings, overall in cur.fetchall():
            if pid not in attr_ratings:
                parsed = _json(ratings)
                if isinstance(parsed, dict) and parsed:
                    attr_ratings[pid] = parsed
            if pid not in attr_ovr and overall is not None:
                attr_ovr[pid] = overall

    seen, out = {}, []
    for (_id, name, position, pick, ovr, height, weight, age, player_id, madden_pgid) in prospects:
        derived = sv.prospect_key(draft_season, name, position) if name and position else None
        key = stored_key_by_board_id.get(_id)
        if not key and derived:
            nm = sv.name_key(name)
            hits = tryout_key_by_name.get(nm) or set()
            if len(hits) == 1 and derived not in ratings_by_key and derived not in ids_pgid_by_key:
                key = next(iter(hits))
            elif madden_pgid is not None:
                key = ids_pgid_by_key.get(int(madden_pgid)) or key_by_pgid.get(int(madden_pgid))
        if not key:
            key = derived
        if key:
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                key = f"{key}:{seen[key]}"
        if madden_pgid is None and key:
            madden_pgid = ids_pgid_by_key.get(key) or pgid_by_key.get(key)
        pgid = int(madden_pgid) if madden_pgid is not None else None
        ratings = ratings_by_key.get(key) if key else None
        if ratings is None and pgid is not None:
            ratings = ratings_by_pgid.get(pgid)
        if ratings is None and player_id is not None:
            ratings = attr_ratings.get(player_id)
        if ovr is None and player_id is not None:
            ovr = attr_ovr.get(player_id)
        out.append({
            "id": _id,
            "name": name,
            "full_name": name,
            "position": position,
            "pick": pick,
            "ovr": ovr,
            "dev_trait": None,
            "height": height,
            "weight": weight,
            "age": age,
            "ratings": ratings,
            "prospect_key": key,
            "pgid": pgid,
            "draft_season": draft_season,
        })
    corners = [r for r in out if str(r.get("position") or "").upper() == "CB"]
    if corners and not any(r.get("ratings") for r in corners):
        log_mod.warning("combine tryouts: class %s has %d CB(s) but none carries hidden ratings "
                        "(scout_prospect_ratings)", draft_season, len(corners))
    return out


def _team_needs(cur, draft_season):
    """{group: team_id} of the team with the largest need at each position group from gm_team_seasons, the model
    output of engines.gm_direction (its slot model / positional_needs). {} when the table or rows are absent."""
    ph = _ph(cur)
    if not _table_exists(cur, "gm_team_seasons"):
        return {}
    cur.execute(f"SELECT team_id, needs FROM gm_team_seasons WHERE season = {ph}", (draft_season - 1,))
    rows = cur.fetchall()
    best = {}
    for team_id, needs in rows:
        needs = _json(needs) or []
        if not isinstance(needs, list):
            continue
        for need in needs:
            if not isinstance(need, dict):
                continue
            group = need.get("group")
            try:
                score = float(need.get("score"))
            except (TypeError, ValueError):
                continue
            if not group or score <= 0:
                continue
            have = best.get(group)
            if have is None or score > have[1] or (score == have[1] and team_id < have[0]):
                best[group] = (team_id, score)
    return {group: team_id for group, (team_id, _score) in best.items()}


def _destination_group(position):
    from engines.gm_direction import position_group
    return position_group(position)


def _is_tryout_payload(payload):
    parsed = _json(payload) if payload else {}
    return isinstance(parsed, dict) and ("from_position" in parsed or "to_position" in parsed)


def _existing_combine_events(cur, draft_season):
    """(tryout_keys, used_seqs): prospects with an existing COMBINE tryout event (a COMBINE event whose payload
    carries from_position / to_position), and { (prospect_key, step): {seq, ...} } for every COMBINE event so a new
    row never collides with the engine's own combine event at seq 0."""
    ph = _ph(cur)
    cur.execute(f"""SELECT prospect_key, step, seq, payload FROM scout_events
                    WHERE draft_season = {ph} AND kind = 'COMBINE'""", (draft_season,))
    tryouts, used = set(), {}
    for key, ev_step, seq, payload in cur.fetchall():
        if _is_tryout_payload(payload):
            tryouts.add(key)
        used.setdefault((key, ev_step), set()).add(int(seq))
    return tryouts, used


def stored_tryouts(cur, draft_season):
    """The class's stored combine tryout events, oldest first: [{prospect_key, step, seq, team_id, payload,
    headline, blurb, impact}]."""
    ph = _ph(cur)
    cur.execute(f"""SELECT prospect_key, step, seq, team_id, payload, headline, blurb, impact
                    FROM scout_events WHERE draft_season = {ph} AND kind = 'COMBINE'
                    ORDER BY step, prospect_key, seq""", (draft_season,))
    out = []
    for key, step, seq, team_id, payload, headline, blurb, impact in cur.fetchall():
        if not _is_tryout_payload(payload):
            continue
        out.append({"prospect_key": key, "step": step, "seq": seq, "team_id": team_id,
                    "payload": _json(payload) or {}, "headline": headline, "blurb": blurb, "impact": impact})
    return out


def _next_seq(used):
    """The first unused seq starting at 0."""
    seq = 0
    while seq in used:
        seq += 1
    return seq


def _find_row(candidate, rows):
    """The draft_prospects row dict a candidate move applies to: by prospect_key, then pgid, then name+position."""
    key = candidate.get("prospect_key")
    if key:
        for row in rows:
            if row.get("prospect_key") == key:
                return row
    pgid = candidate.get("pgid")
    if pgid is not None:
        for row in rows:
            if row.get("pgid") is not None and str(row["pgid"]) == str(pgid):
                return row
    name = candidate.get("name")
    from_pos = str(candidate.get("from_position") or "").upper()
    if name:
        for row in rows:
            if (row.get("name") or row.get("full_name")) == name and \
                    str(row.get("position") or "").upper() == from_pos:
                return row
    return None


def _find_row_for_event(event, rows):
    """The board row an existing tryout event belongs to: its prospect_key, else the name carried in the key."""
    key = event.get("prospect_key")
    for row in rows:
        if row.get("prospect_key") == key:
            return row
    parts = str(key or "").split(":")
    if len(parts) >= 3:
        name_key = parts[1]
        for row in rows:
            if sv.name_key(row.get("name") or row.get("full_name")) == name_key:
                return row
    return None


def moves_from_stored(cur, draft_season, events=None, rows=None):
    """The stored tryout events as candidate-shaped moves (with the prospect's pgid, ratings and stored hidden
    fields), so the COMBINE stage can rebuild their save edits and re-apply their board move (F4/F6)."""
    if events is None:
        events = stored_tryouts(cur, draft_season)
    if rows is None:
        rows = _read_rows(cur, draft_season)
    moves = []
    for event in events:
        payload = event.get("payload") or {}
        key = event.get("prospect_key")
        row = _find_row_for_event(event, rows)
        parts = str(key or "").split(":")
        fallback_name = parts[1] if len(parts) >= 3 else None
        pgid = payload.get("_pgid") if payload.get("_pgid") is not None else payload.get("pgid")
        if pgid is None and row is not None:
            pgid = row.get("pgid")
        if pgid is None:
            # last resort: the scouting tables keyed by the stored alias
            ph = _ph(cur)
            if _table_exists(cur, "scout_prospect_ids"):
                cur.execute(f"SELECT pgid FROM scout_prospect_ids WHERE draft_season = {ph} "
                            f"AND prospect_key = {ph}", (draft_season, key))
                found = cur.fetchone()
                if found and found[0] is not None:
                    pgid = found[0]
            if pgid is None and _table_exists(cur, "scout_prospect_ratings"):
                cur.execute(f"SELECT pgid FROM scout_prospect_ratings WHERE draft_season = {ph} "
                            f"AND prospect_key = {ph}", (draft_season, key))
                found = cur.fetchone()
                if found and found[0] is not None:
                    pgid = found[0]
        if pgid is not None and not isinstance(pgid, (int, str)):
            pgid = int(pgid)
        elif isinstance(pgid, str) and pgid.isdigit():
            pgid = int(pgid)
        move = {
            "name": (row.get("name") if row is not None else None) or fallback_name,
            "prospect_key": key,
            "pgid": int(pgid) if pgid is not None and not isinstance(pgid, bool) else pgid,
            "from_position": payload.get("from_position"),
            "to_position": payload.get("to_position"),
            "ovr_before": payload.get("_ovr_before", payload.get("ovr_before")),
            "ovr_after": payload.get("_ovr_after", payload.get("ovr_after")),
            "ratings": row.get("ratings") if row is not None else None,
        }
        player_type = payload.get("_player_type")
        if player_type:
            move["player_type"] = player_type
        elif payload.get("_archetype"):
            move["archetype"] = payload.get("_archetype")
        moves.append(move)
    return moves


def _apply_board_move(cur, draft_season, rows, move, log=print):
    """Apply one stored move to the board if it differs (position/OVR/archetype, hidden true value). Returns True
    when a row changed."""
    row = _find_row(move, rows)
    if row is None:
        return False
    to_pos = move.get("to_position")
    ovr_after = move.get("ovr_after")
    changed = False
    position_changed = str(row.get("position") or "") != str(to_pos or "")
    ovr_changed = ovr_after is not None and row.get("ovr") != ovr_after
    if position_changed or ovr_changed:
        sets, params = [], []
        if position_changed and to_pos:
            sets.append(f"position = {_ph(cur)}")
            params.append(to_pos)
            player_type = move.get("player_type")
            if player_type:
                sets.append(f"archetype = {_ph(cur)}")
                params.append(_archetype_word(player_type))
        if ovr_changed:
            sets.append(f"ovr = {_ph(cur)}")
            params.append(ovr_after)
        params.append(row["id"])
        cur.execute(f"UPDATE draft_prospects SET {', '.join(sets)} WHERE id = {_ph(cur)}", tuple(params))
        if position_changed and to_pos:
            row["position"] = to_pos
        if ovr_changed:
            row["ovr"] = ovr_after
        changed = True
    key = row.get("prospect_key") or move.get("prospect_key")
    if ovr_after is not None and key:
        new_v, new_inputs = sv.true_value(ovr_after, to_pos, row.get("age"))
        cur.execute(
            f"""UPDATE scout_prospects SET true_value = {_ph(cur)}, value_inputs = {_ph(cur)}
                WHERE draft_season = {_ph(cur)} AND prospect_key = {_ph(cur)}""",
            (new_v, json.dumps(new_inputs), draft_season, key))
    return changed


def reapply_stored(cur, draft_season, rows, moves, log=print):
    """Re-apply the board side of stored tryout events when the board was reverted (D7/F6): only a prospect with
    a stored event is touched; a row already at its stored position/OVR is left alone. Returns how many rows
    were changed. Re-ranks when anything changed."""
    changed = 0
    for move in moves or ():
        if not isinstance(move, dict) or not move.get("to_position"):
            continue
        if _apply_board_move(cur, draft_season, rows, move, log=log):
            changed += 1
            log(f"combine tryout re-applied: {move.get('name') or move.get('prospect_key')} "
                f"{move.get('from_position')} -> {move.get('to_position')} (stored event)")
    if changed:
        _rerank(cur, draft_season)
    return changed


def _event_text(candidate):
    """The public headline and blurb: no rating, OVR or threshold number (F8; weight is public but no hidden
    number appears here)."""
    name = candidate.get("name") or candidate.get("prospect_key") or "Prospect"
    to_word = _to_word(candidate.get("to_position"))
    from_pos = candidate.get("from_position") or "?"
    to_pos = candidate.get("to_position") or "?"
    headline = f"{name} worked out at {to_word} at the combine"
    blurb = (f"{name} ({from_pos} to {to_pos}) took reps at {to_word} at the combine outside the class's "
             f"corner profile; the class profile points to the move.")
    return headline, blurb


# --------------------------------------------------------------- interface ----
def combine_step(draft_season):
    """The class's combine scouting step (24): the step at which COMBINE events live (the engine's combine phase).
    See the module constants for why this is scouting_engine.step_for(week=27, stage=1) and not stage 4 / no stage."""
    return se.step_for(week=LEAGUE_COMBINE_WEEK, stage=COMBINE_SCOUTING_STAGE)


def plan(cur, draft_season, *, weights=None):
    """Read-only plan for a draft class: {"step", "rows", "candidates", "before", "after"}. `rows` are the class
    rows in engines.position_tryouts shape; `before`/`after` are the position-group shares from
    engines.position_tryouts.composition_after."""
    rows = _read_rows(cur, draft_season)
    if weights is None:
        weights = ovr_weights.load_weights()
    candidates = pt.candidates(rows, weights, family=DEFAULT_FAMILY)
    composition = pt.composition_after(rows, candidates)
    return {
        "step": combine_step(draft_season),
        "rows": rows,
        "candidates": candidates,
        "before": composition["before"],
        "after": composition["after"],
    }


def record(cur, draft_season, step, candidates, *, apply=False, log=print, player_types=None):
    """Write one COMBINE tryout event per candidate (and, with apply=True, move the prospect's position and grade
    and re-rank the class). Idempotent: a prospect with an existing COMBINE tryout event is skipped. apply=False
    writes nothing. Returns {"written", "skipped_existing", "moved", "step"}."""
    ph = _ph(cur)
    candidates = list(candidates or ())
    if apply and candidates:
        ensure_combine_step(cur, draft_season, step, log=log)
    existing_tryouts, used_seqs = _existing_combine_events(cur, draft_season)
    class_done = bool(existing_tryouts)         # the rows are the guard: a class whose tryouts exist is done
    rows = _read_rows(cur, draft_season)
    thresholds_by_pos = {}
    teams = _team_needs(cur, draft_season)

    written = skipped_existing = moved = 0
    pending_impacts = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        from_pos = candidate.get("from_position")
        to_pos = candidate.get("to_position")
        key = candidate.get("prospect_key")
        if not key:
            key = sv.prospect_key(draft_season, candidate.get("name"), from_pos)
        if class_done or key in existing_tryouts:
            skipped_existing += 1
            continue
        thresholds = candidate.get("thresholds")
        if not isinstance(thresholds, dict):
            pos_key = str(from_pos or "").upper()
            if pos_key not in thresholds_by_pos:
                thresholds_by_pos[pos_key] = pt.thresholds(rows, from_pos)
            thresholds = thresholds_by_pos[pos_key]
        team_id = teams.get(_destination_group(to_pos))
        pgid = candidate.get("pgid")
        if isinstance(pgid, str) and pgid.isdigit():
            pgid = int(pgid)
        player_type = None
        if isinstance(player_types, dict) and pgid is not None:
            player_type = player_types.get(str(pgid), player_types.get(pgid))
        if not player_type:
            player_type = candidate.get("player_type")
        payload = {
            "from_position": from_pos,
            "to_position": to_pos,
            "_ovr_before": candidate.get("ovr_before"),
            "_ovr_after": candidate.get("ovr_after"),
            "_reason": candidate.get("reason"),
            "_thresholds": thresholds,
            "_pgid": pgid,
            "_player_type": player_type,
            "team_id": team_id,
        }
        if not apply:
            continue

        old_rank = None
        if key:
            cur.execute(f"SELECT true_rank FROM scout_prospects WHERE draft_season = {ph} AND prospect_key = {ph}",
                        (draft_season, key))
            found = cur.fetchone()
            old_rank = found[0] if found else None
        headline, blurb = _event_text(candidate)
        slot = used_seqs.setdefault((key, step), set())
        seq = _next_seq(slot)
        cur.execute(
            f"""INSERT INTO scout_events (draft_season, step, prospect_key, kind, team_id, payload, headline,
                                            blurb, text_source, seq)
                VALUES ({ph}, {ph}, {ph}, 'COMBINE', {ph}, {ph}, {ph}, {ph}, 'TEMPLATE', {ph})""",
            (draft_season, step, key, team_id, json.dumps(payload), headline, blurb, seq))
        slot.add(seq)
        existing_tryouts.add(key)
        written += 1

        row = _find_row(candidate, rows)
        if row is not None:
            if to_pos:
                if player_type:
                    cur.execute(
                        f"UPDATE draft_prospects SET position = {ph}, ovr = {ph}, archetype = {ph} WHERE id = {ph}",
                        (to_pos, candidate.get("ovr_after"), _archetype_word(player_type), row["id"]))
                else:
                    cur.execute(
                        f"UPDATE draft_prospects SET position = {ph}, ovr = {ph} WHERE id = {ph}",
                        (to_pos, candidate.get("ovr_after"), row["id"]))
                row["position"] = to_pos
                row["ovr"] = candidate.get("ovr_after")
            ovr_after = candidate.get("ovr_after")
            if ovr_after is not None:
                new_v, new_inputs = sv.true_value(ovr_after, to_pos, row.get("age"))
                cur.execute(
                    f"""UPDATE scout_prospects SET true_value = {ph}, value_inputs = {ph}
                        WHERE draft_season = {ph} AND prospect_key = {ph}""",
                    (new_v, json.dumps(new_inputs), draft_season, key))
            moved += 1
            log(f"combine tryout: {candidate.get('name') or key} {from_pos} -> {to_pos} "
                f"(OVR {candidate.get('ovr_before')} -> {ovr_after}, team {team_id})")
            pending_impacts.append((key, step, seq, old_rank))

    if apply and moved:
        _rerank(cur, draft_season)
        for key, ev_step, seq, old_rank in pending_impacts:
            if old_rank is None or not key:
                continue
            cur.execute(f"SELECT true_rank FROM scout_prospects WHERE draft_season = {ph} AND prospect_key = {ph}",
                        (draft_season, key))
            found = cur.fetchone()
            if found and found[0] is not None:
                impact = int(old_rank) - int(found[0])
                cur.execute(f"""UPDATE scout_events SET impact = {ph}
                                WHERE draft_season = {ph} AND step = {ph} AND prospect_key = {ph}
                                  AND kind = 'COMBINE' AND seq = {ph}""",
                            (impact, draft_season, ev_step, key, seq))
    return {"written": written, "skipped_existing": skipped_existing, "moved": moved, "step": step}
