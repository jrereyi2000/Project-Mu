"""The RB rotation probe: measure, gate, decide and report (`FATIGUE_ROTATION_PROBE_PLAN` §2.4–§2.6, §5 U3).

Offline: `measure` reads the sim database through `tools/rotation_measure`'s own query helpers, so the tests replace
`rm._query` with the fake cursor pattern `tests/test_rotation_measure.py` uses (one result set per SQL statement).
The report reads fake run folders: `config.json`, `log.jsonl`, `iter_*/snapshot_*.json` and `rotation_*.json`. No
database, no docker, no PC, no save.

What the tests pin, and why:
- the gate's two numbers are read exactly (0.210 and 2.0 — 0.211 / 2.01 fail, and 0.210 / 2.00 pass);
- the RB1 guard is 190–230 (189 fails, 190 and 230 pass), so a rotation gain cannot come off a normal RB1;
- `measure` returns the raw and restored carry splits, the HB depth, the shares, the QB/WR leak and the restored gap
  a fresh save after the F1 loader fix should report as zero;
- `decision` names every failed guard and flags a flat team total as `redistribution_only` (a report label only);
- `report` keeps the given point order, writes JSON + markdown, and names a point with a missing snapshot or rotation
  block instead of dropping it.
"""
import json

import pytest

from engines.tuning import rotation_probe as RP
from tools import rotation_measure as rm

SEASONS = ", ".join(str(s) for s in rm.SIM_SEASONS)


# ---------- the fake database ----------

LINES = [
    # season, team, player_id, name, position, ra, rec, recy, dp, games
    (2026, "CIN", 101, "R. One", "HB", 200, 40, 300, 500, 17),
    (2026, "CIN", 102, "R. Two", "HB", 80, 20, 100, 200, 17),
    (2026, "CIN", 103, "R. Three", "HB", 20, 0, 10, 40, 17),
    (2026, "CIN", 201, "Q. One", "QB", 40, 0, 0, 0, 17),
    (2026, "CIN", 301, "W. One", "WR", 5, 80, 900, 0, 17),
    (2026, "CIN", 302, "W. Two", "WR", 0, 40, 400, 0, 17),
]
BOX = [(2026, "CIN", 1, 350)]                     # the team ran 350 carries
GAME_LINES = [(2026, "CIN", 1, 345)]              # the lines store 345: a gap of 5
SEASON_ROWS = [(2026, 101, "CIN", 200, "R. One", "HB"),
               (2026, 102, "CIN", 80, "R. Two", "HB"),
               (2026, 103, "CIN", 20, "R. Three", "HB"),
               (2026, 104, "CIN", 5, "R. Retired", "HB")]     # no lines at all: provably lost
PLAYER_LINES = [(2026, 101, "CIN", 200), (2026, 102, "CIN", 80), (2026, 103, "CIN", 20),
                (2026, 201, "CIN", 40), (2026, 301, "CIN", 5)]
POSITIONS = [(101, 2026, "HB"), (102, 2026, "HB"), (103, 2026, "HB"), (301, 2026, "WR")]
CHART = [(2026, "CIN", 1, 101), (2026, "CIN", 1, 102), (2026, "CIN", 1, 301), (2026, "CIN", 2, 101)]


