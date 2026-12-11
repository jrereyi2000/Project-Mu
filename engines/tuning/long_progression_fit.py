"""
Long-horizon progression search (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.5–§2.7, Wave 3, U6).

  python3 -m engines.tuning.long_progression_fit <snapshot.json> [--seasons 20] [--budget 60]
                                                [--seeds 0,1,2,3] [--workers 16]
                                                [--targets PATH] [--careers CSV] [--out PATH]
                                                [--no-exit-tunables] [--no-hold-shape] [--proxy P1]
                                                [--fidelity-report PATH]
  python3 -m engines.tuning.long_progression_fit --reformat data/tuning/progression_long_fit.json

RECOMMENDATION ONLY. The driver replays engines/progression.py over a long horizon, minimises the §2.5 combined
score (0.5 x shape_error + 0.5 x long_error, progression_long.combined_score) over LONG_TUNABLES — today's 22
progression constants plus the 7 exit constants of the shared exit step — and writes
`data/tuning/progression_long_fit.json` + `.md` with `applied: false`. It never writes engines/progression.py and
never touches a database.

**The exit-constant recommendations are projection-only.** The replay's exits are the calibration projection's
hazards (`progression.shape_exits_and_rookies`). Applying one of those constants to the live engine would change the
league-shape projection's pool, never a real retirement: live retirements run through
`retirement_policy.evaluate_active_retirement` with calibrated curves and guards the replay lacks (plan S9, Q1).
Anything JR later applies must be labelled that way.

**Who exits is tuned, how many is pinned.** The shared exit step rescales every hazard by one factor so the expected
exits equal the reference rookie class size each season (plan S8). Career-length level therefore follows the
snapshot's inflow, not these constants; only the composition of leavers (and the forced retirement ages) can move.
The report prints this warning verbatim beside every exit recommendation.

**Search semantics (plan §2.6, R11).** The search is Jacobi-style: every ±step candidate of a coordinate pass is
scored from the *same* incumbent in one batch, the single best improving move is applied, and every step halves on a
pass with no improvement (integer steps stay >= 1). That acceptance order is deliberately different from the
sequential greedy `progression_fit.fit()` loop, so **batch scores are not bit-comparable to the sequential fit**;
the incumbent itself is scored identically. `--budget` counts candidate evaluations, each one replay at the search
seed; the multi-seed finalist validation and the two report replays are extra and itemised in the output.

**Why its own pool.** `progression_parallel.batch_step_candidates` cannot carry the §2.5 objective: its worker
calls `progression_fit.score` and returns no retained history, and the combined score needs the retained
per-player records (cohorts A1/A2/A6/A7). This is an ownership change recorded by the plan (U7, MED-5):
`progression_parallel.evaluate_many` stays the legacy-score pool, and the combined-score worker path belongs to
this driver rather than to U3's file. The driver therefore builds exactly the same ±step candidate list and
reuses `progression_parallel`'s `normalise_spec`, `tunable_types`, `best_improvement`, `shrink_steps`, fork context,
worker-count rule and patch-leak guard, but its own worker replays with `retain_players=True` and
`recompute_cut_line=True` and scores the history inside the worker. Each task returns only a small payload (score,
the components, the penalised gate names, exit count) — never a retained history.

A7 (rookie usage) is NOT COMPARABLE in the replay: the replay assigns every player his role's mean games ±1, so the
8+ share is ~1 minus the injury rate whatever the constants are, and the target counts games with a stat line. Those
gates are excluded from `long_error` with no penalty, so they are outside this search's objective too. A gate whose
cohort is cloned from fewer than 5 distinct source players (SOURCE POOL TOO SMALL) is excluded the same way, and every
A6 round gate is scored on the without-K/P series. The measurement report prints the units that leaves out.

**The role-games sample is small and open (MED-2).** The starter/backup games means come from the players with a line
in the snapshot's last season and feed every season's assigned games; the auditor measured that this moves long_error
by about 3% and shrinks Run A's seed-0 gain from 0.044 to 0.012 (M-4497). The report prints the sample size beside
the results. The games model is unchanged.

`--no-exit-tunables` searches the 22 `TUNABLES` only: the proof mode that runs the driver end to end before the 7
exit constants are enabled (the plan's JR gate, Q1). The default searches all 29 `LONG_TUNABLES`.

Finalists (plan §2.7): the search winner, the incumbent (current constants) and up to three runners-up from the
search history, each validated on every seed in `--seeds`, with mean and max long_error printed. A winner whose
gain does not survive on every seed is downgraded in the report to "single-seed only" (the P3-02 lesson).

**Only a winner that survives every seed is recommended.** When the multi-seed rule rejects the search-seed winner,
the report prints "No constant recommended", lists the move in a separate "Search-seed winner (not recommended)"
table, and writes `recommended: {}` in the JSON; the CLI count and the "Recommended constants" section both derive
from `recommended`, never from the search result's `params`. `--reformat <fit.json>` rewrites an existing JSON and
its markdown from the stored results (adding `recommended` to a report written before this rule), replaying nothing.

Imports `progression_fit`, `progression_long`, `progression_parallel` and the standard library: no database, no
snapshot write, no engine write.
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

from engines.tuning import progression_fit as pf
from engines.tuning import progression_long as pl
from engines.tuning import progression_parallel as pp

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT_DIR = os.path.join(ROOT, "data", "tuning")
DEFAULT_OUT = os.path.join(OUT_DIR, "progression_long_fit.json")
DEFAULT_FIDELITY = os.path.join(OUT_DIR, "progression_long_measure.md")

S8_WARNING = ("who exits is tuned, how many is pinned to the reference class")
EXIT_PARAMS = ("RETIRE_AGE", "RETIRE_AGE_KP", "CUT_QUANTILE", "CUT_HAZARD", "EXIT_BASE", "EXIT_PER_YEAR",
               "EXIT_AGE")
MAX_RUNNERS_UP = 3
EPS = 1e-9


# ---------- worker state (the pool initializer's module-level globals) ----------

_WORKER = {}


def _init_worker(league, careers, targets, seasons, hold_shape, proxy):
    """Pool initializer: one unpickle of the league and targets per worker, never per task."""
    _WORKER.update(league=league, careers=careers, targets=targets, seasons=seasons, hold_shape=hold_shape,
                   proxy=proxy)


def _clear_worker():
    _WORKER.clear()


def _evaluate_task(task):
    """One candidate at one seed, in this process: retained replay + §2.5 combined score, small payload out."""
    if not _WORKER:
        raise RuntimeError("long_progression_fit worker was not initialised")
    params, seed = task
    before = pp._engine_constants()
    try:
        history = pf.replay(_WORKER["league"], _WORKER["seasons"], params, seed, _WORKER["hold_shape"],
                            retain_players=True, recompute_cut_line=True)
        combined = pl.combined_score(history, _WORKER["careers"], _WORKER["targets"], proxy=_WORKER["proxy"])
    finally:
        pp._assert_unchanged(before, "a long-fit replay task")
    return {"score": combined["score"], "shape_error": combined["shape_error"],
            "long_error": combined["long_error"], "legacy_score": combined["detail"]["legacy_score"],
            "career_error": combined["detail"]["career_error"], "penalised": list(combined["penalised"]),
            "exits": sum(season["exits"] for season in history["seasons"])}


def evaluate(tasks, workers=None, league=None, careers=None, targets=None, seasons=20, hold_shape=True, proxy="P1"):
    """Evaluate `[(params, seed), ...]` in submission order (never completion order), one payload per task.

    `workers=1` (or a platform without fork) runs the same task function in-process, the correctness fallback; a
    worker count is `progression_parallel.resolve_workers` (min(16, cpu_count - 2) when None). The patch-leak guard
    from the U3 pool runs on both sides of every task and around the whole run."""
    tasks = [(dict(params), int(seed)) for params, seed in tasks]
    workers = pp.resolve_workers(workers)
    before = pp._engine_constants()
    try:
        context = pp._fork_context()
        if workers == 1 or context is None:
            _init_worker(league, careers, targets, seasons, hold_shape, proxy)
            try:
                return [_evaluate_task(task) for task in tasks]
            finally:
                _clear_worker()
        with ProcessPoolExecutor(max_workers=workers, mp_context=context, initializer=_init_worker,
                                 initargs=(league, careers, targets, seasons, hold_shape, proxy)) as pool:
            futures = [pool.submit(_evaluate_task, task) for task in tasks]
            return [future.result() for future in futures]
    finally:
        pp._assert_unchanged(before, "the parent process")


# ---------- search ----------

def tunable_spec(include_exit=True):
    """The search's spec: `LONG_TUNABLES` (29) by default, the 22 `TUNABLES` with `include_exit=False`."""
    return [tuple(entry) for entry in (pf.LONG_TUNABLES if include_exit else pf.TUNABLES)]


