"""Combine position tryouts: the COMBINE scouting event and the board move
(docs/in_progress/POSITION_TRYOUTS_PLAN.md §2.2-§2.3; PROJECT_SPEC §3.3g).

The rule lives in engines/position_tryouts.py. This module reads a draft class the way
tools/draft_class_fit.py does (draft_prospects, players, scout_prospect_ratings, with player_attributes as a
fallback for a linked player), plans the tryout candidates, and records each tryout as one `scout_events` row:

  kind = 'COMBINE', step = the class's combine step (24; see combine_step), payload =
  {from_position, to_position, ovr_before, ovr_after, reason, thresholds, team_id}.

With apply=True it also writes the board move: draft_prospects.position / ovr to the new position and grade, the
hidden scout_prospects true value and inputs to the new grade, then scouting_engine._rerank to recompute true_rank
(D3). The rows are the idempotency guard: a prospect with an existing COMBINE tryout event is skipped, so a second
run writes nothing. It writes no table other than scout_events, draft_prospects and scout_prospects, never touches
scout_runs, and never commits or rolls back the caller's transaction.
"""
import json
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
_SAVEPOINT = "mu_scouting_tryouts_opt"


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


def _optional_query(cur, sql, params=()):
    """Run an optional read; a missing optional table never poisons the caller's transaction. Postgres needs a
    savepoint around a failed statement; sqlite does not, so it just catches the error."""
    if _is_sqlite(cur):
        try:
            cur.execute(sql, params)
            return cur.fetchall()
        except Exception:
            return []
    try:
        cur.execute(f"SAVEPOINT {_SAVEPOINT}")
    except Exception:
        return []
    try:
        cur.execute(sql, params)
        rows = cur.fetchall()
    except Exception:
        try:
            cur.execute(f"ROLLBACK TO SAVEPOINT {_SAVEPOINT}")
            cur.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
        except Exception:
            pass
        return []
    try:
        cur.execute(f"RELEASE SAVEPOINT {_SAVEPOINT}")
    except Exception:
        pass
    return rows


def _to_word(position):
    return "safety" if str(position or "").upper() in SAFETY_POSITIONS else str(position or "").lower()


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


# -------------------------------------------------------------------- rows ----
def _read_rows(cur, draft_season):
    """The class's row dicts in engines.position_tryouts shape, read-only. The query mirrors
    tools/draft_class_fit.read_rows: draft_prospects joined to players for the dev trait / Madden pgid, with the
    hidden ratings from scout_prospect_ratings (keyed by prospect_key or pgid) and player_attributes as a fallback
    for a linked player."""
    ph = _ph(cur)
    cur.execute(f"""SELECT d.id, d.full_name, d.position, d.projected_pick, d.ovr, d.height_in, d.weight,
                           d.age, d.player_id, p.dev_trait, p.madden_pgid
                    FROM draft_prospects d LEFT JOIN players p ON p.id = d.player_id
                    WHERE d.draft_season = {ph}
                    ORDER BY d.id""", (draft_season,))
    prospects = cur.fetchall()

    ratings_by_key, ratings_by_pgid = {}, {}
    for key, pgid, ratings in _optional_query(
            cur, f"SELECT prospect_key, pgid, ratings FROM scout_prospect_ratings WHERE draft_season = {ph}",
            (draft_season,)):
        ratings = _json(ratings)
        if isinstance(ratings, dict) and ratings:
            if key:
                ratings_by_key[key] = ratings
            if pgid is not None:
                ratings_by_pgid[int(pgid)] = ratings

    player_ids = sorted({r[8] for r in prospects if r[8] is not None})
    attr_ratings, attr_ovr = {}, {}
    if player_ids:
        marks = ",".join(ph for _ in player_ids)
        for pid, ratings, overall in _optional_query(
                cur, f"""SELECT player_id, ratings, overall_rating FROM player_attributes
                         WHERE player_id IN ({marks}) ORDER BY season DESC, id DESC""", tuple(player_ids)):
            if pid not in attr_ratings:
                parsed = _json(ratings)
                if isinstance(parsed, dict) and parsed:
                    attr_ratings[pid] = parsed
            if pid not in attr_ovr and overall is not None:
                attr_ovr[pid] = overall

    seen, out = {}, []
    for (_id, name, position, pick, ovr, height, weight, age, player_id, dev, madden_pgid) in prospects:
        key = sv.prospect_key(draft_season, name, position) if name and position else None
        if key:
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                key = f"{key}:{seen[key]}"
        ratings = ratings_by_key.get(key) if key else None
        if ratings is None and madden_pgid is not None:
            ratings = ratings_by_pgid.get(int(madden_pgid))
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
            "dev_trait": dev,
            "height": height,
            "weight": weight,
            "age": age,
            "ratings": ratings,
            "prospect_key": key,
            "pgid": madden_pgid,
            "draft_season": draft_season,
        })
    return out


