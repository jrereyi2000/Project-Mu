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


# ==============================================================================================
# Scoring half (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.3–§2.5): cohorts, A1/A2/A6/A7, long_error,
# RPLY fidelity. Synthetic retained-history dicts and a miniature on-disk RPLY fixture only.
# ==============================================================================================
from engines.tuning import progression_long as pl

HORIZON_LAST = 2046          # 20 seasons from the synthetic league's 2027


def _spec(pid, entry=2027, length=4, group="QB", engine_position="QB", draft_round=1, origin="generated",
          age0=22, games=10, starter=True, completed=True, ovr=75):
    return {"pid": pid, "entry": entry, "length": length, "group": group, "engine_position": engine_position,
            "draft_round": draft_round, "origin": origin, "age0": age0, "games": games, "starter": starter,
            "completed": completed, "ovr": ovr}


def _history(specs, last=HORIZON_LAST):
    """A retained-history dict in progression_fit.replay(..., retain_players=True) shape: one player_seasons
    record per active player per season from his entry, plus one exits_detail record at the end of a completed
    career. A career longer than the horizon is censored by construction."""
    seasons = {y: [] for y in range(2027, last + 1)}
    exits = {y: [] for y in seasons}
    for s in specs:
        for k in range(s["length"]):
            y = s["entry"] + k
            if y not in seasons:
                break
            seasons[y].append({
                "pid": s["pid"], "season": y, "age": s["age0"] + k, "ovr": s["ovr"],
                "years_pro": k, "position": s["engine_position"], "engine_position": s["engine_position"],
                "group": s["group"], "team": 0, "starter": s["starter"], "games": s["games"],
                "draft_round": s["draft_round"], "draft_pick": None, "origin": s["origin"],
                "entry_season": s["entry"]})
        if s["completed"] and s["entry"] + s["length"] - 1 in exits:
            y = s["entry"] + s["length"] - 1
            exits[y].append({"pid": s["pid"], "season": y, "age": s["age0"] + s["length"] - 1,
                             "ovr": s["ovr"], "years_pro": s["length"] - 1,
                             "position": s["engine_position"], "engine_position": s["engine_position"],
                             "group": s["group"], "forced": False})
    out = []
    for y in sorted(seasons):
        out.append({"season": y, "player_seasons": seasons[y], "exits_detail": exits[y],
                    "shape": {"count_90_plus": 40, "avg_ovr": 72.0, "avg_age": 27.0},
                    "exits": len(exits[y]), "rookies": len(exits[y])})
    return {"players": 2000, "seasons": out}


def _targets(**over):
    t = {
        "career_length": {"drafted": {"QB": {"median": 6.0}}},
        "retirement_age": {"drafted": {"QB": {"median": 29.12}}},
        "draft_by_round": {"1": {"share_started_2plus": 0.85}, "2": {"share_started_2plus": 0.65}},
        "rookie_usage": {"n": 100, "median_games": 9.0, "share_8plus": 0.558, "share_12plus": 0.364},
    }
    for key, value in over.items():
        t[key] = value
    return t


def _by_gate(detail):
    return {g["gate"]: g for g in detail}


# ---------- A1/A2: hand-computed career lengths and retirement ages ----------