def _candidate_list(values, steps, spec, integer):
    """Every ±step candidate of one coordinate pass from `values`, in spec order then +step before -step,
    clamped by `progression_fit._clamp` exactly as `fit()`/`batch_step_candidates` do; a value that clamps back
    onto its incumbent is skipped and no (param, value) is emitted twice."""
    records, tasks, seen = [], [], set()
    for name, _step, lo, hi in spec:
        for sign in (1, -1):
            value = pf._clamp(values[name] + sign * steps[name], lo, hi, integer[name])
            if value == values[name] or (name, value) in seen:
                continue
            seen.add((name, value))
            records.append({"param": name, "sign": sign, "value": value, "incumbent_value": values[name]})
            tasks.append(name)
    return records


def search(league, seasons=20, budget=60, seeds=(0,), workers=None, targets=None, careers=None,
           include_exit=True, hold_shape=True, proxy="P1", start=None, log=None):
    """Jacobi-style coordinate search over `LONG_TUNABLES` (or `TUNABLES`) from the engine's current constants.

    Returns {params, engine_params, score_before, score_after, components_before, components_after,
    evaluations, budget, passes, history, acceptance, finalists, spec}. `budget` counts replays at the search seed
    (`seeds[0]`); the search stops when it is spent or no step is left. `finalists` is the winner first (unless no
    move was accepted), then the incumbent, then up to three runners-up from the evaluated history."""
    log = log or (lambda *_: None)
    seeds = tuple(seeds) or (0,)
    budget = max(1, int(budget))
    search_seed = int(seeds[0])
    targets = targets or pl._load_json(pl.DEFAULT_TARGETS) or {}
    careers = careers if careers is not None else pf.career_targets()
    spec = tunable_spec(include_exit)
    integer = pp.tunable_types(spec)
    engine = {name: pf.get_param(name) for name, *_ in spec}
    start_params = dict(start or {})
    incumbent = {name: value for name, value in start_params.items() if name in engine}
    values = {name: pf._typed(engine[name], incumbent.get(name, engine[name])) for name in engine}
    steps = {name: step for name, step, *_ in spec}
    bounds = {name: (lo, hi) for name, _, lo, hi in spec}
    evals = 0

    t0 = time.perf_counter()
    first = evaluate([(incumbent, search_seed)], workers=workers, league=league, careers=careers, targets=targets,
                     seasons=seasons, hold_shape=hold_shape, proxy=proxy)[0]
    evals += 1
    best, best_components = first["score"], first
    log(f"incumbent combined score {best:.4f} (shape {first['shape_error']}, long {first['long_error']})")

    passes, history, acceptance = [], [], []
    pass_no = 0
    while evals < budget:
        pass_no += 1
        records = _candidate_list(values, steps, spec, integer)
        records = records[:max(0, budget - evals)]
        if not records:
            break
        params = [{**incumbent, rec["param"]: rec["value"]} for rec in records]
        for record, cand in zip(records, params):
            record["params"] = cand
        results = evaluate(list(zip(params, [search_seed] * len(records))), workers=workers, league=league,
                           careers=careers, targets=targets, seasons=seasons, hold_shape=hold_shape, proxy=proxy)
        evals += len(results)
        for record, payload in zip(records, results):
            record.update(payload)
        winner = pp.best_improvement(records, best, eps=EPS)
        passes.append({"pass": pass_no, "incumbent": best,
                       "candidates": [{k: r[k] for k in ("param", "sign", "value", "incumbent_value", "score",
                                                         "shape_error", "long_error", "exits")} for r in records],
                       "accepted": None if winner is None else {"param": winner["param"], "sign": winner["sign"],
                                                                "value": winner["value"], "score": winner["score"]}})
        history.extend({**r, "pass": pass_no} for r in records)
        if winner is None:
            acceptance.append({"pass": pass_no, "param": None, "value": None, "score": best,
                               "note": "no candidate improved; steps halved"})
            new_steps, shrunk = pp.shrink_steps(spec, steps, integer=integer)
            steps = new_steps
            if not shrunk:
                break
            continue
        values[winner["param"]] = winner["value"]
        incumbent = {**incumbent, winner["param"]: winner["value"]}
        best = winner["score"]
        best_components = winner
        acceptance.append({"pass": pass_no, "param": winner["param"], "sign": winner["sign"],
                           "value": winner["value"], "score": winner["score"], "note": "accepted"})
        log(f"[{evals}/{budget}] pass {pass_no}: {winner['param']} -> {winner['value']}: {best:.4f}")

    wall = time.perf_counter() - t0
    finalists = _finalists(incumbent, start_params, spec, engine, history)
    return {
        "params": {name: value for name, value in incumbent.items() if value != engine.get(name)},
        "engine_params": engine,
        "start_params": start_params,
        "score_before": first["score"], "score_after": best,
        "components_before": _components(first), "components_after": _components(best_components),
        "evaluations": evals, "budget": budget, "seasons": seasons, "seeds": list(seeds),
        "search_seed": search_seed, "workers": pp.resolve_workers(workers), "search_wall_s": round(wall, 1),
        "passes": passes, "history": history, "acceptance": acceptance, "finalists": finalists,
        "spec": [name for name, *_ in spec], "include_exit": include_exit, "hold_shape": hold_shape,
        "proxy": proxy,
    }


