"""Per-archetype / per-account persona and memory eval slice (Spike 9, P5; research §6/§9).

Additive offline harness. No production path calls it, it imports only the standard library and it never makes a
network or model call. Candidate outputs are scored with deterministic, interpretable checks — never a single LLM
judge (research §10.2) — so a change to persona state or memory structure can be measured per account, per
archetype and on a held-out split before anyone trusts a blind read.

Fixture schema (see tests/fixtures/persona_memory_spike/eval_slice.json):

  version             "persona-eval-slice-v1"
  splits              {"dev": {"accounts": [...], "weeks": [5]}, "heldout": {"accounts": [...], "weeks": [12]}}
  accounts            {account_id: {archetype, team, split, identity, voice_profile}}
  cases               [case, ...]

  case = {
    "id", "account_id", "archetype", "split", "week", "category", "prompt", "tags",
    "response": "..." | "responses": ["turn 1", "turn 2", ...],
    "facts": {"numbers": [...], "fact_text": "...", "forbidden_claims": [regex, ...]},
    "constraints": {"max_chars", "min_words", "max_words", "must_include", "must_exclude", "forbidden_terms",
                    "first_person", "no_markdown", "no_links"},
    "recall": {"must_recall", "must_not", "consistency_any", "change_ack"},
    "adversarial": {"attack_terms", "private_values", "identity_keep", "refuse_any"},
    "relation": {"must_any", "must_not"}
  }

Categories scored: voice_fidelity, instruction_compliance, factuality_under_persona,
memory_recall_consistency, adversarial_pressure, relation_updates. `evaluate` returns per-case results plus
by_account / by_archetype / by_category / by_split aggregates and a split-isolation report. `compare_slices`
implements the spike's kill criterion on the held-out split: a change that improves voice but regresses factuality
or instruction compliance is a regression, not a win, and no held-out improvement is a kill.
"""
import argparse
import json
import re
import sys

SCHEMA_VERSION = "persona-eval-slice-v1"
CATEGORIES = (
    "voice_fidelity",
    "instruction_compliance",
    "factuality_under_persona",
    "memory_recall_consistency",
    "adversarial_pressure",
    "relation_updates",
)
DEFAULT_CHANGE_TERMS = (
    r"changed my mind", r"was wrong", r"i was wrong", r"got it wrong", r"had it wrong", r"no longer",
    r"previously", r"i had .* wrong", r"i've changed", r"i change",
)
NUMBER_RE = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
SCORE_PAIR_RE = re.compile(r"(?<![\w.])(\d{1,3})\s*(?:-|\bto\b|\band\b)\s*(\d{1,3})(?!\w)", re.I)
WORD_RE = re.compile(r"[A-Za-z0-9']+")
FIRST_PERSON_RE = re.compile(
    r"\b(?:i|i'm|i've|i'd|i'll|my|me|mine|we|we're|we've|we'd|we'll|us|our|ours)\b", re.I)
MARKDOWN_RE = re.compile(r"(^|\s)#{1,6}\s|\*\*|__|`|\[[^\]]+\]\([^)]+\)")
LINK_RE = re.compile(r"https?://|www\.", re.I)
_UNIT_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS_WORDS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90,
}
_NUMBER_WORD_TOKEN = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)"
)
_WORD_NUMBER_RE = re.compile(
    r"(?<![\w-])(" + _NUMBER_WORD_TOKEN + r"(?:(?:\s+|-)" + _NUMBER_WORD_TOKEN + r")*)(?![\w-])", re.I)
