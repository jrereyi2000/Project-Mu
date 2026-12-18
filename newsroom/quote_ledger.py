"""Canonical quote ledger DB layer and readers (JR D54, docs/reference/T13_GROUNDEDNESS_AUDIT.md §6).

The canonical quote ledger holds every quote a writer, social post, beat brief or voiced path may attribute to a
named person: head-coach press-transcript answers/openings ingested from the existing presser tables, and the
Mu-owned simulated quote cards ``newsroom/quote_desk.py`` generates for players/coordinators/GMs from a frozen
facts packet. It is additive and feature-flagged off through ``quote_desk.enabled()``; nothing here writes
article, post, press or canonical database rows outside the two ledger tables.

Readers here are fail-open when the ledger tables are absent (``tables_ready`` is False), so a database without
the migration behaves exactly as before. ``sync_press_transcripts`` is idempotent: a CLOSED conference's on-record
ANSWER/OPENING turns are inserted once; if a transcript turn's text changes, the old row becomes
``lifecycle = 'superseded'`` and a new version is inserted with ``supersedes_id``. Reporter questions, off-record
turns and declined/no-comment turns are never ingested.
"""
from __future__ import annotations

import json
import re
from datetime import datetime

SOURCE_KINDS = ("press_transcript", "simulated_availability", "quote_card",
                "gm_trade_rationale", "player_statement")
VOICED_SAFE_SOURCES = frozenset(SOURCE_KINDS)
# D59: only the current season and one prior season are quotable; the prior season is strongly down-weighted
# in brief/tool ordering (current-season quotes always come first) and never older/future seasons.
BEFORE_WEEK_SOURCE_KINDS = frozenset({"press_transcript", "gm_trade_rationale"})
PRIOR_SEASON_WEIGHT = 0.25
QUOTE_COLUMNS = (
    "q.id, q.card_id, q.speaker_type, q.speaker_id, q.person_key, q.speaker_name, q.team_id, q.team_abbr, "
    "q.season, q.week, q.event, q.game_id, q.topic, q.quote_text, q.source_kind, q.source_ref, "
    "q.conference_id, q.turn_id, q.exchange_id, q.facts_packet_hash, q.source_fact_ids, q.validation_status, "
    "q.voiced_safe, q.supersedes_id, q.version, q.lifecycle, q.model, q.prompt_version, q.created_at"
)
QUOTE_FIELDS = (
    "quote_id", "card_id", "speaker_type", "speaker_id", "person_key", "speaker_name", "team_id", "team_abbr",
    "season", "week", "event", "game_id", "topic", "text", "source_kind", "source_ref", "conference_id",
    "turn_id", "exchange_id", "facts_packet_hash", "source_fact_ids", "validation_status", "voiced_safe",
    "supersedes_id", "version", "lifecycle", "model", "prompt_version", "created_at",
)


def _norm(text) -> str:
    s = str(text or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = s.lower()
    s = re.sub(r"(?<=[a-z])'(?=[a-z])", "", s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def _slug(value) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_") or "x"


def _loads(value, default=None):
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value) if value is not None else default
    except Exception:
        return default


def derive_voiced_safe(source_kind, validation_status="validated", lifecycle="active") -> bool:
    """D54: voiced_safe derives from the canonical ledger source and active validated state only."""
    return (str(source_kind or "") in VOICED_SAFE_SOURCES
            and str(validation_status or "") == "validated"
            and str(lifecycle or "") == "active")


def _table_exists(cur, name: str) -> bool:
    try:
        cur.execute("SELECT to_regclass(%s) IS NOT NULL", (name,))
        row = cur.fetchone()
        return bool(row and row[0])
    except Exception:
        return False


def _team_lookup(cur) -> dict:
    """Lower-cased team label (abbr/city/name/full) -> (team_id, abbr) for source syncs; {} when unreadable."""
    try:
        cur.execute("SELECT id, abbreviation, city, name FROM teams")
        rows = cur.fetchall()
    except Exception:
        return {}
    out = {}
    for tid, abbr, city, name in rows or []:
        for label in (abbr, name, f"{city or ''} {name or ''}".strip(), city):
            if label:
                out.setdefault(str(label).strip().lower(), (tid, abbr))
    return out


def tables_ready(cur) -> bool:
    """True when both quote ledger tables exist (never raises)."""
    return _table_exists(cur, "public.quote_ledger_cards") and _table_exists(cur, "public.quote_ledger_quotes")


def _press_tables_ready(cur) -> bool:
    return _table_exists(cur, "public.press_conferences") and _table_exists(cur, "public.press_turns")


def _is_speech(text: str) -> bool:
    clean = (text or "").strip()
    return len(clean) >= 8 and len(re.findall(r"[A-Za-z0-9]+", clean)) >= 2


def _clean_str(value) -> str:
    """PostgreSQL text/JSONB rejects NUL: strip NUL bytes before storage (M-5800 M6)."""
    return str(value if value is not None else "").replace("\x00", "")


def _clean_json(value):
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_clean_json(v) for v in value]
    if isinstance(value, dict):
        return {_clean_str(k): _clean_json(v) for k, v in value.items()}
    return value


def _savepoint(cur, name: str) -> bool:
    try:
        cur.execute(f"SAVEPOINT {name}")
        return True
    except Exception:
        return False


def _release(cur, name: str, ok: bool) -> None:
    if not ok:
        return
    try:
        cur.execute(f"RELEASE SAVEPOINT {name}")
    except Exception:
        pass


def _rollback_sp(cur, name: str, ok: bool) -> None:
    if not ok:
        return
    try:
        cur.execute(f"ROLLBACK TO SAVEPOINT {name}")
    except Exception:
        pass


