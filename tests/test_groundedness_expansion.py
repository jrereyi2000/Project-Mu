"""G1 deterministic groundedness expansion tests (`newsroom/groundedness.py`).

Covers explicit scores/results, stat-line numbers, standings/awards, injury status and transaction
terms, plus clean-archive replay and fact-gate integration. Offline only: pure functions over
article text and synthetic evidence; no database, PC or model call.

Run: .venv/bin/pytest -m "not integration" tests/test_groundedness_expansion.py
"""
import json
from pathlib import Path

import pytest

from newsroom import fact_gate, groundedness


BRIEF_EVIDENCE = """ASSIGNMENT BRIEF:
{"season": 2036, "calendar_week": 18, "recap_week": 17,
 "recap_slate": {"week": 17, "status": "COMPLETED", "all_games": [
   {"game_id": 4082, "matchup": "Titans 24 @ Jets 21", "away_team": "Titans (ID: 13)",
    "home_team": "Jets (ID: 18)", "away_score": 24, "home_score": 21, "margin": 3},
   {"game_id": 4077, "matchup": "Broncos 27 @ Saints 30", "away_team": "Broncos (ID: 31)",
    "home_team": "Saints (ID: 29)", "away_score": 27, "home_score": 30, "margin": 3}
 ]},
 "standout_performances": [
   {"player": "C. Burr (QB, Texans)", "week_earned": 17, "stats": "402 pass yds, 3 pass TD, 26 rush yds, 1 rush TD"},
   {"player": "J. Smith (WR, Cardinals)", "week_earned": 17, "stats": "259 rec yds, 2 rec TD"}
 ],
 "season_landscape": {"division_standings": {
   "AFC East": [
     "New York Jets (ID: 18) 8-8, PF 469, PA 406, diff +63 | 5-Yr: 3-6-8-10-8",
     "New England Patriots (ID: 17) 8-8, PF 323, PA 395, diff -72 | 5-Yr: 12-10-10-12-10",
     "Miami Dolphins (ID: 19) 5-11, PF 388, PA 413, diff -25",
     "Buffalo Bills (ID: 20) 5-11, PF 322, PA 452, diff -130"
   ],
   "NFC South": [
     "Carolina Panthers (ID: 2) 16-0, PF 869, PA 295, diff +574",
     "New Orleans Saints (ID: 29) 8-8, PF 400, PA 410, diff -10"
   ]
 }},
 "league_transactions": {
   "notable_moves": [
     "Week 18 · SIGNED · Lions signed WR Otis Jones (free agent): 1 year, $8.18M · notable: no",
     "Week 4 · RELEASED · Panthers released CB Tariq Banks: dead money $1.2M · free agent since Week 4 · notable: yes",
     "Week 6 · EXTENDED · Chiefs extended QB Victor Hale: 4 years, $88M total, new deal starts 2037 · notable: yes"
   ]
 },
 "league_trades": {"executed_trades": [
   "Week 4 · TRADE (executed) · Jets acquired WR Garrett Wilson ($12.5M cap hit this season) from the Patriots; Patriots acquired CB Sauce Gardner ($9M cap hit this season) from the Jets · cap this season: Jets +$3.5M, Patriots -$3.5M"
 ]}
}

TOOL get_player_season_stats(player_identifier="Bryce Young"):
{"name": "Bryce Young", "position": "QB", "team": "Carolina Panthers",
 "season_stats": {"passing": "4102 yds, 31 TD, 9 INT", "rushing": "200 yds, 2 TD"}}

TOOL get_player_season_stats(player_identifier="Marquis Darby"):
{"name": "Marquis Darby", "position": "MIKE", "team": "Carolina Panthers",
 "season_stats": {"defense": "132 tkl, 2 sacks, 19 TFL, 5 INT, 7 PD, 1 def TD; 121 INT return yds (90 solo, 42 assisted)"}}

TOOL get_game_box_score(game_id=4082):
{"matchup": "Chargers 24 @ Steelers 31", "week": 17,
 "key_performances": [
   "R. Nichols (QB, Steelers): 246 pass yds, 2 TD, 0 INT. 3 rush yds, 0 TD.",
   "B. Gore (HB, Steelers): 78 rush yds, 2 TD. 4 rec, 18 rec yds, 0 TD."
 ],
 "defensive_performances": ["A. Defender (LB, Steelers): 6 tkl, 1 sack, 2 TFL, 1 INT, 0 PD, 0 FF"]}

TOOL get_team_season_schedule(team_identifier="CAR"):
{"team": "Carolina Panthers", "season": 2036, "record": "16-0", "points_for": 869,
 "points_against": 295, "point_differential": "+574",
 "season_schedule": [{"week": 17, "game_id": 4070, "matchup": "@ Washington Commanders (ID: 22)",
                      "outcome": "W 41-17", "margin": 24, "status": "COMPLETED"}]}

TOOL get_player_career(player_identifier="George Crawford"):
{"player": "George Crawford", "awards": ["2035 MVP", "2034 MVP", "2034 Super Bowl MVP"], "seasons": []}

TOOL get_team_history(team_identifier="CAR"):
{"team": "Carolina Panthers", "seasons": [
  {"season": 2035, "wins": 12, "losses": 5, "ties": 0, "division_place": 1,
   "awards": ["MVP: George Crawford", "First Team All-Pro: Trey'Mane Davis"]}
], "totals": {}}

TOOL get_coach_profile(team_identifier="CAR"):
{"season": 2036, "team": "Carolina Panthers", "coach": "Dave Canales", "coach_of_the_year": [2033]}

TOOL get_team_injury_report(team_identifier="CAR"):
{"team": "Carolina Panthers", "team_abbr": "CAR", "season": 2036, "week": 15,
 "total_injured": 2, "key_injuries_count": 2, "injuries": [
   {"player_name": "Dave Canales", "position": "SS", "overall_rating": 91, "is_starter": true,
    "is_key_injury": true, "injury_type": "BROKEN FINGER", "duration": "WEEK TO WEEK",
    "weeks_remaining": 1, "is_ir": false},
   {"player_name": "Marquis Darby", "position": "MIKE", "overall_rating": 89, "is_starter": true,
    "is_key_injury": true, "injury_type": "TORN ACL", "duration": "SEASON",
    "weeks_remaining": 10, "is_ir": true}
 ]}

TOOL get_player_contract(player_identifier="Dante Cole"):
{"player": "Dante Cole", "position": "WR", "season": 2036, "team": "Lions",
 "contract": {"player": "Dante Cole (WR)", "cap_hit_this_season": "$4.2M", "length": 4,
              "years_remaining": 3, "through": 2039, "total_value": "$60M", "bonus": "$12M",
              "cut_savings": "$6M", "cut_penalty": "$10M", "no_trade_clause": false,
              "incentive": "none", "basis": "from the signing"}}
"""


