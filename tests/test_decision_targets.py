"""Pure helpers of engines/tuning/decision_targets.py (CLOSE_OUT_CHECKLIST P3-06).

No nflverse download: every case is a synthetic list of rows.
"""
from engines.tuning import decision_targets as D


def test_group_of_maps_madden_families():
    assert D.group_of("QB") == "QB"
    assert D.group_of("FB") == "RB"
    assert D.group_of("OT") == "OL"
    assert D.group_of("DE") == "DL"
    assert D.group_of("OLB") == "LB"
    assert D.group_of("FS") == "DB"
    assert D.group_of("K") == "K"
    assert D.group_of("LS") is None
    assert D.group_of(None) is None


def test_band_quartiles():
    b = D.band(range(1, 101))
    assert b["n"] == 100
    assert b["median"] == 51
    assert b["p25"] < b["median"] < b["p75"] < b["p90"]


def test_band_ignores_none_and_reports_small_cohorts():
    assert D.band([None, 3, None])["n"] == 1
    assert "median" not in D.band([4])


def test_share_at_least():
    assert D.share_at_least([1, 2, 3, 10], 3) == 0.5
    assert D.share_at_least([], 3) is None


def test_season_band_reports_lo_median_hi():
    b = D.season_band({2015: 7, 2016: 4, 2017: 10})
    assert (b["lo"], b["median"], b["hi"]) == (4, 7, 10)
    assert b["by_season"]["2017"] == 10


def test_coach_changes_between_and_midseason():
    rows = [
        # team A: coach X both seasons -> no change
        (2015, 1, "AAA", "X"), (2015, 2, "AAA", "X"),
        (2016, 1, "AAA", "X"),
        # team B: X last season, Y this season -> one change, counted at 2016
        (2015, 1, "BBB", "X"),
        (2016, 1, "BBB", "Y"),
        # team C: two coaches inside 2015 -> one mid-season change
        (2015, 1, "CCC", "X"), (2015, 2, "CCC", "Z"),
        (2016, 1, "CCC", "Z"),
    ]
    between, mid = D.coach_changes(rows, range(2015, 2017))
    assert between["by_season"] == {"2015": 0, "2016": 1}
    assert mid["by_season"] == {"2015": 1, "2016": 0}


def test_trade_counts_groups_assets_by_trade_id():
    rows = [
        {"season": "2016", "trade_id": "1", "pfr_id": "PlayA"},
        {"season": "2016", "trade_id": "1", "pfr_id": None},
        {"season": "2016", "trade_id": "2", "pfr_id": None},   # pick-only
        {"season": "2017", "trade_id": "3", "pfr_id": "PlayB"},
    ]
    t = D.trade_counts(rows, [2016, 2017])
    assert t["all"]["by_season"] == {"2016": 2, "2017": 1}
    assert t["with_player"]["by_season"] == {"2016": 1, "2017": 1}
    assert "in_season" not in t          # no windows given


def test_season_windows_from_game_dates():
    w = D.season_windows([("2016", "2016-09-08"), ("2016", "2017-02-05"),
                          ("2017", "2017-09-07"), (None, "2017-01-01")])
    assert w[2016] == (D.dt.date(2016, 9, 8), D.dt.date(2017, 2, 5))
    assert w[2017] == (D.dt.date(2017, 9, 7), D.dt.date(2017, 9, 7))


def test_player_careers_counts_active_not_cut():
    rows = [
        {"gsis_id": "a", "season": "2016", "status": "ACT", "position": "QB"},
        {"gsis_id": "a", "season": "2017", "status": "RES", "position": "QB"},
        {"gsis_id": "b", "season": "2016", "status": "CUT", "position": "RB"},
        {"gsis_id": "c", "season": "2016", "status": "ACT", "position": "WR"},
        {"gsis_id": "c", "season": "2016", "status": "CUT", "position": "WR"},
    ]
    c = D.player_careers(rows)
    assert c["a"]["active"] == {2016, 2017}
    assert c["b"]["active"] == set() and c["b"]["any"] == {2016}
    assert c["c"]["active"] == {2016}          # one active appearance is enough; CUT repeats don't add seasons


