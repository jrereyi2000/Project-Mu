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
            "starter", "games", "draft_round", "draft_pick", "source_id", "origin", "entry_season"}
        assert set(s["exits_detail"][0]) == {
            "pid", "season", "age", "ovr", "years_pro", "position", "engine_position", "group", "forced",
            "release"}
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
          age0=22, games=10, starter=True, completed=True, ovr=75, source_id=None):
    return {"pid": pid, "entry": entry, "length": length, "group": group, "engine_position": engine_position,
            "draft_round": draft_round, "origin": origin, "age0": age0, "games": games, "starter": starter,
            "completed": completed, "ovr": ovr, "source_id": source_id}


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
                "source_id": s.get("source_id"), "entry_season": s["entry"]})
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
    # U7 HIGH-2: A7 is measured but is not the target's measure, so it is NOT COMPARABLE: the values are kept,
    # the error is not charged, and the would-be error is kept for the report's denominator.
    assert gates["A7.median_games"]["status"] == pl.NOT_COMPARABLE and gates["A7.median_games"]["error"] is None
    assert gates["A7.share_8plus"]["status"] == pl.NOT_COMPARABLE
    assert gates["A7.share_8plus"]["error_if_scored"] == round(abs(0.7 - 0.558) / 0.10, 4)


def test_a7_excludes_ol_and_undrafted():
    specs = ([_spec(pid, group="OL", engine_position="LT", draft_round=1) for pid in range(1, 6)]
             + [_spec(pid, group="QB", engine_position="QB", draft_round=None) for pid in range(6, 11)])
    a7 = pl.cohorts(_history(specs))["A7"]
    assert a7["n"] == 0 and a7["median_games"] is None
    gates = _by_gate(pl.gate_detail(pl.cohorts(_history(specs)), _targets()))
    # no cohort to measure at all, but the gate's status is NOT COMPARABLE (the measure itself is wrong), not
    # NOT MEASURED: A7 is never charged the 2.0 penalty (U7 HIGH-2)
    assert gates["A7.median_games"]["status"] == pl.NOT_COMPARABLE
    assert gates["A7.median_games"]["error"] is None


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
    # n=5 keeps every comparable gate below MIN_COHORT: A1, A2 and the A6 monotonic check (three penalties). A7 is
    # NOT COMPARABLE and is charged nothing (U7 HIGH-2), so it is not in the penalised set.
    assert gates["A1.QB"]["status"] == "NOT MEASURED"
    assert gates["A2.QB"]["status"] == "NOT MEASURED"
    assert gates["A7.median_games"]["status"] == pl.NOT_COMPARABLE
    assert gates["A6.monotonic"]["status"] == "NOT MEASURED"
    value, penalised = pl.long_error(list(gates.values()))
    assert set(penalised) == {"A1.QB", "A2.QB", "A6.monotonic"}
    assert value == 2.0                                          # only penalties: every comparable gate NOT MEASURED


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


# ==============================================================================================
# §2.5 combined score + long-scoring integration in progression_fit.fit (U5). Appended by U5; every
# test above is unchanged.
# ==============================================================================================
import pytest


def _careers():
    """A synthetic career-target block in progression_fit.career_targets() shape (no CSV read)."""
    return {"years_share": {"0": 0.20, "1-2": 0.30, "3-5": 0.30, "6+": 0.20},
            "games_rel": {"0": 1.0, "1-2": 0.85, "3-5": 0.55, "6+": 0.25},
            "retention_biased": {},
            "meta": {"source": "synthetic", "careers": 4, "active": 4, "last_season": 2026}}


def _scored_history(specs, avg_age=27.0):
    """A retained history that progression_fit.score() can also score: a start shape, a per-season shape with a
    years-pro breakdown and an empty games block, so the shape.* and career.* rows are hand-computable. With
    avg_age == 27.0 (the start) the shape error is 0.0; with 28.0 the age row alone is |28-27|/0.5 = 2.0."""
    h = _history(specs)
    h["start"] = {"count_90_plus": 40, "avg_ovr": 72.0, "avg_age": 27.0, "groups": {}}
    for s in h["seasons"]:
        s["shape"] = {"count_90_plus": 40, "avg_ovr": 72.0, "avg_age": avg_age,
                      "years_share": {"0": 0.10, "1-2": 0.30, "3-5": 0.40, "6+": 0.20}, "groups": {}}
        s["games"] = {}
        s["retention"] = {}
    return h


def _five_qbs():
    # five completed careers of 3..7 seasons: every gate's cohort is below MIN_COHORT 15
    return [_spec(pid, length=length) for pid, length in enumerate([3, 4, 5, 6, 7], start=1)]


def test_score_long_is_the_penalty_path_end_to_end():
    history = _scored_history(_five_qbs())
    long = pl.score_long(history, _targets())
    # n=5 for A1/A2/A6/A7 and no measured A6 round: every gate is NOT MEASURED and contributes exactly 2.0
    assert long["long_error"] == 2.0
    assert {"A1.QB", "A2.QB"} <= set(long["penalised"])
    assert long["cohorts"]["A1"]["groups"]["QB"]["n_completed"] == 5
    for gate in long["gates"]:
        assert {"gate", "n", "observed", "target", "tolerance", "error", "status"} <= set(gate)
        if gate["status"] == "NOT MEASURED":
            assert gate["error"] is None and gate["gate"] in long["penalised"]
        else:
            assert gate["gate"] not in long["penalised"]

    comb = pl.combined_score(history, _careers(), _targets())
    assert comb["shape_error"] == 0.0                          # every season matches the start shape
    assert comb["long_error"] == 2.0
    assert comb["score"] == 1.0                                # 0.5 * 0 + 0.5 * 2.0
    assert comb["score"] == round(0.5 * comb["shape_error"] + 0.5 * comb["long_error"], 4)
    assert comb["penalised"] == long["penalised"]
    # the survivor-biased career half is still computed and reported, just excluded from the objective
    assert comb["detail"]["career_error"] > 0
    assert pf.score(history, _careers())[0] == comb["detail"]["legacy_score"]
    assert comb["detail"]["career_rows"]
    assert all(r["key"].startswith("career.") for r in comb["detail"]["career_rows"])
    rows = pl.objective_rows(comb)
    assert {r["key"] for r in rows} >= {"shape.count_90_plus", "shape.avg_age", "long.A1.QB"}
    assert next(r for r in rows if r["key"] == "long.A1.QB")["error"] == 2.0   # the penalty, visible


def test_shape_error_is_the_shape_half_only():
    history = _scored_history([_spec(pid, length=4) for pid in range(1, 21)], avg_age=28.0)
    comb = pl.combined_score(history, _careers(), _targets())
    # count_90_plus matches the start (0.0); mean age is 1.0 above it at AGE_TOL 0.5 -> 2.0; mean of the two rows
    assert comb["shape_error"] == 1.0
    assert {r["key"] for r in comb["detail"]["shape_rows"]} == {"shape.count_90_plus", "shape.avg_age"}
    assert all(r["key"].startswith("shape.") for r in comb["detail"]["shape_rows"])
    assert not any(r["key"].startswith("career.") for r in comb["detail"]["shape_rows"])
    legacy, rows = pf.score(history, _careers())
    assert comb["shape_error"] != legacy                          # legacy mixes the career half in
    assert comb["detail"]["career_error"] == round(
        sum(r["error"] for r in rows if r["key"].startswith("career."))
        / len([r for r in rows if r["key"].startswith("career.")]), 4)