def _components(payload):
    """The score components a report prints: combined, shape, long, legacy and career halves, penalised count."""
    return {"score": payload["score"], "shape_error": payload["shape_error"], "long_error": payload["long_error"],
            "legacy_score": payload["legacy_score"], "career_error": payload["career_error"],
            "penalised": len(payload.get("penalised") or []), "exits": payload.get("exits")}


def _finalists(incumbent, start_params, spec, engine, history):
    """Winner (only when a move was accepted) + incumbent + up to three runners-up from the evaluated history.

    A runner-up is an evaluated candidate other than the winner, ordered by score, deduplicated by its resulting
    parameter dict. The incumbent is always a finalist so the report always has the identical baseline."""
    names = {name for name, *_ in spec}
    inc_params = {name: value for name, value in incumbent.items() if name in names and value != engine.get(name)}
    base_params = {name: value for name, value in (start_params or {}).items() if name in names}
    finalists = []
    if inc_params != base_params:
        finalists.append({"name": "winner", "params": dict(inc_params)})
    finalists.append({"name": "incumbent", "params": dict(base_params)})
    seen = {_key(f["params"]) for f in finalists}
    runners = sorted((r for r in history if r["score"] is not None), key=lambda r: (r["score"], r["param"]))
    for record in runners:
        params = {name: value for name, value in record.get("params", {}).items() if name in names}
        key = _key(params)
        if key in seen:
            continue
        seen.add(key)
        finalists.append({"name": f"runner-up-{sum(1 for f in finalists if f['name'].startswith('runner-up')) + 1}",
                          "params": params})
        if sum(1 for f in finalists if f["name"].startswith("runner-up")) >= MAX_RUNNERS_UP:
            break
    return finalists


def _key(params):
    return tuple(sorted((k, v) for k, v in params.items()))


