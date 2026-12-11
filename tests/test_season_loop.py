"""engines.tuning.season_loop (CLOSE_OUT_CHECKLIST P2-05, P2-10) and the walks it drives.
Offline: every Madden-touching step goes through a fake runner; no PC, no database."""
import json
import os
import types

import pytest

from engines.tuning import season_loop as L


@pytest.fixture(autouse=True)
def _db_present(monkeypatch):
    """The resume check asks the server; the unit tests run without a tuning database."""
    monkeypatch.setattr(L, "db_exists", lambda db: True)


def _snapshot():
    """A complete 32-team regular season — 272 finished games — because the report now refuses to
    score anything else (M-3147 LOW-2)."""
    box = {"OFFPASSYARDS": 240, "OFFRUSHYARDS": 110, "SACKS": 2, "GIVEAWAYS": 1}
    games, rot = [], list(range(1, 32))
    for _ in range(17):
        pairs = [(0, rot[0])] + [(rot[i], rot[-1 - i]) for i in range(1, 16)]
        games += [{"franchise_year": 0, "week_type": "RegularSeason", "status": "HomeWon", "home_team_index": h,
                   "away_team_index": a, "home_score": 24, "away_score": 20, "home_team_stats": box,
                   "away_team_stats": box} for h, a in pairs]
        rot = rot[1:] + rot[:1]
    return {"season": {"calendar_year": 2026, "franchise_year": 0, "week_index": 0,
                       "week_type": "RegularSeason", "stage": "NFLSeason"},
            "games": games, "players": []}


TARGETS = {"meta": {"seasons": [2015, 2025]},
           "stats": {"league.points_per_team_team": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11},
                     "team.total_yards.p50": {"mean": 6000, "lo": 5600, "hi": 6400, "n": 11}}}


def _week(n):
    return {"status": "ok", "to": {"year": 2026, "phase": "WEEK", "week": n}}


def _round(phase):
    return {"status": "ok", "to": {"year": 2026, "phase": phase, "week": None}}


STAFF = {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "week": None, "stage": 0, "stop": "STAFF"}}
STOPPED = {"status": "stopped", "kind": "Unknown", "reason": "new screen", "screenshot": "/runs/week_03/stop.png"}


def season_stops():
    """What a default week-by-week season sees: weeks 2-18, the four playoff rounds, then STAFF."""
    return [_week(n) for n in range(2, 19)] + [_round(p) for p in ("WILDCARD", "DIVISIONAL", "CONFERENCE",
                                                                   "SUPER BOWL")] + [STAFF]


def _runner(calls, stops=None, advance_status="ok", fail=None, office=None):
    """A fake subprocess.run: records every command, writes the snapshot for node, and prints the
    pilot's result JSON for advance.

    `pipeline.league_office` prints its report's JSON last and exits 0 whether it wrote the save or not
    (M-3253 HIGH-4), so the fake prints `{"status": "WRITTEN"}` unless `office` names another report."""
    stops = list(stops or [])

    def runner(cmd, **kw):
        calls.append([str(c) for c in cmd])
        joined = " ".join(str(c) for c in cmd)
        if fail and fail in joined:
            return types.SimpleNamespace(returncode=1, stdout="", stderr="refused")
        if "pipeline.league_office" in joined:
            report = office if office is not None else {"run_id": 1, "status": "WRITTEN"}
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(report), stderr="")
        if cmd[0] == "node":
            out = cmd[cmd.index("--out") + 1]
            with open(out, "w") as fh:
                json.dump(_snapshot(), fh)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if "quit" in cmd:
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({"status": "ok", "screen": "FRANCHISE_LIST"}),
                                         stderr="")
        if "advance" in cmd:
            stop = stops.pop(0) if stops else {"status": "ok",
                                               "to": {"year": 2027, "phase": "PRESEASON", "week": None}}
            if advance_status != "ok" and stop.get("status") == "ok":
                stop = {"status": "stopped", "kind": "Unknown", "reason": "new screen",
                        "screenshot": "/runs/steps/0009_UNKNOWN.png"}
            return types.SimpleNamespace(returncode=0 if stop.get("status") == "ok" else 1,
                                         stdout=json.dumps(stop), stderr="")
        return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")
    return runner


def _targets_file(tmp_path):
    path = tmp_path / "targets.json"
    path.write_text(json.dumps(TARGETS))
    return str(path)


# ---------------------------------------------------------------- naming
def test_db_dsn_and_save_names():
    assert L.db_for("P2C") == "madden_tune_p2c"
    assert L.save_for("P2C") == "CAREER-TUNE-P2C"
    assert "dbname=madden_tune_p2c" in L.dsn_for("P2C")
    assert L.db_for("a-b c") == "madden_tune_a_b_c"


def test_in_season_covers_the_weeks_and_the_playoff_rounds():
    assert L.in_season("WEEK") and L.in_season("wildcard") and L.in_season("SUPER BOWL")
    for phase in ("OFFSEASON", "PRESEASON", "STAFF", None, ""):
        assert not L.in_season(phase)


@pytest.mark.parametrize("name", ["", "has space", "../x", "-lead"])
def test_bad_run_names_are_refused(name, tmp_path):
    calls = []
    with pytest.raises(L.Refused):
        L.run(name, runner=_runner(calls), python="py", seasons_dir=str(tmp_path))
    assert calls == []


def test_a_missing_targets_file_is_refused_before_any_work(tmp_path):
    calls = []
    with pytest.raises(L.Refused, match="no real-NFL targets"):
        L.run("x", runner=_runner(calls), python="py", seasons_dir=str(tmp_path),
              targets_path=str(tmp_path / "nope.json"))
    assert calls == []


def test_a_tune_save_is_refused_as_the_base(tmp_path):
    calls = []
    with pytest.raises(L.Refused, match="base save"):
        L.run("x", base_save="CAREER-TUNE-X", runner=_runner(calls), python="py", seasons_dir=str(tmp_path))
    assert calls == []


# ---------------------------------------------------------------- the default: week by week
def test_a_season_is_walked_one_week_at_a_time(tmp_path):
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False)
    advances = [c for c in calls if "advance" in c]
    ingests = [c for c in calls if "pipeline.watch_save" in c]
    # 17 landings on weeks 2-18, four playoff rounds and the STAFF landing
    assert len(advances) == 22 and len(out["weeks"]) == 22
    assert len(ingests) == 23                      # the seed, one per in-season stop, the season's last stop
    assert ingests[0].index("--auto-init") > 0      # the clone seeds the database
    assert all("--auto-init" not in c for c in ingests[1:])
    assert out["weeks"][0]["to"]["week"] == 2 and out["weeks"][-1]["to"]["stop"] == "STAFF"
    assert out["season_complete"] is True
    assert out["steps"] == ["clone", "ingest-clone", "plan-seed-week:ok", "season", "ingest-playoffs"]
    # every advance is preceded by a release, so the game is on CURRENT FRANCHISES when it loads
    quits = [i for i, c in enumerate(calls) if "quit" in c]
    first_advance = next(i for i, c in enumerate(calls) if "advance" in c)
    assert quits and quits[0] < first_advance and len(quits) == 23


def test_each_week_ingests_the_league_office_write_and_records_its_time(tmp_path):
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False)
    # the walk ingests every landing inside the season, and the last stop is ingested once, after the walk
    stops = [w for w in out["weeks"] if w.get("ingest_s") is not None]
    assert len(stops) == 21 and all(w["advance_s"] >= 0 for w in out["weeks"])
    assert out["weeks"][-1].get("ingest_s") is None          # STAFF is ingested by the caller
    progress = json.load(open(os.path.join(out["run_dir"], "progress.json")))
    assert len(progress["stops"]) == 22
    assert progress["stops"][0]["advance_s"] is not None and progress["stops"][0]["ingest_s"] is not None
    assert progress["season_complete"] is True and progress["steps"] == out["steps"]


def test_the_playoff_rounds_are_ingested_between_the_regular_weeks_and_the_season_end(tmp_path):
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", targets_path=_targets_file(tmp_path), report_fn=lambda s: None,
                offseason=False)
    phases = [(w.get("to") or {}).get("phase") for w in out["weeks"]]
    assert phases[-5:] == ["WILDCARD", "DIVISIONAL", "CONFERENCE", "SUPER BOWL", "OFFSEASON"]
    # the snapshot is taken after the last advance and before the stop's ingest: the report must
    # see the season's games, and the league office's write must not touch the save before it
    last_advance = max(i for i, c in enumerate(calls) if "advance" in c)
    # the season-end snapshot is the first node call after the last advance (the seeded week's own
    # snapshot, taken right after seeding, is an earlier one — JR, 2026-12-01)
    snap = next(i for i, c in enumerate(calls) if c[0] == "node" and i > last_advance)
    next_ingest = next(i for i, c in enumerate(calls) if i > snap and "pipeline.watch_save" in c)
    assert last_advance < snap < next_ingest


def test_a_stopped_advance_ends_the_season_without_a_report_or_an_offseason(tmp_path):
    calls = []
    stops = [_week(2), _week(3), STOPPED]
    out = L.run("unit", runner=_runner(calls, stops), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=True)
    assert out["season_complete"] is False and len(out["weeks"]) == 3
    assert out["weeks"][-1]["screenshot"].endswith("stop.png")
    assert out["steps"] == ["clone", "ingest-clone", "plan-seed-week:ok", "season"]
    assert out["stops"] == []
    run_json = json.load(open(os.path.join(out["run_dir"], "run.json")))
    assert run_json["season_complete"] is False
    assert sum(1 for c in calls if "pipeline.watch_save" in c) == 3      # the seed and weeks 2-3


def test_the_season_walk_is_capped_and_can_be_resumed(tmp_path):
    calls = []
    out = L.run("unit", runner=_runner(calls, [_week(n) for n in range(2, 40)]), python="py",
                seasons_dir=str(tmp_path / "s"), saves_dir="/saves", do_report=False, max_weeks=3)
    assert len(out["weeks"]) == 3 and out["season_complete"] is False
    assert out["steps"] == ["clone", "ingest-clone", "plan-seed-week:ok", "season"]
    assert sum(1 for c in calls if "pipeline.watch_save" in c) == 4      # the seed and three weeks
    progress = json.load(open(os.path.join(out["run_dir"], "progress.json")))
    assert len(progress["stops"]) == 3 and progress["season_complete"] is False


def test_a_resumed_walk_never_reuses_an_auto_run_dir(tmp_path):
    """M-1349 MED-5: `--auto` refuses a `--run-dir` that already holds steps, and a `--resume`
    restarts the same stop numbers, so the walk allocates `week_01-2` instead of failing on its
    own earlier evidence."""
    work = tmp_path / "season"
    (work / "week_01" / "steps").mkdir(parents=True)
    (work / "week_01" / "steps" / "0001_look.json").write_text("{}")
    calls = []
    L.walk_season("unit", runner=_runner(calls, [_week(2)]), python="py", work_dir=str(work),
                  max_weeks=1)
    dirs = [c[c.index("--run-dir") + 1] for c in calls if "advance" in c and "--run-dir" in c]
    assert dirs and dirs[0] == str(work / "week_01-2"), dirs
    # a clean stop number keeps its plain name
    assert L.fresh_run_dir(str(work), "week_02") == str(work / "week_02")
    assert L.fresh_run_dir(None, "week_01") is None


def test_the_run_dir_rule_is_the_pilots_own(tmp_path):
    """M-1396 LOW-E: the occupancy test is `step_advance.occupied_reason`, not a second copy.

    The two only disagreed on one edge — an *empty* `steps/` dir — and the pilot's rule wins
    there: the pilot would drive that dir, so there is nothing of a run in it to protect. A
    `step_state.json`, or a `steps/` holding a frame, is a used dir and is skipped."""
    work = tmp_path / "season"
    (work / "week_01" / "steps").mkdir(parents=True)                  # empty: still free
    (work / "week_03" / "steps").mkdir(parents=True)
    (work / "week_03" / "steps" / "0001_look.json").write_text("{}")
    (work / "week_04").mkdir()
    (work / "week_04" / "step_state.json").write_text("{}")
    assert L.fresh_run_dir(str(work), "week_01") == str(work / "week_01")
    assert L.fresh_run_dir(str(work), "week_03") == str(work / "week_03-2")
    assert L.fresh_run_dir(str(work), "week_04") == str(work / "week_04-2")
    from tools.madden_pilot.step_advance import occupied_reason
    assert occupied_reason(str(work / "week_01")) is None
    assert occupied_reason(str(work / "week_03"))
    assert occupied_reason(str(work / "week_04"))


