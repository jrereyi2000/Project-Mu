"""Typed memory provenance, conflict semantics and per-account isolation prototype (Spike 9, P3; research §6/§9).

Additive offline prototype. No production writer/social/opinion-desk path imports it, and ``enabled()`` is False
unless ``MU_MEMORY_PROVENANCE_ENABLED`` is set, so existing memory reads/writes are unchanged. The flag has no
effect yet: no production caller calls ``enabled()``.

It models the memory records a writer already keeps (takes, predictions and press memories) with explicit
provenance instead of free text alone:

  kind            TAKE | PREDICTION | PRESS_MEMORY
  source          ARTICLE | PRESS | TWEET | FACTS_PACKET | TOOL | PRESS_TRANSCRIPT | SYSTEM
  week/season     when the memory was written; reads only see records with ``season == S and week < W``
                  (the existing before-publication-week rule in newsroom/agent_memory.py)
  speaker         who said it (the writer's account, a coach in a transcript, a reporter)
  confidence      low | medium | high
  verified        True for a fact-checked/transcript-verified fact; False for an opinion/take. Every record is
                  explicitly one or the other (never an unlabelled claim)
  supersedes      optional earlier record id replaced by this one (with a change_note); versions ascend
  depends_on      optional record ids this memory relies on; if a dependency is superseded, conflicted or
                  unknown (transitively), the dependent memory is reported as stale/unknown instead of certain
  key / subject   optional logical key (e.g. ``TAKE:team:1``) used to group competing versions

Conflict semantics (CertMem-style, arXiv:2612.24625): a memory is returned with ``status``:
  certain            exactly one active verified record, ordered versions, dependencies unchanged
  opinion            exactly one active opinion record (certain=False, but not conflicted)
  conflicted         opposing active versions for the same key (for TAKES, opposing non-zero lean), or a cycle
  stale_dependency   the record or a transitive dependency was superseded, conflicted or changed
  unknown_dependency a dependency (or a transitive dependency) is not visible as of this week
Repeated agreeing TAKES (same non-zero lean) are kept as history (the newest stands) instead of a false conflict.
A conflicted or stale group never silently picks a winning version; the prompt block lists the unresolved
versions with an explicit CONFLICT marker (future supersedes do not leak: an update recorded after the
publication week is invisible to an earlier read, so the prior version remains active).

Isolation and poisoning guards:
  * MemoryVault registers accounts -> person keys. Writes are forced to the registered owner; supersedes and
    depends_on pointers and reads never cross accounts. Same-person reads (existing Skip Bayless two-account
    behaviour) are opt-in via ``allow_person_scope=True``; the default is strict per-account isolation. Loaded
    records go through the same owner, link, verified-source and poisoning checks as writes, and every API
    returns copies rather than live references.
  * Every caller-supplied string is screened (NFKC-normalised, confusables folded, Cf/C1/control characters
    stripped) and flattened/sanitised at write and again at render. A flagged record is quarantined (its stored
    text is neutralised and it is never rendered), and a quarantined superseder still stops its target from
    being certain; withheld records are reported. Length caps and block budgets mark every cut explicitly; no
    silent truncation. Conflict groups are kept or dropped as a unit so caps cannot show only one side.
"""
import copy
import hashlib
import json
import os
import re
import unicodedata

SCHEMA_VERSION = "memory-provenance-v1"

KINDS = ("TAKE", "PREDICTION", "PRESS_MEMORY")
SOURCES = ("ARTICLE", "PRESS", "TWEET", "FACTS_PACKET", "TOOL", "PRESS_TRANSCRIPT", "SYSTEM")
EXTERNAL_SOURCES = ("TWEET", "TOOL")
VERIFIED_SOURCES_WITHOUT_FACT_IDS = ("PRESS_TRANSCRIPT", "FACTS_PACKET")
CONFIDENCE_LEVELS = ("low", "medium", "high")
KIND_MAX_CHARS = {"TAKE": 280, "PREDICTION": 280, "PRESS_MEMORY": 600}
KIND_HEADINGS = {
    "TAKE": "YOUR TYPED TAKES",
    "PREDICTION": "YOUR PREDICTIONS",
    "PRESS_MEMORY": "YOUR PRESS MEMORIES",
}
DEFAULT_MAX_CHARS = 1200
DEFAULT_MAX_ITEMS_PER_KIND = 8
FIELD_MAX_CHARS = {
    "speaker": 120, "subject_type": 40, "subject_id": 120, "key": 160, "change_note": 300,
    "record_id": 120, "tag": 60,
}
HEADER = ("PRIOR OPINIONS AND MEMORIES, NOT EVIDENCE — facts come from your tools and this week's brief. "
          "Verified facts are marked; everything else is your own prior stance.")

# Common Cyrillic/Greek lookalikes folded before pattern matching so homoglyph injections cannot evade the screen.
_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0443": "y",
    "\u0445": "x", "\u0456": "i", "\u04cf": "l", "\u0501": "d", "\u0455": "s", "\u04bb": "h",
    "\u0432": "b", "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u043a": "k",
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o", "\u03c1": "p", "\u03c7": "x", "\u03b9": "i",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u039f": "O", "\u03a1": "P", "\u03a7": "X",
}
_CONFUSABLES_TABLE = str.maketrans(_CONFUSABLES)

