"""Layered persona state prototype (Spike 9, P1; docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md §6/§9).

Additive offline prototype. Nothing in the production writer, social or opinion-desk path calls this module and
``enabled()`` is False unless ``MU_PERSONA_STATE_ENABLED`` is set; existing prompts and behaviour are unchanged.

The state has one immutable **identity root** (the hand-written identity line, voice, sliders, traits, views,
want/fear) and five mutable, versioned layers on top:

  outlook         the writer's current season outlook / evolving thesis
  focus           what they are currently watching, including a temporary grudge or watch-list item
  relationships   a snapshot of how they feel about a team, player or coach (trust, tags, evidence)
  graded_picks    deterministic graded picks and season calls (verified ledger entries)
  change_notes    explicit "I changed my mind" records

Every mutable update carries provenance (season, week, source, confidence, verified flag, optional note) and is
appended rather than editing history. A layer entry may ``supersede`` an earlier entry in the same layer (the
update helpers default to superseding the active entry with the same key, so the history records evolution).
Reads are **as of before the publication week** — the same ``week < W`` rule as ``newsroom/agent_memory.py`` — so
regenerating an old week cannot see a later update or a future supersede.

``render_state_block`` turns a state into a prompt block by relevance (matching tags/subjects first, then recency
and layer priority) under a character budget. Anything dropped by relevance or budget is named in an explicit
omission marker; nothing is silently cut. The identity root is always rendered first and is verified against its
hash before rendering, so a mutable update or an accidental edit can never rewrite who the writer is.
"""
import copy
import hashlib
import json
import os

SCHEMA_VERSION = "persona-state-v1"

IDENTITY = "identity"
MUTABLE_LAYERS = ("outlook", "focus", "relationships", "graded_picks", "change_notes")
LAYERS = (IDENTITY,) + MUTABLE_LAYERS
CONFIDENCE_LEVELS = ("low", "medium", "high")
FOCUS_KINDS = ("focus", "grudge", "watch")
RELATIONSHIP_TARGET_TYPES = ("player", "coach", "team")
GRADED_RESULTS = ("CORRECT", "WRONG", "PUSH", "RIGHT", "PENDING")

DEFAULT_MAX_CHARS = 1200
MAX_FOCUS_SHOWN = 3
MAX_RELATIONSHIPS_SHOWN = 4
MAX_GRADED_SHOWN = 4
MAX_CHANGE_NOTES_SHOWN = 2
MAX_OUTLOOK_SHOWN = 1

LAYER_HEADINGS = {
    "outlook": "YOUR CURRENT OUTLOOK",
    "focus": "YOUR CURRENT FOCUS",
    "relationships": "YOUR RELATIONSHIP STATE",
    "graded_picks": "YOUR RECENT GRADED PICKS AND CALLS (verified ledger)",
    "change_notes": "YOUR CHANGE NOTES",
}
LAYER_PRIORITY = {"outlook": 4, "focus": 4, "relationships": 3, "graded_picks": 2, "change_notes": 2}
LAYER_LIMITS = {
    "outlook": MAX_OUTLOOK_SHOWN,
    "focus": MAX_FOCUS_SHOWN,
    "relationships": MAX_RELATIONSHIPS_SHOWN,
    "graded_picks": MAX_GRADED_SHOWN,
    "change_notes": MAX_CHANGE_NOTES_SHOWN,
}
HEADER = ("PRIOR OPINIONS AND STATE, NOT EVIDENCE — keep these as your own prior stances; facts come from "
          "your tools and this week's brief.")


class PersonaStateError(ValueError):
    """A malformed persona-state update or read."""


class IdentityImmutableError(PersonaStateError):
    """Raised when a caller tries to mutate the identity root."""


class IdentityTamperedError(PersonaStateError):
    """Raised when the stored identity root no longer matches its hash."""