def test_cohorts_qb_career_lengths_and_ages():
    # Twenty drafted QBs with completed careers of 3..7 seasons (four of each): median length 5, mean 5,
    # median age at the last season 22 + 5 - 1 = 26.
    specs = [_spec(pid, length=length) for pid, length in enumerate([3, 4, 5, 6, 7] * 4, start=1)]
    co = pl.cohorts(_history(specs))
    qb = co["A1"]["groups"]["QB"]
    assert (qb["n_completed"], qb["n_censored"]) == (20, 0)
    assert qb["median"] == 5.0 and qb["mean"] == 5.0
    assert qb["km_median"] == 5.0 and qb["censored_share"] == 0.0
    assert co["A1"]["pooled"]["median"] == 5.0
    assert (co["A2"]["groups"]["QB"]["n"], co["A2"]["groups"]["QB"]["median"]) == (20, 26.0)

    gates = _by_gate(pl.gate_detail(co, _targets()))
    a1, a2 = gates["A1.QB"], gates["A2.QB"]
    assert a1["target"] == 6.0 and a1["tolerance"] == 1.5        # QB uses the long A1 tolerance
    assert a1["observed"] == 5.0 and a1["error"] == round(1 / 1.5, 4) and a1["status"] == "PASS"
    assert a2["observed"] == 26.0 and a2["status"] == "FAIL"      # |26 - 29.12| / 1.5 > 1


# ---------- A6: drafted cohorts by round and the monotonic check ----------

def test_a6_by_round_shares_and_monotonic():
    specs = ([_spec(pid, group="QB", engine_position="QB", draft_round=1, games=12, starter=True)
              for pid in range(1, 21)]
             + [_spec(pid, group="RB", engine_position="HB", draft_round=2, games=12, starter=False)
                for pid in range(21, 41)])
    co = pl.cohorts(_history(specs))
    assert co["A6"]["P1"][1]["n"] == 20 and co["A6"]["P1"][1]["share_started_2plus"] == 1.0
    assert co["A6"]["P1"][2]["n"] == 20 and co["A6"]["P1"][2]["share_started_2plus"] == 0.0
    gates = _by_gate(pl.gate_detail(co, _targets(draft_by_round={
        "1": {"share_started_2plus": 0.85}, "2": {"share_started_2plus": 0.65}})))
    assert gates["A6.round1"]["error"] == round(0.15 / 0.10, 4) and gates["A6.round1"]["status"] == "FAIL"
    assert gates["A6.round2"]["error"] == 5.0                    # |0 - 0.65| / 0.10 = 6.5, capped at 5
    assert gates["A6.monotonic"]["status"] == "PASS" and gates["A6.monotonic"]["error"] == 0.0


# ---------- A7: rookie games distribution ----------

def test_a7_rookie_games_distribution():
    games = [0, 4, 6, 8, 10, 12, 14, 16] * 2 + [9, 9, 9, 11]   # 20 players, hand-computed below
    specs = [_spec(pid, group="WR", engine_position="WR", draft_round=1, games=g, starter=g >= 8)
             for pid, g in enumerate(games, start=1)]
    a7 = pl.cohorts(_history(specs))["A7"]
    assert a7["n"] == 20
    assert a7["median_games"] == 9.0                              # 10th and 11th values are both 9
    assert a7["share_8plus"] == 0.7                               # 14 of 20 have 8+
    assert a7["share_12plus"] == 0.3                              # 6 of 20 have 12+
    gates = _by_gate(pl.gate_detail(pl.cohorts(_history(specs)), _targets()))
    assert gates["A7.median_games"]["status"] == "PASS" and gates["A7.median_games"]["error"] == 0.0
    assert gates["A7.share_8plus"]["error"] == round(abs(0.7 - 0.558) / 0.10, 4)


def test_a7_excludes_ol_and_undrafted():
    specs = ([_spec(pid, group="OL", engine_position="LT", draft_round=1) for pid in range(1, 6)]
             + [_spec(pid, group="QB", engine_position="QB", draft_round=None) for pid in range(6, 11)])
    a7 = pl.cohorts(_history(specs))["A7"]
    assert a7["n"] == 0 and a7["median_games"] is None
    gates = _by_gate(pl.gate_detail(pl.cohorts(_history(specs)), _targets()))
    assert gates["A7.median_games"]["status"] == "NOT MEASURED"


# ---------- censoring and the runway rule ----------