def test_combined_weights_are_arguments_and_a_non_summing_pair_is_refused():
    history = _scored_history([_spec(pid, length=4) for pid in range(1, 21)])
    base = pl.combined_score(history, _careers(), _targets())
    tweaked = pl.combined_score(history, _careers(), _targets(), weights=(0.25, 0.75))
    assert tweaked["score"] == round(0.25 * base["shape_error"] + 0.75 * base["long_error"], 4)
    assert tweaked["detail"]["weights"] == [0.25, 0.75]
    for bad in ((0.6, 0.6), (0.5,), (0.5, 0.4), (1.2, -0.2), ("a", "b")):
        with pytest.raises(ValueError):
            pl.combined_score(history, _careers(), _targets(), weights=bad)
    with pytest.raises(ValueError):
        pl.combine(0.5, 0.5, weights=(0.7, 0.4))


# ---------- fit(): default off is today's behaviour exactly ----------

def test_fit_without_long_scorer_is_unchanged():
    league = _retained_league()
    careers = _careers()
    result = pf.fit(league, budget=4, seed=0, seasons=2, careers=careers, hold_shape=False)
    # Parent-red: with any stray long-scorer handling these fail — the key set gains the combined keys, the
    # evaluations retain player records, and the history entries grow the gate fields.
    assert set(result) == {
        "params", "engine_params", "start_params", "score_before", "score_after", "detail_before", "detail_after",
        "recommended", "evaluations", "budget", "seasons", "seed", "hold_shape", "history", "careers", "league",
        "replay_after"}
    history = pf.replay(league, seasons=2, seed=0, hold_shape=False)
    expected, expected_detail = pf.score(history, careers)
    assert result["score_before"] == expected
    assert result["detail_before"] == expected_detail
    assert result["history"] and all(set(e) == {"eval", "param", "value", "score", "accepted"}
                                     for e in result["history"])
    assert all("player_seasons" not in s and "exits_detail" not in s for s in result["replay_after"])


def test_fit_with_a_long_scorer_searches_the_combined_objective():
    league = _retained_league()
    careers = _careers()
    targets = _targets()
    result = pf.fit(league, budget=4, seed=0, seasons=2, careers=careers, hold_shape=False,
                    long_scorer=lambda h: pl.combined_score(h, careers, targets))
    assert result["combined"] is True
    for key in ("score_before_shape", "score_before_long", "score_before_legacy",
                "score_after_shape", "score_after_long", "score_after_legacy",
                "detail_before_long", "detail_after_long", "detail_before_legacy", "detail_after_legacy",
                "penalised_before", "penalised_after"):
        assert key in result
    assert result["score_before"] == round(0.5 * result["score_before_shape"]
                                          + 0.5 * result["score_before_long"], 4)
    assert result["detail_before_long"] and all(
        {"gate", "n", "observed", "target", "tolerance", "error", "status"} <= set(g)
        for g in result["detail_before_long"])
    assert all("player_seasons" in s for s in result["replay_after"])        # evaluate() retains
    assert result["history"] and all({"gates", "long_error", "shape_error", "penalised"} <= set(e)
                                     for e in result["history"])
    history = pf.replay(league, seasons=2, seed=0, hold_shape=False, retain_players=True)
    assert result["score_before"] == pl.combined_score(history, careers, targets)["score"]

    # The long half really is the objective: with weights (0, 1) every candidate ties at the constant 2.0
    # penalty, so no move is accepted and the score never leaves the long error.
    long_only = pf.fit(league, budget=4, seed=0, seasons=2, careers=careers, hold_shape=False,
                       long_scorer=lambda h: pl.combined_score(h, careers, targets, weights=(0.0, 1.0)))
    assert long_only["score_before"] == long_only["score_after"] == 2.0
    assert long_only["recommended"] == [] and long_only["params"] == {}


def test_measure_report_prints_the_combined_score_beside_the_long_error(monkeypatch, tmp_path):
    history = _scored_history(_five_qbs())
    monkeypatch.setattr(pl.PF, "replay", lambda *args, **kwargs: history)
    report = pl.measure({"_league": True}, seasons=3, seeds=(0, 1), targets=_targets(), careers=_careers(),
                        spike=False, rply_dir=str(tmp_path))
    assert report["long_error"]["pooled"] == 2.0
    comb = report["combined"]
    assert comb["weights"] == [0.5, 0.5]
    assert comb["pooled"] == {"score": 1.0, "shape_error": 0.0, "long_error": 2.0,
                              "gates": comb["pooled"]["gates"], "penalised": report["long_error"]["penalised"],
                              "seeds": 2}
    assert set(comb["by_seed"]) == {0, 1}
    text = pl.format_report(report)
    assert "Combined score (P1): 1.0" in text
    assert "## Combined score (§2.5)" in text
    assert "combined = 0.5 × shape_error + 0.5 × long_error" in text
    assert "A1.QB" in text                                       # the penalised gate is named beside it


# ==============================================================================================
# Wave 3 (U6): LONG_TUNABLES, the CUT_QUANTILE cut-line fix (S10), the long search driver and its
# multi-seed finalist validation. Appended by U6; every test above is unchanged.
# ==============================================================================================
from engines.tuning import long_progression_fit as lf


def _exit_tunable_fixture():
    """One group of 21 QBs above the retire age 37's cliff and below it: pid 1 (OVR 70, 3 years pro) sits between
    the current 0.10 release quantile (70.0) and a raised 0.25 one (80.0); two OVR-65 players are under both lines
    but have `years_pro` 0, so the release rule never applies to them. At the raised line pid 1 is the only player
    who gains CUT_HAZARD, so the exit set can only move by including him."""
    def qb(pid, ovr, years_pro):
        return _player(pid, 0, "QB", "QB", "QB", 26, ovr, years_pro)
    players = [qb(1, 70, 3)] + [qb(2, 65, 0), qb(3, 65, 0)] + [qb(pid, 80, 3) for pid in range(4, 22)]
    rookies = [{"position": "QB", "engine_position": "QB", "group": "QB", "age": 22, "ovr": 70, "dev": "Normal",
                "draft_round": 1, "draft_pick": 1}]
    league = _league(players, rookies)
    league["cut_line"] = {"QB": 70.0}          # exactly what the current 0.10 quantile gives this roster
    return league


def _hash(history):
    return json.dumps(history, sort_keys=True, default=str)