def _team_needs(cur, draft_season):
    """{group: team_id} of the team with the largest need at each position group from gm_team_seasons, the model
    output of engines.gm_direction (its slot model / positional_needs). {} when the table or rows are absent."""
    ph = _ph(cur)
    rows = _optional_query(
        cur, f"SELECT team_id, needs FROM gm_team_seasons WHERE season = {ph}", (draft_season - 1,))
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


def _existing_combine_events(cur, draft_season):
    """(tryout_keys, used_seqs): prospects with an existing COMBINE tryout event (a COMBINE event whose payload
    carries from_position / to_position), and { (prospect_key, step): {seq, ...} } for every COMBINE event so a new
    row never collides with the engine's own combine event at seq 0."""
    ph = _ph(cur)
    cur.execute(f"""SELECT prospect_key, step, seq, payload FROM scout_events
                    WHERE draft_season = {ph} AND kind = 'COMBINE'""", (draft_season,))
    tryouts, used = set(), {}
    for key, ev_step, seq, payload in cur.fetchall():
        parsed = _json(payload) if payload else {}
        if isinstance(parsed, dict) and ("from_position" in parsed or "to_position" in parsed):
            tryouts.add(key)
        used.setdefault((key, ev_step), set()).add(int(seq))
    return tryouts, used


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


def _event_text(candidate):
    name = candidate.get("name") or candidate.get("prospect_key") or "Prospect"
    to_word = _to_word(candidate.get("to_position"))
    from_pos = candidate.get("from_position") or "?"
    to_pos = candidate.get("to_position") or "?"
    reason = (candidate.get("reason") or "outside the class's corner profile").strip()
    headline = f"{name} worked out at {to_word} at the combine: {reason}"
    blurb = (f"{name} ({from_pos} to {to_pos}) took reps at {to_word} at the combine after {reason}; "
             f"the class profile points to the move.")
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


def record(cur, draft_season, step, candidates, *, apply=False, log=print):
    """Write one COMBINE tryout event per candidate (and, with apply=True, move the prospect's position and grade
    and re-rank the class). Idempotent: a prospect with an existing COMBINE tryout event is skipped. apply=False
    writes nothing. Returns {"written", "skipped_existing", "moved", "step"}."""
    ph = _ph(cur)
    candidates = list(candidates or ())
    existing_tryouts, used_seqs = _existing_combine_events(cur, draft_season)
    class_done = bool(existing_tryouts)         # the rows are the guard: a class whose tryouts exist is done
    rows = _read_rows(cur, draft_season)
    thresholds_by_pos = {}
    teams = _team_needs(cur, draft_season)

    written = skipped_existing = moved = 0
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
        payload = {
            "from_position": from_pos,
            "to_position": to_pos,
            "ovr_before": candidate.get("ovr_before"),
            "ovr_after": candidate.get("ovr_after"),
            "reason": candidate.get("reason"),
            "thresholds": thresholds,
            "team_id": team_id,
        }
        if not apply:
            continue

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
            cur.execute(
                f"UPDATE draft_prospects SET position = {ph}, ovr = {ph} WHERE id = {ph}",
                (to_pos, candidate.get("ovr_after"), row["id"]))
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

    if apply and moved:
        _rerank(cur, draft_season)
    return {"written": written, "skipped_existing": skipped_existing, "moved": moved, "step": step}