def fake_query(*, lines=LINES, box=BOX, game_lines=GAME_LINES, season_rows=SEASON_ROWS,
               player_lines=PLAYER_LINES, positions=POSITIONS, chart=CHART, chart_weeks=(1, 2)):
    """`rm._query` stand-in: one result set per SQL statement (the tests/test_rotation_measure.py pattern)."""
    weeks = ", ".join(str(int(w)) for w in (chart_weeks or rm.CHART_WEEKS))
    table = {
        rm.SIM_SQL.format(seasons=SEASONS): lines,
        rm.SIM_BOX_SQL.format(seasons=SEASONS): box,
        rm.SIM_GAME_LINES_SQL.format(seasons=SEASONS): game_lines,
        rm.SIM_SEASON_ROW_SQL.format(seasons=SEASONS): season_rows,
        rm.SIM_PLAYER_LINES_SQL.format(seasons=SEASONS): player_lines,
        rm.SIM_CHART_POSITIONS_SQL.format(seasons=SEASONS): positions,
        rm.SIM_CHART_SQL.format(seasons=SEASONS, weeks=weeks): chart,
        RP.CHART_WEEK_SQL: [(w,) for w in chart_weeks],
    }

    def query(db, sql, types, container="madden-db"):
        if sql not in table:
            raise AssertionError(f"unexpected SQL: {sql[:60]}")
        return list(table[sql])

    return query


# ---------- measure ----------

def test_measure_returns_the_rotation_block(monkeypatch):
    """rb1/rb2/rb3+/team, HBs a team-week, the shares, the QB/WR leak and the restored gap, from one fake DB."""
    monkeypatch.setattr(rm, "_query", fake_query())

    block = RP.measure("madden_tune_fake")

    assert block["n_team_seasons"] == 1
    assert block["seasons"] == [2026]
    raw = block["carries"]["real_sim"]
    assert (raw["rb1_rushes"]["median"], raw["rb2_rushes"]["median"],
            raw["rb3_rushes"]["median"], raw["rb_rushes"]["median"]) == (200, 80, 20, 300)
    # the restore pass found the lineless retiree's 5 carries: rb3+ is the remainder of the restored room
    restored = block["carries"]["restored"]
    assert restored["rb_rushes"]["median"] == 305
    assert restored["rb3_rushes"]["median"] == 25
    assert block["restored_gap"]["carries_restored"] == 5
    assert block["restored_gap"]["ok"] is False

    depth = block["chart_depth"]
    assert depth["hb_per_team_week_mean"] == 1.5            # weeks 1 and 2: two HBs, then one
    assert depth["one_hb_team_weeks"] == 1
    assert depth["team_weeks"] == 2
    assert depth["chart_weeks"] == [1, 2]
    assert depth["season_end_chart"] is False
    assert depth["n_rb_group"]["median"] == 3               # the lines hold three backs

    shares = block["shares"]["real_sim"]
    assert shares["rb1_rush_share"]["median"] == pytest.approx(200 / 300, abs=1e-4)
    assert shares["rb2_rush_share"]["median"] == pytest.approx(80 / 300, abs=1e-4)
    assert shares["top2_rush_share"]["median"] == pytest.approx(280 / 300, abs=1e-4)
    assert shares["rb1_rec_share"]["median"] == pytest.approx(40 / 60, abs=1e-4)
    assert shares["wr1_rec_yards_share"]["median"] == pytest.approx(900 / 1300, abs=1e-4)
    assert shares["rb1_downs_share"]["median"] == pytest.approx(500 / 740, abs=1e-4)
    assert shares["rb2_rush_share"]["n"] == 1

    assert block["leak"]["qb_carries_mean"] == 40
    assert block["leak"]["wr_carries_mean"] == 5


def test_measure_reports_a_clean_loader_as_no_restored_gap(monkeypatch):
    """A fresh save after the F1 loader fix: the restore pass finds nothing and says so."""
    monkeypatch.setattr(rm, "_query", fake_query(box=[(2026, "CIN", 1, 345)], game_lines=GAME_LINES,
                                                 season_rows=SEASON_ROWS[:3]))

    block = RP.measure("madden_tune_fake")

    assert block["restored_gap"]["carries_restored"] == 0
    assert block["restored_gap"]["ok"] is True
    assert block["carries"]["restored"]["rb_rushes"]["median"] == 300


def test_measure_refuses_a_database_with_no_team_season(monkeypatch):
    """An ingest that loaded nothing is a failure, not a rotation reading of zero."""
    monkeypatch.setattr(rm, "_query", fake_query(lines=[]))
    with pytest.raises(ValueError, match="no team-seasons"):
        RP.measure("madden_tune_empty")


