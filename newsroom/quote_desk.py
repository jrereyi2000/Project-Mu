"""Canonical quote desk: bounded Mu-owned quote bank for non-head-coach voices (JR D54).

D54 replaces T-13's quote-invention/voiced-media policy entirely: every quote in articles, social, beat and voiced
media comes from the canonical quote ledger (head-coach press transcripts plus this desk's Mu-owned simulated
player/coordinator/GM quote cards), never invented named quotes.

FEATURE FLAG OFF BY DEFAULT. ``enabled()`` reads ``newsroom/config/quote_ledger.json`` (``enabled: false``) and the
env override ``MU_QUOTE_LEDGER_ENABLED=1`` (or ``0``). The same flag turns on BOTH quote-card generation and strict
ledger-only named-quote gating; while off, no caller runs this desk, writers/social prompts are byte-identical and
the deterministic quote gate keeps its T-13 behaviour.

One short structured call per selected speaker card (4-6 cards per team-week by default), from the frozen
as-of-week facts packet plus the speaker's compact role profile (and optional persona/relationship/memory blocks
supplied by the caller). Every reply is validated deterministically against the exact facts packet (numbers,
names, positions, statuses, transactions, T-13 quote/identity/record rules, no Madden/OVR/internal metrics, no
unvalidated storage); a bounded regenerate retries with validator feedback; an optional LLM verifier is off by
default and fails open. Only validated cards are written to ``quote_ledger_cards`` / ``quote_ledger_quotes``.

Head coaches are covered by the existing press transcripts, synced to the ledger by
``quote_ledger.sync_press_transcripts``; this desk never generates a head-coach quote card.

CLI dry run / on-demand run:
    python3 -m newsroom.quote_desk --season 2026 --week 5 --dry-run
    python3 -m newsroom.quote_desk --season 2026 --week 5 --team CAR --on-demand
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import time
from datetime import datetime

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "quote_ledger.json")
PROMPT_VERSION = "quote_ledger_v1"
DEFAULT_MODEL = "glm-5.3-flash"
SPEAKER_TYPES = ("player", "coordinator", "gm")
FORBIDDEN_PATTERNS = (
    (re.compile(r"\bmadden\b", re.I), "mentions Madden"),
    (re.compile(r"\bovr\b", re.I), "mentions OVR"),
    (re.compile(r"\boverall\s*(?:rating|ratings|ovr)?\b", re.I), "mentions overall rating"),
    (re.compile(r"\b\d{2}\s*(?:ovr|overall|rating)\b", re.I), "mentions a rating number"),
    (re.compile(r"\bexcitement\s+index\b|\bpopularity\s+index\b|\bwatchability\b|\bmarket\s+gravity\b", re.I),
     "names an internal metric"),
    (re.compile(r"\b(?:TWI|POP)\s*=", re.I), "names an internal metric symbol"),
    (re.compile(r"§|Ω|†|→|≈|←|≥|≤"), "contains a symbol"),
)


# ------------------------------------------------------------------------------------------------ config ---

def load_config(path: str = CONFIG_PATH) -> dict:
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _truthy(raw) -> bool:
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


def enabled(config: dict = None, env: str = None) -> bool:
    """Feature flag: default OFF (config ``enabled`` false); ``MU_QUOTE_LEDGER_ENABLED`` wins when set."""
    cfg = config if config is not None else load_config()
    raw = os.environ.get("MU_QUOTE_LEDGER_ENABLED") if env is None else env
    if raw not in (None, ""):
        return _truthy(raw)
    return bool(cfg.get("enabled"))


def merged_config(config: dict = None) -> dict:
    cfg = dict(load_config())
    if config:
        cfg.update(config)
    return cfg


def prompt_rule() -> str:
    """The writer/social prompt rule for D54, or empty string while the flag is off (byte-identical prompts)."""
    if not enabled():
        return ""
    return (
        "CANONICAL QUOTE LEDGER RULE (D54): Every named quotation must come verbatim from the canonical quote "
        "ledger (`quote_ledger` in your brief or `get_quotes`). If the ledger has no quote for that person, "
        "paraphrase or analyze; never invent a named quote. Head coaches are quoted only word for word from "
        "their press conference transcript (`press_conference` / `get_press_conference`). Do not invent anonymous "
        "sources or quote them; present outside perspective as your own analysis, never as a sourced quote."
    )


# ------------------------------------------------------------------------------------------------ helpers ---

def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def packet_hash(packet) -> str:
    return hashlib.sha256(canonical_json(packet).encode("utf-8")).hexdigest()


def _slug(value) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_") or "x"


def _tidy(name):
    try:
        from newsroom.social_desk import tidy_name
        return tidy_name(name)
    except Exception:
        return name


def _team_label(team: dict) -> str:
    if not team:
        return ""
    return f"{team.get('city') or ''} {team.get('nickname') or team.get('name') or ''}".strip() or str(
        team.get("team") or team.get("abbr") or "")


# --------------------------------------------------------------------------------------- packet slicing ---

def team_slice(packet: dict, team_id: int) -> dict:
    """Frozen as-of-week team slice of a facts packet (no future weeks, no ratings/internal metrics, no takes)."""
    from newsroom import opinion_desk as od
    teams = [t for t in (packet.get("teams") or []) if t.get("team_id") == team_id]
    team = teams[0] if teams else None
    abbr = (team or {}).get("abbr")
    coach_names = {(team or {}).get("head_coach")}
    coaches = [c for c in (packet.get("coaches") or [])
               if c.get("team_id") == team_id or (c.get("name") in coach_names and team_id is not None)]
    players = [p for p in (packet.get("players") or []) if p.get("team_id") == team_id]
    names = {p.get("name") for p in players if p.get("name")}
    player_ids = {p.get("player_id") for p in players if p.get("player_id") is not None}

    def belongs(item):
        if not isinstance(item, dict):
            return False
        if item.get("team_id") == team_id:
            return True
        if item.get("player_id") is not None and item.get("player_id") in player_ids:
            return True
        if item.get("name") in names or item.get("player_name") in names:
            return True
        return team_id in (item.get("teams") or [])

    games = lambda gs: [g for g in (gs or []) if team_id in (g.get("away_team_id"), g.get("home_team_id"))]
    partial = {
        "packet_version": packet.get("packet_version", 1),
        "season": packet.get("season"), "week": packet.get("week"), "recap_week": packet.get("recap_week"),
        "team": team,
        "teams": teams,
        "coaches": coaches,
        "players": players,
        "recap_games": games(packet.get("recap_games")),
        "preview_games": games(packet.get("preview_games")),
        "player_lines": [x for x in (packet.get("player_lines") or []) if belongs(x)],
        "defense_lines": [x for x in (packet.get("defense_lines") or []) if belongs(x)],
        "injuries": [x for x in (packet.get("injuries") or []) if belongs(x)],
        "moves": [x for x in (packet.get("moves") or []) if belongs(x)],
        "trades": [x for x in (packet.get("trades") or []) if belongs(x)],
        "rumors": [x for x in (packet.get("rumors") or []) if belongs(x)],
        "press": [x for x in (packet.get("press") or []) if belongs(x)],
        "standings": packet.get("standings") or [],
        "staff": [x for x in (packet.get("staff") or []) if belongs(x)],
        "topics": [x for x in (packet.get("topics") or []) if belongs(x)],
        "draft_movers": packet.get("draft_movers") or {},
    }
    partial["fact_ids"] = sorted(od._collect_fact_ids(partial))
    return partial


# ------------------------------------------------------------------------------------- speaker selection ---

def select_speakers(team_packet: dict, config: dict = None) -> list:
    """Deterministic bounded selection of non-head-coach speakers (4-6 by default) for one team-week."""
    cfg = merged_config(config)
    min_cards = max(1, int(cfg.get("cards_per_team_min") or 4))
    max_cards = max(min_cards, int(cfg.get("cards_per_team_max") or 6))
    allowed = set(cfg.get("candidate_speaker_types") or SPEAKER_TYPES)
    team = team_packet.get("team") or {}
    team_id = team.get("team_id")
    team_abbr = team.get("abbr") or ""
    candidates = []

    # Explicit staff entries (coordinator/GM) when the packet provides them; never the head coach.
    head_coach = (team.get("head_coach") or "").strip()
    for s in team_packet.get("staff") or []:
        if not isinstance(s, dict):
            continue
        stype = str(s.get("speaker_type") or s.get("role") or "").strip().lower()
        if stype in ("oc", "dc", "offensive_coordinator", "defensive_coordinator"):
            stype = "coordinator"
        if stype == "general_manager":
            stype = "gm"
        name = str(s.get("name") or s.get("speaker_name") or "").strip()
        if stype not in allowed or stype not in SPEAKER_TYPES or not name or name == head_coach:
            continue
        sid = s.get("id") if s.get("id") is not None else s.get("speaker_id")
        candidates.append({
            "speaker_type": stype, "speaker_id": sid,
            "person_key": f"{stype}:{sid if sid is not None else _slug(name)}",
            "speaker_name": name, "position": s.get("position") or s.get("title"),
            "team_id": team_id, "team_abbr": team_abbr,
            "profile": {k: v for k, v in s.items() if k in ("title", "role", "position", "note", "since")},
            "priority": 2,
        })

    # Players from the packet, ranked deterministically by freshness/relevance (lines, injuries, moves, trades).
    line_players = {x.get("player_id") for x in team_packet.get("player_lines") or [] if x.get("player_id") is not None}
    def_line_players = {x.get("player_id") for x in team_packet.get("defense_lines") or [] if x.get("player_id") is not None}
    hurt = {x.get("player_id") for x in team_packet.get("injuries") or [] if x.get("player_id") is not None}
    moved = {x.get("player_id") for x in team_packet.get("moves") or [] if x.get("player_id") is not None}
    traded_names = set()
    for t in team_packet.get("trades") or []:
        for p in t.get("players") or []:
            if isinstance(p, str):
                traded_names.add(_slug(p))
            elif isinstance(p, dict):
                traded_names.add(_slug(p.get("name") or p.get("player_name")))
    seen = set()
    for p in team_packet.get("players") or []:
        if not isinstance(p, dict) or "player" not in allowed:
            continue
        name = _tidy(p.get("name") or p.get("player_name") or p.get("full_name"))
        if not name or len(name) > 80:
            continue
        key = f"player:{p.get('player_id')}" if p.get("player_id") is not None else f"player:{_slug(name)}"
        if key in seen:
            continue
        seen.add(key)
        pos = str(p.get("position") or "").upper()
        priority = 0
        if p.get("player_id") in line_players:
            priority += 3
        if p.get("player_id") in def_line_players:
            priority += 2
        if p.get("player_id") in hurt:
            priority += 2
        if p.get("player_id") in moved or _slug(name) in traded_names:
            priority += 2
        if pos in ("QB", "WR", "RB", "HB", "TE", "LB", "MIKE", "WILL", "SAM", "CB", "FS", "SS", "DE", "REDG", "LEDG"):
            priority += 1
        profile = {"position": p.get("position"), "team": p.get("team")}
        if p.get("lines"):
            profile["recent_lines"] = list(p.get("lines") or [])[:3]
        candidates.append({
            "speaker_type": "player", "speaker_id": p.get("player_id"), "person_key": key,
            "speaker_name": name, "position": p.get("position"), "team_id": team_id,
            "team_abbr": team_abbr, "profile": profile, "priority": priority,
        })
    # Staff (coordinator/GM) first, then players by relevance then stable id/name.
    candidates.sort(key=lambda s: (0 if s["speaker_type"] != "player" else 1, -s.get("priority", 0),
                                   str(s.get("person_key") or "")))
    chosen = candidates[:max_cards]
    # If fewer than min_cards are available it is bounded by the real packet (never invent a speaker).
    return chosen[:max_cards] if len(chosen) >= min_cards else chosen


# -------------------------------------------------------------------------------------------- prompting ---

def build_quote_prompt(speaker: dict, team_packet: dict, persona_block: str = "",
                       relationship_block: str = "", memory_block: str = "",
                       config: dict = None) -> tuple:
    """(system, prompt) for one non-head-coach quote card; facts bounded to ``team_packet``."""
    cfg = merged_config(config)
    max_chars = int(cfg.get("max_quote_chars") or 240)
    min_chars = int(cfg.get("min_quote_chars") or 12)
    system = (
        "You write ONE short, realistic quote card for Project Mu's canonical quote ledger (D54).\n"
        "Rules:\n"
        f"- The quote is the named speaker's OWN words, first person, {min_chars}-{max_chars} characters, one or two "
        "short sentences. It is a simulated media availability quote owned by Project Mu, not a real transcript.\n"
        "- Use ONLY facts in the TEAM FACTS PACKET. Never invent a score, stat, record, injury, transaction, "
        "contract figure, award or chronology. If a fact is not in the packet, do not state it.\n"
        "- Never mention Madden, OVR, ratings, or internal metrics (excitement index, popularity index, "
        "watchability, market gravity, TWI, POP) or their symbols.\n"
        "- Do not put words in a head coach's mouth or quote another named person unless their words appear "
        "verbatim in the packet's press transcript; otherwise speak only as yourself.\n"
        "- Stay in the voice of a professional football player/coordinator/GM: specific, candid, no stock "
        "cliche. Return ONLY a JSON object with keys quote_text (string), topic (short label, <= 120 chars) and "
        "source_fact_ids (list of fact_id strings from the packet that ground the quote).\n"
    )
    parts = [
        f"SPEAKER: {speaker.get('speaker_name')} ({speaker.get('speaker_type')}"
        + (f", {speaker.get('position')}" if speaker.get("position") else "") + "), "
        f"{_team_label(team_packet.get('team'))}.",
        "SPEAKER PROFILE:\n" + json.dumps(speaker.get("profile") or {}, ensure_ascii=False, sort_keys=True),
    ]
    if persona_block:
        parts.append("PERSONA:\n" + str(persona_block))
    if relationship_block:
        parts.append("RELATIONSHIPS:\n" + str(relationship_block))
    if memory_block:
        parts.append("MEMORY (context only, never a fact source for numbers):\n" + str(memory_block))
    parts.append(
        f"TEAM FACTS PACKET (frozen as of publication Week {team_packet.get('week')}; only these facts are true):\n"
        + json.dumps(team_packet, ensure_ascii=False, sort_keys=True, indent=1, default=str)
    )
    return system, "\n\n".join(parts)


def parse_quote_json(raw: str):
    """Parse the model's JSON object reply, tolerating a fenced block; None when unparseable."""
    if isinstance(raw, dict):
        return raw
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    from newsroom import fact_gate
    for blob in fact_gate.json_blobs(text):
        try:
            obj = json.loads(fact_gate.repair_json(blob))
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