def _row_quote(row) -> dict:
    item = dict(zip(QUOTE_FIELDS, row))
    item["source_fact_ids"] = _loads(item.get("source_fact_ids"), []) or []
    if isinstance(item.get("created_at"), (datetime,)):
        item["created_at"] = item["created_at"].isoformat()
    return item


def _fetch_quote_row(cur, where: str, params: tuple, order: str = "q.week DESC, q.id DESC", limit: int = None):
    """Query ``quote_ledger_quotes`` with the shared column list.

    Returns ``None`` on any read error (an unreadable ledger, distinct from an empty one) and rolls back to
    a savepoint so the caller's transaction and cursor stay usable; ``[]`` is a readable empty/filtered result."""
    sp = _savepoint(cur, "quote_ledger_read")
    try:
        sql = f"/* q:quote_ledger_select */ SELECT {QUOTE_COLUMNS} FROM quote_ledger_quotes q"
        if where:
            sql += " WHERE " + where
        sql += " ORDER BY " + order
        if limit:
            sql += " LIMIT %s"
            params = tuple(params) + (int(limit),)
        cur.execute(sql, tuple(params))
        rows = [_row_quote(r) for r in cur.fetchall()]
        _release(cur, "quote_ledger_read", sp)
        return rows
    except Exception:
        _rollback_sp(cur, "quote_ledger_read", sp)
        return None


def _filter_as_of(rows, week: int, season=None) -> list:
    """D54/D59 as-of-publication-week cutoff.

    Press transcripts and GM trade rationales count strictly before week N; quote cards and player
    statements count through N. With ``season`` given (D59), rows from that season follow the as-of rule,
    rows from exactly the one prior season (season - 1) are settled history and all count, and older or
    future seasons never count."""
    if rows is None:
        return None
    w = int(week)
    season_i = int(season) if season is not None else None
    out = []
    for r in rows:
        rs = r.get("season")
        try:
            rs_i = int(rs) if rs is not None else None
        except (TypeError, ValueError):
            rs_i = None
        if season_i is not None and rs_i is not None:
            if rs_i == season_i - 1:
                out.append(r)
                continue
            if rs_i != season_i:
                continue
        wk = r.get("week")
        try:
            wk = int(wk) if wk is not None else None
        except (TypeError, ValueError):
            wk = None
        if r.get("source_kind") in BEFORE_WEEK_SOURCE_KINDS:
            if wk is not None and wk < w:
                out.append(r)
        elif wk is None or wk <= w:
            out.append(r)
    return out


def _order_recency(rows, season: int) -> list:
    """D59 recency weighting: current season first (weight 1.0), one prior season last (weight 0.25)."""
    season_i = int(season)
    out = []
    for r in rows or []:
        item = dict(r)
        try:
            rs = int(item.get("season")) if item.get("season") is not None else None
        except (TypeError, ValueError):
            rs = None
        item["recency_weight"] = 1.0 if rs == season_i else PRIOR_SEASON_WEIGHT
        out.append(item)
    out.sort(key=lambda r: (-float(r.get("recency_weight") or 0.0),
                            -int(r.get("week") or 0) if str(r.get("week") or "").lstrip("-").isdigit() else 0,
                            -int(r.get("quote_id") or 0) if str(r.get("quote_id") or "").isdigit() else 0))
    return out


# ------------------------------------------------------------------------------------------ transcript sync

