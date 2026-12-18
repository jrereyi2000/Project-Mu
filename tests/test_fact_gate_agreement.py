"""G2/G3 fact-gate two-reader agreement + claim certificates (`newsroom/fact_gate_agreement.py`).

Offline only: fake google-genai clients, stored fixtures and the archived comparison payloads when
present. No database, PC or live model call.

Run: .venv/bin/pytest -m "not integration" tests/test_fact_gate_agreement.py
"""
import json
import random
from pathlib import Path
from types import SimpleNamespace

import pytest

from newsroom import fact_gate, fact_gate_agreement as fga, groundedness
from tools import fact_gate_g2g3_eval as eval_tool


class _Response:
    def __init__(self, text):
        self.text = text
        self.candidates = []


class _Models:
    def __init__(self, answers):
        self._answers = list(answers)
        self.prompts = []
        self.configs = []
        self.models_seen = []
        self.raise_error = None

    def generate_content(self, model=None, contents=None, config=None):
        self.prompts.append(contents)
        self.configs.append(config)
        self.models_seen.append(model)
        if self.raise_error is not None:
            raise self.raise_error
        if not self._answers:
            raise AssertionError("unexpected extra model call")
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Response(answer)


class _Client:
    def __init__(self, *answers):
        self.models = _Models(answers)


def _answer(claims, note="ok"):
    return json.dumps({"claims": claims, "note": note})


def _claim(claim, verdict, evidence, derived=False, claim_id=None):
    item = {"claim": claim, "verdict": verdict, "evidence": evidence, "derived": derived}
    if claim_id is not None:
        item["id"] = claim_id
    return item


CARSON_CLAIM = "Isaiah Carson caught 121 passes for 1,755 yards and 20 touchdowns as a rookie."
CARSON_EVIDENCE = """[2036 Week 18, CAROLINA PANTHERS]
Team season: 12-5, NFC South champions. Passing: Bryce Young 4,102 yards, 31 TD, 9 INT.
Rushing: Chuba Hubbard 1,204 yards, 9 TD. Receiving: Xavier Legette 1,088 yards, 8 TD.
Player seasons: Xavier Legette, WR, years_of_experience 3.
Player seasons: Jalen Coker, WR, years_of_experience 1.
"""
CARSON_ARTICLE = """CHARLOTTE — The Panthers' offense runs through Isaiah Carson, the most explosive
receiver in football. Carson caught 121 passes for 1,755 yards and 20 touchdowns as a rookie.
"""

GAME_ARTICLE = "The Jets beat the Titans 24-21 on Sunday."
GAME_EVIDENCE = """ASSIGNMENT BRIEF:
{"season": 2036, "calendar_week": 18, "recap_week": 17,
 "recap_slate": {"week": 17, "status": "COMPLETED", "all_games": [
   {"game_id": 4082, "matchup": "Titans 24 @ Jets 21", "away_team": "Titans (ID: 13)",
    "home_team": "Jets (ID: 18)", "away_score": 24, "home_score": 21, "margin": 3}
 ]}}
"""
GAME_ISSUE_TEXT = ("Wrong game result: article says New York Jets beat Tennessee Titans "
                   "(line: \"The Jets beat the Titans 24-21 on Sunday.\")")


# ---------------------------------------------------------------- deterministic findings stay hard

def test_deterministic_finding_stays_hard_and_never_calls_second_reader():
    first = _Client(_answer([_claim("Sunday's game was played.", "SUPPORTED", "Week 17")]))
    second = _Client()  # no answers: any call would raise AssertionError

    result = fga.check(GAME_ARTICLE, GAME_EVIDENCE, model="fake-checker",
                       client=first, second_client=second)

    assert result["counts"]["CONTRADICTED"] == 1
    assert result["ok"] is False
    claim = next(c for c in result["claims"] if c["verdict"] == "CONTRADICTED")
    assert claim["hard"] is True
    assert claim["check_type"] == "score_result"
    assert claim["certificate"]["deterministic"] is True
    assert claim["certificate"]["check_type_source"] == "issue"
    assert claim["ledger_rule"] == "deterministic_hard"
    assert result["agreement"]["second_reader_calls"] == 0
    assert result["agreement"]["extra_call_triggered"] is False
    assert second.models.prompts == []
    ledger = result["evidence_ledger"]
    assert len(ledger) == 1
    assert ledger[0]["code_rule"] == "deterministic_hard"
    assert ledger[0]["hard"] is True
    assert ledger[0]["reader2"] is None
    assert ledger[0]["reader1"]["check_type"] == "score_result"


def test_deterministic_finding_duplicated_by_checker_is_hard_and_not_second_guessed():
    first = _Client(_answer([_claim(GAME_ISSUE_TEXT, "CONTRADICTED", "game result: TEN 24 @ NYJ 21")]))
    second = _Client()

    result = fga.check(GAME_ARTICLE, GAME_EVIDENCE, model="fake-checker",
                       client=first, second_client=second)

    contradicted = [c for c in result["claims"] if c["verdict"] == "CONTRADICTED"]
    assert len(contradicted) == 1
    assert contradicted[0]["hard"] is True
    assert contradicted[0]["ledger_rule"] == "deterministic_hard"
    assert result["agreement"]["second_reader_calls"] == 0
    assert second.models.prompts == []


def test_second_reader_sees_only_llm_contradictions_not_deterministic_ones():
    first = _Client(_answer([
        _claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence"),
        _claim("Sunday's game was played.", "SUPPORTED", "Week 17"),
    ]))
    second = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence", claim_id=1)]))

    result = fga.check(GAME_ARTICLE + "\n\n" + CARSON_ARTICLE, GAME_EVIDENCE,
                       model="fake-checker", client=first, second_client=second)

    assert result["counts"]["CONTRADICTED"] == 2
    assert result["agreement"]["second_reader_calls"] == 1
    prompt = second.models.prompts[0]
    assert CARSON_CLAIM in prompt
    assert "Wrong game result" not in prompt
    rules = {item["code_rule"] for item in result["evidence_ledger"]}
    assert rules == {"deterministic_hard", "two_reader_agree"}


# ---------------------------------------------------------------- two-reader agreement

def test_second_reader_confirms_llm_contradiction_with_ledger_and_certificates():
    first = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    second = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence", claim_id=1)]))

    result = fga.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                       client=first, second_client=second)

    assert result["counts"]["CONTRADICTED"] == 1
    assert result["ok"] is False
    claim = result["claims"][0]
    assert claim["verdict"] == "CONTRADICTED"
    assert claim["hard"] is False
    assert claim["agreement"] is True
    assert claim["ledger_rule"] == "two_reader_agree"
    cert = claim["certificate"]
    assert cert["check_type"] == "stat_line"
    assert cert["quote_status"] == "not_in_evidence"
    assert cert["span_verified"] is False
    assert cert["numeric_check"]["status"] == "no_source_numbers"
    assert cert["numeric_check"]["claim_numbers"] == [121.0, 1755.0, 20.0]
    assert result["certificates"] == [cert]
    ledger = result["evidence_ledger"][0]
    assert ledger["code_rule"] == "two_reader_agree"
    assert ledger["agreed"] is True
    assert ledger["first_verdict"] == "CONTRADICTED"
    assert ledger["final_verdict"] == "CONTRADICTED"
    assert ledger["reader1"]["evidence"] == "not in evidence"
    assert ledger["reader2"]["verdict"] == "CONTRADICTED"
    assert ledger["reader2"]["model"] == "fake-checker"
    agreement = result["agreement"]
    assert agreement["mode"] == "two_reader"
    assert agreement["contested"] == 1
    assert agreement["agreed"] == 1
    assert agreement["downgraded"] == 0
    assert agreement["second_reader_calls"] == 1
    assert agreement["second_reader_prompt_chars"] > 0
    assert agreement["est_second_reader_prompt_tokens"] > 0
    # Rewrite flow sees the confirmed contradiction exactly as before.
    rewrite = fact_gate.rewrite_prompt(result["claims"])
    assert CARSON_CLAIM in rewrite


