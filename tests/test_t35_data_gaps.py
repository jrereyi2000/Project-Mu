"""Tests for T-35 data-gap builders (offline, synthetic fixtures only; no network/DB/PC)."""
import json
import os

import pytest

from tools import t35_contracts_cash as cc
from tools import t35_entry_seasons as es
from tools import t35_hc_tenures as hc
from tools import t35_started_proxy as sp
from tools import t35_wiki_staff as ws


def test_entry_index_prefers_rookie_season_and_falls_back():
    players = [
        {"gsis_id": "00-1", "display_name": "Alpha One", "position": "QB", "position_group": "QB",
         "rookie_season": "2020", "draft_year": "2019", "draft_round": "1", "draft_pick": "5",
         "draft_team": "KC", "last_season": "2024", "status": "ACT"},
        {"gsis_id": "00-2", "display_name": "Beta Two", "position": "WR", "position_group": "WR",
         "rookie_season": "", "draft_year": "2019", "draft_round": "", "draft_pick": "",
         "draft_team": "", "last_season": "2023", "status": "RET"},
        {"gsis_id": "00-3", "display_name": "Gamma Three", "position": "CB", "position_group": "DB",
         "rookie_season": "", "draft_year": "", "draft_round": "", "draft_pick": "",
         "draft_team": "", "last_season": "2022", "status": "RET"},
        {"gsis_id": "00-4", "display_name": "Old Timer", "position": "K", "position_group": "SPEC",
         "rookie_season": "2000", "draft_year": "", "draft_round": "", "draft_pick": "",
         "draft_team": "", "last_season": "2008", "status": "RET"},
    ]
    draft = [{"season": "2019", "round": "3", "pick": "77", "team": "SF", "gsis_id": "00-2"}]
    rows = es.build_entry_index(players, draft, {"00-3": 2021}, min_season=2015)
    by = {r["gsis_id"]: r for r in rows}
    assert "00-4" not in by  # old player filtered by min_season
    assert by["00-1"]["rookie_season"] == 2020 and by["00-1"]["entry_source"] == "rookie_season"
    assert by["00-1"]["draft_round"] == 1 and by["00-1"]["draft_pick"] == 5 and by["00-1"]["draft_team"] == "KC"
    assert by["00-2"]["rookie_season"] == 2019 and by["00-2"]["entry_source"] == "draft_year"
    assert by["00-2"]["draft_round"] == 3 and by["00-2"]["draft_pick"] == 77 and by["00-2"]["draft_team"] == "SF"
    assert by["00-3"]["rookie_season"] == 2021 and by["00-3"]["entry_source"] == "first_roster_season"


def test_entry_csv_roundtrip_and_summary(tmp_path):
    rows = [{"gsis_id": "00-1", "display_name": "A", "position": "QB", "position_group": "QB",
             "rookie_season": 2020, "draft_year": 2020, "draft_round": 1, "draft_pick": 1,
             "draft_team": "KC", "first_roster_season": 2020, "last_season": 2024, "status": "ACT",
             "entry_source": "rookie_season"}]
    out = tmp_path / "entry.csv"
    es.write_entry_csv(rows, str(out))
    back = es.read_csv(str(out))
    assert back[0]["rookie_season"] == "2020"
    s = es.summary(rows, [{"gsis_id": "00-1"}] * 3)
    assert s["rows_committed"] == 1 and s["rookie_equals_first_roster"] == 1


