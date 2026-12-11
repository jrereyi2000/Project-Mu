"""
Parallel candidate pool for the long-horizon progression search (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.6, U3).

  python3 -m engines.tuning.progression_parallel <snapshot.json> [--seasons 3] [--workers N]
                                                 [--seed 0] [--out data/tuning/progression_parallel_bench.json]

The offline replay (`engines.tuning.progression_fit.replay`) is deterministic for a seed and costs seconds a season
on the full league, so a search over constants is dominated by independent candidate replays. This module evaluates
those replays in parallel and gives the later search driver the batch primitives it needs, without changing what a
replay computes.

**What is parallel and what is not.** One task is one candidate at one seed: `(params dict, seed, seasons)`.
Parallelism is across candidates and seeds only. The seasons inside one replay stay sequential — each season's
roster, exits and rookies feed the next, so replaying them apart would not be the same simulation.

**Fork, workers and the fallback.** `concurrent.futures.ProcessPoolExecutor` is created with an explicit `fork`
context (Python 3.14 no longer defaults to fork on Linux), because the workers inherit the parent's `engines`
modules. If fork is unavailable the pool falls back to `workers=1`, which runs the same task function in-process
with no pool at all; that path is the correctness fallback (plan R7) and is bit-identical to a serial loop by
construction. `workers=None` means `min(16, os.cpu_count() - 2)`, at least 1 — two cores stay free for the parent
and the rest of PC-1 (plan R10).

**Snapshot economics.** The league (`progression_fit.league_from_snapshot`'s result) and the career targets are
passed to the pool's `initializer` and stored in module-level worker globals, so the snapshot is unpickled once per
worker, not once per task. A task is only the patch dict, one seed and the season count. Each result is
`(score, detail, per_season_shapes)` — the score float, the target detail, and a compact per-season shape summary.
Player histories (`retain_players=True`) are never carried through the pool: those stay in the measurement and
finalist paths, where their size would swamp the replay they describe.

**Determinism.** Results are returned in submission order: the futures are held in a list and read back by index,
never in completion order, so a given task list produces the same output at any worker count. Seeds are part of
each task, so worker scheduling cannot change any draw.

**Patch isolation.** `progression_fit.patched()` sets `engines.progression` module globals for a block and restores
them in a `finally`. That is safe because each process has its own module objects: a child can never write the
parent's constants, and two children never share memory. The pool does not rely on that alone — `_evaluate` records
every uppercase `engines.progression` constant before a task, compares it after, and raises if a task left a patch
behind; `evaluate_many` makes the same check around the whole run, so a leak into the parent fails loudly instead of
silently poisoning later candidates. The tests prove the isolation with a deliberately extreme `PERF_WEIGHT`
followed by a default task that must score exactly as it does in a serial run.

**Batch search (Jacobi-style).** `batch_step_candidates(incumbent, spec, ...)` scores every ±step candidate of one
coordinate pass in a single batch — the caller applies the single best improving move afterwards and halves the
steps on a no-improvement pass (`shrink_steps`), reusing `progression_fit`'s `_clamp`, `_typed`, `get_param` and
`TUNABLES` machinery rather than copying it. That acceptance order is deliberately different from `fit()`'s greedy
"first improving move wins, restart the pass" loop, so batch search results are **not** bit-comparable to the
sequential fit; the incumbent itself is scored identically, and the search report must say the semantics changed
(plan §2.6, R11). The long-horizon driver and its exit tunables are a later unit; this module only supplies the
pool and these primitives.

Imports only `progression_fit` and the standard library: no database, no snapshot write, no engine write.
"""
import argparse
import copy
import datetime as dt
import json
import multiprocessing as mp
import os
import time
import warnings
from concurrent.futures import ProcessPoolExecutor

from engines import progression as P
from engines.tuning import progression_fit as pf

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT_DIR = os.path.join(ROOT, "data", "tuning")
DEFAULT_OUT = os.path.join(OUT_DIR, "progression_parallel_bench.json")

