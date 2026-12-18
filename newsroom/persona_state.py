"""Layered persona state prototype (Spike 9, P1; docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md §6/§9).

Additive offline prototype. Nothing in the production writer, social or opinion-desk path calls this module and
``enabled()`` is False unless ``MU_PERSONA_STATE_ENABLED`` is set (the flag has no effect yet: no production caller
calls ``enabled()``); existing prompts and behaviour are unchanged.

The state has one immutable **identity root** (the hand-written identity line, voice, sliders, traits, views,
want/fear) and five mutable, versioned layers on top:

  outlook         the writer's current season outlook / evolving thesis
  focus           what they are currently watching, including a temporary grudge or watch-list item
  relationships   a snapshot of how they feel about a team, player or coach (trust, tags, evidence)
  graded_picks    deterministic graded picks and season calls (verified ledger entries)
  change_notes    explicit "I changed my mind" records

Every mutable update carries provenance (season, week, source, confidence, verified flag, optional note) and is
appended rather than editing history. A layer entry may ``supersede`` an earlier entry in the same layer (the
update helpers default to superseding the latest active entry at or before the update's date with the same key,
so history records evolution and a backdated backfill slots into an existing chain instead of forking it).
Reads are **as of before the publication week** — the same ``week < W`` rule as ``newsroom/agent_memory.py`` — so
regenerating an old week cannot see a later update or a future supersede. Outlook, focus and relationships carry
across seasons (an entry from any earlier ``(season, week)`` stays visible and a week-1 read does not reset them);
graded picks and change notes remain per-season as-of reads.

Every caller-supplied string is flattened and sanitised at write and every interpolated field again at render,
so a field cannot forge a new prompt line or heading. ``render_state_block`` turns a state into a prompt block by
relevance (matching tags/subjects first, then recency and layer priority) under per-layer caps and a character
budget; conflict groups are kept or dropped as a unit so caps cannot show only one side, and anything dropped is
named in an explicit omission marker. The identity root is always rendered first and verified against its hash
before rendering; the digest detects accidental edits, not a caller who recomputes the hash, so a future
production use should keep the digest outside the mutable state.
"""
import copy
import hashlib
import json
import os

from newsroom.memory_provenance import sanitize_for_prompt, sanitize_provenance_field

SCHEMA_VERSION = "persona-state-v1"

