"""Combine position tryouts (engines/position_tryouts.py; POSITION_TRYOUTS_PLAN.md §2.1, U1).

Offline: the class and the weights are synthetic fixtures built here; no database or save is read. The corner
distribution is shaped like the 2027 class (56 CB, 36 S, 450 prospects; corner Speed 10th percentile between 88 and
89, weight 60th percentile 195 lb, corner OVR 75th percentile 70).
"""
import pytest

from engines import position_tryouts as pt
from engines.scouting_value import prospect_key


DRAFT_SEASON = 2027

# One archetype per slot the rule uses: CB grade = Speed, SS grade = Tackle, FS grade = ZoneCoverage.
WEIGHTS = {
    "slots": {"CB": ["CB_Any"], "SS": ["SS_Any"], "FS": ["FS_Any"]},
    "archetypes": {
        "CB_Any": {"intercept": 0.0, "terms": {"Speed": [1.0, 0.0]}, "skills": ["Speed"]},
        "SS_Any": {"intercept": 0.0, "terms": {"Tackle": [1.0, 0.0]}, "skills": ["Tackle"]},
        "FS_Any": {"intercept": 0.0, "terms": {"ZoneCoverage": [1.0, 0.0]}, "skills": ["ZoneCoverage"]},
    },
}

# 56 corners: sorted distributions with the 2027 shape. Speed 10th percentile = (88 + 89) / 2 = 88.5;
# weight 60th percentile = 195; OVR 75th percentile = 70.
CORNER_SPEEDS = [84, 85, 86, 87, 88, 88] + [89] * 5 + [90] * 10 + [91] * 15 + [92] * 10 + [93] * 5 + [95] * 5
CORNER_WEIGHTS = ([178] * 6 + [181] * 6 + [184] * 6 + [187] * 6 + [190] * 6 + [193] * 3 + [195] * 1
                  + [196] * 8 + [199] * 6 + [201] * 4 + [203] * 2 + [205] * 2)
CORNER_OVRS = ([54] * 3 + [56] * 4 + [58] * 5 + [60] * 5 + [62] * 6 + [64] * 6 + [66] * 6 + [68] * 6
               + [70] * 5 + [71] * 4 + [73] * 3 + [75] * 2 + [77] * 1)


