"""Grounded quote provenance and deterministic fact checks (T-13, `newsroom/groundedness.py`).

Offline only: pure functions over article text and synthetic evidence; the fact-gate integration test
uses the same fake google-genai client as `tests/test_fact_gate.py` and never calls a real model.

Run: pytest -m "not integration" tests/test_quote_provenance.py
"""
import json

import pytest

from newsroom import fact_gate, groundedness


BRIEF_EVIDENCE = """ASSIGNMENT BRIEF:
{"season": 2036, "team": "Carolina Panthers",
 "head_coach": "Dave Canales (season 2 with the team; x)",
 "players": [{"name": "Bryce Young", "position": "QB", "team": "Carolina Panthers"},
             {"name": "Xavier Legette", "position": "WR", "team": "Carolina Panthers"}]}

TOOL get_press_conference(team_identifier="CAR"):
CAR Dave Canales: Week 5 vs ATL, W 24-17 (CLOSED)
Q joe: Coach, what happened?
A: We own it. We have to play better.
Q joe: And the run game?
OPENING: We have to establish the run.

TOOL get_player_season_stats(player_identifier="Bryce Young"):
{"name": "Bryce Young", "position": "QB", "team": "Carolina Panthers",
 "season_stats": {"passing": "4102 yds, 31 TD, 9 INT"}}
"""

RECORD_EVIDENCE = """ASSIGNMENT BRIEF:
{"season": 2036, "team": "Carolina Panthers", "head_coach": "Dave Canales"}

TOOL get_record_book(team_identifier="Carolina Panthers"):
{"season": 2036, "categories": [
  {"category": "season_rec_tds", "label": "Receiving TDs in a season",
   "nfl_all_time_record": [
     {"holder": "Trey Davis", "value": 29, "season": 2035, "team": "Carolina Panthers",
      "book_value": 34, "source_conflict": true},
     {"rank": 2, "holder": "Calvin Webb", "value": 27, "season": 2032, "team": "Detroit Lions"}]}]}
"""


# ------------------------------------------------------------------------------------ quote provenance

def test_a_head_coach_quote_from_the_tool_transcript_is_verbatim_and_voiced_safe():
    article = ('Dave Canales said, "We own it. We have to play better." '
               'He added, "We have to establish the run."')
    result = groundedness.analyze(article, BRIEF_EVIDENCE)
    quotes = result["quotes"]
    assert [q["provenance"] for q in quotes] == ["transcript", "transcript"]
    assert all(q["verified"] and q["voiced_safe"] for q in quotes)
    assert result["issues"] == []


def test_a_brief_exchange_answer_is_also_a_transcript_source():
    evidence = ('{"press_conference": {"subject": "Dave Canales", "exchanges": ['
                '{"reporter": "@beat", "question": "Coach?", "answer": "We own it."}]}}')
    result = groundedness.analyze('Dave Canales said, "We own it."', evidence)
    assert result["quotes"][0]["provenance"] == "transcript"
    assert result["quotes"][0]["matches_transcript"] is True


def test_curly_quotes_and_apostrophes_match_the_transcript():
    article = "Dave Canales said, \u201cWe own it. We have to play better.\u201d"
    result = groundedness.analyze(article, BRIEF_EVIDENCE)
    assert result["quotes"][0]["provenance"] == "transcript"
    assert result["quotes"][0]["verified"] is True


def test_an_invented_head_coach_quote_is_a_deterministic_contradiction():
    article = ('Head coach Dave Canales said, "We are going to score forty points tonight."')
    result = groundedness.analyze(article, BRIEF_EVIDENCE)
    quote = result["quotes"][0]
    assert quote["provenance"] == "invented_head_coach"
    assert quote["verified"] is False and quote["voiced_safe"] is False
    (issue,) = result["issues"]
    assert issue["verdict"] == "CONTRADICTED"
    assert issue["category"] == "quote_provenance"
    assert issue["check"] == "head_coach_quote"
    assert "not in press conference transcript" in issue["evidence"]
    assert "forty points" in issue["claim"]


def test_a_head_coach_quote_matching_other_evidence_is_still_not_transcript():
    """The head-coach rule is transcript-only, not merely 'somewhere in a tool result'."""
    evidence = (BRIEF_EVIDENCE + '\nTOOL get_team_context(team="CAR"):\n'
                '{"note": "Dave Canales said, We will be aggressive on fourth down."}')
    article = 'Dave Canales said, "We will be aggressive on fourth down."'
    result = groundedness.analyze(article, evidence)
    assert result["quotes"][0]["matches_evidence"] is True
    assert result["quotes"][0]["provenance"] == "invented_head_coach"
    assert result["issues"][0]["check"] == "head_coach_quote"


