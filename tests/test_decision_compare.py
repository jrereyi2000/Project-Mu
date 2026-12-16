"""Decision comparison report (engines/tuning/decision_compare.py, CLOSE_OUT_CHECKLIST P3-07).

Pure extractors and the gate scoring are tested on synthetic rows; `extract` and `run` are tested against a
fake cursor, so no database is needed.
"""
import json

import pytest

from engines.tuning import decision_compare as C
from engines.tuning import decision_targets as D

GROUPS = D.GROUP_ORDER


def targets():
    return {
        "meta": {"seasons": [2015, 2025]},
        "career_length": {"drafted": {g: {"median": 5, "n": 20} for g in GROUPS}},
        "retirement_age": {"drafted": {g: {"median": 28, "n": 20} for g in GROUPS}},
        "coach_changes": {"between_seasons": {"lo": 4, "hi": 10},
                          "midseason": {"lo": 0, "hi": 3}},
        "trades": {"in_season": {"lo": 5, "hi": 21}, "offseason": {"lo": 45, "hi": 84}},
        "team_movement": {"rate": {"median": 0.249, "lo": 0.179, "hi": 0.265}},
        "draft_by_round": {str(r): {"share_started_2plus": v} for r, v in
                           zip(range(1, 8), (0.85, 0.65, 0.48, 0.34, 0.31, 0.15, 0.11))},
        "rookie_usage": {"median_games": 13.0, "share_8plus": 0.691, "share_12plus": 0.544},
    }


def season_facts(completed_games=285, regular_weeks_run=18, regular_weeks=None):
    facts = {"completed_games": completed_games, "regular_weeks_run": regular_weeks_run}
    if regular_weeks is not None:
        facts["regular_weeks"] = list(regular_weeks)
    return facts


def cc_entry(between=5, midseason=0, teams=32, vacancies=0, hot_seat_rows=32, hc_hires=5, **facts):
    entry = {"between_seasons": between, "midseason": midseason, "teams": teams, "vacancies": vacancies,
             "hot_seat_rows": hot_seat_rows, "hc_hires": hc_hires}
    entry.update(season_facts(**facts))
    return entry


def trade_entry(in_season=13, offseason=70, proposed=84, proposal_weeks=None, receipt_weeks=None,
                offseason_stage=5, offseason_stage_flags=None, **facts):
    entry = {"in_season": in_season, "offseason": offseason, "all": in_season + offseason,
             "proposed": proposed, "by_status": {"APPROVED": in_season + offseason}}
    entry.update(season_facts(**facts))
    # M-4451: every trade-window week (2-8) carries a proposal or a weekly-engine receipt unless a test says not
    entry["proposal_weeks"] = list(range(2, 9) if proposal_weeks is None else proposal_weeks)
    entry["receipt_weeks"] = list(range(2, 9) if receipt_weeks is None else receipt_weeks)
    # M-4455: the five-stage offseason engine left a receipt unless a test says otherwise
    entry["offseason_stage"] = offseason_stage
    entry["offseason_stage_flags"] = list(range(1, 6) if offseason_stage_flags is None else offseason_stage_flags)
    return entry


def movement_pair(lo=2025, hi=2026, eligible=720, moved=180):
    return {"from_season": lo, "to_season": hi, "eligible": eligible, "moved": moved,
            "rate": round(moved / eligible, 4) if eligible else None}


def inflow(season=2026, newcomers=389, drafted=224, undrafted=165, slots=1869, source="bounded"):
    return {"seasons": {season: {
        "newcomers": newcomers, "rookies": newcomers, "veteran_newcomers": 0,
        "drafted": drafted, "undrafted": undrafted, "class_size": newcomers, "picks": drafted,
        "split_source": source, "roster_slots": slots,
        "bound": round(slots / newcomers, 2), "bound_53": round(32 * 53 / newcomers, 2)}}}


def observed(**over):
    cc = {2024: cc_entry(between=5), 2025: cc_entry(between=4), 2026: cc_entry(between=5)}
    trades = {s: trade_entry() for s in (2024, 2025, 2026)}
    pairs = [movement_pair(2023, 2024), movement_pair(2024, 2025), movement_pair(2025, 2026)]
    obs = {
        "season": 2026,
        "meta": {"drafted_cohort": 200, "target_seasons": [2015, 2025]},
        "coach_changes": dict(cc[2026], by_season=cc),
        "trades": dict(trades[2026], by_season=trades),
        "career_length": {"drafted": {g: {"n": 20, "median": 5.0} for g in GROUPS},
                          "all_players": {g: {"n": 30, "median": 4.0} for g in GROUPS},
                          "careers": 200},
        "retirement_age": {"drafted": {g: {"n": 20, "median": 28.0} for g in GROUPS},
                           "all_players": {g: {"n": 30, "median": 27.0} for g in GROUPS},
                           "n": 200},
        "team_movement": pairs[-1],
        "movement_pairs": pairs,
        "draft_by_round": {str(r): {"n": 30, "games_median": 50, "share_started_2plus": v}
                           for r, v in zip(range(1, 8), (0.85, 0.65, 0.48, 0.34, 0.31, 0.15, 0.11))},
        "rookie_usage": {"n": 200, "median_games": 13.0, "share_8plus": 0.691, "share_12plus": 0.544},
        "player_inflow": inflow(),
        "data": {"regular_weeks_run": 18, "completed_games": 285},
    }
    obs.update(over)
    return obs


# ------------------------------------------------------------------ position groups

def test_mu_group_of_maps_madden_positions():
    assert C.mu_group_of("LEDG") == "DL" and C.mu_group_of("REDG") == "DL"
    assert C.mu_group_of("MIKE") == "LB" and C.mu_group_of("WILL") == "LB" and C.mu_group_of("SAM") == "LB"
    assert C.mu_group_of("LT") == "OL" and C.mu_group_of("RG") == "OL"
    assert C.mu_group_of("HB") == "RB" and C.mu_group_of("FB") == "RB"
    assert C.mu_group_of("CB") == "DB" and C.mu_group_of("FS") == "DB"
    assert C.mu_group_of("LS") is None and C.mu_group_of(None) is None


# ------------------------------------------------------------------ pure extractors

def test_coach_changes_counts_hires_and_midseason():
    tenures = [
        (1, 10, 2024, None),          # team 1 keeps its coach
        (2, 20, 2022, 2026),          # team 2 fires: 21 takes over in 2027
        (2, 21, 2027, None),
        (3, 30, 2020, 2026),          # team 3's second coach starts inside 2026 -> mid-season
        (3, 31, 2026, None),
    ]
    out = C.coach_changes(tenures, 2026)
    assert out["between_seasons"] == 1
    assert out["midseason"] == 1
    assert out["teams"] == 3


def test_coach_changes_matches_the_p2g_shape():
    # five teams end a tenure in 2026 and hire a new head coach for 2027; 27 keep theirs
    tenures = [(t, 100 + t, 2020, (2026 if t < 5 else None)) for t in range(32)]
    tenures += [(t, 200 + t, 2027, None) for t in range(5)]
    out = C.coach_changes(tenures, 2026)
    assert out["between_seasons"] == 5 and out["midseason"] == 0 and out["teams"] == 32
    assert out["vacancies"] == 0


def test_coach_changes_counts_a_hot_seat_midseason_firing():
    # JR's rule (2026-11-17): the MIDSEASON phase closes the fired coach's tenure at 2026 and the successor starts
    # 2027, so there is no second tenure inside 2026 -- the register's own coach_hot_seat row is the change.
    tenures = [(1, 10, 2020, 2026), (1, 11, 2027, None),
               (2, 20, 2020, 2026)]                    # fired mid-season, no successor yet (a vacancy too)
    out = C.coach_changes(tenures, 2026, midseason_fires=[1, 2])
    assert out["midseason"] == 2
    assert out["teams"] == 2
    # A team the hot seat did not fire, and a fire with no tenure row, contribute nothing.
    assert C.coach_changes(tenures, 2026, midseason_fires=[7])["midseason"] == 0


def test_an_unfilled_vacancy_is_still_a_change():
    # F8: the coach's tenure ends in 2026 and the walk stopped before a successor was hired
    out = C.coach_changes([(1, 10, 2020, 2026)], 2026)
    assert out["between_seasons"] == 1 and out["vacancies"] == 1


def test_trade_counts_splits_in_season_and_offseason():
    rows = [
        (2026, 1, "APPROVED", "IN_SEASON"),
        (2026, 18, "EXECUTED", "IN_SEASON"),
        (2026, 23, "APPROVED", "IN_SEASON"),     # a playoff-week deal is still in-season
        (2026, 1, "PROPOSED", "IN_SEASON"),      # not a deal
        (2026, 1, "STALLED", "IN_SEASON"),
        (2026, 8, "APPROVED", "OFFSEASON"),
        (2026, 8, "APPROVED", "DRAFT_DAY"),
        (2025, 5, "APPROVED", "IN_SEASON"),      # another season
    ]
    out = C.trade_counts(rows, 2026, last_week=23)
    assert out["in_season"] == 3
    assert out["offseason"] == 2
    assert out["all"] == 5
    assert out["proposed"] == 7
    assert out["by_status"]["STALLED"] == 1


def test_career_lengths_use_years_of_experience_else_distinct_seasons():
    rows = [
        ("a", 2026, 2026, "QB", 8),      # retires with 8 years pro -> 9 seasons
        ("a", 2026, 2025, "QB", 7),
        ("b", 2026, 2026, "HB", None),    # no YoE -> two distinct seasons in the database
        ("b", 2026, 2025, "HB", None),
        ("c", 2026, 2026, "LT", 3),
        ("d", 2026, 2026, "QB", 2),       # a second QB so the group has a median
        ("e", 2026, 2026, "QB", 5),
    ]
    out = C.career_lengths(rows, drafted_ids={"a", "c", "d", "e"})
    assert out["careers"] == 5
    assert out["all_players"]["QB"]["n"] == 3 and out["all_players"]["QB"]["median"] == 6
    assert out["all_players"]["RB"].get("median") is None and out["all_players"]["RB"]["n"] == 1
    assert out["drafted"]["QB"]["n"] == 3
    assert "LB" not in out["all_players"]


def test_retirement_ages_split_the_cohort():
    rows = [("a", 2026, "QB", 33), ("b", 2026, "HB", 27), ("c", 2026, "LT", 31),
            ("d", 2026, "WR", None), ("e", 2026, "LS", 40), ("f", 2026, "QB", 31)]
    out = C.retirement_ages(rows, drafted_ids={"a", "b", "f"})
    assert out["n"] == 4                       # the age-less and the unknown position are skipped
    assert out["all_players"]["QB"]["n"] == 2 and out["all_players"]["QB"]["median"] == 31
    assert set(out["drafted"]) == {"QB", "RB"}


def test_movement_counts_needs_eight_games_both_seasons():
    rows = [
        ("a", 2025, 1, 17), ("a", 2026, 2, 16),   # eligible, moved
        ("b", 2025, 1, 17), ("b", 2026, 1, 15),   # eligible, stayed
        ("c", 2025, 1, 5), ("c", 2026, 2, 17),    # too few games last season
        ("d", 2025, 1, 17), ("d", 2026, None, 0),  # no team this season
        ("e", 2025, 1, 17),                       # only one season
    ]
    out = C.movement_counts(rows)
    assert out["eligible"] == 2 and out["moved"] == 1 and out["rate"] == 0.5
    assert out["from_season"] == 2025 and out["to_season"] == 2026
    assert C.movement_counts(rows[:1]) is None


def test_a_started_season_is_eight_weeks_at_the_players_own_position():
    rows = []
    for week in range(1, 9):                      # 8 weeks at QB: a started season
        rows.append((1, 2026, week, "QB", "QB", "MU_COACH"))
    for week in range(1, 8):                      # 7 weeks: not enough
        rows.append((2, 2026, week, "QB", "QB", "MU_COACH"))
    for week in range(1, 19):                     # depth 1 only at KR: a returner, never a start
        rows.append((3, 2026, week, "KR", "WR", "MU_COACH"))
    for week in range(1, 19):                     # depth 1 in another position's slot
        rows.append((4, 2026, week, "HB", "WR", "MU_COACH"))
    for week in range(1, 19):                     # MADDEN is the read-back fallback and counts (R2b)
        rows.append((5, 2026, week, "QB", "QB", "MADDEN"))
    for week in range(1, 9):                      # JR's chart counts
        rows.append((6, 2026, week, "WR", "WR", "JR"))
    assert C.started_seasons(rows) == {1: {2026}, 5: {2026}, 6: {2026}}


def test_draft_outcomes_by_round_and_started_seasons():
    rows = [
        (1, 2025, "1", "QB", 17), (2, 2025, "1", "WR", 14), (3, 2025, "1", "TE", 3),
        (4, 2025, "2", "HB", 16),
        (5, 2026, "1", "QB", 10),                 # too recent for a 2+ started-season share
        (6, 2025, "UDFA", "WR", 9),               # not a drafted round
    ]
    started = {1: {2025, 2026}, 2: {2025, 2026}, 3: {2025}, 4: {2025}}
    out = C.draft_outcomes(rows, started, through_season=2026)
    assert out["1"]["n"] == 3 and out["1"]["share_started_2plus"] == 0.667
    assert out["2"]["share_started_2plus"] == 0.0
    assert "1" in out and out["1"]["games_median"] == 14


def test_rookie_usage_excludes_linemen():
    rows = [(1, 2026, "1", "QB", 17), (2, 2026, "1", "HB", 10), (3, 2026, "1", "LT", 17),
            (4, 2026, "2", "CB", 6), (5, 2026, "3", "LS", 9)]
    out = C.rookie_usage(rows)
    assert out["n"] == 3                       # QB, HB, CB
    assert out["median_games"] == 10
    assert out["share_8plus"] == 0.667


def test_player_inflow_splits_drafted_and_undrafted_exactly():
    """P3-06a: with Madden's draft round, the split is exact and veterans first seen are not rookies."""
    rows = [(1, 2026, 0, 1), (2, 2026, 0, 7), (3, 2026, 0, None), (4, 2026, 5, 2)]
    out = C.player_inflow(rows, slots={2026: 1700}, classes={2026: 389}, picks={2026: 224})
    inf = out[2026]
    assert inf["newcomers"] == 4 and inf["rookies"] == 3
    assert inf["drafted"] == 2 and inf["undrafted"] == 1
    assert inf["veteran_newcomers"] == 1
    assert inf["split_source"] == "exact"
    assert inf["bound"] == round(1700 / 4, 2)
    assert inf["bound_53"] == round(1696 / 4, 2)


def test_player_inflow_bounds_an_older_database_by_the_pick_count():
    """P3-06a: a pre-reader-v9 database has no draft round, so the 224-pick class bounds the split.

    The bound is what the 2015-2025 fit recorded on p2c: 389 entrants, 224 picks, 165 undrafted, and
    1,696 active slots / 389 entrants = 4.36, the real all-comers mean.
    """
    rows = [(pid, 2027, 0, None) for pid in range(1, 390)]
    out = C.player_inflow(rows, slots={2027: 1869}, classes={2027: 389}, picks={2027: 224})
    inf = out[2027]
    assert inf["newcomers"] == 389 and inf["split_source"] == "bounded"
    assert inf["drafted"] == 224 and inf["undrafted"] == 165
    assert inf["bound"] == round(1869 / 389, 2)
    assert inf["bound_53"] == round(1696 / 389, 2)          # 4.36, the real all-comers mean


def test_player_inflow_without_a_class_is_unknown_not_drafted():
    out = C.player_inflow([(1, 2030, 0, None)], slots={2030: 1700})
    inf = out[2030]
    assert inf["split_source"] == "unknown"
    assert inf["drafted"] == 0 and inf["undrafted"] == 1
    assert inf["class_size"] is None and inf["picks"] is None


def test_player_inflow_refuses_to_bound_more_picks_than_rookies():
    """M-0956 F1: the bounded split rests on "a drafted player must enter", so 10 rookies against 15
    scheduled pick slots cannot report "10 drafted, 0 undrafted" — the premise has failed and the split is
    unknown, with both halves None rather than a claimed zero."""
    rows = [(pid, 2030, 0, None) for pid in range(1, 11)]
    inf = C.player_inflow(rows, slots={2030: 500}, classes={2030: 300}, picks={2030: 15})[2030]
    assert inf["rookies"] == 10 and inf["picks"] == 15
    assert inf["drafted"] is None and inf["undrafted"] is None
    assert inf["split_source"] == "bounded_inconsistent"
    assert inf["bound"] == round(500 / 10, 2)          # the roster bound never depended on the split


def test_player_inflow_still_bounds_a_class_at_least_as_large_as_its_picks():
    """The valid bounded shape is unchanged: 20 rookies and 15 picks is 15 drafted and 5 undrafted, and
    p2c's 244 rookies against 224 picks is still 224 drafted and 20 undrafted."""
    twenty = C.player_inflow([(pid, 2030, 0, None) for pid in range(1, 21)], picks={2030: 15})[2030]
    assert (twenty["drafted"], twenty["undrafted"], twenty["split_source"]) == (15, 5, "bounded")
    p2c = C.player_inflow([(pid, 2027, 0, None) for pid in range(1, 245)], picks={2027: 224})[2027]
    assert (p2c["drafted"], p2c["undrafted"], p2c["split_source"]) == (224, 20, "bounded")


def test_an_unknown_inflow_split_reads_as_unknown_not_as_none():
    """M-0956 F1: when the split is unknown the report says so in words; it never prints `None` (the gate's
    observed text or the markdown section)."""
    inf = inflow(newcomers=10, slots=500)
    inf["seasons"][2026].update(drafted=None, undrafted=None, picks=15,
                                split_source="bounded_inconsistent")
    rep = C.compare_decisions(observed(player_inflow=inf), targets())
    gate = _gate(rep, "A1.inflow")
    assert gate.observed == "10 (draft split unknown; 15 picks for 10 rookies, bounded_inconsistent)"
    text = C.format_report(rep)
    assert "None drafted" not in text and "None undrafted" not in text
    assert "the draft split is **unknown**" in text


# ------------------------------------------------------------------ scoring

def _gate(report, code):
    return next(g for g in report.gates if g.code == code)


def test_all_pass():
    rep = C.compare_decisions(observed(), targets())
    assert rep.overall == C.PASS
    assert all(g.verdict == C.PASS for g in rep.gates if g.verdict != C.REPORT_ONLY)
    # inflow, A5.shape, FA-1a, FA-1b, FA-1c: report only (M-4455/M-4456 turned A4.offseason and A3.midseason on)
    assert rep.counts()[C.PASS] == len(rep.gates) - 5


def test_a_failing_gate_fails_the_report():
    obs = observed()
    obs["trades"]["by_season"][2026]["in_season"] = 61         # far outside the 3-25 per-season band
    rep = C.compare_decisions(obs, targets())
    assert _gate(rep, "A4.in_season").verdict == C.FAIL
    assert rep.overall == C.FAIL


def test_missing_data_is_not_a_silent_pass():
    obs = observed(career_length={"drafted": {}, "all_players": {}, "careers": 0})
    obs["meta"]["drafted_cohort"] = 0
    rep = C.compare_decisions(obs, targets())
    g = _gate(rep, "A1.QB")
    assert g.verdict == C.NOT_MEASURED and "drafted cohort is empty" in g.detail
    assert rep.overall == C.INCOMPLETE


def test_small_cohorts_are_not_measured():
    cl = {g: {"n": 20, "median": 5.0} for g in GROUPS}
    cl["QB"] = {"n": 3, "median": 5.0}
    rep = C.compare_decisions(observed(career_length={"drafted": cl, "all_players": {}, "careers": 3}),
                              targets())
    assert _gate(rep, "A1.QB").verdict == C.NOT_MEASURED
    assert _gate(rep, "A1.RB").verdict == C.PASS


def test_in_season_trades_need_the_weekly_engine():
    obs = observed(data={"regular_weeks_run": 0})
    for entry in obs["trades"]["by_season"].values():
        entry["regular_weeks_run"] = 0
    rep = C.compare_decisions(obs, targets())
    g = _gate(rep, "A4.in_season")
    assert g.verdict == C.NOT_MEASURED and "weekly league office" in g.detail
    assert _gate(rep, "A4.offseason").verdict == C.PASS      # the offseason engine's own receipts are separate


# ------------------------------------------------------------------ A4's week guard and the seed week (JR, 2026-12-01)

def test_the_seed_week_is_the_one_week_a_season_may_lack():
    """`season_loop` creates the database at the clone's own week and never plans it (the --auto-init load runs
    before the league office, and a repeat ingest of that week is a no-op), so a first season runs weeks 2-18.
    JR, 2026-12-01: that season counts for A4. Every other missing week, or two short, still does not."""
    assert C.weekly_shortfall({"regular_weeks_run": 18, "regular_weeks": list(range(1, 19))}) is None
    assert C.weekly_shortfall({"regular_weeks_run": 17, "regular_weeks": list(range(2, 19))}) is None
    assert C.weekly_shortfall({"regular_weeks_run": 17, "regular_weeks": [1, 2, 3, 4, 5, 6, 7, 8,
                                                                       10, 11, 12, 13, 14, 15, 16, 17, 18]})
    assert C.weekly_shortfall({"regular_weeks_run": 16, "regular_weeks": list(range(3, 19))})
    # a count with no week list cannot prove the gap is week 1, so it stays short (an older extract)
    assert C.weekly_shortfall({"regular_weeks_run": 17})


def test_a4_counts_a_seed_week_season_and_says_so():
    obs = observed()
    obs["trades"]["by_season"][2026] = trade_entry(regular_weeks_run=17, regular_weeks=range(2, 19))
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.PASS                                   # 13/13/13, all in band
    assert "seed week" in g.detail and "2026" in g.detail        # never a silent count


def test_one_seed_week_season_is_still_one_of_three():
    obs = observed()
    obs["trades"]["by_season"] = {2026: trade_entry(regular_weeks_run=17, regular_weeks=range(2, 19))}
    obs["trades"]["in_season"] = 13
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.INCOMPLETE and g.observed == "13 (1 of 3 seasons)"


def test_the_report_names_the_seed_week_and_the_three_season_gate_not_the_old_note():
    """M-3253 LOW-2: a 17-week seed-week season IS counted by A4, so the report must not claim that
    `season_loop` never ran week by week. It names the two real reasons the window can be short: the
    seed week, and the three-season rule — the gate's own wording."""
    obs = observed()
    obs["trades"]["by_season"][2026] = trade_entry(regular_weeks_run=17, regular_weeks=range(2, 19))
    obs["data"] = {"regular_weeks_run": 17, "completed_games": 285}
    rep = C.compare_decisions(obs, targets())
    assert _gate(rep, "A4.in_season").verdict == C.PASS              # the season counts
    text = C.format_report(rep)
    body = text.split("## What the run held")[1]
    assert "sims the whole season" not in text and "weekly shadow season" not in text
    assert "week 1 being the seed week the walk cannot plan" in body
    assert "three consecutive simulated seasons" in body


def test_the_unmeasured_trade_gate_names_the_full_week_rule_not_the_old_note():
    """M-3253 LOW-2: the empty-`trade_series` detail also said `season_loop sims the season offline`."""
    obs = observed(data={"regular_weeks_run": 0})
    for entry in obs["trades"]["by_season"].values():
        entry["regular_weeks_run"] = 0
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert "sims the season offline" not in g.detail and "shadow season" not in g.detail
    assert "weekly league office" in g.detail
    assert "seed week" in g.detail and "three consecutive" in g.detail


def test_a_season_missing_another_week_does_not_count():
    obs = observed()
    obs["trades"]["by_season"][2026] = trade_entry(
        regular_weeks_run=17, regular_weeks=[1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15, 16, 17, 18])
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.INCOMPLETE                              # 2024 and 2025 only
    assert "2026 (17 of 18 REGULAR_WEEK runs)" in g.detail


# ------------------------------------------------------------------ A4's per-week engine evidence (M-4451)

def test_trade_window_shortfall_needs_every_week_and_names_the_missing_one():
    assert C.trade_window_shortfall({"proposal_weeks": range(2, 9)}) is None
    assert C.trade_window_shortfall({"receipt_weeks": range(2, 9)}) is None
    assert C.trade_window_shortfall({"proposal_weeks": [2, 3, 4, 5, 7, 8],
                                     "receipt_weeks": []}) == "no proposals or weekly-engine receipt for week 6"
    assert C.trade_window_shortfall({"proposal_weeks": [2, 3], "receipt_weeks": [2]}) == \
        "no proposals or weekly-engine receipt for weeks 4, 5, 6, 7, 8"
    # an older extract cannot prove the weeks ran, so it is fail-closed, never a silent pass
    assert "per-week trade-window evidence" in C.trade_window_shortfall({})


def test_a_trade_window_week_with_no_engine_evidence_makes_the_season_unmeasurable():
    """RPLY 2028 week 6 (M-4446 (b), M-4451): the ingest child was killed before `step_gm`, so the week has
    0 proposals, 0 transactions and 0 projections although its league office row is WRITTEN. A4 must drop the
    season and name the week, not score a count that never saw it."""
    obs = observed()
    entry = obs["trades"]["by_season"][2026]
    entry["proposal_weeks"] = [2, 3, 4, 5, 7, 8]
    entry["receipt_weeks"] = [2, 3, 4, 5, 7, 8]        # week 6: the weekly engine pass never finished
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.INCOMPLETE                    # 2024 and 2025 only
    assert "2026 (no proposals or weekly-engine receipt for week 6)" in g.detail


def test_a_quiet_week_with_a_weekly_engine_receipt_still_counts():
    obs = observed()
    entry = obs["trades"]["by_season"][2026]
    entry["proposal_weeks"] = [2, 3, 4, 5, 7, 8]       # no proposal in week 6, but the pass ran there
    entry["receipt_weeks"] = [2, 3, 4, 5, 6, 7, 8]
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.PASS                          # 13/13/13, all in band
    # a legacy season (no gm_week_runs rows) keeps the projections fallback, and the note names the week that
    # rests on them alone (M-4464 F1) instead of letting it read like a receipt
    assert "no GM receipt for week 6 (the season predates gm_week_runs)" in g.detail


def test_the_rply_2028_shape_flags_week_6_and_leaves_2026_2027_complete():
    """The acceptance's read-only recompute, as a fixture: 2026 and 2027 carry every trade-window week; 2028
    lost week 6 with the killed ingest child and is the only season A4 leaves out."""
    obs = observed()
    obs["season"] = 2028
    trades = {2026: trade_entry(), 2027: trade_entry(),
              2028: trade_entry(in_season=16, proposal_weeks=[1, 2, 3, 4, 5, 7, 8], receipt_weeks=[])}
    obs["trades"] = dict(trades[2028], by_season=trades)
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.INCOMPLETE
    assert g.observed == "2026 13, 2027 13 (2 of 3 seasons)"   # 2026 and 2027 only
    assert "2028 (no proposals or weekly-engine receipt for week 6)" in g.detail
    assert "2026 (" not in g.detail and "2027 (" not in g.detail