def _checks(article, evidence=BRIEF_EVIDENCE, category=None, **kwargs):
    result = groundedness.analyze(article, evidence, **kwargs)
    issues = result["issues"]
    if category:
        issues = [i for i in issues if i.get("category") == category]
    return issues


def _check(article, evidence=BRIEF_EVIDENCE, category=None):
    issues = _checks(article, evidence, category)
    assert len(issues) == 1, issues
    return issues[0]


# ------------------------------------------------------------------------------------ scores/results

def test_wrong_final_score_is_contradicted_by_the_recap_slate():
    issue = _check("The Titans beat the Jets 17-24 on Sunday.", category="game_result")
    assert issue["check"] == "game_score"
    assert "24 @ NYJ 21" in issue["evidence"]


def test_wrong_game_winner_is_contradicted():
    issue = _check("The Jets beat the Titans 24-21 on Sunday.", category="game_result")
    assert issue["check"] == "game_winner"
    assert "Titans" in issue["claim"] and "Jets" in issue["claim"]
    assert "TEN 24 @ NYJ 21" in issue["evidence"]


def test_correct_final_score_and_winner_pass():
    for article in (
        "The Titans beat the Jets 24-21 on Sunday.",
        "The Jets fell to the Titans 24-21.",
        "Denver lost 30-27 in overtime on Sunday.",
    ):
        # The last sentence has only one team named; scope is fail-open.
        assert _checks(article, category="game_result") == []


def test_halftime_lead_and_partial_scores_are_not_final_scores():
    for article in (
        "The Titans led the Jets 14-3 at halftime.",
        "The Jets trailed the Titans 10-6 early in the second quarter.",
        "The Titans built a 14-3 lead over the Jets.",
        "Baltimore led Cleveland 9-0 at half before winning.",
    ):
        assert _checks(article, category="game_result") == []