def test_career_tables_split_populations():
    careers = {f"d{i}": {"active": {2016, 2017}, "any": {2016, 2017}, "pos": "QB"} for i in range(20)}
    careers.update({f"u{i}": {"active": {2016}, "any": {2016}, "pos": "QB"} for i in range(20)})
    drafted = {f"d{i}" for i in range(20)}
    tables = D.career_tables(careers, drafted, range(2015, 2026))
    assert tables["drafted"]["QB"]["n"] == 20 and tables["drafted"]["QB"]["mean"] == 2.0
    assert tables["undrafted"]["QB"]["n"] == 20 and tables["undrafted"]["QB"]["mean"] == 1.0
    assert tables["all_players"]["QB"]["n"] == 40


def test_career_tables_drops_cohorts_below_the_minimum():
    careers = {f"d{i}": {"active": {2016}, "any": {2016}, "pos": "QB"} for i in range(3)}
    tables = D.career_tables(careers, set(careers), range(2015, 2026))
    assert tables["drafted"] == {}


def test_cut_only_summary_matches_the_quoted_average():
    careers = {
        "a": {"active": {2015, 2016, 2017, 2018}, "any": {2015, 2016, 2017, 2018}, "pos": "QB"},
        "b": {"active": set(), "any": {2016}, "pos": "QB"},
    }
    s = D.cut_only_summary(careers, range(2015, 2026))
    assert s["n_active"] == 1 and s["cut_only"] == 1
    assert s["mean_active_only"] == 4.0
    assert s["mean_including_cut_only"] == 2.0


def test_trade_counts_split_in_season_and_offseason():
    windows = {2016: (D.dt.date(2016, 9, 8), D.dt.date(2017, 2, 5))}
    rows = [
        {"season": "2016", "trade_id": "1", "pfr_id": "A", "trade_date": "2016-10-25"},   # in season
        {"season": "2016", "trade_id": "2", "pfr_id": None, "trade_date": "2016-04-30"},  # draft-day
        {"season": "2016", "trade_id": "3", "pfr_id": None, "trade_date": "2017-03-10"},  # March
    ]
    t = D.trade_counts(rows, [2016], windows)
    assert t["in_season"]["by_season"] == {"2016": 1}
    assert t["offseason"]["by_season"] == {"2016": 2}
    assert t["all"]["by_season"] == {"2016": 3}


# ---------------------------------------------------------------- A5 by quality tier (M-3319)
def test_rank_thirds_is_equal_mass_and_deterministic():
    quality = {i: 100 - i for i in range(10)}
    assigned, cuts = D.rank_thirds(quality)
    assert [c["n"] for c in cuts] == [4, 3, 3]           # the remainder goes to the best tiers
    assert [c["label"] for c in cuts] == ["top", "middle", "bench"]
    assert cuts[0]["quality_hi"] == 100 and cuts[0]["quality_lo"] == 97
    assert [assigned[i] for i in (0, 5, 9)] == ["top", "middle", "bench"]
    # a rerun over the same dict in another order assigns the same, ties broken by key
    shuffled = {k: quality[k] for k in reversed(list(quality))}
    assert D.rank_thirds(shuffled)[0] == assigned
    tied = {1: 50, 2: 50, 3: 50, 4: 50, 5: 50, 6: 50}
    assert D.rank_thirds(tied)[0] == D.rank_thirds(dict(reversed(list(tied.items()))))[0]


def test_movement_tier_table_splits_bench_churn_from_star_churn():
    eligible = {f"p{i}": i >= 7 for i in range(10)}            # only the three worst move
    quality = {f"p{i}": 90 - i for i in range(10)}             # 90 (best) .. 81 (worst)
    table = D.movement_tier_table(eligible, quality)
    assert [t["label"] for t in table["tiers"]] == ["top", "middle", "bench"]
    assert table["ranked"]["eligible"] == 10 and table["ranked"]["moved"] == 3
    assert table["tiers"][0]["quality_lo"] == 87 and table["tiers"][0]["quality_hi"] == 90
    # every mover is in the bench third: the top third supplied none of them
    assert table["tiers"][0]["moved"] == 0 and table["tiers"][0]["share_of_movers"] == 0.0
    assert table["tiers"][2]["moved"] == 3 and table["tiers"][2]["share_of_movers"] == 1.0
    assert abs(sum(t["share_of_cohort"] for t in table["tiers"]) - 1.0) < 1e-9


