"""The spoken register (engines/spoken.py). Synthetic only: no database, no books."""
from engines.spoken import ROUND_WORDS, SPOKEN_RULE, spoken_name, spoken_pick


# ------------------------------------------------------------------- rule ----
def test_the_rule_is_two_sentences_and_never_names_jr():
    assert SPOKEN_RULE.count(". ") == 1 and SPOKEN_RULE.endswith(".")
    assert "jr" not in SPOKEN_RULE.lower()
    assert "first name" in SPOKEN_RULE and "last name" in SPOKEN_RULE and "pick" in SPOKEN_RULE


def test_the_round_words_cover_a_seven_round_draft():
    assert ROUND_WORDS[1] == "first" and ROUND_WORDS[2] == "second" and ROUND_WORDS[7] == "seventh"


# ------------------------------------------------------------------- name ----
def test_a_hyphenated_first_name_keeps_its_hyphen():
    assert spoken_name("Amon-Ra St. Brown") == "Amon-Ra"


def test_a_first_name_of_initials_stays_whole():
    assert spoken_name("T.J. Watt") == "T.J."


def test_a_generational_suffix_is_not_the_first_name():
    assert spoken_name("Marvin Harrison Jr.") == "Marvin"


def test_an_ordinary_name_is_just_the_first_name():
    assert spoken_name("Tariq Woolen") == "Tariq"


def test_two_men_with_one_first_name_both_keep_their_last():
    taken = ["Josh Allen", "Josh Jacobs"]
    assert spoken_name("Josh Allen", taken=taken) == "Josh Allen"
    assert spoken_name("Josh Jacobs", taken=taken) == "Josh Jacobs"


def test_a_man_in_the_taken_list_does_not_make_his_own_name_ambiguous():
    assert spoken_name("Josh Allen", taken=["Josh Allen", "Tyreke Smith"]) == "Josh"


def test_a_missing_name_says_nothing():
    assert spoken_name(None) == "" and spoken_name("") == "" and spoken_name("   ") == ""
    assert spoken_name(None, taken=["Josh Allen"]) == ""


# ------------------------------------------------------------------- pick ----
def test_a_pick_is_said_from_his_own_side():
    assert spoken_pick((2028, 1, "ATL"), "mine") == "my 2028 first"


def test_jrs_pick_is_yours():
    assert spoken_pick((2027, 3, "ATL"), "yours") == "your 2027 third"


def test_the_other_man_s_pick_is_theirs():
    assert spoken_pick((2026, 2, "BUF"), "theirs") == "their 2026 second"


def test_round_only_drops_the_year():
    assert spoken_pick((2028, 3, "ATL"), "mine", round_only=True) == "my third"


def test_a_pick_traded_from_another_club_says_via():
    assert spoken_pick((2028, 1, "NE"), "yours", origin="ATL") == "your 2028 first (via NE)"


def test_a_pick_still_held_by_the_club_that_owns_it_says_no_via():
    assert spoken_pick((2028, 1, "NE"), "mine", origin="NE") == "my 2028 first"


def test_an_unknown_round_falls_back_without_raising():
    assert spoken_pick((2028, 9, "ATL"), "mine") == "my 2028 round 9"
    assert spoken_pick((2028, "3", "ATL"), "mine") == "my 2028 third"      # a string round is a round too


def test_no_pick_says_nothing():
    assert spoken_pick(None, "mine") == "" and spoken_pick((), "yours") == ""