# ---------------------------------------------------------------- the seeded week
def test_the_seeded_week_is_planned_after_the_seeding_load(tmp_path):
    """The --auto-init load cannot run the league office and a repeat ingest is a no-op, so the clone's own
    week used to stay unplanned and a week-1 base ran 17 of 18 (TUNING_LEAGUE.md §6a). JR, 2026-12-01: plan
    that one week here, so a week-1 base plans weeks 1-18."""
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False)
    offices = [i for i, c in enumerate(calls) if "pipeline.league_office" in " ".join(c)]
    assert len(offices) == 1
    cmd = calls[offices[0]]
    assert "--stage" in cmd and cmd[cmd.index("--stage") + 1] == "REGULAR_WEEK"
    assert cmd[cmd.index("--save") + 1] == "/saves/CAREER-TUNE-UNIT"
    assert cmd[cmd.index("--dsn") + 1].endswith("dbname=madden_tune_unit user=postgres password=postgres")
    assert "--confirm-franchise-closed" in cmd
    seed_ingest = next(i for i, c in enumerate(calls) if "--auto-init" in c)
    first_advance = next(i for i, c in enumerate(calls) if "advance" in c)
    assert seed_ingest < offices[0] < first_advance
    assert "plan-seed-week:ok" in out["steps"] and out["seed_week"]["status"] == "ok"


def test_a_failed_seeded_week_plan_does_not_fail_the_season(tmp_path):
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops(), fail="pipeline.league_office"), python="py",
                seasons_dir=str(tmp_path / "s"), saves_dir="/saves", do_report=False, offseason=False)
    assert out["seed_week"]["status"] == "failed"
    assert "plan-seed-week:failed" in out["steps"]
    assert len(out["weeks"]) == 22                      # the walk still ran


def test_the_seeded_week_plan_spends_no_model_calls(tmp_path):
    """M-3253 HIGH-3: the seeded week is planned by a child that must not call a model.

    `TUNING_LEAGUE.md` §6a: "the watcher sets MU_NO_LLM=1 in the ingest child for any madden_tune_*
    destination ... so a week-by-week season spends no API budget and writes no llm_usage row". Every
    other league-office call in the loop goes through `pipeline.watch_save`, which sets it; the seeded
    week is the one call made directly, and it fired 370 live calls on a scratch database (auditor's
    live repro, 2026-12-01)."""
    calls, envs = [], []
    inner = _runner(calls, season_stops())

    def runner(cmd, **kw):
        if "pipeline.league_office" in " ".join(cmd):
            envs.append(dict(kw.get("env") or {}))
        return inner(cmd, **kw)

    L.run("unit", runner=runner, python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
          do_report=False, offseason=False, environ={"PATH": "/bin"})
    assert len(envs) == 1
    assert envs[0]["MU_NO_LLM"] == "1"                       # the model seams fall back to templates
    assert envs[0]["LEAGUE_OFFICE_FRANCHISE_CLOSED"] == "1" and envs[0]["PATH"] == "/bin"


def test_an_explicit_mu_no_llm_override_reaches_the_seeded_week_plan(tmp_path):
    """`watch_save`'s rule, reused: an explicit MU_NO_LLM=0 is the operator's deliberate override."""
    calls, envs = [], []
    inner = _runner(calls, season_stops())

    def runner(cmd, **kw):
        if "pipeline.league_office" in " ".join(cmd):
            envs.append(dict(kw.get("env") or {}))
        return inner(cmd, **kw)

    L.run("unit", runner=runner, python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
          do_report=False, offseason=False, environ={"MU_NO_LLM": "0"})
    assert len(envs) == 1 and envs[0]["MU_NO_LLM"] == "0"


def test_an_empty_mu_no_llm_is_treated_as_unset(tmp_path):
    """M-3275 LOW-B: `setdefault` kept an exported but empty `MU_NO_LLM=`, and the model seams read
    "" as calls allowed — the opposite of the 370-call leak HIGH-3 closed. An empty value is unset;
    an explicit "0" stays the operator's override."""
    calls, envs = [], []
    inner = _runner(calls, season_stops())

    def runner(cmd, **kw):
        if "pipeline.league_office" in " ".join(cmd):
            envs.append(dict(kw.get("env") or {}))
        return inner(cmd, **kw)

    L.run("unit", runner=runner, python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
          do_report=False, offseason=False, environ={"MU_NO_LLM": ""})
    assert len(envs) == 1 and envs[0]["MU_NO_LLM"] == "1"


def test_a_league_office_report_that_failed_is_not_ok(tmp_path):
    """M-3253 HIGH-4: `league_office` exits 0 when it prints `{"status": "FAILED"}`.

    A save_writer refusal, a failed read-back, a save that changed mid-run or Madden starting during
    the run all end the run FAILED, print that JSON and return 0; `plan_seed_week` only checked the
    exit code, so a FAILED seed week was recorded as `plan-seed-week:ok` and nothing warned. The
    office's own status is the answer — the loop's other optional steps are a `[WARN]`, never a
    failed season."""
    calls, lines = [], []
    out = L.run("unit", runner=_runner(calls, season_stops(),
                                       office={"run_id": 4, "status": "FAILED",
                                               "error": "save_writer refused or read-back failed: ..."}),
                python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves", do_report=False,
                offseason=False, report_fn=lines.append)
    assert out["seed_week"]["status"] == "failed"
    assert "save_writer refused" in out["seed_week"]["error"]
    assert "plan-seed-week:failed" in out["steps"]
    assert any("[WARN]" in line and "one week late" in line for line in lines)
    assert len(out["weeks"]) == 22                          # the season still runs, one week short


def test_a_written_league_office_report_is_ok(tmp_path):
    """The other half of HIGH-4: a report that says WRITTEN is the success it always was."""
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops(),
                                       office={"run_id": 3, "status": "WRITTEN", "replaced": True}),
                python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves", do_report=False,
                offseason=False)
    assert out["seed_week"] == {"status": "ok", "season": 2026, "week": 1}
    assert "plan-seed-week:ok" in out["steps"]


def test_plan_seed_week_reads_the_offices_own_status(tmp_path):
    """A report with no status at all is not a written week either (HIGH-4)."""
    def runner(cmd, **kw):
        if cmd[0] == "node":
            out_path = cmd[cmd.index("--out") + 1]
            with open(out_path, "w") as fh:
                json.dump({"season": {"calendar_year": 2026, "week_index": 0,
                                      "week_type": "RegularSeason", "stage": "NFLSeason"}}, fh)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        return types.SimpleNamespace(returncode=0, stdout=json.dumps({"run_id": 9}), stderr="")

    res = L.plan_seed_week("unit", runner=runner, python="py", run_dir=str(tmp_path), saves_dir=str(tmp_path))
    assert res["status"] == "failed" and "without a status" in res["error"]


def test_a_fast_season_does_not_plan_the_seeded_week(tmp_path):
    calls = []
    L.run("unit", runner=_runner(calls), python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
          do_report=False, offseason=False, fast_season=True)
    assert not any("pipeline.league_office" in " ".join(c) for c in calls)


def test_a_resume_does_not_plan_the_seeded_week(tmp_path):
    _walked(tmp_path)
    calls = []
    L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
          saves_dir="/saves", do_report=False, offseason=False, resume=True)
    assert not any("pipeline.league_office" in " ".join(c) for c in calls)


def test_an_offseason_base_is_not_planned_here(tmp_path, monkeypatch):
    """The stage loop owns the offseason stages; planning one here would double it."""
    def offseason_snapshot(run, out_path, *, runner=None, saves_dir=None):
        with open(out_path, "w") as fh:
            json.dump({"season": {"calendar_year": 2026, "week_type": "Offseason", "stage": "Offseason"}}, fh)

    monkeypatch.setattr(L, "snapshot", offseason_snapshot)
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False)
    assert out["seed_week"]["status"] == "skipped"
    assert not any("pipeline.league_office" in " ".join(c) for c in calls)


# ---------------------------------------------------------------- the one-shot sim
def test_fast_season_keeps_the_one_shot_sim(tmp_path):
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False, fast_season=True)
    assert not any("advance" in c for c in calls)
    sims = [c for c in calls if "sim-season" in c]
    assert len(sims) == 2
    assert "regular-season-end" in sims[0] and "--no-quit" in sims[0]      # the postseason continues in place
    assert "playoffs-end" in sims[1] and "--franchise" in sims[1]
    assert out["weeks"] == [] and out["season_complete"] is True
    assert out["steps"] == ["clone", "ingest-clone", "regular-season", "playoffs", "ingest-playoffs"]


def test_the_week_one_clone_seeds_the_database_before_the_season(tmp_path):
    # The neutral progression bootstrap is only taken from a neutral save, and a played season's
    # save has drifted ConfidenceRatings: seeding at the season's end left madden_tune_p2f and p2g
    # with no progression state, and the league office stopped OFFSEASON_START with "explicit
    # neutral bootstrap is required" (2026-11-10). The clone's week-1 save is still neutral.
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False)
    ingests = [i for i, c in enumerate(calls) if "pipeline.watch_save" in c]
    clone = next(i for i, c in enumerate(calls) if "clone-save" in c)
    first_advance = next(i for i, c in enumerate(calls) if "advance" in c)
    assert clone < ingests[0] < first_advance             # seeded before any week is played
    assert "--auto-init" in calls[ingests[0]]
    assert out["steps"][:4] == ["clone", "ingest-clone", "plan-seed-week:ok", "season"]


def test_the_ingest_runs_with_the_franchise_closed(tmp_path):
    calls = []
    envs = []
    inner = _runner(calls, season_stops())

    def runner(cmd, **kw):
        if "pipeline.watch_save" in " ".join(cmd):
            envs.append(kw.get("env") or {})
        return inner(cmd, **kw)

    L.run("unit", runner=runner, python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
          do_report=False, offseason=False, environ={"PATH": "/bin"})
    assert len(envs) == 23 and all(e["LEAGUE_OFFICE_FRANCHISE_CLOSED"] == "1" for e in envs)
    assert envs[0]["PATH"] == "/bin"


# ---------------------------------------------------------------- resume
def _walked(tmp_path, stops=None):
    """A finished week-by-week run's directory, for the resume tests."""
    calls = []
    out = L.run("unit", runner=_runner(calls, stops or season_stops()), python="py",
                seasons_dir=str(tmp_path / "s"), saves_dir="/saves", do_report=False, offseason=False)
    return out["run_dir"]


def test_resume_restarts_the_week_walk_where_the_last_run_stopped(tmp_path):
    calls = []
    L.run("unit", runner=_runner(calls, [_week(2), _week(3), STOPPED]), python="py",
          seasons_dir=str(tmp_path / "s"), saves_dir="/saves", do_report=False, offseason=False)
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False, resume=True)
    assert not any("clone-save" in c for c in calls)
    assert not any("--auto-init" in c for c in calls)
    assert any("advance" in c for c in calls)              # it walks from wherever the save is
    assert out["steps"][:4] == ["clone", "ingest-clone", "plan-seed-week:ok", "season"]   # the earlier run's steps are kept
    assert len(out["weeks"]) == 22 and out["season_complete"] is True


def test_a_resume_of_a_finished_season_does_not_walk_it_again(tmp_path):
    _walked(tmp_path)
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False, resume=True)
    assert not any("advance" in c for c in calls) and not any("sim-season" in c for c in calls)
    assert not any("clone-save" in c for c in calls)
    # the season's snapshot and its last write are not repeated either
    assert not any(c[0] == "node" or "pipeline.watch_save" in c for c in calls)
    assert out["weeks"] == [] and out["season_complete"] is True


def test_a_resume_of_a_finished_fast_season_does_not_sim_it_again(tmp_path):
    L.run("unit", runner=_runner([]), python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
          do_report=False, offseason=False, fast_season=True)
    calls = []
    out = L.run("unit", runner=_runner(calls), python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
                do_report=False, offseason=False, fast_season=True, resume=True)
    assert not any("sim-season" in c for c in calls) and not any("clone-save" in c for c in calls)
    assert out["season_complete"] is True and out["weeks"] == []