def sync_press_transcripts(cur, season=None, week=None, before_week=None) -> dict:
    """Ingest CLOSED head-coach press-transcript answers/openings into the canonical quote ledger.

    Only ``pc.status = 'CLOSED'`` conferences, ``pt.speaker = 'SUBJECT'`` turns of kind ``ANSWER`` or ``OPENING``
    with ``pt.on_record`` true are ingested; reporter questions, off-record answers, NO_COMMENT and declined
    pressers are never stored. Idempotent per ``press:<conference>:turn:<turn>`` source_ref; a changed turn text
    supersedes the old row. Active press rows in the synced scope whose source turn is missing or no longer
    eligible are retired (lifecycle='retired'). A failed turn rolls back to its own savepoint and is counted in
    ``errors`` so later turns still land. Returns counts; never commits (caller manages the transaction)."""
    out = {"scanned": 0, "inserted": 0, "skipped": 0, "superseded": 0, "retired": 0, "errors": 0}
    if not tables_ready(cur) or not _press_tables_ready(cur):
        return out
    try:
        sql = ("/* q:quote_ledger_press_source */ "
               "SELECT pc.id, pc.season, pc.week, pc.game_id, pc.team_id, t.abbreviation, "
               "pc.subject_type, pc.subject_id, pc.subject_name, pt.id, pt.kind, pt.text "
               "FROM press_conferences pc "
               "JOIN press_turns pt ON pt.conference_id = pc.id "
               "LEFT JOIN teams t ON t.id = pc.team_id "
               "WHERE pc.status = 'CLOSED' AND pt.speaker = 'SUBJECT' "
               "AND pt.kind IN ('ANSWER', 'OPENING') AND pt.on_record = TRUE")
        params = []
        if season is not None:
            sql += " AND pc.season = %s"
            params.append(int(season))
        if week is not None:
            sql += " AND pc.week = %s"
            params.append(int(week))
        if before_week is not None:
            sql += " AND pc.week < %s"
            params.append(int(before_week))
        sql += " ORDER BY pc.season, pc.week, pc.id, pt.seq, pt.id"
        cur.execute(sql, tuple(params))
        rows = cur.fetchall()
    except Exception:
        out["errors"] += 1
        return out
    eligible_refs = set()
    for (conf_id, conf_season, conf_week, game_id, team_id, team_abbr, subject_type, subject_id,
         subject_name, turn_id, kind, text) in rows:
        out["scanned"] += 1
        clean = _clean_str(text).strip()
        clean_name = _clean_str(subject_name).strip()
        if not _is_speech(clean) or not clean_name:
            out["skipped"] += 1
            continue
        stype = "head_coach" if str(subject_type or "").lower() == "coach" else (
            "player" if str(subject_type or "").lower() == "player" else "other")
        if subject_type == "coach":
            person_key = f"coach:{subject_id}" if subject_id is not None else f"coach:{_slug(clean_name)}"
        elif subject_type == "player":
            person_key = f"player:{subject_id}" if subject_id is not None else f"player:{_slug(clean_name)}"
        else:
            person_key = f"other:{_slug(clean_name)}"
        source_ref = f"press:{conf_id}:turn:{turn_id}"
        topic = "opening statement" if str(kind).upper() == "OPENING" else "postgame press conference"
        eligible_refs.add(source_ref)
        sp = _savepoint(cur, "quote_ledger_sync_turn")
        try:
            cur.execute("/* q:quote_ledger_active */ SELECT id, version, quote_text "
                        "FROM quote_ledger_quotes WHERE source_ref = %s AND lifecycle = 'active'",
                        (source_ref,))
            existing = cur.fetchone()
            if existing and _norm(_clean_str(existing[2])) == _norm(clean):
                _release(cur, "quote_ledger_sync_turn", sp)
                out["skipped"] += 1
                continue
            supersedes_id, version = None, 1
            if existing:
                cur.execute("/* q:quote_ledger_supersede */ UPDATE quote_ledger_quotes "
                            "SET lifecycle = 'superseded' WHERE id = %s", (existing[0],))
                supersedes_id, version = existing[0], int(existing[1] or 1) + 1
                out["superseded"] += 1
            else:
                cur.execute("SELECT COALESCE(MAX(version), 0) FROM quote_ledger_quotes WHERE source_ref = %s",
                            (source_ref,))
                maxv = cur.fetchone()
                if maxv and maxv[0]:
                    version = int(maxv[0]) + 1
            voiced = derive_voiced_safe("press_transcript", "validated", "active")
            cur.execute(
                """/* q:quote_ledger_insert */ INSERT INTO quote_ledger_quotes
                   (card_id, speaker_type, speaker_id, person_key, speaker_name, team_id, team_abbr,
                    season, week, event, game_id, topic, quote_text, source_kind, source_ref,
                    conference_id, turn_id, facts_packet_hash, source_fact_ids, validation_status,
                    voiced_safe, supersedes_id, version, lifecycle, model, prompt_version)
                   VALUES (NULL, %s, %s, %s, %s, %s, %s, %s, %s, 'postgame_press', %s, %s, %s,
                           'press_transcript', %s, %s, %s, NULL, '[]'::jsonb, 'validated', %s, %s, %s,
                           'active', NULL, 'press_ingest_v1')
                   RETURNING id""",
                (stype, subject_id, person_key, clean_name, team_id, team_abbr,
                 int(conf_season), int(conf_week), game_id, topic, clean, source_ref, int(conf_id),
                 int(turn_id), voiced, supersedes_id, version))
            cur.fetchone()
            _release(cur, "quote_ledger_sync_turn", sp)
            out["inserted"] += 1
        except Exception:
            _rollback_sp(cur, "quote_ledger_sync_turn", sp)
            out["errors"] += 1
            continue
    # Retire active press rows in this sync scope whose source turn is gone or no longer eligible.
    try:
        rs = ("/* q:quote_ledger_press_active */ SELECT id, source_ref FROM quote_ledger_quotes "
              "WHERE lifecycle = 'active' AND source_kind = 'press_transcript' AND source_ref LIKE %s")
        rparams = ["press:%"]
        if season is not None:
            rs += " AND season = %s"
            rparams.append(int(season))
        if week is not None:
            rs += " AND week = %s"
            rparams.append(int(week))
        if before_week is not None:
            rs += " AND week < %s"
            rparams.append(int(before_week))
        cur.execute(rs, tuple(rparams))
        active_rows = cur.fetchall()
    except Exception:
        out["errors"] += 1
        return out
    for qid, source_ref in active_rows:
        if source_ref in eligible_refs:
            continue
        sp = _savepoint(cur, "quote_ledger_sync_retire")
        try:
            cur.execute("/* q:quote_ledger_retire */ UPDATE quote_ledger_quotes "
                        "SET lifecycle = 'retired' WHERE id = %s AND lifecycle = 'active'", (qid,))
            _release(cur, "quote_ledger_sync_retire", sp)
            out["retired"] += 1
        except Exception:
            _rollback_sp(cur, "quote_ledger_sync_retire", sp)
            out["errors"] += 1
    return out


