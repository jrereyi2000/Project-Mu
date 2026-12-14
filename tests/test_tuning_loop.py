"""engines/tuning progression_fit + supersim_loop (docs/done/MADDEN_PILOT_AND_TUNING_PLAN.md §2.4, §4).
Offline: synthetic snapshots, no Madden, no pilot, no harness, no database. The supersim loop's CLI steps go through a
fake runner."""
import json
from pathlib import Path
import os
import types

import pytest

from engines import progression as P
from engines.tuning import progression_fit as F
from engines.tuning import supersim_loop as S
from pipeline.gpu_queue import process_check as PC


# The genuine three-state probe, captured before any fixture pins it: the real-probe tests (audit-cp LOW-2) put
# this back and fake only `tasklist` itself, so the parsing and the "any of the names" semantics are the live code.
_REAL_PROCESS_RUNNING_STATE = PC.process_running_state


@pytest.fixture(autouse=True)
def no_live_process_probe(monkeypatch):
    """The fresh apply asks whether Madden or MMC is open before it deletes anything (M-2511); a test never asks
    the live PC for that answer (audit-11 M-1442 F1, the conftest precedent for the close's own probe). The default
    here is "both closed", so an iteration behaves as it always has; a test that wants a running game patches this
    or injects `running=` into `clear_applied_tree`."""
    monkeypatch.setattr(PC, "process_running_state", lambda names: PC.NOT_RUNNING)


# ---------- a tiny synthetic league ----------

ROSTER = (("QB", 2), ("HB", 2), ("WR", 4), ("TE", 2), ("LT", 1), ("LG", 1), ("C", 1), ("RG", 1), ("RT", 1),
          ("DT", 2), ("LE", 1), ("RE", 1), ("MLB", 2), ("LOLB", 1), ("ROLB", 1), ("CB", 3), ("FS", 1), ("SS", 1),
          ("K", 1), ("P", 1))
DEVS = ("Normal", "Normal", "Normal", "College_Impact", "College_Star")


def _player(pgid, team, pos, age, ovr, years_pro, games=None):
    stats = []
    if games is not None:
        stats = [{"kind": "offense", "stats": {"SEAS_YEAR": -1, "GAMESPLAYED": games, "RUSHYARDS": ovr * 5,
                                                 "RECYARDS": ovr * 3, "PASSYARDS": ovr * 20 if pos == "QB" else 0}}]
    return {"pgid": pgid, "team_index": team, "status": "Signed", "position": pos, "age": age, "overall": ovr,
            "years_pro": years_pro, "dev_trait": DEVS[pgid % len(DEVS)],
            "injury": {"status": "Injured" if pgid % 9 == 0 else "Uninjured"}, "season_stats": stats}


def tiny_snapshot(teams=2):
    players, pgid = [], 1
    for team in range(teams):
        for pos, n in ROSTER:
            for i in range(n + 1):           # one backup more than the starters
                age = 22 + (pgid * 7) % 13
                ovr = max(55, min(97, 92 - 6 * i - abs(age - 27) + (pgid * 5) % 7))
                players.append(_player(pgid, team, pos, age, ovr, max(0, age - 22), games=12 + pgid % 6))
                pgid += 1
    players.append({**_player(pgid, 32, "WR", 25, 70, 3), "status": "FreeAgent"})    # not rostered
    return {"season": {"calendar_year": 2026, "franchise_year": 0, "week_type": "RegularSeason"},
            "players": players, "games": []}


CAREERS = {"years_share": {"0": 0.2, "1-2": 0.28, "3-5": 0.29, "6+": 0.23},
           "games_rel": {"0": 0.56, "1-2": 0.76, "3-5": 0.71, "6+": 1.0}, "games": {}, "retention_biased": {},
           "meta": {"source": "synthetic", "careers": 0, "active": 0, "last_season": 2025}}


# ---------- progression_fit ----------

def test_league_from_snapshot_keeps_rostered_players_and_rookies():
    lg = F.league_from_snapshot(tiny_snapshot())
    assert len(lg["players"]) == 2 * sum(n + 1 for _, n in ROSTER)
    assert all(p["team"] < 32 for p in lg["players"])
    assert lg["rookies"] and all(r["ovr"] for r in lg["rookies"])
    assert lg["last_year"] == -1
    assert {p["dev"] for p in lg["players"]} <= {"Normal", "Star", "Superstar", "X-Factor"}
    assert lg["shape"]["players"] == len(lg["players"])


def test_replay_is_deterministic_under_a_seed():
    snap = tiny_snapshot()
    a = F.replay(snap, seasons=3, seed=4)
    b = F.replay(snap, seasons=3, seed=4)
    assert a == b
    assert len(a["seasons"]) == 3
    assert all(s["shape"]["players"] == a["players"] for s in a["seasons"])      # league size holds
    c = F.replay(snap, seasons=3, seed=5)
    assert c["seasons"] != a["seasons"]


def test_replay_ages_players_and_brings_in_rookies():
    lg = F.league_from_snapshot(tiny_snapshot())
    h = F.replay(lg, seasons=1, seed=0, hold_shape=False)
    s = h["seasons"][0]
    assert s["exits"] == s["rookies"] > 0                          # one rookie per leaver: the size holds
    assert s["shape"]["years_share"]["0"] > 0
    # expected exits are the save's rookie class size: on a bigger league the draw lands close to it
    big = F.league_from_snapshot(tiny_snapshot(teams=8))
    exits = F.replay(big, seasons=1, seed=0, hold_shape=False)["seasons"][0]["exits"]
    assert abs(exits - len(big["rookies"])) <= 0.35 * len(big["rookies"])
    assert F.replay(big, seasons=1, seed=0, hold_shape=False)["seasons"][0]["shape"]["avg_age"] != big["shape"]["avg_age"]


def test_params_patch_and_restore():
    before_offset, before_weight = P.AGE_BAND_OFFSET, P.PERF_WEIGHT
    mtime = os.path.getmtime(P.__file__)
    with F.patched({"AGE_BAND_OFFSET[2]": -1.5, "PERF_WEIGHT": 0.4, "STAR_OVR": 88.4}):
        assert P.AGE_BAND_OFFSET[2] == -1.5 and isinstance(P.AGE_BAND_OFFSET, tuple)
        assert P.AGE_BAND_OFFSET[0] == before_offset[0]
        assert P.PERF_WEIGHT == 0.4
        assert P.STAR_OVR == 88 and isinstance(P.STAR_OVR, int)
    assert P.AGE_BAND_OFFSET is before_offset and P.PERF_WEIGHT == before_weight
    with pytest.raises(RuntimeError):
        with F.patched({"BAND_GROWTH_PER_SPREAD[0][1]": 0.9}):
            assert P.BAND_GROWTH_PER_SPREAD[0] == (24, 0.9)
            raise RuntimeError("boom")
    assert P.BAND_GROWTH_PER_SPREAD[0] == (24, 0.5)
    with pytest.raises(KeyError):
        with F.patched({"PERF_WEIGHT": 0.1, "NO_SUCH_CONSTANT": 1}):
            pass
    assert P.PERF_WEIGHT == before_weight
    with pytest.raises(KeyError):
        F.get_param("compute_player_delta")
    assert os.path.getmtime(P.__file__) == mtime                  # the module file is never written


def test_replay_params_are_restored_afterwards():
    before = P.AGE_BAND_OFFSET
    F.replay(tiny_snapshot(), seasons=1, params={"AGE_BAND_OFFSET[0]": 1.0}, hold_shape=False)
    assert P.AGE_BAND_OFFSET == before


def test_fit_improves_a_planted_bad_constant():
    snap = tiny_snapshot(teams=3)
    out = F.fit(snap, budget=14, seed=0, seasons=2, careers=CAREERS, hold_shape=False,
                tunables=[("AGE_BAND_OFFSET[1]", 0.75, -4.0, 2.0)], start={"AGE_BAND_OFFSET[1]": -4.0})
    assert out["score_after"] < out["score_before"]
    assert out["params"]["AGE_BAND_OFFSET[1]"] > -4.0
    assert out["evaluations"] <= 14
    assert P.AGE_BAND_OFFSET[1] == -0.76                           # the engine itself is untouched


def test_score_is_zero_on_its_own_start():
    lg = F.league_from_snapshot(tiny_snapshot())
    h = {"start": lg["shape"], "seasons": [{"shape": lg["shape"], "games": {}}]}
    s, detail = F.score(h, {})
    assert s == 0 and detail


def test_career_targets_from_a_csv(tmp_path):
    p = tmp_path / "careers.csv"
    rows = [("2025", "2025", 5), ("2024", "2025", 20), ("2020", "2025", 90), ("2018", "2022", 60), ("2023", "2025", 30)]
    p.write_text("first_season,last_season,games_played\n" + "\n".join(f"{a},{b},{g}" for a, b, g in rows) + "\n")
    c = F.career_targets(str(p))
    assert c["meta"]["active"] == 4
    assert c["years_share"]["0"] == 0.25 and c["years_share"]["3-5"] == 0.25
    assert max(c["games_rel"].values()) == 1.0


def test_write_fit_writes_json_and_report(tmp_path):
    out = F.fit(tiny_snapshot(), budget=3, seasons=1, careers=CAREERS, hold_shape=False,
                tunables=["PERF_WEIGHT"])
    js, md = F.write_fit(out, str(tmp_path / "progression_fit.json"), "snap.json")
    data = json.loads(open(js).read())
    assert data["meta"]["applied"] is False and "score_before" in data and "detail_after" in data
    assert "recommendation" in open(md).read()


# ---------- supersim_loop: next_change ----------

FIELDS = [{"asset": "football/attribsys/data/supersim_a", "path": "Run.Chance", "start": 1.0, "step": 0.4,
           "min": 0.0, "max": 2.0},
          {"asset": "football/attribsys/data/supersim_b", "path": "Pass.Chance", "start": 10, "step": 2}]


def _entry(change, score):
    return {"change": change, "score": score}


def test_next_change_starts_with_the_baseline_then_steps_up():
    assert S.next_change([], FIELDS) == {"baseline": True}
    ch = S.next_change([_entry(None, 1.0)], FIELDS)
    assert ch["key"] == "football/attribsys/data/supersim_a::Run.Chance"
    assert ch["value"] == pytest.approx(1.4) and ch["direction"] == 1


def test_next_change_halves_the_step_on_overshoot():
    log = [_entry(None, 1.0)]
    first = S.next_change(log, FIELDS)
    log.append(_entry(first, 1.2))                        # worse: overshoot
    second = S.next_change(log, FIELDS)
    assert second["key"] == first["key"]
    assert second["step"] == pytest.approx(0.2)
    assert second["value"] == pytest.approx(0.8)          # undone, then the other way by half
    log.append(_entry(second, 0.9))                       # a 10% gain: kept, same direction
    third = S.next_change(log, FIELDS)
    assert third["old"] == pytest.approx(0.8) and third["value"] == pytest.approx(0.6)


def test_next_change_moves_to_the_next_field_and_stops_without_gain():
    log = [_entry(None, 1.0)]
    for score in (1.1, 0.995):                            # an overshoot, then a gain under 2%
        log.append(_entry(S.next_change(log, FIELDS), score))
    ch = S.next_change(log, FIELDS)
    assert ch["key"].endswith("::Pass.Chance")            # two tries without gain on field A: next field
    log.append(_entry(ch, 1.5))                           # third try without a 2% gain
    assert S.next_change(log, FIELDS) is None


def test_next_change_a_gain_resets_the_stop_count():
    log = [_entry(None, 1.0)]
    log.append(_entry(S.next_change(log, FIELDS), 1.1))
    log.append(_entry(S.next_change(log, FIELDS), 1.05))
    log.append(_entry(S.next_change(log, FIELDS), 0.5))   # a big gain
    assert S.next_change(log, FIELDS) is not None


def test_the_gain_gate_is_the_p4_05_noise_floor_not_just_two_percent():
    """P4-05: two clean baseline seasons scored 0.213 and 0.245, so a 5% drop on a ~0.2 score is noise."""
    assert S._is_gain(0.17, 0.20)          # a 15% drop: clear of both gates
    assert not S._is_gain(0.19, 0.20)      # 5%: better than 2%, but inside the 0.03 floor
    assert not S._is_gain(0.199, 0.20)     # 0.5%: the sub-2% case
    assert S._is_gain(0.95, 1.0)           # a large score: the relative 2% rule governs


def test_a_sub_floor_drop_is_kept_without_counting_as_a_gain():
    """The value stays (the noise may be real), but STOP_TRIES' count keeps moving, so the field still ends."""
    log = [_entry(None, 0.20)]
    ch = S.next_change(log, FIELDS)
    log.append(_entry(ch, 0.19))                 # 5% better, under the 0.03 floor
    st = S.search_state(log, FIELDS)
    assert st["values"][ch["key"]] == ch["value"] and st["stall"] == 1 and st["field_tries"] == 1