def test_a_record_against_a_team_is_not_a_game_score():
    assert _checks("The Jets are 3-5 in one-score games.", category="game_result") == []
    assert _checks("The Panthers went to 16-0 with a plus-574 point differential.", category="game_result") == []


def test_box_score_matchup_and_schedule_results_are_evidence():
    score_issue = _check("The Steelers beat the Chargers 24-31 on Sunday.", category="game_result")
    assert score_issue["check"] == "game_score"
    assert "LAC 24 @ PIT 31" in score_issue["evidence"]
    assert _checks("The Panthers beat the Commanders 41-17 in Week 17.",
                   category="game_result") == []
    sched_issue = _check("The Commanders beat the Panthers 41-17 in Week 17.",
                         category="game_result")
    assert sched_issue["check"] == "game_winner"
    assert "CAR 41 @ WAS 17" in sched_issue["evidence"]


def test_team_records_attached_to_name_or_parenthesized_are_not_final_scores():
    for article in (
        "The Titans beat the 8-8 Jets 24-21.",
        "The Titans (9-7) beat the Jets (8-8) 24-21.",
        "The 8-8 Jets lost to the Titans 24-21.",
    ):
        assert _checks(article, category="game_result") == [], article
    wrong = _check("The Titans beat the 8-8 Jets 31-10.", category="game_result")
    assert wrong["check"] == "game_score"
    assert "24 @ NYJ 21" in wrong["evidence"]


def test_historical_season_references_do_not_borrow_current_season_evidence():
    for article in (
        "The Jets beat the Titans 31-10 in Week 17 of 2035.",
        "Last season, the Jets beat the Titans 31-10.",
        "The Jets beat the Titans 31-10 last year.",
    ):
        assert _checks(article, category="game_result") == [], article
    assert _checks("The Jets went 10-7 in 2035.", category="standings") == []
    # Current wrong score and record still catch.
    assert _check("The Titans beat the Jets 31-10.", category="game_result")["check"] == "game_score"
    assert _check("The Jets went 9-7 in 2036.", category="standings")["check"] == "team_record"


def test_two_seasons_same_teams_week_use_only_the_matching_season():
    evidence = (
        'ASSIGNMENT BRIEF:\n{"season": 2036}\n'
        'TOOL get_weekly_slate({"season": 2035, "week": 17, "games": ['
        '{"matchup": "Titans 31 @ Jets 10"}]})\n'
        'TOOL get_weekly_slate({"season": 2036, "week": 17, "games": ['
        '{"matchup": "Titans 24 @ Jets 21"}]})\n')
    assert _checks("The Titans beat the Jets 31-10 in Week 17 of 2035.",
                   evidence, category="game_result") == []
    assert _checks("The Titans beat the Jets 24-21 in Week 17 of 2036.",
                   evidence, category="game_result") == []
    wrong_2035 = _check("The Jets beat the Titans 31-10 in Week 17 of 2035.",
                        evidence, category="game_result")
    assert wrong_2035["check"] == "game_winner"
    assert "TEN 31 @ NYJ 10" in wrong_2035["evidence"]
    # Without a season the two conflicting games are ambiguous, so no flag.
    assert _checks("The Titans beat the Jets 31-10.", evidence, category="game_result") == []


def test_team_records_are_scoped_by_season_and_conflicts_stay_silent():
    evidence = (
        'ASSIGNMENT BRIEF:\n{"season": 2036}\n'
        'TOOL get_team_season_schedule(team_identifier="NYJ"):\n'
        '{"team": "New York Jets", "season": 2035, "record": "10-7", '
        '"points_for": 400, "points_against": 380, "point_differential": "+20", '
        '"season_schedule": []}\n'
        'TOOL get_team_season_schedule(team_identifier="NYJ"):\n'
        '{"team": "New York Jets", "season": 2036, "record": "8-8", '
        '"points_for": 469, "points_against": 406, "point_differential": "+63", '
        '"season_schedule": []}\n')
    assert _checks("The Jets went 10-7 in 2035.", evidence, category="standings") == []
    wrong = _check("The Jets went 9-6 in 2035.", evidence, category="standings")
    assert wrong["check"] == "team_record" and "10-7" in wrong["evidence"]
    assert _checks("The Jets are 9-7.", evidence, category="standings") == []
    conflict = (
        'ASSIGNMENT BRIEF:\n{"season": 2036}\n'
        'TOOL get_team_season_schedule(team_identifier="NYJ"):\n'
        '{"team": "New York Jets", "season": 2036, "record": "8-8", "season_schedule": []}\n'
        'TOOL get_team_season_schedule(team_identifier="NYJ"):\n'
        '{"team": "New York Jets", "season": 2036, "record": "9-7", "season_schedule": []}\n')
    assert _checks("The Jets went 10-7 in 2036.", conflict, category="standings") == []