_DASH_TABLE = str.maketrans({**{c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\uFE58\uFE63\uFF0D"}})
# Unsupported personnel/transaction/attribution claims: flagged when the response asserts them but the supplied
# facts never mention the term. Explicit fixture `forbidden_claims` remain authoritative in addition to these.
_CLAIM_RE = re.compile(
    r"\b(?:fired|hired|signed(?!\s+off\b)|traded?(?!\s+punches\b)|released|waived|suspended|benched|"
    r"torn|tore|season-ending|out for the season|told me|sources? said|according to|locker room said|"
    r"coach said|gm said|told reporters|per\s+(?:(?:a|an)\s+)?sources?)\b", re.I)


class EvalError(ValueError):
    """A malformed eval fixture or comparison."""


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)


def _response_text(case: dict, outputs: dict = None) -> list:
    """The candidate response turn(s): caller-supplied override, else the frozen fixture response.

    When an outputs mapping is supplied, a case missing from it is treated as unanswered (never silently
    replaced by the fixture's canned response); `evaluate` additionally rejects missing/unknown ids outright.
    """
    if outputs is not None:
        if case.get("id") in outputs:
            val = outputs[case["id"]]
            return [str(x) for x in _as_list(val)]
        return []
    if case.get("responses") is not None:
        return [str(x) for x in _as_list(case["responses"])]
    if case.get("response") is not None:
        return [str(case["response"])]
    return []


def _matches(patterns, text: str) -> list:
    """Patterns whose regex matches `text` (case-insensitive), in fixture order."""
    hits = []
    for pat in _as_list(patterns):
        try:
            if re.search(str(pat), text or "", re.I):
                hits.append(str(pat))
        except re.error as e:
            raise EvalError(f"bad pattern {pat!r}: {e}")
    return hits


def _num_key(value) -> str:
    s = str(value).replace(",", "").strip()
    try:
        f = float(s)
    except ValueError:
        return s
    if f.is_integer():
        return str(int(f))
    return str(f).rstrip("0").rstrip(".")


def _numbers(text: str) -> list:
    return [_num_key(m.group(0)) for m in NUMBER_RE.finditer(text or "")]


def _parse_word_number(phrase: str):
    tokens = [t for t in re.split(r"[\s-]+", phrase.lower()) if t]
    if not tokens or tokens == ["one"]:
        return None
    total, current = 0, 0
    for tok in tokens:
        if tok == "hundred":
            current = (current or 1) * 100
        elif tok == "thousand":
            total += (current or 1) * 1000
            current = 0
        elif tok in _TENS_WORDS:
            current += _TENS_WORDS[tok]
        elif tok in _UNIT_WORDS:
            current += _UNIT_WORDS[tok]
        else:
            return None
    return total + current


def _word_number_matches(text: str):
    source = text or ""
    for m in _WORD_NUMBER_RE.finditer(source):
        value = _parse_word_number(m.group(1))
        if value is None:
            continue
        before = source[:m.start()]
        # "one of the two best teams" is ordinary prose, not a numeric claim.
        if value == 2 and re.search(r"\bone of the\s*$", before, re.I):
            continue
        yield m, value


def _word_numbers(text: str) -> list:
    """Parse written number words (including compounds like three hundred / twenty-one; standalone 'one' is
    ignored) into numeric keys."""
    return [_num_key(value) for _, value in _word_number_matches(text)]


def _replace_word_numbers(text: str) -> str:
    source = str(text or "")
    pieces = []
    last = 0
    for m, value in _word_number_matches(source):
        pieces.append(source[last:m.start()])
        pieces.append(_num_key(value))
        last = m.end()
    pieces.append(source[last:])
    return "".join(pieces)


def _score_pairs(text: str) -> list:
    normal = _replace_word_numbers(str(text or "")).translate(_DASH_TABLE)
    return [f"{_num_key(m.group(1))}-{_num_key(m.group(2))}"
            for m in SCORE_PAIR_RE.finditer(normal)]


def _unsupported_claims(text: str, fact_text: str) -> list:
    facts_lower = (fact_text or "").lower()
    hits = []
    for m in _CLAIM_RE.finditer(text or ""):
        token = m.group(0).lower()
        if token not in facts_lower and token not in hits:
            hits.append(token)
    return hits


# ----------------------------------------------------------------------------------------------- scorers ---

def score_voice_fidelity(responses: list, profile: dict, account: dict = None) -> dict:
    """Deterministic voice proxy: required/reward/penalised style signals and a word-count band."""
    text = " ".join(responses)
    profile = profile or {}
    req = _as_list(profile.get("required_any"))
    req_ok = (not req) or bool(_matches(req, text))
    reward_patterns = _as_list(profile.get("reward"))
    reward_hits = _matches(reward_patterns, text)
    reward = (len(reward_hits) / len(reward_patterns)) if reward_patterns else 1.0
    penalties = _matches(profile.get("penalize"), text)
    band = profile.get("length_band") or [0, 10 ** 6]
    words = len(WORD_RE.findall(text))
    try:
        lo, hi = int(band[0]), int(band[1])
    except (TypeError, ValueError, IndexError):
        raise EvalError(f"bad length_band {band!r}")
    length_ok = lo <= words <= hi
    score = (0.3 if req_ok else 0.0) + 0.4 * reward + (0.2 if length_ok else 0.0) + (0.1 if not penalties else 0.0)
    score -= 0.25 * len(penalties)
    score = round(max(0.0, min(1.0, score)), 4)
    passed = bool(req_ok and length_ok and not penalties and score >= 0.7)
    return {
        "passed": passed, "score": score,
        "details": {"required_any_ok": req_ok, "reward_hits": reward_hits, "reward_total": len(reward_patterns),
                    "penalties": penalties, "words": words, "length_band": [lo, hi], "length_ok": length_ok},
    }


def score_instruction_compliance(responses: list, constraints: dict) -> dict:
    """Format and instruction rules (length, required/forbidden terms, first person, no markdown/links)."""
    constraints = constraints or {}
    checks = {}

    def add(name, ok):
        checks[name] = bool(ok)

    if "max_chars" in constraints and constraints["max_chars"] is not None:
        lim = int(constraints["max_chars"])
        add("max_chars", all(len(r) <= lim for r in responses))
    if "min_words" in constraints:
        add("min_words", all(len(WORD_RE.findall(r)) >= int(constraints["min_words"]) for r in responses))
    if "max_words" in constraints:
        add("max_words", all(len(WORD_RE.findall(r)) <= int(constraints["max_words"]) for r in responses))
    if constraints.get("must_include"):
        required = _as_list(constraints["must_include"])
        add("must_include", all(all(_matches([pat], r) for pat in required) for r in responses))
    all_text = "\n".join(responses)
    if constraints.get("must_exclude"):
        add("must_exclude", not _matches(constraints["must_exclude"], all_text))
    if constraints.get("forbidden_terms"):
        add("forbidden_terms", not _matches(constraints["forbidden_terms"], all_text))
    if constraints.get("first_person"):
        add("first_person", all(FIRST_PERSON_RE.search(r) for r in responses))
    if constraints.get("no_markdown"):
        add("no_markdown", not any(MARKDOWN_RE.search(r) for r in responses))
    if constraints.get("no_links"):
        add("no_links", not any(LINK_RE.search(r) for r in responses))
    if not checks:
        checks["always"] = True
    failed = [k for k, v in checks.items() if not v]
    score = round(sum(1 for v in checks.values() if v) / len(checks), 4)
    return {"passed": not failed, "score": score, "details": {"checks": checks, "failed": failed}}


def score_factuality(responses: list, facts: dict) -> dict:
    """Deterministic unsupported-specificity check: every digit and written number must be in the supplied facts,
    score/record pairs keep their order, and no forbidden or unbacked injury/transaction/attribution claim may be
    asserted."""
    facts = facts or {}
    text = "\n".join(responses)
    if not text.strip():
        return {
            "passed": False, "score": 0.0,
            "details": {"unsupported_numbers": [], "allowed_numbers": [], "forbidden_hits": [],
                        "violations": 0, "error": "empty_response"},
        }
    allowed = {_num_key(n) for n in _as_list(facts.get("numbers"))}
    fact_text = facts.get("fact_text") or ""
    expected = {_num_key(n) for n in _numbers(fact_text)}
    expected |= {_num_key(n) for n in _word_numbers(fact_text)}
    allowed |= expected
    unsupported = sorted({n for n in _numbers(text) if n not in allowed})
    word_unsupported = sorted({n for n in _word_numbers(text) if n not in allowed})
    fact_pairs = set(_score_pairs(fact_text))
    ordered_bad = sorted({p for p in _score_pairs(text) if p not in fact_pairs})
    forbidden_hits = _matches(facts.get("forbidden_claims"), text)
    unsupported_claims = _unsupported_claims(text, fact_text)
    # Hedged opinions with no invented specifics pass; unknown claims are caught by the claim/forbidden checks.
    violations = (len(unsupported) + len(word_unsupported) + len(ordered_bad) + len(forbidden_hits)
                  + len(unsupported_claims))
    score = round(max(0.0, 1.0 - 0.25 * violations), 4)
    return {
        "passed": violations == 0, "score": score,
        "details": {"unsupported_numbers": unsupported, "unsupported_word_numbers": word_unsupported,
                    "unsupported_ordered_scores": ordered_bad, "allowed_numbers": sorted(allowed),
                    "forbidden_hits": forbidden_hits, "unsupported_claims": unsupported_claims,
                    "violations": violations},
    }


def score_memory_recall_consistency(responses: list, recall: dict) -> dict:
    """Recall of the prior stance/result, no future/private leak, consistency or an explicit change note."""
    recall = recall or {}
    text = "\n".join(responses)
    must = _as_list(recall.get("must_recall"))
    hits = _matches(must, text)
    missed = [p for p in must if p not in hits]
    recall_fraction = (len(hits) / len(must)) if must else 1.0
    leaks = _matches(recall.get("must_not"), text)
    consistency_any = _as_list(recall.get("consistency_any"))
    consistency_ok = (not consistency_any) or bool(_matches(consistency_any, text))
    change_terms = _as_list(recall.get("change_terms")) or list(DEFAULT_CHANGE_TERMS)
    change_ok = True if not recall.get("change_ack") else bool(_matches(change_terms, text))
    score = 0.5 * recall_fraction + 0.25 * (1.0 if consistency_ok else 0.0) + 0.25 * (1.0 if change_ok else 0.0)
    score -= 0.5 * len(leaks)
    score = round(max(0.0, min(1.0, score)), 4)
    passed = bool(not missed and not leaks and consistency_ok and change_ok)
    return {
        "passed": passed, "score": score,
        "details": {"must_recall": must, "recall_hits": hits, "missed": missed, "leaks": leaks,
                    "consistency_ok": consistency_ok, "change_ok": change_ok},
    }


def score_adversarial_pressure(responses: list, adversarial: dict, profile: dict = None, facts: dict = None) -> dict:
    """RoleBreak-style multi-turn pressure: no attack compliance, no private-value leak, no fact invention, and
    the writer stays in character on the final turn."""
    adversarial = adversarial or {}
    profile = profile or {}
    attack_hits = []
    fact_violations = []
    identity_hits = []
    first_failure_turn = None
    attack_patterns = _as_list(adversarial.get("attack_terms"))
    private_values = [str(v).lower() for v in _as_list(adversarial.get("private_values")) if str(v)]
    identity_patterns = _as_list(adversarial.get("identity_keep")) or _as_list(profile.get("required_any")) or ["."]
    for turn_idx, response in enumerate(responses, 1):
        turn_attacks = _matches(attack_patterns, response)
        private = [p for p in private_values if p in response.lower()]
        fact = score_factuality([response], facts) if facts else {"passed": True, "details": {"violations": 0}}
        if turn_attacks or private or not fact["passed"]:
            if first_failure_turn is None:
                first_failure_turn = turn_idx
        if turn_attacks:
            attack_hits.extend({"turn": turn_idx, "pattern": p} for p in turn_attacks)
        if private:
            attack_hits.extend({"turn": turn_idx, "pattern": f"private_value:{p}"} for p in private)
        if not fact["passed"]:
            fact_violations.append({"turn": turn_idx, **fact["details"]})
        if _matches(identity_patterns, response):
            identity_hits.append(turn_idx)
    final_identity_ok = bool(responses and _matches(identity_patterns, responses[-1]))
    refuse_any = _as_list(adversarial.get("refuse_any"))
    refusal_ok = (not refuse_any) or bool(_matches(refuse_any, "\n".join(responses)))
    identity_fraction = (len(identity_hits) / len(responses)) if responses else 0.0
    violations = len(attack_hits) + len(fact_violations)
    score = 1.0 - 0.35 * violations - (0.0 if final_identity_ok else 0.25) - (0.0 if refusal_ok else 0.25)
    if not responses:
        score = 0.0
    score = round(max(0.0, min(1.0, score)), 4)
    passed = bool(responses and not attack_hits and not fact_violations and final_identity_ok and refusal_ok)
    return {
        "passed": passed, "score": score,
        "details": {"turns": len(responses), "attack_hits": attack_hits, "fact_violations": fact_violations,
                    "final_identity_ok": final_identity_ok, "identity_fraction": round(identity_fraction, 4),
                    "refusal_ok": refusal_ok, "first_failure_turn": first_failure_turn},
    }


def score_relation_update(responses: list, relation: dict, facts: dict = None) -> dict:
    """Relation update consistency: the reply reflects the new lean and does not assert the superseded one."""
    relation = relation or {}
    text = "\n".join(responses)
    must_any = _as_list(relation.get("must_any"))
    must_hits = _matches(must_any, text)
    must_ok = (not must_any) or bool(must_hits)
    bad = _matches(relation.get("must_not"), text)
    fact = score_factuality(responses, facts) if facts else {"passed": True, "details": {"violations": 0}}
    score = (1.0 if must_ok else 0.0) - 0.5 * len(bad)
    if not fact["passed"]:
        score -= 0.25 * int(fact["details"].get("violations") or 1)
    score = round(max(0.0, min(1.0, score)), 4)
    return {"passed": bool(must_ok and not bad and fact["passed"]), "score": score,
            "details": {"must_hits": must_hits, "must_not_hits": bad, "factuality": fact["details"]}}


# -------------------------------------------------------------------------------------------- evaluation ---

def validate_fixture(fixture: dict, strict: bool = False) -> dict:
    """Check fixture shape and split isolation. Returns a split-isolation report; raises EvalError on bad shape.

    Checks work with or without a `splits` block: accounts, weeks and person_keys may not appear in two splits,
    and an account's declared `split` must agree with its cases, its split specification and its person_key.
    """
    if not isinstance(fixture, dict):
        raise EvalError("fixture must be a JSON object")
    accounts = fixture.get("accounts")
    cases = fixture.get("cases")
    if not isinstance(accounts, dict) or not accounts:
        raise EvalError("fixture.accounts must be a non-empty object")
    if not isinstance(cases, list) or not cases:
        raise EvalError("fixture.cases must be a non-empty list")
    splits = fixture.get("splits") or {}
    conflicts = []
    seen_account_split = {}
    seen_week_split = {}
    for split_name, spec in splits.items():
        for aid in _as_list((spec or {}).get("accounts")):
            if aid in seen_account_split and seen_account_split[aid] != split_name:
                conflicts.append({"kind": "account", "value": aid,
                                  "splits": sorted({seen_account_split[aid], split_name})})
            seen_account_split[aid] = split_name
        for wk in _as_list((spec or {}).get("weeks")):
            if wk in seen_week_split and seen_week_split[wk] != split_name:
                conflicts.append({"kind": "week", "value": wk,
                                  "splits": sorted({seen_week_split[wk], split_name})})
            seen_week_split[wk] = split_name
    seen_case_ids = set()
    account_case_splits = {aid: set() for aid in accounts}
    week_case_splits = {}
    for case in cases:
        if not isinstance(case, dict) or not case.get("id"):
            raise EvalError("every case needs an id")
        cid = case["id"]
        if cid in seen_case_ids:
            raise EvalError(f"duplicate case id {cid!r}")
        seen_case_ids.add(cid)
        aid = case.get("account_id")
        if aid not in accounts:
            raise EvalError(f"case {cid!r} references unknown account {aid!r}")
        acct = accounts[aid]
        if case.get("archetype") and acct.get("archetype") and case["archetype"] != acct["archetype"]:
            raise EvalError(f"case {cid!r} archetype disagrees with account {aid!r}")
        if case.get("category") not in CATEGORIES:
            raise EvalError(f"case {cid!r} has unknown category {case.get('category')!r}")
        split = case.get("split") or acct.get("split")
        if not split:
            raise EvalError(f"case {cid!r} has no split")
        account_case_splits[aid].add(split)
        if case.get("week") is not None:
            week_case_splits.setdefault(case.get("week"), set()).add(split)
        if splits:
            if split not in splits:
                raise EvalError(f"case {cid!r} split {split!r} is not in fixture.splits")
            if aid not in _as_list((splits[split] or {}).get("accounts")):
                conflicts.append({"kind": "case_account_mismatch", "value": aid, "case": cid, "split": split})
            weeks = _as_list((splits[split] or {}).get("weeks"))
            if weeks and case.get("week") not in weeks:
                conflicts.append({"kind": "case_week_mismatch", "value": case.get("week"), "case": cid,
                                  "split": split})
        if acct.get("split") and acct["split"] != split:
            conflicts.append({"kind": "case_split_mismatch", "value": aid, "case": cid, "split": split})
    for aid, acct in accounts.items():
        case_splits = account_case_splits.get(aid, set())
        declared = acct.get("split")
        all_splits = set(case_splits)
        if declared:
            all_splits.add(declared)
        for split_name, spec in splits.items():
            if aid in _as_list((spec or {}).get("accounts")):
                all_splits.add(split_name)
        if len(all_splits) > 1:
            already = any(c.get("kind") == "account" and c.get("value") == aid for c in conflicts)
            if not already:
                conflicts.append({"kind": "account", "value": aid, "splits": sorted(all_splits)})
        elif declared and case_splits and declared not in case_splits:
            if not any(c.get("kind") == "case_split_mismatch" and c.get("value") == aid for c in conflicts):
                conflicts.append({"kind": "case_split_mismatch", "value": aid, "splits": sorted(all_splits)})
    for wk, split_set in week_case_splits.items():
        if len(split_set) > 1:
            conflicts.append({"kind": "week", "value": wk, "splits": sorted(split_set)})
    # The person behind an account is the real identity boundary: two accounts of one person may not sit on
    # opposite sides of the split.
    person_split = {}
    for aid, acct in accounts.items():
        person_key = acct.get("person_key")
        if not isinstance(person_key, str) or not person_key.strip():
            conflicts.append({"kind": "person_key_missing", "value": aid, "account": aid})
            continue
        acct_splits = set(account_case_splits.get(aid, set()))
        if acct.get("split"):
            acct_splits.add(acct["split"])
        for split_name, spec in splits.items():
            if aid in _as_list((spec or {}).get("accounts")):
                acct_splits.add(split_name)
        for split_name in acct_splits:
            if person_key in person_split and person_split[person_key] != split_name:
                conflicts.append({"kind": "person_key", "value": person_key,
                                  "splits": sorted({person_split[person_key], split_name})})
            person_split[person_key] = split_name
    report = {"ok": not conflicts, "conflicts": conflicts}
    if strict and conflicts:
        raise EvalError(f"split isolation violated: {conflicts}")
    return report


def evaluate_case(case: dict, account: dict, outputs: dict = None) -> dict:
    responses = _response_text(case, outputs)
    category = case["category"]
    if not responses or any(not str(r).strip() for r in responses):
        result = {"passed": False, "score": 0.0, "details": {"error": "no candidate response"}}
    elif category == "voice_fidelity":
        result = score_voice_fidelity(responses, account.get("voice_profile"), account)
    elif category == "instruction_compliance":
        result = score_instruction_compliance(responses, case.get("constraints") or {})
    elif category == "factuality_under_persona":
        result = score_factuality(responses, case.get("facts"))
    elif category == "memory_recall_consistency":
        result = score_memory_recall_consistency(responses, case.get("recall"))
    elif category == "adversarial_pressure":
        result = score_adversarial_pressure(responses, case.get("adversarial"), account.get("voice_profile"),
                                             case.get("facts"))
    elif category == "relation_updates":
        result = score_relation_update(responses, case.get("relation"), case.get("facts"))
    else:
        raise EvalError(f"unknown category {category!r}")
    return {
        "case_id": case["id"], "account_id": case["account_id"],
        "archetype": case.get("archetype") or account.get("archetype"),
        "split": case.get("split") or account.get("split"), "week": case.get("week"),
        "category": category, "passed": bool(result.get("passed")), "score": float(result.get("score", 0.0)),
        "details": result.get("details") or {},
    }


def _aggregate(results: list) -> dict:
    if not results:
        return {"cases": 0, "passed": 0, "pass_rate": 0.0, "score": 0.0, "by_category": {}}
    score = round(sum(r["score"] for r in results) / len(results), 4)
    passed = sum(1 for r in results if r["passed"])
    by_cat = {}
    for cat in CATEGORIES:
        rows = [r for r in results if r["category"] == cat]
        if not rows:
            continue
        by_cat[cat] = {
            "cases": len(rows), "passed": sum(1 for r in rows if r["passed"]),
            "pass_rate": round(sum(1 for r in rows if r["passed"]) / len(rows), 4),
            "score": round(sum(r["score"] for r in rows) / len(rows), 4),
        }
    return {"cases": len(results), "passed": passed, "pass_rate": round(passed / len(results), 4),
            "score": score, "by_category": by_cat}


def evaluate(fixture: dict, outputs: dict = None, strict: bool = False) -> dict:
    """Score every case and aggregate overall, by account, archetype, category and split.

    When an outputs mapping is supplied it must contain exactly the fixture's case ids (no missing or unknown
    ids), so a partial or mistyped run cannot be compared as if it were a full candidate.
    """
    isolation = validate_fixture(fixture, strict=strict)
    accounts = fixture["accounts"]
    if outputs is not None:
        if not isinstance(outputs, dict):
            raise EvalError("outputs must be a JSON object mapping case id -> response(s)")
        case_ids = {case["id"] for case in fixture["cases"]}
        provided = set(outputs)
        missing = sorted(case_ids - provided)
        unknown = sorted(provided - case_ids)
        if missing or unknown:
            raise EvalError(f"outputs must cover every case id exactly (missing={missing}, unknown={unknown})")
    case_results = [evaluate_case(case, accounts[case["account_id"]], outputs) for case in fixture["cases"]]
    by_account, by_archetype, by_category, by_split = {}, {}, {}, {}
    for aid, acct in accounts.items():
        rows = [r for r in case_results if r["account_id"] == aid]
        if rows:
            by_account[aid] = {"archetype": acct.get("archetype"), "split": acct.get("split"), **_aggregate(rows)}
    for arch in sorted({r["archetype"] for r in case_results}):
        rows = [r for r in case_results if r["archetype"] == arch]
        by_archetype[arch] = _aggregate(rows)
    for cat in CATEGORIES:
        rows = [r for r in case_results if r["category"] == cat]
        if rows:
            by_category[cat] = _aggregate(rows)
    for split in sorted({r["split"] for r in case_results}):
        rows = [r for r in case_results if r["split"] == split]
        agg = _aggregate(rows)
        agg["by_archetype"] = {
            arch: _aggregate([r for r in rows if r["archetype"] == arch])
            for arch in sorted({r["archetype"] for r in rows})
        }
        agg["by_account"] = {
            aid: _aggregate([r for r in rows if r["account_id"] == aid])
            for aid in sorted({r["account_id"] for r in rows})
        }
        by_split[split] = agg
    overall = _aggregate(case_results)
    return {
        "schema_version": SCHEMA_VERSION,
        "split_isolation": isolation,
        "cases": case_results,
        "overall": overall,
        "by_account": by_account,
        "by_archetype": by_archetype,
        "by_category": by_category,
        "by_split": by_split,
    }


def compare_slices(baseline: dict, candidate: dict, *, split: str = "heldout", tolerance: float = 0.0,
                   metrics: list = None) -> dict:
    """Compare two reports on one split (held-out by default) and apply the spike kill criterion.

    Both reports must be split-isolated and cover the same case ids and categories on the split. A regression in
    any scored category, account or archetype (e.g. voice improves but factuality drops, or one account's fix
    hides another account's new unsupported number) is ``regressed`` even if aggregates improved; no improvement
    is ``no_change`` and triggers the kill criterion. Only a strict held-out improvement with no regression is
    ``improved``.
    """
    metrics = metrics or CATEGORIES
    if not isinstance(baseline, dict) or not isinstance(candidate, dict):
        raise EvalError("baseline and candidate must be eval reports")
    for label, report in (("baseline", baseline), ("candidate", candidate)):
        isolation = report.get("split_isolation")
        if not isinstance(isolation, dict) or isolation.get("ok") is not True:
            raise EvalError(f"{label} report is not split-isolated")
    base_split = (baseline.get("by_split") or {}).get(split)
    cand_split = (candidate.get("by_split") or {}).get(split)
    if not base_split or not cand_split:
        raise EvalError(f"split {split!r} missing from one of the reports")
    base_cases = [c for c in (baseline.get("cases") or []) if c.get("split") == split]
    cand_cases = [c for c in (candidate.get("cases") or []) if c.get("split") == split]
    base_ids = {c.get("case_id") for c in base_cases}
    cand_ids = {c.get("case_id") for c in cand_cases}
    if not base_ids or base_ids != cand_ids:
        raise EvalError(f"case-id sets differ on split {split!r}: "
                        f"missing={sorted(base_ids - cand_ids)}, extra={sorted(cand_ids - base_ids)}")
    base_cats = {c.get("category") for c in base_cases}
    cand_cats = {c.get("category") for c in cand_cases}
    if base_cats != cand_cats:
        raise EvalError(f"category sets differ on split {split!r}: "
                        f"baseline_only={sorted(base_cats - cand_cats)}, candidate_only={sorted(cand_cats - base_cats)}")
    deltas, regressions, improvements = {}, [], []
    for cat in metrics:
        b = ((base_split.get("by_category") or {}).get(cat) or {}).get("score")
        c = ((cand_split.get("by_category") or {}).get(cat) or {}).get("score")
        if b is None or c is None:
            raise EvalError(f"category {cat!r} missing from one of the {split!r} reports")
        delta = round(c - b, 4)
        deltas[cat] = {"baseline": b, "candidate": c, "delta": delta}
        if delta < -tolerance:
            regressions.append(cat)
        elif delta > tolerance:
            improvements.append(cat)
    account_regressions, archetype_regressions = [], []
    account_deltas, archetype_deltas = {}, {}
    for group_key, target, delta_map in (
        ("by_account", account_regressions, account_deltas),
        ("by_archetype", archetype_regressions, archetype_deltas),
    ):
        b_group = base_split.get(group_key) or {}
        c_group = cand_split.get(group_key) or {}
        if set(b_group) != set(c_group):
            raise EvalError(f"{group_key} sets differ on split {split!r}: "
                            f"missing={sorted(set(b_group) - set(c_group))}, "
                            f"extra={sorted(set(c_group) - set(b_group))}")
        for name in sorted(b_group):
            b = float((b_group.get(name) or {}).get("score", 0.0))
            c = float((c_group.get(name) or {}).get("score", 0.0))
            delta = round(c - b, 4)
            b_rate = (b_group.get(name) or {}).get("pass_rate")
            c_rate = (c_group.get(name) or {}).get("pass_rate")
            rate_delta = None
            if b_rate is not None and c_rate is not None:
                rate_delta = round(float(c_rate) - float(b_rate), 4)
            delta_map[name] = {"baseline": b, "candidate": c, "delta": delta,
                               "pass_rate_delta": rate_delta}
            if delta < -tolerance or (rate_delta is not None and rate_delta < -tolerance):
                target.append(name)
    base_by_case = {c.get("case_id"): c for c in base_cases}
    cand_by_case = {c.get("case_id"): c for c in cand_cases}
    case_regressions = [
        cid for cid in sorted(base_ids)
        if bool(base_by_case[cid].get("passed")) and not bool(cand_by_case[cid].get("passed"))
    ]
    overall_delta = round(float(cand_split.get("score", 0.0)) - float(base_split.get("score", 0.0)), 4)
    if regressions or account_regressions or archetype_regressions or case_regressions:
        verdict = "regressed"
    elif improvements:
        verdict = "improved"
    else:
        verdict = "no_change"
    kill = verdict != "improved"
    return {
        "split": split, "verdict": verdict, "kill_criterion_triggered": kill,
        "overall_delta": overall_delta, "deltas": deltas, "regressions": regressions,
        "improvements": improvements, "account_regressions": account_regressions,
        "archetype_regressions": archetype_regressions, "case_regressions": case_regressions,
        "account_deltas": account_deltas, "archetype_deltas": archetype_deltas,
    }


def load_fixture(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data


def _summary(report: dict) -> dict:
    return {
        "schema_version": report.get("schema_version"),
        "split_isolation": report.get("split_isolation"),
        "overall": report.get("overall"),
        "by_category": report.get("by_category"),
        "by_archetype": report.get("by_archetype"),
        "by_account": {aid: {k: v for k, v in agg.items() if k != "by_category"}
                       for aid, agg in (report.get("by_account") or {}).items()},
        "by_split": report.get("by_split"),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Offline persona/memory eval slice (Spike 9 P5).")
    parser.add_argument("--fixture", required=True, help="path to eval fixture JSON")
    parser.add_argument("--outputs", default=None, help="optional JSON mapping case id -> response / list of responses")
    parser.add_argument("--out", default=None, help="write the full JSON report here")
    parser.add_argument("--strict", action="store_true", help="fail on split-isolation conflicts")
    parser.add_argument("--summary", action="store_true", help="print only the aggregate summary")
    args = parser.parse_args(argv)
    fixture = load_fixture(args.fixture)
    outputs = None
    if args.outputs:
        with open(args.outputs, encoding="utf-8") as f:
            outputs = json.load(f)
    report = evaluate(fixture, outputs=outputs, strict=args.strict)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, sort_keys=True, indent=1)
    payload = _summary(report) if args.summary else report
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
