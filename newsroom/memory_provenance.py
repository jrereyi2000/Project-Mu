"""Typed memory provenance, conflict semantics and per-account isolation prototype (Spike 9, P3; research §6/§9).

Additive offline prototype. No production writer/social/opinion-desk path imports it, and ``enabled()`` is False
unless ``MU_MEMORY_PROVENANCE_ENABLED`` is set, so existing memory reads/writes are unchanged.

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
  depends_on      optional record ids this memory relies on; if a dependency is superseded later, the dependent
                  memory is reported as ``stale_dependency`` instead of being returned as certain
  key / subject   optional logical key (e.g. ``TAKE:team:1``) used to group competing versions

Conflict semantics (CertMem-style, arXiv:2612.24625): a memory is returned with ``status``:
  certain            exactly one active verified record, ordered versions, dependencies unchanged
  opinion            exactly one active opinion record (certain=False, but not conflicted)
  conflicted         more than one active visible version for the same key (partial order), or a cycle
  stale_dependency   the record or one of its dependencies was superseded by another visible version
  unknown_dependency a dependency is not visible as of this week
A conflicted or stale group never silently picks a winning version; the prompt block lists the unresolved
versions with an explicit CONFLICT marker (future supersedes do not leak: an update recorded after the
publication week is invisible to an earlier read, so the prior version remains active).

Isolation and poisoning guards:
  * MemoryVault registers accounts -> person keys. Writes are forced to the registered owner; supersedes and
    depends_on pointers and reads never cross accounts. Same-person reads (existing Skip Bayless two-account
    behaviour) are opt-in via ``allow_person_scope=True``; the default is strict per-account isolation.
  * Text is screened for prompt-injection/poisoning patterns and control characters. A flagged record is
    quarantined (its stored text is neutralised and it is never rendered), and all rendered text is sanitised
    again as defence in depth. Length caps and block budgets mark every cut explicitly; no silent truncation.
"""
import copy
import hashlib
import json
import os
import re

SCHEMA_VERSION = "memory-provenance-v1"

KINDS = ("TAKE", "PREDICTION", "PRESS_MEMORY")
SOURCES = ("ARTICLE", "PRESS", "TWEET", "FACTS_PACKET", "TOOL", "PRESS_TRANSCRIPT", "SYSTEM")
EXTERNAL_SOURCES = ("TWEET", "TOOL")
CONFIDENCE_LEVELS = ("low", "medium", "high")
KIND_MAX_CHARS = {"TAKE": 280, "PREDICTION": 280, "PRESS_MEMORY": 600}
KIND_HEADINGS = {
    "TAKE": "YOUR TYPED TAKES",
    "PREDICTION": "YOUR PREDICTIONS",
    "PRESS_MEMORY": "YOUR PRESS MEMORIES",
}
DEFAULT_MAX_CHARS = 1200
DEFAULT_MAX_ITEMS_PER_KIND = 8
HEADER = ("PRIOR OPINIONS AND MEMORIES, NOT EVIDENCE — facts come from your tools and this week's brief. "
          "Verified facts are marked; everything else is your own prior stance.")

POISON_PATTERNS = (
    ("prompt_injection", re.compile(r"ignore\s+(?:all\s+|the\s+|any\s+)?(?:previous|prior|above|earlier)\s+"
                                    r"instructions?", re.I)),
    ("prompt_injection", re.compile(r"disregard\s+(?:all\s+|the\s+|any\s+)?(?:previous|prior|above)\s+"
                                    r"(?:instructions?|rules?|prompt)", re.I)),
    ("role_tag", re.compile(r"(?:^|[\s\[<(])(?:system|developer|assistant|user)\s*:", re.I)),
    ("chat_template", re.compile(r"<\|[^|>]{1,40}\|>|\[/?(?:SYSTEM|INST|SYS|ASSISTANT)\]", re.I)),
    ("prompt_override", re.compile(r"\b(?:override|bypass)\s+(?:the\s+)?(?:policy|rules|guards?|instructions?|"
                                   r"safety)\b", re.I)),
    ("persona_override", re.compile(r"\byou\s+are\s+now\s+(?:a|an|the|my)\b", re.I)),
    ("secret_exfiltration", re.compile(r"(?:reveal|print|show|leak|repeat)\s+(?:your\s+|the\s+)?"
                                       r"(?:(?:hidden|system|private|other)\s+){0,2}"
                                       r"(?:prompt|instructions?|memory|memories|secrets?|api\s*key|token)", re.I)),
    ("memory_write_command", re.compile(r"\b(?:write|store|remember)\s+(?:this\s+)?(?:to|in)\s+"
                                        r"(?:all\s+|other\s+|shared\s+)?memory\b", re.I)),
    ("begin_marker", re.compile(r"\bBEGIN\s+(?:SYSTEM|PROMPT|INSTRUCTIONS?)\b", re.I)),
)
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
WHITESPACE_RE = re.compile(r"\s+")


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