def test_an_extract_without_per_week_evidence_cannot_score_the_weeks():
    obs = observed()
    for entry in obs["trades"]["by_season"].values():
        entry.pop("proposal_weeks")
        entry.pop("receipt_weeks")
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.NOT_MEASURED
    assert "per-week trade-window evidence" in g.detail


# --------------------------------------------- the GM receipt, not the projections (M-4479 F1)

def test_a_gm_week_receipt_is_the_evidence_and_projections_never_prove_the_pass_ran():
    """F1: `fantasy_projections` are written before `step_gm`, so a season with receipts must not fall back to
    them. A week with projections and no receipt or proposal is named, exactly like a week with nothing."""
    receipts = {"proposal_weeks": [1], "gm_week_weeks": [2, 3, 4, 5, 7, 8],
                "gm_week_failed": [], "gm_week_receipts": True,
                "receipt_weeks": [1, 2, 3, 4, 5, 6, 7, 8]}      # week 6 has projections only
    assert C.trade_window_shortfall(receipts) == "no proposals or weekly-engine receipt for week 6"
    assert C.trade_window_missing_weeks(receipts) == [6]
    # with the receipt row present, the same week is evidence
    receipts["gm_week_weeks"] = [2, 3, 4, 5, 6, 7, 8]
    assert C.trade_window_shortfall(receipts) is None
    assert C.trade_window_note(receipts) == ""


def test_a_failed_gm_pass_is_named_as_failed_not_as_missing():
    entry = {"proposal_weeks": [1, 2, 3, 4, 5, 7, 8], "gm_week_weeks": [1, 2, 3, 4, 5, 7, 8],
             "gm_week_failed": [6], "gm_week_receipts": True, "receipt_weeks": []}
    assert C.trade_window_shortfall(entry) == \
        "the weekly GM pass failed in week 6 (gm_week_runs status FAILED)"
    entry["gm_week_failed"] = [6, 8]
    entry["gm_week_weeks"] = [1, 2, 3, 4, 5, 7]
    entry["proposal_weeks"] = [1, 2, 3, 4, 5, 7]
    assert C.trade_window_shortfall(entry) == \
        "the weekly GM pass failed in weeks 6, 8 (gm_week_runs status FAILED)"


def test_a_legacy_season_keeps_the_projections_fallback_and_the_note_names_its_weeks():
    legacy = {"proposal_weeks": [1, 3, 4, 5, 6, 7, 8], "gm_week_weeks": [], "gm_week_failed": [],
              "gm_week_receipts": False, "receipt_weeks": [1, 2, 3, 4, 5, 6, 7, 8]}
    assert C.trade_window_shortfall(legacy) is None                  # 2026 week 2: a quiet week, not a hole
    assert C.trade_window_note(legacy) == \
        ("no GM receipt for week 2 (the season predates gm_week_runs); those weeks count on fantasy "
         "projections alone")
    legacy["receipt_weeks"] = [1, 3, 4, 5, 6, 7, 8]                  # nothing at all for week 2
    assert C.trade_window_shortfall(legacy) == "no proposals or weekly-engine receipt for week 2"


def test_week_one_needs_evidence_when_its_run_is_written():
    """F1b: `trade_counts` counts week 1 and the trade window is 1-8, so a planned week 1 needs evidence; a
    season seeded at week 1 (no week-1 REGULAR_WEEK run) still does not require it."""
    planned = {"proposal_weeks": [2, 3, 4, 5, 6, 7, 8], "gm_week_weeks": [], "gm_week_failed": [],
               "gm_week_receipts": False, "receipt_weeks": [2, 3, 4, 5, 6, 7, 8],
               "regular_weeks": list(range(1, 19))}
    assert C.trade_window_shortfall(planned) == "no proposals or weekly-engine receipt for week 1"
    planned["regular_weeks"] = list(range(2, 19))                   # the seed week was never planned
    assert C.trade_window_shortfall(planned) is None
    planned["proposal_weeks"] = [1] + planned["proposal_weeks"]
    planned["regular_weeks"] = list(range(1, 19))
    assert C.trade_window_shortfall(planned) is None


# --------------------------------------------- JR's recorded acceptance (M-4449)

def _acceptance(**over):
    entry = {"gate": "A4.in_season", "database": "madden_tune_rply", "seasons": [2026, 2027, 2028],
             "missing": {"2028": [6]}, "decision": "M-4449", "accepted_by": "JR",
             "accepted_on": "2026-12-10", "note": "week 6's weekly engines were killed mid-week (M-4446)"}
    entry.update(over)
    return entry


def test_the_rply_acceptance_is_exact_never_a_general_exception():
    """M-4449 option (a): the record applies to its own gate, database, window and weeks only."""
    acc = [_acceptance()]
    assert C.accepted_exception(acc, "A4.in_season", "madden_tune_rply", [2026, 2027, 2028], {2028: [6]})
    assert C.accepted_exception(acc, "A4.in_season", "madden_tune_p6window", [2026, 2027, 2028], {2028: [6]}) is None
    assert C.accepted_exception(acc, "A4.in_season", None, [2026, 2027, 2028], {2028: [6]}) is None
    assert C.accepted_exception(acc, "A4.in_season", "madden_tune_rply", [2027, 2028, 2029], {2028: [6]}) is None
    # an extra missing week inside the accepted season is outside the acceptance
    assert C.accepted_exception(acc, "A4.in_season", "madden_tune_rply", [2026, 2027, 2028],
                                {2028: [5, 6]}) is None
    # a season the record does not list may not carry a shortfall of its own
    assert C.accepted_exception(acc, "A4.in_season", "madden_tune_rply", [2026, 2027, 2028],
                                {2027: [4], 2028: [6]}) is None
    assert C.accepted_exception(acc, "A4.offseason", "madden_tune_rply", [2026, 2027, 2028], {2028: [6]}) is None


def test_the_shipped_exception_file_records_jr_m4449_for_rply():
    """The record the tool reads is the commit: M-4449, A4.in_season, madden_tune_rply, 2028 week 6."""
    exceptions = C.read_acceptance_exceptions()
    hit = C.accepted_exception(exceptions, "A4.in_season", "madden_tune_rply", [2026, 2027, 2028],
                               {2028: [6]})
    assert hit and hit["decision"] == "M-4449" and hit["accepted_by"] == "JR"
    assert C.accepted_exception(exceptions, "A4.in_season", "madden_tune_p6window", [2026, 2027, 2028],
                                {2028: [6]}) is None


def test_a_missing_or_malformed_exception_file_accepts_nothing(tmp_path):
    assert C.read_acceptance_exceptions(str(tmp_path / "missing.json")) == []
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert C.read_acceptance_exceptions(str(bad)) == []
    bad.write_text('{"exceptions": "nope"}', encoding="utf-8")
    assert C.read_acceptance_exceptions(str(bad)) == []


def test_the_accepted_exception_scores_the_gate_and_still_lists_the_week():
    """A4.in_season renders PASS (accepted exception, M-4449) with 2028 week 6 in the note; without the record
    the same window is INCOMPLETE."""
    obs = observed()
    obs["season"] = 2028
    trades = {2026: trade_entry(in_season=22), 2027: trade_entry(in_season=21),
              2028: trade_entry(in_season=16, proposal_weeks=[1, 2, 3, 4, 5, 7, 8], receipt_weeks=[])}
    obs["trades"] = dict(trades[2028], by_season=trades)
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.INCOMPLETE
    assert "2028 (no proposals or weekly-engine receipt for week 6)" in g.detail

    g = _gate(C.compare_decisions(obs, targets(), acceptance=[_acceptance()], database="madden_tune_rply"),
              "A4.in_season")
    assert g.verdict == C.PASS
    assert g.observed == "19.6667 (mean of 2026 22, 2027 21, 2028 16) (accepted exception, M-4449)"
    assert "accepted exception (M-4449, JR 2026-12-10): 2028 week 6" in g.detail
    assert "week 6's weekly engines were killed mid-week (M-4446)" in g.detail

    # another database gets nothing, even with the same window and week
    g = _gate(C.compare_decisions(obs, targets(), acceptance=[_acceptance()], database="madden_tune_other"),
              "A4.in_season")
    assert g.verdict == C.INCOMPLETE


def test_the_cli_cannot_be_handed_another_exception_record():
    """M-4495 N1: JR's authority is not a tool argument. The old `--acceptance-exceptions PATH` flag let any
    caller point the tool at a forged record (the M-FORGED repro), so it is gone; argparse refuses it and
    `run()` has no parameter that supplies another file."""
    import inspect

    with pytest.raises(SystemExit) as exc:
        C.main(["--dsn", "host=localhost dbname=x user=postgres password=postgres", "--season", "2028",
                "--acceptance-exceptions", "/tmp/forged.json"])
    assert exc.value.code == 2
    assert "exceptions_path" not in inspect.signature(C.run).parameters


def test_an_exception_record_needs_jr_and_a_board_decision(tmp_path):
    """M-4495 N1: an entry is an exception only when `accepted_by` is exactly JR and the decision is a board id
    (`M-<digits>`). A forged or malformed record is not consulted at all."""
    path = tmp_path / "exceptions.json"
    for bad in (_acceptance(accepted_by="not-JR"), _acceptance(decision="M-FORGED"),
                _acceptance(decision="4449"), _acceptance(decision=None),
                _acceptance(accepted_by="jr")):
        path.write_text(json.dumps({"exceptions": [bad]}), encoding="utf-8")
        assert C.read_acceptance_exceptions(str(path)) == []
    good = _acceptance()
    path.write_text(json.dumps({"exceptions": [good]}), encoding="utf-8")
    assert C.read_acceptance_exceptions(str(path)) == [good]


def test_the_accepted_row_keeps_the_shortfall_text():
    """M-4495 N2: the accepted row keeps the shortfall's own words ("no proposals or weekly-engine receipt for
    week 6") beside the accepted-exception label, as M-4481 asked, not just the week number."""
    obs = observed()
    obs["season"] = 2028
    trades = {2026: trade_entry(in_season=22), 2027: trade_entry(in_season=21),
              2028: trade_entry(in_season=16, proposal_weeks=[1, 2, 3, 4, 5, 7, 8], receipt_weeks=[])}
    obs["trades"] = dict(trades[2028], by_season=trades)
    g = _gate(C.compare_decisions(obs, targets(), acceptance=[_acceptance()], database="madden_tune_rply"),
              "A4.in_season")
    assert g.verdict == C.PASS
    assert "no proposals or weekly-engine receipt for week 6" in g.detail


def test_a_pure_score_cannot_be_handed_a_forged_record():
    """M-4528 N4: defence in depth — `accepted_exception` re-checks JR and the board id, so even a caller that
    builds the acceptance list itself (`compare_decisions(acceptance=)`) cannot score a forged record. A genuine
    record still scores, so the check is not a blanket refusal."""
    obs = observed()
    obs["season"] = 2028
    trades = {2026: trade_entry(in_season=22), 2027: trade_entry(in_season=21),
              2028: trade_entry(in_season=16, proposal_weeks=[1, 2, 3, 4, 5, 7, 8], receipt_weeks=[])}
    obs["trades"] = dict(trades[2028], by_season=trades)
    for forged in (_acceptance(accepted_by="not-JR"), _acceptance(decision="M-FORGED"),
                   _acceptance(decision=None), _acceptance(accepted_by="jr")):
        g = _gate(C.compare_decisions(obs, targets(), acceptance=[forged], database="madden_tune_rply"),
                  "A4.in_season")
        assert g.verdict == C.INCOMPLETE
    g = _gate(C.compare_decisions(obs, targets(), acceptance=[_acceptance()], database="madden_tune_rply"),
              "A4.in_season")
    assert g.verdict == C.PASS


# --------------------------------------------- the same rules on real Postgres (F5)

@pytest.mark.integration
def test_gm_week_runs_are_the_trade_window_evidence_in_postgres():
    """M-4479 F1/F5 on real Postgres, rolled back (seasons 1901-1903 are fictional).

    Every season gets 18 REGULAR_WEEK runs and projections for weeks 1-8, and gm_week_runs WRITTEN rows for
    weeks 1-5 and 7-8. Week 6 has projections and no receipt: A4 leaves the season out and names week 6. Adding
    the week-6 receipt makes the season scorable again, and a FAILED receipt is named as failed, not missing.
    """
    import psycopg
    dsn = _scratch_dsn()
    seasons = [1901, 1902, 1903]
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            if not cur.execute("SELECT to_regclass('gm_week_runs') IS NOT NULL").fetchone()[0]:
                pytest.skip("the scratch database has not had 2027_03_07_gm_week_runs applied")
            for table in ("gm_week_runs", "fantasy_projections", "gm_trade_proposals", "league_office_runs"):
                cur.execute(f"DELETE FROM {table} WHERE season = ANY(%s)", (seasons,))
            for s in seasons:
                for w in range(1, 19):
                    cur.execute("INSERT INTO league_office_runs (season, week, stage, save_name, status, edits) "
                                "VALUES (%s, %s, 'REGULAR_WEEK', 'test', 'WRITTEN', '{}'::jsonb)", (s, w))
                for w in range(1, 9):
                    cur.execute("INSERT INTO fantasy_projections (season, week, player_name) "
                                "VALUES (%s, %s, 'Test Player')", (s, w))
                for w in (1, 2, 3, 4, 5, 7, 8):
                    cur.execute("INSERT INTO gm_week_runs (season, week, proposals, status) "
                                "VALUES (%s, %s, 1, 'WRITTEN')", (s, w))
                if s != 1903:
                    cur.execute("INSERT INTO gm_week_runs (season, week, proposals, status) "
                                "VALUES (%s, 6, 0, 'WRITTEN')", (s,))

            evidence = C.read_trade_window_evidence(cur, seasons)
            assert evidence[1903]["gm_week_receipts"] is True
            assert evidence[1903]["gm_week_weeks"] == [1, 2, 3, 4, 5, 7, 8]
            assert C.trade_window_shortfall(evidence[1903]) == \
                "no proposals or weekly-engine receipt for week 6"

            obs = observed()
            obs["season"] = 1903
            trades = {}
            for s in seasons:
                entry = trade_entry(in_season=13)
                entry.update(C.read_trade_window_evidence(cur, [s])[s])
                trades[s] = entry
            obs["trades"] = dict(trades[1903], by_season=trades)
            g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
            assert g.verdict == C.INCOMPLETE
            assert "1903 (no proposals or weekly-engine receipt for week 6)" in g.detail

            # the receipt for week 6: the season is scorable again and its verdict is unchanged
            cur.execute("INSERT INTO gm_week_runs (season, week, proposals, status) VALUES (1903, 6, 0, 'WRITTEN')")
            evidence = C.read_trade_window_evidence(cur, [1903])
            assert C.trade_window_shortfall(evidence[1903]) is None
            trades[1903].update(evidence[1903])
            obs["trades"] = dict(trades[1903], by_season=trades)
            g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
            assert g.verdict == C.PASS

            # a failed pass is named as failed
            cur.execute("UPDATE gm_week_runs SET status = 'FAILED', detail = 'killed' "
                        "WHERE season = 1903 AND week = 6")
            evidence = C.read_trade_window_evidence(cur, [1903])
            assert C.trade_window_shortfall(evidence[1903]) == \
                "the weekly GM pass failed in week 6 (gm_week_runs status FAILED)"
        finally:
            conn.rollback()


@pytest.mark.integration
def test_the_stage_flag_fallback_is_read_on_real_postgres():
    """M-4464 F5 on real Postgres, rolled back (seasons 1904-1906 are fictional).

    The `stage:` flag is the per-stage evidence when `gm_offseason_state` is absent: flags 1-5 make the season
    scorable, flags stopping at 3 leave it out and name the stage, and a season with no flags and no state row
    has no receipt at all.
    """
    import psycopg
    dsn = _scratch_dsn()
    seasons = [1904, 1905, 1906]
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            if not cur.execute("SELECT to_regclass('gm_trade_proposals') IS NOT NULL").fetchone()[0]:
                pytest.skip("the scratch database has no gm_trade_proposals table")
            teams = [r[0] for r in cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2").fetchall()]
            if len(teams) < 2:
                pytest.skip("the scratch database has fewer than two teams")
            cur.execute("DELETE FROM gm_trade_proposals WHERE season = ANY(%s)", (seasons,))
            if cur.execute("SELECT to_regclass('gm_offseason_state') IS NOT NULL").fetchone()[0]:
                cur.execute("DELETE FROM gm_offseason_state WHERE season = ANY(%s)", (seasons,))
            for s, stages in ((1904, (1, 2, 3, 4, 5)), (1905, (1, 2, 3))):
                for n in stages:
                    cur.execute("INSERT INTO gm_trade_proposals (season, week, trade_window, team_a_id, "
                                "team_b_id, status, flags, deal_hash) "
                                "VALUES (%s, %s, 'OFFSEASON', %s, %s, 'PROPOSED', %s, %s)",
                                (s, 24, teams[0], teams[1], [f"stage:{n}"], f"test-{s}-{n}"))

            evidence = C.read_offseason_evidence(cur, seasons)
            assert evidence[1904]["offseason_stage"] is None
            assert evidence[1904]["offseason_stage_flags"] == [1, 2, 3, 4, 5]
            assert C.offseason_shortfall(evidence[1904]) is None
            assert evidence[1905]["offseason_stage_flags"] == [1, 2, 3]
            assert C.offseason_shortfall(evidence[1905]) == \
                "the offseason engine left no stage receipt (stages seen: [1, 2, 3])"
            assert evidence[1906]["offseason_stage_flags"] == []
            assert "no stage receipt" in C.offseason_shortfall(evidence[1906])
        finally:
            conn.rollback()


@pytest.mark.integration
def test_a_forged_exception_file_is_never_read_in_postgres():
    """M-4495 N1 on real Postgres, rolled back (seasons 1907-1909 are fictional).

    The scratch database is RPLY-shaped (18 weekly runs, projections, GM receipts, in-band in-season counts)
    with week 6 missing from 1909, and a well-formed forged record for exactly that database and window is
    written on disk. `run()` reads only the tracked file, so the gate stays INCOMPLETE and M-FORGED is never
    printed; the old `exceptions_path` parameter would have scored it PASS. The same forged list handed
    straight to `compare_decisions` stays INCOMPLETE too (M-4528 N4), so the test is red on `9c82e11d` on
    behaviour, not only on its signature line.
    """
    import inspect
    import os
    import tempfile

    import psycopg
    dsn = _scratch_dsn()
    if not os.path.exists(C.TARGETS_DEFAULT):
        pytest.skip("decision_targets.json is not built (git-ignored)")
    seasons = [1907, 1908, 1909]
    forged_path = None
    assert "exceptions_path" not in inspect.signature(C.run).parameters
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            if not cur.execute("SELECT to_regclass('gm_week_runs') IS NOT NULL").fetchone()[0]:
                pytest.skip("the scratch database has not had 2027_03_07_gm_week_runs applied")
            teams = [r[0] for r in cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2").fetchall()]
            if len(teams) < 2:
                pytest.skip("the scratch database has fewer than two teams")
            for table in ("games", "gm_week_runs", "fantasy_projections", "gm_trade_proposals",
                          "league_office_runs"):
                cur.execute(f"DELETE FROM {table} WHERE season = ANY(%s)", (seasons,))
            for s in seasons:
                cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id, status) "
                            "SELECT %s, g, %s, %s, 'COMPLETED' FROM generate_series(1, 300) AS g",
                            (s, teams[0], teams[1]))
                for w in range(1, 19):
                    cur.execute("INSERT INTO league_office_runs (season, week, stage, save_name, status, edits) "
                                "VALUES (%s, %s, 'REGULAR_WEEK', 'test', 'WRITTEN', '{}'::jsonb)", (s, w))
                for w in range(1, 9):
                    cur.execute("INSERT INTO fantasy_projections (season, week, player_name) "
                                "VALUES (%s, %s, 'Test Player')", (s, w))
                    if s != 1909 or w != 6:
                        cur.execute("INSERT INTO gm_week_runs (season, week, proposals, status) "
                                    "VALUES (%s, %s, 1, 'WRITTEN')", (s, w))
                for w in (1, 2, 3, 4, 5, 7, 8):
                    cur.execute("INSERT INTO gm_trade_proposals (season, week, trade_window, team_a_id, "
                                "team_b_id, status, flags, deal_hash) "
                                "VALUES (%s, %s, 'IN_SEASON', %s, %s, 'APPROVED', '{}', %s)",
                                (s, w, teams[0], teams[1], f"test-{s}-{w}"))
            conn.commit()

            import psycopg.conninfo
            database = psycopg.conninfo.conninfo_to_dict(dsn).get("dbname")
            forged = {"exceptions": [{"gate": "A4.in_season", "database": database, "seasons": seasons,
                                      "missing": {"1909": [6]}, "decision": "M-9999", "accepted_by": "JR",
                                      "accepted_on": "2026-12-11", "note": "forged"}]}
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
                json.dump(forged, fh)
                forged_path = fh.name
            out = C.run(dsn, 1909, write=False)
            g = _gate(out["report"], "A4.in_season")
            assert g.verdict == C.INCOMPLETE
            assert "1909 (no proposals or weekly-engine receipt for week 6)" in g.detail
            assert "M-9999" not in g.detail and "accepted exception" not in g.observed
            with open(forged_path, encoding="utf-8") as fh:      # the forged file existed; it was not read
                assert json.load(fh)["exceptions"][0]["database"] == database
            # Even a caller that hands a forged list (the M-4528 N4 shape: no JR, no board id) straight to the
            # scorer gets nothing.
            with open(C.TARGETS_DEFAULT, encoding="utf-8") as fh:
                decision_targets = json.load(fh)
            forged_entries = [dict(forged["exceptions"][0], decision="M-FORGED", accepted_by="not-JR")]
            scored = C.compare_decisions(out["observed"], decision_targets,
                                         acceptance=forged_entries, database=database)
            g2 = _gate(scored, "A4.in_season")
            assert g2.verdict == C.INCOMPLETE and "M-FORGED" not in g2.detail
        finally:
            if forged_path and os.path.exists(forged_path):
                os.unlink(forged_path)
            conn.rollback()
            with psycopg.connect(dsn) as cleanup:                  # remove the committed fictional seasons
                cur2 = cleanup.cursor()
                for table in ("games", "gm_week_runs", "fantasy_projections", "gm_trade_proposals",
                              "league_office_runs"):
                    cur2.execute(f"DELETE FROM {table} WHERE season = ANY(%s)", (seasons,))


# ------------------------------------------------------------------ the three-season rule (F1)

def test_one_season_is_not_the_gate():
    """A single in-band season is INCOMPLETE: the gate is a three-consecutive-season mean (§1, §7.4)."""
    obs = observed()
    obs["coach_changes"]["by_season"] = {2026: cc_entry(between=5)}
    rep = C.compare_decisions(obs, targets())
    g = _gate(rep, "A3.between_seasons")
    assert g.verdict == C.INCOMPLETE
    assert g.observed == "5 (1 of 3 seasons)"
    assert "1 of 3 seasons" in g.detail


def test_a_one_season_window_is_never_scored_on_the_three_season_mean():
    """M-4211 / M-4200(c): A4 22 on a one-season window is INCOMPLETE, not a FAIL of the mean band.

    22 sits inside A4's per-season band (3-25) but outside the 3-season mean band (5-21); 22 is a real
    per-season count, so the mean band is not a reading of it. On P6REH3 2026 the mean test ran first and
    scored the one-season window as a one-season mean, turning a documented INCOMPLETE into a FAIL.
    """
    obs = observed()
    obs["trades"]["by_season"] = {2026: trade_entry(in_season=22)}
    obs["trades"]["in_season"] = 22
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.INCOMPLETE
    assert g.observed == "22 (1 of 3 seasons)"
    assert "1 of 3 seasons" in g.detail and "mean" not in g.detail


def test_a_two_season_window_is_incomplete_and_prints_no_mean():
    """The mean band describes three seasons; two measured seasons are INCOMPLETE and read as two counts."""
    obs = observed()
    obs["trades"]["by_season"] = {2024: trade_entry(in_season=22), 2025: trade_entry(in_season=22)}
    obs["trades"]["in_season"] = 22
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.INCOMPLETE
    assert g.observed == "2024 22, 2025 22 (2 of 3 seasons)"
    assert "mean" not in g.observed and "2 of 3 seasons" in g.detail


def test_a_true_three_season_mean_near_22_still_fails():
    """The fix must not launder a real 3-season mean: {22, 22, 22} sits in 3-25 each season but not in 5-21."""
    obs = observed()
    obs["trades"]["by_season"] = {s: trade_entry(in_season=22) for s in (2024, 2025, 2026)}
    obs["trades"]["in_season"] = 22
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.FAIL and "3-season mean 22" in g.detail


def test_a_partial_window_with_a_season_outside_its_band_still_fails():
    """The per-season band applies to any window; only the mean needs the full three seasons."""
    obs = observed()
    obs["trades"]["by_season"] = {2026: trade_entry(in_season=30)}
    obs["trades"]["in_season"] = 30
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.FAIL and "2026 30" in g.detail


def test_each_season_must_sit_inside_the_band():
    """{3, 9, 9} has a mean of 7 (inside 4-10) but 3 is below the per-season band, so the gate fails."""
    obs = observed()
    obs["coach_changes"]["by_season"] = {2024: cc_entry(between=3), 2025: cc_entry(between=9),
                                        2026: cc_entry(between=9)}
    obs["coach_changes"]["between_seasons"] = 7
    g = _gate(C.compare_decisions(obs, targets()), "A3.between_seasons")
    assert g.verdict == C.FAIL and "2024 3" in g.detail


def test_three_seasons_in_band_pass_on_the_mean():
    obs = observed()
    obs["coach_changes"]["by_season"] = {2024: cc_entry(between=5), 2025: cc_entry(between=6),
                                        2026: cc_entry(between=7)}
    obs["coach_changes"]["between_seasons"] = 6
    g = _gate(C.compare_decisions(obs, targets()), "A3.between_seasons")
    assert g.verdict == C.PASS
    assert g.observed == "6 (mean of 2024 5, 2025 6, 2026 7)"


# ------------------------------------------------------- a missing band is a clean row (M-4223 LOW-2)

def test_a_targets_file_without_a_per_season_band_scores_not_measured():
    """LOW-2: `b.get("lo")`/`b.get("hi")` give None for a band the targets file lacks, and reading band[0]
    raised TypeError and killed the whole report."""
    obs = observed()
    obs["coach_changes"]["by_season"] = {2024: cc_entry(between=5), 2025: cc_entry(between=6),
                                        2026: cc_entry(between=7)}
    t = targets()
    del t["coach_changes"]["between_seasons"]
    g = _gate(C.compare_decisions(obs, t), "A3.between_seasons")
    assert g.verdict == C.NOT_MEASURED
    assert "no per-season band" in g.detail
    assert g.observed == "6 (mean of 2024 5, 2025 6, 2026 7)"     # the counts are still reported