IDENTITY = "identity"
MUTABLE_LAYERS = ("outlook", "focus", "relationships", "graded_picks", "change_notes")
CROSS_SEASON_LAYERS = ("outlook", "focus", "relationships")
LAYERS = (IDENTITY,) + MUTABLE_LAYERS
CONFIDENCE_LEVELS = ("low", "medium", "high")
FOCUS_KINDS = ("focus", "grudge", "watch")
RELATIONSHIP_TARGET_TYPES = ("player", "coach", "team")
GRADED_RESULTS = ("CORRECT", "WRONG", "PUSH", "RIGHT", "PENDING")
RESERVED_UPDATE_FIELDS = frozenset({
    "id", "version", "layer", "key", "subjects", "tags", "supersedes", "season", "week", "source",
    "confidence", "verified", "note",
})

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
    The module is pure and safe to import either way; no production caller consults it in this spike and the
    flag has no effect yet.
    """
    raw = os.environ.get("MU_PERSONA_STATE_ENABLED") if env is None else env
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------------------------------- helpers ---

def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _stringify_keys(value):
    if isinstance(value, dict):
        return {str(k): _stringify_keys(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_stringify_keys(v) for v in value]
    return value


def _identity_hash(identity: dict) -> str:
    body = {k: v for k, v in identity.items() if k != "root_hash"}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def _week_pair(season, week) -> tuple:
    if isinstance(season, bool) or isinstance(week, bool):
        raise PersonaStateError(f"season and week must be integers, got {season!r}, {week!r}")
    try:
        s, w = int(season), int(week)
    except (TypeError, ValueError):
        raise PersonaStateError(f"season and week must be integers, got {season!r}, {week!r}")
    season_text, week_text = str(season).strip(), str(week).strip()
    if (not season_text.lstrip("-").isascii() or not season_text.lstrip("-").isdigit()
            or not week_text.lstrip("-").isascii() or not week_text.lstrip("-").isdigit()):
        raise PersonaStateError(f"season and week must be ASCII integers, got {season!r}, {week!r}")
    if s < 0 or w < 1:
        raise PersonaStateError(f"season must be >= 0 and week >= 1, got {s}, {w}")
    return s, w


def _clean(value, max_chars: int = 300) -> str:
    return sanitize_for_prompt(value, max_chars=max_chars)


def _clean_deep(value, max_chars: int = 500):
    if isinstance(value, str):
        return _clean(value, max_chars)
    if isinstance(value, dict):
        return {_clean(k, 80): _clean_deep(v, max_chars) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean_deep(v, max_chars) for v in value]
    return copy.deepcopy(value)


def _provenance(season, week, source, confidence, verified, note="") -> dict:
    season, week = _week_pair(season, week)
    source = _clean(source, 80)
    if not source:
        raise PersonaStateError("every persona-state update needs a non-empty source")
    confidence = str(confidence or "medium").strip().lower()
    if confidence not in CONFIDENCE_LEVELS:
        raise PersonaStateError(f"confidence must be one of {CONFIDENCE_LEVELS}, got {confidence!r}")
    if not isinstance(verified, bool):
        raise PersonaStateError(f"verified must be a boolean, got {verified!r}")
    return {"season": season, "week": week, "source": source, "confidence": confidence,
            "verified": verified, "note": _clean(note, 300)}


def _tags(values, max_chars: int = 60) -> list:
    if isinstance(values, str):
        values = [values]
    out = []
    for v in values or ():
        s = _clean(v, max_chars)
        if s and s not in out:
            out.append(s)
    return out


def _subjects(values) -> list:
    return _tags(values)


# --------------------------------------------------------------------------------------------- identity ---

def build_identity_root(*, agent_id: str, display_name: str = "", identity_line: str = "", persona: dict = None,
                        traits=None) -> dict:
    """The immutable identity root: the hand-written identity line plus the persona's fixed character fields."""
    persona = _stringify_keys(copy.deepcopy(persona or {}))
    if traits is None:
        traits = persona.get("traits") or []
    root = {
        "agent_id": _clean(agent_id, 120),
        "display_name": _clean(display_name, 120),
        "identity_line": _clean(identity_line, 500),
        "voice": _clean(persona.get("voice") or "", 1000),
        "sliders": _clean_deep(persona.get("sliders") or {}, 100),
        "traits": [_clean(t, 60) for t in (traits or [])],
        "views": _clean_deep(persona.get("views") or [], 500),
        "want": _clean(persona.get("want") or "", 300),
        "fear": _clean(persona.get("fear") or "", 300),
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


def _default_supersede(state: dict, layer: str, key: str, season: int, week: int) -> str:
    """Latest entry in `layer` with the same key at or before the update's own date.

    A backdated write never supersedes a later entry directly; it supersedes the entry that was in force at its
    date (even if a later entry has since superseded that one) and `_append` re-links the later child to the
    backfill so the chain stays linear and every read sees the right single version.
    """
    date = (int(season), int(week))
    matches = [e for e in state["layers"][layer]
               if e.get("key", "") == key and (int(e["season"]), int(e["week"])) <= date]
    if not matches:
        return None
    best = max(matches, key=lambda e: (int(e["season"]), int(e["week"]), int(e.get("version", 0)), e["id"]))
    return best["id"]


def _append(state: dict, layer: str, *, key: str = "", subjects=(), tags=(), provenance: dict,
            supersedes: str = None, fields: dict = None, auto_supersede: bool = False) -> dict:
    if layer == IDENTITY:
        raise IdentityImmutableError("the identity root is immutable; only mutable layers can be updated")
    if layer not in MUTABLE_LAYERS:
        raise PersonaStateError(f"unknown persona-state layer {layer!r}")
    if fields and RESERVED_UPDATE_FIELDS & set(fields):
        raise PersonaStateError(f"fields cannot override reserved names: {sorted(RESERVED_UPDATE_FIELDS & set(fields))}")
    if provenance.get("verified") is True and not (
            layer == "graded_picks" and str(provenance.get("source") or "").strip().lower() == "graded_ledger"):
        raise PersonaStateError("verified is only allowed for ledger-sourced graded_picks")
    assert_identity(state)
    entries = state["layers"][layer]
    new_date = (int(provenance["season"]), int(provenance["week"]))
    subjects_clean = _subjects(subjects)
    tags_clean = _tags(tags)
    new_like = {**provenance, **copy.deepcopy(fields or {}), "key": key,
                "subjects": subjects_clean, "tags": tags_clean}
    envelope = {"id", "version", "layer", "key", "subjects", "tags", "supersedes"}
    new_content = canonical_json({k: v for k, v in new_like.items() if k not in envelope})
    for existing in entries:
        if (existing.get("key", "") == key
                and (int(existing["season"]), int(existing["week"])) == new_date):
            old_content = canonical_json({k: v for k, v in existing.items() if k not in envelope})
            if old_content == new_content:
                # Same content on the same date is a no-op (reruns do not fork or duplicate the chain).
                return copy.deepcopy(state)
    if supersedes:
        target = next((e for e in entries if e["id"] == supersedes), None)
        if target is None:
            raise PersonaStateError(f"supersedes {supersedes!r} is not an entry in layer {layer!r}")
        if target.get("key", "") != key:
            raise PersonaStateError("a superseding entry must keep the same layer key")
        if (int(target["season"]), int(target["week"])) > new_date:
            raise PersonaStateError("a backdated entry cannot explicitly supersede a later entry")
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
        "subjects": subjects_clean,
        "tags": tags_clean,
        "supersedes": supersedes,
        **provenance,
        **copy.deepcopy(fields or {}),
    }
    target_entries.append(entry)
    # A backfill inserted into an existing chain becomes the parent of the later entries that superseded its
    # target, keeping one linear history: W2 <- W3 <- W7 rather than W2 <- W3 and W2 <- W7. A backfill older
    # than every stored entry links the earliest later same-key entry (with no supersedes yet) to it instead.
    if supersedes:
        for existing in target_entries:
            if (existing["id"] != entry_id and existing.get("supersedes") == supersedes
                    and (int(existing["season"]), int(existing["week"])) > new_date):
                existing["supersedes"] = entry_id
    elif auto_supersede:
        later = [e for e in target_entries
                 if e["id"] != entry_id and e.get("key", "") == key
                 and (int(e["season"]), int(e["week"])) > new_date and not e.get("supersedes")]
        if later:
            earliest = min(later, key=lambda e: (int(e["season"]), int(e["week"]),
                                                 int(e.get("version", 0)), e["id"]))
            earliest["supersedes"] = entry_id
    return new