def test_a_resume_keeps_the_seed_week_the_run_recorded(tmp_path):
    """M-3253 LOW-6: a `--resume` does not plan the seeded week again (it was planned once), so it
    must carry the first run's record instead of overwriting `seed_week` with null."""
    first = L.run("unit", runner=_runner([], [_week(2), STOPPED]), python="py",
                  seasons_dir=str(tmp_path / "s"), saves_dir="/saves", do_report=False, offseason=False)
    assert first["seed_week"]["status"] == "ok"
    out = L.run("unit", runner=_runner([], season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False, resume=True)
    assert out["seed_week"] == first["seed_week"]
    run_json = json.load(open(os.path.join(out["run_dir"], "run.json")))
    assert run_json["seed_week"] == first["seed_week"]


def test_a_resume_after_a_crash_keeps_the_seed_week(tmp_path):
    """M-3253 LOW-6: the usual reason to resume is a first run that raised, and `run()` writes
    `run.json` only at the end — so the resumed run read `seed_week: None` even though the week had
    been planned (`progress` said `plan-seed-week:ok`). The record now lives in `progress.json`."""
    inner = _runner([], [_week(2), _week(3)])
    ingests = {"n": 0}

    def runner(cmd, **kw):
        if "pipeline.watch_save" in " ".join(map(str, cmd)):
            ingests["n"] += 1
            if ingests["n"] == 3:                  # the clone's ingest, week 2, then week 3 fails
                return types.SimpleNamespace(returncode=1, stdout="", stderr="ingest died")
        return inner(cmd, **kw)

    with pytest.raises(L.StepFailed, match=r"ingest into madden_tune_unit failed \(exit 1\)"):
        L.run("unit", runner=runner, python="py", seasons_dir=str(tmp_path / "s"), saves_dir="/saves",
              do_report=False, offseason=False)
    run_dir = tmp_path / "s" / "unit"
    assert not (run_dir / "run.json").exists()     # the crash took the only record with it...
    assert json.load(open(run_dir / "progress.json"))["seed_week"]["status"] == "ok"

    out = L.run("unit", runner=_runner([], season_stops()[2:]), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False, resume=True)
    assert out["seed_week"] == {"status": "ok", "season": 2026, "week": 1}
    assert json.load(open(os.path.join(out["run_dir"], "run.json")))["seed_week"] == out["seed_week"]


def test_a_resume_without_a_progress_record_is_refused(tmp_path):
    calls = []
    with pytest.raises(L.Refused, match="no progress record"):
        L.run("unit", runner=_runner(calls), python="py", seasons_dir=str(tmp_path / "s"), resume=True)
    assert calls == [] or not any("advance" in c for c in calls)


def test_a_resume_without_its_database_is_refused(tmp_path, monkeypatch):
    # a resumed season has no week-1 clone to seed from, so without the database the bootstrap
    # would be taken from a played season's save and silently skipped
    monkeypatch.setattr(L, "db_exists", lambda db: False)
    calls = []
    with pytest.raises(L.Refused, match="no madden_tune_unit to resume"):
        L.run("unit", runner=_runner(calls), python="py", seasons_dir=str(tmp_path), resume=True)
    assert calls == []


# ---------------------------------------------------------------- the offseason
def test_the_offseason_loop_ingests_after_every_stop_and_stops_at_preseason(tmp_path):
    calls = []
    # a season's last stop, then the eight offseason stops, the preseason weeks and the cut day, then 2027 week 1
    stops = season_stops() + [{"status": "ok", "to": {"year": 2026, "phase": p, "week": None}}
                              for p in ("STAFF", "RE-SIGN", "FREE AGENCY", "COMBINE", "PRO DAY", "DRAFT", "UDFA")]
    stops += [{"status": "ok", "to": {"year": 2026, "phase": "PRESEASON", "week": None, "stop": f"PRESEASON_{n}"}}
              for n in (0, 1, 2, 3)]
    stops += [{"status": "ok", "to": {"year": 2027, "phase": "WEEK", "week": 1}}]
    out = L.run("unit", runner=_runner(calls, stops), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=True)
    advances = [c for c in calls if "advance" in c]
    ingests = [c for c in calls if "pipeline.watch_save" in c]
    assert len(advances) == 22 + 12
    assert len(ingests) == 23 + 12            # the seed, the week stops, the last stop, one per offseason stop
    assert out["stops"][-1]["to"]["phase"] == "WEEK" and out["stops"][-1]["to"]["week"] == 1
    assert out["stops"][-2]["to"]["stop"] == "PRESEASON_3"   # the cut day is ingested before week 1
    assert all("--no-quit" not in c for c in advances)


def test_a_stopped_advance_ends_the_offseason_loop_without_raising(tmp_path):
    calls = []
    stops = season_stops() + [STOPPED]
    out = L.run("unit", runner=_runner(calls, stops), python="py",
                seasons_dir=str(tmp_path / "s"), saves_dir="/saves", do_report=False)
    assert len(out["stops"]) == 1 and out["stops"][0]["status"] == "stopped"
    assert out["stops"][0]["screenshot"].endswith("stop.png")
    assert out["season_complete"] is False
    assert out["offseason_complete"] is False
    assert out["stopped_at"]["stop_index"] == "stop_01"


def test_no_offseason_stops_after_the_postseason(tmp_path):
    calls = []
    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", do_report=False, offseason=False)
    assert out["stops"] == [] and out["season_complete"] is True


# ---------------------------------------------------------------- the reports
def test_a_failed_clone_stops_the_season(tmp_path):
    with pytest.raises(L.StepFailed, match="clone save"):
        L.run("unit", runner=_runner([], fail="clone-save"), python="py", seasons_dir=str(tmp_path), do_report=False)


def test_an_empty_report_never_replaces_a_real_one(tmp_path):
    real, empty = tmp_path / "real.json", tmp_path / "empty.json"
    real.write_text(json.dumps(_snapshot()))
    empty.write_text(json.dumps({"season": {"calendar_year": 2026, "franchise_year": 0}, "games": [], "players": []}))
    first = L.report(real, tmp_path / "out", targets_path=_targets_file(tmp_path))
    assert first["stats"] and not first.get("kept_existing")
    before = open(first["report"]).read()
    second = L.report(empty, tmp_path / "out", targets_path=_targets_file(tmp_path))
    assert second.get("kept_existing") and second["stats"] == 0
    assert open(first["report"]).read() == before


def test_the_season_report_is_followed_by_a_decision_report(tmp_path):
    calls = []
    seen = {}

    def decision_fn(run, season, out_dir, *, targets_path=None):
        seen.update(run=run, season=season, out_dir=out_dir, targets=targets_path)
        return {"season": season, "verdict": "INCOMPLETE", "report": "d.md", "json": "d.json"}

    out = L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", targets_path=_targets_file(tmp_path), report_fn=lambda s: None,
                offseason=False, decision_fn=decision_fn, decision_targets="dt.json")
    assert seen == {"run": "unit", "season": 2026, "out_dir": out["run_dir"], "targets": "dt.json"}
    assert out["decisions"]["verdict"] == "INCOMPLETE"
    run_json = json.load(open(os.path.join(out["run_dir"], "run.json")))
    assert run_json["decisions"]["verdict"] == "INCOMPLETE"


def test_decision_report_skips_a_missing_unreadable_or_malformed_targets_file(tmp_path, monkeypatch):
    from engines.tuning import decision_compare as DC

    class Rep:
        season = 2026
        overall = "INCOMPLETE"

        def counts(self):
            return {"PASS": 2, "FAIL": 0, "NOT MEASURED": 4}

    monkeypatch.setattr(DC, "run", lambda dsn, season, **kw: {
        "report": Rep(), "paths": {"md": str(tmp_path / "d.md"), "json": str(tmp_path / "d.json")}})
    out = L.decision_report("unit", 2026, str(tmp_path))
    assert out["season"] == 2026 and out["verdict"] == "INCOMPLETE"
    assert out["counts"]["PASS"] == 2 and out["report"].endswith("d.md")

    def missing(*a, **k):
        raise FileNotFoundError("no decision targets at /nowhere")

    monkeypatch.setattr(DC, "run", missing)
    assert "no decision targets" in L.decision_report("unit", 2026, str(tmp_path))["skipped"]

    # audit F2 (M-0299): a malformed or partial targets file must not kill a finished season
    def malformed(*a, **k):
        raise json.JSONDecodeError("Expecting value", "{\"meta\": ", 9)

    monkeypatch.setattr(DC, "run", malformed)
    assert "unreadable" in L.decision_report("unit", 2026, str(tmp_path))["skipped"]

    def partial(*a, **k):
        raise KeyError("career_length")

    monkeypatch.setattr(DC, "run", partial)
    assert "unreadable" in L.decision_report("unit", 2026, str(tmp_path))["skipped"]

    # audit M-0319: anything else is skipped too, never raised out of a finished season
    for exc in (PermissionError("denied"), OSError("busy"), AttributeError("no attr")):
        def boom(*a, **k):
            raise exc

        monkeypatch.setattr(DC, "run", boom)
        assert type(exc).__name__ in L.decision_report("unit", 2026, str(tmp_path))["skipped"]