def enabled(env=None) -> bool:
    """Feature flag for a future production integration: OFF by default.

    ``env`` defaults to ``os.environ.get("MU_PERSONA_STATE_ENABLED")``; truthy values are 1/true/yes/on.
    The module is pure and safe to import either way; no production caller consults it in this spike.
    """
    raw = os.environ.get("MU_PERSONA_STATE_ENABLED") if env is None else env
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------------------------------- helpers ---

def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _identity_hash(identity: dict) -> str:
    body = {k: v for k, v in identity.items() if k != "root_hash"}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def _week_pair(season, week) -> tuple:
    try:
        s, w = int(season), int(week)
    except (TypeError, ValueError):
        raise PersonaStateError(f"season and week must be integers, got {season!r}, {week!r}")
    if s < 0 or w < 0:
        raise PersonaStateError(f"season and week must be non-negative, got {s}, {w}")
    return s, w


def _provenance(season, week, source, confidence, verified, note="") -> dict:
    season, week = _week_pair(season, week)
    source = str(source or "").strip()
    if not source:
        raise PersonaStateError("every persona-state update needs a non-empty source")
    confidence = str(confidence or "medium").strip().lower()
    if confidence not in CONFIDENCE_LEVELS:
        raise PersonaStateError(f"confidence must be one of {CONFIDENCE_LEVELS}, got {confidence!r}")
    return {"season": season, "week": week, "source": source, "confidence": confidence,
            "verified": bool(verified), "note": str(note or "").strip()}