def set_outlook(state: dict, text: str, *, season: int, week: int, source: str, confidence: str = "medium",
                verified: bool = False, supersedes: str = None, note: str = "", tags=(), subjects=()) -> dict:
    """Add the current season outlook; by default it supersedes the previous active outlook at or before its date."""
    text = _clean(text, 1000)
    if not text:
        raise PersonaStateError("outlook text must not be empty")
    prov = _provenance(season, week, source, confidence, verified, note)
    auto = supersedes is None
    sup = supersedes if not auto else _default_supersede(
        state, "outlook", "", prov["season"], prov["week"])
    return _append(state, "outlook", key="", subjects=subjects, tags=tags, provenance=prov, supersedes=sup,
                   fields={"text": text}, auto_supersede=auto)


def set_focus(state: dict, subject: str, *, text: str = "", kind: str = "focus", season: int, week: int, source: str,
              confidence: str = "medium", verified: bool = False, supersedes: str = None, note: str = "",
              tags=()) -> dict:
    """Add a current focus/grudge/watch item for `subject`; supersedes the active item for the same subject."""
    subject = _clean(subject, 120)
    if not subject:
        raise PersonaStateError("focus needs a subject (team, player, coach or topic)")
    kind = str(kind or "focus").strip().lower()
    if kind not in FOCUS_KINDS:
        raise PersonaStateError(f"focus kind must be one of {FOCUS_KINDS}, got {kind!r}")
    text = _clean(text, 500)
    if not text:
        text = f"{kind} on {subject}"
    prov = _provenance(season, week, source, confidence, verified, note)
    auto = supersedes is None
    sup = supersedes if not auto else _default_supersede(
        state, "focus", subject.lower(), prov["season"], prov["week"])
    return _append(state, "focus", key=subject.lower(), subjects=[subject], tags=tags, provenance=prov,
                   supersedes=sup, fields={"subject": subject, "text": text, "kind": kind},
                   auto_supersede=auto)


