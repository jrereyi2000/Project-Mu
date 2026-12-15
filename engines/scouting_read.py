"""
Scouting read helpers for the newsroom (team management step 5 Phase 9) and #debug (docs/done/team_management/
04_SCOUTING_AND_DRAFT_PLAN.md §2.11; PROJECT_SPEC §2.18). Read-only, plain tuple cursors.

Only public fields leave this module: consensus grade, rank, round label and their changes, the prospect's board
fields (no OVR), stored events (payload keys starting "_" removed), track-record labels. Never V, true rank, e,
impact, q or team boards.

Visibility (the injury-report rule): a step stored in the run for Week N is visible to Week N articles (week <=
cutoff). Offseason steps (23 + stage) are visible once the article's offseason event has reached that stage
(newsroom.run_context.OFFSEASON_EVENT_ORDER: super_bowl 1 .. draft 4).
"""
import json

BOARD_COLS = ("draft_season", "step", "season", "week", "stage", "prospect_key", "grade", "rank", "round_label",
              "delta_grade", "delta_rank", "full_name", "position", "college", "height_in", "weight", "age",
              "class_year", "conference", "status", "top_headline")


def installed(cur):
    cur.execute("SELECT to_regclass('scout_consensus') IS NOT NULL")
    return bool(cur.fetchone()[0])


def visible_step(steps, season, cutoff_week=None, offseason_stage=None):
    """The latest visible step. steps: [(step, season, week, stage)]. cutoff_week None = no cutoff (everything);
    offseason_stage = the article's offseason event order (None = every stored offseason step)."""
    best = None
    for step, s, w, st in steps:
        if s != season:
            continue
        if st:                                            # an offseason step
            if cutoff_week is not None and cutoff_week < 24:
                continue
            if offseason_stage is not None and st > offseason_stage:
                continue
        elif cutoff_week is not None and w > cutoff_week:
            continue
        best = step if best is None or step > best else best
    return best


def public_payload(payload):
    if isinstance(payload, str):
        payload = json.loads(payload)
    return {k: v for k, v in (payload or {}).items() if not str(k).startswith("_")}


def _steps(cur, draft_season):
    cur.execute("SELECT step, season, week, stage FROM scout_runs WHERE draft_season = %s ORDER BY step",
                (draft_season,))
    return cur.fetchall()


def _context(season, week=None):
    """(cutoff_week, offseason_stage) from the newsroom run context, or the explicit week."""
    stage = None
    try:
        from newsroom.run_context import OFFSEASON_EVENT_ORDER, context_offseason_event, cutoff_week
        cut = cutoff_week(season) if week is None else week
        ev = context_offseason_event()
        stage = OFFSEASON_EVENT_ORDER.get(ev) if ev else None
    except Exception:
        cut = week
    return cut, stage


def consensus_board(cur, draft_season, step=None, limit=64, position=None):
    """The public board at `step` (default: the latest stored), best first: [{BOARD_COLS}]."""
    if step is None:
        steps = _steps(cur, draft_season)
        if not steps:
            return []
        step = steps[-1][0]
    sql = f"SELECT {', '.join(BOARD_COLS)} FROM vw_scout_board_public WHERE draft_season = %s AND step = %s"
    args = [draft_season, step]
    if position:
        want = position.upper()
        sql += " AND (upper(position) = %s OR upper(position) = ANY(%s))"
        args += [want, sorted(_positions_in(want))]
    sql += " ORDER BY rank LIMIT %s"
    args.append(limit)
    cur.execute(sql, args)
    return [_row(r) for r in cur.fetchall()]


def _positions_in(group):
    from engines.mock_draft_engine import POSITION_GROUP_MAP
    return {p for p, g in POSITION_GROUP_MAP.items() if g == group}


def _row(r):
    d = dict(zip(BOARD_COLS, r))
    for k in ("grade", "delta_grade"):
        d[k] = float(d[k]) if d[k] is not None else None
    return d


def events_for(cur, draft_season, keys, step=None, through_step=None):
    """{key: [{step, kind, team, headline, blurb, payload}]} (VISITs only name the team)."""
    if not keys:
        return {}
    sql = """SELECT e.prospect_key, e.step, e.kind, t.abbreviation, e.headline, e.blurb, e.payload
             FROM scout_events e LEFT JOIN teams t ON t.id = e.team_id
             WHERE e.draft_season = %s AND e.prospect_key = ANY(%s)"""
    args = [draft_season, list(keys)]
    if step is not None:
        sql += " AND e.step = %s"
        args.append(step)
    if through_step is not None:
        sql += " AND e.step <= %s"
        args.append(through_step)
    cur.execute(sql + " ORDER BY e.step, abs(e.impact) DESC NULLS LAST, e.id", args)
    out = {}
    for k, st, kind, team, head, blurb, payload in cur.fetchall():
        out.setdefault(k, []).append({"step": st, "kind": kind, "team": team, "headline": head, "blurb": blurb,
                                      "payload": public_payload(payload)})
    return out