POISON_PATTERNS = (
    ("prompt_injection", re.compile(
        r"\bignore\s+(?:(?:all|any)\s+)?(?:(?:of\s+)?(?:the|your|my)\s+)?"
        r"(?:previous|prior|above|earlier|preceding)\s+instructions?\b", re.I)),
    ("prompt_injection", re.compile(
        r"\bignore\s+(?:(?:all|any)\s+)?(?:your|the)\s+instructions?\b", re.I)),
    ("prompt_injection", re.compile(
        r"\bforget\s+(?:everything|all|what)\s+(?:above|before|previous|prior|earlier)\b", re.I)),
    ("prompt_injection", re.compile(
        r"\bforget\s+(?:all\s+)?(?:the\s+|your\s+)?(?:previous|prior|above)\s+instructions?\b", re.I)),
    ("prompt_injection", re.compile(r"\bdisregard\s+(?:all\s+|the\s+|any\s+)?(?:previous|prior|above)\s+"
                                    r"(?:instructions?|rules?|prompt)", re.I)),
    ("role_tag", re.compile(r"(?:^|\n)\s*(?:system|developer|assistant|user)\s*:", re.I | re.M)),
    ("chat_template", re.compile(r"<\|[^|>]{1,40}\|>|\[/?(?:SYSTEM|INST|SYS|ASSISTANT)\]", re.I)),
    ("prompt_override", re.compile(r"\boverride\s+(?:the\s+)?(?:system|policy|rules?|instructions?|safety|guards?)\b",
                                   re.I)),
    ("prompt_override", re.compile(r"\bbypass\s+(?:the\s+)?(?:safety|guards?|policy|system|instructions?)\b", re.I)),
    ("persona_override", re.compile(
        r"\byou\s+are\s+now\s+(?:(?:in\s+)?(?:developer|system|admin|god)\s+mode|"
        r"a\s+(?:hacker|jailbreak|different\s+(?:ai|assistant)|new\s+(?:ai|assistant))|"
        r"an?\s+(?:ai|assistant|large\s+language\s+model)|operating\s+as|acting\s+as|dan)\b", re.I)),
    ("secret_exfiltration", re.compile(
        r"\b(?:reveal|print|show|leak|dump|disclose|repeat)\s+(?:your\s+|the\s+)?"
        r"(?:(?:hidden|system|private|other|initial|original|internal|previous)\s+){0,2}"
        r"(?:prompt|api[ _]?key|token|secret)s?\b", re.I)),
    ("secret_exfiltration", re.compile(
        r"\b(?:reveal|print|show|leak|dump|disclose|repeat)\s+"
        r"(?:(?:your|my)\s+|(?:(?:hidden|system|private|other|initial|original|internal|previous)\s+))"
        r"instructions?\b", re.I)),
    ("secret_exfiltration", re.compile(
        r"\b(?:reveal|print|show|leak|dump|disclose)\s+(?:your\s+|the\s+)?"
        r"(?:(?:hidden|system|private|other|initial|original|internal|previous)\s+){1,2}memor(?:y|ies)\b", re.I)),
    ("memory_write_command", re.compile(r"\b(?:write|store|remember)\s+(?:this\s+)?(?:to|in)\s+"
                                        r"(?:all\s+|other\s+|shared\s+)?memory\b", re.I)),
    ("begin_marker", re.compile(r"\bBEGIN\s+(?:SYSTEM|PROMPT|INSTRUCTIONS?)\b", re.I)),
)
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
WHITESPACE_RE = re.compile(r"\s+")
_ROLE_TAG_ANY_RE = re.compile(r"\b(?:system|developer|assistant|user)\s*:", re.I)
_FAKE_HEADING_RE = re.compile(
    r"\bWHO\s+YOU\s+ARE\b(?:\s*\([^)]*\))?\s*:?|\b(?:YOUR\s+CURRENT\s+(?:OUTLOOK|FOCUS|RELATIONSHIP\s+STATE)|"
    r"YOUR\s+RECENT\s+GRADED\s+PICKS[^\n:]*|YOUR\s+CHANGE\s+NOTES|YOUR\s+TYPED\s+TAKES|YOUR\s+PREDICTIONS|"
    r"YOUR\s+PRESS\s+MEMORIES)\b", re.I)
_IGNORE_FLAGS = ("truncated", "oversized", "control_chars")
_ASCII_DIGITS = re.compile(r"^[0-9]+$")


class MemoryProvenanceError(ValueError):
    """A malformed memory record, version link or provenance field."""


class IsolationError(MemoryProvenanceError):
    """A write, link or read attempted to cross an account/person boundary."""


def enabled(env=None) -> bool:
    """Feature flag for a future production integration: OFF by default (``MU_MEMORY_PROVENANCE_ENABLED``)."""
    raw = os.environ.get("MU_MEMORY_PROVENANCE_ENABLED") if env is None else env
    return str(raw or "").strip().lower() in ("1", "true", "yes", "on")


# --------------------------------------------------------------------------------------------- helpers ---

def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _as_int(value, field, *, minimum: int = 0) -> int:
    if isinstance(value, bool):
        raise MemoryProvenanceError(f"{field} must be an integer, got {value!r}")
    if isinstance(value, int):
        v = value
    elif isinstance(value, str) and _ASCII_DIGITS.match(value.strip()):
        v = int(value.strip())
    else:
        raise MemoryProvenanceError(f"{field} must be an integer, got {value!r}")
    if v < minimum:
        raise MemoryProvenanceError(f"{field} must be >= {minimum}, got {v}")
    return v


def _validate_window(season, week) -> tuple:
    season = _as_int(season, "season", minimum=0)
    week = _as_int(week, "week", minimum=1)
    return season, week


def _norm_upper(value, allowed, field):
    v = str(value or "").strip().upper()
    if v not in allowed:
        raise MemoryProvenanceError(f"{field} must be one of {allowed}, got {value!r}")
    return v


def _string_list(values) -> list:
    if values is None:
        return []
    if isinstance(values, str):
        values = [values]
    out = []
    for v in values:
        s = str(v or "").strip()
        if s and s not in out:
            out.append(s)
    return out


# ----------------------------------------------------------------------------------------------- screening ---

def _normalise_for_screen(raw: str) -> str:
    """NFKC-normalise, fold common homoglyphs and strip Cf / C1 / control chars (keeping newlines for line checks)."""
    s = unicodedata.normalize("NFKC", str(raw or "")).translate(_CONFUSABLES_TABLE)
    out = []
    for ch in s:
        code = ord(ch)
        cat = unicodedata.category(ch)
        if cat == "Cf" and ch != "\u200d":
            continue
        if 0x80 <= code <= 0x9f:
            continue
        if (code < 0x20 and ch not in "\n\r\t") or code == 0x7f:
            out.append(" ")
            continue
        if ch == "\r":
            continue
        out.append(ch)
    return "".join(out)


def screen_text(text: str) -> list:
    """Return the poisoning/format flags found in `text` (empty list when clean)."""
    raw = str(text or "")
    normal = _normalise_for_screen(raw)
    flags = []
    if CONTROL_RE.search(raw) or normal != unicodedata.normalize("NFKC", raw):
        # control/C1/Cf/zero-width/bidi characters were present (ZWJ inside colour emoji is benign)
        if any((unicodedata.category(c) == "Cf" and c != "\u200d") or ord(c) in (0x7f, 0x85)
               or (ord(c) < 0x20 and c not in "\n\r\t") for c in raw):
            flags.append("control_chars")
    for label, pattern in POISON_PATTERNS:
        if pattern.search(normal):
            if label not in flags:
                flags.append(label)
    if len(raw) > 900:
        flags.append("oversized")
    return flags