DEFAULT_MAX_WORKERS = 16          # the cap; the default also leaves two cores free
SEASON_KEYS = ("season", "shape", "exits", "rookies", "league_term", "star_term")


# ---------- worker state (the initializer's module-level globals) ----------

_WORKER_LEAGUE = None
_WORKER_CAREERS = None
_WORKER_HOLD_SHAPE = True


def _init_worker(league, careers, hold_shape):
    """Pool initializer: unpickle once per worker. Deliberately tiny and pickle-friendly."""
    global _WORKER_LEAGUE, _WORKER_CAREERS, _WORKER_HOLD_SHAPE
    _WORKER_LEAGUE, _WORKER_CAREERS, _WORKER_HOLD_SHAPE = league, careers, hold_shape


def _clear_worker():
    global _WORKER_LEAGUE, _WORKER_CAREERS, _WORKER_HOLD_SHAPE
    _WORKER_LEAGUE, _WORKER_CAREERS, _WORKER_HOLD_SHAPE = None, None, True


# ---------- patch-leak guard ----------

def _engine_constants():
    """A deep copy of every uppercase `engines.progression` constant (the only thing `patched()` may write).
    About 120 names, about 0.1 ms: cheap enough to check on both sides of every task."""
    return {name: copy.deepcopy(value) for name, value in vars(P).items() if name.isupper()}


def _changed_constants(before):
    now = _engine_constants()
    return sorted(name for name, value in before.items() if now.get(name) != value)


def _assert_unchanged(before, where):
    changed = _changed_constants(before)
    if changed:
        raise RuntimeError(f"{where} leaked a patched engines.progression constant: {', '.join(changed)}")
    return changed


# ---------- one evaluation ----------

def _per_season_shapes(history):
    """The small per-season payload the pool returns: season, league shape, exit/rookie counts and the terms."""
    return [{key: season[key] for key in SEASON_KEYS} for season in history["seasons"]]


def _evaluate(league, careers, params, seed, seasons, hold_shape):
    """One replay + score in this process. Returns (score, detail, per_season_shapes); the patch guard runs on both
    sides so a leaked constant fails here (the worker) and, again, in the parent."""
    before = _engine_constants()
    try:
        history = pf.replay(league, seasons, params, seed, hold_shape)
        total, detail = pf.score(history, careers)
        shapes = _per_season_shapes(history)
    finally:
        _assert_unchanged(before, "a replay task")
    return total, detail, shapes


def _run_task(task):
    """Worker entry point: `(params, seed, seasons)` evaluated against the initializer's league and careers."""
    if _WORKER_LEAGUE is None:
        raise RuntimeError("progression_parallel worker was not initialised")
    params, seed, seasons = task
    return _evaluate(_WORKER_LEAGUE, _WORKER_CAREERS, params, seed, seasons, _WORKER_HOLD_SHAPE)


# ---------- inputs and worker count ----------

def resolve_workers(workers=None):
    """`min(16, cpu_count - 2)`, floor 1, when None; otherwise the requested count (>= 1)."""
    if workers is None:
        return max(1, min(DEFAULT_MAX_WORKERS, (os.cpu_count() or 1) - 2))
    workers = int(workers)
    if workers < 1:
        raise ValueError(f"workers must be >= 1, got {workers}")
    return workers


def _fork_context():
    """The fork context, or None when this platform cannot fork (the caller then runs in-process)."""
    try:
        return mp.get_context("fork")
    except ValueError:
        return None


def resolve_league(league=None, snapshot=None):
    """A `league_from_snapshot` result from a league dict, a snapshot dict, or a snapshot path. Passing the league
    object to `evaluate_many` avoids rebuilding it in the parent; the object is what the pool pickles per worker."""
    source = league if league is not None else snapshot
    if source is None:
        raise ValueError("evaluate_many needs a league or a snapshot")
    if isinstance(source, str):
        with open(source) as f:
            source = json.load(f)
    if not isinstance(source, dict):
        raise TypeError(f"expected a league or snapshot dict, got {type(source).__name__}")
    return source if source.get("_league") else pf.league_from_snapshot(source)


