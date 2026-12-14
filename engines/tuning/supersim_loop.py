"""
Supersim tuning loop (docs/done/MADDEN_PILOT_AND_TUNING_PLAN.md §2.4, R4, R6).

  python3 -m engines.tuning.supersim_loop --run <name> --space <space.json> [--max-iters 20] [--from CAREER-MU2026]
                                          [--to regular-season-end] [--repeats 1] [--targets PATH]
                                          [--direct-exe PATH] [--launch-task NAME | --no-launch-task] [--dry-run]
                                          [--rotation]

Tunes Madden's own supersim data (ebx under football/attribsys/data/supersim_*, S5) with tuning mods: one asset field
at a time, each iteration a mod, a simulated season on a fresh clone of the baseline save, and a score against the
real-NFL targets (engines/tuning/compare.py). Lower scores are better.

The search space is a JSON file, its values read from the **applied** pack (docs/reference/P4_04_SABOS_VALUES.md),
not from `MmcHarness ebx-dump` (which reads the game's own `Data` folder):
  {"fields": [{"asset": "football/attribsys/data/supersim_...", "path": "<field path from ebx-dump>",
               "start": <the game's current value>, "step": <first step>, "min": <lo>, "max": <hi>}, ...],
   "base_ops": [{"asset": "<one of the fields' assets>", "path": "<field>", "value": <the applied value>}, ...]}

`base_ops` are fixed, never searched. mod_builder sets a field from the game's own `Data`, and a mod that writes one
field of an asset replaces the whole asset, so every scalar field the installed pack changes in an asset the
search touches must ride along, or the first iteration silently reverts it to vanilla (P4-04 F1).

iteration(run_dir, change) runs one iteration, every Madden-touching step through a CLI (subprocess; `runner`
replaces subprocess.run in tests):
  1. state.json + change -> data/mod_builds/<slug>/recipe.json: one `ebx-set` op per base_op at its fixed value,
     then one per field at its current value (the baseline sets every field to its start value; the P4-04 space
     gives 81 fixed + 8 tuned = 89 ops), slug mu_tune_<run>, title "Mu Tune <run>", `tuning: {"iter": N}` and the
     version stamp `iter<N>-<sha8 of the ops>` (tools/mod_builder/version.py)
  2. python3 -m tools.mod_builder build <slug>; python3 -m tools.mod_builder install <slug> --pack "Mu Tune"
  3. per repeat (R6: average 2-3 seasons when one is too noisy):
       **a fresh apply (M-2489 F2):** on the MMC route the loop clears the install's `datapath` and
       `datapath.old`, then `ModData/<pack>` (MMC skips the copy when either record already names the pack —
       `b20790bd`; MMC v1.1.0.7's live record is `datapath`, M-3001), so each
       iteration's launch really copies this build; the entry's `fresh_apply` says what was removed, and what
       `datapath`/`datapath.old` was kept because it named another pack. The clear deletes the loop's own pack and nothing
       else — any other name, `Mu Base` (production) and `Mu Test` (PC-2's) above all, is refused — and it refuses
       while `Madden27.exe` or `MMCModManager.exe` is running, or while the probe cannot tell (UNKNOWN is a
       refusal), because an open MMC can be mid-copy into that tree (M-2511). The direct route applies nothing, so
       its tree is left alone.
       python3 -m tools.madden_pilot clone-save --from <base> --to CAREER-TUNE-<run>   (a fresh week-1 copy)
       python3 -m tools.madden_pilot launch --pack "Mu Tune" [--direct-exe <PATH>] --run-dir <iter dir>/launch_<r>
       **the launch route (JR 2026-11-29, M-3052/M-3055):** every launch is started through the elevated
       scheduled task `Mu Madden Research Launch` (exported as `MU_LAUNCH_TASK`), the route M-3036
       measured 7/7 modded against `cmd-start`'s 4/5 vanilla. `--launch-task NAME` names another task,
       an inherited `MU_LAUNCH_TASK` is honoured, `--no-launch-task` (or `--launch-task ""`) keeps the
       plain cmd-start route, and PC-2 uses a task only when one is named. The resolved name rides
       `config.json` and each scored/void `log.jsonl` entry as `launch_task`.
       **repeats are pinned (JR 2026-11-29):** every repeat `>= 1` must report `already_running: true`
       and, when both receipts carry a readable process, the same PID/start time as repeat 0; a repeat
       that started a new game is a mid-iteration crash/relaunch and voids the iteration.
       **the launch gate (audit-cp M-2986 HIGH-1/HIGH-2, JR 2026-11-29, extended by M-3037):** the repeat's own
       `result.json` must prove **both** that the pack was applied and that the game read and showed it.
       `applied_verified: true`; on the MMC route `data_path_verified: true` too — the running game's data path
       is this pack's, from whichever source the receipt names (`data_path_source`: `command_line` when the
       command line carries `-dataPath`, or `datapath_old` on the PC-1 route, where the game **consumed**
       MMC's `<install>\\datapath` by renaming it — a still-present `datapath` is the vanilla shape and reads
       `False`, audit-cp M-3037); and `landing_screen: "modded"` — `FRANCHISE_LANDING`, `FRANCHISE_LIST` or a
       hub, never the vanilla `MAIN_MENU`/`MAIN_MENU_RAIL` (M-3036's four retracted runs all landed there).
       A `False`/`None` proof is a **void**: `log.jsonl` gets `score: null`, `scores: []`, `accepted: false`,
       `applied_ok: false`, `data_path_verified`, `data_path_actual`, `launch_start`, `landing_screen` and
       `void`, no season is simmed, and the run stops with a `StepFailed`. `launch` exits 0 even on an
       unverified apply, so the receipt — not the exit code — is what the loop reads. `--direct-exe` is exempt
       from the data-path check only (it starts the exe itself with no arguments and proves the pack with
       `datapath.old` before the start); the landing signal is required on both routes.
       **the freshness gate (M-2433/M-2434/M-2435, D41):** the applied tree's own `ModData/Mu Tune/Data/mods.json`
       (MMC's receipt, `file_name` + `version` per mod) must list the tuning mod at this iteration's stamp, or the
       iteration is **void**: it is logged with `void`, `version` and `applied_version` and no score, and no season
       is simmed. A missing or unreadable receipt is a void too, never a pass.
       **the completeness gate (M-3124 HIGH-2, M-3127):** after `sim-season` and the save reader, the snapshot's
       regular season must be complete — the schedule lists `REGULAR_SEASON_GAMES` (272) and every one of them is
       finished (`compare.FINISHED`) — or the repeat is **void**: `log.jsonl` gets `score: null`, `void` and
       `season_games {played, expected}`, and the run stops with a `StepFailed`. The pilot's own `status: ok` is
       not evidence: repeat 2 of `d48-rb-route-probe` reported `ok` / `POSTSEASON` / `weeks_simmed 10` on a save
       still at week 13 with 193 of 272 games played, and its 0.207 was averaged in as a season.
       python3 -m tools.madden_pilot sim-season --save CAREER-TUNE-<run> --to <to> --auto
                                --run-dir <iter dir>/pilot_<r>
       node pipeline/save_reader/pc_save_reader.mjs <saves>/CAREER-TUNE-<run> --out <iter dir>/snapshot_<r>.json
       engines.tuning.compare: season_from_snapshot + compare against the targets
  4. appends {iter, change, values, score, scores, worst, accepted, launch_route, version, applied_ok, ...} to
     data/tuning/runs/<run>/log.jsonl and writes state.json (the best values so far, and the route its latest
     iteration was launched on)

  `--direct-exe PATH` (D41, off by default) is passed to the `launch` step only, as the pilot's own opt-in direct route
  (it starts Madden27.exe itself after the applied pack is verified, with no EALauncher/RTP hand-off). Every log entry
  records which route produced the iteration — `launch_route` is "direct-exe" or "mmc" — so a score can say which route
  it came from. `sim-season` takes no route flag: it is a drive job that needs Madden already running (jobs.py:4504,
  `launching=False`) and refuses otherwise, so it reuses the process `launch` started.

  Each iteration also closes Madden before it builds: `launch` deliberately does not restart a running Madden, and
  a process keeps the pack it started with, so without that the whole loop would score iteration 0's mod every
  time (found before the first live run, P4-06, 2026-11-13). The close is `kill --name Madden27.exe --graceful`
  (taskkill without /F) and falls back to the hard kill if the game refuses or is still there after 90 s; the
  iteration's log entry records which one it was, and how long it waited. `sim-season` quits the franchise to
  CURRENT FRANCHISES with the autosave already copied to the named save, so nothing is mid-write at that point.

  Each *attempt* at an iteration gets its own directory: `iter_000`, then `iter_000-2` on a retry. A failed
  iteration appends nothing to `log.jsonl`, so keying the directory on the log alone gave the retry the failed
  attempt's `pilot_<r>` — and `--auto` refuses a run dir that already holds steps (M-1349 MED-5), so the retry
  died on its own evidence (U3 MED-D). The suffix says nothing about the outcome; the log does.

next_change(log, fields) picks the next change from the log alone:
  - one field at a time, in the space's order; the first try on a field goes up by its step;
  - a try that lowers the best score by at least the noise gate is kept and counts as a gain, and the next try
    goes on in the same direction. The gate is max(GAIN = 2% of the best score, NOISE_FLOOR = 0.03): P4-05
    measured two clean baseline seasons 15% apart (σ ≈ 0.02 a season, SE ≈ 0.013 for a 3-season mean), so a drop
    under 0.03 is the noise moving rather than the tuning (docs/reference/P4_05_NOISE_FLOOR.md §5);
  - a try that is worse than the best (an overshoot) is undone: the step halves and the direction turns round;
    a try that is better but clears no gate is kept, without counting as a gain;
  - after FIELD_TRIES tries without a gain on a field, the next field;
  - stop (None) after STOP_TRIES (3) tries in a row without a gain, or when every field's step is under its
    min_step (step / 16 by default).
run() refuses to start unless `MmcHarness.exe info` says ebx_readable: true (the Madden 27 key must be entered once
in MMC Editor; MOD_BUILDING.md §3), then runs the baseline (if the log is empty) and iterations until the stop rule,
--max-iters, or a STOP file in the run folder (JR says stop).
--dry-run writes the recipe the next iteration would build, base_ops included, and reports its op counts; it touches
no game, save or harness.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time


# JR's ruling (2026-11-29, M-3052/M-3055): tuning launches on PC-1 through the elevated task M-3036 measured 7/7
# modded, because the default `cmd /c start MMCModManager -launch` route was 4/5 vanilla. The loop sets
# `MU_LAUNCH_TASK` for its own `launch` step, so the pilot's task route does the start. An explicit
# `--launch-task` or an inherited `MU_LAUNCH_TASK` still wins, `--no-launch-task` (or `--launch-task ""`)
# turns it off, and PC-2 (which has no such task) only uses one when it is named.
DEFAULT_LAUNCH_TASK = "Mu Madden Research Launch"
LAUNCH_TASK_ENV = "MU_LAUNCH_TASK"
BOX_ENV = "MU_BOX"
PC2_MACHINES = ("pc2",)

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
RUNS_DIR = os.path.join(ROOT, "data", "tuning", "runs")
PACK = "Mu Tune"
# MMC's own records of the pack the game reads, beside the exe: MMC v1.1.0.7 + EA AntiCheat writes the live
# `datapath` (live PC-1 read, M-3001) and older MMC wrote `datapath.old`; a fresh apply clears both.
DATAPATH_FILE = "datapath"
DATAPATH_OLD = "datapath.old"
# The two processes a fresh apply must not race (M-2511): a running Madden holds the pack it launched with, and an
# open MMC can be mid-copy into `ModData/<pack>` or write the tree back after the clear. The clear refuses while
# either is up, and while it cannot tell (UNKNOWN is a refusal, never a pass).
BLOCKING_PROCESSES = ("Madden27.exe", "MMCModManager.exe")
# pytest sets this for every test phase (`tools/madden_pilot/win.py` reads the same one): the default ModData root
# is the live game install, so a test that has not passed `moddata=` is refused rather than pointed at it (NEW-3).
UNDER_TEST_ENV = "PYTEST_CURRENT_TEST"
BASE_SAVE = "CAREER-MU2026"
TUNE_PREFIX = "CAREER-TUNE-"
DEFAULT_TO = "regular-season-end"
SAVES_DIR = os.environ.get("MADDEN_SAVES_DIR", "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves")
READER = os.path.join(ROOT, "pipeline", "save_reader", "pc_save_reader.mjs")
GAIN = 0.02
# P4-05: two baseline seasons of the same base scored 0.213 and 0.245, so σ ≈ 0.02 a season and a 3-season mean
# has SE ≈ 0.013. A drop under this floor is the noise moving, not the tuning, and the 2% rule alone is 5×
# smaller than σ (it would need ≈114 seasons an arm to detect). Keep the value on a smaller drop, never the gain.
NOISE_FLOOR = 0.03
STOP_TRIES = 3
FIELD_TRIES = 2
MIN_STEP_FRAC = 1 / 16
# Madden 27's 17-game, 32-team regular season is 272 games (32 × 17 / 2). A repeat is scored only on a season
# whose schedule holds that many and every one of them is finished: `d48-rb-route-probe` repeat 2 was scored at
# week 13 (193 of 272 games, `weeks_simmed 10`) and averaged in as if it were a season (M-3124 HIGH-2, M-3127).
REGULAR_SEASON_GAMES = 272
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
FORCE_WAIT_S = 30                 # seconds the force kill gets to take effect, after the graceful wait


class Refused(RuntimeError):
    """The loop won't start (ebx not readable, bad run name, base save or space, a recipe that won't validate)."""


class StepFailed(RuntimeError):
    """A CLI step of an iteration failed."""


# ---------- the search ----------

def _key(f):
    return f"{f['asset']}::{f['path']}"


def _clamp(f, v):
    lo, hi = f.get("min"), f.get("max")
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return round(v, 6)


def _is_gain(score, best):
    """True when the drop from `best` clears the noise gate: max(GAIN of the best score, NOISE_FLOOR).

    The relative 2% rule is 5× smaller than the single-season noise and the absolute 0.03 floor is what P4-05
    measured; the larger of the two applies (at the ~0.2 baseline they are 0.004 and 0.03)."""
    if score is None or best is None:
        return False
    return score <= best - max(best * GAIN, NOISE_FLOOR)


def search_state(log, fields):
    """Replays the log into the search state: {values, best, field, step, direction, stall, field_tries, done}."""
    values = {_key(f): f["start"] for f in fields}
    steps = {_key(f): f["step"] for f in fields}
    dirs = {_key(f): 1 for f in fields}
    st = {"values": values, "steps": steps, "dirs": dirs, "best": None, "field": 0, "stall": 0, "field_tries": 0}
    for entry in log:
        if entry.get("void"):
            # A void iteration (the freshness gate, M-2433–M-2435) scored nothing: it is not a try at these
            # values, so it must not count toward the stop rule (M-2489 F1). Counting it ended a search with the
            # convergence message — "no 2% gain over the last 3 tries" — on a box that never applied the pack.
            # Each void already stops its own run (`StepFailed`), so no cap is needed here.
            continue
        s = entry.get("score")
        ch = entry.get("change")
        if ch is None:                      # the baseline
            if s is not None:
                st["best"] = s
            continue
        k = ch["key"]
        best = st["best"]
        if s is None or best is None:
            st["stall"] += 1
            continue
        if _is_gain(s, best):               # a real gain: keep, same direction
            values[k] = ch["value"]
            st["best"], st["stall"], st["field_tries"] = s, 0, 0
        else:
            if s < best:                    # better by under the noise gate: keep the value, no gain counted
                values[k] = ch["value"]
                st["best"] = s
            else:                           # overshoot: undo, halve, turn round
                steps[k] /= 2
                dirs[k] = -dirs[k]
            st["stall"] += 1
            st["field_tries"] += 1
            if st["field_tries"] >= FIELD_TRIES:
                st["field"] = (st["field"] + 1) % len(fields)
                st["field_tries"] = 0
    return st


def next_change(log, fields):
    """The next change {key, asset, path, value, old, step, direction}, or None when the stop rule holds."""
    if not fields:
        return None
    st = search_state(log, fields)
    if st["best"] is None:
        # Only a baseline that was actually scored counts: a void baseline (the freshness gate, M-2433–M-2435)
        # is on disk with score None and must be run again, not read as "the baseline is done".
        return None if any(e.get("change") is None and e.get("score") is not None for e in log) else {"baseline": True}
    if st["stall"] >= STOP_TRIES:
        return None
    for i in range(len(fields)):
        f = fields[(st["field"] + i) % len(fields)]
        k = _key(f)
        min_step = f.get("min_step", f["step"] * MIN_STEP_FRAC)
        step = st["steps"][k]
        if step < min_step:
            continue
        old = st["values"][k]
        value = _clamp(f, old + st["dirs"][k] * step)
        if value == old:                    # at a bound: try the other way once
            value = _clamp(f, old - st["dirs"][k] * step)
            if value == old:
                continue
        return {"key": k, "asset": f["asset"], "path": f["path"], "value": value, "old": old, "step": step,
                "direction": 1 if value > old else -1}
    return None


# ---------- one iteration ----------

def _run_cmd(runner, cmd, step, cwd=ROOT, env=None):
    # `env` is passed only when the caller needs an override: the test doubles are `(cmd, cwd=…,
    # capture_output=…, text=…)` functions, and an unexpected keyword would break every one of them.
    kwargs = {"cwd": cwd, "capture_output": True, "text": True}
    if env is not None:
        kwargs["env"] = env
    proc = runner(cmd, **kwargs)
    if proc.returncode != 0:
        tail = ((proc.stdout or "") + (proc.stderr or ""))[-1500:]
        raise StepFailed(f"{step} failed (exit {proc.returncode}): {' '.join(map(str, cmd))}\n{tail}")
    return proc


def _machine_name():
    """This box's pilot name, through the pilot's own resolver (`MU_PILOT_MACHINE`, else the host)."""
    from tools.madden_pilot import win       # lazy: only a live launch route needs a machine name
    return win.machine_name()


def resolve_launch_task(launch_task=None, *, route="mmc", env=None, machine=None, under_test=None):
    """The `MU_LAUNCH_TASK` name this iteration's launch should use, or None for the plain route.

    JR's ruling (2026-11-29, M-3052/M-3055): tuning launches via the elevated scheduled task. The
    order is

    1. an explicit `launch_task`: a name is used, and `""` (`--no-launch-task`) disables the task;
    2. an inherited `MU_LAUNCH_TASK`, when the environment names the key at all (an empty value
       disables, the same convention the pilot's own task route uses);
    3. `DEFAULT_LAUNCH_TASK` on a box that is not PC-2 and not running under pytest, so the live
       tuning loop gets the 7/7-modded route by default while PC-2 (which has no such task) and
       every test that did not opt in keep launching exactly as they did.

    The `--direct-exe` route starts the game's own exe and never asks the pilot for a task, so it
    resolves to None. A box is PC-2 when either its pilot name (`MU_PILOT_MACHINE`/the host, through
    `_machine_name`) or `MU_BOX` says so (audit-cp M-3067 LOW: a PC-2 shell that never set
    `MU_PILOT_MACHINE` used to get PC-1's task and fail closed). `env`, `machine` and `under_test`
    are injectable for the tests."""
    if route == "direct-exe":
        return None
    env = os.environ if env is None else env
    if launch_task is not None:
        return str(launch_task).strip() or None
    if LAUNCH_TASK_ENV in env:
        return str(env.get(LAUNCH_TASK_ENV) or "").strip() or None
    if under_test is None:
        under_test = bool(os.environ.get(UNDER_TEST_ENV))
    if under_test:
        return None
    if str(env.get(BOX_ENV) or "").strip().casefold() in PC2_MACHINES:
        return None
    machine = _machine_name() if machine is None else machine
    if str(machine or "").strip().casefold() in PC2_MACHINES:
        return None
    return DEFAULT_LAUNCH_TASK


def _launch_env(task, environ=None):
    """The environment override for one `launch` step, or None when the inherited one already agrees.

    A resolved task is exported as `MU_LAUNCH_TASK` so the pilot's `task_launch_command` reads it and
    starts the elevated task; a resolved None removes an inherited value, so `--no-launch-task`
    really is the plain `cmd-start` route even when the operator's shell exports one."""
    environ = os.environ if environ is None else environ
    inherited = environ.get(LAUNCH_TASK_ENV)
    current = (str(inherited).strip() or None) if inherited is not None else None
    if current == task:
        return None
    env = dict(environ)
    if task is None:
        env.pop(LAUNCH_TASK_ENV, None)
    else:
        env[LAUNCH_TASK_ENV] = task
    return env


def read_launch_receipt(it_dir, r):
    """The `result.json` the pilot's `launch` wrote for repeat `r`, or None when it is missing/unreadable.

    Each repeat launches into its own `--run-dir <iter dir>/launch_<r>`, so the receipt that proves
    what was applied and which `-dataPath` the game got is on disk beside the pilot's frames instead
    of being a stdout blob nobody kept (audit-cp M-2986 HIGH-1: `_run_cmd` checks only the exit code,
    and `launch` exits 0 on `applied_verified: false`). `jobs.launch` writes `result.json` on an ok,
    refused or stopped run, so a missing one means the process died before it could report."""
    path = os.path.join(it_dir, f"launch_{r}", "result.json")
    try:
        with open(path) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _launch_route_note(receipt):
    """The `launch_start` route as a void-message tail, or '' when the receipt did not record one.

    audit-cp M-3037: M-3036 measured `schtasks /run` on the elevated `Mu Madden Launch …` task 7/7
    modded against `cmd.exe /c start MMCModManager -launch` 4/5 vanilla, so a void says which start
    produced it and, for `cmd-start`, points at the task route that loaded the pack every time."""
    start = (receipt or {}).get("launch_start") if isinstance(receipt, dict) else None
    if not start:
        return ""
    if str(start).startswith("task:"):
        return (f" (launch route: {start} — the elevated scheduled task, the route M-3036 measured "
                f"7/7 modded)")
    if start == "cmd-start":
        return (" (launch route: cmd-start — `cmd /c start MMCModManager -launch`; M-3036 measured "
                "this route 4/5 vanilla, while `MU_LAUNCH_TASK`'s elevated scheduled task loaded "
                "the mods 7/7)")
    if start == "seat-agent":
        return " (launch route: seat-agent — the start was handed to the Seat 2 bridge)"
    if start == "direct-exe":
        return " (launch route: direct-exe — the game's own exe was started)"
    if start == "already-running":
        return (" (launch route: already-running — this run started nothing, so the receipt "
                "describes the game that was already up)")
    return f" (launch route: {start})"


def launch_gate(receipt, route):
    """`(ok, why)` for one repeat's launch receipt under JR's tuning rule (2026-11-29, M-2986/M-2989,
    extended by audit-cp M-3037).

    A tuning iteration is scored only on a launch it can prove, and it needs **both** proofs:

    * **The pack was applied.** `applied_verified is True` (MMC's applied tree is this build —
      `jobs.applied_receipt`). `False` — a vanilla or wrong-pack start, or a pack whose
      `Mu_FranchiseOnly*` mod did not reach the UI (the launch itself fails it, M-3036) — and
      `None` void the iteration: unproven is not applied, and a scored season on an unknown data
      path is exactly the swing M-2986 records.
    * **The game read it.** On the **mmc** route `data_path_verified is True`: the running game's
      own data path is this pack's, from `-dataPath` on its command line (PC-2) or, on the PC-1
      route where the command line carries none, from the **consumed** `<install>\\datapath.old`
      (`data_path_source: datapath_old`). A still-present `<install>\\datapath` is
      `data_path_verified: false` — MMC wrote it and `Madden27.exe` never renamed it, so the game
      did not consume the pack (audit-cp M-3037). `None` (an unreadable CommandLine) voids too.
    * **The UI loaded it.** `landing_screen` must be `"modded"` (`FRANCHISE_LANDING`,
      `FRANCHISE_LIST` or a hub). `MAIN_MENU` / `MAIN_MENU_RAIL` is the vanilla rail, and M-3036's
      four retracted runs all landed there with the Franchise mod enabled, so it voids; `"other"`,
      `None` or a missing field is unproven and voids as well. This applies on both routes: a
      direct-exe start that lands vanilla did not load the pack either. It applies to an
      `already-running` receipt too — the screen recorded is the one that game is already on — and
      to a `mmc-reused` basis: those launches are not exempt, and the void names the route so an
      operator can tell an already-up vanilla game from this run's own start (audit-cp M-3048).
      The data-path freshness exemption for `mmc-reused` is unchanged (the relaxed record must still
      name the pack, and a live `datapath` still fails): it is the receipt's own `basis` rule from
      M-3002/M-3037, not a landing rule.
      **The modded landing is required for every pack this loop launches, not only one with a
      `Mu_FranchiseOnly*` mod** (audit-cp M-3052 LOW-2): `launch` itself fails the apply on a vanilla
      landing only when that mod is enabled, but a tuning pack is expected to change the UI landing,
      and a vanilla landing means the pack did not reach it. A future `Mu Tune` without that mod
      still has to launch on the task route and land modded; do not read the narrower `launch` rule
      as an exemption here.

    The `--direct-exe` route (D41) is exempt from the **data-path** check only: it starts
    `Madden27.exe` itself with no arguments and proves the pack with `direct_state`/`datapath.old`
    before the start, so its `data_path_verified`/`data_path_actual` are recorded, not required.

    A missing or unreadable receipt proves nothing on either route and is a void too. Every void
    names the `launch_start` route the receipt recorded (M-3036's 7/7 task vs 4/5 cmd-start split)."""
    if not isinstance(receipt, dict):
        return False, ("the launch receipt is unreadable or missing (no result.json for this repeat), "
                       "so neither the applied pack nor the game's data path is proven")
    applied = receipt.get("applied") if isinstance(receipt.get("applied"), dict) else {}
    if receipt.get("applied_verified") is not True:
        why = (applied.get("reason") or applied.get("why") or receipt.get("why")
               or "the receipt gives no reason")
        # LOW-1 (audit-cp M-3052): on PC-1 a vanilla cmd-start launch folds both a False data path
        # and a vanilla landing into `applied_verified: False`, so the common void takes THIS branch
        # — it must name the route too, or the "use MU_LAUNCH_TASK" hint never appears where it is
        # most needed.
        return False, f"applied_verified={receipt.get('applied_verified')!r}: {why}" + \
            _launch_route_note(receipt)
    verified = None
    if route != "direct-exe":
        verified = receipt.get("data_path_verified")
        if verified is not True:
            expected = receipt.get("data_path_expected") or f"ModData\\{PACK}"
            source = receipt.get("data_path_source")
            if verified is None:
                why = (f'data_path_verified=None: CommandLine unreadable (EA anti-cheat, a protected '
                       f'process, or the Get-Process fallback), so the game\'s data path is unproven '
                       f'and neither -dataPath nor the consumed datapath record shows "{expected}"')
            elif source == "datapath_file":
                why = (f'data_path_verified={verified!r}: the datapath file beside the exe '
                       f'({receipt.get("data_path_actual") or "naming no pack"}) was written by MMC '
                       f'but never consumed — Madden27.exe did not rename it to datapath.old — so '
                       f'the expected "{expected}" was not read')
            elif source == "datapath_old":
                why = (f'data_path_verified={verified!r}: the consumed datapath.old record named '
                       f'"{receipt.get("data_path_actual")}", not the expected "{expected}"')
            elif receipt.get("data_path_actual") is None:
                why = (f'data_path_verified={verified!r}: Madden27.exe was started with no -dataPath '
                       f'and no datapath file was consumed (absent) to stand in for the expected '
                       f'"{expected}"')
            else:
                why = (f'data_path_verified={verified!r}: Madden27.exe was started with -dataPath '
                       f'"{receipt.get("data_path_actual")}", not the expected "{expected}"')
            return False, why + _launch_route_note(receipt)
    landing = receipt.get("landing_screen")
    if landing != "modded":
        screen = receipt.get("landing_screen_name") or "an unrecorded screen"
        if landing == "vanilla":
            why = (f'landing_screen="vanilla": the launch landed on {screen}, the vanilla main '
                   f'menu, not FRANCHISE_LANDING — the pack did not load into the UI (M-3036)')
        else:
            why = (f'landing_screen={landing!r} ({screen}): the launch did not prove a modded '
                   f'landing (FRANCHISE_LANDING, FRANCHISE_LIST or a hub), so the pack loading '
                   f'into the UI is unproven')
        return False, why + _launch_route_note(receipt)
    return True, None


def _void_entry(*, n, change, values, st, recipe, save, route, closed, version, fresh, t0, direct_exe,
                why, receipt=None, applied_version=None, applied_ok=False):
    """The `log.jsonl` entry for an iteration that scored nothing — a launch or freshness void.

    It carries what the launch receipt proved, so a void can be attributed without re-reading the
    repeat's `result.json`: the data path (`data_path_verified`/`data_path_actual`), how the game
    was started (`launch_start`, audit-cp M-3037) and the landing signal
    (`landing_screen`/`landing_screen_name`)."""
    entry = {"iter": n, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "change": None if not change or change.get("baseline") else change,
             "values": values, "score": None, "scores": [], "best_before": st["best"], "gain": None,
             "accepted": False, "worst": [], "recipe": recipe, "save": save, "launch_route": route,
             "close": closed, "version": version, "applied_ok": applied_ok,
             "applied_version": applied_version,
             "data_path_verified": (receipt or {}).get("data_path_verified"),
             "data_path_actual": (receipt or {}).get("data_path_actual"),
             "launch_start": (receipt or {}).get("launch_start"),
             "landing_screen": (receipt or {}).get("landing_screen"),
             "landing_screen_name": (receipt or {}).get("landing_screen_name"),
             "fresh_apply": fresh, "void": why, "minutes": round((time.time() - t0) / 60, 1)}
    if direct_exe:
        entry["direct_exe"] = str(direct_exe)
    return entry


def fresh_iter_dir(run_dir, n):
    """`iter_000`, else `iter_000-2`, `iter_000-3`…: one directory per attempt at iteration `n`.

    U3 MED-D: a failed iteration appends nothing to `log.jsonl`, so naming the directory from the
    log alone handed the retry the failed attempt's own directory — and `pilot_<r>` inside it —
    which MED-5's `--auto` now refuses on its steps. The test is "does the directory exist", not
    the pilot's own occupancy rule, because a failed attempt leaves its evidence one level down
    (`pilot_0/steps/`), where a check of `iter_NNN` itself would not see it. A first attempt keeps
    the plain name, the same convention as `season_loop.fresh_run_dir`'s `week_01-2`."""
    base = os.path.join(run_dir, f"iter_{n:03d}")
    out, k = base, 1
    while os.path.exists(out):
        k += 1
        out = f"{base}-{k}"
    return out


def _handback_note(run_dir):
    """One parenthetical naming a hand-back's screen, reason and screenshot, else ''.

    A stepped `--auto` sim writes `result.json` with `status: "handback"` (and the same stop as
    `handback.json`) and exits 2 when it stops at a screen it will not press through
    (PILOT_STEP_ADVANCE_PLAN §8 D4=A), so the iteration says where it stopped instead of only
    the exit code."""
    if not run_dir:
        return ""
    try:
        with open(os.path.join(str(run_dir), "handback.json")) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    parts = [f"screen={data.get('screen')}", f"reason={data.get('reason')}"]
    if data.get("screenshot"):
        parts.append(f"screenshot={data['screenshot']}")
    return f" (pilot handback: {', '.join(str(p) for p in parts)})"


def slug_for(run):
    return "mu_tune_" + re.sub(r"[^a-z0-9]+", "_", run.lower()).strip("_")


def _builds_root():
    from tools.mod_builder import builds_dir       # lazy: tools/ isn't needed to import this module
    return builds_dir()


def _recipe_ops(values, fields, base_ops):
    """The recipe's ops: the fixed base_ops first, then one per tuned field. Raises Refused on a malformed base op."""
    ops = []
    for i, op in enumerate(base_ops or []):
        missing = [k for k in ("asset", "path", "value") if k not in op]
        if missing:
            raise Refused(f"base_ops[{i}] is missing {', '.join(missing)}: {op!r}")
        ops.append({"op": "ebx-set", "asset": op["asset"], "path": op["path"], "value": op["value"]})
    ops += [{"op": "ebx-set", "asset": f["asset"], "path": f["path"], "value": values[_key(f)]}
            for f in fields]
    return ops


def write_recipe(run, values, fields, base_ops=None, builds_root=None, iter_n=0):
    """Writes the iteration's recipe (fixed base_ops + the tuned fields) and returns (slug, path).

    The recipe is a tuning build: `tuning: {"iter": N}` plus the version stamp `iter<N>-<sha8 of the ops>`, which
    tools/mod_builder recomputes at build time and the exported .fbmod carries, so the applied tree's receipt can
    prove which values an iteration played (M-2433/M-2434/M-2435)."""
    from tools.mod_builder import recipe as recipe_mod     # lazy: only the live loop needs the builder
    from tools.mod_builder import version as version_mod
    slug = slug_for(run)
    ops = _recipe_ops(values, fields, base_ops)
    folder = os.path.join(builds_root or _builds_root(), slug)
    recipe = {"slug": slug, "title": f"Mu Tune {run}", "author": "JR (Project Mu)",
              "version": version_mod.tuning_version(iter_n, ops),
              "category": "Gameplay", "route": "harness", "tuning": {"iter": int(iter_n)},
              "description": f"Supersim tuning run {run} (engines/tuning/supersim_loop.py): "
                             f"{len(base_ops or [])} fixed ops + {len(fields)} tuned fields",
              "ops": ops}
    problems = recipe_mod.validate(recipe_mod.from_dict(recipe))
    if problems:
        raise Refused(f"the {slug} recipe does not validate: {'; '.join(problems)}")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "recipe.json")
    with open(path, "w") as fh:
        json.dump(recipe, fh, indent=2)
    return slug, path


# ---------- the freshness gate (M-2433/M-2434/M-2435, D41) ----------

def applied_receipt(pack=PACK, *, moddata=None):
    """The applied tree's own `ModData/<pack>/Data/mods.json` (MMC's receipt), as a list, or None if unreadable.

    A live iteration reads the PC's ModData root through the pilot's own resolver (`jobs.moddata_dir`, which
    `MU_MODDATA_DIR` overrides); a test passes `moddata=` at a temporary tree, so nothing here touches the PC."""
    root = moddata
    if root is None:
        from tools.madden_pilot import jobs        # lazy: only a live iteration needs the PC's path
        root = jobs.moddata_dir()
    path = os.path.join(str(root), str(pack), "Data", "mods.json")
    try:
        with open(path, encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) else None


def applied_version(entries, mod_name):
    """The version `mod_name` (e.g. Mu_MuTuneSb22.fbmod) carries in the receipt, or None when it is not listed."""
    for entry in entries or ():
        if isinstance(entry, dict) and entry.get("file_name") == mod_name:
            return entry.get("version")
    return None


def freshness(entries, mod_name, version):
    """(ok, applied, why): the receipt must list the tuning mod at exactly this iteration's stamp.

    A missing or unreadable receipt is a void, never a pass: MMC can skip the copy when a pack's name matches
    (`b20790bd`, M-2405), so an iteration that cannot prove its own values is not evidence about them."""
    if entries is None:
        return False, None, f"no applied receipt ({PACK}/Data/mods.json is missing or unreadable)"
    applied = applied_version(entries, mod_name)
    if applied is None:
        return False, None, f"the applied tree does not list {mod_name}"
    if str(applied) != str(version):
        return False, applied, f"the applied tree lists {mod_name} at {applied}, not this iteration's {version}"
    return True, applied, ""


def _process_state(names):
    """The PC's own answer for any of `names`: `process_check.RUNNING` / `NOT_RUNNING` / `UNKNOWN`.

    Lazy, like every PC-touching import here: importing the probe does not ask the PC, and only a live clear calls
    it. A caller that injects `running=` into `clear_applied_tree` never reaches this."""
    from pipeline.gpu_queue import process_check
    return process_check.process_running_state(list(names))


def _refuse_while_running(tree, running=None):
    """Raise `StepFailed` unless Madden27.exe and MMCModManager.exe are both closed (M-2511).

    The delete races both. An open MMC is the worse one: it copies into `ModData/<pack>` at a launch and refuses
    to start a second copy, so a manager left open can be mid-copy when the tree goes, or write the tree back
    afterwards — either way the launch's apply is not provably this build's. A running Madden keeps the pack it
    started with, which is the trap the close exists for (`_close_madden`, P4-06).

    `running(names)` is injectable (the tests pass a fake), and its answer must be the probe's own
    `NOT_RUNNING`: UNKNOWN is a refusal, never a pass (audit-16 N3 / audit-11 M-3), and so is anything off that
    vocabulary or a probe that raises, because the clear deletes files in the live game install."""
    from pipeline.gpu_queue import process_check
    probe = (lambda names: _process_state(names)) if running is None else running
    names = " or ".join(BLOCKING_PROCESSES)
    try:
        state = probe(list(BLOCKING_PROCESSES))
    except (StepFailed, AssertionError):
        # An injected probe's own refusal passes through, and so does the conftest guard's AssertionError: a
        # test-harness failure must reach the test as itself, not be dressed up as an unknown PC state (LOW-1).
        raise
    except Exception as exc:                     # noqa: BLE001 - any failed probe is "I do not know"
        raise StepFailed(f"refusing to clear {tree!r}: cannot tell whether {names} is running ({exc}); "
                         f"nothing was deleted") from exc
    if str(state) == process_check.NOT_RUNNING:
        return
    if str(state) == process_check.RUNNING:
        raise StepFailed(f"refusing to clear {tree!r}: {names} is running, and a pack cannot be cleared from "
                         f"under it (MMC mid-copy leaves a half tree, and a running game holds its pack); "
                         f"nothing was deleted")
    raise StepFailed(f"refusing to clear {tree!r}: the process probe answered {state!r} for {names}, not its "
                     f"own {process_check.NOT_RUNNING!r}; an unknown state is a refusal, never a pass; "
                     f"nothing was deleted")


def _clear_datapath_files(root, removed, absent, kept):
    """Clear MMC's own pack records beside the ModData root: `datapath`, then `datapath.old`.

    Under MMC v1.1.0.7 + EA AntiCheat the live record is `<install>\\datapath` (M-3001/M-3002); the
    older MMC wrote `datapath.old`. Neither is the loop's to delete unless it names its own pack:
    one naming another pack (`Mu Base`, `Mu Test`) is left for that pack's next launch, and an
    unreadable or empty one (which cannot name anything) goes anyway, because deleting it only
    forces a copy. Both go **before** the tree, so a failed tree delete still leaves MMC with
    nothing to skip-copy onto (M-2511 NEW-4).

    Clearing `datapath.old` is also what makes the launch's **consumption proof** meaningful
    (audit-cp M-3037): `Madden27.exe` renames MMC's `datapath` to `datapath.old` as it reads it, so
    a `datapath.old` mtime after this clear and after the launch start is one only this launch could
    have written — an older record left behind would be a stale file `data_path_provenance` refuses
    anyway."""
    for name in (DATAPATH_FILE, DATAPATH_OLD):
        path = os.path.join(os.path.dirname(root), name)
        if not os.path.lexists(path):
            absent.append(name)
            continue
        names = _datapath_pack(path)
        if names is not None and names.casefold() != PACK.casefold():
            kept.append(path)
            continue
        try:
            os.remove(path)
        except OSError as exc:
            raise StepFailed(f"cannot clear {path} ({exc}): the launch would reuse the previous "
                             f"iteration's pack, so nothing is scored") from exc
        removed.append(path)


def clear_applied_tree(pack=PACK, *, moddata=None, running=None):
    """Deletes `ModData/<pack>`, plus the install's `datapath` and `datapath.old`, so the next launch applies the
    pack afresh.

    MMC skips the copy when `datapath.old` already names the pack the launch asks for (`b20790bd`, M-2405;
    PC2_RUNBOOK §2, measured on PC-2 2026-11-20: the folder and `datapath.old` had to be deleted before an
    edited pack was copied again), and MMC v1.1.0.7 + EA AntiCheat keys the same skip on the live `<install>\\datapath`
    file (live PC-1 read, M-3001). The loop keeps one pack name and one mod file name for every iteration, so
    without this each launch after the first would play the first iteration's tree; the freshness gate voids
    that (no false score), but the run can never make progress (M-2489 F2).

    Both records are cleared, each under the same rule: one naming this pack (or naming nothing readable) goes,
    one naming another pack is kept and reported. They go before the tree, so a failed tree delete still leaves
    MMC nothing to skip-copy onto (M-2511 NEW-4). This is safe because the loop then starts MMC, which rewrites
    `<install>\\datapath` as it applies the pack; the `--direct-exe` route never calls this at all (it applies
    nothing, so its tree and records are left alone — audit-c1 M-3005).

    `pack` must be the loop's own `PACK` (M-2511 NEW-2): `ModData/Mu Base` is the production tree and
    `ModData/Mu Test` is PC-2's, so neither is this function's to delete, and a wrong pack name (a case or space
    variant included) is refused before anything is resolved. `running(names)` is the process probe the refusal
    in `_refuse_while_running` uses.

    `datapath` and `datapath.old` sit beside `ModData`, in the game's own install folder. `moddata` is the
    ModData root (default: the pilot's own `jobs.moddata_dir()`, i.e. the PC's `ModData`); a test points it at a
    temporary tree, so nothing here touches the PC. The root itself must be a folder named `ModData` (M-2511
    NEW-3): an empty value resolves to the working directory and `MU_MODDATA_DIR=/` to the drive root, and
    neither is the game's tree. Returns {"removed": [paths], "absent": [names], "kept": [paths]} for the log
    entry; a delete that cannot happen is a StepFailed, because the iteration's apply can then not be proven
    fresh."""
    if not isinstance(pack, str) or pack != PACK:
        raise StepFailed(f"refusing to clear {pack!r}: this loop applies one pack, {PACK!r}, and only that pack's "
                         f"tree is its to delete (ModData/Mu Base is production and ModData/Mu Test is PC-2's); "
                         f"nothing was deleted")
    root = os.path.normpath(str(moddata)) if moddata is not None else os.path.normpath(str(_moddata_root()))
    root = os.path.abspath(root)
    # The root's own name (M-2511 NEW-3): one folder called ModData, and nothing else. `moddata=""` resolves to
    # the working directory and `MU_MODDATA_DIR=/` to the drive root, and a clear pointed at either would delete
    # whatever `Mu Tune` happens to sit there.
    if os.path.basename(root).casefold() != "moddata":
        raise StepFailed(f"refusing to clear under {root!r}: the applied trees live directly under a folder named "
                         f"'ModData', and this root is not one; nothing was deleted")
    tree = os.path.abspath(os.path.join(root, str(pack)))
    # Exactly one folder, named by the loop's own pack, directly under the ModData root (audit-cp M-2499 a):
    # never the root itself, never an empty path, never a name that carries a separator into another folder.
    if os.path.dirname(tree) != root or os.path.basename(tree) != str(pack):
        raise StepFailed(f"refusing to clear {tree!r}: a tuning pack's tree is one folder directly under "
                         f"{root!r}, and {pack!r} is not such a folder; nothing was deleted")
    # Nothing is deleted while the game or the manager can still be holding or writing this tree (M-2511).
    _refuse_while_running(tree, running)
    removed, absent, kept = [], [], []
    _clear_datapath_files(root, removed, absent, kept)
    if not os.path.lexists(tree):
        absent.append(str(pack))
    else:
        try:
            shutil.rmtree(tree)
        except OSError as exc:
            raise StepFailed(f"cannot clear the applied tree at {tree} ({exc}): the launch would reuse the "
                             f"previous iteration's pack, so nothing is scored") from exc
        removed.append(tree)
    return {"removed": removed, "absent": absent, "kept": kept}


def _datapath_pack(path):
    """The pack name MMC's `datapath` or `datapath.old` records, or None when the file cannot be read or names
    nothing.

    The file is one line naming the last applied tree (e.g. `...\\ModData\\Mu Tune`); `jobs.applied_pack_name`
    reads the same files. Its last path component, on either separator, is the pack it names."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read().strip()
    except OSError:
        return None
    return text.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].strip() or None


def _moddata_root():
    """The PC's ModData root, through the pilot's own resolver (lazy: only a live iteration needs it).

    Under pytest this refuses instead of resolving the live install (M-2511 NEW-3): the pilot's root is the PC's
    `...\\EA Games\\Madden NFL 27\\ModData`, so a test that reaches this means some caller forgot `moddata=`, and
    the clear would delete the real `Mu Tune`. A test that exercises the default path patches this function, as
    the conftest guard lets a test pin the PC's process probe."""
    if os.environ.get(UNDER_TEST_ENV):
        raise StepFailed(f"refusing to resolve the live ModData root under pytest ({UNDER_TEST_ENV} is set): a "
                         f"test must pass `moddata=` (a temporary ModData) or patch `_moddata_root`; "
                         f"nothing was deleted")
    from tools.madden_pilot import jobs
    return jobs.moddata_dir()


def read_log(run_dir):
    path = os.path.join(run_dir, "log.jsonl")
    if not os.path.exists(path):
        return []
    with open(path) as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _append(run_dir, entry):
    with open(os.path.join(run_dir, "log.jsonl"), "a") as fh:
        fh.write(json.dumps(entry) + "\n")


def season_completeness(snapshot, season=None):
    """(ok, why, played, expected) for one snapshot season's regular-season games.

    The rule lives in `engines.tuning.compare` so every scorer shares it (M-3147 M-2); this keeps the
    loop's lazy `compare` import (compare pulls `targets`, which pulls psycopg)."""
    from engines.tuning import compare as C
    return C.season_completeness(snapshot, season=season)


def _score_snapshot(snapshot_path, targets, snapshot=None):
    """Score one snapshot — and refuse a season that is not complete.

    The gate is here, not only in the iteration loop (M-3147 M-2): the PC-1 hand drivers call
    `_score_snapshot` directly, so a partial season must not be scored by any caller. The loop checks
    first so it can write a void `log.jsonl` entry; this is the backstop."""
    from engines.tuning import compare as C
    snap = snapshot
    if snap is None:
        with open(snapshot_path) as fh:
            snap = json.load(fh)
    complete, why, _, _ = season_completeness(snap)
    if not complete:
        raise StepFailed(f"partial season: {why} — nothing is scored from {snapshot_path}")
    report = C.compare(C.season_from_snapshot(snap), targets)
    return report


def _close_madden(*, running=None, close=None, force=None, sleep=None, clock=None, wait_s=90):
    """Close Madden so the iteration's fresh recipe is what the next `launch` applies.

    Returns False when nothing was running, else
    `{"closed": "graceful" | "forced", "waited_s": <float>, "graceful_error": <str|None>}` — so a run's log
    says whether the game went quietly or needed the force kill, and how long that took (audit-11 F6).

    `launch` starts Madden only when it is not already running, and a process keeps the pack it was started
    with, so a loop that left Madden open would silently score the first iteration's mod on every iteration
    (P4-06, caught before the first live run). The close is the Windows driver's own `kill --name
    Madden27.exe --graceful` (taskkill without /F, so the game and its anti-cheat shut down in order); it runs
    only at CURRENT FRANCHISES after `sim-season` copied the autosave to the named save, so nothing is
    mid-write.

    `running`, `close`, `force`, `sleep` and `clock` are injectable, and **nothing here imports
    `tools.madden_pilot.win` until a real close or force is actually needed** (audit-11 M-1442 F1: the old
    force step imported it unconditionally, so its own unit test hard-killed the live Madden). A caller that
    injects `close` and `force` can never reach the PC.

    The default `running` is the strict probe (audit-16 N3 / audit-11 M-3): `is_madden_running_checked` raises
    `ProcessCheckUnknown` when `tasklist` fails, and that becomes a `StepFailed` — the close never fails open on
    an unknown state, where the old probe fell to a WSL `pgrep` that reads False and the loop scored the
    previous mod's pack.

    A refused graceful close falls back to the force kill (audit-11 F4): taskkill without /F exits nonzero
    ("can only be terminated forcefully") when it cannot close the process, and `win.call` turns that into
    `WinError` — which used to escape before the wait loop and kill the loop with Madden still up.
    """
    if running is None:
        from pipeline.gpu_queue import process_check

        def running():
            # Never fail open (audit-16 N3 / audit-11 M-3): a tasklist that timed out used to fall
            # to a WSL pgrep that reads False, so the close was skipped and the next iteration
            # scored the previous mod. UNKNOWN is a stop, not "not running".
            try:
                return process_check.is_madden_running_checked()
            except process_check.ProcessCheckUnknown as exc:
                raise StepFailed(f"cannot tell whether Madden27.exe is still running: {exc}") from exc
    if not running():
        return False
    sleep = sleep or time.sleep
    clock = clock or time.time
    started = clock()
    graceful_error = None
    if close is None:
        from tools.madden_pilot import win

        def close():
            win.call(["kill", "--name", "Madden27.exe", "--graceful"], timeout=60)
    try:
        close()
    except Exception as exc:                     # noqa: BLE001 - the force step below is the fallback
        graceful_error = exc
    end = clock() + wait_s
    waited = 0
    while running():
        if clock() >= end or waited > wait_s:
            if force is None:
                from tools.madden_pilot import win

                def force():
                    win.call(["kill", "--name", "Madden27.exe"], timeout=60)
            try:
                force()
            except Exception as exc:             # noqa: BLE001 - reported as one StepFailed below
                raise StepFailed(
                    f"Madden27.exe was still running {wait_s}s after the graceful close"
                    f"{f' ({graceful_error})' if graceful_error else ''} and the force kill failed too "
                    f"({exc}); the next iteration would score the previous mod") from exc
            end = clock() + FORCE_WAIT_S
            waited = 0
            while running() and clock() < end and waited <= FORCE_WAIT_S:
                sleep(1)
                waited += 1
            if running():
                raise StepFailed(
                    f"Madden27.exe was still running {wait_s}s after the graceful close and "
                    f"{FORCE_WAIT_S}s after the force kill; the next iteration would score the previous mod")
            return {"closed": "forced", "waited_s": round(clock() - started, 1),
                    "graceful_error": None if graceful_error is None else str(graceful_error)}
        sleep(1)
        waited += 1
    return {"closed": "graceful", "waited_s": round(clock() - started, 1),
            "graceful_error": None if graceful_error is None else str(graceful_error)}


def iteration(run_dir, change, *, fields=None, base_ops=None, targets=None, runner=None, base_save=BASE_SAVE,
              to=DEFAULT_TO, repeats=1, python=None, builds_root=None, saves_dir=None, close_madden=None,
              save=None, direct_exe=None, moddata=None, launch_task=None, rotation=False):
    """Runs one iteration (change None = the baseline) and appends it to <run_dir>/log.jsonl. Returns the entry.

    `direct_exe` is the pilot's opt-in direct launch route (D41): given, the `launch` step carries `--direct-exe PATH`;
    `None` (the default) leaves the command exactly as it was. The entry records `launch_route` either way, so a score
    can be attributed to the route that produced it. The path is not validated here — the pilot refuses a path that is
    not there, or a pack it cannot prove applied, before it presses a key (MADDEN_PILOT.md §5.4).

    `moddata` is where the applied trees live (default: the pilot's own `jobs.moddata_dir()`, i.e. the PC's
    `ModData`); a test points it at a temporary tree. Every iteration's `Data/mods.json` receipt must list the
    tuning mod at this iteration's `iter<N>-<sha8>` version, or the iteration is void and scores nothing.
    Each repeat's `launch` also gets its own `--run-dir <it_dir>/launch_<r>`, and that receipt must prove the
    apply (`applied_verified is True`), on the MMC route the game's own consumed data path
    (`data_path_verified is True`, from `datapath_old` on PC-1) **and** a modded landing screen
    (`landing_screen: "modded"`) before a season is simmed; `False`, `None` or a vanilla landing is void
    (`launch_gate`, audit-cp M-2986 and M-3037). The entry records `launch_start`, `landing_screen` and
    `landing_screen_name` beside the data-path fields, so a score says how the game was started and what it
    showed.

    `launch_task` is the `MU_LAUNCH_TASK` route JR ruled for tuning launches (2026-11-29, M-3052/M-3055):
    `None` means "resolve the default" (the elevated task on a non-PC-2 box, no task under pytest), a
    name exports that task for every `launch` step, and `""` disables it. `run()` passes its CLI value
    through, and the resolution and the exported value are recorded on the entry when used.

    Repeats are pinned to the first repeat's process (JR's 2026-11-29 ruling): on the `mmc` route every
    repeat `>= 1` must report `already_running: true` and, whenever both receipts carry a readable
    `process`, the same PID/start time as repeat 0. A repeat that started a new game is a
    mid-iteration crash/relaunch and is void, not a second sample.

    `rotation` is the probe's opt-in hook (FATIGUE_ROTATION_PROBE_PLAN §2.5, off by default). With it on, each
    repeat's save is loaded into its own `madden_tune_<run>_r<k>` scratch database and measured
    (`rotation_probe.ingest_and_measure`), the block is written beside the snapshot as `rotation_<k>.json`, and the
    scored entry carries `"rotation": [<r0>, <r1>, ...]`. A failed ingest or measure is a `StepFailed` that appends
    no scored entry: fail closed, so a resumed run re-runs the point rather than guessing."""

    runner = runner or subprocess.run
    python = python or sys.executable
    saves_dir = saves_dir or SAVES_DIR
    closed = (close_madden or _close_madden)()
    run = os.path.basename(os.path.normpath(run_dir))
    cfg = _load_json(os.path.join(run_dir, "config.json"), {})
    fields = fields if fields is not None else cfg.get("fields", [])
    base_ops = base_ops if base_ops is not None else cfg.get("base_ops", [])
    if targets is None:
        targets = _load_json(cfg.get("targets") or _default_targets(), None)
        if targets is None:
            raise Refused("no real-NFL targets: build them with python3 -m engines.tuning.targets")
    log = read_log(run_dir)
    st = search_state(log, fields)
    values = dict(st["values"])
    if change and not change.get("baseline"):
        values[change["key"]] = change["value"]
    n = len(log)
    it_dir = fresh_iter_dir(run_dir, n)
    os.makedirs(it_dir, exist_ok=True)
    t0 = time.time()
    slug, recipe = write_recipe(run, values, fields, base_ops=base_ops, builds_root=builds_root, iter_n=n)
    with open(recipe) as fh:
        version = json.load(fh)["version"]          # what tools/mod_builder built the .fbmod as
    from tools.mod_builder import mod_file_name     # lazy: the name the install step gives it
    mod_name = mod_file_name(slug)
    save = save or (TUNE_PREFIX + run)
    _run_cmd(runner, [python, "-m", "tools.mod_builder", "build", slug], "mod build")
    _run_cmd(runner, [python, "-m", "tools.mod_builder", "install", slug, "--pack", PACK], "mod install")
    # Force a fresh apply on the route that applies the pack (M-2489 F2): MMC skips the copy when `datapath.old`
    # already names this pack, so every launch after the first would play the previous iteration's tree. The
    # direct route applies nothing (`M-2367` F1: it starts the game on a pack somebody else applied), so its tree
    # is left alone and the entry says which happened. One clear per iteration, not per repeat: repeat 2's launch
    # asks for the same pack the tree already holds, and the gate checks that tree's own stamp either way.
    fresh = None if direct_exe else clear_applied_tree(PACK, moddata=moddata)
    scores, worst, applied = [], [], []
    rotations = []
    route = "direct-exe" if direct_exe else "mmc"
    task = resolve_launch_task(launch_task, route=route)
    receipt = None
    repeat0_process = None
    for r in range(max(1, repeats)):
        _run_cmd(runner, [python, "-m", "tools.madden_pilot", "clone-save", "--from", base_save, "--to", save],
                 "clone save")
        launch = [python, "-m", "tools.madden_pilot", "launch", "--pack", PACK, "--timeout", "900"]
        if direct_exe:
            launch += ["--direct-exe", str(direct_exe)]
        launch_dir = os.path.join(it_dir, f"launch_{r}")
        launch += ["--run-dir", launch_dir]
        _run_cmd(runner, launch, "launch", env=_launch_env(task))
        # The launch's own receipt, read before a season is simmed (audit-cp M-2986 HIGH-1/HIGH-2, JR
        # 2026-11-29): `launch` exits 0 even when `applied_verified` is false, so the exit code proves only
        # that a launch was attempted. The iteration is scored only when the receipt proves the applied pack
        # AND — on the mmc route — the game's own `-dataPath`; False or None (an unreadable CommandLine) is
        # void, because the d48 swing was two iterations with `process: null` and `applied_verified: true`.
        receipt = read_launch_receipt(it_dir, r)
        ok, why = launch_gate(receipt, route)
        if not ok:
            entry = _void_entry(n=n, change=change, values=values, st=st, recipe=recipe, save=save,
                                route=route, closed=closed, version=version, fresh=fresh, t0=t0,
                                direct_exe=direct_exe, why=why, receipt=receipt)
            if task:
                entry["launch_task"] = task
            _append(run_dir, entry)
            raise StepFailed(f"void iteration {n}: {why} — {mod_name} {version} is not scored")
        # JR's 2026-11-29 ruling (M-3052/M-3055): every repeat after the first must be the SAME game
        # process repeat 0 launched. `launch` does not restart a running Madden, so `already_running`
        # is the route proof; a readable identity on both repeats must also agree (PID and start time).
        # An unreadable identity (PowerShell timing out) is unproven, not a second process, and does
        # not void a repeat whose `already_running` proof holds.
        if route == "mmc" and r == 0:
            repeat0_process = (receipt or {}).get("process")
        elif route == "mmc" and r >= 1:
            pin_why = None
            if (receipt or {}).get("already_running") is not True:
                pin_why = (
                    f"repeat {r} launched a new Madden27.exe (already_running="
                    f"{(receipt or {}).get('already_running')!r}, launch_start="
                    f"{(receipt or {}).get('launch_start')!r}) instead of reusing the process repeat 0 "
                    f"launched, so the game crashed and relaunched mid-iteration and this season is not a "
                    f"repeat of repeat 0")
            else:
                proc = (receipt or {}).get("process")
                if isinstance(repeat0_process, dict) and isinstance(proc, dict):
                    from pipeline.gpu_queue import process_check
                    if not process_check.same_process_identity(repeat0_process, proc):
                        pin_why = (
                            f"repeat {r} ran on a different Madden27.exe from repeat 0 (PID "
                            f"{repeat0_process.get('pid')} started {repeat0_process.get('started')} vs PID "
                            f"{proc.get('pid')} started {proc.get('started')}), so the game relaunched "
                            f"mid-iteration and this season is not a repeat of repeat 0")
            if pin_why:
                entry = _void_entry(n=n, change=change, values=values, st=st, recipe=recipe, save=save,
                                    route=route, closed=closed, version=version, fresh=fresh, t0=t0,
                                    direct_exe=direct_exe, why=pin_why, receipt=receipt)
                if task:
                    entry["launch_task"] = task
                _append(run_dir, entry)
                raise StepFailed(f"void iteration {n}: {pin_why} — {mod_name} {version} is not scored")
        # The freshness gate, after the apply and before a season is simmed (M-2433/M-2434/M-2435, D41): the
        # applied tree's own receipt must list this iteration's `iter<N>-<sha8>`, or the pack that is on disk is the
        # previous iteration's and the score would be about values nobody applied (the skip-copy trap, b20790bd).
        ok, got, why = freshness(applied_receipt(moddata=moddata), mod_name, version)
        if not ok:
            entry = _void_entry(n=n, change=change, values=values, st=st, recipe=recipe, save=save,
                                route=route, closed=closed, version=version, fresh=fresh, t0=t0,
                                direct_exe=direct_exe, why=why, receipt=receipt, applied_version=got)
            _append(run_dir, entry)
            # The void is written down (so the log says which values were built and what the tree held) and the run
            # stops: a stale apply is a broken precondition, not a season to average, and carrying on would spend a
            # build per attempt on a box that is not applying packs.
            raise StepFailed(f"void iteration {n}: {why} — {mod_name} {version} is not scored")
        applied.append(got)
        # sim-season makes a savepoint and quits to the franchise list itself. --auto is explicit
        # (the stepped pilot is one step per call by default), and each repeat gets its own run
        # dir: --auto on a used dir restarts at steps/0001 and would overwrite the last repeat's
        # frames and result.json.
        pilot_dir = os.path.join(it_dir, f"pilot_{r}")
        try:
            _run_cmd(runner, [python, "-m", "tools.madden_pilot", "sim-season", "--save", save,
                              "--to", to, "--auto", "--run-dir", pilot_dir], "sim season")
        except StepFailed as exc:
            raise StepFailed(f"{exc}{_handback_note(pilot_dir)}") from exc
        snap = os.path.join(it_dir, f"snapshot_{r}.json")
        _run_cmd(runner, ["node", READER, os.path.join(saves_dir, save), "--out", snap], "save reader")
        # A season is scored only when it is complete (M-3124 HIGH-2, M-3127): `d48-rb-route-probe` repeat 2 was
        # averaged in at week 13, 193 of 272 games, with the pilot itself reporting `ok` / `POSTSEASON`. The
        # schedule is the test, not the pilot's status.
        with open(snap) as fh:
            snapshot = json.load(fh)
        complete, why, played, expected = season_completeness(snapshot)
        if not complete:
            why = f"partial season: {why}"
            entry = _void_entry(n=n, change=change, values=values, st=st, recipe=recipe, save=save,
                                route=route, closed=closed, version=version, fresh=fresh, t0=t0,
                                direct_exe=direct_exe, why=why, receipt=receipt,
                                applied_ok=True, applied_version=applied[-1])
            entry["season_games"] = {"played": played, "expected": expected}
            if task:
                entry["launch_task"] = task
            _append(run_dir, entry)
            raise StepFailed(f"void iteration {n}: {why} — {mod_name} {version} is not scored")
        report = _score_snapshot(snap, targets, snapshot=snapshot)
        if report.score is None:
            raise StepFailed(f"no scored stats in {snap} (no games simmed?)")
        scores.append(report.score)
        if rotation:
            # The rotation half (FATIGUE_ROTATION_PROBE_PLAN §2.5): this repeat's save into its own scratch
            # database, then the measurement, written beside the snapshot. The database name is the tuning tools'
            # shared scratch rule and is refused if it is not one. A failed ingest or measure raises StepFailed
            # before anything is appended, so the iteration scores nothing and a resumed run re-runs the point.
            from engines.tuning import rotation_probe        # lazy: only --rotation needs it
            db = rotation_probe.TUNE_DB_PREFIX + run.replace("-", "_") + "_r" + str(r)
            if not db.startswith(rotation_probe.TUNE_DB_PREFIX):
                raise StepFailed(f"refusing the rotation database {db!r}: it must be a "
                                 f"{rotation_probe.TUNE_DB_PREFIX}* scratch database (the tuning tools' shared "
                                 f"rule), not a live or franchise database")
            block = rotation_probe.ingest_and_measure(save, db, saves_dir=saves_dir, runner=runner,
                                                      python=python)
            rotations.append(block)
            with open(os.path.join(it_dir, f"rotation_{r}.json"), "w") as fh:
                json.dump(block, fh, indent=1)
        worst = [{"key": s.key, "sim": s.sim, "lo": s.lo, "hi": s.hi, "score": s.score} for s in report.worst(5)]
    score = round(sum(scores) / len(scores), 4)
    best = st["best"]
    entry = {"iter": n, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "change": None if not change or change.get("baseline") else change,
             "values": values, "score": score, "scores": scores, "best_before": best,
             "gain": None if best is None else round((best - score) / best, 4) if best else None,
             "accepted": best is None or score < best, "worst": worst, "recipe": recipe, "save": save,
             "launch_route": route, "version": version, "applied_ok": True, "applied_version": applied[-1],
             # What the last repeat's launch proved about the game's own command line (M-2986 HIGH-1): a
             # scored entry names the `-dataPath` it was launched on, so a later swing can be tied to it.
             "data_path_verified": (receipt or {}).get("data_path_verified"),
             "data_path_actual": (receipt or {}).get("data_path_actual"),
             # And under audit-cp M-3037, both the start route and the landing signal: a score is only
             # accepted from a launch whose consumed datapath.old and modded landing proved the pack.
             "launch_start": (receipt or {}).get("launch_start"),
             "landing_screen": (receipt or {}).get("landing_screen"),
             "landing_screen_name": (receipt or {}).get("landing_screen_name"),
             "close": closed, "fresh_apply": fresh,
             "minutes": round((time.time() - t0) / 60, 1)}
    if task:
        # JR's ruling 1 (M-3052/M-3055): the entry says the launch ran under the elevated task.
        entry["launch_task"] = task
    if rotation:
        # The probe's three rotation blocks (FATIGUE_ROTATION_PROBE_PLAN §2.5). The key exists only with --rotation,
        # so a run without the flag is byte-identical to the loop's old log.
        entry["rotation"] = rotations
    if direct_exe:
        entry["direct_exe"] = str(direct_exe)
    _append(run_dir, entry)
    log_after = read_log(run_dir)
    st_after = search_state(log_after, fields)
    with open(os.path.join(run_dir, "state.json"), "w") as fh:
        json.dump({"best": st_after["best"], "values": st_after["values"],
                   # the state carries the route of the newest entry, so a resumed run's file says how it
                   # is launching; a log written before D41 has none and reads None rather than guessing
                   "launch_route": log_after[-1].get("launch_route") if log_after else None}, fh, indent=1)
    return entry


# ---------- the loop ----------

def ebx_readable(info=None):
    """True when MmcHarness.exe info says ebx_readable (about 30 s, read-only)."""
    if info is None:
        from tools.mod_builder import harness     # lazy: only the live loop needs the harness
        info = harness.run(["info"])
    return bool(info.get("ebx_readable"))


def _load_json(path, default):
    if not path or not os.path.exists(path):
        return default
    with open(path) as fh:
        return json.load(fh)


def _default_targets():
    from engines.tuning import targets as T
    return T.default_path()


def run(name, fields, *, base_ops=None, max_iters=20, base_save=BASE_SAVE, to=DEFAULT_TO, repeats=1,
        targets_path=None, runner=None, check_ebx=None, report=print, runs_dir=None, save=None,
        direct_exe=None, launch_task=None, rotation=False, **kw):
    """Checks ebx, then runs the baseline and iterations until the stop rule, max_iters, or a STOP file.

    `direct_exe` (D41) is passed to every iteration's `launch` step; `None` launches the way the loop always has.
    `launch_task` is the `MU_LAUNCH_TASK` route (JR 2026-11-29, M-3052/M-3055): `None` resolves the
    default (the elevated task on a non-PC-2 box, nothing under pytest), a name is exported to every
    launch, and `""` turns it off; `config.json` records what resolved.
    `rotation` is the probe's opt-in hook (FATIGUE_ROTATION_PROBE_PLAN §2.5), passed to every iteration; it is a
    per-invocation flag and is deliberately not written to `config.json`, so a resumed run says it again."""

    if not NAME_RE.match(name or ""):
        raise Refused(f"bad run name {name!r} (letters, digits, - and _)")
    if base_save.startswith(TUNE_PREFIX) or not base_save.startswith("CAREER-"):
        raise Refused(f"base save must be a franchise save like {BASE_SAVE}, not {base_save!r}")
    if not (check_ebx or ebx_readable)():
        raise Refused("MmcHarness info says ebx_readable: false. Supersim tuning needs the Madden 27 key entered once "
                      "in MMC Editor's prompt (docs/reference/MOD_BUILDING.md §3); JR does that himself.")
    targets_path = targets_path or _default_targets()
    targets = _load_json(targets_path, None)
    if targets is None:
        raise Refused(f"no targets at {targets_path}: build them with python3 -m engines.tuning.targets")
    run_dir = os.path.join(runs_dir or RUNS_DIR, name)
    os.makedirs(run_dir, exist_ok=True)
    resolved_task = resolve_launch_task(launch_task, route="direct-exe" if direct_exe else "mmc")
    with open(os.path.join(run_dir, "config.json"), "w") as fh:
        json.dump({"fields": fields, "base_ops": base_ops or [], "base_save": base_save, "to": to,
                   "repeats": repeats, "targets": targets_path, "save": save or (TUNE_PREFIX + name),
                   "launch_task": resolved_task}, fh, indent=1)
    done = []
    for _ in range(max_iters):
        if os.path.exists(os.path.join(run_dir, "STOP")):
            report("STOP file found: stopping")
            break
        log = read_log(run_dir)
        change = next_change(log, fields)
        if change is None:
            report("stop rule: no 2% gain over the last 3 tries")
            break
        entry = iteration(run_dir, change, fields=fields, base_ops=base_ops, targets=targets, runner=runner,
                          base_save=base_save, to=to, repeats=repeats, save=save, direct_exe=direct_exe,
                          launch_task=launch_task, rotation=rotation, **kw)
        done.append(entry)
        report(format_entry(entry))
    return {"run_dir": run_dir, "iterations": done, "state": search_state(read_log(run_dir), fields)}


def dry_run(run, fields, base_ops=None, *, runs_dir=None, builds_root=None):
    """Writes the next iteration's recipe (iteration 0 when the log is empty) without touching Madden.

    The old --dry-run printed next_change only, which never showed the fixed base_ops: the point of this is the
    recipe iteration 0 would build, so `ops` is len(base_ops) + len(fields) and the ops are on disk, validated.
    """
    log = read_log(os.path.join(runs_dir or RUNS_DIR, run))
    change = next_change(log, fields)
    values = dict(search_state(log, fields)["values"])
    if change and not change.get("baseline"):
        values[change["key"]] = change["value"]
    slug, path = write_recipe(run, values, fields, base_ops=base_ops, builds_root=builds_root, iter_n=len(log))
    with open(path) as fh:
        written = json.load(fh)["ops"]
    return {"change": change, "slug": slug, "recipe": path, "base_ops": len(base_ops or []),
            "tuned_ops": len(fields), "ops": len(written)}


def format_entry(e):
    if e.get("void"):                     # the freshness gate's entry (M-2433–M-2435): never a score
        return f"iter {e['iter']}: VOID — {e['void']}"
    ch = e.get("change")
    what = "baseline" if not ch else f"{ch['path']} ({ch['asset'].rsplit('/', 1)[-1]}) {ch['old']} -> {ch['value']}"
    gain = "" if e.get("gain") is None else f", gain {e['gain'] * 100:+.1f}%"
    worst = ", ".join(f"{w['key']} {w['sim']}" for w in e.get("worst", [])[:3])
    if not ch:
        verdict = "baseline"
    elif e.get("accepted") and not _is_gain(e.get("score"), e.get("best_before")):
        verdict = "kept, no gain"           # better than the best, but inside the noise gate (P4-05)
    else:
        verdict = "kept" if e.get("accepted") else "undone"
    # The route is named only when it is not the loop's old default, so an mmc run's line reads as it always has
    route = "" if e.get("launch_route", "mmc") == "mmc" else f" (launch {e['launch_route']})"
    # The stamp rides the scored line too (M-2489 F3): log.jsonl already carries it, but a line read out of a
    # session log has to be tie-able to the build it scored, or a void after it cannot be explained.
    ver = f"; {e['version']}" if e.get("version") else ""
    return f"iter {e['iter']}: {what}: score {e['score']}{gain} ({verdict}); " \
           f"worst: {worst}{ver}; {e['minutes']} min{route}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Supersim tuning loop (needs the Madden 27 key, the pilot and JR's yes)")
    ap.add_argument("--run", required=True, help="run name; the save is CAREER-TUNE-<run>")
    ap.add_argument("--space", required=True,
                    help='JSON {"fields": [{asset, path, start, step, min, max}], "base_ops": [{asset, path, value}]}')
    ap.add_argument("--max-iters", type=int, default=20)
    ap.add_argument("--from", dest="base_save", default=BASE_SAVE)
    ap.add_argument("--to", default=DEFAULT_TO)
    ap.add_argument("--repeats", type=int, default=1, help="seasons simmed per iteration (R6)")
    ap.add_argument("--save", help="the clone's name (default CAREER-TUNE-<run>). Keep it LETTERS ONLY: the franchise "
                                   "tile is read by OCR and `p4tune` read as `TUNE-UTUNE` (P4-01 §5.4, P4-06)")
    ap.add_argument("--targets", help="targets JSON (default data/tuning/targets_2015_2025.json)")
    ap.add_argument("--direct-exe", metavar="PATH",
                    help="launch the game on the pilot's direct route (Madden27.exe started itself after the applied "
                         "pack is verified, no EALauncher/RTP hand-off; D41) instead of MMCModManager -launch. Off by "
                         "default, and every iteration's log entry then says launch_route: direct-exe")
    task = ap.add_mutually_exclusive_group()
    task.add_argument("--launch-task", metavar="NAME", default=None,
                      help=f"start every launch through the elevated scheduled task NAME (exported as "
                           f"MU_LAUNCH_TASK). Default: {DEFAULT_LAUNCH_TASK!r} on a non-PC-2 box (JR 2026-11-29, "
                           f"the route M-3036 measured 7/7 modded), or the inherited MU_LAUNCH_TASK when the "
                           f"environment sets one")
    task.add_argument("--no-launch-task", action="store_true",
                      help="launch on the plain `cmd /c start MMCModManager -launch` route (cmd-start) instead of "
                           "the elevated task, exactly as the loop did before JR's 2026-11-29 ruling")
    ap.add_argument("--dry-run", action="store_true",
                    help="write the next iteration's recipe (fixed base_ops + tuned fields) and print what it holds")
    ap.add_argument("--rotation", action="store_true",
                    help="also measure each repeat's RB rotation: load its save into madden_tune_<run>_r<k> and "
                         "record the block beside the snapshot (FATIGUE_ROTATION_PROBE_PLAN §2.5). Off by default, "
                         "and per invocation only — it is not written to config.json, so a resumed run does not "
                         "guess it and must pass --rotation again")
    args = ap.parse_args(argv)
    space = _load_json(args.space, {})
    fields = space.get("fields", [])
    base_ops = space.get("base_ops", [])
    if not fields:
        print(f"no fields in {args.space}", file=sys.stderr)
        return 2
    if args.dry_run:
        try:
            print(json.dumps(dry_run(args.run, fields, base_ops)))
        except Refused as e:
            print(f"refused: {e}", file=sys.stderr)
            return 3
        return 0
    try:
        out = run(args.run, fields, base_ops=base_ops, max_iters=args.max_iters, base_save=args.base_save,
                  to=args.to, repeats=args.repeats, targets_path=args.targets, save=args.save,
                  direct_exe=args.direct_exe, rotation=args.rotation,
                  launch_task="" if args.no_launch_task else args.launch_task)
    except (Refused, StepFailed) as e:
        print(f"refused: {e}" if isinstance(e, Refused) else f"stopped: {e}", file=sys.stderr)
        return 3
    print(f"best score {out['state']['best']}; log {os.path.join(out['run_dir'], 'log.jsonl')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
