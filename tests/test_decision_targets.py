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
    assert table["ranked"]["eligible"] == 2 and table["ranked"]["moved"] == 1
    assert table["unrated"]["eligible"] == 2 and table["unrated"]["moved"] == 1
    assert table["unrated"]["share_of_movers"] == 0.5          # 1 of 2 total movers
    # F2: tier shares divide by ranked movers only (tier.moved / ranked.moved), not total movers
    assert abs(sum(t["share_of_movers"] for t in table["tiers"]) - 1.0) < 1e-9
    assert abs(sum(t["share_of_cohort"] for t in table["tiers"]) - 1.0) < 1e-9
    assert table["tiers"][0]["share_of_movers"] == 1.0
    assert D.movement_tier_table({}, {})["ranked"]["eligible"] == 0


def test_movement_tier_table_is_invariant_to_unrated_share():
    """F2: with the same ranked movers, 10% unrated vs 25% unrated must give the exact same tier shares."""
    ranked_elig = {f"r{i}": i < 3 for i in range(9)}            # 3 ranked movers, 1 per tier
    quality = {f"r{i}": float(100 - (i % 3) * 10 - i) for i in range(9)}
    # Case 1: 1 unrated (10% of 10), who moved; Case 2: 3 unrated (25% of 12), all moved
    low_unrated = dict(ranked_elig, u0=True)
    high_unrated = dict(ranked_elig, u0=True, u1=True, u2=True)
    t_low = D.movement_tier_table(low_unrated, quality)
    t_high = D.movement_tier_table(high_unrated, quality)
    assert [r["share_of_movers"] for r in t_low["tiers"]] == [r["share_of_movers"] for r in t_high["tiers"]]
    assert [r["share_of_cohort"] for r in t_low["tiers"]] == [r["share_of_cohort"] for r in t_high["tiers"]]
    assert t_low["unrated"]["share_of_cohort"] == 0.1 and t_high["unrated"]["share_of_cohort"] == 0.25


def test_rank_thirds_breaks_ties_numerically_for_ints():
    """F5: integer player_ids tied at a cut sort numerically (999 < 1000), not lexically ('1000' < '999')."""
    quality = {1000: 80.0, 999: 80.0, 1001: 90.0, 1002: 70.0}
    assigned, cuts = D.rank_thirds(quality)
    assert assigned[1001] == "top"
    assert assigned[999] == "top"
    assert assigned[1000] == "middle"
    assert assigned[1002] == "bench"
    assert cuts[0]["quality_lo"] == 80.0 and cuts[1]["quality_hi"] == 80.0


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
    assert [round(row["share_of_movers"], 4) for row in t["tiers"]] == [0.3333, 0.3333, 0.3333]
    assert t["unrated"]["eligible"] == 1 and t["unrated"]["moved"] == 1    # player 7, no draft row
    assert t["unrated"]["share_of_movers"] == 0.25
    honours = {row["label"]: row for row in t["honours"]}
    assert honours["2+ Pro Bowls"]["eligible"] == 1 and honours["1 Pro Bowl"]["eligible"] == 1
    assert honours["no Pro Bowl"]["eligible"] == 4


def test_pooled_and_shape_bands_sum_the_pairs():
    table = {"pair": "1-2",
             "ranked": {"label": "ranked", "eligible": 2, "moved": 1},
             "unrated": {"label": "unrated", "eligible": 1, "moved": 1},
             "tiers": [{"label": "top", "eligible": 2, "moved": 1, "share_of_movers": 0.25}],
             "honours": []}
    pooled = D.pooled_strata([table])
    assert pooled[0] == {"label": "top", "eligible": 2, "moved": 1, "rate": 0.5,
                         "share_of_cohort": 1.0, "share_of_movers": 1.0}
    coverage = {r["label"]: r for r in D.pooled_strata([table], key="ranked", include=("unrated",))}
    assert coverage["unrated"]["share_of_cohort"] == round(1 / 3, 4)
    assert coverage["unrated"]["share_of_movers"] == 0.5
    later = dict(table, pair="2-3")
    shape = D.movement_shape({"1-2": table, "2-3": later})
    assert shape["top"]["by_season"] == {"1-2": 0.25, "2-3": 0.25}
    assert shape["top"]["median"] == 0.25