def test_second_reader_disagreement_downgrades_and_stops_the_rewrite():
    first = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    second = _Client(_answer([_claim(CARSON_CLAIM, "SUPPORTED", "Roster includes a receiver", claim_id=1)]))

    result = fga.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                       client=first, second_client=second)

    assert result["counts"] == {"SUPPORTED": 0, "CONTRADICTED": 0, "UNSUPPORTED": 1}
    assert result["ok"] is True
    claim = result["claims"][0]
    assert claim["verdict"] == "UNSUPPORTED"
    assert claim["checker_verdict"] == "CONTRADICTED"
    assert claim["guard"] == "two_reader_disagreement"
    assert claim["agreement"] is False
    assert claim["reader2_verdict"] == "SUPPORTED"
    assert claim["ledger_rule"] == "two_reader_no_agreement"
    assert result["agreement"]["disagreed"] == 1
    assert result["agreement"]["downgraded"] == 1
    assert result["agreement"]["agreed"] == 0
    ledger = result["evidence_ledger"][0]
    assert ledger["code_rule"] == "two_reader_no_agreement"
    assert ledger["first_verdict"] == "CONTRADICTED"
    assert ledger["final_verdict"] == "UNSUPPORTED"
    assert ledger["reader2"]["verdict"] == "SUPPORTED"
    # The dispatcher's rewrite prompt only takes CONTRADICTED claims, so no correction is requested.
    assert [c for c in result["claims"] if c["verdict"] == "CONTRADICTED"] == []
    assert fact_gate.rewrite_prompt(
        [c for c in result["claims"] if c["verdict"] == "CONTRADICTED"]) == ""


def test_second_reader_abstain_is_no_agreement_not_a_contradiction():
    first = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    second = _Client(_answer([_claim(CARSON_CLAIM, "UNSUPPORTED", "", claim_id=1)]))
    result = fga.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                       client=first, second_client=second)
    assert result["counts"]["CONTRADICTED"] == 0
    assert result["claims"][0]["guard"] == "two_reader_disagreement"
    assert result["evidence_ledger"][0]["code_rule"] == "two_reader_no_agreement"


def test_second_reader_error_fails_open_and_keeps_first_verdict():
    first = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    second = _Client(RuntimeError("transport down"))

    result = fga.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                       client=first, second_client=second)

    assert result["counts"]["CONTRADICTED"] == 1
    assert result["claims"][0]["verdict"] == "CONTRADICTED"
    assert result["claims"][0]["ledger_rule"] == "second_reader_unavailable"
    assert result["agreement"]["unavailable"] == 1
    assert result["evidence_ledger"][0]["code_rule"] == "second_reader_unavailable"
    assert result["evidence_ledger"][0]["reader2"] is None
    assert result["grounding"]["issues"] == []
    assert result["truncated"] is False


def test_second_reader_retry_once_then_confirms(monkeypatch):
    first = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    second = _Client("not json at all", _answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence", claim_id=1)]))

    result = fga.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                       client=first, second_client=second)

    assert result["counts"]["CONTRADICTED"] == 1
    assert result["agreement"]["second_reader_calls"] == 2
    assert result["evidence_ledger"][0]["code_rule"] == "two_reader_agree"
    assert fact_gate.REPAIR_INSTRUCTION in second.models.prompts[1]


def test_two_malformed_second_answers_fail_open_after_one_retry():
    first = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    second = _Client("not json", "still not json")

    result = fga.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                       client=first, second_client=second)

    assert result["counts"]["CONTRADICTED"] == 1
    assert result["agreement"]["second_reader_calls"] == 2
    assert result["evidence_ledger"][0]["code_rule"] == "second_reader_unavailable"


def test_second_reader_unavailable_without_a_client_fails_open(monkeypatch):
    first = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    monkeypatch.setattr(fact_gate, "client_for_model", lambda model: (None, "no key"))

    result = fga.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                       client=first, second_model="second-checker")

    assert result["counts"]["CONTRADICTED"] == 1
    assert result["agreement"]["unavailable"] == 1
    assert result["agreement"]["second_reader_calls"] == 0
    assert result["evidence_ledger"][0]["code_rule"] == "second_reader_unavailable"


def test_second_reader_never_called_for_a_clean_article():
    first = _Client(_answer([_claim("Carolina won the NFC South.", "SUPPORTED", "NFC South champions")]))
    second = _Client()
    result = fga.check("The Panthers won the NFC South.",
                       "Carolina Panthers 12-5, NFC South champions.",
                       model="fake-checker", client=first, second_client=second)
    assert result["counts"]["CONTRADICTED"] == 0
    assert result["ok"] is True
    assert result["agreement"]["contested"] == 0
    assert result["agreement"]["second_reader_calls"] == 0
    assert result["agreement"]["extra_call_triggered"] is False
    assert second.models.prompts == []
    assert len(result["certificates"]) == 1
    assert result["certificates"][0]["check_type"] == "standings"
    assert result["evidence_ledger"] == []


def test_second_reader_rubric_and_prompt_are_claim_scoped():
    rubric = fga.second_reader_rubric(per_game_keys=["rush_yds_per_game"])
    assert "independent second fact-checker" in rubric
    assert "rush_yds_per_game" in rubric
    assert "do not defer" in rubric
    assert "check_type" in rubric
    assert fact_gate.TRUNCATION_RULE in fga.second_reader_rubric(truncated=True)
    prompt = fga.second_reader_prompt(
        "TOOL get_team():\nCarolina Panthers 12-5.",
        [_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")])
    assert "EVIDENCE THE WRITER RETRIEVED" in prompt
    assert "Carolina Panthers 12-5." in prompt
    assert CARSON_CLAIM in prompt
    assert "FIRST-CHECKER EVIDENCE: not in evidence" in prompt
    # The second reader is claim-scoped: the full article is not pasted into its prompt.
    assert CARSON_ARTICLE not in prompt


# ---------------------------------------------------------------- certificates / evidence spans

def test_span_verification_exact_normalized_missing_and_absence_marker():
    evidence = "Week 17: Tennessee Titans 24, New York Jets 21. Titans win."
    index = fga.EvidenceIndex(evidence)
    exact = index.span("Tennessee Titans 24, New York Jets 21")
    assert exact["verified"] is True and exact["match"] == "exact"
    assert exact["quote_status"] == "verified"
    assert evidence[exact["start"]:exact["end"]] == "Tennessee Titans 24, New York Jets 21"
    normalized = index.span("titans 24 new york jets 21")
    assert normalized["verified"] is True and normalized["match"] == "normalized"
    assert evidence[normalized["start"]:normalized["end"]].lower() == "titans 24, new york jets 21"
    missing = index.span("Jets beat Titans 30-10")
    assert missing["verified"] is False and missing["match"] == "missing"
    assert missing["quote_status"] == "unverified"
    marker = index.span("not in evidence")
    assert marker["verified"] is False and marker["status"] == "not_in_evidence"
    assert marker["quote_status"] == "not_in_evidence"
    assert index.span("")["quote_status"] == "no_quote"


def test_certificate_extracts_structured_source_fields_and_numeric_mismatch():
    quote = 'Bears "rush_yds_per_game": 113.0'
    cert = fga.build_certificate(
        _claim("The Bears ran for 219 yards against Carolina", "CONTRADICTED", quote),
        fga.EvidenceIndex("Team stats: " + quote))
    assert cert["span_verified"] is True
    assert cert["span_match"] == "exact"
    assert cert["source_fields"] == [{
        "key": "rush_yds_per_game", "value": "113.0", "number": 113.0,
        "per_game": True, "form": "key:value"}]
    numeric = cert["numeric_check"]
    assert numeric["status"] == "mismatch"
    assert numeric["claim_numbers"] == [219.0]
    assert numeric["source_numbers"] == [113.0]
    assert numeric["missing"] == [219.0]
    assert "span_verified" in cert["code_rules"]
    assert "numeric_mismatch" in cert["code_rules"]
    assert cert["check_type"] == "stat_line"


def test_certificate_extracts_space_separated_source_fields():
    fields = fga.extract_source_fields("Cowboys pass_yds_per_game 325.0 versus rush_yds_per_game 95.0")
    assert {(f["key"], f["value"], f["per_game"]) for f in fields} == {
        ("pass_yds_per_game", "325.0", True),
        ("rush_yds_per_game", "95.0", True),
    }
    match = fga.build_certificate(
        _claim("Dallas threw for 325 yards a game.", "CONTRADICTED",
               "Cowboys pass_yds_per_game 325.0"),
        fga.EvidenceIndex("Cowboys pass_yds_per_game 325.0"))
    assert match["numeric_check"]["status"] == "match"


@pytest.mark.parametrize("claim_text,category,expected", [
    ("Head-coach quotation attributed to X is invented", "quote_provenance", "quote_provenance"),
    ("Wrong stat line: article gives 99 yards", "stat_line", "stat_line"),
    ("Wrong game result", "game_result", "score_result"),
    ("Wrong team record", "standings", "standings"),
    ("Wrong award winner", "award", "award_status"),
    ("Wrong injury duration", "injury", "injury_status"),
    ("Wrong trade team", "transaction", "transaction"),
    ("Wrong record holder", "record", "record"),
    ("Wrong identity role", "identity", "identity_role"),
])
def test_check_type_uses_deterministic_issue_category(claim_text, category, expected):
    assert fga.classify_check_type(claim_text, category=category) == expected


@pytest.mark.parametrize("claim_text,expected", [
    ('Head coach Dave Canales said, "We will win."', "quote_provenance"),
    ("The Jets beat the Titans 24-21 on Sunday.", "score_result"),
    ("Bryce Young threw for 4,102 yards.", "stat_line"),
    ("The Raiders and Chargers are the only two AFC West teams at 1-0", "standings"),
    ("Bryce Young won the 2035 MVP award.", "award_status"),
    ("Otis Jones signed a 2-year, $12 million deal with the Lions.", "transaction"),
    ("Tariq Banks was placed on injured reserve with a hamstring injury.", "injury_status"),
    ("Carolina head coach Dave Canales called the win.", "identity_role"),
    ("Since Week 8 the Panthers have not lost.", "chronology"),
    ("The locker room mood is upbeat.", "other"),
])
def test_check_type_inferred_from_claim_text(claim_text, expected):
    assert fga.classify_check_type(claim_text) == expected


def test_check_result_has_fact_gate_core_shape_plus_additive_fields():
    first = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    second = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence", claim_id=1)]))
    baseline = fact_gate.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                               client=_Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED",
                                                                "not in evidence")])))

    result = fga.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                       client=first, second_client=second)

    for key in ("claims", "counts", "ok", "model", "truncated", "truncation",
                "quote_provenance", "grounding"):
        assert key in result
        if key not in ("claims",):
            assert result[key] == baseline[key]
    assert {"certificates", "evidence_ledger", "agreement"} <= set(result)
    assert all({"claim", "verdict", "evidence", "derived"} <= set(c) for c in result["claims"])
    extras = fga.payload_extras(result)
    assert set(extras) == {"certificates", "evidence_ledger", "agreement"}
    assert extras["certificates"] == result["certificates"]