def test_resolve_snapshot_proxy_vs_real():
    players = [{"gsis_id": "00-1", "display_name": "Alpha One", "first_name": "Alpha", "last_name": "One",
                "position": "QB", "espn_id": "999", "rookie_season": "2023", "last_season": "2025",
                "draft_year": "2023", "college_name": "LSU", "height": "6'2\"", "weight": "220"},
               {"gsis_id": "00-2", "display_name": "Beta Two", "first_name": "Beta", "last_name": "Two",
                "position": "WR", "espn_id": "998", "rookie_season": "2022", "last_season": "2025",
                "draft_year": "2022", "college_name": "OSU", "height": "6'0\"", "weight": "200"}]
    rosters = [{"espn_id": "999", "team": "KC"}, {"espn_id": "998", "team": "KC"}]
    snap = {"season": {"calendar_year": 2026}, "teams": [{"team_index": 0, "short_name": "KC"}],
            "players": [
                {"pgid": 1, "first_name": "Alpha", "last_name": "One", "position": "QB", "status": "Signed",
                 "team_index": 0, "years_pro": 3, "age": 26, "overall": 85, "draft_round": 1,
                 "draft_pick": 1, "year_drafted": -3, "height_in": 74, "weight_lbs": 220},
                {"pgid": 2, "first_name": "Beta", "last_name": "Two", "position": "WR", "status": "Signed",
                 "team_index": 0, "years_pro": 3, "age": 25, "overall": 80, "draft_round": 2,
                 "draft_pick": 40, "year_drafted": -4, "height_in": 72, "weight_lbs": 200},
                {"pgid": 3, "first_name": "Draft", "last_name": "Kid", "position": "WR", "status": "Draft",
                 "team_index": 0, "years_pro": 0, "age": 21, "overall": 75},
            ]}
    doc = es.resolve_snapshot(snap, players, rosters, overrides=(), season=2026)
    assert doc["mu_players"] == 2 and doc["linked"] == 2 and doc["compared"] == 2
    diffs = {r["full_name"]: r["diff_real_minus_proxy"] for r in doc["rows"]}
    # Alpha: proxy 2026-3=2023 == real 2023; Beta: proxy 2023 vs real 2022 -> -1 (proxy later)
    assert diffs == {"Alpha One": 0, "Beta Two": -1}
    assert doc["exact"] == 1 and doc["within1"] == 2


def test_snap_side_shares_and_slot_rank():
    rows = []
    # team T, game g1: QB 60/60, two RBs 30 and 10, WRs 60, 40, 5
    for player, pos, off in [("QB1", "QB", 60), ("RB1", "RB", 30), ("RB2", "RB", 10),
                             ("WR1", "WR", 60), ("WR2", "WR", 40), ("WR3", "WR", 5)]:
        rows.append({"game_id": "g1", "season": "2025", "game_type": "REG", "week": "1", "team": "T",
                     "pfr_player_id": player, "player": player, "position": pos,
                     "offense_snaps": off, "defense_snaps": 0, "st_snaps": 0})
    # defensive side: two DEs 50/20, LB 55, CBs 55/50, the 50 CB clears 100% team side? side max 55 -> 50/55=0.91
    for player, pos, de in [("DE1", "DE", 50), ("DE2", "DE", 20), ("LB1", "LB", 55),
                            ("CB1", "CB", 55), ("CB2", "CB", 50)]:
        rows.append({"game_id": "g1", "season": "2025", "game_type": "REG", "week": "1", "team": "T",
                     "pfr_player_id": player, "player": player, "position": pos,
                     "offense_snaps": 0, "defense_snaps": de, "st_snaps": 0})
    out = {r["player"]: r for r in sp.game_side_shares(rows)}
    assert out["QB1"]["share"] == 1.0 and out["QB1"]["p1_started"] is True
    assert out["RB1"]["share"] == 0.5 and out["RB1"]["p1_started"] is True
    assert out["RB2"]["p1_started"] is False
    assert out["WR3"]["p1_started"] is False
    # WR slots=2: WR1 and WR2 p2 started, WR3 not; DE slot=2: DE1/DE2 p2 started
    assert out["WR2"]["p2_started"] and not out["WR3"]["p2_started"]
    assert out["DE2"]["p2_started"] and out["DE1"]["position_rank"] == 1
    assert out["CB2"]["p1_started"] is True  # 50/55 >= 0.5 of the team's defensive side max