def test_a_declined_press_conference_without_a_transcript_still_forbids_coach_quotes():
    evidence = ('{"press_conference_note": "Coach Dave Canales did not take questions after Week 5 vs '
                'Atlanta; do not quote him on it."}')
    result = groundedness.analyze('Dave Canales said, "We will be ready."', evidence)
    assert result["quotes"][0]["provenance"] == "invented_head_coach"
    assert result["issues"][0]["check"] == "head_coach_quote"


def test_a_named_player_invented_quote_is_texture_by_default_and_strict_when_requested(monkeypatch):
    article = 'Bryce Young said, "We are going to win the division."'
    default = groundedness.analyze(article, BRIEF_EVIDENCE)
    quote = default["quotes"][0]
    assert quote["speaker_kind"] == "named_person"
    assert quote["provenance"] == "invented_named"
    assert quote["verified"] is False and quote["voiced_safe"] is False
    assert default["issues"] == []

    strict = groundedness.analyze(article, BRIEF_EVIDENCE, strict_named=True)
    assert strict["issues"][0]["check"] == "named_quote_strict"
    assert strict["issues"][0]["verdict"] == "CONTRADICTED"
    assert strict["issues"][0]["category"] == "quote_provenance"

    monkeypatch.setenv("GROUNDED_STRICT_NAMED_QUOTES", "1")
    env_strict = groundedness.analyze(article, BRIEF_EVIDENCE)
    assert env_strict["issues"][0]["check"] == "named_quote_strict"


def test_a_named_person_quote_present_verbatim_in_the_evidence_is_evidence_backed():
    evidence = '{"brief": {"gm_note": "Bryce Young is ready to take the next step."}}'
    article = 'Bryce Young said, "Bryce Young is ready to take the next step."'
    result = groundedness.analyze(article, evidence)
    assert result["quotes"][0]["provenance"] == "evidence_backed"
    assert result["quotes"][0]["verified"] is True
    assert result["quotes"][0]["voiced_safe"] is True


def test_anonymous_texture_and_unnamed_roles_are_allowed():
    article = ('One NFC executive told me, "They are the team to beat." '
               'A defensive coordinator said, "We are ready for the challenge."')
    result = groundedness.analyze(article, BRIEF_EVIDENCE)
    kinds = [(q["speaker_kind"], q["provenance"]) for q in result["quotes"]]
    assert kinds == [("anonymous", "anonymous_texture"), ("unnamed_role", "anonymous_texture")]
    assert result["issues"] == []


def test_a_title_quoted_phrase_is_unattributed_not_a_named_quote():
    article = "# 'The Car Is Out of Gas' \u2014 Inside the Baltimore Reckoning\n\nBody text."
    result = groundedness.analyze(article, BRIEF_EVIDENCE)
    assert result["quotes"][0]["speaker_kind"] == "unattributed"
    assert result["quotes"][0]["provenance"] == "unattributed"
    assert result["issues"] == []


def test_surname_only_attribution_resolves_to_a_known_head_coach():
    result = groundedness.analyze('Canales said, "We own it."', BRIEF_EVIDENCE)
    assert result["quotes"][0]["speaker"] == "Dave Canales"
    assert result["quotes"][0]["provenance"] == "transcript"


def test_quote_manifest_separates_safe_from_unsafe_quotes():
    article = ('Dave Canales said, "We own it. We have to play better." '
               'Bryce Young said, "We are going to win the division."')
    manifest = groundedness.quote_manifest(article, BRIEF_EVIDENCE)
    assert manifest["voiced_media_ok"] is False
    assert len(manifest["safe"]) == 1 and manifest["safe"][0]["speaker"] == "Dave Canales"
    assert len(manifest["unsafe"]) == 1 and manifest["unsafe"][0]["provenance"] == "invented_named"


# ------------------------------------------------- speaker attribution and whole-token matching (M-5472)