def _resolve_careers(careers):
    return careers if careers is not None else pf.career_targets()


# ---------- the pool ----------

def evaluate_many(tasks, workers=None, league=None, snapshot=None, careers=None, hold_shape=True):
    """Evaluate `[(params, seed, seasons), ...]` and return `[(score, detail, per_season_shapes), ...]` in
    **submission order**, whatever order the tasks finish in.

    `workers=1` (or a platform without fork) runs in this process with no pool. Careers default to
    `progression_fit.career_targets()`. `league`/`snapshot` are resolved once and pickled once per worker through the
    initializer; no snapshot or history is ever part of a task or a result.
    """
    tasks = [tuple(task) for task in tasks]
    for task in tasks:
        if len(task) != 3:
            raise ValueError(f"a task is (params, seed, seasons), got {task!r}")
    workers = resolve_workers(workers)
    lg = resolve_league(league, snapshot)
    careers = _resolve_careers(careers)

    before = _engine_constants()
    try:
        context = _fork_context()
        if context is None and workers > 1:
            warnings.warn("fork is unavailable on this platform; evaluate_many falls back to one in-process worker",
                          RuntimeWarning)
        if workers == 1 or context is None:
            # Correctness fallback (plan R7): same function as a worker, no pool, no scheduling, no pickling.
            _init_worker(lg, careers, hold_shape)
            try:
                return [_run_task(task) for task in tasks]
            finally:
                _clear_worker()
        with ProcessPoolExecutor(max_workers=workers, mp_context=context,
                                 initializer=_init_worker, initargs=(lg, careers, hold_shape)) as pool:
            # Submission order, never completion order (plan §2.6): read the futures back by index.
            futures = [pool.submit(_run_task, task) for task in tasks]
            return [future.result() for future in futures]
    finally:
        _assert_unchanged(before, "the parent process")


def evaluate_serial(tasks, league=None, snapshot=None, careers=None, hold_shape=True):
    """The serial reference: the same task function in this process, one task at a time. Used by the tests as the
    equality baseline and by the benchmark to measure the pool against itself."""
    lg = resolve_league(league, snapshot)
    careers = _resolve_careers(careers)
    before = _engine_constants()
    try:
        return [_evaluate(lg, careers, params, seed, seasons, hold_shape)
                for params, seed, seasons in (tuple(task) for task in tasks)]
    finally:
        _assert_unchanged(before, "the serial evaluator")


# ---------- batch search primitives ----------

def normalise_spec(spec):
    """`[(name, step, lo, hi), ...]`, accepting a bare name from `progression_fit.TUNABLES` as `fit()` does."""
    known = {entry[0]: entry for entry in pf.TUNABLES}
    out = []
    for item in spec:
        entry = known[item] if isinstance(item, str) else tuple(item)
        if len(entry) != 4:
            raise ValueError(f"a tunable is (name, step, lo, hi), got {entry!r}")
        out.append(entry)
    return out


def tunable_types(spec):
    """{name: is_integer} from the engine's current value, as `fit()` types its steps."""
    return {name: isinstance(pf.get_param(name), int) and not isinstance(pf.get_param(name), bool)
            for name, *_ in normalise_spec(spec)}


