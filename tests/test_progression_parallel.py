"""Parallel candidate pool (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.6, §4, U3).

Synthetic leagues and career targets only: no snapshot file, no database. The pool is checked against the serial
evaluator for a fixed task list at several worker counts, under jittered completion, and for patch isolation; the
batch primitive is checked for its candidate set and its step rules.

The pool only carries tasks and results, so most tests replay with the engine's league term off (`hold_shape=False`)
to stay fast; one small check runs the full path with the term on.
"""
import time

import pytest

from engines import progression as P
from engines.tuning import progression_fit as pf
from engines.tuning import progression_parallel as pp

# Synthetic career targets: the score needs the same bands as career_targets(), never the CSV.
CAREERS = {"years_share": {"0": 0.12, "1-2": 0.35, "3-5": 0.33, "6+": 0.20},
           "games_rel": {"0": 0.8, "1-2": 1.0, "3-5": 0.8, "6+": 0.5},
           "games": {}, "retention_biased": {},
           "meta": {"source": "synthetic", "careers": 0, "active": 0, "last_season": 2025}}


# ---------- a small synthetic league (the format league_from_snapshot returns) ----------

def _player(pid, team, position, engine_position, group, age, ovr, years_pro):
    return {"pid": pid, "team": team, "position": position, "engine_position": engine_position, "group": group,
            "age": age, "ovr": ovr, "dev": "Normal", "years_pro": years_pro, "last_games": None, "last_prod": None,
            "draft_round": None, "draft_pick": None}


def _league():
    positions = [("QB", "QB", "QB"), ("HB", "HB", "RB"), ("WR", "WR", "REC"), ("LT", "LT", "OL"),
                 ("RE", "RE", "FRONT"), ("CB", "CB", "DB"), ("K", "K", "K"), ("P", "P", "P")]
    players, pid = [], 1
    for team in range(4):
        for row in positions:                       # one of each group a team
            players.append(_player(pid, team, row[0], row[1], row[2], 23 + (pid * 7) % 15,
                                   70 + (pid * 13) % 22, (pid * 3) % 9))
            pid += 1
        for i in range(8):                          # and two more per team, spread over the groups
            row = positions[i % len(positions)]
            players.append(_player(pid, team, row[0], row[1], row[2], 22 + (pid * 5) % 16,
                                   65 + (pid * 11) % 28, (pid * 2) % 10))
            pid += 1
    rookies = [{"position": "QB", "engine_position": "QB", "group": "QB", "age": 22, "ovr": 68, "dev": "Normal",
                "draft_round": 1, "draft_pick": 1},
               {"position": "HB", "engine_position": "HB", "group": "RB", "age": 22, "ovr": 66, "dev": "Normal",
                "draft_round": 3, "draft_pick": 80},
               {"position": "WR", "engine_position": "WR", "group": "REC", "age": 22, "ovr": 67, "dev": "Normal",
                "draft_round": 2, "draft_pick": 40},
               {"position": "CB", "engine_position": "CB", "group": "DB", "age": 22, "ovr": 69, "dev": "Normal",
                "draft_round": 4, "draft_pick": 120}]
    return {"_league": True, "players": players, "rookies": rookies, "calendar_year": 2026, "last_year": 2026,
            "injury_share": 0.1, "games": {"starter": 16.0, "backup": 8.0},
            "cut_line": {g: 60.0 for g in ("QB", "RB", "REC", "OL", "FRONT", "DB", "K", "P")},
            "shape": pf.league_shape(players)}


LEAGUE = _league()
TASKS = [({}, 0, 2),
         ({"PERF_WEIGHT": 1.5}, 0, 2),
         ({"STAR_OVR": 84}, 1, 2),
         ({"MAX_SEASON_CHANGE": 6}, 1, 2)]


def _serial(tasks=None, hold_shape=False):
    return pp.evaluate_serial(tasks or TASKS, league=LEAGUE, careers=CAREERS, hold_shape=hold_shape)


def _pool(tasks, workers, hold_shape=False):
    return pp.evaluate_many(tasks, workers=workers, league=LEAGUE, careers=CAREERS, hold_shape=hold_shape)


