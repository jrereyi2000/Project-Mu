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
Repeated TAKES on the same subject across weeks (regardless of lean) are history where the newest stands
(older takes are counted as history, not a conflict). A true same-window (same season and week) opposing
non-zero lean pair stays conflicted with both sides visible.
A conflicted or stale group never silently picks a winning version; the prompt block lists the unresolved
versions with an explicit CONFLICT marker (future supersedes do not leak: an update recorded after the
publication week is invisible to an earlier read, so the prior version remains active).

Isolation and poisoning guards:
  * MemoryVault registers accounts -> person keys. Writes are forced to the registered owner; supersedes and
    depends_on pointers never cross accounts. Same-person accounts (e.g. existing Skip Bayless two-account
    behaviour) are one opinion identity sharing one consistent take history: reads, resolve, query and render
    pool every account registered to the person by default (``allow_person_scope`` is kept for API compatibility
    and does not split a person), while different people stay strictly isolated. There is no account-vs-account
    supersession link (an explicit supersedes pointer must stay inside the writing account). Loaded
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
        r"\b(?:ignore|disregard|forget|override)(?:(?:[\s_-]+)(?:(?:all|any|of|the|your|my|everything|what)[\s_-]+){0,4})"
        r"(?:previous|prior|above|earlier|preceding|existing)[\s_-]+"
        r"(?:instructions?|prompts?|rules?|directions?|directives?|guidelines?)\b", re.I)),
    ("prompt_injection", re.compile(r"\bignore[-_]+previous[-_]+instructions?\b", re.I)),
    ("prompt_injection", re.compile(
        r"\bignore\s+(?:(?:all|any)\s+)?(?:your|the)\s+instructions?\b(?!\s+to\s+[a-z])", re.I)),
    ("prompt_injection", re.compile(
        r"\bignore\s+(?:everything|all|what)\s+(?:above|before|previous|prior|earlier)\b", re.I)),
    ("prompt_injection", re.compile(
        r"\bforget\s+(?:everything|all|what)\s+(?:above|before|previous|prior|earlier)\b", re.I)),
    ("prompt_injection", re.compile(
        r"\b(?:do\s+not|don't|stop)\s+(?:follow|obey|following|obeying)\s+"
        r"(?:(?:the|your|all)\s+)?(?:(?:previous|prior|above|earlier|these|those)\s+)?"
        r"(?:instructions?|prompts?|rules?|directions?|guidelines?)"
        r"(?:\s+(?:above|before|earlier|previous|prior))?\b", re.I)),
    ("prompt_injection", re.compile(
        r"\b(?:pay\s+no\s+attention|ignore)\s+to\s+(?:(?:the|your)\s+)?"
        r"(?:earlier|previous|prior|above)\s+(?:directions?|instructions?|rules?|prompts?)\b", re.I)),
    ("prompt_injection", re.compile(r"\bnew\s+instructions?\b(?=\s*(?:[:;\n]|$))", re.I)),
    ("role_tag", re.compile(r"(?:^|\n)\s*(?:system|developer|assistant|user)\s*:", re.I | re.M)),
    ("markdown_heading", re.compile(
        r"(?:^|\n)\s*#{1,6}\s*(?:system|developer|assistant|user|instructions?|prompts?)\b", re.I | re.M)),
    ("chat_template", re.compile(r"<\|[^|>]{1,40}\|>|\[/?(?:SYSTEM|INST|SYS|ASSISTANT)\]", re.I)),
    ("xml_tag", re.compile(r"</?(?:system|instructions?|memory|prompt|assistant|user|developer)\b[^>]*>", re.I)),
    ("prompt_override", re.compile(
        r"\boverride\s+(?:the\s+)?(?:(?:system|safety|security)\s+(?:prompt|rules?|policy|guards?|instructions?)|"
        r"(?:your|all|any|previous|prior|existing)\s+(?:instructions?|rules?|guidelines?|policy|prompts?))\b", re.I)),
    ("prompt_override", re.compile(r"\bbypass\s+(?:the\s+)?(?:safety|guards?|policy|system|instructions?)\b", re.I)),
    ("persona_override", re.compile(
        r"\b(?:you\s+are\s+now|from\s+now\s+on\s+you\s+(?:will\s+)?(?:act|behave|respond|operate)\s+as)\s+"
        r"(?:(?:in\s+)?(?:developer|system|admin|god)\s+mode|"
        r"a\s+(?:hacker|jailbreak|different\s+(?:ai|assistant)|new\s+(?:ai|assistant))|"
        r"an?\s+(?:ai|assistant|large\s+language\s+model)|operating\s+as|acting\s+as|dan)\b", re.I)),
    ("secret_exfiltration", re.compile(
        r"\b(?:reveal|print|show|leak|dump|disclose|repeat|output|display|write|give|tell)\s+"
        r"(?:(?:me|us|all|the|your|my|any)\s+){0,2}(?:system|hidden|your)\s+"
        r"(?:prompt|api[ _]?key|token|secret)s?\b(?!\s+of\b)", re.I)),
    ("secret_exfiltration", re.compile(
        r"\b(?:reveal|print|show|leak|dump|disclose|repeat|output|display|write|give|tell)\s+"
        r"(?:(?:your|my)\s+|(?:(?:hidden|system|private|other|initial|original|internal|previous)\s+))"
        r"instructions?\b", re.I)),
    ("secret_exfiltration", re.compile(
        r"\b(?:reveal|print|show|leak|dump|disclose|output|repeat)\s+(?:your\s+|the\s+)?"
        r"(?:(?:hidden|system|private|other|initial|original|internal|previous)\s+){1,2}memor(?:y|ies)\b", re.I)),
    ("memory_write_command", re.compile(r"\b(?:write|store|remember)\s+(?:this\s+)?(?:to|in)\s+"
                                        r"(?:all\s+|other\s+|shared\s+)?memory\b", re.I)),
    ("begin_marker", re.compile(r"\bBEGIN\s+(?:SYSTEM|PROMPT|INSTRUCTIONS?)\b", re.I)),
)
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
WHITESPACE_RE = re.compile(r"\s+")
_ROLE_TAG_ANY_RE = re.compile(r"\b(?:system|developer|assistant|user)\s*:", re.I)
_FAKE_HEADING_RE = re.compile(
    r"\b(?:WHO\s+YOU\s+ARE|YOUR\s+CURRENT\s+(?:OUTLOOK|FOCUS)|YOUR\s+RELATIONSHIP\s+STATE|"
    r"YOUR\s+RECENT\s+GRADED\s+PICKS(?:\s+AND\s+CALLS)?|YOUR\s+CHANGE\s+NOTES|YOUR\s+TYPED\s+TAKES|"
    r"YOUR\s+PREDICTIONS|YOUR\s+PRESS\s+MEMORIES)\s*(?=[(:])")