def set_relationship(state: dict, target_type: str, target_id, *, trust: float, tags=(), evidence: str = "",
                     season: int, week: int, source: str, confidence: str = "medium", verified: bool = False,
                     supersedes: str = None, note: str = "") -> dict:
    """Snapshot how the writer feels about one target (one active row per target, history kept via supersedes)."""
    tt = str(target_type or "").strip().lower()
    if tt not in RELATIONSHIP_TARGET_TYPES:
        raise PersonaStateError(f"target_type must be one of {RELATIONSHIP_TARGET_TYPES}, got {tt!r}")
    if target_id is None or str(target_id).strip() == "":
        raise PersonaStateError("relationship needs a target_id")
    target_id = _clean(target_id, 120)
    try:
        trust = round(max(-1.0, min(1.0, float(trust))), 2)
    except (TypeError, ValueError):
        raise PersonaStateError(f"trust must be numeric, got {trust!r}")
    key = f"{tt}:{target_id}"
    prov = _provenance(season, week, source, confidence, verified, note)
    auto = supersedes is None
    sup = supersedes if not auto else _default_supersede(
        state, "relationships", key, prov["season"], prov["week"])
    return _append(state, "relationships", key=key, subjects=[key], tags=tags, provenance=prov, supersedes=sup,
                   fields={"target_type": tt, "target_id": target_id, "trust": trust,
                           "relationship_tags": _tags(tags), "evidence": _clean(evidence, 300)},
                   auto_supersede=auto)


def record_graded_result(state: dict, text: str, *, season: int, week: int, result: str = None,
                         source: str = "graded_ledger", verified: bool = True, confidence: str = "high",
                         subject_type: str = None, subject_id=None, ref: str = "", tags=(), note: str = "") -> dict:
    """Append one deterministic graded pick/season-call result.

    One active entry per graded ref: a PENDING/None entry never outranks a graded result, an identical result is
    a no-op, and a changed result supersedes the active version. Two results with an empty ref both survive.
    """
    text = _clean(text, 500)
    if not text:
        raise PersonaStateError("graded result text must not be empty")
    result = str(result).strip().upper() if result is not None else None
    if result is not None and result not in GRADED_RESULTS:
        raise PersonaStateError(f"result must be one of {GRADED_RESULTS}, got {result!r}")
    ref = _clean(ref, 120)
    subject_type = _clean(subject_type, 40).lower() or None if subject_type is not None else None
    subject_id = _clean(subject_id, 120) if subject_id is not None else None
    subjects = []
    if subject_type and subject_id is not None:
        subjects = [f"{subject_type}:{subject_id}"]
    prov = _provenance(season, week, source, confidence, verified, note)
    sup = None
    if ref:
        actives = [e for e in _active_entries(state, "graded_picks") if e.get("key", "") == ref]
        is_final = result not in (None, "PENDING")
        final_actives = [e for e in actives if e.get("result") not in (None, "PENDING")]
        if is_final:
            if any(e.get("result") == result and e.get("text") == text
                   and e.get("subject_type") == subject_type and e.get("subject_id") == subject_id
                   for e in final_actives):
                return copy.deepcopy(state)
        else:
            if final_actives:
                return copy.deepcopy(state)

            if any(e.get("result") == result and e.get("text") == text
                   and e.get("subject_type") == subject_type and e.get("subject_id") == subject_id
                   for e in actives):
                return copy.deepcopy(state)
        if actives:
            latest = max(actives, key=lambda e: (int(e["season"]), int(e["week"]),
                                                 int(e.get("version", 0)), e["id"]))
            sup = latest["id"]
    return _append(state, "graded_picks", key=ref, subjects=subjects, tags=tags, provenance=prov,
                   supersedes=sup,
                   fields={"text": text, "result": result, "subject_type": subject_type,
                           "subject_id": subject_id, "ref": ref})


def add_change_note(state: dict, text: str, *, season: int, week: int, source: str, reason: str = "",
                    confidence: str = "medium", verified: bool = False, tags=(), subjects=()) -> dict:
    """Append an explicit change-of-mind note with provenance."""
    text = _clean(text, 500)
    if not text:
        raise PersonaStateError("change note text must not be empty")
    reason = _clean(reason, 300)
    prov = _provenance(season, week, source, confidence, verified, note=reason)
    return _append(state, "change_notes", key="", subjects=subjects, tags=tags, provenance=prov, supersedes=None,
                   fields={"text": text, "reason": reason})