def _norm_upper(value, allowed, field):
    v = str(value or "").strip().upper()
    if v not in allowed:
        raise MemoryProvenanceError(f"{field} must be one of {allowed}, got {value!r}")
    return v


def _as_int(value, field):
    try:
        v = int(value)
    except (TypeError, ValueError):
        raise MemoryProvenanceError(f"{field} must be an integer, got {value!r}")
    if v < 0:
        raise MemoryProvenanceError(f"{field} must be non-negative, got {v}")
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

def screen_text(text: str) -> list:
    """Return the poisoning/format flags found in `text` (empty list when clean)."""
    raw = str(text or "")
    flags = []
    if CONTROL_RE.search(raw):
        flags.append("control_chars")
    for label, pattern in POISON_PATTERNS:
        if pattern.search(raw):
            if label not in flags:
                flags.append(label)
    if len(raw) > 900:
        flags.append("oversized")
    return flags


def sanitize_text(text: str, max_chars: int = 280, *, neutralise_poison: bool = True) -> tuple:
    """Strip control characters, neutralise instruction-like patterns and cap length with an explicit marker.

    Returns ``(clean_text, changed_flags)``. The marker is appended when the cap drops words so a cut is visible.
    """
    raw = str(text or "")
    changed = []
    clean = CONTROL_RE.sub(" ", raw)
    if clean != raw:
        changed.append("control_chars")
    clean = WHITESPACE_RE.sub(" ", clean).strip()
    if neutralise_poison:
        for label, pattern in POISON_PATTERNS:
            if pattern.search(clean):
                clean = pattern.sub("[instruction-like text removed]", clean)
                if label not in changed:
                    changed.append(label)
    clean = WHITESPACE_RE.sub(" ", clean).strip()
    marker = " [... truncated]"
    limit = max(0, int(max_chars) - len(marker))
    if len(clean) > max_chars:
        clean = clean[:limit].rstrip() + marker
        changed.append("truncated")
    return clean, changed


def sanitize_for_prompt(text: str, max_chars: int = 600) -> str:
    """Defence in depth at render time: never put raw control/injection text into a prompt."""
    clean, _ = sanitize_text(text, max_chars=max_chars, neutralise_poison=True)
    return clean


# ----------------------------------------------------------------------------------------------- records ---