def test_started_proxy_season_threshold_and_calibration():
    season_rows = []
    # 8 games started at QB for P1, plus one 4-snap game
    for wk in range(1, 9):
        season_rows.append({"season": 2023, "game_id": f"g{wk}", "team": "A", "pfr_player_id": "Q",
                            "player": "Q", "position": "QB", "position_group": "QB",
                            "side": "O", "snaps": 60, "share": 1.0, "position_rank": 1,
                            "p1_started": True, "p2_started": True})
    season_rows.append({"season": 2023, "game_id": "g9", "team": "A", "pfr_player_id": "Q",
                        "player": "Q", "position": "QB", "position_group": "QB",
                        "side": "O", "snaps": 4, "share": 0.06, "position_rank": 2,
                        "p1_started": False, "p2_started": False})
    # a backup with 7 games started -> not a started season
    for wk in range(1, 8):
        season_rows.append({"season": 2023, "game_id": f"g{wk}", "team": "B", "pfr_player_id": "B",
                            "player": "B", "position": "WR", "position_group": "WR",
                            "side": "O", "snaps": 50, "share": 0.9, "position_rank": 1,
                            "p1_started": True, "p2_started": True})
    agg = sp.player_season_started(season_rows)
    assert agg[(2023, "Q")]["started_games_p1"] == 8 and agg[(2023, "Q")]["season_started_p1"] is True
    assert agg[(2023, "B")]["started_games_p1"] == 7 and agg[(2023, "B")]["season_started_p1"] is False
    totals = sp.player_totals(agg, seasons={2023})
    assert totals["Q"]["proxy_seasons_started_p1"] == 1 and totals["B"]["proxy_seasons_started_p1"] == 0
    draft = [{"season": "2021", "round": "1", "pick": "1", "team": "A", "gsis_id": "g1",
              "pfr_player_id": "Q", "pfr_player_name": "Q", "position": "QB", "seasons_started": "2"},
             {"season": "2021", "round": "2", "pick": "40", "team": "B", "gsis_id": "g2",
              "pfr_player_id": "B", "pfr_player_name": "B", "position": "WR", "seasons_started": "0"}]
    cal = sp.calibrate(draft, totals, classes=(2015, 2021))
    assert cal["n"] == 2 and cal["p1_within1_share"] == 1.0
    assert cal["by_round"][0]["n"] == 1


def _game(season, week, home, away, hs, as_, hc_home, hc_away, gtype="REG"):
    return {"season": str(season), "week": str(week), "game_type": gtype, "gameday": "2020-09-13",
            "home_team": home, "away_team": away, "home_score": str(hs), "away_score": str(as_),
            "home_coach": hc_home, "away_coach": hc_away}


def test_hc_team_seasons_tenures_and_changes():
    games = [
        # A: coach X all 2020 and 2021; B: coach Y weeks 1-2 then Z weeks 3-4 in 2020, then Z all 2021
        _game(2020, 1, "A", "B", 20, 10, "X", "Y"),
        _game(2020, 2, "A", "B", 10, 10, "X", "Y"),
        _game(2020, 3, "B", "A", 17, 14, "Z", "X"),
        _game(2020, 4, "B", "A", 17, 7, "Z", "X"),
        _game(2021, 1, "A", "B", 24, 3, "X", "Z"),
        _game(2021, 2, "A", "B", 24, 3, "X", "Z"),
        _game(2020, 5, "A", "B", 31, 20, "X", "Z", "SB"),
        # Y returns to A in 2022 -> retread, split X's A stint
        _game(2022, 1, "A", "B", 1, 2, "Y", "W"),
        _game(2022, 2, "A", "B", 3, 4, "Y", "W"),
    ]
    sides = hc.game_rows(games, seasons=(2020, 2022))
    ts = hc.team_season_coaches(sides)
    assert len([r for r in ts if r["team"] == "B" and r["season"] == 2020]) == 2
    assert any(r["team"] == "B" and r["coach"] == "Y" and r["first_week"] == 1 and r["last_week"] == 2 for r in ts)
    tenures = hc.build_tenures(ts, sides)
    x = [t for t in tenures if t["coach"] == "X"][0]
    assert x["start_season"] == 2020 and x["end_season"] == 2021 and x["reg_games"] == 6
    assert x["championships"] == 1 and x["is_retread"] is False
    y = [t for t in tenures if t["coach"] == "Y" and t["team"] == "A"][0]
    z = [t for t in tenures if t["coach"] == "Z" and t["team"] == "B"]
    assert len(z) == 1 and z[0]["start_season"] == 2020 and z[0]["end_season"] == 2021
    assert z[0]["midseason_start"] is True and z[0]["midseason_end"] is False
    assert y["is_retread"] is True
    between, mid = hc.coach_changes(sides, [2020, 2021, 2022])
    assert mid[2020] == 1 and between[2022] >= 1