def test_measure_reads_a_season_end_chart_at_its_own_week(monkeypatch):
    """A week-19 chart (the save a repeat ends on) is read and labelled, not silently skipped (M-4854 F4)."""
    chart = [(2026, "CIN", 19, 101), (2026, "CIN", 19, 102), (2026, "CIN", 19, 301)]
    monkeypatch.setattr(rm, "_query", fake_query(chart=chart, chart_weeks=(19,)))

    depth = RP.measure("madden_tune_fake")["chart_depth"]

    assert depth["team_weeks"] == 1
    assert depth["hb_per_team_week_mean"] == 2              # two HBs listed, the WR slot not counted
    assert depth["one_hb_team_weeks"] == 0
    assert depth["chart_weeks"] == [19]
    assert depth["season_end_chart"] is True


def test_measure_reports_no_team_weeks_as_none_not_zero(monkeypatch):
    """No chart at all is nothing measured: `None`, never a 0 that reads as "no one-back rooms"."""
    monkeypatch.setattr(rm, "_query", fake_query(chart=[], chart_weeks=()))

    depth = RP.measure("madden_tune_fake")["chart_depth"]

    assert depth["team_weeks"] == 0
    assert depth["hb_per_team_week_mean"] is None
    assert depth["one_hb_team_weeks"] is None
    assert depth["zero_hb_team_weeks"] is None
    assert depth["season_end_chart"] is False


# ---------- ingest ----------

def test_ingest_command_is_the_plans_argument_order():
    """The loader gets a real connection string, the reseed pair, and the plan's own flags (M-4854 F1/F2)."""
    cmd = RP.ingest_command("CAREER-TUNE-x", "madden_tune_x_r0", saves_dir="/saves", python="py")
    assert cmd == [
        "py", "-m", "pipeline.watch_save", "/saves/CAREER-TUNE-x", "--once", "--dsn",
        "host=localhost dbname=madden_tune_x_r0 user=postgres password=postgres", "--auto-init",
        "--reseed", "--confirm-reseed", "madden_tune_x_r0",
        "--no-engines", "--no-articles", "--no-league-office", "--no-freeze"]
    conninfo = pytest.importorskip("psycopg.conninfo")
    info = conninfo.conninfo_to_dict(cmd[cmd.index("--dsn") + 1])
    assert info["dbname"] == "madden_tune_x_r0"             # a bare name is a malformed DSN (F1's real failure)
    assert cmd[cmd.index("--confirm-reseed") + 1] == "madden_tune_x_r0"


def test_ingest_and_measure_refuses_a_database_that_is_not_a_scratch(monkeypatch):
    monkeypatch.setattr(RP, "measure", lambda *a, **k: pytest.fail("measure must not run"))
    for db in ("madden", "madden_mu2026", "mu_scratch_x"):
        with pytest.raises(ValueError, match="madden_tune_"):
            RP.ingest_and_measure("CAREER-TUNE-x", db, runner=lambda *a, **k: pytest.fail("no command"))


def test_ingest_and_measure_runs_the_loader_then_measures(monkeypatch):
    calls = []

    def runner(cmd, **kw):
        calls.append((list(cmd), kw))
        from types import SimpleNamespace
        return SimpleNamespace(returncode=0, stdout="Execution completed: success\n", stderr="")

    monkeypatch.setattr(RP, "measure", lambda dsn, **kw: {"db": dsn, "carries": {}})

    block = RP.ingest_and_measure("CAREER-TUNE-x", "madden_tune_x_r1", saves_dir="/saves", runner=runner,
                                  python="py")

    assert block == {"db": "madden_tune_x_r1", "carries": {}}
    (cmd, kw), = calls
    assert cmd[0] == "py" and cmd[1:3] == ["-m", "pipeline.watch_save"]
    assert cmd[3] == "/saves/CAREER-TUNE-x"
    assert cmd[4:8] == ["--once", "--dsn",
                        "host=localhost dbname=madden_tune_x_r1 user=postgres password=postgres", "--auto-init"]
    assert cmd[8:11] == ["--reseed", "--confirm-reseed", "madden_tune_x_r1"]
    assert "--no-engines" in cmd and "--no-freeze" in cmd
    assert kw.get("cwd") == RP.ROOT