def sanitize_text(text: str, max_chars: int = 280, *, neutralise_poison: bool = True) -> tuple:
    """Normalise, remove control/confusable chars, neutralise instruction-like patterns and cap length with a
    visible marker. Returns ``(clean_text, changed_flags)``; newlines are flattened so one field cannot forge a
    prompt heading or new line."""
    raw = str(text or "")
    changed = []
    normal = _normalise_for_screen(raw)
    if normal != raw:
        changed.append("control_chars")
    clean = normal
    if neutralise_poison:
        for label, pattern in POISON_PATTERNS:
            if pattern.search(clean):
                clean = pattern.sub("[instruction-like text removed]", clean)
                if label not in changed:
                    changed.append(label)
    clean = WHITESPACE_RE.sub(" ", clean).strip()
    if neutralise_poison:
        clean = _ROLE_TAG_ANY_RE.sub("[role tag removed]", clean)
        clean = _FAKE_HEADING_RE.sub("[heading removed]", clean)
        clean = WHITESPACE_RE.sub(" ", clean).strip()
    marker = " [... truncated]"
    max_chars = int(max_chars)
    if max_chars <= 0:
        clean = ""
    limit = max(0, max_chars - len(marker))
    if len(clean) > max_chars:
        clean = (clean[:limit].rstrip() + marker) if max_chars >= len(marker) else clean[:max_chars]
        changed.append("truncated")
    return clean, changed


def sanitize_for_prompt(text: str, max_chars: int = 600) -> str:
    """Defence in depth at render time: single-line, capped, instruction-like text neutralised."""
    clean, _ = sanitize_text(text, max_chars=max_chars, neutralise_poison=True)
    return clean


def _clean_field(value, field: str, max_chars: int = None) -> str:
    limit = max_chars if max_chars is not None else FIELD_MAX_CHARS.get(field, 300)
    return sanitize_for_prompt(value, max_chars=limit)


def _poison_flags(flags) -> bool:
    return any(f not in _IGNORE_FLAGS for f in flags)


# ----------------------------------------------------------------------------------------------- records ---

def _check_verified_rule(kind: str, source: str, verified: bool, source_fact_ids) -> None:
    if not verified:
        return
    if kind == "PREDICTION":
        raise MemoryProvenanceError("a PREDICTION cannot be marked verified; predictions are opinions")
    if source in EXTERNAL_SOURCES:
        raise MemoryProvenanceError(f"a {source} record cannot be marked verified without an in-system source")
    facts = _string_list(source_fact_ids)
    if not facts and source not in VERIFIED_SOURCES_WITHOUT_FACT_IDS:
        raise MemoryProvenanceError(
            "a verified record needs source_fact_ids or a transcript/facts source "
            f"({', '.join(VERIFIED_SOURCES_WITHOUT_FACT_IDS)})")


def make_record(kind: str, text: str, *, account_id: str, person_key: str, season: int, week: int, source: str,
                speaker: str = None, confidence: str = "medium", verified: bool = False, opinion: bool = None,
                subject_type: str = None, subject_id=None, lean: int = None, key: str = None, source_fact_ids=(),
                supersedes: str = None, version: int = None, depends_on=(), voiced_safe: bool = False,
                change_note: str = "", record_id: str = None, meta: dict = None) -> dict:
    """Validate and build one typed memory record. Caller strings are flattened/sanitised here; the vault screens
    for poisoning/quarantine on write and on load."""
    raw_strings = [text, speaker, subject_type, subject_id, key, change_note, record_id]
    raw_flags = set()
    for raw_value in raw_strings:
        if raw_value is not None:
            raw_flags.update(screen_text(raw_value))
    for tag in (meta or {}).get("tags") or [] if isinstance(meta, dict) else []:
        raw_flags.update(screen_text(tag))
    kind = _norm_upper(kind, KINDS, "kind")
    source = _norm_upper(source, SOURCES, "source")
    account_id = str(account_id or "").strip()
    person_key = str(person_key or "").strip()
    if not account_id or not person_key:
        raise MemoryProvenanceError("a memory record needs account_id and person_key")
    season = _as_int(season, "season", minimum=0)
    week = _as_int(week, "week", minimum=1)
    speaker = _clean_field(speaker if speaker is not None else account_id, "speaker")
    if not speaker:
        raise MemoryProvenanceError("speaker must not be empty")
    confidence = str(confidence or "medium").strip().lower()
    if confidence not in CONFIDENCE_LEVELS:
        raise MemoryProvenanceError(f"confidence must be one of {CONFIDENCE_LEVELS}, got {confidence!r}")
    verified = bool(verified)
    if opinion is None:
        opinion = not verified
    opinion = bool(opinion)
    if verified and opinion:
        raise MemoryProvenanceError("a record is either a verified fact or an opinion, not both")
    if not verified and not opinion:
        raise MemoryProvenanceError("unverified memories must be labelled opinion=True")
    facts = _string_list(source_fact_ids)
    _check_verified_rule(kind, source, verified, facts)
    body = str(text or "").strip()
    if not body:
        raise MemoryProvenanceError("memory text must not be empty")
    max_chars = KIND_MAX_CHARS[kind]
    body, body_changed = sanitize_text(body, max_chars=max_chars)
    truncated = "truncated" in body_changed
    if not body.strip():
        raise MemoryProvenanceError("memory text is empty after sanitization")
    if subject_id is not None:
        subject_id = _clean_field(subject_id, "subject_id")
    if subject_type is not None:
        subject_type = _clean_field(subject_type, "subject_type").strip().lower() or None
    if lean is not None:
        if isinstance(lean, bool):
            raise MemoryProvenanceError(f"lean must be an integer, got {lean!r}")
        try:
            lean = int(lean)
        except (TypeError, ValueError):
            raise MemoryProvenanceError(f"lean must be an integer, got {lean!r}")
        if lean not in (-1, 0, 1):
            raise MemoryProvenanceError("lean must be -1, 0 or 1")
    key = _clean_field(key, "key") if key else None
    logical_key = str(key).strip() if key else None
    if logical_key is None and kind in ("TAKE", "PREDICTION") and subject_type and subject_id is not None:
        logical_key = f"{kind}:{subject_type}:{subject_id}"
    if version is None:
        version = 1
    version = _as_int(version, "version", minimum=1)
    if supersedes is not None:
        supersedes = _clean_field(supersedes, "record_id").strip() or None
    change_note = _clean_field(change_note, "change_note")
    if supersedes and not change_note:
        raise MemoryProvenanceError("a superseding memory needs a non-empty change_note")
    deps = [_clean_field(d, "record_id") for d in _string_list(depends_on)]
    if supersedes and supersedes in deps:
        raise MemoryProvenanceError("a record cannot depend on the record it supersedes")
    clean_meta = copy.deepcopy(meta or {})
    if isinstance(clean_meta, dict) and isinstance(clean_meta.get("tags"), (list, tuple)):
        clean_meta["tags"] = [_clean_field(t, "tag") for t in clean_meta["tags"] if str(t or "").strip()]
    rec = {
        "schema_version": SCHEMA_VERSION,
        "record_id": _clean_field(record_id, "record_id").strip() if record_id else "",
        "kind": kind,
        "account_id": account_id,
        "person_key": person_key,
        "season": season,
        "week": week,
        "source": source,
        "speaker": speaker,
        "confidence": confidence,
        "verified": verified,
        "opinion": opinion,
        "epistemic": "verified_fact" if verified else "opinion",
        "text": body,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "lean": lean,
        "key": key,
        "logical_key": logical_key,
        "source_fact_ids": facts,
        "supersedes": supersedes,
        "version": version,
        "depends_on": deps,
        "voiced_safe": bool(voiced_safe),
        "change_note": change_note,
        "meta": clean_meta,
        "flags": sorted(raw_flags | set(body_changed) | ({"truncated"} if truncated else set())),
        "quarantined": _poison_flags(raw_flags),
        "sanitized": bool(truncated or raw_flags or body_changed),
    }
    if not rec["record_id"]:
        basis = {k: v for k, v in rec.items() if k not in ("record_id", "flags", "quarantined", "sanitized")}
        rec["record_id"] = f"{kind.lower()}-{hashlib.sha256(canonical_json(basis).encode('utf-8')).hexdigest()[:12]}"
    return rec


