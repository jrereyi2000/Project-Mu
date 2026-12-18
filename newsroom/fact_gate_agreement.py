"""G2/G3 fact-gate two-reader agreement, evidence ledger and claim certificates.

Offline prototype of writing-frontier Spike 3 (G2/G3,
``docs/reference/WRITING_FRONTIER_RESEARCH_DEC2026.md`` §4.2/§9) layered additively over
``newsroom/fact_gate.py`` and ``newsroom/groundedness.py``. This module does not edit those modules;
the dispatcher seam in ``newsroom/swarm_dispatcher.py`` calls ``maybe_check()`` and stores the
additive payload extras (F4). ``check()`` has the same call shape as ``fact_gate.check()`` plus
optional second-reader arguments, and returns the same result keys (``claims``, ``counts``, ``ok``,
``model``, ``truncated``, ``truncation``, ``quote_provenance``, ``grounding``) with three additive
keys:

- ``certificates`` — one structured certificate per claim: the evidence span (with code-verified
  offsets in the evidence window), the check type, structured numeric source fields and the numeric
  comparison status. Certificates never change a verdict by themselves; they make each finding
  auditable and testable.
- ``evidence_ledger`` — GauntletScore-style ledger entries for contradicted claims: both readers,
  the code rule that produced the final verdict, and whether the finding is deterministic/hard.
- ``agreement`` — summary and cost figures (second-reader calls, prompt/answer characters, estimated
  tokens, contested/agreed/downgraded counts).

Rules preserved from the existing gate:

- **Deterministic findings stay hard.** Groundedness findings (quote provenance, identity, records,
  G1 scores/stats/standings/awards/injuries/transactions) are never sent to the second reader and are
  never downgraded. A deterministic finding that duplicates an LLM claim marks that claim hard too,
  matching ``fact_gate.merge_grounding_findings``' own rule: equal claim norm OR quote containment in
  either direction (empty norms never match).
- **Two readers only on LLM ``CONTRADICTED`` claims.** A clean article makes no second-reader call.
  The second reader is one extra call per flagged article (claims batched, claim-scoped prompt,
  numbered ids). Replies are matched by ``id`` and compatible text, never by position; a missing,
  duplicate-conflicting, incompatible or unreadable reply is ``second_reader_unavailable`` (fail-open
  keeps the first verdict) for that claim, counted per claim in ``agreement.unavailable``.
- **Fail-open.** A checker outage still returns the skipped shape. A second-reader outage (no client,
  transport error, unparsable answer) keeps the first reader's verdict and records
  ``second_reader_unavailable`` rather than hiding a possible real contradiction or raising. Only an
  exact ``SUPPORTED``/``UNSUPPORTED`` (after stripping punctuation/markdown) downgrades the claim to
  ``UNSUPPORTED`` with ``checker_verdict: "CONTRADICTED"`` and
  ``guard: "two_reader_disagreement"``, so ``rewrite_prompt`` and the dispatcher's rewrite flow no
  longer see it.
- **Certificates index the shown window.** Evidence spans are verified against
  ``fact_gate.window_evidence_detail(evidence)[0]`` (the window the checker actually saw), with token
  boundaries on exact matches and numeric tokens keeping their sign and decimal point.
- **Off by default for production callers.** ``fact_gate.check`` is untouched; ``maybe_check`` only
  runs agreement when ``FACT_GATE_TWO_READER`` is ``1``/``on``/``true``/``yes``.
"""
from __future__ import annotations

import os
import re

from newsroom import fact_gate

AGREEMENT_ENV = "FACT_GATE_TWO_READER"
SECOND_MODEL_ENV = "FACT_GATE_SECOND_MODEL"

# Deterministic groundedness issue categories: these are hard findings and never second-guessed.
HARD_CATEGORIES = frozenset({
    "quote_provenance", "identity", "record", "game_result", "stat_line", "standings",
    "award", "injury", "transaction",
})

_CATEGORY_CHECK_TYPE = {
    "quote_provenance": "quote_provenance",
    "identity": "identity_role",
    "record": "record",
    "game_result": "score_result",
    "stat_line": "stat_line",
    "standings": "standings",
    "award": "award_status",
    "injury": "injury_status",
    "transaction": "transaction",
}

# Shared rules: the second reader must carry the same grounding rules as the first (F3). These exact
# strings are subtests of fact_gate.build_rubric() (asserted by the test suite).
SHARED_READER_RULES = (
    fact_gate.ROOKIE_RULE,
    'a head coach may be quoted ONLY word for word from a press conference transcript in the '
    'evidence (`press_conference` or `get_press_conference`).',
    'every "record", "all-time record" or "most ever" claim must match the record book in the '
    'evidence (the reconciled value, never a stale book_value).',
    'Never use outside knowledge about real NFL players or teams; this league is fictional.',
)

# Structured `key: value` / `key=value` and underscore-key space forms in evidence quotes. A value
# keeps a W-L pair (`12-5`) together instead of reading the hyphen as a minus sign (F6).
_VALUE = r"-?\d[\d,]*(?:\.\d+)?(?:-\d[\d,]*(?:\.\d+)?)?"
_KEYED_NUMBER = re.compile(
    rf"([A-Za-z_][A-Za-z0-9_]*)\s*[\"']?\s*[:=]\s*[\"']?\s*({_VALUE})")
_SPACED_KEY_NUMBER = re.compile(
    rf"\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\s+({_VALUE})", re.IGNORECASE)