def test_long_tunables_are_the_22_plus_the_7_exit_constants():
    assert len(pf.TUNABLES) == 22 and len(pf.LONG_TUNABLES) == 29
    assert tuple(pf.LONG_TUNABLES[:22]) == tuple(pf.TUNABLES)      # today's 22, unchanged
    exit_spec = {name: (step, lo, hi) for name, step, lo, hi in pf.LONG_TUNABLES[22:]}
    assert exit_spec == {
        "RETIRE_AGE": (1, 35, 40), "RETIRE_AGE_KP": (1, 38, 45), "CUT_QUANTILE": (0.02, 0.02, 0.25),
        "CUT_HAZARD": (0.1, 0.1, 1.2), "EXIT_BASE": (0.01, 0.01, 0.12), "EXIT_PER_YEAR": (0.01, 0.0, 0.15),
        "EXIT_AGE": (1, 26, 33)}
    for name in exit_spec:
        assert pf.get_param(name) is not None                       # a real engines/progression.py constant
    # integers stay integers (patched()/_clamp() type them from the engine's own value)
    for name in ("RETIRE_AGE", "RETIRE_AGE_KP", "EXIT_AGE"):
        assert isinstance(pf.get_param(name), int)
    for name in ("CUT_QUANTILE", "CUT_HAZARD", "EXIT_BASE", "EXIT_PER_YEAR"):
        assert isinstance(pf.get_param(name), float)


def test_cut_quantile_moves_the_exit_set_only_with_the_recompute_fix():
    league = _exit_tunable_fixture()
    hazards = {"CUT_HAZARD": 1.2, "EXIT_BASE": 0.01}                # both inside the LONG_TUNABLES bounds

    # S10 parent-red: with the fix off, patching CUT_QUANTILE is a no-op — the snapshot line is passed unchanged,
    # so the whole replay is byte-identical to the unpatched one. This is the assertion the old code fails as a
    # "CUT_QUANTILE changes the exit set" test: on the pre-U6 code the two replays are identical.
    plain = pf.replay(league, seasons=2, seed=0, hold_shape=False, retain_players=True)
    patched_off = pf.replay(league, seasons=2, seed=0, hold_shape=False, retain_players=True,
                            params={"CUT_QUANTILE": 0.25})
    assert _hash(patched_off) == _hash(plain)

    # At the engine's current quantile the fix reproduces the snapshot's line exactly: still byte-identical.
    current = pf.replay(league, seasons=2, seed=0, hold_shape=False, retain_players=True,
                        recompute_cut_line=True)
    assert _hash(current) == _hash(plain)

    base = pf.replay(league, seasons=2, seed=0, hold_shape=False, retain_players=True, recompute_cut_line=True,
                     params=hazards)
    moved = pf.replay(league, seasons=2, seed=0, hold_shape=False, retain_players=True, recompute_cut_line=True,
                      params={**hazards, "CUT_QUANTILE": 0.25})
    base_exits = [[r["pid"] for r in season["exits_detail"]] for season in base["seasons"]]
    moved_exits = [[r["pid"] for r in season["exits_detail"]] for season in moved["seasons"]]
    assert base_exits == [[21], [3, 14]]                           # the 0.10 line: pid 1 is not released
    assert moved_exits[0] == [1]                                   # the 0.25 line: pid 1 is released and leaves
    assert 1 not in base_exits[0] and 1 in moved_exits[0]
    # the same patched values with the flag off are still the old (no-op) exit set
    off = pf.replay(league, seasons=2, seed=0, hold_shape=False, retain_players=True, params={**hazards,
                                                                                             "CUT_QUANTILE": 0.25})
    assert [[r["pid"] for r in season["exits_detail"]] for season in off["seasons"]] == base_exits


def _driver_targets():
    return _targets()


def test_driver_search_never_emits_a_param_outside_long_tunables():
    league = _retained_league()
    known = {name for name, *_ in pf.TUNABLES}
    result = lf.search(league, seasons=2, budget=5, seeds=(0,), workers=1, targets=_targets(),
                       careers=_careers(), include_exit=False, hold_shape=False)
    assert result["spec"] == [name for name, *_ in pf.TUNABLES]
    assert "CUT_QUANTILE" not in result["spec"] and "RETIRE_AGE" not in result["spec"]
    assert result["evaluations"] <= 5
    assert all(record["param"] in known for record in result["history"])
    assert set(result["params"]) <= known
    assert all(name in known for finalist in result["finalists"] for name in finalist["params"])
    # the full spec is the 29 LONG_TUNABLES, exit constants included (the driver's default)
    assert [name for name, *_ in lf.tunable_spec(include_exit=True)] == [name for name, *_ in pf.LONG_TUNABLES]


def test_finalist_validation_one_row_per_seed_and_seed_fragile_winner_is_downgraded():
    def payload(score):
        return {"score": score, "shape_error": 0.5, "long_error": score, "legacy_score": 9.0, "exits": 100}

    def evaluate_fn(tasks):
        out = []
        for params, seed in tasks:
            if params.get("AGE_BAND_OFFSET[0]"):
                out.append(payload({0: 0.8, 1: 2.2, 2: 2.4}[seed]))     # wins on the search seed only
            else:
                out.append(payload({0: 1.0, 1: 0.5, 2: 0.6}[seed]))
        return out

    finalists = [{"name": "winner", "params": {"AGE_BAND_OFFSET[0]": 0.2}}, {"name": "incumbent", "params": {}}]
    rows = lf.validate_finalists(finalists, (0, 1, 2), evaluate_fn)
    assert [len(row["per_seed"]) for row in rows] == [3, 3]         # one row per seed
    winner, incumbent = rows
    assert winner["verdict"] == "single-seed only"
    assert winner["seeds_improved"] == 1 and winner["seeds"] == 3
    assert [p["gain"] for p in winner["per_seed"]] == [0.2, -1.7, -1.8]
    assert winner["mean_long_error"] == round((0.8 + 2.2 + 2.4) / 3, 4)
    assert winner["max_long_error"] == 2.4
    assert incumbent["verdict"] == "incumbent (baseline)"
    assert [p["gain"] for p in incumbent["per_seed"]] == [0.0, 0.0, 0.0]

    def stable(tasks):
        return [payload(0.8 if params.get("AGE_BAND_OFFSET[0]") else 1.0) for params, _seed in tasks]

    stable_rows = lf.validate_finalists(finalists, (0, 1, 2), stable)
    assert stable_rows[0]["verdict"] == "survives all seeds" and stable_rows[0]["mean_gain"] == 0.2