def test_a_different_week_never_borrows_this_weeks_game():
    # Evidence has the Week 17 Titans/Jets game; a Week 5 claim has no matching evidence game.
    assert _checks("The Titans beat the Jets 31-10 back in Week 5.", category="game_result") == []


def test_an_unretrieved_game_is_never_a_contradiction():
    assert _checks("The Bears beat the Packers 30-13 on Sunday.", category="game_result") == []


# ------------------------------------------------------------------------------------ stat lines

def test_wrong_season_stat_line_is_contradicted():
    issue = _check("Bryce Young threw for 4,000 yards this season.", category="stat_line")
    assert issue["check"] == "stat_value"
    assert "4102" in issue["evidence"]
    assert "Bryce Young" in issue["claim"]


def test_correct_season_stat_line_passes():
    assert _checks("Bryce Young threw for 4,102 yards this season.", category="stat_line") == []
    assert _checks("Bryce Young ran for 200 yards and 2 touchdowns this season.",
                   category="stat_line") == []


def test_single_game_box_score_stat_line_is_checked_and_corrected():
    wrong = _check("R. Nichols threw for 250 yards last week.", category="stat_line")
    assert "246" in wrong["evidence"]
    assert _checks("R. Nichols threw for 246 yards and 2 touchdowns last week.",
                   category="stat_line") == []
    wrong_b = _check("B. Gore ran for 80 yards last week.", category="stat_line")
    assert "78" in wrong_b["evidence"]
    assert _checks("B. Gore ran for 78 yards last week.", category="stat_line") == []
    assert _checks("B. Gore caught 4 passes for 18 yards last week.", category="stat_line") == []


def test_standout_performance_stat_line_is_checked():
    wrong = _check("C. Burr threw for 403 yards last week.", category="stat_line")
    assert "402" in wrong["evidence"]
    assert _checks("C. Burr threw for 402 yards and 3 touchdowns last week.",
                   category="stat_line") == []


def test_a_game_claim_is_not_contradicted_by_a_season_total():
    # Evidence has Young's season total 4102; a single-game claim of 402 lacks a game line.
    assert _checks("Bryce Young threw for 402 yards against the Jets last week.",
                   category="stat_line") == []
    assert _checks("Bryce Young threw for 4,102 yards against the Jets last week.",
                   category="stat_line") == []


def test_defensive_stat_line_does_not_confuse_interception_return_yards():
    # 5 INT + 121 INT return yds must parse as 5 interceptions, not 121.
    assert _checks("Marquis Darby recorded 5 interceptions this season.", category="stat_line") == []
    wrong = _check("Marquis Darby recorded 7 interceptions this season.", category="stat_line")
    assert "5" in wrong["evidence"]
    assert _checks("Marquis Darby racked up 19 tackles for loss this season.",
                   category="stat_line") == []


def test_approximate_per_game_and_hedged_stat_claims_are_skipped():
    for article in (
        "Drake Maye was held to under 100 passing yards last week.",
        "Bryce Young averaged about 250 passing yards per game this season.",
        "Bryce Young threw for nearly 4,100 yards this season.",
    ):
        assert _checks(article, BRIEF_EVIDENCE + '\nTOOL get_game_box_score(game_id=4082):\n'
                       '{"matchup": "Patriots 13 @ Cardinals 34", "week": 17, "key_performances": '
                       '["D. Maye (QB, Patriots): 94 pass yds, 0 TD, 1 INT."]}',
                       category="stat_line") == []


def test_ambiguous_surname_is_not_assigned_to_one_player():
    evidence = json.dumps({"season": 2036, "standout_performances": [
        {"player": "J. Smith (WR, Cardinals)", "week_earned": 17, "stats": "259 rec yds, 2 rec TD"},
        {"player": "T. Smith (WR, Texans)", "week_earned": 17, "stats": "80 rec yds, 1 rec TD"}]})
    assert _checks("Smith caught for 99 yards last week.", evidence, category="stat_line") == []