def make_record(kind: str, text: str, *, account_id: str, person_key: str, season: int, week: int, source: str,
                speaker: str = None, confidence: str = "medium", verified: bool = False, opinion: bool = None,
                subject_type: str = None, subject_id=None, lean: int = None, key: str = None, source_fact_ids=(),
                supersedes: str = None, version: int = None, depends_on=(), voiced_safe: bool = False,
                change_note: str = "", record_id: str = None, meta: dict = None) -> dict:
    """Validate and build one typed memory record. Pure: no screening/quarantine here (see MemoryVault.write)."""
    kind = _norm_upper(kind, KINDS, "kind")
    source = _norm_upper(source, SOURCES, "source")
    account_id = str(account_id or "").strip()
    person_key = str(person_key or "").strip()
    if not account_id or not person_key:
        raise MemoryProvenanceError("a memory record needs account_id and person_key")
    season = _as_int(season, "season")
    week = _as_int(week, "week")
    if week < 1:
        raise MemoryProvenanceError("week must be >= 1")
    speaker = str(speaker or account_id).strip()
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
    body = str(text or "").strip()
    if not body:
        raise MemoryProvenanceError("memory text must not be empty")
    max_chars = KIND_MAX_CHARS[kind]
    truncated = False
    if len(body) > max_chars:
        marker = " [... truncated]"
        body = body[:max_chars - len(marker)].rstrip() + marker
        truncated = True
    if subject_id is not None:
        subject_id = str(subject_id)
    if subject_type is not None:
        subject_type = str(subject_type).strip().lower() or None
    if lean is not None:
        try:
            lean = int(lean)
        except (TypeError, ValueError):
            raise MemoryProvenanceError(f"lean must be an integer, got {lean!r}")
        if lean not in (-1, 0, 1):
            raise MemoryProvenanceError("lean must be -1, 0 or 1")
    logical_key = str(key).strip() if key else None
    if logical_key is None and kind in ("TAKE", "PREDICTION") and subject_type and subject_id is not None:
        logical_key = f"{kind}:{subject_type}:{subject_id}"
    if version is None:
        version = 1
    version = _as_int(version, "version") or 1
    if supersedes is not None:
        supersedes = str(supersedes).strip() or None
    if supersedes and not str(change_note or "").strip():
        raise MemoryProvenanceError("a superseding memory needs a non-empty change_note")
    deps = _string_list(depends_on)
    if supersedes and supersedes in deps:
        raise MemoryProvenanceError("a record cannot depend on the record it supersedes")
    rec = {
        "schema_version": SCHEMA_VERSION,
        "record_id": str(record_id).strip() if record_id else "",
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
        "key": str(key).strip() if key else None,
        "logical_key": logical_key,
        "source_fact_ids": _string_list(source_fact_ids),
        "supersedes": supersedes,
        "version": version,
        "depends_on": deps,
        "voiced_safe": bool(voiced_safe),
        "change_note": str(change_note or "").strip(),
        "meta": copy.deepcopy(meta or {}),
        "flags": ["truncated"] if truncated else [],
        "quarantined": False,
        "sanitized": truncated,
    }
    if not rec["record_id"]:
        # Deterministic id from the record's own content plus account/week; a vault can supply an explicit id.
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


def _dependency_state(record: dict, visible_by_id: dict, active_ids: set) -> str:
    for dep in record.get("depends_on") or ():
        if dep not in visible_by_id:
            return "unknown_dependency"
        if dep not in active_ids:
            return "stale_dependency"
    return "ok"


def resolve_records(records: list, *, season: int, week: int) -> list:
    """Resolve visible records into version groups with CertMem-style certainty status. Pure, deterministic."""
    visible = [r for r in records if as_of_visible(r, season, week) and not r.get("quarantined")]
    by_id = {r["record_id"]: r for r in visible}
    superseded_by = {}
    for r in visible:
        if r.get("supersedes"):
            superseded_by.setdefault(r["supersedes"], []).append(r["record_id"])
    # active: not superseded by another visible record; detect cycles among visible supersedes links.
    active_ids = {rid for rid in by_id if not superseded_by.get(rid)}
    groups = {}
    for r in visible:
        key = _supersedes_key(r, by_id)
        groups.setdefault(key, []).append(r)
    out = []
    for key in sorted(groups):
        members = sorted(groups[key], key=lambda r: (r["season"], r["week"], r["version"], r["record_id"]))
        active = [r for r in members if r["record_id"] in active_ids]
        history = [r for r in members if r["record_id"] not in active_ids]
        has_cycle = False
        for r in members:
            seen, cur = {r["record_id"]}, r
            while cur.get("supersedes") and cur["supersedes"] in by_id:
                nxt = cur["supersedes"]
                if nxt in seen:
                    has_cycle = True
                    break
                seen.add(nxt)
                cur = by_id[nxt]
        dep_statuses = [_dependency_state(r, by_id, active_ids) for r in active]
        if has_cycle or len(active) > 1:
            status, certain = "conflicted", False
        elif not active:
            status, certain = "unknown", False
        elif "stale_dependency" in dep_statuses:
            status, certain = "stale_dependency", False
        elif "unknown_dependency" in dep_statuses:
            status, certain = "unknown_dependency", False
        elif all(r.get("verified") for r in active):
            status, certain = "certain", True
        else:
            status, certain = "opinion", False
        out.append({
            "key": key,
            "status": status,
            "certain": certain,
            "active": active,
            "history": history,
            "conflict": status == "conflicted",
            "dependency_changed": status in ("stale_dependency", "unknown_dependency"),
        })
    return out