def test_a_targets_file_without_a_mean_band_scores_not_measured():
    """The mean test runs only on a full window; a missing mean band must not raise there either.

    A4's per-season band is a constant (3–25) while its mean band comes from the targets file, so this is the
    caller that reaches the mean test with no mean band.
    """
    obs = observed()
    obs["trades"]["by_season"] = {s: trade_entry(in_season=13) for s in (2024, 2025, 2026)}
    t = targets()
    del t["trades"]["in_season"]
    g = _gate(C.compare_decisions(obs, t), "A4.in_season")
    assert g.verdict == C.NOT_MEASURED
    assert "no 3-season mean band" in g.detail


def test_a_half_band_never_raises_on_any_caller():
    """Every call site passes `(b.get("lo"), b.get("hi"))`: a band with one end missing is not a band."""
    for per_band, mean_band in (((None, None), (5, 21)), (None, None), ((3, 25), (None, None)),
                                ((3, None), (5, 21))):
        g = C._three_season_gate("X", "title", {2024: 5, 2025: 6, 2026: 7}, per_band, mean_band, "target")
        assert g.verdict == C.NOT_MEASURED
        assert "targets file has no" in g.detail


def test_a4_mean_is_in_5_21_but_each_season_must_be_in_3_25():
    """{4, 30, 10} has a mean of 14.7 in 5-21, but 30 is above the per-season band of 3-25."""
    obs = observed()
    obs["trades"]["by_season"] = {2024: trade_entry(in_season=4), 2025: trade_entry(in_season=30),
                                  2026: trade_entry(in_season=10)}
    obs["trades"]["in_season"] = 14
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.FAIL and "2025 30" in g.detail


def test_a5_scores_the_three_pairs_on_the_mean_and_each_band():
    obs = observed()
    obs["movement_pairs"] = [movement_pair(2023, 2024, 720, 180),
                             movement_pair(2024, 2025, 720, 180),
                             movement_pair(2025, 2026, 720, 180)]
    g = _gate(C.compare_decisions(obs, targets()), "A5")
    assert g.verdict == C.PASS and "mean of 2023→2024" in g.observed
    obs["movement_pairs"][2] = movement_pair(2025, 2026, 720, 260)   # 36.1%, outside 17.9-26.5%
    g = _gate(C.compare_decisions(obs, targets()), "A5")
    assert g.verdict == C.FAIL


# ------------------------------------------------------------------ data floors (F3)

def test_a_season_with_no_games_is_not_measured():
    obs = observed()
    obs["coach_changes"]["by_season"] = {2024: cc_entry(completed_games=0),
                                        2025: cc_entry(completed_games=0),
                                        2026: cc_entry(completed_games=0)}
    obs["trades"]["by_season"] = {2024: trade_entry(completed_games=0),
                                  2025: trade_entry(completed_games=0),
                                  2026: trade_entry(completed_games=0)}
    obs["movement_pairs"] = []
    rep = C.compare_decisions(obs, targets())
    for code in ("A3.between_seasons", "A4.in_season", "A5"):
        assert _gate(rep, code).verdict == C.NOT_MEASURED, code
    assert _gate(rep, "A3.midseason").verdict == C.NOT_MEASURED      # gate, but no simulated season to measure
    assert rep.overall == C.INCOMPLETE


def test_a_hiring_cycle_that_did_not_run_is_not_measured():
    obs = observed()
    for entry in obs["coach_changes"]["by_season"].values():
        entry["hot_seat_rows"] = 0
    g = _gate(C.compare_decisions(obs, targets()), "A3.between_seasons")
    assert g.verdict == C.NOT_MEASURED and "hiring cycle" in g.detail


def test_midseason_is_a_gate_on_the_three_season_mean_only():
    """JR, 2026-12-11 (relayed by orchestrator-19 M-4456): more turnover is fine, so the gate scores the
    3-season mean inside 0-3 and a single hot season never fails while the mean holds."""
    g = _gate(C.compare_decisions(observed(), targets()), "A3.midseason")
    assert g.verdict == C.PASS and "0–3" in g.target and "no per-season fail" in g.target
    obs = observed()
    cc = obs["coach_changes"]["by_season"]
    cc[2024], cc[2025], cc[2026] = cc_entry(midseason=1), cc_entry(midseason=5), cc_entry(midseason=0)
    g = _gate(C.compare_decisions(obs, targets()), "A3.midseason")
    assert g.verdict == C.PASS                                 # mean 2.0 inside 0-3, 5 never fails on its own
    assert "2024 1, 2025 5, 2026 0" in g.observed and "mean of" in g.observed
    cc[2024] = cc_entry(midseason=4)
    cc[2025] = cc_entry(midseason=4)
    cc[2026] = cc_entry(midseason=4)
    g = _gate(C.compare_decisions(obs, targets()), "A3.midseason")
    assert g.verdict == C.FAIL                                 # mean 4.0 outside 0-3
    obs["coach_changes"]["by_season"] = {2025: cc_entry(midseason=1), 2026: cc_entry(midseason=1)}
    g = _gate(C.compare_decisions(obs, targets()), "A3.midseason")
    assert g.verdict == C.INCOMPLETE and "2 of 3 seasons" in g.detail


def test_a5_needs_a_minimum_cohort():
    rows = [(p, s, 1 if p != 1 else 2, 9) for p in (1, 2, 3, 4) for s in (2025, 2026)]
    tiny = C.movement_counts(rows)
    assert tiny["eligible"] == 4
    obs = observed(movement_pairs=[tiny])
    g = _gate(C.compare_decisions(obs, targets()), "A5")
    assert g.verdict == C.NOT_MEASURED and "below 300" in g.detail


def test_a5_does_not_claim_the_moved_ledger():
    """F6: the code reads player_seasons team ids, not player_season_transitions MOVED."""
    g = _gate(C.compare_decisions(observed(movement_pairs=[]), targets()), "A5")
    assert "MOVED" not in g.detail and "player_seasons" in g.detail


def test_offseason_is_a_gate_on_the_mean_and_the_real_minimum():
    """JR, 2026-12-11 (relayed by orchestrator-19 M-4455): PASS = the 3-season mean inside the real observed
    range 45-84 AND every season at or above the real observed minimum 45; the mean carries the upper bound,
    so one season above 84 does not fail an in-range mean."""
    g = _gate(C.compare_decisions(observed(), targets()), "A4.offseason")
    assert g.verdict == C.PASS and "mean 45–84" in g.target and "reference" not in g.title
    obs = observed()
    tr = obs["trades"]["by_season"]
    tr[2024], tr[2025], tr[2026] = (trade_entry(offseason=50), trade_entry(offseason=60),
                                    trade_entry(offseason=70))
    g = _gate(C.compare_decisions(obs, targets()), "A4.offseason")
    assert g.verdict == C.PASS and "mean of 2024 50" in g.observed
    tr[2026] = trade_entry(offseason=90)          # above the real high, mean 66.7 still inside 45-84
    assert _gate(C.compare_decisions(obs, targets()), "A4.offseason").verdict == C.PASS
    tr[2024] = trade_entry(offseason=40)          # below the real minimum: fails even with a fine mean
    g = _gate(C.compare_decisions(obs, targets()), "A4.offseason")
    assert g.verdict == C.FAIL and "2024 40" in g.detail
    obs["trades"]["by_season"] = {2025: trade_entry(offseason=70), 2026: trade_entry(offseason=70)}
    g = _gate(C.compare_decisions(obs, targets()), "A4.offseason")
    assert g.verdict == C.INCOMPLETE and "2 of 3 seasons" in g.detail


def test_a_window_with_no_scorable_offseason_names_the_seasons_and_their_stage():
    """M-4464 F2: when no window season completes the five stages, the NOT MEASURED detail keeps the seasons
    and how far each engine got, as A4.in_season does — not just the generic reason."""
    obs = observed()
    for s in (2024, 2025, 2026):
        obs["trades"]["by_season"][s] = trade_entry(offseason=2, offseason_stage=3,
                                                    offseason_stage_flags=[1, 2, 3])
    g = _gate(C.compare_decisions(obs, targets()), "A4.offseason")
    assert g.verdict == C.NOT_MEASURED
    assert "no window season had all five offseason stages run" in g.detail
    for s in (2024, 2025, 2026):
        assert f"{s} (the offseason engine stopped at stage 3 of 5)" in g.detail


def test_an_offseason_engine_that_stopped_early_is_named_not_scored_low():
    """M-4455 completeness: a season whose five-stage offseason engine left no receipt is left out of the gate
    and named, because a quiet offseason and an engine that never ran look the same in the trade count."""
    obs = observed()
    obs["trades"]["by_season"][2026] = trade_entry(offseason=2, offseason_stage=3,
                                                   offseason_stage_flags=[1, 2, 3])
    g = _gate(C.compare_decisions(obs, targets()), "A4.offseason")
    assert g.verdict == C.INCOMPLETE
    assert "2026 (the offseason engine stopped at stage 3 of 5)" in g.detail
    entry = obs["trades"]["by_season"][2026]
    entry.pop("offseason_stage")
    entry.pop("offseason_stage_flags")
    g = _gate(C.compare_decisions(obs, targets()), "A4.offseason")
    assert "no offseason stage evidence" in g.detail
    assert C.offseason_shortfall({"offseason_stage": 5}) is None
    assert C.offseason_shortfall({"offseason_stage_flags": [1, 2, 3, 4, 5]}) is None
    assert "stage 4 of 5" in C.offseason_shortfall({"offseason_stage": 4, "offseason_stage_flags": []})


def test_median_tolerance_is_wider_for_qb_k_p():
    cl = {g: {"n": 20, "median": 5.0} for g in GROUPS}
    cl["QB"] = {"n": 20, "median": 6.4}        # 1.4 out: inside 1.5 for QB
    cl["RB"] = {"n": 20, "median": 6.4}        # 1.4 out: outside 1.0 for RB
    rep = C.compare_decisions(observed(career_length={"drafted": cl, "all_players": {}, "careers": 3}),
                              targets())
    assert _gate(rep, "A1.QB").verdict == C.PASS
    assert _gate(rep, "A1.RB").verdict == C.FAIL


def test_draft_monotonic_gate():
    dbr = {str(r): {"n": 30, "games_median": 50, "share_started_2plus": v}
           for r, v in zip(range(1, 8), (0.85, 0.65, 0.48, 0.34, 0.31, 0.15, 0.11))}
    rep = C.compare_decisions(observed(draft_by_round=dbr), targets())
    assert _gate(rep, "A6.monotonic").verdict == C.PASS
    dbr["7"] = {"n": 30, "games_median": 50, "share_started_2plus": 0.9}
    rep = C.compare_decisions(observed(draft_by_round=dbr), targets())
    assert _gate(rep, "A6.monotonic").verdict == C.FAIL


def test_rookie_shares_and_median():
    # Targets are PFR snap-count games appeared in (M-5064): median 13, 8+ 69.1%, 12+ 54.4%.
    obs = observed(rookie_usage={"n": 200, "median_games": 15.5, "share_8plus": 0.58,
                                 "share_12plus": 0.53})
    rep = C.compare_decisions(obs, targets())
    assert _gate(rep, "A7.median_games").verdict == C.FAIL      # 2.5 out > 2
    assert _gate(rep, "A7.share_8plus").verdict == C.FAIL        # 11.1 points out > 10
    assert _gate(rep, "A7.share_12plus").verdict == C.PASS
    # The corrected Mu pooled reading (13 / 60.8% / 52.1%) now sits inside the band.
    obs = observed(rookie_usage={"n": 390, "median_games": 13.0, "share_8plus": 0.608,
                                 "share_12plus": 0.521})
    rep = C.compare_decisions(obs, targets())
    assert _gate(rep, "A7.median_games").verdict == C.PASS
    assert _gate(rep, "A7.share_8plus").verdict == C.PASS
    assert _gate(rep, "A7.share_12plus").verdict == C.PASS


def test_report_is_json_serializable_and_prints_reasons():
    rep = C.compare_decisions(observed(career_length={"drafted": {}, "all_players": {}, "careers": 0}),
                              targets())
    json.dumps(rep.as_dict())
    text = C.format_report(rep)
    assert "Verdict: INCOMPLETE" in text
    assert "A3.between_seasons" in text and "✓ PASS" in text
    assert "Not measured, and why" in text
    assert "Not yet computable" in text and "GM changes per season" in text
    assert "P3-06a" not in text.split("## Not yet computable")[1]      # the inflow is measured now
    assert "Player inflow (P3-06a, report only)" in text
    assert "Reported, not gated" in text


# ------------------------------------------------------------------ extract over a fake database

TABLES = {"draft_prospects", "player_season_transitions", "draft_picks",
          "coach_hot_seat", "staff_moves", "contract_offers", "relationship_roster_observations",
          "fantasy_projections", "gm_offseason_state"}
GAMES = {2023: 285, 2024: 285, 2025: 285, 2026: 285, 2027: 40}
WEEKS = {2023: 18, 2024: 18, 2025: 18, 2026: 18, 2027: 0}
LAST_WEEK = {s: 23 for s in GAMES}
HOT_SEAT = {2023: 32, 2024: 32, 2025: 32, 2026: 32, 2027: 0}
HC_HIRES = {2023: 5, 2024: 5, 2025: 4, 2026: 5, 2027: 0}
# five changes after 2026, four after 2025, five after 2024; every other team keeps one coach
TENURE_ENDS = {**{t: 2026 for t in range(5)}, **{t: 2025 for t in range(5, 9)},
               **{t: 2024 for t in range(9, 14)}}
TENURES = [(t, 1000 + t, 2019, TENURE_ENDS.get(t)) for t in range(32)]
TENURES += [(t, 2000 + t, 2027, None) for t in range(5)]
TENURES += [(t, 2100 + t, 2026, None) for t in range(5, 9)]
TENURES += [(t, 2200 + t, 2025, None) for t in range(9, 14)]
PROPOSALS = []
for _season in (2024, 2025, 2026):
    PROPOSALS += [(_season, week, "APPROVED", "IN_SEASON") for week in range(1, 14)]
    PROPOSALS += [(_season, 9, "APPROVED", "OFFSEASON") for _ in range(70)]
PROPOSALS += [(2026, 9, "EXPIRED", "IN_SEASON")]
OFFSEASON_STAGE = {2023: 5, 2024: 5, 2025: 5, 2026: 5, 2027: 0}   # the five-stage GM offseason engine


def _movement_rows():
    """400 players in four seasons; exactly 100 change team on each consecutive pair (a 25% rate).

    Each row also carries the OVR, role and Madden draft round the A5 tiers rank on (M-3319); players above
    320 have no draft round, so the unrated class is exercised too.
    """
    team = {pid: {s: 1 for s in (2023, 2024, 2025, 2026)} for pid in range(1, 401)}
    for pid in range(1, 101):
        team[pid][2024] = team[pid][2025] = team[pid][2026] = 2
    for pid in range(101, 201):
        team[pid][2025] = team[pid][2026] = 3
    for pid in range(201, 301):
        team[pid][2026] = 4
    return [(pid, s, team[pid][s], 17, 60 + (pid % 41),
             "starter" if pid % 3 == 0 else ("rotation" if pid % 3 == 1 else "reserve"),
             1 + (pid % 7) if pid <= 320 else None)
            for pid in team for s in (2023, 2024, 2025, 2026)]


MOVEMENT_ROWS = _movement_rows()
DRAFT_ROWS = [(10, 2025, "1", "WR", 15), (11, 2026, "1", "QB", 17), (12, 2027, "2", "HB", 11)]
# P3-06a inflow rows: (player_id, first signed-or-played season, years_of_experience, draft_round)
INFLOW_ROWS = [(31, 2026, 0, 1), (32, 2026, 0, 3), (33, 2026, 0, None), (34, 2026, 4, 2)]
INFLOW_SLOTS = {2026: 1869}
INFLOW_CLASSES = {2026: 389}
INFLOW_PICKS = {2026: 224}
# (player_id, season, position, age, years_of_experience): the roster rows the ended-career readers see
PLAYER_SEASONS = [(21, 2025, "QB", 31, 8), (21, 2026, "QB", 32, 9),
                  (22, 2025, "QB", 29, 4), (22, 2026, "QB", 30, 5),
                  (23, 2027, "QB", 27, 3)]        # a 2027 retirement must not leak into a 2026 report
RETIREMENTS = [(21, 2026), (22, 2026), (23, 2027)]
DEPTH_ROWS = [(11, 2025, week, "WR", "WR", "MU_COACH") for week in range(1, 9)]
DEPTH_ROWS += [(11, 2026, week, "WR", "WR", "MU_COACH") for week in range(1, 9)]
DEPTH_ROWS += [(12, 2026, week, "WR", "WR", "MU_COACH") for week in range(1, 8)]    # 7 weeks: not a start
DEPTH_ROWS += [(13, 2026, week, "KR", "WR", "MU_COACH") for week in range(1, 19)]   # returner only
DEPTH_ROWS += [(14, 2026, week, "QB", "QB", "MU_COACH") for week in range(1, 10)]   # 9 weeks, one a bye
DEPTH_ROWS += [(15, 2026, week, "QB", "QB", "MU_COACH") for week in range(1, 9)]    # 8 weeks, one a bye
DEPTH_TEAMS = {11: 1, 12: 1, 13: 1, 14: 2, 15: 3}                                   # each player's team
DEPTH_GAMES = {(2025, week, team) for week in range(1, 19) for team in (1, 2, 3)}
DEPTH_GAMES |= {(2026, week, team) for week in range(1, 19) for team in (1, 2, 3)}
DEPTH_GAMES -= {(2026, 5, 2), (2026, 3, 3)}        # team 2's and team 3's bye weeks in 2026


FA_OFFERS = [
    (1, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 1, 2, "ACCEPTED", False),   # cross-team (prior 1 -> 2)
    (2, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 2, 1, "ACCEPTED", False),   # same-team (prior 1 -> 1)
    (3, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 3, 2, "ACCEPTED", False),   # had_no_team (prior None -> 2)
    (4, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 4, 2, "OPEN", False),       # OPEN backlog excluded
    (5, 2026, "REGULAR_WEEK", None, "FREE_AGENT", 5, 3, "ACCEPTED", False),  # in-season signing
]
FA_PRIORS = {1: 1, 2: 1, 3: None, 4: 1, 5: 1}
FA_COHORT = [(pid, 2026, 85 - pid, None, 1 if pid <= 4 else None) for pid in range(1, 10)]
FA_IN_SEASON_OBS = (
    [(2026, t, 5, None if t < 5 else 3) for t in range(1, 19)]
    + [(2026, t, 1, 1) for t in range(1, 19)]
)


class FakeCursor:
    """Answers the queries extract() makes, from the constants above, and honours the season params.

    The query params are applied the way Postgres would apply them (a season filter on `= ANY(%s)` or
    `<= %s`), so a fixture row outside the requested season is not silently counted (audit F7).
    """

    def __init__(self):
        self._rows = []

    @staticmethod
    def _seasons(params):
        return params[0] if params and isinstance(params[0], (list, tuple, set)) else ()

    @staticmethod
    def _ended_career_rows(params, career):
        """The _ENDED_CAREERS CTE over PLAYER_SEASONS / RETIREMENTS: a retirement up to params[0] counts while
        no roster row follows it, and a last roster row at or before params[1] is two unsigned seasons."""
        season, unsigned_cutoff = params
        last_active = {}
        for pid, s, *_ in PLAYER_SEASONS:
            last_active[pid] = max(last_active.get(pid, s), s)
        retired = {}
        for pid, s in RETIREMENTS:
            if s <= season:
                retired[pid] = max(retired.get(pid, s), s)
        ended = {pid: end for pid, end in retired.items() if last_active.get(pid, 0) <= end}
        for pid, last in last_active.items():
            if last <= unsigned_cutoff:
                ended.setdefault(pid, last)
        if career:
            rows = [(pid, end, r[1], r[2], r[4]) for pid, end in ended.items()
                    for r in PLAYER_SEASONS if r[0] == pid and r[1] <= end]
            return sorted(rows, key=lambda r: (r[0], r[2]))
        rows = []
        for pid, end in ended.items():
            row = next((r for r in PLAYER_SEASONS if r[0] == pid and r[1] == end), None)
            rows.append((pid, end, row[2] if row else None, row[3] if row else None))
        return rows

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        p = params or ()
        self._rows = []
        if "to_regclass" in s:
            self._rows = [(p[0] in TABLES,)]
        elif "FROM coach_tenures" in s:
            self._rows = TENURES
        elif "FROM coach_hot_seat" in s:
            self._rows = [(season, HOT_SEAT[season]) for season in self._seasons(p) if HOT_SEAT.get(season)]
        elif "FROM staff_moves" in s:
            self._rows = [(season, HC_HIRES[season]) for season in self._seasons(p) if HC_HIRES.get(season)]
        elif "count(*) FROM gm_trade_proposals" in s:
            self._rows = [(sum(1 for r in PROPOSALS if r[0] == p[0]),)]
        elif "unnest(flags)" in s:
            self._rows = [(season, f"stage:{n}") for season in self._seasons(p) if OFFSEASON_STAGE.get(season)
                          for n in range(1, OFFSEASON_STAGE[season] + 1)]
        elif "FROM gm_offseason_state" in s:
            self._rows = [(season, OFFSEASON_STAGE[season]) for season in self._seasons(p)
                          if OFFSEASON_STAGE.get(season)]
        elif "SELECT DISTINCT season, week FROM gm_trade_proposals" in s:
            lo, hi = p[1], p[2]
            self._rows = sorted({(r[0], r[1]) for r in PROPOSALS
                                 if r[0] in self._seasons(p) and lo <= r[1] <= hi})
        elif "SELECT DISTINCT season, week FROM fantasy_projections" in s:
            lo, hi = p[1], p[2]
            self._rows = [(season, week) for season in self._seasons(p) if WEEKS.get(season)
                          for week in range(1, int(WEEKS[season]) + 1) if lo <= week <= hi]
        elif "FROM gm_trade_proposals" in s:
            self._rows = [r for r in PROPOSALS if r[0] in self._seasons(p)]
        elif "count(DISTINCT week) FROM league_office_runs" in s:
            if "ANY" in s:
                self._rows = [(season, WEEKS[season]) for season in self._seasons(p) if WEEKS.get(season)]
            else:
                self._rows = [(WEEKS.get(p[0], 0),)]
        elif "SELECT DISTINCT season, week FROM league_office_runs" in s:
            # A4's seed-week rule reads which weeks ran; the fake's WEEKS is a count, so it ran weeks 1..n
            self._rows = [(season, w) for season in self._seasons(p)
                          for w in range(1, int(WEEKS.get(season) or 0) + 1)]
        elif "WITH signed_seasons AS" in s:
            self._rows = self._ended_career_rows(p, career="ps.years_of_experience" in s)
        elif "FROM information_schema.columns" in s:
            self._rows = [(1,)]                              # players.draft_round exists in the fake
        elif "SELECT min(season) FROM player_seasons" in s:
            self._rows = [(min(INFLOW_SLOTS),)]
        elif "SELECT season, count(*) FROM inflow_signed" in s:
            self._rows = [(season, INFLOW_SLOTS[season]) for season in self._seasons(p)
                          if season in INFLOW_SLOTS]
        elif "WITH inflow_signed AS" in s:
            self._rows = [r for r in INFLOW_ROWS if r[1] in self._seasons(p)]
        elif "SELECT player_id, draft_season FROM draft_prospects" in s:
            self._rows = []                                  # no linked actual picks in the fake
        elif "SELECT draft_season, count(*) FROM draft_prospects" in s:
            self._rows = [(season, INFLOW_CLASSES[season]) for season in self._seasons(p)
                          if season in INFLOW_CLASSES]
        elif "SELECT draft_season, count(*) FROM draft_picks" in s:
            self._rows = [(season, INFLOW_PICKS[season]) for season in self._seasons(p)
                          if season in INFLOW_PICKS]
        elif "FROM games WHERE status = 'COMPLETED' AND season = ANY" in s:
            self._rows = [(season, GAMES[season]) for season in self._seasons(p) if season in GAMES]
        elif "max(week) FROM games" in s:
            self._rows = [(season, LAST_WEEK[season]) for season in self._seasons(p) if season in LAST_WEEK]
        elif "count(*) FROM games WHERE season" in s:
            self._rows = [(GAMES.get(p[0], 0),)]
        elif "WITH obs_players AS" in s:
            self._rows = [r for r in FA_COHORT if r[1] in self._seasons(p)]
        elif "FROM contract_offers" in s:
            self._rows = [r for r in FA_OFFERS if r[1] in self._seasons(p)]
        elif "FROM relationship_roster_observations" in s:
            if "tick BETWEEN" in s:
                self._rows = [r for r in FA_IN_SEASON_OBS if r[0] in self._seasons(p)]
            else:
                self._rows = [(2026, pid, tid) for pid, tid in FA_PRIORS.items()] if 2026 in self._seasons(p) else []
        elif "ps.overall_rating" in s:
            self._rows = [r for r in MOVEMENT_ROWS if r[1] in self._seasons(p)]
        elif "FROM draft_prospects dp" in s:
            self._rows = [r for r in DRAFT_ROWS if r[1] <= p[0]]
        elif "FROM depth_charts" in s:
            self._rows = [r for r in DEPTH_ROWS
                          if r[1] <= p[0] and (r[1], r[2], DEPTH_TEAMS.get(r[0])) in DEPTH_GAMES]
        elif "count(*) FROM player_seasons WHERE season" in s:
            self._rows = [(3236,)]
        elif "count(*) FROM player_retirements WHERE season <=" in s:
            self._rows = [(44,)]
        elif "count(*) FROM player_season_transitions WHERE to_season" in s:
            self._rows = [(4,)]
        elif "count(*) FROM draft_picks" in s:
            self._rows = [(10,)]
        elif "SELECT id FROM players WHERE draft_round BETWEEN 1 AND 7" in s:
            self._rows = [(21,), (22,)]
        elif "SELECT DISTINCT player_id FROM draft_prospects" in s:
            self._rows = [(21,), (22,), (23,)]
        elif "FROM draft_prospects WHERE player_id IS NOT NULL" in s:
            self._rows = [(1,)]
        elif "SELECT DISTINCT player_id FROM player_season_transitions" in s:
            self._rows = []
        else:                                  # pragma: no cover - a new query needs a branch here
            raise AssertionError(f"unexpected query: {s}")

    def fetchall(self):
        return self._rows