def test_a_failing_decision_step_still_writes_run_json(tmp_path):
    tpath = _targets_file(tmp_path)

    def decision_fn(*a, **k):
        raise PermissionError("denied")

    out = L.run("unit", runner=_runner([], season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir="/saves", targets_path=tpath, report_fn=lambda s: None,
                offseason=False, decision_fn=decision_fn)
    assert out["decisions"] == {"skipped": "PermissionError: denied"}
    run_json = json.load(open(os.path.join(out["run_dir"], "run.json")))
    assert run_json["decisions"]["skipped"].startswith("PermissionError")


def test_main_returns_zero_when_the_decision_report_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "SEASONS_DIR", str(tmp_path / "s"))

    def decision_boom(*a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(L, "decision_report", decision_boom)
    # U8 turned the feature report on by default in main(), and it opens a real connection, so this test names it
    # here explicitly (audit F9 follow-up) with the same skip shape: the conftest live-DB guard stays armed.
    monkeypatch.setattr(L, "feature_report", lambda *a, **k: {"skipped": "PermissionError: denied"})
    monkeypatch.setattr(L, "release", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(L, "clone", lambda *a, **k: None)
    monkeypatch.setattr(L, "ingest", lambda *a, **k: None)
    monkeypatch.setattr(L, "snapshot", lambda *a, **k: None)
    monkeypatch.setattr(L, "walk_season", lambda *a, **k: [STAFF])
    monkeypatch.setattr(L, "walk_offseason", lambda *a, **k: [])
    monkeypatch.setattr(L, "report", lambda *a, **k: {"season": 2026, "report": "season_2026.md"})
    assert L.main(["--run", "unit", "--targets", _targets_file(tmp_path)]) == 0
    run_json = json.load(open(os.path.join(str(tmp_path / "s"), "unit", "run.json")))
    assert run_json["decisions"] == {"skipped": "PermissionError: denied"}


# ---------------------------------------------------------------- CLI
def test_main_dry_run_prints_the_plan(capsys):
    assert L.main(["--run", "p2c", "--dry-run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["save"] == "CAREER-TUNE-P2C" and out["db"] == "madden_tune_p2c" and out["offseason"] is True
    assert out["season"] == "week by week" and out["max_weeks"] == L.MAX_SEASON_STOPS
    assert L.main(["--run", "p2c", "--dry-run", "--fast-season"]) == 0
    assert json.loads(capsys.readouterr().out)["season"] == "one-shot sim"


def test_main_dry_run_does_not_plan_a_seeded_week_for_a_fast_season(capsys):
    """M-3253 LOW-6: `--fast-season` skips `plan_seed_week`, so the plan must not promise it."""
    assert L.main(["--run", "p2c", "--dry-run"]) == 0
    assert "plan the seeded week" in json.loads(capsys.readouterr().out)["steps"]
    assert L.main(["--run", "p2c", "--dry-run", "--fast-season"]) == 0
    assert "plan the seeded week" not in json.loads(capsys.readouterr().out)["steps"]


def test_main_hands_the_flags_to_the_run(tmp_path, monkeypatch):
    captured = {}

    def fake_run(name, **kw):
        captured.update(name=name, **kw)
        return {"run_dir": str(tmp_path), "report": {"season": 2026}, "stops": [], "minutes": 1.0}

    monkeypatch.setattr(L, "run", fake_run)
    assert L.main(["--run", "unit"]) == 0
    assert captured["fast_season"] is False and captured["max_weeks"] == L.MAX_SEASON_STOPS
    assert captured["decision_fn"] is L.decision_report and captured["decision_targets"] is None
    assert L.main(["--run", "unit", "--fast-season", "--max-weeks", "9"]) == 0
    assert captured["fast_season"] is True and captured["max_weeks"] == 9
    assert L.main(["--run", "unit", "--no-decisions"]) == 0
    assert captured["decision_fn"] is None
    assert L.main(["--run", "unit", "--decision-targets", "dt.json"]) == 0
    assert captured["decision_targets"] == "dt.json"


def test_main_refuses_a_bad_run_name(capsys):
    assert L.main(["--run", "bad name"]) == 3
    assert "refused" in capsys.readouterr().err


def test_a_partial_season_is_not_scored(tmp_path):
    """M-3147 LOW-2: a season that is not 272/272 is reported as not scored, never given a number."""
    partial = _snapshot()
    for g in partial["games"][193:]:
        g["status"] = "Unplayed"
    path = tmp_path / "partial.json"
    path.write_text(json.dumps(partial))
    out = L.report(path, tmp_path / "out", targets_path=_targets_file(tmp_path))
    assert out["score"] is None and "193 of 272" in out["not_scored"]
    assert "not scored" in open(out["report"]).read().lower()


# ---------------------------------------------------------------- advance's stdout
def test_advance_finds_its_result_behind_a_progress_line_carrying_a_brace():
    """A progress line with a `{` in it used to make the whole advance fail (2026-11-30, p5loop).

    `advance` parsed `text[text.index("{"):]`, so `[pilot] looking at FRANCHISE_LIST {tile}` before
    the JSON started the parse one object early and raised, while the advance's own receipt said
    `status: ok` — reported as `advance failed (exit 0)`. The result must be found wherever it is.
    """
    calls = []

    def runner(cmd, **kw):
        calls.append([str(c) for c in cmd])
        return types.SimpleNamespace(
            returncode=0,
            stdout='[pilot] advance: FRANCHISE_LIST {"tile": "TUNE-X"}\n'
                   '[pilot] advance: saving\n'
                   + json.dumps({"status": "ok", "to": {"year": 2026, "phase": "WEEK", "week": 5}}),
            stderr="")

    out = L.advance("unit", runner=runner, python="py", run_dir=None)
    assert out["status"] == "ok"
    assert out["to"] == {"year": 2026, "phase": "WEEK", "week": 5}
    assert out["returncode"] == 0


def test_advance_still_fails_when_no_result_is_printed():
    def runner(cmd, **kw):
        return types.SimpleNamespace(returncode=0, stdout="[pilot] nothing but text\n", stderr="")

    with pytest.raises(L.StepFailed):
        L.advance("unit", runner=runner, python="py", run_dir=None)


# ---------------------------------------------------------------- the real stdout shape
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def _real_advance_stdout(result, cut_before=None):
    """The pilot CLI's own stdout for one `advance --auto` result, in three parts.

    `tools/madden_pilot/__main__.py` prints the run-dir line, then `jobs.job`'s ntfy summary
    (`[notice] Madden pilot: advance: ok` … with `to {'year': …}` rendered as a Python repr) and
    then `json.dumps(result, indent=1)`; the CLI prints nothing after that object. `cut_before`
    cuts the output where a killed pilot would have been cut off."""
    from tools.madden_pilot import jobs
    text = ("[pilot] advance: run dir /runs/week_16. Madden minimizes when it loses focus.\n"
            f"[notice] Madden pilot: {jobs._summary('advance', result)}\n"
            + json.dumps(result, indent=1) + "\n")
    return text if cut_before is None else text[:text.index(cut_before)]


def _real_week_16():
    with open(os.path.join(FIXTURES, "pilot_results", "week_16_advance.json")) as fh:
        result = json.load(fh)
    result.pop("source", None)          # the fixture's provenance key, not part of the receipt
    return result


def test_advance_reads_a_real_result_behind_its_summary_line():
    """The receipt `p5loop3` printed on its week 16 → 17 advance, behind the real summary line.

    `jobs._summary` renders `to {'year': 2026, 'phase': 'WEEK', 'week': 17}` — a `{` in front of
    the JSON — so the parser has to find the indented object wherever it starts and return it
    whole, not a nested dict or a fragment (M-3229 MEDIUM-1)."""
    real = _real_week_16()
    stdout = _real_advance_stdout(real)

    def runner(cmd, **kw):
        return types.SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    out = L.advance("unit", runner=runner, python="py", run_dir=None)
    assert out == {**real, "returncode": 0}
    assert out["to"] == {"year": 2026, "phase": "WEEK", "week": 17}


def test_a_killed_pilot_fails_the_advance_instead_of_returning_a_fragment():
    """A pilot killed mid-print (`rc=-9`) used to return a nested dict from inside the receipt.

    The truncated output's `from`/`to` objects are complete JSON dicts, and the parser kept the
    longest one, so `advance` returned `{"year": null, "phase": "CHAMPIONSHIP SUNDAY", …}` — with
    no `status`. `walk_season` recorded it as a stop, the error and the tail were lost, and the
    run printed a misleading WARN. With no result the advance must raise, tail and all."""
    real = _real_week_16()
    stdout = _real_advance_stdout(real, cut_before='"from_screen"')

    def runner(cmd, **kw):
        return types.SimpleNamespace(returncode=-9, stdout=stdout, stderr="killed")

    with pytest.raises(L.StepFailed, match="exit -9"):
        L.advance("unit", runner=runner, python="py", run_dir=None)


def _real_stop_01_5():
    """The `p5loop3` stop_01-5 receipt: its `save_sha.last_run` nests the PREVIOUS run's status."""
    with open(os.path.join(FIXTURES, "pilot_results", "stop_01_5_advance.json")) as fh:
        result = json.load(fh)
    result.pop("source", None)          # the fixture's provenance key, not part of the receipt
    return result


def _cut_after_last_run(result):
    """The pilot's indent=1 dump cut just after `save_sha.last_run` closes.

    That is the ~150-byte window a kill landed in: the complete nested dict (the previous run's
    status) is all that is left of the receipt."""
    full = json.dumps(result, indent=1, default=str)
    after = full.index('"time"', full.index('"last_run"'))
    return ("run dir: /runs/stop_01-5. Madden minimizes when it loses focus.\n"
            + full[:full.index("}", after) + 1])


def test_a_kill_inside_save_sha_last_run_does_not_read_as_a_result():
    """M-3278 NEW-1: the result nests `save_sha.last_run = {status, job, run_dir, time}`, which holds
    the PREVIOUS run's status. A kill just after it left that dict as the only complete object, and
    the parser returned it: `advance` said `status: ok` with `to: None`, `season_finished` said the
    season was over, and a mid-season save got OFFSEASON_START (16 of 4,619 real-receipt cuts). The
    pilot prints its result as `json.dumps(..., indent=1)`, so only a top-level `{` is a result."""
    real = _real_stop_01_5()
    real["save_sha"]["last_run"]["status"] = "ok"
    stdout = _cut_after_last_run(real)
    assert '"last_run"' in stdout and stdout.rstrip().endswith("}")

    assert L._last_json_object(stdout) is None

    def runner(cmd, **kw):
        return types.SimpleNamespace(returncode=-9, stdout=stdout, stderr="killed")

    with pytest.raises(L.StepFailed, match="exit -9"):
        L.advance("unit", runner=runner, python="py", run_dir=None)
    # the whole receipt, printed the way the CLI prints it, still parses
    assert L._last_json_object(_real_advance_stdout(real))["status"] == "ok"


def test_an_ok_behind_a_non_zero_exit_is_not_a_result():
    """The pilot's exit code is 0 exactly when the result's status is ok (`__main__._exit_code`), so
    an `ok` behind a non-zero exit is a borrowed record, never this advance's (M-3278 NEW-1)."""
    stdout = json.dumps({"status": "ok", "to": {"year": 2026, "phase": "WEEK", "week": 5}})

    def runner(cmd, **kw):
        return types.SimpleNamespace(returncode=1, stdout=stdout, stderr="")

    with pytest.raises(L.StepFailed, match="exit 1"):
        L.advance("unit", runner=runner, python="py", run_dir=None)


def test_release_refuses_an_ok_behind_a_non_zero_exit():
    def runner(cmd, **kw):
        return types.SimpleNamespace(returncode=1, stdout=json.dumps({"status": "ok"}), stderr="")

    with pytest.raises(L.StepFailed, match=r"quit failed \(exit 1\)"):
        L.release("unit", runner=runner, python="py", run_dir=None)


SEASONS = os.path.join(L.ROOT, "data", "tuning", "seasons")


@pytest.mark.skipif(not os.path.isdir(SEASONS), reason="the git-ignored tuning receipts are not present")
def test_no_cut_of_a_real_receipt_reads_as_a_result():
    """M-3278 NEW-1 over the whole tree: the real receipts, cut every 97 bytes.

    Measured 2026-12-01 on the audit's 361-receipt set (4,619 cuts): 16 cuts returned the nested
    `save_sha.last_run`, all of them `{job, run_dir, status, time}`. The tree grows with every
    season, so the counts are asserted as "every receipt parses, no cut is a result" rather than
    pinned. Every whole receipt must still parse: the rule has to reject a fragment without
    rejecting the pilot's own output."""
    import glob
    receipts, parsed, cuts, bad = sorted(glob.glob(os.path.join(SEASONS, "**", "result.json"),
                                                   recursive=True)), 0, 0, []
    for path in receipts:
        try:
            with open(path) as fh:
                obj = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(obj, dict) or "status" not in obj:
            continue
        text = "pilot log line {x}\n" + json.dumps(obj, indent=1) + "\n[ntfy] to {'year': 1}\n"
        if L._last_json_object(text) == obj:
            parsed += 1
        full = json.dumps(obj, indent=1)
        for cut in range(1, len(full) - 1, 97):
            cuts += 1
            got = L._last_json_object(full[:cut])
            if got is not None:
                bad.append((path, cut, sorted(got)))
    assert parsed == len(receipts), (parsed, len(receipts))
    assert cuts >= 4619, cuts
    assert not bad, bad[:3]


def test_a_short_final_stopped_beats_an_earlier_long_ok():
    """`raw_decode(text[i:])` reports its end relative to the slice, so keying on it kept the
    LONGEST object, not the last: an earlier, longer `ok` line beat the final `stopped`, and a
    failed advance read as ok (M-3229 MEDIUM-1)."""
    text = ('{"status": "ok", "to": {"year": 2026, "phase": "WEEK", "week": 6}, '
            '"note": "an earlier, longer object"}\n'
            '{"status": "stopped", "why": "x"}\n')

    def runner(cmd, **kw):
        return types.SimpleNamespace(returncode=1, stdout=text, stderr="")

    out = L.advance("unit", runner=runner, python="py", run_dir=None)
    assert out["status"] == "stopped" and out["returncode"] == 1


def test_a_longer_trailer_does_not_beat_the_result():
    """Only a dict with a `status` is a result: a longer trailing dict is not one, so the receipt
    before it still wins (3b of the audit's repro)."""
    result = {"status": "ok", "to": {"year": 2026, "phase": "WEEK", "week": 6}}
    trailer = '{"trailer": "' + "y" * 120 + '"}'
    text = json.dumps(result) + "\n" + trailer + "\n"

    def runner(cmd, **kw):
        return types.SimpleNamespace(returncode=0, stdout=text, stderr="")

    out = L.advance("unit", runner=runner, python="py", run_dir=None)
    assert out["status"] == "ok" and out["to"]["week"] == 6 and "trailer" not in out


@pytest.mark.parametrize("to", [
    {"year": 2026, "phase": "OFFSEASON", "week": None, "stage": 0, "stop": "STAFF"},   # p5loop3/week_01-4
    {"year": None, "phase": "STAFF", "week": None},                                    # p5loop3/week_06-4, p5loopd/week_16
])
def test_either_season_end_shape_ends_the_walk(to):
    """M-3278 NEW-2: the docs named one season-end shape, the receipts show two.

    `p5loop3/week_01-4` ends `{phase "OFFSEASON", stop "STAFF"}`; `p5loop3/week_06-4` and
    `p5loopd/week_16` end `{year: null, phase "STAFF"}` (the save fallback, after a Pro Bowl the hub
    had no header for). The walk ends on "not in season", so both must end it and neither may be
    read as a stop to ingest."""
    assert not L.in_season(to["phase"])
    assert L.season_finished([{"status": "ok", "to": to}])


def test_in_season_covers_every_postseason_round_the_pilot_names():
    """The walk ends on a `to` outside IN_SEASON_PHASES; a name the pilot emits but the walk does not
    know stops the season early. p5loop stopped at CHAMPIONSHIP SUNDAY with the conference finals and
    the Super Bowl unplayed, because the tuple said CONFERENCE (2026-11-30)."""
    from tools.madden_pilot import jobs
    for phase in jobs.POSTSEASON_ROUNDS:
        assert L.in_season(phase), phase
    assert L.in_season("WEEK") and L.in_season("PRO_BOWL".replace("_", " "))
    assert not L.in_season("STAFF") and not L.in_season(None)


def test_every_phase_the_save_fallback_can_name_is_one_the_walk_stays_in():
    """The save fallback and the walk's own tuple are two lists of the same round names, and a name
    only one of them knows ends the season early (M-3229 LOW-1; the same drift as CHAMPIONSHIP
    SUNDAY on 2026-11-30). The Pro Bowl saves `week_type: ProBowl` with no hub header; without
    `PLAYOFF_PHASES["probowl"]` the phase was `PROBOWL`, which is not in `IN_SEASON_PHASES`, so a
    walk that had to read the Pro Bowl from the save would stop before the Super Bowl. `PRESEASON`
    is the stage loop's own stop, never a season stop."""
    from tools.madden_pilot import jobs
    for value in jobs.PLAYOFF_PHASES.values():
        assert L.in_season(value) is (value != "PRESEASON"), value
    assert jobs.PLAYOFF_PHASES["probowl"] == "PRO BOWL"
    assert L.in_season(jobs.PLAYOFF_PHASES["probowl"])


def test_release_reads_its_result_behind_the_ntfy_summary():
    """`release` uses the same parser, and the summary line renders a stop dict with braces.

    `quit` prints `screen FRANCHISE_LIST` and, when the result carries a `to`, the ntfy summary
    prints `to {'year': 2026, ...}` before the JSON — the shape that stopped the p5loop pilot on
    its first advance. A release whose game is already on the list must still read `ok`."""
    def runner(cmd, **kw):
        return types.SimpleNamespace(
            returncode=0,
            stdout="[notice] Madden pilot: quit: ok\nmachine pc1\nto {'year': 2026, 'phase': 'WEEK', 'week': 5}\n"
                   + json.dumps({"status": "ok", "why": "already on the franchise list"}),
            stderr="")

    out = L.release("unit", runner=runner, python="py", run_dir=None)
    assert out["status"] == "ok"
    assert out["why"] == "already on the franchise list"


def test_release_reports_stopped_when_no_result_is_printed():
    def runner(cmd, **kw):
        return types.SimpleNamespace(returncode=1, stdout="[pilot] no screen\n", stderr="")

    out = L.release("unit", runner=runner, python="py", run_dir=None)
    assert out["status"] == "stopped"


def test_allow_changed_save_reaches_the_pilot_and_is_off_by_default(tmp_path):
    """A clone a person synced by hand between steps (the 2026 live events of `p5loop3`) needs the
    pilot's own escape hatch on the NEXT advance; it is never implied."""
    calls = []
    L.advance("P5", runner=_runner(calls), python="py", run_dir=str(tmp_path / "week_01"),
              allow_changed_save=True)
    assert "--allow-changed-save" in calls[-1]
    calls = []
    L.advance("P5", runner=_runner(calls), python="py", run_dir=str(tmp_path / "week_02"))
    assert "--allow-changed-save" not in calls[-1]
    # the walk carries the flag to every advance it makes, and only when asked for
    calls = []
    L.walk_season("P5", runner=_runner(calls, stops=[_week(2)]), python="py", work_dir=str(tmp_path),
                  max_weeks=1, allow_changed_save=True)
    assert calls and all("--allow-changed-save" in c for c in calls if "advance" in c)


def test_season_loop_parks_other_saves_and_restores_in_finally(tmp_path, monkeypatch):
    """M-3614: season_loop parks other CAREER-* saves around the run and restores them in finally."""
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-MUBASE").write_bytes(b"base")
    (saves / "CAREER-OTHER").write_bytes(b"other")
    seen_active = []

    def runner(cmd, **kw):
        if "clone-save" in cmd:
            (saves / "CAREER-TUNE-PARK").write_bytes(b"tune")
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if "advance" in cmd:
            seen_active.append(os.environ.get("MU_PILOT_ACTIVE_PARK"))
            assert sorted(p.name for p in saves.iterdir()) == ["CAREER-TUNE-PARK"]
            return types.SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "STAFF"}}),
                stderr="",
            )
        return types.SimpleNamespace(returncode=0, stdout=json.dumps({"status": "ok"}), stderr="")

    out = L.run("park", runner=runner, python="py", seasons_dir=str(tmp_path / "s"),
                saves_dir=str(saves), do_report=False, offseason=False, fast_season=False, park=True)
    assert out["season_complete"] is True
    assert seen_active and all(seen_active)
    assert os.environ.get("MU_PILOT_ACTIVE_PARK") is None
    assert sorted(p.name for p in saves.iterdir()) == ["CAREER-MUBASE", "CAREER-OTHER", "CAREER-TUNE-PARK"]
    assert out["park"]["restore"]["ok"] is True

    # Also restores in finally when the walk raises.
    def failing_runner(cmd, **kw):
        if "clone-save" in cmd:
            (saves / "CAREER-TUNE-PARK2").write_bytes(b"tune2")
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if "advance" in cmd:
            raise RuntimeError("boom")
        return runner(cmd, **kw)

    with pytest.raises(RuntimeError, match="boom"):
        L.run("park2", runner=failing_runner, python="py", seasons_dir=str(tmp_path / "s"),
              saves_dir=str(saves), do_report=False, offseason=False, fast_season=False, park=True)
    assert os.environ.get("MU_PILOT_ACTIVE_PARK") is None
    assert sorted(p.name for p in saves.iterdir()) == [
        "CAREER-MUBASE", "CAREER-OTHER", "CAREER-TUNE-PARK", "CAREER-TUNE-PARK2"
    ]