# ------------------------------------------------------------------------------------ standings

def test_wrong_team_record_is_contradicted_and_correct_record_passes():
    wrong = _check("The Jets are 9-7.", category="standings")
    assert wrong["check"] == "team_record"
    assert "8-8" in wrong["evidence"]
    assert _checks("The Jets are 8-8.", category="standings") == []
    assert _checks("The Panthers sit at 16-0.", category="standings") == []


def test_one_score_game_records_are_not_overall_records():
    assert _checks("The Ravens are 7-2 in one-score games.", category="standings") == []
    assert _checks("The Jets have a 3-5 record in one-score games.", category="standings") == []


def test_wrong_division_leader_is_contradicted_and_correct_leader_passes():
    wrong = _check("The Patriots lead the AFC East.", category="standings")
    assert wrong["check"] == "division_leader"
    assert "NYJ" in wrong["evidence"]
    assert _checks("The Jets lead the AFC East.", category="standings") == []
    assert _checks("The Panthers have locked up the NFC South.", category="standings") == []


def test_point_differential_sign_and_value_are_checked():
    wrong = _check("The Panthers have a plus-570 point differential.", category="standings")
    assert wrong["check"] == "point_differential"
    assert "+574" in wrong["evidence"]
    assert _checks("The Panthers own a plus-574 point differential.", category="standings") == []
    assert _checks("The Patriots sit with a minus-72 point differential.", category="standings") == []
    wrong_sign = _check("The Patriots own a plus-72 point differential.", category="standings")
    assert "+72" in wrong_sign["claim"]


def test_a_team_named_only_as_a_location_does_not_own_the_differential():
    assert _checks("Eight-eight with a minus-72 point differential and a 34-6 home burial by Arizona exposes it.",
                   category="standings") == []


# ------------------------------------------------------------------------------------ awards

def test_wrong_award_winner_is_contradicted_and_correct_winner_passes():
    wrong = _check("Patrick Mahomes won the 2035 MVP.", category="award")
    assert wrong["check"] == "award_winner"
    assert "George Crawford" in wrong["evidence"]
    assert _checks("George Crawford won the 2035 MVP.", category="award") == []
    assert _checks("Trey'Mane Davis was named First Team All-Pro in 2035.", category="award") == []


def test_reigning_and_back_to_back_awards_infer_the_previous_season():
    assert _checks("Back-to-back MVP George Crawford finished with 5,555 yards.",
                   category="award") == []
    wrong = _check("Arizona quarterback Fernando Mendoza is the reigning MVP.",
                   category="award")
    assert "George Crawford" in wrong["evidence"]


def test_award_predictions_races_and_generic_all_pro_are_not_checked():
    for article in (
        "George Crawford is going to win MVP the way the Bulls won the Finals.",
        "The MVP race is down to George Crawford and Fernando Mendoza.",
        "Trey'Mane Davis earned All-Pro recognition.",
    ):
        assert _checks(article, category="award") == []


def test_coach_of_the_year_winner_from_coach_profile():
    assert _checks("Dave Canales won Coach of the Year in 2033.", category="award") == []
    # No 2034 COTY row exists in the evidence, so absence stays fail-open.
    assert _checks("Dave Canales won Coach of the Year in 2034.", category="award") == []


# ------------------------------------------------------------------------------------ injuries

def test_ir_claim_contradicts_a_non_ir_injury_row_and_passes_when_true():
    issue = _check("Dave Canales was placed on injured reserve.", category="injury")
    assert issue["check"] == "injury_ir"
    assert "not on IR" in issue["evidence"]
    assert _checks("Marquis Darby was placed on injured reserve.", category="injury") == []


def test_weeks_remaining_claim_is_checked():
    issue = _check("Dave Canales will miss 3 weeks.", category="injury")
    assert issue["check"] == "injury_weeks"
    assert "1 weeks remaining" in issue["evidence"]
    assert _checks("Dave Canales will miss 1 week.", category="injury") == []


def test_duration_claims_week_to_week_vs_season():
    wrong = _check("Dave Canales is out for the season.", category="injury")
    assert wrong["check"] == "injury_duration"
    assert "week to week" in wrong["evidence"].lower()
    assert _checks("Dave Canales is week to week.", category="injury") == []
    assert _checks("Marquis Darby is out for the season.", category="injury") == []
    wrong_ir = _check("Marquis Darby is week to week.", category="injury")
    assert wrong_ir["check"] == "injury_duration"
    assert "SEASON" in wrong_ir["evidence"]