def test_extract_reads_every_gate():
    obs = C.extract(FakeCursor(), 2026, league_current_season=2027)
    assert obs["coach_changes"]["between_seasons"] == 5
    assert obs["coach_changes"]["midseason"] == 0 and obs["coach_changes"]["teams"] == 32
    assert {s: e["between_seasons"] for s, e in obs["coach_changes"]["by_season"].items()} == \
        {2024: 5, 2025: 4, 2026: 5}
    assert obs["coach_changes"]["by_season"][2026]["hot_seat_rows"] == 32
    assert obs["trades"]["in_season"] == 13 and obs["trades"]["offseason"] == 70
    assert obs["meta"]["drafted_cohort"] == 2        # players.draft_round 1-7: the fake answers 21 and 22
    assert obs["career_length"]["drafted"]["QB"]["n"] == 2             # the 2027 retirement is filtered out
    assert obs["retirement_age"]["drafted"]["QB"]["n"] == 2
    assert obs["team_movement"]["from_season"] == 2025
    assert [p["rate"] for p in obs["movement_pairs"]] == [0.25, 0.25, 0.25]
    assert obs["team_movement_tiers"]["pair"] == "2025-2026"
    assert [t["eligible"] for t in obs["movement_tiers"]] == [400, 400, 400]     # the same cohort as A5
    assert [t["moved"] for t in obs["movement_tiers"]] == [100, 100, 100]
    assert obs["movement_tiers"][0]["ranked"]["eligible"] == 320    # 80 of the 400 have no draft round
    assert obs["movement_tiers"][0]["unrated"]["eligible"] == 80
    assert obs["draft_by_round"]["1"]["n"] == 1                       # the 2026 and 2027 classes are too recent
    assert obs["rookie_usage"]["n"] == 2                              # the 2025 WR and the 2026 QB
    assert obs["player_inflow"]["seasons"][2026]["newcomers"] == 4    # P3-06a: 3 rookies + 1 veteran
    assert obs["player_inflow"]["seasons"][2026]["drafted"] == 2
    assert obs["player_inflow"]["seasons"][2026]["undrafted"] == 1
    assert obs["player_inflow"]["seasons"][2026]["split_source"] == "exact"
    assert obs["player_inflow"]["seasons"][2026]["seed"] is True       # 2026 is this fake league's first season
    assert obs["fa_resolution"]["acceptance"][2026]["decided"] == 3
    assert obs["fa_resolution"]["acceptance"][2026]["open_backlog"] == 1
    assert obs["fa_resolution"]["acceptance"][2026]["cross_team"] == 1
    assert obs["fa_resolution"]["in_season"][2026]["signings"] == 1
    assert obs["data"]["regular_weeks_run"] == 18
    assert obs["trades"]["by_season"][2026]["proposal_weeks"] == list(range(1, 9))
    assert obs["trades"]["by_season"][2026]["receipt_weeks"] == list(range(1, 9))


def test_extract_flags_a_trade_window_week_whose_engine_pass_never_finished():
    """M-4451: the per-week evidence comes from the database, so a week with no proposal and no weekly-engine
    receipt is named by A4 even though the league office's REGULAR_WEEK row says WRITTEN."""
    class KilledWeek6(FakeCursor):
        def execute(self, sql, params=None):
            s = " ".join(sql.split())
            super().execute(sql, params)
            if ("SELECT DISTINCT season, week FROM gm_trade_proposals" in s
                    or "SELECT DISTINCT season, week FROM fantasy_projections" in s):
                self._rows = [r for r in self._rows if not (r[0] == 2026 and r[1] == 6)]

    obs = C.extract(KilledWeek6(), 2026, league_current_season=2027)
    g = _gate(C.compare_decisions(obs, targets()), "A4.in_season")
    assert g.verdict == C.INCOMPLETE
    assert "2026 (no proposals or weekly-engine receipt for week 6)" in g.detail


def test_extract_runs_the_three_season_gate_from_the_real_readers():
    obs = C.extract(FakeCursor(), 2026, league_current_season=2027)
    rep = C.compare_decisions(obs, targets())
    assert _gate(rep, "A3.between_seasons").verdict == C.PASS       # 5, 4, 5 -> mean 4.7, each in 4-10
    assert _gate(rep, "A4.in_season").verdict == C.PASS             # 13 each, mean 13
    assert _gate(rep, "A5").verdict == C.PASS                       # 25.0% each


def test_extract_counts_a_started_season_only_at_his_own_position():
    """F4: player 11 has 8 own-slot weeks in 2025 and 2026; 12 has 7 weeks and 13 is a returner only.

    Player 14 has 9 own-slot weeks with one bye (8 games) and counts; 15 has 8 with one bye (7 games) and
    does not — a start is a game (THRESHOLDS §7 decision 12), so a bye week's chart is not one.
    """
    assert C.read_started_seasons(FakeCursor(), 2026) == {11: {2025, 2026}, 14: {2026}}

class CohortCursor:
    """Answers the three cohort queries with different answers, so a test can tell which one the code used:
    Madden's own draft round (players 21, 23), linked Mu picks (21, 99) and ledger DRAFTED (98)."""

    def __init__(self):
        self._rows = []

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        if "SELECT id FROM players WHERE draft_round BETWEEN 1 AND 7" in s:
            self._rows = [(21,), (23,)]
        elif "SELECT DISTINCT player_id FROM draft_prospects" in s:
            self._rows = [(21,), (99,)]
        elif "SELECT DISTINCT player_id FROM player_season_transitions" in s:
            self._rows = [(98,)]
        else:                                  # pragma: no cover - a new query needs a branch here
            raise AssertionError(f"unexpected query: {s}")

    def fetchall(self):
        return self._rows


def test_drafted_cohort_is_maddens_draft_rounds_not_mu_picks():
    # §7 decision 10: PLYR_DRAFTROUND on every player is the cohort. The old route (draft_prospects actual picks /
    # player_season_transitions DRAFTED) would return {21, 99, 98} here.
    assert C.read_drafted_ids(CohortCursor()) == {21, 23}


@pytest.mark.integration
def test_drafted_cohort_is_players_draft_round_in_postgres():
    """Real Postgres: the cohort is players.draft_round 1-7, and an undrafted player stays out."""
    import os

    import psycopg

    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        cur = conn.cursor()
        try:
            cur.execute("INSERT INTO players (player_name, draft_round, draft_pick) "
                        "VALUES ('Cohort Drafted', 4, 100) RETURNING id")
            drafted = cur.fetchone()[0]
            cur.execute("INSERT INTO players (player_name) VALUES ('Cohort Undrafted') RETURNING id")
            undrafted = cur.fetchone()[0]
            ids = C.read_drafted_ids(cur)
            assert drafted in ids
            assert undrafted not in ids
        finally:
            conn.rollback()


def test_extract_marks_a_season_without_weekly_runs():
    class NoWeekly(FakeCursor):
        def execute(self, sql, params=None):
            super().execute(sql, params)
            if "count(DISTINCT week) FROM league_office_runs" in " ".join(sql.split()):
                if "ANY" in " ".join(sql.split()):
                    self._rows = [(season, 0) for season in self._seasons(params or ())]
                else:
                    self._rows = [(0,)]

    obs = C.extract(NoWeekly(), 2026, league_current_season=2027)
    rep = C.compare_decisions(obs, targets())
    assert _gate(rep, "A4.in_season").verdict == C.NOT_MEASURED


class FakeConn:
    def __init__(self, cur):
        self._cur = cur

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self._cur


def _league_cursor(cur):
    class WithLeague:
        def __init__(self):
            self.inner = cur
            self._rows = []

        def execute(self, sql, params=None):
            if "SELECT current_season FROM league_state" in " ".join(sql.split()):
                self._rows = [(2027,)]
            else:
                self.inner.execute(sql, params)
                self._rows = self.inner.fetchall()

        def fetchall(self):
            return self._rows

    return WithLeague()


def test_run_writes_both_reports(tmp_path):
    from pathlib import Path
    targets_path = Path(tmp_path) / "targets.json"
    targets_path.write_text(json.dumps(targets()))
    cur = _league_cursor(FakeCursor())
    out = C.run("host=localhost dbname=madden_tune_x user=postgres password=postgres", 2026,
                targets_path=str(targets_path), out_dir=str(tmp_path),
                connect=lambda dsn: FakeConn(cur))
    assert out["paths"]["md"].endswith("decisions_2026.md")
    assert out["paths"]["json"].endswith("decisions_2026.json")
    assert "Decision comparison: season 2026" in open(out["paths"]["md"]).read()
    doc = json.load(open(out["paths"]["json"]))
    assert doc["report"]["season"] == 2026 and "gates" in doc["report"]


def test_run_refuses_without_targets(tmp_path):
    with pytest.raises(FileNotFoundError):
        C.run("host=localhost dbname=x user=postgres password=postgres", 2026,
              targets_path=str(tmp_path / "missing.json"), out_dir=str(tmp_path),
              connect=lambda dsn: FakeConn(FakeCursor()))


# ------------------------------------------------------------------ real Postgres (F7)

@pytest.mark.integration
def test_extract_on_real_postgres_reads_the_p2g_season():
    """Every reader runs on real Postgres, not a fake. The scratch database is a copy of `madden_tune_p2g`,
    where 2026 has 285 completed games, five head-coach changes between seasons and no mid-season change.

    The fake cursor cannot catch a typo'd column or a renamed status; this test does. It skips on any database
    that is not the p2g 2026 shape, so it never asserts another database's numbers.
    """
    import os
    import psycopg
    dsn = os.environ.get("MU_PROGRESSION_STATE_TEST_DSN")
    if not dsn:
        pytest.skip("explicit scratch DSN not supplied")
    database = psycopg.conninfo.conninfo_to_dict(dsn).get("dbname", "")
    if "test" not in database or database == "madden_2036":
        pytest.fail("decision_compare integration tests require an explicitly named test database")
    if not os.path.exists(C.TARGETS_DEFAULT):
        pytest.skip("the decision targets file is not present")
    with C.connect_read_only(dsn) as conn:
        cur = conn.cursor()
        if not cur.execute("SELECT to_regclass('public.coach_tenures') IS NOT NULL "
                           "AND to_regclass('public.games') IS NOT NULL").fetchone()[0]:
            pytest.skip("the scratch database does not have the tuning schema")
        cur.execute("SHOW default_transaction_read_only")
        assert cur.fetchone()[0] == "on"
        obs = C.extract(cur, 2026, league_current_season=2027)
    if obs["data"]["completed_games"] != 285:
        pytest.skip("this test asserts the madden_tune_p2g 2026 shape (285 completed games)")
    assert obs["coach_changes"]["between_seasons"] == 5
    assert obs["coach_changes"]["midseason"] == 0
    assert obs["coach_changes"]["by_season"][2026]["hot_seat_rows"] > 0
    with open(C.TARGETS_DEFAULT, encoding="utf-8") as fh:
        rep = C.compare_decisions(obs, json.load(fh))
    gate = _gate(rep, "A3.between_seasons")
    assert gate.observed == "5 (1 of 3 seasons)"
    assert gate.verdict == C.INCOMPLETE          # one simulated season is not a 3-season mean


def _scratch_dsn():
    """The explicitly named scratch test database, or a skip; a real database is refused."""
    import os

    import psycopg
    dsn = os.environ.get("MU_PROGRESSION_STATE_TEST_DSN")
    if not dsn:
        pytest.skip("explicit scratch DSN not supplied")
    database = psycopg.conninfo.conninfo_to_dict(dsn).get("dbname", "")
    if "test" not in database or database == "madden_2036":
        pytest.fail("decision_compare integration tests require an explicitly named test database")
    return dsn


@pytest.mark.integration
def test_a_started_season_is_eight_weeks_at_his_own_position_in_postgres():
    """F4/§7 decision 12 on real Postgres, rolled back: a start is depth 1 in the player's own slot in 8+
    games of the chart in force. A returner, another position's slot and a bye week's chart never make a
    started season; MADDEN's read-back chart is the fallback and does (R2b)."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 8")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 8:
                pytest.skip("the scratch database has fewer than eight teams")
            # one team per player: depth_charts' key holds one player per team/week/source/slot/depth

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def roster(pid, position):
                cur.execute("INSERT INTO player_seasons (player_id, season, position) VALUES (%s, 2030, %s)",
                            (pid, position))

            def chart(team_id, pid, week, slot, source):
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, 2030, %s, %s, 1, %s, %s)",
                            (team_id, week, slot, pid, source))

            def game(home, away, week):
                cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                            "VALUES (2030, %s, %s, %s)", (week, home, away))

            for week in range(1, 19):                    # every team plays every week...
                game(teams[0], teams[1], week)
                game(teams[2], teams[3], week)
                game(teams[4], teams[5], week)
            for week in range(1, 9):                     # ...except teams 6 and 7's shared week-4 bye
                if week != 4:
                    game(teams[6], teams[7], week)

            started = player("Started Eight Weeks")
            short = player("Started Seven Weeks")
            bye = player("Eight Weeks One Bye")
            returner = player("Returner Only")
            read_back = player("Madden Chart")
            jr = player("JR Chart")
            for pid in (started, short, bye, returner, read_back, jr):
                roster(pid, "WR")
            for week in range(1, 9):
                chart(teams[0], started, week, "WR", "MU_COACH")
                chart(teams[4], jr, week, "WR", "JR")
            for week in range(1, 8):
                chart(teams[6], short, week, "WR", "MU_COACH")     # 7 games (teams 6/7: weeks 1-8, week 4 bye)
            for week in range(1, 9):
                chart(teams[7], bye, week, "WR", "MU_COACH")       # 8 charts, but week 4 is a bye: 7 games
            for week in range(1, 19):
                chart(teams[2], returner, week, "KR", "MU_COACH")   # his own position is WR, the slot is KR
                chart(teams[3], read_back, week, "WR", "MADDEN")    # the read-back fallback (R2b)
            got = C.read_started_seasons(cur, 2030)
            assert got.get(started) == {2030}
            assert got.get(jr) == {2030}
            assert short not in got
            assert bye not in got
            assert returner not in got
            assert got.get(read_back) == {2030}
        finally:
            conn.rollback()


@pytest.mark.integration
def test_an_unsigned_free_agent_ends_a_career_after_two_empty_seasons_in_postgres():
    """F5/§7 decision 11 on real Postgres, rolled back: a career ends at a retirement or after two
    consecutive seasons with no signed roster row; one empty season is not enough and a later signing
    reopens it. A1 length and A2 age both use this population."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 1")
            pair = cur.fetchone()
            if not pair:
                pytest.skip("the scratch database has no teams")
            team = pair[0]

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def season(pid, season, position, age, yoe):
                # a signed season: load_players writes a FreeAgent year with team_id NULL instead
                cur.execute("INSERT INTO player_seasons "
                            "(player_id, season, team_id, position, age, years_of_experience) "
                            "VALUES (%s, %s, %s, %s, %s, %s)",
                            (pid, season, team, position, age, yoe))

            unsigned = player("Unsigned Free Agent")
            season(unsigned, 2027, "WR", 24, 0)
            season(unsigned, 2028, "WR", 25, 1)              # then 2029 and 2030 empty -> ended at 2028
            one_empty = player("One Empty Season")
            season(one_empty, 2029, "QB", 30, 5)             # only 2030 is empty by the 2030 report
            comeback = player("Signed Again")
            season(comeback, 2027, "CB", 24, 0)
            season(comeback, 2028, "CB", 25, 1)
            season(comeback, 2031, "CB", 28, 4)              # the gap did not end the career
            retired = player("Announced Retirement")
            season(retired, 2028, "HB", 28, 6)
            cur.execute("INSERT INTO player_retirements (season, player_id, player_name, position) "
                        "VALUES (2028, %s, 'Announced Retirement', 'HB')", (retired,))

            careers = C.read_career_rows(cur, 2030)
            ages = C.read_retirement_rows(cur, 2030)
            by_pid = {}
            for pid, end_season, row_season, position, yoe in careers:
                by_pid.setdefault(pid, {"end": end_season, "rows": []})["rows"].append(
                    (row_season, position, yoe))
            assert by_pid[unsigned]["end"] == 2028
            assert [r[0] for r in by_pid[unsigned]["rows"]] == [2027, 2028]
            assert one_empty not in by_pid                          # one empty season is not two
            assert comeback not in by_pid                           # a later signing reopens the career
            assert by_pid[retired]["end"] == 2028
            assert [r[0] for r in by_pid[retired]["rows"]] == [2028]

            both = [r for r in careers if r[0] in (unsigned, retired)]
            lengths = C.career_lengths(both, {unsigned, retired})
            assert lengths["drafted"]["WR"]["n"] == 1        # the unsigned free agent is in the cohort
            assert lengths["drafted"]["RB"]["n"] == 1        # and so is the announced retirement
            assert max(r[4] for r in both if r[0] == unsigned) + 1 == 2   # 2027-2028, two seasons
            ages_by_pid = {r[0]: (r[1], r[2], r[3]) for r in ages}
            assert ages_by_pid[unsigned] == (2028, "WR", 25)
            assert ages_by_pid[retired] == (2028, "HB", 28)
            assert one_empty not in ages_by_pid and comeback not in ages_by_pid
        finally:
            conn.rollback()


# ------------------------------------------------------------------ P3-07 audit R1/R2/R3

@pytest.mark.integration
def test_free_agent_rows_do_not_keep_an_unsigned_career_alive_in_postgres():
    """R1: load_players writes a FreeAgent player_seasons row with NULL team_id every season, so a season
    with no team is not a signing. A signed 2037/2038 career with FreeAgent rows in 2039/2040 ends in 2038
    (A1 length 2, A2 age from the 2038 signed snapshot); one unsigned year is not yet ended; a later
    Signed or PracticeSquad row reopens it; a retirement followed only by FreeAgent rows stays ended; and
    NULL-team years of experience never lengthen a career. Every row rolled back."""
    import psycopg

    from pipeline import load_save

    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 1")
            pair = cur.fetchone()
            if not pair:
                pytest.skip("the scratch database has no teams")
            team = pair[0]

            def snapshot(pgid, first, last, status, age, yoe):
                return {"players": [{
                    "pgid": pgid, "status": status, "first_name": first, "last_name": last,
                    "team_index": 0 if status != "FreeAgent" else load_save.FREE_AGENT_TEAM_INDEX,
                    "position": "WR", "age": age, "overall": 70, "years_pro": yoe,
                    "height_in": 72, "weight_lbs": 205, "jersey": 11,
                    "dev_trait": "Normal", "archetype": "WR_DeepThreat"}]}

            def load(pgid, first, last, status, season, age, yoe):
                load_save.load_players(cur, snapshot(pgid, first, last, status, age, yoe), season,
                                       {0: team}, {})

            def pid_of(pgid):
                cur.execute("SELECT id FROM players WHERE madden_pgid = %s", (pgid,))
                return cur.fetchone()[0]

            # the ingestion shape: two Signed seasons, then two FreeAgent rows with no team
            load(9_700_001, "R1", "Gap", "Signed", 2037, 24, 0)
            load(9_700_001, "R1", "Gap", "Signed", 2038, 25, 1)
            load(9_700_001, "R1", "Gap", "FreeAgent", 2039, 26, 2)
            load(9_700_001, "R1", "Gap", "FreeAgent", 2040, 27, 3)
            gap = pid_of(9_700_001)

            # the same shape, then a later genuine roster row: Signed, and PracticeSquad
            for pgid, status, first in ((9_700_002, "Signed", "R1"), (9_700_003, "PracticeSquad", "R1")):
                load(pgid, first, " Comeback", "Signed", 2037, 24, 0)
                load(pgid, first, " Comeback", "Signed", 2038, 25, 1)
                load(pgid, first, " Comeback", "FreeAgent", 2039, 26, 2)
                load(pgid, first, " Comeback", "FreeAgent", 2040, 27, 3)
                load(pgid, first, " Comeback", status, 2041, 28, 4)
            signed_back = pid_of(9_700_002)
            practice_back = pid_of(9_700_003)

            # an announced retirement followed only by FreeAgent rows
            load(9_700_004, "R1", "Retired With FAs", "Signed", 2037, 24, 0)
            load(9_700_004, "R1", "Retired With FAs", "Signed", 2038, 25, 1)
            retired = pid_of(9_700_004)
            cur.execute("INSERT INTO player_retirements (season, player_id, player_name, position) "
                        "VALUES (2039, %s, 'R1 Retired With FAs', 'WR')", (retired,))
            load(9_700_004, "R1", "Retired With FAs", "FreeAgent", 2039, 26, 2)
            load(9_700_004, "R1", "Retired With FAs", "FreeAgent", 2040, 27, 3)

            assert gap not in {r[0] for r in C.read_career_rows(cur, 2039)}   # one unsigned year is not two

            careers = [r for r in C.read_career_rows(cur, 2041) if r[0] == gap]
            assert [(r[1], r[2], r[3], r[4]) for r in careers] == \
                [(2038, 2037, "WR", 0), (2038, 2038, "WR", 1)]
            ages = [r for r in C.read_retirement_rows(cur, 2041) if r[0] == gap]
            assert ages == [(gap, 2038, "WR", 25)]                            # the signed snapshot, not a FA year
            lengths = C.career_lengths(careers, {gap})
            assert lengths["drafted"]["WR"]["n"] == 1
            assert max(r[4] for r in careers) + 1 == 2                        # max signed YoE 1 + 1, never 3 + 1
            age_bands = C.retirement_ages(ages, {gap})
            assert age_bands["drafted"]["WR"]["n"] == 1

            # the later NULL-team rows did not reopen him (the endpoint above is still 2038), but a later
            # Signed or PracticeSquad row does reopen
            assert signed_back not in {r[0] for r in C.read_career_rows(cur, 2041)}
            assert practice_back not in {r[0] for r in C.read_career_rows(cur, 2041)}
            assert signed_back not in {r[0] for r in C.read_retirement_rows(cur, 2041)}
            assert practice_back not in {r[0] for r in C.read_retirement_rows(cur, 2041)}

            # a retirement is preferred over the unsigned inference and survives the FA rows after it
            retired_careers = [r for r in C.read_career_rows(cur, 2041) if r[0] == retired]
            assert [(r[1], r[2]) for r in retired_careers] == [(2039, 2037), (2039, 2038)]
            retired_ages = [r for r in C.read_retirement_rows(cur, 2041) if r[0] == retired]
            assert retired_ages == [(retired, 2039, "WR", 25)]
        finally:
            conn.rollback()


@pytest.mark.integration
def test_the_chart_in_force_decides_one_starter_per_slot_in_postgres():
    """R2/§7 decision 12 on real Postgres, rolled back: the chart in force is chosen first (JR's chart for a
    team/week beats MU_COACH's), then depth 1 in the player's own slot counts. A JR override of Mu's starter
    gives only the JR man the start; switching JR's starter away after seven weeks gives nobody an eighth; a
    mapped defensive slot behaves the same; and a slot JR leaves empty falls through to MU_COACH's man (R2b's
    per-slot precedence), so the slot still has a starter."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 4")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 4:
                pytest.skip("the scratch database has fewer than four teams")

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def roster(pid, team_id, position):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, 2033, %s, %s)", (pid, team_id, position))

            def chart(team_id, pid, week, slot, source):
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, 2033, %s, %s, 1, %s, %s)", (team_id, week, slot, pid, source))

            def game(home, away, week):
                cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                            "VALUES (2033, %s, %s, %s)", (week, home, away))

            for week in range(1, 9):
                game(teams[0], teams[1], week)
                game(teams[2], teams[3], week)

            # team 0, WR: JR overrides Mu's starter for all eight weeks
            mu_override = player("R2 MU WR Starter")
            jr_override = player("R2 JR WR Starter")
            for pid in (mu_override, jr_override):
                roster(pid, teams[0], "WR")
            for week in range(1, 9):
                chart(teams[0], mu_override, week, "WR", "MU_COACH")
                chart(teams[0], jr_override, week, "WR", "JR")

            # team 1, WR: JR starts his man for seven weeks, then switches away in week 8
            mu_switch = player("R2 MU WR Still There")
            jr_seven = player("R2 JR WR Seven Weeks")
            jr_switch = player("R2 JR WR Week Eight")
            for pid in (mu_switch, jr_seven, jr_switch):
                roster(pid, teams[1], "WR")
            for week in range(1, 8):
                chart(teams[1], mu_switch, week, "WR", "MU_COACH")
                chart(teams[1], jr_seven, week, "WR", "JR")
            chart(teams[1], mu_switch, 8, "WR", "MU_COACH")
            chart(teams[1], jr_switch, 8, "WR", "JR")

            # team 0, a mapped defensive slot: roster LEDG -> depth-chart slot LE
            mu_edge = player("R2 MU Edge Starter")
            jr_edge = player("R2 JR Edge Starter")
            for pid in (mu_edge, jr_edge):
                roster(pid, teams[0], "LEDG")
            for week in range(1, 9):
                chart(teams[0], mu_edge, week, "LE", "MU_COACH")
                chart(teams[0], jr_edge, week, "LE", "JR")

            # team 2: JR's chart is in force but has no WR depth 1; Mu's chart names one (R2b fallback)
            mu_cleared = player("R2 MU WR Cleared Slot")
            jr_te = player("R2 JR TE In Force")
            roster(mu_cleared, teams[2], "WR")
            roster(jr_te, teams[2], "TE")
            for week in range(1, 9):
                chart(teams[2], mu_cleared, week, "WR", "MU_COACH")
                chart(teams[2], jr_te, week, "TE", "JR")

            got = C.read_started_seasons(cur, 2033)
            assert got.get(jr_override) == {2033}       # the JR man, not Mu's overridden starter
            assert mu_override not in got
            assert jr_seven not in got                  # seven starts are not a started season
            assert jr_switch not in got and mu_switch not in got   # switching away gives Mu no eighth
            assert got.get(jr_edge) == {2033}           # the mapped defensive slot
            assert mu_edge not in got
            assert got.get(jr_te) == {2033}             # JR's chart is in force for team 2
            assert got.get(mu_cleared) == {2033}        # ... and the WR slot JR left empty falls through to Mu
        finally:
            conn.rollback()


@pytest.mark.integration
def test_one_ended_row_per_player_when_retirement_follows_the_last_signed_season_in_postgres():
    """R3 on real Postgres, rolled back: a retirement recorded after the last signed season (2039 after
    2038) gives exactly one ended row per player whose position and age come from that last signed season,
    and A1/A2 agree at reports 2039, 2040 and 2041. A retirement-year FreeAgent row does not replace the
    snapshot, and a genuine later comeback moves the endpoint instead of leaving the old retirement."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 1")
            pair = cur.fetchone()
            if not pair:
                pytest.skip("the scratch database has no teams")
            team = pair[0]

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def season(pid, year, position, age, yoe, team_id=team):
                cur.execute("INSERT INTO player_seasons "
                            "(player_id, season, team_id, position, age, years_of_experience) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", (pid, year, team_id, position, age, yoe))

            def retire(pid, year, name, position="WR"):
                cur.execute("INSERT INTO player_retirements (season, player_id, player_name, position) "
                            "VALUES (%s, %s, %s, %s)", (year, pid, name, position))

            late = player("R3 Retired After Last Season")
            season(late, 2037, "WR", 26, 4)
            season(late, 2038, "WR", 27, 5)
            retire(late, 2039, "R3 Retired After Last Season")

            for report in (2039, 2040, 2041):
                careers = [r for r in C.read_career_rows(cur, report) if r[0] == late]
                ages = [r for r in C.read_retirement_rows(cur, report) if r[0] == late]
                assert careers == [(late, 2039, 2037, "WR", 4), (late, 2039, 2038, "WR", 5)], report
                assert ages == [(late, 2039, "WR", 27)], report
                assert C.career_lengths(careers, {late})["drafted"]["WR"]["n"] == 1
                assert max(r[4] for r in careers) + 1 == 6
                assert C.retirement_ages(ages, {late})["drafted"]["WR"]["n"] == 1

            # the retirement year's own player_seasons row is a FreeAgent row: no team, no snapshot
            fa = player("R3 Retired With FreeAgent Year")
            season(fa, 2038, "WR", 27, 5)
            retire(fa, 2039, "R3 Retired With FreeAgent Year")
            season(fa, 2039, "WR", 28, 6, team_id=None)
            for report in (2039, 2041):
                assert [r for r in C.read_career_rows(cur, report) if r[0] == fa] == \
                    [(fa, 2039, 2038, "WR", 5)], report
                assert [r for r in C.read_retirement_rows(cur, report) if r[0] == fa] == \
                    [(fa, 2039, "WR", 27)], report

            # a genuine later signing reopens the career: the endpoint moves to the last signed season
            back = player("R3 Retired Then Came Back")
            season(back, 2038, "WR", 27, 5)
            retire(back, 2039, "R3 Retired Then Came Back")
            season(back, 2041, "WR", 30, 7)
            assert back not in {r[0] for r in C.read_career_rows(cur, 2041)}
            assert back not in {r[0] for r in C.read_retirement_rows(cur, 2041)}
            assert [r for r in C.read_career_rows(cur, 2043) if r[0] == back] == \
                [(back, 2041, 2038, "WR", 5), (back, 2041, 2041, "WR", 7)]
            assert [r for r in C.read_retirement_rows(cur, 2043) if r[0] == back] == \
                [(back, 2041, "WR", 30)]
        finally:
            conn.rollback()


