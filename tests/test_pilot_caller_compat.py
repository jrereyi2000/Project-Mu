"""Batch callers of the Madden pilot (PILOT_STEP_ADVANCE_PLAN Unit 4 `caller-compat`).

The pilot became a stepped engine: with no flag, `sim-season` / `advance` / `watch-game` run one
step and hand back (D3=A). The batch callers — `engines.tuning.season_loop`,
`engines.tuning.supersim_loop` and `tools.mod_check.runner` — are the callers that want the
whole bounded loop, so each passes `--auto` explicitly, and each surfaces a hand-back instead of
reporting a bare exit code 2: `handback.json`'s screen, reason and screenshot (plan §2.1, §8 D4=A).

Offline, no PC and no database: every CLI goes through a fake runner and every process is a fake.
"""
import io
import json
import os
import time
import types

import pytest

from engines.tuning import season_loop as L
from engines.tuning import supersim_loop as S
from pipeline.gpu_queue import process_check as PC
from tools.mod_check import runner


@pytest.fixture(autouse=True)
def no_live_process_probe(monkeypatch):
    """The tuning loop's fresh apply asks whether Madden or MMC is open before it deletes anything (M-2511), and
    these iterations go through the loop's own default probe; a test never asks the live PC for that answer
    (audit-11 M-1442 F1, the conftest precedent for the close's probe). `tests/test_tuning_loop.py` proves the
    refusal itself, with an injected `running=`."""
    monkeypatch.setattr(PC, "process_running_state", lambda names: PC.NOT_RUNNING)


HANDBACK = {
    "status": "handback",
    "kind": "StepHandback",
    "reason": "step complete on SUPERSIM_MENU",
    "screen": "SUPERSIM_MENU",
    "last_known": "SUPERSIM_MENU",
    "screenshot": "/runs/2026-11-13_x/steps/0024_SUPERSIM_MENU.png",
    "step": 24,
}


def _write_handback(run_dir):
    with open(run_dir / "handback.json", "w") as fh:
        json.dump(HANDBACK, fh)


def _exit(code, stdout="", stderr=""):
    return types.SimpleNamespace(returncode=code, stdout=stdout, stderr=stderr)


# ---------------------------------------------------------------- season_loop
def test_sim_season_passes_auto_and_its_run_dir(tmp_path):
    """`--auto` is explicit: without it the stepped pilot hands back at its first boundary."""
    calls = []

    def runner(cmd, **kw):
        calls.append([str(c) for c in cmd])
        return _exit(0, stdout="ok")

    L.sim("UNIT", "regular-season-end", runner=runner, python="py", run_dir=str(tmp_path))
    (cmd,) = calls
    assert cmd[:4] == ["py", "-m", "tools.madden_pilot", "sim-season"]
    assert "--auto" in cmd
    assert cmd[cmd.index("--run-dir") + 1] == str(tmp_path)


def test_sim_season_names_a_handback_instead_of_a_bare_exit_2(tmp_path):
    def runner(cmd, **kw):
        _write_handback(tmp_path)          # the pilot writes it during the call
        return _exit(2, stdout="", stderr="")

    with pytest.raises(L.StepFailed) as info:
        L.sim("UNIT", "regular-season-end", runner=runner, python="py", run_dir=str(tmp_path))
    message = str(info.value)
    assert "exit 2" in message
    assert "screen=SUPERSIM_MENU" in message
    assert "reason=step complete on SUPERSIM_MENU" in message
    assert "screenshot=/runs/2026-11-13_x/steps/0024_SUPERSIM_MENU.png" in message