def _tags(values) -> list:
    if isinstance(values, str):
        values = [values]
    out = []
    for v in values or ():
        s = str(v or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def _subjects(values) -> list:
    return _tags(values)


# --------------------------------------------------------------------------------------------- identity ---

def build_identity_root(*, agent_id: str, display_name: str = "", identity_line: str = "", persona: dict = None,
                        traits=None) -> dict:
    """The immutable identity root: the hand-written identity line plus the persona's fixed character fields."""
    persona = copy.deepcopy(persona or {})
    if traits is None:
        traits = persona.get("traits") or []
    root = {
        "agent_id": str(agent_id or ""),
        "display_name": str(display_name or ""),
        "identity_line": str(identity_line or "").strip(),
        "voice": str(persona.get("voice") or "").strip(),
        "sliders": copy.deepcopy(persona.get("sliders") or {}),
        "traits": [str(t) for t in (traits or [])],
        "views": copy.deepcopy(persona.get("views") or []),
        "want": str(persona.get("want") or ""),
        "fear": str(persona.get("fear") or ""),
    }
    if not root["agent_id"]:
        raise PersonaStateError("identity root needs an agent_id")
    root["root_hash"] = _identity_hash(root)
    return root


def new_state(*, agent_id: str, display_name: str = "", identity_line: str = "", persona: dict = None,
              traits=None) -> dict:
    """A fresh state: immutable identity root plus empty mutable layers."""
    return {
        "schema_version": SCHEMA_VERSION,
        "identity": build_identity_root(agent_id=agent_id, display_name=display_name,
                                        identity_line=identity_line, persona=persona, traits=traits),
        "layers": {layer: [] for layer in MUTABLE_LAYERS},
    }


def assert_identity(state: dict) -> dict:
    """Verify the identity root hash and return it; raises IdentityTamperedError if it was edited."""
    identity = (state or {}).get("identity")
    if not isinstance(identity, dict) or not identity.get("root_hash"):
        raise IdentityTamperedError("state has no identity root")
    if identity.get("root_hash") != _identity_hash(identity):
        raise IdentityTamperedError("identity root hash mismatch: the identity root is immutable")
    return identity


def identity_digest(state: dict) -> str:
    return assert_identity(state)["root_hash"]


# --------------------------------------------------------------------------------------------- updates ---

def _active_entries(state: dict, layer: str) -> list:
    entries = state["layers"][layer]
    superseded = {e.get("supersedes") for e in entries if e.get("supersedes")}
    return [e for e in entries if e["id"] not in superseded]


def _default_supersede(state: dict, layer: str, key: str) -> str:
    """Latest active entry in `layer` with the same key, so an update records evolution instead of overwriting."""
    matches = [e for e in _active_entries(state, layer) if e.get("key", "") == key]
    if not matches:
        return None
    return matches[-1]["id"]


def _append(state: dict, layer: str, *, key: str = "", subjects=(), tags=(), provenance: dict,
            supersedes: str = None, fields: dict = None) -> dict:
    if layer == IDENTITY:
        raise IdentityImmutableError("the identity root is immutable; only mutable layers can be updated")
    if layer not in MUTABLE_LAYERS:
        raise PersonaStateError(f"unknown persona-state layer {layer!r}")
    assert_identity(state)
    entries = state["layers"][layer]
    if supersedes:
        target = next((e for e in entries if e["id"] == supersedes), None)
        if target is None:
            raise PersonaStateError(f"supersedes {supersedes!r} is not an entry in layer {layer!r}")
        if target.get("key", "") != key:
            raise PersonaStateError("a superseding entry must keep the same layer key")
    new = copy.deepcopy(state)
    target_entries = new["layers"][layer]
    next_version = max((e.get("version", 0) for e in target_entries), default=0) + 1
    entry_id = f"{layer}-{next_version}"
    while any(e["id"] == entry_id for e in target_entries):
        next_version += 1
        entry_id = f"{layer}-{next_version}"
    entry = {
        "id": entry_id,
        "version": next_version,
        "layer": layer,
        "key": key,
        "subjects": _subjects(subjects),
        "tags": _tags(tags),
        "supersedes": supersedes,
        **provenance,
        **copy.deepcopy(fields or {}),
    }
    target_entries.append(entry)
    return new


def set_outlook(state: dict, text: str, *, season: int, week: int, source: str, confidence: str = "medium",
                verified: bool = False, supersedes: str = None, note: str = "", tags=(), subjects=()) -> dict:
    """Add the current season outlook; by default it supersedes the previous active outlook."""
    text = str(text or "").strip()
    if not text:
        raise PersonaStateError("outlook text must not be empty")
    prov = _provenance(season, week, source, confidence, verified, note)
    sup = supersedes if supersedes is not None else _default_supersede(state, "outlook", "")
    return _append(state, "outlook", key="", subjects=subjects, tags=tags, provenance=prov, supersedes=sup,
                   fields={"text": text})


def set_focus(state: dict, subject: str, *, text: str = "", kind: str = "focus", season: int, week: int, source: str,
              confidence: str = "medium", verified: bool = False, supersedes: str = None, note: str = "",
              tags=()) -> dict:
    """Add a current focus/grudge/watch item for `subject`; supersedes the active item for the same subject."""
    subject = str(subject or "").strip()
    if not subject:
        raise PersonaStateError("focus needs a subject (team, player, coach or topic)")
    kind = str(kind or "focus").strip().lower()
    if kind not in FOCUS_KINDS:
        raise PersonaStateError(f"focus kind must be one of {FOCUS_KINDS}, got {kind!r}")
    text = str(text or "").strip()
    if not text:
        text = f"{kind} on {subject}"
    prov = _provenance(season, week, source, confidence, verified, note)
    sup = supersedes if supersedes is not None else _default_supersede(state, "focus", subject.lower())
    return _append(state, "focus", key=subject.lower(), subjects=[subject], tags=tags, provenance=prov,
                   supersedes=sup, fields={"subject": subject, "text": text, "kind": kind})


def set_relationship(state: dict, target_type: str, target_id, *, trust: float, tags=(), evidence: str = "",
                     season: int, week: int, source: str, confidence: str = "medium", verified: bool = False,
                     supersedes: str = None, note: str = "") -> dict:
    """Snapshot how the writer feels about one target (one active row per target, history kept via supersedes)."""
    tt = str(target_type or "").strip().lower()
    if tt not in RELATIONSHIP_TARGET_TYPES:
        raise PersonaStateError(f"target_type must be one of {RELATIONSHIP_TARGET_TYPES}, got {tt!r}")
    if target_id is None or str(target_id).strip() == "":
        raise PersonaStateError("relationship needs a target_id")
    try:
        trust = round(max(-1.0, min(1.0, float(trust))), 2)
    except (TypeError, ValueError):
        raise PersonaStateError(f"trust must be numeric, got {trust!r}")
    key = f"{tt}:{target_id}"
    prov = _provenance(season, week, source, confidence, verified, note)
    sup = supersedes if supersedes is not None else _default_supersede(state, "relationships", key)
    return _append(state, "relationships", key=key, subjects=[key], tags=tags, provenance=prov, supersedes=sup,
                   fields={"target_type": tt, "target_id": str(target_id), "trust": trust,
                           "relationship_tags": _tags(tags), "evidence": str(evidence or "").strip()})


def record_graded_result(state: dict, text: str, *, season: int, week: int, result: str = None,
                         source: str = "graded_ledger", verified: bool = True, confidence: str = "high",
                         subject_type: str = None, subject_id=None, ref: str = "", tags=(), note: str = "") -> dict:
    """Append one deterministic graded pick/season-call result (verified by default; never supersedes another)."""
    text = str(text or "").strip()
    if not text:
        raise PersonaStateError("graded result text must not be empty")
    result = str(result).strip().upper() if result is not None else None
    if result is not None and result not in GRADED_RESULTS:
        raise PersonaStateError(f"result must be one of {GRADED_RESULTS}, got {result!r}")
    subjects = []
    if subject_type and subject_id is not None:
        subjects = [f"{str(subject_type).lower()}:{subject_id}"]
    prov = _provenance(season, week, source, confidence, verified, note)
    return _append(state, "graded_picks", key=ref or "", subjects=subjects, tags=tags, provenance=prov,
                   supersedes=None,
                   fields={"text": text, "result": result, "subject_type": subject_type,
                           "subject_id": None if subject_id is None else str(subject_id), "ref": str(ref or "")})


def add_change_note(state: dict, text: str, *, season: int, week: int, source: str, reason: str = "",
                    confidence: str = "medium", verified: bool = False, tags=(), subjects=()) -> dict:
    """Append an explicit change-of-mind note with provenance."""
    text = str(text or "").strip()
    if not text:
        raise PersonaStateError("change note text must not be empty")
    prov = _provenance(season, week, source, confidence, verified, note=reason)
    return _append(state, "change_notes", key="", subjects=subjects, tags=tags, provenance=prov, supersedes=None,
                   fields={"text": text, "reason": str(reason or "").strip()})


def update_layer(state: dict, layer: str, fields: dict, *, season: int, week: int, source: str,
                 confidence: str = "medium", verified: bool = False, supersedes: str = None, key: str = "",
                 tags=(), subjects=(), note: str = "") -> dict:
    """Generic append (used by tests/tools): refuses the identity root and validates provenance."""
    if layer == IDENTITY:
        raise IdentityImmutableError("the identity root is immutable; only mutable layers can be updated")
    if not isinstance(fields, dict):
        raise PersonaStateError("fields must be a dict")
    prov = _provenance(season, week, source, confidence, verified, note)
    return _append(state, layer, key=key, subjects=subjects, tags=tags, provenance=prov, supersedes=supersedes,
                   fields=fields)


# --------------------------------------------------------------------------------------------- reads ---

def visible_entries(state: dict, layer: str, *, season: int, week: int) -> list:
    """Entries visible strictly before the publication week (same season) and not yet superseded by a visible entry."""
    if layer == IDENTITY:
        raise PersonaStateError("read the identity root with assert_identity/identity_digest")
    if layer not in MUTABLE_LAYERS:
        raise PersonaStateError(f"unknown layer {layer!r}")
    season, week = _week_pair(season, week)
    entries = state["layers"][layer]
    visible = [e for e in entries if e["season"] == season and e["week"] < week]
    superseded = {e.get("supersedes") for e in visible if e.get("supersedes")}
    return [e for e in visible if e["id"] not in superseded]


def resolve_layer(state: dict, layer: str, *, season: int, week: int) -> dict:
    """Active visible entries, superseded history and any unresolved same-key conflict for one layer."""
    if layer == IDENTITY:
        raise PersonaStateError("read the identity root with assert_identity/identity_digest")
    if layer not in MUTABLE_LAYERS:
        raise PersonaStateError(f"unknown layer {layer!r}")
    season, week = _week_pair(season, week)
    entries = state["layers"][layer]
    visible = [e for e in entries if e["season"] == season and e["week"] < week]
    superseded_ids = {e.get("supersedes") for e in visible if e.get("supersedes")}
    active = [e for e in visible if e["id"] not in superseded_ids]
    history = [e for e in visible if e["id"] in superseded_ids]
    by_key = {}
    for entry in active:
        by_key.setdefault(entry.get("key", ""), []).append(entry)
    conflicts = [{"key": k, "entries": [e["id"] for e in v]} for k, v in by_key.items()
                 if k and len(v) > 1]
    return {"layer": layer, "active": active, "history": history, "conflicts": conflicts}


# --------------------------------------------------------------------------------------------- render ---

def _normalize_terms(values) -> list:
    if isinstance(values, str):
        values = [values]
    out = []
    for v in values or ():
        s = str(v or "").strip().lower()
        if s:
            out.append(s)
    return out


def _entry_relevance(entry: dict, tags: set, subjects: set, season: int, week: int, layer: str) -> float:
    entry_tags = {str(t).lower() for t in entry.get("tags") or ()}
    entry_subjects = {str(s).lower() for s in entry.get("subjects") or ()}
    if entry.get("key"):
        entry_subjects.add(str(entry["key"]).lower())
    if entry.get("subject"):
        entry_subjects.add(str(entry["subject"]).lower())
    subject_hits = len(entry_subjects & subjects)
    tag_hits = len(entry_tags & tags)
    score = LAYER_PRIORITY.get(layer, 1) + subject_hits * 4 + tag_hits * 2
    # Recency tie-break: newer entries (closer to, but strictly before, the publication week) rank higher.
    age = max(0, week - int(entry.get("week", 0)))
    score += max(0.0, 1.0 - age / 10.0)
    if entry.get("verified"):
        score += 0.25
    return score


def _entry_line(layer: str, entry: dict) -> str:
    flag = "VERIFIED" if entry.get("verified") else "OPINION"
    prov = f"W{entry['week']} · {entry['source']} · {flag} · conf {entry['confidence']}"
    if entry.get("note"):
        prov += f" · {entry['note']}"
    if layer == "outlook":
        return f"- [{prov}] {entry['text']}"
    if layer == "focus":
        return f"- [{prov}] {entry.get('kind', 'focus')} — {entry.get('subject', '')}: {entry['text']}"
    if layer == "relationships":
        tags = ", ".join(entry.get("relationship_tags") or entry.get("tags") or []) or "no tags"
        ev = f"; evidence: {entry['evidence']}" if entry.get("evidence") else ""
        return f"- [{prov}] {entry['key']}: trust {entry['trust']:+.2f} ({tags}){ev}"
    if layer == "graded_picks":
        res = f": {entry['result']}" if entry.get("result") else ""
        ref = f" [{entry['ref']}]" if entry.get("ref") else ""
        return f"- [{prov}]{ref} {entry['text']}{res}"
    if layer == "change_notes":
        reason = f" — reason: {entry['reason']}" if entry.get("reason") else ""
        return f"- [{prov}] {entry['text']}{reason}"
    return f"- [{prov}] {entry}"


def render_state_block(state: dict, *, season: int, week: int, tags=(), subjects=(), max_chars: int = DEFAULT_MAX_CHARS,
                       include_identity: bool = True) -> str:
    """Render the immutable identity root plus the relevant mutable layers for one publication week.

    Relevant entries (matching this week's tags or subjects) sort first, then by layer priority and recency.
    Within each layer the per-layer cap keeps the prompt compact. Any visible entry dropped by a layer cap or the
    character budget is counted in an explicit omission marker, so a cut is never silent.
    """
    season, week = _week_pair(season, week)
    max_chars = int(max_chars)
    if max_chars <= 0:
        return ""
    identity = assert_identity(state)
    identity_text = identity.get("identity_line") or identity.get("voice") or ""
    if identity.get("identity_line") and identity.get("voice"):
        identity_text = f"{identity['identity_line']}\n{identity['voice']}"
    root_block = ""
    if include_identity and identity_text.strip():
        root_block = f"WHO YOU ARE (immutable identity root; hash {identity['root_hash'][:12]}):\n{identity_text.strip()}"
    tag_set = set(_normalize_terms(tags))
    subject_set = set(_normalize_terms(subjects))
    reserve = 100 if max_chars >= 220 else 0
    hard_limit = max_chars - reserve
    root_cost = len(HEADER) + (2 + len(root_block) if root_block else 0)
    if root_block and root_cost > hard_limit:
        marker = " [... identity truncated to fit prompt budget]"
        room = max(0, hard_limit - len(HEADER) - 2 - len(marker))
        root_block = root_block[:room].rstrip() + marker
        root_cost = len(HEADER) + 2 + len(root_block)

    candidates = []
    omitted_relevance = 0
    for layer in MUTABLE_LAYERS:
        resolved = resolve_layer(state, layer, season=season, week=week)
        active = resolved["active"]
        conflict_ids = {eid for c in resolved["conflicts"] for eid in c["entries"]}
        scored = sorted(
            active,
            key=lambda e: (-_entry_relevance(e, tag_set, subject_set, season, week, layer),
                           -int(e.get("week", 0)), -int(e.get("version", 0)), e["id"]),
        )
        limit = LAYER_LIMITS.get(layer, len(scored))
        kept, dropped = scored[:limit], scored[limit:]
        omitted_relevance += len(dropped)
        for entry in kept:
            line = _entry_line(layer, entry)
            if entry["id"] in conflict_ids:
                line = f"- CONFLICT (unresolved same-key entries — do not treat as settled): {line[2:]}"
            candidates.append({
                "layer": layer, "line": line,
                "score": _entry_relevance(entry, tag_set, subject_set, season, week, layer),
                "week": int(entry.get("week", 0)), "version": int(entry.get("version", 0)), "id": entry["id"],
            })
    candidates.sort(key=lambda c: (-c["score"], -c["week"], -c["version"], c["id"]))

    # Group rendered lines back by layer, preserving relevance order inside each layer.
    lines_by_layer = {layer: [] for layer in MUTABLE_LAYERS}
    used = root_cost
    omitted_budget = 0
    for cand in candidates:
        heading_overhead = 0 if lines_by_layer[cand["layer"]] else len(LAYER_HEADINGS[cand["layer"]]) + 2
        cost = len(cand["line"]) + 1 + heading_overhead
        if used + cost > hard_limit:
            omitted_budget += 1
            continue
        lines_by_layer[cand["layer"]].append(cand["line"])
        used += cost

    parts = [HEADER]
    if root_block:
        parts.append(root_block)
    for layer in MUTABLE_LAYERS:
        if lines_by_layer[layer]:
            parts.append(LAYER_HEADINGS[layer] + "\n" + "\n".join(lines_by_layer[layer]))
    omitted = omitted_relevance + omitted_budget
    if omitted:
        parts.append(f"[omitted {omitted} lower-relevance item(s) to stay within the prompt budget]")
    out = "\n\n".join(p for p in parts if p)
    if len(out) > max_chars:
        marker = "\n[... truncated to fit prompt budget]"
        if max_chars <= len(marker):
            out = marker[:max_chars]
        else:
            out = out[:max_chars - len(marker)].rstrip() + marker
    return out