def validate_finalists(finalists, seeds, batch_evaluate):
    """Validate every finalist on every seed. `batch_evaluate([(params, seed), ...])` returns one payload per task
    in order (the driver wires it to `evaluate`; a test can supply its own). Returns one row per finalist:
    {name, params, per_seed: [{seed, score, long_error, ...}], mean_score, mean_long_error, max_long_error,
    mean_gain, min_gain, verdict}. Gain is the incumbent's combined score minus the finalist's, per seed; a
    finalist that is not better on every seed is "single-seed only" (the P3-02 lesson)."""
    seeds = [int(s) for s in seeds]
    tasks, index = [], []
    for f in finalists:
        for seed in seeds:
            tasks.append((f["params"], seed))
            index.append((f["name"], seed))
    payloads = batch_evaluate(tasks)
    by_name = defaultdict(dict)
    for (name, seed), payload in zip(index, payloads):
        by_name[name][seed] = payload
    incumbent = by_name.get("incumbent") or by_name.get(finalists[0]["name"])
    rows = []
    for f in finalists:
        per_seed = []
        gains = []
        for seed in seeds:
            payload = by_name[f["name"]][seed]
            gain = None if incumbent is None else round(incumbent[seed]["score"] - payload["score"], 4)
            per_seed.append({"seed": seed, "score": payload["score"], "shape_error": payload["shape_error"],
                             "long_error": payload["long_error"], "legacy_score": payload["legacy_score"],
                             "exits": payload.get("exits"), "gain": gain})
            if gain is not None:
                gains.append(gain)
        mean_gain = round(sum(gains) / len(gains), 4) if gains else None
        if f["name"] == "incumbent":
            verdict = "incumbent (baseline)"
        elif gains and all(g > EPS for g in gains):
            verdict = "survives all seeds"
        else:
            verdict = "single-seed only"
        rows.append({
            "name": f["name"], "params": f["params"], "per_seed": per_seed,
            "mean_score": round(sum(p["score"] for p in per_seed) / len(per_seed), 4),
            "mean_long_error": round(sum(p["long_error"] for p in per_seed) / len(per_seed), 4),
            "max_long_error": max(p["long_error"] for p in per_seed),
            "mean_gain": mean_gain, "min_gain": min(gains) if gains else None,
            "seeds_improved": sum(1 for g in gains if g > EPS), "seeds": len(seeds), "verdict": verdict,
        })
    return rows


def gate_comparison(league, seasons, seed, incumbent, winner, targets, careers, hold_shape=True, proxy="P1"):
    """Per-gate detail for the incumbent and the winner, from two parent-side retained replays at `seed` (itemised
    separately from `--budget`). Returns [{gate, group, round, n, observed, target, tolerance, error_before,
    error_after, status_before, status_after}]."""
    payloads = []
    for params in (incumbent, winner):
        history = pf.replay(league, seasons, params, seed, hold_shape, retain_players=True, recompute_cut_line=True)
        combined = pl.combined_score(history, careers, targets, proxy=proxy)
        payloads.append(({g["gate"]: g for g in combined["gates"]}, combined))
    rows = []
    for gate in payloads[0][1]["gates"]:
        after = payloads[1][0].get(gate["gate"], {})
        rows.append({"gate": gate["gate"], "group": gate.get("group"), "round": gate.get("round"),
                     "n": gate.get("n"), "observed": gate.get("observed"), "target": gate.get("target"),
                     "tolerance": gate.get("tolerance"), "error_before": gate.get("error"),
                     "error_after": after.get("error"), "status_before": gate.get("status"),
                     "status_after": after.get("status")})
    return rows


# ---------- Wave-0 fidelity carry-over ----------

def _fidelity_from_json(path, snapshot=None):
    """The measurement's own JSON (beside the markdown) as the carried headline lines: structured numbers, not a
    copy of another run's prose. None when it is absent, unreadable or has no meta (the markdown fallback runs)."""
    json_path = os.path.splitext(path)[0] + ".json"
    try:
        with open(json_path) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    meta = data.get("meta") or {}
    cost = data.get("cost") or {}
    le = data.get("long_error") or {}
    if not meta or le.get("pooled") is None:
        return None
    report_snapshot = meta.get("snapshot")
    doc = {"path": path, "json": json_path, "report_snapshot": report_snapshot, "lines": []}
    lines = [f"- Snapshot: `{report_snapshot}`",
             f"- Measured: {meta.get('built_at')} ({meta.get('seasons')} seasons x seeds {meta.get('seeds')})"]
    if cost.get("mean_seconds_per_season") is not None:
        lines.append(f"- Measured cost: **{cost['mean_seconds_per_season']:.2f} s/season**")
    lines.append(f"- **Long error (P1): {le['pooled']}**")
    nc = le.get("not_comparable") or {}
    if nc.get("n"):
        lines.append(f"- **Excluded from the objective:** {nc['n']} gate(s), {nc.get('units'):g} of "
                     f"{nc.get('total_units'):g} gate-error units")
    lines.append("- **`applied: false`** — nothing was written")
    doc["lines"] = lines
    if snapshot and report_snapshot and os.path.abspath(snapshot) != os.path.abspath(report_snapshot):
        doc["stale"] = True
        doc["lines"] = []
    return doc


def _fidelity_from_md(path, snapshot=None):
    """The markdown's headline lines (the fallback when the measurement JSON is absent). Kept narrow on purpose:
    only the lines that describe the measurement itself, never its prose."""
    try:
        with open(path) as f:
            lines = [line.rstrip() for line in f]
    except OSError:
        return None
    keep = [line for line in lines
            if line.startswith(("- Snapshot:", "- Measured cost:", "- **Long error", "- **`applied: false`**",
                                "- Replay:", "- **Excluded from"))]
    raw = next((line for line in lines if line.startswith("- Snapshot:")), "")
    report_snapshot = raw.split("`")[1] if raw.count("`") >= 2 else None
    doc = {"path": path, "report_snapshot": report_snapshot, "lines": keep}
    if snapshot and report_snapshot and os.path.abspath(snapshot) != os.path.abspath(report_snapshot):
        doc["stale"] = True
        doc["lines"] = []
    return doc if keep else None


def read_fidelity(path, snapshot=None):
    """The headline lines of the measurement report (cost, long error, excluded units, applied) as a quoted block,
    or None when the report is absent (the driver then prints the caveat instead of inventing numbers).

    The measurement JSON beside the markdown is read first, so the numbers are this measurement's structured fields.
    When `snapshot` is given and the report describes a DIFFERENT snapshot, the document comes back with
    `stale=True` and no lines: a Run B report can then never print Run A's figures (U8 N3) — it says so and asks for
    the fresh measurement instead."""
    doc = _fidelity_from_json(path, snapshot)
    if doc is None:
        doc = _fidelity_from_md(path, snapshot)
    return doc