def test_a_loader_no_op_is_a_step_failed_not_a_measurement(monkeypatch):
    """Exit 0 with `same_week` would measure the previous attempt's rows as the new point (M-4854 F2)."""
    from types import SimpleNamespace
    monkeypatch.setattr(RP, "measure", lambda *a, **k: pytest.fail("measure must not run on a no-op"))
    with pytest.raises(RP.StepFailed, match="reported same_week"):
        RP.ingest_and_measure("CAREER-TUNE-x", "madden_tune_x_r0", saves_dir="/saves",
                              runner=lambda cmd, **kw: SimpleNamespace(
                                  returncode=0, stdout="Execution completed: same_week\n", stderr=""))
    with pytest.raises(RP.StepFailed, match="no status"):
        RP.ingest_and_measure("CAREER-TUNE-x", "madden_tune_x_r0", saves_dir="/saves",
                              runner=lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="ok", stderr=""))


def test_a_failing_ingest_is_a_step_failed(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(RP, "measure", lambda *a, **k: pytest.fail("measure must not run on a failed ingest"))
    with pytest.raises(RP.StepFailed, match="rotation ingest failed"):
        RP.ingest_and_measure("CAREER-TUNE-x", "madden_tune_x_r0", saves_dir="/saves",
                              runner=lambda cmd, **kw: SimpleNamespace(returncode=3, stdout="", stderr="boom"))


# ---------- the gate ----------

def test_the_gate_reads_0_210_exactly():
    assert RP.gate(0.210, [])["A"] is True
    assert RP.gate(0.211, [])["A"] is False
    assert RP.gate(0.209, [])["A"] is True
    assert RP.gate(None, [])["A"] is False


def test_the_gate_reads_2_0_band_widths_exactly():
    assert RP.gate(0.2, [{"key": "x", "score": 2.0}])["B"] is True
    over = RP.gate(0.2, [{"key": "x", "score": 2.01}])
    assert over["B"] is False
    assert over["failing_stats"] == [{"key": "x", "score": 2.01}]
    assert over["failed"] == ["B"]


def test_the_gate_accepts_stat_objects_and_bare_numbers():
    from engines.tuning.compare import StatScore
    assert RP.gate(0.2, [StatScore("k", 1, 0, 0, 1, 1.5), 0.5, {"score": -0.5}])["B"] is True
    assert RP.gate(0.2, [StatScore("k", 1, 0, 0, 1, -2.5)])["B"] is False


def test_gate_c_is_report_only_and_reads_the_noise_floor():
    assert RP.NOISE_FLOOR == 0.03
    assert RP.gate(0.20, [], baseline=0.20)["C"]["regression"] is False
    # exactly 0.03 above is not "more than" the floor; 0.031 is
    assert RP.gate(0.23, [], baseline=0.20)["C"]["regression"] is False
    over = RP.gate(0.231, [], baseline=0.20)
    assert over["C"]["regression"] is True
    assert "C" in over["failed"]
    assert over["C"]["noise_floor"] == 0.03
    assert RP.gate(0.20, [])["C"]["regression"] is None        # no baseline: not assessable, report-only


# ---------- the RB1 guard ----------

def test_the_rb1_guard_is_190_to_230():
    assert RP.rb1_guard(189) is False
    assert RP.rb1_guard(190) is True
    assert RP.rb1_guard(208) is True
    assert RP.rb1_guard(230) is True
    assert RP.rb1_guard(230.1) is False
    assert RP.rb1_guard(None) is False


# ---------- the decision rule ----------

def _point(name="P", *, rb1=(213, 215, 217), rb2=(76, 78, 80), rb3=(14, 15, 16), total=(308, 310, 312),
           wr1=(0.405, 0.411, 0.417), score=0.205, a=True, b=True):
    """A report point with three repeats, so P0's own spread (max − min) is real."""
    reps = [{"rb1_rushes": rb1[i], "rb2_rushes": rb2[i], "rb3_rushes": rb3[i], "rb_rushes": total[i],
             "wr1_rec_yards_share": wr1[i]} for i in range(3)]
    medians = {key: rm.percentile([r[key] for r in reps], 0.5) for key in reps[0]}
    return {"name": name, "score": score, "gate": {"A": a, "B": b}, "medians": medians, "repeat_medians": reps}


def test_decision_accepts_a_point_that_moves_rb2_rb3_and_the_total():
    baseline = _point("P0", score=0.20)
    point = _point("thr-a", rb2=(86, 88, 90), rb3=(28, 30, 32), total=(328, 330, 332),
                   rb1=(210, 212, 214), wr1=(0.408, 0.410, 0.412), score=0.205)

    d = RP.decision(point, baseline)

    assert d["worth_considering"] is True
    assert d["verdict"] == "worth considering"
    assert d["failed_guards"] == []
    assert d["redistribution_only"] is False
    assert {"rb2_rushes", "rb3_rushes", "rb_rushes"} <= set(d["moved_metrics"])


def test_decision_names_the_rb1_guard_when_the_median_falls_to_189():
    baseline = _point("P0", score=0.20)
    point = _point("takes-from-rb1", rb1=(188, 189, 190), rb2=(96, 98, 100), rb3=(30, 32, 34),
                   total=(330, 332, 334), score=0.205)

    d = RP.decision(point, baseline)

    assert d["worth_considering"] is False
    assert "4" in d["failed_guards"]
    assert any("RB1" in line for line in d["failed"])


def test_decision_names_every_failed_guard():
    baseline = _point("P0", score=0.20)
    point = _point("bad", wr1=(0.44, 0.45, 0.46), score=0.25, a=False, b=False)

    d = RP.decision(point, baseline)

    assert d["failed_guards"] == ["A", "B", "C", "3", "5"]
    assert d["worth_considering"] is False
    assert len(d["failed"]) == 5


def test_decision_flags_a_flat_total_gain_as_redistribution_only():
    """RB2/RB3+ rose, the team RB total stayed inside P0's spread: a label, not an acceptance."""
    baseline = _point("P0", score=0.20)
    point = _point("redistributed", rb2=(86, 88, 90), rb3=(28, 30, 32), total=(309, 311, 313),
                   rb1=(209, 211, 213), score=0.205)

    d = RP.decision(point, baseline)

    assert d["redistribution_only"] is True
    assert d["worth_considering"] is False
    assert "3" in d["failed_guards"]
    assert "RB2 or RB3+" not in d["failed_guards"]          # the plan's guard ids stay machine-readable


def test_decision_refuses_a_point_whose_team_total_falls():
    """Guard 3 needs the team total to **rise**: a redistribution that takes carries off the team fails it.

    RB2 rose (78 -> 90) and the total fell (310 -> 290), which the absolute `moved` check accepted (M-4854 F3).
    It is not `redistribution_only` either: that label is the **flat** case."""
    baseline = _point("P0", score=0.20)
    point = _point("takes-off-the-team", rb1=(193, 195, 197), rb2=(88, 90, 92), rb3=(13, 14, 15),
                   total=(288, 290, 292), score=0.205)

    d = RP.decision(point, baseline)

    assert d["failed_guards"] == ["3"]
    assert d["worth_considering"] is False
    assert d["redistribution_only"] is False
    assert d["verdict"] == "moved, not worth considering"
    assert "rise" in d["failed"][0]


def test_decision_requires_a_move_beyond_the_baselines_own_spread():
    """A point inside P0's per-repeat range has not moved, whatever its sign."""
    baseline = _point("P0", score=0.20)
    point = _point("inside-noise", rb2=(79, 80, 81), rb3=(15, 16, 17), total=(311, 312, 313), score=0.205)

    d = RP.decision(point, baseline)

    assert d["moved"] is False
    assert d["verdict"] == "not moved"
    assert d["worth_considering"] is False


# ---------- the report ----------

def _snapshot():
    """A complete 32-team regular season (272 finished games), the shape `compare` scores."""
    box = {"OFFPASSYARDS": 240, "OFFRUSHYARDS": 110, "SACKS": 2, "GIVEAWAYS": 1}
    games, rot = [], list(range(1, 32))
    for _ in range(17):
        pairs = [(0, rot[0])] + [(rot[i], rot[-1 - i]) for i in range(1, 16)]
        games += [{"franchise_year": 0, "week_type": "RegularSeason", "status": "HomeWon",
                   "home_team_index": h, "away_team_index": a, "home_score": 24, "away_score": 20,
                   "home_team_stats": box, "away_team_stats": box} for h, a in pairs]
        rot = rot[1:] + rot[:1]
    return {"season": {"calendar_year": 2026, "franchise_year": 0}, "games": games, "players": []}


def _block(rb1, rb2, rb3, *, total=None, hb=3.4, wr1=0.411):
    total = total if total is not None else rb1 + rb2 + rb3
    carries = {"rb1_rushes": rb1, "rb2_rushes": rb2, "rb3_rushes": rb3, "rb_rushes": total}
    return {
        "db": "madden_tune_x",
        "carries": {"real_sim": {k: {"median": v, "n": 32} for k, v in carries.items()},
                    "restored": {k: {"median": v, "n": 32} for k, v in carries.items()}},
        "chart_depth": {"hb_per_team_week_mean": hb, "hb_per_team_week_median": hb, "one_hb_team_weeks": 2,
                        "zero_hb_team_weeks": 0, "n_rb_group": {"median": 3, "n": 32}, "by_season": {}},
        "shares": {"real_sim": {
            "rb1_rush_share": {"median": rb1 / total}, "rb2_rush_share": {"median": rb2 / total},
            "top2_rush_share": {"median": (rb1 + rb2) / total}, "rb1_rec_share": {"median": 0.66},
            "rb2_rec_share": {"median": 0.3}, "top2_rec_share": {"median": 0.96},
            "rb1_downs_share": {"median": 0.68}, "wr1_rec_yards_share": {"median": wr1}},
            "restored": {"rb1_rush_share": {"median": rb1 / total},
                         "rb2_rush_share": {"median": rb2 / total},
                         "top2_rush_share": {"median": (rb1 + rb2) / total}}},
        "leak": {"qb_carries": {"median": 40}, "wr_carries": {"median": 5},
                 "qb_carries_mean": 40.0, "wr_carries_mean": 5.0, "n_team_seasons": 32},
        "restored_gap": {"carries_restored": 0, "ok": True},
        "n_team_seasons": 32,
        "seasons": [2026, 2027, 2028],
    }


def _targets(tmp_path):
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11},
                         "team.total_yards.p50": {"mean": 6000, "lo": 5600, "hi": 6400, "n": 11}}}
    path = tmp_path / "targets.json"
    path.write_text(json.dumps(targets))
    return path