# ---------- supersim_loop: closing Madden between iterations ----------

def fake_clock(step=1.0):
    """A clock whose `sleep` advances it, so the close's waits are instant and deterministic."""
    state = {"now": 0.0}

    def sleep(seconds):
        state["now"] += step

    return state, sleep, (lambda: state["now"])


def test_close_madden_is_a_no_op_when_madden_is_not_running():
    assert S._close_madden(running=lambda: False, close=lambda: pytest.fail("nothing to close"),
                           force=lambda: pytest.fail("nothing to kill")) is False


def test_close_madden_asks_the_game_to_close_and_waits_for_it_to_go():
    """The graceful close: one `kill --graceful`, a wait, and the log says which way it went (F6)."""
    state = {"running": True}
    _, sleep, now = fake_clock()
    closed = S._close_madden(running=lambda: state["running"], close=lambda: state.update(running=False),
                             force=lambda: pytest.fail("no force needed"), sleep=sleep, clock=now)
    assert closed["closed"] == "graceful" and closed["graceful_error"] is None
    assert closed["waited_s"] == 0.0 and state["running"] is False


def test_close_madden_stops_when_madden_stays_up():
    """The force step runs once, on the injected clock — never a real 30 s busy-spin (audit F1).

    The old test injected `close` and `sleep` but no force, so this case imported the real driver and
    hard-killed the live Madden (and then spun for 30 real seconds)."""
    forced = []
    _, sleep, now = fake_clock()
    with pytest.raises(S.StepFailed, match="still running"):
        S._close_madden(running=lambda: True, close=lambda: None, force=lambda: forced.append(1),
                        sleep=sleep, clock=now, wait_s=0)
    assert forced == [1]                      # exactly one force kill, never a stream of them


def test_close_madden_falls_back_to_the_force_kill_when_the_graceful_close_is_refused():
    """F4: taskkill without /F exits nonzero ("can only be terminated forcefully") when the window is
    hidden or being re-created; `win.call` turns that into WinError. That used to escape before the
    force step, so the loop died with Madden still up."""
    forced = []
    state = {"running": True}

    def refused():
        raise _win_error("taskkill: the process can only be terminated forcefully")

    _, sleep, now = fake_clock()
    closed = S._close_madden(running=lambda: state["running"], close=refused,
                             force=lambda: (forced.append(1), state.update(running=False)),
                             sleep=sleep, clock=now, wait_s=0)
    assert forced == [1] and closed["closed"] == "forced"
    assert "terminated forcefully" in closed["graceful_error"]


def test_close_madden_names_both_failures_when_the_force_kill_fails_too():
    """A StepFailed, never the WinError: `main()` catches Refused and StepFailed only."""
    state = {"running": True}

    def refused():
        raise _win_error("graceful refused")

    def also_fails():
        raise _win_error("access denied")

    _, sleep, now = fake_clock()
    with pytest.raises(S.StepFailed, match="force kill failed too"):
        S._close_madden(running=lambda: state["running"], close=refused, force=also_fails,
                        sleep=sleep, clock=now, wait_s=0)


def test_the_default_close_asks_the_driver_for_a_graceful_kill_first(monkeypatch):
    """M12: the default close is `--graceful`; only a game that will not go gets the hard kill."""
    from tools.madden_pilot import win
    seen = []
    state = {"running": True}

    def call(cmd, **kw):
        seen.append(list(cmd))
        if "--graceful" in cmd:
            state["running"] = False
        return {"ok": True}

    monkeypatch.setattr(win, "call", call)
    _, sleep, now = fake_clock()
    closed = S._close_madden(running=lambda: state["running"], sleep=sleep, clock=now)
    assert closed["closed"] == "graceful"
    assert seen == [["kill", "--name", "Madden27.exe", "--graceful"]]


def test_a_refused_graceful_close_still_gets_the_force_kill(monkeypatch):
    """F4 on the real wiring: `win.call` raises WinError when taskkill refuses, and the loop must fall
    through to the hard kill rather than escape with a traceback and leave Madden up."""
    from tools.madden_pilot import win
    seen, state = [], {"running": True}

    def call(cmd, **kw):
        seen.append(list(cmd))
        if "--graceful" in cmd:
            raise win.WinError("taskkill: the process can only be terminated forcefully")
        state["running"] = False
        return {"ok": True}

    monkeypatch.setattr(win, "call", call)
    _, sleep, now = fake_clock()
    out = S._close_madden(running=lambda: state["running"], sleep=sleep, clock=now)
    assert out["closed"] == "forced" and "terminated forcefully" in out["graceful_error"]
    assert [c for c in seen if "--graceful" not in c] == [["kill", "--name", "Madden27.exe"]]


def test_the_fixture_guard_stops_a_test_reaching_the_driver():
    """The suite-wide guard (tests/conftest.py, audit-11 F1) raises instead of running a driver command."""
    from tools.madden_pilot import win
    with pytest.raises(AssertionError, match="live PC"):
        win.call(["kill", "--name", "Madden27.exe"])


def test_the_fixture_guard_stops_the_real_process_probe():
    """`_close_madden`'s default is the real tasklist probe; a test must inject `running=` instead."""
    from pipeline.gpu_queue import process_check
    with pytest.raises(AssertionError, match="whether Madden is running"):
        process_check.is_madden_running()


def test_an_injected_close_and_force_never_reach_the_driver(monkeypatch):
    """F1: nothing in `_close_madden` imports or calls the driver when the caller injects both."""
    from tools.madden_pilot import win

    def reached(*a, **k):
        raise AssertionError("the driver must not be reached from an injected close/force")

    monkeypatch.setattr(win, "call", reached)
    monkeypatch.setattr(win, "python_path", reached)
    state = {"running": True}
    _, sleep, now = fake_clock()
    closed = S._close_madden(running=lambda: state["running"],
                             close=lambda: state.update(running=False), force=lambda: None,
                             sleep=sleep, clock=now)
    assert closed["closed"] == "graceful"


def test_the_close_result_is_written_to_the_iteration_log(tmp_path):
    """F6 (N5): `iteration()` records whether the close was graceful or forced; nothing checked it,
    so a mutant that dropped `entry["close"]` survived."""
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(targets))
    closed = {"closed": "forced", "waited_s": 91.0, "graceful_error": "terminated forcefully"}
    builds, moddata = str(tmp_path / "builds"), str(tmp_path / "ModData")
    calls = []

    def runner(cmd, **kw):
        return receipt_runner(calls, moddata, builds)(cmd, **kw)

    out = S.run("unit", FIELDS, max_iters=1, check_ebx=lambda: True, runner=runner,
                targets_path=str(tpath), runs_dir=str(tmp_path / "runs"),
                builds_root=builds, saves_dir="/saves", python="py", moddata=moddata,
                report=lambda line: None, close_madden=lambda: dict(closed))
    log = S.read_log(out["run_dir"])
    assert log[0]["close"] == closed
    raw = (Path(out["run_dir"]) / "log.jsonl").read_text()
    assert '"closed": "forced"' in raw and '"waited_s": 91.0' in raw


def test_close_madden_stops_when_the_probe_cannot_tell(monkeypatch):
    """N3/M-3: a tasklist timeout is UNKNOWN, and the close must not read that as "not running"."""
    from pipeline.gpu_queue import process_check
    monkeypatch.setattr(process_check, "madden_running_state", lambda *a, **k: process_check.UNKNOWN)
    with pytest.raises(S.StepFailed, match="cannot tell whether"):
        S._close_madden(close=lambda: pytest.fail("nothing must be closed on an unknown state"),
                        force=lambda: pytest.fail("nothing must be killed on an unknown state"))


def _win_error(message):
    """The driver's own WinError, built without importing pywin32: any exception is the trigger."""
    from tools.madden_pilot.win import WinError
    return WinError(message)


# ---------- supersim_loop: refusal and a mocked iteration ----------

def test_supersim_refuses_without_ebx(tmp_path):
    assert S.ebx_readable({"ok": True, "ebx_readable": False}) is False
    with pytest.raises(S.Refused, match="ebx_readable"):
        S.run("t1", FIELDS, check_ebx=lambda: False, runs_dir=str(tmp_path),
              runner=lambda *a, **k: pytest.fail("no step may run"))
    assert not (tmp_path / "t1").exists()


def test_supersim_refuses_a_tune_save_as_the_base(tmp_path):
    with pytest.raises(S.Refused):
        S.run("t1", FIELDS, base_save="CAREER-TUNE-x", check_ebx=lambda: True, runs_dir=str(tmp_path))


def _sim_snapshot():
    """A complete 32-team regular season: 272 finished games, 17 a team (M-3124 HIGH-2's completeness gate).

    The round-robin pairs are synthetic — the loop and `compare` only read the scores and boxes — but the count
    and the statuses are the real shape a scored repeat must have."""
    box = {"OFFPASSYARDS": 240, "OFFRUSHYARDS": 110, "SACKS": 2, "GIVEAWAYS": 1}
    games, rot = [], list(range(1, 32))
    for _ in range(17):
        pairs = [(0, rot[0])] + [(rot[i], rot[-1 - i]) for i in range(1, 16)]
        games += [{"franchise_year": 0, "week_type": "RegularSeason", "status": "HomeWon", "home_team_index": h,
                   "away_team_index": a, "home_score": 24, "away_score": 20, "home_team_stats": box,
                   "away_team_stats": box} for h, a in pairs]
        rot = rot[1:] + rot[:1]
    return {"season": {"calendar_year": 2026, "franchise_year": 0}, "games": games, "players": []}


# ---------- the applied receipt (M-2433/M-2434/M-2435): a real temporary ModData tree ----------

def write_receipt(moddata, builds_root, run="unit", version=None, entries=None, pack=S.PACK):
    """Plays MMC: writes the applied tree's `ModData/<pack>/Data/mods.json` for the built tuning mod.

    `version` defaults to the recipe's own stamp; pass an older one to simulate the skip-copy trap (b20790bd), and
    `entries` to write a receipt that does not name the mod at all. `entries="absent"` writes no receipt at all.
    Returns the path written, or None."""
    from tools.mod_builder import mod_file_name
    if entries == "absent":
        return None
    build = Path(builds_root) / S.slug_for(run)
    recipe = json.loads((build / "recipe.json").read_text())
    if entries is None:
        entries = [{"name": recipe["title"], "version": version or recipe["version"], "category": "Gameplay",
                    "link": "", "file_name": mod_file_name(recipe["slug"])}]
    folder = Path(moddata) / pack / "Data"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "mods.json"
    path.write_text(json.dumps(entries))
    return path


def write_launch_receipt(cmd, *, applied_verified=True, data_path_verified=True,
                         data_path_actual=None, applied_why=None, expected=None, write=True,
                         landing_screen="modded", landing_screen_name="FRANCHISE_LANDING",
                         launch_start="cmd-start"):
    """Plays the pilot's `launch`: writes its `result.json` into the repeat's own `--run-dir`.

    The tuning loop reads this receipt before it sims a season (audit-cp M-2986 HIGH-1): `applied_verified`
    proves MMC applied the build, on the MMC route `data_path_verified` proves the game consumed this pack's
    datapath, and `landing_screen` proves the pack loaded into the UI (audit-cp M-3037 — `modded` by default;
    pass `vanilla` to play M-3036's retracted shape). `data_path_actual` defaults to what each verdict would
    carry, and `launch_start` names the start route the receipt records. Returns the path written, or None."""
    if not write or "--run-dir" not in cmd:
        return None
    where = Path(cmd[cmd.index("--run-dir") + 1])
    where.mkdir(parents=True, exist_ok=True)
    expected = expected or f"ModData\\{S.PACK}"
    if data_path_actual is None:
        data_path_actual = {True: f"ModData\\{S.PACK}", False: "ModData\\Mu Test"}.get(data_path_verified)
    applied = {"pack": S.PACK, "verified": applied_verified}
    if applied_why:
        applied.update(reason=applied_why, why=applied_why)
    receipt = {"job": "launch", "status": "ok", "pack": S.PACK, "applied_verified": applied_verified,
               "applied": applied, "data_path_expected": expected,
               "data_path_actual": data_path_actual, "data_path_verified": data_path_verified,
               "data_path_source": "datapath_old" if data_path_verified is True else "command_line",
               "launch_start": launch_start, "landing_screen": landing_screen,
               "landing_screen_name": landing_screen_name}
    path = where / "result.json"
    path.write_text(json.dumps(receipt))
    return path