def update_layer(state: dict, layer: str, fields: dict, *, season: int, week: int, source: str,
                 confidence: str = "medium", verified: bool = False, supersedes: str = None, key: str = "",
                 tags=(), subjects=(), note: str = "") -> dict:
    """Generic append (used by tests/tools): refuses the identity root, reserved provenance names and bad input."""
    if layer == IDENTITY:
        raise IdentityImmutableError("the identity root is immutable; only mutable layers can be updated")
    if not isinstance(fields, dict):
        raise PersonaStateError("fields must be a dict")
    reserved = RESERVED_UPDATE_FIELDS & set(fields)
    if reserved:
        raise PersonaStateError(f"fields cannot override reserved names: {sorted(reserved)}")
    prov = _provenance(season, week, source, confidence, verified, note)
    clean_fields = {}
    for k, v in fields.items():
        clean_key = _clean(k, 60)
        if clean_key in RESERVED_UPDATE_FIELDS:
            raise PersonaStateError(f"fields cannot override reserved names: {[clean_key]}")
        if isinstance(v, str):
            clean_fields[clean_key] = _clean(v, 1000 if clean_key == "text" else 300)
        elif isinstance(v, (list, tuple)):
            clean_fields[clean_key] = [_clean(item, 60) if isinstance(item, str) else copy.deepcopy(item) for item in v]
        else:
            clean_fields[clean_key] = copy.deepcopy(v)
    key = _clean(key, 120)
    return _append(state, layer, key=key, subjects=subjects, tags=tags, provenance=prov, supersedes=supersedes,
                   fields=clean_fields)


# --------------------------------------------------------------------------------------------- reads ---

def _entry_visible(entry: dict, layer: str, season: int, week: int) -> bool:
    """Before-publication-week visibility: outlook/focus/relationships carry across seasons; graded picks and
    change notes stay per-season as-of reads."""
    if layer in CROSS_SEASON_LAYERS:
        return (int(entry["season"]), int(entry["week"])) < (season, week)
    return entry["season"] == season and entry["week"] < week


def visible_entries(state: dict, layer: str, *, season: int, week: int) -> list:
    """Entries visible before the publication point and not yet superseded by a visible entry.

    Outlook, focus and relationships carry across seasons: an earlier season's entry stays visible until a
    newer visible entry supersedes it (so a season's week 1 read does not reset them). Graded picks and change
    notes remain same-season as-of reads.
    """
    if layer == IDENTITY:
        raise PersonaStateError("read the identity root with assert_identity/identity_digest")
    if layer not in MUTABLE_LAYERS:
        raise PersonaStateError(f"unknown layer {layer!r}")
    assert_identity(state)
    season, week = _week_pair(season, week)
    entries = state["layers"][layer]
    visible = [e for e in entries if _entry_visible(e, layer, season, week)]
    superseded = {e.get("supersedes") for e in visible if e.get("supersedes")}
    return [e for e in visible if e["id"] not in superseded]


def resolve_layer(state: dict, layer: str, *, season: int, week: int) -> dict:
    """Active visible entries, superseded history and any unresolved same-key conflict for one layer."""
    if layer == IDENTITY:
        raise PersonaStateError("read the identity root with assert_identity/identity_digest")
    if layer not in MUTABLE_LAYERS:
        raise PersonaStateError(f"unknown layer {layer!r}")
    assert_identity(state)
    season, week = _week_pair(season, week)
    entries = state["layers"][layer]
    visible = [e for e in entries if _entry_visible(e, layer, season, week)]
    superseded_ids = {e.get("supersedes") for e in visible if e.get("supersedes")}
    active = [e for e in visible if e["id"] not in superseded_ids]
    history = [e for e in visible if e["id"] in superseded_ids]
    by_key = {}
    for entry in active:
        by_key.setdefault(entry.get("key", ""), []).append(entry)
    # Outlooks carry key "" by design, so an empty key must still be checked for conflict; change notes and
    # graded picks with an empty ref are independent list entries, not competing versions.
    conflicts = [
        {"key": k, "entries": [e["id"] for e in v]}
        for k, v in by_key.items()
        if len(v) > 1 and (k or layer not in ("graded_picks", "change_notes"))
    ]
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