def _run(tmp_path, name, *, score, rotation, write_snapshot=True, targets_path=None):
    run = tmp_path / "runs" / name
    it = run / "iter_000"
    it.mkdir(parents=True)
    (run / "config.json").write_text(json.dumps({"fields": [], "base_ops": [], "repeats": 3,
                                                 "targets": str(targets_path), "save": "CAREER-TUNE-x"}))
    entry = {"iter": 0, "score": score, "scores": [score], "worst": [], "accepted": True}
    if rotation is not None:
        entry["rotation"] = rotation
    (run / "log.jsonl").write_text(json.dumps(entry) + "\n")
    if write_snapshot:
        (it / "snapshot_0.json").write_text(json.dumps(_snapshot()))
    for k, block in enumerate(rotation or ()):
        (it / f"rotation_{k}.json").write_text(json.dumps(block))
    return run


BASE_ROTATION = [_block(213, 76, 14, total=308), _block(215, 78, 15, total=310),
                 _block(217, 80, 16, total=312)]
UP_ROTATION = [_block(210, 86, 28, total=324), _block(212, 88, 30, total=330),
               _block(214, 90, 32, total=336)]


def test_report_assembles_points_in_the_given_order_and_writes_both_files(tmp_path):
    targets = _targets(tmp_path)
    base = _run(tmp_path, "fatigue-base", score=0.20, rotation=BASE_ROTATION, targets_path=targets)
    thr = _run(tmp_path, "fatigue-thr-a", score=0.205, rotation=UP_ROTATION, targets_path=targets)

    data = RP.report([base, thr])

    assert data["baseline"] == "fatigue-base"
    assert [p["name"] for p in data["points"]] == ["fatigue-base", "fatigue-thr-a"]
    assert data["paths"]["json"] == str(base / "rotation_report.json")
    assert (base / "rotation_report.json").exists() and (base / "rotation_report.md").exists()
    assert json.loads((base / "rotation_report.json").read_text())["baseline"] == "fatigue-base"

    base_point, thr_point = data["points"]
    assert base_point["decision"]["verdict"] == "baseline"
    assert base_point["gate"]["A"] is True and base_point["gate"]["B"] is True
    assert base_point["medians"]["rb2_rushes"] == 78
    assert data["baseline_spread"]["rb2_rushes"] == 4
    assert data["baseline_spread"]["rb_rushes"] == 4
    assert thr_point["gate"]["A"] is True and thr_point["gate"]["B"] is True
    assert thr_point["decision"]["worth_considering"] is True
    assert thr_point["medians"]["rb2_rushes"] == 88
    assert thr_point["restored_medians"]["rb3_rushes"] == 30

    md = (base / "rotation_report.md").read_text()
    for needle in ("# Supersim fatigue rotation probe", "## Gate per point", "## Carries and HB depth",
                   "## Shares, the WR1 control and the QB/WR leak", "## Baseline spread", "## Decisions",
                   "fatigue-thr-a", "worth considering"):
        assert needle in md, needle