def test_build_targets_reads_csv_files_and_builds_tiers(tmp_path, monkeypatch):
    """F6: pin build_targets' nflverse CSV reading path without downloading."""
    import csv

    files = {}

    def write_csv(name, fieldnames, rows):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
        files[name] = str(p)

    write_csv("nflverse_games.csv",
              ["season", "game_type", "week", "gameday", "home_team", "away_team", "home_coach", "away_coach"],
              [{"season": 2024, "game_type": "REG", "week": 1, "gameday": "2024-09-08",
                "home_team": "AAA", "away_team": "BBB", "home_coach": "C1", "away_coach": "C2"},
               {"season": 2025, "game_type": "REG", "week": 1, "gameday": "2025-09-07",
                "home_team": "AAA", "away_team": "BBB", "home_coach": "C1", "away_coach": "C3"}])
    write_csv("nflverse_players.csv", ["gsis_id", "birth_date", "position"],
              [{"gsis_id": f"p{i}", "birth_date": "1998-01-01", "position": "WR"} for i in range(5)])
    write_csv("nflverse_draft_picks.csv",
              ["gsis_id", "season", "round", "games", "seasons_started", "w_av", "probowls", "position"],
              [{"gsis_id": "p0", "season": 2021, "round": 1, "games": 50, "seasons_started": 3,
                "w_av": 60, "probowls": 2, "position": "WR"},
               {"gsis_id": "p1", "season": 2022, "round": 2, "games": 40, "seasons_started": 2,
                "w_av": 30, "probowls": 1, "position": "WR"},
               {"gsis_id": "p2", "season": 2023, "round": 3, "games": 30, "seasons_started": 2,
                "w_av": 10, "probowls": 0, "position": "WR"}])
    for s in range(D.ROSTER_FIRST, 2026):
        write_csv(f"nflverse_roster_{s}.csv", ["gsis_id", "season", "status", "position"],
                  [{"gsis_id": f"p{i}", "season": s, "status": "ACT", "position": "WR"} for i in range(5)]
                  if s >= 2024 else [])
    write_csv("nflverse_stats_player_reg_2024.csv", ["player_id", "games", "recent_team"],
              [{"player_id": f"p{i}", "games": 16, "recent_team": "AAA"} for i in range(5)])
    write_csv("nflverse_stats_player_reg_2025.csv", ["player_id", "games", "recent_team"],
              [{"player_id": "p0", "games": 16, "recent_team": "BBB"},
               {"player_id": "p1", "games": 16, "recent_team": "AAA"},
               {"player_id": "p2", "games": 16, "recent_team": "AAA"},
               {"player_id": "p3", "games": 16, "recent_team": "BBB"},
               {"player_id": "p4", "games": 16, "recent_team": "AAA"}])
    write_csv("nflverse_trades.csv", ["season", "trade_id", "pfr_id", "trade_date"],
              [{"season": 2024, "trade_id": "1", "pfr_id": "P0", "trade_date": "2024-10-15"}])
    for s in (2024, 2025):
        write_csv(f"nflverse_snap_counts_{s}.csv",
                  ["game_type", "game_id", "pfr_player_id", "offense_snaps", "defense_snaps", "st_snaps"], [])

    monkeypatch.setattr(D, "_get", lambda url, cache_name, refresh=False: files[cache_name])
    doc = D.build_targets([2024, 2025])
    tiers = doc["team_movement"]["tiers"]
    pair = tiers["by_pair"]["2024-2025"]
    assert pair["eligible"] == 5 and pair["moved"] == 2
    assert pair["ranked"]["moved"] == 1 and pair["unrated"]["moved"] == 1
    assert pair["tiers"][0]["label"] == "top" and pair["tiers"][0]["share_of_movers"] == 1.0
    assert {r["label"] for r in tiers["pooled"]["tiers"]} == {"top", "middle", "bench"}
    assert {r["label"] for r in tiers["pooled"]["coverage"]} == {"ranked", "unrated"}
    assert doc["in_season_signings"]["available"] is False
    md = D.report_markdown(doc)
    assert "tier.moved / ranked.moved" in md and "2024-2025" in md
    assert "In-season signings per team-game (FA-1c, PFR)" in md


