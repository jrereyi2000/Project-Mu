"""Direct offline tests for pipeline/madden_player_edit.py: shared player-edit helpers, position/archetype
mapping, scan handling, archetype settling, and edit construction against synthetic weight docs (plus one
real-weights lookup)."""
import pytest

from engines import ovr_weights as ow
from pipeline import madden_player_edit as mpe


def synthetic_doc():
    """A small weights doc with two archetypes per skill position and exact linear formulas."""
    return {
        "slots": {
            "HB": ["HB_Power", "HB_Elusive"],
            "WR": ["WR_Slot", "WR_Deep"],
            "QB": ["QB_FieldGeneral"],
        },
        "archetypes": {
            "HB_Power": {
                "terms": {"Strength": [1.0, 0.0], "Speed": [0.2, 0.0]},
                "intercept": 0.0,
                "skills": ["Strength", "Speed"],
            },
            "HB_Elusive": {
                "terms": {"Speed": [1.0, 0.0], "Strength": [0.1, 0.0]},
                "intercept": 0.0,
                "skills": ["Speed", "Strength"],
            },
            "WR_Slot": {
                "terms": {"Catching": [1.0, 0.0]},
                "intercept": 0.0,
                "skills": ["Catching"],
            },
            "WR_Deep": {
                "terms": {"Speed": [1.0, 0.0]},
                "intercept": 0.0,
                "skills": ["Speed"],
            },
            "QB_FieldGeneral": {
                "terms": {"Awareness": [1.0, 0.0]},
                "intercept": 0.0,
                "skills": ["Awareness"],
            },
        },
    }


def test_split_name_full_player_name_fallback_and_jr_suffix():
    assert mpe.split_name("KC Concepcion Jr") == ("KC", "Concepcion Jr")
    assert mpe.split_name("G. Crawford") == ("G", "Crawford")
    assert mpe.split_name(None, "G. Crawford") == ("G", "Crawford")
    assert mpe.split_name("Josh Allen", "J. Allen") == ("Josh", "Allen")
    assert mpe.split_name("", "") == ("", "")
    assert mpe.split_name("Madden") == ("Madden", "")


def test_height_inches_valid_and_invalid():
    assert mpe.height_inches("6'4\"") == 76
    assert mpe.height_inches(" 6' 4\"") == 76
    assert mpe.height_inches("5'11\"") == 71
    assert mpe.height_inches("6ft4") is None
    assert mpe.height_inches("6'") is None
    assert mpe.height_inches("") is None
    assert mpe.height_inches(None) is None


def test_surname_key_strips_suffix_case_and_punctuation():
    assert mpe.surname_key("Concepcion Jr") == "concepcion"
    assert mpe.surname_key("Smith Jr.") == "smith"
    assert mpe.surname_key("Jones Sr.") == "jones"
    assert mpe.surname_key("Williams III") == "williams"
    assert mpe.surname_key("Brown II") == "brown"
    assert mpe.surname_key("Green IV") == "green"
    assert mpe.surname_key("White V") == "white"
    assert mpe.surname_key("O'Brien") == "obrien"
    assert mpe.surname_key("McDOWELL") == "mcdowell"
    assert mpe.surname_key(None) == ""


def test_position_dev_and_edit_constants():
    assert mpe.TO_MADDEN_POSITION == {"LEDG": "LE", "REDG": "RE", "MIKE": "MLB", "SAM": "LOLB", "WILL": "ROLB"}
    assert mpe.DEV_TO_MADDEN == {
        "Normal": "Normal",
        "Star": "Star",
        "Superstar": "Superstar",
        "Superstar X-Factor": "XFactor",
        "X-Factor": "XFactor",
        "Hidden": "Hidden",
    }
    assert mpe.SKIP_POSITIONS == ("DEF",)
    assert mpe.WEIGHT_OFFSET == 160
    assert (mpe.SAME_ARCHETYPE, mpe.OTHER_ARCHETYPE, mpe.NEIGHBOUR, mpe.ANYWHERE) == (0, 15, 40, 120)