def test_report_names_a_point_with_a_missing_snapshot_instead_of_dropping_it(tmp_path):
    targets = _targets(tmp_path)
    base = _run(tmp_path, "fatigue-base", score=0.20, rotation=BASE_ROTATION, targets_path=targets)
    broken = _run(tmp_path, "fatigue-broken", score=0.21, rotation=UP_ROTATION, write_snapshot=False,
                  targets_path=targets)

    data = RP.report([base, broken])

    assert [p["name"] for p in data["points"]] == ["fatigue-base", "fatigue-broken"]
    point = data["points"][1]
    assert point["gate"]["B"] is False                       # no re-score: B is unproven, never passed
    assert any("no snapshot" in item for item in point["missing"])
    assert data["missing"] == [{"point": "fatigue-broken", "missing": point["missing"]}]
    assert "fatigue-broken" in (base / "rotation_report.md").read_text()


def test_report_names_a_point_with_no_rotation_block(tmp_path):
    targets = _targets(tmp_path)
    base = _run(tmp_path, "fatigue-base", score=0.20, rotation=BASE_ROTATION, targets_path=targets)
    norot = _run(tmp_path, "fatigue-no-rotation", score=0.21, rotation=None, targets_path=targets)

    data = RP.report([base, norot])

    point = data["points"][1]
    assert point["decision"]["verdict"] == "not assessable: rotation block missing"
    assert point["decision"]["failed_guards"] == ["rotation"]
    assert any("no rotation block" in item for item in point["missing"])
    md = (base / "rotation_report.md").read_text()
    assert "fatigue-no-rotation" in md and "not assessable" in md