def batch_step_candidates(incumbent, spec, workers=None, league=None, snapshot=None, careers=None,
                          seed=0, seasons=5, hold_shape=True):
    """Score every ±step candidate of one coordinate pass, from the same incumbent, in one batch.

    `incumbent` is the patch dict the pass starts from (it may hold names outside `spec`). `spec` is
    `[(name, step, lo, hi), ...]` or bare `TUNABLES` names. Each candidate is clamped to its bounds with
    `progression_fit._clamp`; a candidate that clamps back onto the incumbent is skipped (as `fit()` skips it), and
    a repeated (name, value) can never be emitted twice. Returns a list of
    `{"param", "sign", "value", "incumbent_value", "score", "detail", "per_season_shapes"}` in spec order, then
    +step before -step — deterministic for a task list, rule-for-rule the same step/bounds machinery as `fit()`.

    The incumbent's own score is not re-evaluated here: the caller scores it once before the first pass and keeps
    the winning candidate's score as the next incumbent's (Jacobi-style batch, plan §2.6/R11). Batch acceptance is
    not bit-comparable to the sequential `fit()`.
    """
    spec = normalise_spec(spec)
    integer = tunable_types(spec)
    engine = {name: pf.get_param(name) for name, *_ in spec}
    current = {name: pf._typed(engine[name], incumbent.get(name, engine[name])) for name in engine}

    records, tasks, seen = [], [], set()
    for name, step, lo, hi in spec:
        for sign in (1, -1):
            value = pf._clamp(current[name] + sign * step, lo, hi, integer[name])
            if value == current[name] or (name, value) in seen:
                continue
            seen.add((name, value))
            records.append({"param": name, "sign": sign, "value": value, "incumbent_value": current[name]})
            tasks.append(({**incumbent, name: value}, seed, seasons))

    results = evaluate_many(tasks, workers, league=league, snapshot=snapshot, careers=careers,
                            hold_shape=hold_shape)
    for record, (total, detail, shapes) in zip(records, results):
        record.update({"score": total, "detail": detail, "per_season_shapes": shapes})
    return records


def best_improvement(candidates, best_score, eps=1e-9):
    """The single best improving candidate below `best_score`, or None. Ties keep submission order, so the same
    batch always accepts the same move (deterministic Jacobi step)."""
    winner = None
    for record in candidates:
        if record["score"] < best_score - eps and (winner is None or record["score"] < winner["score"] - eps):
            winner = record
    return winner


def shrink_steps(spec, steps, integer=None, floor_ratio=16):
    """Halve every step after a pass with no improvement — `fit()`'s rule exactly: an integer step floors at 1, a
    float step never drops below 1/`floor_ratio` of its spec step. Returns (new_steps, shrunk)."""
    spec = normalise_spec(spec)
    if integer is None:
        integer = tunable_types(spec)
    out = dict(steps)
    shrunk = False
    for name, step, *_ in spec:
        current = out[name]
        new = max(1, current // 2) if integer[name] else current / 2
        if new != current and (integer[name] or new >= step / floor_ratio):
            out[name] = new
            shrunk = True
    return out, shrunk


# ---------- benchmark ----------

def _benchmark_candidates():
    """12 candidates: the incumbent plus one ±step move on 11 tunables that reach the replay's shape and exits."""
    incumbent = {}
    names = ["AGE_BAND_OFFSET[0]", "AGE_BAND_OFFSET[1]", "AGE_BAND_OFFSET[2]", "AGE_BAND_OFFSET[3]",
             "AGE_BAND_OFFSET[4]", "AGE_BAND_OFFSET[5]", "PERF_WEIGHT", "UPKEEP_K",
             "BAND_GROWTH_PER_SPREAD[0][1]", "LEAGUE_TERM_WEIGHT[0][1]", "MAX_SEASON_CHANGE"]
    known = {entry[0]: entry for entry in pf.TUNABLES}
    out = [incumbent]
    for name in names:
        _, step, lo, hi = known[name]
        value = pf._clamp(pf.get_param(name) + step, lo, hi, tunable_types([known[name]])[name])
        out.append({name: value})
    return out


def benchmark(snapshot, seasons=3, workers=None, seed=0, out=DEFAULT_OUT):
    """The 12-candidate × `seasons`-season pool benchmark the plan's Wave-1 report prints: wall and core-seconds for
    the serial reference and the pool, speedup, per-candidate overhead, and the equality check."""
    snapshot = os.path.abspath(snapshot)
    with open(snapshot) as f:
        snap = json.load(f)
    league = pf.league_from_snapshot(snap)
    careers = pf.career_targets()
    tasks = [(params, seed, seasons) for params in _benchmark_candidates()]
    workers = resolve_workers(workers)
    workers = min(workers, len(tasks))

    def measure(fn):
        cpu0, wall0 = os.times(), time.perf_counter()
        results = fn(tasks)
        wall = time.perf_counter() - wall0
        cpu1 = os.times()
        core = ((cpu1.user - cpu0.user) + (cpu1.system - cpu0.system)
                + (cpu1.children_user - cpu0.children_user) + (cpu1.children_system - cpu0.children_system))
        return results, wall, core

    serial, serial_wall, serial_core = measure(
        lambda ts: evaluate_serial(ts, league=league, careers=careers))
    parallel, parallel_wall, parallel_core = measure(
        lambda ts: evaluate_many(ts, workers=workers, league=league, careers=careers))
    identical = serial == parallel
    ideal_wall = serial_wall / workers
    report = {
        "meta": {"snapshot": snapshot, "seasons": seasons, "seed": seed, "candidates": len(tasks),
                 "workers": workers, "cpu_count": os.cpu_count(), "loadavg": list(os.getloadavg()),
                 "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")},
        "serial": {"wall_s": round(serial_wall, 3), "core_s": round(serial_core, 3)},
        "parallel": {"wall_s": round(parallel_wall, 3), "core_s": round(parallel_core, 3),
                     "speedup": round(serial_wall / parallel_wall, 3) if parallel_wall else None,
                     "ideal_wall_s": round(ideal_wall, 3)},
        "per_candidate": {"serial_core_s": round(serial_core / len(tasks), 3),
                          "pool_wall_overhead_s": round((parallel_wall - ideal_wall) / len(tasks), 3)},
        "identical": identical,
        "scores": [result[0] for result in parallel],
    }
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        json.dump(report, f, indent=1)
    md = os.path.splitext(out)[0] + ".md"
    with open(md, "w") as f:
        f.write(format_benchmark(report))
    return report, out, md


