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

SOURCE_KINDS = ("press_transcript", "simulated_availability", "quote_card")
VOICED_SAFE_SOURCES = frozenset(SOURCE_KINDS)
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


def tables_ready(cur) -> bool:
    """True when both quote ledger tables exist (never raises)."""
    return _table_exists(cur, "public.quote_ledger_cards") and _table_exists(cur, "public.quote_ledger_quotes")


def _press_tables_ready(cur) -> bool:
    return _table_exists(cur, "public.press_conferences") and _table_exists(cur, "public.press_turns")


def _is_speech(text: str) -> bool:
    clean = (text or "").strip()
    return len(clean) >= 8 and len(re.findall(r"[A-Za-z0-9]+", clean)) >= 2


def _row_quote(row) -> dict:
    item = dict(zip(QUOTE_FIELDS, row))
    item["source_fact_ids"] = _loads(item.get("source_fact_ids"), []) or []
    if isinstance(item.get("created_at"), (datetime,)):
        item["created_at"] = item["created_at"].isoformat()
    return item


def _fetch_quote_row(cur, where: str, params: tuple, order: str = "q.week DESC, q.id DESC", limit: int = None):
    """

    Query ``quote_ledger_quotes`` with the shared column list; returns [] on any read error (fail-open)."""
    try:
        sql = f"/* q:quote_ledger_select */ SELECT {QUOTE_COLUMNS} FROM quote_ledger_quotes q"
        if where:
            sql += " WHERE " + where
        sql += " ORDER BY " + order
        if limit:
            sql += " LIMIT %s"
            params = tuple(params) + (int(limit),)
        cur.execute(sql, tuple(params))
        return [_row_quote(r) for r in cur.fetchall()]
    except Exception:
        return []


# ------------------------------------------------------------------------------------------ transcript sync

def sync_press_transcripts(cur, season=None, week=None, before_week=None) -> dict:
    """Ingest CLOSED head-coach press-transcript answers/openings into the canonical quote ledger.

    Only ``pc.status = 'CLOSED'`` conferences, ``pt.speaker = 'SUBJECT'`` turns of kind ``ANSWER`` or ``OPENING``
    with ``pt.on_record`` true are ingested; reporter questions, off-record answers, NO_COMMENT and declined
    pressers are never stored. Idempotent per ``press:<conference>:turn:<turn>`` source_ref; a changed turn text
    supersedes the old row. Returns counts; never commits (caller manages the transaction)."""
    out = {"scanned": 0, "inserted": 0, "skipped": 0, "superseded": 0}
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
        return out
    for (conf_id, conf_season, conf_week, game_id, team_id, team_abbr, subject_type, subject_id,
         subject_name, turn_id, kind, text) in rows:
        out["scanned"] += 1
        clean = (text or "").strip()
        if not _is_speech(clean) or not (subject_name or "").strip():
            out["skipped"] += 1
            continue
        stype = "head_coach" if str(subject_type or "").lower() == "coach" else (
            "player" if str(subject_type or "").lower() == "player" else "other")
        if subject_type == "coach":
            person_key = f"coach:{subject_id}" if subject_id is not None else f"coach:{_slug(subject_name)}"
        elif subject_type == "player":
            person_key = f"player:{subject_id}" if subject_id is not None else f"player:{_slug(subject_name)}"
        else:
            person_key = f"other:{_slug(subject_name)}"
        source_ref = f"press:{conf_id}:turn:{turn_id}"
        topic = "opening statement" if str(kind).upper() == "OPENING" else "postgame press conference"
        try:
            cur.execute("/* q:quote_ledger_active */ SELECT id, version, quote_text "
                        "FROM quote_ledger_quotes WHERE source_ref = %s AND lifecycle = 'active'",
                        (source_ref,))
            existing = cur.fetchone()
            if existing and _norm(existing[2]) == _norm(clean):
                out["skipped"] += 1
                continue
            supersedes_id, version = None, 1
            if existing:
                cur.execute("/* q:quote_ledger_supersede */ UPDATE quote_ledger_quotes "
                            "SET lifecycle = 'superseded' WHERE id = %s", (existing[0],))
                supersedes_id, version = existing[0], int(existing[1] or 1) + 1
                out["superseded"] += 1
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
                (stype, subject_id, person_key, str(subject_name).strip(), team_id, team_abbr,
                 int(conf_season), int(conf_week), game_id, topic, clean, source_ref, int(conf_id),
                 int(turn_id), voiced, supersedes_id, version))
            cur.fetchone()
            out["inserted"] += 1
        except Exception:
            continue
    return out


# --------------------------------------------------------------------------------------------- card store