def test_report_writes_where_out_dir_says(tmp_path):
    targets = _targets(tmp_path)
    base = _run(tmp_path, "fatigue-base", score=0.20, rotation=BASE_ROTATION, targets_path=targets)
    where = tmp_path / "report"

    data = RP.report([base], out_dir=str(where))

    assert data["paths"]["json"] == str(where / "rotation_report.json")
    assert (where / "rotation_report.json").exists() and (where / "rotation_report.md").exists()
    assert not (base / "rotation_report.json").exists()


def test_report_names_a_redistribution_only_point(tmp_path):
    targets = _targets(tmp_path)
    base = _run(tmp_path, "fatigue-base", score=0.20, rotation=BASE_ROTATION, targets_path=targets)
    flat = [_block(213, 86, 28, total=309), _block(215, 88, 30, total=311), _block(217, 90, 32, total=313)]
    redistributed = _run(tmp_path, "fatigue-flat", score=0.205, rotation=flat, targets_path=targets)

    data = RP.report([base, redistributed])

    assert data["redistribution_only"] == ["fatigue-flat"]
    assert data["points"][1]["decision"]["redistribution_only"] is True
    md = (base / "rotation_report.md").read_text()
    assert "## Redistribution only" in md and "`fatigue-flat`" in md


# ---------- the CLI ----------