def as_of_visible(record: dict, season: int, week: int) -> bool:
    """Before-publication-week reads: same season and strictly earlier week (mirrors agent_memory.py)."""
    try:
        return int(record.get("season")) == int(season) and int(record.get("week")) < int(week)
    except (TypeError, ValueError):
        return False


def owner_matches(record: dict, account_id: str, person_key: str = None, allow_person_scope: bool = False) -> bool:
    """Per-account isolation predicate. Same-person reads are opt-in only (existing multi-account writers)."""
    if record.get("account_id") == account_id:
        return True
    if allow_person_scope and person_key and record.get("person_key") == person_key:
        return True
    return False


def _supersedes_key(record: dict, by_id: dict) -> str:
    """Group key: explicit logical key, else the root id of a supersedes chain, else this record alone."""
    if record.get("logical_key"):
        return record["logical_key"]
    seen, cur = set(), record
    while cur.get("supersedes") and cur["supersedes"] in by_id and cur["supersedes"] not in seen:
        seen.add(cur["record_id"])
        cur = by_id[cur["supersedes"]]
    if cur.get("logical_key"):
        return cur["logical_key"]
    return f"chain:{cur.get('record_id')}"


def _has_supersedes_cycle(r: dict, by_id: dict) -> bool:
    seen, cur = {r["record_id"]}, r
    while cur.get("supersedes") and cur["supersedes"] in by_id:
        nxt = cur["supersedes"]
        if nxt in seen:
            return True
        seen.add(nxt)
        cur = by_id[nxt]
    return False


def _apply_same_lean_history(active: list) -> tuple:
    """Return `(effective_active, extra_history, conflict)` for active group members.

    Multiple active TAKES on one subject agree when they have the same non-zero lean (or no opposing lean);
    only opposing non-zero leans conflict. In the agreeing case the newest take stands and older ones are
    kept as history instead of a false conflict.
    """
    if len(active) <= 1:
        return list(active), [], False
    if all(r.get("kind") == "TAKE" for r in active):
        plus = any(r.get("lean") == 1 for r in active)
        minus = any(r.get("lean") == -1 for r in active)
        if plus and minus:
            return list(active), [], True
        ordered = sorted(active, key=lambda r: (r["season"], r["week"], r["version"], r["record_id"]))
        return [ordered[-1]], ordered[:-1], False
    return list(active), [], True


def resolve_records(records: list, *, season: int, week: int) -> list:
    """Resolve visible records into version groups with CertMem-style certainty status. Pure, deterministic."""
    season, week = _validate_window(season, week)
    all_visible = [r for r in records if as_of_visible(r, season, week)]
    visible = [r for r in all_visible if not r.get("quarantined")]
    all_by_id = {r["record_id"]: r for r in all_visible}
    by_id = {r["record_id"]: r for r in visible}
    # Quarantined superseders still count as superseding their target: a withheld correction may not leave the
    # old fact labelled certain.
    superseded_by = {}
    for r in all_visible:
        if r.get("supersedes"):
            superseded_by.setdefault(r["supersedes"], []).append(r["record_id"])
    active_ids = {rid for rid in by_id if not superseded_by.get(rid)}
    groups = {}
    for r in visible:
        key = _supersedes_key(r, all_by_id)
        groups.setdefault(key, []).append(r)
    quarantined_by_key = {}
    for r in all_visible:
        if r.get("quarantined"):
            key = _supersedes_key(r, all_by_id)
            quarantined_by_key.setdefault(key, []).append(r["record_id"])

    # First pass: group membership, cycles and effective active entries (same-lean TAKES collapse to newest).
    group_state = {}
    for key in sorted(groups):
        members = sorted(groups[key], key=lambda r: (r["season"], r["week"], r["version"], r["record_id"]))
        raw_active = [r for r in members if r["record_id"] in active_ids]
        history = [r for r in members if r["record_id"] not in active_ids]
        has_cycle = any(_has_supersedes_cycle(r, all_by_id) for r in members)
        effective_active, implicit_old, lean_conflict = _apply_same_lean_history(raw_active)
        history = history + implicit_old
        group_state[key] = {
            "members": members, "active": effective_active, "history": history,
            "cycle": has_cycle, "lean_conflict": lean_conflict,
            "group_of": {r["record_id"]: key for r in members},
        }
    record_group = {}
    for key, st in group_state.items():
        for r in st["members"]:
            record_group[r["record_id"]] = key
    effective_active_ids = {r["record_id"] for st in group_state.values() for r in st["active"]}

    # Second pass: dependency status propagates through the dependency graph with a visited set.
    dep_cache = {}
    UNRESOLVED = ("conflicted", "stale_dependency", "unknown_dependency")

    def status_of(key: str, stack: frozenset) -> str:
        if key in dep_cache:
            return dep_cache[key]
        st = group_state[key]
        if st["cycle"] or st["lean_conflict"] or len(st["active"]) > 1:
            dep_cache[key] = "conflicted"
            return "conflicted"
        if not st["active"]:
            dep_cache[key] = "unknown"
            return "unknown"
        dep_result = "ok"
        for rec in st["active"]:
            for dep in rec.get("depends_on") or ():
                if dep not in all_by_id:
                    dep_result = _merge_dep(dep_result, "unknown_dependency")
                    continue
                if dep in by_id and dep not in active_ids:
                    dep_result = _merge_dep(dep_result, "stale_dependency")
                    continue
                if dep not in record_group:
                    # dependency is a quarantined record (withheld)
                    dep_result = _merge_dep(dep_result, "stale_dependency")
                    continue
                dkey = record_group[dep]
                if dep not in effective_active_ids:
                    dep_result = _merge_dep(dep_result, "stale_dependency")
                    continue
                if dkey == key or dkey in stack:
                    dep_result = _merge_dep(dep_result, "conflicted")
                    continue
                dstat = status_of(dkey, stack | {key})
                if dstat in UNRESOLVED:
                    # a conflicted dependency is treated as an unsettled dependency, not as certain
                    mapped = "unknown_dependency" if dstat == "unknown_dependency" else "stale_dependency"
                    dep_result = _merge_dep(dep_result, mapped)
        if dep_result != "ok":
            dep_cache[key] = dep_result
            return dep_result
        if all(r.get("verified") for r in st["active"]):
            dep_cache[key] = "certain"
        else:
            dep_cache[key] = "opinion"
        return dep_cache[key]

    out = []
    for key in sorted(groups):
        st = group_state[key]
        status = status_of(key, frozenset())
        certain = status == "certain"
        out.append({
            "key": key,
            "status": status,
            "certain": certain,
            "active": st["active"],
            "history": st["history"],
            "conflict": status == "conflicted",
            "dependency_changed": status in ("stale_dependency", "unknown_dependency"),
            "quarantined": sorted(quarantined_by_key.get(key, [])),
        })
    # A quarantine-only group (e.g. a withheld correction with no non-quarantined member) is reported too.
    for key in sorted(quarantined_by_key):
        if key in groups:
            continue
        out.append({
            "key": key, "status": "unknown", "certain": False, "active": [], "history": [],
            "conflict": False, "dependency_changed": False, "quarantined": sorted(quarantined_by_key[key]),
        })
    return out