def risers_fallers(cur, season, week=None, limit=10, within=150):
    """The latest step visible at the article's cutoff: {draft_season, step, week, stage, risers, fallers}, each
    mover a public board row plus the events that drove it. None when nothing is visible."""
    if not installed(cur):
        return None
    draft_season = season + 1
    cut, stage = _context(season, week)
    step = visible_step(_steps(cur, draft_season), season, cut, stage)
    if step is None:
        return None
    cur.execute(f"""SELECT {', '.join(BOARD_COLS)} FROM vw_scout_board_public
                    WHERE draft_season = %s AND step = %s AND delta_rank IS NOT NULL
                      AND LEAST(rank, rank + delta_rank) <= %s""", (draft_season, step, within))
    rows = [_row(r) for r in cur.fetchall()]
    up = sorted((r for r in rows if r["delta_rank"] > 0), key=lambda r: (-r["delta_rank"], r["rank"]))[:limit]
    down = sorted((r for r in rows if r["delta_rank"] < 0), key=lambda r: (r["delta_rank"], r["rank"]))[:limit]
    keys = [r["prospect_key"] for r in up + down]
    evs = events_for(cur, draft_season, keys, step=step)
    # F10: a combine tryout event sits on step 24 and its grade fall shows in the next step's consensus; carry
    # the prior step's tryout events as a cause of this step's movers (the tryout event keeps its public from/to).
    tryouts = events_for(cur, draft_season, keys, step=step - 1) if step and step > 1 else {}
    for r in up + down:
        key = r["prospect_key"]
        prior = [e for e in tryouts.get(key, [])
                 if e["kind"] == "COMBINE" and ("from_position" in (e.get("payload") or {})
                                                or "to_position" in (e.get("payload") or {}))]
        current = [e for e in evs.get(key, []) if e["kind"] != "VISIT"]
        r["events"] = prior + current
    meta = next(s for s in _steps(cur, draft_season) if s[0] == step)
    return {"draft_season": draft_season, "step": step, "week": meta[2], "stage": meta[3], "risers": up,
            "fallers": down}


def prospect_story(cur, prospect_key, through_step=None):
    """One prospect's public timeline: board rows by step and every stored event through `through_step`."""
    draft_season = int(prospect_key.split(":")[0])
    sql = f"SELECT {', '.join(BOARD_COLS)} FROM vw_scout_board_public WHERE prospect_key = %s"
    args = [prospect_key]
    if through_step is not None:
        sql += " AND step <= %s"
        args.append(through_step)
    cur.execute(sql + " ORDER BY step", args)
    board = [_row(r) for r in cur.fetchall()]
    return {"prospect_key": prospect_key, "board": board,
            "events": events_for(cur, draft_season, [prospect_key], through_step=through_step).get(prospect_key, [])}


def scout_report(cur, prospect_key, through_step=None):
    """One prospect's latest scouting report edition (docs/done/SCOUTING_REVAMP_PLAN.md §2.9; PROJECT_SPEC
    §2.18). Resolves the prospect_key alias to its permanent prospect_uid, then returns the latest edition whose
    `step <= through_step` (None = the latest stored). Public fields only: grade, rank, round label, role, trait
    words and scores, strengths, concerns, flags and the body — never a rating, err, impact or hidden payload key.
    For an article's cutoff, pass `visible_step` over the class's scout_runs as through_step. Interviews are
    team-private and never readable here."""
    cur.execute("SELECT to_regclass('scout_reports') IS NOT NULL")
    if not cur.fetchone()[0]:
        return None
    cur.execute("SELECT to_regclass('scout_prospect_ids') IS NOT NULL")
    if not cur.fetchone()[0]:
        return None
    draft_season = int(prospect_key.split(":")[0])
    cur.execute("SELECT prospect_uid FROM scout_prospect_ids WHERE draft_season = %s AND prospect_key = %s "
                "AND status = 'OK'", (draft_season, prospect_key))
    row = cur.fetchone()
    if not row:
        return None
    uid = str(row[0])
    sql = """SELECT draft_season, step, prospect_key, edition, grade, rank, round_label, role, traits,
                    strengths, concerns, flags, body, text_source, scout_id, voice
             FROM scout_reports WHERE prospect_uid = %s AND team_id IS NULL"""
    args = [uid]
    if through_step is not None:
        sql += " AND step <= %s"
        args.append(through_step)
    sql += " ORDER BY step DESC LIMIT 1"
    cur.execute(sql, args)
    row = cur.fetchone()
    if not row:
        return None
    cols = ("draft_season", "step", "prospect_key", "edition", "grade", "rank", "round_label", "role", "traits",
            "strengths", "concerns", "flags", "body", "text_source", "scout_id", "voice")
    d = dict(zip(cols, row))
    d["prospect_uid"] = uid
    d["grade"] = float(d["grade"])
    for k in ("traits", "strengths", "concerns", "flags", "body", "voice"):
        d[k] = json.loads(d[k]) if isinstance(d[k], str) else d[k]
    return d


def public_grades(cur, season, week=None):
    """{draft_prospects.id: {grade, consensus_rank, round_label, delta_rank}} for the class season + 1 at the latest
    step visible at the article's cutoff ({} before the scouting layer has a visible step)."""
    if not installed(cur):
        return {}
    draft_season = season + 1
    cut, stage = _context(season, week)
    step = visible_step(_steps(cur, draft_season), season, cut, stage)
    if step is None:
        return {}
    cur.execute("""SELECT sp.prospect_id, c.grade, c.rank, c.round_label, c.delta_rank
                   FROM scout_consensus c JOIN scout_prospects sp
                     ON sp.draft_season = c.draft_season AND sp.prospect_key = c.prospect_key
                   WHERE c.draft_season = %s AND c.step = %s AND sp.prospect_id IS NOT NULL""", (draft_season, step))
    return {pid: {"grade": float(g), "consensus_rank": r, "round_label": lb, "delta_rank": d}
            for pid, g, r, lb, d in cur.fetchall()}