# ---------- pool == serial ----------

def test_pool_matches_serial_at_one_and_four_workers():
    serial = _serial()
    for workers in (1, 4):
        assert _pool(TASKS, workers) == serial, workers


def test_pool_matches_serial_with_the_league_term_on():
    """One task, one season, the full replay path: the pool must not skip or reorder the calibrated league term."""
    task = [({"PERF_WEIGHT": 0.8}, 0, 1)]
    serial = _serial(task, hold_shape=True)
    for workers in (1, 4):
        assert _pool(task, workers, hold_shape=True) == serial, workers


def test_workers_one_runs_without_a_pool(monkeypatch):
    """workers=1 is the correctness fallback: it must not construct a pool at all (plan R7)."""
    def fail(*_args, **_kwargs):
        raise AssertionError("workers=1 must not open a process pool")

    monkeypatch.setattr(pp, "ProcessPoolExecutor", fail)
    assert _pool(TASKS[:1], 1) == _serial(TASKS[:1])


def test_results_are_in_submission_order_under_jittered_completion(monkeypatch):
    """The first task finishes last and the last first; output must still be submission order."""
    clean = [({}, 0, 2),
             ({"PERF_WEIGHT": 0.5}, 1, 2),
             ({"PERF_WEIGHT": 1.25}, 2, 2),
             ({"STAR_OVR": 84}, 3, 2)]
    serial = _serial(clean)
    assert len({repr(result) for result in serial}) == len(serial)     # jitter would be invisible otherwise
    delays = ({"_jitter": 0.45}, {"_jitter": 0.30}, {"_jitter": 0.15}, {"_jitter": 0.02})
    jittered = [({**params, **extra}, seed, seasons) for (params, seed, seasons), extra in zip(clean, delays)]
    monkeypatch.setattr(pp, "_run_task", _jittered_run_task)
    assert _pool(jittered, 4) == serial


JITTER_KEY = "_jitter"


def _jittered_run_task(task):
    """Test hook: sleep for the task's own `_jitter` seconds, then run the real worker entry point. The key is
    popped before the patch dict reaches `patched()` (an unknown key would be refused)."""
    params, seed, seasons = task
    params = dict(params)
    time.sleep(params.pop(JITTER_KEY, 0.0))
    return _REAL_RUN_TASK((params, seed, seasons))


_REAL_RUN_TASK = pp._run_task


def test_same_task_list_twice_is_identical():
    assert _pool(TASKS, 4) == _pool(TASKS, 4) == _serial()


# ---------- patch isolation ----------

def test_extreme_patch_does_not_leak_to_parent_or_siblings():
    default = pf.get_param("PERF_WEIGHT")
    extreme = {"PERF_WEIGHT": 1.5}
    tasks = [(extreme, 0, 2), ({}, 0, 2), (extreme, 0, 2), ({}, 0, 2)]
    serial = _serial(tasks)
    assert serial[0][2] != serial[1][2]                # the patch is visible in the replayed shape

    got = _pool(tasks, 2)

    assert got == serial
    assert got[1] == got[3]                            # a sibling task still sees the default constants
    assert pf.get_param("PERF_WEIGHT") == default      # and nothing came back to the parent


def test_guard_fails_loudly_on_a_patch_that_escapes(monkeypatch):
    """The parent-side guard is what makes a leak a test failure, not a silent wrong score."""
    monkeypatch.setattr(P, "PERF_WEIGHT", pf.get_param("PERF_WEIGHT"))   # register the teardown restore

    def leaky(_task):
        P.PERF_WEIGHT = 1.9
        return 0.0, [], []

    monkeypatch.setattr(pp, "_run_task", leaky)
    with pytest.raises(RuntimeError, match="leaked"):
        _pool([({}, 0, 1)], 1)
    assert P.PERF_WEIGHT == 1.9