def test_sim_season_does_not_cite_a_stale_handback_after_exit_1(tmp_path):
    """`sim()` reuses its run dir across a resume: a handback left by an earlier attempt must
    not be cited for a later exit-1 failure (LOW-11)."""
    _write_handback(tmp_path)
    old = time.time() - 600
    os.utime(tmp_path / "handback.json", (old, old))

    def runner(cmd, **kw):
        return _exit(1, stdout="", stderr="refused")

    with pytest.raises(L.StepFailed) as info:
        L.sim("UNIT", "regular-season-end", runner=runner, python="py", run_dir=str(tmp_path))
    message = str(info.value)
    assert "sim regular-season-end failed (exit 1)" in message
    assert "handback" not in message


def test_sim_season_cites_a_handback_written_during_the_call(tmp_path):
    def runner(cmd, **kw):
        _write_handback(tmp_path)
        return _exit(2, stdout="", stderr="")

    with pytest.raises(L.StepFailed) as info:
        L.sim("UNIT", "regular-season-end", runner=runner, python="py", run_dir=str(tmp_path))
    assert "screen=SUPERSIM_MENU" in str(info.value)


def test_sim_season_without_a_handback_keeps_its_old_message(tmp_path):
    def runner(cmd, **kw):
        return _exit(1, stdout="", stderr="refused")

    with pytest.raises(L.StepFailed) as info:
        L.sim("UNIT", "playoffs-end", runner=runner, python="py", run_dir=str(tmp_path))
    assert "sim playoffs-end failed (exit 1)" in str(info.value)
    assert "handback" not in str(info.value)


def test_advance_passes_auto(tmp_path):
    calls = []

    def runner(cmd, **kw):
        calls.append([str(c) for c in cmd])
        return _exit(0, stdout=json.dumps({"status": "ok", "to": {"phase": "WEEK", "week": 3}}))

    res = L.advance("UNIT", runner=runner, python="py", run_dir=str(tmp_path))
    (cmd,) = calls
    assert cmd[:4] == ["py", "-m", "tools.madden_pilot", "advance"]
    assert "--auto" in cmd
    assert res["status"] == "ok" and res["returncode"] == 0


def test_advance_adds_the_handback_fields_to_its_result(tmp_path):
    """`advance` returns the stop instead of raising, so the loop's record must carry the
    hand-back too — that record is what ends the season and names the screenshot to catalogue."""
    def runner(cmd, **kw):
        return _exit(2, stdout=json.dumps({"status": "handback", "step": 24}))

    _write_handback(tmp_path)
    res = L.advance("UNIT", runner=runner, python="py", run_dir=str(tmp_path))
    assert res["returncode"] == 2
    assert res["handback"]["screen"] == "SUPERSIM_MENU"
    assert res["screen"] == "SUPERSIM_MENU"
    assert res["reason"] == "step complete on SUPERSIM_MENU"
    assert res["screenshot"].endswith("0024_SUPERSIM_MENU.png")


# ---------------------------------------------------------------- supersim_loop
TARGETS = {"meta": {"seasons": [2015, 2025]},
           "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
FIELDS = [{"asset": "football/attribsys/data/supersim_x", "path": "Run.Chance",
           "start": 0.5, "step": 0.1, "min": 0.0, "max": 1.0}]


def _snapshot():
    """A complete 32-team regular season — 272 finished games, 17 a team — because the supersim loop now voids a
    repeat whose snapshot is not one (M-3124 HIGH-2, M-3127)."""
    box = {"OFFPASSYARDS": 240, "OFFRUSHYARDS": 110, "SACKS": 2, "GIVEAWAYS": 1}
    games, rot = [], list(range(1, 32))
    for _ in range(17):
        pairs = [(0, rot[0])] + [(rot[i], rot[-1 - i]) for i in range(1, 16)]
        games += [{"franchise_year": 0, "week_type": "RegularSeason", "status": "HomeWon", "home_team_index": h,
                   "away_team_index": a, "home_score": 24, "away_score": 20, "home_team_stats": box,
                   "away_team_stats": box} for h, a in pairs]
        rot = rot[1:] + rot[:1]
    return {"season": {"calendar_year": 2026, "franchise_year": 0}, "games": games, "players": []}


def _applied_receipt(moddata, builds_root, run="unit"):
    """Plays MMC: the applied tree's `Data/mods.json` lists the built tuning mod at its own stamp.

    The tuning loop voids an iteration whose applied receipt does not show the values it built (M-2433–M-2435),
    so a fake runner that never applies a pack must write this at the `launch` step."""
    from tools.mod_builder import mod_file_name
    recipe = json.loads((builds_root / S.slug_for(run) / "recipe.json").read_text())
    folder = moddata / S.PACK / "Data"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "mods.json").write_text(json.dumps([{"name": recipe["title"], "version": recipe["version"],
                                                  "category": "Gameplay", "link": "",
                                                  "file_name": mod_file_name(recipe["slug"])}]))