def test_skipped_first_reader_returns_the_skipped_shape_unchanged():
    class _Boom:
        class models:
            @staticmethod
            def generate_content(**kwargs):
                raise RuntimeError("network down")

    second = _Client()
    result = fga.check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                       client=_Boom(), second_client=second)
    assert result["ok"] is True
    assert result["skipped"] == fact_gate.SKIP_REASON
    assert result["claims"] == []
    assert "certificates" not in result
    assert second.models.prompts == []


def test_maybe_check_is_off_by_default_and_returns_fact_gate_shape(monkeypatch):
    monkeypatch.delenv(fga.AGREEMENT_ENV, raising=False)
    first = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    result = fga.maybe_check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                             client=first, second_client=_Client())
    assert "agreement" not in result
    assert result["counts"]["CONTRADICTED"] == 1

    monkeypatch.setenv(fga.AGREEMENT_ENV, "1")
    first2 = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
    second = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence", claim_id=1)]))
    result2 = fga.maybe_check(CARSON_ARTICLE, CARSON_EVIDENCE, model="fake-checker",
                              client=first2, second_client=second)
    assert result2["agreement"]["enabled"] is True
    assert result2["agreement"]["second_reader_calls"] == 1
    assert result2["certificates"]


# ---------------------------------------------------------------- offline eval / stored payloads

def test_certify_result_preserves_verdicts_and_counts_on_a_stored_payload():
    sample = eval_tool.load_stored_sample()
    row = sample["rows"][0]
    original = {"model": row["model"], "claims": [dict(c) for c in row["claims"]],
                "counts": fact_gate.count_claims(row["claims"]),
                "ok": False, "grounding": {}, "quote_provenance": []}
    result = fga.certify_result(original, "")
    assert len(result["certificates"]) == len(row["claims"])
    assert [c["verdict"] for c in result["claims"]] == [c["verdict"] for c in row["claims"]]
    assert result["counts"] == original["counts"]
    assert all(eval_tool._certificate_is_valid(c) for c in result["certificates"])
    assert result["agreement"]["mode"] == "single_reader"
    assert result["agreement"]["second_reader_calls"] == 0


def test_verified_set_policies_show_precision_gain_and_cost():
    report = eval_tool.verified_set_report()
    by_policy = {row["policy"]: row for row in report["scenarios"]}
    assert report["items"] == 13
    assert report["gold_contradictions"] == 9
    assert report["hard_items"] == 1
    single = by_policy["single_reader"]
    assert (single["tp"], single["fp"], single["fn"]) == (9, 2, 0)
    assert single["precision"] == 0.8182 and single["recall"] == 1.0
    assert single["extra_second_reader_calls"] == 0
    oracle = by_policy["two_reader_oracle"]
    assert (oracle["tp"], oracle["fp"], oracle["fn"]) == (9, 0, 0)
    assert oracle["precision"] == 1.0 and oracle["recall"] == 1.0
    assert oracle["extra_second_reader_calls"] == 8
    assert oracle["extra_prompt_tokens_est"] > 0
    agree_all = by_policy["two_reader_agree_all"]
    assert (agree_all["tp"], agree_all["fp"], agree_all["fn"]) == (9, 2, 0)
    deny_all = by_policy["two_reader_deny_all"]
    assert (deny_all["tp"], deny_all["fp"], deny_all["fn"]) == (1, 0, 8)
    assert deny_all["precision"] == 1.0 and deny_all["recall"] == 0.1111
    unavailable = by_policy["two_reader_unavailable"]
    assert (unavailable["tp"], unavailable["fp"], unavailable["fn"]) == (9, 2, 0)
    assert unavailable["recall"] == 1.0


def test_stored_payload_sample_certificates_are_complete():
    sample = eval_tool.load_stored_sample()
    claims = [c for row in sample["rows"] for c in row["claims"]]
    result = fga.certify_result({"model": "sample", "claims": claims,
                                 "grounding": {}, "quote_provenance": []}, "")
    certificates = result["certificates"]
    assert len(certificates) == len(claims) == 16
    assert all(eval_tool._certificate_is_valid(c) for c in certificates)
    statuses = {c["span_status"] for c in certificates}
    assert statuses <= {"verified", "unverified", "not_in_evidence", "no_quote"}


ARCHIVE_RESULTS = (Path(__file__).resolve().parent.parent / "verify_output" / "model_compare"
                   / "20261112_053537" / "results.jsonl")


# ---------------------------------------------------------------- M-5798 audit regressions
# F1: a deterministic groundedness finding merged into an LLM claim by quote (not equal text)
# remains hard and is never sent to the second reader.

HEAD_COACH_EV = ('ASSIGNMENT BRIEF:\n{"press_conference": "We will line up and play."}\n'
                 'TOOL get_team():\nCarolina Panthers head coach: Dave Canales')
HEAD_COACH_ART = ('Head coach Dave Canales said, "We are going to win the Super Bowl this year."')
HEAD_COACH_LLM = 'Head coach Dave Canales said "We are going to win the Super Bowl this year."'


