"""Retained replay histories, draft facts and the snapshot census (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.1, §4).

Synthetic leagues and snapshots only: no snapshot files from data/, no database. The scoring half of the long fit
(cohorts, A1/A2/A6/A7) is added by its own unit alongside these tests.
"""
import json

from engines.tuning import progression_fit as pf

FIRST_SEASON = 2027          # league calendar_year 2026 -> replay seasons 2027, 2028, 2029


# ---------- a small synthetic _league (the format league_from_snapshot returns) ----------

def _player(pid, team, position, engine_position, group, age, ovr, years_pro,
            draft_round=None, draft_pick=None, dev="Normal"):
    return {"pid": pid, "team": team, "position": position, "engine_position": engine_position, "group": group,
            "age": age, "ovr": ovr, "dev": dev, "years_pro": years_pro, "last_games": None, "last_prod": None,
            "draft_round": draft_round, "draft_pick": draft_pick}


def _league(players, rookies, calendar_year=2026):
    return {"_league": True, "players": players, "rookies": rookies, "calendar_year": calendar_year,
            "last_year": calendar_year, "injury_share": 0.0, "games": {"starter": 16.0, "backup": 8.0},
            "cut_line": {g: 50.0 for g in ("QB", "RB", "REC", "OL")}, "shape": pf.league_shape(players)}


def _retained_league():
    """Four players and a one-man reference rookie class. The class's source is itself above the retire age, so
    every season has exactly one leaver — the forced age exit — and the replacement is forced again next season.
    `_exit_factor` sizes expected exits to the class (one) minus the forced (one), i.e. zero, so no random exit can
    happen: every exit is hand-computable and the replay stays deterministic."""
    players = [
        _player(1, 0, "QB", "QB", "QB", 40, 70, 15, draft_round=1, draft_pick=1),
        _player(2, 0, "HB", "HB", "RB", 25, 82, 4, draft_round=3, draft_pick=70),
        _player(3, 1, "WR", "WR", "REC", 26, 80, 5),                       # undrafted
        _player(4, 2, "LT", "LT", "OL", 27, 78, 6, draft_round=7, draft_pick=220),
    ]
    rookies = [{"position": "QB", "engine_position": "QB", "group": "QB", "age": 40, "ovr": 75, "dev": "Normal",
                "draft_round": 3, "draft_pick": 88}]
    return _league(players, rookies)


def _rets(history):
    return [r for season in history["seasons"] for r in season["player_seasons"]]


def test_retained_history_shape_and_records():
    history = pf.replay(_retained_league(), seasons=3, hold_shape=False, retain_players=True)
    seasons = history["seasons"]
    assert [s["season"] for s in seasons] == [2027, 2028, 2029]
    for s in seasons:
        # everyone on the roster at the top, leavers included
        assert len(s["player_seasons"]) == 4
        assert len(s["exits_detail"]) == 1
        assert set(s["player_seasons"][0]) == {
            "pid", "season", "age", "ovr", "years_pro", "position", "engine_position", "group", "team",
            "starter", "games", "draft_round", "draft_pick", "origin", "entry_season"}
        assert set(s["exits_detail"][0]) == {
            "pid", "season", "age", "ovr", "years_pro", "position", "engine_position", "group", "forced"}
        for r in s["player_seasons"]:
            assert r["season"] == s["season"]
            assert isinstance(r["starter"], bool)
            assert isinstance(r["games"], int) and 0 <= r["games"] <= 17
        assert s["exits_detail"][0]["season"] == s["season"]
        assert s["exits_detail"][0]["forced"] is True


def test_retained_history_off_by_ones():
    history = pf.replay(_retained_league(), seasons=3, hold_shape=False, retain_players=True)
    seasons = history["seasons"]
    by_pid = {}
    for r in _rets(history):
        by_pid.setdefault(r["pid"], []).append(r)

    # The snapshot's 40-year-old QB was on the roster at the 2027 top (so he has games that season), then left.
    first = seasons[0]
    assert first["exits_detail"][0]["pid"] == 1
    assert first["exits_detail"][0]["age"] == 40
    assert first["exits_detail"][0]["years_pro"] == 15
    assert 1 in [r["pid"] for r in first["player_seasons"]]
    assert [r["season"] for r in by_pid[1]] == [2027]          # last season = the top he was last recorded at
    assert by_pid[1][0]["entry_season"] == FIRST_SEASON - 15   # snapshot origin: first replay season - years_pro
    assert by_pid[1][-1]["season"] - by_pid[1][-1]["entry_season"] + 1 == 16

    # A generated rookie is created at a season's end, first appears at the next season's top, and is recorded at
    # the top of the season he leaves (the same off-by-one as a snapshot leaver). Here the class's source is above
    # the retire age, so each replacement lives exactly one recorded season before the forced exit.
    generated = sorted(pid for pid, rs in by_pid.items() if rs[0]["origin"] == "generated")
    assert len(generated) == 2   # the third replacement is created after the last season and never appears
    first_gen = by_pid[generated[0]]
    assert [r["season"] for r in first_gen] == [2028]
    assert first_gen[0]["entry_season"] == 2028
    assert first_gen[0]["years_pro"] == 0
    assert first_gen[-1]["season"] - first_gen[0]["entry_season"] + 1 == 1
    assert [r["season"] for r in by_pid[generated[1]]] == [2029]
    assert by_pid[generated[1]][0]["season"] - by_pid[generated[1]][0]["entry_season"] + 1 == 1

    # A staying snapshot player: same approximation, and his career length grows a season at a time.
    assert [r["season"] for r in by_pid[2]] == [2027, 2028, 2029]
    assert {r["entry_season"] for r in by_pid[2]} == {FIRST_SEASON - 4}
    assert by_pid[2][-1]["season"] - by_pid[2][-1]["entry_season"] + 1 == 7