# ---------------------------------------------------------------- FA-1c offline PFR parser

def test_parse_pfr_transactions_html_and_csv_and_signing_classifier():
    html_text = """
    <html><body>
      <ul class="page_index">
        <li><span>September 10, 2024</span>
          <p>The New York Jets signed K Greg Zuerlein.</p>
          <p>The Buffalo Bills signed WR Gabe Davis to the practice squad.</p>
          <p>The Chicago Bears re-signed OL Ryan Bates and waived DB Josh Blackwell.</p>
        </li>
      </ul>
      <!--
      <table id="transactions">
        <tr><th>Date</th><th>Team</th><th>Description</th></tr>
        <tr><td>2024-10-05</td><td>DAL</td><td>Signed LB Nick Vigil off the Minnesota Vikings practice squad.</td></tr>
        <tr><td>2024-10-06</td><td>MIN</td><td>Signed RB Myles Gaskin to a reserve/future contract.</td></tr>
      </table>
      -->
    </body></html>
    """
    rows = D.parse_pfr_transactions(html_text, 2024, fmt="html")
    assert len(rows) == 5
    counts = [D.is_active_roster_signing(r["description"]) for r in rows]
    # active roster: Zuerlein (1), Davis to PS (0), Bates (1), Vigil off Vikings PS poach (1, M-3411), reserve/future (0)
    assert counts == [1, 0, 1, 1, 0]

    csv_text = "Date,Team,Transaction\n09/12/2024,NYG,Signed K Jude McAtamney.\n09/13/2024,NYG,Signed WR Isaiah Hodgins to the practice squad.\n"
    csv_rows = D.parse_pfr_transactions(csv_text, 2024, fmt="csv")
    assert len(csv_rows) == 2
    assert [D.is_active_roster_signing(r["description"]) for r in csv_rows] == [1, 0]


def test_in_season_signing_counts_uses_window_and_team_games():
    windows = {2024: (D.dt.date(2024, 9, 5), D.dt.date(2025, 2, 9))}
    tx = {
        2024: [
            {"date": D.dt.date(2024, 3, 15), "description": "Signed QB Kirk Cousins."},   # offseason
            {"date": D.dt.date(2024, 9, 10), "description": "Signed K Greg Zuerlein."},  # in-season
            {"date": D.dt.date(2024, 9, 11), "description": "Signed WR X to the practice squad."},
            {"date": D.dt.date(2025, 1, 20), "description": "Re-signed TE Y."},            # playoff window
        ]
    }
    res = D.in_season_signing_counts(tx, [2024], windows, {2024: 570})
    assert res["available"] is True
    assert res["signings"]["by_season"] == {"2024": 2}
    assert res["team_games"]["by_season"] == {"2024": 570}
    assert res["rate"]["by_season"] == {"2024": round(2 / 570, 4)}