def _assert_unsupported_coach(article, evidence, expected_speaker):
    result = groundedness.analyze(article, evidence, strict_named=True)
    quote = result["quotes"][0]
    assert quote["provenance"] == "invented_head_coach"
    assert quote["verified"] is False and quote["voiced_safe"] is False
    assert result["summary"]["voiced_safe_quotes"] == 0
    assert len(result["issues"]) == 1
    issue = result["issues"][0]
    assert issue["check"] == "head_coach_quote"
    assert issue["category"] == "quote_provenance"
    assert issue["verdict"] == "CONTRADICTED"
    assert issue["speaker"] == expected_speaker
    return result


def test_two_json_transcript_subjects_do_not_lend_each_other_words():
    evidence = json.dumps({"press_conferences": [
        {"subject": "Dave Canales", "exchanges": [
            {"reporter": "@beat", "question": "Coach?", "answer": "We own it. We have to play better."}]},
        {"subject": "Andy Reid", "exchanges": [
            {"reporter": "@beat", "question": "Coach?", "answer": "We took our chances today."}]},
    ]})
    _assert_unsupported_coach('Dave Canales said, "We took our chances today."',
                              evidence, "Dave Canales")
    _assert_unsupported_coach('Andy Reid said, "We own it. We have to play better."',
                              evidence, "Andy Reid")
    # Matching positives: each coach's own approved answer is transcript and voiced-safe.
    for article in ('Dave Canales said, "We own it. We have to play better."',
                    'Andy Reid said, "We took our chances today."'):
        result = groundedness.analyze(article, evidence, strict_named=True)
        assert result["issues"] == []
        assert result["quotes"][0]["provenance"] == "transcript"
        assert result["quotes"][0]["verified"] is True
        assert result["quotes"][0]["voiced_safe"] is True


def test_two_press_tool_blocks_do_not_lend_each_other_words():
    evidence = """TOOL get_press_conference(team_identifier="CAR"):
CAR Dave Canales: Week 5 vs ATL, W 24-17 (CLOSED)
Q joe: Coach, what happened?
A: We own it. We have to play better.

TOOL get_press_conference(team_identifier="KC"):
KC Andy Reid: Week 1 vs ATL, W 24-17 (CLOSED)
Q joe: Coach, what happened?
A: We took our chances today.
"""
    _assert_unsupported_coach('Dave Canales said, "We took our chances today."',
                              evidence, "Dave Canales")
    _assert_unsupported_coach('Andy Reid said, "We own it. We have to play better."',
                              evidence, "Andy Reid")
    for article in ('Dave Canales said, "We own it. We have to play better."',
                    'Andy Reid said, "We took our chances today."'):
        result = groundedness.analyze(article, evidence, strict_named=True)
        assert result["issues"] == []
        assert result["quotes"][0]["provenance"] == "transcript"
        assert result["quotes"][0]["voiced_safe"] is True


def test_a_declined_coach_cannot_borrow_another_coachs_closed_presser():
    evidence = """ASSIGNMENT BRIEF:
{"season": 2036, "team": "Carolina Panthers",
 "press_conference_note": "Coach Dave Canales did not take questions after Week 5 vs Atlanta; do not quote him on it."}

TOOL get_press_conference(team_identifier="KC"):
KC Andy Reid: Week 1 vs ATL, W 24-17 (CLOSED)
Q joe: Coach?
A: We took our chances today.
"""
    _assert_unsupported_coach('Dave Canales said, "We took our chances today."',
                              evidence, "Dave Canales")
    positive = groundedness.analyze('Andy Reid said, "We took our chances today."',
                                    evidence, strict_named=True)
    assert positive["issues"] == []
    assert positive["quotes"][0]["provenance"] == "transcript"