def test_madden_archetype_both_signatures_synthetic_and_real_weights():
    synthetic = {"slots": {"HB": ["HB_PowerBack", None, "HB_ElusiveBack"]}}
    assert mpe.madden_archetype(synthetic, "HB", "Power Back") == "HB_PowerBack"
    assert mpe.madden_archetype(synthetic, "HB", "elusive back") == "HB_ElusiveBack"
    assert mpe.madden_archetype(synthetic, "HB", "Unknown") is None
    assert mpe.madden_archetype(synthetic, "WR", "Power Back") is None
    assert mpe.madden_archetype(synthetic, "HB", "") is None
    assert mpe.madden_archetype({"slots": {}}, "HB", "Power Back") is None
    assert mpe.madden_archetype({}, "HB", "Power Back") is None

    # Sampled real weights doc with the position-first signature (loads engines/ovr_weights_m27.json).
    assert mpe.madden_archetype("QB", "Strong Arm") == "QB_StrongArm"
    real = ow.load_weights()
    assert mpe.madden_archetype(real, "QB", "Field General") == "QB_FieldGeneral"
    assert mpe.madden_archetype(real, "QB", "Not A Real Archetype") is None


def test_settle_archetype_already_top_and_tie_return_settled_true():
    doc = {
        "slots": {"X": ["A", "B"]},
        "archetypes": {
            "A": {"terms": {"Speed": [1.0, 0.0]}, "intercept": 0.0, "skills": ["Speed"]},
            "B": {"terms": {"Strength": [1.0, 0.0]}, "intercept": 0.0, "skills": ["Strength"]},
        },
    }
    ratings = {"Speed": 80, "Strength": 70}
    out, settled = mpe.settle_archetype(doc, "X", "A", ratings, 80)
    assert settled is True
    assert out == ratings
    assert out is not ratings

    # A rival tied at the target is fine: the player keeps their archetype.
    out_tie, settled_tie = mpe.settle_archetype(doc, "X", "A", {"Speed": 80, "Strength": 80}, 80)
    assert settled_tie is True
    assert out_tie == {"Speed": 80, "Strength": 80}


def test_settle_archetype_lowers_rival_above_target_and_keeps_own_at_target():
    doc = {
        "slots": {"X": ["A", "B"]},
        "archetypes": {
            "A": {
                "terms": {"Speed": [0.5, 0.0], "Awareness": [1.0, 0.0]},
                "intercept": 0.0,
                "skills": ["Speed", "Awareness"],
            },
            "B": {
                "terms": {"Speed": [1.0, 0.0], "Awareness": [0.2, 0.0]},
                "intercept": 0.0,
                "skills": ["Speed", "Awareness"],
            },
        },
    }
    ratings = {"Speed": 70, "Awareness": 35}
    assert ow.predict_grade(doc, "A", ratings) == 70
    assert ow.predict_grade(doc, "B", ratings) == 77      # rival above the target

    out, settled = mpe.settle_archetype(doc, "X", "A", ratings, 70)
    assert settled is True
    assert ratings == {"Speed": 70, "Awareness": 35}, "input ratings are not mutated"
    assert ow.predict_grade(doc, "A", out) == 70
    assert ow.predict_grade(doc, "B", out) <= 70
    assert out["Speed"] < 70
    assert out["Awareness"] > 35


def test_settle_archetype_returns_false_when_no_move_favours_own_archetype():
    doc = {
        "slots": {"X": ["A", "B"]},
        "archetypes": {
            "A": {"terms": {"Speed": [1.0, 0.0]}, "intercept": 0.0, "skills": ["Speed"]},
            "B": {"terms": {"Speed": [1.0, 0.0]}, "intercept": 0.0, "skills": ["Speed"]},
        },
    }
    ratings = {"Speed": 80}
    out, settled = mpe.settle_archetype(doc, "X", "A", ratings, 70)
    assert settled is False
    assert out == ratings


def test_scanned_ratings_merges_known_ratings_and_respects_show_target_cases():
    doc = synthetic_doc()
    donor = {"ratings": {"Catching": 80, "Speed": 70}}
    # Scan ratings overwrite only ratings the donor has; unknown keys are ignored.
    mu = {"scan": {"ratings": {"Catching": 85, "Unknown": 99}, "overall": 80, "season": 2025},
          "overall": 80, "season": 2025}
    ratings, target, notes = mpe.scanned_ratings(mu, donor, doc, "WR_Slot")
    assert ratings == {"Catching": 85, "Speed": 70}
    assert target == 80
    assert notes == []
    assert donor["ratings"]["Catching"] == 80, "donor ratings are not mutated"

    # Shown None falls back to the Project Mu target; both None returns None.
    mu_shown_none = {"scan": {"ratings": {"Catching": 85}, "overall": None, "season": 2025}, "overall": 84}
    assert mpe.scanned_ratings(mu_shown_none, donor, doc, "WR_Slot") == (
        {"Catching": 85, "Speed": 70}, 84, [])
    mu_both_none = {"scan": {"ratings": {}, "overall": None, "season": 2025}, "overall": None}
    assert mpe.scanned_ratings(mu_both_none, donor, doc, "WR_Slot") == (
        {"Catching": 80, "Speed": 70}, None, [])