def test_injury_claim_for_a_player_without_an_evidence_row_is_fail_open():
    assert _checks("Unknown Player was placed on injured reserve.", category="injury") == []


# ------------------------------------------------------------------------------------ transactions

def test_contract_terms_years_and_money_are_checked():
    wrong_years = _check("Otis Jones signed a 2-year deal with the Lions.", category="transaction")
    assert wrong_years["check"] == "transaction_terms"
    assert _checks("Otis Jones signed a one-year, $8.18 million deal with the Lions.",
                   category="transaction") == []
    wrong_money = _check("Otis Jones signed a one-year, $12 million deal with the Lions.",
                         category="transaction")
    assert wrong_money["check"] == "transaction_terms"
    assert "$8,180,000" in wrong_money["evidence"]


def test_contract_json_terms_are_checked():
    wrong = _check("Dante Cole signed a 5-year, $60 million contract.", category="transaction")
    assert wrong["check"] == "transaction_terms"
    assert _checks("Dante Cole signed a 4-year, $60 million contract.", category="transaction") == []


def test_move_type_and_team_are_checked():
    wrong_type = _check("Tariq Banks signed a new deal with the Panthers.", category="transaction")
    assert wrong_type["check"] == "transaction_move"
    wrong_team = _check("Otis Jones signed a one-year deal with the Giants.",
                        category="transaction")
    assert wrong_team["check"] == "transaction_team"


def test_executed_trade_destination_and_origin_are_checked():
    wrong = _check("Garrett Wilson was traded to the Giants.", category="transaction")
    assert wrong["check"] == "trade_team"
    assert _checks("Garrett Wilson was traded to the Jets.", category="transaction") == []
    assert _checks("The Jets acquired Garrett Wilson from the Patriots.",
                   category="transaction") == []
    wrong_from = _check("The Jets acquired Garrett Wilson from the Giants.",
                        category="transaction")
    assert wrong_from["check"] == "trade_team"


def test_rumors_and_predictions_are_not_transaction_contradictions():
    for article in (
        "The Giants are rumored to have interest in Otis Jones.",
        "The Jets discussed a trade for Garrett Wilson with the Patriots.",
        "Otis Jones could sign a two-year, $12 million deal with the Lions.",
    ):
        assert _checks(article, category="transaction") == []


# ------------------------------------------------------------------------------------ integration / fail-open

def test_malformed_evidence_never_raises_and_fails_open_for_g1():
    result = groundedness.analyze(
        "The Jets beat the Titans 17-24. Otis Jones signed a 2-year, $12 million deal.",
        "not json {{{ [broken")
    assert all(i.get("category") == "quote_provenance" for i in result["issues"])
    assert result["summary"]["issues_by_check"]["game_result"] == 0
    assert result["summary"]["issues_by_check"]["transaction"] == 0


def test_fact_gate_merges_g1_findings_and_rewrite_prompt_names_the_category():
    class _Response:
        def __init__(self, text):
            self.text = text
            self.candidates = []

    class _Models:
        def generate_content(self, model=None, contents=None, config=None):
            return _Response(json.dumps({"claims": [], "note": "ok"}))

    class _Client:
        def __init__(self):
            self.models = _Models()

    article = "The Jets beat the Titans 24-21 on Sunday."
    result = fact_gate.check(article, BRIEF_EVIDENCE, model="fake-checker", client=_Client())
    assert result["ok"] is False
    assert result["counts"]["CONTRADICTED"] == 1
    assert result["grounding"]["issues"][0]["check"] == "game_winner"
    assert result["grounding"]["summary"]["issues_by_check"]["game_result"] == 1
    prompt = fact_gate.rewrite_prompt(result["claims"])
    assert "[game_result]" in prompt


def test_existing_quote_identity_and_record_checks_are_unchanged():
    article = ('Head coach Dave Canales said, "We are going to score forty points." '
               "Carolina Panthers head coach Marcus Whitfield spoke.")
    evidence = ('ASSIGNMENT BRIEF:\n{"season": 2036, "team": "Carolina Panthers", '
                '"head_coach": "Dave Canales", '
                '"players": [{"name": "Bryce Young", "position": "QB", "team": "Carolina Panthers"}]}\n'
                'TOOL get_press_conference(team_identifier="CAR"):\n'
                'CAR Dave Canales: Week 5 vs ATL, W 24-17 (CLOSED)\n'
                'Q joe: Coach?\nA: We own it.\n')
    result = groundedness.analyze(article, evidence)
    checks = {i["check"] for i in result["issues"]}
    assert checks == {"head_coach_quote", "head_coach_team"}