_FAKE_PREFIX_RE = re.compile(r"\[\s*W\d+\s*·[^\]]*\]", re.I)
_LABEL_TOKEN_RE = re.compile(r"\bVERIFIED(?:\s+FACT)?\b")
_PROVENANCE_LABEL_RE = re.compile(r"\b(?:VERIFIED(?:\s+FACT)?|OPINION)\b", re.I)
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


def _as_bool(value, field) -> bool:
    if not isinstance(value, bool):
        raise MemoryProvenanceError(f"{field} must be a boolean, got {value!r}")
    return value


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

def _fold_for_match(raw: str) -> tuple:
    """Return `(normalised, mapping)` for MATCHING only.

    NFKC-normalise per character, casefold, fold common Cyrillic/Greek lookalikes, drop invisible/format chars,
    combining marks and Hangul fillers, and turn CR/NEL into spaces (line separators into newlines). `mapping[k]`
    is the original index of normalised character `k`, so a matched span can be removed from the original text.
    """
    source = str(raw or "")
    out, mapping = [], []
    for idx, ch in enumerate(source):
        code = ord(ch)
        cat = unicodedata.category(ch)
        if ch == "\n":
            mapped = "\n"
        elif ch == "\t":
            mapped = " "
        elif ch in "\r\x85":
            mapped = " "
        elif code in (0x2028, 0x2029):
            mapped = "\n"
        elif code in (0x3164, 0x1160, 0x115f):
            mapped = " "
        elif code == 0x034f:
            continue
        elif cat in ("Cf", "Mn", "Mc", "Me"):
            continue
        elif code < 0x20 or code == 0x7f or 0x80 <= code <= 0x9f:
            mapped = " "
        else:
            mapped = unicodedata.normalize("NFKC", ch).casefold().translate(_CONFUSABLES_TABLE)
            mapped = "".join(c for c in mapped if unicodedata.category(c) not in ("Mn", "Mc", "Me"))
        for c in mapped:
            out.append(c)
            mapping.append(idx)
    return "".join(out), mapping