def store_card(cur, record: dict) -> dict:
    """Store one validated (or empty/rejected provenance-only) quote card and its quote row.

    Never stores unvalidated quote text: a card not marked ``validated`` records only its provenance. Replaying
    the same team-week speaker is a no-op (returns ``card_id: None``). Never commits."""
    if not tables_ready(cur):
        return {"card_id": None, "quote_id": None, "quotes": 0}
    speaker = record.get("speaker") or {}
    team_abbr = str(record.get("team_abbr") or "\u2014")[:8].upper()
    season, week = int(record["season"]), int(record["week"])
    stype = str(speaker.get("speaker_type") or record.get("speaker_type") or "player").lower()
    if stype not in ("player", "coordinator", "gm"):
        stype = "player"
    person = str(speaker.get("person_key") or record.get("person_key")
                 or f"{stype}:{_slug(speaker.get('speaker_name') or speaker.get('name'))}")
    speaker_name = str(speaker.get("speaker_name") or speaker.get("name") or person)[:160]
    speaker_id = speaker.get("speaker_id") if speaker.get("speaker_id") is not None else speaker.get("id")
    topic = (record.get("topic") or "")[:160] or None
    validation_status = str(record.get("validation_status") or "validated")
    if validation_status not in ("validated", "empty", "rejected"):
        validation_status = "rejected"
    voiced_device_safe = bool(record.get("voiced_safe", True))
    try:
        cur.execute(
            """/* q:quote_ledger_card_insert */ INSERT INTO quote_ledger_cards
               (team_id, team_abbr, season, week, speaker_type, speaker_id, person_key, speaker_name,
                topic, model, prompt_version, facts_packet_hash, validation_status, voiced_safe, validation)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
               ON CONFLICT (team_abbr, season, week, speaker_type, person_key) DO NOTHING
               RETURNING id""",
            (record.get("team_id"), team_abbr, season, week, stype, speaker_id, person, speaker_name,
             topic, record.get("model"), record.get("prompt_version") or "quote_card_v1",
             record.get("facts_packet_hash") or "", validation_status, voiced_device_safe,
             json.dumps(record.get("validation") or {}, ensure_ascii=False, default=str)))
        row = cur.fetchone()
    except Exception:
        return {"card_id": None, "quote_id": None, "quotes": 0}
    if not row:
        return {"card_id": None, "quote_id": None, "quotes": 0}
    card_id = row[0] if isinstance(row, (tuple, list)) else row
    text = str(record.get("quote_text") or "").strip()
    if validation_status != "validated" or not text:
        return {"card_id": card_id, "quote_id": None, "quotes": 0}
    source_kind = str(record.get("source_kind") or "quote_card")
    if source_kind not in SOURCE_KINDS:
        source_kind = "quote_card"
    event = str(record.get("event") or "weekly_availability")
    if event not in ("postgame_press", "weekly_availability", "quote_card", "other"):
        event = "weekly_availability"
    voiced = derive_voiced_safe(source_kind, "validated", "active")
    source_ref = f"card:{card_id}"
    fact_ids = record.get("source_fact_ids") or []
    if not isinstance(fact_ids, list):
        fact_ids = []
    try:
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
             record.get("facts_packet_hash"), json.dumps(fact_ids, ensure_ascii=False),
             voiced, record.get("model"), record.get("prompt_version") or "quote_card_v1"))
        qrow = cur.fetchone()
        qid = qrow[0] if qrow and isinstance(qrow, (tuple, list)) else (qrow if qrow is not None else None)
        return {"card_id": card_id, "quote_id": qid, "quotes": 1 if qid is not None else 0}
    except Exception:
        return {"card_id": card_id, "quote_id": None, "quotes": 0}


# ------------------------------------------------------------------------------------------------ readers

def fetch_ledger_quotes(cur, *, season=None, week=None, before_week=None, week_lte=None, team_id=None,
                        team_ids=None, team_abbr=None, speaker=None, topic=None, include_superseded=False,
                        limit=None) -> list:
    """Canonical ledger rows matching the filters, newest first; [] when the tables are absent/unreadable."""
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


def ledger_entries_for_gate(cur, season: int, week: int, team_ids=None):
    """Canonical ledger rows as-of publication ``week`` for the strict deterministic gate.

    Returns None when the ledger tables are absent (fail-open: the caller keeps T-13 behaviour). Returns a list
    (possibly empty) when the ledger is active; an empty list still rejects invented named quotes under D54."""
    if not tables_ready(cur):
        return None
    rows = fetch_ledger_quotes(cur, season=season, week_lte=week, team_ids=team_ids, limit=500)
    return [{
        "quote_id": r.get("quote_id"), "speaker": r.get("speaker_name"), "person_key": r.get("person_key"),
        "text": r.get("text"), "source_kind": r.get("source_kind"), "season": r.get("season"),
        "week": r.get("week"), "team_id": r.get("team_id"), "team_abbr": r.get("team_abbr"),
        "event": r.get("event"), "topic": r.get("topic"), "voiced_safe": bool(r.get("voiced_safe")),
    } for r in rows]