ARCHIVE_RESULTS = Path(__file__).resolve().parent.parent / "verify_output" / "model_compare" / "20261112_053537" / "results.jsonl"


@pytest.mark.skipif(not ARCHIVE_RESULTS.exists(), reason="archived comparison run not present")
def test_clean_archive_false_positive_replay_for_g1_categories():
    rows = [json.loads(line) for line in ARCHIVE_RESULTS.read_text().splitlines() if line.strip()]
    categories = {"game_result", "stat_line", "standings", "award", "injury", "transaction"}
    findings = []
    for row in rows:
        result = groundedness.analyze(row["text"], row["evidence"])
        findings.extend(i for i in result["issues"] if i.get("category") in categories)
    assert findings == []


SECOND_ARCHIVE_RESULTS = (Path(__file__).resolve().parent.parent / "verify_output" /
                          "model_compare" / "20261217_model_cast_blind" / "results.jsonl")


def _second_archive_sentence(sentence: str):
    rows = [json.loads(line) for line in SECOND_ARCHIVE_RESULTS.read_text().splitlines()
            if line.strip()]
    for row in rows:
        if sentence in row["text"]:
            return groundedness.analyze(sentence, row["evidence"])
    raise AssertionError(f"sentence not found in second archive: {sentence}")


@pytest.mark.skipif(not SECOND_ARCHIVE_RESULTS.exists(), reason="second archived run not present")
def test_second_archive_false_positives_are_silent():
    """M-5898 LOW-5: passive `outscored by` is not a win, and `fell down 14-3` is not a final."""
    cats = {"game_result", "standings"}
    for sentence in (
        "The Patriots are 8-8 while getting outscored by 72, and **Drake Maye** threw for 94 "
        "yards in a 34-6 loss to Arizona.",
        "- The **Vikings** walked into San Francisco, fell down 14-3, and just... refused.",
    ):
        res = _second_archive_sentence(sentence)
        assert [i for i in res["issues"] if i.get("category") in cats] == [], sentence


# ------------------------------------------------------------------------------------ M-5898 MED-2

SCHED_2035 = (
    '\nTOOL get_team_season_schedule(team_identifier="NYJ", season=2035):\n'
    '{"team": "New York Jets", "season": 2035, "record": "10-7", "points_for": 400, '
    '"points_against": 380, "point_differential": "+20", "season_schedule": ['
    '{"week": 3, "matchup": "vs Tennessee Titans (ID: 13)", "outcome": "W 31-10", '
    '"status": "COMPLETED"}]}\n')
HIST_2035 = (
    '\nTOOL get_team_history(team_identifier="NYJ"):\n'
    '{"team": "New York Jets", "seasons": [{"season": 2035, "wins": 10, "losses": 7, '
    '"ties": 0, "points_for": 400, "points_against": 380, "division_place": 2, '
    '"awards": []}], "totals": {}}\n')
STAND_2035 = (
    '\nTOOL get_season_standings(season=2035):\n'
    '{"season": 2035, "standings": {"AFC East": ['
    '{"team": "New England Patriots", "record": "12-5"}, '
    '{"team": "New York Jets", "record": "10-7"}]}}\n')
NOSEASON_BOX = (
    'TOOL get_game_box_score(game_id=4082):\n'
    '{"matchup": "Titans 24 @ Jets 21", "week": 17, "key_performances": []}\n')


def _g1_issues(sentence, evidence):
    return [i for i in groundedness.analyze(sentence, evidence)["issues"]
            if i.get("category") in ("game_result", "standings")]