def format_benchmark(report):
    m, s, p, c = report["meta"], report["serial"], report["parallel"], report["per_candidate"]
    return "\n".join([
        "# Parallel candidate pool benchmark (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.6, U3)", "",
        f"- Snapshot: `{m['snapshot']}` ({m['seasons']} seasons, seed {m['seed']})",
        f"- Candidates: {m['candidates']}; workers: {m['workers']} of {m['cpu_count']} cores; "
        f"load average at start {', '.join(f'{v:.2f}' for v in m['loadavg'])}",
        f"- **Serial: {s['wall_s']:.1f} s wall, {s['core_s']:.1f} core-s**; "
        f"**pool: {p['wall_s']:.1f} s wall, {p['core_s']:.1f} core-s** "
        f"({p['speedup']:.2f}× wall, ideal {p['ideal_wall_s']:.1f} s)",
        f"- Per candidate: {c['serial_core_s']:.1f} core-s serial; pool wall overhead over ideal "
        f"{c['pool_wall_overhead_s']:.2f} s",
        f"- Results identical to serial, in submission order: **{report['identical']}**", "",
        "Scores (submission order): " + ", ".join(f"{v:.4f}" for v in report["scores"]), "",
    ])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fork candidate pool for the long-horizon progression fit: benchmark "
                                                 "the pool against the serial evaluator (recommends nothing).")
    ap.add_argument("snapshot", help="pc_save_reader.mjs output JSON")
    ap.add_argument("--seasons", type=int, default=3)
    ap.add_argument("--workers", type=int, default=None, help="default min(16, cpu_count - 2)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=DEFAULT_OUT, help="benchmark JSON (the markdown report goes next to it)")
    args = ap.parse_args(argv)
    report, out, md = benchmark(args.snapshot, args.seasons, args.workers, args.seed, args.out)
    print(f"serial {report['serial']['wall_s']:.1f}s wall / {report['serial']['core_s']:.1f} core-s; "
          f"pool {report['parallel']['wall_s']:.1f}s wall / {report['parallel']['core_s']:.1f} core-s on "
          f"{report['meta']['workers']} workers ({report['parallel']['speedup']:.2f}x); identical "
          f"{report['identical']} -> {out}, {md}")
    return 0 if report["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