# ---------- run + output ----------

def run(snapshot, seasons=20, budget=60, seeds=(0,), workers=None, targets=None, careers=None,
        include_exit=True, hold_shape=True, proxy="P1", fidelity_report=None, out=DEFAULT_OUT, snapshot_path=None,
        log=None):
    """Search, validate the finalists on every seed, build the per-gate comparison and the report payload.
    Writes the JSON and markdown at `out` (the .md beside it) and returns (result, out, md)."""
    log = log or (lambda *_: None)
    league = pp.resolve_league(snapshot=snapshot)
    targets = targets or pl._load_json(pl.DEFAULT_TARGETS) or {}
    careers = careers if careers is not None else pf.career_targets()
    result = search(league, seasons=seasons, budget=budget, seeds=seeds, workers=workers, targets=targets,
                    careers=careers, include_exit=include_exit, hold_shape=hold_shape, proxy=proxy, log=log)

    log(f"finalists: {', '.join(f['name'] for f in result['finalists'])}")
    t0 = time.perf_counter()
    rows = validate_finalists(
        result["finalists"], result["seeds"],
        lambda tasks: evaluate(tasks, workers=workers, league=league, careers=careers, targets=targets,
                               seasons=seasons, hold_shape=hold_shape, proxy=proxy))
    result["validation_wall_s"] = round(time.perf_counter() - t0, 1)
    result["finalist_rows"] = rows
    result["finalist_replays"] = sum(len(r["per_seed"]) for r in rows)
    result["recommended"] = derive_recommended(result)
    for row in rows:
        log(f"{row['name']}: mean long_error {row['mean_long_error']} / max {row['max_long_error']} — "
            f"{row['verdict']}")

    winner = result["params"]
    t0 = time.perf_counter()
    result["gates"] = gate_comparison(league, seasons, result["search_seed"],
                                      result["start_params"], winner, targets, careers, hold_shape, proxy)
    result["report_wall_s"] = round(time.perf_counter() - t0, 1)
    result["report_replays"] = 2

    result["fidelity"] = read_fidelity(fidelity_report or DEFAULT_FIDELITY, snapshot=snapshot_path)
    result["applied"] = False
    result["warning_s8"] = S8_WARNING
    result["note"] = ("recommendation only: engines/progression.py is not changed; the exit-constant recommendations "
                      "are projection-only (they would change the live calibration projection, never a real "
                      "retirement, plan S9)")
    result["league"] = {"players": len(league["players"]), "rookies": len(league["rookies"]),
                        "calendar_year": league["calendar_year"], "last_year": league["last_year"],
                        "games_sample": league.get("games_sample")}
    result["meta"] = {"built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                      "snapshot": snapshot_path or getattr(snapshot, "name", None),
                      "applied": False, "budget_counts": "candidate evaluations = one replay at the search seed",
                      "batch_semantics": "Jacobi-style batch from one incumbent; not bit-comparable to fit()"}
    result["cost"] = {"search_wall_s": result["search_wall_s"], "validation_wall_s": result["validation_wall_s"],
                      "report_wall_s": result["report_wall_s"],
                      "wall_s": round(result["search_wall_s"] + result["validation_wall_s"]
                                      + result["report_wall_s"], 1),
                      "search_replays": result["evaluations"], "finalist_replays": result["finalist_replays"],
                      "report_replays": result["report_replays"], "workers": result["workers"]}
    out, md = write_fit(result, out)
    return result, out, md


def write_fit(result, out=DEFAULT_OUT):
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        json.dump(result, f, indent=1, default=str)
    md = os.path.splitext(out)[0] + ".md"
    with open(md, "w") as f:
        f.write(format_report(result))
    return out, md


def _fmt(value, digits=4):
    return "-" if value is None else (f"{value:.{digits}f}" if isinstance(value, float) else str(value))


def _params_text(params):
    return ", ".join(f"{k}={v:+g}" if isinstance(v, (int, float)) else f"{k}={v}"
                     for k, v in sorted(params.items())) or "(current constants)"


def _winner_row(result):
    """The validated search-seed winner's finalist row, or None when no move was accepted."""
    return next((row for row in result.get("finalist_rows") or [] if row.get("name") == "winner"), None)


def derive_recommended(result):
    """The constants the report may recommend: the accepted search-seed moves only when the multi-seed rule keeps
    the winner (it beats the incumbent on every validation seed). Otherwise {} — the search-seed winner is
    reported, never recommended (M-4560 F1)."""
    row = _winner_row(result)
    if row is not None and row.get("verdict") == "survives all seeds":
        return {name: value for name, value in (result.get("params") or {}).items()}
    return {}


def _recommended(result):
    """The stored `recommended` when present, else one derived from the finalist rows (an older report's JSON)."""
    value = result.get("recommended")
    return value if isinstance(value, dict) else derive_recommended(result)