def test_default_replay_has_no_per_player_records():
    history = pf.replay(_retained_league(), seasons=2, hold_shape=False)
    assert set(history) == {"start", "seasons", "players", "calendar_year", "seed", "hold_shape", "role_games",
                            "injury_share", "last_year"}
    for s in history["seasons"]:
        assert set(s) == {"season", "shape", "exits", "rookies", "league_term", "star_term", "retention", "games"}
        assert "player_seasons" not in s and "exits_detail" not in s


def test_generated_rookie_inherits_source_draft_facts():
    league = _retained_league()
    league["rookies"] = [{**league["rookies"][0], "draft_round": 2, "draft_pick": 45}]
    history = pf.replay(league, seasons=2, hold_shape=False, retain_players=True)
    generated = [r for r in _rets(history) if r["origin"] == "generated"]
    assert generated
    assert all((r["draft_round"], r["draft_pick"]) == (2, 45) for r in generated)


def test_undrafted_generated_rookie_stays_undrafted():
    league = _retained_league()
    league["rookies"] = [{**league["rookies"][0], "draft_round": None, "draft_pick": None}]
    history = pf.replay(league, seasons=2, hold_shape=False, retain_players=True)
    generated = [r for r in _rets(history) if r["origin"] == "generated"]
    assert generated
    assert all(r["draft_round"] is None and r["draft_pick"] is None for r in generated)


# ---------- league_from_snapshot draft facts + the snapshot census ----------

def _snap_player(pgid, team, position, age, years_pro, overall, draft_round=None, draft_pick=None):
    return {"pgid": pgid, "team_index": team, "position": position, "age": age, "years_pro": years_pro,
            "overall": overall, "status": "Signed", "dev_trait": "Normal", "season_stats": [], "injury": {},
            "draft_round": draft_round, "draft_pick": draft_pick}


def _snapshot():
    return {"season": {"calendar_year": 2026, "franchise_year": 2026, "week_type": "OffSeason"},
            "players": [
                _snap_player(1, 1, "QB", 26, 4, 80, draft_round=1, draft_pick=1),
                _snap_player(2, 2, "WR", 22, 0, 75, draft_round=0, draft_pick=0),      # 0 -> None, as the reader
                _snap_player(3, 0, "HB", 22, 0, 72, draft_round=5, draft_pick=150),
                _snap_player(4, 32, "K", 30, 8, 78, draft_round=7, draft_pick=250),    # not rostered (team 32)
            ]}


def test_league_from_snapshot_retains_draft_facts():
    league = pf.league_from_snapshot(_snapshot())
    by_pid = {p["pid"]: p for p in league["players"]}
    assert set(by_pid) == {1, 2, 3}
    assert (by_pid[1]["draft_round"], by_pid[1]["draft_pick"]) == (1, 1)
    assert (by_pid[2]["draft_round"], by_pid[2]["draft_pick"]) == (None, None)
    assert (by_pid[3]["draft_round"], by_pid[3]["draft_pick"]) == (5, 150)
    rookies = {r["position"]: r for r in league["rookies"]}
    assert set(rookies) == {"WR", "HB"}
    assert (rookies["WR"]["draft_round"], rookies["WR"]["draft_pick"]) == (None, None)
    assert (rookies["HB"]["draft_round"], rookies["HB"]["draft_pick"]) == (5, 150)


def test_census_cli_shape(tmp_path, capsys, monkeypatch):
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(_snapshot()))

    def _bomb(*args, **kwargs):
        raise AssertionError("--census must neither replay nor write the fit output")

    monkeypatch.setattr(pf, "replay", _bomb)
    monkeypatch.setattr(pf, "write_fit", _bomb)
    # Needs neither --seasons nor --budget.
    assert pf.main([str(path), "--census"]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    end = out.index("}")
    census = json.loads("\n".join(out[:end + 1]))
    assert census["players_total"] == 4
    assert census["rostered"] == 3
    assert census["reference_rookies"] == 2
    facts = census["draft_facts"]
    assert facts["drafted_1_7"] == 1
    assert facts["per_round"] == {"1": 0, "2": 0, "3": 0, "4": 0, "5": 1, "6": 0, "7": 0}
    assert facts["undrafted_or_unset"] == 1
    assert out[end + 1].startswith("census: 4 players, 3 rostered, 2 reference rookies")