def test_scanned_ratings_reports_scan_gap_when_scan_not_older_than_season():
    doc = synthetic_doc()
    donor = {"ratings": {"Catching": 82, "Speed": 70}}
    scan = {"ratings": {"Catching": 85}, "overall": 80, "season": 2025}
    for mu_season in (None, 2025):                    # unknown Project Mu season, or same season
        mu = {"scan": scan, "overall": 83, "season": mu_season}
        ratings, target, notes = mpe.scanned_ratings(mu, donor, doc, "WR_Slot")
        assert ratings == {"Catching": 85, "Speed": 70}
        assert target == 80
        assert notes == ["scan gap: scan OVR 80, Project Mu 83"]


def test_scanned_ratings_progression_moves_ratings_by_ovr_delta():
    doc = synthetic_doc()
    donor = {"ratings": {"Catching": 82, "Speed": 70}}
    mu = {"scan": {"ratings": {"Catching": 82}, "overall": 80, "season": 2025},
          "overall": 83, "season": 2026}
    ratings, target, notes = mpe.scanned_ratings(mu, donor, doc, "WR_Slot")
    assert ratings == {"Catching": 85, "Speed": 70}   # predicted 82 moves by +3 to 85
    assert target == 83
    assert notes == ["scan moved: 80 -> 83 since 2025"]


def test_scanned_ratings_unknown_archetype_keeps_ratings_and_unreachable_note():
    doc = synthetic_doc()
    donor = {"ratings": {"Catching": 82, "Speed": 70}}
    mu = {"scan": {"ratings": {"Catching": 82}, "overall": 80, "season": 2025},
          "overall": 83, "season": 2026}
    ratings, target, notes = mpe.scanned_ratings(mu, donor, doc, "NoSuchArch")
    assert ratings == {"Catching": 82, "Speed": 70}
    assert target == 83
    assert notes == ["scan moved: 80 -> 83 since 2025"]

    # A move that needs Catching above 99 cannot be reached; the note records it and ratings stay put.
    capped = {"ratings": {"Catching": 99, "Speed": 70}}
    mu_capped = {"scan": {"ratings": {"Catching": 99}, "overall": 80, "season": 2025},
                 "overall": 85, "season": 2026}
    ratings, target, notes = mpe.scanned_ratings(mu_capped, capped, doc, "WR_Slot")
    assert ratings == {"Catching": 99, "Speed": 70}
    assert target == 85
    assert notes[0] == "scan moved: 80 -> 85 since 2025"
    assert notes[1].startswith("unreachable:")


def test_player_edit_builds_edit_with_overall_and_write_ovr():
    doc = synthetic_doc()
    donor = {
        "pgid": 12345,
        "position": "HB",
        "archetype": "HB_Power",
        "ratings": {"Strength": 70, "Speed": 50},
    }
    mu = {
        "full_name": "KC Concepcion Jr",
        "position": "HB",
        "archetype": "HB_Power",
        "age": 23,
        "years_pro": 2,
        "jersey": 12,
        "height": "5'11\"",
        "weight": 205,
        "dev_trait": "Superstar X-Factor",
        "overall": 84,
    }
    result, notes = mpe.player_edit(mu, donor, doc, age_add=1, write_ovr=True, commentary_id=77)
    assert list(result) == ["pgid", "set"]
    assert result["pgid"] == 12345
    assert notes == []
    set_ = result["set"]
    assert set_["FirstName"] == "KC"
    assert set_["LastName"] == "Concepcion Jr"
    assert set_["Age"] == 24
    assert set_["YearsPro"] == 2
    assert set_["JerseyNum"] == 12
    assert set_["Height"] == 71
    assert set_["Weight"] == 45                      # 205 - WEIGHT_OFFSET(160)
    assert set_["TraitDevelopment"] == "XFactor"
    assert set_["PLYR_COMMENT"] == 77
    assert "Position" not in set_
    assert set_["OverallRating"] == 84
    assert set_["PlayerType"] == "HB_Power"
    assert set_["OverallGrade0"] == 84
    assert [set_[f"OverallGrade{i}"] for i in (2, 3, 4)] == [0, 0, 0]

    final_ratings = dict(donor["ratings"])
    for k in list(final_ratings):
        if f"{k}Rating" in set_:
            final_ratings[k] = set_[f"{k}Rating"]
    assert final_ratings != donor["ratings"]
    assert ow.predict_grade(doc, "HB_Power", final_ratings) == 84
    assert ow.predict_grade(doc, "HB_Elusive", final_ratings) <= 84
    assert set_["OverallGrade0"] == 84
    assert set_["OverallGrade1"] == ow.predict_grade(doc, "HB_Elusive", final_ratings)