def test_censoring_runway_and_km_sensitivity():
    specs = [
        _spec(1, entry=2027, length=10, completed=True),    # completed, 10 seasons
        _spec(2, entry=2027, length=16, completed=True),    # completed, 16 seasons
        _spec(3, entry=2027, length=HORIZON_LAST - 2027 + 1, completed=False),   # survives the horizon
        _spec(4, entry=2040, length=6, completed=True),     # late entrant: only 7 seasons of runway, excluded
    ]
    co = pl.cohorts(_history(specs))
    qb = co["A1"]["groups"]["QB"]
    assert (qb["n_completed"], qb["n_censored"]) == (2, 1)
    assert qb["median"] == 13.0 and qb["censored_share"] == round(1 / 3, 4)
    assert qb["km_median"] == 16.0        # S: 2/3 after 10, 1/3 after 16 -> median 16, not the completed 13
    assert co["A1"]["pooled"]["n_completed"] == 2
    # the late entrant is in the population but not the A1 cohort
    assert co["population"]["generated_drafted"] == 4


def test_not_measured_below_min_cohort_is_penalised():
    specs = [_spec(pid, length=length) for pid, length in enumerate([3, 4, 5, 6, 7], start=1)]
    gates = _by_gate(pl.gate_detail(pl.cohorts(_history(specs)), _targets(
        draft_by_round={}, rookie_usage={"n": 1024, "median_games": 3.0, "share_8plus": 0.5,
                                        "share_12plus": 0.3})))
    # n=5 keeps every gate below MIN_COHORT: A1, A2, A7 (three gates) and the monotonic check
    assert gates["A1.QB"]["status"] == "NOT MEASURED"
    assert gates["A2.QB"]["status"] == "NOT MEASURED"
    assert gates["A7.median_games"]["status"] == "NOT MEASURED"
    assert gates["A6.monotonic"]["status"] == "NOT MEASURED"
    value, penalised = pl.long_error(list(gates.values()))
    assert set(penalised) == {"A1.QB", "A2.QB", "A6.monotonic", "A7.median_games", "A7.share_8plus",
                              "A7.share_12plus"}
    assert value == 2.0                                          # only penalties: every gate NOT MEASURED


# ---------- P1 vs P2 started proxies ----------

def test_p1_p2_divergence_starter_with_under_eight_games():
    # fifteen starters with 5 games a season: starter every season (P2 counts them), never 8+ games (P1 does not)
    specs = [_spec(pid, group="WR", engine_position="WR", draft_round=1, games=5, starter=True)
             for pid in range(1, 16)]
    co = pl.cohorts(_history(specs))
    assert co["A6"]["P1"][1]["share_started_2plus"] == 0.0
    assert co["A6"]["P2"][1]["share_started_2plus"] == 1.0
    p1 = _by_gate(pl.gate_detail(co, _targets(), proxy="P1"))
    p2 = _by_gate(pl.gate_detail(co, _targets(), proxy="P2"))
    assert p1["A6.round1"]["observed"] == 0.0 and p2["A6.P2.round1"]["observed"] == 1.0


# ---------- gate error cap and the NOT MEASURED penalty ----------

def test_gate_error_cap_and_not_measured_penalty():
    assert pl.long_error([{"gate": "A1.QB", "status": "FAIL", "error": 9.0}]) == (5.0, [])
    assert pl.long_error([{"gate": "A7.share_8plus", "status": "NOT MEASURED", "error": None}]) == (2.0,
                                                                                                  ["A7.share_8plus"])
    value, penalised = pl.long_error([{"gate": "A1.QB", "status": "FAIL", "error": 9.0},
                                      {"gate": "A1.P", "status": "NOT MEASURED", "error": None}])
    assert value == 3.5 and penalised == ["A1.P"]
    assert pl.long_error([]) == (None, [])


# ---------- end to end: replay(..., retain_players=True) -> cohorts() ----------