def test_season_loop_fake_runner_never_touches_park_and_saves_dir_is_fenced(tmp_path, monkeypatch):
    """M-3620 F1: fake-runner tests skip park/recover by default and SAVES_DIR is fenced off /mnt/c."""
    from pathlib import Path
    from tools.madden_pilot import jobs
    assert not str(L.SAVES_DIR).startswith("/mnt/c")

    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-P5SH3").write_bytes(b"target")
    (saves / "CAREER-MU2026").write_bytes(b"mu")
    parked = jobs.park_saves("CAREER-TUNE-P5SH3", folder=saves, watch=lambda: False)
    assert parked["ok"] is True
    monkeypatch.setattr(L, "SAVES_DIR", str(saves))

    calls = []
    L.run("unit", runner=_runner(calls, season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
          do_report=False, offseason=False)
    assert jobs.unrestored_park(saves) == Path(parked["park_dir"])


def test_season_loop_refuses_when_another_live_run_owns_park(tmp_path, monkeypatch):
    """M-3620 F3: a second run refuses rather than restoring a live run's park."""
    from pathlib import Path
    from tools.madden_pilot import jobs
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-PARK").write_bytes(b"tune")
    (saves / "CAREER-MUBASE").write_bytes(b"base")
    parked = jobs.park_saves("CAREER-TUNE-PARK", folder=saves, watch=lambda: False)
    manifest_path = Path(parked["park_dir"]) / jobs.PARK_MANIFEST
    manifest = json.loads(manifest_path.read_text())
    manifest["pid"] = 999999
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.setattr(jobs, "_pid_alive", lambda pid: pid == 999999)

    with pytest.raises(L.Refused, match="refusing to restore"):
        L.run("park", runner=_runner([], season_stops()), python="py", seasons_dir=str(tmp_path / "s"),
              saves_dir=str(saves), do_report=False, offseason=False, park=True)
    assert jobs.unrestored_park(saves) == Path(parked["park_dir"])


def test_offseason_handback_is_incomplete_skips_reports_and_exits_nonzero(tmp_path, monkeypatch, capsys):
    """M-3651/M-3652: a handback at stop_04 sets complete=False, skips reports, names the stop, and exits != 0."""
    handback = {"status": "handback", "kind": "Stuck",
                "reason": "goto LIVE_EVENT_FRENZY timed out on HUB_ROSTER",
                "screenshot": "/runs/stop_04/0172.png"}
    off_stops = [
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "RESIGN"}},
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "FA_PREP"}},
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "FREE_AGENCY"}},
        handback,
    ]
    calls = []
    seasons_dir = tmp_path / "s"
    targets = _targets_file(tmp_path)
    monkeypatch.setattr(L, "SEASONS_DIR", str(seasons_dir))
    monkeypatch.setattr(L, "SAVES_DIR", "/saves")
    monkeypatch.setattr(L, "run", lambda name, **k: L._run_body(
        name, base_save=L.BASE_SAVE, resume=k.get("resume", False),
        offseason=k.get("offseason", True), max_stops=k.get("max_stops", 14),
        max_weeks=k.get("max_weeks", L.MAX_SEASON_STOPS), fast_season=k.get("fast_season", False),
        targets_path=k.get("targets_path"), runner=_runner(calls, season_stops() + off_stops),
        python="py", report_fn=k.get("report_fn", print),
        run_dir=str(seasons_dir / name),
        progress=L.Progress(str(seasons_dir / name), name, L.save_for(name), L.db_for(name), resume=k.get("resume", False)),
        steps=[], season_done=False, seed_plan=None, saves_dir="/saves",
        do_report=k.get("do_report", True), environ=None,
        decision_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("decision_fn should not run")),
        decision_targets=None,
        feature_fn=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("feature_fn should not run")),
        feature_targets=None, allow_changed_save=False, t0=0.0, park_info=None,
    ))
    (seasons_dir / "unit").mkdir(parents=True)
    monkeypatch.setattr(L, "snapshot", lambda *a, **k: open(seasons_dir / "unit" / "snapshot.json", "w").write(json.dumps(_snapshot())))
    rc = L.main(["--run", "unit", "--targets", targets])
    assert rc != 0
    err = capsys.readouterr().err
    assert "stop_04" in err and "LIVE_EVENT_FRENZY" in err
    run_json = json.loads((seasons_dir / "unit" / "run.json").read_text())
    assert run_json["season_complete"] is False
    assert run_json["offseason_complete"] is False
    assert run_json["stopped_at"]["stop_index"] == "stop_04"
    assert "report" not in run_json
    assert not (seasons_dir / "unit" / "season_2026.md").exists()


def test_offseason_resume_after_handback_reaches_end_and_completes(tmp_path):
    """M-3652: a handback at stop_04 followed by --resume to WEEK returns complete=True."""
    handback = {"status": "handback", "kind": "Stuck",
                "reason": "goto LIVE_EVENT_FRENZY timed out on HUB_ROSTER"}
    first_stops = [
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "RESIGN"}},
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "FA_PREP"}},
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "FREE_AGENCY"}},
        handback,
    ]
    seasons_dir = str(tmp_path / "s")
    first = L.run("unit", runner=_runner([], season_stops() + first_stops), python="py",
                  seasons_dir=seasons_dir, saves_dir="/saves", do_report=False)
    assert first["season_complete"] is False
    assert first["stopped_at"]["stop_index"] == "stop_04"

    resumed_stops = [
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "DRAFT"}},
        {"status": "ok", "to": {"year": 2027, "phase": "WEEK", "week": 1}},
    ]
    second = L.run("unit", resume=True, runner=_runner([], resumed_stops), python="py",
                   seasons_dir=seasons_dir, saves_dir="/saves", do_report=False)
    assert second["season_complete"] is True
    assert second["offseason_complete"] is True
    assert second["stops"][-1]["to"]["phase"] == "WEEK"


def test_offseason_max_stops_before_week_is_incomplete(tmp_path, monkeypatch, capsys):
    """M-3658 B-F1: hitting max_stops before WEEK is incomplete, skips reports, and exits 3."""
    off_stops = [
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "RESIGN"}},
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "FA_PREP"}},
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "FREE_AGENCY"}},
    ]
    seasons_dir = tmp_path / "s"
    targets = _targets_file(tmp_path)
    monkeypatch.setattr(L, "SEASONS_DIR", str(seasons_dir))
    monkeypatch.setattr(L, "SAVES_DIR", "/saves")
    monkeypatch.setattr(L, "run", lambda name, **k: L._run_body(
        name, base_save=L.BASE_SAVE, resume=k.get("resume", False),
        offseason=k.get("offseason", True), max_stops=k.get("max_stops", 3),
        max_weeks=k.get("max_weeks", L.MAX_SEASON_STOPS), fast_season=k.get("fast_season", False),
        targets_path=k.get("targets_path"), runner=_runner([], season_stops() + off_stops),
        python="py", report_fn=k.get("report_fn", print),
        run_dir=str(seasons_dir / name),
        progress=L.Progress(str(seasons_dir / name), name, L.save_for(name), L.db_for(name), resume=k.get("resume", False)),
        steps=[], season_done=False, seed_plan=None, saves_dir="/saves",
        do_report=k.get("do_report", True), environ=None,
        decision_fn=None, decision_targets=None, feature_fn=None, feature_targets=None,
        allow_changed_save=False, t0=0.0, park_info=None,
    ))
    (seasons_dir / "unit").mkdir(parents=True)
    monkeypatch.setattr(L, "snapshot", lambda *a, **k: open(seasons_dir / "unit" / "snapshot.json", "w").write(json.dumps(_snapshot())))
    rc = L.main(["--run", "unit", "--max-stops", "3", "--targets", targets])
    assert rc == 3
    err = capsys.readouterr().err
    assert "max_stops reached before the next regular season" in err
    run_json = json.loads((seasons_dir / "unit" / "run.json").read_text())
    assert run_json["season_complete"] is False
    assert run_json["offseason_complete"] is False
    assert run_json["stopped_at"]["stop_index"] == "stop_03"
    assert run_json["stopped_at"]["reason"] == "max_stops reached before the next regular season"
    assert "report" not in run_json
    assert not (seasons_dir / "unit" / "season_2026.md").exists()