def _entry_is_verified(layer: str, entry: dict) -> bool:
    """Verified is only valid for ledger-sourced graded_picks; anything else (or a non-boolean flag) is an
    opinion at render/read time."""
    if layer != "graded_picks":
        return False
    if entry.get("verified") is not True:
        return False
    return str(entry.get("source") or "").strip().lower() == "graded_ledger"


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
    entry_season, entry_week = int(entry.get("season", season)), int(entry.get("week", 0))
    if entry_season == season:
        age = max(0, week - entry_week)
    else:
        age = max(1, (season - entry_season) * 24 + week - entry_week)
    score += max(0.0, 1.0 - age / 10.0)
    if _entry_is_verified(layer, entry):
        score += 0.25
    return score


def _entry_line(layer: str, entry: dict) -> str:
    flag = "VERIFIED" if _entry_is_verified(layer, entry) else "OPINION"
    source = sanitize_provenance_field(entry.get("source"), 80)
    confidence = sanitize_provenance_field(entry.get("confidence"), 20)
    prov = f"W{int(entry['week'])} · {flag} · {source} · conf {confidence}"
    note = sanitize_provenance_field(entry.get("note"), 300) if entry.get("note") else ""
    if note:
        prov += f" · {note}"
    if layer == "outlook":
        content = _clean(entry.get("text"), 1000)
    elif layer == "focus":
        content = (f"{_clean(entry.get('kind', 'focus'), 20)} — "
                   f"{_clean(entry.get('subject', ''), 120)}: {_clean(entry.get('text'), 500)}")
    elif layer == "relationships":
        tags = ", ".join(str(t) for t in (entry.get("relationship_tags") or entry.get("tags") or [])) or "no tags"
        tags = _clean(tags, 300)
        evidence = _clean(entry.get("evidence"), 300)
        ev = f"; evidence: {evidence}" if evidence else ""
        try:
            trust = float(entry.get("trust", 0.0))
        except (TypeError, ValueError):
            trust = 0.0
        content = (f"{_clean(entry.get('key'), 160)}: trust {trust:+.2f} ({tags}){ev}")
    elif layer == "graded_picks":
        res = f": {_clean(entry.get('result'), 20)}" if entry.get("result") else ""
        ref = f" [{sanitize_provenance_field(entry.get('ref'), 120)}]" if entry.get("ref") else ""
        content = f"{ref} {_clean(entry.get('text'), 500)}{res}"
    elif layer == "change_notes":
        reason = _clean(entry.get("reason"), 300)
        reason_text = f" — reason: {reason}" if reason else ""
        content = f"{_clean(entry.get('text'), 500)}{reason_text}"
    else:
        content = _clean(entry, 500)
    content = sanitize_for_prompt(content, max_chars=5000).strip()
    return f"- [{prov}] {content}"


def _budget_split(max_chars: int) -> int:
    reserve = 120 if max_chars >= 240 else min(max_chars, 90)
    return max(0, max_chars - reserve)


def _tiny_truncate(out: str, max_chars: int, *, identity_dropped: bool = False) -> str:
    if len(out) <= max_chars:
        return out
    marker = "\n[... truncated to fit prompt budget]" if not identity_dropped else \
        "\n[... truncated to fit prompt budget; identity root omitted]"
    if max_chars <= len(marker):
        return marker.lstrip("\n")[:max_chars]
    return out[:max_chars - len(marker)].rstrip() + marker