def test_engine_constants_snapshot_covers_the_tunable_surface():
    constants = pp._engine_constants()
    assert "PERF_WEIGHT" in constants and "AGE_BAND_OFFSET" in constants
    constants["PERF_WEIGHT"] = -1.0                    # a copy, not a live view
    assert pf.get_param("PERF_WEIGHT") != -1.0


# ---------- batch search primitives ----------

def test_batch_step_produces_all_candidates_without_duplicates():
    spec = [("PERF_WEIGHT", 0.25, 0.0, 2.0), ("STAR_OVR", 1, 82, 92), ("MAX_SEASON_CHANGE", 1, 4, 10)]
    incumbent = {}
    got = pp.batch_step_candidates(incumbent, spec, workers=2, league=LEAGUE, careers=CAREERS,
                                   seed=0, seasons=2, hold_shape=False)

    expected = []
    for name, step, lo, hi in spec:
        current = pf.get_param(name)
        for sign in (1, -1):
            value = pf._clamp(current + sign * step, lo, hi, isinstance(current, int) and not isinstance(current, bool))
            expected.append((name, sign, value))
    assert [(c["param"], c["sign"], c["value"]) for c in got] == expected
    assert len({(c["param"], c["value"]) for c in got}) == len(got) == 6

    # Each candidate is exactly the one-coordinate move from the incumbent, and its score is the serial score.
    serial = pp.evaluate_serial([({**incumbent, c["param"]: c["value"]}, 0, 2) for c in got],
                                league=LEAGUE, careers=CAREERS, hold_shape=False)
    assert [c["score"] for c in got] == [s[0] for s in serial]
    assert [c["detail"] for c in got] == [s[1] for s in serial]


def test_batch_skips_a_candidate_that_clamps_onto_the_incumbent():
    spec = [("PERF_WEIGHT", 0.25, 0.0, 2.0), ("STAR_OVR", 1, 82, 92), ("MAX_SEASON_CHANGE", 1, 4, 10)]
    got = pp.batch_step_candidates({"PERF_WEIGHT": 0.0}, spec, workers=1, league=LEAGUE, careers=CAREERS,
                                   seed=0, seasons=2, hold_shape=False)
    perf = [c for c in got if c["param"] == "PERF_WEIGHT"]
    assert [(c["sign"], c["value"]) for c in perf] == [(1, 0.25)]      # -step clamps to 0.0 == incumbent: skipped
    assert len(got) == 5 and len({(c["param"], c["value"]) for c in got}) == 5


def test_spec_accepts_tunable_names_and_shrinks_integer_steps_to_one():
    spec = pp.normalise_spec(["PERF_WEIGHT", "STAR_OVR"])
    assert [row[0] for row in spec] == ["PERF_WEIGHT", "STAR_OVR"]
    assert spec[0] == next(row for row in pf.TUNABLES if row[0] == "PERF_WEIGHT")

    shrunk, changed = pp.shrink_steps(spec, {"PERF_WEIGHT": 0.25, "STAR_OVR": 1},
                                      {"PERF_WEIGHT": False, "STAR_OVR": True})
    assert changed and shrunk["PERF_WEIGHT"] == 0.125
    assert shrunk["STAR_OVR"] == 1                      # already at the integer floor: nothing to shrink

    shrunk, changed = pp.shrink_steps([("PERF_WEIGHT", 0.25, 0.0, 2.0), ("STAR_OVR", 1, 82, 92)],
                                      {"PERF_WEIGHT": 0.02, "STAR_OVR": 2},
                                      {"PERF_WEIGHT": False, "STAR_OVR": True})
    assert shrunk["PERF_WEIGHT"] == 0.02 and shrunk["STAR_OVR"] == 1 and changed


def test_best_improvement_picks_the_lowest_score_and_ties_keep_submission_order():
    candidates = [{"param": "a", "score": 1.0}, {"param": "b", "score": 0.5}, {"param": "c", "score": 0.5}]
    assert pp.best_improvement(candidates, 1.0)["param"] == "b"
    assert pp.best_improvement(candidates, 0.5) is None       # nothing strictly better than the incumbent
    assert pp.best_improvement([{"param": "a", "score": 0.4999999999}], 0.5) is None   # within eps