def test_wiki_parse_staff_variants():
    wikitext = """==Staff==
{{NFL final staff
|Year=2024
|TeamName=Example
|Front Office=
* General manager – [[Real GM]]
* Assistant general manager – [[Not GM]]
* Executive vice president/general manager – [[Also GM]]
|Head Coaches=
* Head coach – [[Head Coach (American football)|HC Person]]<ref>x</ref>
* Assistant head coach/offensive coordinator – [[Dual Role]]
|Offensive Coaches=
* Offensive coordinator – [[OC Person]]
* Passing game coordinator – [[Pass Guy]]
* Quarterbacks – [[QB Coach]]
|Defensive Coaches=
* Co-defensive coordinator – [[DC One]]
* Co-defensive coordinator – [[DC Two]]
* Defensive quality control – [[QC Guy]]
}}
"""
    staff = ws.parse_staff(wikitext)
    assert staff["GM"] == ["Real GM", "Also GM"]
    assert staff["HC"] == ["HC Person"]
    assert staff["OC"] == ["Dual Role", "OC Person"]
    assert staff["DC"] == ["DC One", "DC Two"]
    # interim head coach who also calls defense counts in both roles
    dual = "{{NFL final staff\n|Head Coaches=\n* Interim head coach/defensive coordinator – [[Gregg Williams]]\n}}"
    got = ws.parse_staff(dual)
    assert got["HC"] == ["Gregg Williams"] and got["DC"] == ["Gregg Williams"]
    # article with a table instead of the template
    table = "==Staff==\n'''Front office'''\n* General manager – [[Table GM]]\n'''Head coaches'''\n* Head coach – [[Table HC]]\n"
    got = ws.parse_staff(table)
    assert got["GM"] == ["Table GM"] and got["HC"] == ["Table HC"]


def test_wiki_team_names_and_tenures():
    assert ws.page_title(2015, "WAS") == "2015 Washington Redskins season"
    assert ws.page_title(2020, "WAS") == "2020 Washington Football Team season"
    assert ws.page_title(2022, "WAS") == "2022 Washington Commanders season"
    assert ws.page_title(2015, "LA") == "2015 St. Louis Rams season"
    assert ws.page_title(2016, "LA") == "2016 Los Angeles Rams season"
    assert ws.page_title(2016, "LAC") == "2016 San Diego Chargers season"
    assert ws.page_title(2019, "LV") == "2019 Oakland Raiders season"
    rows = []
    for season, role, name, team in [(2020, "OC", "Coach A", "T"), (2021, "OC", "Coach A", "T"),
                                     (2022, "HC", "Coach A", "T"), (2020, "HC", "Coach B", "U"),
                                     (2021, "HC", "Coach B", "U"), (2022, "HC", "Coach B", "T")]:
        rows.append({"season": season, "team": team, "role": role, "name": name})
    tenures = ws.derive_tenures(rows)
    a_oc = [t for t in tenures if t["role"] == "OC" and t["name"] == "Coach A"][0]
    a_hc = [t for t in tenures if t["role"] == "HC" and t["name"] == "Coach A"][0]
    b_hc = [t for t in tenures if t["role"] == "HC" and t["name"] == "Coach B" and t["team"] == "T"][0]
    assert a_oc["start_season"] == 2020 and a_oc["end_season"] == 2021
    assert a_hc["internal_promotion"] is True and a_hc["hc_experience"] is False
    assert b_hc["hc_experience"] is True  # earlier U stint ended 2021