def format_report(result):
    lg = result["league"]
    cost = result["cost"]
    b, a = result["components_before"], result["components_after"]
    lines = [
        "# Long-horizon progression fit (recommendation only)", "",
        f"- Snapshot: `{result['meta'].get('snapshot') or '-'}` ({lg['players']} rostered players, "
        f"{lg['rookies']} reference rookies; season-1 inputs from franchise year {lg['last_year']})",
        f"- Replay: {result['seasons']} seasons; search seed {result['search_seed']}, validation seeds "
        f"{', '.join(str(s) for s in result['seeds'])}; league term {'on' if result['hold_shape'] else 'off'}; "
        f"started proxy {result['proxy']}",
        f"- Tunables searched: {len(result['spec'])} "
        f"({'22 progression + 7 exit constants' if result['include_exit'] else '22 progression constants; '
           'exit tunables held'})",
        f"- Budget: {result['budget']} candidate evaluations (one replay at the search seed each); used "
        f"{result['evaluations']}; finalist validation {cost['finalist_replays']} replays; per-gate report "
        f"{cost['report_replays']} replays (itemised, outside the budget)",
        f"- Workers: {result['workers']}; **measured wall {cost['wall_s']:.1f} s** (search "
        f"{cost['search_wall_s']:.1f} s, finalists {cost['validation_wall_s']:.1f} s, report "
        f"{cost['report_wall_s']:.1f} s)",
        f"- **Combined score at the search seed: {result['score_before']:.4f} before -> "
        f"{result['score_after']:.4f} after** "
        "(0.5 x shape_error + 0.5 x long_error; lower is better)",
        "- **`applied: false`** — nothing was written to `engines/progression.py`; this report recommends constants "
        "and applies none.", "",
        f"> **Exit warning (plan S8):** {S8_WARNING}. The shared exit step rescales every hazard so expected exits "
        "equal the reference rookie class size each season, so career-length LEVEL follows the slots/inflow bound "
        "(roster slots / entrants a season, plan R2, thresholds §0.2). The replay's per-slot turnover beside "
        "RPLY's is in the carried measurement report's fidelity table: its lower absolute inflow is its smaller "
        "roster in proportion, not careers running long by construction; the exit constants can only move who "
        "leaves (composition) and the forced retirement ages.", "",
        "**The 7 exit constants are projection-only** (plan S9, Q1): the replay's exits are the calibration "
        "projection's hazards. Applying one to the live engine would change that projection's pool, never a real "
        "retirement — live retirements run through `retirement_policy` with curves and guards the replay lacks. Any "
        "application must carry that label.", ""]
    gs = lg.get("games_sample") or {}
    if gs.get("n"):
        lines += [f"**Role-games sample (MED-2, open):** the starter/backup games means come from only "
                  f"**{gs['n']} players** ({gs['starter']['n']} starters, {gs['backup']['n']} backups with a line in "
                  f"the snapshot's last season, out of {gs['players']} rostered) and they feed **every** season's "
                  f"assigned games, so A1/A6/A7 and the spike rest on this sample. The auditor measured (M-4497) "
                  f"that it moves long_error by about 3% and shrinks Run A's seed-0 gain from 0.044 to 0.012. The "
                  f"games model is unchanged; any gain near that size is not evidence about it.", ""]
    lines += ["## Search semantics (plan §2.6, R11)", "",
        "Jacobi-style coordinate passes: every ±step candidate of a pass is scored from the same incumbent in one "
        "batch, the single best improving move is applied, steps halve on a pass with no improvement. **Batch "
        "scores are therefore not bit-comparable to the sequential `progression_fit.fit()`** (different acceptance "
        "order; the incumbent is scored identically). The acceptance order and every pass's candidates follow.", "",
        "## Scores before and after", "",
        "| component | before | after |", "|---|---|---|",
        f"| combined | {_fmt(b['score'])} | {_fmt(a['score'])} |",
        f"| shape_error | {_fmt(b['shape_error'])} | {_fmt(a['shape_error'])} |",
        f"| long_error | {_fmt(b['long_error'])} | {_fmt(a['long_error'])} |",
        f"| legacy score (reported, not optimised) | {_fmt(b['legacy_score'])} | {_fmt(a['legacy_score'])} |",
        f"| career_error (excluded from the objective) | {_fmt(b['career_error'])} | {_fmt(a['career_error'])} |",
        f"| penalised NOT MEASURED gates | {b['penalised']} | {a['penalised']} |",
        f"| replay exits over the horizon | {b['exits']} | {a['exits']} |", "",
        "## Recommended constants", ""]
    recommended = _recommended(result)
    if recommended:
        lines += ["| constant | engine now | recommended |", "|---|---|---|"]
        lines += [f"| `{name}` | {result['engine_params'].get(name)} | {value} |"
                  for name, value in sorted(recommended.items())]
        exit_moved = sorted(name for name in recommended if name in EXIT_PARAMS)
        if exit_moved:
            lines += ["", f"Exit constants moved: {', '.join(exit_moved)} — projection-only, see the S8/S9 notes "
                          "above."]
    elif result["params"]:
        row = _winner_row(result) or {}
        lines += [f"**No constant recommended** — the search-seed winner is single-seed only "
                  f"(mean combined gain {_fmt(row.get('mean_gain'))}, "
                  f"{row.get('seeds_improved', '-')}/{row.get('seeds', len(result['seeds']))} seeds improved; the "
                  "multi-seed rule, plan §2.7). The incumbent constants stand.", "",
                  "### Search-seed winner (not recommended)", "",
                  "| constant | engine now | search-seed value |", "|---|---|---|"]
        lines += [f"| `{name}` | {result['engine_params'].get(name)} | {value} |"
                  for name, value in sorted(result["params"].items())]
        exit_moved = sorted(name for name in result["params"] if name in EXIT_PARAMS)
        if exit_moved:
            lines += ["", f"Exit constants moved: {', '.join(exit_moved)} — projection-only, see the S8/S9 notes "
                          "above."]
    else:
        lines.append("No change beat the engine's current constants within the budget (the incumbent is the "
                     "recommendation).")
    lines += ["", "## Acceptance order", "",
              "| pass | accepted move | value | score | note |", "|---|---|---|---|---|"]
    for row in result["acceptance"]:
        move = f"`{row['param']}`" if row["param"] else "(none)"
        value = row["value"] if row["value"] is not None else "-"
        lines.append(f"| {row['pass']} | {move} | {value} | {_fmt(row['score'])} | {row['note']} |")
    if not result["acceptance"]:
        lines.append("| - | - | - | - | no pass ran |")
    lines += ["", "## Per-pass candidates (R11)", ""]
    for entry in result["passes"]:
        lines += [f"**Pass {entry['pass']}** from {entry['incumbent']:.4f}: "
                  + (f"accepted `{entry['accepted']['param']}` -> {entry['accepted']['value']}"
                     if entry["accepted"] else "no improvement, steps halved"), "",
                  "| candidate | delta | sign | score | shape | long | exits |", "|---|---|---|---|---|---|---|"]
        for cand in entry["candidates"]:
            lines.append(f"| `{cand['param']}` | {cand['value']} | {cand['sign']:+d} | {cand['score']:.4f} | "
                         f"{_fmt(cand['shape_error'])} | {_fmt(cand['long_error'])} | {cand['exits']} |")
        lines.append("")
    lines += ["## Finalists: multi-seed validation", "",
              "Gain = the incumbent's combined score minus the finalist's, per seed (a positive gain is better); "
              "a finalist that is not better on every seed is **single-seed only** (the P3-02 lesson). "
              "mean long_error is on the long-horizon objective's long half, not a combined-score gain.", "",
              "| finalist | params | " + " | ".join(f"seed {s} combined" for s in result["seeds"])
              + " | mean long_error | max long_error | mean combined gain | seeds improved | verdict |",
              "|---|---|" + "---|" * len(result["seeds"]) + "---|---|---|---|---|"]
    for row in result["finalist_rows"]:
        per = {p["seed"]: p for p in row["per_seed"]}
        cells = " | ".join(f"{per[s]['score']:.4f}" for s in result["seeds"])
        lines.append(f"| {row['name']} | {_params_text(row['params'])} | {cells} | {row['mean_long_error']:.4f} | "
                     f"{row['max_long_error']:.4f} | {_fmt(row['mean_gain'])} | "
                     f"{row.get('seeds_improved', '-')}/{row.get('seeds', len(result['seeds']))} | "
                     f"{row['verdict']} |")
    lines += ["", "Per-seed long_error:", "",
              "| finalist | " + " | ".join(f"seed {s}" for s in result["seeds"]) + " |",
              "|---|" + "---|" * len(result["seeds"])]
    for row in result["finalist_rows"]:
        per = {p["seed"]: p for p in row["per_seed"]}
        lines.append(f"| {row['name']} | " + " | ".join(f"{per[s]['long_error']:.4f}" for s in result["seeds"])
                     + " |")
    lines += ["", "## Per-gate detail: incumbent vs winner (search seed)", "",
              "| gate | n | observed | target | tol | error incumbent | error winner | status incumbent -> winner |",
              "|---|---|---|---|---|---|---|---|"]
    for gate in result.get("gates") or []:
        lines.append(f"| `{gate['gate']}` | {gate['n']} | {gate['observed']} | {gate['target']} | "
                     f"{_fmt(gate['tolerance'], 2)} | {_fmt(gate['error_before'])} | {_fmt(gate['error_after'])} | "
                     f"{gate['status_before']} -> {gate['status_after']} |")
    lines += ["", "The A6 round row and the A6 monotonic row are scored on the WITHOUT-K/P series (replacement "
                  "rookies inherit their source's draft round, so K/P clones of 1–2 players would lift a round's "
                  "share); the measurement report prints both series side by side. A7 rows are NOT COMPARABLE, and a "
                  "SOURCE POOL TOO SMALL row (a cohort cloned from under 5 source players) is excluded too — both "
                  "are outside the objective, with no penalty (U7 HIGH-2/3, U8 N2)."]
    excluded = [g for g in (result.get("gates") or [])
                if g.get("status_before") in (pl.NOT_COMPARABLE, pl.SOURCE_POOL_TOO_SMALL)]
    if excluded:
        lines += ["", f"**Excluded from the objective with no penalty:** {len(excluded)} gate(s) — "
                      + ", ".join(f"`{g['gate']}` ({g['status_before']})" for g in excluded) + "."]
    lines += ["", "## Measurement fidelity carried forward", ""]
    fid = result.get("fidelity")
    if fid and fid.get("stale"):
        lines += [f"The measurement report at `{fid['path']}` describes `{fid.get('report_snapshot')}`, not this "
                  "run's snapshot: its figures are **not carried**, so a new search cannot print an older "
                  "measurement's numbers. Re-run the measurement for this snapshot and point `--fidelity-report` at "
                  "it (U8 N3). The S8/S9 caveats above still apply."]
    elif fid:
        lines += [f"From `{fid['path']}` (the measurement for this snapshot, report-only; not re-run here):", ""]
        lines += [f"> {line}" for line in fid["lines"]]
        lines += ["", "The (B) retirement-policy spike in that report is a like-for-like retirements check (policy "
                       "intents against Madden's own observed retirements per season, RPLY features_* §10), with the "
                       "replay's exits split into release / hazard / forced (the three partition the exits exactly; "
                       "a forced age exit is never also counted as a release). Retirements-only is of the same order "
                       "as the observed level, not a large gap; the ratio is in the carried report. The replay's total "
                       "leaver count is larger because most exits are releases/cuts the policy does not model, so the "
                       "exit hazard's composition is a proxy, projection-only. Its OVR->employability and "
                       "games->health mappings are stated, unverified stand-ins: not a live prediction."]
    else:
        lines.append("Measurement report not found; its fidelity summary (inflow ratio, exit totals) is not "
                     "carried here. The S8 composition/level caveat above still applies.")
    lines += ["", "## Cost and honesty", "",
              f"- Measured wall {cost['wall_s']:.1f} s: search {cost['search_wall_s']:.1f} s "
              f"({cost['search_replays']} replays), finalists {cost['validation_wall_s']:.1f} s "
              f"({cost['finalist_replays']} replays), per-gate report {cost['report_wall_s']:.1f} s "
              f"({cost['report_replays']} replays), {cost['workers']} workers.",
              f"- `applied: false` in the JSON meta; no engine file was written.",
              "- A NOT MEASURED gate (n < 15) is charged a fixed 2.0 in long_error and named in the per-gate table; "
              "the search cannot profit from an unmeasurable gate.",
              "- A NOT COMPARABLE gate (A7 rookie usage) and a SOURCE POOL TOO SMALL gate (a cohort cloned from "
              "fewer than 5 source players) are excluded from long_error with no penalty: the replay gives every "
              "player his role's mean games, so A7's 8+ share is ~1 minus the injury draw and is not the target's "
              "games-with-a-stat-line measure (U7 HIGH-2), and a clone cohort's n overstates its effective sample "
              "(U8 N2).",
              ""]
    return "\n".join(lines)