def _driver_result(fidelity=None):
    """A minimal report-shaped result (no search): enough for format_report, as the U6 report test needs."""
    components = {"score": 1.0, "shape_error": 0.6, "long_error": 1.4, "legacy_score": 2.0,
                  "career_error": 2.6, "penalised": 0, "exits": 400}
    return {
        "league": {"players": 2310, "rookies": 339, "calendar_year": 2026, "last_year": 2026},
        "meta": {"snapshot": "synthetic"}, "seasons": 20, "search_seed": 0, "seeds": [0, 1], "hold_shape": True,
        "proxy": "P1", "spec": [name for name, *_ in pf.LONG_TUNABLES], "include_exit": True, "budget": 60,
        "evaluations": 60, "workers": 14, "score_before": 1.1, "score_after": 1.0,
        "components_before": dict(components, score=1.1), "components_after": components,
        "params": {"CUT_QUANTILE": 0.12}, "engine_params": {"CUT_QUANTILE": 0.10},
        "acceptance": [{"pass": 1, "param": "CUT_QUANTILE", "value": 0.12, "score": 1.0, "note": "accepted"}],
        "passes": [{"pass": 1, "incumbent": 1.1, "accepted": {"param": "CUT_QUANTILE", "value": 0.12},
                    "candidates": [{"param": "CUT_QUANTILE", "sign": 1, "value": 0.12, "incumbent_value": 0.10,
                                    "score": 1.0, "shape_error": 0.6, "long_error": 1.4, "exits": 400}]}],
        "finalist_rows": [{"name": "winner", "params": {"CUT_QUANTILE": 0.12},
                           "per_seed": [{"seed": 0, "score": 1.0, "long_error": 1.4},
                                        {"seed": 1, "score": 1.05, "long_error": 1.5}],
                           "mean_score": 1.025, "mean_long_error": 1.45, "max_long_error": 1.5,
                           "mean_gain": 0.05, "min_gain": 0.01, "seeds_improved": 2, "seeds": 2,
                           "verdict": "survives all seeds"}],
        "gates": [{"gate": "A1.QB", "group": "QB", "round": None, "n": 257, "observed": 7.0, "target": 6.0,
                   "tolerance": 1.5, "error_before": 0.6667, "error_after": 0.6667,
                   "status_before": "PASS", "status_after": "PASS"}],
        "fidelity": fidelity, "applied": False, "warning_s8": lf.S8_WARNING,
        "cost": {"search_wall_s": 120.0, "validation_wall_s": 40.0, "report_wall_s": 30.0, "wall_s": 190.0,
                 "search_replays": 60, "finalist_replays": 10, "report_replays": 2, "workers": 14},
    }


def test_report_carries_applied_false_the_s8_warning_and_the_fidelity_summary(tmp_path):
    text = lf.format_report(_driver_result())
    assert "`applied: false`" in text
    assert "## Exit warning" not in text and lf.S8_WARNING in text
    assert "who exits is tuned, how many is pinned to the reference class" in text
    assert "Batch scores are therefore not bit-comparable" in text
    assert "Measurement report not found" in text                     # no report: the caveat, never invented numbers
    assert "A1.QB" in text and "single-seed only" in text
    assert "projection-only" in text

    measure = tmp_path / "progression_long_measure.md"
    measure.write_text("# measurement\n\n- Snapshot: `p5-02/snapshot.json`\n"
                       "- Measured cost: **5.80 s/season**\n- **Long error (P1): 1.3299**\n"
                       "- **`applied: false`** — nothing was written\n\nother prose\n")
    fid = lf.read_fidelity(str(measure))
    assert fid["lines"][0] == "- Snapshot: `p5-02/snapshot.json`"
    assert any("5.80 s/season" in line for line in fid["lines"])
    assert lf.read_fidelity(str(tmp_path / "missing.md")) is None
    carried = lf.format_report(_driver_result(fidelity=fid))
    assert "5.80 s/season" in carried and "Measurement report not found" not in carried


def test_single_seed_only_winner_is_not_recommended_and_reformat_says_so(tmp_path, capsys):
    """M-4560 F1: the multi-seed rule rejects the search-seed winner, so the report and JSON must recommend nothing
    and list the move only under 'Search-seed winner (not recommended)'. Reformatting a stored report replays
    nothing and keeps every number."""
    result = _driver_result()
    row = result["finalist_rows"][0]
    row.update({"verdict": "single-seed only", "seeds_improved": 1, "seeds": 2, "mean_gain": -0.0085,
                "mean_long_error": 1.2682})
    assert lf.derive_recommended(result) == {}
    text = lf.format_report(result)
    assert "No constant recommended" in text
    assert "single-seed only" in text
    assert "## Search-seed winner (not recommended)" in text
    assert "1/2 seeds improved" in text
    assert "| `CUT_QUANTILE` | 0.1 | 0.12 |" in text
    assert "## Recommended constants\n\n| constant | engine now | recommended |" not in text
    assert "at the search seed" in text

    fit = tmp_path / "progression_long_fit.json"
    fit.write_text(json.dumps(result))
    assert lf.main(["--reformat", str(fit)]) == 0
    out = capsys.readouterr().out
    assert "0 constants recommended" in out
    payload = json.loads(fit.read_text())
    assert payload["recommended"] == {}
    assert payload["params"] == {"CUT_QUANTILE": 0.12} and payload["score_before"] == 1.1
    assert "No constant recommended" in fit.with_suffix(".md").read_text()

    stable = _driver_result()                       # the same winner surviving all seeds is recommended
    assert lf.derive_recommended(stable) == {"CUT_QUANTILE": 0.12}
    assert "| constant | engine now | recommended |" in lf.format_report(stable)


def test_driver_cli_proof_mode_runs_end_to_end(tmp_path):
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps(_snapshot()))
    targets = tmp_path / "targets.json"
    targets.write_text(json.dumps(_driver_targets()))
    out = tmp_path / "fit.json"
    assert lf.main([str(snapshot), "--seasons", "1", "--budget", "2", "--seeds", "0", "--workers", "1",
                    "--targets", str(targets), "--no-exit-tunables", "--out", str(out),
                    "--fidelity-report", str(tmp_path / "none.md")]) == 0
    payload = json.loads(out.read_text())
    assert payload["applied"] is False and payload["meta"]["applied"] is False
    assert set(payload["params"]) <= {name for name, *_ in pf.TUNABLES}
    assert payload["include_exit"] is False and payload["cost"]["search_replays"] == payload["evaluations"]
    assert out.with_suffix(".md").exists()


# ==============================================================================================
# U7 (audit fixes): exits split by release/hazard/forced (HIGH-1), A7 NOT COMPARABLE (HIGH-2), A6
# with/without K/P and source-pool flags (HIGH-3), the health mapping (MED-6), report wording, and the
# real-snapshot fast-path / K/P census checks (LOW-9). Appended by U7; the assertions updated above are
# only the ones whose key set or fixed status string legitimately changed with the new fields.
# ==============================================================================================
import os
from collections import Counter


def _release_fixture():
    """Three QBs only: one (pid 1) below the group's release line with years pro, two above it. The reference
    class is three players, so the exit factor is infinite and all three leave in season 1: one release, two by
    the base hazard. Deterministic, no reuse randomness."""
    players = [
        _player(1, 0, "QB", "QB", "QB", 26, 60, 3, draft_round=6),
        _player(2, 0, "QB", "QB", "QB", 26, 85, 3, draft_round=1),
        _player(3, 0, "QB", "QB", "QB", 26, 85, 3, draft_round=1),
    ]
    rookies = [{"position": "QB", "engine_position": "QB", "group": "QB", "age": 22, "ovr": 75,
                "dev": "Normal", "draft_round": 1, "draft_pick": 1, "source_id": 900}] * 3
    league = _league(players, rookies)
    league["cut_line"] = {"QB": 70.0}
    return league