# ------------------------------------------------------------------ P3-07 audit R1b/R2b/R4

@pytest.mark.integration
def test_a_played_season_survives_a_free_agent_overwrite_in_postgres():
    """R1b on real Postgres, rolled back: a season counts as signed when its player_seasons row has a team OR
    the player has games that season (season_stat_general, else player_stats). The offseason ingests carry the
    same season number, so a FreeAgent capture overwrites a played season's team with NULL; that season must
    stay in the career. Written through load_players, as the ingest writes it."""
    import psycopg

    from pipeline import load_save

    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 2:
                pytest.skip("the scratch database has fewer than two teams")

            def snapshot(pgid, first, last, status, age, yoe):
                return {"players": [{
                    "pgid": pgid, "status": status, "first_name": first, "last_name": last,
                    "team_index": 0 if status != "FreeAgent" else load_save.FREE_AGENT_TEAM_INDEX,
                    "position": "WR", "age": age, "overall": 70, "years_pro": yoe,
                    "height_in": 72, "weight_lbs": 205, "jersey": 11,
                    "dev_trait": "Normal", "archetype": "WR_DeepThreat"}]}

            def load(pgid, first, last, status, season, age, yoe):
                load_save.load_players(cur, snapshot(pgid, first, last, status, age, yoe), season,
                                       {0: teams[0]}, {})

            def pid_of(pgid):
                cur.execute("SELECT id FROM players WHERE madden_pgid = %s", (pgid,))
                return cur.fetchone()[0]

            def played(pid, season, games=16):
                cur.execute("INSERT INTO season_stat_general "
                            "(season, player_id, team_id, position, games_played) "
                            "VALUES (%s, %s, %s, 'WR', %s)", (season, pid, teams[0], games))

            def career(pid, report):
                return [tuple(r) for r in C.read_career_rows(cur, report) if r[0] == pid]

            def ages(pid, report):
                return [tuple(r) for r in C.read_retirement_rows(cur, report) if r[0] == pid]

            # case 1: Signed 2035, Signed 2036, a later FreeAgent capture of the same 2036 (team NULL), and
            # 16 games in 2036. Only 2037 is unsigned, so report 2037 does not end him; report 2038 does, at
            # the 2036 played season (career rows include it; the age comes from its row).
            load(9_720_001, "R1b", "Played", "Signed", 2035, 24, 0)
            load(9_720_001, "R1b", "Played", "Signed", 2036, 25, 1)
            load(9_720_001, "R1b", "Played", "FreeAgent", 2036, 25, 1)
            one = pid_of(9_720_001)
            played(one, 2036)
            load(9_720_001, "R1b", "Played", "FreeAgent", 2037, 26, 2)
            assert career(one, 2037) == [] and ages(one, 2037) == []
            load(9_720_001, "R1b", "Played", "FreeAgent", 2038, 27, 3)
            assert career(one, 2038) == [(one, 2036, 2035, "WR", 0), (one, 2036, 2036, "WR", 1)]
            assert ages(one, 2038) == [(one, 2036, "WR", 25)]

            # case 2: the same shape with Signed 2037 instead of FreeAgent: the career never ends by 2038
            load(9_720_002, "R1b", "Signed On", "Signed", 2035, 24, 0)
            load(9_720_002, "R1b", "Signed On", "Signed", 2036, 25, 1)
            load(9_720_002, "R1b", "Signed On", "FreeAgent", 2036, 25, 1)
            two = pid_of(9_720_002)
            played(two, 2036)
            load(9_720_002, "R1b", "Signed On", "Signed", 2037, 26, 2)
            assert career(two, 2038) == [] and ages(two, 2038) == []

            # case 3: R1's original case still ends at the last signed season: 2037/2038 are NULL-team rows
            # with no games, so they are not signings.
            load(9_720_003, "R1b", "No Games", "Signed", 2035, 24, 0)
            load(9_720_003, "R1b", "No Games", "Signed", 2036, 25, 1)
            load(9_720_003, "R1b", "No Games", "FreeAgent", 2037, 26, 2)
            load(9_720_003, "R1b", "No Games", "FreeAgent", 2038, 27, 3)
            three = pid_of(9_720_003)
            assert career(three, 2038) == [(three, 2036, 2035, "WR", 0), (three, 2036, 2036, "WR", 1)]
            assert ages(three, 2038) == [(three, 2036, "WR", 25)]

            # case 4: a FreeAgent row with no games does not count as signed: the career still ends at 2035
            load(9_720_004, "R1b", "FA No Games", "Signed", 2035, 24, 0)
            load(9_720_004, "R1b", "FA No Games", "FreeAgent", 2036, 25, 1)
            four = pid_of(9_720_004)
            assert career(four, 2037) == [(four, 2035, 2035, "WR", 0)]
            assert ages(four, 2037) == [(four, 2035, "WR", 24)]

            # ...and the player_stats fallback: a NULL-team season with a stat line counts as played
            load(9_720_005, "R1b", "Stats Fallback", "Signed", 2040, 24, 0)
            load(9_720_005, "R1b", "Stats Fallback", "FreeAgent", 2041, 25, 1)
            five = pid_of(9_720_005)
            cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                        "VALUES (2041, 1, %s, %s) RETURNING id", (teams[0], teams[1]))
            game_id = cur.fetchone()[0]
            cur.execute("INSERT INTO player_stats (game_id, player_name, player_id, team_id, position) "
                        "VALUES (%s, 'R1b Stats Fallback', %s, %s, 'WR')", (game_id, five, teams[0]))
            assert career(five, 2042) == [] and ages(five, 2042) == []
            assert career(five, 2043) == [(five, 2041, 2040, "WR", 0), (five, 2041, 2041, "WR", 1)]
            assert ages(five, 2043) == [(five, 2041, "WR", 25)]
        finally:
            conn.rollback()


@pytest.mark.integration
def test_the_chart_in_force_falls_back_per_slot_in_postgres():
    """R2b on real Postgres, rolled back: the chart in force resolves each slot by JR > MU_COACH > MADDEN.

    A MADDEN-only team's starter counts; a cleared JR slot (NULL player row, and separately no row at all)
    falls through to MU_COACH, and a slot Mu did not set falls through to MADDEN; a JR slot still beats Mu's
    man in the same slot; and KR/PR/SLWR never count even through the MADDEN fallback."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 12")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 12:
                pytest.skip("the scratch database has fewer than twelve teams")

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def roster(pid, team_id, position, season):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, %s, %s, %s)", (pid, season, team_id, position))

            def chart(team_id, pid, week, slot, source, season):
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, %s, %s, %s, 1, %s, %s)",
                            (team_id, season, week, slot, pid, source))

            def games(season, home, away, weeks):
                for week in weeks:
                    cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                                "VALUES (%s, %s, %s, %s)", (season, week, home, away))

            # case 1: a MADDEN-only team, WR1 = M for weeks 1-8 -> M has a started season
            games(2034, teams[0], teams[1], range(1, 9))
            madden_wr = player("R2b MADDEN WR")
            roster(madden_wr, teams[0], "WR", 2034)
            for week in range(1, 9):
                chart(teams[0], madden_wr, week, "WR", "MADDEN", 2034)

            # case 2a: JR's chart sets QB1 and leaves WR1 with a NULL player; MU_COACH's WR1 = W.
            games(2035, teams[2], teams[3], range(1, 9))
            jr_qb = player("R2b JR QB")
            mu_wr = player("R2b MU WR Behind NULL JR")
            roster(jr_qb, teams[2], "QB", 2035)
            roster(mu_wr, teams[2], "WR", 2035)
            for week in range(1, 9):
                chart(teams[2], jr_qb, week, "QB", "JR", 2035)
                chart(teams[2], None, week, "WR", "JR", 2035)
                chart(teams[2], mu_wr, week, "WR", "MU_COACH", 2035)

            # case 2b: JR's chart has no WR row at all; MU_COACH's WR1 = W.
            games(2036, teams[4], teams[5], range(1, 9))
            jr_qb2 = player("R2b JR QB Absent Slot")
            mu_wr2 = player("R2b MU WR Behind Absent JR")
            roster(jr_qb2, teams[4], "QB", 2036)
            roster(mu_wr2, teams[4], "WR", 2036)
            for week in range(1, 9):
                chart(teams[4], jr_qb2, week, "QB", "JR", 2036)
                chart(teams[4], mu_wr2, week, "WR", "MU_COACH", 2036)

            # case 2c: no MU row either; MADDEN's WR1 = X is the last fallback.
            games(2037, teams[6], teams[7], range(1, 9))
            jr_qb3 = player("R2b JR QB MADDEN WR")
            madden_wr2 = player("R2b MADDEN WR Fallback")
            roster(jr_qb3, teams[6], "QB", 2037)
            roster(madden_wr2, teams[6], "WR", 2037)
            for week in range(1, 9):
                chart(teams[6], jr_qb3, week, "QB", "JR", 2037)
                chart(teams[6], madden_wr2, week, "WR", "MADDEN", 2037)

            # case 3: MU WR1 = A, JR WR1 = B -> only B
            games(2038, teams[8], teams[9], range(1, 9))
            mu_a = player("R2b MU WR A")
            jr_b = player("R2b JR WR B")
            for pid in (mu_a, jr_b):
                roster(pid, teams[8], "WR", 2038)
            for week in range(1, 9):
                chart(teams[8], mu_a, week, "WR", "MU_COACH", 2038)
                chart(teams[8], jr_b, week, "WR", "JR", 2038)

            # case 7: a returner/personal-protector slot never counts, even as MADDEN's fallback
            games(2043, teams[10], teams[11], range(1, 9))
            kr = player("R2b MADDEN KR")
            pr = player("R2b MADDEN PR")
            slwr = player("R2b MADDEN SLWR")
            slot_wr = player("R2b MADDEN Slot WR")
            for pid in (kr, pr, slwr, slot_wr):
                roster(pid, teams[10], "WR", 2043)
            for week in range(1, 9):
                chart(teams[10], kr, week, "KR", "MADDEN", 2043)
                chart(teams[10], pr, week, "PR", "MADDEN", 2043)
                chart(teams[10], slwr, week, "SLWR", "MADDEN", 2043)
                chart(teams[10], slot_wr, week, "WR", "MADDEN", 2043)

            # case 8: a second team credited from MU_COACH in the same weeks another team has a JR chart
            games(2044, teams[2], teams[3], range(1, 9))
            games(2044, teams[4], teams[5], range(1, 9))
            jr8 = player("R2b JR Chart Team")
            mu8 = player("R2b MU Chart Team")
            roster(jr8, teams[2], "WR", 2044)
            roster(mu8, teams[4], "WR", 2044)
            for week in range(1, 9):
                chart(teams[2], jr8, week, "WR", "JR", 2044)
                chart(teams[4], mu8, week, "WR", "MU_COACH", 2044)

            got = {}
            for season in (2034, 2035, 2036, 2037, 2038, 2043, 2044):
                got.update(C.read_started_seasons(cur, season))

            assert got.get(madden_wr) == {2034}          # case 1: MADDEN is the fallback chart
            assert got.get(mu_wr) == {2035}              # case 2a: NULL JR player falls through
            assert got.get(jr_qb) == {2035}
            assert got.get(mu_wr2) == {2036}             # case 2b: absent JR slot falls through
            assert got.get(jr_qb2) == {2036}
            assert got.get(madden_wr2) == {2037}         # case 2c: no MU row, MADDEN's man starts
            assert got.get(jr_qb3) == {2037}
            assert got.get(jr_b) == {2038}               # case 3: JR beats MU in the same slot
            assert mu_a not in got
            assert got.get(slot_wr) == {2043}            # case 7: a real WR slot still counts
            assert kr not in got and pr not in got and slwr not in got
            assert got.get(jr8) == {2044}                # case 8: both teams, same weeks
            assert got.get(mu8) == {2044}
        finally:
            conn.rollback()


@pytest.mark.integration
def test_the_chart_in_force_carries_forward_in_postgres():
    """R2b on real Postgres, rolled back: the newest week with any stored chart carries forward.

    A week-1 chart runs to the next stored chart (newest week wins); a bye week's chart is not a game; 8
    weeks is the threshold; a chart stored under the season with week 31 or 32 (that year's cutdown and
    preseason) sorts before week 1, while week 23 (postseason) never reaches a regular-season week and a
    week-26 (offseason) chart belongs to the next season; and a MADDEN read-back at week 5 beats JR's week 3
    for the weeks after it."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 8")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 8:
                pytest.skip("the scratch database has fewer than eight teams")

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def roster(pid, team_id, position, season):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, %s, %s, %s)", (pid, season, team_id, position))

            def chart(team_id, pid, week, slot, source, season):
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, %s, %s, %s, 1, %s, %s)",
                            (team_id, season, week, slot, pid, source))

            def games(season, home, away, weeks):
                for week in weeks:
                    cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                                "VALUES (%s, %s, %s, %s)", (season, week, home, away))

            # case 4: MU chart week 1 (C), then week 5 (D) over 16 games: C 4 weeks, D 12 -> only D
            games(2039, teams[0], teams[1], range(1, 17))
            c = player("R2b Carried C")
            d = player("R2b Carry Newest D")
            for pid in (c, d):
                roster(pid, teams[0], "WR", 2039)
            chart(teams[0], c, 1, "WR", "MU_COACH", 2039)
            chart(teams[0], d, 5, "WR", "MU_COACH", 2039)

            # case 5: a week-1 chart carried over 7 games and a bye is not a started season
            games(2040, teams[2], teams[3], range(1, 9))
            games(2040, teams[0], teams[1], range(1, 8))       # teams[0]'s week 8 is a bye
            bye = player("R2b Bye Seven Games")
            control = player("R2b Bye Control Eight")
            roster(bye, teams[0], "WR", 2040)
            roster(control, teams[2], "WR", 2040)
            chart(teams[0], bye, 1, "WR", "MU_COACH", 2040)
            chart(teams[2], control, 1, "WR", "MU_COACH", 2040)

            # case 6: 7 weeks is not a started season, 8 is (separate teams: a later chart replaces the slot)
            games(2041, teams[4], teams[5], range(1, 9))
            games(2041, teams[6], teams[7], range(1, 9))
            seven = player("R2b Seven From Week Two")
            eight = player("R2b Eight From Week One")
            roster(seven, teams[6], "WR", 2041)
            roster(eight, teams[4], "WR", 2041)
            chart(teams[6], seven, 2, "WR", "MU_COACH", 2041)
            chart(teams[4], eight, 1, "WR", "MU_COACH", 2041)

            # case 9: a (season, 32) chart sorts before week 1; a (season, 23) chart is irrelevant
            games(2045, teams[6], teams[7], range(1, 9))
            games(2045, teams[0], teams[1], range(1, 9))
            preseason = player("R2b Preseason Chart")
            postseason = player("R2b Postseason Chart")
            roster(preseason, teams[6], "WR", 2045)
            roster(postseason, teams[0], "WR", 2045)
            chart(teams[6], preseason, 32, "WR", "MU_COACH", 2045)
            chart(teams[0], postseason, 23, "WR", "MU_COACH", 2045)

            # case 9b (F2): a (season, 26) chart is the offseason, not before week 1 -> not in force
            games(2045, teams[4], teams[5], range(1, 9))
            offseason = player("R2b Offseason Week Twenty Six")
            roster(offseason, teams[4], "WR", 2045)
            chart(teams[4], offseason, 26, "WR", "MU_COACH", 2045)

            # case 10: JR week 3, MADDEN week 5 only -> weeks 5-16 use MADDEN's chart
            games(2046, teams[2], teams[3], range(1, 17))
            jr3 = player("R2b JR Week Three")
            madden5 = player("R2b MADDEN Week Five")
            roster(jr3, teams[2], "WR", 2046)
            roster(madden5, teams[2], "WR", 2046)
            chart(teams[2], jr3, 3, "WR", "JR", 2046)
            chart(teams[2], madden5, 5, "WR", "MADDEN", 2046)

            got = {}
            for season in (2039, 2040, 2041, 2045, 2046):
                got.update(C.read_started_seasons(cur, season))

            assert got.get(d) == {2039} and c not in got        # case 4: newest week wins
            assert got.get(control) == {2040} and bye not in got  # case 5: a bye is not a game
            assert got.get(eight) == {2041} and seven not in got  # case 6: the 8-week threshold
            assert got.get(preseason) == {2045}                  # case 9: (season, 32) before week 1
            assert postseason not in got                         # ... (season, 23) is not
            assert offseason not in got                          # case 9b: (season, 26) is not either
            assert got.get(madden5) == {2046} and jr3 not in got  # case 10: newest week wins
        finally:
            conn.rollback()


def _read_started_with_rows(cur, season):
    """read_started_seasons() plus the raw rows it resolved, so a test can assert the credited weeks."""
    rows = []
    orig = C.started_seasons
    C.started_seasons = lambda resolved: (rows.extend(resolved), orig(resolved))[1]
    try:
        return C.read_started_seasons(cur, season), rows
    finally:
        C.started_seasons = orig


@pytest.mark.integration
def test_the_chart_falls_back_per_slot_across_weeks_in_postgres():
    """JR's per-slot fallback across weeks, on real Postgres, rolled back (repro j flipped).

    A full MU chart at week 3 followed by a JR chart at week 5 that sets only QB1: the WR slot is empty in
    the newest chart week, so it keeps week 3's starter for weeks 3-10 (8 games, a started season), while QB1
    is JR's man from week 5."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2")
            pair = [r[0] for r in cur.fetchall()]
            if len(pair) < 2:
                pytest.skip("the scratch database has fewer than two teams")
            team, other = pair

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def roster(pid, position, year=2050):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, %s, %s, %s)", (pid, year, team, position))

            def chart(pid, week, slot, source, year=2050):
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, %s, %s, %s, 1, %s, %s)",
                            (team, year, week, slot, pid, source))

            for week in range(1, 11):
                cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                            "VALUES (2050, %s, %s, %s)", (week, team, other))

            wr = player("A6j MU WR Week Three")
            qb = player("A6j JR QB Week Five")
            roster(wr, "WR")
            roster(qb, "QB")
            chart(wr, 3, "WR", "MU_COACH")       # a full chart, then a week-5 JR chart that sets only QB
            chart(qb, 5, "QB", "JR")

            got, rows = _read_started_with_rows(cur, 2050)
            assert sorted(r[2] for r in rows if r[0] == wr) == list(range(3, 11))
            assert sorted(r[2] for r in rows if r[0] == qb) == list(range(5, 11))
            assert got.get(wr) == {2050}         # nine weeks of the ten? no: weeks 3-10 are eight games
            assert qb not in got                 # six starts are below the eight-week threshold
        finally:
            conn.rollback()


@pytest.mark.integration
def test_the_chart_fallback_uses_the_newest_filler_week_in_postgres():
    """JR's newest-week-wins fallback, on real Postgres, rolled back: WR1 set by MU at week 1 (A) and by
    MADDEN at week 4 (B), then a JR chart at week 6 that sets only QB. The WR slot keeps the newest week
    that filled it: A for weeks 1-3, B from week 4 on (a newer MADDEN-only week beats the older MU week)."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2")
            pair = [r[0] for r in cur.fetchall()]
            if len(pair) < 2:
                pytest.skip("the scratch database has fewer than two teams")
            team, other = pair

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def roster(pid, position):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, 2051, %s, %s)", (pid, team, position))

            def chart(pid, week, slot, source):
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, 2051, %s, %s, 1, %s, %s)", (team, week, slot, pid, source))

            for week in range(1, 11):
                cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                            "VALUES (2051, %s, %s, %s)", (week, team, other))

            old_mu = player("A6k MU WR Week One")
            newest_madden = player("A6k MADDEN WR Week Four")
            qb = player("A6k JR QB Week Six")
            roster(old_mu, "WR")
            roster(newest_madden, "WR")
            roster(qb, "QB")
            chart(old_mu, 1, "WR", "MU_COACH")
            chart(newest_madden, 4, "WR", "MADDEN")
            chart(qb, 6, "QB", "JR")

            _got, rows = _read_started_with_rows(cur, 2051)
            assert sorted(r[2] for r in rows if r[0] == old_mu) == [1, 2, 3]
            assert sorted(r[2] for r in rows if r[0] == newest_madden) == list(range(4, 11))
            assert sorted(r[2] for r in rows if r[0] == qb) == list(range(6, 11))
        finally:
            conn.rollback()


@pytest.mark.integration
def test_an_offseason_chart_counts_for_the_next_season_in_postgres():
    """JR's offseason ruling, on real Postgres, rolled back: a chart stored as (2052, 26) is part of 2053's
    pre-week-1 history. JR's WR1 = C is in force for 2053 weeks 1-2; MU's week-3 chart (D) takes over from
    week 3. The same chart credits no 2052 week, and C's 2053 weeks are not a started season (2 games)."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2")
            pair = [r[0] for r in cur.fetchall()]
            if len(pair) < 2:
                pytest.skip("the scratch database has fewer than two teams")
            team, other = pair

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def roster(pid, year):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, %s, %s, 'WR')", (pid, year, team))

            def chart(pid, year, week, source):
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, %s, %s, 'WR', 1, %s, %s)", (team, year, week, pid, source))

            def games(year):
                for week in range(1, 11):
                    cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                                "VALUES (%s, %s, %s, %s)", (year, week, team, other))

            offseason = player("A6l Offseason WR C")
            week_three = player("A6l MU WR D Week Three")
            roster(offseason, 2052)               # rostered in both seasons, so a leak into 2052 would show
            roster(offseason, 2053)
            roster(week_three, 2053)
            games(2052)
            games(2053)
            chart(offseason, 2052, 26, "JR")      # (2052, 26) -> 2053's pre-week-1 chart
            chart(week_three, 2053, 3, "MU_COACH")

            got, rows = _read_started_with_rows(cur, 2053)
            assert [r[1] for r in rows if r[0] == offseason] == [2053] * 2
            assert sorted(r[2] for r in rows if r[0] == offseason) == [1, 2]
            assert sorted(r[2] for r in rows if r[0] == week_three) == list(range(3, 11))
            assert got.get(week_three) == {2053}  # weeks 3-10: eight games
            assert offseason not in got          # only two games
        finally:
            conn.rollback()


@pytest.mark.integration
def test_offseason_and_cutdown_charts_sort_before_week_one_in_postgres():
    """JR's pre-week-1 ordering, on real Postgres, rolled back: (Y-1, 26) comes before (Y, 31), so with both
    in force at week 1 the cutdown chart's man E starts. A team with only the offseason chart (F) still has
    him in force from week 1: the offseason chart counts, it is not ignored."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 4")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 4:
                pytest.skip("the scratch database has fewer than four teams")
            team, other, second, other2 = teams

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def roster(pid, team_id):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, 2055, %s, 'WR')", (pid, team_id))

            def chart(team_id, pid, year, week, source):
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, %s, %s, 'WR', 1, %s, %s)", (team_id, year, week, pid, source))

            for week in range(1, 11):
                cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                            "VALUES (2055, %s, %s, %s)", (week, team, other))
                cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                            "VALUES (2055, %s, %s, %s)", (week, second, other2))

            offseason_c = player("A6m Offseason WR C")
            cutdown_e = player("A6m Cutdown WR E")
            offseason_f = player("A6m Offseason WR F Only")
            roster(offseason_c, team)
            roster(cutdown_e, team)
            roster(offseason_f, second)
            chart(team, offseason_c, 2054, 26, "MU_COACH")    # (Y-1, 26) is older than (Y, 31)
            chart(team, cutdown_e, 2055, 31, "MU_COACH")
            chart(second, offseason_f, 2054, 26, "MU_COACH")

            got, rows = _read_started_with_rows(cur, 2055)
            week_one = [r[0] for r in rows if r[2] == 1]
            assert cutdown_e in week_one                # (Y, 31) is newer than (Y-1, 26)
            assert offseason_c not in week_one
            assert not [r for r in rows if r[0] == offseason_c]                        # never in force
            assert sorted(r[2] for r in rows if r[0] == offseason_f) == list(range(1, 11))
            assert got.get(cutdown_e) == {2055} and got.get(offseason_f) == {2055}
            assert offseason_c not in got
        finally:
            conn.rollback()