# -------------------------------------------------------------------------------------------- validation ---

def validate_quote_card(raw, speaker: dict, team_packet: dict, config: dict = None, verifier=None,
                        pkt_ctx: dict = None) -> dict:
    """Deterministic validation of one quote-card reply against its exact team facts packet.

    Rejects head-coach cards, unsupported numbers/names/positions/statuses/transactions/rumors, forbidden
    Madden/OVR/internal-metric content, stock cliches, missing/unknown source_fact_ids and nested T-13 quote
    violations. Returns {"parsed", "quote_text", "topic", "source_fact_ids", "issues", "validation_status",
    "voiced_safe", "card_ok"}. Only ``validation_status == 'validated'`` text may be stored."""
    from newsroom import groundedness, opinion_desk as od
    cfg = merged_config(config)
    issues = []
    stype = str(speaker.get("speaker_type") or "").lower()
    if stype == "head_coach":
        return {"parsed": False, "quote_text": "", "topic": "", "source_fact_ids": [],
                "issues": [{"kind": "head_coach_not_desk", "detail": "head-coach quotes come from press transcripts, not quote cards"}],
                "validation_status": "rejected", "voiced_safe": False}
    obj = parse_quote_json(raw)
    if obj is None:
        return {"parsed": False, "quote_text": "", "topic": "", "source_fact_ids": [],
                "issues": [{"kind": "invalid_json", "detail": "reply was not a JSON object"}],
                "validation_status": "rejected", "voiced_safe": False}
    raw_text = obj.get("quote_text")
    if raw_text is None:
        raw_text = obj.get("quote")
    text = re.sub(r"\s+", " ", str(raw_text or "").replace("\x00", "")).strip()
    if len(text) >= 2 and text[0] in "\"'\u201c" and text[-1] in "\"'\u201d":
        text = text[1:-1].strip()
    if not text:
        return {"parsed": True, "quote_text": "", "topic": "", "source_fact_ids": [],
                "issues": [{"kind": "missing_quote", "detail": "quote_text is empty"}],
                "validation_status": "empty", "voiced_safe": False}
    max_chars = int(cfg.get("max_quote_chars") or 240)
    min_chars = int(cfg.get("min_quote_chars") or 12)
    if len(text) > max_chars:
        issues.append({"kind": "too_long", "detail": f"quote is {len(text)} characters (max {max_chars})"})
    if len(text) < min_chars or len(re.findall(r"[A-Za-z0-9]+", text)) < 3:
        issues.append({"kind": "too_short", "detail": "quote is too short to be speech"})
    if re.search(r"https?://|www\.|\*\*|^#+\s|[\r\n]", text, re.I):
        issues.append({"kind": "format", "detail": "quote contains a link, markdown or a line break"})
    for pat, msg in FORBIDDEN_PATTERNS:
        if pat.search(text):
            issues.append({"kind": "forbidden_content", "detail": msg})
            break
    cliches = [p for p in (cfg.get("cliche_phrases") or []) if p and p.lower() in text.lower()]
    if cliches:
        issues.append({"kind": "cliche", "detail": f"stock phrase: {cliches[0]}"})
    ctx = pkt_ctx or od.validation_context(team_packet)
    issues += od._check_numbers(text, ctx)
    issues += od._check_names(text, ctx, cfg)
    issues += od._check_positions(text, ctx)
    issues += od._check_status_and_transactions(text, ctx)
    # T-13 nested quotes/identity/records in strict named mode: a quote card may not smuggle an invented named quote.
    try:
        q_issues = groundedness.analyze_quotes(text, ctx.get("quotes_ev", ""), ctx=ctx.get("quote_ctx"),
                                               strict_named=True) or []
        for q in q_issues:
            if q.get("provenance") in ("invented_named", "invented_head_coach"):
                issues.append({"kind": "nested_quote", "detail": f"unverified named quote inside quote card: {q.get('speaker') or 'unknown'}"})
        id_issues = groundedness.analyze_identity(text, ctx.get("quote_ctx")) or []
        for it in id_issues:
            if str(it.get("verdict", "")).upper() == "CONTRADICTED":
                issues.append({"kind": "identity", "detail": str(it.get("claim") or "")[:200]})
    except Exception:
        pass
    raw_facts = obj.get("source_fact_ids")
    if raw_facts is None:
        raw_facts = []
    if not isinstance(raw_facts, list):
        issues.append({"kind": "invalid_source_fact_ids", "detail": "source_fact_ids must be a list"})
        raw_facts = []
    clean_facts = []
    for raw_fid in raw_facts:
        fid = str(raw_fid).replace("\x00", "") if isinstance(raw_fid, str) else raw_fid
        if not isinstance(fid, str) or fid not in ctx["fact_ids"]:
            issues.append({"kind": "unsupported_fact_id", "detail": "source fact id not in facts packet"})
        elif fid not in clean_facts:
            clean_facts.append(fid)
    if cfg.get("require_source_fact_ids", True) and not clean_facts:
        issues.append({"kind": "missing_source_fact_ids", "detail": "at least one packet source_fact_id is required"})
    topic = str(obj.get("topic") or "").replace("\x00", "").strip()
    if len(topic) > 120 or re.search(r"[\r\n]", topic):
        issues.append({"kind": "invalid_topic", "detail": "topic must be a short single-line label"})
        topic = topic[:120]
    if not topic:
        # A deterministic fallback topic from the grounding fact id (never invented facts).
        first = clean_facts[0] if clean_facts else f"team:{speaker.get('team_id')}"
        topic = first.split(":", 1)[0].replace("_", " ")[:120]
    card = {
        "quote_text": text, "topic": topic[:120], "source_fact_ids": clean_facts,
        "speaker": speaker, "voiced_safe": False,
    }
    if not issues and verifier is not None:
        try:
            ok, reason = verifier(card)
        except Exception:
            ok, reason = True, ""
        if not ok:
            issues.append({"kind": "llm_verifier_rejected", "detail": str(reason or "verifier rejected quote")[:200]})
    if issues:
        return {"parsed": True, "quote_text": "", "topic": topic[:120], "source_fact_ids": clean_facts,
                "issues": issues, "validation_status": "rejected", "voiced_safe": False}
    card["voiced_safe"] = True
    return {"parsed": True, "quote_text": text, "topic": topic[:120], "source_fact_ids": clean_facts,
            "issues": [], "validation_status": "validated", "voiced_safe": True}