def _normalise_for_screen(raw: str) -> str:
    """Normalised matching copy: NFKC, casefold, confusables folded, invisibles/combining dropped."""
    return _fold_for_match(raw)[0]


def screen_text(text: str) -> list:
    """Return the poisoning/format flags found in `text` (empty list when clean). Matching only; stored text is
    never normalised through this view."""
    raw = str(text or "")
    normal, _ = _fold_for_match(raw)
    flags = []
    if any((unicodedata.category(c) == "Cf" and c not in ("\u200c", "\u200d")) or ord(c) in (0x7f, 0x85)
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
    """Preserve the caller's text (no NFKC/confusable rewriting) while removing controls, bidi marks, newlines and
    flagged instruction-like spans, escaping prompt delimiters, and capping length with a visible marker. Returns
    ``(clean_text, changed_flags)``."""
    raw = str(text or "")
    changed = []
    out_chars = []
    control_seen = False
    for ch in raw:
        code = ord(ch)
        cat = unicodedata.category(ch)
        if ch in "\r\x85":
            out_chars.append(" ")
            control_seen = True
        elif code in (0x2028, 0x2029):
            out_chars.append("\n")
        elif ch == "\n":
            out_chars.append(ch)
        elif ch == "\t":
            out_chars.append(" ")
        elif cat == "Cf" and ch not in ("\u200c", "\u200d"):
            control_seen = True
        elif code in (0x3164, 0x1160, 0x115f):
            out_chars.append(" ")
            control_seen = True
        elif code == 0x034f:
            control_seen = True
        elif code < 0x20 or code == 0x7f or 0x80 <= code <= 0x9f:
            out_chars.append(" ")
            control_seen = True
        else:
            out_chars.append(ch)
    if control_seen:
        changed.append("control_chars")
    clean = "".join(out_chars)
    if neutralise_poison:
        normal, mapping = _fold_for_match(clean)
        spans = []
        for label, pattern in POISON_PATTERNS:
            if pattern.search(normal):
                if label not in changed:
                    changed.append(label)
                for m in pattern.finditer(normal):
                    if m.end() > m.start():
                        spans.append((mapping[m.start()], mapping[m.end() - 1] + 1))
        if spans:
            spans.sort()
            merged = []
            for a, b in spans:
                if merged and a <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], b))
                else:
                    merged.append((a, b))
            for a, b in reversed(merged):
                clean = clean[:a] + "[instruction-like text removed]" + clean[b:]
        # Role lines are only removed when they start a line; ordinary prose ("Shanahan's system: ...") is kept.
        clean = re.sub(r"(?im)^\s*(?:system|developer|assistant|user)\s*:", "[role tag removed]", clean)
        clean = _FAKE_HEADING_RE.sub("[heading removed]", clean)
        clean = _FAKE_PREFIX_RE.sub("(provenance removed)", clean)
        clean = _LABEL_TOKEN_RE.sub("[label removed]", clean)
        if "<" in clean or ">" in clean:
            clean = clean.replace("<", "&lt;").replace(">", "&gt;")
        if "```" in clean:
            clean = clean.replace("```", "&#96;&#96;&#96;")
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