def letters(i):
    first = chr(65 + (i // 26) % 26)
    second = chr(65 + i % 26)
    return f"{first}{second}"


def make_row(name, position, ovr, weight, ratings, pgid, draft_season=DRAFT_SEASON):
    return {"name": name, "position": position, "pick": pgid - 8999, "ovr": ovr, "dev_trait": "Normal",
            "height": 71, "weight": weight, "age": 22, "ratings": ratings, "pgid": pgid,
            "draft_season": draft_season}


def corner_row(name, speed, weight, ovr, zone=80, man=75, tackle=70, pgid=10001, draft_season=DRAFT_SEASON):
    ratings = {"Speed": speed, "ZoneCoverage": zone, "ManCoverage": man, "Tackle": tackle}
    return make_row(name, "CB", ovr, weight, ratings, pgid, draft_season)


def class_2027_rows():
    """450 synthetic prospects: 56 CB and 36 S plus 358 others. Each corner's speed, weight and OVR are dealt
    from the fixture's own distributions; the coverage ratings are balanced so the coverage gate passes."""
    rows = []
    pgid = 9001
    for i in range(56):
        speed = CORNER_SPEEDS[(i * 11) % 56]
        weight = CORNER_WEIGHTS[(i * 23) % 56]
        ovr = CORNER_OVRS[(i * 13) % 56]
        man = 55 + (i * 5) % 25
        zone = min(99, man + (i % 5) - 1)
        tackle = 55 + (i * 9) % 30
        name = f"Corner {letters(i)}"
        ratings = {"Speed": speed, "ZoneCoverage": zone, "ManCoverage": man, "Tackle": tackle}
        row = make_row(name, "CB", ovr, weight, ratings, pgid)
        rows.append(row)
        pgid += 1

    # 36 safeties: mean speed ~88.6, mean weight ~202.2 (the 2027 class's safety profile).
    s_speeds = [84, 85, 86, 87, 88, 88, 89, 89, 89, 89, 89, 89, 90, 90, 90, 90, 90, 91, 91, 91, 91, 91,
                91, 91, 91, 92, 92, 92, 92, 92, 93, 93, 94, 94, 95, 95]
    s_weights = ([190] * 2 + [193] * 2 + [196] * 2 + [198] * 3 + [200] * 4 + [202] * 4 + [204] * 4
                 + [206] * 4 + [208] * 3 + [210] * 3 + [212] * 2 + [214] * 2 + [216] * 1)
    for j in range(36):
        name = f"Safety {letters(j)}"
        ratings = {"Speed": s_speeds[j], "ZoneCoverage": 78, "ManCoverage": 68, "Tackle": 82}
        row = make_row(name, "S", 62 + (j % 11), s_weights[j], ratings, pgid)
        rows.append(row)
        pgid += 1

    other_positions = ("QB", "RB", "WR", "TE", "OT", "IOL", "EDGE", "DT", "LB", "K", "P", "LS")
    for k in range(358):
        pos = other_positions[k % len(other_positions)]
        name = f"Player {letters(k // 26)}{letters(k)}"
        ratings = {"Speed": 80, "ZoneCoverage": 70, "ManCoverage": 70, "Tackle": 70}
        rows.append(make_row(name, pos, 62 + (k % 7), 220, ratings, pgid))
        pgid += 1
    assert len(rows) == 450
    assert sum(1 for r in rows if r["position"] == "CB") == 56
    assert sum(1 for r in rows if r["position"] == "S") == 36
    return rows


# ------------------------------------------------------------------ thresholds ----
def test_thresholds_come_from_the_rows_own_distribution():
    rows = class_2027_rows()
    t = pt.thresholds(rows, "CB")
    assert t["n"] == 56 and t["n_speed"] == t["n_weight"] == t["n_ovr"] == 56
    assert t["speed_floor"] == pytest.approx(88.5)
    assert t["weight_floor"] == pytest.approx(195.0)
    assert t["ovr_cap"] == pytest.approx(70.0)
    # Never hardcoded: a different class gets different thresholds from its own values.
    small = [corner_row(f"Small {letters(i)}", 80 + i, 180 + i, 50 + i, pgid=20000 + i) for i in range(10)]
    ts = pt.thresholds(small, "CB")
    assert ts["n"] == 10
    assert ts["speed_floor"] == pytest.approx(80.9)
    assert ts["weight_floor"] == pytest.approx(185.4)
    assert ts["ovr_cap"] == pytest.approx(56.75)


def test_thresholds_empty_or_unknown_position_are_none():
    t = pt.thresholds([], "CB")
    assert t["n"] == 0
    assert t["speed_floor"] is None and t["weight_floor"] is None and t["ovr_cap"] is None


# ------------------------------------------------------------------ grade_at ----
def test_grade_at_tries_ss_and_fs_and_keeps_the_better():
    ratings = {"Speed": 88, "Tackle": 82, "ZoneCoverage": 70, "ManCoverage": 68}
    assert pt.grade_at(WEIGHTS, "SS", ratings) == 82
    assert pt.grade_at(WEIGHTS, "FS", ratings) == 70
    assert pt.grade_at(WEIGHTS, "S", ratings) == 82           # SS is better
    better_fs = {"Speed": 88, "Tackle": 65, "ZoneCoverage": 79, "ManCoverage": 68}
    assert pt.grade_at(WEIGHTS, "S", better_fs) == 79        # FS is better
    assert pt.grade_at(WEIGHTS, "CB", {"Speed": 91}) == 91    # a listed position grades itself
    assert pt.grade_at(WEIGHTS, "XX", ratings) is None        # unknown position
    assert pt.grade_at({"slots": {"CB": ["CB_Any"]}, "archetypes": WEIGHTS["archetypes"]},
                       "S", ratings) is None                  # no safety slots at all


# ---------------------------------------------------------------- candidates ----
def test_slow_corner_is_a_candidate():
    t = pt.thresholds(class_2027_rows(), "CB")
    row = corner_row("Slow Corner", speed=85, weight=185, ovr=60, zone=82, man=80, tackle=72)
    moves = pt.candidates([row], WEIGHTS, thresholds=t)
    assert len(moves) == 1
    move = moves[0]
    assert move["name"] == "Slow Corner"
    assert move["prospect_key"] == prospect_key(DRAFT_SEASON, "Slow Corner", "CB")
    assert move["pgid"] == 10001
    assert move["from_position"] == "CB"
    assert move["to_position"] == "FS"                       # ZoneCoverage 82 > Tackle 72
    assert move["ovr_before"] == 60
    assert move["ovr_after"] == 82
    assert "speed" in move["reason"]
    assert move["score"] > 0


def test_heavy_corner_is_a_candidate_and_safer_slot_is_the_better_grade():
    t = pt.thresholds(class_2027_rows(), "CB")
    row = corner_row("Heavy Corner", speed=95, weight=200, ovr=60, zone=70, man=68, tackle=80, pgid=10002)
    moves = pt.candidates([row], WEIGHTS, thresholds=t)
    assert len(moves) == 1
    assert moves[0]["to_position"] == "SS"                  # Tackle 80 > ZoneCoverage 70
    assert moves[0]["ovr_after"] == 80
    assert "weight" in moves[0]["reason"] and "speed" not in moves[0]["reason"]


def test_fast_light_corner_is_not_a_candidate():
    t = pt.thresholds(class_2027_rows(), "CB")
    row = corner_row("Fast Light", speed=95, weight=180, ovr=55, zone=85, man=70, tackle=70, pgid=10003)
    assert pt.candidates([row], WEIGHTS, thresholds=t) == []


def test_good_corner_above_the_ovr_cap_is_not_a_candidate():
    t = pt.thresholds(class_2027_rows(), "CB")
    row = corner_row("Good Slow Corner", speed=85, weight=200, ovr=71, zone=90, man=80, tackle=80, pgid=10004)
    assert pt.candidates([row], WEIGHTS, thresholds=t) == []
    assert pt.candidates([corner_row("At Cap", 85, 200, 70, pgid=10005)], WEIGHTS, thresholds=t) == []


def test_man_heavy_corner_is_not_a_candidate():
    t = pt.thresholds(class_2027_rows(), "CB")
    heavy_man = corner_row("Man Heavy", speed=85, weight=200, ovr=60, zone=60, man=70, pgid=10006)
    assert pt.candidates([heavy_man], WEIGHTS, thresholds=t) == []
    # Exactly two points worse in zone is still allowed (zone >= man - 2).
    boundary = corner_row("Boundary", speed=85, weight=200, ovr=60, zone=68, man=70, pgid=10007)
    assert [m["name"] for m in pt.candidates([boundary], WEIGHTS, thresholds=t)] == ["Boundary"]


def test_candidates_are_sorted_by_ovr_before_and_skip_unknown_positions():
    t = pt.thresholds(class_2027_rows(), "CB")
    rows = [
        corner_row("Higher", 85, 200, 66, pgid=10101),
        corner_row("Lower", 85, 200, 58, pgid=10102),
        corner_row("Tie", 85, 200, 58, pgid=10103),
        make_row("Safety Man", "S", 55, 200, {"Speed": 80, "ZoneCoverage": 70, "ManCoverage": 70,
                                              "Tackle": 70}, 10104),
    ]
    moves = pt.candidates(rows, WEIGHTS, thresholds=t)
    assert [m["name"] for m in moves] == ["Lower", "Tie", "Higher"]
    assert all(m["ovr_before"] == 58 for m in moves[:2])


def test_max_moves_caps_and_reports_how_many_were_capped():
    rows = class_2027_rows()
    t = pt.thresholds(rows, "CB")
    all_moves = pt.candidates(rows, WEIGHTS, thresholds=t, max_moves=None)
    assert all_moves.total == len(all_moves) and all_moves.capped == 0
    assert all_moves.total > 3
    capped = pt.candidates(rows, WEIGHTS, thresholds=t, max_moves=3)
    assert isinstance(capped, list)
    assert len(capped) == 3
    assert capped.total == all_moves.total
    assert capped.capped == all_moves.total - 3
    assert capped.cap == 3
    assert [m["name"] for m in capped] == [m["name"] for m in all_moves[:3]]
    assert pt.MAX_MOVES == 20


def test_unknown_family_is_refused():
    with pytest.raises(ValueError):
        pt.candidates([], WEIGHTS, family="qb_wr")


def test_rule_only_selects_corners_outside_the_profile_under_the_cap():
    rows = class_2027_rows()
    t = pt.thresholds(rows, "CB")
    moves = pt.candidates(rows, WEIGHTS, thresholds=t, max_moves=None)
    by_name = {r["name"]: r for r in rows}
    assert moves
    for move in moves:
        row = by_name[move["name"]]
        outside = (row["ratings"]["Speed"] <= t["speed_floor"]) or (row["weight"] >= t["weight_floor"])
        assert outside
        assert row["ovr"] < t["ovr_cap"]
        assert row["ratings"]["ZoneCoverage"] >= row["ratings"]["ManCoverage"] - 2
        assert move["to_position"] in ("SS", "FS")
        assert move["ovr_after"] == pt.grade_at(WEIGHTS, "S", row["ratings"])
    assert [m["ovr_before"] for m in moves] == sorted(m["ovr_before"] for m in moves)


# --------------------------------------------------------------- composition ----
def test_composition_after_moves_cb_down_and_s_up():
    rows = class_2027_rows()
    t = pt.thresholds(rows, "CB")
    moves = pt.candidates(rows, WEIGHTS, thresholds=t, max_moves=None)
    moved = len(moves)
    assert moved > 0
    comp = pt.composition_after(rows, moves)
    assert comp["class_size"] == 450
    assert comp["moved"] == moved
    assert comp["before"]["CB"] == pytest.approx(56 / 450)
    assert comp["before"]["S"] == pytest.approx(36 / 450)
    assert comp["after"]["CB"] == pytest.approx((56 - moved) / 450)
    assert comp["after"]["S"] == pytest.approx((36 + moved) / 450)
    assert comp["after"]["CB"] < comp["before"]["CB"]
    assert comp["after"]["S"] > comp["before"]["S"]
    assert comp["counts_before"]["CB"] == 56 and comp["counts_after"]["CB"] == 56 - moved
    assert comp["counts_before"]["S"] == 36 and comp["counts_after"]["S"] == 36 + moved
    # The rows themselves are untouched.
    assert sum(1 for r in rows if r["position"] == "CB") == 56
    assert sum(1 for r in rows if r["position"] == "S") == 36


def test_profile_and_cap_constants():
    assert pt.PROFILE == {"speed_floor_pct": 0.10, "weight_floor_pct": 0.60, "ovr_cap_pct": 0.75}
    assert pt.MAX_MOVES == 20


def test_speed_at_or_below_the_floor_counts_f7():
    """F7: the floor is inclusive; the real 2027 CFB class has corners exactly on it."""
    t = pt.thresholds(class_2027_rows(), "CB")
    row = corner_row("On Floor", speed=89, weight=180, ovr=60, pgid=11001)
    assert pt.candidates([row], WEIGHTS, thresholds=t) == []          # 89 > floor 88.5
    row = corner_row("At Floor", speed=88.5, weight=180, ovr=60, pgid=11002)
    moves = pt.candidates([row], WEIGHTS, thresholds=t)
    assert [m["name"] for m in moves] == ["At Floor"]
    assert "at or below" in moves[0]["reason"]


def test_missing_coverage_ratings_are_not_a_candidate_f14():
    t = pt.thresholds(class_2027_rows(), "CB")
    missing_zone = corner_row("No Zone", speed=85, weight=200, ovr=60, pgid=11003)
    missing_zone["ratings"].pop("ZoneCoverage")
    missing_man = corner_row("No Man", speed=85, weight=200, ovr=60, pgid=11004)
    missing_man["ratings"].pop("ManCoverage")
    assert pt.candidates([missing_zone], WEIGHTS, thresholds=t) == []
    assert pt.candidates([missing_man], WEIGHTS, thresholds=t) == []


def test_real_cfb_2027_class_gives_the_plans_thirteen_f7():
    """F7: the real CFB 2027 class (450 rows, 56 CB, 36 S) gives 13 moves, CB 56 -> 43 and S 36 -> 49."""
    import json, os
    path = os.path.join(os.path.dirname(__file__), "fixtures", "cfb_2027_class_rows.json")
    rows = json.load(open(path))
    assert len(rows) == 450
    assert sum(1 for r in rows if r["position"] == "CB") == 56
    assert sum(1 for r in rows if r["position"] in ("SS", "FS")) == 36
    from engines import ovr_weights
    moves = pt.candidates(rows, ovr_weights.load_weights())
    assert len(moves) == moves.total == 13
    comp = pt.composition_after(rows, moves)
    assert comp["counts_after"]["CB"] == 43 and comp["counts_after"]["S"] == 49
    assert comp["after"]["CB"] == pytest.approx(43 / 450)
    assert comp["after"]["S"] == pytest.approx(49 / 450)