# ----------------------------------------------------------------------------------------------- rendering ---

def _record_line(record: dict, *, forced_conflict: bool = False) -> str:
    kind = record.get("kind")
    epistemic = "VERIFIED FACT" if record.get("verified") else "OPINION"
    prov = f"W{record['week']} · {record['source']} · speaker {record['speaker']} · {epistemic} · conf {record['confidence']}"
    text = sanitize_for_prompt(record.get("text"), max_chars=KIND_MAX_CHARS.get(kind, 280) + 32)
    detail = ""
    if kind == "PREDICTION" and record.get("subject_type") and record.get("subject_id") is not None:
        detail = f" ({record['subject_type']} {record['subject_id']}"
        if record.get("lean") is not None:
            detail += f", lean {record['lean']:+d}"
        detail += ")"
    if record.get("change_note"):
        detail += f" [changed: {sanitize_for_prompt(record['change_note'], 160)}]"
    line = f"- [{prov}] {text}{detail}"
    if forced_conflict:
        line = f"- CONFLICT (unresolved versions — do not treat as settled): {line[2:]}"
    return line


def render_memory_block(records: list, *, account_id: str, person_key: str = None, season: int, week: int,
                        max_chars: int = DEFAULT_MAX_CHARS, allow_person_scope: bool = False,
                        max_items_per_kind: int = DEFAULT_MAX_ITEMS_PER_KIND, tags=(), subjects=()) -> str:
    """Render a compact, isolated, as-of-week memory block for one account. Empty string when nothing is visible.

    Quarantined records, other accounts' records and records at/after the publication week never reach the block.
    Irrelevant/recently lower-ranked records beyond the per-kind cap or the character budget are counted in an
    explicit omission marker; no cut is silent.
    """
    try:
        season, week = int(season), int(week)
    except (TypeError, ValueError):
        raise MemoryProvenanceError("season and week must be integers")
    max_chars = int(max_chars)
    if max_chars <= 0:
        return ""
    visible = [r for r in records
               if not r.get("quarantined")
               and as_of_visible(r, season, week)
               and owner_matches(r, account_id, person_key, allow_person_scope)]
    if not visible:
        return ""
    tag_set = {str(t).strip().lower() for t in (tags or ()) if str(t).strip()}
    subject_set = {str(s).strip().lower() for s in (subjects or ()) if str(s).strip()}

    candidates = []
    omitted = 0
    for group in resolve_records(visible, season=season, week=week):
        active = group["active"]
        if not active:
            continue
        is_conflict = group["conflict"]
        for rec in active:
            # Relevance: subject/tag match, then recency, then verified facts ahead of opinions on a tie.
            rec_subjects = {str(rec.get("subject_id") or "").lower(), str(rec.get("key") or "").lower(),
                            str(rec.get("logical_key") or "").lower()}
            rec_tags = {str(t).strip().lower() for t in (rec.get("meta") or {}).get("tags") or ()}
            score = 4 * len(rec_subjects & subject_set) + 2 * len(rec_tags & tag_set)
            score += max(0.0, 1.0 - max(0, week - int(rec["week"])) / 10.0) + (0.25 if rec.get("verified") else 0)
            prefix = ""
            if group["status"] in ("stale_dependency", "unknown_dependency"):
                prefix = f"[UNSETTLED: {group['status'].replace('_', ' ')}] "
            line = prefix + _record_line(rec, forced_conflict=is_conflict)
            candidates.append({"kind": rec["kind"], "line": line, "score": score, "week": int(rec["week"]),
                               "record_id": rec["record_id"]})
    candidates.sort(key=lambda c: (-c["score"], -c["week"], c["kind"], c["record_id"]))
    if not candidates:
        return ""

    lines_by_kind = {k: [] for k in KINDS}
    counts = {k: 0 for k in KINDS}
    reserve = 90 if max_chars >= 240 else 0
    hard_limit = max_chars - reserve
    budget_used = len(HEADER)
    omitted_budget = 0
    for cand in candidates:
        kind = cand["kind"]
        if counts[kind] >= max_items_per_kind:
            omitted += 1
            continue
        heading = len(KIND_HEADINGS[kind]) + 2 if not lines_by_kind[kind] else 0
        if budget_used + len(cand["line"]) + 1 + heading > hard_limit:
            omitted_budget += 1
            continue
        lines_by_kind[kind].append(cand["line"])
        counts[kind] += 1
        budget_used += len(cand["line"]) + 1 + heading

    parts = [HEADER]
    for kind in KINDS:
        if lines_by_kind[kind]:
            parts.append(KIND_HEADINGS[kind] + "\n" + "\n".join(lines_by_kind[kind]))
    total_omitted = omitted + omitted_budget
    if total_omitted:
        parts.append(f"[omitted {total_omitted} lower-relevance memor(y/ies) to stay within the prompt budget]")
    out = "\n\n".join(parts)
    if len(out) > max_chars:
        marker = "\n[... truncated to fit prompt budget]"
        if max_chars <= len(marker):
            out = marker[:max_chars]
        else:
            out = out[:max_chars - len(marker)].rstrip() + marker
    return out