def _upsert_source_quote(cur, *, source_ref, speaker_type, speaker_id, person_key, speaker_name,
                         team_id, team_abbr, season, week, event, topic, quote_text, source_kind,
                         exchange_id=None, source_fact_ids=None, prompt_version="source_sync_v1") -> str:
    """Insert/skip/supersede one canonical source quote inside its own savepoint (never commits)."""
    sp = _savepoint(cur, "quote_ledger_sync_source")
    try:
        cur.execute("/* q:quote_ledger_active */ SELECT id, version, quote_text "
                    "FROM quote_ledger_quotes WHERE source_ref = %s AND lifecycle = 'active'",
                    (source_ref,))
        existing = cur.fetchone()
        if existing and _norm(_clean_str(existing[2])) == _norm(quote_text):
            _release(cur, "quote_ledger_sync_source", sp)
            return "skipped"
        supersedes_id, version = None, 1
        if existing:
            cur.execute("/* q:quote_ledger_supersede */ UPDATE quote_ledger_quotes "
                        "SET lifecycle = 'superseded' WHERE id = %s", (existing[0],))
            supersedes_id, version = existing[0], int(existing[1] or 1) + 1
        else:
            cur.execute("SELECT COALESCE(MAX(version), 0) FROM quote_ledger_quotes WHERE source_ref = %s",
                        (source_ref,))
            maxv = cur.fetchone()
            if maxv and maxv[0]:
                version = int(maxv[0]) + 1
        voiced = derive_voiced_safe(source_kind, "validated", "active")
        cur.execute(
            """/* q:quote_ledger_source_insert */ INSERT INTO quote_ledger_quotes
               (card_id, speaker_type, speaker_id, person_key, speaker_name, team_id, team_abbr,
                season, week, event, game_id, topic, quote_text, source_kind, source_ref,
                conference_id, turn_id, exchange_id, facts_packet_hash, source_fact_ids,
                validation_status, voiced_safe, supersedes_id, version, lifecycle, model, prompt_version)
               VALUES (NULL, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, %s, %s,
                       NULL, NULL, %s, NULL, %s::jsonb, 'validated', %s, %s, %s, 'active', NULL, %s)
               RETURNING id""",
            (speaker_type, speaker_id, person_key, speaker_name, team_id, team_abbr,
             int(season), int(week), event, topic, quote_text, source_kind, source_ref,
             exchange_id, json.dumps(source_fact_ids or [], ensure_ascii=False), voiced,
             supersedes_id, version, prompt_version))
        cur.fetchone()
        _release(cur, "quote_ledger_sync_source", sp)
        return "superseded" if existing else "inserted"
    except Exception:
        _rollback_sp(cur, "quote_ledger_sync_source", sp)
        return "error"


def _retire_source_kind(cur, source_kind: str, eligible_refs: set, *, season=None, week=None,
                        before_week=None, ref_like="%") -> tuple:
    """Retire active rows of one source kind in scope whose source disappeared; (retired, errors)."""
    rs = ("/* q:quote_ledger_source_active */ SELECT id, source_ref FROM quote_ledger_quotes "
          "WHERE lifecycle = 'active' AND source_kind = %s AND source_ref LIKE %s")
    params = [source_kind, ref_like]
    if season is not None:
        rs += " AND season = %s"
        params.append(int(season))
    if week is not None:
        rs += " AND week = %s"
        params.append(int(week))
    if before_week is not None:
        rs += " AND week < %s"
        params.append(int(before_week))
    try:
        cur.execute(rs, tuple(params))
        active_rows = cur.fetchall()
    except Exception:
        return 0, 1
    retired, errors = 0, 0
    for qid, source_ref in active_rows or []:
        if source_ref in eligible_refs:
            continue
        sp = _savepoint(cur, "quote_ledger_sync_retire")
        try:
            cur.execute("/* q:quote_ledger_retire */ UPDATE quote_ledger_quotes "
                        "SET lifecycle = 'retired' WHERE id = %s AND lifecycle = 'active'", (qid,))
            _release(cur, "quote_ledger_sync_retire", sp)
            retired += 1
        except Exception:
            _rollback_sp(cur, "quote_ledger_sync_retire", sp)
            errors += 1
    return retired, errors


def sync_gm_trade_rationales(cur, season=None, week=None, before_week=None) -> dict:
    """Ingest canonical GM trade rationale (D59) from executed ``gm_trade_proposals`` rows (M-6234).

    Each side's rationale_a/b is a canonical GM statement attributed to the team's GM (gm_profiles tenure
    for the proposal season); a leading "GM Name: " prefix is stripped so the quote body matches what a
    writer quotes verbatim. Idempotent per ``trade:<proposal>:<side>``; changed text supersedes with a new
    version, and active rows in scope whose executed rationale disappeared are retired. Never commits."""
    out = {"scanned": 0, "inserted": 0, "skipped": 0, "superseded": 0, "retired": 0, "errors": 0}
    if not tables_ready(cur) or not _table_exists(cur, "public.gm_trade_proposals") \
            or not _table_exists(cur, "public.teams"):
        return out
    sql = ("/* q:quote_ledger_trade_source */ "
           "SELECT p.id, p.season, p.week, p.team_a_id, ta.abbreviation, p.rationale_a, "
           "p.team_b_id, tb.abbreviation, p.rationale_b, "
           "(SELECT g.gm_name FROM gm_profiles g WHERE g.team_id = p.team_a_id "
           " AND g.start_season <= p.season AND (g.end_season IS NULL OR g.end_season >= p.season) "
           " ORDER BY g.start_season DESC, g.id DESC LIMIT 1), "
           "(SELECT g.gm_name FROM gm_profiles g WHERE g.team_id = p.team_b_id "
           " AND g.start_season <= p.season AND (g.end_season IS NULL OR g.end_season >= p.season) "
           " ORDER BY g.start_season DESC, g.id DESC LIMIT 1) "
           "FROM gm_trade_proposals p JOIN teams ta ON ta.id = p.team_a_id "
           "JOIN teams tb ON tb.id = p.team_b_id "
           "WHERE p.status = 'EXECUTED' "
           "AND (COALESCE(btrim(p.rationale_a), '') <> '' OR COALESCE(btrim(p.rationale_b), '') <> '')")
    params = []
    if season is not None:
        sql += " AND p.season = %s"
        params.append(int(season))
    if week is not None:
        sql += " AND p.week = %s"
        params.append(int(week))
    if before_week is not None:
        sql += " AND p.week < %s"
        params.append(int(before_week))
    sql += " ORDER BY p.season, p.week, p.id"
    try:
        cur.execute(sql, tuple(params))
        rows = cur.fetchall()
    except Exception:
        out["errors"] += 1
        return out
    eligible = set()
    for (pid, pseason, pweek, ta_id, ta_abbr, rationale_a,
         tb_id, tb_abbr, rationale_b, gm_a, gm_b) in rows or []:
        for side, tid, abbr, text, gm in (("a", ta_id, ta_abbr, rationale_a, gm_a),
                                           ("b", tb_id, tb_abbr, rationale_b, gm_b)):
            raw = _clean_str(text).strip()
            if not raw:
                continue
            out["scanned"] += 1
            gm_clean = _clean_str(gm).strip()
            body = raw
            if gm_clean:
                prefix = re.match(rf"^{re.escape(gm_clean)}\s*:\s*", body, re.I)
                if prefix:
                    body = body[prefix.end():].strip()
            else:
                m = re.match(r"^([A-Z][A-Za-z'\u2019 .-]{1,60}):\s+(.*)$", body, re.S)
                if m and len(m.group(2).strip()) >= 8:
                    gm_clean, body = m.group(1).strip(), m.group(2).strip()
            if not gm_clean or not _is_speech(body):
                out["skipped"] += 1
                continue
            source_ref = f"trade:{pid}:{side}"
            eligible.add(source_ref)
            result = _upsert_source_quote(
                cur, source_ref=source_ref, speaker_type="gm", speaker_id=None,
                person_key=f"gm:{_slug(gm_clean)}", speaker_name=gm_clean, team_id=tid, team_abbr=abbr,
                season=int(pseason), week=int(pweek), event="trade_rationale", topic="trade rationale",
                quote_text=body, source_kind="gm_trade_rationale", exchange_id=f"trade:{pid}",
                source_fact_ids=[f"trade:{pid}"], prompt_version="gm_trade_rationale_sync_v1")
            if result == "superseded":
                out["superseded"] += 1
                out["inserted"] += 1
            elif result in ("inserted", "skipped"):
                out[result] += 1
            else:
                out["errors"] += 1
    retired, errors = _retire_source_kind(
        cur, "gm_trade_rationale", eligible, season=season, week=week, before_week=before_week,
        ref_like="trade:%")
    out["retired"] += retired
    out["errors"] += errors
    return out