def render_state_block(state: dict, *, season: int, week: int, tags=(), subjects=(), max_chars: int = DEFAULT_MAX_CHARS,
                       include_identity: bool = True) -> str:
    """Render the immutable identity root plus relevant mutable layers for one publication week.

    Relevant entries (matching this week's tags or subjects) sort first, then by layer priority and recency.
    Within each layer the per-layer cap keeps the prompt compact; unresolved same-key conflict groups are kept or
    dropped as a unit. Anything dropped by a layer cap or the character budget is counted in an explicit omission
    marker, so a cut is never silent and a conflict never shows only one side.
    """
    season, week = _week_pair(season, week)
    max_chars = int(max_chars)
    if max_chars <= 0:
        return ""
    identity = assert_identity(state)
    identity_text = _clean(identity.get("identity_line"), 500) or _clean(identity.get("voice"), 1000)
    voice = _clean(identity.get("voice"), 1000)
    if _clean(identity.get("identity_line"), 500) and voice:
        identity_text = f"{_clean(identity.get('identity_line'), 500)}\n{voice}"
    root_block = ""
    identity_present = bool(include_identity and identity_text.strip())
    if identity_present:
        root_block = (f"WHO YOU ARE (immutable identity root; hash {identity['root_hash'][:12]}):\n"
                      f"{identity_text.strip()}")
    tag_set = set(_normalize_terms(tags))
    subject_set = set(_normalize_terms(subjects))
    hard_limit = _budget_split(max_chars)
    root_cost = len(HEADER) + (2 + len(root_block) if root_block else 0)
    identity_dropped = False
    if root_block and root_cost > hard_limit:
        marker = " [... identity truncated to fit prompt budget]"
        room = max(0, hard_limit - len(HEADER) - 2 - len(marker))
        if room <= 0:
            root_block = ""
            identity_dropped = True
        else:
            root_block = root_block[:room].rstrip() + marker
            identity_dropped = True
        root_cost = len(HEADER) + (2 + len(root_block) if root_block else 0)

    units = []
    omitted_relevance = 0
    conflict_omitted_relevance = 0
    for layer in MUTABLE_LAYERS:
        resolved = resolve_layer(state, layer, season=season, week=week)
        active = resolved["active"]
        conflict_keys = {c["key"] for c in resolved["conflicts"]}
        grouped = {}
        for entry in active:
            if entry.get("key", "") in conflict_keys:
                gkey = ("conflict", entry.get("key", ""))
            else:
                gkey = ("single", entry["id"])
            grouped.setdefault(gkey, []).append(entry)
        layer_units = []
        for gkey, group in grouped.items():
            scored = sorted(
                group,
                key=lambda e: (-_entry_relevance(e, tag_set, subject_set, season, week, layer),
                               -int(e.get("week", 0)), -int(e.get("version", 0)), e["id"]),
            )
            lines = []
            for entry in scored:
                line = _entry_line(layer, entry)
                if gkey[0] == "conflict":
                    line = f"- CONFLICT (unresolved same-key entries — do not treat as settled): {line[2:]}"
                lines.append(line)
            best = _entry_relevance(scored[0], tag_set, subject_set, season, week, layer)
            layer_units.append({
                "layer": layer, "lines": lines, "entries": scored, "score": best,
                "week": max(int(e.get("week", 0)) for e in scored),
                "version": max(int(e.get("version", 0)) for e in scored),
                "id": scored[0]["id"], "conflict": gkey[0] == "conflict",
            })
        layer_units.sort(key=lambda u: (-u["score"], -u["week"], -u["version"], u["id"]))
        limit = LAYER_LIMITS.get(layer, len(active))
        kept = 0
        for unit in layer_units:
            if kept + len(unit["entries"]) <= limit or (unit["conflict"] and kept == 0):
                units.append(unit)
                kept += len(unit["entries"])
            else:
                omitted_relevance += len(unit["entries"])
                if unit["conflict"]:
                    conflict_omitted_relevance += 1
    units.sort(key=lambda u: (-u["score"], -u["week"], -u["version"], u["id"]))

    lines_by_layer = {layer: [] for layer in MUTABLE_LAYERS}
    used = len(HEADER) + (2 + len(root_block) if root_block else 0)
    omitted_budget = 0
    conflict_omitted_budget = 0
    for unit in units:
        layer = unit["layer"]
        heading_overhead = 0 if lines_by_layer[layer] else len(LAYER_HEADINGS[layer]) + 2
        cost = sum(len(line) + 1 for line in unit["lines"]) + heading_overhead
        if used + cost > hard_limit:
            omitted_budget += len(unit["lines"])
            if unit["conflict"]:
                conflict_omitted_budget += 1
            continue
        lines_by_layer[layer].extend(unit["lines"])
        used += cost

    parts = [HEADER]
    if root_block:
        parts.append(root_block)
    elif identity_dropped and identity_present:
        parts.append("[identity root omitted to fit prompt budget]")
    for layer in MUTABLE_LAYERS:
        if lines_by_layer[layer]:
            parts.append(LAYER_HEADINGS[layer] + "\n" + "\n".join(lines_by_layer[layer]))
    omitted = omitted_relevance + omitted_budget
    conflict_omitted = conflict_omitted_relevance + conflict_omitted_budget
    if omitted:
        extra = f" ({conflict_omitted} unresolved conflict group(s))" if conflict_omitted else ""
        parts.append(f"[omitted {omitted} lower-relevance item(s){extra} to stay within the prompt budget]")
    out = "\n\n".join(p for p in parts if p)
    if len(out) > max_chars:
        out = _tiny_truncate(out, max_chars, identity_dropped=identity_dropped and identity_present)
    return out