def test_the_cli_refuses_a_missing_run_with_a_message_not_a_traceback(tmp_path, capsys):
    code = RP.main(["report", "--runs", str(tmp_path / "nope")])

    assert code == 2
    err = capsys.readouterr().err
    assert "refused:" in err and "not a run folder" in err


def test_the_cli_refuses_a_run_with_no_scored_point(tmp_path, capsys):
    run = tmp_path / "runs" / "empty"
    run.mkdir(parents=True)
    (run / "log.jsonl").write_text(json.dumps({"iter": 0, "score": None, "void": "partial season"}) + "\n")

    assert RP.main(["report", "--runs", str(run)]) == 2
    assert "no scored iteration" in capsys.readouterr().err


def test_the_cli_prints_one_row_a_point(tmp_path, capsys):
    targets = _targets(tmp_path)
    base = _run(tmp_path, "fatigue-base", score=0.20, rotation=BASE_ROTATION, targets_path=targets)
    thr = _run(tmp_path, "fatigue-thr-a", score=0.205, rotation=UP_ROTATION, targets_path=targets)

    assert RP.main(["report", "--runs", str(base), str(thr)]) == 0

    out = capsys.readouterr().out
    assert "fatigue-base" in out and "fatigue-thr-a" in out
    assert "score 0.205" in out and "worth considering" in out


def test_report_reads_the_retry_directory_of_a_scored_iteration(tmp_path):
    """A retried iteration scores in `iter_000-2`; the failed `iter_000` attempt's snapshot must not be read."""
    targets = _targets(tmp_path)
    run = _run(tmp_path, "fatigue-retry", score=0.20, rotation=BASE_ROTATION, targets_path=targets)
    (run / "iter_000" / "snapshot_0.json").write_text("not json")     # the failed attempt's evidence
    (run / "iter_000-2").mkdir()
    (run / "iter_000-2" / "snapshot_0.json").write_text(json.dumps(_snapshot()))

    data = RP.report([run])

    point = data["points"][0]
    assert point["missing"] == []
    assert point["gate"]["B"] is True
    assert point["gate"]["per_repeat"][0]["snapshot"].startswith("iter_000-2")