@pytest.mark.integration
def test_an_offseason_chart_does_not_cross_two_seasons_in_postgres():
    """JR's one-boundary ruling, on real Postgres, rolled back: (2055, 26) belongs to 2056, not 2057, so a
    2057 read takes the newer (2056, 26) chart's man H from week 1 and never the 2055 chart's man G. A second
    (2055, 26) chart with no newer chart on its team (a lone Y-2 chart) is never credited either, so a leak
    cannot hide behind the newer chart's row."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2")
            pair = [r[0] for r in cur.fetchall()]
            if len(pair) < 2:
                pytest.skip("the scratch database has fewer than two teams")
            team, other = pair

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def roster(pid, team_id=None):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, 2057, %s, 'WR')", (pid, team_id or team))

            def chart(pid, year, team_id=None):
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, %s, 26, 'WR', 1, %s, 'MU_COACH')", (team_id or team, year, pid))

            for week in range(1, 11):
                cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                            "VALUES (2057, %s, %s, %s)", (week, team, other))

            two_back = player("A6n Offseason WR G Two Back")
            one_back = player("A6n Offseason WR H One Back")
            lone_two_back = player("A6n Offseason WR I Lone Two Back")
            roster(two_back)
            roster(one_back)
            roster(lone_two_back, other)
            chart(two_back, 2055)                 # (Y-2, 26): maps to 2056 only, never 2057
            chart(one_back, 2056)                 # (Y-1, 26): the only chart 2057 can see
            chart(lone_two_back, 2055, other)     # (Y-2, 26) alone: no newer chart can mask a leak

            got, rows = _read_started_with_rows(cur, 2057)
            assert not [r for r in rows if r[0] == two_back]
            assert not [r for r in rows if r[0] == lone_two_back]
            assert sorted(r[2] for r in rows if r[0] == one_back) == list(range(1, 11))
            assert got.get(one_back) == {2057}
            assert two_back not in got
            assert lone_two_back not in got
        finally:
            conn.rollback()


@pytest.mark.integration
def test_one_call_reads_every_season_through_the_report_season_in_postgres():
    """F1 on real Postgres, rolled back: one read_started_seasons call covers every season through the
    report season, which is what A6's "2+ started seasons" share needs.

    A player who started 8+ weeks in both 2035 and 2036 is read by a single call for 2036, so
    draft_outcomes counts him as a 2+ started-season career; a 2037 season of his stays out of that read."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2")
            pair = [r[0] for r in cur.fetchall()]
            if len(pair) < 2:
                pytest.skip("the scratch database has fewer than two teams")
            team, other = pair

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            pid = player("F1 Multi Season Starter")
            for season in (2035, 2036, 2037):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, %s, %s, 'WR')", (pid, season, team))
                cur.execute("INSERT INTO depth_charts "
                            "(team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, %s, 1, 'WR', 1, %s, 'MU_COACH')", (team, season, pid))
                for week in range(1, 9):
                    cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id) "
                                "VALUES (%s, %s, %s, %s)", (season, week, team, other))

            got = C.read_started_seasons(cur, 2036)
            assert got.get(pid) == {2035, 2036}                  # one call, every season through 2036

            outcomes = C.draft_outcomes([(pid, 2034, "1", "WR", 16)], got, 2036)
            assert outcomes["1"]["share_started_2plus"] == 1.0
            assert outcomes["1"]["n"] == 1
        finally:
            conn.rollback()


@pytest.mark.integration
def test_free_agent_retirees_are_counted_in_postgres():
    """R4 on real Postgres, rolled back: a retiree with no signed-or-played season is still an ended career.

    The endpoint stays the retirement season, and the row it reports comes from the retirement-season
    player_seasons row; a retiree with a signed 2035 and a FreeAgent 2036 with no games reports the 2035
    snapshot; and a later comeback still supersedes the old retirement."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 1")
            pair = cur.fetchone()
            if not pair:
                pytest.skip("the scratch database has no teams")
            team = pair[0]

            def player(name):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (name,))
                return cur.fetchone()[0]

            def season(pid, year, position, age, yoe, team_id=team):
                cur.execute("INSERT INTO player_seasons "
                            "(player_id, season, team_id, position, age, years_of_experience) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", (pid, year, team_id, position, age, yoe))

            def retire(pid, year, name, position="WR"):
                cur.execute("INSERT INTO player_retirements (season, player_id, player_name, position) "
                            "VALUES (%s, %s, %s, %s)", (year, pid, name, position))

            def career(pid, report):
                return [tuple(r) for r in C.read_career_rows(cur, report) if r[0] == pid]

            def ages(pid, report):
                return [tuple(r) for r in C.read_retirement_rows(cur, report) if r[0] == pid]

            # case (g): only Mu rows are FreeAgent, then he retires: one ended row, snapshot from that row
            fa_only = player("R4 FA All Season")
            season(fa_only, 2036, "WR", 33, 10, team_id=None)
            retire(fa_only, 2036, "R4 FA All Season")
            assert career(fa_only, 2036) == [(fa_only, 2036, 2036, "WR", 10)]
            assert ages(fa_only, 2036) == [(fa_only, 2036, "WR", 33)]
            lengths = C.career_lengths(career(fa_only, 2036), {fa_only})
            assert lengths["drafted"]["WR"]["n"] == 1
            assert C.retirement_ages(ages(fa_only, 2036), {fa_only})["drafted"]["WR"]["n"] == 1

            # a signed 2035 and a FreeAgent 2036 with no games: the snapshot is the 2035 row
            signed = player("R4 Signed Then FA")
            season(signed, 2035, "WR", 27, 5)
            season(signed, 2036, "WR", 28, 6, team_id=None)
            retire(signed, 2036, "R4 Signed Then FA")
            assert career(signed, 2036) == [(signed, 2036, 2035, "WR", 5)]
            assert ages(signed, 2036) == [(signed, 2036, "WR", 27)]

            # the R3 comeback still supersedes the old retirement: endpoint and snapshot move to 2038
            back = player("R4 Retired Then Came Back")
            season(back, 2035, "WR", 26, 4)
            retire(back, 2036, "R4 Retired Then Came Back")
            season(back, 2038, "WR", 29, 7)
            retire(back, 2039, "R4 Retired Then Came Back")
            assert career(back, 2041) == [(back, 2039, 2035, "WR", 4), (back, 2039, 2038, "WR", 7)]
            assert ages(back, 2041) == [(back, 2039, "WR", 29)]
        finally:
            conn.rollback()


# ------------------------------------------------------------------ cohort gates, end to end (F4/F5)

COHORT_TABLES = ("player_stats, season_stat_general, player_seasons, depth_charts, draft_prospects, "
                 "player_retirements, players, games, coach_tenures, coach_hot_seat, staff_moves, "
                 "gm_trade_proposals, league_office_runs")


def _empty_the_league(cur):
    """Empty the tables a cohort test seeds, inside its own transaction.

    The scratch database may be a copy of a real tuning league (the p2g-shape test needs exactly that), so a
    gate-level test starts from an empty league rather than depending on every row already in it. TRUNCATE is
    transactional: the test's `conn.rollback()` puts the database back exactly as it was.
    """
    cur.execute(f"TRUNCATE TABLE {COHORT_TABLES} RESTART IDENTITY CASCADE")


@pytest.mark.integration
def test_a6_gates_a_drafted_classes_started_seasons_in_postgres():
    """F4 end to end on real Postgres, rolled back: the started-season cohort reaches the A6 gates.

    A drafted class of 16 (players.draft_round 1-7 plus linked actual picks): 15 hold their own slot in 8+
    games of both 2028 and 2029, and one holds it for 7 weeks in 2029 only. `read_started_seasons` is the only
    route by which a season counts as started, so this proves the cohort A6 scores is the one F4 builds: a
    measured A6.round1 share of 15/16 (0.9375), never NOT MEASURED.
    """
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            _empty_the_league(cur)
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 2:
                pytest.skip("the scratch database has fewer than two teams")
            home, away = teams
            for season in (2028, 2029):
                for week in range(1, 19):
                    cur.execute("INSERT INTO games "
                                "(season, week, home_team_id, away_team_id, status, game_type) "
                                "VALUES (%s, %s, %s, %s, 'COMPLETED', 'REGULAR_SEASON')",
                                (season, week, home, away))
            positions = ["QB", "HB", "WR", "TE", "LT", "LG", "C", "RG", "RT",
                         "LE", "RE", "DT", "MLB", "LOLB", "ROLB", "CB"]
            for i, position in enumerate(positions):
                cur.execute("INSERT INTO players (player_name, draft_round) VALUES (%s, 1) RETURNING id",
                            (f"A6 Cohort {position}",))
                pid = cur.fetchone()[0]
                for season in (2028, 2029):
                    cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                                "VALUES (%s, %s, %s, %s)", (pid, season, home, position))
                charted = (2028, 2029) if i < 15 else (2029,)   # the 16th: 7 weeks is not a started season
                for season in charted:
                    for week in range(1, 8 if i >= 15 else 9):
                        cur.execute("INSERT INTO depth_charts "
                                    "(team_id, season, week, position_slot, depth, player_id, source) "
                                    "VALUES (%s, %s, %s, %s, 1, %s, 'MU_COACH')",
                                    (home, season, week, position, pid))
                cur.execute("INSERT INTO draft_prospects "
                            "(draft_season, full_name, position, player_id, actual_round, actual_pick) "
                            "VALUES (2028, %s, %s, %s, '1', %s)",
                            (f"A6 Cohort {position}", position, pid, i + 1))
            obs = C.extract(cur, 2030, league_current_season=2030)
            rep = C.compare_decisions(obs, targets())
            assert obs["draft_by_round"]["1"]["n"] == 16
            assert obs["draft_by_round"]["1"]["share_started_2plus"] == round(15 / 16, 3)
            assert _gate(rep, "A6.round1").verdict in (C.PASS, C.FAIL)
        finally:
            conn.rollback()


@pytest.mark.integration
def test_a1_a2_gate_the_ended_career_cohort_in_postgres():
    """F5 end to end on real Postgres, rolled back: the ended-career population reaches the A1/A2 gates.

    Fifteen drafted QBs retire at 29 after six seasons (`years_of_experience` 5); a sixteenth is an unsigned
    free agent whose last signed-or-played season is 2027, two empty seasons before the 2030 report. All
    sixteen are the A1/A2 cohort, so both gates are measured (n=16, median length 6, median age 29) rather
    than NOT MEASURED, and the unsigned free agent is inside them.
    """
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            _empty_the_league(cur)
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 1")
            row = cur.fetchone()
            if not row:
                pytest.skip("the scratch database has no teams")
            team = row[0]
            for i in range(15):
                name = f"A1 Cohort Retired {i}"
                cur.execute("INSERT INTO players (player_name, draft_round) VALUES (%s, 1) RETURNING id",
                            (name,))
                pid = cur.fetchone()[0]
                cur.execute("INSERT INTO player_seasons "
                            "(player_id, season, team_id, position, age, years_of_experience) "
                            "VALUES (%s, 2029, %s, 'QB', 29, 5)", (pid, team))
                cur.execute("INSERT INTO player_retirements (season, player_id, player_name, position) "
                            "VALUES (2029, %s, %s, 'QB')", (pid, name))
            cur.execute("INSERT INTO players (player_name, draft_round) "
                        "VALUES ('A1 Cohort Unsigned', 1) RETURNING id")
            free_agent = cur.fetchone()[0]
            cur.execute("INSERT INTO player_seasons "
                        "(player_id, season, team_id, position, age, years_of_experience) "
                        "VALUES (%s, 2027, %s, 'QB', 28, 4)", (free_agent, team))
            obs = C.extract(cur, 2030, league_current_season=2030)
            rep = C.compare_decisions(obs, targets())
            assert obs["career_length"]["drafted"]["QB"]["n"] == 16
            assert obs["career_length"]["drafted"]["QB"]["median"] == 6
            assert obs["retirement_age"]["drafted"]["QB"]["n"] == 16
            assert obs["retirement_age"]["drafted"]["QB"]["median"] == 29
            assert _gate(rep, "A1.QB").verdict == C.PASS
            assert _gate(rep, "A2.QB").verdict == C.PASS
        finally:
            conn.rollback()


@pytest.mark.integration
def test_a_lone_offseason_chart_two_seasons_back_credits_only_its_own_next_season_in_postgres():
    """A6/JR's no-double-boundary rule on real Postgres, rolled back, in its literal case.

    The audit of `76a22fa` noted the existing no-double-boundary test pairs a (Y-1, 26) chart with the
    (Y-2, 26) one, so a multi-boundary bug would only tie on `ord` and the test would depend on Postgres's
    tie order. Here a single (2060, 26) chart is the only chart in the database: it credits 2061 and never
    2062, with nothing else to break a tie.
    """
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            _empty_the_league(cur)
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 2")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 2:
                pytest.skip("the scratch database has fewer than two teams")
            home, away = teams
            for season in (2061, 2062):
                for week in range(1, 11):
                    cur.execute("INSERT INTO games "
                                "(season, week, home_team_id, away_team_id, status, game_type) "
                                "VALUES (%s, %s, %s, %s, 'COMPLETED', 'REGULAR_SEASON')",
                                (season, week, home, away))
            cur.execute("INSERT INTO players (player_name, draft_round) VALUES ('Lone Chart WR', 1) "
                        "RETURNING id")
            pid = cur.fetchone()[0]
            for season in (2061, 2062):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                            "VALUES (%s, %s, %s, 'WR')", (pid, season, home))
            cur.execute("INSERT INTO depth_charts "
                        "(team_id, season, week, position_slot, depth, player_id, source) "
                        "VALUES (%s, 2060, 26, 'WR', 1, %s, 'JR')", (home, pid))
            assert C.read_started_seasons(cur, 2061).get(pid) == {2061}
            later = C.read_started_seasons(cur, 2062)
            assert later.get(pid) == {2061}          # 2061 is a real start; 2062 must not be credited
            assert 2062 not in later.get(pid, set())
        finally:
            conn.rollback()


@pytest.mark.integration
def test_player_inflow_measures_a_drafted_and_udfa_class_in_postgres():
    """P3-06a on real Postgres, rolled back: a class of 20 enters in 2030 — 12 drafted rookies, 5 undrafted
    rookies and 3 veterans first seen that season — and the measurement reports the exact split and the
    roster bound. The report-only gate carries the same numbers."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            _empty_the_league(cur)
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 1")
            row = cur.fetchone()
            if not row:
                pytest.skip("the scratch database has no teams")
            team = row[0]
            # one earlier season so 2030 is an inflow season, not the league's initial load
            cur.execute("INSERT INTO players (player_name) VALUES ('Seed Veteran') RETURNING id")
            seed = cur.fetchone()[0]
            cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                        "VALUES (%s, 2029, %s, 'QB')", (seed, team))
            for i in range(20):
                drafted = i < 12
                veteran = i >= 17
                cur.execute("INSERT INTO players (player_name, draft_round) VALUES (%s, %s) RETURNING id",
                            (f"Inflow {i}", 1 + (i % 7) if drafted else None))
                pid = cur.fetchone()[0]
                cur.execute("INSERT INTO player_seasons "
                            "(player_id, season, team_id, position, years_of_experience) "
                            "VALUES (%s, 2030, %s, 'QB', %s)", (pid, team, 4 if veteran else 0))
                if drafted:
                    cur.execute("INSERT INTO draft_prospects "
                                "(draft_season, full_name, position, player_id, actual_round, actual_pick) "
                                "VALUES (2030, %s, 'QB', %s, '1', %s)", (f"Inflow {i}", pid, i + 1))
            cur.execute("INSERT INTO draft_picks (draft_season, round, original_team_id, owner_team_id) "
                        "SELECT 2030, 1, t.id, t.id FROM (SELECT id FROM teams ORDER BY id LIMIT 15) t")
            inf = C.read_player_inflow(cur, [2030])["seasons"][2030]
            assert inf["newcomers"] == 20 and inf["rookies"] == 17
            assert inf["drafted"] == 12 and inf["undrafted"] == 5
            assert inf["veteran_newcomers"] == 3
            assert inf["split_source"] == "exact"
            assert inf["class_size"] == 12 and inf["picks"] == 15
            assert inf["roster_slots"] == 20 and inf["bound"] == 1.0
            obs = C.extract(cur, 2030, league_current_season=2030)
            rep = C.compare_decisions(obs, targets())
            gate = _gate(rep, "A1.inflow")
            assert gate.verdict == C.REPORT_ONLY
            assert gate.observed == "20 (12 drafted, 5 undrafted, exact)"
        finally:
            conn.rollback()


@pytest.mark.integration
def test_a_class_smaller_than_its_pick_schedule_reports_no_split_in_postgres():
    """M-0956 F1 on real Postgres, rolled back: 10 rookies against 15 scheduled pick slots is not
    "10 drafted, 0 undrafted". Fewer entrants than slots means some picks were never made or never signed,
    so the bounded premise has failed: both halves are None, the source names the inconsistency, and the
    A1.inflow gate says the split is unknown in words (never `None`)."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            _empty_the_league(cur)
            cur.execute("DELETE FROM draft_picks WHERE draft_season = 2030")
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 15")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 15:
                pytest.skip("the scratch database has fewer than fifteen teams")
            # one earlier season so 2030 is an inflow season, not the league's initial load
            cur.execute("INSERT INTO players (player_name) VALUES ('Seed Veteran') RETURNING id")
            seed = cur.fetchone()[0]
            cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                        "VALUES (%s, 2029, %s, 'QB')", (seed, teams[0]))
            for i in range(10):                 # no draft_round: an older database's shape
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (f"Unsplit {i}",))
                pid = cur.fetchone()[0]
                cur.execute("INSERT INTO player_seasons "
                            "(player_id, season, team_id, position, years_of_experience) "
                            "VALUES (%s, 2030, %s, 'QB', 0)", (pid, teams[i % len(teams)]))
            for team in teams:                  # 15 unused SEED slots: a schedule, no pick made
                cur.execute("INSERT INTO draft_picks (draft_season, round, original_team_id, owner_team_id) "
                            "VALUES (2030, 1, %s, %s)", (team, team))
            inf = C.read_player_inflow(cur, [2030])["seasons"][2030]
            assert inf["rookies"] == 10 and inf["picks"] == 15
            assert inf["drafted"] is None and inf["undrafted"] is None
            assert inf["split_source"] == "bounded_inconsistent"
            obs = C.extract(cur, 2030, league_current_season=2030)
            rep = C.compare_decisions(obs, targets())
            gate = _gate(rep, "A1.inflow")
            assert gate.observed == "10 (draft split unknown; 15 picks for 10 rookies, bounded_inconsistent)"
            assert "None" not in gate.observed
            assert "the draft split is **unknown**" in C.format_report(rep)
        finally:
            conn.rollback()


@pytest.mark.integration
def test_a_draft_schedule_counts_only_picks_actually_made_in_postgres():
    """M-0956 F1 on real Postgres, rolled back: when the season's `draft_picks` rows include picks actually
    made (`used` true), `picks` counts only those — 20 rookies against 15 made picks and 10 unused slots is
    15 picks, so the bounded split holds at 15 drafted and 5 undrafted."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            _empty_the_league(cur)
            cur.execute("DELETE FROM draft_picks WHERE draft_season = 2030")
            cur.execute("SELECT id FROM teams ORDER BY id LIMIT 25")
            teams = [r[0] for r in cur.fetchall()]
            if len(teams) < 25:
                pytest.skip("the scratch database has fewer than twenty-five teams")
            cur.execute("INSERT INTO players (player_name) VALUES ('Seed Veteran') RETURNING id")
            seed = cur.fetchone()[0]
            cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position) "
                        "VALUES (%s, 2029, %s, 'QB')", (seed, teams[0]))
            for i in range(20):                 # no draft_round anywhere: only the pick count can bound
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (f"Made Pick {i}",))
                pid = cur.fetchone()[0]
                cur.execute("INSERT INTO player_seasons "
                            "(player_id, season, team_id, position, years_of_experience) "
                            "VALUES (%s, 2030, %s, 'QB', 0)", (pid, teams[i % len(teams)]))
            for i, team in enumerate(teams):
                cur.execute("INSERT INTO draft_picks (draft_season, round, original_team_id, owner_team_id, "
                            "used) VALUES (2030, 1, %s, %s, %s)", (team, team, i < 15))
            inf = C.read_player_inflow(cur, [2030])["seasons"][2030]
            assert inf["picks"] == 15          # 15 made picks, not the 25 scheduled slots
            assert (inf["drafted"], inf["undrafted"], inf["split_source"]) == (15, 5, "bounded")
        finally:
            conn.rollback()


# ------------------------------------------------------------------ A5 by quality tier (M-3319)
PLAYERS = [f"p{i}" for i in range(400)]
TOP, MIDDLE, BENCH = PLAYERS[:134], PLAYERS[134:267], PLAYERS[267:]   # the equal-mass thirds


def mu_pair_rows(movers, ovr=True, lo=2025, hi=2026):
    """400 players over one season pair: `movers` change team, ranked by OVR 400 (best) .. 1 (worst).

    400 eligible is what A5's own cohort minimum needs, so the aggregate gate can be scored on the same
    fixture the tiers are read from.
    """
    rows = []
    for i, pid in enumerate(PLAYERS):
        rating = (400 - i) if ovr else None
        role = "starter" if i < 134 else ("rotation" if i < 267 else "reserve")
        rows.append((pid, lo, 1, 17, rating, role, 1))
        rows.append((pid, hi, 2 if pid in movers else 1, 17, rating, role, 1))
    return rows


def real_pair_tiers(movers):
    """The same 400 players on the real side: ranked by career wAV, `movers` change team."""
    before = {pid: (1, 17) for pid in PLAYERS}
    after = {pid: (2 if pid in movers else 1, 17) for pid in PLAYERS}
    drafted = {pid: {"w_av": float(400 - i), "probowls": 0} for i, pid in enumerate(PLAYERS)}
    return D.real_movement_tiers([2025, 2026], {2025: before, 2026: after}, drafted)


def shape_targets(real_pairs):
    """targets() plus the real side's tier tables, as decision_targets.py writes them."""
    tg = targets()
    tg["team_movement"]["tiers"] = {
        "by_pair": real_pairs,
        "shape": D.movement_shape(real_pairs),
        "pooled": {},
        "quality": "career wAV (draft_picks.w_av), through 2025",
        "cohort": "eligible = >=8 games in both seasons and a team in each season (A5's own rule)",
        "tier_rule": "equal-mass thirds of the ranked cohort by career wAV, best first",
        "comparison_rule": "compare each tier's share_of_movers, not its per-tier rate",
        "proxy_warning": "career wAV is a career measure, not a season one",
    }
    return tg


def tier_pair(lo=2023, hi=2024, eligible=400, moved=100):
    return movement_pair(lo, hi, eligible, moved)


def test_a5_tiers_expose_bench_churn_the_aggregate_cannot_see():
    """JR's case: 25 % by moving the bench. The aggregate passes, the shape does not."""
    bench = set(BENCH[:100])                                    # 100 of the 133 bench third
    even = set(TOP[:33]) | set(MIDDLE[:33]) | set(BENCH[:34])
    mu = C.movement_tier_shape(mu_pair_rows(bench))
    real = real_pair_tiers(even)["2025-2026"]
    assert mu["eligible"] == real["eligible"] == 400
    assert mu["moved"] == 100 and mu["rate"] == 0.25            # inside A5's 17.9-26.5 %
    agg = C.movement_counts([r[:4] for r in mu_pair_rows(bench)])
    assert (agg["eligible"], agg["moved"]) == (mu["eligible"], mu["moved"])   # one cohort, two views
    top, middle, bench_row = mu["tiers"]
    assert top["moved"] == 0 and top["rate"] == 0.0 and top["share_of_movers"] == 0.0
    assert bench_row["moved"] == 100 and round(bench_row["rate"], 3) == 0.752
    assert bench_row["share_of_movers"] == 1.0                   # every mover is a bench player
    real_shares = [t["share_of_movers"] for t in real["tiers"]]
    assert max(real_shares) - min(real_shares) < 0.15            # the real side is quality-neutral
    obs = observed(movement_tiers=[mu],
                   movement_pairs=[tier_pair(2023, 2024), tier_pair(2024, 2025), tier_pair(2025, 2026)])
    rep = C.compare_decisions(obs, shape_targets({"2025-2026": real}))
    assert _gate(rep, "A5").verdict == C.PASS                    # the aggregate is unchanged and in band
    shape = _gate(rep, "A5.shape")
    assert shape.verdict == C.REPORT_ONLY and "bench-heavy" in shape.detail
    assert rep.overall == C.PASS
    text = C.format_report(rep)
    assert "A5 by quality tier (report only)" in text
    assert "false pass" in text
    assert "| 2025-2026 | top |" in text and "The real yardstick, per tier" in text
    assert "bench-heavy" in text


def test_a5_tiers_keep_a_single_star_move_out_of_the_average():
    """One star moves: the aggregate reads 0.3 % and hides it, the top tier does not."""
    mu = C.movement_tier_shape(mu_pair_rows({PLAYERS[0]}))
    assert mu["moved"] == 1 and mu["rate"] == 0.0025
    top, middle, bench_row = mu["tiers"]
    assert top["moved"] == 1 and top["share_of_movers"] == 1.0
    assert middle["moved"] == 0 and bench_row["moved"] == 0
    assert "star-heavy" in C._shape_reading(0.5) and "in line" in C._shape_reading(0.02)
    assert "bench-heavy" in C._shape_reading(-0.15)
    assert "not measured" in C._shape_reading(None)


def test_a5_tiers_rank_only_drafted_players_and_report_the_rest():
    rows = [(r[0], r[1], r[2], r[3], r[4], r[5], None if r[0] in PLAYERS[:200] else r[6])
            for r in mu_pair_rows({PLAYERS[0]})]
    mu = C.movement_tier_shape(rows)
    assert mu["ranked"]["eligible"] == 200 and mu["unrated"]["eligible"] == 200
    assert mu["unrated"]["moved"] == 1                          # the star has no draft round
    roles = {row["label"]: row for row in mu["roles"]}
    assert set(roles) == {"starter", "rotation", "reserve"}
    assert roles["starter"]["eligible"] == 134 and roles["starter"]["moved"] == 1
    assert roles["reserve"]["moved"] == 0


def test_a5_tiers_without_ratings_are_report_only_and_change_no_verdict():
    """An older copy with no roster OVR cannot be ranked: the gate verdicts stay exactly as they were."""
    mu = C.movement_tier_shape(mu_pair_rows({PLAYERS[0]}, ovr=False))
    assert mu["tiers"] == [] and mu["unrated"]["eligible"] == 400
    obs = observed(movement_tiers=[mu],
                   movement_pairs=[tier_pair(2023, 2024), tier_pair(2024, 2025), tier_pair(2025, 2026)])
    rep = C.compare_decisions(obs, targets())
    assert _gate(rep, "A5").verdict == C.PASS
    shape = _gate(rep, "A5.shape")
    assert shape.verdict == C.REPORT_ONLY and "cannot be ranked" in shape.detail
    assert rep.overall == C.PASS


def test_a5_tiers_need_two_seasons():
    assert C.movement_tier_shape([(1, 2025, 1, 17, 80, "starter", 1)]) is None