def test_a_reporter_question_is_not_an_approved_answer_in_json_or_tool_text():
    json_evidence = json.dumps({"press_conference": {
        "subject": "Dave Canales",
        "exchanges": [{"reporter": "@beat",
                       "question": "We own it. We have to play better.",
                       "answer": "We have to establish the run."}]}})
    tool_evidence = """TOOL get_press_conference(team_identifier="CAR"):
CAR Dave Canales: Week 5 vs ATL, W 24-17 (CLOSED)
Q joe: We own it. We have to play better.
A: We have to establish the run.
"""
    for evidence in (json_evidence, tool_evidence):
        _assert_unsupported_coach('Dave Canales said, "We own it. We have to play better."',
                                  evidence, "Dave Canales")
        positive = groundedness.analyze('Dave Canales said, "We have to establish the run."',
                                        evidence, strict_named=True)
        assert positive["issues"] == []
        assert positive["quotes"][0]["provenance"] == "transcript"
        assert positive["quotes"][0]["voiced_safe"] is True
    # A reporter's question is not a named speaker's evidence either (it names the player, not his words).
    named_question = json.dumps({"press_conference": {
        "subject": "Dave Canales",
        "exchanges": [{"reporter": "@beat",
                       "question": "Bryce Young said we are ready to win the division.",
                       "answer": "We have to play better."}]}})
    wrong = groundedness.analyze('Bryce Young said, "We are ready to win the division."',
                                 named_question, strict_named=True)
    assert wrong["quotes"][0]["provenance"] == "invented_named"
    assert wrong["quotes"][0]["verified"] is False
    assert wrong["quotes"][0]["voiced_safe"] is False
    assert wrong["issues"][0]["check"] == "named_quote_strict"


def test_a_wrong_named_player_does_not_inherit_another_speakers_evidence():
    article = 'Bryce Young said, "We own it. We have to play better."'
    default = groundedness.analyze(article, BRIEF_EVIDENCE)
    quote = default["quotes"][0]
    assert quote["speaker"] == "Bryce Young" and quote["speaker_kind"] == "named_person"
    assert quote["provenance"] == "invented_named"
    assert quote["verified"] is False and quote["voiced_safe"] is False
    assert quote["matches_speaker_evidence"] is False
    assert default["issues"] == []
    assert default["summary"]["voiced_safe_quotes"] == 0

    strict = groundedness.analyze(article, BRIEF_EVIDENCE, strict_named=True)
    assert strict["issues"][0]["check"] == "named_quote_strict"
    assert strict["issues"][0]["speaker"] == "Bryce Young"
    assert strict["summary"]["voiced_safe_quotes"] == 0
    assert groundedness.quote_manifest(article, BRIEF_EVIDENCE, strict_named=True)["safe"] == []


def test_named_speaker_evidence_is_attributed_to_the_speaker_not_a_teammate():
    evidence = json.dumps({"players": [
        {"name": "Bryce Young", "quote": "We are ready to lead the offense."},
        {"name": "Xavier Legette", "quote": "We are ready to win the division."},
    ]})
    wrong = groundedness.analyze('Bryce Young said, "We are ready to win the division."',
                                 evidence, strict_named=True)
    assert wrong["quotes"][0]["provenance"] == "invented_named"
    assert wrong["quotes"][0]["verified"] is False
    assert wrong["quotes"][0]["voiced_safe"] is False
    assert wrong["issues"][0]["check"] == "named_quote_strict"

    right = groundedness.analyze('Bryce Young said, "We are ready to lead the offense."',
                                 evidence, strict_named=True)
    assert right["issues"] == []
    assert right["quotes"][0]["provenance"] == "evidence_backed"
    assert right["quotes"][0]["verified"] is True
    assert right["quotes"][0]["voiced_safe"] is True


@pytest.mark.parametrize("quote", [
    "We own it. We have to play bet",             # truncated last word ("bet" vs "better")
    "We own it. We have to play betterr",         # extra trailing character
    "e own it. We have to play better",           # starts inside the first word ("we")
    "We own it ... We have to establish the run.", # ellipsis across answer and opening
])
def test_quote_matching_requires_whole_tokens_and_stays_within_one_answer(quote):
    article = f'Dave Canales said, "{quote}"'
    _assert_unsupported_coach(article, BRIEF_EVIDENCE, "Dave Canales")


@pytest.mark.parametrize("article", [
    'Dave Canales said, "We own it. We have to play better."',
    'Dave Canales said, "we own it, we have to play better!"',
    'Dave Canales said, "We own it ... We have to play better."',
    'Dave Canales said, "We have to play better."',
])
def test_exact_phrases_punctuation_and_ordered_ellipses_match_transcript(article):
    result = groundedness.analyze(article, BRIEF_EVIDENCE, strict_named=True)
    assert result["issues"] == []
    assert result["quotes"][0]["provenance"] == "transcript"
    assert result["quotes"][0]["verified"] is True
    assert result["quotes"][0]["voiced_safe"] is True


# ------------------------------------------------------------------------------------ identity checks