def receipt_runner(calls, moddata, builds_root, *, run="unit", version=None, entries=None, sim_returncode=0,
                   launch=None, snapshot=None):
    """A fake CLI runner that does what MMC and the pilot do at the `launch` step: writes the applied tree's
    receipt and the launch's own `result.json` (a clean one unless `launch=` says otherwise).

    `launch` is one dict of receipt fields, or a list/callable keyed by the launch's index, so a
    multi-repeat iteration can hand each repeat its own process and `already_running` answer. Each
    receipt carries a readable `process` by default and, after the first launch, `already_running:
    true` — the identity every repeat of one iteration has (JR's 2026-11-29 repeat pin)."""
    launch = launch or {}
    if isinstance(launch, dict):
        launch = dict(launch)
    state = {"launch": 0}
    missing = object()

    def runner(cmd, **kw):
        calls.append(list(map(str, cmd)))
        if cmd[2:4] == ["tools.madden_pilot", "launch"]:
            i = state["launch"]
            state["launch"] += 1
            write_receipt(moddata, builds_root, run=run, version=version, entries=entries)
            if callable(launch):
                fields = dict(launch(i))
            elif isinstance(launch, (list, tuple)):
                fields = dict(launch[min(i, len(launch) - 1)] if launch else {})
            else:
                fields = dict(launch)
            already = fields.pop("already_running", missing)
            process = fields.pop("process", missing)
            path = write_launch_receipt(cmd, **fields)
            if path is not None:
                data = json.loads(Path(path).read_text())
                data.setdefault("process", {"pid": 4242, "started": 1000.0, "name": "Madden27.exe"}
                                if process is missing else process)
                data.setdefault("already_running", (i > 0) if already is missing else already)
                Path(path).write_text(json.dumps(data))
        if cmd[2:4] == ["tools.madden_pilot", "sim-season"]:
            return types.SimpleNamespace(returncode=sim_returncode, stdout="", stderr="refused")
        if cmd[0] == "node":
            with open(cmd[cmd.index("--out") + 1], "w") as f:
                json.dump(snapshot if snapshot is not None else _sim_snapshot(), f)
        if cmd[1:3] == ["-m", "pipeline.watch_save"]:
            # The rotation probe only accepts a load that says so (audit-cp M-4854 F2).
            return types.SimpleNamespace(returncode=0, stdout="Execution completed: success\n", stderr="")
        return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")
    return runner


def test_one_mocked_iteration_end_to_end(tmp_path):
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11},
                         "team.total_yards.p50": {"mean": 6000, "lo": 5600, "hi": 6400, "n": 11}}}
    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(targets))
    calls = []
    builds, moddata = str(tmp_path / "builds"), str(tmp_path / "ModData")

    reports = []
    out = S.run("unit", FIELDS, max_iters=2, check_ebx=lambda: True, targets_path=str(tpath),
                runner=receipt_runner(calls, moddata, builds),
                runs_dir=str(tmp_path / "runs"), builds_root=builds, saves_dir="/saves", moddata=moddata,
                python="py", report=reports.append, close_madden=lambda: calls.append(["close"]))
    log = S.read_log(out["run_dir"])
    assert len(log) == 2 and log[0]["change"] is None and log[1]["change"]["path"] == "Run.Chance"
    assert log[0]["score"] is not None and log[0]["accepted"]
    assert calls[0] == ["close"]                     # every iteration closes Madden before it builds (P4-06)
    jobs = [c[2:4] if c[0] == "py" else ["node"] for c in calls[1:7]]
    assert jobs == [["tools.mod_builder", "build"], ["tools.mod_builder", "install"],
                    ["tools.madden_pilot", "clone-save"], ["tools.madden_pilot", "launch"],
                    ["tools.madden_pilot", "sim-season"], ["node"]]
    assert calls[2][-2:] == ["--pack", "Mu Tune"]
    assert calls[4][4:8] == ["--pack", "Mu Tune", "--timeout", "900"]   # a pack switch copies ModData first
    assert calls[4][8] == "--run-dir"
    assert ["--from", "CAREER-MU2026", "--to", "CAREER-TUNE-unit"] == calls[3][-4:]
    assert calls[6][2] == "/saves/CAREER-TUNE-unit"
    recipe = json.loads((tmp_path / "builds" / "mu_tune_unit" / "recipe.json").read_text())
    assert recipe["title"] == "Mu Tune unit" and {o["op"] for o in recipe["ops"]} == {"ebx-set"}
    assert recipe["ops"][0]["value"] == pytest.approx(1.4)          # the second iteration's change
    # The version stamp, its receipt and the void rule (M-2433–M-2435) on the same run: each entry carries the
    # `iter<N>-<sha8>` stamp, the receipt listed it, and the stamp changed with the values.
    from tools.mod_builder import version as MV
    assert recipe["version"] == MV.tuning_version(1, recipe["ops"]) and recipe["tuning"] == {"iter": 1}
    assert log[0]["version"].startswith("iter0-") and log[1]["version"].startswith("iter1-")
    assert log[0]["version"] != log[1]["version"]
    assert all(e["applied_ok"] and e["applied_version"] == e["version"] for e in log)
    assert os.path.exists(os.path.join(out["run_dir"], "state.json")) and len(reports) == 2


def test_the_clone_name_can_be_letters_only_apart_from_the_run(tmp_path):
    """`--save`: a tile name is OCR input, and `TUNE-p4tune` read as `TUNE-UTUNE` (P4-06, 2026-11-13)."""
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(targets))
    calls = []
    builds, moddata = str(tmp_path / "builds"), str(tmp_path / "ModData")

    S.run("p4tune", FIELDS, max_iters=1, check_ebx=lambda: True, targets_path=str(tpath),
          runner=receipt_runner(calls, moddata, builds, run="p4tune"),
          runs_dir=str(tmp_path / "runs"), builds_root=builds, saves_dir="/saves", moddata=moddata,
          python="py", report=lambda line: None, save="CAREER-TUNE-PTUNE", close_madden=lambda: None)
    clone = [c for c in calls if "clone-save" in c][0]
    sim = [c for c in calls if "sim-season" in c][0]
    assert clone[-2:] == ["--to", "CAREER-TUNE-PTUNE"]
    assert sim[sim.index("--save") + 1] == "CAREER-TUNE-PTUNE"
    assert json.loads((tmp_path / "runs" / "p4tune" / "config.json").read_text())["save"] == "CAREER-TUNE-PTUNE"


# ---------- supersim_loop: the launch route (D41) ----------

DIRECT = r"C:\Program Files\EA Games\Madden NFL 27\Madden27.exe"


def _route_run(tmp_path, runner, **kw):
    """One offline iteration of the loop, the pilot's CLIs through a fake runner."""
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(targets))
    lines = []
    out = S.run("unit", FIELDS, max_iters=1, check_ebx=lambda: True, runner=runner, targets_path=str(tpath),
                runs_dir=str(tmp_path / "runs"), builds_root=str(tmp_path / "builds"), saves_dir="/saves",
                moddata=str(tmp_path / "ModData"), python="py", report=lines.append, close_madden=lambda: None,
                **kw)
    return out, lines


def _fake_runner(calls, moddata=None, builds_root=None):
    return receipt_runner(calls, moddata or "/nonexistent-ModData", builds_root or "/nonexistent-builds")


def test_a_run_without_direct_exe_builds_the_mmc_launch_byte_for_byte(tmp_path):
    """Off by default: the flag changes nothing until a caller asks for the direct route (D41). Every repeat
    still gets its own `--run-dir launch_<r>`, where the loop reads the receipt that gates the iteration."""
    calls = []
    out, lines = _route_run(tmp_path, _fake_runner(calls, str(tmp_path / "ModData"), str(tmp_path / "builds")))
    (launch,) = [c for c in calls if c[2:4] == ["tools.madden_pilot", "launch"]]
    assert launch[:8] == ["py", "-m", "tools.madden_pilot", "launch", "--pack", "Mu Tune", "--timeout", "900"]
    assert launch[8] == "--run-dir"
    assert launch[9] == str(Path(out["run_dir"]) / "iter_000" / "launch_0")
    (entry,) = S.read_log(out["run_dir"])
    assert entry["launch_route"] == "mmc"
    assert "direct_exe" not in entry
    assert json.loads((Path(out["run_dir"]) / "state.json").read_text())["launch_route"] == "mmc"
    assert "direct-exe" not in lines[0]
    assert entry["applied_ok"] and entry["applied_version"] == entry["version"]
    # The scored entry names what the launch's receipt proved about the game's own command line.
    assert entry["data_path_verified"] is True
    assert entry["data_path_actual"] == "ModData\\Mu Tune"
    # ... and, under M-3037, both the start route and the landing signal it gated on.
    assert entry["launch_start"] == "cmd-start"
    assert entry["landing_screen"] == "modded"
    assert entry["landing_screen_name"] == "FRANCHISE_LANDING"


def test_a_run_with_direct_exe_carries_the_flag_and_names_the_route(tmp_path):
    """D41: the launch step is the pilot's own `launch --direct-exe`, and the iteration says so."""
    calls = []
    out, lines = _route_run(tmp_path, _fake_runner(calls, str(tmp_path / "ModData"), str(tmp_path / "builds")),
                            direct_exe=DIRECT)
    (launch,) = [c for c in calls if c[2:4] == ["tools.madden_pilot", "launch"]]
    assert launch[:10] == ["py", "-m", "tools.madden_pilot", "launch", "--pack", "Mu Tune", "--timeout", "900",
                           "--direct-exe", DIRECT]
    assert launch[10] == "--run-dir"
    assert launch[11] == str(Path(out["run_dir"]) / "iter_000" / "launch_0")
    (entry,) = S.read_log(out["run_dir"])
    assert entry["launch_route"] == "direct-exe" and entry["direct_exe"] == DIRECT
    assert json.loads((Path(out["run_dir"]) / "state.json").read_text())["launch_route"] == "direct-exe"
    assert "direct-exe" in lines[0]
    # It routes the launch only: `sim-season` drives the game already on screen (jobs.py:4504), so it
    # takes no route flag, and the other steps are untouched.
    (sim,) = [c for c in calls if "sim-season" in c]
    assert "--direct-exe" not in sim
    clone = [c for c in calls if "clone-save" in c][0]
    assert clone == ["py", "-m", "tools.madden_pilot", "clone-save", "--from", "CAREER-MU2026",
                     "--to", "CAREER-TUNE-unit"]


def test_the_cli_passes_direct_exe_through_to_the_loop(tmp_path, monkeypatch):
    space = tmp_path / "space.json"
    space.write_text(json.dumps({"fields": FIELDS, "base_ops": []}))
    got = {}

    def fake_run(name, fields, **kw):
        got.update(name=name, **kw)
        return {"run_dir": str(tmp_path / "runs" / name), "iterations": [], "state": {"best": None}}

    monkeypatch.setattr(S, "run", fake_run)
    assert S.main(["--run", "unit", "--space", str(space), "--direct-exe", DIRECT]) == 0
    assert got["direct_exe"] == DIRECT
    got.clear()
    assert S.main(["--run", "unit", "--space", str(space)]) == 0     # off by default
    assert got["direct_exe"] is None


def test_the_cli_passes_the_launch_task_flags_through(tmp_path, monkeypatch):
    """`--launch-task NAME` and `--no-launch-task` are the CLI form of JR's ruling 1; neither leaves the
    resolution to the environment, and the default (no flag) stays None for `run()` to resolve."""
    space = tmp_path / "space.json"
    space.write_text(json.dumps({"fields": FIELDS, "base_ops": []}))
    got = {}

    def fake_run(name, fields, **kw):
        got.update(name=name, **kw)
        return {"run_dir": str(tmp_path / "runs" / name), "iterations": [], "state": {"best": None}}

    monkeypatch.setattr(S, "run", fake_run)
    assert S.main(["--run", "unit", "--space", str(space), "--launch-task", "My Task"]) == 0
    assert got["launch_task"] == "My Task"
    got.clear()
    assert S.main(["--run", "unit", "--space", str(space), "--no-launch-task"]) == 0
    assert got["launch_task"] == ""
    got.clear()
    assert S.main(["--run", "unit", "--space", str(space)]) == 0
    assert got["launch_task"] is None


# ---------- supersim_loop: the tuning launch route (JR 2026-11-29, M-3052/M-3055) ----------

def test_the_launch_task_defaults_to_the_measured_task_on_a_non_pc2_box():
    """JR's ruling 1: the elevated task M-3036 measured 7/7 modded is the live default; PC-2 (which has
    no such task) and every un-opted-in test keep the plain cmd-start route."""
    assert S.DEFAULT_LAUNCH_TASK == "Mu Madden Research Launch"
    assert S.resolve_launch_task(route="mmc", env={}, machine="pc1", under_test=False) == S.DEFAULT_LAUNCH_TASK
    assert S.resolve_launch_task(route="mmc", env={}, machine="pc2", under_test=False) is None
    assert S.resolve_launch_task(route="mmc", env={}, machine="pc1", under_test=True) is None
    assert S.resolve_launch_task(route="direct-exe", env={}, machine="pc1", under_test=False) is None