def test_contracts_dedupe_summary_and_contract_events():
    records = [
        {"otc_id": 1, "gsis_id": "00-1", "player": "P One", "position": "QB", "team": "KC",
         "season_history": [
             {"year": "2024", "team": "KC", "cap_number": 20.0, "cash_paid": 25.0, "cap_percent": 0.08},
             {"year": "2025", "team": "KC", "cap_number": 22.0, "cash_paid": 20.0, "cap_percent": 0.08},
             {"year": "2026", "team": "KC", "cap_number": 99.0, "cash_paid": 99.0, "cap_percent": 0.2},
         ],
         "contract_history": [
             {"team": "KC", "contract_type": "Extension", "status": "Extended", "year_signed": 2023,
              "yrs": 5, "total": 250.0, "apy": 50.0, "guarantees": 100.0},
             {"team": "KC", "contract_type": "Practice", "status": "Active", "year_signed": 2024,
              "yrs": 1, "total": 0.1, "apy": 0.1, "guarantees": 0.0},
         ]},
        # duplicate contract row repeats the same season_history
        {"otc_id": 1, "gsis_id": "00-1", "player": "P One", "position": "QB", "team": "KC",
         "season_history": [
             {"year": "2024", "team": "KC", "cap_number": 20.0, "cash_paid": 25.0, "cap_percent": 0.08},
         ],
         "contract_history": [
             {"team": "KC", "contract_type": "Extension", "status": "Extended", "year_signed": 2023,
              "yrs": 5, "total": 250.0, "apy": 50.0, "guarantees": 100.0},
         ]},
        {"otc_id": 2, "gsis_id": None, "player": "P Two", "position": "WR", "team": "KC",
         "season_history": [
             {"year": "2024", "team": "KC", "cap_number": 1.0, "cash_paid": 1.1, "cap_percent": 0.004},
         ],
         "contract_history": []},
    ]
    rows, dups, conflicts = cc.flatten_contracts(records, years=(2024, 2025))
    assert len(rows) == 3 and dups == 1 and conflicts == 0  # 2026 excluded; one duplicate 2024 row
    assert all(r["season"] in (2024, 2025) for r in rows)
    teams = cc.team_season_summary(rows, official_cap={2024: 255.4, 2025: 279.2})
    kc24 = [t for t in teams if t["season"] == 2024 and t["team"] == "KC"][0]
    assert kc24["players"] == 2 and kc24["cap_musd"] == 21.0 and kc24["cash_musd"] == 26.1
    assert kc24["cash_to_cap"] == pytest.approx(26.1 / 21.0, abs=1e-3)
    assert kc24["implied_cap_musd"] == pytest.approx(250.0, abs=0.01)
    assert kc24["cap_share_official"] == pytest.approx(21.0 / 255.4, abs=1e-3)
    events = cc.flatten_contract_events(records, years=(2015, 2025))
    assert len(events) == 2  # duplicate Extension collapsed; Practice kept in events but excluded below
    summ = cc.contract_summary(events)
    ext = [s for s in summ if s["year_signed"] == 2023 and s["contract_type"] == "Extension"][0]
    assert ext["n"] == 1 and ext["median_apy_musd"] == 50.0 and ext["total_guaranteed_musd"] == 100.0
    assert not any(s["contract_type"] == "Practice" for s in summ)
