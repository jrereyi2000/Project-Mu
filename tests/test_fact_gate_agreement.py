"""G2/G3 fact-gate two-reader agreement + claim certificates (`newsroom/fact_gate_agreement.py`).

Offline only: fake google-genai clients, stored fixtures and the archived comparison payloads when
present. No database, PC or live model call.

Run: .venv/bin/pytest -m "not integration" tests/test_fact_gate_agreement.py
"""
import json
from pathlib import Path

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


def _claim(claim, verdict, evidence, derived=False):
    return {"claim": claim, "verdict": verdict, "evidence": evidence, "derived": derived}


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
    second = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))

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
    second = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))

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
    second = _Client(_answer([_claim(CARSON_CLAIM, "SUPPORTED", "Roster includes a receiver")]))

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
    second = _Client(_answer([_claim(CARSON_CLAIM, "UNSUPPORTED", "")]))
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
    second = _Client("not json at all", _answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))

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
    second = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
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
    second = _Client(_answer([_claim(CARSON_CLAIM, "CONTRADICTED", "not in evidence")]))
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
