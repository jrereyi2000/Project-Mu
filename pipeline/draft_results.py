"""Actual Round 1 draft results ingestion & persistence into draft_prospects.

Loads offline Round 1 results from CSV or JSON into draft_prospects:
- Matches existing scouted prospects for draft_season by normalized name + position.
- Updates actual_round ('1'), actual_round_pick (1-32), actual_pick (1-32), drafted_team_id, and selection_notes.
- Inserts off-board picks as new draft_prospects rows with projected_pick = NULL.
- Enforces 32-pick completeness and resets previous actual picks idempotently.

Usage:
  python3 -m pipeline.draft_results --season 2035 --file captures/offseason/2035/draft_results.csv [--dry-run]
"""

import argparse
import csv
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple, Union

from pipeline.capture_matching import name_key

SUFFIX_RE = re.compile(r"\b(JR|SR|[IVXLCDM]+)\.?\b", re.IGNORECASE)

POSITION_GROUP_MAP = {
    "QB": "QB",
    "HB": "RB", "RB": "RB", "FB": "RB",
    "WR": "WR",
    "TE": "TE",
    "LT": "OT", "RT": "OT", "OT": "OT",
    "LG": "IOL", "C": "IOL", "RG": "IOL", "IOL": "IOL", "OG": "IOL",
    "LEDG": "EDGE", "REDG": "EDGE", "EDGE": "EDGE", "DE": "EDGE",
    "DT": "DT", "NT": "DT",
    "MIKE": "LB", "WILL": "LB", "SAM": "LB", "LB": "LB", "ILB": "LB", "OLB": "LB",
    "CB": "CB",
    "FS": "S", "SS": "S", "S": "S",
    "K": "SPECIALISTS", "P": "SPECIALISTS", "LS": "SPECIALISTS",
}

DSN = os.environ.get("DATABASE_URL", "host=localhost dbname=madden user=postgres password=postgres")


def normalize_name(name: Optional[str]) -> str:
    """Normalize player name for comparison: strip suffixes, punctuation, and whitespace."""
    if not name:
        return ""
    cleaned = SUFFIX_RE.sub("", name).strip()
    return re.sub(r"[^A-Z0-9]", "", cleaned.upper())


def normalize_position(pos: Optional[str]) -> str:
    """Map detailed positions to standard position groups."""
    if not pos:
        return ""
    p = pos.strip().upper()
    return POSITION_GROUP_MAP.get(p, p)


def is_position_compatible(pos1: Optional[str], pos2: Optional[str]) -> bool:
    """Check if two position strings are compatible (either exact match or same group)."""
    if not pos1 or not pos2:
        return True
    p1 = pos1.strip().upper()
    p2 = pos2.strip().upper()
    if p1 == p2:
        return True
    g1 = normalize_position(p1)
    g2 = normalize_position(p2)
    return bool(g1 and g2 and g1 == g2)


def get_cursor(conn_or_cur):
    """Return a database cursor from either a connection, a cursor, or None."""
    if conn_or_cur is None:
        import psycopg
        conn = psycopg.connect(DSN)
        return conn.cursor(), conn, True
    if hasattr(conn_or_cur, "cursor"):
        return conn_or_cur.cursor(), conn_or_cur, False
    return conn_or_cur, None, False


def fetch_team_lookup(cur) -> Tuple[Dict[int, int], Dict[str, int]]:
    """Build team lookups by ID and by code/abbreviation/name."""
    cur.execute("SELECT id, name, abbreviation, city FROM teams")
    by_id = {}
    by_code = {}
    for tid, name, abbr, city in cur.fetchall():
        by_id[tid] = tid
        if abbr:
            by_code[abbr.strip().upper()] = tid
        if name:
            by_code[name.strip().upper()] = tid
        if city and name:
            by_code[f"{city.strip()} {name.strip()}".upper()] = tid
            by_code[city.strip().upper()] = tid
    return by_id, by_code