def test_exits_detail_release_flag_is_the_engine_cut_hazard():
    from engines import progression as P
    history = pf.replay(_release_fixture(), seasons=1, hold_shape=False, retain_players=True)
    exits = {e["pid"]: e for e in history["seasons"][0]["exits_detail"]}
    assert set(exits) == {1, 2, 3}
    assert (exits[1]["release"], exits[1]["forced"]) == (True, False)
    assert (exits[2]["release"], exits[3]["release"]) == (False, False)
    # the flag is exactly exit_hazard's CUT_HAZARD term, not a second copy of the rule
    released = {"age": 26, "years_pro": 3, "ovr": 60, "group": "QB"}
    clean = {"age": 26, "years_pro": 3, "ovr": 85, "group": "QB"}
    assert (P.exit_hazard(released, {"cut_line": {"QB": 70.0}})
            - P.exit_hazard(clean, {"cut_line": {"QB": 70.0}})) == P.CUT_HAZARD
    # a one-year player below the line is not a release: the rule needs years_pro >= 1
    assert pf._released({"years_pro": 0, "ovr": 60, "engine_position": "QB"}, {"QB": 70.0}) is False


def test_a6_monotonic_is_scored_without_kp_and_reported_both_ways():
    specs = (
        [_spec(pid, group="QB", engine_position="QB", draft_round=5, starter=(pid <= 3), source_id=pid)
         for pid in range(1, 21)]                       # R5: 3 of 20 started 2+ = 0.15
        + [_spec(pid, group="WR", engine_position="WR", draft_round=6, starter=(pid <= 22), source_id=pid)
           for pid in range(21, 41)]                    # R6 non-K/P: 2 of 20 = 0.10
        + [_spec(pid, group="K", engine_position="K", draft_round=6, starter=True, source_id=9001)
           for pid in range(41, 46)]                    # 5 K clones of one source, all started
    )
    co = pl.cohorts(_history(specs))
    assert (co["A6"]["P1"][6]["n"], co["A6"]["P1"][6]["share_started_2plus"]) == (25, 0.28)
    assert (co["A6"]["P1_no_kp"][6]["n"], co["A6"]["P1_no_kp"][6]["share_started_2plus"]) == (20, 0.1)
    gates = _by_gate(pl.gate_detail(co, _targets(draft_by_round={
        "5": {"share_started_2plus": 0.31}, "6": {"share_started_2plus": 0.151}})))
    # without K/P the rounds descend (0.15 -> 0.10) and the scored check passes ...
    assert gates["A6.monotonic"]["status"] == "PASS"
    assert gates["A6.monotonic"]["error"] == 0.0
    assert gates["A6.monotonic"]["observed"] == "R5 15% → R6 10%"
    # ... while the with-K/P chain, printed beside it in the note, is ascending (R5 15% -> R6 28%)
    assert "with K/P: R5 15% → R6 28%" in gates["A6.monotonic"]["note"]
    assert co["A6"]["P1"][6]["n_sources"] == 21 and co["A6"]["P1_no_kp"][6]["n_sources"] == 20


def test_cohort_source_pool_flags_kp_clones():
    specs = (
        [_spec(pid, group="QB", engine_position="QB", draft_round=1, source_id=pid) for pid in range(1, 21)]
        + [_spec(pid, group="K", engine_position="K", draft_round=6, source_id=9001) for pid in range(21, 41)]
        + [_spec(pid, group="P", engine_position="P", draft_round=6, source_id=9002 + (pid % 2))
           for pid in range(41, 61)]
    )
    co = pl.cohorts(_history(specs))
    assert (co["A1"]["groups"]["K"]["n_sources"], co["A1"]["groups"]["K"]["source_flagged"]) == (1, True)
    assert (co["A1"]["groups"]["P"]["n_sources"], co["A1"]["groups"]["P"]["source_flagged"]) == (2, True)
    assert (co["A1"]["groups"]["QB"]["n_sources"], co["A1"]["groups"]["QB"]["source_flagged"]) == (20, False)
    assert co["A2"]["groups"]["K"]["n_sources"] == 1
    assert (co["A6"]["P1"][6]["n_sources"], co["A6"]["P1"][6]["source_flagged"]) == (3, True)
    gates = _by_gate(pl.gate_detail(co, _targets(
        career_length={"drafted": {"QB": {"median": 6.0}, "K": {"median": 6.0}, "P": {"median": 6.0}}},
        retirement_age={"drafted": {"QB": {"median": 29.12}, "K": {"median": 30.8},
                                    "P": {"median": 29.67}}},
        draft_by_round={"1": {"share_started_2plus": 0.85}, "6": {"share_started_2plus": 0.151}})))
    assert (gates["A1.K"]["n_sources"], gates["A1.K"]["source_flagged"]) == (1, True)
    assert gates["A1.QB"]["source_flagged"] is False
    assert co["A7"]["n_sources"] == 23 and co["A7"]["source_flagged"] is False


def test_a7_is_excluded_from_long_error_and_from_objective_rows():
    history = _scored_history([_spec(pid, length=4) for pid in range(1, 21)])
    long = pl.score_long(history, _targets())
    nc = long["not_comparable"]
    assert nc["n"] == 3 and set(nc["gates"]) == {"A7.median_games", "A7.share_8plus", "A7.share_12plus"}
    excluded = [g for g in long["gates"] if g["status"] == pl.NOT_COMPARABLE]
    assert nc["units"] == round(sum(g["error_if_scored"] for g in excluded), 4) and nc["units"] > 0
    scored = [g["error"] for g in long["gates"] if g["error"] is not None]
    expected = round((sum(scored) + pl.NOT_MEASURED_PENALTY * len(long["penalised"]))
                     / (len(scored) + len(long["penalised"])), 4)
    assert long["long_error"] == expected
    assert not any(g["gate"] in nc["gates"] for g in long["gates"] if g["status"] == pl.NOT_MEASURED)
    comb = pl.combined_score(history, _careers(), _targets())
    keys = {r["key"] for r in pl.objective_rows(comb)}
    assert "long.A1.QB" in keys and not any(k.startswith("long.A7.") for k in keys)


def _fake_report_replay(snapshot, seasons=20, seed=0, retain_players=False, **kwargs):
    short = [_spec(pid, length=length, games=12) for pid, length in enumerate([3, 4, 5, 6, 7] * 4, start=1)]
    long_ = [_spec(pid, length=length, games=12) for pid, length in enumerate([6, 7, 8, 9, 10] * 4, start=1)]
    return _history(short if seed == 0 else long_)