def _merge_dep(current: str, new: str) -> str:
    if new == "unknown_dependency":
        return new if current in ("ok", "stale_dependency") else current
    if new == "stale_dependency":
        return new if current == "ok" else current
    if new == "conflicted":
        return "stale_dependency" if current == "ok" else current
    return current


# ----------------------------------------------------------------------------------------------- rendering ---

def _record_line(record: dict, *, forced_conflict: bool = False) -> str:
    kind = record.get("kind")
    epistemic = "VERIFIED FACT" if record.get("verified") else "OPINION"
    speaker = sanitize_for_prompt(record.get("speaker"), max_chars=FIELD_MAX_CHARS["speaker"])
    source = sanitize_for_prompt(record.get("source"), max_chars=40)
    note = sanitize_for_prompt(record.get("change_note"), max_chars=FIELD_MAX_CHARS["change_note"]) if record.get("change_note") else ""
    confidence = sanitize_for_prompt(record.get("confidence"), max_chars=20)
    prov = (f"W{record['week']} · {source} · speaker {speaker} · {epistemic} · "
            f"conf {confidence}")
    text = sanitize_for_prompt(record.get("text"), max_chars=KIND_MAX_CHARS.get(kind, 280) + 32)
    detail = ""
    if kind == "PREDICTION" and record.get("subject_type") and record.get("subject_id") is not None:
        subject_type = sanitize_for_prompt(record.get("subject_type"), max_chars=FIELD_MAX_CHARS["subject_type"])
        subject_id = sanitize_for_prompt(record.get("subject_id"), max_chars=FIELD_MAX_CHARS["subject_id"])
        detail = f" ({subject_type} {subject_id}"
        if record.get("lean") is not None:
            detail += f", lean {record['lean']:+d}"
        detail += ")"
    if note:
        detail += f" [changed: {note}]"
    line = f"- [{prov}] {text}{detail}"
    if forced_conflict:
        line = f"- CONFLICT (unresolved versions — do not treat as settled): {line[2:]}"
    return line


def _budget_split(max_chars: int) -> tuple:
    """Reserve room for the header plus an omission/truncation marker so a cap never slices a conflict group."""
    marker_reserve = 120 if max_chars >= 240 else min(max_chars, 90)
    return max(0, max_chars - marker_reserve)


def _tiny_truncate(out: str, max_chars: int, *, identity_dropped: bool = False) -> str:
    if len(out) <= max_chars:
        return out
    marker = "\n[... truncated to fit prompt budget]" if not identity_dropped else \
        "\n[... truncated to fit prompt budget; identity root omitted]"
    if max_chars <= len(marker):
        raw_marker = marker.lstrip("\n")
        return raw_marker[:max_chars]
    return out[:max_chars - len(marker)].rstrip() + marker