def _launch_receipt(cmd):
    """Plays the pilot's `launch`: its own `result.json` in the repeat's `--run-dir`, with a clean proof.

    The tuning loop scores an iteration only on a receipt that proves the apply (`applied_verified`), on the
    MMC route the consumed data path (`data_path_verified`, audit-cp M-2986/M-3037) and a modded landing
    (`landing_screen`), so a fake launch has to write all three. Every repeat also names the same running
    process, because repeats `>= 1` reuse the game repeat 0 launched (JR 2026-11-29)."""
    where = cmd[cmd.index("--run-dir") + 1]
    os.makedirs(where, exist_ok=True)
    repeat = int(os.path.basename(where).rsplit("_", 1)[-1] or 0)
    with open(os.path.join(where, "result.json"), "w") as fh:
        json.dump({"job": "launch", "status": "ok", "pack": S.PACK, "applied_verified": True,
                   "applied": {"pack": S.PACK, "verified": True},
                   "data_path_expected": f"ModData\\{S.PACK}",
                   "data_path_actual": f"ModData\\{S.PACK}", "data_path_verified": True,
                   "data_path_source": "datapath_old", "launch_start": "cmd-start",
                   "already_running": repeat > 0,
                   "process": {"pid": 4242, "started": 1000.0, "name": "Madden27.exe"},
                   "landing_screen": "modded", "landing_screen_name": "FRANCHISE_LANDING"}, fh)


def test_supersim_season_passes_auto_and_an_iteration_run_dir(tmp_path):
    calls = []
    builds, moddata = tmp_path / "builds", tmp_path / "ModData"

    def runner(cmd, **kw):
        calls.append([str(c) for c in cmd])
        if cmd[2:4] == ["tools.madden_pilot", "launch"]:
            _applied_receipt(moddata, builds)
            _launch_receipt(cmd)
        if cmd[0] == "node":
            out = cmd[cmd.index("--out") + 1]
            with open(out, "w") as fh:
                json.dump(_snapshot(), fh)
        return _exit(0, stdout="ok")

    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(TARGETS))
    out = S.run("unit", FIELDS, max_iters=1, check_ebx=lambda: True, runner=runner,
                targets_path=str(tpath), runs_dir=str(tmp_path / "runs"),
                builds_root=str(builds), saves_dir="/saves", moddata=str(moddata), python="py",
                report=lambda entry: None, close_madden=lambda: None)
    (sim,) = [c for c in calls if "sim-season" in c]
    assert "--auto" in sim
    import os
    assert sim[sim.index("--run-dir") + 1] == os.path.join(out["run_dir"], "iter_000", "pilot_0")