# A digit-hyphen-digit is a pair, never a negative sign: a minus sign is only read when it starts a
# number (not immediately after a word character or decimal point).
_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")
# F6: a trailing letter run is a unit (`4Q`, `2.55M`, `70s`) or an ordinal (`3rd`, `27th`) only;
# any other word-like suffix (`49ers`) means the digits are part of a name, not a number.
_UNIT_SUFFIXES = frozenset({"yd", "yds", "td", "tds", "pt", "pts", "q", "qs", "m", "k", "s"})
_ORDINAL_SUFFIX = re.compile(r"(?:st|nd|rd|th)")
_DATE_SPAN = re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b\d{4}-\d{2}-\d{2}\b")
_WEEK_LIST_SPAN = re.compile(
    r"\b(?:weeks?|wks?)\s+\d+(?:\s*(?:,|and|&|to|-|–|—)\s*\d+)*", re.IGNORECASE)
# Normalised span tokens keep numeric signs and decimal points intact; commas stay separators so
# `won 1 204` still matches `won 1,204`. Unicode word characters keep accented names whole (F8).
_TOKEN = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?|[^\W_]+")
_SECOND_VERDICTS = frozenset({"SUPPORTED", "CONTRADICTED", "UNSUPPORTED"})

# Evidence quotes the checker uses as a marker instead of an evidence span.
_NON_SPAN_PREFIXES = (
    "not in evidence", "not in press conference transcript", "not in any press conference transcript",
    "not in canonical quote ledger", "no evidence", "absent from evidence",
)