def resolve_team_id(team_val: Any, by_id: Dict[int, int], by_code: Dict[str, int], pick: int) -> int:
    """Resolve a team value (ID, abbreviation, city, or name) to teams.id."""
    if team_val is None:
        raise ValueError(f"Pick {pick}: team identifier is missing")
    if isinstance(team_val, int) and team_val in by_id:
        return team_val
    s = str(team_val).strip()
    if s.isdigit() and int(s) in by_id:
        return int(s)
    code = s.upper()
    if code in by_code:
        return by_code[code]
    raise ValueError(f"Pick {pick}: unable to resolve team '{team_val}' in teams table")


def fetch_prospects_for_season(cur, draft_season: int) -> Tuple[int, List[Tuple[int, str, Optional[str]]]]:
    """Fetch scouted board prospects for the given draft season (or draft_season + 1 if stored as upcoming class).
    Returns (resolved_draft_season, rows)."""
    cur.execute(
        "SELECT id, full_name, position FROM draft_prospects WHERE draft_season = %s AND projected_pick IS NOT NULL",
        (draft_season,),
    )
    rows = cur.fetchall()
    if not rows:
        cur.execute(
            "SELECT id, full_name, position FROM draft_prospects WHERE draft_season = %s AND projected_pick IS NOT NULL",
            (draft_season + 1,),
        )
        alt_rows = cur.fetchall()
        if alt_rows:
            return draft_season + 1, alt_rows
    return draft_season, rows