def test_supersim_repeats_get_their_own_pilot_run_dir(tmp_path):
    """Two repeats in one iteration must not share `iter_000/pilot`: `--auto` on a used run dir
    restarts at `steps/0001` and overwrites the first repeat's frames and result (LOW-10)."""
    calls = []
    builds, moddata = tmp_path / "builds", tmp_path / "ModData"

    def runner(cmd, **kw):
        calls.append([str(c) for c in cmd])
        if cmd[2:4] == ["tools.madden_pilot", "launch"]:
            _applied_receipt(moddata, builds)
            _launch_receipt(cmd)
        if cmd[0] == "node":
            with open(cmd[cmd.index("--out") + 1], "w") as fh:
                json.dump(_snapshot(), fh)
        return _exit(0, stdout="ok")

    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(TARGETS))
    out = S.run("unit", FIELDS, max_iters=1, repeats=2, check_ebx=lambda: True, runner=runner,
                targets_path=str(tpath), runs_dir=str(tmp_path / "runs"),
                builds_root=str(builds), saves_dir="/saves", moddata=str(moddata), python="py",
                report=lambda entry: None, close_madden=lambda: None)
    dirs = [c[c.index("--run-dir") + 1] for c in calls if "sim-season" in c]
    assert len(dirs) == 2
    assert len(set(dirs)) == 2, f"both repeats share one pilot run dir: {dirs}"
    it_dir = os.path.join(out["run_dir"], "iter_000")
    assert all(os.path.dirname(d) == it_dir for d in dirs)


def test_supersim_names_a_handback_instead_of_a_bare_exit_2(tmp_path):
    builds, moddata = tmp_path / "builds", tmp_path / "ModData"

    def runner(cmd, **kw):
        if cmd[2:4] == ["tools.madden_pilot", "launch"]:
            _applied_receipt(moddata, builds)
            _launch_receipt(cmd)
        if "sim-season" in cmd:
            run_dir = cmd[cmd.index("--run-dir") + 1]
            import os
            os.makedirs(run_dir, exist_ok=True)
            with open(os.path.join(run_dir, "handback.json"), "w") as fh:
                json.dump(HANDBACK, fh)
            return _exit(2, stdout="", stderr="")
        return _exit(0, stdout="ok")

    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(TARGETS))
    with pytest.raises(S.StepFailed) as info:
        S.run("unit", FIELDS, max_iters=1, check_ebx=lambda: True, runner=runner,
              targets_path=str(tpath), runs_dir=str(tmp_path / "runs"),
              builds_root=str(builds), saves_dir="/saves", moddata=str(moddata), python="py",
              report=lambda entry: None, close_madden=lambda: None)
    message = str(info.value)
    assert "sim season failed (exit 2)" in message
    assert "screen=SUPERSIM_MENU" in message
    assert "screenshot=" in message


# ---------------------------------------------------------------- mod_check
class _FakeProcess:
    """A finished background job whose own directory holds (or does not hold) its result."""

    def __init__(self, exit_code, native):
        self.pid = 4242
        self._returncode = exit_code
        self.native = native
        self.stdout = io.StringIO("watch-game: loading the franchise\n")
        self.stderr = io.StringIO("")

    def poll(self):
        return self._returncode

    def wait(self, timeout=None):
        return self._returncode


def test_mod_check_watch_game_passes_auto(tmp_path, monkeypatch):
    """`wait_for` starts the job itself: without `--auto` the pilot stops after its first step
    and no ready marker is ever written."""
    made = []

    def factory(command, **kw):
        native = tmp_path / "watch-game" / "01_kickoff"
        native.mkdir(parents=True, exist_ok=True)
        token = command[command.index("--ready-token") + 1]
        (native / runner.READY_FILE).write_text(json.dumps({
            "anchor": "kickoff", "route": "kickoff", "screen": "GAME_KICKOFF", "hold_seconds": 28,
            "ready_token": token, "pid": 4242, "hold_until_epoch": 10 ** 12}), encoding="utf-8")
        process = _FakeProcess(None, native)
        process.pid = 4242
        made.append((list(command), process))
        return process

    monkeypatch.setattr(runner.subprocess, "Popen", factory)
    driver = runner.PilotDriver(run_dir=tmp_path)
    driver.start("CAREER-TUNE-CHKA")
    driver.wait_for("kickoff", timeout_s=5, hold_s=28, record_s=8)
    (command, _process), = made
    assert command[:4] == ["python3", "-m", "tools.madden_pilot", "watch-game"]
    assert "--auto" in command