def test_a_wrong_role_for_a_player_is_contradicted_by_the_evidence():
    article = "Bryce Young, the Panthers wide receiver, is ready."
    result = groundedness.analyze(article, BRIEF_EVIDENCE)
    (issue,) = result["issues"]
    assert issue["check"] == "identity_role"
    assert issue["category"] == "identity"
    assert "wide receiver" in issue["claim"]
    assert "QB" in issue["evidence"]


def test_a_wrong_team_for_a_player_is_contradicted_by_the_evidence():
    article = "Chicago Bears quarterback Bryce Young started the game."
    result = groundedness.analyze(article, BRIEF_EVIDENCE)
    (issue,) = result["issues"]
    assert issue["check"] == "identity_team"
    assert "CHI" in issue["claim"]
    assert "CAR" in issue["evidence"]


def test_a_wrong_head_coach_for_a_team_is_contradicted():
    article = "Carolina Panthers head coach Marcus Whitfield spoke."
    result = groundedness.analyze(article, BRIEF_EVIDENCE)
    (issue,) = result["issues"]
    assert issue["check"] == "head_coach_team"
    assert "Dave Canales" in issue["evidence"]


def test_a_head_coach_placed_with_the_wrong_team_is_contradicted():
    article = "The Chicago Bears' head coach Dave Canales spoke."
    result = groundedness.analyze(article, BRIEF_EVIDENCE)
    (issue,) = result["issues"]
    assert issue["check"] == "identity_team"
    assert "CAR" in issue["evidence"]


def test_correct_identity_assertions_and_historical_references_pass():
    evidence = BRIEF_EVIDENCE
    for article in (
        "Carolina Panthers quarterback Bryce Young started the game.",
        "The Carolina Panthers' head coach Dave Canales spoke.",
        "Former Panthers wide receiver Bryce Young, now with Chicago, reflected.",  # historical marker
    ):
        assert groundedness.analyze(article, evidence)["issues"] == []


def test_absence_from_the_evidence_is_never_an_identity_contradiction():
    article = "Unknown Rookie Player caught three passes."  # not in evidence at all
    assert groundedness.analyze(article, BRIEF_EVIDENCE)["issues"] == []


# ------------------------------------------------------------------------------------ record checks

def test_a_wrong_record_value_is_contradicted():
    article = "Xavier Legette broke the single-season receiving touchdown record of 30."
    result = groundedness.analyze(article, RECORD_EVIDENCE)
    (issue,) = result["issues"]
    assert issue["check"] == "record_value"
    assert issue["category"] == "record"
    assert "30" in issue["claim"]
    assert "Trey Davis 29" in issue["evidence"]


def test_the_reconciled_record_value_owns_over_a_stale_book_value():
    """D2: the season line owns the record, so the stale book_value 34 is not a legal citation."""
    article = "The single-season receiving touchdown record is 34."
    result = groundedness.analyze(article, RECORD_EVIDENCE)
    assert result["issues"][0]["check"] == "record_value"
    assert "29" in result["issues"][0]["evidence"]


def test_a_wrong_record_holder_is_contradicted():
    article = "Bryce Young's single-season receiving touchdown record of 29 is the mark."
    result = groundedness.analyze(article, RECORD_EVIDENCE)
    (issue,) = result["issues"]
    assert issue["check"] == "record_holder"
    assert "Trey Davis" in issue["evidence"]


def test_a_wrong_record_season_is_a_chronology_contradiction():
    article = "Trey Davis set the single-season receiving touchdown record of 29 in 2033."
    result = groundedness.analyze(article, RECORD_EVIDENCE)
    (issue,) = result["issues"]
    assert issue["check"] == "record_season"
    assert "2033" in issue["claim"] and "2035" in issue["evidence"]


def test_a_correct_record_claim_passes():
    article = "Trey Davis owns the single-season receiving touchdown record of 29."
    assert groundedness.analyze(article, RECORD_EVIDENCE)["issues"] == []


def test_a_record_prediction_is_not_checked_as_a_fact():
    article = "Xavier Legette could break the receiving touchdown record with 30 this year."
    assert groundedness.analyze(article, RECORD_EVIDENCE)["issues"] == []


def test_malformed_evidence_never_raises_and_fails_open():
    result = groundedness.analyze('Dave Canales said, "We are ready."', "not json {{{ [broken")
    assert result["quotes"][0]["provenance"] in ("invented_head_coach", "invented_named", "unattributed")
    # malformed evidence is no positive contradiction for identity/record
    assert all(i["category"] == "quote_provenance" for i in result["issues"])