def sync_player_statements(cur, season=None, week=None, before_week=None) -> dict:
    """Ingest canonical public player statements (D59) from ``agent_loop_decisions`` LEAK rows (M-6234).

    Only ``kind='LEAK' AND visibility='public'`` rows are canonical; the recorded statement text (or the
    player loop's figure-free template when the row has no model text) is stored verbatim for the named
    player. Idempotent per ``statement:<league>:<season>:<tick>:<subject>``; changed text supersedes, and
    active rows in scope whose statement disappeared are retired. Never commits."""
    out = {"scanned": 0, "inserted": 0, "skipped": 0, "superseded": 0, "retired": 0, "errors": 0}
    if not tables_ready(cur) or not _table_exists(cur, "public.agent_loop_decisions"):
        return out
    team_map = _team_lookup(cur)
    sql = ("/* q:quote_ledger_statement_source */ SELECT league_id, season, tick, subject_key, text, facts "
           "FROM agent_loop_decisions WHERE kind = 'LEAK' AND visibility = 'public'")
    params = []
    if season is not None:
        sql += " AND season = %s"
        params.append(int(season))
    if week is not None:
        sql += " AND tick = %s"
        params.append(int(week))
    if before_week is not None:
        sql += " AND tick < %s"
        params.append(int(before_week))
    sql += " ORDER BY season, tick, subject_key"
    try:
        cur.execute(sql, tuple(params))
        rows = cur.fetchall()
    except Exception:
        out["errors"] += 1
        return out
    eligible = set()
    for (league_id, s, tick, subject_key, text, facts) in rows or []:
        out["scanned"] += 1
        facts_data = _loads(facts, {})
        if not isinstance(facts_data, dict):
            facts_data = {}
        pid = facts_data.get("player_id")
        name = _clean_str(facts_data.get("player") or "").strip()
        if pid is None or not name:
            out["skipped"] += 1
            continue
        statement = _clean_str(text).strip()
        if not statement:
            try:
                from engines.agent_loops.player import statement_text
                statement = statement_text(facts_data)
            except Exception:
                statement = ""
        if not _is_speech(statement):
            out["skipped"] += 1
            continue
        source_ref = f"statement:{league_id}:{int(s)}:{int(tick)}:{subject_key}"[:160]
        eligible.add(source_ref)
        team_label = _clean_str(facts_data.get("team") or "").strip()
        tid, abbr = team_map.get(team_label.lower(), (None, None)) if team_label else (None, None)
        result = _upsert_source_quote(
            cur, source_ref=source_ref, speaker_type="player", speaker_id=pid,
            person_key=f"player:{pid}", speaker_name=name, team_id=tid, team_abbr=abbr,
            season=int(s), week=int(tick), event="player_statement", topic="contract statement",
            quote_text=statement, source_kind="player_statement", exchange_id=str(subject_key)[:120],
            source_fact_ids=[f"statement:{pid}:{int(s)}:{int(tick)}"],
            prompt_version="player_statement_sync_v1")
        if result == "superseded":
            out["superseded"] += 1
            out["inserted"] += 1
        elif result in ("inserted", "skipped"):
            out[result] += 1
        else:
            out["errors"] += 1
    retired, errors = _retire_source_kind(
        cur, "player_statement", eligible, season=season, week=week, before_week=before_week,
        ref_like="statement:%")
    out["retired"] += retired
    out["errors"] += errors
    return out