def test_the_launch_task_precedence_is_explicit_then_inherited_then_default():
    """An explicit `--launch-task` wins even against PC-2, `""` (`--no-launch-task`) disables the task,
    an inherited `MU_LAUNCH_TASK` is honoured (an empty one disables), and the default fills a gap."""
    assert S.resolve_launch_task("My Task", env={}, machine="pc2", under_test=True) == "My Task"
    assert S.resolve_launch_task("", env={"MU_LAUNCH_TASK": "Inherited"}, machine="pc1",
                                 under_test=False) is None
    assert S.resolve_launch_task(None, env={"MU_LAUNCH_TASK": "Inherited"}, machine="pc2",
                                 under_test=True) == "Inherited"
    assert S.resolve_launch_task(None, env={"MU_LAUNCH_TASK": ""}, machine="pc1",
                                 under_test=False) is None


def test_mu_box_pc2_suppresses_the_default_launch_task():
    """M-3067 LOW: a PC-2 shell whose only box marker is `MU_BOX=pc2` (no `MU_PILOT_MACHINE` and a
    host name that does not say pc2) must not get PC-1's default `Mu Madden Research Launch`; that
    task does not exist on PC-2 and its refusal stops tuning. PC-1 still gets the default, and an
    explicit task still wins."""
    assert S.resolve_launch_task(None, env={"MU_BOX": "pc2"}, machine="pc1",
                                 under_test=False) is None
    assert S.resolve_launch_task(None, env={"MU_BOX": "PC2"}, machine="pc1",
                                 under_test=False) is None
    assert S.resolve_launch_task(None, env={"MU_BOX": "pc1"}, machine="pc1",
                                 under_test=False) == S.DEFAULT_LAUNCH_TASK
    assert S.resolve_launch_task(None, env={}, machine="pc1",
                                 under_test=False) == S.DEFAULT_LAUNCH_TASK
    assert S.resolve_launch_task("My Task", env={"MU_BOX": "pc2"}, machine="pc1",
                                 under_test=False) == "My Task"


def _task_run(tmp_path, *, launch_task=None):
    """One offline iteration, with each launch command's `env` kwarg captured."""
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(targets))
    calls, envs = [], []
    builds, moddata = str(tmp_path / "builds"), str(tmp_path / "ModData")
    inner = receipt_runner(calls, moddata, builds)

    def runner(cmd, **kw):
        if cmd[2:4] == ["tools.madden_pilot", "launch"]:
            envs.append(kw.get("env"))
        return inner(cmd, **kw)

    out = S.run("unit", FIELDS, max_iters=1, check_ebx=lambda: True, runner=runner, targets_path=str(tpath),
                runs_dir=str(tmp_path / "runs"), builds_root=builds, saves_dir="/saves", moddata=moddata,
                python="py", report=lambda line: None, close_madden=lambda: None, launch_task=launch_task)
    return out, calls, envs


def test_an_explicit_launch_task_is_exported_to_the_launch_and_recorded(tmp_path):
    """`--launch-task NAME` reaches the pilot as `MU_LAUNCH_TASK`, and both `config.json` and the scored
    entry name it (JR's ruling 1)."""
    out, calls, envs = _task_run(tmp_path, launch_task="My Tuning Task")
    assert len(envs) == 1 and envs[0]["MU_LAUNCH_TASK"] == "My Tuning Task"
    entry = S.read_log(out["run_dir"])[0]
    assert entry["launch_task"] == "My Tuning Task"
    config = json.loads((Path(out["run_dir"]) / "config.json").read_text())
    assert config["launch_task"] == "My Tuning Task"
    assert [c for c in calls if c[2:4] == ["tools.madden_pilot", "launch"]]


def test_no_launch_task_removes_an_inherited_one_from_the_launch(tmp_path, monkeypatch):
    """`--no-launch-task` is the plain route even when the operator's shell exports a task: the child
    environment has no `MU_LAUNCH_TASK`, so the pilot starts cmd-start."""
    monkeypatch.setenv("MU_LAUNCH_TASK", "Inherited Task")
    out, _calls, envs = _task_run(tmp_path, launch_task="")
    assert len(envs) == 1 and envs[0] is not None and "MU_LAUNCH_TASK" not in envs[0]
    entry = S.read_log(out["run_dir"])[0]
    assert "launch_task" not in entry
    config = json.loads((Path(out["run_dir"]) / "config.json").read_text())
    assert config["launch_task"] is None


def test_run_cmd_passes_no_env_keyword_when_there_is_no_override():
    """The old test doubles are `(cmd, cwd=…, capture_output=…, text=…)`: a call with no override must
    not send an unexpected `env=`."""
    seen = []

    def runner(cmd, cwd=None, capture_output=None, text=None):
        seen.append((cmd, cwd, capture_output, text))
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    S._run_cmd(runner, ["py", "-m", "x"], "step")
    assert seen == [(["py", "-m", "x"], S.ROOT, True, True)]


# ---------- supersim_loop: repeats pinned to repeat 0's process (JR 2026-11-29, M-3052/M-3055) ----------

def test_a_repeat_of_the_same_process_scores(tmp_path):
    """The control: repeat 1 reports `already_running: true` and repeat 0's PID/start, so it is a
    second sample of the same game and scores."""
    out, error, _calls, _moddata = _gate_run(tmp_path, repeats=2, launch=[
        {"launch_start": "cmd-start", "already_running": False},
        {"already_running": True, "process": {"pid": 4242, "started": 1000.0}}])
    assert error is None
    entry = S.read_log(out["run_dir"])[0]
    assert entry["score"] is not None


def test_a_repeat_that_launched_a_new_game_voids_the_iteration(tmp_path):
    """A crash and relaunch between repeats is not a repeat: `already_running: false` voids and the void
    names the repeat and the route."""
    _out, error, calls, _moddata = _gate_run(tmp_path, repeats=2, launch=[
        {"launch_start": "cmd-start", "already_running": False},
        {"launch_start": "cmd-start", "already_running": False}])
    assert error is not None and "new Madden27.exe" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and entry["void"]
    assert "repeat 1" in entry["void"] and "cmd-start" in entry["void"]
    assert len([c for c in calls if "sim-season" in c]) == 1      # only repeat 0 scored


def test_a_repeat_on_a_different_pid_voids_the_iteration(tmp_path):
    """Both identities readable but different: the void names repeat 0's PID and repeat 1's."""
    _out, error, _calls, _moddata = _gate_run(tmp_path, repeats=2, launch=[
        {"already_running": False, "process": {"pid": 4242, "started": 1000.0}},
        {"already_running": True, "process": {"pid": 9999, "started": 2000.0}}])
    assert error is not None and "different Madden27.exe" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert "4242" in entry["void"] and "9999" in entry["void"]


def test_a_repeat_with_an_unreadable_process_still_scores_when_it_reused_the_game(tmp_path):
    """PowerShell timing out is unproven, not a second process: `already_running: true` with
    `process: null` is a pass when repeat 0 passed."""
    out, error, _calls, _moddata = _gate_run(tmp_path, repeats=2, launch=[
        {"already_running": False}, {"already_running": True, "process": None}])
    assert error is None
    entry = S.read_log(out["run_dir"])[0]
    assert entry["score"] is not None


# ---------- supersim_loop: the freshness gate (M-2433/M-2434/M-2435, D41 amended) ----------

def _gate_run(tmp_path, *, stale=None, entries=None, repeats=1, direct_exe=None, close_madden=None,
              launch=None, launch_task=None, snapshot=None):
    """One offline iteration whose MMC receipt and launch receipt are written at the launch step:
    (result, error, calls, moddata)."""
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(targets))
    calls = []
    builds, moddata = str(tmp_path / "builds"), str(tmp_path / "ModData")
    run = receipt_runner(calls, moddata, builds, version=stale, entries=entries, launch=launch, snapshot=snapshot)
    out, error = None, None
    try:
        out = S.run("unit", FIELDS, max_iters=1, check_ebx=lambda: True, runner=run, targets_path=str(tpath),
                    runs_dir=str(tmp_path / "runs"), builds_root=builds, saves_dir="/saves", moddata=moddata,
                    repeats=repeats, python="py", report=lambda line: None,
                    close_madden=close_madden or (lambda: None),
                    direct_exe=direct_exe, launch_task=launch_task)
    except S.StepFailed as exc:
        error = exc
    return out, error, calls, moddata


def test_season_completeness_is_272_finished_regular_season_games():
    """M-3124 HIGH-2 / M-3127: a repeat is scored only on a complete regular season."""
    snap = _sim_snapshot()
    assert S.season_completeness(snap) == (True, None, 272, 272)
    # A playoff game is not a regular-season game and never stands in for one.
    playoff = json.loads(json.dumps(snap))
    playoff["games"].append({"franchise_year": 0, "week_type": "Playoffs", "status": "HomeWon"})
    assert S.season_completeness(playoff)[0] is True
    # The d48-rb-route-probe repeat 2 shape: week 13, 193 of 272 played, the rest still scheduled.
    partial = json.loads(json.dumps(snap))
    for g in partial["games"][193:]:
        g["status"] = "Unplayed"
    ok, why, played, expected = S.season_completeness(partial)
    assert (ok, played, expected) == (False, 193, 272)
    assert "193 of 272" in why and "partial season" in why
    # A truncated schedule is refused too: the gate proves a season, it does not assume one.
    short = _sim_snapshot()
    short["games"] = short["games"][:2]
    ok, why, _, expected = S.season_completeness(short)
    assert not ok and expected == 2 and "not 272" in why
    # A tied game is a finished game: the M27 schema names the status `Tied`, not `Tie`
    # (M-3147 M-1), and one tie must not void a complete season.
    tied = json.loads(json.dumps(snap))
    tied["games"][0]["status"] = "Tied"
    assert S.season_completeness(tied) == (True, None, 272, 272)


def test_the_compare_cli_refuses_a_partial_season(tmp_path, capsys):
    """M-3147 N-1: a hand driver or an operator reading a save at week 13 must not get a number that
    looks like a season's. The CLI refuses with a non-zero exit; `--allow-partial` is the explicit,
    noisy override."""
    from engines.tuning import compare as C
    partial = json.loads(json.dumps(_sim_snapshot()))
    for g in partial["games"][193:]:
        g["status"] = "Unplayed"
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(partial))
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(targets))
    assert C.main([str(path), "--targets", str(tpath)]) == 3
    err = capsys.readouterr().err
    assert "not scored" in err and "193 of 272" in err
    assert C.main([str(path), "--targets", str(tpath), "--allow-partial"]) == 0
    assert "warning" in capsys.readouterr().err
    complete = tmp_path / "complete.json"
    complete.write_text(json.dumps(_sim_snapshot()))
    assert C.main([str(complete), "--targets", str(tpath)]) == 0


def test_the_scorer_itself_refuses_a_partial_season(tmp_path):
    """M-3147 M-2: the gate lives in `_score_snapshot`, so a PC-1 hand driver that calls the scorer
    directly cannot score a short season either."""
    partial = json.loads(json.dumps(_sim_snapshot()))
    for g in partial["games"][193:]:
        g["status"] = "Unplayed"
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(partial))
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
    with pytest.raises(S.StepFailed, match="partial season"):
        S._score_snapshot(str(path), targets)


def test_a_partial_season_is_voided_and_not_scored(tmp_path):
    """M-3124 HIGH-2 / M-3127: d48-rb-route-probe repeat 2 was scored at week 13, 193 of 272 games, with the
    pilot itself reporting ok / POSTSEASON / weeks_simmed 10. The loop must void it, not average it in."""
    partial = json.loads(json.dumps(_sim_snapshot()))
    for g in partial["games"][193:]:
        g["status"] = "Unplayed"
    out, error, calls, _ = _gate_run(tmp_path, snapshot=partial)
    assert out is None and error is not None and "partial season" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and entry["scores"] == [] and entry["accepted"] is False
    assert entry["season_games"] == {"played": 193, "expected": 272}
    assert "193 of 272" in entry["void"]
    assert entry["applied_ok"] is True                      # the apply was proven; only the season was short
    assert [c for c in calls if "sim-season" in c]           # the season was simmed; only the score is refused


def test_a_stale_receipt_voids_the_iteration_and_sims_nothing(tmp_path):
    """M-2421's shape: MMC left the previous tree in place, so `Data/mods.json` names the old version. The
    iteration is void — logged with both versions, no score, no season simmed — and the run stops."""
    out, error, calls, _ = _gate_run(tmp_path, stale="iter0-deadbeef")
    assert error is not None and "void iteration 0" in str(error)
    log = S.read_log(str(tmp_path / "runs" / "unit"))
    assert len(log) == 1
    assert log[0]["score"] is None and log[0]["applied_ok"] is False
    assert log[0]["version"].startswith("iter0-") and log[0]["version"] != "iter0-deadbeef"
    assert log[0]["applied_version"] == "iter0-deadbeef"
    assert "not this iteration's" in log[0]["void"]
    assert not [c for c in calls if "sim-season" in c]     # nothing simmed on a tree it could not prove


