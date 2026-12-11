"""
One simulated season on the tuning league (CLOSE_OUT_CHECKLIST P2-05, P2-10; docs/reference/TUNING_LEAGUE.md).

  python3 -m engines.tuning.season_loop --run p2c [--from CAREER-MU2026] [--resume] [--no-offseason]
                                        [--fast-season] [--max-weeks 28] [--max-stops 14]
                                        [--targets PATH] [--dry-run]

One command per simulated season. It drives the same CLIs the live franchise uses, every Madden-touching step
through a subprocess (`runner` replaces subprocess.run in tests):

  1. tools.madden_pilot clone-save --from <base> --to CAREER-TUNE-<run>   (fresh copy, capacity-pruned)
  2. the season walk (P2-10), one stop at a time, per stop: tools.madden_pilot advance (exactly one stop,
     then quit) -> pipeline.watch_save --once into madden_tune_<run>, which runs the weekly engines and the
     league office and writes Mu's decisions into the save with the franchise closed -> the next week.
     The stops are the 18 regular-season weeks and the playoff rounds, so the weekly league office plans a
     REGULAR_WEEK run per week and a PLAYOFF_WEEK run per round, the way the live league does. The walk
     ends when an advance lands on the offseason's first stop, which the pilot spells two ways:
     `phase "OFFSEASON"`, `stop "STAFF"` (`p5loop3/week_01-4`) or the save-fallback shape
     `{year: null, phase "STAFF"}` (`p5loop3/week_06-4`, `p5loopd/week_16`; M-3278 NEW-2);
     the caller snapshots the season and then ingests that stop, which is the league office's
     OFFSEASON_START write.
     --fast-season replaces steps 2-3 with the one-shot `sim-season` (regular season, then the postseason)
     for stat-only work: no weekly league office, no in-season trades, depth charts or checkpoints.
  3. the stage loop (P2-03), per stop: advance one stop, ingest it with the league office writing, and repeat
     through the eight offseason stops, the preseason weeks and the cut day. Madden never sims through the
     offseason (TUNING_LEAGUE.md §6).
  4. a season report: a pc_save_reader snapshot of the save at the season's end scored against the real-NFL
     targets (engines/tuning/compare.py), written to data/tuning/seasons/<run>/season_<year>.md and .json,
     then the decision comparison (engines/tuning/decision_compare.py, P3-07) beside it as
     decisions_<year>.md and .json, read-only on madden_tune_<run> (`--no-decisions`,
     `--decision-targets PATH`), then the feature report (engines/tuning/feature_compare.py, P5-00) as
     features_<year>.md and .json (`--no-features`, `--feature-targets PATH`).

The tuning database is created on the first ingest (--auto-init) and is disposable; a run name is all the state.
`data/tuning/seasons/<run>/progress.json` records how far the run got after every step, so `--resume` restarts
mid-season at the week the last run stopped at.
Madden must be open for steps 1-3: this module asks for the PC through the pilot's own rules (CAREER-TUNE-* only,
a running watcher refuses, quitting writes the autosave). Every pilot call here passes `--auto` explicitly
(PILOT_STEP_ADVANCE_PLAN §8 D3=A: the stepped pilot is one step per call unless a batch caller asks for the
bounded loop), and a hand-back — exit 2 with `handback.json` — is reported with its screen, reason and
screenshot instead of a bare exit code.
"""
import argparse
import datetime
import json
import logging
import os
import re
import subprocess
import sys
import time
import traceback

from pipeline.snapshot_players import players_by_pgid

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
SEASONS_DIR = os.path.join(ROOT, "data", "tuning", "seasons")
BASE_SAVE = "CAREER-MU2026"
TUNE_PREFIX = "CAREER-TUNE-"
DB_PREFIX = "madden_tune_"
SAVES_DIR = os.environ.get("MADDEN_SAVES_DIR", "/mnt/c/Users/jrere/Documents/Madden NFL 27/saves")
READER = os.path.join(ROOT, "pipeline", "save_reader", "pc_save_reader.mjs")
DEFAULT_DSN = "host=localhost dbname={db} user=postgres password=postgres"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
# The phases a week-to-week season is still running in: a regular-season week or a playoff round. The
# advance reports the stop it landed on; anything else is the offseason, whose first stop the pilot
# spells two ways — `phase "OFFSEASON"` with `stop "STAFF"` (p5loop3/week_01-4) or the save-fallback
# `{year: null, phase "STAFF"}` (p5loop3/week_06-4, p5loopd/week_16) — and neither is in season, which
# is what ends the walk (M-3278 NEW-2). The round names are `jobs.POSTSEASON_ROUNDS` plus the two
# aliases `jobs.PLAYOFF_PHASES` can hand the walk when the hub header could not be read: `CONFERENCE`
# (the save's name for the conference championship, which the hub calls CHAMPIONSHIP SUNDAY) and
# `PRO BOWL`. The walk used to end on the conference round, because the pilot names it CHAMPIONSHIP
# SUNDAY (2026-11-30, the p5loop pilot stopped there with the conference finals and the Super Bowl
# unplayed); `tests/test_season_loop.py` pins every save-fallback name against this tuple so the two
# lists cannot drift apart again (M-3229 LOW-1).
IN_SEASON_PHASES = ("WEEK", "WILDCARD", "DIVISIONAL", "CONFERENCE", "CONFERENCE CHAMPIONSHIP",
                    "CHAMPIONSHIP SUNDAY", "SUPER BOWL", "PRO BOWL")
MAX_SEASON_STOPS = 28          # 18 regular weeks + up to 5 playoff stops, with slack
# Madden27.exe may still run between pilots; the league office writes the save with the franchise closed.
INGEST_ENV = {"LEAGUE_OFFICE_FRANCHISE_CLOSED": "1"}


class Refused(RuntimeError):
    """The loop won't start (bad run name, bad base save, a missing pilot)."""


class StepFailed(RuntimeError):
    """A CLI step of the season failed."""


def db_for(run):
    return DB_PREFIX + re.sub(r"[^a-z0-9_]+", "_", run.lower())


def db_exists(db):
    """True/False when the server can be asked, None when it can't (the ingest then reports)."""
    try:
        import psycopg
    except ImportError:                     # pragma: no cover - the ingest would fail first
        return None
    try:
        with psycopg.connect(DEFAULT_DSN.format(db="postgres")) as conn:
            return conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,)).fetchone() is not None
    except Exception:                       # noqa: BLE001 - a resume check is best effort
        return None


def dsn_for(run):
    return DEFAULT_DSN.format(db=db_for(run))


def save_for(run):
    return TUNE_PREFIX + run.upper()          # the saves folder is upper-case: CAREER-TUNE-P2C


def in_season(phase):
    """True for a regular-season week or a playoff round — the stops the week walk ingests itself."""
    return str(phase or "").upper() in IN_SEASON_PHASES