def _claim_norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _number(raw) -> float | None:
    try:
        return float(str(raw).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _is_non_span_quote(quote: str) -> bool:
    low = re.sub(r"\s+", " ", str(quote or "").strip().lower())
    if not low:
        return False
    if low in ("not in evidence", "not in press conference transcript", "not in canonical quote ledger"):
        return True
    return any(low.startswith(prefix) for prefix in _NON_SPAN_PREFIXES) and len(low) <= 120


class EvidenceIndex:
    """One pass over an evidence window for exact/normalized span lookup and offsets.

    A span is "exact" when the quote occurs verbatim; "normalized" when its alphanumeric tokens are
    one contiguous sequence of the evidence's tokens (punctuation/whitespace-insensitive); otherwise
    "missing". Offsets are into the original evidence string so the ledger can quote the source
    window exactly.
    """

    def __init__(self, evidence: str):
        self.evidence = evidence or ""
        self.tokens = [(m.group(0).lower(), m.start(), m.end())
                       for m in _TOKEN.finditer(self.evidence)]
        self._by_first: dict[str, list[int]] = {}
        for i, (token, _start, _end) in enumerate(self.tokens):
            self._by_first.setdefault(token, []).append(i)

    def _digit_boundary_ok(self, start: int, end: int, candidate: str) -> bool:
        """Reject a numeric span cut out of a signed or grouped number (F8).

        `204 yards` inside `1,204 yards` and `72` inside `-72` are not spans of the quoted number.
        """
        text = self.evidence
        if candidate and candidate[0].isdigit() and start > 0:
            before = text[start - 1]
            if before in "+-−":
                return False
            if before in ",." and start >= 2 and text[start - 2].isdigit():
                return False
        if candidate and candidate[-1].isdigit() and end < len(text):
            after = text[end]
            if after in "+-−":
                return False
            if after in ",." and end + 1 < len(text) and text[end + 1].isdigit():
                return False
        return True

    def _exact_span(self, candidate: str):
        """First exact occurrence with token boundaries at both alphanumeric ends (F8)."""
        start = 0
        while True:
            idx = self.evidence.find(candidate, start)
            if idx < 0:
                return None
            end = idx + len(candidate)
            left_ok = (idx == 0 or not candidate[0].isalnum()
                       or not self.evidence[idx - 1].isalnum())
            right_ok = (end == len(self.evidence) or not candidate[-1].isalnum()
                        or not self.evidence[end].isalnum())
            if left_ok and right_ok and self._digit_boundary_ok(idx, end, candidate):
                return idx, end
            start = idx + 1

    def span(self, quote: str) -> dict:
        text = str(quote or "").strip()
        if not text:
            return {"status": "no_quote", "verified": False, "match": "no_quote",
                    "quote_status": "no_quote", "start": None, "end": None, "span": ""}
        if _is_non_span_quote(text):
            return {"status": "not_in_evidence", "verified": False, "match": "not_a_span",
                    "quote_status": "not_in_evidence", "start": None, "end": None, "span": ""}
        candidates = [text]
        if len(text) >= 2 and text[0] in "\"'“”" and text[-1] in "\"'“”":
            candidates.append(text[1:-1].strip())
        for candidate in candidates:
            if not candidate:
                continue
            found = self._exact_span(candidate)
            if found is not None:
                idx, end = found
                return {"status": "verified", "verified": True, "match": "exact",
                        "quote_status": "verified", "start": idx, "end": end,
                        "span": candidate}
        q_tokens = [m.group(0).lower() for m in _TOKEN.finditer(text)]
        if not q_tokens:
            return {"status": "unverified", "verified": False, "match": "missing",
                    "quote_status": "unverified", "start": None, "end": None, "span": ""}
        n = len(q_tokens)
        for start_i in self._by_first.get(q_tokens[0], ()):
            end_i = start_i + n
            if end_i > len(self.tokens):
                break
            if [tok for tok, _s, _e in self.tokens[start_i:end_i]] == q_tokens:
                start = self.tokens[start_i][1]
                end = self.tokens[end_i - 1][2]
                if not self._digit_boundary_ok(start, end, self.evidence[start:end]):
                    continue
                return {"status": "verified", "verified": True, "match": "normalized",
                        "quote_status": "verified", "start": start, "end": end,
                        "span": self.evidence[start:end]}
        return {"status": "unverified", "verified": False, "match": "missing",
                "quote_status": "unverified", "start": None, "end": None, "span": ""}


def _skip_source_key(key: str) -> bool:
    low = str(key or "").strip().lower()
    return low in {"id", "week", "wk", "season", "year"} or low.endswith("_id")


def extract_source_fields(quote: str) -> list:
    """Structured numeric fields a checker quote names (`key: value`, `key=value`, `key value`).

    Identifier keys (`ID`, `*_id`) and week/season/year keys are not source statistics and are not
    reported (F6).
    """
    fields, seen = [], set()
    text = str(quote or "")
    for match in _KEYED_NUMBER.finditer(text):
        key, value = match.group(1), match.group(2)
        if _skip_source_key(key):
            continue
        signature = ("kv", key, value)
        if signature in seen:
            continue
        seen.add(signature)
        fields.append({"key": key, "value": value, "number": _number(value),
                       "per_game": key.lower().endswith("_per_game"), "form": "key:value"})
    for match in _SPACED_KEY_NUMBER.finditer(text):
        key, value = match.group(1), match.group(2)
        if _skip_source_key(key):
            continue
        signature = ("space", key, value)
        if signature in seen:
            continue
        seen.add(signature)
        fields.append({"key": key, "value": value, "number": _number(value),
                       "per_game": key.lower().endswith("_per_game"), "form": "key value"})
    return fields


def _number_values(text: str) -> list:
    """Numbers in a claim/quote as pairs, excluding identifiers, dates and week/season/year context.

    F6: `minus-72`/`minus 72` and passive `outscored by 72` read as -72; digits glued to an unknown
    word suffix (`49ers`) are not numbers, while ordinals (`3rd`) and units (`4Q`, `2.55M`) stay;
    a year before `season` or a team name, a date, and both numbers in `Weeks 3 and 4` are skipped.
    """
    raw = str(text or "")
    excluded = []
    for pattern in (_KEYED_NUMBER, _SPACED_KEY_NUMBER):
        for match in pattern.finditer(raw):
            if _skip_source_key(match.group(1)):
                excluded.append(match.span(2))
    for pattern in (_DATE_SPAN, _WEEK_LIST_SPAN):
        for match in pattern.finditer(raw):
            excluded.append(match.span())
    values = []
    for match in _NUMBER.finditer(raw):
        start, end = match.span()
        if any(a < end and start < b for a, b in excluded):
            continue
        if end < len(raw) and raw[end].isalpha():
            suffix_end = end
            while suffix_end < len(raw) and raw[suffix_end].isalpha():
                suffix_end += 1
            suffix = raw[end:suffix_end].lower()
            if suffix not in _UNIT_SUFFIXES and not _ORDINAL_SUFFIX.fullmatch(suffix):
                continue
        prefix = raw[max(0, start - 24):start]
        if re.search(r"\b(?:week|wk|season|year)\s*$", prefix, re.IGNORECASE):
            continue
        token = match.group(0)
        clean = token.lstrip("-")
        is_year = (re.fullmatch(r"(?:19|20)\d\d", clean) is not None
                   and "," not in token and "." not in token)
        if is_year:
            if re.search(r"\b(?:in|since|during|of|through|until|before|after|by)\s*$",
                         prefix, re.IGNORECASE):
                continue
            if re.match(r"\s*season\b", raw[end:], re.IGNORECASE):
                continue
            if (re.search(r"\bthe\s*$", prefix, re.IGNORECASE)
                    and re.match(r"\s+[A-Z][A-Za-z]+", raw[end:])):
                continue
        value = _number(token)
        if value is not None:
            if value > 0 and re.search(r"\bminus[\s-]*$", prefix, re.IGNORECASE):
                value = -value
            elif value > 0 and re.search(r"\boutscored\s+by\s*$", prefix, re.IGNORECASE):
                value = -value
            values.append(value)
    return values


def classify_check_type(claim_text: str, category: str | None = None, check: str | None = None) -> str:
    """The certificate's check type, from the deterministic issue category or inferred from text."""
    cat = str(category or "").strip().lower()
    if cat in _CATEGORY_CHECK_TYPE:
        return _CATEGORY_CHECK_TYPE[cat]
    text = str(claim_text or "")
    low = text.lower()
    if ('"' in text or "“" in text
            or re.search(r"\b(?:said|told reporters|quoted|quotation|statement)\b", low)):
        return "quote_provenance"
    if re.search(r"\b(?:record|all-time|most ever|single-season|career high)\b", low):
        return "record"
    if re.search(r"\b(?:AFC|NFC)\b", text) or re.search(r"\bat\s+\d+-\d+\b", low):
        return "standings"
    if re.search(r"\b(?:beat|beats|defeated|upset|routed|edged|topped|downed|fell to|lost to|won)\b", low):
        if re.search(r"\b\d+\s*[-–—]\s*\d+\b", text):
            return "score_result"
    if re.search(r"\b(?:yards?|yds|touchdowns?|tds?|catches|receptions|tackles|sacks|interceptions?|"
                 r"ints?|completions?|attempts?|carries|rating|points|percent|rushing|passing|"
                 r"receiving|running|fumbles?|giveaways?|turnovers?|trench)\b", low) or "%" in text:
        return "stat_line"
    if re.search(r"\b(?:standing|standings|seed|rank|ranking|place|division|conference|playoff|"
                 r"leading the|first in|last in)\b", low):
        return "standings"
    if re.search(r"\b(?:mvp|pro bowl|all-pro|rookie of the year|player of the week|award|honor)\b", low):
        return "award_status"
    if re.search(r"\b(?:signed|trade[ds]?|released|waived|extended|acquired|contract|free agent)\b", low):
        return "transaction"
    if re.search(r"\b(?:injur(?:y|ed|ies)|injured reserve|\bir\b|questionable|doubtful|out for|"
                 r"torn|sprain|hamstring|concussion)\b", low):
        return "injury_status"
    if re.search(r"\b(?:head coach|coach|quarterback|running back|receiver|tight end|linebacker|"
                 r"cornerback|safety|kicker|punter|team)\b", low):
        return "identity_role"
    if re.search(r"\b(?:since|after|before|last season|next season|prior to|following|"
                 r"in week \d+|in \d{4})\b", low):
        return "chronology"
    return "other"


def _numeric_check(claim_text: str, quote: str, fields: list, span: dict) -> dict:
    claim_numbers = _number_values(claim_text)
    quote_numbers = _number_values(quote)
    source_numbers = [f["number"] for f in fields if f.get("number") is not None]
    # Compare against EVERY quote number (not only keyed values), excluding identifiers and
    # week/season context; report keyed matches separately (F6).
    pool = quote_numbers if quote_numbers else source_numbers
    keyed_matches = [n for n in claim_numbers if n in source_numbers]
    if not claim_numbers:
        status, matched, missing = "no_claim_number", [], []
    elif not pool:
        status, matched, missing = "no_source_numbers", [], []
    else:
        matched = [n for n in claim_numbers if n in pool]
        missing = [n for n in claim_numbers if n not in pool]
        if not missing:
            status = "match"
        elif matched:
            status = "partial"
        else:
            status = "mismatch"
    return {
        "status": status,
        "claim_numbers": claim_numbers,
        "quote_numbers": quote_numbers,
        "source_numbers": source_numbers,
        "matched": matched,
        "missing": missing,
        "keyed_matches": keyed_matches,
        "source_fields": fields,
        "span_verified": bool(span.get("verified")),
    }


def build_certificate(claim: dict, index: EvidenceIndex, deterministic: bool = False) -> dict:
    """One structured claim certificate (evidence span, check type, numeric source comparison)."""
    text = str(claim.get("claim") or "").strip()
    quote = str(claim.get("evidence") or "").strip()
    verdict = str(claim.get("verdict") or "").strip().upper()
    category = str(claim.get("category") or "").strip() or None
    check = str(claim.get("check") or "").strip() or None
    span = index.span(quote)
    fields = extract_source_fields(quote)
    numeric = _numeric_check(text, quote, fields, span)
    check_type = classify_check_type(text, category=category, check=check)
    rules = []
    if deterministic:
        rules.append("deterministic_groundedness")
    if span.get("verified"):
        rules.append("span_verified")
    elif span.get("status") == "not_in_evidence":
        rules.append("absence_marker")
    if numeric["status"] in ("match", "partial", "mismatch"):
        rules.append(f"numeric_{numeric['status']}")
    if claim.get("guard") == "per_game":
        rules.append("per_game_guard")
    return {
        "claim": text,
        "verdict": verdict,
        "check_type": check_type,
        "check_type_source": "issue" if category in _CATEGORY_CHECK_TYPE else "inferred",
        "category": category,
        "check": check,
        "evidence_span": quote,
        "span_verified": bool(span.get("verified")),
        "span_match": span.get("match"),
        "span_status": span.get("status"),
        "quote_status": span.get("quote_status"),
        "span_start": span.get("start"),
        "span_end": span.get("end"),
        "span_text": span.get("span") or "",
        "source_fields": fields,
        "numeric_check": numeric,
        "code_rules": rules,
        "hard": bool(deterministic),
        "deterministic": bool(deterministic),
    }


def deterministic_claim_matchers(result: dict) -> dict:
    """Hard-finding matchers mirroring ``fact_gate.merge_grounding_findings`` (F1).

    A deterministic finding merged into an LLM claim stays hard: a CONTRADICTED claim is hard when
    its normalised text equals a deterministic issue's claim norm OR a non-empty normalised issue
    quote is contained in it or contains it either way (the merge's own duplicate rule).
    """
    norms, quotes = set(), set()
    grounding = (result or {}).get("grounding") or {}
    for issue in grounding.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        norm = _claim_norm(issue.get("claim"))
        if norm:
            norms.add(norm)
        quote_norm = _claim_norm(issue.get("quote"))
        if quote_norm and issue.get("already_claimed"):
            quotes.add(quote_norm)
    for claim in (result or {}).get("claims") or []:
        if not isinstance(claim, dict):
            continue
        if claim.get("category") in HARD_CATEGORIES and claim.get("check"):
            norm = _claim_norm(claim.get("claim"))
            if norm:
                norms.add(norm)
    return {"norms": norms, "quotes": quotes}


def deterministic_claim_norms(result: dict) -> set:
    """Normalized claim texts of the deterministic groundedness findings in a gate/result payload."""
    return set(deterministic_claim_matchers(result)["norms"])


def _is_hard(claim: dict, hard_matchers) -> bool:
    if claim.get("category") in HARD_CATEGORIES and claim.get("check"):
        return True
    norm = _claim_norm(claim.get("claim"))
    if not norm:
        return False
    if isinstance(hard_matchers, dict):
        if norm in (hard_matchers.get("norms") or ()):
            return True
        for quote in hard_matchers.get("quotes") or ():
            if quote and (quote in norm or norm in quote):
                return True
        return False
    return norm in (hard_matchers or ())


# ---------------------------------------------------------------------------------- second reader

SECOND_READER_TEMPLATE = """You are an independent second fact-checker for a fictional NFL league's \
newsroom. A first checker marked the claims below CONTRADICTED. Judge each claim independently \
against the evidence; do not defer to the first checker's verdict.

For each claim decide one of:
- "SUPPORTED": the evidence states this value/fact.
- "CONTRADICTED": the evidence positively states a DIFFERENT value/fact for the same thing (or the \
article attaches a statistic, record, award, status word, team or role to a person who appears \
nowhere in the evidence, with the quote "not in evidence"). Never infer a contradiction from silence.
- "UNSUPPORTED": the evidence does not mention it. This is not an error.

Rules:
- Quote the evidence line for every SUPPORTED or CONTRADICTED claim, 12 words maximum.
- {per_game_rule}
- Shared grounding rules:
  {shared_rules}
- Each claim below carries an "id". Echo that exact "id" and the claim text as given so the two \
answers are matched by id; a reply with no id, a conflicting duplicate id, incompatible claim text or \
a verdict other than exactly SUPPORTED, CONTRADICTED or UNSUPPORTED is treated as no answer.
- Set "check_type" to one of: score_result, stat_line, standings, record, quote_provenance, \
identity_role, award_status, injury_status, transaction, chronology, other.
- Reply with JSON only:
{"claims": [{"id": 1, "claim": "exact claim text", "verdict": "SUPPORTED|CONTRADICTED|UNSUPPORTED", \
"evidence": "...", "check_type": "stat_line", "derived": false}], "note": "one sentence"}"""


def second_reader_rubric(truncated: bool = False, per_game_keys: list | None = None) -> str:
    named = (", ".join(f"`{key}`" for key in per_game_keys) if per_game_keys
             else "any evidence key ending in `_per_game`")
    shared = "\n".join(f"  - {rule}" for rule in SHARED_READER_RULES)
    rubric = (SECOND_READER_TEMPLATE
              .replace("{per_game_rule}", fact_gate.PER_GAME_RULE.replace("{keys}", named))
              .replace("{shared_rules}", shared))
    if truncated:
        rubric += "\n\n" + fact_gate.TRUNCATION_RULE
    return rubric


def second_reader_prompt(evidence: str, contested: list) -> str:
    """Claim-scoped second-reader prompt: evidence window + only the contested claims, each numbered."""
    shown, _cut, _missing = fact_gate.window_evidence_detail(evidence)
    lines = ["EVIDENCE THE WRITER RETRIEVED (the only facts the article may use):",
             shown.strip(), "",
             "CLAIMS THE FIRST CHECKER MARKED CONTRADICTED (judge each independently; match by id):"]
    for i, claim in enumerate(contested or [], 1):
        quote = str(claim.get("evidence") or "").strip() or "not in evidence"
        lines.append(f"{i}. [id={i}] CLAIM: {str(claim.get('claim') or '').strip()} | "
                     f"FIRST-CHECKER EVIDENCE: {quote}")
    return "\n".join(lines)


def ask_second_reader(client, model: str, prompt: str, truncated: bool = False,
                      per_game_keys: list | None = None, stats: dict | None = None) -> dict | None:
    """One second-reader call at temperature 0, low thinking, thinking-inclusive token cap."""
    from google.genai import types

    stats = stats if stats is not None else {}
    stats["calls"] = int(stats.get("calls") or 0) + 1
    stats["prompt_chars"] = int(stats.get("prompt_chars") or 0) + len(prompt or "")
    config = types.GenerateContentConfig(
        system_instruction=second_reader_rubric(truncated, per_game_keys),
        temperature=0.0,
        max_output_tokens=fact_gate.MAX_OUTPUT_TOKENS)
    try:
        config.thinking_config = types.ThinkingConfig(thinking_level=fact_gate.THINKING_LEVEL)
    except Exception:
        pass
    response = client.models.generate_content(model=model, contents=prompt, config=config)
    text = fact_gate.answer_text(response)
    stats["answer_chars"] = int(stats.get("answer_chars") or 0) + len(text or "")
    return fact_gate.parse_answer(text)


def judge_second(client, model: str, prompt: str, truncated: bool = False,
                 per_game_keys: list | None = None, stats: dict | None = None) -> dict | None:
    """One second-reader call, one parse retry (never a loop), mirroring `fact_gate.judge`."""
    answer = ask_second_reader(client, model, prompt, truncated=truncated,
                               per_game_keys=per_game_keys, stats=stats)
    if answer is not None and answer.get("claims"):
        return answer
    return ask_second_reader(client, model, f"{prompt}\n\n{fact_gate.REPAIR_INSTRUCTION}",
                             truncated=truncated, per_game_keys=per_game_keys, stats=stats)


def _clean_second_verdict(raw) -> str | None:
    """Only an exact SUPPORTED/CONTRADICTED/UNSUPPORTED after punctuation/markdown strip is valid."""
    if not isinstance(raw, str):
        return None
    token = re.sub(r"[^A-Za-z]+", "", raw.strip().upper())
    return token if token in _SECOND_VERDICTS else None


def _claim_id(raw) -> str | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return str(raw)
    if isinstance(raw, str) and re.fullmatch(r"\s*\d+\s*", raw):
        return str(int(raw))
    return None


def _norm_contains(outer: str, inner: str) -> bool:
    """Token-boundary containment on space-separated normalised claim text."""
    return bool(outer and inner) and (inner == outer or f" {inner} " in f" {outer} ")


def _text_compatible(entry_text, target_claim, all_norms: list) -> bool:
    """Whether an entry's text is compatible with the claim its id points at (F2).

    The prompt asks the second reader to echo the claim text as given. Only equal or contained
    normalised text (token boundaries) is an echo: a paraphrase with a changed number, name or
    negation (`Alpha ran for 88 yards` vs `Alpha ran for 100 yards`) is incompatible and leaves the
    first verdict (fail-open, `second_reader_unavailable`). An entry that also matches another
    contested claim's text is ambiguous (a tie, e.g. `ran for 100 yards` for two near-identical
    claims) and is rejected too.
    """
    entry_norm = _claim_norm(entry_text)
    target_norm = _claim_norm(target_claim)
    if not entry_norm or not target_norm:
        return False
    if not (_norm_contains(entry_norm, target_norm) or _norm_contains(target_norm, entry_norm)):
        return False
    for other in all_norms:
        if not other or other == target_norm:
            continue
        if _norm_contains(entry_norm, other) or _norm_contains(other, entry_norm):
            return False
    return True


def _match_second(contested: list, answer: dict) -> dict:
    """Match each contested claim index to the second reader's entry by id + compatible text (F2).

    Returns ``{pos: {"entry": entry, "verdict": normalized}}`` or ``{pos: {"error": reason}}``.
    Entry ids are 1-based against the prompt's numbered claims; the position fallback is gone.
    """
    entries = [c for c in (answer or {}).get("claims") or [] if isinstance(c, dict)]
    by_id: dict[str, list] = {}
    for entry in entries:
        cid = _claim_id(entry.get("id"))
        if cid is not None:
            by_id.setdefault(cid, []).append(entry)
    norms = [_claim_norm(c.get("claim")) for c in contested]
    matched: dict = {}
    for pos, claim in enumerate(contested):
        group = by_id.get(str(pos + 1)) or []
        if not group:
            matched[pos] = {"error": "missing"}
            continue
        verdicts = [_clean_second_verdict(entry.get("verdict")) for entry in group]
        if len(group) > 1 and len(set(verdicts)) > 1:
            matched[pos] = {"error": "conflict"}
            continue
        verdict = verdicts[0]
        if verdict is None:
            matched[pos] = {"error": "unreadable"}
            continue
        if not all(_text_compatible(entry.get("claim"), claim.get("claim"), norms)
                   for entry in group):
            matched[pos] = {"error": "incompatible"}
            continue
        matched[pos] = {"entry": group[0], "verdict": verdict}
    return matched


# ---------------------------------------------------------------------------------- agreement check

def agreement_enabled(value: str | None = None) -> bool:
    raw = os.environ.get(AGREEMENT_ENV, "") if value is None else value
    return str(raw or "").strip().lower() in ("1", "on", "true", "yes")


def resolve_second_model(model: str | None = None, second_model: str | None = None) -> str:
    if second_model:
        return second_model
    explicit = os.environ.get(SECOND_MODEL_ENV)
    if explicit:
        return explicit
    return fact_gate.resolve_model(model)


def _apply_agreement(first_result: dict, text: str, evidence: str, resolved_model: str,
                     require_agreement: bool = True, second_client=None, second_model=None,
                     second_session=None, preserve_counts: bool = False) -> dict:
    """Annotate a first-reader result with certificates, agreement and the evidence ledger."""
    shown, _cut, _missing = fact_gate.window_evidence_detail(evidence)
    index = EvidenceIndex(shown)
    hard_matchers = deterministic_claim_matchers(first_result)
    claims = [dict(c) for c in (first_result.get("claims") or []) if isinstance(c, dict)]
    hard_flags = [_is_hard(c, hard_matchers) for c in claims]
    contested_indices = [i for i, c in enumerate(claims)
                         if str(c.get("verdict") or "").strip().upper() == "CONTRADICTED"
                         and not hard_flags[i]]
    stats = {"calls": 0, "prompt_chars": 0, "answer_chars": 0}
    second_model_resolved = resolve_second_model(resolved_model, second_model)
    outcomes: dict[int, dict] = {}
    call_unavailable = False
    answer = None
    matched: dict = {}
    if require_agreement and contested_indices:
        contested = [claims[i] for i in contested_indices]
        client2 = second_client
        try:
            if client2 is None and second_session is not None:
                client2 = second_session.client(second_model_resolved)
            if client2 is None and second_client is None and second_session is None:
                client2, _error = fact_gate.client_for_model(second_model_resolved)
        except Exception:
            client2 = None
        if client2 is None:
            call_unavailable = True
        else:
            prompt = second_reader_prompt(evidence, contested)
            truncated = bool(first_result.get("truncated")
                             or (first_result.get("truncation") or {}).get("truncated"))
            try:
                answer = judge_second(client2, second_model_resolved, prompt,
                                      truncated=truncated,
                                      per_game_keys=fact_gate.per_game_keys(evidence),
                                      stats=stats)
            except Exception:
                answer = None
                call_unavailable = True
            if not call_unavailable:
                if not isinstance(answer, dict) or not isinstance(answer.get("claims"), list):
                    call_unavailable = True
                else:
                    matched = _match_second(contested, answer)
    agreed = disagreed = downgraded = unavailable_claims = 0
    for pos, i in enumerate(contested_indices):
        rule, agreed_flag, reader2 = "second_reader_unavailable", None, None
        if not call_unavailable:
            result_entry = matched.get(pos)
            if isinstance(result_entry, dict) and "error" not in result_entry:
                entry = result_entry.get("entry") if "entry" in result_entry else result_entry
                raw_verdict = (result_entry.get("verdict") if "entry" in result_entry
                               else _clean_second_verdict(entry.get("verdict")))
                verdict2 = _clean_second_verdict(raw_verdict) if raw_verdict else None
                if verdict2 is not None:
                    reader2 = {
                        "model": second_model_resolved,
                        "verdict": verdict2,
                        "evidence": str(entry.get("evidence") or "").strip(),
                        "check_type": str(entry.get("check_type") or "").strip() or None,
                    }
                    if verdict2 == "CONTRADICTED":
                        rule, agreed_flag = "two_reader_agree", True
                        agreed += 1
                    else:
                        rule, agreed_flag = "two_reader_no_agreement", False
                        disagreed += 1
                        downgraded += 1
                        claims[i]["checker_verdict"] = str(claims[i].get("verdict") or "CONTRADICTED")
                        claims[i]["verdict"] = "UNSUPPORTED"
                        claims[i]["guard"] = "two_reader_disagreement"
                        claims[i]["agreement"] = False
                        claims[i]["reader2_verdict"] = verdict2
                        claims[i]["ledger_rule"] = rule
        if rule == "second_reader_unavailable":
            unavailable_claims += 1
        led = {"rule": rule, "agreed": agreed_flag, "reader2": reader2}
        outcomes[i] = led
        if agreed_flag is not None:
            claims[i]["agreement"] = agreed_flag
    # Certificates are built after agreement so verdict/guard/hard reflect the final decision.
    certificates = []
    for i, claim in enumerate(claims):
        cert = build_certificate(claim, index, deterministic=hard_flags[i])
        certificates.append(cert)
        claim["certificate"] = cert
        claim["check_type"] = cert["check_type"]
        claim["hard"] = bool(hard_flags[i])
        if i in outcomes and "rule" in outcomes[i] and str(claim.get("verdict") or "").upper() == "CONTRADICTED":
            claim["ledger_rule"] = outcomes[i]["rule"]
    # Evidence ledger: every claim the first reader flagged CONTRADICTED (or the per-game guard left
    # as UNSUPPORTED with checker_verdict CONTRADICTED), with both readers and the code rule.
    ledger = []
    for i, claim in enumerate(claims):
        first_verdict = str(claim.get("checker_verdict") or "").strip().upper()
        flagged = (str(claim.get("verdict") or "").strip().upper() == "CONTRADICTED"
                   or first_verdict == "CONTRADICTED")
        if not flagged:
            continue
        if hard_flags[i]:
            outcome = {"rule": "deterministic_hard", "agreed": True, "reader2": None}
        elif i in outcomes:
            outcome = outcomes[i]
        elif claim.get("guard") == "per_game":
            outcome = {"rule": "per_game_guard", "agreed": True, "reader2": None}
        else:
            outcome = ({"rule": "single_reader", "agreed": None, "reader2": None}
                       if not require_agreement else
                       {"rule": "two_reader_agree", "agreed": True, "reader2": None})
        cert = certificates[i]
        claim["ledger_rule"] = outcome["rule"]
        ledger.append({
            "claim": claim.get("claim"),
            "final_verdict": str(claim.get("verdict") or "").strip().upper(),
            "first_verdict": str(claim.get("checker_verdict") or "CONTRADICTED").strip().upper(),
            "hard": bool(hard_flags[i]),
            "code_rule": outcome["rule"],
            "agreed": outcome["agreed"],
            "reader1": {
                "model": resolved_model,
                "verdict": "CONTRADICTED",
                "evidence": str(claim.get("evidence") or "").strip(),
                "span_verified": bool(cert.get("span_verified")),
                "check_type": cert.get("check_type"),
            },
            "reader2": outcome.get("reader2"),
            "certificate_index": i,
            "check_type": cert.get("check_type"),
            "span_verified": bool(cert.get("span_verified")),
        })
    if preserve_counts:
        counts = dict((first_result or {}).get("counts") or fact_gate.count_claims(claims))
        ok = (bool(first_result.get("ok")) if "ok" in (first_result or {})
              else counts.get("CONTRADICTED", 0) == 0)
    else:
        counts = fact_gate.count_claims(claims)
        ok = counts["CONTRADICTED"] == 0
    try:
        prompt, detail = fact_gate.render_prompt_detail(text, evidence)
        first_prompt_chars = len(prompt)
    except Exception:
        detail, first_prompt_chars = {}, 0
    agreement = {
        "enabled": bool(require_agreement),
        "mode": "two_reader" if require_agreement else "single_reader",
        "first_model": resolved_model,
        "second_model": second_model_resolved if require_agreement else None,
        "contested": len(contested_indices) if require_agreement else 0,
        "hard": sum(
            1 for i, c in enumerate(claims)
            if hard_flags[i] and (str(c.get("verdict") or "").upper() == "CONTRADICTED"
                                  or str(c.get("checker_verdict") or "").upper() == "CONTRADICTED")),
        "agreed": agreed,
        "disagreed": disagreed,
        "downgraded": downgraded,
        "unavailable": unavailable_claims,
        "second_reader_calls": int(stats.get("calls") or 0),
        "second_reader_prompt_chars": int(stats.get("prompt_chars") or 0),
        "second_reader_answer_chars": int(stats.get("answer_chars") or 0),
        "est_second_reader_prompt_tokens": max(0, int(stats.get("prompt_chars") or 0) // 4),
        "est_second_reader_answer_tokens": max(0, int(stats.get("answer_chars") or 0) // 4),
        "first_prompt_chars": first_prompt_chars,
        "est_first_prompt_tokens": max(0, first_prompt_chars // 4),
        "extra_call_triggered": bool(require_agreement and contested_indices),
        "ledger_rules": {rule: sum(1 for item in ledger if item["code_rule"] == rule)
                         for rule in sorted({item["code_rule"] for item in ledger})},
    }
    out = dict(first_result)
    out.update({
        "claims": claims,
        "counts": counts,
        "ok": ok,
        "certificates": certificates,
        "evidence_ledger": ledger,
        "agreement": agreement,
    })
    if detail:
        out.setdefault("truncation", detail)
    return out


class _DispatcherGate:
    """Facade used only inside `SwarmDispatcher._apply_fact_gate` (F4 dispatcher seam).

    Exposes the real `fact_gate` module's attributes except `.check`, which goes through
    `maybe_check` so the flag-off path is `fact_gate.check` unchanged and the flag-on path runs the
    two-reader agreement.
    """

    def check(self, text: str, evidence: str, **kwargs) -> dict:
        return maybe_check(text, evidence, **kwargs)

    def __getattr__(self, name):
        return getattr(fact_gate, name)


def dispatcher_gate() -> _DispatcherGate:
    return _DispatcherGate()


def check(text: str, evidence: str, model: str | None = None, client=None,
          grounding: bool = True, strict_named=None, session=None,
          second_client=None, second_model: str | None = None, second_session=None,
          require_agreement: bool = True, ledger_quotes=None, ledger_only: bool = False,
          partial: bool = False) -> dict:
    """Two-reader fact gate: `fact_gate.check()` plus agreement, ledger and certificates.

    Never raises. Same result keys as `fact_gate.check()` (so `_apply_fact_gate`'s rewrite flow can
    consume it unchanged) plus additive `certificates`, `evidence_ledger` and `agreement`.
    `require_agreement=False` runs the single reader but still emits certificates/ledger (offline
    replay of stored payloads). A skipped first reader returns the skipped shape unchanged.
    """
    resolved = fact_gate.resolve_model(model)
    if second_client is None and second_session is None:
        # N1: the re-check's reader 2 shares the CheckerSession (it caches a client per model), so
        # the draft/re-check second-reader calls keep the shared Go session and prefix cache.
        second_session = session
    gate_kwargs = {"ledger_quotes": ledger_quotes, "ledger_only": ledger_only}
    if partial:
        gate_kwargs["partial"] = True
    first = fact_gate.check(text, evidence, model=model, client=client, grounding=grounding,
                            strict_named=strict_named, session=session, **gate_kwargs)
    if first.get("skipped"):
        return first
    try:
        return _apply_agreement(first, text, evidence, resolved,
                                require_agreement=require_agreement,
                                second_client=second_client, second_model=second_model,
                                second_session=second_session)
    except Exception:
        # Certificate/agreement annotation is additive: a failure keeps the first-reader result.
        out = dict(first)
        out.setdefault("agreement", {"enabled": bool(require_agreement),
                                     "error": "agreement_failed_fail_open"})
        return out


def maybe_check(text: str, evidence: str, **kwargs) -> dict:
    """Production seam: unchanged `fact_gate.check` unless `FACT_GATE_TWO_READER` is on."""
    if not agreement_enabled():
        call_kwargs = {k: v for k, v in kwargs.items()
                       if k in ("model", "client", "grounding", "strict_named", "session",
                                "ledger_quotes", "ledger_only", "partial")}
        return fact_gate.check(text, evidence, **call_kwargs)
    return check(text, evidence, **kwargs)


def certify_result(result: dict, evidence: str) -> dict:
    """Annotate an existing gate result (e.g. a stored payload) with certificates and a ledger.

    Single-reader mode: verdicts and counts are never changed. A verdict-less claim list is the
    dispatcher's stored shape (only CONTRADICTED claims are stored), so those claims are treated as
    CONTRADICTED for the certificates/ledger while the input counts and ok are preserved (F5).
    Never raises.
    """
    if not isinstance(result, dict) or "claims" not in result:
        return result
    try:
        prepared = dict(result)
        claims = []
        for claim in result.get("claims") or []:
            if isinstance(claim, dict):
                item = dict(claim)
                if not str(item.get("verdict") or "").strip():
                    item["verdict"] = "CONTRADICTED"
                claims.append(item)
            else:
                claims.append(claim)
        prepared["claims"] = claims
        return _apply_agreement(prepared, "", evidence,
                                str(result.get("model") or ""),
                                require_agreement=False, preserve_counts=True)
    except Exception:
        return result


def payload_extras(result: dict) -> dict:
    """The additive payload fields the dispatcher stores for the check that produced the text."""
    return {
        "certificates": list((result or {}).get("certificates") or []),
        "evidence_ledger": list((result or {}).get("evidence_ledger") or []),
        "agreement": dict((result or {}).get("agreement") or {}),
    }