def test_a_receipt_that_does_not_list_the_mod_is_a_void(tmp_path):
    """An apply that names none of our mods proves nothing either (`False` in the config was never evidence)."""
    out, error, _, _ = _gate_run(tmp_path, entries=[{"name": "Some Other Mod", "version": "1.0",
                                                     "category": "Cosmetic", "link": "",
                                                     "file_name": "other.fbmod"}])
    assert error is not None and "does not list" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and "Mu_MuTuneUnit.fbmod" in entry["void"]


def test_no_receipt_at_all_is_a_void_not_a_pass(tmp_path):
    """A box where MMC wrote no `Data/mods.json` cannot show which values are applied: void, never a pass."""
    assert S.applied_receipt(moddata=str(tmp_path / "nothing-here")) is None
    assert S.freshness(None, "Mu_MuTuneUnit.fbmod", "iter0-abcd1234")[0] is False
    out, error, _, _ = _gate_run(tmp_path, entries="absent")
    assert error is not None and "no applied receipt" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and entry["applied_version"] is None


def test_the_current_stamp_scores_and_every_repeat_is_gated(tmp_path):
    """The receipt that lists this iteration's stamp scores, and each repeat's own launch is checked."""
    out, error, calls, moddata = _gate_run(tmp_path, repeats=2)
    assert error is None
    log = S.read_log(out["run_dir"])
    assert len(log) == 1 and log[0]["score"] is not None
    assert log[0]["applied_ok"] is True and log[0]["applied_version"] == log[0]["version"]
    assert len([c for c in calls if "sim-season" in c]) == 2
    receipt = json.loads((Path(moddata) / "Mu Tune" / "Data" / "mods.json").read_text())
    assert receipt[0]["version"] == log[0]["version"]


# ---------- supersim_loop: the launch gate (audit-cp M-2986 HIGH-1/HIGH-2, JR 2026-11-29) ----------

def test_a_launch_the_receipt_calls_unapplied_voids_the_iteration(tmp_path):
    """HIGH-1: `launch` exits 0 even when MMC refused the apply (`applied_verified: false`), so the old loop
    simmed and scored a vanilla season. The receipt now voids the iteration: no score, no sim-season."""
    out, error, calls, moddata = _gate_run(tmp_path, launch={"applied_verified": False,
                                                             "data_path_verified": True,
                                                             "applied_why": "the pack's receipt lists 40 files"})
    assert error is not None and "void iteration 0" in str(error)
    log = S.read_log(str(tmp_path / "runs" / "unit"))
    assert len(log) == 1
    assert log[0]["score"] is None and log[0]["scores"] == [] and log[0]["accepted"] is False
    assert log[0]["applied_ok"] is False
    assert "applied_verified=False" in log[0]["void"] and "40 files" in log[0]["void"]
    assert log[0]["data_path_verified"] is True
    assert not [c for c in calls if "sim-season" in c]     # nothing simmed on a pack MMC did not apply
    assert json.loads((Path(moddata) / "Mu Tune" / "Data" / "mods.json").read_text())


def test_the_common_cmd_start_void_names_the_task_route(tmp_path):
    """LOW-1 (audit-cp M-3052): on PC-1 a vanilla cmd-start launch fails `applied_verified`, and that
    branch used to omit the route hint. The void now names cmd-start and `MU_LAUNCH_TASK`."""
    _out, error, _calls, _moddata = _gate_run(tmp_path, launch={
        "applied_verified": False, "applied_why": "the game did not consume the datapath",
        "launch_start": "cmd-start"})
    assert error is not None
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert "launch route: cmd-start" in entry["void"]
    assert "MU_LAUNCH_TASK" in entry["void"]


def test_a_wrong_pack_datapath_voids_the_iteration(tmp_path):
    """HIGH-1: the tree is fresh and complete, but the game was started with another pack's `-dataPath`
    (`data_path_verified: false`) — the applied tree is not what the game reads."""
    _, error, calls, _ = _gate_run(tmp_path, launch={"data_path_verified": False})
    assert error is not None and "void iteration 0" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and entry["applied_ok"] is False
    assert "data_path_verified=False" in entry["void"]
    assert "ModData\\Mu Test" in entry["void"] and "ModData\\Mu Tune" in entry["void"]
    assert entry["data_path_actual"] == "ModData\\Mu Test"
    assert not [c for c in calls if "sim-season" in c]


def test_an_unreadable_command_line_voids_the_iteration(tmp_path):
    """HIGH-2, JR's ruling: `None` is unproven, not a pass. This is the d48 shape — two scored iterations
    with `process: null` and `applied_verified: true` — so the message must say the CommandLine was
    unreadable (M-2990), not blame the pack."""
    _, error, calls, _ = _gate_run(tmp_path, launch={"data_path_verified": None})
    assert error is not None and "void iteration 0" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and entry["applied_ok"] is False
    assert entry["data_path_verified"] is None and entry["data_path_actual"] is None
    assert "data_path_verified=None" in entry["void"]
    assert "CommandLine unreadable" in entry["void"]
    assert not [c for c in calls if "sim-season" in c]


def test_a_missing_launch_receipt_voids_the_iteration(tmp_path):
    """A launch that wrote no `result.json` proves nothing — the old loop read only its exit code."""
    _, error, calls, _ = _gate_run(tmp_path, launch={"write": False})
    assert error is not None and "void iteration 0" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and entry["applied_ok"] is False
    assert "unreadable or missing" in entry["void"]
    assert not [c for c in calls if "sim-season" in c]


def test_direct_exe_needs_applied_verified_but_not_the_datapath(tmp_path):
    """D41's exemption: the direct route starts the exe itself with no `-dataPath`, so it is gated on
    `applied_verified` alone. A `None`/False `data_path_verified` is recorded and does not void it."""
    out, error, calls, _ = _gate_run(tmp_path, direct_exe=DIRECT,
                                     launch={"applied_verified": True, "data_path_verified": None})
    assert error is None
    (entry,) = S.read_log(out["run_dir"])
    assert entry["launch_route"] == "direct-exe" and entry["score"] is not None
    assert entry["data_path_verified"] is None and entry["data_path_actual"] is None
    assert len([c for c in calls if "sim-season" in c]) == 1


def test_direct_exe_still_needs_the_apply_proven(tmp_path):
    """The exemption covers the argument, not the apply: a direct route whose tree MMC never wrote is void."""
    _, error, calls, _ = _gate_run(tmp_path, direct_exe=DIRECT,
                                   launch={"applied_verified": False, "data_path_verified": None})
    assert error is not None and "applied_verified=False" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and entry["launch_route"] == "direct-exe"
    assert not [c for c in calls if "sim-season" in c]


def test_the_launch_gate_reads_the_receipt_and_not_the_exit_code():
    """The rule itself, without a run: every verdict and its reason, the mmc-only data-path gate, and
    the landing signal required on both routes (audit-cp M-3037)."""
    clean = {"applied_verified": True, "data_path_verified": True, "data_path_actual": "ModData\\Mu Tune",
             "data_path_expected": "ModData\\Mu Tune", "landing_screen": "modded",
             "landing_screen_name": "FRANCHISE_LANDING"}
    assert S.launch_gate(clean, "mmc") == (True, None)
    assert S.launch_gate(clean, "direct-exe") == (True, None)
    ok, why = S.launch_gate({**clean, "applied_verified": False,
                             "applied": {"verified": False, "reason": "a refused apply"}}, "mmc")
    assert ok is False and "a refused apply" in why
    ok, why = S.launch_gate({**clean, "data_path_verified": None}, "mmc")
    assert ok is False and "CommandLine unreadable" in why
    ok, why = S.launch_gate({**clean, "data_path_verified": False,
                             "data_path_actual": "ModData\\Mu Test"}, "mmc")
    assert ok is False and "ModData\\Mu Test" in why and "ModData\\Mu Tune" in why
    assert S.launch_gate({**clean, "data_path_verified": None}, "direct-exe") == (True, None)
    ok, why = S.launch_gate(None, "mmc")
    assert ok is False and "unreadable or missing" in why


def test_the_launch_gate_names_the_data_path_source_it_read():
    """M-3011 LOW-2 and M-3037: a `data_path_verified: false` may come from the unconsumed
    `<install>\\datapath`, the consumed `datapath.old` or a `-dataPath` on the command line, so the
    void message names the source it actually read."""
    clean = {"applied_verified": True, "data_path_verified": True,
             "data_path_actual": "ModData\\Mu Tune", "data_path_expected": "ModData\\Mu Tune",
             "landing_screen": "modded", "landing_screen_name": "FRANCHISE_LANDING"}
    ok, why = S.launch_gate({**clean, "data_path_verified": False,
                             "data_path_source": "datapath_file",
                             "data_path_actual": "ModData\\Mu Base"}, "mmc")
    assert ok is False
    assert "written by MMC" in why and "never consumed" in why
    assert "ModData\\Mu Base" in why and "datapath.old" in why
    assert "-dataPath" not in why.split("named")[0]
    ok, why = S.launch_gate({**clean, "data_path_verified": False,
                             "data_path_source": "datapath_old",
                             "data_path_actual": "ModData\\Mu Base"}, "mmc")
    assert ok is False and "consumed datapath.old" in why and "ModData\\Mu Base" in why
    ok, why = S.launch_gate({**clean, "data_path_verified": False,
                             "data_path_source": "none", "data_path_actual": None}, "mmc")
    assert ok is False and "no -dataPath" in why and "datapath file" in why
    ok, why = S.launch_gate({**clean, "data_path_verified": False,
                             "data_path_source": "command_line",
                             "data_path_actual": "ModData\\Mu Base"}, "mmc")
    assert ok is False and "started with -dataPath" in why


def test_a_vanilla_landing_voids_the_iteration(tmp_path):
    """M-3036's retracted shape: the datapath proof holds, but the launch landed on the vanilla rail
    while the pack was applied, so the pack never loaded into the UI and the iteration is void."""
    _, error, calls, _ = _gate_run(tmp_path, launch={"landing_screen": "vanilla",
                                                     "landing_screen_name": "MAIN_MENU_RAIL"})
    assert error is not None and "void iteration 0" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and entry["applied_ok"] is False
    assert entry["landing_screen"] == "vanilla" and entry["landing_screen_name"] == "MAIN_MENU_RAIL"
    assert "vanilla main menu" in entry["void"] and "MAIN_MENU_RAIL" in entry["void"]
    assert "FRANCHISE_LANDING" in entry["void"]
    assert not [c for c in calls if "sim-season" in c]


def test_a_missing_landing_screen_is_unproven_and_voids(tmp_path):
    """Unproven is not a pass (JR's M-2986 ruling, applied to the landing signal): a receipt with no
    `landing_screen` cannot show the pack reached the UI, so it voids."""
    _, error, calls, _ = _gate_run(tmp_path, launch={"landing_screen": None})
    assert error is not None and "void iteration 0" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["landing_screen"] is None
    assert "did not prove a modded landing" in entry["void"]
    assert not [c for c in calls if "sim-season" in c]


def test_a_vanilla_landing_voids_a_direct_exe_run_too(tmp_path):
    """The direct route is exempt from the data-path proof (it starts the exe itself), not from the
    landing proof: a vanilla screen means the pack did not load there either."""
    _, error, calls, _ = _gate_run(tmp_path, direct_exe=DIRECT,
                                   launch={"landing_screen": "vanilla",
                                           "landing_screen_name": "MAIN_MENU_RAIL"})
    assert error is not None and "landing_screen" in str(error)
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert entry["score"] is None and entry["launch_route"] == "direct-exe"
    assert not [c for c in calls if "sim-season" in c]


def test_the_void_names_the_launch_route_it_read(tmp_path):
    """M-3037: the gate's message says how the game was started, and for `cmd-start` points at
    M-3036's 7/7-measured `MU_LAUNCH_TASK` scheduled task."""
    _, error, _, _ = _gate_run(tmp_path, launch={"data_path_verified": False,
                                                 "launch_start": "cmd-start"})
    assert error is not None
    (entry,) = S.read_log(str(tmp_path / "runs" / "unit"))
    assert "cmd-start" in entry["void"] and "MU_LAUNCH_TASK" in entry["void"]
    assert entry["launch_start"] == "cmd-start"
    (tmp_path / "task").mkdir()
    _, error, _, _ = _gate_run(tmp_path / "task", launch={"data_path_verified": False,
                                                          "launch_start": "task:Mu Madden Launch"})
    (entry,) = S.read_log(str(Path(tmp_path) / "task" / "runs" / "unit"))
    assert "task:Mu Madden Launch" in entry["void"] and "7/7" in entry["void"]


def test_an_already_running_game_cannot_pass_on_its_own_screen(tmp_path):
    """M-3048: an `already-running` receipt records the screen that game is already on. A vanilla
    landing still voids it, and the message names the route so it is never read as this run's start."""
    clean = {"applied_verified": True, "data_path_verified": True,
             "data_path_actual": "ModData\\Mu Tune", "data_path_expected": "ModData\\Mu Tune",
             "landing_screen": "vanilla", "landing_screen_name": "MAIN_MENU_RAIL",
             "launch_start": "already-running"}
    ok, why = S.launch_gate(clean, "mmc")
    assert ok is False and "vanilla main menu" in why and "already-running" in why
    assert S.launch_gate({**clean, "landing_screen": "modded",
                          "landing_screen_name": "HUB_WEEKLY"}, "mmc") == (True, None)