def sync_canonical_sources(cur, season=None, week=None, before_week=None) -> dict:
    """Sync all canonical quote sources in one call (press transcripts, GM rationales, player statements)."""
    press = sync_press_transcripts(cur, season=season, week=week, before_week=before_week)
    trade = sync_gm_trade_rationales(cur, season=season, week=week, before_week=before_week)
    player = sync_player_statements(cur, season=season, week=week, before_week=before_week)
    out = {"press_transcript": press, "gm_trade_rationale": trade, "player_statement": player}
    for key in ("scanned", "inserted", "skipped", "superseded", "retired", "errors"):
        out[key] = sum(int((part or {}).get(key) or 0) for part in (press, trade, player))
    return out


# --------------------------------------------------------------------------------------------- card store

def store_card(cur, record: dict, replace_rejected: bool = False) -> dict:
    """Store one validated (or empty/rejected provenance-only) quote card and its quote row.

    Never stores unvalidated quote text: a card not marked ``validated`` records only its provenance. Replaying
    the same team-week speaker is a no-op (returns ``card_id: None``); ``replace_rejected=True`` (on-demand
    retry) refreshes an existing rejected card in place. Work runs inside one savepoint per card so a database
    error leaves the caller's transaction usable and returns the error. Never commits."""
    if not tables_ready(cur):
        return {"card_id": None, "quote_id": None, "quotes": 0}
    speaker = record.get("speaker") or {}
    team_abbr = _clean_str(record.get("team_abbr") or "\u2014")[:8].upper()
    season, week = int(record["season"]), int(record["week"])
    stype = str(speaker.get("speaker_type") or record.get("speaker_type") or "player").lower()
    if stype not in ("player", "coordinator", "gm"):
        stype = "player"
    person = _clean_str(speaker.get("person_key") or record.get("person_key")
                        or f"{stype}:{_slug(speaker.get('speaker_name') or speaker.get('name'))}")[:100]
    speaker_name = _clean_str(speaker.get("speaker_name") or speaker.get("name") or person)[:160]
    speaker_id = speaker.get("speaker_id") if speaker.get("speaker_id") is not None else speaker.get("id")
    topic_val = _clean_str(record.get("topic") or "")[:160]
    topic = topic_val or None
    validation_status = str(record.get("validation_status") or "validated")
    if validation_status not in ("validated", "empty", "rejected"):
        validation_status = "rejected"
    voiced_device_safe = bool(record.get("voiced_safe", True))
    model = _clean_str(record.get("model") or "") or None
    prompt_version = _clean_str(record.get("prompt_version") or "quote_card_v1")[:32]
    packet_hash = _clean_str(record.get("facts_packet_hash") or "")[:64]
    validation = record.get("validation") or {}
    if validation_status != "validated":
        topic = None
        issues = validation.get("issues") if isinstance(validation, dict) else None
        kinds = list(validation.get("issue_kinds") or []) if isinstance(validation, dict) else []
        counts = dict(validation.get("issue_counts") or {}) if isinstance(validation, dict) else {}
        if not kinds and not counts:
            for issue in issues or []:
                kind = _clean_str((issue or {}).get("kind") if isinstance(issue, dict) else issue)[:64] or "issue"
                kinds.append(kind)
                counts[kind] = counts.get(kind, 0) + 1
        validation = {"issue_kinds": [_clean_str(k)[:64] for k in kinds],
                      "issue_counts": {_clean_str(k)[:64]: int(v) for k, v in counts.items()},
                      "attempts": int(validation.get("attempts") or 0)
                      if isinstance(validation, dict) else 0}
    validation_json = json.dumps(_clean_json(validation), ensure_ascii=False, default=str)
    sp = _savepoint(cur, "quote_ledger_card")
    try:
        cur.execute(
            """/* q:quote_ledger_card_insert */ INSERT INTO quote_ledger_cards
               (team_id, team_abbr, season, week, speaker_type, speaker_id, person_key, speaker_name,
                topic, model, prompt_version, facts_packet_hash, validation_status, voiced_safe, validation)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
               ON CONFLICT (team_abbr, season, week, speaker_type, person_key) DO NOTHING
               RETURNING id""",
            (record.get("team_id"), team_abbr, season, week, stype, speaker_id, person, speaker_name,
             topic, model, prompt_version, packet_hash, validation_status, voiced_device_safe, validation_json))
        row = cur.fetchone()
        if not row and replace_rejected:
            cur.execute(
                """/* q:quote_ledger_card_replace */ UPDATE quote_ledger_cards
                   SET topic = %s, model = %s, prompt_version = %s, facts_packet_hash = %s,
                       validation_status = %s, voiced_safe = %s, validation = %s::jsonb
                   WHERE team_abbr = %s AND season = %s AND week = %s AND speaker_type = %s
                     AND person_key = %s AND validation_status = 'rejected'
                   RETURNING id""",
                (topic, model, prompt_version, packet_hash, validation_status, voiced_device_safe,
                 validation_json, team_abbr, season, week, stype, person))
            row = cur.fetchone()
        if not row:
            _release(cur, "quote_ledger_card", sp)
            return {"card_id": None, "quote_id": None, "quotes": 0}
        card_id = row[0] if isinstance(row, (tuple, list)) else row
        text = _clean_str(record.get("quote_text") or "").strip()
        if validation_status != "validated" or not text:
            _release(cur, "quote_ledger_card", sp)
            return {"card_id": card_id, "quote_id": None, "quotes": 0}
        source_kind = str(record.get("source_kind") or "quote_card")
        if source_kind not in SOURCE_KINDS:
            source_kind = "quote_card"
        event = str(record.get("event") or "weekly_availability")
        if event not in ("postgame_press", "weekly_availability", "quote_card", "trade_rationale",
                         "player_statement", "other"):
            event = "weekly_availability"
        voiced = derive_voiced_safe(source_kind, "validated", "active")
        source_ref = f"card:{card_id}"
        fact_ids = record.get("source_fact_ids") or []
        if not isinstance(fact_ids, list):
            fact_ids = []
        fact_ids = [_clean_str(x) for x in fact_ids]
        cur.execute(
            """/* q:quote_ledger_quote_insert */ INSERT INTO quote_ledger_quotes
               (card_id, speaker_type, speaker_id, person_key, speaker_name, team_id, team_abbr,
                season, week, event, game_id, topic, quote_text, source_kind, source_ref,
                conference_id, turn_id, exchange_id, facts_packet_hash, source_fact_ids,
                validation_status, voiced_safe, supersedes_id, version, lifecycle, model, prompt_version)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                       NULL, NULL, NULL, %s, %s::jsonb, 'validated', %s, NULL, 1, 'active', %s, %s)
               RETURNING id""",
            (card_id, stype, speaker_id, person, speaker_name, record.get("team_id"), team_abbr,
             season, week, event, record.get("game_id"), topic, text, source_kind, source_ref,
             packet_hash, json.dumps(fact_ids, ensure_ascii=False), voiced, model, prompt_version))
        qrow = cur.fetchone()
        qid = qrow[0] if qrow and isinstance(qrow, (tuple, list)) else (qrow if qrow is not None else None)
        _release(cur, "quote_ledger_card", sp)
        return {"card_id": card_id, "quote_id": qid, "quotes": 1 if qid is not None else 0}
    except Exception as exc:
        _rollback_sp(cur, "quote_ledger_card", sp)
        return {"card_id": None, "quote_id": None, "quotes": 0,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


# ------------------------------------------------------------------------------------------------ readers

def fetch_ledger_quotes(cur, *, season=None, week=None, before_week=None, week_lte=None, team_id=None,
                        team_ids=None, team_abbr=None, speaker=None, topic=None, include_superseded=False,
                        limit=None):
    """Canonical ledger rows matching the filters, newest first; [] when the tables are absent or the result is
    empty, None when an existing tables read fails (unreadable ledger, savepoint rolled back)."""
    if not tables_ready(cur):
        return []
    where, params = [], []
    if not include_superseded:
        where.append("q.lifecycle = 'active'")
    if season is not None:
        where.append("q.season = %s")
        params.append(int(season))
    if week is not None:
        where.append("q.week = %s")
        params.append(int(week))
    if before_week is not None:
        where.append("q.week < %s")
        params.append(int(before_week))
    if week_lte is not None:
        where.append("q.week <= %s")
        params.append(int(week_lte))
    if team_id is not None:
        where.append("q.team_id = %s")
        params.append(int(team_id))
    if team_ids is not None:
        ids = [int(x) for x in team_ids if x is not None]
        if not ids:
            return []
        where.append("q.team_id = ANY(%s)")
        params.append(ids)
    if team_abbr:
        where.append("UPPER(q.team_abbr) = UPPER(%s)")
        params.append(str(team_abbr))
    if speaker:
        where.append("LOWER(q.speaker_name) = LOWER(%s)")
        params.append(str(speaker))
    if topic:
        where.append("q.topic ILIKE %s")
        params.append(f"%{topic}%")
    return _fetch_quote_row(cur, " AND ".join(where), tuple(params), limit=limit)


def _window_rows(cur, season: int, week: int = None, *, team_id=None, team_ids=None,
                 speaker=None, topic=None) -> list:
    """Current-season rows (as-of ``week`` when given) plus the one prior season's settled rows (D59).

    Returns None when either read is unreadable (distinct from a readable empty ledger)."""
    current = fetch_ledger_quotes(cur, season=season, week_lte=week, team_id=team_id,
                                  team_ids=team_ids, speaker=speaker, topic=topic)
    if current is None:
        return None
    rows = list(current)
    if int(season) > 1:
        prior = fetch_ledger_quotes(cur, season=int(season) - 1, team_id=team_id, team_ids=team_ids,
                                    speaker=speaker, topic=topic)
        if prior is None:
            return None
        rows.extend(prior)
    return rows


def ledger_entries_for_gate(cur, season: int, week: int, team_ids=None):
    """Canonical ledger rows as-of publication ``week`` for the strict deterministic gate.

    Returns None when the ledger tables are absent or unreadable (fail-open: the caller keeps T-13 behaviour).
    Returns a list (possibly empty) when the ledger is readable; an empty list still rejects invented named
    quotes under D54. Press transcripts and GM trade rationales count only from strictly earlier weeks; quote
    cards and player statements count through week N (D59). Only the current season and one prior season
    (``season - 1``, strongly down-weighted but quotable) are included; older and future seasons never are.
    No row cap: every active as-of row must reach the gate (M-5800 M2)."""
    if not tables_ready(cur):
        return None
    rows = _window_rows(cur, season, week, team_ids=team_ids)
    if rows is None:
        return None
    rows = _order_recency(_filter_as_of(rows, week, season=season), season)
    return [{
        "quote_id": r.get("quote_id"), "speaker": r.get("speaker_name"), "person_key": r.get("person_key"),
        "text": r.get("text"), "source_kind": r.get("source_kind"), "season": r.get("season"),
        "week": r.get("week"), "team_id": r.get("team_id"), "team_abbr": r.get("team_abbr"),
        "event": r.get("event"), "topic": r.get("topic"), "voiced_safe": bool(r.get("voiced_safe")),
        "speaker_type": r.get("speaker_type"), "recency_weight": r.get("recency_weight"),
    } for r in rows]


def brief_block(cur, team_id, season: int, week: int, limit: int = 8):
    """The beat/article brief's ``quote_ledger`` block (D54/D59), or None when there are no quotes/table
    missing/unreadable. As-of week: press transcripts and GM rationales strictly before N, quote cards and
    player statements through N. Current-season quotes come first; at most one prior season is included,
    strongly down-weighted (PRIOR_SEASON_WEIGHT)."""
    if team_id is None:
        return None
    rows = _window_rows(cur, season, week, team_id=team_id)
    if rows is None:
        return None
    rows = _order_recency(_filter_as_of(rows, week, season=season), season)[:max(1, int(limit or 8))]
    if not rows:
        return None
    return {
        "note": ("Canonical quote ledger (D54/D59). Quote a named person only verbatim from these entries or "
                 "get_quotes; current-season quotes come first and at most one prior season is included, "
                 "strongly down-weighted. If no ledger quote exists, paraphrase or analyze. Head coaches "
                 "remain transcript-only. Never invent a named quote."),
        "quotes": [{
            "quote_id": r["quote_id"], "speaker": r["speaker_name"], "speaker_type": r["speaker_type"],
            "event": r.get("event"), "topic": r.get("topic"), "season": r.get("season"), "week": r.get("week"),
            "source_kind": r.get("source_kind"), "voiced_safe": bool(r.get("voiced_safe")),
            "recency_weight": r.get("recency_weight"),
            "text": r.get("text"),
        } for r in rows],
    }


def format_ledger_brief(rows: list, season: int, as_of_week: int, team_label: str = None) -> dict:
    """Structured output shared by the get_quotes tool and tests."""
    return {
        "season": int(season), "as_of_week": int(as_of_week),
        "team": team_label,
        "note": ("Canonical quote ledger (D54/D59): quote named people only verbatim from these entries; "
                 "current-season quotes come first and at most one prior season is included, strongly "
                 "down-weighted. If no quote exists for that person, paraphrase or analyze. Head coaches are "
                 "quoted only from press transcripts. Never invent a named quote."),
        "quotes": [{
            "quote_id": r.get("quote_id"), "speaker": r.get("speaker_name") or r.get("speaker"),
            "speaker_type": r.get("speaker_type"), "person_key": r.get("person_key"),
            "team": r.get("team_abbr"), "season": r.get("season"), "week": r.get("week"),
            "event": r.get("event"), "topic": r.get("topic"), "text": r.get("text"),
            "source_kind": r.get("source_kind"), "voiced_safe": bool(r.get("voiced_safe", True)),
            "recency_weight": r.get("recency_weight"),
        } for r in (rows or [])],
    }


def get_quotes(team_identifier: str = "", season: int = 0, week: int = 0, speaker: str = "",
               topic: str = "", limit: int = 20) -> str:
    """Read-only writer/social tool: canonical quote ledger entries as-of publication week.

    H4: the article writer's run context always clamps the read (never a future week), and a season later than
    the context season returns no quotes. Press transcripts count only before the as-of week; quote cards
    through it. Missing/unreadable ledger tables fail open. Never writes."""
    try:
        import psycopg
        from db.db_handler import DatabaseHandler
        with psycopg.connect(DatabaseHandler().db_conn_info) as conn, conn.cursor() as cur:
            if not tables_ready(cur):
                return json.dumps({"quotes": [], "note": "Canonical quote ledger tables are not installed."})
            from newsroom import run_context as rc
            ctx_season = rc.context_season()
            ctx_week = rc.context_week()
            if season and int(season):
                season_i = int(season)
            elif ctx_season is not None:
                season_i = int(ctx_season)
            else:
                cur.execute("SELECT current_season FROM league_state ORDER BY id LIMIT 1")
                row = cur.fetchone()
                season_i = int(row[0]) if row and row[0] else 0
            team_id, team_label = None, None
            if team_identifier:
                cur.execute("SELECT id, abbreviation, name, city FROM teams "
                            "WHERE abbreviation ILIKE %s OR name ILIKE %s OR city ILIKE %s ORDER BY id LIMIT 1",
                            (team_identifier, team_identifier, team_identifier))
                trow = cur.fetchone()
                if not trow:
                    return json.dumps({"quotes": [], "error": f"No team matches '{team_identifier}'."})
                team_id, team_label = trow[0], f"{trow[3] or ''} {trow[2] or ''}".strip() or trow[1]
            if ctx_season is not None and season_i > int(ctx_season):
                return json.dumps(format_ledger_brief([], season_i, 0, team_label),
                                  ensure_ascii=False, indent=2, default=str)
            requested = int(week) if week and int(week) > 0 else None
            if ctx_season is not None and season_i == int(ctx_season) and ctx_week is not None:
                cutoff = int(ctx_week)
            else:
                try:
                    cut = rc.cutoff_week(season_i)
                    cutoff = int(cut) if cut is not None else None
                except Exception:
                    cutoff = None
            if cutoff is not None:
                as_of = min(requested, cutoff) if requested is not None else cutoff
            elif requested is not None:
                as_of = requested
            else:
                try:
                    cur.execute("SELECT current_week FROM league_state ORDER BY id LIMIT 1")
                    row = cur.fetchone()
                    as_of = int(row[0]) if row and row[0] is not None else 23
                except Exception:
                    as_of = 23
            rows = _window_rows(cur, season_i, as_of, team_id=team_id,
                                speaker=speaker or None, topic=topic or None)
            if rows is None:
                return json.dumps({"quotes": [], "note": "Canonical quote ledger is unreadable; fail open."})
            rows = _order_recency(_filter_as_of(rows, as_of, season=season_i), season_i)
            max_rows = max(1, int(limit or 20))
            rows = rows[:max_rows]
            return json.dumps(format_ledger_brief(rows, season_i, as_of, team_label),
                              ensure_ascii=False, indent=2, default=str)
    except Exception as exc:  # noqa: BLE001 - tool failure is fail-open, never a write-path error
        return f"Error: {str(exc)}"