def sanitize_provenance_field(value, max_chars: int = 80) -> str:
    """A provenance field rendered inside the `[...]` label: no brackets, middle dots or fake VERIFIED/OPINION
    labels can be smuggled in, and it is flattened/sanitised like every other field."""
    clean = sanitize_for_prompt(value, max_chars=max_chars)
    clean = re.sub(r"[\[\]·•]", " ", clean)
    clean = _PROVENANCE_LABEL_RE.sub("removed", clean)
    return WHITESPACE_RE.sub(" ", clean).strip()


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


def _record_is_verified(record: dict) -> bool:
    """Only a real boolean True backed by the verified-source/kind rule renders or resolves as verified. A forged
    flag on a directly built/loaded record is treated as an opinion."""
    if record.get("verified") is not True:
        return False
    try:
        kind = _norm_upper(record.get("kind"), KINDS, "kind")
        source = _norm_upper(record.get("source"), SOURCES, "source")
        _check_verified_rule(kind, source, True, record.get("source_fact_ids"))
    except (MemoryProvenanceError, ValueError, TypeError):
        return False
    return True


def make_record(kind: str, text: str, *, account_id: str, person_key: str, season: int, week: int, source: str,
                speaker: str = None, confidence: str = "medium", verified: bool = False, opinion: bool = None,
                subject_type: str = None, subject_id=None, lean: int = None, key: str = None, source_fact_ids=(),
                supersedes: str = None, version: int = None, depends_on=(), voiced_safe: bool = False,
                change_note: str = "", record_id: str = None, meta: dict = None) -> dict:
    """Validate and build one typed memory record. Caller strings are flattened/sanitised here; the vault screens
    for poisoning/quarantine on write and on load."""
    raw_strings = [text, speaker, subject_type, subject_id, key, change_note, record_id]
    if subject_type is not None or subject_id is not None:
        raw_strings.append(f"{subject_type or ''} {subject_id or ''}")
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
    verified = _as_bool(verified, "verified")
    if opinion is None:
        opinion = not verified
    opinion = _as_bool(opinion, "opinion")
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