def test_offseason_handback_after_resume_records_run_dir_and_madden_stop(tmp_path, monkeypatch, capsys):
    """M-3658 B-F2: stopped_at records run_dir and madden_stop and main prints both."""
    handback = {"status": "handback", "kind": "Stuck",
                "reason": "goto LIVE_EVENT_FRENZY timed out on HUB_ROSTER",
                "run_dir": "/runs/unit/stop_01-2",
                "from_stop": {"year": 2026, "phase": "OFFSEASON", "stop": "FREE_AGENCY"}}
    seasons_dir = tmp_path / "s"
    first = L.run("unit", runner=_runner([], season_stops() + [
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "RESIGN"}},
        {"status": "handback", "kind": "Stuck", "reason": "stop 2"},
    ]), python="py", seasons_dir=str(seasons_dir), saves_dir="/saves", do_report=False)
    assert first["season_complete"] is False

    monkeypatch.setattr(L, "SEASONS_DIR", str(seasons_dir))
    monkeypatch.setattr(L, "SAVES_DIR", "/saves")
    monkeypatch.setattr(L, "run", lambda name, **k: L._run_body(
        name, base_save=L.BASE_SAVE, resume=True,
        offseason=True, max_stops=14, max_weeks=L.MAX_SEASON_STOPS, fast_season=False,
        targets_path=None, runner=_runner([], [handback]),
        python="py", report_fn=k.get("report_fn", print),
        run_dir=str(seasons_dir / name),
        progress=L.Progress(str(seasons_dir / name), name, L.save_for(name), L.db_for(name), resume=True),
        steps=[], season_done=True, seed_plan=None, saves_dir="/saves",
        do_report=False, environ=None,
        decision_fn=None, decision_targets=None, feature_fn=None, feature_targets=None,
        allow_changed_save=False, t0=0.0, park_info=None,
    ))
    rc = L.main(["--run", "unit", "--resume", "--no-report"])
    assert rc == 3
    err = capsys.readouterr().err
    assert "stop_01-2" in err and "FREE_AGENCY" in err
    run_json = json.loads((seasons_dir / "unit" / "run.json").read_text())
    assert run_json["stopped_at"]["run_dir"] == "/runs/unit/stop_01-2"
    assert run_json["stopped_at"]["madden_stop"] == "FREE_AGENCY"
    assert run_json["stopped_at"]["stop_index"] == "stop_01"


def test_offseason_failed_league_office_run_stops_and_exits_3(tmp_path, monkeypatch, capsys):
    """M-3671 H1: a FAILED league_office_runs row at an offseason stop fails the walk and exits 3."""
    off_stops = [
        {"status": "ok", "from_stop": {"year": 2026, "phase": "OFFSEASON", "stop": "RESIGN"},
         "to": {"year": 2026, "phase": "OFFSEASON", "stop": "RESIGN"}},
        {"status": "ok", "from_stop": {"year": 2026, "phase": "OFFSEASON", "stop": "DRAFT"},
         "to": {"year": 2026, "phase": "OFFSEASON", "stop": "RECAP_UDFA"}},
        {"status": "ok", "to": {"year": 2027, "phase": "WEEK", "week": 1}},
    ]
    call_idx = {"n": 0}
    def fake_reader(run, *, after_run_id=None):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            return [{"id": 10, "stage": "RESIGN", "season": 2026, "week": 25, "status": "WRITTEN", "error": None}]
        return [{"id": 28, "stage": "UDFA", "season": 2026, "week": 30, "status": "FAILED",
                 "error": "read-back failed: redraft pgid 2001 TeamIndex: wrote 32, read 14"}]

    seasons_dir = tmp_path / "s"
    targets = _targets_file(tmp_path)
    monkeypatch.setattr(L, "SEASONS_DIR", str(seasons_dir))
    monkeypatch.setattr(L, "SAVES_DIR", "/saves")
    monkeypatch.setattr(L, "run", lambda name, **k: L._run_body(
        name, base_save=L.BASE_SAVE, resume=False,
        offseason=True, max_stops=14, max_weeks=L.MAX_SEASON_STOPS, fast_season=False,
        targets_path=k.get("targets_path"), runner=_runner([], season_stops() + off_stops),
        python="py", report_fn=k.get("report_fn", print),
        run_dir=str(seasons_dir / name),
        progress=L.Progress(str(seasons_dir / name), name, L.save_for(name), L.db_for(name), resume=False),
        steps=[], season_done=False, seed_plan=None, saves_dir="/saves",
        do_report=k.get("do_report", True), environ=None,
        decision_fn=None, decision_targets=None, feature_fn=None, feature_targets=None,
        allow_changed_save=False, t0=0.0, park_info=None, run_status_reader=fake_reader,
    ))
    (seasons_dir / "unit").mkdir(parents=True)
    monkeypatch.setattr(L, "snapshot", lambda *a, **k: open(seasons_dir / "unit" / "snapshot.json", "w").write(json.dumps(_snapshot())))
    rc = L.main(["--run", "unit", "--targets", targets])
    assert rc == 3
    capsys.readouterr()
    run_json = json.loads((seasons_dir / "unit" / "run.json").read_text())
    assert run_json["season_complete"] is False
    assert run_json["offseason_complete"] is False
    assert len(run_json["stops"]) == 2
    assert "RECAP_UDFA" in run_json["stopped_at"]["reason"]
    assert "redraft pgid 2001 TeamIndex: wrote 32, read 14" in run_json["stopped_at"]["reason"]
    assert "report" not in run_json
    assert not (seasons_dir / "unit" / "season_2026.md").exists()


def test_offseason_all_stages_written_completes(tmp_path, monkeypatch):
    """M-3671 H1: when every offseason stop's league_office_runs row is WRITTEN, the run completes."""
    off_stops = [
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "RESIGN"}},
        {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "RECAP_UDFA"}},
        {"status": "ok", "to": {"year": 2027, "phase": "WEEK", "week": 1}},
    ]
    seq = iter([
        [{"id": 10, "stage": "RESIGN", "status": "WRITTEN", "error": None}],
        [{"id": 28, "stage": "UDFA", "status": "WRITTEN", "error": None}],
        [{"id": 29, "stage": "REGULAR_WEEK", "status": "WRITTEN", "error": None}],
    ])
    seasons_dir = tmp_path / "s"
    res = L.run("unit", runner=_runner([], season_stops() + off_stops), python="py",
                seasons_dir=str(seasons_dir), saves_dir="/saves", do_report=False,
                run_status_reader=lambda run, *, after_run_id=None: next(seq))
    assert res["season_complete"] is True
    assert res["offseason_complete"] is True


def _run_offseason_main(tmp_path, monkeypatch, off_stops, *, run_status_reader=None, runner_override=None):
    seasons_dir = tmp_path / "s"
    targets = _targets_file(tmp_path)
    monkeypatch.setattr(L, "SEASONS_DIR", str(seasons_dir))
    monkeypatch.setattr(L, "SAVES_DIR", "/saves")
    monkeypatch.setattr(L, "run", lambda name, **k: L._run_body(
        name, base_save=L.BASE_SAVE, resume=False,
        offseason=True, max_stops=14, max_weeks=L.MAX_SEASON_STOPS, fast_season=False,
        targets_path=k.get("targets_path"), runner=runner_override or _runner([], season_stops() + off_stops),
        python="py", report_fn=k.get("report_fn", print),
        run_dir=str(seasons_dir / name),
        progress=L.Progress(str(seasons_dir / name), name, L.save_for(name), L.db_for(name), resume=False),
        steps=[], season_done=False, seed_plan=None, saves_dir="/saves",
        do_report=k.get("do_report", True), environ=None,
        decision_fn=None, decision_targets=None, feature_fn=None, feature_targets=None,
        allow_changed_save=False, t0=0.0, park_info=None, run_status_reader=run_status_reader,
    ))
    (seasons_dir / "unit").mkdir(parents=True)
    monkeypatch.setattr(L, "snapshot", lambda *a, **k: open(seasons_dir / "unit" / "snapshot.json", "w").write(json.dumps(_snapshot())))
    rc = L.main(["--run", "unit", "--targets", targets])
    run_json = json.loads((seasons_dir / "unit" / "run.json").read_text())
    return rc, run_json


@pytest.mark.parametrize("stop_name", ["DRAFT", "RE-SIGN"])
def test_offseason_missing_league_office_row_fails_stop(tmp_path, monkeypatch, capsys, stop_name):
    """L2: DRAFT or RE-SIGN with no new league_office_runs row fails with LeagueOfficeMissing and rc 3."""
    off_stops = [{"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": stop_name}}]
    rc, run_json = _run_offseason_main(
        tmp_path, monkeypatch, off_stops, run_status_reader=lambda run, *, after_run_id=None: []
    )
    capsys.readouterr()
    assert rc == 3
    assert run_json["stopped_at"]["kind"] == "LeagueOfficeMissing"
    assert stop_name in run_json["stopped_at"]["reason"]


def test_offseason_unreadable_status_reader_fails_stop(tmp_path, monkeypatch, capsys):
    """L1: unreadable league_office_runs (DB error or missing psycopg) fails stop with LeagueOfficeUnreadable, rc 3."""
    import psycopg
    off_stops = [{"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "COMBINE"}}]
    monkeypatch.setattr(L, "dsn_for", lambda run: "host=localhost dbname=mu_scratch_unit_test")
    monkeypatch.setattr(L, "_max_league_office_run_id", lambda run: 5)
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: (_ for _ in ()).throw(psycopg.OperationalError("db down")))

    def _failing_reader(run, *, after_run_id=None):
        return L._read_league_office_runs(run, after_run_id=after_run_id)

    rc, run_json = _run_offseason_main(tmp_path, monkeypatch, off_stops, run_status_reader=_failing_reader)
    capsys.readouterr()
    assert rc == 3
    assert run_json["stopped_at"]["kind"] == "LeagueOfficeUnreadable"


def test_offseason_unreadable_max_run_id_fails_stop(tmp_path, monkeypatch):
    """L1: _max_league_office_run_id must not fall back to 0; unreadable DB fails stop with LeagueOfficeUnreadable."""
    import psycopg
    monkeypatch.setattr(L, "dsn_for", lambda run: "host=localhost dbname=mu_scratch_unit_test")
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: (_ for _ in ()).throw(psycopg.OperationalError("db down")))
    monkeypatch.setattr(L, "release", lambda *a, **k: None)
    monkeypatch.setattr(L, "advance", lambda *a, **k: {"status": "ok", "to": {"year": 2026, "phase": "OFFSEASON", "stop": "COMBINE"}})
    monkeypatch.setattr(L, "ingest", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ingest should not run")))
    stops = L.walk_offseason("unit", saves_dir=str(tmp_path), max_stops=1)
    assert len(stops) == 1
    assert stops[0]["status"] == "failed"
    assert stops[0]["kind"] == "LeagueOfficeUnreadable"


def test_l1_missing_psycopg_raises_unreadable(monkeypatch):
    """L1: missing psycopg raises LeagueOfficeUnreadableError in both _max_league_office_run_id and _read_league_office_runs."""
    import builtins
    real_import = builtins.__import__

    def _no_psycopg(name, *args, **kwargs):
        if name == "psycopg":
            raise ImportError("no psycopg")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_psycopg)
    with pytest.raises(L.LeagueOfficeUnreadableError):
        L._max_league_office_run_id("unit")
    with pytest.raises(L.LeagueOfficeUnreadableError):
        L._read_league_office_runs("unit", after_run_id=0)


# ---------------------------------------------------------------- M-3760 Cause 1 & Cause 2
def _init_resume_progress(seasons_dir, name="unit", *, season_done=True):
    run_dir = seasons_dir / name
    run_dir.mkdir(parents=True, exist_ok=True)
    p = L.Progress(str(run_dir), name, L.save_for(name), L.db_for(name), resume=False)
    p.add("clone")
    p.add("ingest-clone")
    if season_done:
        p.season_done()
    return run_dir