def test_a_void_baseline_is_run_again_rather_than_read_as_done():
    """`next_change` only treats a scored baseline as done (a void one is on disk with score None)."""
    blank = {"change": None, "score": None, "void": "stale"}
    done = {"change": None, "score": 0.21}
    assert S.next_change([blank], FIELDS) == {"baseline": True}
    assert S.next_change([blank, done], FIELDS) is not None


def _void(change, why="the applied tree does not list the mod"):
    return {"change": change, "score": None, "void": why}


def test_a_void_entry_does_not_count_toward_the_stop_rule():
    """M-2489 F1: the gate writes voids into the log, and `search_state` counted each one as a try without a gain,
    so a resume after two real tries plus one void hit STOP_TRIES and reported a convergence nobody measured."""
    log = [_entry(None, 1.0)]
    for score in (1.2, 1.2):                              # two overshoots: stall 2, no gain
        log.append(_entry(S.next_change(log, FIELDS), score))
    wanted = S.next_change(log, FIELDS)
    assert wanted is not None and S.search_state(log, FIELDS)["stall"] == 2
    with_void = log + [_void(wanted)]
    assert S.search_state(with_void, FIELDS)["stall"] == 2          # the void is not a try
    assert S.next_change(with_void, FIELDS) == wanted               # and the same change comes back


def test_three_voids_of_one_change_re_propose_it():
    """The audit's second case: three voids and no scored try must not end the search."""
    log = [_entry(None, 0.20)]
    ch = S.next_change(log, FIELDS)
    assert S.next_change(log + [_void(ch)] * 3, FIELDS) == ch


def test_a_scoreless_entry_without_a_void_still_counts_as_a_try():
    """Only the gate's `void` entries are skipped: a legacy score-less entry (no `void` key) keeps its old rule."""
    log = [_entry(None, 0.20)]
    ch = S.next_change(log, FIELDS)
    assert S.next_change(log + [_entry(ch, None)] * 3, FIELDS) is None


def test_the_scored_line_carries_its_version():
    """M-2489 F3: a line read out of a session log must name the stamp it scored."""
    entry = {"iter": 3, "change": {"key": "k", "asset": "football/attribsys/data/supersim_a", "path": "Run.Chance",
                                   "old": 1.0, "value": 1.4},
             "score": 0.21, "best_before": 0.2, "accepted": True, "worst": [], "minutes": 12.5,
             "version": "iter3-1f2e3d4c"}
    line = S.format_entry(entry)
    assert "iter3-1f2e3d4c" in line
    assert "score 0.21" in line and "12.5 min" in line
    assert "iter3-1f2e3d4c" not in S.format_entry({**entry, "version": None})   # a pre-gate entry still formats


# ---------- supersim_loop: the fresh apply (M-2489 F2) ----------

def _stale_tree(tmp_path):
    """What a previous iteration left on the box: the pack's tree and MMC's `datapath.old` naming it."""
    tree = tmp_path / "ModData" / "Mu Tune" / "Data"
    tree.mkdir(parents=True)
    (tree / "mods.json").write_text(json.dumps([{"name": "Mu Tune unit", "version": "iter0-deadbeef",
                                                 "file_name": "Mu_MuTuneUnit.fbmod"}]))
    (tmp_path / "datapath.old").write_text(r"Program Files\EA Games\Madden NFL 27\ModData\Mu Tune")
    return tree, tmp_path / "datapath.old"


def test_clear_applied_tree_clears_the_live_datapath_file(tmp_path):
    """MMC v1.1.0.7 + EA AntiCheat names the pack in `<install>\\datapath`, not `datapath.old` (M-3001), so a
    fresh apply must clear that record too: one naming this pack goes, and the entry names it."""
    tree, old = _stale_tree(tmp_path)
    live = tmp_path / "datapath"
    live.write_text(r"Program Files\EA Games\Madden NFL 27\ModData\Mu Tune")
    out = S.clear_applied_tree(S.PACK, moddata=str(tmp_path / "ModData"))
    assert not tree.exists() and not old.exists() and not live.exists()
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath", "datapath.old"]
    assert out["absent"] == [] and out["kept"] == []


def test_the_clear_keeps_a_datapath_naming_another_pack(tmp_path):
    """The live `datapath` file is the loop's to delete only when it names its own pack (M-2511 NEW-4's rule,
    applied to the live file): one naming `Mu Base` or `Mu Test` belongs to that pack's next launch."""
    moddata, _ = _three_packs(tmp_path)
    old = tmp_path / "datapath.old"
    live = tmp_path / "datapath"
    for other in ("Mu Base", "Mu Test"):
        live.write_text(rf"Program Files\EA Games\Madden NFL 27\ModData\{other}")
        old.write_text(r"Program Files\EA Games\Madden NFL 27\ModData\Mu Tune")
        (moddata / "Mu Tune" / "Data").mkdir(parents=True, exist_ok=True)
        out = S.clear_applied_tree(S.PACK, moddata=str(moddata), running=lambda names: PC.NOT_RUNNING)
        assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath.old"]
        assert out["kept"] == [str(live)] and live.exists()
    # and a live file naming nothing readable goes too, like its older twin: deleting it only forces a copy
    live.write_text("")
    (moddata / "Mu Tune" / "Data").mkdir(parents=True, exist_ok=True)
    out = S.clear_applied_tree(S.PACK, moddata=str(moddata), running=lambda names: PC.NOT_RUNNING)
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath"]
    assert out["kept"] == [] and not live.exists()


def test_the_datapath_records_go_before_the_tree(tmp_path, monkeypatch):
    """Audit-cp M-3004: the clear may delete the live `datapath` only before MMC applies the pack, never after —
    so the records go first (M-2511 NEW-4). If the tree delete then fails, MMC still has nothing to skip-copy
    onto, and the launch that follows writes its own `datapath`."""
    _stale_tree(tmp_path)
    (tmp_path / "datapath").write_text(r"Program Files\EA Games\Madden NFL 27\ModData\Mu Tune")

    def boom(path, *args, **kwargs):
        assert not (tmp_path / "datapath").exists() and not (tmp_path / "datapath.old").exists()
        raise PermissionError("in use")

    monkeypatch.setattr(S.shutil, "rmtree", boom)
    with pytest.raises(S.StepFailed):
        S.clear_applied_tree(S.PACK, moddata=str(tmp_path / "ModData"))
    assert not (tmp_path / "datapath").exists() and not (tmp_path / "datapath.old").exists()


def test_clear_applied_tree_removes_the_pack_and_datapath_old(tmp_path):
    tree, old = _stale_tree(tmp_path)
    out = S.clear_applied_tree(S.PACK, moddata=str(tmp_path / "ModData"))
    assert not tree.exists() and not old.exists()
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath.old"]
    # A second call finds nothing: iteration 0 may run before the first apply, and that is not an error.
    out = S.clear_applied_tree(S.PACK, moddata=str(tmp_path / "ModData"))
    assert out["removed"] == [] and sorted(out["absent"]) == ["Mu Tune", "datapath", "datapath.old"]