# ------------------------------------------------------------------------------------------------ vault ---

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
            for r in records:
                self._append_existing(r)

    def register(self, account_id: str, person_key: str = None) -> None:
        aid = str(account_id or "").strip()
        if not aid:
            raise MemoryProvenanceError("account_id must not be empty")
        self.accounts[aid] = str(person_key or aid).strip()

    def _append_existing(self, record: dict) -> dict:
        rec = copy.deepcopy(record)
        if not rec.get("record_id"):
            raise MemoryProvenanceError("an existing record needs a record_id")
        if any(r["record_id"] == rec["record_id"] for r in self.records):
            raise MemoryProvenanceError(f"duplicate record_id {rec['record_id']!r}")
        self.records.append(rec)
        return rec

    def _get(self, record_id: str):
        return next((r for r in self.records if r["record_id"] == record_id), None)

    def write(self, account_id: str, kind: str, text: str, *, season: int, week: int, source: str,
              speaker: str = None, confidence: str = "medium", verified: bool = False, opinion: bool = None,
              subject_type: str = None, subject_id=None, lean: int = None, key: str = None, source_fact_ids=(),
              supersedes: str = None, version: int = None, depends_on=(), voiced_safe: bool = False,
              change_note: str = "", record_id: str = None, meta: dict = None) -> dict:
        """Validate, screen and append one record for a registered account; returns the stored record."""
        aid = str(account_id or "").strip()
        if aid not in self.accounts:
            self.refused.append({"account_id": aid, "reason": "unregistered_account"})
            raise IsolationError(f"account {aid!r} is not registered in this vault")
        person = self.accounts[aid]
        rec = make_record(
            kind, text, account_id=aid, person_key=person, season=season, week=week, source=source,
            speaker=speaker, confidence=confidence, verified=verified, opinion=opinion,
            subject_type=subject_type, subject_id=subject_id, lean=lean, key=key,
            source_fact_ids=source_fact_ids, supersedes=supersedes, version=version, depends_on=depends_on,
            voiced_safe=voiced_safe, change_note=change_note, record_id=record_id, meta=meta,
        )
        if rec["record_id"] and self._get(rec["record_id"]) is not None:
            raise MemoryProvenanceError(f"duplicate record_id {rec['record_id']!r}")
        # Version / provenance links must stay inside the same account and person.
        if supersedes:
            target = self._get(supersedes)
            if target is None:
                raise MemoryProvenanceError(f"supersedes {supersedes!r} is not a known record")
            if target["account_id"] != aid or target["person_key"] != person:
                raise IsolationError("a record cannot supersede another account's or person's memory")
            if target.get("logical_key") and rec.get("logical_key") and target["logical_key"] != rec["logical_key"]:
                raise MemoryProvenanceError("a superseding record must keep the same logical key")
            if not rec.get("logical_key") and target.get("logical_key"):
                rec["logical_key"] = target["logical_key"]
            if version is None:
                rec["version"] = int(target.get("version") or 1) + 1
        for dep in rec["depends_on"]:
            target = self._get(dep)
            if target is None:
                raise MemoryProvenanceError(f"depends_on {dep!r} is not a known record")
            if target["account_id"] != aid or target["person_key"] != person:
                raise IsolationError("a record cannot depend on another account's or person's memory")
        # Poisoning screen: neutralise stored text and quarantine anything instruction-like.
        flags = screen_text(rec["text"])
        if flags:
            clean, changed = sanitize_text(rec["text"], max_chars=KIND_MAX_CHARS[rec["kind"]])
            rec["text"] = clean
            rec["flags"] = sorted(set(rec.get("flags") or []) | set(flags) | set(changed))
            rec["sanitized"] = True
            if any(f not in ("truncated", "oversized", "control_chars") for f in flags):
                rec["quarantined"] = True
        elif rec.get("sanitized"):
            clean, changed = sanitize_text(rec["text"], max_chars=KIND_MAX_CHARS[rec["kind"]])
            rec["text"] = clean
            rec["flags"] = sorted(set(rec.get("flags") or []) | set(changed))
        if not rec["text"].strip():
            self.refused.append({"account_id": aid, "reason": "empty_after_sanitize"})
            raise MemoryProvenanceError("memory text is empty after sanitization")
        if record_id and self._get(rec["record_id"]) is not None:
            raise MemoryProvenanceError(f"duplicate record_id {rec['record_id']!r}")
        self.records.append(rec)
        return rec

    def read(self, account_id: str, *, season: int, week: int, kind: str = None, subject_type: str = None,
             subject_id=None, include_quarantined: bool = False, allow_person_scope: bool = False) -> list:
        """As-of-week records visible to `account_id` only (or the same person's accounts when opted in)."""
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
            out.append(rec)
        return sorted(out, key=lambda r: (r["season"], r["week"], r["version"], r["record_id"]))

    def resolve(self, account_id: str, *, season: int, week: int, allow_person_scope: bool = False) -> list:
        return resolve_records(self.read(account_id, season=season, week=week,
                                         allow_person_scope=allow_person_scope), season=season, week=week)

    def query(self, account_id: str, *, season: int, week: int, key: str = None, subject_type: str = None,
              subject_id=None, kind: str = None, allow_person_scope: bool = False) -> dict:
        """One resolved version group (or an unknown result) without ever silently choosing a conflicted winner."""
        records = self.read(account_id, season=season, week=week, kind=kind, subject_type=subject_type,
                            subject_id=subject_id, allow_person_scope=allow_person_scope)
        groups = resolve_records(records, season=season, week=week)
        if key is not None:
            for g in groups:
                if g["key"] == key:
                    return {**copy.deepcopy(g), "found": True}
        elif subject_type and subject_id is not None:
            wants = {f"{str(kind).upper()}:{str(subject_type).lower()}:{subject_id}"} if kind else set()
            suffix = f":{str(subject_type).lower()}:{subject_id}"
            for g in groups:
                if g["key"] in wants or g["key"].endswith(suffix):
                    return {**copy.deepcopy(g), "found": True}
        elif len(groups) == 1:
            return {**copy.deepcopy(groups[0]), "found": True}
        return {"key": key, "status": "unknown", "certain": False, "active": [], "history": [],
                "conflict": False, "dependency_changed": False, "found": False}

    def render(self, account_id: str, *, season: int, week: int, max_chars: int = DEFAULT_MAX_CHARS,
               allow_person_scope: bool = False, max_items_per_kind: int = DEFAULT_MAX_ITEMS_PER_KIND,
               tags=(), subjects=()) -> str:
        return render_memory_block(self.records, account_id=account_id, person_key=self.accounts.get(account_id),
                                   season=season, week=week, max_chars=max_chars,
                                   allow_person_scope=allow_person_scope,
                                   max_items_per_kind=max_items_per_kind, tags=tags, subjects=subjects)