def test_quote_merged_deterministic_finding_stays_hard_and_never_calls_second_reader():
    first = _Client(_answer([_claim(HEAD_COACH_LLM, "CONTRADICTED",
                                    "not in press conference transcript")]))
    second = _Client()  # no answers: any call raises

    result = fga.check(HEAD_COACH_ART, HEAD_COACH_EV, model="fake-checker",
                       client=first, second_client=second)

    assert result["counts"]["CONTRADICTED"] == 1
    assert result["ok"] is False
    claim = result["claims"][0]
    assert claim["verdict"] == "CONTRADICTED"
    assert claim["hard"] is True
    assert claim["ledger_rule"] == "deterministic_hard"
    assert claim["certificate"]["deterministic"] is True
    assert result["agreement"]["hard"] == 1
    assert result["agreement"]["second_reader_calls"] == 0
    assert result["agreement"]["extra_call_triggered"] is False
    assert second.models.prompts == []
    assert result["evidence_ledger"][0]["code_rule"] == "deterministic_hard"
    # The merge really was the quote rule rather than equal claim text.
    issue = result["grounding"]["issues"][0]
    assert issue["already_claimed"] is True
    assert issue["check"] == "head_coach_quote"
    assert fga._claim_norm(issue["quote"]) in fga._claim_norm(HEAD_COACH_LLM)


def test_reverse_quote_containment_is_hard_too():
    # The LLM claim is a shorter phrase contained inside the deterministic issue's quote.
    first = _Client(_answer([_claim("going to win the Super Bowl", "CONTRADICTED",
                                    "not in evidence")]))
    second = _Client()

    result = fga.check(HEAD_COACH_ART, HEAD_COACH_EV, model="fake-checker",
                       client=first, second_client=second)

    claim = result["claims"][0]
    assert claim["verdict"] == "CONTRADICTED"
    assert claim["hard"] is True
    assert claim["ledger_rule"] == "deterministic_hard"
    assert result["agreement"]["second_reader_calls"] == 0
    assert second.models.prompts == []


def test_quote_merge_hard_does_not_mark_an_unrelated_soft_claim_hard():
    soft_claim = "The Panthers scored 869 points."
    first = _Client(_answer([
        _claim(HEAD_COACH_LLM, "CONTRADICTED", "not in press conference transcript"),
        _claim(soft_claim, "CONTRADICTED", "not in evidence"),
    ]))
    second = _Client(_answer([_claim(soft_claim, "SUPPORTED", "Roster note", claim_id=1)]))

    result = fga.check(HEAD_COACH_ART + "\n" + soft_claim, HEAD_COACH_EV + "\nPF 869",
                       model="fake-checker", client=first, second_client=second)

    by_claim = {c["claim"]: c for c in result["claims"]}
    hard_claim = by_claim[HEAD_COACH_LLM]
    soft = by_claim[soft_claim]
    assert hard_claim["verdict"] == "CONTRADICTED"
    assert hard_claim["hard"] is True
    assert soft["verdict"] == "UNSUPPORTED"
    assert soft["guard"] == "two_reader_disagreement"
    assert soft["hard"] is False
    assert result["agreement"]["contested"] == 1
    assert result["agreement"]["second_reader_calls"] == 1
    prompt = second.models.prompts[0]
    assert soft_claim in prompt
    assert "Super Bowl" not in prompt


def test_two_invented_quotes_only_the_absorbed_one_goes_to_reader_2():
    both = ('Head coach Dave Canales said, "We will run the ball." '
            'Head coach Dave Canales said, "We will win the trophy."')
    first = _Client(_answer([_claim(
        'Head coach Dave Canales said "We will run the ball."', "CONTRADICTED",
        "not in press conference transcript")]))
    second = _Client()

    result = fga.check(both, HEAD_COACH_EV, model="fake-checker",
                       client=first, second_client=second)

    assert result["counts"]["CONTRADICTED"] == 2
    assert all(c["hard"] is True for c in result["claims"])
    assert {c["ledger_rule"] for c in result["claims"]} == {"deterministic_hard"}
    assert result["agreement"]["second_reader_calls"] == 0
    assert second.models.prompts == []


# F2: numbered ids, compatible text, no position fallback, exact verdicts, conflicting duplicates.

ALPHA = "Alpha ran for 100 yards."
BRAVO = "Bravo threw 4 touchdowns."
DELTA = "Delta is a rookie."


def _two_reader(claims, reply, grounding=False):
    first = _Client(_answer([_claim(c, "CONTRADICTED", "not in evidence") for c in claims]))
    second = _Client(_answer(reply) if isinstance(reply, list) else reply)
    result = fga.check("article", "evidence text", model="fake-checker", grounding=grounding,
                       client=first, second_client=second)
    return result, second


def test_second_reader_matches_by_id_not_position_or_rewording():
    result, second = _two_reader([ALPHA, BRAVO], [
        _claim(BRAVO, "SUPPORTED", "roster", claim_id=2),
        _claim(ALPHA, "CONTRADICTED", "not in evidence", claim_id=1),
    ])

    prompt = second.models.prompts[0]
    assert "[id=1] CLAIM: " + ALPHA in prompt
    assert "[id=2] CLAIM: " + BRAVO in prompt
    by_claim = {c["claim"]: c for c in result["claims"]}
    assert by_claim[ALPHA]["verdict"] == "CONTRADICTED"
    assert by_claim[ALPHA]["agreement"] is True
    assert by_claim[BRAVO]["verdict"] == "UNSUPPORTED"
    assert by_claim[BRAVO]["guard"] == "two_reader_disagreement"
    assert by_claim[BRAVO]["reader2_verdict"] == "SUPPORTED"
    agreement = result["agreement"]
    assert (agreement["contested"], agreement["agreed"], agreement["downgraded"],
            agreement["unavailable"]) == (2, 1, 1, 0)


# F2 recheck: one shared word is not an echo; changed numbers/names/negation and ambiguous ties
# stay fail-open unavailable instead of downgrading or agreeing.

@pytest.mark.parametrize("reply_text,verdict", [
    ("Alpha ran for 88 yards.", "SUPPORTED"),
    ("The Bears traded for a kicker", "UNSUPPORTED"),
    ("Alpha did not run for 100 yards.", "SUPPORTED"),
    ("Charlie ran for 100 yards.", "SUPPORTED"),
    ("Alpha rushed for 100", "CONTRADICTED"),
    ("Bravo threw four TDs", "SUPPORTED"),
])
def test_second_reader_requires_exact_or_contained_echo_text(reply_text, verdict):
    result, _second = _two_reader([ALPHA], [
        _claim(reply_text, verdict, "evidence", claim_id=1),
    ])
    claim = result["claims"][0]
    assert claim["verdict"] == "CONTRADICTED"
    assert claim["ledger_rule"] == "second_reader_unavailable"
    assert claim.get("guard") is None
    assert result["agreement"]["unavailable"] == 1
    assert result["agreement"]["downgraded"] == 0
    assert result["agreement"]["agreed"] == 0


def test_second_reader_exact_echo_and_contained_echo_still_count():
    exact, _ = _two_reader([ALPHA], [_claim(ALPHA, "SUPPORTED", "roster", claim_id=1)])
    assert exact["claims"][0]["verdict"] == "UNSUPPORTED"
    assert exact["claims"][0]["guard"] == "two_reader_disagreement"
    assert exact["agreement"]["downgraded"] == 1
    # A contained echo (the reader echoed a prefix/tail of the exact claim text) is compatible.
    contained, _ = _two_reader([ALPHA], [_claim("ran for 100 yards", "UNSUPPORTED", "", claim_id=1)])
    assert contained["claims"][0]["verdict"] == "UNSUPPORTED"
    assert contained["agreement"]["downgraded"] == 1


def test_second_reader_ambiguous_tie_and_other_claim_echo_are_unavailable():
    result, _second = _two_reader(["Alpha ran for 100 yards", "Bravo ran for 100 yards"], [
        _claim("ran for 100 yards", "SUPPORTED", "roster", claim_id=1),
        _claim("ran for 100 yards", "CONTRADICTED", "not in evidence", claim_id=2),
    ])
    assert result["counts"]["CONTRADICTED"] == 2
    assert (result["agreement"]["unavailable"], result["agreement"]["downgraded"],
            result["agreement"]["agreed"]) == (2, 0, 0)

    other, _second2 = _two_reader([ALPHA, BRAVO], [
        _claim(BRAVO, "SUPPORTED", "roster", claim_id=1),
        _claim(ALPHA, "SUPPORTED", "roster", claim_id=2),
    ])
    assert other["counts"]["CONTRADICTED"] == 2
    assert other["agreement"]["unavailable"] == 2