def test_resume_failed_week_replans_before_advance_and_refuses_if_plan_fails(tmp_path):
    """M-3760 Cause 1 & F3/F8: when latest league_office_runs for current (season, stage, week) is FAILED,
    resume replans on the current save before any advance (keyed by snapshot's (season, stage, week)),
    refuses (0 advances) if replan fails, and on season_done=True at REGULAR_WEEK never enters walk_offseason."""
    seasons_dir = tmp_path / "s"
    _init_resume_progress(seasons_dir, season_done=True)
    calls = []
    seen_keys = []

    def reader_fail(run, s, st, wk):
        seen_keys.append((s, st, wk))
        return {"id": 33, "stage": "REGULAR_WEEK", "season": s, "week": wk, "status": "FAILED", "error": "boom"}

    # Replan fails -> StepFailed raised, 0 advance calls; key matches snapshot's (2026, REGULAR_WEEK, 1)
    with pytest.raises(L.StepFailed, match="REGULAR_WEEK replan failed"):
        L.run(
            "unit",
            resume=True,
            runner=_runner(calls, office={"run_id": 33, "status": "FAILED", "error": "writer boom"}),
            python="py",
            seasons_dir=str(seasons_dir),
            saves_dir="/saves",
            do_report=False,
            week_status_reader=reader_fail,
        )
    assert seen_keys == [(2026, "REGULAR_WEEK", 1)]
    assert not any("advance" in c for c in calls)
    assert any("pipeline.league_office" in " ".join(c) for c in calls)
    joined0 = [" ".join(c) for c in calls]
    assert next(i for i, j in enumerate(joined0) if "quit" in j) < next(i for i, j in enumerate(joined0) if "pipeline.league_office" in j)

    # M-3777 F3: season_done=True when save is already at REGULAR_WEEK W1 -> replan runs, 0 advances, offseason finished
    calls_f3 = []
    res_f3 = L.run(
        "unit",
        resume=True,
        runner=_runner(calls_f3),
        python="py",
        seasons_dir=str(seasons_dir),
        saves_dir="/saves",
        do_report=False,
        week_status_reader=lambda run, s, st, wk: {
            "id": 33, "stage": "REGULAR_WEEK", "season": s, "week": wk, "status": "FAILED", "error": "boom"
        },
    )
    assert res_f3["season_complete"] is True
    assert res_f3["offseason_complete"] is True
    assert not any("advance" in c for c in calls_f3)
    assert any("pipeline.league_office" in " ".join(c) for c in calls_f3)

    # In-season resume (season_done=False): replan succeeds -> pipeline.league_office runs BEFORE advance
    seasons_dir2 = tmp_path / "s2"
    _init_resume_progress(seasons_dir2, season_done=False)
    calls2 = []
    res = L.run(
        "unit",
        resume=True,
        offseason=False,
        runner=_runner(calls2, [{"status": "ok", "to": {"year": 2026, "phase": "WEEK", "week": 2}}, STAFF]),
        python="py",
        seasons_dir=str(seasons_dir2),
        saves_dir="/saves",
        do_report=False,
        run_status_reader=lambda run, *, after_run_id=None: [
            {"id": 34, "stage": "REGULAR_WEEK", "season": 2026, "week": 2, "status": "WRITTEN", "error": None}
        ],
        week_status_reader=lambda run, s, st, wk: (
            {"id": 33, "stage": "REGULAR_WEEK", "season": s, "week": wk, "status": "FAILED", "error": "boom"}
            if wk == 1 else {"id": 34, "stage": "REGULAR_WEEK", "season": s, "week": wk, "status": "WRITTEN"}
        ),
    )
    assert res["season_complete"] is True
    joined = [" ".join(c) for c in calls2]
    plan_idx = next(i for i, j in enumerate(joined) if "pipeline.league_office" in j)
    adv_idx = next(i for i, j in enumerate(joined) if "advance" in j)
    assert plan_idx < adv_idx


def test_handback_after_save_sha_changed_ingests_before_next_advance(tmp_path):
    """M-3760 Cause 2 & F2/F7/F8: stop_01-7 handback with changed save_sha256 quits first, ingests/plans
    the save's real week, refuses without watch_save/league_office if quit fails, and stop_01-8 with W2
    missing refuses with LeagueOfficeMissing."""
    seasons_dir = tmp_path / "s"
    _init_resume_progress(seasons_dir, season_done=True)
    stop_01_7 = {
        "status": "handback",
        "kind": "Stuck",
        "screen": "QUIT_CONFIRM",
        "reason": "highlight on QUIT_CONFIRM is unreadable",
        "save_sha256": "52f9b6eb57473069329c82a7de7d7f0385a9bf982adf4b0ffe8f29c7b83af759",
        "save_sha256_after": "15801839b668909a3db68b495d78533f722e6a06cdf372969218113aa074e197",
    }
    stop_01_8 = {
        "status": "ok",
        "from": {"year": 2027, "phase": "WEEK", "week": 2},
        "to": {"year": 2027, "phase": "WEEK", "week": 3},
        "save_sha256": "15801839b668909a3db68b495d78533f722e6a06cdf372969218113aa074e197",
        "save_sha256_after": "3295e9bbb25afa75ca7500a146ad3e42493dcab173bbb434082c37b27a23bc15",
    }

    # F2 & F7: if quit does not reach FRANCHISE_LIST, 0 watch_save and 0 league_office calls, pilot_reason preserved
    calls_open = []
    base_open = _runner(calls_open, [dict(stop_01_7)])

    def runner_quit_stuck(cmd, **kw):
        if "quit" in cmd:
            calls_open.append([str(c) for c in cmd])
            return types.SimpleNamespace(
                returncode=1,
                stdout=json.dumps({"status": "handback", "screen": "QUIT_CONFIRM", "reason": "still on QUIT_CONFIRM"}),
                stderr="",
            )
        return base_open(cmd, **kw)

    stopped = L.walk_offseason(
        "unit",
        runner=runner_quit_stuck,
        python="py",
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [],
        week_status_reader=lambda run, s, st, wk: None,
    )
    assert len(stopped) == 1
    assert stopped[0]["status"] == "failed"
    assert stopped[0]["kind"] == "LeagueOfficeFailed"
    assert "save changed during handback" in stopped[0]["reason"]
    assert "franchise may still be open" in stopped[0]["reason"]
    assert "screen=QUIT_CONFIRM" in stopped[0]["reason"]
    assert "still on QUIT_CONFIRM" in stopped[0]["reason"]
    assert stopped[0]["pilot_kind"] == "Stuck"
    assert stopped[0]["pilot_reason"] == "highlight on QUIT_CONFIRM is unreadable"
    assert not any("pipeline.watch_save" in " ".join(c) for c in calls_open)
    assert not any("pipeline.league_office" in " ".join(c) for c in calls_open)

    # N2: resume when Madden is not running surfaces quit's why and screen clearly
    with pytest.raises(L.StepFailed, match="Madden is not running") as exc_n2:
        L._ensure_current_week_planned(
            "unit",
            runner=lambda cmd, **kw: types.SimpleNamespace(
                returncode=1,
                stdout=json.dumps({"status": "stopped", "why": "Madden is not running"}),
                stderr="",
            ),
            python="py",
            saves_dir="/saves",
            week_status_reader=lambda run, s, st, wk: None,
        )
    assert "screen=unknown" in str(exc_n2.value)

    # Quit ok -> quit -> snapshot -> ingest -> plan order; then stop_01-8 with W2 missing refuses
    calls = []
    ingested_w2 = {"done": False}
    base_runner = _runner(calls, [dict(stop_01_7)])

    def runner_with_ingest(cmd, **kw):
        res = base_runner(cmd, **kw)
        if "pipeline.watch_save" in " ".join(str(c) for c in cmd):
            ingested_w2["done"] = True
        return res

    def week_reader(run, s, st, wk):
        if ingested_w2["done"]:
            return {"id": 34, "stage": st, "season": s, "week": wk, "status": "WRITTEN", "error": None}
        return {"id": 33, "stage": st, "season": s, "week": wk, "status": "WRITTEN", "error": None}

    first = L.walk_offseason(
        "unit",
        runner=runner_with_ingest,
        python="py",
        work_dir=str(seasons_dir / "unit"),
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [
            {"id": 34, "stage": "REGULAR_WEEK", "season": 2027, "week": 2, "status": "WRITTEN", "error": None}
        ],
        week_status_reader=week_reader,
    )
    assert first[0]["save_changed_ingested"] is True
    joined = [" ".join(c) for c in calls]
    adv_idx = next(i for i, j in enumerate(joined) if "advance" in j)
    quit_after_idx = next(i for i, j in enumerate(joined) if i > adv_idx and "quit" in j)
    snap_idx = next(i for i, j in enumerate(joined) if i > adv_idx and "pc_save_reader" in j)
    ing_idx = next(i for i, j in enumerate(joined) if "pipeline.watch_save" in j)
    assert adv_idx < quit_after_idx < snap_idx < ing_idx
    quit_run_dirs = [c[c.index("--run-dir") + 1] for c in calls if "quit" in c and "--run-dir" in c]
    assert len(quit_run_dirs) == 2
    assert quit_run_dirs[0] != quit_run_dirs[1]
    assert "release-changed-save" in quit_run_dirs[1]

    # stop_01-8 replay with W2 still missing -> LeagueOfficeMissing refusal
    refused_w2 = L.walk_offseason(
        "unit",
        runner=_runner([], [dict(stop_01_8)]),
        python="py",
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [
            {"id": 35, "stage": "REGULAR_WEEK", "season": 2027, "week": 3, "status": "WRITTEN", "error": None}
        ],
        week_status_reader=lambda run, s, st, wk: None if wk == 2 else {"id": 35, "status": "WRITTEN"},
    )
    assert refused_w2[0]["status"] == "failed"
    assert refused_w2[0]["kind"] == "LeagueOfficeMissing"
    assert "WEEK 2 (2027)" in refused_w2[0]["reason"]

    # stop_01-8 replay when W2 IS WRITTEN -> completes
    second = L.walk_offseason(
        "unit",
        runner=_runner([], [dict(stop_01_8)]),
        python="py",
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [
            {"id": 35, "stage": "REGULAR_WEEK", "season": 2027, "week": 3, "status": "WRITTEN", "error": None}
        ],
        week_status_reader=lambda run, s, st, wk: {
            "id": 34, "stage": "REGULAR_WEEK", "season": 2027, "week": wk, "status": "WRITTEN", "error": None
        },
    )
    assert second[0]["status"] == "ok"


def test_walk_season_and_offseason_missing_regular_week_row_fails(tmp_path):
    """M-3760 H1 & M-3777 F1: REGULAR_WEEK checks derive (season, week) from the ingested run (never OCR
    headers) and require (season, REGULAR_WEEK, week-1) WRITTEN for week>=2 and week 18 for PLAYOFF_WEEK 19."""
    # F1: OCR header misreads 2028 on a 2026 week-4 stop, while WRITTEN rows exist for 2026 W3 & W4 -> PASS
    stops_ocr_slip = L.walk_season(
        "unit",
        max_weeks=1,
        runner=_runner([], [{
            "status": "ok",
            "from": {"year": 2028, "phase": "WEEK", "week": 4},
            "to": {"year": 2028, "phase": "WEEK", "week": 4},
        }]),
        python="py",
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [
            {"id": 4, "stage": "REGULAR_WEEK", "season": 2026, "week": 4, "status": "WRITTEN", "error": None}
        ],
        week_status_reader=lambda run, s, st, wk: (
            {"id": 3, "stage": "REGULAR_WEEK", "season": 2026, "week": 3, "status": "WRITTEN"}
            if (s, st, wk) == (2026, "REGULAR_WEEK", 3) else None
        ),
    )
    assert len(stops_ocr_slip) == 1
    assert stops_ocr_slip[0]["status"] == "ok"

    # walk_season: WEEK 2 with no league_office_runs row -> LeagueOfficeMissing
    stops_s = L.walk_season(
        "unit",
        runner=_runner([], [_week(2)]),
        python="py",
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [],
    )
    assert len(stops_s) == 1
    assert stops_s[0]["status"] == "failed"
    assert stops_s[0]["kind"] == "LeagueOfficeMissing"

    # walk_offseason: WEEK 3 landing with no league_office_runs row -> LeagueOfficeMissing
    stops_o = L.walk_offseason(
        "unit",
        runner=_runner([], [{"status": "ok", "to": {"year": 2027, "phase": "WEEK", "week": 3}}]),
        python="py",
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [],
    )
    assert len(stops_o) == 1
    assert stops_o[0]["status"] == "failed"
    assert stops_o[0]["kind"] == "LeagueOfficeMissing"

    # walk_offseason: stop_01-8 (from WEEK 2 -> WEEK 3) when WEEK 2 had no WRITTEN row -> LeagueOfficeMissing
    stops_prev = L.walk_offseason(
        "unit",
        runner=_runner([], [{
            "status": "ok",
            "from": {"year": 2027, "phase": "WEEK", "week": 2},
            "to": {"year": 2027, "phase": "WEEK", "week": 3},
        }]),
        python="py",
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [
            {"id": 35, "stage": "REGULAR_WEEK", "season": 2027, "week": 3, "status": "WRITTEN", "error": None}
        ],
        week_status_reader=lambda run, s, st, wk: None if wk == 2 else {"id": 35, "status": "WRITTEN"},
    )
    assert len(stops_prev) == 1
    assert stops_prev[0]["status"] == "failed"
    assert stops_prev[0]["kind"] == "LeagueOfficeMissing"
    assert "WEEK 2" in stops_prev[0]["reason"]

    # walk_season: PLAYOFF_WEEK 19 (WILDCARD) verifies REGULAR_WEEK 18 had a WRITTEN row
    stops_w18 = L.walk_season(
        "unit",
        runner=_runner([], [{
            "status": "ok",
            "from": {"year": 2027, "phase": "WEEK", "week": 18},
            "to": {"year": 2027, "phase": "WILDCARD", "week": 1},
        }]),
        python="py",
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [
            {"id": 40, "stage": "PLAYOFF_WEEK", "season": 2027, "week": 19, "status": "WRITTEN", "error": None}
        ],
        week_status_reader=lambda run, s, st, wk: None if wk == 18 else {"id": 40, "status": "WRITTEN"},
    )
    assert len(stops_w18) == 1
    assert stops_w18[0]["status"] == "failed"
    assert stops_w18[0]["kind"] == "LeagueOfficeMissing"
    assert "WEEK 18" in stops_w18[0]["reason"]

    # F1: missing (season, week) on ingested run refuses rather than skipping silently
    stops_nokey = L.walk_season(
        "unit",
        runner=_runner([], [_week(4)]),
        python="py",
        saves_dir="/saves",
        run_status_reader=lambda run, *, after_run_id=None: [
            {"id": 41, "stage": "REGULAR_WEEK", "season": None, "week": 4, "status": "WRITTEN", "error": None}
        ],
        week_status_reader=lambda run, s, st, wk: {"id": 40, "status": "WRITTEN"},
    )
    assert len(stops_nokey) == 1
    assert stops_nokey[0]["status"] == "failed"
    assert stops_nokey[0]["kind"] == "LeagueOfficeMissing"