def test_report_prints_bound_seed_spread_a2_note_a6_dual_series_and_a7(monkeypatch, tmp_path):
    monkeypatch.setattr(pl.PF, "replay", _fake_report_replay)
    report = pl.measure({"_league": True, "rookies": [{}] * 100}, seasons=3, seeds=(0, 1), targets=_targets(),
                        careers=None, spike=False, rply_dir=str(tmp_path))
    text = pl.format_report(report)
    assert "Slots/inflow bound" in text and "2000 roster slots / 100 entrants" in text
    assert "per-seed median (n, status)" in text
    assert "A1 pooled medians span" in text
    assert "Status flips between seeds:** QB (FAIL/PASS)" in text
    assert "integer start-of-season ages" in text and "read up to ~0.5 years LOW" in text
    assert "P1 WITHOUT K/P (the scored gate)" in text
    assert "SCORED" in text                                       # the A6 table marks the scored series (U8 N2b)
    assert "Role-games sample — the open MED-2 caveat" in text
    # a report loaded back from JSON has string round keys: the A6 table must still print its rows (U8)
    round_tripped = pl.format_report(json.loads(json.dumps(report, default=str)))
    assert "| 1 | 40 |" in round_tripped
    assert "A7 rookie usage — NOT COMPARABLE" in text and "Units excluded" in text
    assert "NOT COMPARABLE" in text


def _spike_history():
    def rec(pid, season, games, starter):
        return {"pid": pid, "season": season, "age": 27 if starter else 26, "ovr": 80 if starter else 70,
                "games": games, "starter": starter, "engine_position": "QB", "position": "QB", "years_pro": 5}

    seasons = []
    for season, exits in ((2027, ((1, False, True), (2, True, False), (3, False, False))),
                          (2028, ((4, True, False), (5, False, True)))):
        seasons.append({
            "season": season,
            "player_seasons": [rec(10, season, 13, True), rec(11, season, 5, False)],
            "exits_detail": [{"pid": pid, "season": season, "age": 27, "ovr": 70, "years_pro": 5,
                              "engine_position": "QB", "group": "QB", "forced": forced, "release": release}
                             for pid, release, forced in exits],
            "exits": len(exits)})
    return {"players": 2, "seasons": seasons, "role_games": {"starter": 14.09, "backup": 9.27}}


def test_spike_compares_retirements_with_retirements_and_splits_exits(monkeypatch, tmp_path):
    monkeypatch.setattr(pl.PF, "replay", lambda *args, **kwargs: _spike_history())

    class _Decision:
        def __init__(self, intent):
            self.intent = intent

    monkeypatch.setattr(pl.RP, "evaluate_active_retirement",
                        lambda ctx, policy, **kwargs: _Decision(
                            "RETIRE_INTENT" if ctx.player_id == 10 else "KEEP"))
    (tmp_path / "features_2027.md").write_text(
        "| `observed` · player_retirements rows | 117 | — | · REPORT_ONLY | Madden's own |\n")
    (tmp_path / "features_2028.md").write_text(
        "| `observed` · player_retirements rows | 133 | — | · REPORT_ONLY | Madden's own |\n")
    out = pl.retirement_spike({"_league": True}, seasons=2, seed=0, rply_dir=str(tmp_path))
    first, second = out["seasons"]
    assert (first["intents"], first["observed_retirements"], first["intents_vs_observed"]) == (
        1, 117, round(1 / 117, 3))
    assert (second["intents"], second["observed_retirements"]) == (1, 133)
    assert (first["release"], first["hazard"], first["forced"]) == (1, 1, 1)
    assert (second["release"], second["hazard"], second["forced"]) == (1, 0, 1)
    assert out["exits_split"] == {"release": 2, "hazard": 1, "forced": 2, "total": 5}
    assert out["intents_total"] == 1                       # pid 10 in both seasons: unique players
    ro = out["retirements_only"]
    assert ro["intents_in_observed_seasons"] == 2 and ro["observed_total"] == 250
    assert ro["ratio"] == round(2 / 250, 3)
    assert ro["leavers_vs_intents"] == 5.0
    assert "backup mean" in out["mapping"]["health"]
    assert pl._observed_retirements(2031, str(tmp_path)) is None      # missing file -> NOT AVAILABLE, never guessed
    monkeypatch.setattr(pl.PF, "replay", lambda *args, **kwargs: _history(_five_qbs()))
    report = pl.measure({"_league": True, "rookies": [{}]}, seasons=1, seeds=(0,), targets=_targets(),
                        careers=None, spike=False, rply_dir=str(tmp_path))
    report["spike"] = out
    text = pl.format_report(report)
    assert "Retirements against retirements" in text and "NOT AVAILABLE" in text
    assert "counts **evaluations**" in text and "counts **unique players**" in text


def test_spike_health_burden_compares_with_the_players_own_role():
    def rec(games, starter, pid=1):
        return {"pid": pid, "season": 2027, "age": 26, "ovr": 75, "games": games, "starter": starter,
                "engine_position": "QB", "position": "QB", "years_pro": 3}

    # a healthy backup's 9 games against the BACKUP mean is a small burden (0.03), not the ~0.36 a comparison
    # with the starter mean charged him before U7 MED-6
    assert pl._context(rec(9, False), 9.27).health["burden"] <= 0.04
    assert round((14.09 - 9) / 14.09, 3) == 0.361
    assert pl._context(rec(14, True), 14.0).health["burden"] == 0.0
    assert pl._context(rec(5, False), 9.27).health["burden"] > 0.3


def test_spike_health_burden_reaches_the_policy_as_each_players_own_role(monkeypatch):
    """Strengthened for U8 N4: the old test called `_context` directly, so it would pass even if the spike itself
    passed the wrong mean to the policy. This captures the context the policy actually receives. It is parent-red
    against the pre-U7 commit (where every context used the starter mean, so a 5-game backup read 0.645); cb7e9507
    already carries the MED-6 fix, so here it is the regression guard that the spike's own wiring keeps it."""
    seen = {}

    class _Decision:
        def __init__(self, intent):
            self.intent = intent

    def fake(ctx, policy, **kwargs):
        seen[ctx.player_id] = ctx.health["burden"]
        return _Decision("KEEP")

    monkeypatch.setattr(pl.RP, "evaluate_active_retirement", fake)
    monkeypatch.setattr(pl.PF, "replay", lambda *args, **kwargs: _spike_history())
    pl.retirement_spike({"_league": True}, seasons=1, seed=0, rply_dir="/nonexistent-rply")
    # pid 10 is the starter with 13 games against 14.09; pid 11 the backup with 5 against 9.27
    assert seen[10] == round((14.09 - 13) / 14.09, 3) == 0.077
    assert seen[11] == round((9.27 - 5) / 9.27, 3) == 0.461
    assert seen[11] != round((14.09 - 5) / 14.09, 3)         # the old starter-mean arithmetic, 0.645
    # and the healthy-backup case the audit measured: 9 games against the backup mean is ~0.03, not 0.36
    assert pl._context({"pid": 12, "season": 2027, "age": 26, "ovr": 75, "games": 9, "starter": False,
                        "engine_position": "QB", "position": "QB", "years_pro": 3},
                       9.27).health["burden"] <= 0.04


SNAPSHOT = os.environ.get("MU_LONG_SNAPSHOT") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "tuning", "seasons", "p5-02", "snapshot.json")
needs_snapshot = pytest.mark.skipif(not os.path.exists(SNAPSHOT),
                                    reason=f"p5-02 snapshot absent (git-ignored): {SNAPSHOT}")