def test_cohorts_from_a_real_replay():
    history = pf.replay(_retained_league(), seasons=3, hold_shape=False, retain_players=True)
    co = pl.cohorts(history)
    assert co["horizon"]["first_season"] == FIRST_SEASON
    assert co["horizon"]["last_season"] == FIRST_SEASON + 2
    assert co["population"]["players"] == 6                      # 4 snapshot careers + 2 generated replacements
    assert co["population"]["generated"] == 2                     # U1's fixture: one replacement a season, two seen
    assert co["population"]["snapshot"] == 4
    assert co["population"]["generated_drafted"] == 2             # the source rookie is a round-3 QB
    assert co["A1"]["groups"] == {}                               # no 12-season runway inside 3 seasons
    assert co["A7"]["n"] == 2 and co["A7"]["median_games"] is not None
    assert co["A6"]["P1"] == {}                                   # 4-season runway rule: entry 2028/2029, no
    gates = _by_gate(pl.gate_detail(co, _targets(draft_by_round={"3": {"share_started_2plus": 0.48}})))
    assert gates["A6.round3"]["status"] == "NOT MEASURED"
    assert "A6.round3" in pl.long_error(list(gates.values()))[1]


# ---------- RPLY fidelity on a miniature on-disk fixture ----------

def test_fidelity_reader_miniature(tmp_path):
    def decisions(year, newcomers, drafted, undrafted, slots):
        return {"observed": {"player_inflow": {"seasons": {str(year): {
            "newcomers": newcomers, "drafted": drafted, "undrafted": undrafted,
            "veteran_newcomers": newcomers - drafted - undrafted, "roster_slots": slots}}},
            "career_length": {"drafted": {"QB": {"median": 11.0}}},
            "retirement_age": {"drafted": {"QB": {"median": 32.0}}}}}

    (tmp_path / "decisions_2027.json").write_text(json.dumps(decisions(2027, 419, 247, 139, 2660)))
    (tmp_path / "decisions_2028.json").write_text(json.dumps(decisions(2028, 390, 227, 142, 2771)))
    (tmp_path / "season_2027.md").write_text("# Tuning comparison: season 2027\n\n- players with lines: 2011\n")
    (tmp_path / "season_2028.md").write_text("# Tuning comparison: season 2028\n\n- players with lines: 2001\n")
    # 20 completed one-season careers entering each of 2027, 2028 and 2029: exits and rookies are 20 a season
    specs = [_spec(pid, entry=2027 + (pid - 1) // 20, length=1) for pid in range(1, 61)]
    history = _history(specs)
    history["players"] = 2000
    fid = pl.fidelity(history, rply_dir=str(tmp_path))

    assert fid["available"] is True
    first = fid["inflow"][0]
    assert (first["replay_season"], first["exits"], first["rply_newcomers"]) == (2027, 20, 419)
    assert first["ratio_exits"] == round(20 / 419, 3)
    assert fid["inflow"][1]["ratio_rookies"] == round(20 / 390, 3)
    assert fid["inflow"][2]["status"] == "NOT AVAILABLE"
    assert fid["roster"]["2027"]["ratio"] == round(2000 / 2660, 3)
    assert fid["shape"][0]["status"] == "NOT AVAILABLE"           # no snapshot fixture: reported, never raised
    assert fid["with_lines"][0]["rply_players_with_lines"] == 2011
    unchecked = {item["gate"] for item in fid["unchecked"]}
    assert {"A3", "A4.in_season", "A5", "completed_games"} <= unchecked

    text = "\n".join(pl.format_fidelity(fid))
    assert "NOT CHECKED" in text and "completed_games" in text and "419" in text
    assert "| 2027 | 20 | 20 | 2027 | 419 | 247 | 139 | 0.048 | 0.048 |" in text


def test_cli_refuses_without_measure_only(tmp_path, monkeypatch):
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps({"season": {}, "players": []}))

    def _bomb(*args, **kwargs):
        raise AssertionError("a run without --measure-only must not replay")

    monkeypatch.setattr(pf, "replay", _bomb)
    assert pl.main([str(path)]) == 2