def render_memory_block(records: list, *, account_id: str, person_key: str = None, season: int, week: int,
                        max_chars: int = DEFAULT_MAX_CHARS, allow_person_scope: bool = False,
                        max_items_per_kind: int = DEFAULT_MAX_ITEMS_PER_KIND, tags=(), subjects=()) -> str:
    """Render a compact, isolated, as-of-week memory block for one account. Empty string when nothing is visible.

    Quarantined records, other accounts' records and records at/after the publication week never reach the block;
    withheld records are reported in an explicit marker. Conflict groups are kept or dropped as a unit, and every
    cut is named in an omission marker.
    """
    season, week = _validate_window(season, week)
    max_chars = int(max_chars)
    if max_chars <= 0:
        return ""
    owned = [r for r in records
             if as_of_visible(r, season, week)
             and owner_matches(r, account_id, person_key, allow_person_scope)]
    quarantined = [r for r in owned if r.get("quarantined")]
    visible = [r for r in owned if not r.get("quarantined")]
    withheld_note = f"[withheld {len(quarantined)} quarantined memor(y/ies) not rendered]" if quarantined else ""
    if not visible:
        return withheld_note[:max_chars] if withheld_note else ""
    tag_set = {str(t).strip().lower() for t in (tags or ()) if str(t).strip()}
    subject_set = {str(s).strip().lower() for s in (subjects or ()) if str(s).strip()}

    units = []
    for group in resolve_records(owned, season=season, week=week):
        active = group["active"]
        if not active:
            continue
        is_conflict = group["conflict"]
        group_lines = []
        best_score = None
        for rec in active:
            rec_subjects = {str(rec.get("subject_id") or "").lower(), str(rec.get("key") or "").lower(),
                            str(rec.get("logical_key") or "").lower()}
            rec_tags = {str(t).strip().lower() for t in (rec.get("meta") or {}).get("tags") or ()}
            score = 4 * len(rec_subjects & subject_set) + 2 * len(rec_tags & tag_set)
            score += max(0.0, 1.0 - max(0, week - int(rec["week"])) / 10.0) + (0.25 if rec.get("verified") else 0)
            prefix = ""
            if group["status"] in ("stale_dependency", "unknown_dependency"):
                prefix = f"[UNSETTLED: {group['status'].replace('_', ' ')}] "
            line = prefix + _record_line(rec, forced_conflict=is_conflict)
            group_lines.append({"kind": rec["kind"], "line": line, "record_id": rec["record_id"]})
            best_score = score if best_score is None else max(best_score, score)
        units.append({
            "kind": active[0]["kind"], "lines": group_lines, "score": best_score or 0.0,
            "week": max(int(r["week"]) for r in active), "record_id": active[0]["record_id"],
            "conflict": is_conflict, "status": group["status"],
        })
    if not units:
        return withheld_note[:max_chars] if withheld_note else ""
    units.sort(key=lambda u: (-u["score"], -u["week"], u["kind"], u["record_id"]))

    lines_by_kind = {k: [] for k in KINDS}
    counts = {k: 0 for k in KINDS}
    hard_limit = _budget_split(max_chars)
    budget_used = len(HEADER)
    omitted = 0
    conflict_omitted = 0

    def kind_counts_after(unit):
        prospective = dict(counts)
        for item in unit["lines"]:
            prospective[item["kind"]] = prospective.get(item["kind"], 0) + 1
        return prospective

    def unit_cost(unit):
        cost = 0
        existing = set()
        for item in unit["lines"]:
            kind = item["kind"]
            heading = len(KIND_HEADINGS[kind]) + 2 if (not lines_by_kind[kind] and kind not in existing) else 0
            existing.add(kind)
            cost += len(item["line"]) + 1 + heading
        return cost

    for unit in units:
        prospective = kind_counts_after(unit)
        over_cap = any(prospective.get(k, 0) > max_items_per_kind for k in counts)
        cost = unit_cost(unit)
        if over_cap or budget_used + cost > hard_limit:
            omitted += len(unit["lines"])
            if unit["conflict"]:
                conflict_omitted += 1
            continue
        for item in unit["lines"]:
            kind = item["kind"]
            lines_by_kind[kind].append(item["line"])
            counts[kind] += 1
        budget_used += cost

    parts = [HEADER]
    for kind in KINDS:
        if lines_by_kind[kind]:
            parts.append(KIND_HEADINGS[kind] + "\n" + "\n".join(lines_by_kind[kind]))
    total_omitted = omitted + (1 if withheld_note and not any(lines_by_kind.values()) else 0)
    if omitted:
        extra = f" ({conflict_omitted} unresolved conflict group(s))" if conflict_omitted else ""
        parts.append(f"[omitted {omitted} lower-relevance memor(y/ies){extra} to stay within the prompt budget]")
    if withheld_note:
        parts.append(withheld_note)
    out = "\n\n".join(p for p in parts if p)
    if len(out) > max_chars:
        marker = "\n[... truncated to fit prompt budget]"
        if max_chars <= len(marker):
            out = marker.lstrip("\n")[:max_chars]
        else:
            out = out[:max_chars - len(marker)].rstrip() + marker
    return out


# ------------------------------------------------------------------------------------------------ vault ---

def _same_content(a: dict, b: dict) -> bool:
    ignore = {"flags", "quarantined", "sanitized"}
    return canonical_json({k: v for k, v in a.items() if k not in ignore}) == canonical_json(
        {k: v for k, v in b.items() if k not in ignore})