@needs_snapshot
def test_real_snapshot_fast_and_slow_paths_produce_identical_replays():
    with open(SNAPSHOT) as f:
        snapshot = json.load(f)
    league = pf.league_from_snapshot(snapshot)
    # retain_players=True (U8 N4): the retained per-player-season and exit records are compared too, not just the
    # per-season aggregates, so a fast path that diverged only in the records a cohort reads cannot pass.
    fast = pf.replay(league, seasons=2, seed=0, hold_shape=True, fast_path=True, retain_players=True)
    slow = pf.replay(league, seasons=2, seed=0, hold_shape=True, fast_path=False, retain_players=True)
    assert json.dumps(fast, sort_keys=True, default=str) == json.dumps(slow, sort_keys=True, default=str)
    assert all(s["player_seasons"] and "exits_detail" in s for s in fast["seasons"])
    assert [r for s in fast["seasons"] for r in s["player_seasons"]] == \
           [r for s in slow["seasons"] for r in s["player_seasons"]]
    assert [e for s in fast["seasons"] for e in s["exits_detail"]] == \
           [e for s in slow["seasons"] for e in s["exits_detail"]]


@needs_snapshot
def test_real_snapshot_kp_source_pool_is_one_k_and_two_p_and_its_cohorts_are_flagged():
    with open(SNAPSHOT) as f:
        league = pf.league_from_snapshot(json.load(f))
    kp = [r for r in league["rookies"] if r["group"] in ("K", "P")]
    assert Counter(r["group"] for r in kp) == {"K": 1, "P": 2}
    sources = {g: sorted({r["source_id"] for r in kp if r["group"] == g}) for g in ("K", "P")}
    assert (len(sources["K"]), len(sources["P"])) == (1, 2)
    specs = (
        [_spec(pid, group="K", engine_position="K", draft_round=6, source_id=sources["K"][0])
         for pid in range(1, 41)]
        + [_spec(pid, group="P", engine_position="P", draft_round=6 if pid % 2 else 7,
                 source_id=sources["P"][pid % 2]) for pid in range(41, 81)]
    )
    co = pl.cohorts(_history(specs))
    for grp, sources_expected in (("K", 1), ("P", 2)):
        assert co["A1"]["groups"][grp]["n_sources"] == sources_expected <= 3
        assert co["A1"]["groups"][grp]["source_flagged"] is True
        assert co["A2"]["groups"][grp]["n_sources"] == sources_expected
        assert co["A2"]["groups"][grp]["source_flagged"] is True


# ==============================================================================================
# U8 (Run B preconditions, auditor M-4497): the K/P source-pool gates leave the objective (N2), the A6
# round gates score the without-K/P series (N2b), a forced exit is never also a release (N1), the
# role-games sample is exposed (MED-2) and no figure in the driver's report is hard-coded (N3).
# Appended by U8; the assertions updated above are the two whose wording the mandated changes touch
# (the driver's "measurement report not found" caveat and the fidelity carry-over), and the health /
# fast-vs-slow tests N4 asks to strengthen.
# ==============================================================================================


def test_a_forced_exit_is_never_also_a_release():
    # pid 1 is past RETIRE_AGE (37) AND below the QB cut line: the engine's hazard is None (forced), so the exit
    # must not also be counted as a release. Parent-red: on cb7e9507 _released returns True here and the exit
    # appears in both buckets (the audit's 3 of 6,733).
    player = {"age": 40, "years_pro": 15, "ovr": 40, "engine_position": "QB", "position": "QB"}
    assert pf._forced_exit(player, {"QB": 50.0}) is True
    assert pf._released(player, {"QB": 50.0}) is False
    assert pf._released({**player, "age": 30}, {"QB": 50.0}) is True     # not forced: a real release, unchanged

    league = _retained_league()
    league["players"] = [dict(p) for p in league["players"]]
    league["players"][0]["ovr"] = 40                                    # above the age cliff and below the line
    league["shape"] = pf.league_shape(league["players"])
    history = pf.replay(league, seasons=2, hold_shape=False, retain_players=True)
    first = history["seasons"][0]["exits_detail"]
    assert len(first) == 1
    assert (first[0]["release"], first[0]["forced"]) == (False, True)
    # release / hazard / forced partition the exits exactly: the counts add up to the total with no double count
    split = pl._exit_split(first)
    assert split == {"release": 0, "hazard": 0, "forced": 1, "total": 1}


def test_games_sample_exposes_the_role_means_sample():
    # three rostered players with a last-season line; each is his team/group's only player, so all are starters
    snap = {"season": {"calendar_year": 2026, "franchise_year": 2026, "week_type": "OffSeason"}, "players": [
        _snap_player(1, 1, "QB", 26, 4, 80, draft_round=1, draft_pick=1),
        _snap_player(2, 2, "WR", 24, 2, 75),
        _snap_player(3, 3, "HB", 23, 1, 72),
    ]}
    for p, games in zip(snap["players"], (14, 8, 12)):
        p["season_stats"] = [{"kind": "offense", "stats": {"SEAS_YEAR": 2026, "GAMESPLAYED": games}}]
    league = pf.league_from_snapshot(snap)
    gs = league["games_sample"]
    assert gs["players"] == 3 and gs["n"] == 3
    assert (gs["starter"]["n"], gs["backup"]["n"]) == (3, 0)
    assert gs["starter"]["sample_mean"] == round((14 + 8 + 12) / 3, 2)
    # under ROLE_MIN_SAMPLE the replay uses the fallback, and the sample reports both
    assert gs["starter"]["mean"] == pf.STARTER_GAMES and gs["starter"]["measured"] is False
    assert gs["backup"]["mean"] == pf.BACKUP_GAMES and gs["backup"]["sample_mean"] is None
    assert league["games"] == {"starter": pf.STARTER_GAMES, "backup": pf.BACKUP_GAMES}