def test_second_reader_missing_or_incompatible_claim_is_unavailable_not_downgraded():
    # B is never answered; an unrelated claim sits in its place under B's id.
    result, _second = _two_reader([ALPHA, BRAVO], [
        _claim(ALPHA, "CONTRADICTED", "not in evidence", claim_id=1),
        _claim("Something else entirely", "UNSUPPORTED", "roster", claim_id=2),
    ])

    by_claim = {c["claim"]: c for c in result["claims"]}
    assert by_claim[ALPHA]["verdict"] == "CONTRADICTED"
    assert by_claim[BRAVO]["verdict"] == "CONTRADICTED"
    assert by_claim[BRAVO]["ledger_rule"] == "second_reader_unavailable"
    assert by_claim[BRAVO].get("guard") is None
    agreement = result["agreement"]
    assert (agreement["contested"], agreement["agreed"], agreement["downgraded"],
            agreement["unavailable"]) == (2, 1, 0, 1)


def test_second_reader_conflicting_duplicate_ids_are_unavailable():
    result, _second = _two_reader([ALPHA, BRAVO], [
        _claim(ALPHA, "CONTRADICTED", "not in evidence", claim_id=1),
        _claim(ALPHA, "UNSUPPORTED", "roster", claim_id=1),
    ])

    assert result["counts"]["CONTRADICTED"] == 2
    assert result["agreement"]["agreed"] == 0
    assert result["agreement"]["downgraded"] == 0
    assert result["agreement"]["unavailable"] == 2
    assert all(c["ledger_rule"] == "second_reader_unavailable" for c in result["claims"])


def test_second_reader_wrong_text_for_correct_id_is_unavailable():
    result, _second = _two_reader([ALPHA, BRAVO], [
        _claim(BRAVO, "CONTRADICTED", "not in evidence", claim_id=1),
    ])

    by_claim = {c["claim"]: c for c in result["claims"]}
    assert by_claim[ALPHA]["verdict"] == "CONTRADICTED"
    assert by_claim[ALPHA]["ledger_rule"] == "second_reader_unavailable"
    assert by_claim[BRAVO]["verdict"] == "CONTRADICTED"
    assert result["agreement"]["unavailable"] == 2


def test_second_reader_accepts_string_ids_and_normalizes_exact_verdicts():
    result, _second = _two_reader([ALPHA], [
        _claim(ALPHA, "  supported  ", "roster", claim_id="1"),
    ])
    assert result["claims"][0]["verdict"] == "UNSUPPORTED"
    assert result["claims"][0]["guard"] == "two_reader_disagreement"
    assert result["agreement"]["downgraded"] == 1


@pytest.mark.parametrize("raw_verdict,expected_verdict,expected_rule", [
    ("CONTRADICTED.", "CONTRADICTED", "two_reader_agree"),
    ("**CONTRADICTED**", "CONTRADICTED", "two_reader_agree"),
    ("`supported`", "UNSUPPORTED", "two_reader_no_agreement"),
    ("UNSUPPORTED.", "UNSUPPORTED", "two_reader_no_agreement"),
    ("REFUTED", "CONTRADICTED", "second_reader_unavailable"),
    ("", "CONTRADICTED", "second_reader_unavailable"),
    ("N/A", "CONTRADICTED", "second_reader_unavailable"),
])
def test_second_reader_only_exact_verdicts_count(raw_verdict, expected_verdict, expected_rule):
    result, _second = _two_reader([ALPHA], [
        _claim(ALPHA, raw_verdict, "roster", claim_id=1),
    ])
    assert result["claims"][0]["verdict"] == expected_verdict
    assert result["evidence_ledger"][0]["code_rule"] == expected_rule
    if expected_rule == "two_reader_no_agreement":
        assert result["claims"][0]["guard"] == "two_reader_disagreement"


def test_second_reader_missing_verdict_key_is_unavailable():
    result, _second = _two_reader([ALPHA], [{"id": 1, "claim": ALPHA}])
    assert result["claims"][0]["verdict"] == "CONTRADICTED"
    assert result["claims"][0]["ledger_rule"] == "second_reader_unavailable"
    assert result["agreement"]["unavailable"] == 1


def test_second_reader_partial_and_empty_replies_count_unavailable_per_claim():
    partial, _second = _two_reader([ALPHA, BRAVO], [
        _claim(ALPHA, "CONTRADICTED", "not in evidence", claim_id=1),
    ])
    assert partial["counts"]["CONTRADICTED"] == 2
    assert partial["agreement"]["unavailable"] == 1
    assert partial["agreement"]["contested"] == 2
    assert (partial["agreement"]["agreed"] + partial["agreement"]["downgraded"]
            + partial["agreement"]["unavailable"]) == partial["agreement"]["contested"]

    first = _Client(_answer([_claim(ALPHA, "CONTRADICTED", "not in evidence"),
                             _claim(BRAVO, "CONTRADICTED", "not in evidence")]))
    empty = _Client(_answer([]), _answer([]))
    result = fga.check("article", "evidence", model="fake-checker", grounding=False,
                       client=first, second_client=empty)
    assert result["counts"]["CONTRADICTED"] == 2
    assert result["agreement"]["second_reader_calls"] == 2
    assert result["agreement"]["unavailable"] == 2
    assert result["agreement"]["contested"] == 2


# F3: shared grounding rules live in both rubrics, truncated or not.

def test_shared_reader_rules_are_in_both_rubrics_with_and_without_truncation():
    first_rubric = fact_gate.build_rubric()
    second_rubric = fga.second_reader_rubric()
    cut_rubric = fga.second_reader_rubric(truncated=True)
    required = (
        fact_gate.ROOKIE_RULE,
        "head coach may be quoted ONLY",
        "press conference transcript",
        "never a stale book_value",
        "Never use outside knowledge",
    )
    for rule in fga.SHARED_READER_RULES:
        assert rule in first_rubric
        assert rule in second_rubric
        assert rule in cut_rubric
    for fragment in required:
        assert fragment in first_rubric
        assert fragment in second_rubric
        assert fragment in cut_rubric
    assert fact_gate.TRUNCATION_RULE in cut_rubric


# F4: real dispatcher seam — draft downgrade, re-check downgrade, discarded rewrite extras.

class _Chat:
    def __init__(self, reply="# Headline\n\nrewritten body"):
        self.reply = reply
        self.sent = []

    def send_message(self, prompt):
        self.sent.append(prompt)
        return SimpleNamespace(text=self.reply)


def _dispatcher_two_reader(monkeypatch, first_answers, second_answers, *,
                           second_model="fake-second"):
    from newsroom import swarm_dispatcher  # local import keeps module import light for unit tests

    monkeypatch.setenv("FACT_GATE_TWO_READER", "1")
    monkeypatch.setenv("FACT_GATE_MODEL", "fake-checker")
    if second_model is None:
        monkeypatch.delenv("FACT_GATE_SECOND_MODEL", raising=False)
    else:
        monkeypatch.setenv("FACT_GATE_SECOND_MODEL", second_model)
    first = _Client(*first_answers)
    second = _Client(*second_answers)
    calls = []
    clients = {"fake-checker": first}
    if second_model and second_model != "fake-checker":
        clients[second_model] = second

    def fake_client_for_model(model):
        calls.append(model)
        return clients.get(model, first), None

    monkeypatch.setattr(fact_gate, "client_for_model", fake_client_for_model)
    return swarm_dispatcher, first, second, calls


def test_dispatcher_draft_downgrade_is_guarded_with_guard_name_and_extras(monkeypatch, capsys):
    claim = "Draft error."
    monkeypatch_dispatch, _first, second, _calls = _dispatcher_two_reader(
        monkeypatch,
        [_answer([_claim(claim, "CONTRADICTED", "not in evidence")])],
        [_answer([_claim(claim, "UNSUPPORTED", "", claim_id=1)])],
    )
    status, payload, text = monkeypatch_dispatch.SwarmDispatcher._apply_fact_gate(
        None, _Chat(), "# Headline\n\nbody", "evidence", [], rewrite_allowed=False)

    assert status == "clean"              # pending JR Q4, but no longer silent
    assert text == "# Headline\n\nbody"
    assert payload["claims"] == []
    assert payload["guarded"] == [{"claim": claim, "evidence": "not in evidence",
                                   "guard": "two_reader_disagreement"}]
    assert payload["agreement"]["downgraded"] == 1
    assert payload["agreement"]["second_reader_calls"] == 1
    assert payload["evidence_ledger"][0]["code_rule"] == "two_reader_no_agreement"
    assert payload["certificates"][0]["verdict"] == "UNSUPPORTED"
    assert "downgraded by two_reader_disagreement" in capsys.readouterr().out
    assert second.models.prompts