def test_build_targets_reads_cached_pfr_files_when_present(tmp_path, monkeypatch):
    import csv

    files = {}

    def write_csv(name, fieldnames, rows):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
        files[name] = str(p)

    write_csv("nflverse_games.csv",
              ["season", "game_type", "week", "gameday", "home_team", "away_team", "home_coach", "away_coach"],
              [{"season": 2024, "game_type": "REG", "week": 1, "gameday": "2024-09-08",
                "home_team": "AAA", "away_team": "BBB", "home_coach": "C1", "away_coach": "C2"},
               {"season": 2024, "game_type": "SB", "week": 22, "gameday": "2025-02-09",
                "home_team": "AAA", "away_team": "BBB", "home_coach": "C1", "away_coach": "C2"}])
    write_csv("nflverse_players.csv", ["gsis_id", "birth_date", "position"], [])
    write_csv("nflverse_draft_picks.csv",
              ["gsis_id", "season", "round", "games", "seasons_started", "w_av", "probowls", "position"], [])
    for s in range(D.ROSTER_FIRST, 2026):
        write_csv(f"nflverse_roster_{s}.csv", ["gsis_id", "season", "status", "position"], [])
    write_csv("nflverse_stats_player_reg_2024.csv", ["player_id", "games", "recent_team"],
              [{"player_id": "p0", "games": 16, "recent_team": "AAA"}])
    write_csv("nflverse_stats_player_reg_2025.csv", ["player_id", "games", "recent_team"],
              [{"player_id": "p0", "games": 16, "recent_team": "BBB"}])
    write_csv("nflverse_trades.csv", ["season", "trade_id", "pfr_id", "trade_date"], [])
    for s in (2024, 2025):
        write_csv(f"nflverse_snap_counts_{s}.csv",
                  ["game_type", "game_id", "pfr_player_id", "offense_snaps", "defense_snaps", "st_snaps"], [])

    (tmp_path / "pfr_transactions_2024.html").write_text(
        "<ul class='page_index'><li><span>October 1, 2024</span>"
        "<p>Signed LB A.</p><p>Signed WR B to the practice squad.</p></li></ul>",
        encoding="utf-8",
    )

    monkeypatch.setattr(D, "_get", lambda url, cache_name, refresh=False: files[cache_name])
    doc = D.build_targets([2024, 2025], pfr_dir=str(tmp_path))
    iss = doc["in_season_signings"]
    assert iss["available"] is True
    assert iss["seasons_cached"] == [2024]
    assert iss["signings"]["by_season"] == {"2024": 1}
    assert iss["team_games"]["by_season"] == {"2024": 4}
    assert iss["rate"]["by_season"] == {"2024": 0.25}
    md = D.report_markdown(doc)
    assert "0.2500" in md and "No cached PFR" not in md


def test_pfr_game_counts_by_player_counts_distinct_reg_games_with_any_snap():
    rows = [
        {"game_type": "REG", "game_id": "g1", "pfr_player_id": "PA",
         "offense_snaps": 20, "defense_snaps": 0, "st_snaps": 0},
        {"game_type": "REG", "game_id": "g1", "pfr_player_id": "PA",           # duplicate game_id
         "offense_snaps": 0, "defense_snaps": 0, "st_snaps": 4},
        {"game_type": "REG", "game_id": "g2", "pfr_player_id": "PA",
         "offense_snaps": 0, "defense_snaps": 0, "st_snaps": 6},                # ST-only snap counts
        {"game_type": "REG", "game_id": "g3", "pfr_player_id": "PA",
         "offense_snaps": 0, "defense_snaps": 0, "st_snaps": 0},                # all-zero row ignored
        {"game_type": "POST", "game_id": "p1", "pfr_player_id": "PA",
         "offense_snaps": 30, "defense_snaps": 0, "st_snaps": 0},               # non-REG ignored
        {"game_type": "REG", "game_id": "g4", "pfr_player_id": "",
         "offense_snaps": 10, "defense_snaps": 0, "st_snaps": 0},               # no pfr id ignored
    ]
    assert D.pfr_game_counts_by_player(rows) == {"PA": 2}