def test_source_pool_flagged_gates_leave_the_objective_with_no_penalty():
    specs = (
        [_spec(pid, group="K", engine_position="K", draft_round=6, length=6, source_id=9001)
         for pid in range(1, 21)]                                     # 20 K clones of one source player
        + [_spec(pid, group="QB", engine_position="QB", draft_round=1, length=6, source_id=pid)
           for pid in range(21, 41)]                                  # 20 QBs from 20 sources
    )
    co = pl.cohorts(_history(specs))
    assert (co["A1"]["groups"]["K"]["n_sources"], co["A1"]["groups"]["K"]["source_flagged"]) == (1, True)
    targets = _targets(career_length={"drafted": {"QB": {"median": 6.0}, "K": {"median": 6.0}}},
                       retirement_age={"drafted": {"QB": {"median": 29.12}, "K": {"median": 30.8}}},
                       draft_by_round={})
    gates = _by_gate(pl.gate_detail(co, targets))
    assert gates["A1.K"]["status"] == pl.SOURCE_POOL_TOO_SMALL
    assert gates["A1.K"]["error"] is None and gates["A1.K"]["n_sources"] == 1
    assert "1 distinct source player" in gates["A1.K"]["note"]
    assert gates["A2.K"]["status"] == pl.SOURCE_POOL_TOO_SMALL
    assert gates["A1.QB"]["status"] in (pl.PASS, pl.FAIL) and gates["A1.QB"]["error"] is not None

    # the objective is the mean over the scored gates only: the K clone gates are neither charged nor penalised.
    # The A6 monotonic row is NOT MEASURED here (no round target), so it is the only penalty.
    value, penalised = pl.long_error(list(gates.values()))
    assert penalised == ["A6.monotonic"]
    scored = [g["error"] for g in gates.values()
              if g["status"] not in (pl.NOT_MEASURED, pl.NOT_COMPARABLE, pl.SOURCE_POOL_TOO_SMALL)]
    assert value == round((sum(scored) + pl.NOT_MEASURED_PENALTY) / (len(scored) + 1), 4)

    nc = pl.not_comparable_summary(list(gates.values()))
    assert {"A1.K", "A2.K"} <= set(nc["gates"])
    assert nc["source_pool"]["n"] == 2 and {"A1.K", "A2.K"} == set(nc["source_pool"]["gates"])
    assert nc["not_comparable"]["n"] == 3                       # A7's three gates, unchanged
    assert nc["units"] == round(sum(g.get("error_if_scored") or 0.0 for g in gates.values()
                                    if g["status"] in (pl.NOT_COMPARABLE, pl.SOURCE_POOL_TOO_SMALL)), 4)

    comb = pl.combined_score(_scored_history(specs), _careers(), targets)
    keys = {r["key"] for r in pl.objective_rows(comb)}
    assert "long.A1.K" not in keys and "long.A2.K" not in keys and "long.A1.QB" in keys


def test_a6_round_gates_are_scored_on_the_without_kp_series():
    specs = (
        [_spec(pid, group="QB", engine_position="QB", draft_round=5, starter=False, source_id=pid)
         for pid in range(1, 21)]                                     # R5 non-K/P: 0 of 20 started
        + [_spec(pid, group="K", engine_position="K", draft_round=5, starter=True, source_id=9001)
           for pid in range(21, 26)]                                  # 5 K clones: all started
    )
    co = pl.cohorts(_history(specs))
    assert (co["A6"]["P1"][5]["n"], co["A6"]["P1"][5]["share_started_2plus"]) == (25, 0.2)
    assert (co["A6"]["P1_no_kp"][5]["n"], co["A6"]["P1_no_kp"][5]["share_started_2plus"]) == (20, 0.0)
    gates = _by_gate(pl.gate_detail(co, _targets(draft_by_round={"5": {"share_started_2plus": 0.85}})))
    # parent-red: on cb7e9507 the round gate reads the with-K/P cohort (n=25, observed 0.2)
    assert gates["A6.round5"]["n"] == 20
    assert gates["A6.round5"]["observed"] == 0.0
    assert gates["A6.round5"]["error"] == 5.0                   # |0 - 0.85| / 0.10, capped
    assert "without K/P" in gates["A6.round5"]["note"]


def test_a_source_flagged_a6_round_leaves_the_objective_and_is_skipped_by_the_chain():
    specs = (
        [_spec(pid, group="QB", engine_position="QB", draft_round=4, starter=True, source_id=pid)
         for pid in range(1, 21)]                                     # R4: 20 of 20 start, 20 sources
        + [_spec(pid, group="TE", engine_position="TE", draft_round=5, starter=True, source_id=pid)
           for pid in range(21, 41)]                                  # R5: 20 of 20, 20 sources
        + [_spec(pid, group="WR", engine_position="WR", draft_round=6, starter=True, source_id=1001 + (pid % 2))
           for pid in range(41, 61)]                                  # R6: 20 clones of 2 sources
    )
    co = pl.cohorts(_history(specs))
    assert (co["A6"]["P1_no_kp"][6]["n_sources"], co["A6"]["P1_no_kp"][6]["source_flagged"]) == (2, True)
    gates = _by_gate(pl.gate_detail(co, _targets(draft_by_round={
        "4": {"share_started_2plus": 0.34}, "5": {"share_started_2plus": 0.31},
        "6": {"share_started_2plus": 0.151}})))
    assert gates["A6.round6"]["status"] == pl.SOURCE_POOL_TOO_SMALL
    assert gates["A6.round6"]["error"] is None and gates["A6.round6"]["n_sources"] == 2
    # the scored chain keeps the two clean rounds and drops the flagged one
    assert gates["A6.monotonic"]["observed"] == "R4 100% → R5 100%"
    assert gates["A6.monotonic"]["status"] == pl.PASS


def test_driver_report_refuses_a_measurement_from_a_different_snapshot(tmp_path):
    measure = tmp_path / "progression_long_measure.md"
    measure.write_text("# measurement\n\n- Snapshot: `/a/p5-02/snapshot.json`\n"
                       "- Measured cost: **5.80 s/season**\n- **Long error (P1): 1.3299**\n"
                       "- **`applied: false`** — nothing was written\n")
    # parent-red: read_fidelity has no snapshot guard on cb7e9507 (it would carry Run A's numbers verbatim)
    stale = lf.read_fidelity(str(measure), snapshot="/b/p5-02/snapshot.json")
    assert stale["stale"] is True and stale["lines"] == []
    assert stale["report_snapshot"] == "/a/p5-02/snapshot.json"
    text = lf.format_report(_driver_result(fidelity=stale))
    assert "not this run's snapshot" in text and "5.80 s/season" not in text and "1.3299" not in text
    same = lf.read_fidelity(str(measure), snapshot="/a/p5-02/snapshot.json")
    assert not same.get("stale") and same["lines"]


def test_driver_report_reads_the_measurement_json_when_it_is_present(tmp_path):
    out = tmp_path / "progression_long_measure.json"
    out.write_text(json.dumps({
        "meta": {"snapshot": "/abs/p5-02/snapshot.json", "built_at": "2026-12-11T20:00:00+00:00",
                 "seasons": 20, "seeds": [0, 1, 2], "applied": False},
        "cost": {"mean_seconds_per_season": 0.31},
        "long_error": {"pooled": 1.19, "not_comparable": {"n": 7, "units": 2.9, "total_units": 30.0}},
    }))
    (tmp_path / "progression_long_measure.md").write_text("# stale prose that must not be quoted: 999\n")
    fid = lf.read_fidelity(str(out), snapshot="/abs/p5-02/snapshot.json")
    joined = "\n".join(fid["lines"])
    assert "1.19" in joined and "0.31 s/season" in joined and "2.9 of 30" in joined
    assert "999" not in joined


def test_the_driver_report_carries_no_fixed_run_figures():
    # N3: every figure a report prints must come from the result it describes (or the measurement JSON). These
    # literals are the ones the audit named; the report prose no longer states any of them.
    import inspect
    source = inspect.getsource(lf)
    for literal in ("0.9861", "0.9466", "237 s", "5.80", "6.201", "40.227", "2,310", "14.2–15.0", "15.8% / 14.1%",
                    "0.8× on the p5-02"):
        assert literal not in source, literal