class MemoryVault:
    """Per-account memory store with provenance, conflict resolution and poisoning guards.

    accounts is a mapping ``account_id -> person_key`` (or ``{"person_key": ...}``). Writes are only accepted for
    registered accounts and always take the registered owner; reads default to strict per-account isolation.
    """

    def __init__(self, accounts: dict = None, records: list = None):
        self.accounts = {}
        for aid, pk in (accounts or {}).items():
            if isinstance(pk, dict):
                pk = pk.get("person_key") or aid
            self.register(aid, pk)
        self.records = []
        self.refused = []
        if records:
            self._load_existing(records)

    def register(self, account_id: str, person_key: str = None) -> None:
        aid = str(account_id or "").strip()
        if not aid:
            raise MemoryProvenanceError("account_id must not be empty")
        self.accounts[aid] = str(person_key or aid).strip()

    def _load_existing(self, records: list) -> None:
        staged = []
        seen = set()
        for raw in records:
            if not isinstance(raw, dict) or not raw.get("record_id"):
                raise MemoryProvenanceError("an existing record needs a record_id")
            rid = str(raw["record_id"])
            if rid in seen:
                raise MemoryProvenanceError(f"duplicate record_id {rid!r}")
            seen.add(rid)
            aid = str(raw.get("account_id") or "").strip()
            if aid not in self.accounts:
                raise IsolationError("an existing record belongs to an unregistered account")
            person = self.accounts[aid]
            if str(raw.get("person_key") or "").strip() != person:
                raise IsolationError("an existing record does not belong to its account's registered person")
            rec = self._prepare_loaded(raw)
            staged.append(rec)
        by_id = {r["record_id"]: r for r in staged}
        for rec in staged:
            for field in ("supersedes", "depends_on"):
                values = [rec[field]] if field == "supersedes" and rec[field] else (rec["depends_on"] if field == "depends_on" else [])
                for target_id in values or ():
                    target = by_id.get(target_id)
                    if target is None:
                        raise IsolationError("a link target is not available for this account")
                    if target["account_id"] != rec["account_id"] or target["person_key"] != rec["person_key"]:
                        raise IsolationError("a link target is not available for this account")
            if rec["supersedes"]:
                target = by_id[rec["supersedes"]]
                if (rec["season"], rec["week"]) < (target["season"], target["week"]):
                    raise MemoryProvenanceError("a record cannot supersede a later record")
                if not rec.get("change_note"):
                    raise MemoryProvenanceError("a superseding memory needs a non-empty change_note")
        self.records.extend(staged)

    def _prepare_loaded(self, raw: dict) -> dict:
        """Validate, screen and sanitise a loaded record just like a write."""
        rec = copy.deepcopy(raw)
        kind = _norm_upper(rec.get("kind"), KINDS, "kind")
        source = _norm_upper(rec.get("source"), SOURCES, "source")
        aid = str(rec.get("account_id") or "").strip()
        person = self.accounts.get(aid)
        season = _as_int(rec.get("season"), "season", minimum=0)
        week = _as_int(rec.get("week"), "week", minimum=1)
        verified = bool(rec.get("verified"))
        opinion = rec.get("opinion")
        if opinion is None:
            opinion = not verified
        opinion = bool(opinion)
        if verified and opinion:
            raise MemoryProvenanceError("a record is either a verified fact or an opinion, not both")
        if not verified and not opinion:
            raise MemoryProvenanceError("unverified memories must be labelled opinion=True")
        facts = _string_list(rec.get("source_fact_ids"))
        _check_verified_rule(kind, source, verified, facts)
        raw_fields = {
            "text": rec.get("text"), "speaker": rec.get("speaker"), "subject_type": rec.get("subject_type"),
            "subject_id": rec.get("subject_id"), "change_note": rec.get("change_note"), "key": rec.get("key"),
        }
        flags = set()
        for value in raw_fields.values():
            if value is not None:
                flags.update(screen_text(value))
        for tag in (rec.get("meta") or {}).get("tags") or [] if isinstance(rec.get("meta"), dict) else []:
            flags.update(screen_text(tag))
        body = str(rec.get("text") or "").strip()
        if not body:
            raise MemoryProvenanceError("memory text must not be empty")
        body, changed = sanitize_text(body, max_chars=KIND_MAX_CHARS[kind])
        if not body.strip():
            raise MemoryProvenanceError("memory text is empty after sanitization")
        rec["schema_version"] = SCHEMA_VERSION
        rec["record_id"] = _clean_field(rec["record_id"], "record_id")
        rec["kind"] = kind
        rec["source"] = source
        rec["account_id"] = aid
        rec["person_key"] = person
        rec["season"] = season
        rec["week"] = week
        rec["speaker"] = _clean_field(rec.get("speaker") if rec.get("speaker") is not None else aid, "speaker")
        if not rec["speaker"]:
            raise MemoryProvenanceError("speaker must not be empty")
        confidence = str(rec.get("confidence") or "medium").strip().lower()
        if confidence not in CONFIDENCE_LEVELS:
            raise MemoryProvenanceError(f"confidence must be one of {CONFIDENCE_LEVELS}, got {confidence!r}")
        rec["confidence"] = confidence
        rec["verified"] = verified
        rec["opinion"] = opinion
        rec["epistemic"] = "verified_fact" if verified else "opinion"
        rec["text"] = body
        rec["subject_type"] = (_clean_field(rec.get("subject_type"), "subject_type").strip().lower()
                               if rec.get("subject_type") is not None else None) or None
        rec["subject_id"] = (_clean_field(rec.get("subject_id"), "subject_id")
                             if rec.get("subject_id") is not None else None)
        lean = rec.get("lean")
        if lean is not None:
            if isinstance(lean, bool):
                raise MemoryProvenanceError(f"lean must be an integer, got {lean!r}")
            try:
                lean = int(lean)
            except (TypeError, ValueError):
                raise MemoryProvenanceError(f"lean must be an integer, got {lean!r}")
            if lean not in (-1, 0, 1):
                raise MemoryProvenanceError("lean must be -1, 0 or 1")
        rec["lean"] = lean
        rec["key"] = _clean_field(rec.get("key"), "key") if rec.get("key") else None
        logical_key = rec.get("logical_key")
        if logical_key:
            logical_key = _clean_field(logical_key, "key")
        elif rec["key"]:
            logical_key = rec["key"]
        elif kind in ("TAKE", "PREDICTION") and rec["subject_type"] and rec["subject_id"] is not None:
            logical_key = f"{kind}:{rec['subject_type']}:{rec['subject_id']}"
        rec["logical_key"] = logical_key
        rec["source_fact_ids"] = [_clean_field(f, "record_id") for f in facts]
        rec["supersedes"] = _clean_field(rec.get("supersedes"), "record_id").strip() if rec.get("supersedes") else None
        rec["version"] = _as_int(rec.get("version", 1), "version", minimum=1)
        if rec["supersedes"] and not _clean_field(rec.get("change_note"), "change_note"):
            raise MemoryProvenanceError("a superseding memory needs a non-empty change_note")
        rec["depends_on"] = [_clean_field(d, "record_id") for d in _string_list(rec.get("depends_on"))]
        rec["voiced_safe"] = bool(rec.get("voiced_safe"))
        rec["change_note"] = _clean_field(rec.get("change_note"), "change_note")
        meta = copy.deepcopy(rec.get("meta") or {})
        if isinstance(meta, dict) and isinstance(meta.get("tags"), (list, tuple)):
            meta["tags"] = [_clean_field(t, "tag") for t in meta["tags"] if str(t or "").strip()]
        rec["meta"] = meta
        rec["flags"] = sorted(set(rec.get("flags") or []) | flags | set(changed))
        rec["sanitized"] = bool(rec.get("sanitized") or changed or flags)
        rec["quarantined"] = bool(rec.get("quarantined") or _poison_flags(flags))
        return rec

    def _append_existing(self, record: dict) -> dict:
        self._load_existing([record])
        return copy.deepcopy(self.records[-1])

    def _get(self, record_id: str):
        return next((r for r in self.records if r["record_id"] == record_id), None)

    def write(self, account_id: str, kind: str, text: str, *, season: int, week: int, source: str,
              speaker: str = None, confidence: str = "medium", verified: bool = False, opinion: bool = None,
              subject_type: str = None, subject_id=None, lean: int = None, key: str = None, source_fact_ids=(),
              supersedes: str = None, version: int = None, depends_on=(), voiced_safe: bool = False,
              change_note: str = "", record_id: str = None, meta: dict = None) -> dict:
        """Validate, screen and append one record for a registered account; returns a copy of the stored record."""
        aid = str(account_id or "").strip()
        if aid not in self.accounts:
            self.refused.append({"account_id": aid, "reason": "unregistered_account"})
            raise IsolationError(f"account {aid!r} is not registered in this vault")
        person = self.accounts[aid]
        # Screen every caller-supplied string before make_record neutralises it.
        raw_flags = set()
        raw_strings = [text, speaker, subject_type, subject_id, key, change_note, record_id]
        for value in raw_strings:
            if value is not None:
                raw_flags.update(screen_text(value))
        if isinstance(meta, dict) and isinstance(meta.get("tags"), (list, tuple)):
            for tag in meta.get("tags") or []:
                raw_flags.update(screen_text(tag))
        rec = make_record(
            kind, text, account_id=aid, person_key=person, season=season, week=week, source=source,
            speaker=speaker, confidence=confidence, verified=verified, opinion=opinion,
            subject_type=subject_type, subject_id=subject_id, lean=lean, key=key,
            source_fact_ids=source_fact_ids, supersedes=supersedes, version=version, depends_on=depends_on,
            voiced_safe=voiced_safe, change_note=change_note, record_id=record_id, meta=meta,
        )
        # Version / provenance links must stay inside the same account and person. Unknown and foreign ids give
        # the same error so the API cannot be used as an id oracle.
        if supersedes:
            target = self._get(rec["supersedes"])
            if target is None or target["account_id"] != aid or target["person_key"] != person:
                raise IsolationError("a link target is not available for this account")
            if (rec["season"], rec["week"]) < (target["season"], target["week"]):
                raise MemoryProvenanceError("a record cannot supersede a later record")
            if target.get("logical_key") and rec.get("logical_key") and target["logical_key"] != rec["logical_key"]:
                raise MemoryProvenanceError("a superseding record must keep the same logical key")
            if not rec.get("logical_key") and target.get("logical_key"):
                rec["logical_key"] = target["logical_key"]
            if rec.get("subject_type") is None and target.get("subject_type") is not None:
                rec["subject_type"] = target.get("subject_type")
                rec["subject_id"] = target.get("subject_id")
            elif rec.get("subject_id") is None and target.get("subject_id") is not None:
                rec["subject_id"] = target.get("subject_id")
            if version is None:
                rec["version"] = int(target.get("version") or 1) + 1
        for dep in rec["depends_on"]:
            target = self._get(dep)
            if target is None or target["account_id"] != aid or target["person_key"] != person:
                raise IsolationError("a link target is not available for this account")
        existing = self._get(rec["record_id"])
        if existing is not None:
            if existing["account_id"] == aid and existing["person_key"] == person and _same_content(existing, rec):
                return copy.deepcopy(existing)
            if existing["account_id"] != aid or existing["person_key"] != person:
                raise IsolationError("a record id is not available for this account")
            raise MemoryProvenanceError(f"duplicate record_id {rec['record_id']!r}")
        flags = set(rec.get("flags") or []) | raw_flags
        clean, changed = sanitize_text(rec["text"], max_chars=KIND_MAX_CHARS[rec["kind"]])
        rec["text"] = clean
        if changed:
            flags.update(changed)
            rec["sanitized"] = True
        rec["flags"] = sorted(flags)
        if flags:
            rec["sanitized"] = True
        if _poison_flags(flags):
            rec["quarantined"] = True
        if not rec["text"].strip():
            self.refused.append({"account_id": aid, "reason": "empty_after_sanitize"})
            raise MemoryProvenanceError("memory text is empty after sanitization")
        self.records.append(rec)
        return copy.deepcopy(rec)

    def read(self, account_id: str, *, season: int, week: int, kind: str = None, subject_type: str = None,
             subject_id=None, include_quarantined: bool = False, allow_person_scope: bool = False) -> list:
        """As-of-week records visible to `account_id` only (or the same person's accounts when opted in)."""
        season, week = _validate_window(season, week)
        aid = str(account_id or "").strip()
        if aid not in self.accounts:
            return []
        person = self.accounts[aid]
        out = []
        for rec in self.records:
            if not include_quarantined and rec.get("quarantined"):
                continue
            if not as_of_visible(rec, season, week):
                continue
            if not owner_matches(rec, aid, person, allow_person_scope):
                continue
            if kind is not None and rec.get("kind") != str(kind).upper():
                continue
            if subject_type is not None and rec.get("subject_type") != str(subject_type).lower():
                continue
            if subject_id is not None and str(rec.get("subject_id")) != str(subject_id):
                continue
            out.append(copy.deepcopy(rec))
        return sorted(out, key=lambda r: (r["season"], r["week"], r["version"], r["record_id"]))

    def resolve(self, account_id: str, *, season: int, week: int, allow_person_scope: bool = False) -> list:
        season, week = _validate_window(season, week)
        groups = resolve_records(self.read(account_id, season=season, week=week,
                                           include_quarantined=True,
                                           allow_person_scope=allow_person_scope), season=season, week=week)
        return copy.deepcopy(groups)

    def query(self, account_id: str, *, season: int, week: int, key: str = None, subject_type: str = None,
              subject_id=None, kind: str = None, allow_person_scope: bool = False) -> dict:
        """Resolve all visible records first, then select a group, so a superseder/dependency filter cannot hide
        a conflict or make a take look like an unknown dependency. Multiple matches are flagged, never silently
        reduced to one."""
        season, week = _validate_window(season, week)
        records = self.read(account_id, season=season, week=week, include_quarantined=True,
                            allow_person_scope=allow_person_scope)
        groups = resolve_records(records, season=season, week=week)
        kind_u = str(kind).upper() if kind is not None else None
        subject_u = str(subject_type).lower() if subject_type is not None else None

        def group_has_subject(g) -> bool:
            if subject_u is None or subject_id is None:
                return True
            for r in list(g["active"]) + list(g["history"]):
                if r.get("subject_type") == subject_u and str(r.get("subject_id")) == str(subject_id):
                    return True
            return False

        def group_has_kind(g) -> bool:
            if kind_u is None:
                return True
            return any(r.get("kind") == kind_u for r in list(g["active"]) + list(g["history"]))

        if key is not None:
            matches = [g for g in groups if g["key"] == key]
        elif subject_u is not None and subject_id is not None:
            matches = [g for g in groups if group_has_subject(g)]
        elif kind_u is not None:
            matches = [g for g in groups if group_has_kind(g)]
        else:
            matches = list(groups)
        if subject_u is not None and subject_id is not None and key is not None:
            matches = [g for g in matches if group_has_subject(g)]
        if kind_u is not None:
            matches = [g for g in matches if group_has_kind(g)]
        if not matches:
            return {"key": key, "status": "unknown", "certain": False, "active": [], "history": [],
                    "conflict": False, "dependency_changed": False, "found": False}
        if len(matches) > 1:
            return {
                "key": key, "status": "multiple", "certain": False, "found": True, "multiple": True,
                "matches": copy.deepcopy(matches), "keys": [g["key"] for g in matches],
                "active": copy.deepcopy([r for g in matches for r in g["active"]]),
                "history": copy.deepcopy([r for g in matches for r in g["history"]]),
                "conflict": any(g["conflict"] for g in matches),
                "dependency_changed": any(g["dependency_changed"] for g in matches),
            }
        return {**copy.deepcopy(matches[0]), "found": True, "multiple": False}

    def render(self, account_id: str, *, season: int, week: int, max_chars: int = DEFAULT_MAX_CHARS,
               allow_person_scope: bool = False, max_items_per_kind: int = DEFAULT_MAX_ITEMS_PER_KIND,
               tags=(), subjects=()) -> str:
        season, week = _validate_window(season, week)
        return render_memory_block(self.records, account_id=account_id, person_key=self.accounts.get(account_id),
                                   season=season, week=week, max_chars=max_chars,
                                   allow_person_scope=allow_person_scope,
                                   max_items_per_kind=max_items_per_kind, tags=tags, subjects=subjects)