def test_build_targets_a7_uses_pfr_snap_counts_and_names_source(tmp_path, monkeypatch):
    import csv

    files = {}

    def write_csv(name, fieldnames, rows):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
        files[name] = str(p)

    write_csv("nflverse_games.csv",
              ["season", "game_type", "week", "gameday", "home_team", "away_team", "home_coach", "away_coach"],
              [{"season": 2024, "game_type": "REG", "week": 1, "gameday": "2024-09-08",
                "home_team": "AAA", "away_team": "BBB", "home_coach": "C1", "away_coach": "C2"}])
    # pD has no pfr_id in players.csv; its linked draft pick carries pfr_player_id instead.
    write_csv("nflverse_players.csv", ["gsis_id", "birth_date", "position", "pfr_id"],
              [{"gsis_id": "pA", "birth_date": "2001-01-01", "position": "WR", "pfr_id": "PA"},
               {"gsis_id": "pB", "birth_date": "2001-01-01", "position": "OT", "pfr_id": "PB"},
               {"gsis_id": "pC", "birth_date": "2001-01-01", "position": "QB", "pfr_id": "PC"},
               {"gsis_id": "pD", "birth_date": "2001-01-01", "position": "TE", "pfr_id": ""},
               {"gsis_id": "pE", "birth_date": "2001-01-01", "position": "WR", "pfr_id": "PE"}])
    write_csv("nflverse_draft_picks.csv",
              ["gsis_id", "season", "round", "games", "seasons_started", "w_av", "probowls", "position",
               "pfr_player_id"],
              [{"gsis_id": "pA", "season": 2024, "round": 1, "games": 17, "seasons_started": 3,
                "w_av": 60, "probowls": 2, "position": "WR", "pfr_player_id": ""},
               {"gsis_id": "pB", "season": 2024, "round": 1, "games": 17, "seasons_started": 3,
                "w_av": 60, "probowls": 2, "position": "OT", "pfr_player_id": ""},
               {"gsis_id": "pC", "season": 2024, "round": 2, "games": 17, "seasons_started": 2,
                "w_av": 30, "probowls": 1, "position": "QB", "pfr_player_id": ""},
               {"gsis_id": "pD", "season": 2024, "round": 3, "games": 17, "seasons_started": 1,
                "w_av": 10, "probowls": 0, "position": "TE", "pfr_player_id": "PD"},
               {"gsis_id": "pE", "season": 2024, "round": 8, "games": 17, "seasons_started": 0,
                "w_av": 0, "probowls": 0, "position": "WR", "pfr_player_id": ""}])
    for s in range(D.ROSTER_FIRST, 2026):
        write_csv(f"nflverse_roster_{s}.csv", ["gsis_id", "season", "status", "position"],
                  [{"gsis_id": f"p{x}", "season": s, "status": "ACT", "position": "WR"}
                   for x in "ABCDE"] if s >= 2024 else [])
    write_csv("nflverse_stats_player_reg_2024.csv", ["player_id", "games", "recent_team"],
              [{"player_id": f"p{x}", "games": 17, "recent_team": "AAA"} for x in "ABCDE"])
    write_csv("nflverse_stats_player_reg_2025.csv", ["player_id", "games", "recent_team"],
              [{"player_id": f"p{x}", "games": 17, "recent_team": "AAA"} for x in "ABCDE"])
    write_csv("nflverse_trades.csv", ["season", "trade_id", "pfr_id", "trade_date"], [])
    snap_rows = []
    for pfr, n_games in (("PA", 13), ("PB", 17), ("PC", 10), ("PD", 6), ("PE", 17)):
        for i in range(n_games):
            snap_rows.append({"game_type": "REG", "game_id": f"{pfr}-{i}", "pfr_player_id": pfr,
                              "offense_snaps": 20, "defense_snaps": 0, "st_snaps": 0})
    # Non-REG and all-zero rows for PA must not add games: PA stays at 13 (ST-only g13 included below).
    snap_rows.append({"game_type": "POST", "game_id": "PA-POST", "pfr_player_id": "PA",
                      "offense_snaps": 20, "defense_snaps": 0, "st_snaps": 0})
    snap_rows.append({"game_type": "REG", "game_id": "PA-ZERO", "pfr_player_id": "PA",
                      "offense_snaps": 0, "defense_snaps": 0, "st_snaps": 0})
    snap_rows.append({"game_type": "REG", "game_id": "PA-ST", "pfr_player_id": "PA",
                      "offense_snaps": 0, "defense_snaps": 0, "st_snaps": 5})
    write_csv("nflverse_snap_counts_2024.csv",
              ["game_type", "game_id", "pfr_player_id", "offense_snaps", "defense_snaps", "st_snaps"],
              snap_rows)
    write_csv("nflverse_snap_counts_2025.csv",
              ["game_type", "game_id", "pfr_player_id", "offense_snaps", "defense_snaps", "st_snaps"], [])

    monkeypatch.setattr(D, "_get", lambda url, cache_name, refresh=False: files[cache_name])
    doc = D.build_targets([2024, 2025])
    ru = doc["rookie_usage"]
    # Skill picks rounds 1-7: pA=14 (13 + ST-only), pC=10, pD=6 -> n=3; OL pB and round-8 pE excluded.
    assert ru["n"] == 3
    assert ru["median_games"] == 10.0
    assert ru["share_8plus"] == round(2 / 3, 3)
    assert ru["share_12plus"] == round(1 / 3, 3)
    assert ru["source"] == "pfr_snap_counts"
    assert doc["meta"]["rookie_usage_source"]["source"] == "pfr_snap_counts"
    sets = doc["meta"]["rookie_usage_source"]["season_sets"]
    assert sets["full_2015_2025"]["n"] == 3 and sets["recent_2021_2025"]["n"] == 3
    assert sets["recent_2021_2025"]["share_16plus"] == 0.0
    assert "pfr_snap_counts" in doc["meta"]["source"]
    md = D.report_markdown(doc)
    assert "PFR snap-count games" in md and "pfr_snap_counts" in md