def test_plan_seed_week_runs_seed_personality_when_written(tmp_path, monkeypatch):
    """M-3795 item 5: plan_seed_week runs tick-1 personality steps when league_office writes WRITTEN."""
    seen = []

    def runner(cmd, **kw):
        if cmd[0] == "node":
            out_path = cmd[cmd.index("--out") + 1]
            with open(out_path, "w") as fh:
                json.dump({"season": {"calendar_year": 2026, "week_index": 0,
                                      "week_type": "RegularSeason", "stage": "NFLSeason"}}, fh)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        return types.SimpleNamespace(returncode=0, stdout=json.dumps({"run_id": 1, "status": "WRITTEN"}), stderr="")

    res = L.plan_seed_week("unit", runner=runner, python="py", run_dir=str(tmp_path), saves_dir=str(tmp_path),
                           seed_personality_fn=lambda r, sp, s, w, environ=None: seen.append((r, sp, s, w)))
    assert res == {"status": "ok", "season": 2026, "week": 1}
    assert len(seen) == 1 and seen[0][0] == "unit" and seen[0][2:] == (2026, 1)

    # _seed_week_personality calls producers/promises/trade_requests only when tick 1 is missing
    from pipeline import watch_save as ws
    step_calls = []
    monkeypatch.setattr(ws, "personality_modes", lambda dsn: {"features": {}})
    monkeypatch.setattr(ws, "step_relationship_producers",
                        lambda sp, s, **kw: step_calls.append(("producers", s)) or {"status": "HELD"})
    monkeypatch.setattr(ws, "step_coach_promises",
                        lambda sp, s, **kw: step_calls.append(("promises", s)) or {"status": "off"})
    monkeypatch.setattr(ws, "step_trade_requests",
                        lambda sp, s, **kw: step_calls.append(("trade", s)) or {"status": "off"})

    class FakeCur:
        def __init__(self, present):
            self.present = present
            self._last = False

        def execute(self, sql, params=()):
            if "to_regclass" in sql:
                self._res = (True,)
            elif "relationship_producer_runs" in sql:
                self._res = (1,) if self.present else None
            elif "agent_loop_decisions" in sql:
                self._res = (1,) if self.present else None
            elif "personality_shadow_summaries" in sql:
                self._res = (1,) if self.present else None

        def fetchone(self):
            return self._res

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class FakeConn:
        def __init__(self, present):
            self.present = present

        def cursor(self):
            return FakeCur(self.present)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    L._seed_week_personality("unit", "/tmp/seed.json", 2026, 1, connect=lambda dsn: FakeConn(False))
    assert step_calls == [("producers", 2026), ("promises", 2026), ("trade", 2026)]
    step_calls.clear()
    L._seed_week_personality("unit", "/tmp/seed.json", 2026, 1, connect=lambda dsn: FakeConn(True))
    assert step_calls == []


def test_plan_seed_week_runs_personality_before_failed_office_and_persists_result(tmp_path, monkeypatch, capsys):
    """F6/F7: seed_personality_fn runs before league_office even on FAILED/StepFailed, and persists result."""
    events = []

    def make_runner(office_stdout=None, office_rc=0):
        def runner(cmd, **kw):
            if cmd[0] == "node":
                out_path = cmd[cmd.index("--out") + 1]
                with open(out_path, "w") as fh:
                    json.dump({"season": {"calendar_year": 2026, "week_index": 0,
                                          "week_type": "RegularSeason", "stage": "NFLSeason"}}, fh)
                return types.SimpleNamespace(returncode=0, stdout="", stderr="")
            events.append("office")
            return types.SimpleNamespace(returncode=office_rc, stdout=office_stdout or "", stderr="err")
        return runner

    def pers_fn(run, sp, s, w, environ=None):
        events.append("personality")
        return {"relationship_producers": {"status": "HELD"}}

    res_fail = L.plan_seed_week(
        "unit", runner=make_runner(json.dumps({"run_id": 2, "status": "FAILED", "error": "boom"})),
        python="py", run_dir=str(tmp_path), saves_dir=str(tmp_path), seed_personality_fn=pers_fn,
    )
    assert events == ["personality", "office"]
    assert res_fail["status"] == "failed"
    assert res_fail["personality"] == {"relationship_producers": {"status": "HELD"}}

    events.clear()
    res_rc = L.plan_seed_week(
        "unit", runner=make_runner("", office_rc=1),
        python="py", run_dir=str(tmp_path), saves_dir=str(tmp_path),
        seed_personality_fn=lambda r, sp, s, w, environ=None: events.append("personality") or {"error": "p-boom"},
    )
    assert events == ["personality", "office"]
    assert res_rc["status"] == "failed" and res_rc["personality"] == {"error": "p-boom"}

    # _seed_week_personality prints [WARN] on failure so it is visible in the run log
    from pipeline import watch_save as ws
    monkeypatch.setattr(ws, "personality_modes", lambda dsn: (_ for _ in ()).throw(RuntimeError("db down")))
    err_out = L._seed_week_personality("unit", "/tmp/seed.json", 2026, 1)
    assert err_out == {"error": "db down"}
    assert "[WARN] seed-week personality steps failed for unit: db down" in capsys.readouterr().out


def test_resume_ingests_missing_cutdown_before_advancing(tmp_path):
    """M-3795 item 5 (tick 31): resuming on PRESEASON_3 (CUTDOWN) ingests CUTDOWN before advancing."""
    calls = []

    def runner(cmd, **kw):
        calls.append([str(c) for c in cmd])
        if "quit" in cmd:
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({"status": "ok", "screen": "FRANCHISE_LIST"}),
                                         stderr="")
        if cmd[0] == "node":
            out_path = cmd[cmd.index("--out") + 1]
            with open(out_path, "w") as fh:
                json.dump({"season": {"calendar_year": 2027, "week_index": 3,
                                      "week_type": "PreSeason", "stage": "PreSeason"}}, fh)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")

    rows = [None, {"id": 32, "stage": "CUTDOWN", "season": 2026, "week": 31, "status": "WRITTEN", "error": None}]
    stage = L._ensure_current_week_planned(
        "unit", runner=runner, python="py", run_dir=str(tmp_path), saves_dir=str(tmp_path),
        week_status_reader=lambda run, s, st, wk: rows.pop(0) if (s, st, wk) == (2026, "CUTDOWN", 31) else None,
    )
    assert stage == "CUTDOWN"
    assert any("pipeline.watch_save" in " ".join(c) for c in calls)
    assert not any("pipeline.league_office" in " ".join(c) for c in calls)


def test_run_resume_ingests_missing_cutdown_before_any_advance(tmp_path):
    """F8: full season_loop.run(resume=True) on PreSeason week_index 3 (CUTDOWN 2026/31) ingests before any advance."""
    seasons_dir = tmp_path / "s"
    _init_resume_progress(seasons_dir, season_done=False)
    calls = []
    cutdown_rows = [None, {"id": 32, "stage": "CUTDOWN", "season": 2026, "week": 31, "status": "WRITTEN", "error": None}]
    base_runner = _runner(calls, [STOPPED])

    def runner(cmd, **kw):
        if cmd[0] == "node":
            calls.append([str(c) for c in cmd])
            out_path = cmd[cmd.index("--out") + 1]
            with open(out_path, "w") as fh:
                json.dump({"season": {"calendar_year": 2027, "week_index": 3,
                                      "week_type": "PreSeason", "stage": "PreSeason"}}, fh)
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        return base_runner(cmd, **kw)

    def ws_reader(run, s, st, wk):
        if (s, st, wk) == (2026, "CUTDOWN", 31):
            return cutdown_rows.pop(0)
        return {"id": 32, "stage": st, "season": s, "week": wk, "status": "WRITTEN", "error": None}

    out = L.run(
        "unit", resume=True, runner=runner, python="py",
        seasons_dir=str(seasons_dir), saves_dir="/saves", do_report=False, offseason=False,
        week_status_reader=ws_reader,
    )
    assert out["season_complete"] is False
    cmd_strings = [" ".join(c) for c in calls]
    ingest_idx = next(i for i, s in enumerate(cmd_strings) if "pipeline.watch_save" in s)
    adv_idx = next(i for i, s in enumerate(cmd_strings) if "advance" in s)
    assert ingest_idx < adv_idx


def test_verify_roster_integrity_recycled_pgid_picks_live_row_both_orders():
    """F3: a Retired row sharing a draft pick's pgid must not mask the live Signed player in either row order."""
    signed_felix = {"pgid": 2548, "row": 2050, "status": "Signed", "team_index": 5}
    retired_phillips = {"pgid": 2548, "row": 2119, "status": "Retired", "team_index": 32}
    for rows in ([signed_felix, retired_phillips], [retired_phillips, signed_felix]):
        snap = {"players": rows, "roster_integrity": {"ok": True, "violations": []}}
        L.verify_roster_integrity(snap, expected_picks=[{"pgid": 2548, "team_index": 5}])


def test_the_season_walk_checks_the_save_year_on_every_advance(tmp_path):
    """audit-c1 M-4446 run-driver MED, from the M-4438 episode: a resumed `--resume 2027 2028`
    loop walked one week labelled "2027" on a 2028 save because nothing compared the two.

    `walk_season(year=...)` passes the year to every `advance`, and the pilot refuses a save whose
    own header names another year before it loads or presses anything. Without the year the command
    is exactly what it was, so every existing driver keeps working.
    """
    calls = []
    L.walk_season("unit", runner=_runner(calls, [_week(2)]), python="py",
                  work_dir=str(tmp_path / "a"), max_weeks=2, year=2027)
    advances = [c for c in calls if "advance" in c]
    assert advances and all("--year" in c for c in advances), advances
    assert all(c[c.index("--year") + 1] == "2027" for c in advances), advances

    calls = []
    L.walk_season("unit", runner=_runner(calls, [_week(2)]), python="py",
                  work_dir=str(tmp_path / "b"), max_weeks=1)
    assert not any("--year" in c for c in calls if "advance" in c)


def test_the_season_loop_walk_names_the_saves_own_year(tmp_path, monkeypatch):
    """audit-c1 M-4446 run-driver MED, second half: the guard existed but no caller passed a year.

    `season_loop._run_body` now reads the clone's own header and every advance carries `--year`, so
    the M-4438 shape — a year loop walking the next season under the last one's label — is refused
    by the pilot before it loads or presses anything (`jobs.require_season_year`'s own refusal is
    pinned in `tests/test_madden_pilot_jobs.py`). The save keeps the season's year through STAFF,
    so the season's own stops are never refused.
    """
    from tools.madden_pilot import jobs as pilot_jobs

    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CAREER-TUNE-UNIT").write_bytes(b"save")
    monkeypatch.setattr(pilot_jobs, "_save_header",
                        lambda path: {"year": 2027, "phase": "WEEK", "week": 1})
    calls = []
    L.run("unit", runner=_runner(calls, season_stops()), python="py",
          seasons_dir=str(tmp_path / "s"), saves_dir=str(saves), do_report=False, offseason=False)
    advances = [c for c in calls if "advance" in c]
    assert advances and all("--year" in c for c in advances), advances
    assert all(c[c.index("--year") + 1] == "2027" for c in advances), advances