def test_dispatcher_recheck_downgrade_alone_does_not_adopt_the_rewrite(monkeypatch):
    claim = "Draft error."
    dispatcher, _first, _second, _calls = _dispatcher_two_reader(
        monkeypatch,
        [_answer([_claim(claim, "CONTRADICTED", "not in evidence")]),
         _answer([_claim(claim, "CONTRADICTED", "not in evidence")])],
        [_answer([_claim(claim, "CONTRADICTED", "not in evidence", claim_id=1)]),
         _answer([_claim(claim, "UNSUPPORTED", "", claim_id=1)])],
    )
    status, payload, text = dispatcher.SwarmDispatcher._apply_fact_gate(
        None, _Chat(), "# Headline\n\nfirst draft", "evidence", [])

    assert status == "flagged"
    assert text == "# Headline\n\nfirst draft"
    assert payload["rewritten"] is False
    assert payload["rewrite_attempted"] is True
    assert len(payload["attempts"]) == 2
    assert payload["contradicted_kept"] == 1
    assert payload["evidence_ledger"][0]["code_rule"] == "two_reader_agree"
    assert payload["agreement"]["downgraded"] == 0


def test_dispatcher_discarded_rewrite_keeps_the_draft_extras(monkeypatch):
    draft_claim = "Draft error."
    rewrite_claim = "Rewrite error."
    dispatcher, _first, _second, _calls = _dispatcher_two_reader(
        monkeypatch,
        [_answer([_claim(draft_claim, "CONTRADICTED", "not in evidence")]),
         _answer([_claim(rewrite_claim, "CONTRADICTED", "not in evidence")])],
        [_answer([_claim(draft_claim, "CONTRADICTED", "not in evidence", claim_id=1)]),
         _answer([_claim(rewrite_claim, "CONTRADICTED", "not in evidence", claim_id=1)])],
    )
    status, payload, text = dispatcher.SwarmDispatcher._apply_fact_gate(
        None, _Chat("# Headline\n\nrewritten draft"), "# Headline\n\nfirst draft", "evidence", [])

    assert status == "flagged"
    assert text == "# Headline\n\nfirst draft"
    assert payload["rewritten"] is False
    assert payload["claims"] == [{"claim": draft_claim, "evidence": "not in evidence"}]
    assert payload["certificates"][0]["claim"] == draft_claim
    assert payload["evidence_ledger"][0]["claim"] == draft_claim
    assert payload["agreement"]["mode"] == "two_reader"


# F4 recheck: only NEW two-reader downgrades count against a rewrite; a draft downgrade repeated in
# the re-check does not discard a genuine correction.

def test_dispatcher_recheck_rewrite_adopted_when_old_draft_downgrade_repeats(monkeypatch):
    draft_a = "Alpha ran for 100 yards."
    fixed_a = "Alpha ran for 88 yards."
    bravo = "Bravo threw 4 touchdowns."
    dispatcher, _first, _second, _calls = _dispatcher_two_reader(
        monkeypatch,
        [_answer([_claim(draft_a, "CONTRADICTED", "not in evidence"),
                  _claim(bravo, "CONTRADICTED", "not in evidence")]),
         _answer([_claim(fixed_a, "SUPPORTED", "88 yards"),
                  _claim(bravo, "CONTRADICTED", "not in evidence")])],
        [_answer([_claim(draft_a, "CONTRADICTED", "not in evidence", claim_id=1),
                  _claim(bravo, "SUPPORTED", "", claim_id=2)]),
         _answer([_claim(bravo, "SUPPORTED", "", claim_id=1)])],
    )
    status, payload, text = dispatcher.SwarmDispatcher._apply_fact_gate(
        None, _Chat("# Headline\n\nrewritten body"), "# Headline\n\nfirst draft", "evidence", [])

    assert status == "rewritten"
    assert text == "# Headline\n\nrewritten body"
    assert payload["rewritten"] is True
    assert payload["guarded"] == [{"claim": bravo, "evidence": "not in evidence",
                                   "guard": "two_reader_disagreement"}]
    assert payload["agreement"]["downgraded"] == 1
    assert payload["agreement"]["second_reader_calls"] == 1
    # The adopted rewrite's extras name the rewrite's claims, not the draft's.
    assert draft_a not in [c["claim"] for c in payload["certificates"]]
    assert fixed_a in [c["claim"] for c in payload["certificates"]]
    assert [entry["claim"] for entry in payload["evidence_ledger"]] == [bravo]


def test_dispatcher_mixed_new_downgrade_keeps_draft(monkeypatch):
    alpha = "Alpha ran for 100 yards."
    bravo = "Bravo threw 4 touchdowns."
    dispatcher, _first, _second, _calls = _dispatcher_two_reader(
        monkeypatch,
        [_answer([_claim(alpha, "CONTRADICTED", "not in evidence"),
                  _claim(bravo, "CONTRADICTED", "not in evidence")]),
         _answer([_claim(alpha, "CONTRADICTED", "not in evidence")])],
        [_answer([_claim(alpha, "CONTRADICTED", "not in evidence", claim_id=1),
                  _claim(bravo, "SUPPORTED", "", claim_id=2)]),
         _answer([_claim(alpha, "SUPPORTED", "", claim_id=1)])],
    )
    status, payload, text = dispatcher.SwarmDispatcher._apply_fact_gate(
        None, _Chat("# Headline\n\nrewritten body"), "# Headline\n\nfirst draft", "evidence", [])

    assert status == "flagged"
    assert text == "# Headline\n\nfirst draft"
    assert payload["rewritten"] is False
    assert payload["claims"] == [{"claim": alpha, "evidence": "not in evidence"}]
    assert payload["guarded"] == [{"claim": bravo, "evidence": "not in evidence",
                                   "guard": "two_reader_disagreement"}]


def test_dispatcher_adopts_when_two_confirmed_and_one_recheck_downgrade(monkeypatch):
    alpha = "Alpha ran for 100 yards."
    bravo = "Bravo threw 4 touchdowns."
    dispatcher, _first, _second, _calls = _dispatcher_two_reader(
        monkeypatch,
        [_answer([_claim(alpha, "CONTRADICTED", "not in evidence"),
                  _claim(bravo, "CONTRADICTED", "not in evidence")]),
         _answer([_claim(bravo, "CONTRADICTED", "not in evidence")])],
        [_answer([_claim(alpha, "CONTRADICTED", "not in evidence", claim_id=1),
                  _claim(bravo, "CONTRADICTED", "not in evidence", claim_id=2)]),
         _answer([_claim(bravo, "SUPPORTED", "", claim_id=1)])],
    )
    status, payload, text = dispatcher.SwarmDispatcher._apply_fact_gate(
        None, _Chat("# Headline\n\nrewritten body"), "# Headline\n\nfirst draft", "evidence", [])

    assert status == "rewritten"
    assert text == "# Headline\n\nrewritten body"
    assert payload["guarded"] == [{"claim": bravo, "evidence": "not in evidence",
                                   "guard": "two_reader_disagreement"}]
    assert payload["agreement"]["downgraded"] == 1
    assert [c["claim"] for c in payload["certificates"]] == [bravo]


def test_dispatcher_adopted_rewrite_extras_come_from_the_recheck(monkeypatch):
    draft_claim = "Draft error."
    rewrite_claim = "Rewrite is clean."
    dispatcher, _first, _second, _calls = _dispatcher_two_reader(
        monkeypatch,
        [_answer([_claim(draft_claim, "CONTRADICTED", "not in evidence")]),
         _answer([_claim(rewrite_claim, "SUPPORTED", "evidence text")])],
        [_answer([_claim(draft_claim, "CONTRADICTED", "not in evidence", claim_id=1)])],
    )
    status, payload, _text = dispatcher.SwarmDispatcher._apply_fact_gate(
        None, _Chat("# Headline\n\nrewritten body"), "# Headline\n\nfirst draft", "evidence", [])

    assert status == "rewritten"
    assert payload["rewritten"] is True
    assert payload["evidence_ledger"] == []
    assert [c["claim"] for c in payload["certificates"]] == [rewrite_claim]
    assert payload["certificates"][0]["verdict"] == "SUPPORTED"