# -------------------------------------------------------------------------------------------- LLM helpers ---

def _default_llm_fn(model: str, cfg: dict, client=None, provider=None):
    """Callable (prompt, label) -> text on the Go/Ollama seam (generate_text, source quote_desk)."""
    from engines.llm_provider import generate_text
    from newsroom import agent_memory

    def call(prompt: str, label: str = "") -> str:
        resolved = provider or agent_memory.model_provider(model=model, label="quote_desk", source="quote_desk")
        return generate_text(
            prompt=prompt, source="quote_desk", label=label or "quote_desk", model=model,
            provider=resolved, thinking_level=cfg.get("thinking_level"), temperature=cfg.get("temperature", 0.4),
            client=client,
        )
    return call


def _verifier_fn(llm_fn, speaker: dict, team_packet: dict, cfg: dict):
    """Optional bounded per-card verifier (only built when config llm_verifier is true; default off)."""
    def verify(card: dict):
        prompt = (
            "You verify one short simulated quote card against its frozen team facts packet. Reject only a "
            "claim that contradicts the packet, invents a number/name/injury/transaction/award, or mentions "
            "Madden/OVR/internal metrics. Opinions and tone with no unsupported specifics pass.\n"
            f"SPEAKER: {speaker.get('speaker_name')}\nQUOTE: {card.get('quote_text')}\n"
            f"TEAM FACTS PACKET: {json.dumps(team_packet, ensure_ascii=False, sort_keys=True, default=str)}\n"
            'Return only JSON: {"ok": true|false, "reason": "short"}'
        )
        raw = llm_fn(prompt, f"quote_desk verify {speaker.get('person_key')}")
        obj = parse_quote_json(raw)
        if not isinstance(obj, dict) or "ok" not in obj:
            return True, ""
        return bool(obj.get("ok")), str(obj.get("reason") or "")[:200]
    return verify