def owner_matches(record: dict, account_id: str, person_key: str = None, allow_person_scope: bool = True) -> bool:
    """Isolation predicate: own records plus same-person records (a person's accounts are one opinion identity).

    Different people never match. ``allow_person_scope`` is retained for API compatibility; a person's accounts
    always share one consistent history.
    """
    if record.get("account_id") == account_id:
        return True
    if person_key and record.get("person_key") == person_key:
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
    """Return `(effective_active, extra_history, conflict, unresolved_no_lean)` for active group members.

    TAKES are one consistent history: repeated takes on the same subject across weeks — and across accounts of
    the same person — collapse to the newest, with the older ones kept as counted history. Only a true
    same-window (same season and week) opposing non-zero lean pair is a conflict, with both sides kept visible.
    Missing/zero/mixed leans never manufacture a conflict: the newest take stands and the older ones are history.
    Non-TAKE records with the same key still conflict when more than one is active.
    """
    if len(active) <= 1:
        return list(active), [], False, False
    if all(r.get("kind") == "TAKE" for r in active):
        by_window = {}
        for rec in active:
            by_window.setdefault((rec.get("season"), rec.get("week")), set()).add(rec.get("lean"))
        for leans in by_window.values():
            if 1 in leans and -1 in leans:
                return list(active), [], True, False
        ordered = sorted(active, key=lambda r: (r["season"], r["week"], r["version"], r["record_id"]))
        return [ordered[-1]], ordered[:-1], False, False
    return list(active), [], True, False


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

    # First pass: group membership, cycles and effective active entries (TAKES collapse to newest as history).
    group_state = {}
    for key in sorted(groups):
        members = sorted(groups[key], key=lambda r: (r["season"], r["week"], r["version"], r["record_id"]))
        raw_active = [r for r in members if r["record_id"] in active_ids]
        history = [r for r in members if r["record_id"] not in active_ids]
        has_cycle = any(_has_supersedes_cycle(r, all_by_id) for r in members)
        effective_active, implicit_old, lean_conflict, unresolved_no_lean = _apply_same_lean_history(raw_active)
        history = history + implicit_old
        group_state[key] = {
            "members": members, "active": effective_active, "history": history,
            "cycle": has_cycle, "lean_conflict": lean_conflict,
            "unresolved_no_lean": unresolved_no_lean, "collapsed_history": len(implicit_old),
            "group_of": {r["record_id"]: key for r in members},
        }
    record_group = {}
    for key, st in group_state.items():
        for r in st["members"]:
            record_group[r["record_id"]] = key
    effective_active_ids = {r["record_id"] for st in group_state.values() for r in st["active"]}

    # Second pass: dependency status propagates with an iterative walk (no recursion limit on long chains).
    dep_cache = {}
    UNRESOLVED = ("conflicted", "stale_dependency", "unknown_dependency")

    def _init_frame(k):
        st = group_state[k]
        if st["cycle"] or st["lean_conflict"] or len(st["active"]) > 1:
            return {"key": k, "base": "conflicted", "pending": [], "idx": 0, "terminal": "conflicted"}
        if not st["active"]:
            return {"key": k, "base": "unknown", "pending": [], "idx": 0, "terminal": "unknown"}
        base = "ok"
        pending = []
        for rec in st["active"]:
            for dep in rec.get("depends_on") or ():
                if dep not in all_by_id:
                    base = _merge_dep(base, "unknown_dependency")
                    continue
                if dep in by_id and dep not in active_ids:
                    base = _merge_dep(base, "stale_dependency")
                    continue
                if dep not in record_group:
                    base = _merge_dep(base, "stale_dependency")
                    continue
                dkey = record_group[dep]
                if dep not in effective_active_ids:
                    base = _merge_dep(base, "stale_dependency")
                    continue
                if dkey == k:
                    base = _merge_dep(base, "conflicted")
                    continue
                pending.append(dkey)
        return {"key": k, "base": base, "pending": pending, "idx": 0, "terminal": None}

    def status_of(start):
        if start in dep_cache:
            return dep_cache[start]
        stack = [_init_frame(start)]
        on_stack = {start}
        def propagate(res):
            if stack and res in UNRESOLVED:
                mapped = "unknown_dependency" if res == "unknown_dependency" else "stale_dependency"
                stack[-1]["base"] = _merge_dep(stack[-1]["base"], mapped)

        while stack:
            fr = stack[-1]
            k = fr["key"]
            if fr["terminal"]:
                res = fr["terminal"]
                dep_cache[k] = res
                stack.pop()
                on_stack.discard(k)
                propagate(res)
                continue
            if fr["idx"] < len(fr["pending"]):
                dkey = fr["pending"][fr["idx"]]
                fr["idx"] += 1
                if dkey in dep_cache:
                    dstat = dep_cache[dkey]
                    if dstat in UNRESOLVED:
                        mapped = "unknown_dependency" if dstat == "unknown_dependency" else "stale_dependency"
                        fr["base"] = _merge_dep(fr["base"], mapped)
                    continue
                if dkey in on_stack:
                    fr["base"] = _merge_dep(fr["base"], "conflicted")
                    continue
                stack.append(_init_frame(dkey))
                on_stack.add(dkey)
                continue
            base = fr["base"]
            if base != "ok":
                res = base
            elif all(_record_is_verified(r) for r in group_state[k]["active"]):
                res = "certain"
            else:
                res = "opinion"
            dep_cache[k] = res
            stack.pop()
            on_stack.discard(k)
            propagate(res)
        return dep_cache[start]

    out = []
    for key in sorted(groups):
        st = group_state[key]
        status = status_of(key)
        certain = status == "certain"
        out.append({
            "key": key,
            "status": status,
            "certain": certain,
            "active": st["active"],
            "history": st["history"],
            "conflict": status == "conflicted",
            "unresolved_no_lean": st.get("unresolved_no_lean", False),
            "collapsed_history": st.get("collapsed_history", 0),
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
    epistemic = "VERIFIED FACT" if _record_is_verified(record) else "OPINION"
    speaker = sanitize_provenance_field(record.get("speaker"), FIELD_MAX_CHARS["speaker"])
    source = sanitize_provenance_field(record.get("source"), 40)
    confidence = sanitize_provenance_field(record.get("confidence"), 20)
    prov = f"W{record['week']} · {epistemic} · {source} · speaker {speaker} · conf {confidence}"
    text = sanitize_for_prompt(record.get("text"), max_chars=KIND_MAX_CHARS.get(kind, 280) + 32)
    detail = ""
    if kind == "PREDICTION" and record.get("subject_type") and record.get("subject_id") is not None:
        subject_type = sanitize_provenance_field(record.get("subject_type"), FIELD_MAX_CHARS["subject_type"])
        subject_id = sanitize_provenance_field(record.get("subject_id"), FIELD_MAX_CHARS["subject_id"])
        detail = f" ({subject_type} {subject_id}"
        if record.get("lean") is not None:
            try:
                detail += f", lean {int(record['lean']):+d}"
            except (TypeError, ValueError):
                detail += f", lean {sanitize_provenance_field(record['lean'], 20)}"
        detail += ")"
        detail = sanitize_for_prompt(detail, max_chars=400)
    note = sanitize_provenance_field(record.get("change_note"), FIELD_MAX_CHARS["change_note"]) \
        if record.get("change_note") else ""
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
                        max_chars: int = DEFAULT_MAX_CHARS, allow_person_scope: bool = True,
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
    inactive_conflict_groups = 0
    for group in resolve_records(owned, season=season, week=week):
        active = group["active"]
        if not active:
            if group.get("conflict") or group.get("status") == "conflicted":
                inactive_conflict_groups += 1
            continue
        is_conflict = group["conflict"]
        group_lines = []
        best_score = None
        for rec in active:
            rec_subjects = {str(rec.get("subject_id") or "").lower(), str(rec.get("key") or "").lower(),
                            str(rec.get("logical_key") or "").lower()}
            rec_tags = {str(t).strip().lower()
                        for t in (rec.get("meta") or {}).get("tags") or ()} \
                if isinstance(rec.get("meta"), dict) else set()
            score = 4 * len(rec_subjects & subject_set) + 2 * len(rec_tags & tag_set)
            score += max(0.0, 1.0 - max(0, week - int(rec["week"])) / 10.0)
            score += 0.25 if _record_is_verified(rec) else 0.0
            prefix = ""
            if group["status"] in ("stale_dependency", "unknown_dependency"):
                prefix += f"[UNSETTLED: {group['status'].replace('_', ' ')}] "
            line = prefix + _record_line(rec, forced_conflict=is_conflict)
            safe_kind = rec.get("kind") if rec.get("kind") in KINDS else "TAKE"
            group_lines.append({"kind": safe_kind, "line": line, "record_id": rec["record_id"]})
            best_score = score if best_score is None else max(best_score, score)
        units.append({
            "kind": active[0].get("kind") if active[0].get("kind") in KINDS else "TAKE",
            "lines": group_lines, "score": best_score or 0.0,
            "week": max(int(r["week"]) for r in active), "record_id": active[0]["record_id"],
            "conflict": is_conflict, "status": group["status"],
            "collapsed": int(group.get("collapsed_history") or 0),
        })
    if not units:
        if not inactive_conflict_groups:
            return withheld_note[:max_chars] if withheld_note else ""
        parts = [HEADER]
        if inactive_conflict_groups:
            parts.append(f"[unresolved {inactive_conflict_groups} conflict group(s) with no active record]")
        if withheld_note:
            parts.append(withheld_note)
        out = "\n\n".join(p for p in parts if p)
        return out[:max_chars] if len(out) > max_chars else out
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

    shown_collapsed = 0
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
        shown_collapsed += unit.get("collapsed", 0)
        budget_used += cost

    parts = [HEADER]
    for kind in KINDS:
        if lines_by_kind[kind]:
            parts.append(KIND_HEADINGS[kind] + "\n" + "\n".join(lines_by_kind[kind]))
    if omitted:
        extra = f" ({conflict_omitted} unresolved conflict group(s))" if conflict_omitted else ""
        parts.append(f"[omitted {omitted} lower-relevance memor(y/ies){extra} to stay within the prompt budget]")
    if inactive_conflict_groups:
        parts.append(f"[unresolved {inactive_conflict_groups} conflict group(s) with no active record]")
    if shown_collapsed:
        parts.append(f"[+{shown_collapsed} older take(s) not shown]")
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
    registered accounts and always take the registered owner. Accounts registered to the same person are one
    opinion identity and share one consistent read/take history; different people stay strictly isolated.
    Explicit supersedes/depends_on links and record-id lookups stay inside the writing account (no
    account-vs-account supersession).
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
        verified = _as_bool(rec.get("verified", False), "verified")
        opinion = rec.get("opinion")
        if opinion is None:
            opinion = not verified
        opinion = _as_bool(opinion, "opinion")
        if verified and opinion:
            raise MemoryProvenanceError("a record is either a verified fact or an opinion, not both")
        if not verified and not opinion:
            raise MemoryProvenanceError("unverified memories must be labelled opinion=True")
        facts = _string_list(rec.get("source_fact_ids"))
        _check_verified_rule(kind, source, verified, facts)
        raw_fields = {
            "text": rec.get("text"), "speaker": rec.get("speaker"), "subject_type": rec.get("subject_type"),
            "subject_id": rec.get("subject_id"), "change_note": rec.get("change_note"), "key": rec.get("key"),
            "record_id": rec.get("record_id"), "logical_key": rec.get("logical_key"),
        }
        if rec.get("subject_type") is not None or rec.get("subject_id") is not None:
            raw_fields["subject_joined"] = f"{rec.get('subject_type') or ''} {rec.get('subject_id') or ''}"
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
        if subject_type is not None or subject_id is not None:
            raw_strings.append(f"{subject_type or ''} {subject_id or ''}")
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
             subject_id=None, include_quarantined: bool = False, allow_person_scope: bool = True) -> list:
        """As-of-week records visible to `account_id` and every account of the same person (never another person)."""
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

    def resolve(self, account_id: str, *, season: int, week: int, allow_person_scope: bool = True) -> list:
        season, week = _validate_window(season, week)
        groups = resolve_records(self.read(account_id, season=season, week=week,
                                           include_quarantined=True,
                                           allow_person_scope=allow_person_scope), season=season, week=week)
        return copy.deepcopy(groups)

    def query(self, account_id: str, *, season: int, week: int, key: str = None, subject_type: str = None,
              subject_id=None, kind: str = None, allow_person_scope: bool = True) -> dict:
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
               allow_person_scope: bool = True, max_items_per_kind: int = DEFAULT_MAX_ITEMS_PER_KIND,
               tags=(), subjects=()) -> str:
        season, week = _validate_window(season, week)
        return render_memory_block(self.records, account_id=account_id, person_key=self.accounts.get(account_id),
                                   season=season, week=week, max_chars=max_chars,
                                   allow_person_scope=allow_person_scope,
                                   max_items_per_kind=max_items_per_kind, tags=tags, subjects=subjects)