# N1: reader 2 shares the dispatcher's CheckerSession across the draft and re-check.

def test_dispatcher_reuses_one_client_per_model_across_draft_and_recheck(monkeypatch):
    claim = "Draft error."
    dispatcher, _first, second, calls = _dispatcher_two_reader(
        monkeypatch,
        [_answer([_claim(claim, "CONTRADICTED", "not in evidence")]),
         _answer([_claim(claim, "CONTRADICTED", "not in evidence")])],
        [_answer([_claim(claim, "CONTRADICTED", "not in evidence", claim_id=1)]),
         _answer([_claim(claim, "UNSUPPORTED", "", claim_id=1)])],
    )
    status, _payload, _text = dispatcher.SwarmDispatcher._apply_fact_gate(
        None, _Chat("# Headline\n\nrewritten body"), "# Headline\n\nfirst draft", "evidence", [])

    assert status == "flagged"
    assert calls == ["fake-checker", "fake-second"]  # parent built fake-second twice
    assert len(second.models.prompts) == 2


def test_dispatcher_same_model_builds_one_shared_client_for_both_readers(monkeypatch):
    from newsroom import swarm_dispatcher

    claim = "Draft error."
    monkeypatch.setenv("FACT_GATE_TWO_READER", "1")
    monkeypatch.setenv("FACT_GATE_MODEL", "fake-checker")
    monkeypatch.delenv("FACT_GATE_SECOND_MODEL", raising=False)
    shared = _Client(
        _answer([_claim(claim, "CONTRADICTED", "not in evidence")]),                  # draft r1
        _answer([_claim(claim, "CONTRADICTED", "not in evidence", claim_id=1)]),       # draft r2
        _answer([_claim(claim, "CONTRADICTED", "not in evidence")]),                  # re-check r1
        _answer([_claim(claim, "SUPPORTED", "", claim_id=1)]),                        # re-check r2
    )
    built = []

    def factory(model):
        built.append(model)
        return shared, None

    monkeypatch.setattr(fact_gate, "client_for_model", factory)
    status, payload, text = swarm_dispatcher.SwarmDispatcher._apply_fact_gate(
        None, _Chat("# Headline\n\nrewritten body"), "# Headline\n\nfirst draft", "evidence", [])

    assert status == "flagged"
    assert text == "# Headline\n\nfirst draft"
    assert payload["rewritten"] is False
    assert built == ["fake-checker"]  # parent built it three times
    assert len(shared.models.prompts) == 4


# F5: certify_result keeps stored dispatcher counts/ok and certifies verdict-less stored claims.

def test_certify_result_preserves_dispatcher_counts_and_certifies_stored_claims():
    payload = {
        "model": "deepseek-v4.1-flash",
        "counts": {"SUPPORTED": 43, "CONTRADICTED": 2, "UNSUPPORTED": 1},
        "claims": [
            {"claim": "Washington is Dan Quinn's team", "evidence": "not in evidence"},
            {"claim": "The Bears ran for 219 yards against Carolina",
             "evidence": 'Bears "rush_yds_per_game": 113.0'},
        ],
        "claims_first": [],
        "guarded": [],
        "grounding": {"issues": []},
        "ok": False,
    }
    result = fga.certify_result(payload, "ev")

    assert result["counts"] == payload["counts"]
    assert result["ok"] is False
    assert len(result["evidence_ledger"]) == len(payload["claims"]) == 2
    assert len(result["certificates"]) == 2
    assert all(c["verdict"] == "CONTRADICTED" for c in result["claims"])
    assert all(cert["verdict"] == "CONTRADICTED" for cert in result["certificates"])
    assert result["certificates"][1]["numeric_check"]["status"] == "mismatch"


def test_certify_result_on_a_real_dispatcher_payload_keeps_counts_and_ledgers_claims(monkeypatch):
    claim = "Draft error."
    dispatcher, _first, _second, _calls = _dispatcher_two_reader(
        monkeypatch,
        [_answer([_claim(claim, "CONTRADICTED", "not in evidence")])],
        [_answer([_claim(claim, "CONTRADICTED", "not in evidence", claim_id=1)])],
    )
    status, payload, _text = dispatcher.SwarmDispatcher._apply_fact_gate(
        None, _Chat(), "# Headline\n\nbody", "evidence", [], rewrite_allowed=False)
    assert status == "flagged"
    assert len(payload["claims"]) == 1

    certified = fga.certify_result(payload, "evidence")
    assert certified["counts"] == payload["counts"]
    assert certified["counts"]["CONTRADICTED"] == 1
    assert certified["ok"] is False
    assert len(certified["evidence_ledger"]) == len(payload["claims"]) == 1
    assert certified["certificates"][0]["claim"] == claim


# F6: numeric certificates keep W-L pairs, compare all quote numbers, exclude identifiers/time.

@pytest.mark.parametrize("claim_text,quote,expected", [
    ("The Bengals finished 11-5.", "Cincinnati Bengals (ID: 24) 11-5, PF 460", "match"),
    ("The Panthers went 16-0", "Carolina Panthers (ID: 11) 16-0, PF 869", "match"),
    ("The Jets beat the Titans 24-21", "TEN 21 @ NYJ 24", "match"),
    ("He had -4 yards", "margin: -4", "match"),
    ("The Bengals finished 11-5.", "Cincinnati Bengals 10-6", "mismatch"),
    ("The Bears ran for 219 yards", 'Bears "rush_yds_per_game": 113.0', "mismatch"),
    ("Week 4: he ran for 88", "rush_yds: 88", "match"),
    ("Ranked No. 3 in 2036", "rank: 3", "match"),
])
def test_numeric_certificate_scores_records_identifiers_and_time(claim_text, quote, expected):
    cert = fga.build_certificate(
        {"claim": claim_text, "verdict": "SUPPORTED", "evidence": quote},
        fga.EvidenceIndex(quote))
    assert cert["numeric_check"]["status"] == expected


def test_numeric_certificate_keeps_true_negative_and_reports_keyed_matches_separately():
    cert = fga.build_certificate(
        {"claim": "He had -4 yards", "verdict": "SUPPORTED", "evidence": "margin: -4"},
        fga.EvidenceIndex("margin: -4"))
    numeric = cert["numeric_check"]
    assert numeric["claim_numbers"] == [-4.0]
    assert numeric["quote_numbers"] == [-4.0]
    assert numeric["keyed_matches"] == [-4.0]
    assert numeric["status"] == "match"

    keyed = fga.build_certificate(
        {"claim": "He threw for 300 yards in 2036", "verdict": "SUPPORTED",
         "evidence": "season: 2036, pass_yds: 300, note: 12"},
        fga.EvidenceIndex("season: 2036, pass_yds: 300, note: 12"))
    knum = keyed["numeric_check"]
    assert knum["claim_numbers"] == [300.0]
    assert 300.0 in knum["quote_numbers"] and 2036.0 not in knum["quote_numbers"]
    assert knum["keyed_matches"] == [300.0]
    assert knum["status"] == "match"
    fields = fga.extract_source_fields('Cincinnati Bengals (ID: 24) 11-5, PF 460')
    assert all(f["key"].lower() != "id" for f in fields)


@pytest.mark.parametrize("claim_text,quote,expected_claim,expected", [
    ("New England has a minus-72 point differential.", "diff -72", [-72.0], "match"),
    ("New England has a minus 72 point differential.", "diff -72", [-72.0], "match"),
    ("They were outscored by 72 points.", "diff -72", [-72.0], "match"),
    ("New England has a minus-72 point differential.", "diff 72", [-72.0], "mismatch"),
    ("The 49ers beat the Rams 20-17.", "SF 17 @ LAR 20", [20.0, 17.0], "match"),
    ("In the 2036 season he had 10 TD", "td: 10", [10.0], "match"),
    ("The 2036 Bears went 9-8", "Bears 9-8", [9.0, 8.0], "match"),
    ("Weeks 3 and 4: 200 yards", "yds: 200", [200.0], "match"),
    ("on 12/17/2036 he had 4 TD", "td: 4", [4.0], "match"),
    ("His 3rd straight win", "streak: 3", [3.0], "match"),
    ("The Bengals finished 11-5.", "Cincinnati Bengals 10-6", [11.0, 5.0], "mismatch"),
])
def test_numeric_certificate_f6_false_alarm_fixes(claim_text, quote, expected_claim, expected):
    cert = fga.build_certificate(
        {"claim": claim_text, "verdict": "SUPPORTED", "evidence": quote},
        fga.EvidenceIndex(quote))
    assert cert["numeric_check"]["claim_numbers"] == expected_claim
    assert cert["numeric_check"]["status"] == expected