# ------------------------------------------------------------------------------------ fact-gate merge

class _Response:
    def __init__(self, text):
        self.text = text
        self.candidates = []


class _Models:
    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []

    def generate_content(self, model=None, contents=None, config=None):
        self.prompts.append(contents)
        return _Response(self.answers.pop(0))


class _Client:
    def __init__(self, *answers):
        self.models = _Models(answers)


def _answer(claims):
    return json.dumps({"claims": claims, "note": "ok"})


def test_fact_gate_merges_deterministic_findings_and_exposes_provenance():
    article = ('Head coach Dave Canales said, "Totally invented words." '
               'Carolina Panthers head coach Marcus Whitfield spoke.')
    client = _Client(_answer([]), _answer([]))
    result = fact_gate.check(article, BRIEF_EVIDENCE, model="fake-checker", client=client)
    assert result["ok"] is False
    assert result["counts"]["CONTRADICTED"] == 2
    checks = {c.get("check") for c in result["claims"]}
    assert checks == {"head_coach_quote", "head_coach_team"}
    assert len(result["quote_provenance"]) == 1
    assert result["quote_provenance"][0]["provenance"] == "invented_head_coach"
    assert result["grounding"]["summary"]["issues"] == 2


def test_fact_gate_does_not_double_count_a_claim_the_checker_already_caught():
    article = 'Head coach Dave Canales said, "Totally invented words."'
    checker_claims = [{
        "claim": 'Head coach Dave Canales said "Totally invented words."',
        "verdict": "CONTRADICTED",
        "evidence": "not in press conference transcript",
        "derived": False,
    }]
    client = _Client(_answer(checker_claims))
    result = fact_gate.check(article, BRIEF_EVIDENCE, model="fake-checker", client=client)
    assert result["counts"]["CONTRADICTED"] == 1
    assert any(i.get("already_claimed") for i in result["grounding"]["issues"])


def test_rewrite_prompt_keeps_the_generic_rule_and_adds_quote_guidance():
    contradicted = [
        {"claim": 'Head-coach quote: "Totally invented words."',
         "verdict": "CONTRADICTED", "evidence": "not in press conference transcript",
         "derived": False, "category": "quote_provenance", "check": "head_coach_quote"},
    ]
    prompt = fact_gate.rewrite_prompt(contradicted)
    assert "press conference transcript" in prompt
    assert "never invent a head-coach quote" in prompt
    assert "(quote_provenance)" in prompt or "[quote_provenance]" in prompt
    # The generic rule stays intact for ordinary contradictions.
    ordinary = fact_gate.rewrite_prompt([
        {"claim": "A wrong number.", "verdict": "CONTRADICTED", "evidence": "29",
         "derived": False}])
    assert "never invent a head-coach quote" not in ordinary


def test_the_rubric_requires_quote_record_and_identity_checks():
    rubric = fact_gate.build_rubric()
    assert "a head coach may be quoted ONLY word for word from a press conference transcript" in rubric
    assert "record holder, value or season" in rubric
    assert "misidentified player, coach, team or season" in rubric
    assert "allowed creative texture" in rubric


def test_a_generic_a_coach_said_is_anonymous_texture_not_a_head_coach_quote():
    result = groundedness.analyze('A coach said, "They are a tough team to prepare for."', BRIEF_EVIDENCE)
    assert result["quotes"][0]["speaker_kind"] == "anonymous"
    assert result["quotes"][0]["provenance"] == "anonymous_texture"
    assert result["issues"] == []


def test_the_writer_prompt_adds_the_d54_quote_and_canon_rule():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "newsroom" / "swarm_dispatcher.py").read_text()
    assert "CANON, QUOTES & TEXTURE (D54):" in src
    assert "A head coach is quoted only from his press conference transcript, word for word" in src
    assert "canonical quote ledger or press transcript" in src
    assert "`get_quotes`, `quote_ledger`, `press_conference`" in src
    assert "No invented named quotes" in src
    assert "Do not invent anonymous sources" in src
    assert "Do not invent snaps, play calls, pressures, coverages" in src
    # The T-13 conflicting instructions are gone from the prompt.
    for old in ("QUOTE PROVENANCE & GROUNDEDNESS RULE:", "Anonymous colour",
                "invent the texture", "may be quoted as before", "GAME SCRIPTS ARE CANON"):
        assert old not in src