def test_mod_check_reports_a_handback_instead_of_a_missing_result(tmp_path):
    native = tmp_path
    (native / runner.HANDBACK_FILE).write_text(json.dumps(HANDBACK), encoding="utf-8")
    process = _FakeProcess(2, native)
    job = {"process": process, "dir": native, "hold": 28, "cue": "kickoff", "exit_timeout": 60}
    driver = runner.PilotDriver(run_dir=tmp_path)
    collected = driver._collect_job(job)
    assert "SUPERSIM_MENU" in collected["why"]
    assert "step complete on SUPERSIM_MENU" in collected["why"]
    assert "0024_SUPERSIM_MENU.png" in collected["why"]
    assert collected["handback"]["screen"] == "SUPERSIM_MENU"
    problem = driver._job_problem(job, collected)
    assert problem.startswith("exited 2")
    assert "SUPERSIM_MENU" in problem


def test_mod_check_still_says_a_missing_result_without_a_handback(tmp_path):
    process = _FakeProcess(2, tmp_path)
    job = {"process": process, "dir": tmp_path, "hold": 28, "cue": "kickoff", "exit_timeout": 60}
    driver = runner.PilotDriver(run_dir=tmp_path)
    collected = driver._collect_job(job)
    assert "wrote no result.json" in collected["why"]
    assert collected["handback"] is None


def _real_auto_handback(tmp_path, monkeypatch):
    """Run a real `watch-game --auto --dry-run` that hands back, as the pilot writes it.

    The job decorator writes BOTH `result.json` (status "handback") and `handback.json`, so a
    collector that reads `handback.json` only when `result.json` is missing never sees it (LOW-9).
    """
    from tools.madden_pilot import __main__ as cli, jobs, navigate

    monkeypatch.setattr(navigate, "send_notice", lambda *a, **k: None)

    def stuck(pilot, *args, **kwargs):
        pilot.stop("re-reading the highlight on GAME_PREGAME_READY landed on UNKNOWN", navigate.Stuck)

    monkeypatch.setattr(jobs, "_start_game", stuck)
    run_dir = tmp_path / "auto_watch"
    rc = cli.main(["watch-game", "--save", "CAREER-TUNE-X", "--run-dir", str(run_dir),
                   "--dry-run", "--auto", "--hold-seconds", "2", "--ready-token", "tok"])
    return run_dir, rc


def test_mod_check_collects_the_screen_and_screenshot_of_a_real_auto_handback(tmp_path, monkeypatch):
    run_dir, rc = _real_auto_handback(tmp_path, monkeypatch)
    assert rc == 2
    assert json.loads((run_dir / "result.json").read_text())["status"] == "handback"
    assert (run_dir / "handback.json").is_file()
    written = json.loads((run_dir / "handback.json").read_text())
    assert written["screen"] and written["screenshot"]

    process = _FakeProcess(rc, run_dir)
    job = {"process": process, "dir": run_dir, "hold": 28, "cue": "kickoff", "exit_timeout": 60}
    driver = runner.PilotDriver(run_dir=tmp_path / "mc")
    collected = driver._collect_job(job)
    assert collected["handback"]["screen"] == written["screen"]
    assert collected["handback"]["screenshot"] == written["screenshot"]
    problem = driver._job_problem(job, collected)
    assert problem.startswith("exited 2")
    assert written["screen"] in problem
    assert written["screenshot"] in problem

    # ... and the same stop reaches the run report, which is what the operator reads
    driver._jobs = [job]
    finished = driver.finish()
    assert finished["handback"]["screen"] == written["screen"]
    operational = runner._operational(finished, None)
    assert operational["status"] == "cleanup_failed"
    assert written["screen"] in operational["why"]
    assert written["screenshot"] in operational["why"]