def parse_raw_picks(raw_records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Extract and validate raw pick records from CSV or JSON dicts."""
    parsed = []
    for row in raw_records:
        norm_row = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
        pick_val = (
            norm_row.get("overall_pick")
            or norm_row.get("pick")
            or norm_row.get("actual_pick")
            or norm_row.get("overall")
            or norm_row.get("pick_number")
            or norm_row.get("number")
        )
        if pick_val is None:
            raise ValueError(f"Record missing pick number: {row}")
        try:
            pick_num = int(pick_val)
        except (ValueError, TypeError):
            raise ValueError(f"Invalid pick number '{pick_val}' in record: {row}")

        team_val = (
            norm_row.get("team")
            or norm_row.get("team_id")
            or norm_row.get("drafted_team_id")
            or norm_row.get("abbreviation")
            or norm_row.get("team_abbr")
            or norm_row.get("team_name")
            or norm_row.get("franchise")
        )

        player_name = (
            norm_row.get("player_name")
            or norm_row.get("player")
            or norm_row.get("name")
            or norm_row.get("prospect_name")
            or norm_row.get("prospect")
            or norm_row.get("full_name")
        )

        position = norm_row.get("position") or norm_row.get("pos")
        college = norm_row.get("college") or norm_row.get("school") or norm_row.get("university")
        notes = (
            norm_row.get("selection_notes")
            or norm_row.get("notes")
            or norm_row.get("note")
            or norm_row.get("comments")
        )

        round_val = norm_row.get("round") or norm_row.get("actual_round")
        round_pick_val = norm_row.get("round_pick") or norm_row.get("actual_round_pick")

        parsed.append({
            "overall_pick": pick_num,
            "round": int(round_val) if round_val is not None and str(round_val).isdigit() else None,
            "round_pick": int(round_pick_val) if round_pick_val is not None and str(round_pick_val).isdigit() else None,
            "team_val": team_val,
            "player_name": (str(player_name).strip() if player_name is not None else ""),
            "position": (str(position).strip() if position is not None else None),
            "college": (str(college).strip() if college is not None else None),
            "notes": (str(notes).strip() if notes is not None else None),
        })
    return parsed


def validate_completeness(parsed_picks: List[Dict[str, Any]]) -> None:
    """Enforce completeness: at least 32 picks (Round 1), or full draft (all 7 rounds, 224+ picks, up to 300),
    with picks present consecutively from 1 to N without gaps or duplicates."""
    if not parsed_picks or len(parsed_picks) < 32:
        found_len = len(parsed_picks) if parsed_picks else 0
        raise ValueError(f"Draft results must contain at least 32 picks (found {found_len})")
    if len(parsed_picks) > 300:
        raise ValueError(f"Draft results exceeds maximum supported picks of 300 (found {len(parsed_picks)})")

    pick_nums = [p["overall_pick"] for p in parsed_picks]
    n_picks = len(parsed_picks)

    expected_picks = set(range(1, n_picks + 1))
    actual_picks = set(pick_nums)

    missing = sorted(expected_picks - actual_picks)
    duplicates = sorted(set(p for p in pick_nums if pick_nums.count(p) > 1))
    out_of_bounds = sorted(p for p in pick_nums if p < 1 or p > n_picks)

    errors = []
    if missing:
        errors.append(f"missing picks: {missing}")
    if duplicates:
        errors.append(f"duplicate picks: {duplicates}")
    if out_of_bounds:
        errors.append(f"out-of-range picks: {out_of_bounds}")

    if errors:
        raise ValueError(f"Draft results pick validation failed: {'; '.join(errors)}")

    for p in parsed_picks:
        if not p["player_name"]:
            raise ValueError(f"Pick {p['overall_pick']} has empty player name")


def resolve_and_load_picks(
    raw_records: List[Dict[str, Any]],
    draft_season: int,
    dry_run: bool = False,
    conn: Optional[Any] = None,
    cur: Optional[Any] = None,
) -> Dict[str, Any]:
    """Core logic to parse, validate, match prospects, and ingest 32 draft picks into draft_prospects."""
    parsed_picks = parse_raw_picks(raw_records)
    validate_completeness(parsed_picks)

    # Sort picks 1..32
    parsed_picks.sort(key=lambda x: x["overall_pick"])

    cursor, opened_conn, should_close = get_cursor(cur or conn)
    try:
        by_id, by_code = fetch_team_lookup(cursor)
        target_season, prospect_rows = fetch_prospects_for_season(cursor, draft_season)

        # Build prospect index: normalized_name -> list of (id, full_name, position)
        prospect_by_name: Dict[str, List[Tuple[int, str, Optional[str]]]] = {}
        prospect_by_namekey: Dict[str, List[Tuple[int, str, Optional[str]]]] = {}
        for pid, full_name, pos in prospect_rows:
            key = normalize_name(full_name)
            if key:
                prospect_by_name.setdefault(key, []).append((pid, full_name, pos))
            nk = name_key(full_name)
            if nk:
                prospect_by_namekey.setdefault(nk, []).append((pid, full_name, pos))

        warnings: List[str] = []
        resolved_selections: List[Dict[str, Any]] = []
        matched_prospect_ids: Dict[int, List[int]] = {}  # prospect_id -> list of pick numbers

        # Initial prospect resolution per pick
        for pick_item in parsed_picks:
            pick = pick_item["overall_pick"]
            player_name = pick_item["player_name"]
            pick_pos = pick_item["position"]
            team_id = resolve_team_id(pick_item["team_val"], by_id, by_code, pick)

            norm_name = normalize_name(player_name)
            candidates = prospect_by_name.get(norm_name, [])
            if not candidates:
                nk = name_key(player_name)
                candidates = prospect_by_namekey.get(nk, [])

            resolved_pid: Optional[int] = None
            if not candidates:
                warnings.append(
                    f"Pick {pick} ({player_name}, {pick_pos or 'N/A'}): "
                    f"prospect not found on board for season {target_season}"
                )
            elif len(candidates) == 1:
                cand_id, cand_name, cand_pos = candidates[0]
                if is_position_compatible(pick_pos, cand_pos):
                    resolved_pid = cand_id
                else:
                    warnings.append(
                        f"Pick {pick} ({player_name}, {pick_pos or 'N/A'}): "
                        f"name matched prospect '{cand_name}' but position '{cand_pos}' is incompatible"
                    )
            else:
                # Multiple candidates by name: filter by position
                pos_filtered = [c for c in candidates if is_position_compatible(pick_pos, c[2])]
                if len(pos_filtered) == 1:
                    resolved_pid = pos_filtered[0][0]
                else:
                    warnings.append(
                        f"Pick {pick} ({player_name}, {pick_pos or 'N/A'}): "
                        f"ambiguous prospect match ({len(candidates)} candidates found in draft_prospects)"
                    )

            if resolved_pid is not None:
                matched_prospect_ids.setdefault(resolved_pid, []).append(pick)

            calc_round = str(pick_item.get("round") or (((pick - 1) // 32) + 1))
            calc_round_pick = int(pick_item.get("round_pick") or (((pick - 1) % 32) + 1))

            resolved_selections.append({
                "draft_season": target_season,
                "overall_pick": pick,
                "actual_round": calc_round,
                "actual_round_pick": calc_round_pick,
                "team_id": team_id,
                "prospect_id": resolved_pid,
                "player_name": player_name,
                "position": pick_pos,
                "college": pick_item["college"],
                "notes": pick_item["notes"],
            })

        # Disallow ambiguous duplicate matches of the same prospect across multiple picks
        for pid, picks_with_pid in matched_prospect_ids.items():
            if len(picks_with_pid) > 1:
                for pick in picks_with_pid:
                    for sel in resolved_selections:
                        if sel["overall_pick"] == pick:
                            sel["prospect_id"] = None
                            warnings.append(
                                f"Pick {pick} ({sel['player_name']}): duplicate match for prospect ID {pid} "
                                f"across picks {picks_with_pid}; set prospect_id to NULL"
                            )

        matched_count = sum(1 for s in resolved_selections if s["prospect_id"] is not None)

        if not dry_run:
            # 1. Clear previously loaded actual picks for this draft season (idempotency)
            # Remove any unprojected off-board prospects that were inserted solely as draft results
            cursor.execute(
                "DELETE FROM draft_prospects WHERE draft_season = %s AND projected_pick IS NULL AND actual_pick IS NOT NULL",
                (target_season,),
            )
            # Reset actual_pick columns on existing board prospects
            cursor.execute(
                "UPDATE draft_prospects SET actual_round = NULL, actual_round_pick = NULL, actual_pick = NULL, "
                "drafted_team_id = NULL, selection_notes = NULL "
                "WHERE draft_season = %s AND actual_pick IS NOT NULL",
                (target_season,),
            )

            # 2. Update matched prospects or insert new off-board prospects
            for sel in resolved_selections:
                pid = sel["prospect_id"]
                if pid is not None:
                    cursor.execute(
                        """UPDATE draft_prospects 
                           SET actual_round = %s, actual_round_pick = %s, actual_pick = %s, 
                               drafted_team_id = %s, selection_notes = %s 
                           WHERE id = %s""",
                        (sel["actual_round"], sel["actual_round_pick"], sel["overall_pick"], sel["team_id"], sel["notes"], pid),
                    )
                else:
                    # Off-board or unresolved prospect: insert new row with projected_pick = NULL
                    cursor.execute(
                        """INSERT INTO draft_prospects 
                           (draft_season, projected_pick, actual_round, actual_round_pick, actual_pick, 
                            drafted_team_id, full_name, position, college, selection_notes)
                           VALUES (%s, NULL, %s, %s, %s, %s, %s, %s, %s, %s)""",
                        (
                            sel["draft_season"],
                            sel["actual_round"],
                            sel["actual_round_pick"],
                            sel["overall_pick"],
                            sel["team_id"],
                            sel["player_name"],
                            sel["position"],
                            sel["college"],
                            sel["notes"],
                        ),
                    )

            # 3. Team management step 4: check the Draft Room's Round 1 picks against the recap (MATCH / MISMATCH
            # on scout_draft_picks only; the recap stays the truth for actual_*), and mark the class DRAFTED / UDFA
            from engines.draft_room import validate as validate_draft_room
            room_report = validate_draft_room(cursor, target_season)

            if opened_conn and hasattr(opened_conn, "commit"):
                opened_conn.commit()
        else:
            room_report = None

        return {
            "status": "dry_run" if dry_run else "success",
            "draft_season": target_season,
            "picks_loaded": len(resolved_selections),
            "matched_prospects": matched_count,
            "warnings": warnings,
            "selections": resolved_selections,
            "draft_room": room_report,
        }
    finally:
        if should_close and opened_conn:
            opened_conn.close()


# ---------------------------------------------------------------- the class's own draft
#: The plan's pick a player already holds, as `(draft_season, actual_pick)` -> the observed row, so a
#: second ingest of the same class (the UDFA stop, then CUTDOWN/PRESEASON) writes nothing.
DRAFT_PLAN_PICK_SQL = """
    SELECT id, full_name, position, player_id, actual_round, actual_round_pick, actual_pick, drafted_team_id
      FROM draft_prospects WHERE draft_season = %s
"""


def load_from_draft_plan(cur, draft_season: Optional[int] = None, log_fn=None) -> Dict[str, Any]:
    """Write a drafted class into `draft_prospects`' actual-pick columns (audit-cp M-4538 N2).

    The league office plans every pick at its DRAFT stage and stores the plan in
    `league_office_runs.summary->'draft_plan'` (`step_draft`); Madden then sims the draft, and the
    next ingest's load records each drafted rookie as a `players` row (reader v9). Nothing wrote
    those picks to `draft_prospects`, so `actual_pick` stayed NULL, `trade_value`'s pick curve was
    flat, and no draft-day deal could clear `accepts` (M-4514 F2's data half).

    The ingest calls it after a WRITTEN league office run at DRAFT/UDFA/CUTDOWN/PRESEASON on **any**
    database, live as well as tuning: JR allowed the hook live on 2026-12-11 because the data is
    truthful and feeds the live pick curve, `fo_quality` and the season ledger, so it is not gated
    on `is_tuning_db`.

    This joins the stored plan to the loaded players: each plan pick's pgid resolves the player
    row, and the player's name + position group resolves the class's board row (the board scan
    and `draft_board.link_rookies` use the same match). The values written are the plan's own
    `round`, `pick_in_round`, `overall_pick` and `team_id`; the rookies' `players.draft_*` facts
    identify the player, but they are not the values written. A pick with no board row is
    inserted with `projected_pick NULL`, exactly as `load_draft_results_csv` does for an
    off-board pick. A name that matches more than one board row is a reported conflict, never a
    duplicate insert; a name whose only match is a row linked to a different player is a conflict
    too, never an overwrite that keeps their id (M-4557 L1 case C), and two plan picks can never be
    written to the same row. An off-board player always gets his own row, so two rookies of the same
    name and position each get one (M-4557 N1). No pick is invented: only a class whose DRAFT run
    stored a plan is written, and only the plan's own picks.

    `draft_season` defaults to the newest WRITTEN DRAFT run's class (`season + 1`, the league
    office's own `target_season` in the offseason). Idempotent: a pick already holding the plan's
    value is left alone, a row holding a *different* value is reported and not overwritten, and a
    pick another row already holds is a per-pick conflict (the rest of the class still commits,
    never a whole-class rollback). Returns {draft_season, planned, written, linked, inserted,
    unchanged, conflicts, skipped}.
    """
    log = log_fn or (lambda _msg: None)
    run = None
    if draft_season is None:
        cur.execute("""SELECT season, summary->'draft_plan'
                         FROM league_office_runs
                        WHERE stage = 'DRAFT' AND status = 'WRITTEN' AND summary ? 'draft_plan'
                        ORDER BY id DESC LIMIT 1""")
        run = cur.fetchone()
        if not run or not run[1]:
            return {"draft_season": None, "planned": 0, "written": 0, "reason": "no stored DRAFT plan"}
        draft_season = int(run[0]) + 1
        plan = run[1]
    else:
        cur.execute("""SELECT summary->'draft_plan' FROM league_office_runs
                        WHERE stage = 'DRAFT' AND status = 'WRITTEN' AND season = %s
                          AND summary ? 'draft_plan' ORDER BY id DESC LIMIT 1""", (draft_season - 1,))
        row = cur.fetchone()
        if not row or not row[0]:
            return {"draft_season": draft_season, "planned": 0, "written": 0, "reason": "no stored DRAFT plan"}
        plan = row[0]

    report = {"draft_season": draft_season, "planned": len(plan), "written": 0, "linked": 0,
              "inserted": 0, "unchanged": 0, "conflicts": [], "skipped": []}
    cur.execute(DRAFT_PLAN_PICK_SQL, (draft_season,))
    board = cur.fetchall()
    # Stable row identity, read live through rows_by_id: the board tuples are a snapshot, and a pick
    # written earlier in this run must be visible to every later pick (L1/L2, M-4549).
    rows_by_id = {r[0]: r for r in board}
    by_player = {r[3]: r for r in board if r[3] is not None}
    by_name = {}
    for r in board:
        by_name.setdefault((normalize_name(r[1]), normalize_position(r[2])), []).append(r[0])
    by_name_only = {}
    for r in board:
        by_name_only.setdefault(normalize_name(r[1]), []).append(r[0])
    # Which row already holds each pick, seeded from the class and updated as picks are written, so a
    # pick held by a different row becomes one reported conflict instead of a UniqueViolation that rolls
    # back the whole class on every later ingest.
    holder_by_pick = {int(r[6]): r[0] for r in board if r[6] is not None}
    claimed_by_row = {}
    pgids = [int(pk["pgid"]) for pk in plan if pk.get("pgid") is not None]
    if not pgids:
        return report
    cur.execute("""SELECT p.id, p.madden_pgid, COALESCE(p.full_name, p.player_name),
                          (SELECT ps.position FROM player_seasons ps
                            WHERE ps.player_id = p.id ORDER BY ps.season DESC LIMIT 1)
                     FROM players p WHERE p.madden_pgid = ANY(%s)""", (pgids,))
    loaded = cur.fetchall()
    people = {pid: (name, pos) for pid, _pgid, name, pos in loaded}
    pid_by_pgid = {int(pgid): pid for pid, pgid, _name, _pos in loaded}

    for pk in plan:
        pgid = pk.get("pgid")
        pick = pk.get("overall_pick")
        if pgid is None or pick is None:
            report["skipped"].append({"pgid": pgid, "reason": "the plan names no pgid or pick"})
            continue
        pick = int(pick)
        pid = pid_by_pgid.get(int(pgid))
        if pid is None:
            report["skipped"].append({"pgid": pgid, "pick": pick, "reason": "the player is not loaded"})
            continue
        name, pos = people.get(pid, (None, None))
        row = by_player.get(pid)
        if row is not None:
            row = rows_by_id.get(row[0], row)
        if row is None:
            hits = list(by_name.get((normalize_name(name), normalize_position(pos)))
                        or by_name_only.get(normalize_name(name), []))
            # A hit already linked to a different player is not this pick's row (M-4557 L1 case C/N1). A
            # board row that belongs to another player is a reported conflict, never a COALESCE update that
            # keeps their id and hands them this pick; a row an earlier pick in this run took is left to the
            # claimed_by_row check below so it reports its own conflict.
            linked_elsewhere = [h for h in hits
                                if rows_by_id[h][3] not in (None, pid) and claimed_by_row.get(h) is None]
            if linked_elsewhere:
                hits = [h for h in hits if h not in linked_elsewhere]
                if not hits:
                    report["conflicts"].append({"pick": pick, "prospect": linked_elsewhere[0],
                                                "player_id": pid, "name": name,
                                                "linked_player_id": rows_by_id[linked_elsewhere[0]][3],
                                                "reason": "name matches a row linked to another player"})
                    continue
            if len(hits) > 1:
                # Two board rows carry this name (or this name + group): the class cannot say which is
                # the drafted player, and inserting would create a third, duplicate prospect.
                report["conflicts"].append({"pick": pick, "prospect": None, "player_id": pid, "name": name,
                                            "reason": "ambiguous name match"})
                continue
            if hits:
                row = rows_by_id[hits[0]]
        actual_round = str(pk.get("round") or "")
        actual_round_pick = pk.get("pick_in_round")
        team_id = pk.get("team_id")
        row_id = row[0] if row is not None else None
        if row_id is not None and claimed_by_row.get(row_id, pick) != pick:
            report["conflicts"].append({"pick": pick, "prospect": row_id, "held": claimed_by_row[row_id],
                                        "player_id": pid,
                                        "reason": "row already took an earlier pick in this run"})
            continue
        if row is not None:
            _, _, _, linked_pid, _r_round, _r_round_pick, r_pick, r_team = row
            if r_pick is not None and int(r_pick) == pick:
                report["unchanged"] += 1
                continue
            if r_pick is not None and int(r_pick) != pick:
                report["conflicts"].append({"pick": pick, "prospect": row[0], "held": int(r_pick),
                                            "player_id": pid, "reason": "row already holds a different pick"})
                continue
        holder = holder_by_pick.get(pick)
        if holder is not None and holder != row_id:
            report["conflicts"].append({"pick": pick, "prospect": row_id, "held": pick, "player_id": pid,
                                        "holder": holder, "reason": "another row holds this pick"})
            continue
        if row is not None:
            cur.execute("""UPDATE draft_prospects
                              SET actual_round = COALESCE(%s, actual_round),
                                  actual_round_pick = COALESCE(%s, actual_round_pick),
                                  actual_pick = %s,
                                  drafted_team_id = COALESCE(%s, drafted_team_id),
                                  player_id = COALESCE(player_id, %s)
                            WHERE id = %s""",
                        (actual_round or None, actual_round_pick, pick, team_id, pid, row[0]))
            row = (row[0], row[1], row[2], linked_pid or pid, actual_round, actual_round_pick, pick, team_id)
            rows_by_id[row[0]] = row
            by_player[pid] = row
            claimed_by_row[row[0]] = pick
            holder_by_pick[pick] = row[0]
            report["linked"] += 1
        else:
            cur.execute("""INSERT INTO draft_prospects
                             (draft_season, projected_pick, actual_round, actual_round_pick, actual_pick,
                              drafted_team_id, full_name, position, player_id)
                           VALUES (%s, NULL, %s, %s, %s, %s, %s, %s, %s)
                           RETURNING id""",
                        (draft_season, actual_round or None, actual_round_pick, pick, team_id,
                         name or f"pick {pick}", pos, pid))
            inserted = cur.fetchone()
            new_id = inserted[0] if inserted and inserted[0] not in (False, None) else None
            if new_id is not None:
                new_row = (new_id, name, pos, pid, actual_round, actual_round_pick, pick, team_id)
                rows_by_id[new_id] = new_row
                by_player[pid] = new_row
                # Not added to by_name/by_name_only: the row belongs to this pid, and a second off-board
                # rookie with the same name and position must get his own INSERT, not a name match on this
                # row (M-4557 N1, the c5b3a858 regression that lost the second pick).
                claimed_by_row[new_id] = pick
                holder_by_pick[pick] = new_id
            else:
                # `new_id` is unknown only on a cursor stub; the sentinel still blocks a collision.
                by_player[pid] = (None, name, pos, pid, actual_round, actual_round_pick, pick, team_id)
                holder_by_pick[pick] = ("inserted", pick)
            report["inserted"] += 1
        report["written"] += 1
    if report["written"] or report["conflicts"]:
        log(f"[draft] {draft_season} class: {report['written']} of {report['planned']} plan picks written "
            f"to draft_prospects ({report['linked']} linked, {report['inserted']} inserted, "
            f"{report['unchanged']} already held, {len(report['conflicts'])} conflicts)")
    return report


def load_draft_results_csv(
    file_path: Union[str, os.PathLike],
    draft_season: int,
    dry_run: bool = False,
    conn: Optional[Any] = None,
    cur: Optional[Any] = None,
) -> Dict[str, Any]:
    """Load and validate Round 1 draft results from a CSV file into draft_prospects."""
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Draft results CSV not found: {file_path}")

    raw_records = []
    with open(file_path, "r", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            raw_records.append(row)

    return resolve_and_load_picks(raw_records, draft_season, dry_run=dry_run, conn=conn, cur=cur)


def load_draft_results_json(
    data_or_path: Union[str, os.PathLike, List[Dict[str, Any]], Dict[str, Any]],
    draft_season: int,
    dry_run: bool = False,
    conn: Optional[Any] = None,
    cur: Optional[Any] = None,
) -> Dict[str, Any]:
    """Load and validate Round 1 draft results from a JSON file, JSON string, list, or dict into draft_prospects."""
    if isinstance(data_or_path, (str, os.PathLike)):
        p = str(data_or_path)
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as fh:
                parsed = json.load(fh)
        else:
            parsed = json.loads(p)
    else:
        parsed = data_or_path

    if isinstance(parsed, dict):
        raw_records = (
            parsed.get("picks")
            or parsed.get("selections")
            or parsed.get("draft_results")
            or parsed.get("results")
            or []
        )
        if not raw_records and all(str(k).isdigit() for k in parsed.keys()):
            raw_records = list(parsed.values())
    elif isinstance(parsed, list):
        raw_records = parsed
    else:
        raise ValueError(f"Unsupported JSON structure: expected list or dict with picks, got {type(parsed).__name__}")

    return resolve_and_load_picks(raw_records, draft_season, dry_run=dry_run, conn=conn, cur=cur)


def main():
    parser = argparse.ArgumentParser(description="Ingest Round 1 draft results into draft_prospects.")
    parser.add_argument("--season", "--draft-season", dest="season", type=int, required=True, help="Draft season (e.g. 2035)")
    parser.add_argument("--file", type=str, required=True, help="Path to draft results CSV or JSON file")
    parser.add_argument("--dry-run", action="store_true", help="Validate and resolve without writing to the database")

    args = parser.parse_args()

    file_path = args.file
    if not os.path.exists(file_path):
        print(f"Error: file not found: {file_path}", file=sys.stderr)
        sys.exit(1)

    try:
        if file_path.lower().endswith(".json"):
            report = load_draft_results_json(file_path, args.season, dry_run=args.dry_run)
        else:
            report = load_draft_results_csv(file_path, args.season, dry_run=args.dry_run)
    except Exception as e:
        print(f"Error loading draft results: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"\nDraft Results Report for Season {args.season} ({'DRY RUN' if args.dry_run else 'COMMITTED'}):")
    print(f"  Picks loaded: {report['picks_loaded']}")
    print(f"  Matched prospects: {report['matched_prospects']} / {report['picks_loaded']}")
    if report["warnings"]:
        print(f"  Warnings ({len(report['warnings'])}):")
        for w in report["warnings"]:
            print(f"    - {w}")
    else:
        print("  Warnings: None")
    sys.exit(0)


if __name__ == "__main__":
    main()