def test_movement_tier_table_reports_unrated_beside_the_tiers():
    eligible = {"a": True, "b": False, "c": True, "d": False}
    table = D.movement_tier_table(eligible, {"a": 90.0, "b": 70.0, "c": None})   # c has a rating but none usable
    assert table["ranked"]["eligible"] == 2
    assert table["unrated"]["eligible"] == 2 and table["unrated"]["moved"] == 1
    assert table["unrated"]["share_of_movers"] == 0.5          # 1 of both movers
    assert abs(sum(t["share_of_movers"] for t in table["tiers"]) + table["unrated"]["share_of_movers"]
               - 1.0) < 1e-9
    assert D.movement_tier_table({}, {})["ranked"]["eligible"] == 0


def test_real_movement_tiers_from_a_fixture_pin_the_mapping():
    """Two seasons, six drafted players and one undrafted: the real side's tiers, exactly."""
    before = {1: (1, 17), 2: (1, 17), 3: (2, 17), 4: (2, 17), 5: (3, 17), 6: (3, 17), 7: (4, 17)}
    after = {1: (1, 17), 2: (9, 17), 3: (2, 17), 4: (9, 17), 5: (3, 17), 6: (9, 17), 7: (9, 17),
             8: (5, 4)}                                          # 8 played 4 games: never eligible
    drafted = {1: {"w_av": 90.0, "probowls": 3}, 2: {"w_av": 60.0, "probowls": 0},
               3: {"w_av": 30.0, "probowls": 1}, 4: {"w_av": 20.0, "probowls": 0},
               5: {"w_av": 5.0, "probowls": 0}, 6: {"w_av": 3.0, "probowls": 0}}
    tiers = D.real_movement_tiers([2024, 2025], {2024: before, 2025: after}, drafted)
    t = tiers["2024-2025"]
    assert t["eligible"] == 7 and t["moved"] == 4 and t["rate"] == 0.5714
    # 6 drafted eligible, ranked 90, 60, 30, 20, 5, 3 -> two per tier
    assert t["ranked"]["eligible"] == 6 and t["ranked"]["moved"] == 3
    assert [row["quality_hi"] for row in t["tiers"]] == [90.0, 30.0, 5.0]
    assert [row["eligible"] for row in t["tiers"]] == [2, 2, 2]
    assert [row["moved"] for row in t["tiers"]] == [1, 1, 1]      # player 2 is top, 4 middle, 6 bench
    assert t["unrated"]["eligible"] == 1 and t["unrated"]["moved"] == 1    # player 7, no draft row
    assert t["unrated"]["share_of_movers"] == 0.25
    honours = {row["label"]: row for row in t["honours"]}
    assert honours["2+ Pro Bowls"]["eligible"] == 1 and honours["1 Pro Bowl"]["eligible"] == 1
    assert honours["no Pro Bowl"]["eligible"] == 4


def test_pooled_and_shape_bands_sum_the_pairs():
    table = {"pair": "1-2", "tiers": [{"label": "top", "eligible": 2, "moved": 1,
                                       "share_of_movers": 0.25}],
             "honours": []}
    pooled = D.pooled_strata([table])
    assert pooled[0] == {"label": "top", "eligible": 2, "moved": 1, "rate": 0.5,
                         "share_of_cohort": 1.0, "share_of_movers": 1.0}
    later = dict(table, pair="2-3")
    shape = D.movement_shape({"1-2": table, "2-3": later})
    assert shape["top"]["by_season"] == {"1-2": 0.25, "2-3": 0.25}
    assert shape["top"]["median"] == 0.25