# --------------------------------------------------------------------------------------------- runtime ---

def _validation_record(issues: list, attempts: int) -> dict:
    """Persist only issue kinds and counts for a quote card: never raw rejected model text (M-5800 L1)."""
    kinds = []
    counts = {}
    for issue in issues or []:
        kind = str((issue or {}).get("kind") or "issue")[:64]
        kinds.append(kind)
        counts[kind] = counts.get(kind, 0) + 1
    return {"issue_kinds": kinds, "issue_counts": counts, "attempts": int(attempts)}


def _feedback_prompt(prompt: str, issues: list) -> str:
    lines = []
    for issue in issues[:8]:
        lines.append(f"- {issue.get('kind')}: {issue.get('detail')}")
    return (prompt + "\n\nYOUR PREVIOUS QUOTE CARD WAS REJECTED BY THE VALIDATOR:\n" + "\n".join(lines) +
            "\nRegenerate the whole JSON object, fixing every flagged item. Use only TEAM FACTS PACKET.")


def run_cards(jobs: list, llm_fn, *, season: int, week: int, model: str = "", config: dict = None,
              existing_cards=(), on_record=None, dry_run: bool = False) -> dict:
    """Pure orchestration of one week's non-HC quote cards (no DB): parallel short calls, deterministic
    validation, bounded regeneration with validator feedback. Never returns rejected text."""
    cfg = merged_config(config)
    max_attempts = max(1, int(cfg.get("max_attempts") or 1))
    workers = max(1, int(cfg.get("max_workers") or 1))
    existing = set(existing_cards or ())
    jobs = [j for j in jobs if j.get("card_key") not in existing]
    if dry_run:
        return {"records": [], "errors": [], "stats": {"cards": len(jobs), "calls": 0, "dry_run": True}}
    if not jobs:
        return {"records": [], "errors": [], "stats": {"cards": 0, "calls": 0}}
    accepted, errors = [], []
    next_jobs = list(jobs)
    attempts_by_key = {}
    for attempt in range(1, max_attempts + 1):
        if not next_jobs:
            break
        prompts = [(_feedback_prompt(j["prompt"], j["previous_issues"]) if j.get("previous_issues") else j["prompt"])
                   for j in next_jobs]

        def call_one(pair):
            idx, job = pair
            label = f"quote_desk {job['speaker'].get('person_key')}"
            try:
                full = job.get("system", "") + ("\n\n" + prompts[idx] if job.get("system") else prompts[idx])
                return idx, llm_fn(full, label), None
            except Exception as e:                           # provider error: fail-open for this card
                return idx, None, f"{type(e).__name__}: {e}"

        if workers <= 1 or len(next_jobs) == 1:
            results = [call_one((i, j)) for i, j in enumerate(next_jobs)]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(next_jobs))) as ex:
                results = list(ex.map(call_one, list(enumerate(next_jobs))))
        raws = [None] * len(next_jobs)
        errs = [None] * len(next_jobs)
        for idx, raw, error in results:
            raws[idx], errs[idx] = raw, error
        retry = []
        for job, raw, error in zip(next_jobs, raws, errs):
            key = job["card_key"]
            attempts_by_key[key] = attempts_by_key.get(key, 0) + 1
            if error is not None:
                errors.append({"card_key": key, "error": error, "attempts": attempts_by_key[key]})
                continue
            verifier = (_verifier_fn(llm_fn, job["speaker"], job["packet"], cfg) if cfg.get("llm_verifier") else None)
            res = validate_quote_card(raw, job["speaker"], job["packet"], cfg, verifier=verifier,
                                      pkt_ctx=job.get("pkt_ctx"))
            issues = res.get("issues") or []
            if res.get("validation_status") != "validated" and issues and attempt < max_attempts:
                retry.append({**job, "previous_issues": issues})
                continue
            status = res.get("validation_status") or "rejected"
            validated = status == "validated"
            record = {
                "card_key": key, "team_id": job["speaker"].get("team_id"),
                "team_abbr": job["speaker"].get("team_abbr") or (job.get("team") or {}).get("abbr") or "\u2014",
                "season": season, "week": week,
                "speaker": job["speaker"], "topic": (res.get("topic") or "") if validated else "",
                "model": model or cfg.get("model"), "prompt_version": PROMPT_VERSION,
                "facts_packet_hash": job["packet_hash"], "validation_status": status,
                "voiced_safe": bool(res.get("voiced_safe", False)) if validated else False,
                "validation": _validation_record(issues, attempts_by_key[key]),
                "quote_text": res.get("quote_text") if validated else "",
                "source_fact_ids": res.get("source_fact_ids") if validated else [],
                "source_kind": cfg.get("source_kind") or "quote_card",
                "event": cfg.get("event") or "weekly_availability",
            }
            accepted.append(record)
        next_jobs = retry
    if on_record is not None:
        for rec in accepted:
            on_record(rec)
    return {"records": accepted, "errors": errors, "stats": {
        "cards": len(jobs), "calls": sum(attempts_by_key.values()), "errors": len(errors),
        "accepted": len(accepted), "validated": sum(1 for r in accepted if r["validation_status"] == "validated"),
    }}