def test_unattached_season_words_do_not_flag_correct_two_season_claims():
    """M-5898 2a: a season word in another clause must not scope the claim to the wrong season."""
    cases = [
        (BRIEF_EVIDENCE + SCHED_2035, "After missing the playoffs last season, the Jets are 8-8."),
        (BRIEF_EVIDENCE + HIST_2035, "After missing the playoffs last season, the Jets are 8-8."),
        (BRIEF_EVIDENCE + STAND_2035, "After missing the playoffs last season, the Jets are 8-8."),
        (BRIEF_EVIDENCE + STAND_2035,
         "The Jets, who added three starters from the 2035 draft class, are 8-8."),
        (BRIEF_EVIDENCE + STAND_2035,
         "The Jets lead the AFC East a year after the 2035 collapse."),
        (BRIEF_EVIDENCE + STAND_2035,
         "After finishing second last season, the Jets lead the AFC East."),
        (BRIEF_EVIDENCE + STAND_2035,
         "The Jets have a plus-63 point differential, up from last season."),
        (BRIEF_EVIDENCE + SCHED_2035,
         "The Titans avenged last season's defeat and beat the Jets 24-21."),
        (BRIEF_EVIDENCE + SCHED_2035,
         "Last season's doormats, the Titans beat the Jets 24-21."),
        (BRIEF_EVIDENCE + SCHED_2035,
         "The Titans beat the Jets 24-21 behind 2035 first-rounder Bo Hall."),
    ]
    for evidence, sentence in cases:
        assert _g1_issues(sentence, evidence) == [], sentence


def test_wrong_finals_and_unattached_season_records_are_still_flagged():
    """M-5898 2b: score nouns, parenthesized finals and impossible records are not team records,
    and an unattached season word still flags a claim wrong in every season."""
    cases = [
        (BRIEF_EVIDENCE, "The 31-10 Titans victory over the Jets was ugly."),
        (BRIEF_EVIDENCE, "A 31-10 Titans win over the Jets sealed it."),
        (BRIEF_EVIDENCE, "Titans 31-10 Jets final: the Titans won."),
        (BRIEF_EVIDENCE, "The Titans beat the Jets (31-10)."),
        (BRIEF_EVIDENCE, "The Titans beat the Jets (final score 31-10)."),
        (BRIEF_EVIDENCE, "The Titans beat the Jets (31-10 in Week 17)."),
        (BRIEF_EVIDENCE, "The Titans beat the Jets 31-10 behind 2035 draft pick Bo Hall."),
        (BRIEF_EVIDENCE,
         "The Titans beat the Jets 31-10 and will look back on last season's loss."),
        (BRIEF_EVIDENCE + SCHED_2035,
         "The Titans, who missed the playoffs last season, beat the Jets 31-10."),
        (BRIEF_EVIDENCE, "The Jets, 2035 division champs, are 9-7."),
        (BRIEF_EVIDENCE, "After missing the playoffs last season, the Jets are 9-7."),
        (NOSEASON_BOX, "The Titans beat the Jets 31-10 in Week 17 of 2036."),
    ]
    for evidence, sentence in cases:
        found = _g1_issues(sentence, evidence)
        assert len(found) == 1, (sentence, found)


def test_relative_seasons_and_january_playoffs_are_not_current_season_misses():
    """M-5898 2c: relative phrases and January dates resolve to the earlier season."""
    for sentence in (
        "The Titans beat the Jets 31-10 two years ago.",
        "The Titans beat the Jets 31-10 a season ago.",
        "The Titans beat the Jets 31-10 the year before.",
        "The Titans beat the Jets 31-10 in January 2036.",
        "The Titans beat the Jets 31-10 back in '35.",
        "The Jets finished 10-7 a season ago.",
        "The Jets finished 10-7 two seasons ago.",
        "The Jets were 10-7 in January 2036.",
    ):
        assert _g1_issues(sentence, BRIEF_EVIDENCE) == [], sentence


def test_low_score_pair_uses_the_following_noun_not_only_record_plausibility():
    """M-5898 suggested test: 13-7 can be a record by sum, but `victory` makes it a score."""
    evidence = (
        'ASSIGNMENT BRIEF:\n{"season": 2036, "recap_week": 17, "recap_slate": '
        '{"week": 17, "all_games": [{"game_id": 1, "matchup": "Titans 10 @ Jets 7", '
        '"away_score": 10, "home_score": 7}]}}\n'
        'TOOL get_season_standings(season=2036):\n'
        '{"season": 2036, "standings": {"AFC East": ['
        '{"team": "New York Jets", "record": "8-8"}]}}\n')
    wrong = groundedness.analyze("The 13-7 Titans victory over the Jets was ugly.", evidence)
    assert [i for i in wrong["issues"] if i.get("category") == "game_result"]
    assert _g1_issues("The Titans beat the 8-8 Jets 10-7.", evidence) == []