def brief_block(cur, team_id, season: int, week: int, limit: int = 8):
    """The beat/article brief's ``quote_ledger`` block (D54), or None when there are no quotes/table missing."""
    if team_id is None:
        return None
    rows = fetch_ledger_quotes(cur, season=season, week_lte=week, team_id=team_id, limit=limit)
    if not rows:
        return None
    return {
        "note": ("Canonical quote ledger (D54). Quote a named person only verbatim from these entries or "
                 "get_quotes; if no ledger quote exists, paraphrase or analyze. Head coaches remain "
                 "transcript-only. Never invent a named quote."),
        "quotes": [{
            "quote_id": r["quote_id"], "speaker": r["speaker_name"], "speaker_type": r["speaker_type"],
            "event": r.get("event"), "topic": r.get("topic"), "season": r.get("season"), "week": r.get("week"),
            "source_kind": r.get("source_kind"), "voiced_safe": bool(r.get("voiced_safe")),
            "text": r.get("text"),
        } for r in rows],
    }


def format_ledger_brief(rows: list, season: int, as_of_week: int, team_label: str = None) -> dict:
    """Structured output shared by the get_quotes tool and tests."""
    return {
        "season": int(season), "as_of_week": int(as_of_week),
        "team": team_label,
        "note": ("Canonical quote ledger (D54): quote named people only verbatim from these entries; if no quote "
                 "exists for that person, paraphrase or analyze. Head coaches are quoted only from press "
                 "transcripts. Never invent a named quote."),
        "quotes": [{
            "quote_id": r.get("quote_id"), "speaker": r.get("speaker_name") or r.get("speaker"),
            "speaker_type": r.get("speaker_type"), "person_key": r.get("person_key"),
            "team": r.get("team_abbr"), "season": r.get("season"), "week": r.get("week"),
            "event": r.get("event"), "topic": r.get("topic"), "text": r.get("text"),
            "source_kind": r.get("source_kind"), "voiced_safe": bool(r.get("voiced_safe", True)),
        } for r in (rows or [])],
    }


def get_quotes(team_identifier: str = "", season: int = 0, week: int = 0, speaker: str = "",
               topic: str = "", limit: int = 20) -> str:
    """Read-only writer/social tool: canonical quote ledger entries as-of publication week.

    Returns JSON text; never writes. Missing ledger tables return a plain no-ledger message (fail-open)."""
    try:
        import psycopg
        from db.db_handler import DatabaseHandler
        with psycopg.connect(DatabaseHandler().db_conn_info) as conn, conn.cursor() as cur:
            if not tables_ready(cur):
                return json.dumps({"quotes": [], "note": "Canonical quote ledger tables are not installed."})
            if not season:
                try:
                    from newsroom.run_context import context_season
                    ctx = context_season()
                except Exception:
                    ctx = None
                if ctx:
                    season = int(ctx)
                else:
                    cur.execute("SELECT current_season FROM league_state ORDER BY id LIMIT 1")
                    row = cur.fetchone()
                    season = int(row[0]) if row and row[0] else 0
            as_of = int(week) if week else None
            if as_of is None:
                try:
                    from newsroom.run_context import cutoff_week
                    cut = cutoff_week(int(season))
                    as_of = int(cut) if cut is not None else None
                except Exception:
                    as_of = None
            if as_of is None:
                cur.execute("SELECT current_week FROM league_state ORDER BY id LIMIT 1")
                row = cur.fetchone()
                as_of = int(row[0]) if row and row[0] else 23
            team_id, team_label = None, None
            if team_identifier:
                cur.execute("SELECT id, abbreviation, name, city FROM teams "
                            "WHERE abbreviation ILIKE %s OR name ILIKE %s OR city ILIKE %s ORDER BY id LIMIT 1",
                            (team_identifier, team_identifier, team_identifier))
                trow = cur.fetchone()
                if not trow:
                    return json.dumps({"quotes": [], "error": f"No team matches '{team_identifier}'."})
                team_id, team_label = trow[0], f"{trow[3] or ''} {trow[2] or ''}".strip() or trow[1]
            rows = fetch_ledger_quotes(cur, season=int(season), week_lte=as_of, team_id=team_id,
                                       speaker=speaker or None, topic=topic or None, limit=max(1, int(limit or 20)))
            return json.dumps(format_ledger_brief(rows, int(season), int(as_of), team_label),
                              ensure_ascii=False, indent=2, default=str)
    except Exception as exc:  # noqa: BLE001 - tool failure is fail-open, never a write-path error
        return f"Error: {str(exc)}"