def _table_ready(cur) -> bool:
    from newsroom import quote_ledger
    return quote_ledger.tables_ready(cur)


def run_quote_ledger_week(conn_info: str, season: int, week: int, model: str = None, dry_run: bool = False,
                          client=None, llm_fn=None, config: dict = None, log=print, teams=None,
                          facts_packet: dict = None, base_ctx: dict = None, on_demand: bool = False) -> dict:
    """Run one publication week's canonical quote ledger refresh.

    Syncs settled head-coach press transcripts into the ledger and generates the bounded Mu-owned non-HC quote
    bank for all 32 teams (or ``teams`` for an on-demand team request). Feature flag off returns
    ``{"status": "disabled"}`` without touching the database or calling a model."""
    cfg = merged_config(config)
    if not enabled(config=cfg):
        return {"status": "disabled", "season": season, "week": week}
    import psycopg
    from newsroom import media_guard, opinion_desk as od, quote_ledger
    model = model or os.environ.get("QUOTE_LEDGER_MODEL") or cfg.get("model") or DEFAULT_MODEL
    started = time.monotonic()
    conn_kwargs = media_guard.db_connect_kwargs() if hasattr(media_guard, "db_connect_kwargs") else {}
    with psycopg.connect(conn_info, **conn_kwargs) as conn, conn.cursor() as cur:
        if not _table_ready(cur):
            return {"status": "no_schema", "season": season, "week": week,
                    "error": "quote_ledger_cards/quote_ledger_quotes missing (apply 2027_03_12_quote_ledger.sql)"}
        sync = quote_ledger.sync_press_transcripts(cur, season=season, before_week=week)
        trade_sync = quote_ledger.sync_gm_trade_rationales(cur, season=season, before_week=week)
        statement_sync = quote_ledger.sync_player_statements(cur, season=season)
        if facts_packet is None:
            base_packet = od.build_facts_packet(cur, season, week, ctx=base_ctx)
        else:
            base_packet = facts_packet
        filter_ids = None
        if teams:
            wanted = {str(x).strip().upper() for x in teams if str(x).strip()}
            all_teams = base_packet.get("teams") or []
            filter_ids = {t.get("team_id") for t in all_teams
                          if str(t.get("abbr") or "").upper() in wanted or str(t.get("team_id")) in wanted}
        team_ids = sorted({t.get("team_id") for t in (base_packet.get("teams") or []) if t.get("team_id") is not None})
        if filter_ids is not None:
            team_ids = [tid for tid in team_ids if tid in filter_ids]
        cur.execute("SELECT team_abbr, speaker_type, person_key, validation_status FROM quote_ledger_cards "
                    "WHERE season = %s AND week = %s", (int(season), int(week)))
        existing = {f"{str(r[0]).upper()}:{r[1]}:{r[2]}" for r in cur.fetchall()
                    if not (on_demand and str(r[3] or "") == "rejected")}
        jobs = []
        per_team = {}
        for tid in team_ids:
            slice_packet = team_slice(base_packet, tid)
            speakers = select_speakers(slice_packet, cfg)
            per_team[str(tid)] = len(speakers)
            phash = packet_hash(slice_packet)
            pkt_ctx = od.validation_context(slice_packet)
            abbr = str((slice_packet.get("team") or {}).get("abbr") or "").upper()
            for speaker in speakers:
                key = f"{abbr}:{speaker['speaker_type']}:{speaker['person_key']}"
                system, prompt = build_quote_prompt(speaker, slice_packet, config=cfg)
                jobs.append({
                    "card_key": key, "speaker": speaker, "team": slice_packet.get("team") or {},
                    "packet": slice_packet, "packet_hash": phash, "pkt_ctx": pkt_ctx,
                    "system": system, "prompt": prompt,
                })
        planned = len([j for j in jobs if j["card_key"] not in existing])
        if dry_run:
            try:
                conn.rollback()
            except Exception:
                pass
            return {"status": "dry_run", "season": season, "week": week, "on_demand": on_demand,
                    "teams": len(team_ids), "planned": planned, "existing": len(existing),
                    "speakers_per_team": per_team, "facts_packet_hash": packet_hash(base_packet),
                    "transcripts": sync, "trade_rationales": trade_sync,
                    "player_statements": statement_sync}
        batch = [j for j in jobs if j["card_key"] not in existing]
        if llm_fn is None:
            if client is None:
                try:
                    from newsroom import agent_memory as _am
                    provider = _am.model_provider(model=model, label="quote_desk", source="quote_desk")
                    client = media_guard.model_client(provider, label="quote_desk")
                except Exception:
                    client = None
            llm_fn = _default_llm_fn(model, cfg, client=client)
        result = run_cards(batch, llm_fn, season=season, week=week, model=model, config=cfg,
                           existing_cards=existing, dry_run=False)
        counts = {"cards": 0, "quotes": 0}
        store_failures = 0
        store_errors = []
        for rec in result["records"]:
            stored = quote_ledger.store_card(cur, rec, replace_rejected=bool(on_demand))
            if stored.get("error"):
                store_failures += 1
                if len(store_errors) < 5:
                    store_errors.append(str(stored.get("error"))[:200])
                continue
            if stored.get("card_id") is not None:
                counts["cards"] += 1
                counts["quotes"] += stored.get("quotes", 0)
        conn.commit()
    out = {"status": "published", "season": season, "week": week, "on_demand": on_demand, "model": model,
           "teams": len(team_ids), "planned": planned, "skipped_existing": len(existing),
           "facts_packet_hash": packet_hash(base_packet), "transcripts": sync,
           "trade_rationales": trade_sync, "player_statements": statement_sync,
           "seconds": round(time.monotonic() - started, 2),
           **counts, "store_failures": store_failures, "store_errors": store_errors,
           "errors": result["errors"], "stats": result["stats"], "public_posts": 0}
    if log:
        log(f"[Quote Ledger] Season {season} Week {week}: {counts['cards']} quote cards, {counts['quotes']} ledger "
            f"quotes, {sync.get('inserted', 0)} transcripts synced ({len(result['errors'])} error(s), "
            f"{store_failures} store failure(s)); private canonical ledger only, 0 public posts.")
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the canonical quote ledger refresh (feature flag off by default).")
    parser.add_argument("--season", type=int, required=True)
    parser.add_argument("--week", type=int, required=True)
    parser.add_argument("--model", default=None)
    parser.add_argument("--team", action="append", default=None, help="team abbreviation or id (on-demand scope)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--on-demand", action="store_true", help="mark a scoped on-demand run")
    parser.add_argument("--dsn", default=None)
    args = parser.parse_args(argv)
    conn_info = (args.dsn or os.environ.get("DATABASE_URL")
                 or "host=localhost dbname=madden user=postgres password=postgres")
    res = run_quote_ledger_week(conn_info, args.season, args.week, model=args.model, dry_run=args.dry_run,
                                teams=args.team, on_demand=args.on_demand)
    print(json.dumps(res, ensure_ascii=False, default=str))
    return 0 if res.get("status") in ("published", "dry_run", "disabled") else 1


if __name__ == "__main__":
    raise SystemExit(main())