# N2: tie the copied F1 hard rule to the real merge by differential fuzz through the merge itself.

def test_f1_hard_rule_agrees_with_real_merge_on_random_inputs():
    rnd = random.Random(5925)
    vocab = ["we", "win", "ball", "run", "the", "7", "Bears", "no", "won", "24-21"]
    absorbed = 0
    for _ in range(1500):
        def phrase(k):
            return " ".join(rnd.choice(vocab) for _ in range(rnd.randint(1, k)))

        claims = [
            {"claim": phrase(5), "verdict": rnd.choice(["CONTRADICTED", "SUPPORTED"]),
             "evidence": ""}
            for _ in range(rnd.randint(0, 3))
        ]
        issues = [
            {"claim": phrase(5), "verdict": "CONTRADICTED", "quote": phrase(3),
             "category": "quote_provenance", "check": "head_coach_quote"}
            for _ in range(rnd.randint(0, 3))
        ]
        merged, added = fact_gate.merge_grounding_findings(claims, issues)
        matchers = fga.deterministic_claim_matchers(
            {"claims": merged, "grounding": {"issues": added}})
        for issue in added:
            if not issue.get("already_claimed"):
                continue
            absorbed += 1
            cnorm = fga._claim_norm(issue.get("claim"))
            qnorm = fga._claim_norm(issue.get("quote"))
            assert cnorm or qnorm
            carriers = [
                c for c in merged
                if str(c.get("verdict") or "").upper() == "CONTRADICTED"
                and (fga._claim_norm(c.get("claim")) == cnorm
                     or (qnorm and fga._claim_norm(c.get("claim"))
                         and (qnorm in fga._claim_norm(c.get("claim"))
                              or fga._claim_norm(c.get("claim")) in qnorm)))
            ]
            assert carriers, (issue, merged)
            assert all(fga._is_hard(c, matchers) for c in carriers), (issue, carriers)
    assert absorbed > 100


# F7: the verified-set report drives fga.check and follows mutations in the agreement code.

def test_verified_set_policies_are_driven_through_fga_check(monkeypatch):
    seen = []
    original = fga.check

    def spy(*args, **kwargs):
        seen.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(fga, "check", spy)
    report = eval_tool.verified_set_report()
    assert len(seen) >= 50                       # 10 articles x 5 policies through check()
    assert any("upper bound" in note for note in report["notes"])
    oracle = next(r for r in report["scenarios"] if r["policy"] == "two_reader_oracle")
    assert oracle["driven_by"] == "fga.check with fake first/second-reader clients"


def test_verified_set_report_detects_broken_apply_agreement(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("agreement broken")

    monkeypatch.setattr(fga, "_apply_agreement", boom)
    report = eval_tool.verified_set_report()
    oracle = next(r for r in report["scenarios"] if r["policy"] == "two_reader_oracle")
    # Fail-open returns the first verdicts, so the oracle policy no longer removes the 2 FPs.
    assert oracle["fp"] == 2


def test_verified_set_report_detects_always_soft_hard(monkeypatch):
    monkeypatch.setattr(fga, "_is_hard", lambda claim, matchers: False)
    report = eval_tool.verified_set_report()
    deny = next(r for r in report["scenarios"] if r["policy"] == "two_reader_deny_all")
    assert deny["tp"] == 0


# F8: spans index the shown window, require token boundaries, and keep numeric signs/decimals.

@pytest.mark.parametrize("evidence,quote", [
    ("He had 124 yards", "24 yards"),
    ("Rush 1240", "24"),
    ("margin -4 points", "margin 4 points"),
    ("avg 3.5 sacks", "avg 3-5 sacks"),
    ("lost 13 - 5", "lost 13.5"),
])
def test_span_verification_rejects_embedded_matches_and_dropped_numeric_form(evidence, quote):
    assert fga.EvidenceIndex(evidence).span(quote)["verified"] is False


def test_span_verification_still_normalizes_comma_thousands():
    span = fga.EvidenceIndex("He won 1,204 yards").span("He won 1 204 yards")
    assert span["verified"] is True and span["match"] == "normalized"
    assert fga.EvidenceIndex("score 24–21 final").span("24-21")["verified"] is True
    assert fga.EvidenceIndex("margin: -4.").span("margin: -4")["verified"] is True


@pytest.mark.parametrize("evidence,quote", [
    ("1,204 yards", "204 yards"),
    ("diff -72", "72"),
    ("Ünal 5", "nal 5"),
    ("Peña ran", "a ran"),
    ("Rush 241", "24"),
])
def test_span_verification_f8_boundaries_and_accented_names(evidence, quote):
    assert fga.EvidenceIndex(evidence).span(quote)["verified"] is False


@pytest.mark.parametrize("evidence,quote", [
    ("He ran for 1,204 yards", "204 yards"),
    ("diff -72", "72"),
    ("Ünal 5", "nal 5"),
    ("Peña ran", "a ran"),
    ("Rush 241", "24"),
])
def test_span_verification_rejects_grouped_signs_accents_and_right_boundary(evidence, quote):
    assert fga.EvidenceIndex(evidence).span(quote)["verified"] is False


def test_span_verification_keeps_spaced_commas_dashes_and_punctuation():
    comma = fga.EvidenceIndex("won 1,204 yards").span("won 1 204")
    assert comma["verified"] is True and comma["match"] == "normalized"
    dash = fga.EvidenceIndex("score 24–21 final").span("24-21")
    assert dash["verified"] is True and dash["match"] == "normalized"
    punct = fga.EvidenceIndex("margin: -4.").span("margin: -4")
    assert punct["verified"] is True and punct["match"] == "exact"


def test_certificate_spans_index_the_shown_cut_window():
    evidence = "ASSIGNMENT\n\nTOOL t(a):\n" + "x " * 250000 + "SECRET LINE 42 yards" + " y" * 250000
    shown, cut, _missing = fact_gate.window_evidence_detail(evidence)
    assert cut is True and "SECRET LINE 42 yards" not in shown
    first = _Client(_answer([_claim("He had 42 yards", "SUPPORTED", "SECRET LINE 42 yards")]))
    result = fga.check("article", evidence, model="fake-checker", client=first,
                       second_client=_Client())
    cert = result["certificates"][0]
    assert cert["span_verified"] is False

    evidence2 = "ASSIGNMENT\n\nTOOL t(a):\n" + "x " * 250000 + "TAIL LINE 42 yards"
    shown2, cut2, _missing2 = fact_gate.window_evidence_detail(evidence2)
    assert cut2 is True and "TAIL LINE 42 yards" in shown2
    first2 = _Client(_answer([_claim("He had 42 yards", "SUPPORTED", "TAIL LINE 42 yards")]))
    result2 = fga.check("article", evidence2, model="fake-checker", client=first2,
                        second_client=_Client())
    cert2 = result2["certificates"][0]
    assert cert2["span_verified"] is True
    assert shown2[cert2["span_start"]:cert2["span_end"]] == "TAIL LINE 42 yards"


@pytest.mark.skipif(not ARCHIVE_RESULTS.exists(), reason="archived comparison run not present")
def test_stored_archive_replay_certificate_parse_rate_and_cost():
    report = eval_tool.stored_replay_report(include_archives=True)
    total = report["archives_total"]
    assert total["articles"] == 22
    assert total["claims"] == 884
    assert total["certificate_parse_rate"] == 1.0
    assert total["span_verified"] > 0
    assert total["articles_needing_second_call"] > 0
    assert total["second_prompt_tokens_est"] > 0
    assert total["first_prompt_tokens_est"] > 0
    for stats in report["archives"]:
        assert stats["certificates"] == stats["claims"]
        assert stats["certificate_parse_rate"] == 1.0
        assert stats["span_status"].get("verified", 0) > 0