# ---------- CLI ----------

def _parse_seeds(text):
    try:
        seeds = tuple(int(s) for s in str(text).split(",") if s.strip())
    except ValueError:
        raise argparse.ArgumentTypeError(f"seeds must be comma-separated integers, got {text!r}")
    if not seeds:
        raise argparse.ArgumentTypeError("at least one seed is required")
    return seeds


def reformat(path):
    """Rewrite a stored fit JSON (and its markdown beside it) from its own results: nothing is replayed. The
    `recommended` field is derived under the multi-seed rule, so a report written before M-4560 F1 gets the
    corrected presentation while every stored number stays exactly as it was."""
    with open(path) as f:
        result = json.load(f)
    result["recommended"] = derive_recommended(result)
    out, md = write_fit(result, path)
    return result, out, md


def _print_summary(result, out, md):
    cost = result["cost"]
    print(f"combined {result['score_before']:.4f} -> {result['score_after']:.4f} after {result['evaluations']} "
          f"evaluations on {cost['workers']} workers ({cost['wall_s']:.0f} s wall); "
          f"{len(_recommended(result))} constants recommended -> {out}, {md}")
    for row in result["finalist_rows"]:
        print(f"  {row['name']}: mean long_error {row['mean_long_error']:.4f}, "
              f"max {row['max_long_error']:.4f}, mean combined gain {_fmt(row['mean_gain'])} — {row['verdict']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Long-horizon progression search over LONG_TUNABLES, with multi-seed "
                                             "finalist validation. Recommends constants; never edits the engine.")
    ap.add_argument("snapshot", nargs="?", help="pc_save_reader.mjs output JSON")
    ap.add_argument("--reformat", metavar="FIT_JSON",
                    help="rewrite an existing fit JSON and its markdown from the stored results (no replay)")
    ap.add_argument("--seasons", type=int, default=20)
    ap.add_argument("--budget", type=int, default=60, help="candidate evaluations (one replay at the search seed each)")
    ap.add_argument("--seeds", type=_parse_seeds, default=(0, 1, 2, 3, 4),
                    help="search seed is the first; every seed validates the finalists")
    ap.add_argument("--workers", type=int, default=None, help="default min(16, cpu_count - 2)")
    ap.add_argument("--targets", default=pl.DEFAULT_TARGETS, help="decision_targets.json")
    ap.add_argument("--careers", default=pf.CAREERS_CSV, help="career-totals CSV for the combined score")
    ap.add_argument("--out", default=DEFAULT_OUT, help="fit JSON (the markdown report goes next to it)")
    ap.add_argument("--no-exit-tunables", action="store_true",
                    help="search the 22 progression constants only (proof mode; the default is all 29)")
    ap.add_argument("--no-hold-shape", action="store_true", help="replay without the engine's league-shape term")
    ap.add_argument("--proxy", default="P1", choices=("P1", "P2"), help="started-season proxy for A6")
    ap.add_argument("--fidelity-report", default=DEFAULT_FIDELITY,
                    help="Wave-0 measurement markdown carried into the report when present")
    args = ap.parse_args(argv)
    if args.reformat:
        result, out, md = reformat(args.reformat)
        _print_summary(result, out, md)
        return 0
    if not args.snapshot:
        ap.error("snapshot is required unless --reformat is used")
    with open(args.snapshot) as f:
        snapshot = json.load(f)
    targets = pl._load_json(args.targets)
    if targets is None:
        print(f"targets file missing or unreadable: {args.targets}", file=sys.stderr)
        return 2
    try:
        careers = pf.career_targets(args.careers)
    except OSError as exc:
        print(f"careers file unreadable ({exc}); set --careers", file=sys.stderr)
        return 2
    result, out, md = run(snapshot, seasons=args.seasons, budget=args.budget, seeds=args.seeds,
                          workers=args.workers, targets=targets, careers=careers,
                          include_exit=not args.no_exit_tunables, hold_shape=not args.no_hold_shape,
                          proxy=args.proxy, fidelity_report=args.fidelity_report, out=args.out,
                          snapshot_path=os.path.abspath(args.snapshot),
                          log=lambda m: print(m, file=sys.stderr, flush=True))
    _print_summary(result, out, md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