def test_pfr_classifier_m3_m3396_n3_and_season_band_precision_and_cache_dirs(tmp_path, monkeypatch):
    # M3 + M-3396 (Q-A/Q-B) + M-3379 N3 + M-3411 (Q1 PS poaches) + M-3403 LOW-1 cases:
    # active-roster signings, active-voice waiver claims & cross-team PS poaches count;
    # PS additions, same-team promotions & game-day elevations excluded
    assert D.is_active_roster_signing("Signed WR Alpha Ant to a 3-year contract extension") == 0
    assert D.is_active_roster_signing("Re-signed DT Li Mo to a restructured contract") == 0
    assert D.is_active_roster_signing("Signed WR Xa Yb to a 1-year, $1.2M contract extension") == 0
    assert D.is_active_roster_signing("Signed WR Pe Que to a reserve/futures contract") == 0
    assert D.is_active_roster_signing("Signed WR Ra Sa to a futures contract") == 0
    assert D.is_active_roster_signing("Signed X to a futures deal") == 0
    assert D.is_active_roster_signing("Signed WR Ta Uu to a reserve/future contract") == 0
    assert D.is_active_roster_signing("Signed QB Ed Eff to the practice squad") == 0
    assert D.is_active_roster_signing("Promoted TE Ha Ive from the practice squad to the active roster") == 0
    assert D.is_active_roster_signing("Signed RB Fa Gee off the Steelers practice squad") == 1
    assert D.is_active_roster_signing("Signed WR A, TE B off the Lions practice squad") == 2
    assert D.is_active_roster_signing("Signed WR X to the active roster off the Bears practice squad") == 1
    assert D.is_active_roster_signing("Signed WR A off the Bears practice squad and RB B to the practice squad") == 1
    assert D.is_active_roster_signing("Signed WR Xa Yb to the active roster from the practice squad") == 0
    assert D.is_active_roster_signing("Signed WR Xa Yb from their practice squad") == 0
    assert D.is_active_roster_signing("Elevated WR Xa Yb from the practice squad") == 0
    assert D.is_active_roster_signing("WR X claimed off waivers by the Bears") == 0
    assert D.is_active_roster_signing("WR X was claimed off waivers by the Bears") == 0
    assert D.is_active_roster_signing("Claimed G Jo Kay off waivers from the Bears") == 1
    assert D.is_active_roster_signing("Claimed WR Xa Yb off waivers (waived by the Bears)") == 1
    assert D.is_active_roster_signing("Claimed WR Xa Yb off waivers, originally signed by the Bears") == 1
    assert D.is_active_roster_signing("The Lions claimed WR Xa Yb off waivers (waived by the Bears)") == 1
    assert D.is_active_roster_signing("Signed LB Bo Bee, CB Cy Cee and S Di Dee") == 3
    assert D.is_active_roster_signing("Signed A, B and C") == 3
    assert D.is_active_roster_signing("Signed undrafted free agents WR A and TE B") == 2
    assert D.is_active_roster_signing("Signed free agents WR A, WR B and WR C") == 3
    assert D.is_active_roster_signing("Signed A to the active roster and B to the practice squad") == 1
    assert D.is_active_roster_signing("Signed WR A, TE B to the active roster and RB C to the practice squad") == 2
    assert D.is_active_roster_signing("Signed WR Ab Cd, WR Ef Gh and WR Ij Kl to the practice squad") == 0
    assert D.is_active_roster_signing("Signed WR Xa Yb to the practice squad and TE Ab Cd to the active roster") == 1
    assert D.is_active_roster_signing("Signed WR John Doe, Jr.") == 1
    assert D.is_active_roster_signing("Released DT Li Mo and signed DT No Oh") == 1
    assert D.is_active_roster_signing("Signed WR Ab Cd and promoted TE Ef Gh from the practice squad") == 1

    # L2: 4-decimal rounding in season_band
    assert D.season_band({2024: 0.0123})["mean"] == 0.0123

    # L3: default find_cached_pfr_transactions checks HISTORY_CACHE_DIR and OUT_DIR (data/tuning/)
    cache_dir = tmp_path / "cache"
    tuning_dir = tmp_path / "tuning"
    cache_dir.mkdir()
    tuning_dir.mkdir()
    (tuning_dir / "pfr_transactions_2024.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(D, "HISTORY_CACHE_DIR", str(cache_dir))
    monkeypatch.setattr(D, "OUT_DIR", str(tuning_dir))
    found = D.find_cached_pfr_transactions([2024])
    assert found[2024][0].endswith("pfr_transactions_2024.html")


def test_pfr_classifier_m3420_low_abd_and_nit_c():
    # M-3420 LOW-D: passive claims after semicolon/and, with intervening "from <Team>", and "off of waivers" -> 0
    assert D.is_active_roster_signing("Waived WR Xa Yb; claimed off waivers by the Bears") == 0
    assert D.is_active_roster_signing("Waived WR Xa Yb and claimed by the Bears") == 0
    assert D.is_active_roster_signing("WR Xa Yb claimed off waivers from the Detroit Lions by the Chicago Bears") == 0
    assert D.is_active_roster_signing("WR Xa Yb claimed off of waivers by the Bears") == 0
    assert D.is_active_roster_signing("Waived WR Xa Yb; claimed by the Bears") == 0
    assert D.is_active_roster_signing("Claimed WR Xa Yb off waivers from the Bears; claimed TE Ab Cd by the Jets") == 1
    # Active-voice claims remain 1
    assert D.is_active_roster_signing("Claimed WR Xa Yb off waivers, originally signed by the Bears") == 1
    assert D.is_active_roster_signing("Claimed WR Xa Yb off waivers (waived by the Bears)") == 1
    assert D.is_active_roster_signing("The Lions claimed WR Xa Yb off waivers (waived by the Bears)") == 1

    # M-3420 LOW-A: "of the <Team>" poaches -> 1; plain "from the practice squad" stays 0
    assert D.is_active_roster_signing("Signed WR Xa Yb off the practice squad of the Bears") == 1
    assert D.is_active_roster_signing("Signed WR Xa Yb from the practice squad of the Chicago Bears") == 1
    assert D.is_active_roster_signing("Signed WR Xa Yb off the practice squad of the Bears to the active roster") == 1
    assert D.is_active_roster_signing("Signed WR Xa Yb from the practice squad") == 0

    # M-3420 LOW-B: same-team "the team's" / "their own" promotions & PS additions -> 0
    assert D.is_active_roster_signing("Signed WR Xa Yb off the team's practice squad") == 0
    assert D.is_active_roster_signing("Signed WR Xa Yb to the active roster from the team's practice squad") == 0
    assert D.is_active_roster_signing("Signed WR Xa Yb off their own practice squad") == 0
    assert D.is_active_roster_signing("Signed WR Xa Yb to the team's practice squad") == 0
    assert D.is_active_roster_signing("Signed WR Xa Yb to their own practice squad") == 0

    # M-3420 NIT-C: two-poach clause -> 2; team-named PS addition -> 0
    assert D.is_active_roster_signing(
        "Signed WR Ab Cd off the Bears practice squad and TE Ef Gh off the Jets practice squad"
    ) == 2
    assert D.is_active_roster_signing("Signed WR Xa Yb to the Bears practice squad") == 0