def _run_cmd(runner, cmd, step, env=None, cwd=ROOT):
    proc = runner(cmd, cwd=cwd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        tail = ((proc.stdout or "") + (proc.stderr or ""))[-1500:]
        raise StepFailed(f"{step} failed (exit {proc.returncode}): {' '.join(map(str, cmd))}\n{tail}")
    return proc


def fresh_run_dir(work_dir, name):
    """`week_01`, else `week_01-2`, `week_01-3`…: an `--auto` run dir is never reused.

    M-1349 MED-5 (JR 2026-11-13): the pilot refuses an `--auto --run-dir` that already holds a
    session or its `steps/`, because that is a run's evidence and `step-start` refuses it too.
    A `--resume` restarts the same stop numbers (`week_01`, `stop_01`) and a resumed fast season
    reuses its `pilot_*` dirs, so the caller allocates the next free name instead of failing on
    its own earlier evidence. Without `work_dir` there is no run dir at all (None).

    Audit M-1396 LOW-E: the occupancy test is the pilot's own — `step_advance.occupied_reason`
    — rather than a second spelling of it. The two agreed except on one edge (an *empty*
    `steps/` dir was refused here and is free there), and a rule that lives in two places drifts.
    """
    if not work_dir:
        return None
    from tools.madden_pilot.step_advance import occupied_reason    # the one rule (import cost
    base = os.path.join(str(work_dir), name)                       # belongs to the call, not
    out, n = base, 1                                              # to this module's load)
    while occupied_reason(out):
        n += 1
        out = f"{base}-{n}"
    return out


_UNCHECKED = object()          # _read_handback: "do not check whether it is stale"


def _handback_stamp(run_dir):
    """The hand-back file's identity (mtime, size) before a call, or None when there is none.

    Taken *before* the pilot runs: an unchanged stamp afterwards means the `handback.json` in
    the run dir is an earlier attempt's, not this call's stop."""
    if not run_dir:
        return None
    try:
        st = os.stat(os.path.join(str(run_dir), "handback.json"))
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _read_handback(run_dir, previous=_UNCHECKED):
    """The pilot's own `handback.json` for a pilot run dir, or None.

    A stepped `--auto` pilot writes `result.json` with `status: "handback"` (and the same stop
    as `handback.json`) and exits 2 when it stops at a screen it will not press through
    (PILOT_STEP_ADVANCE_PLAN D4=A, §2.1). The loop then has to say where it stopped and which
    screenshot to look at, rather than leaving a batch with "sim regular-season-end failed
    (exit 2)".

    `previous` is `_handback_stamp(run_dir)` taken before the call: a file that has not changed
    since then is left over from an earlier attempt in the same (resumed) run dir and is not
    cited. That is the difference between "this call handed back" and "a previous call did, and
    this one just failed"."""
    if not run_dir:
        return None
    path = os.path.join(str(run_dir), "handback.json")
    if previous is not _UNCHECKED and _handback_stamp(run_dir) == previous:
        return None
    try:
        with open(path) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _handback_note(run_dir, previous=_UNCHECKED):
    """One parenthetical naming a hand-back's screen, reason and screenshot (else '')."""
    data = _read_handback(run_dir, previous=previous)
    if not data:
        return ""
    parts = [f"screen={data.get('screen')}", f"reason={data.get('reason')}"]
    if data.get("screenshot"):
        parts.append(f"screenshot={data['screenshot']}")
    return f" (pilot handback: {', '.join(str(p) for p in parts)})"


def _ingest_env(environ=None):
    env = dict(environ if environ is not None else os.environ)
    env.update(INGEST_ENV)
    return env


# ---------- the run's record ----------

class Progress:
    """How far the run got, written to <run_dir>/progress.json after every step.

    `season_complete` is set only once the season's last stop has been ingested, and a `--resume` reads it to
    know whether the week walk still has stops to run: the database cannot say, because the league's week
    bookkeeping is games-week only and an offseason ingest keeps the stored week (JR, 2026-11-10)."""

    FIELDS = ("run", "save", "db", "steps", "stops", "season_complete")

    def __init__(self, run_dir, name, save, db, *, resume=False):
        self.path = os.path.join(run_dir, "progress.json")
        fresh = {"run": name, "save": save, "db": db, "steps": [], "stops": [],
                 "season_complete": False, "started": _now(), "updated": None}
        loaded = self.read() if resume else None
        self.found = loaded is not None
        self.data = loaded or fresh
        for field in self.FIELDS:
            self.data.setdefault(field, fresh[field])
        if self.found or not resume:
            self.flush()

    def read(self):
        try:
            with open(self.path) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def add(self, step):
        self.data["steps"].append(step)
        self.flush()

    def seed_week(self, plan):
        """Keep the seeded week's record here as well as in the step list.

        `run.json` is only written at the end of `run()`, so a first run killed mid-walk (a failed
        ingest raises `StepFailed` out of `run()`) left no record of the week it had planned, and the
        resumed run read `seed_week: null` (audit M-3253 LOW-6). The progress file is flushed after
        every step, so this record survives the crash."""
        self.data["seed_week"] = plan
        self.flush()

    def stop(self, n, res):
        self.data["stops"].append({"n": n, "status": res.get("status"), "from": res.get("from"),
                                   "to": res.get("to"), "minutes": res.get("minutes"),
                                   "advance_s": res.get("advance_s"), "ingest_s": res.get("ingest_s")})
        self.flush()

    def season_done(self):
        self.data["season_complete"] = True
        self.flush()

    def flush(self):
        self.data["updated"] = _now()
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w") as fh:
            json.dump(self.data, fh, indent=1, default=str)


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---------- the steps ----------

def clone(run, base_save=BASE_SAVE, *, runner=None, python=None):
    """A fresh pruned CAREER-TUNE-<run> from the baseline (re-cloning is the 'fresh save' reset)."""
    runner, python = runner or subprocess.run, python or sys.executable
    return _run_cmd(runner, [python, "-m", "tools.madden_pilot", "clone-save", "--from", base_save,
                             "--to", save_for(run)], "clone save")


def release(run, *, runner=None, python=None, run_dir=None):
    """Leave whatever franchise the game is inside, so the next step starts on CURRENT FRANCHISES.

    A pilot run that stops (an unknown screen, a timeout) leaves Madden inside the franchise, and
    the next `sim-season` cannot load from there: it is already in one and refuses to quit a
    franchise it did not load. Best effort — a stopped quit is ignored here and the step that
    follows reports whatever is really wrong. No-op (one look) when already on the list."""
    runner, python = runner or subprocess.run, python or sys.executable
    cmd = [python, "-m", "tools.madden_pilot", "quit", "--franchise", "TUNE-" + run]
    if run_dir:
        cmd += ["--run-dir", str(run_dir)]
    proc = runner(cmd, cwd=ROOT, capture_output=True, text=True, env=None)
    res = _last_json_object(proc.stdout or "")
    if res is None:
        return {"status": "stopped", "why": "the game is not on a screen the pilot can leave from"}
    if proc.returncode != 0 and res.get("status") == "ok":
        # The pilot's exit code is 0 exactly when its status is ok/pass/done (`__main__._exit_code`),
        # so an `ok` behind a non-zero exit is a borrowed record, not this quit's (M-3278 NEW-1).
        tail = ((proc.stdout or "") + (proc.stderr or ""))[-1500:]
        raise StepFailed(f"quit failed (exit {proc.returncode}): {' '.join(map(str, cmd))}\n{tail}")
    return res


def sim(run, to, *, in_place=False, quit=True, runner=None, python=None, run_dir=None):
    """Sim forward with the pilot until `to` ('regular-season-end' or 'playoffs-end').

    The regular season is simmed with `quit=False` so the postseason run can continue in the
    same loaded franchise (`in_place`), which saves a full load. `--auto` is explicit: the
    stepped pilot is one step per call by default (PILOT_STEP_ADVANCE_PLAN §8 D3=A), and a
    batch caller is the one place that wants the whole bounded loop in one process."""
    runner, python = runner or subprocess.run, python or sys.executable
    cmd = [python, "-m", "tools.madden_pilot", "sim-season", "--save", save_for(run), "--to", to, "--auto"]
    if in_place:
        cmd += ["--franchise", "TUNE-" + run]
    if not quit:
        cmd.append("--no-quit")
    if run_dir:
        cmd += ["--run-dir", str(run_dir)]
    before = _handback_stamp(run_dir)   # an unchanged file afterwards is a previous attempt's
    try:
        return _run_cmd(runner, cmd, f"sim {to}")
    except StepFailed as exc:
        raise StepFailed(f"{exc}{_handback_note(run_dir, previous=before)}") from exc


def _last_json_object(text):
    """The last complete JSON object carrying a `status` in `text`, or None.

    The pilot prints progress lines before its result, and a progress line can carry a `{` (a
    screen name, a path, and the ntfy summary's `to {'year': …}` repr), so
    `json.loads(text[text.index("{"):])` — what this used to do — started one object too early and
    raised on a well-formed run: `advance failed (exit 0)` on an advance whose own receipt said
    `status: ok` (2026-11-30, the p5loop pilot). Scanning every `{` and keeping the object that
    ends furthest finds the result wherever it sits, and ignoring the trailing output after it is
    deliberate: `raw_decode` stops at the end of the object.

    Two rules, both M-3229 MEDIUM-1: `raw_decode(text[i:])` reports its `end` **relative to the
    slice**, so the key has to be the absolute `i + end` — keying on `end` alone kept the LONGEST
    object, and an earlier, longer `ok` line beat the final `stopped` (a failed advance read as
    ok). And only a dict with a `status` key is a result: a killed pilot's truncated stdout leaves
    complete nested dicts behind (`from`, `to`, a preflight check), which used to be returned as
    the advance's result — no `status`, no error and no tail. Returning None sends `advance` down
    its raise path (the tail, `StepFailed`) and `release` to `stopped`.

    One more rule, M-3278 NEW-1: only a **top-level** object counts (`i == 0` or a `{` at the
    start of a line). The pilot prints its result as `json.dumps(result, indent=1)` on a line of
    its own (`tools/madden_pilot/__main__.py`, `out(...)`), so every nested object — and every
    `{` inside a progress or ntfy line — starts after a space. The result nests
    `save_sha.last_run = {status, job, run_dir, time}` (`jobs.py`), which carries the **previous**
    run's status: a stdout killed inside a ~150-byte window right after that object returned it,
    and an `ok` with `to: None` ended the season mid-year and ran OFFSEASON_START on a mid-season
    save (16 of 4,619 real-receipt cuts; the 361 real receipts still parse 361 of 361)."""
    decoder = json.JSONDecoder()
    best = None          # (absolute end offset, object)
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        if i and text[i - 1] != "\n":
            continue     # a nested object, not the indent=1 result (M-3278 NEW-1)
        try:
            obj, end = decoder.raw_decode(text[i:])
        except ValueError:
            continue
        if not isinstance(obj, dict) or "status" not in obj:
            continue
        # The result is the OUTERMOST object that ends last: an inner dict decodes too (a nested
        # `{"year": …}` does), so a plain "keep the last one" returns the innermost instead. The
        # outer object ends furthest; on a tie the later start wins, which is the last one.
        if best is None or i + end >= best[0]:
            best = (i + end, obj)
    return best[1] if best else None


def advance(run, *, runner=None, python=None, run_dir=None, allow_changed_save=False, year=None):
    """Advance exactly one stop and quit to the franchise list; returns the pilot's result dict.

    The pilot exits 1 on a stop (an uncatalogued screen) and 2 on an unknown; those still carry
    a result and a stop.json with the screenshot, so the loop records them and ends instead of
    failing — an unknown screen is exactly what the catalog has to be extended with next. Its exit
    code is 0 exactly when the result's status is ok (`__main__._exit_code`), so an `ok` behind a
    non-zero exit is a borrowed record and is treated as no result, tail and all (M-3278 NEW-1). With
    the stepped pilot (PILOT_STEP_ADVANCE_PLAN D4=A) a hand-back is exit 2 and `handback.json`,
    so its screen, reason and screenshot are added to the result when the pilot left the
    stdout JSON without them.

    `allow_changed_save` passes the pilot's own escape hatch through, for a clone that a person
    had to sync by hand between two of the loop's steps (the 2026 offseason of `p5loop3` on
    2026-12-01: the free-agency and UDFA live events cannot be cleared by the pilot's route, so
    the autosave was copied over the named save by hand; the pilot then records the sha it sees
    and the next advance is guarded again). It is off by default: a loop that always allowed a
    foreign write could not tell one from the league office's own.

    `year` is the season the walk means to advance (audit-c1 M-4446 run-driver MED): the pilot
    refuses a save whose own header names another year before it loads or presses anything, so a
    resumed year loop cannot walk the next season under the last one's label (M-4438)."""
    runner, python = runner or subprocess.run, python or sys.executable
    cmd = [python, "-m", "tools.madden_pilot", "advance", "--save", save_for(run), "--auto"]
    if allow_changed_save:
        cmd.append("--allow-changed-save")
    if year is not None:
        cmd += ["--year", str(int(year))]
    if run_dir:
        cmd += ["--run-dir", str(run_dir)]
    proc = runner(cmd, cwd=ROOT, capture_output=True, text=True, env=None)
    text = proc.stdout or ""
    res = _last_json_object(text)
    if res is not None and proc.returncode != 0 and res.get("status") == "ok":
        # `_exit_code` returns 0 for an `ok` result, so an `ok` on a non-zero exit is never this
        # advance's own receipt: drop it and fail below, tail and all (M-3278 NEW-1).
        res = None
    if res is None:
        tail = (text + (proc.stderr or ""))[-1500:]
        raise StepFailed(f"advance failed (exit {proc.returncode}): {' '.join(map(str, cmd))}\n{tail}"
                         f"{_handback_note(run_dir)}")
    res["returncode"] = proc.returncode
    if proc.returncode != 0:
        handback = _read_handback(run_dir)
        if handback:
            res["handback"] = handback
            for key in ("screen", "reason", "screenshot"):
                if not res.get(key) and handback.get(key):
                    res[key] = handback[key]
    return res


def ingest(run, *, runner=None, python=None, environ=None, auto_init=True, saves_dir=None):
    """Ingest the clone into madden_tune_<run>: weekly engines, league office, no articles, no freeze."""
    runner, python = runner or subprocess.run, python or sys.executable
    save_path = os.path.join(saves_dir or SAVES_DIR, save_for(run))
    cmd = [python, "-m", "pipeline.watch_save", save_path, "--once", "--dsn", dsn_for(run),
           "--no-articles", "--no-freeze"]
    if auto_init:
        cmd.append("--auto-init")
    result = _run_cmd(runner, cmd, f"ingest into {db_for(run)}", env=_ingest_env(environ))
    # The clone's sha guard follows Mu's own write (JR 2026-11-19 D36, audit-c1 M-2160 F1): the
    # league office replaces the clone with its verified decisions, so the next `advance` reads
    # `unchanged` instead of being refused. The league office records that write itself (it is the
    # only writer inside an ingest), and its record is checked against the clone it started from.
    # This loop deliberately records nothing: it cannot tell the league office's write from a
    # foreign edit that landed between the advance and the ingest, so a record here would bless the
    # foreign bytes as Mu's (audit-10 M-2214 N1) — the ingest that wrote nothing is exactly the
    # case that laundered them.
    return result


def snapshot(run, out_path, *, runner=None, saves_dir=None):
    """pc_save_reader.mjs on the clone, for the report."""
    runner = runner or subprocess.run
    save_path = os.path.join(saves_dir or SAVES_DIR, save_for(run))
    return _run_cmd(runner, ["node", READER, save_path, "--out", str(out_path)], "save reader")


def _seed_week_personality(run, snap_path, save_season, week, *, environ=None, connect=None):
    """Run tick-1 personality steps (producers, coach promises, trade requests) on the seeded week when missing.

    `ingest-clone` runs `--auto-init` before the operator's switchboard modes exist — or returns `same_week`
    when the operator pre-created the tuning DB to set modes before `season_loop` — so tick 1 would otherwise
    be missing from `relationship_producer_runs` (M-3795 item 5). Idempotent and best-effort.
    """
    from pipeline import watch_save as ws
    dsn = dsn_for(run)
    prev_no_llm = os.environ.get("MU_NO_LLM")
    target_no_llm = (environ or {}).get("MU_NO_LLM") or prev_no_llm or "1"
    os.environ["MU_NO_LLM"] = target_no_llm
    try:
        modes = ws.personality_modes(dsn)
        if connect is None:
            import psycopg
            connect = psycopg.connect
        have_prod = have_promise = have_tr = False
        with connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("SELECT to_regclass('relationship_producer_runs') IS NOT NULL")
            if cur.fetchone()[0]:
                cur.execute("SELECT 1 FROM relationship_producer_runs WHERE season = %s AND tick = %s LIMIT 1",
                            (save_season, week))
                have_prod = cur.fetchone() is not None
            cur.execute("SELECT to_regclass('agent_loop_decisions') IS NOT NULL")
            if cur.fetchone()[0]:
                cur.execute("SELECT 1 FROM agent_loop_decisions WHERE season = %s AND tick = %s "
                            "AND persona_type = 'coach' AND kind IN ('PROMISE', 'PROMISE_REVIEW') LIMIT 1",
                            (save_season, week))
                have_promise = cur.fetchone() is not None
            cur.execute("SELECT to_regclass('personality_shadow_summaries') IS NOT NULL")
            if cur.fetchone()[0]:
                cur.execute("SELECT 1 FROM personality_shadow_summaries WHERE feature = 'trade_requests' "
                            "AND season = %s AND (summary->'ticks') ? %s LIMIT 1",
                            (save_season, str(week)))
                have_tr = cur.fetchone() is not None
        out = {}
        if not have_prod:
            out["relationship_producers"] = ws.step_relationship_producers(
                snap_path, save_season, dsn=dsn, modes=modes, connect=connect)
        if not have_promise:
            out["coach_promises"] = ws.step_coach_promises(
                snap_path, save_season, dsn=dsn, modes=modes, connect=connect)
        if not have_tr:
            out["trade_requests"] = ws.step_trade_requests(
                snap_path, save_season, dsn=dsn, modes=modes, connect=connect)
        return out
    except Exception as exc:      # noqa: BLE001 - never fail the seeded week on optional personality steps
        print(f"[WARN] seed-week personality steps failed for {run}: {exc}", flush=True)
        return {"error": str(exc)}
    finally:
        if prev_no_llm is None:
            os.environ.pop("MU_NO_LLM", None)
        else:
            os.environ["MU_NO_LLM"] = prev_no_llm


def plan_seed_week(run, *, runner=None, python=None, run_dir=None, environ=None, saves_dir=None,
                   seed_personality_fn=None):
    """Plan the week the tuning database was seeded at, so the season does not start one week late.

    The `--auto-init` load that creates the database cannot run the league office — it happens before the
    neutral progression bootstrap the office needs — and a second ingest of the same week is a no-op
    (`same_week`), so `season_loop` used to leave the clone's own week unplanned: a week-1 base ran weeks
    2-18, 17 of 18 (TUNING_LEAGUE.md §6a, "Week 1 is not planned"). This runs the office for that one week
    directly — the route the docs name for closing the gap — so a week-1 base plans weeks 1-18 and the walk
    below starts at week 2 with week 1 already WRITTEN (JR, 2026-12-01).

    Only a regular-season week is planned here: an offseason or preseason base belongs to the stage loop,
    which plans those stages itself. A failure is a warning, never a failed season — the week then stays
    unplanned, which is exactly the old behaviour and what A4's seed-week rule covers
    (`decision_compare.weekly_shortfall`).

    The child runs with `MU_NO_LLM=1` unless the operator set it (`watch_save`'s rule for a `madden_tune_*`
    destination): every other league-office call in the loop goes through `pipeline.watch_save`, which sets it,
    and this one is made directly. Without it the office's persona, rationale, talk and scouting seams called a
    model 370 times on one seeded week (audit M-3253 HIGH-3, `TUNING_LEAGUE.md` §6a "No model calls").

    Success is the office's own word: `status: "WRITTEN"` in the report it prints. `pipeline.league_office`
    exits 0 after a FAILED run (a save_writer refusal, a read-back mismatch, the save changing mid-run), so the
    exit code alone read a failed week as `plan-seed-week:ok` (audit M-3253 HIGH-4)."""
    custom_runner = runner is not None
    runner, python = runner or subprocess.run, python or sys.executable
    snap_path = os.path.join(str(run_dir or os.path.join(SEASONS_DIR, run)), "seed_snapshot.json")
    try:
        snapshot(run, snap_path, runner=runner, saves_dir=saves_dir)
        with open(snap_path) as fh:
            snap = json.load(fh)
    except Exception as e:                                 # noqa: BLE001 - a warning, never a failed season
        return {"status": "failed", "error": f"could not read the seeded save: {e}"}
    season = snap.get("season") or {}
    stage = str(season.get("stage") or "").lower()
    if season.get("week_type") != "RegularSeason" or stage in ("offseason", "preseason"):
        return {"status": "skipped", "why": f"the seeded save is not at a regular-season week "
                                            f"({stage or season.get('week_type')!r})"}
    seed_season = season.get("calendar_year")
    seed_week = season.get("week_index", 0) + 1
    p_fn = seed_personality_fn or (None if custom_runner else _seed_week_personality)
    pers = p_fn(run, snap_path, seed_season, seed_week, environ=environ) if p_fn is not None else None
    cmd = [python, "-m", "pipeline.league_office", "--snapshot", snap_path,
           "--save", os.path.join(saves_dir or SAVES_DIR, save_for(run)), "--dsn", dsn_for(run),
           "--stage", "REGULAR_WEEK", "--confirm-franchise-closed"]
    env = _ingest_env(environ)
    if not env.get("MU_NO_LLM"):
        # an exported but empty MU_NO_LLM= is the same as unset: the model seams read "" as calls
        # allowed (audit M-3275 LOW-B); an explicit "0" is still the operator's override
        env["MU_NO_LLM"] = "1"                             # a tuning week spends no API budget (P2-07)

    def _with_pers(payload):
        if pers is not None:
            payload["personality"] = pers
        return payload

    try:
        proc = _run_cmd(runner, cmd, "plan the seed week", env=env)
    except StepFailed as exc:
        return _with_pers({"status": "failed", "error": str(exc)[-600:]})
    rep = _last_json_object(proc.stdout or "")
    status = (rep or {}).get("status")
    if status != "WRITTEN":
        detail = (rep or {}).get("error") or f"the league office ended {status or 'without a status'}"
        return _with_pers({"status": "failed", "error": detail[-600:]})
    return _with_pers({"status": "ok", "season": seed_season, "week": seed_week})


# ---------- the walks ----------

def walk_season(run, *, runner=None, python=None, max_weeks=MAX_SEASON_STOPS, work_dir=None, environ=None,
                saves_dir=None, progress=None, allow_changed_save=False, run_status_reader=None,
                week_status_reader=None, year=None):
    """The week-by-week season (P2-10): one advance and one ingest per stop, regular season AND playoffs.

    Each stop is one `tools.madden_pilot advance` (it quits to the franchise list) followed by one ingest of
    that save, which runs the weekly engines and the league office and writes Mu's decisions into the save
    with the franchise closed. The stop is the advance's own `to` header: `WEEK` + a week number for the
    regular season, a round name for the playoffs.

    The walk ends after the advance that leaves the season: it lands on the offseason's first stop,
    which the pilot spells `to` `{phase "OFFSEASON"}` with `stop "STAFF"` (`p5loop3/week_01-4`) or the
    save-fallback `{year: null, phase "STAFF"}` (`p5loop3/week_06-4`, `p5loopd/week_16`) — two
    spellings of one boundary, which `in_season` reads alike (M-3278 NEW-2).
    That last stop is NOT ingested here: the caller snapshots the season first and ingests it afterwards, so
    the report is taken while the save still holds the season's games (Madden rolls the per-game tables over
    at the new league year).

    Returns the stop records, each with its own step times (`advance_s`, `ingest_s`). The last one says
    whether the season reached its end — `status` "ok" and a `to` outside the season — or the pilot stopped
    on an uncatalogued screen, whose screenshot is in that stop's run dir. `max_weeks` is a safety cap and a
    deliberate partial run (`--max-weeks 3` for a live proof): it ends the walk like a stop, not an error,
    and `--resume` carries on from the record.

    `year` is the season being walked (audit-c1 M-4446 run-driver MED): every advance is passed
    `--year`, so the pilot refuses a save whose own header names another year before it loads or
    presses anything. A resumed year loop therefore cannot walk the next season under the last
    one's label (M-4438)."""
    runner, python = runner or subprocess.run, python or sys.executable
    stops = []
    for n in range(1, max_weeks + 1):
        run_dir = fresh_run_dir(work_dir, f"week_{n:02d}")
        release(run, runner=runner, python=python,
                run_dir=os.path.join(run_dir, "release") if run_dir else None)
        t0 = time.time()
        res = advance(run, runner=runner, python=python, run_dir=run_dir,
                      allow_changed_save=allow_changed_save,
                      **({"year": year} if year is not None else {}))
        res["advance_s"] = round(time.time() - t0, 1)
        stops.append(res)
        if res.get("status") != "ok":
            if _save_changed_during_stop(res):
                _handle_changed_save_stop(
                    run, res, runner=runner, python=python, run_dir=run_dir,
                    environ=environ, saves_dir=saves_dir,
                    run_status_reader=run_status_reader, week_status_reader=week_status_reader,
                )
            if progress is not None:
                progress.stop(n, res)
            break
        if not in_season((res.get("to") or {}).get("phase")):
            if progress is not None:
                progress.stop(n, res)                    # where the season ended, for the next resume
            break                                        # the season is over: the caller ingests this stop
        stop_name = (res.get("to") or {}).get("phase") or "WEEK"
        try:
            prev_run_id = _max_league_office_run_id(run) if runner is None else 0
        except LeagueOfficeUnreadableError as exc:
            res["status"] = "failed"
            res["kind"] = "LeagueOfficeUnreadable"
            res["reason"] = f"{stop_name} {exc}"
            if progress is not None:
                progress.stop(n, res)
            break
        t1 = time.time()
        ingest(run, runner=runner, python=python, auto_init=False, environ=environ, saves_dir=saves_dir)
        res["ingest_s"] = round(time.time() - t1, 1)
        if not _check_post_ingest_runs(
            run, res, stop_name, prev_run_id,
            run_status_reader=run_status_reader, runner=runner,
            week_status_reader=week_status_reader,
        ):
            if progress is not None:
                progress.stop(n, res)
            break
        if progress is not None:
            progress.stop(n, res)
    return stops


def season_finished(stops):
    """True when the last advance landed outside the season (the caller may snapshot and let Mu write)."""
    last = stops[-1] if stops else None
    return bool(last and last.get("status") == "ok"
                and not in_season((last.get("to") or {}).get("phase")))


def offseason_finished(stops):
    """True when the offseason walk ended with an ok stop reaching the next regular season."""
    if not stops:
        return True
    last = stops[-1]
    return (last.get("status") == "ok"
            and str((last.get("to") or {}).get("phase", "")).upper() == "WEEK")


def _violation_key(v):
    return v.get("key") or v.get("message") or str(v)


def _violation_base_and_val(key):
    """Return (base_key, signed_value) for I1/I4 so same-sign improving violations don't raise."""
    parts = str(key).split(":")
    if len(parts) >= 3 and parts[0] in ("I1", "I4"):
        try:
            return f"{parts[0]}:{parts[1]}", int(parts[2])
        except ValueError:
            pass
    return str(key), 1


def _read_roster_snapshot(save_path, out_path=None):
    proc = subprocess.run(["node", READER, save_path, *(["--out", out_path] if out_path else [])],
                          capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return None
    return json.loads(open(out_path).read() if out_path else proc.stdout)


class LeagueOfficeUnreadableError(RuntimeError):
    """Raised when `league_office_runs` cannot be queried (missing psycopg or DB error)."""


def _max_league_office_run_id(run):
    try:
        import psycopg
    except ImportError as exc:
        raise LeagueOfficeUnreadableError("psycopg is not installed") from exc
    try:
        with psycopg.connect(dsn_for(run), options="-c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COALESCE(MAX(id), 0) FROM league_office_runs")
                row = cur.fetchone()
                return int(row[0]) if row and row[0] is not None else 0
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("league_office_runs max(id) query failed: %s", exc)
        raise LeagueOfficeUnreadableError(f"league_office_runs max(id) query failed: {exc}") from exc


def _read_league_office_runs(run, *, after_run_id=None):
    """Return league_office_runs rows created after `after_run_id` (read-only), or raise LeagueOfficeUnreadableError."""
    try:
        import psycopg
    except ImportError as exc:
        raise LeagueOfficeUnreadableError("psycopg is not installed") from exc
    try:
        with psycopg.connect(dsn_for(run), options="-c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                if after_run_id is None:
                    cur.execute(
                        "SELECT id, stage, season, week, status, error FROM league_office_runs ORDER BY id DESC LIMIT 1"
                    )
                else:
                    cur.execute(
                        """SELECT id, stage, season, week, status, error
                           FROM league_office_runs
                           WHERE id > %s
                           ORDER BY id ASC""",
                        (after_run_id,),
                    )
                return [
                    {"id": r[0], "stage": r[1], "season": r[2], "week": r[3], "status": r[4], "error": r[5]}
                    for r in cur.fetchall()
                ]
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("league_office_runs status query failed: %s", exc)
        raise LeagueOfficeUnreadableError(f"league_office_runs status query failed: {exc}") from exc


def _latest_league_office_run_for_week(run, season, stage, week):
    """Return the latest league_office_runs row for `(season, stage, week)` (read-only), or None."""
    try:
        import psycopg
    except ImportError as exc:
        raise LeagueOfficeUnreadableError("psycopg is not installed") from exc
    try:
        with psycopg.connect(dsn_for(run), options="-c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT id, stage, season, week, status, error
                       FROM league_office_runs
                       WHERE season = %s AND stage = %s AND week = %s
                       ORDER BY id DESC LIMIT 1""",
                    (season, stage, week),
                )
                r = cur.fetchone()
                if not r:
                    return None
                return {"id": r[0], "stage": r[1], "season": r[2], "week": r[3], "status": r[4], "error": r[5]}
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("league_office_runs week query failed: %s", exc)
        raise LeagueOfficeUnreadableError(f"league_office_runs week query failed: {exc}") from exc


def _save_changed_during_stop(res):
    """True when `res` carries distinct `save_sha256` and `save_sha256_after`."""
    before = res.get("save_sha256")
    after = res.get("save_sha256_after")
    return bool(before and after and before != after)


def _save_stage_info(run, *, runner=None, run_dir=None, saves_dir=None, snap_name="resume_snapshot.json"):
    """Snapshot the save and return `(snap_path, season, stage, week)`."""
    from pipeline import league_office as lo
    snap_path = os.path.join(str(run_dir or os.path.join(SEASONS_DIR, run)), snap_name)
    os.makedirs(os.path.dirname(snap_path), exist_ok=True)
    snapshot(run, snap_path, runner=runner, saves_dir=saves_dir)
    with open(snap_path) as fh:
        snap = json.load(fh)
    stage, _ = lo.stage_and_wave(snap)
    return snap_path, lo.league_season(snap, stage), stage, lo.league_week(snap, stage)


def _plan_stage_on_save(run, snap_path, stage, *, runner=None, python=None, environ=None, saves_dir=None):
    """Run `pipeline.league_office` for `stage` on the current save and require `status == 'WRITTEN'`."""
    runner, python = runner or subprocess.run, python or sys.executable
    cmd = [python, "-m", "pipeline.league_office", "--snapshot", snap_path,
           "--save", os.path.join(saves_dir or SAVES_DIR, save_for(run)), "--dsn", dsn_for(run),
           "--stage", stage, "--confirm-franchise-closed"]
    env = _ingest_env(environ)
    if not env.get("MU_NO_LLM"):
        env["MU_NO_LLM"] = "1"
    proc = _run_cmd(runner, cmd, f"plan {stage}", env=env)
    rep = _last_json_object(proc.stdout or "")
    status = (rep or {}).get("status")
    if status != "WRITTEN":
        detail = (rep or {}).get("error") or f"league office ended {status or 'without a status'}"
        raise StepFailed(f"{stage} replan failed ({status or 'unknown'}): {detail[-600:]}")
    return rep


def _require_quit_ok(rel):
    if rel.get("status") == "ok":
        return
    why = rel.get("reason") or rel.get("why") or "not on FRANCHISE_LIST"
    screen = rel.get("screen") or "unknown"
    raise StepFailed(
        f"quit did not reach FRANCHISE_LIST (status={rel.get('status')}, screen={screen}; "
        f"franchise may still be open if Madden is running): {why}"
    )


def _ensure_current_week_planned(run, *, runner=None, python=None, run_dir=None, environ=None,
                                 saves_dir=None, run_status_reader=None, week_status_reader=None,
                                 force_ingest=False):
    """Ensure the save's current `(season, stage, week)` has a `WRITTEN` `league_office_runs` row.

    Quits any loaded franchise via `release()` first (requiring `status == 'ok'` on `FRANCHISE_LIST`
    before touching the save). If the row is missing, ingests the save first; if still missing or
    `FAILED`, replans directly via `pipeline.league_office`. Returns the stage read from the save
    (or `None` when skipped under legacy mocks), and raises `StepFailed` on any failure so the
    caller never advances an unplanned or failed week or writes while Madden holds the franchise.
    """
    release_name = "release-changed-save" if force_ingest else "release-resume"
    if week_status_reader is None and run_status_reader is None and runner is not None:
        if force_ingest:
            rel = release(run, runner=runner, python=python,
                          run_dir=fresh_run_dir(run_dir, release_name))
            _require_quit_ok(rel)
            ingest(run, runner=runner, python=python, auto_init=False, environ=environ, saves_dir=saves_dir)
        return None
    rel = release(run, runner=runner, python=python,
                  run_dir=fresh_run_dir(run_dir, release_name))
    _require_quit_ok(rel)
    try:
        snap_path, season, stage, week = _save_stage_info(
            run, runner=runner, run_dir=run_dir, saves_dir=saves_dir,
        )
    except Exception as exc:  # noqa: BLE001
        raise StepFailed(f"could not read save stage before advance: {exc}") from exc
    reader = week_status_reader or _latest_league_office_run_for_week
    try:
        row = reader(run, season, stage, week)
    except LeagueOfficeUnreadableError as exc:
        raise StepFailed(str(exc)) from exc
    if row is None or force_ingest:
        ingest(run, runner=runner, python=python, auto_init=False, environ=environ, saves_dir=saves_dir)
        try:
            row = reader(run, season, stage, week)
        except LeagueOfficeUnreadableError as exc:
            raise StepFailed(str(exc)) from exc
    if row is None or row.get("status") != "WRITTEN":
        _plan_stage_on_save(
            run, snap_path, stage, runner=runner, python=python, environ=environ, saves_dir=saves_dir,
        )
    return stage


def _handle_changed_save_stop(run, res, *, runner=None, python=None, run_dir=None, environ=None,
                              saves_dir=None, run_status_reader=None, week_status_reader=None):
    """Quit, capture, ingest, and plan the save when a non-ok stop changed `save_sha256` (M-3760)."""
    orig_status = res.get("status", "stop")
    orig_kind = res.get("kind")
    orig_reason = res.get("reason")
    try:
        _ensure_current_week_planned(
            run, runner=runner, python=python, run_dir=run_dir, environ=environ,
            saves_dir=saves_dir, run_status_reader=run_status_reader,
            week_status_reader=week_status_reader, force_ingest=True,
        )
        res["save_changed_ingested"] = True
    except StepFailed as exc:
        if orig_kind is not None:
            res["pilot_kind"] = orig_kind
        if orig_reason is not None:
            res["pilot_reason"] = orig_reason
        res["status"] = "failed"
        res["kind"] = "LeagueOfficeFailed"
        res["reason"] = f"save changed during {orig_status} and ingest/plan failed: {exc}"


def _check_post_ingest_runs(run, res, stop_name, prev_run_id, *, run_status_reader=None, runner=None,
                            seen_written_stops=None, week_status_reader=None):
    """Verify `league_office_runs` after an advance+ingest; mutates `res` and returns False on failure."""
    if run_status_reader is None and runner is not None:
        return True
    reader = run_status_reader or _read_league_office_runs
    try:
        new_runs = reader(run, after_run_id=prev_run_id)
    except LeagueOfficeUnreadableError as exc:
        res["status"] = "failed"
        res["kind"] = "LeagueOfficeUnreadable"
        res["reason"] = f"{stop_name} {exc}"
        return False
    bad = next((r for r in (new_runs or ()) if r.get("status") != "WRITTEN"), None)
    if bad is not None:
        err = bad.get("error") or f"status={bad.get('status')}"
        res["status"] = "failed"
        res["kind"] = "LeagueOfficeFailed"
        res["reason"] = f"{stop_name} league office {bad.get('stage')} {bad.get('status')}: {err}"
        return False
    is_week_step = (
        in_season((res.get("to") or {}).get("phase"))
        or in_season(stop_name)
    )
    is_required_offseason = (
        str(stop_name).upper() in ("RE-SIGN", "DRAFT", "RECAP_UDFA")
        and str(stop_name).upper() not in (seen_written_stops if seen_written_stops is not None else set())
    )
    if not new_runs and (is_week_step or is_required_offseason):
        res["status"] = "failed"
        res["kind"] = "LeagueOfficeMissing"
        res["reason"] = f"{stop_name} produced no league_office_runs row"
        return False
    if week_status_reader is not None or runner is None:
        week_run = next(
            (r for r in reversed(new_runs or ())
             if r.get("stage") in ("REGULAR_WEEK", "PLAYOFF_WEEK") and r.get("status") == "WRITTEN"),
            None,
        )
        if is_week_step and str(stop_name).upper() != "PRO BOWL" and week_run is None:
            res["status"] = "failed"
            res["kind"] = "LeagueOfficeMissing"
            res["reason"] = f"{stop_name} produced no WRITTEN REGULAR_WEEK/PLAYOFF_WEEK league_office_runs row"
            return False
        if week_run is not None:
            cur_season, cur_week, cur_stage = week_run.get("season"), week_run.get("week"), week_run.get("stage")
            if cur_season is None or cur_week is None:
                res["status"] = "failed"
                res["kind"] = "LeagueOfficeMissing"
                res["reason"] = f"{cur_stage} run {week_run.get('id')} has no (season, week) to verify prior week"
                return False
            check_week = None
            if cur_stage == "REGULAR_WEEK" and int(cur_week) >= 2:
                check_week = int(cur_week) - 1
            elif cur_stage == "PLAYOFF_WEEK" and int(cur_week) == 19:
                check_week = 18
            if check_week is not None:
                try:
                    prev_row = (week_status_reader or _latest_league_office_run_for_week)(
                        run, cur_season, "REGULAR_WEEK", check_week,
                    )
                except LeagueOfficeUnreadableError as exc:
                    res["status"] = "failed"
                    res["kind"] = "LeagueOfficeUnreadable"
                    res["reason"] = f"WEEK {check_week} {exc}"
                    return False
                if prev_row is None or prev_row.get("status") != "WRITTEN":
                    res["status"] = "failed"
                    res["kind"] = "LeagueOfficeMissing"
                    res["reason"] = (
                        f"WEEK {check_week} ({cur_season}) had no WRITTEN league_office_runs row before advance"
                    )
                    return False
    if seen_written_stops is not None:
        for r in (new_runs or ()):
            if r.get("status") == "WRITTEN":
                seen_written_stops.add(str(stop_name).upper())
    return True


def _expected_picks_for_recap(run, snap, *, after_run_id=None):
    """Return DRAFT's planned picks when this ingest's WRITTEN run is lo.UDFA, else None."""
    try:
        import psycopg
    except ImportError:
        return None
    try:
        from pipeline import league_office as lo
        with psycopg.connect(dsn_for(run), options="-c default_transaction_read_only=on") as conn:
            with conn.cursor() as cur:
                if after_run_id is None:
                    cur.execute(
                        "SELECT stage, season, status FROM league_office_runs ORDER BY id DESC LIMIT 1"
                    )
                    last = cur.fetchone()
                    if not last or last[0] != lo.UDFA or last[2] != "WRITTEN":
                        return None
                    season = last[1]
                else:
                    cur.execute(
                        """SELECT stage, season FROM league_office_runs
                           WHERE id > %s AND status = 'WRITTEN'
                           ORDER BY id DESC LIMIT 1""",
                        (after_run_id,),
                    )
                    last = cur.fetchone()
                    if not last or last[0] != lo.UDFA:
                        return None
                    season = last[1]
                cur.execute(
                    """SELECT summary->'draft_plan' FROM league_office_runs
                       WHERE season = %s AND stage = %s AND status = 'WRITTEN' AND summary ? 'draft_plan'
                       ORDER BY id DESC LIMIT 1""",
                    (season, lo.DRAFT),
                )
                row = cur.fetchone()
                return row[0] if row and row[0] else None
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("_expected_picks_for_recap query failed: %s", exc)
        return None


def verify_roster_integrity(snap, expected_picks=None, *, baseline_keys=None):
    """Raise StepFailed if a save snapshot adds roster_integrity (I1-I5) violations or misplaces Mu picks (M-3557)."""
    ri = (snap or {}).get("roster_integrity")
    violations = (ri.get("violations") or []) if isinstance(ri, dict) and ri.get("ok") is False else []
    if baseline_keys is None:
        pre_existing, added = [], violations
    else:
        baseline_vals = {}
        for k in baseline_keys:
            base, val = _violation_base_and_val(k)
            baseline_vals.setdefault(base, []).append(val)
        pre_existing, added = [], []
        for v in violations:
            base, val = _violation_base_and_val(_violation_key(v))
            old_vals = baseline_vals.get(base, ())
            if any(val * old > 0 and abs(val) <= abs(old) for old in old_vals):
                pre_existing.append(v)
            else:
                added.append(v)
    if pre_existing:
        sample = "; ".join(v.get("message") or str(v) for v in pre_existing[:5])
        logging.getLogger(__name__).warning(
            "roster_integrity: %d pre-existing violations: %s", len(pre_existing), sample
        )
    if added:
        sample = "; ".join(v.get("message") or str(v) for v in added[:5])
        raise StepFailed(f"roster_integrity failed ({len(added)} violations): {sample}")
    if expected_picks:
        by_pgid = players_by_pgid(snap, on_ambiguous="skip")
        for pk in expected_picks:
            g = pk.get("pgid")
            want_team = pk.get("team_index")
            row = by_pgid.get(g)
            if not row or row.get("status") != "Signed" or row.get("team_index") != want_team:
                raise StepFailed(
                    f"draft pick pgid {g} expected Signed on team {want_team}, "
                    f"got {row and (row.get('status'), row.get('team_index'))}"
                )
    return {_violation_key(v) for v in violations}


def walk_offseason(run, *, runner=None, python=None, max_stops=14, work_dir=None, environ=None,
                   saves_dir=None, allow_changed_save=False, run_status_reader=None,
                   week_status_reader=None):
    """The P2-03 stage loop: advance one stop, ingest it, repeat until the next regular season.

    The stops are the eight offseason stages, the preseason weeks and the cut day; the loop ends
    when an advance lands on a regular-season week (2027 week 1). The preseason weeks carry no
    phase word of their own on the hub — it reads "2027. WEEK 1", the same as a regular-season
    week — so the stop comes from the save (`PRESEASON_<n>`)."""
    stops = []
    seen_written_stops = set()
    save_path = os.path.join(saves_dir or SAVES_DIR, save_for(run))
    baseline_keys = set()
    if runner is None and os.path.exists(save_path):
        base_snap = _read_roster_snapshot(save_path)
        if base_snap:
            baseline_keys = {_violation_key(v) for v in ((base_snap.get("roster_integrity") or {}).get("violations") or [])}
    for n in range(1, max_stops + 1):
        run_dir = fresh_run_dir(work_dir, f"stop_{n:02d}")
        release(run, runner=runner, python=python, run_dir=os.path.join(run_dir, "release") if run_dir else None)
        res = advance(run, runner=runner, python=python, run_dir=run_dir,
                      allow_changed_save=allow_changed_save)
        stops.append(res)
        if res.get("status") != "ok":
            if _save_changed_during_stop(res):
                _handle_changed_save_stop(
                    run, res, runner=runner, python=python, run_dir=run_dir,
                    environ=environ, saves_dir=saves_dir,
                    run_status_reader=run_status_reader, week_status_reader=week_status_reader,
                )
            break
        stop_name = (
            (res.get("to") or {}).get("stop")
            or (res.get("from_stop") or {}).get("stop")
            or (res.get("to") or {}).get("phase")
            or "offseason"
        )
        try:
            prev_run_id = _max_league_office_run_id(run) if runner is None else 0
        except LeagueOfficeUnreadableError as exc:
            res["status"] = "failed"
            res["kind"] = "LeagueOfficeUnreadable"
            res["reason"] = f"{stop_name} {exc}"
            break
        ingest(run, runner=runner, python=python, auto_init=n == 1, environ=environ, saves_dir=saves_dir)
        if not _check_post_ingest_runs(
            run, res, stop_name, prev_run_id,
            run_status_reader=run_status_reader, runner=runner,
            seen_written_stops=seen_written_stops, week_status_reader=week_status_reader,
        ):
            break
        if runner is None and os.path.exists(save_path):
            snap_out = os.path.join(run_dir, "post_ingest_snapshot.json") if run_dir else None
            snap = _read_roster_snapshot(save_path, snap_out)
            if snap is not None:
                expected_picks = _expected_picks_for_recap(run, snap, after_run_id=prev_run_id)
                baseline_keys = verify_roster_integrity(
                    snap, expected_picks=expected_picks, baseline_keys=baseline_keys
                )
        after = res.get("to") or {}
        if str(after.get("phase", "")).upper() == "WEEK":       # the next regular season has begun
            break
    return stops


def _default_targets():
    from engines.tuning import targets as T
    return T.default_path()


def report(snapshot_path, out_dir, *, targets_path=None):
    """Score the season against the real-NFL targets and write <out_dir>/season_<year>.md and .json."""
    from engines.tuning import compare as C
    from engines.tuning import targets as T
    targets_path = targets_path or T.default_path()
    with open(snapshot_path) as fh:
        snap = json.load(fh)
    with open(targets_path) as fh:
        targets = json.load(fh)
    complete, why, played, expected = C.season_completeness(snap)
    if not complete:
        # A partial (or unplayed) season is not comparable with the 2015–2025 targets (M-3147
        # LOW-2): say so and score nothing rather than writing a number nobody should use — and
        # never replace a report a real run wrote.
        season = snap["season"]["calendar_year"]
        os.makedirs(out_dir, exist_ok=True)
        md_path = os.path.join(out_dir, f"season_{season}.md")
        json_path = os.path.join(out_dir, f"season_{season}.json")
        if os.path.exists(md_path):
            return {"season": season, "score": None, "report": md_path, "json": json_path,
                    "inside": 0, "stats": 0, "kept_existing": True, "not_scored": why}
        with open(md_path, "w") as fh:
            fh.write(f"# Season {season}: not scored\n\n{why}\n")
        with open(json_path, "w") as fh:
            json.dump({"season": season, "score": None, "not_scored": why,
                       "games_played": played, "games_expected": expected}, fh, indent=1)
        return {"season": season, "score": None, "report": md_path, "json": json_path,
                "inside": 0, "stats": 0, "not_scored": why}
    rep = C.compare(C.season_from_snapshot(snap), targets)
    season = rep.meta.get("season")
    os.makedirs(out_dir, exist_ok=True)
    md_path = os.path.join(out_dir, f"season_{season}.md")
    if rep.no_games and os.path.exists(md_path):
        # a resumed run that starts after the season rolled over cannot see its games; keep the
        # report the run that actually simmed the season wrote rather than replacing it with an
        # empty one (2026-11-10)
        return {"season": season, "score": None, "report": md_path,
                "json": os.path.join(out_dir, f"season_{season}.json"), "inside": 0, "stats": 0,
                "kept_existing": True}
    with open(md_path, "w") as fh:
        fh.write(C.format_report(rep))
    json_path = os.path.join(out_dir, f"season_{season}.json")
    with open(json_path, "w") as fh:
        json.dump({"season": season, "score": rep.score, "meta": rep.meta,
                   "stats": [s.__dict__ for s in rep.stats], "missing": rep.missing}, fh, indent=1)
    return {"season": season, "score": rep.score, "report": md_path, "json": json_path,
            "inside": sum(1 for s in rep.stats if s.score == 0), "stats": len(rep.stats)}


def decision_report(run, season, out_dir, *, targets_path=None, connect=None):
    """Write the P3-07 decision comparison beside the stat report (decision_compare.py).

    Read-only on madden_tune_<run>. Anything that goes wrong — a missing, empty, partial or malformed
    decision-targets file, a database it cannot read, or any other error — is reported as skipped, with
    the traceback on stderr: the season and its stat report are already written, so this step never turns
    a finished season into a failure."""
    from engines.tuning import decision_compare as DC
    try:
        out = DC.run(dsn_for(run), season, targets_path=targets_path, out_dir=out_dir, connect=connect)
    except FileNotFoundError as e:
        return {"skipped": str(e)}
    except (ValueError, TypeError, KeyError) as e:
        # JSONDecodeError is a ValueError; an empty or partial targets file raises TypeError/KeyError
        return {"skipped": f"the decision targets at {targets_path or 'the default path'} are unreadable: {e}"}
    except Exception as e:                                  # noqa: BLE001 - see the docstring
        try:
            import psycopg
        except ImportError:
            psycopg = None
        if psycopg is not None and isinstance(e, psycopg.Error):
            return {"skipped": f"cannot read {db_for(run)}: {e}"}
        traceback.print_exc(file=sys.stderr)
        return {"skipped": f"{type(e).__name__}: {e}"}
    rep = out["report"]
    return {"season": rep.season, "verdict": rep.overall, "counts": rep.counts(),
            "report": out["paths"]["md"], "json": out["paths"]["json"]}


def feature_report(run, season, out_dir, *, targets_path=None, outputs_root=None, connect=None):
    """Write the P5-00 feature report beside the stat report (feature_compare.py).

    Read-only on madden_tune_<run>. `targets_path=None` leaves feature_compare its own committed policy file
    (data/tuning/feature_targets.json), and `outputs_root` is the root of the sidecar files the readers fall
    back to. Anything that goes wrong — the target file missing, empty or malformed, a database it cannot
    read, or any other error — is reported as skipped, with the traceback on stderr: the season and its stat
    report are already written, so this step never turns a finished season into a failure."""
    from engines.tuning import feature_compare as FC
    try:
        # Read the targets here, so only a target-file error gets the "targets unreadable" label. Catching
        # ValueError/TypeError/KeyError around the whole run mislabelled a reader or renderer bug as a target
        # problem and printed no traceback (audit F8). FC.run reads the file again (one small JSON file).
        try:
            FC.load_targets(targets_path)
        except (FileNotFoundError, ValueError, TypeError, KeyError) as e:
            return {"skipped": f"the feature targets at {targets_path or 'the default path'} are unreadable: "
                               f"{type(e).__name__}: {e}"}
        out = FC.run(dsn_for(run), season, targets_path=targets_path, out_dir=out_dir,
                     outputs_root=outputs_root, connect=connect)
    except FileNotFoundError as e:
        return {"skipped": str(e)}
    except Exception as e:                                  # noqa: BLE001 - see the docstring
        try:
            import psycopg
        except ImportError:
            psycopg = None
        if psycopg is not None and isinstance(e, psycopg.Error):
            return {"skipped": f"cannot read {db_for(run)}: {e}"}
        traceback.print_exc(file=sys.stderr)
        return {"skipped": f"{type(e).__name__}: {e}"}
    rep = out["report"]
    return {"season": rep.season, "verdict": rep.overall, "counts": rep.counts(),
            "report": out["paths"]["md"], "json": out["paths"]["json"]}


def _previous_seed_week(run_dir, progress=None):
    """The `seed_week` record an earlier run of this run dir already wrote, or None.

    A `--resume` never plans the seeded week again (it was planned once, before the first walk), so the
    plan is read back from the run's own `progress.json` first and its `run.json` second: `run.json` is
    written only at the end of `run()`, so a first run killed mid-walk has no `run.json` at all and the
    resumed run read as if the week had never been planned — the usual reason to resume is exactly that
    crash (audit M-3253 LOW-6). Best effort — a missing or unreadable record is simply no record."""
    if progress is not None:
        plan = progress.data.get("seed_week")
        if plan:
            return plan
    try:
        with open(os.path.join(str(run_dir), "run.json")) as fh:
            return json.load(fh).get("seed_week")
    except (OSError, ValueError, AttributeError):
        return None


# ---------- the loop ----------

def run(name, *, base_save=BASE_SAVE, resume=False, offseason=True, max_stops=14, max_weeks=MAX_SEASON_STOPS,
        fast_season=False, targets_path=None, runner=None, python=None, report_fn=print, seasons_dir=None,
        saves_dir=None, do_report=True, environ=None, decision_fn=None, decision_targets=None,
        feature_fn=None, feature_targets=None, allow_changed_save=False, park=None, run_status_reader=None,
        week_status_reader=None):
    """Clone, walk the season, walk the offseason and report one season. Returns
    {"run_dir", "steps", "weeks", "stops", "season_complete", "report"} and, when `decision_fn` is given,
    "decisions", and then, when `feature_fn` is given, "feature_report"."""
    if not NAME_RE.match(name or ""):
        raise Refused(f"bad run name {name!r} (letters, digits, - and _)")
    if base_save.startswith(TUNE_PREFIX) or not base_save.startswith("CAREER-"):
        raise Refused(f"base save must be a franchise save like {BASE_SAVE}, not {base_save!r}")
    if do_report and not os.path.exists(targets_path or _default_targets()):
        raise Refused(f"no real-NFL targets at {targets_path or _default_targets()}: build them with "
                      "python3 -m engines.tuning.targets (refused up front rather than after a whole season)")
    if resume and db_exists(db_for(name)) is False:
        raise Refused(f"there is no {db_for(name)} to resume: a resumed season continues the database its "
                      "clone seeded at week 1 (that is where the neutral progression bootstrap is taken); "
                      "start a fresh run instead")
    t0 = time.time()
    run_dir = os.path.join(seasons_dir or SEASONS_DIR, name)
    os.makedirs(run_dir, exist_ok=True)
    progress = Progress(run_dir, name, save_for(name), db_for(name), resume=resume)
    if resume and not progress.found:
        raise Refused(f"no progress record at {progress.path}: a resumed run restarts the week walk where the "
                      "last one stopped, and without the record there is no telling whether the season is still "
                      "running (an offseason ingest keeps the league's stored week); start a fresh run instead")
    steps = progress.data["steps"]
    season_done = bool(resume and progress.data.get("season_complete"))
    # a resume does not plan the seeded week again, so its record is the one the first run wrote —
    # from progress.json, because a run killed mid-walk has no run.json (M-3253 LOW-6)
    seed_plan = _previous_seed_week(run_dir, progress) if resume else None
    if resume and seed_plan:
        progress.seed_week(seed_plan)       # re-recorded, so a second crash keeps it (M-3253 LOW-6)
    # whatever a previous run left open, start from CURRENT FRANCHISES (a no-op when already there)
    release(name, runner=runner, python=python)
    folder = saves_dir or SAVES_DIR
    should_park = (runner is None) if park is None else bool(park)
    watch_fn = (lambda: False) if runner is not None else None
    from tools.madden_pilot import jobs as pilot_jobs
    if should_park and os.path.isdir(folder):
        _, park_why = pilot_jobs.recover_park(folder=folder, watch=watch_fn)
        if park_why:
            raise Refused(park_why)
    if not resume:
        clone(name, base_save, runner=runner, python=python)
        progress.add("clone")
    park_info = None
    prev_active_park = os.environ.get("MU_PILOT_ACTIVE_PARK")
    if should_park and os.path.isfile(os.path.join(folder, save_for(name))):
        park_info = pilot_jobs.park_saves(save_for(name), folder=folder, watch=watch_fn)
        if not park_info.get("ok"):
            raise Refused(park_info["why"])
        if park_info.get("park_dir"):
            os.environ["MU_PILOT_ACTIVE_PARK"] = park_info["park_dir"]
    try:
        return _run_body(
            name, base_save=base_save, resume=resume, offseason=offseason, max_stops=max_stops,
            max_weeks=max_weeks, fast_season=fast_season, targets_path=targets_path, runner=runner,
            python=python, report_fn=report_fn, run_dir=run_dir, progress=progress, steps=steps,
            season_done=season_done, seed_plan=seed_plan, saves_dir=saves_dir, do_report=do_report,
            environ=environ, decision_fn=decision_fn, decision_targets=decision_targets,
            feature_fn=feature_fn, feature_targets=feature_targets,
            allow_changed_save=allow_changed_save, t0=t0, park_info=park_info,
            run_status_reader=run_status_reader, week_status_reader=week_status_reader,
        )
    finally:
        if prev_active_park is None:
            os.environ.pop("MU_PILOT_ACTIVE_PARK", None)
        else:
            os.environ["MU_PILOT_ACTIVE_PARK"] = prev_active_park
        if park_info and park_info.get("moved"):
            restored = pilot_jobs.restore_saves(park_dir=park_info["park_dir"], folder=folder, watch=watch_fn)
            park_info["restore"] = restored
            if not restored.get("ok"):
                report_fn(f"[WARN] SAVES ARE PARKED: {park_info.get('park_dir')} was not restored "
                          f"({restored.get('why')}); run `python3 -m tools.madden_pilot restore-saves`")


def _run_body(name, *, base_save, resume, offseason, max_stops, max_weeks, fast_season,
              targets_path, runner, python, report_fn, run_dir, progress, steps, season_done,
              seed_plan, saves_dir, do_report, environ, decision_fn, decision_targets,
              feature_fn, feature_targets, allow_changed_save, t0, park_info, run_status_reader=None,
              week_status_reader=None):
    resumed_stage = None
    if resume and not fast_season:
        resumed_stage = _ensure_current_week_planned(
            name, runner=runner, python=python, run_dir=run_dir, environ=environ,
            saves_dir=saves_dir, run_status_reader=run_status_reader,
            week_status_reader=week_status_reader,
        )
    if not resume:
        # Seed the database from the week-1 clone, while every ConfidenceRating is still 50. The
        # neutral progression bootstrap is refused on a played season's save (confidence drifts
        # with results), and without state the league office stops OFFSEASON_START with
        # "explicit neutral bootstrap is required" (2026-11-10, madden_tune_p2f and p2g).
        ingest(name, runner=runner, python=python, saves_dir=saves_dir, environ=environ)
        progress.add("ingest-clone")
        # The seeded week is the one the auto-init load cannot plan (it runs before the neutral bootstrap
        # and a repeat ingest is a no-op), so plan it here; a stat-only fast season has no weekly office.
        if not fast_season:
            seed_plan = plan_seed_week(name, runner=runner, python=python, run_dir=run_dir, environ=environ,
                                       saves_dir=saves_dir)
            progress.add(f"plan-seed-week:{seed_plan.get('status')}")
            progress.seed_week(seed_plan)
            if seed_plan.get("status") == "failed":
                report_fn(f"[WARN] the database's own week stays unplanned (the season starts one week late): "
                          f"{seed_plan.get('error')}")
    weeks = []
    if season_done:
        season_ok = True
    elif fast_season:
        if not resume:
            sim(name, "regular-season-end", quit=False, runner=runner, python=python,
                run_dir=fresh_run_dir(run_dir, "pilot_regular"))
            progress.add("regular-season")
        # a resumed season has no franchise open, so the postseason run loads the clone itself
        sim(name, "playoffs-end", in_place=not resume, runner=runner, python=python,
            run_dir=fresh_run_dir(run_dir, "pilot_playoffs"))
        progress.add("playoffs")
        season_ok = True
    else:
        # The walk names the save's own season year, so every advance refuses a save whose header
        # names another year before it loads or presses anything (M-4446 run-driver MED, M-4438).
        # The save keeps the season's year through STAFF, so this never refuses the season's own
        # stops; a driver that names a specific year (the season replays) passes it explicitly.
        save_path = os.path.join(saves_dir or SAVES_DIR, save_for(name))
        season_year = None
        if os.path.isfile(save_path):
            try:
                from tools.madden_pilot import jobs as pilot_jobs
                season_year = (pilot_jobs._save_header(save_path) or {}).get("year")
            except Exception as exc:        # noqa: BLE001 - a year hint, never a reason to stop the walk
                report_fn(f"[WARN] could not read {save_for(name)}'s year for the walk guard: {exc}")
        weeks = walk_season(name, runner=runner, python=python, max_weeks=max_weeks, work_dir=run_dir,
                            environ=environ, saves_dir=saves_dir, progress=progress,
                            allow_changed_save=allow_changed_save,
                            week_status_reader=week_status_reader,
                            **({"year": int(season_year)} if season_year is not None else {}))
        progress.add("season")
        season_ok = season_finished(weeks)
        if not season_ok:
            last = weeks[-1] if weeks else {}
            report_fn(f"[WARN] the season stopped before its end: {last.get('reason') or last.get('kind') or last}"
                      f" (screenshot in its week_* run dir); no report, no offseason walk")
    snap = os.path.join(run_dir, "snapshot.json")
    if season_ok and do_report and not season_done:
        # taken at the season's end: Madden rolls the per-game tables over at the new league year,
        # so an offseason snapshot has the next season's unplayed schedule and no games
        snapshot(name, snap, runner=runner, saves_dir=saves_dir)
        progress.add("snapshot")
    if season_ok and not season_done:
        # the walk left the save on the season's last stop (STAFF): Mu's OFFSEASON_START write
        ingest(name, runner=runner, python=python, auto_init=False, saves_dir=saves_dir, environ=environ)
        progress.add("ingest-playoffs")
        progress.season_done()
    stops = []
    already_in_next_season = bool(resume and season_done and resumed_stage in ("REGULAR_WEEK", "PLAYOFF_WEEK"))
    if season_ok and offseason and not already_in_next_season:
        stops = walk_offseason(name, runner=runner, python=python, max_stops=max_stops, work_dir=run_dir,
                               environ=environ, saves_dir=saves_dir,
                               allow_changed_save=allow_changed_save, run_status_reader=run_status_reader,
                               week_status_reader=week_status_reader)
        progress.add("offseason")
    offseason_ok = (
        True if already_in_next_season
        else (offseason_finished(stops) if (season_ok and offseason) else True)
    )
    complete = bool(season_ok and offseason_ok)
    if season_ok and offseason and not offseason_ok:
        last = stops[-1] if stops else {}
        offseason_reason = (last.get("reason")
                            or ("max_stops reached before the next regular season"
                                if last.get("status") == "ok" else None)
                            or last.get("kind") or last.get("status"))
        report_fn(f"[WARN] the offseason stopped at stop_{len(stops):02d}: "
                  f"{offseason_reason or last}"
                  f" (screenshot in its stop_* run dir); no report")
    out = {"run_dir": run_dir, "steps": steps, "weeks": weeks, "stops": stops,
           "season_complete": complete, "offseason_complete": offseason_ok,
           "db": db_for(name), "save": save_for(name),
           "seed_week": seed_plan}
    if not complete:
        if not season_ok:
            last = weeks[-1] if weeks else {}
            out["stopped_at"] = {"phase": "season", "step": len(weeks),
                                 "status": last.get("status"), "kind": last.get("kind"),
                                 "reason": last.get("reason")}
        elif not offseason_ok:
            last = stops[-1] if stops else {}
            offseason_reason = (last.get("reason")
                                or ("max_stops reached before the next regular season"
                                    if last.get("status") == "ok" else None))
            out["stopped_at"] = {"phase": "offseason", "stop_index": f"stop_{len(stops):02d}",
                                 "run_dir": last.get("run_dir"),
                                 "madden_stop": (last.get("from_stop") or {}).get("stop"),
                                 "status": last.get("status"), "kind": last.get("kind"),
                                 "reason": offseason_reason}
    if park_info is not None:
        out["park"] = park_info
    if do_report and complete:
        out["report"] = report(snap, run_dir, targets_path=targets_path)
        report_fn(json.dumps(out["report"], indent=1))
        season = out["report"].get("season")
        if decision_fn is not None and season:
            try:
                out["decisions"] = decision_fn(name, season, run_dir, targets_path=decision_targets)
            except Exception as e:                          # noqa: BLE001 - see decision_report
                traceback.print_exc(file=sys.stderr)
                out["decisions"] = {"skipped": f"{type(e).__name__}: {e}"}
            report_fn(json.dumps(out["decisions"], indent=1))
        if feature_fn is not None and season:
            try:
                out["feature_report"] = feature_fn(name, season, run_dir, targets_path=feature_targets)
            except Exception as e:                          # noqa: BLE001 - see feature_report
                traceback.print_exc(file=sys.stderr)
                out["feature_report"] = {"skipped": f"{type(e).__name__}: {e}"}
            report_fn(json.dumps(out["feature_report"], indent=1))
    out["minutes"] = round((time.time() - t0) / 60, 1)
    with open(os.path.join(run_dir, "run.json"), "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run one simulated tuning season (needs Madden on the PC)")
    ap.add_argument("--run", required=True, help="run name; the save is CAREER-TUNE-<run>, the DB madden_tune_<run>")
    ap.add_argument("--from", dest="base_save", default=BASE_SAVE)
    ap.add_argument("--resume", action="store_true", help="continue the run from where its progress record stopped")
    ap.add_argument("--allow-changed-save", action="store_true",
                    help="let each advance run against a clone a person synced by hand since the last recorded "
                         "step (the pilot records the sha it sees, so the next advance is guarded again); for a "
                         "live event only a hand can clear")
    ap.add_argument("--no-offseason", action="store_true", help="stop after the postseason (no stage loop)")
    ap.add_argument("--fast-season", action="store_true",
                    help="sim the regular season and the postseason in one one-shot sim instead of a week at a "
                         "time (stat-only supersim work: no weekly league office, no in-season decisions)")
    ap.add_argument("--max-weeks", type=int, default=MAX_SEASON_STOPS,
                    help="safety cap on in-season advances (18 regular weeks + the playoff rounds)")
    ap.add_argument("--max-stops", type=int, default=14)
    ap.add_argument("--targets", help="targets JSON (default data/tuning/targets_2015_2025.json)")
    ap.add_argument("--decision-targets",
                    help="decision targets JSON (default data/tuning/decision_targets.json)")
    ap.add_argument("--no-decisions", action="store_true",
                    help="skip the P3-07 decision comparison report")
    ap.add_argument("--feature-targets",
                    help="feature targets JSON (default data/tuning/feature_targets.json, the committed "
                         "policy file feature_compare.py reads when this is not given)")
    ap.add_argument("--no-features", action="store_true",
                    help="skip the P5-00 feature report (features_<season>.md|.json)")
    ap.add_argument("--no-report", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and exit")
    args = ap.parse_args(argv)
    if args.dry_run:
        steps = ["clone", "ingest the clone"]
        if not args.fast_season:
            steps.append("plan the seeded week")           # a fast season skips it (run(), above)
        steps += ["sim regular-season-end" if args.fast_season else "advance + ingest per week",
                  "sim playoffs-end" if args.fast_season else "advance + ingest per round",
                  "ingest the season's last stop",
                  "offseason stage loop" if not args.no_offseason else "no offseason",
                  "season report", "decision comparison", "feature report"]
        print(json.dumps({"run": args.run, "save": save_for(args.run), "db": db_for(args.run),
                          "dsn": dsn_for(args.run), "resume": args.resume, "offseason": not args.no_offseason,
                          "season": "one-shot sim" if args.fast_season else "week by week",
                          "max_weeks": args.max_weeks,
                          "from": args.base_save, "pilot": "tools.madden_pilot",
                          "decisions": not (args.no_decisions or args.no_report),
                          "features": not (args.no_features or args.no_report),
                          "steps": steps}, indent=1))
        return 0
    try:
        out = run(args.run, base_save=args.base_save, resume=args.resume, offseason=not args.no_offseason,
                  max_stops=args.max_stops, max_weeks=args.max_weeks, fast_season=args.fast_season,
                  targets_path=args.targets,
                  report_fn=lambda s: print(s), do_report=not args.no_report,
                  decision_fn=None if args.no_decisions else decision_report,
                  decision_targets=args.decision_targets,
                  feature_fn=None if args.no_features else feature_report,
                  feature_targets=args.feature_targets,
                  allow_changed_save=args.allow_changed_save)
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 3
    except StepFailed as e:
        print(f"stopped: {e}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("stopped: interrupted (Ctrl-C)", file=sys.stderr)
        return 130
    print(f"season run {args.run}: {out.get('minutes')} min, {len(out.get('weeks') or [])} in-season stops, "
          f"{len(out.get('stops') or [])} offseason stops, complete={out.get('season_complete')}, "
          f"report {out.get('report', {}).get('report')}")
    if out.get("season_complete") is False:
        stopped = out.get("stopped_at") or {}
        where_parts = [p for p in (stopped.get("madden_stop"), stopped.get("run_dir")) if p]
        where = " ".join(where_parts) if where_parts else (stopped.get("stop_index") or stopped.get("phase") or "run")
        print(f"stopped at {where}: "
              f"{stopped.get('reason') or stopped.get('kind') or stopped.get('status') or 'incomplete'}",
              file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