def test_clear_applied_tree_refuses_a_tree_it_cannot_delete(tmp_path, monkeypatch):
    _stale_tree(tmp_path)

    def boom(path, *args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(S.shutil, "rmtree", boom)
    with pytest.raises(S.StepFailed) as exc:
        S.clear_applied_tree(S.PACK, moddata=str(tmp_path / "ModData"))
    assert "cannot clear the applied tree" in str(exc.value)


def test_the_mmc_route_clears_the_applied_tree_before_the_launch(tmp_path):
    """MMC skips the copy when `datapath.old` already names the pack (`b20790bd`), so the loop clears it first;
    the fixture MMC then writes the new tree at the launch, which the gate reads."""
    tree, old = _stale_tree(tmp_path)
    out, error, calls, moddata = _gate_run(tmp_path)
    assert error is None
    (entry,) = S.read_log(out["run_dir"])
    assert sorted(os.path.basename(p) for p in entry["fresh_apply"]["removed"]) == ["Mu Tune", "datapath.old"]
    assert not old.exists()                                     # MMC's own record is gone before the launch
    assert Path(tree, "mods.json").exists()                     # and the apply put a fresh tree back
    assert json.loads(Path(tree, "mods.json").read_text())[0]["version"] == entry["version"]


def test_clear_applied_tree_leaves_other_packs_and_stray_files_alone(tmp_path):
    """audit-cp M-2499 (a): only the loop's own pack tree and `datapath.old` go — another pack's tree and a
    stray file beside it are not touched, and a pack name that is not one folder under ModData is refused."""
    _, old = _stale_tree(tmp_path)
    other = tmp_path / "ModData" / "Mu Test" / "Data"
    other.mkdir(parents=True)
    (other / "mods.json").write_text("[]")
    stray = tmp_path / "ModData" / "Mu Tune-backup.txt"
    stray.write_text("keep me")
    out = S.clear_applied_tree(S.PACK, moddata=str(tmp_path / "ModData"))
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath.old"]
    assert (other / "mods.json").exists() and stray.exists() and not old.exists()
    for bad in ("", ".", "..", "Mu Tune/../Mu Test", str(tmp_path)):
        with pytest.raises(S.StepFailed) as exc:
            S.clear_applied_tree(bad, moddata=str(tmp_path / "ModData"))
        assert "refusing to clear" in str(exc.value)
    assert (other / "mods.json").exists() and stray.exists()


# ---------- supersim_loop: the clear's own refusals (M-2511) ----------

def _three_packs(tmp_path):
    """A tmp ModData holding all three applied trees the box has, a stray file and MMC's `datapath.old`."""
    for name in ("Mu Tune", "Mu Test", "Mu Base"):
        folder = tmp_path / "ModData" / name / "Data"
        folder.mkdir(parents=True)
        (folder / "mods.json").write_text(json.dumps([{"name": name, "version": "iter0-deadbeef",
                                                       "file_name": f"Mu_{name.replace(' ', '')}.fbmod"}]))
    (tmp_path / "ModData" / "stray.txt").write_text("keep me")
    (tmp_path / "datapath.old").write_text(r"Program Files\EA Games\Madden NFL 27\ModData\Mu Tune")
    return tmp_path / "ModData", tmp_path / "datapath.old"


def _everything_under(path):
    return sorted(str(p.relative_to(path)) for p in path.rglob("*"))


def test_the_clear_refuses_a_pack_that_is_not_the_loops_own(tmp_path):
    """M-2511 NEW-2: `ModData/Mu Base` is production and `Mu Test` is PC-2's, so neither is the loop's to delete.

    The loop applies exactly one pack (`PACK`) and its clear names it, so any other name — another pack, a case or
    space variant of the loop's own, an empty or relative path — is refused before anything is resolved or deleted,
    `datapath.old` included."""
    moddata, old = _three_packs(tmp_path)
    before = _everything_under(tmp_path)
    for bad in ("Mu Base", "Mu Test", "mu tune", "Mu Tune ", " mu tune", "MU TUNE"):
        with pytest.raises(S.StepFailed) as exc:
            S.clear_applied_tree(bad, moddata=str(moddata))
        assert "refusing to clear" in str(exc.value) and "nothing was deleted" in str(exc.value)
        assert _everything_under(tmp_path) == before            # all three trees, the stray file and datapath.old
    assert (moddata / "Mu Base" / "Data" / "mods.json").exists() and old.exists()
    # and the loop's own pack still goes, so this is an allow-list and not a blanket refusal
    out = S.clear_applied_tree(S.PACK, moddata=str(moddata))
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath.old"]
    assert (moddata / "Mu Base" / "Data" / "mods.json").exists()
    assert (moddata / "Mu Test" / "Data" / "mods.json").exists() and not old.exists()


def _probe(open_name=None, answer=PC.RUNNING):
    """A stand-in for the PC's probe: `open_name` answers running; anything else in the same call does not."""
    seen = []

    def running(names):
        seen.append(list(names))
        if open_name is None:
            return answer
        return PC.RUNNING if open_name in names else PC.NOT_RUNNING
    return running, seen


def test_the_clear_refuses_a_root_that_is_not_a_moddata_folder(tmp_path):
    """M-2511 NEW-3: `moddata=''` resolves to the working directory and `MU_MODDATA_DIR=/` to the drive root, and
    a stray folder is no `ModData` either. Only a folder called `ModData` is the game's tree, so none is cleared."""
    moddata, old = _three_packs(tmp_path)
    before = _everything_under(tmp_path)
    for bad in ("", ".", str(tmp_path / "NotModData"), str(tmp_path / "arena"), "/"):
        with pytest.raises(S.StepFailed) as exc:
            S.clear_applied_tree(S.PACK, moddata=bad, running=lambda names: PC.NOT_RUNNING)
        assert "ModData" in str(exc.value) and "nothing was deleted" in str(exc.value)
        assert _everything_under(tmp_path) == before


def test_the_default_root_is_refused_under_pytest_and_pinnable(tmp_path, monkeypatch):
    """M-2511 NEW-3: the default root is the PC's install, so under pytest it is never resolved — a test that
    forgot `moddata=` would delete the real `Mu Tune`. A test that exercises the default path patches the
    resolver, as here, the way the conftest guard lets one pin the PC's process probe."""
    moddata, old = _three_packs(tmp_path)
    before = _everything_under(tmp_path)
    with pytest.raises(S.StepFailed) as exc:
        S.clear_applied_tree(S.PACK, running=lambda names: PC.NOT_RUNNING)
    assert "under pytest" in str(exc.value) and "nothing was deleted" in str(exc.value)
    assert _everything_under(tmp_path) == before
    monkeypatch.setattr(S, "_moddata_root", lambda: str(moddata))
    out = S.clear_applied_tree(S.PACK, running=lambda names: PC.NOT_RUNNING)
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath.old"]


def test_datapath_old_naming_another_pack_is_kept(tmp_path):
    """M-2511 NEW-4: the loop deletes `datapath.old` only when it names its own pack (or names nothing it can
    read); a record naming `Mu Base` belongs to that pack's next launch and is left alone, and the entry says so."""
    moddata, old = _three_packs(tmp_path)
    old.write_text(r"Program Files\EA Games\Madden NFL 27\ModData\Mu Base")
    out = S.clear_applied_tree(S.PACK, moddata=str(moddata), running=lambda names: PC.NOT_RUNNING)
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune"]
    assert out["kept"] == [str(old)] and old.exists()
    assert (moddata / "Mu Base" / "Data" / "mods.json").exists()
    # a case variant of the loop's own pack is the same pack on Windows, so its record goes
    old.write_text(r"Program Files\EA Games\Madden NFL 27\ModData\mu tune")
    (moddata / "Mu Tune" / "Data").mkdir(parents=True)
    out = S.clear_applied_tree(S.PACK, moddata=str(moddata), running=lambda names: PC.NOT_RUNNING)
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath.old"]
    assert out["kept"] == [] and not old.exists()
    # and one that names nothing (empty) goes too: deleting it can only force a copy
    old.write_text("")
    (moddata / "Mu Tune" / "Data").mkdir(parents=True)
    out = S.clear_applied_tree(S.PACK, moddata=str(moddata), running=lambda names: PC.NOT_RUNNING)
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath.old"]
    assert out["kept"] == [] and not old.exists()


def test_the_real_probe_refuses_for_either_program_and_for_an_unreadable_list(tmp_path, monkeypatch):
    """audit-cp LOW-2: the clear's own probe is the real one, with only `tasklist` faked — so the "any of the
    names" semantics are exercised, not just an injected answer. MMC alone, Madden alone and a tasklist that
    exits 1 are all refusals that delete nothing; a listing with neither program lets the clear run."""
    moddata, old = _three_packs(tmp_path)
    before = _everything_under(tmp_path)
    monkeypatch.setattr(PC, "process_running_state", _REAL_PROCESS_RUNNING_STATE)
    monkeypatch.setattr(PC, "_find_tasklist_exe", lambda: "/mnt/c/Windows/System32/tasklist.exe")

    def listing(name):
        def fake_run(cmd, **kwargs):
            return types.SimpleNamespace(
                returncode=0, stderr="",
                stdout=f'"{name}","2480","Console","1","4,210,000 K"\n"svchost.exe","1100"')
        return fake_run

    for name in ("MMCModManager.exe", "Madden27.exe"):
        monkeypatch.setattr(PC.subprocess, "run", listing(name))
        with pytest.raises(S.StepFailed) as exc:
            S.clear_applied_tree(S.PACK, moddata=str(moddata))
        assert name in str(exc.value) and "nothing was deleted" in str(exc.value)
        assert _everything_under(tmp_path) == before

    monkeypatch.setattr(PC.subprocess, "run",
                        lambda cmd, **kwargs: types.SimpleNamespace(returncode=1, stdout="", stderr=""))
    with pytest.raises(S.StepFailed) as exc:
        S.clear_applied_tree(S.PACK, moddata=str(moddata))
    assert "not its own 'not_running'" in str(exc.value) and "nothing was deleted" in str(exc.value)
    assert _everything_under(tmp_path) == before

    monkeypatch.setattr(PC.subprocess, "run", listing("notepad.exe"))
    out = S.clear_applied_tree(S.PACK, moddata=str(moddata))
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath.old"]


@pytest.mark.parametrize("open_name", ["MMCModManager.exe", "Madden27.exe"])
def test_the_clear_refuses_while_mmc_or_madden_is_open(tmp_path, open_name):
    """M-2511 HIGH: MMC copies into `ModData/<pack>` at a launch, so an open manager can be mid-copy or write the
    tree back after the clear; and a running Madden keeps reading the pack it started with. Either one is a
    refusal, and nothing is deleted."""
    moddata, old = _three_packs(tmp_path)
    before = _everything_under(tmp_path)
    running, seen = _probe(open_name)
    with pytest.raises(S.StepFailed) as exc:
        S.clear_applied_tree(S.PACK, moddata=str(moddata), running=running)
    assert open_name in str(exc.value) and "nothing was deleted" in str(exc.value)
    assert _everything_under(tmp_path) == before
    assert seen and set(S.BLOCKING_PROCESSES) <= set(seen[0])    # one probe, both processes named


def test_the_clear_refuses_when_the_probe_cannot_tell(tmp_path):
    """UNKNOWN is a refusal, never a pass (audit-16 N3 / audit-11 M-3) — and so is any answer off the probe's
    own vocabulary, and a probe that raises."""
    moddata, old = _three_packs(tmp_path)
    before = _everything_under(tmp_path)
    for answer in (PC.UNKNOWN, "busy", "", None):
        running, _ = _probe(answer=answer)
        with pytest.raises(S.StepFailed) as exc:
            S.clear_applied_tree(S.PACK, moddata=str(moddata), running=running)
        assert "nothing was deleted" in str(exc.value)
        assert _everything_under(tmp_path) == before

    def cannot_run(names):
        raise OSError("tasklist timed out")

    with pytest.raises(S.StepFailed) as exc:
        S.clear_applied_tree(S.PACK, moddata=str(moddata), running=cannot_run)
    assert "tasklist timed out" in str(exc.value) and "nothing was deleted" in str(exc.value)
    assert _everything_under(tmp_path) == before
    # the probe's own "both closed" is the only answer the clear acts on
    running, _ = _probe(answer=PC.NOT_RUNNING)
    out = S.clear_applied_tree(S.PACK, moddata=str(moddata), running=running)
    assert sorted(os.path.basename(p) for p in out["removed"]) == ["Mu Tune", "datapath.old"]


def test_the_clear_asks_the_default_probe_and_refuses_on_it(tmp_path, monkeypatch):
    """The refusal is wired to the live probe, not only to an injected one: with the PC's own three-state probe
    answering RUNNING (as it does while MMC or the game is up) the default path refuses and deletes nothing."""
    moddata, old = _three_packs(tmp_path)
    before = _everything_under(tmp_path)
    asked = []
    monkeypatch.setattr(PC, "process_running_state",
                        lambda names: (asked.append(list(names)), PC.RUNNING)[1])
    with pytest.raises(S.StepFailed) as exc:
        S.clear_applied_tree(S.PACK, moddata=str(moddata))
    assert "nothing was deleted" in str(exc.value)
    assert _everything_under(tmp_path) == before
    assert asked and set(asked[0]) == set(S.BLOCKING_PROCESSES)


def test_an_open_mmc_or_madden_stops_the_iteration_before_the_clear_and_the_launch(tmp_path, monkeypatch):
    """M-2511 HIGH, through `iteration()`: an open manager (and separately an open game) stops the iteration with
    the trees as they were, nothing launched, nothing simmed and nothing logged."""
    tree, old = _stale_tree(tmp_path)
    monkeypatch.setattr(PC, "process_running_state", lambda names: PC.RUNNING)
    out, error, calls, _ = _gate_run(tmp_path)
    assert error is not None and "refusing to clear" in str(error)
    assert not [c for c in calls if "launch" in c or "sim-season" in c]
    assert S.read_log(str(tmp_path / "runs" / "unit")) == []
    assert tree.exists() and old.exists()


def test_the_iteration_closes_madden_before_it_clears_the_tree(tmp_path, monkeypatch):
    """M-2511: `iteration()` closes Madden first (its first act) and clears the tree a few steps later. Pinned,
    because a close after the clear would leave the game holding a tree the delete had already half-emptied."""
    _stale_tree(tmp_path)
    order = []
    real_clear = S.clear_applied_tree

    def recording_clear(*args, **kwargs):
        order.append("clear")
        return real_clear(*args, **kwargs)

    monkeypatch.setattr(S, "clear_applied_tree", recording_clear)
    out, error, calls, _ = _gate_run(tmp_path, close_madden=lambda: order.append("close"))
    assert error is None
    assert order[:2] == ["close", "clear"]


def test_a_dry_run_clears_nothing(tmp_path):
    """audit-cp M-2499 (b): `--dry-run` writes a recipe and touches no tree."""
    tree, old = _stale_tree(tmp_path)
    out = S.dry_run("unit", FIELDS, runs_dir=str(tmp_path / "runs"), builds_root=str(tmp_path / "builds"))
    assert out["change"] is not None and Path(out["recipe"]).exists()
    assert tree.exists() and old.exists()


def test_a_failed_delete_stops_the_iteration_before_the_launch(tmp_path, monkeypatch):
    """audit-cp M-2499 (c): a locked tree stops the iteration loudly and nothing is launched on a half-copied set.

    M-2511 NEW-4: `datapath.old` is deleted before the tree, so a tree delete that fails leaves the record gone —
    a hand launch of the pack then copies over the half tree instead of skip-copying onto it."""
    tree, old = _stale_tree(tmp_path)

    def boom(path, *args, **kwargs):
        raise PermissionError("in use")

    monkeypatch.setattr(S.shutil, "rmtree", boom)
    out, error, calls, _ = _gate_run(tmp_path)
    assert error is not None and "cannot clear the applied tree" in str(error)
    assert not [c for c in calls if "launch" in c or "sim-season" in c]
    assert S.read_log(str(tmp_path / "runs" / "unit")) == []
    assert tree.exists() and not old.exists()


def test_the_direct_route_leaves_the_applied_tree_alone(tmp_path):
    """`--direct-exe` applies nothing (`M-2367` F1), so clearing the tree would leave the launch nothing to start:
    the loop records that it did not, and the gate still voids a tree that is not this iteration's."""
    tree, old = _stale_tree(tmp_path)
    out, error, calls, moddata = _gate_run(tmp_path, direct_exe="/games/Madden27.exe")
    assert error is None
    (entry,) = S.read_log(out["run_dir"])
    assert entry["fresh_apply"] is None and entry["launch_route"] == "direct-exe"
    assert tree.exists() and old.exists()                       # nothing cleared on this route


# ---------- supersim_loop: the fixed base_ops (P4-04 F1) ----------

BASE_OPS = [{"asset": "football/attribsys/data/supersim_a", "path": "Pass.Playbook", "value": 0},
            {"asset": "football/attribsys/data/supersim_b", "path": "Run.Weight", "value": 1}]
P4_SPACE = os.path.join(S.ROOT, "data", "p4", "space.json")
P4_READ = os.path.join(S.ROOT, "data", "p4", "sabos_supersim_read.json")


def test_write_recipe_puts_the_fixed_base_ops_before_the_tuned_fields(tmp_path):
    """A mod that sets one field of an asset writes the whole asset, so the space's fixed ops must be in it."""
    from tools.mod_builder import recipe as R
    values = {S._key(f): f["start"] for f in FIELDS}
    slug, path = S.write_recipe("unit", values, FIELDS, base_ops=BASE_OPS, builds_root=str(tmp_path))
    assert slug == "mu_tune_unit"
    assert R.validate(R.load_recipe(path)) == []
    recipe = json.loads(open(path).read())
    assert recipe["ops"] == [{"op": "ebx-set", "asset": "football/attribsys/data/supersim_a",
                              "path": "Pass.Playbook", "value": 0},
                             {"op": "ebx-set", "asset": "football/attribsys/data/supersim_b",
                              "path": "Run.Weight", "value": 1},
                             {"op": "ebx-set", "asset": "football/attribsys/data/supersim_a",
                              "path": "Run.Chance", "value": 1.0},
                             {"op": "ebx-set", "asset": "football/attribsys/data/supersim_b",
                              "path": "Pass.Chance", "value": 10}]


def test_dry_run_writes_the_iteration_the_log_is_heading_for(tmp_path):
    """--dry-run's recipe is the one the *next* iteration would build: its `tuning.iter` is the log's length."""
    log_dir = tmp_path / "runs" / "unit"
    log_dir.mkdir(parents=True)
    (log_dir / "log.jsonl").write_text(json.dumps({"change": None, "score": 0.21}) + "\n")
    out = S.dry_run("unit", FIELDS, [], runs_dir=str(tmp_path / "runs"), builds_root=str(tmp_path / "b"))
    recipe = json.loads(open(out["recipe"]).read())
    assert recipe["tuning"] == {"iter": 1} and recipe["version"].startswith("iter1-")
    assert out["change"]["value"] == pytest.approx(1.4)


def test_write_recipe_refuses_a_malformed_base_op_and_writes_nothing(tmp_path):
    values = {S._key(f): f["start"] for f in FIELDS}
    with pytest.raises(S.Refused, match=r"base_ops\[0\] is missing value"):
        S.write_recipe("unit", values, FIELDS, base_ops=[{"asset": "a", "path": "p"}], builds_root=str(tmp_path))
    assert not (tmp_path / "mu_tune_unit").exists()


@pytest.mark.skipif(not (os.path.exists(P4_SPACE) and os.path.exists(P4_READ)),
                    reason="P4-04's space and read live in data/p4, which is git-ignored")
def test_the_p4_04_space_carries_every_untuned_sabos_diff_as_a_fixed_op(tmp_path):
    """81 fixed + 8 tuned = 89: the four assets the space touches carry every Sabos value, not just the tuned ones."""
    from tools.mod_builder import recipe as R
    space = json.load(open(P4_SPACE))
    read = {a["asset"]: a for a in json.load(open(P4_READ))["assets"]}
    fields, base_ops = space["fields"], space["base_ops"]
    tuned = {(f["asset"], f["path"]) for f in fields}
    assets = {f["asset"] for f in fields}
    assert len(fields) == 8 and len(assets) == 4
    assert len(base_ops) == 81 and len({(o["asset"], o["path"]) for o in base_ops}) == 81
    expected = {(a, p) for a in assets for p in read[a]["diffs"] if p != "Name" and (a, p) not in tuned}
    assert {(o["asset"], o["path"]) for o in base_ops} == expected
    assert all(o["value"] == read[o["asset"]]["diffs"][o["path"]]["sabos"] for o in base_ops)
    counts = {}
    for o in base_ops:
        name = o["asset"].rsplit("/", 1)[-1]
        counts[name] = counts.get(name, 0) + 1
    assert counts == {"supersim_pass_intercepted_chance": 31, "supersim_receiver_routes": 28,
                      "supersim_pass_play": 17, "supersim_pass_rush_middle": 5}
    out = S.dry_run("p404", fields, base_ops, runs_dir=str(tmp_path / "runs"), builds_root=str(tmp_path / "builds"))
    assert (out["base_ops"], out["tuned_ops"], out["ops"]) == (81, 8, 89)
    assert R.validate(R.load_recipe(out["recipe"])) == []
    start = {(o["asset"], o["path"]): o["value"] for o in json.load(open(out["recipe"]))["ops"]}
    assert all(start[(f["asset"], f["path"])] == f["start"] for f in fields)


def test_an_iteration_records_and_writes_the_base_ops(tmp_path):
    tpath = tmp_path / "t.json"
    tpath.write_text(json.dumps({"meta": {}, "stats": {
        "league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}))
    calls = []
    builds, moddata = str(tmp_path / "b"), str(tmp_path / "ModData")

    out = S.run("unit", FIELDS, base_ops=BASE_OPS, max_iters=1, check_ebx=lambda: True,
                runner=receipt_runner(calls, moddata, builds),
                targets_path=str(tpath), runs_dir=str(tmp_path / "runs"), builds_root=builds, moddata=moddata,
                python="py", close_madden=lambda: None)
    recipe = json.loads((tmp_path / "b" / "mu_tune_unit" / "recipe.json").read_text())
    assert [o["path"] for o in recipe["ops"][:2]] == ["Pass.Playbook", "Run.Weight"]
    assert recipe["ops"][0]["value"] == 0 and recipe["ops"][1]["value"] == 1
    assert len(recipe["ops"]) == 4
    config = json.loads((tmp_path / "runs" / "unit" / "config.json").read_text())
    assert config["base_ops"] == BASE_OPS


def test_a_failed_step_stops_the_iteration(tmp_path):
    tpath = tmp_path / "t.json"
    tpath.write_text(json.dumps({"meta": {}, "stats": {}}))
    builds, moddata = str(tmp_path / "b"), str(tmp_path / "ModData")
    with pytest.raises(S.StepFailed, match="sim season"):
        S.run("unit", FIELDS, max_iters=1, check_ebx=lambda: True,
              runner=receipt_runner([], moddata, builds, sim_returncode=1),
              targets_path=str(tpath), runs_dir=str(tmp_path / "runs"), builds_root=builds, moddata=moddata,
              python="py", close_madden=lambda: None)
    assert S.read_log(str(tmp_path / "runs" / "unit")) == []


def test_a_retried_iteration_takes_its_own_attempt_dir(tmp_path):
    """U3 MED-D: a failed iteration appends nothing to `log.jsonl`, so `iter_{len(log):03d}` gave
    the retry the same `iter_000/pilot_0` — and MED-5's `--auto` now refuses a run dir that already
    holds steps. The retry completes in `iter_000-2`, leaving the failed attempt's evidence alone."""
    from tools.madden_pilot.step_advance import occupied_reason

    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11},
                         "team.total_yards.p50": {"mean": 6000, "lo": 5600, "hi": 6400, "n": 11}}}
    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(targets))
    sims = []
    builds, moddata = str(tmp_path / "b"), str(tmp_path / "ModData")
    receipt = receipt_runner([], moddata, builds)

    def runner(cmd, **kw):
        if "sim-season" in cmd:
            pilot_dir = cmd[cmd.index("--run-dir") + 1]
            sims.append(pilot_dir)
            reason = occupied_reason(pilot_dir)       # the pilot's own MED-5 refusal
            if reason:
                return types.SimpleNamespace(returncode=1, stdout="", stderr=reason)
            os.makedirs(os.path.join(pilot_dir, "steps"), exist_ok=True)
            with open(os.path.join(pilot_dir, "steps", "0001.json"), "w") as fh:
                fh.write("{}")
            return types.SimpleNamespace(returncode=2 if len(sims) == 1 else 0, stdout="", stderr="")
        return receipt(cmd, **kw)

    def go():
        return S.run("unit", FIELDS, max_iters=1, check_ebx=lambda: True, runner=runner,
                     targets_path=str(tpath), runs_dir=str(tmp_path / "runs"), builds_root=builds,
                     moddata=moddata, python="py", saves_dir="/saves", close_madden=lambda: None)

    with pytest.raises(S.StepFailed, match="sim season"):
        go()                                          # the first attempt stops in the pilot
    out = go()                                        # the retry must not be refused on its evidence
    assert len(sims) == 2 and sims[0] != sims[1]
    assert os.path.normpath(sims[0]).endswith(os.path.normpath("iter_000/pilot_0"))
    assert os.path.normpath(sims[1]).endswith(os.path.normpath("iter_000-2/pilot_0"))
    first = tmp_path / "runs" / "unit" / "iter_000" / "pilot_0" / "steps" / "0001.json"
    assert first.exists()                             # the failed attempt's evidence is kept
    log = S.read_log(out["run_dir"])
    assert len(log) == 1 and log[0]["iter"] == 0 and log[0]["change"] is None


# ---------- supersim_loop: the --rotation hook (FATIGUE_ROTATION_PROBE_PLAN §2.5) ----------

def _ingests(calls):
    return [c for c in calls if c[1:3] == ["-m", "pipeline.watch_save"]]


def test_a_run_without_rotation_runs_no_ingest_and_adds_no_log_key(tmp_path, monkeypatch):
    """Off by default: no loader command, no rotation file and no new `log.jsonl` key — today's run."""
    from engines.tuning import rotation_probe as RP
    monkeypatch.setattr(RP, "measure", lambda *a, **k: pytest.fail("measure must not run without --rotation"))
    calls = []
    out, _ = _route_run(tmp_path, _fake_runner(calls, str(tmp_path / "ModData"), str(tmp_path / "builds")))

    assert _ingests(calls) == []
    entry, = S.read_log(out["run_dir"])
    assert "rotation" not in entry
    assert not (Path(out["run_dir"]) / "iter_000" / "rotation_0.json").exists()


def test_rotation_on_ingests_and_measures_every_repeat_in_order(tmp_path, monkeypatch):
    """On: each repeat loads its save into `madden_tune_<run>_r<k>` after it scores, then measures it."""
    from engines.tuning import rotation_probe as RP
    measured = []

    def measure(dsn, **kw):
        measured.append(dsn)
        return {"db": dsn, "carries": {}, "shares": {}, "n_team_seasons": 32}

    monkeypatch.setattr(RP, "measure", measure)
    calls = []
    out, _ = _route_run(tmp_path, _fake_runner(calls, str(tmp_path / "ModData"), str(tmp_path / "builds")),
                        repeats=3, rotation=True)

    ingests = _ingests(calls)
    assert len(ingests) == 3
    nodes = [i for i, c in enumerate(calls) if c[0] == "node"]
    ingest_at = [i for i, c in enumerate(calls) if c[1:3] == ["-m", "pipeline.watch_save"]]
    assert len(nodes) == 3 and all(node < ingest for node, ingest in zip(nodes, ingest_at))
    assert [c[c.index("--dsn") + 1] for c in ingests] == [
        f"host=localhost dbname=madden_tune_unit_r{k} user=postgres password=postgres" for k in range(3)]
    assert [c[3] for c in ingests] == ["/saves/CAREER-TUNE-unit"] * 3
    for k, cmd in enumerate(ingests):                  # the plan's argument order, --no-engines included
        assert cmd[4:7] == ["--once", "--dsn", cmd[6]]
        assert cmd[7:] == ["--auto-init", "--reseed", "--confirm-reseed", f"madden_tune_unit_r{k}",
                           "--no-engines", "--no-articles", "--no-league-office", "--no-freeze"]
    assert measured == ["madden_tune_unit_r0", "madden_tune_unit_r1", "madden_tune_unit_r2"]

    entry, = S.read_log(out["run_dir"])
    assert [b["db"] for b in entry["rotation"]] == measured
    assert len(entry["rotation"]) == 3
    it_dir = Path(out["run_dir"]) / "iter_000"
    for k in range(3):
        assert json.loads((it_dir / f"rotation_{k}.json").read_text())["db"] == measured[k]


def test_a_failing_rotation_ingest_appends_no_scored_entry(tmp_path, monkeypatch):
    """Fail closed (§2.5): a failed ingest is a StepFailed and the iteration scores nothing."""
    from engines.tuning import rotation_probe as RP
    monkeypatch.setattr(RP, "measure", lambda *a, **k: pytest.fail("measure must not run on a failed ingest"))
    targets = {"meta": {"seasons": [2015, 2025]},
               "stats": {"league.points_per_team_game": {"mean": 22.0, "lo": 21.0, "hi": 23.0, "n": 11}}}
    tpath = tmp_path / "targets.json"
    tpath.write_text(json.dumps(targets))
    builds, moddata = str(tmp_path / "builds"), str(tmp_path / "ModData")
    receipt = receipt_runner([], moddata, builds)

    def runner(cmd, **kw):
        if cmd[1:3] == ["-m", "pipeline.watch_save"]:
            return types.SimpleNamespace(returncode=5, stdout="", stderr="the loader refused the save")
        return receipt(cmd, **kw)

    with pytest.raises(S.StepFailed, match="rotation ingest"):
        S.run("unit", FIELDS, max_iters=1, check_ebx=lambda: True, runner=runner, targets_path=str(tpath),
              runs_dir=str(tmp_path / "runs"), builds_root=builds, saves_dir="/saves", moddata=moddata,
              python="py", report=lambda line: None, close_madden=lambda: None, rotation=True)

    assert S.read_log(str(tmp_path / "runs" / "unit")) == []
    assert not (tmp_path / "runs" / "unit" / "iter_000" / "rotation_0.json").exists()


def test_the_cli_passes_rotation_through_to_the_loop(tmp_path, monkeypatch):
    space = tmp_path / "space.json"
    space.write_text(json.dumps({"fields": FIELDS, "base_ops": []}))
    got = {}

    def fake_run(name, fields, **kw):
        got.update(name=name, **kw)
        return {"run_dir": str(tmp_path / "runs" / name), "iterations": [], "state": {"best": None}}

    monkeypatch.setattr(S, "run", fake_run)
    assert S.main(["--run", "unit", "--space", str(space), "--rotation"]) == 0
    assert got["rotation"] is True
    got.clear()
    assert S.main(["--run", "unit", "--space", str(space)]) == 0     # off by default
    assert got["rotation"] is False