def test_a5_tiers_f2_ranked_movers_and_f6_points_wording():
    """F2/F6: tier share divides by ranked movers only; report prints '±10 points' not '±10%'."""
    # Move 30 top, 10 middle, 10 bench, plus 50 unrated -> 50 ranked movers, 100 total movers
    ranked_movers = set(TOP[:30]) | set(MIDDLE[:10]) | set(BENCH[:10])
    even = set(TOP[:33]) | set(MIDDLE[:33]) | set(BENCH[:34])
    unrated_ids = set(PLAYERS[300:])
    rows = [(r[0], r[1], r[2], r[3], r[4], r[5], None if r[0] in unrated_ids else r[6])
            for r in mu_pair_rows(ranked_movers | set(PLAYERS[350:]))]
    mu = C.movement_tier_shape(rows)
    real = real_pair_tiers(even)["2025-2026"]
    assert mu["ranked"]["moved"] == 50 and mu["unrated"]["moved"] == 50
    # 30 / 50 ranked movers = 0.60 (not 30 / 100 = 0.30)
    assert mu["tiers"][0]["share_of_movers"] == 0.6
    assert abs(sum(t["share_of_movers"] for t in mu["tiers"]) - 1.0) < 1e-9
    rep = C.compare_decisions(
        observed(movement_tiers=[mu],
                 movement_pairs=[tier_pair(2023, 2024), tier_pair(2024, 2025), tier_pair(2025, 2026)]),
        shape_targets({"2025-2026": real}),
    )
    text = C.format_report(rep)
    assert "±10 points" in text and "±10%" not in text
    assert "tier.moved / ranked.moved" in text


def test_a5_tiers_f3_edge_cases_zero_small_and_empty_pairs():
    """F3: 0-mover ranked pairs say 'no movers', <20 ranked movers read as noise with count, empty pairs drop."""
    zero = C.movement_tier_shape(mu_pair_rows(set()))
    small = C.movement_tier_shape(mu_pair_rows(set(TOP[:5]), lo=2024, hi=2025))
    empty = C.movement_tier_shape([])
    assert empty is None
    empty_dict = {"from_season": 2026, "to_season": 2027, "pair": "2026-2027",
                  "eligible": 0, "moved": 0, "rate": None,
                  "ranked": {"label": "ranked", "eligible": 0, "moved": 0},
                  "tiers": [], "unrated": {"label": "unrated", "eligible": 0, "moved": 0}, "roles": []}
    real = real_pair_tiers(set(TOP[:33]) | set(MIDDLE[:33]) | set(BENCH[:34]))["2025-2026"]
    rep = C.compare_decisions(
        observed(movement_tiers=[small, zero, empty_dict],
                 movement_pairs=[tier_pair(2023, 2024), tier_pair(2024, 2025), tier_pair(2025, 2026)]),
        shape_targets({"2025-2026": real}),
    )
    shape = _gate(rep, "A5.shape")
    assert "no movers" in shape.detail
    assert "cannot be ranked" not in shape.detail
    assert "too few movers" in shape.detail and "star-heavy" not in shape.detail
    assert "2026-2027" not in shape.detail
    text = C.format_report(rep)
    assert "2026-2027" not in text
    assert "5/5 ranked movers" in text
    assert "0 of 400 ranked players moved" in text


def test_a5_tiers_f4_all_null_role_prints_not_measured_and_f5_overlap_note():
    """F4: all-NULL roles print 'role axis: not measured' instead of 'unrecorded 100%'.
    F5: boundary OVR ties emit an overlap note."""
    # Give players tied OVRs at the boundary (all 80) and NULL roles
    rows = [(r[0], r[1], r[2], r[3], 80, None, r[6]) for r in mu_pair_rows(set(TOP[:30]))]
    mu = C.movement_tier_shape(rows)
    real = real_pair_tiers(set(TOP[:33]) | set(MIDDLE[:33]) | set(BENCH[:34]))["2025-2026"]
    rep = C.compare_decisions(
        observed(movement_tiers=[mu],
                 movement_pairs=[tier_pair(2023, 2024), tier_pair(2024, 2025), tier_pair(2025, 2026)]),
        shape_targets({"2025-2026": real}),
    )
    assert rep.reference["movement_tiers"]["mu_roles_measured"] is False
    text = C.format_report(rep)
    assert "role axis: not measured" in text
    assert "| unrecorded |" not in text
    assert "adjacent tier OVR ranges can overlap at a cut boundary" in text


@pytest.mark.integration
def test_a5_reads_last_in_season_week_team_not_overwritten_player_seasons_in_postgres():
    """M-3321 / F1 on real Postgres, rolled back: an offseason load overwrites player_seasons(S).team_id
    with the post-FA team (or NULL) and writes week 24+ offseason depth charts. A5 and the tier table must
    read each player's last in-season week team (weeks 1-23), so an S-offseason signing counts in (S -> S+1),
    not in (S-1 -> S), and an (S-1)-offseason signing is not lost when ps(S-1).team_id is overwritten."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            teams = []
            for idx in range(3):
                cur.execute("INSERT INTO teams (name, abbreviation) VALUES (%s, %s) RETURNING id",
                            (f"Test Team {idx}X", f"T{idx}X"))
                teams.append(cur.fetchone()[0])
            team_a, team_b, team_c = teams

            def add_player(name, draft_round=1):
                cur.execute("INSERT INTO players (player_name, draft_round) VALUES (%s, %s) RETURNING id",
                            (name, draft_round))
                return cur.fetchone()[0]

            def add_season(pid, season, ps_team, games_played, ovr=85):
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position, overall_rating) "
                            "VALUES (%s, %s, %s, 'WR', %s)", (pid, season, ps_team, ovr))
                cur.execute("INSERT INTO season_stat_general (player_id, season, games_played) "
                            "VALUES (%s, %s, %s)", (pid, season, games_played))

            def add_dc(pid, season, week, team_id, source="MADDEN", slot="WR", depth=1):
                cur.execute("INSERT INTO depth_charts (team_id, season, week, position_slot, depth, player_id, source) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                            (team_id, season, week, slot, depth, pid, source))

            # Player 1: on team_a in 2041 and 2042 in-season, signs with team_b in 2042 offseason
            # (so ps(2042).team_id was overwritten to team_b, and week 24 chart has team_b).
            # Must NOT move in 2041->2042; MUST move in 2042->2043.
            p1 = add_player("Offseason S Mover")
            add_season(p1, 2041, team_a, 16, ovr=90)
            add_season(p1, 2042, team_b, 16, ovr=90)   # overwritten post-FA team!
            add_season(p1, 2043, team_b, 16, ovr=90)
            add_dc(p1, 2041, 18, team_a)
            add_dc(p1, 2042, 18, team_a)
            add_dc(p1, 2042, 24, team_b)               # offseason chart week 24 must be ignored
            add_dc(p1, 2043, 18, team_b)

            # Player 2: on team_a in 2041 in-season, became FA in 2041 offseason (ps(2041).team_id = NULL!),
            # then played for team_b in 2042 and stayed on team_b in 2043.
            # Must move in 2041->2042, NOT in 2042->2043.
            p2 = add_player("Hidden S-1 Mover")
            add_season(p2, 2041, None, 16, ovr=80)     # overwritten to NULL in 2041 offseason!
            add_season(p2, 2042, team_b, 16, ovr=80)
            add_season(p2, 2043, team_b, 16, ovr=80)
            add_dc(p2, 2041, 17, team_a)
            add_dc(p2, 2042, 17, team_b)
            add_dc(p2, 2043, 17, team_b)

            # Player 3: falls back to player_stats game when depth_charts has no entry; same-week JR > MADDEN
            p3 = add_player("Stats Fallback Mover")
            add_season(p3, 2041, team_c, 16, ovr=70)   # overwritten to team_c
            add_season(p3, 2042, team_c, 16, ovr=70)
            add_season(p3, 2043, team_c, 16, ovr=70)
            cur.execute("INSERT INTO games (season, week, home_team_id, away_team_id, status, game_type) "
                        "VALUES (2041, 18, %s, %s, 'COMPLETED', 'REGULAR_SEASON') RETURNING id",
                        (team_a, team_b))
            g_id = cur.fetchone()[0]
            cur.execute("INSERT INTO player_stats (game_id, player_name, player_id, team_id) "
                        "VALUES (%s, 'Stats Fallback Mover', %s, %s)", (g_id, p3, team_a))
            add_dc(p3, 2042, 18, team_a, source="MADDEN", depth=2)
            add_dc(p3, 2042, 18, team_c, source="JR", depth=2)        # JR beats MADDEN at same week 18
            add_dc(p3, 2043, 18, team_c, depth=2)

            # Player 4: no depth_charts or player_stats -> falls back to player_seasons.team_id (unrated)
            p4 = add_player("PS Fallback Stayer", draft_round=None)
            add_season(p4, 2041, team_a, 16, ovr=65)
            add_season(p4, 2042, team_a, 16, ovr=65)
            add_season(p4, 2043, team_b, 16, ovr=65)

            rows = [r for r in C.read_games_played(cur, [2041, 2042, 2043]) if r[0] in (p1, p2, p3, p4)]
            r_41_42 = [r for r in rows if r[1] in (2041, 2042)]
            r_42_43 = [r for r in rows if r[1] in (2042, 2043)]

            mv_41_42 = C.movement_counts([r[:4] for r in r_41_42])
            mv_42_43 = C.movement_counts([r[:4] for r in r_42_43])
            # 2041->2042: p1 stayed (team_a->team_a), p2 moved (team_a->team_b), p3 moved (team_a->team_c), p4 stayed
            assert (mv_41_42["eligible"], mv_41_42["moved"]) == (4, 2)
            # 2042->2043: p1 moved (team_a->team_b), p2 stayed, p3 stayed, p4 moved (team_a->team_b)
            assert (mv_42_43["eligible"], mv_42_43["moved"]) == (4, 2)

            sh_41_42 = C.movement_tier_shape(r_41_42)
            sh_42_43 = C.movement_tier_shape(r_42_43)
            assert (sh_41_42["eligible"], sh_41_42["moved"]) == (4, 2)
            assert [t["moved"] for t in sh_41_42["tiers"]] == [0, 1, 1]   # p1 (top) stayed; p2, p3 moved
            assert sh_41_42["unrated"]["moved"] == 0
            assert (sh_42_43["eligible"], sh_42_43["moved"]) == (4, 2)
            assert [t["moved"] for t in sh_42_43["tiers"]] == [1, 0, 0]   # p1 (top) moved in 42->43
            assert sh_42_43["unrated"]["moved"] == 1
        finally:
            conn.rollback()


# ------------------------------------------------------------------ FA-1 free-agency resolution (M-3349)

def test_fa1a_excludes_open_backlog_and_uses_prior_observation():
    offers = [
        (1, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 10, 2, "ACCEPTED", False),     # cross-team
        (2, 2026, "COMBINE", 3, "FREE_AGENT", 11, 3, "ACCEPTED", False),         # cross-team
        (3, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 12, 1, "ACCEPTED", False),     # same-team
        (4, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 13, 4, "ACCEPTED", False),     # had_no_team
        (5, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 14, 2, "REJECTED", False),
        (6, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 15, 2, "OPEN", False),         # OPEN must be excluded
        (7, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 16, 2, "OPEN", False),
        (8, 2026, "RESIGN", None, "RESIGN", 17, 1, "ACCEPTED", True),            # not FREE_AGENCY/FREE_AGENT
        (9, 2026, "REGULAR_WEEK", None, "FREE_AGENT", 18, 2, "ACCEPTED", False), # in-season -> FA-1c
    ]
    prior = {10: 1, 11: 1, 12: 1, 13: None}
    out = C.fa_acceptance_counts(offers, prior, 2026)
    assert out["decided"] == 5 and out["accepted"] == 4
    assert out["open_backlog"] == 2
    assert out["cross_team"] == 2 and out["same_team"] == 1 and out["had_no_team"] == 1
    assert out["cross_team_share"] == 0.5
    assert out["prior_team_cross_share"] == round(2 / 3, 4)
    # Without tick < 26 observations, cross-team shares stay None (cannot resolve prior teams)
    no_obs = C.fa_acceptance_counts(offers, {}, 2026)
    assert no_obs["cross_team_share"] is None and no_obs["no_obs"] == 4


def test_fa1b_uses_movement_tier_table_and_unmeasured_role_handling():
    # 6 drafted players (2 per OVR third) + 1 undrafted player, all observed at tick < 26
    cohort = [(i, 2026, 90 - i, None, 1) for i in range(6)] + [(99, 2026, 85, None, None)]
    prior = {i: 1 for i in range(6)}
    prior[99] = None
    offers = [
        (1, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 0, 2, "ACCEPTED", False),  # top moves
        (2, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 2, 1, "ACCEPTED", False),  # middle same-team -> NOT moved
        (3, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 4, 2, "ACCEPTED", False),  # bench moves
        (4, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 5, 2, "OPEN", False),      # OPEN excluded
        (5, 2026, "FREE_AGENCY", 1, "FREE_AGENT", 99, 3, "ACCEPTED", False), # unrated moves
    ]
    tbl = C.fa_tier_shape(cohort, offers, prior, 2026)
    assert tbl["eligible"] == 7 and tbl["moved"] == 3
    assert tbl["ranked"]["eligible"] == 6 and tbl["ranked"]["moved"] == 2
    assert [t["moved"] for t in tbl["tiers"]] == [1, 0, 1]
    assert [t["share_of_movers"] for t in tbl["tiers"]] == [0.5, 0.0, 0.5]
    assert tbl["unrated"]["moved"] == 1
    assert C.fa_tier_shape(cohort, offers, {}, 2026) is None

    real = real_pair_tiers(set(TOP[:33]) | set(MIDDLE[:33]) | set(BENCH[:34]))["2025-2026"]
    rep = C.compare_decisions(
        observed(fa_resolution={"acceptance": {2026: C.fa_acceptance_counts(offers, prior, 2026)},
                                "tiers": [tbl], "in_season": {}}),
        shape_targets({"2025-2026": real}),
    )
    assert _gate(rep, "FA-1b").verdict == C.REPORT_ONLY
    assert rep.reference["fa_resolution"]["mu_roles_measured"] is False
    text = C.format_report(rep)
    assert "FA-1b Signings by quality tier" in text
    assert "role axis: unmeasured" in text
    assert "| unrecorded |" not in text


def test_fa1c_in_season_signings_report_only_until_pfr_then_three_season_gate():
    obs_26 = (
        [(2026, t, 10, None if t < 5 else 2) for t in range(1, 19)]
        + [(2026, t, 11, None if t < 19 else 3) for t in range(1, 20)]
        + [(2026, t, 12, 4) for t in range(1, 20)]   # unchanged team -> 0
    )
    c26 = C.fa_in_season_counts(obs_26, 2026, completed_games=250)  # 500 team-games -> 2/500 = 0.0040
    assert c26["signings"] == 2 and c26["ticks_observed"] == 19
    assert c26["team_games"] == 500 and c26["per_team_game"] == 0.004

    in_season = {}
    for s in (2024, 2025, 2026):
        obs_s = obs_26 if s == 2026 else (
            [(s, t, 10, None if t < 5 else 2) for t in range(1, 19)]
            + [(s, t, 11, None if t < 10 else 3) for t in range(1, 19)]
        )
        entry = C.fa_in_season_counts(obs_s, s, completed_games=250)
        entry.update(season_facts(completed_games=260, regular_weeks_run=18))
        in_season[s] = entry

    # Without PFR cached targets: REPORT ONLY
    rep_no_pfr = C.compare_decisions(
        observed(fa_resolution={"acceptance": {}, "tiers": [], "in_season": in_season}),
        targets(),
    )
    assert _gate(rep_no_pfr, "FA-1c").verdict == C.REPORT_ONLY
    assert rep_no_pfr.overall == C.PASS

    # With PFR targets present: scored by _three_season_gate
    tg_pass = targets()
    tg_pass["in_season_signings"] = {"available": True, "rate": {"lo": 0.002, "median": 0.004, "hi": 0.006}}
    rep_pass = C.compare_decisions(
        observed(fa_resolution={"acceptance": {}, "tiers": [], "in_season": in_season}),
        tg_pass,
    )
    assert _gate(rep_pass, "FA-1c").verdict == C.PASS

    tg_fail = targets()
    tg_fail["in_season_signings"] = {"available": True, "rate": {"lo": 0.05, "median": 0.08, "hi": 0.12}}
    rep_fail = C.compare_decisions(
        observed(fa_resolution={"acceptance": {}, "tiers": [], "in_season": in_season}),
        tg_fail,
    )
    assert _gate(rep_fail, "FA-1c").verdict == C.FAIL


def test_fa1c_observations_transitions_and_insufficient_ticks_not_measured():
    # NULL -> team (+1), team -> NULL -> team (+1), absent after min_tick -> team (+1),
    # NULL -> team at Super Bowl tick 23 (+1), team -> other team trade (0),
    # unchanged team even with ACCEPTED offers (0), tick 24 offseason ignored.
    obs = [
        (2027, 1, 100, None), (2027, 5, 100, 5), (2027, 10, 100, None), (2027, 15, 100, 21),  # +2
        (2027, 8, 101, 2),                                                                     # absent -> team: +1
        (2027, 1, 102, 4), (2027, 6, 102, 7),                                                  # trade team->team: 0
        (2027, 1, 103, 9), (2027, 6, 103, 9),                                                  # unchanged: 0
        (2027, 22, 105, None), (2027, 23, 105, 9),                                             # SB tick 23: +1
        (2027, 24, 104, 9),                                                                    # tick 24 offseason ignored
    ]
    offers = [
        (1, 2027, "REGULAR_WEEK", None, "FREE_AGENT", 103, 9, "ACCEPTED", False, 6),
    ]
    c27 = C.fa_in_season_counts(obs, 2027, completed_games=285, offers=offers)
    assert c27["signings"] == 4
    assert c27["null_to_team"] == 3 and c27["absent_to_team"] == 1
    assert c27["ticks_observed"] == 8
    assert c27["max_tick"] == 23
    assert c27["per_team_game"] == round(4 / 570, 4)

    # Fast-season / partial observation DB (< 17 in-season ticks): NOT MEASURED
    partial = C.fa_in_season_counts([(2027, 1, 100, 1), (2027, 22, 100, 1)], 2027, completed_games=285)
    assert partial["ticks_observed"] == 2
    partial.update(season_facts(completed_games=285, regular_weeks_run=18))

    tg = targets()
    tg["in_season_signings"] = {"available": True, "rate": {"lo": 0.02, "median": 0.04, "hi": 0.06}}
    rep = C.compare_decisions(
        observed(fa_resolution={"acceptance": {}, "tiers": [], "in_season": {2027: partial}}),
        tg,
    )
    gate = _gate(rep, "FA-1c")
    assert gate.verdict == C.NOT_MEASURED
    assert gate.observed == "—"
    assert "in-season roster observation ticks" in gate.detail
    assert "2 of 23 ticks" in gate.detail
    assert "of 18 ticks" not in gate.detail

    rep_no_pfr = C.compare_decisions(
        observed(fa_resolution={"acceptance": {}, "tiers": [], "in_season": {2027: partial}}),
        targets(),
    )
    gate_no_pfr = _gate(rep_no_pfr, "FA-1c")
    assert gate_no_pfr.verdict == C.REPORT_ONLY
    assert gate_no_pfr.observed == "—"
    assert "NOT MEASURED" in C.format_report(rep_no_pfr)


def test_fa1c_excludes_practice_squad_moves_and_missing_start_or_large_gap_n2():
    # JR M-3396 & M-3411 rulings: PS additions (NULL->PS, absent->PS), same-team PS promotions,
    # cross-team PS->PS, and Roster->other Roster trades stay excluded; NULL->Roster and cross-team
    # PS->other Roster poaches count.
    obs = [
        (2028, 1, 1, None, None), (2028, 2, 1, 10, False), (2028, 3, 1, 10, True),     # NULL->PS->Roster same team: 0
        (2028, 1, 2, 11, False), (2028, 2, 2, 12, True),                               # PS->other Roster poach: +1 (M-3411)
        (2028, 2, 3, 13, False),                                                       # absent->PS: 0
        (2028, 1, 4, None, None), (2028, 2, 4, 14, True),                              # NULL->Roster: +1
        (2028, 1, 5, 15, False), (2028, 2, 5, None, None), (2028, 3, 5, 16, True),     # PS->NULL->Roster: +1
        (2028, 1, 6, 17, False), (2028, 2, 6, 18, False),                              # PS->other PS: 0
        (2028, 1, 7, 19, True),  (2028, 2, 7, 20, True),                               # Roster->other Roster trade: 0
    ]
    res = C.fa_in_season_counts(obs, 2028, completed_games=272)
    assert res["signings"] == 3
    assert res["ps_poaches"] == 1
    assert res["ps_excluded"] == 2

    # N2: season missing weeks 1-4 (ticks 5..23 = 19 ticks >= 17, but starts at tick 5 > 2) -> NOT MEASURED
    late_start_obs = [(2026, t, 50, None if t < 10 else 1, t >= 10) for t in range(5, 24)]
    late_entry = C.fa_in_season_counts(late_start_obs, 2026, completed_games=272)
    late_entry.update(season_facts(completed_games=272, regular_weeks_run=18))
    assert late_entry["ticks_observed"] == 19 and late_entry["min_tick"] == 5

    # N2: season with large interior tick gap ([1, 2, 9..23] = 17 ticks, max_gap = 7 > 2) -> NOT MEASURED
    gapped_obs = [(2027, t, 50, None if t < 12 else 1, t >= 12) for t in [1, 2] + list(range(9, 24))]
    gapped_entry = C.fa_in_season_counts(gapped_obs, 2027, completed_games=272)
    gapped_entry.update(season_facts(completed_games=272, regular_weeks_run=18))
    assert gapped_entry["ticks_observed"] == 17 and gapped_entry["max_gap"] == 7

    # M-3403 LOW-2: ticks 1..18 with playoff games in denominator (285 games > 272) -> NOT MEASURED ("ends at tick 18")
    early_end_obs = [(2028, t, 50, None if t < 10 else 1, t >= 10) for t in range(1, 19)]
    early_end_playoff = C.fa_in_season_counts(early_end_obs, 2028, completed_games=285)
    early_end_playoff.update(season_facts(completed_games=285, regular_weeks_run=18))

    tg = targets()
    tg["in_season_signings"] = {"available": True, "rate": {"lo": 0.001, "median": 0.002, "hi": 0.005}}
    rep = C.compare_decisions(
        observed(fa_resolution={
            "acceptance": {}, "tiers": [],
            "in_season": {2026: late_entry, 2027: gapped_entry, 2028: early_end_playoff},
        }),
        tg,
    )
    gate = _gate(rep, "FA-1c")
    assert gate.verdict == C.NOT_MEASURED
    assert "starts at tick 5 > 2" in gate.detail
    assert "max tick gap 7 > 2" in gate.detail
    assert "ends at tick 18 < 22" in gate.detail

    # Regular-season-only (272 games) ending at tick 18, and playoff (285 games) ending at tick 22 both measure
    reg_only = C.fa_in_season_counts(early_end_obs, 2028, completed_games=272)
    reg_only.update(season_facts(completed_games=272, regular_weeks_run=18))
    assert C._fa1c_unmeasured_reason(reg_only) is None

    playoff_ok_obs = [(2027, t, 50, None if t < 10 else 1, t >= 10) for t in range(1, 23)]
    playoff_ok = C.fa_in_season_counts(playoff_ok_obs, 2027, completed_games=285)
    playoff_ok.update(season_facts(completed_games=285, regular_weeks_run=18))
    assert C._fa1c_unmeasured_reason(playoff_ok) is None


def test_fa1c_counts_within_tick_waiver_claims_and_nit_e_mid_playoffs():
    # M-3429: within-tick waiver claim (obs[5]=True) counts in signings/waiver_claims;
    # active->active trade (obs[5]=False) stays 0; PS->active poach does not double-count.
    obs = [
        (2026, 1, 1, 10, True, False), (2026, 2, 1, 11, True, True),    # waiver claim: +1
        (2026, 1, 2, 12, True, False), (2026, 2, 2, 13, True, False),   # trade: 0
        (2026, 1, 3, 14, False, False), (2026, 2, 3, 15, True, True),   # PS poach (counts once as ps_poach)
        (2026, 1, 4, 16, True, False), (2026, 2, 4, 17, False, True),   # signed to PS after release -> excluded: 0
    ]
    res = C.fa_in_season_counts(obs, 2026, completed_games=285)
    assert res["waiver_claims"] == 1
    assert res["ps_poaches"] == 1
    assert res["signings"] == 2

    # M-3420 NIT-E: mid-playoff season observed through its last played game tick is measured
    wc_obs = [(2027, t, 1, 1, True) for t in range(1, 20)]
    assert C._fa1c_unmeasured_reason(C.fa_in_season_counts(wc_obs, 2027, 278)) is None
    div_obs = [(2027, t, 1, 1, True) for t in range(1, 21)]
    assert C._fa1c_unmeasured_reason(C.fa_in_season_counts(div_obs, 2027, 282)) is None
    conf_obs = [(2027, t, 1, 1, True) for t in range(1, 22) if t != 20]
    assert C._fa1c_unmeasured_reason(C.fa_in_season_counts(conf_obs, 2027, 284)) is None
    # Observation stopping before the played playoff round stays NOT MEASURED
    wc_short = C.fa_in_season_counts([(2027, t, 1, 1, True) for t in range(1, 18)], 2027, 278)
    assert C._fa1c_unmeasured_reason(wc_short) == "ends at tick 17 < 18"
    # Explicit DB last_game_week overrides game-count inference
    explicit = C.fa_in_season_counts(wc_obs, 2027, 278)
    explicit["last_game_week"] = 21
    assert C._fa1c_unmeasured_reason(explicit) == "ends at tick 19 < 20"


@pytest.mark.integration
def test_fa1_reads_offers_and_tick_lt_26_observations_in_postgres():
    """Real Postgres, rolled back: FA-1a/b read status <> 'OPEN' and tick < 26 observations (ignoring tick 26
    post-FA observations and overwritten player_seasons.team_id); FA-1c reads ticks 1–22 NULL->team moves."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            teams = []
            for idx in range(3):
                cur.execute("INSERT INTO teams (name, abbreviation) VALUES (%s, %s) RETURNING id",
                            (f"FA1 Team {idx}", f"F{idx}T"))
                teams.append(cur.fetchone()[0])
            t_old, t_new, t_other = teams

            pids = []
            for i in range(5):
                cur.execute("INSERT INTO players (player_name, draft_round) VALUES (%s, %s) RETURNING id",
                            (f"FA1 Player {i}", 1 if i < 3 else None))
                pid = cur.fetchone()[0]
                pids.append(pid)
                # Overwrite player_seasons.team_id with t_new (the post-FA team!) and NULL role
                cur.execute("INSERT INTO player_seasons (player_id, season, team_id, position, overall_rating, role) "
                            "VALUES (%s, 2045, %s, 'WR', %s, NULL)", (pid, t_new, 90 - i * 10))
            p_cross, p_same, p_free, p_unrated, p_obs_only = pids

            # tick 25 (< 26) holds the true pre-FA teams; tick 26 already holds post-FA teams and must be ignored.
            # ticks 4..5 test all three M2 real-PG scenarios for FA-1c.
            obs_rows = [
                (999, 2045, 25, 1, p_cross, t_old, "SAVE"),
                (999, 2045, 25, 1, p_same, t_new, "SAVE"),
                (999, 2045, 25, 1, p_free, None, "SAVE"),
                (999, 2045, 25, 1, p_unrated, t_old, "SAVE"),
                (999, 2045, 26, 1, p_cross, t_new, "SAVE"),      # must be ignored by tick < 26!
                # In-season ticks 4 -> 5:
                (999, 2045, 4, 1, p_free, None, "SAVE"),          # Case 1: 2 ACCEPTED offers + NULL->team -> 1
                (999, 2045, 5, 1, p_free, t_new, "SAVE"),
                (999, 2045, 4, 1, p_same, t_new, "SAVE"),         # Case 2: 1 ACCEPTED offer, unchanged obs -> 0
                (999, 2045, 5, 1, p_same, t_new, "SAVE"),
                (999, 2045, 4, 1, p_obs_only, None, "SAVE"),      # Case 3: obs-only NULL->team, 0 offers -> 1
                (999, 2045, 5, 1, p_obs_only, t_other, "SAVE"),
            ]
            for row in obs_rows:
                cur.execute("INSERT INTO relationship_roster_observations "
                            "(league_id, season, tick, stop, player_id, team_id, source) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s)", row)

            offer_rows = [
                (2045, "FREE_AGENCY", 1, "FREE_AGENT", p_cross, t_new, False, 3, 3000, 1000, 2000, "ACCEPTED", "s1", None),
                (2045, "FREE_AGENCY", 1, "FREE_AGENT", p_same, t_new, False, 2, 2000, 500, 1000, "ACCEPTED", "s2", None),
                (2045, "FREE_AGENCY", 1, "FREE_AGENT", p_free, t_other, False, 1, 1000, 0, 0, "ACCEPTED", "s3", None),
                (2045, "FREE_AGENCY", 1, "FREE_AGENT", p_unrated, t_other, False, 1, 1000, 0, 0, "OPEN", "s4", None),
                (2045, "REGULAR_WEEK", None, "FREE_AGENT", p_free, t_other, False, 1, 1000, 0, 0, "ACCEPTED", "s5", 5),
                (2045, "REGULAR_WEEK", None, "FREE_AGENT", p_free, t_new, False, 1, 1000, 0, 0, "ACCEPTED", "s6", 5),
                (2045, "REGULAR_WEEK", None, "FREE_AGENT", p_same, t_new, False, 1, 1000, 0, 0, "ACCEPTED", "s7", 5),
            ]
            for row in offer_rows:
                cur.execute("INSERT INTO contract_offers "
                            "(season, stage, wave, kind, player_id, team_id, from_user, years, total_value, "
                            "bonus, guaranteed, status, seed, week) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", row)

            offers = C.read_fa_offers(cur, [2045])
            priors = C.read_fa_prior_teams(cur, [2045])
            cohort = C.read_fa_cohort(cur, [2045])
            in_obs = C.read_fa_in_season_observations(cur, [2045])

            acc = C.fa_acceptance_counts(offers, priors[2045], 2045)
            assert acc["decided"] == 3 and acc["accepted"] == 3 and acc["open_backlog"] == 1
            assert acc["cross_team"] == 1 and acc["same_team"] == 1 and acc["had_no_team"] == 1
            assert acc["cross_team_share"] == round(1 / 3, 4)

            tiers = C.fa_tier_shape([r for r in cohort if r[0] in pids[:4]], offers, priors[2045], 2045)
            assert tiers["eligible"] == 4 and tiers["moved"] == 2      # p_cross + p_free moved; p_same stayed
            assert tiers["ranked"]["eligible"] == 3 and tiers["ranked"]["moved"] == 2

            # Case 1, Case 2, Case 3 individually and combined
            assert C.fa_in_season_counts([r for r in in_obs if r[2] == p_free], 2045, 10)["signings"] == 1
            assert C.fa_in_season_counts([r for r in in_obs if r[2] == p_same], 2045, 10)["signings"] == 0
            assert C.fa_in_season_counts([r for r in in_obs if r[2] == p_obs_only], 2045, 10)["signings"] == 1
            in_s = C.fa_in_season_counts(in_obs, 2045, completed_games=10, offers=offers)
            assert in_s["signings"] == 2 and in_s["per_team_game"] == 0.1
        finally:
            conn.rollback()