def test_player_edit_accepts_donor_first_signature():
    doc = synthetic_doc()
    donor = {
        "pgid": 777,
        "position": "WR",
        "archetype": "WR_Deep",
        "ratings": {"Speed": 85, "Catching": 60},
    }
    target = {"full_name": "J. Deep", "overall": 80, "madden_position": "WR", "age": 25}
    result, notes = mpe.player_edit(donor, target, doc, age_add=2, commentary_id=123)
    assert result["pgid"] == 777
    assert notes == []
    set_ = result["set"]
    assert (set_["FirstName"], set_["LastName"]) == ("J", "Deep")
    assert set_["Age"] == 27
    assert set_["PLYR_COMMENT"] == 123
    assert set_["SpeedRating"] == 80                 # adjusted from 85 to the target 80
    assert "CatchingRating" not in set_
    assert "OverallRating" not in set_                # write_ovr defaults to False


def test_player_edit_without_overall_reports_position_archetype_and_keeps_ratings(monkeypatch):
    doc = synthetic_doc()
    donor = {"pgid": 9, "position": "WR", "archetype": "WR_Slot",
             "ratings": {"Speed": 70, "Catching": 80}}
    mu = {"full_name": "Old Name", "position": "HB", "archetype": "HB_Elusive"}
    looked_up = []

    def fake_commentary_id(name):
        looked_up.append(name)
        return None

    monkeypatch.setattr(mpe.cn, "commentary_id", fake_commentary_id)
    result, notes = mpe.player_edit(mu, donor, doc, age_add=3, new_name="New Player")
    set_ = result["set"]
    assert result["pgid"] == 9
    assert (set_["FirstName"], set_["LastName"]) == ("New", "Player")
    assert set_["Position"] == "HB"
    assert set_["PlayerType"] == "HB_Elusive"
    assert set_["PLYR_COMMENT"] == 0
    assert looked_up == ["New Player"]
    assert "Age" not in set_                        # mu has no age, so age_add adds nothing
    assert not any(k.endswith("Rating") for k in set_)
    assert notes == ["position WR -> HB", "archetype WR_Slot -> HB_Elusive",
                     "no Project Mu OVR: ratings kept"]


def test_player_edit_scan_branch_writes_scanned_ratings_and_clamps_written_grades():
    doc = synthetic_doc()
    donor = {"pgid": 501, "position": "WR", "archetype": "WR_Slot",
             "ratings": {"Speed": 95, "Catching": 70}}
    mu = {
        "full_name": "Pat Catch",
        "position": "WR",
        "archetype": "WR_Slot",
        "overall": 80,
        "season": 2026,
        "scan": {"season": 2025, "overall": 80, "ratings": {"Catching": 81}},
    }
    result, notes = mpe.player_edit(mu, donor, doc, write_ovr=True, commentary_id=5)
    assert notes == []
    set_ = result["set"]
    assert set_["CatchingRating"] == 81
    assert "SpeedRating" not in set_
    assert set_["PlayerType"] == "WR_Slot"
    assert set_["OverallRating"] == 80
    # The other archetype predicts 95 from Speed 95, but a scan's written grades never exceed its OVR.
    assert set_["OverallGrade0"] == 80
    assert set_["OverallGrade1"] == 80
    assert [set_[f"OverallGrade{i}"] for i in (2, 3, 4)] == [0, 0, 0]