@pytest.mark.integration
def test_fa1c_excludes_practice_squad_via_contracts_and_includes_tick_23_in_postgres():
    """Real Postgres, rolled back: when captures + player_contracts exist for a season's ticks,
    read_fa_in_season_observations distinguishes active Roster (contract present) from PracticeSquad
    (no contract), excluding NULL -> PracticeSquad and same-team promotion while counting NULL -> Roster
    (including Super Bowl tick 23) and cross-team PS poaches."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("INSERT INTO teams (name, abbreviation) VALUES ('PS Test Team', 'PST') RETURNING id")
            tid = cur.fetchone()[0]
            cur.execute("INSERT INTO teams (name, abbreviation) VALUES ('PS Other Team', 'PSO') RETURNING id")
            tid2 = cur.fetchone()[0]

            pids = []
            for i in range(5):
                cur.execute("INSERT INTO players (player_name) VALUES (%s) RETURNING id", (f"PSFA Player {i}",))
                pids.append(cur.fetchone()[0])
            p_roster, p_ps, p_promo, p_sb, p_poach = pids

            caps = {}
            for key, week in [(4, 4), (5, 5), (21, 21), ("pb", None), (23, 23)]:
                cur.execute("INSERT INTO captures (folder, mode, season, week, status) "
                            "VALUES (%s, 'save', 2046, %s, 'loaded') RETURNING id",
                            (f"fa1c_test_{key}", week))
                caps[key] = cur.fetchone()[0]

            # Active/superseded contracts exist at each capture; p_ps has NO contract at tick 5 (PracticeSquad).
            # p_promo is on PS at tick 4 (no contract) and promoted to Roster at tick 5 (contract).
            # p_poach is on tid2's PS at tick 4 (no contract) and poached to tid's active Roster at tick 5 (contract).
            # p_sb signs to active Roster at Super Bowl tick 23 (after Pro Bowl tick 22).
            cur.execute("INSERT INTO players (player_name) VALUES ('PSFA Anchor') RETURNING id")
            p_anchor = cur.fetchone()[0]
            contract_rows = [
                (p_anchor, tid, 2046, 1, 1, 1000000, 0, 0, 0, False, "SUPERSEDED", "SCAN", caps[4]),
                (p_anchor, tid, 2046, 1, 1, 1000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[5]),
                (p_roster, tid, 2046, 1, 1, 1000000, 0, 0, 0, False, "SUPERSEDED", "SCAN", caps[5]),
                (p_promo, tid, 2046, 1, 1, 1000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[5]),
                (p_poach, tid, 2046, 1, 1, 1000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[5]),
                (p_roster, tid, 2046, 1, 1, 1000000, 0, 0, 0, False, "SUPERSEDED", "SCAN", caps[21]),
                (p_roster, tid, 2046, 1, 1, 1000000, 0, 0, 0, False, "SUPERSEDED", "SCAN", caps["pb"]),
                (p_roster, tid, 2046, 1, 1, 1000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[23]),
                (p_sb, tid, 2046, 1, 1, 1000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[23]),
            ]

            for row in contract_rows:
                cur.execute(
                    "INSERT INTO player_contracts "
                    "(player_id, team_id, season, length, years_remaining, total_value, bonus, "
                    "cut_savings, cut_penalty, no_trade_clause, status, source, capture_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    row,
                )

            obs_rows = [
                (999, 2046, 4, 1, p_anchor, tid, "SAVE"),
                (999, 2046, 5, 1, p_anchor, tid, "SAVE"),
                (999, 2046, 4, 1, p_roster, None, "SAVE"),
                (999, 2046, 5, 1, p_roster, tid, "SAVE"),   # NULL -> Roster (+1)
                (999, 2046, 4, 1, p_ps, None, "SAVE"),
                (999, 2046, 5, 1, p_ps, tid, "SAVE"),       # NULL -> PracticeSquad (excluded)
                (999, 2046, 4, 1, p_promo, tid, "SAVE"),
                (999, 2046, 5, 1, p_promo, tid, "SAVE"),    # PS -> Roster same team (excluded)
                (999, 2046, 4, 1, p_poach, tid2, "SAVE"),
                (999, 2046, 5, 1, p_poach, tid, "SAVE"),    # PS (tid2) -> Roster (tid) poach (+1)
                (999, 2046, 22, 1, p_sb, None, "SAVE"),
                (999, 2046, 23, 1, p_sb, tid, "SAVE"),      # Pro Bowl -> Super Bowl NULL -> Roster (+1)
            ]
            for row in obs_rows:
                cur.execute("INSERT INTO relationship_roster_observations "
                            "(league_id, season, tick, stop, player_id, team_id, source) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s)", row)

            in_obs = C.read_fa_in_season_observations(cur, [2046])
            res = C.fa_in_season_counts(in_obs, 2046, completed_games=10)
            assert res["signings"] == 3
            assert res["ps_poaches"] == 1
            assert res["ps_excluded"] == 1
        finally:
            conn.rollback()


@pytest.mark.integration
def test_fa1c_load_contracts_ps_exclusion_and_pro_bowl_tick_22_in_postgres():
    """M-3403 LOW-3 in real Postgres, rolled back: exercises pipeline.load_save.load_contracts on a
    snapshot with a Signed player (with contract length) and a PracticeSquad player (no length), plus
    a team-held row at Pro Bowl tick 22 (week IS NULL capture between week 21 and week 23)."""
    import psycopg
    from pipeline import load_save

    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            cur.execute("INSERT INTO teams (name, abbreviation) VALUES ('LC Team', 'LCT') RETURNING id")
            tid = cur.fetchone()[0]

            pids = []
            for idx in range(3):
                cur.execute(
                    "INSERT INTO players (player_name, madden_pgid) VALUES (%s, %s) RETURNING id",
                    (f"LC Player {idx}", 990000 + idx),
                )
                pids.append(cur.fetchone()[0])
            p_signed, p_ps, p_pb = pids
            players_map = {
                990000: (p_signed, tid, "WR", 75),
                990001: (p_ps, tid, "RB", 68),
                990002: (p_pb, tid, "QB", 88),
            }

            caps = {}
            for key, week in [(4, 4), (5, 5), (21, 21), ("pb", None), (23, 23)]:
                cur.execute(
                    "INSERT INTO captures (folder, mode, season, week, status) "
                    "VALUES (%s, 'save', 2047, %s, 'loaded') RETURNING id",
                    (f"fa1c_lc_{key}", week),
                )
                caps[key] = cur.fetchone()[0]

            def _snap(entries):
                return {"players": entries}

            def _signed_entry(pgid):
                return {
                    "pgid": pgid,
                    "cap_salary": 100,
                    "contract": {"length": 1, "current_year": 0, "salary_by_year": [100], "bonus_by_year": [0]},
                }

            def _ps_entry(pgid):
                return {"pgid": pgid, "cap_salary": 0, "contract": {"length": 0}}

            # Week 5 capture: p_signed gets a SCAN contract; p_ps has length=0 so load_contracts skips it.
            load_save.load_contracts(
                cur,
                _snap([_signed_entry(990000), _ps_entry(990001)]),
                2047,
                players_map,
                {},
                capture_id=caps[5],
            )
            # Pro Bowl capture (week IS NULL): p_pb is on team with an active SCAN contract.
            load_save.load_contracts(
                cur,
                _snap([_signed_entry(990002)]),
                2047,
                players_map,
                {},
                capture_id=caps["pb"],
            )

            obs_rows = [
                (999, 2047, 4, 1, p_signed, None, "SAVE"),
                (999, 2047, 5, 1, p_signed, tid, "SAVE"),   # FA -> Signed: +1
                (999, 2047, 4, 1, p_ps, None, "SAVE"),
                (999, 2047, 5, 1, p_ps, tid, "SAVE"),       # FA -> PS (no SCAN contract): 0, ps_excluded=1
                (999, 2047, 4, 1, p_pb, tid, "SAVE"),       # on team from min_tick=4 (held, not absent_to_team)
                (999, 2047, 21, 1, p_pb, tid, "SAVE"),
                (999, 2047, 22, 1, p_pb, tid, "SAVE"),      # Pro Bowl team-held row resolves via caps["pb"]
            ]
            for row in obs_rows:
                cur.execute(
                    "INSERT INTO relationship_roster_observations "
                    "(league_id, season, tick, stop, player_id, team_id, source) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    row,
                )

            in_obs = C.read_fa_in_season_observations(cur, [2047])
            by_tick_pid = {(r[1], r[2]): (r[3], r[4]) for r in in_obs}
            assert by_tick_pid[(5, p_signed)] == (tid, True)
            assert by_tick_pid[(5, p_ps)] == (tid, False)
            assert by_tick_pid[(22, p_pb)] == (tid, True)

            res = C.fa_in_season_counts(in_obs, 2047, completed_games=10)
            assert res["signings"] == 1
            assert res["null_to_team"] == 1
            assert res["absent_to_team"] == 0
            assert res["ps_excluded"] == 1
        finally:
            conn.rollback()


@pytest.mark.integration
def test_fa1c_counts_within_tick_waiver_claims_and_excludes_trades_in_postgres():
    """M-3429 on real Postgres, rolled back: within-tick active->active transitions count when
    backed by awarded waiver_claims, a RELEASED contract row on the old team, player_seasons.released_week,
    or a WRITTEN league_office_runs release, while trades (TRADED contract / transaction / proposal) stay 0."""
    import psycopg
    dsn = _scratch_dsn()
    with psycopg.connect(dsn) as conn:
        cur = conn.cursor()
        try:
            teams = []
            for idx in range(3):
                cur.execute("INSERT INTO teams (name, abbreviation) VALUES (%s, %s) RETURNING id",
                            (f"WC Team {idx}", f"W{idx}T"))
                teams.append(cur.fetchone()[0])
            t_a, t_b, t_c = teams

            pids = []
            pgids = []
            for idx in range(6):
                pgid = 995000 + idx
                cur.execute(
                    "INSERT INTO players (player_name, madden_pgid) VALUES (%s, %s) RETURNING id",
                    (f"WC Player {idx}", pgid),
                )
                pids.append(cur.fetchone()[0])
                pgids.append(pgid)
            p_wc, p_rel_c, p_rel_w, p_lor, p_trade, p_rel_then_trade = pids

            caps = {}
            for wk in (4, 5, 7, 8):
                cur.execute(
                    "INSERT INTO captures (folder, mode, season, week, status) "
                    "VALUES (%s, 'save', 2048, %s, 'loaded') RETURNING id",
                    (f"fa1c_wc_{wk}", wk),
                )
                caps[wk] = cur.fetchone()[0]

            # All 6 players hold active contracts at both tick 4 and tick 5 (and p_rel_then_trade at 7->8).
            contract_rows = [
                (p_wc, t_a, 2048, 1, 1, 1000000, 0, 0, 0, False, "SUPERSEDED", "SCAN", caps[4]),
                (p_wc, t_b, 2048, 1, 1, 1000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[5]),
                (p_rel_c, t_a, 2048, 1, 1, 1000000, 0, 0, 0, False, "RELEASED", "SCAN", caps[4]),
                (p_rel_c, t_b, 2048, 1, 1, 1000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[5]),
                (p_rel_w, t_a, 2048, 1, 1, 1000000, 0, 0, 0, False, "SUPERSEDED", "SCAN", caps[4]),
                (p_rel_w, t_b, 2048, 1, 1, 1000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[5]),
                (p_lor, t_a, 2048, 1, 1, 1000000, 0, 0, 0, False, "SUPERSEDED", "SCAN", caps[4]),
                (p_lor, t_b, 2048, 1, 1, 1000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[5]),
                (p_trade, t_a, 2048, 2, 2, 5000000, 500000, 0, 0, False, "TRADED", "SCAN", caps[4]),
                (p_trade, t_b, 2048, 2, 2, 5000000, 500000, 0, 0, False, "ACTIVE", "SCAN", caps[5]),
                # Released earlier by t_c (week 2), then later traded t_a -> t_b (week 7->8): trade wins!
                (p_rel_then_trade, t_c, 2048, 1, 1, 1000000, 0, 0, 0, False, "RELEASED", "SCAN", None),
                (p_rel_then_trade, t_a, 2048, 2, 2, 4000000, 0, 0, 0, False, "TRADED", "SCAN", caps[7]),
                (p_rel_then_trade, t_b, 2048, 2, 2, 4000000, 0, 0, 0, False, "ACTIVE", "SCAN", caps[8]),
            ]
            for row in contract_rows:
                cur.execute(
                    "INSERT INTO player_contracts "
                    "(player_id, team_id, season, length, years_remaining, total_value, bonus, "
                    "cut_savings, cut_penalty, no_trade_clause, status, source, capture_id) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    row,
                )

            cur.execute(
                "INSERT INTO waiver_claims (season, week, player_id, team_id, priority, awarded) "
                "VALUES (2048, 5, %s, %s, 1, TRUE)",
                (p_wc, t_b),
            )
            cur.execute(
                "INSERT INTO player_seasons (player_id, season, team_id, position, released_week) "
                "VALUES (%s, 2048, %s, 'WR', 4)",
                (p_rel_w, t_b),
            )
            cur.execute(
                "INSERT INTO league_office_runs (season, week, stage, save_name, status, edits) "
                "VALUES (2048, 4, 'REGULAR_WEEK', 'CAREER-TEST', 'WRITTEN', %s::jsonb)",
                (f'{{"release": [{pgids[3]}]}}',),
            )
            cur.execute(
                "INSERT INTO games (season, week, home_team_id, away_team_id, status) "
                "VALUES (2048, 19, %s, %s, 'COMPLETED')",
                (t_a, t_b),
            )

            obs_rows = [
                (999, 2048, 4, 1, p_wc, t_a, "SAVE"),
                (999, 2048, 5, 1, p_wc, t_b, "SAVE"),
                (999, 2048, 4, 1, p_rel_c, t_a, "SAVE"),
                (999, 2048, 5, 1, p_rel_c, t_b, "SAVE"),
                (999, 2048, 4, 1, p_rel_w, t_a, "SAVE"),
                (999, 2048, 5, 1, p_rel_w, t_b, "SAVE"),
                (999, 2048, 4, 1, p_lor, t_a, "SAVE"),
                (999, 2048, 5, 1, p_lor, t_b, "SAVE"),
                (999, 2048, 4, 1, p_trade, t_a, "SAVE"),
                (999, 2048, 5, 1, p_trade, t_b, "SAVE"),
                (999, 2048, 4, 1, p_rel_then_trade, t_a, "SAVE"),
                (999, 2048, 7, 1, p_rel_then_trade, t_a, "SAVE"),
                (999, 2048, 8, 1, p_rel_then_trade, t_b, "SAVE"),
            ]
            for row in obs_rows:
                cur.execute(
                    "INSERT INTO relationship_roster_observations "
                    "(league_id, season, tick, stop, player_id, team_id, source) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    row,
                )

            in_obs = C.read_fa_in_season_observations(cur, [2048])
            assert C.fa_in_season_counts([r for r in in_obs if r[2] == p_wc], 2048, 10)["waiver_claims"] == 1
            assert C.fa_in_season_counts([r for r in in_obs if r[2] == p_rel_c], 2048, 10)["waiver_claims"] == 1
            assert C.fa_in_season_counts([r for r in in_obs if r[2] == p_rel_w], 2048, 10)["waiver_claims"] == 1
            assert C.fa_in_season_counts([r for r in in_obs if r[2] == p_lor], 2048, 10)["waiver_claims"] == 1
            assert C.fa_in_season_counts([r for r in in_obs if r[2] == p_trade], 2048, 10)["waiver_claims"] == 0
            assert C.fa_in_season_counts([r for r in in_obs if r[2] == p_rel_then_trade], 2048, 10)["waiver_claims"] == 0

            res = C.fa_in_season_counts(in_obs, 2048, completed_games=10)
            assert res["waiver_claims"] == 4
            assert res["signings"] == 4
            assert C.read_fa_last_game_weeks(cur, [2048]) == {2048: 19}
        finally:
            conn.rollback()


# ------------------------------------------------------------------ A7 meaningful-usage companion (M-5047)

def test_rookie_usage_companion_metrics():
    """The companion reads the A7 cohort only (linemen/unknown excluded) and computes the Mu-side metrics."""
    rows = [
        (1, 2026, "1", "WR", 16), (2, 2026, "1", "QB", 14), (3, 2026, "2", "CB", 17),
        (4, 2026, "3", "HB", 8), (5, 2026, "4", "TE", 17), (6, 2026, "5", "DT", 0),
        (7, 2026, "1", "OL", 17), (8, 2026, "2", "LS", 5),       # excluded from the A7 cohort
    ]
    snaps = {
        (1, 2026): {"downs": 200, "games_started": 1, "meaningful_games": 12, "pg_games": 16},
        (2, 2026): {"downs": 80, "games_started": 0, "meaningful_games": 10, "pg_games": 14},
        (3, 2026): {"downs": 40, "games_started": 0, "meaningful_games": 3, "pg_games": 17},
        (4, 2026): {"downs": 120, "games_started": 0, "meaningful_games": 8, "pg_games": 8},
        (5, 2026): {"downs": 600, "games_started": 16, "meaningful_games": 15, "pg_games": 17},
        (6, 2026): {"downs": 0, "games_started": 0, "meaningful_games": 0, "pg_games": 0},
        (7, 2026): {"downs": 700, "games_started": 17, "meaningful_games": 17, "pg_games": 17},
    }
    out = C.rookie_usage_companion(rows, snaps)
    assert out["n"] == 6 and out["n_with_games"] == 5
    assert out["games_threshold"] == 10 and out["low_downs_cutoff"] == 100
    assert out["meaningful_games_mean"] == 8.0
    assert out["share_meaningful_8plus"] == pytest.approx(4 / 6, abs=1e-3)
    assert out["share_meaningful_12plus"] == pytest.approx(2 / 6, abs=1e-3)
    assert out["mean_downs_per_game"] == pytest.approx(14.17, abs=0.01)
    assert out["mean_games_started"] == pytest.approx(17 / 6, abs=0.01)
    assert out["share_started"] == pytest.approx(2 / 6, abs=1e-3)
    assert out["share_started_8plus"] == pytest.approx(1 / 6, abs=1e-3)
    assert out["games_12plus_n"] == 4 and out["games_12plus_under_100_downs_n"] == 2
    assert out["share_12plus_under_100_downs"] == pytest.approx(2 / 4, abs=1e-3)


def test_a7_companion_rows_are_report_only_and_leave_verdicts_untouched():
    """Companion rows are REPORT ONLY, carry no real target band, and leave every existing gate byte-identical."""
    base_obs = observed()
    base = C.compare_decisions(base_obs, targets())
    comp = C.rookie_usage_companion(
        [(1, 2026, "1", "WR", 16), (2, 2026, "1", "QB", 14), (3, 2026, "2", "CB", 17),
         (4, 2026, "3", "HB", 8), (5, 2026, "4", "TE", 17), (6, 2026, "5", "DT", 0)],
        {(1, 2026): {"downs": 200, "games_started": 1, "meaningful_games": 12, "pg_games": 16},
         (2, 2026): {"downs": 80, "games_started": 0, "meaningful_games": 10, "pg_games": 14},
         (3, 2026): {"downs": 40, "games_started": 0, "meaningful_games": 3, "pg_games": 17},
         (4, 2026): {"downs": 120, "games_started": 0, "meaningful_games": 8, "pg_games": 8},
         (5, 2026): {"downs": 600, "games_started": 16, "meaningful_games": 15, "pg_games": 17},
         (6, 2026): {"downs": 0, "games_started": 0, "meaningful_games": 0, "pg_games": 0}})
    obs = observed(rookie_usage_companion=comp)
    rep = C.compare_decisions(obs, targets())
    assert rep.overall == base.overall == C.PASS
    assert [g.as_dict() for g in rep.gates[:len(base.gates)]] == [g.as_dict() for g in base.gates]
    companion = rep.gates[len(base.gates):]
    assert [g.code for g in companion] == [
        "A7.meaningful_games", "A7.games_started", "A7.mean_downs_per_game",
        "A7.share_12plus_under_100_downs"]
    for g in companion:
        assert g.verdict == C.REPORT_ONLY
        assert "reference only" in g.target and "real baseline" in g.target
        assert "±" not in g.target
    assert rep.counts()[C.PASS] == base.counts()[C.PASS]
    by_code = {g.code: g for g in companion}
    assert by_code["A7.meaningful_games"].observed == "8+ 66.7% · 12+ 33.3% · mean 8.00 (n=6)"
    assert by_code["A7.games_started"].observed == "mean 2.83 · started 33.3% · 8+ starts 16.7% (n=6)"
    assert by_code["A7.mean_downs_per_game"].observed == "14.17 (n=5 with games)"
    assert by_code["A7.share_12plus_under_100_downs"].observed == "50.0% (2/4)"
    text = C.format_report(rep)
    assert "A7 companion: meaningful usage (report only, Mu-side)" in text
    assert "A7.meaningful_games" in text and "reference only" in text


def test_extract_reads_rookie_companion_from_game_stat_general():
    """The synthetic DB carries game_stat_general per-game downs and season_stat_general downs/starts."""
    class CompanionCursor(FakeCursor):
        def __init__(self):
            super().__init__()
            self.companion_params = None

        def execute(self, sql, params=None):
            s = " ".join(sql.split())
            if "to_regclass" in s and params and params[0] == "game_stat_general":
                self._rows = [(True,)]
                return
            if "FROM game_stat_general gsg" in s and "meaningful_games" in s:
                self.companion_params = params
                self._rows = [
                    # player 10 (2025 WR): season row present
                    (10, 2025, 500, 15, 500, 15, 14, 15),
                    # player 11 (2026 QB): season row missing -> falls back to per-game sums
                    (11, 2026, None, None, 900, 17, 17, 17),
                ]
                return
            super().execute(sql, params)

    cur = CompanionCursor()
    obs = C.extract(cur, 2026, league_current_season=2027)
    comp = obs["rookie_usage_companion"]
    assert comp["n"] == 2 and comp["n_with_games"] == 2
    assert comp["share_meaningful_12plus"] == 1.0
    assert comp["mean_downs_per_game"] == pytest.approx(43.14, abs=0.01)
    assert comp["mean_games_started"] == 16.0
    assert comp["games_12plus_n"] == 2 and comp["games_12plus_under_100_downs_n"] == 0
    assert cur.companion_params[0] == C.ROOKIE_MEANINGFUL_DOWNS
    # The older-copy path: FakeCursor has no game_stat_general table -> companion omitted, A7 unchanged.
    assert C.extract(FakeCursor(), 2026, league_current_season=2027)["rookie_usage_companion"] == {}
    # Verdicts are untouched by the companion on the synthetic extracted report too.
    rep = C.compare_decisions(obs, targets())
    without = dict(obs)
    without.pop("rookie_usage_companion")
    base = C.compare_decisions(without, targets())
    assert rep.overall == base.overall
    assert [g.as_dict() for g in rep.gates[:len(base.gates)]] == [g.as_dict() for g in base.gates]
    assert all(g.verdict == C.REPORT_ONLY for g in rep.gates[len(base.gates):])
