#!/usr/bin/env python3
"""Measure, gate and report the RB rotation for the supersim fatigue probe.

Plan: docs/in_progress/FATIGUE_ROTATION_PROBE_PLAN.md — §2.4 (measurement and the gate), §2.5 (the loop hook),
§2.6 (the probe decision rule), §4 (tests), §5 U3. The measurement itself, and the line-restore completeness pass,
are `tools/rotation_measure.py`'s (`docs/reference/RB_ROTATION_MEASURE.md`); this module calls them and never
re-writes their SQL. Rotation is **measured, not gated**: the acceptance gate (0.210 / 2.0 band widths) does not
move, and no rotation threshold is invented for `TUNING_ACCEPTANCE_THRESHOLDS.md` — the decision rule uses the
baseline's own per-repeat spread instead (§2.6).

    python3 -m engines.tuning.rotation_probe report --runs <dir> [<dir> ...] [--out-dir DIR]

The loop hook (`supersim_loop --rotation`, §2.5) calls `ingest_and_measure` after each repeat's completeness check
and score:

  1. `python3 -m pipeline.watch_save <saves>/<clone> --once --dsn "<connection string>" --auto-init --reseed
     --confirm-reseed <db> --no-engines --no-articles --no-league-office --no-freeze` loads the save into a scratch
     database. `--dsn` is a full connection string built from the scratch name (`DEFAULT_DSN`, as `season_loop.dsn_for`
     does — a bare name is a malformed DSN and every repeat failed after its season was simmed, M-4854 F1). `--reseed`
     drops the database first, because the name carries no attempt number and a re-run would otherwise be a
     `same_week` no-op that exits 0 (F2); the load must then report `Execution completed: success` or it is a
     `StepFailed`. `--no-engines` is deliberate: only the loader's rows (games, `player_stats`, `team_stats`,
     `depth_charts`) are needed, and no league-office write touches the clone.
  2. `measure(dsn)` reads that database **read-only** through `tools.rotation_measure`, re-imported here as `rm`, and
     returns one dict:

       db             the scratch database read
       carries        {"real_sim": {...}, "restored": {...}} — distributions of `rb1_rushes`, `rb2_rushes`,
                      `rb3_rushes` (= team − RB1 − RB2, floored at 0) and `rb_rushes` over the team-seasons
       chart_depth    `hb_per_team_week_mean`/`hb_per_team_week_median`, `one_hb_team_weeks` (summed over seasons,
                      the merged `rm.chart_depth` shape, read over the chart weeks the database holds — a season-end
                      save's week 19 is labelled and read, and no team-weeks reports None, never 0), `n_rb_group`
                      distribution from the lines, and the raw per-season detail under `by_season`
       shares         {"real_sim": {...}, "restored": {...}}: RB1/RB2/top-2 rush and reception share, RB1 downs
                      share and the WR1 receiving-yards share (the control) — restored carries only the rush shares
       leak           mean QB carries and mean WR carries per team-season (RB_ROTATION_MEASURE.md §4: the carries
                      the backfield is short partly went to QBs and receivers)
       restored_gap   carries the restore pass found beyond the raw lines. A fresh save after the F1 loader fix
                      should find **nothing**: a non-zero gap is an ingest problem reported as such, not a
                      rotation finding
       n_team_seasons, seasons

     Distributions are `rm.distribution` (median, p25/p75 = the IQR, min/max/mean/n). Two repeat runs are needed
     because the raw lines are not complete; `restored` is the corrected variant.

`gate(score, worst, baseline=None)` applies the plan's gate: **A** mean score ≤ 0.210, **B** no stat beyond 2.0 band
widths, **C** (report-only) a mean above the baseline's by more than the loop's 0.03 `NOISE_FLOOR`. `rb1_guard` is
§2.6 guard 4 (RB1's median carries stay 190–230). `decision(point, baseline)` is the §2.6 rule: it needs the
`medians`/`repeat_medians` that `report` assembles, and returns the verdict plus every failed guard by name. A point
whose RB2/RB3+ carries rose while the team RB total stayed flat is labelled `redistribution_only` — a report label
only (audit-cp M-4847): the acceptance rule is unchanged and JR judges that point.

`report(runs)` is offline: it reads each run's `config.json`, `log.jsonl` and `iter_*/snapshot_*.json`, re-scores
every snapshot with `engines.tuning.compare` against the run's targets (the per-repeat 2-band check, gate B read per
repeat), assembles one row per point in the given order (the first run is the baseline P0) and writes
`rotation_report.json` + `rotation_report.md` into the baseline run's folder (or `--out-dir`). A point whose snapshot
or rotation block is missing is named in the report, never silently dropped.

Offline in its tests: no live database and no PC. `measure` reads a real database only when the loop runs it; the
tests replace `rm._query` with a fake cursor.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

from engines.tuning.season_loop import DEFAULT_DSN
from engines.tuning.supersim_loop import NOISE_FLOOR, ROOT, SAVES_DIR, StepFailed, read_log as _loop_log
from tools import rotation_measure as rm

# The tuning tools' shared scratch-database rule (plan §2.5): a probe database is madden_tune_<run>_r<k>, never a
# live or franchise database. `measure` is read-only and accepts any DSN; the ingest — which creates and seeds a
# database — refuses anything else.
TUNE_DB_PREFIX = "madden_tune_"

# The depth-chart weeks the loaded save actually holds (M-4854 F4): a season-end save stores one chart at week 19,
# which `rm.CHART_WEEKS`' regular-season 1-18 never reads. The probe reads the weeks present; the shared tool keeps
# its own 1-18 default so the published figures do not move.
CHART_WEEK_SQL = "SELECT DISTINCT week FROM depth_charts WHERE source = 'MADDEN' ORDER BY week"

# The gate (§2.4; TUNING_ACCEPTANCE_THRESHOLDS.md:412, the D48 bar at P4_06_SUPERSIM_TUNE.md:161-174). Both are
# read inclusively: a mean of exactly 0.210 passes A, a stat of exactly 2.00 band widths passes B.
GATE_A_MAX = 0.210
GATE_B_MAX = 2.0

# §2.6 guard 4: RB1's median carries stay normal. 208 is the real median, ±10% is 187–229, and the plan rounds the
# guard to 190–230; 189 fails, 190 and 230 pass.
RB1_GUARD = (190.0, 230.0)

# The metrics the decision rule compares, in the order the report prints them. Every one of them is a per-team-season
# median over a repeat's lines (`rm.distribution`), and a point's value is the median of its repeats' medians.
CARRY_METRICS = rm.CARRY_KEYS                                     # rb1_rushes, rb2_rushes, rb3_rushes, rb_rushes
RUSH_SHARE_METRICS = ("rb1_rush_share", "rb2_rush_share", "top2_rush_share")
REC_SHARE_METRICS = ("rb1_rec_share", "rb2_rec_share", "top2_rec_share")
DOWNS_METRICS = ("rb1_downs_share",)
SHARE_METRICS = RUSH_SHARE_METRICS + REC_SHARE_METRICS + DOWNS_METRICS + ("wr1_rec_yards_share",)
DEPTH_METRICS = ("hb_per_team_week_mean", "one_hb_team_weeks")
LEAK_METRICS = ("qb_carries", "wr_carries")                       # means per team-season
METRICS = CARRY_METRICS + DEPTH_METRICS + SHARE_METRICS + LEAK_METRICS


class RotationReportError(RuntimeError):
    """The report cannot read a run folder, or a run holds no scored point."""


# ---------- ingest ----------

def _require_tune_db(db):
    """The scratch-database rule: refuse a name that is not a tuning scratch database."""
    name = str(db or "")
    if not name.startswith(TUNE_DB_PREFIX):
        raise ValueError(f"refusing {name!r}: a rotation-probe database must be a tuning scratch database named "
                         f"{TUNE_DB_PREFIX}<run>_r<k> (the tuning tools' shared rule) and {name!r} is not one")
    return name


def ingest_command(save, db, *, saves_dir=None, python=None, dsn=None):
    """The loader command for one repeat's save, in the plan's argument order (none of its flags may be dropped).

    `--dsn` is a **connection string**, built from the scratch database's name exactly as the season loop's
    `dsn_for` does: `watch_save` hands it to `psycopg.connect`, which reads a bare name as a malformed string and
    fails after the season has already been simmed (audit-cp M-4854 F1). `db` stays the bare name for the scratch
    rule, `measure` and the block.

    `--reseed --confirm-reseed <db>` drops the database before every load: the name carries no attempt number, so a
    re-run point would otherwise be a `same_week` no-op that exits 0 and leaves the previous attempt's rows to be
    measured as the new point (M-4854 F2). `drop_db` is `IF EXISTS`, so a first run is fine.

    `--no-engines` is what keeps the probe read-only in spirit: only the loader's rows are needed, and no engines,
    articles or league office run against the clone."""
    saves_dir = saves_dir or SAVES_DIR
    return [python or sys.executable, "-m", "pipeline.watch_save", os.path.join(saves_dir, save),
            "--once", "--dsn", dsn or DEFAULT_DSN.format(db=db), "--auto-init",
            "--reseed", "--confirm-reseed", db,
            "--no-engines", "--no-articles", "--no-league-office", "--no-freeze"]


def _loader_status(output):
    """The last `Execution completed: <status>` the loader printed, or None."""
    found = None
    for line in (output or "").splitlines():
        marker = "Execution completed:"
        if marker in line:
            found = line.split(marker, 1)[1].strip() or None
    return found


def ingest_and_measure(save, db, *, saves_dir=None, runner=None, python=None, container="madden-db"):
    """Load one repeat's save into its scratch database, then measure it; the rotation block (§2.5).

    Fails closed like every other gate in the loop: a failed ingest or measure raises `StepFailed`, which the loop
    turns into an iteration that appends no scored entry. `runner` replaces `subprocess.run` in tests, and `python`
    the interpreter the loader runs under.

    **Exit 0 is not a load** (audit-cp M-4854 F2): `watch_save --once` exits 0 for `same_week`, `no_op` and a
    skipped run too, so the loader has to report `Execution completed: success` or the measurement would read the
    previous attempt's rows and attach them to the new score. Together with `--reseed`, a repeat can no longer
    silently reuse the old database."""
    db = _require_tune_db(db)
    runner = runner or subprocess.run
    cmd = ingest_command(save, db, saves_dir=saves_dir, python=python)
    try:
        proc = runner(cmd, cwd=ROOT, capture_output=True, text=True)
    except Exception as exc:                    # noqa: BLE001 - any ingest failure is a StepFailed, never a crash
        raise StepFailed(f"rotation ingest failed for {save}: {exc}") from exc
    code = getattr(proc, "returncode", 0)
    output = (getattr(proc, "stdout", "") or "") + (getattr(proc, "stderr", "") or "")
    tail = output[-1500:]
    if code != 0:
        raise StepFailed(f"rotation ingest failed (exit {code}): {' '.join(map(str, cmd))}\n{tail}")
    status = _loader_status(output)
    if status != "success":
        raise StepFailed(f"rotation ingest loaded nothing into {db}: the loader reported {status or 'no status'}, "
                         f"not success (a no-op would measure the previous attempt's rows)\n{tail}")
    try:
        return measure(db, container=container)
    except StepFailed:
        raise
    except Exception as exc:                    # noqa: BLE001 - a failed read is a StepFailed (fail closed)
        raise StepFailed(f"rotation measure failed on {db}: {exc}") from exc


# ---------- measure ----------

class _container:
    """Point `rm._query` at another docker container for the duration of a read.

    `rm.sim_rows`/`rm.chart_depth` call `rm._query` without a container, so a non-default one is threaded through the
    module's own helper rather than the SQL being copied here. The default is `rm._query`'s own and this is a no-op.
    """

    def __init__(self, container="madden-db"):
        self.container = container
        self._orig = None

    def __enter__(self):
        if not self.container or self.container == "madden-db":
            return self
        self._orig = rm._query
        orig, container = self._orig, self.container

        def query(db, sql, types, container_=None):
            return orig(db, sql, types, container)

        rm._query = query
        return self

    def __exit__(self, *exc):
        if self._orig is not None:
            rm._query = self._orig
        return False


def _dist(rows, key):
    return rm.distribution([r.get(key) for r in rows])


def _chart_weeks(dsn):
    """The weeks the loaded save's Madden depth chart holds, or () when it holds none."""
    return tuple(sorted({int(week) for (week,) in rm._query(dsn, CHART_WEEK_SQL, (rm._INT,))
                         if week is not None}))


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 4) if values else None


def measure(dsn, *, container="madden-db"):
    """The rotation block for one repeat's loaded save, read-only (§2.4).

    `dsn` is the repeat's scratch database; `rm`'s own query helpers do every read. The restore pass is `rm`'s, and
    its restored variant is what `carries["restored"]` holds. Raises `ValueError` when the database holds no
    team-season at all — an ingest that loaded nothing is a failure, not a rotation reading of zero."""
    with _container(container):
        sim, grouped = rm.sim_rows(dsn)
        if not sim:
            raise ValueError(f"no team-seasons in {dsn}: the ingest loaded nothing to measure")
        correction, completeness = rm.line_restore(dsn, grouped)
        chart_weeks = _chart_weeks(dsn) or rm.CHART_WEEKS
        depth = rm.chart_depth(dsn, weeks=chart_weeks)
    restored = []
    for row in sim:
        fixed = rm.restored_shares(row, grouped[(row["season"], row["team"])], correction)
        if fixed:
            restored.append(dict(row, **fixed))

    seasons = sorted({r["season"] for r in sim})
    team_weeks = sum(depth[s]["team_weeks"] for s in depth)
    chart = {
        "hb_per_team_week_mean": _mean([depth[s]["hb_per_team_week_mean"] for s in depth]),
        "hb_per_team_week_median": rm.percentile([depth[s]["hb_per_team_week_median"] for s in depth
                                                  if depth[s]["hb_per_team_week_median"] is not None], 0.5),
        # No team-weeks is **nothing measured**, never zero one-back rooms (M-4854 F4): a week-19 chart read over
        # weeks 1-18 used to report 0 here and read as "no one-back rooms".
        "one_hb_team_weeks": sum(depth[s]["one_hb_team_weeks"] for s in depth) if team_weeks else None,
        "zero_hb_team_weeks": sum(depth[s]["zero_hb_team_weeks"] for s in depth) if team_weeks else None,
        "team_weeks": team_weeks,
        "chart_weeks": list(chart_weeks),
        "season_end_chart": bool(chart_weeks and min(chart_weeks) >= 19),
        "n_rb_group": _dist(sim, "n_rb_group"),
        "by_season": depth,
    }

    # The leak (RB_ROTATION_MEASURE.md §4): what QBs and receivers ran instead of the backs, per team-season. The
    # position is the player's most-played position in that team-season (`rm`'s own rule), from the loaded lines.
    qb_carries, wr_carries = [], []
    for (season, team), players in grouped.items():
        mode = rm._mode_position(players)
        qb_carries.append(sum(p["ra"] for p in players if mode.get(p["player"]) == "QB"))
        wr_carries.append(sum(p["ra"] for p in players if mode.get(p["player"]) == "WR"))
    leak = {"qb_carries": rm.distribution(qb_carries), "wr_carries": rm.distribution(wr_carries),
            "qb_carries_mean": _mean(qb_carries), "wr_carries_mean": _mean(wr_carries),
            "n_team_seasons": len(grouped)}

    carries_restored = completeness.get("carries_restored", 0)
    restored_gap = {
        "carries_restored": carries_restored,
        "team_seasons_restored": completeness.get("team_seasons_restored", 0),
        "unattributed_carries": completeness.get("unattributed_carries", 0),
        "carries_restorable": completeness.get("carries_restorable", 0),
        "line_gap_carries": sum(c["gap"] for c in completeness.get("by_season", {}).values()),
        "ok": carries_restored == 0,
        "note": ("nothing to restore: the loader's lines are complete" if carries_restored == 0 else
                 "carries the restore pass found beyond the raw lines: on a fresh save after the F1 loader fix this "
                 "is an ingest problem, not a rotation finding"),
    }

    return {
        "db": dsn,
        "carries": {
            "real_sim": {key: _dist(sim, key) for key in CARRY_METRICS},
            "restored": {key: _dist(restored, key) for key in CARRY_METRICS},
        },
        "chart_depth": chart,
        "shares": {
            "real_sim": {key: _dist(sim, key) for key in SHARE_METRICS},
            "restored": {key: _dist(restored, key) for key in RUSH_SHARE_METRICS},
        },
        "leak": leak,
        "restored_gap": restored_gap,
        "n_team_seasons": len(sim),
        "seasons": seasons,
    }


# ---------- gate ----------

def _stat_scores(stats):
    """[(key, score)] from anything `gate` is handed: StatScore objects, log dicts, or bare numbers."""
    out = []
    for item in stats or ():
        if isinstance(item, dict):
            value, key = item.get("score"), item.get("key")
        elif hasattr(item, "score"):
            value, key = item.score, getattr(item, "key", None)
        else:
            value, key = item, None
        if value is not None:
            out.append((key, float(value)))
    return out


def gate(score, worst, *, baseline=None):
    """The plan's gate (§2.4), unchanged and exactly as written.

    **A** — the mean score is ≤ `GATE_A_MAX` (0.210; 0.210 passes, 0.211 fails).
    **B** — no stat is beyond `GATE_B_MAX` band widths in this repeat (2.00 passes, 2.01 fails). The loop's log only
    keeps its five worst per repeat, so the report hands this every rescored stat; a caller may hand it one repeat's
    `report.worst()` instead.
    **C** — report-only: a mean above the baseline's by more than the loop's `NOISE_FLOOR` (0.03, P4-05; the
    constant is imported from `engines.tuning.supersim_loop`, where the loop's own noise gate lives) is a regression
    even when A and B pass, and JR decides.

    Returns `{"A": bool, "B": bool, "C": {...}, "failing_stats": [...], "failed": ["A", ...]}`."""
    pairs = sorted(_stat_scores(worst), key=lambda kv: (-abs(kv[1]), str(kv[0])))
    a = score is not None and float(score) <= GATE_A_MAX
    failing = [{"key": key, "score": value} for key, value in pairs if abs(value) > GATE_B_MAX]
    b = not failing
    c = {"baseline": baseline, "noise_floor": NOISE_FLOOR, "delta": None, "regression": None}
    if baseline is not None and score is not None:
        delta = round(float(score) - float(baseline), 6)
        c["delta"] = delta
        # "above by more than 0.03": exactly 0.03 is not a regression.
        c["regression"] = bool(delta > NOISE_FLOOR)
    failed = []
    if not a:
        failed.append("A")
    if not b:
        failed.append("B")
    if c["regression"]:
        failed.append("C")
    return {"A": a, "B": b, "C": c, "failing_stats": failing, "failed": failed}


def rb1_guard(median_rb1_carries):
    """§2.6 guard 4: RB1's median carries stay normal (190–230). 189 fails; 190 and 230 pass."""
    if median_rb1_carries is None:
        return False
    return RB1_GUARD[0] <= float(median_rb1_carries) <= RB1_GUARD[1]


# ---------- the decision rule ----------

def block_medians(block):
    """One repeat's rotation block -> the flat dict of per-team-season medians the decision rule compares.

    Carries and shares are `rm.distribution` medians; the HB depth is the season mean/one-HB count; the leak is the
    per-team-season mean carries (`leak.qb_carries_mean`/`wr_carries_mean`). Missing blocks read as empty."""
    block = block or {}
    raw = (block.get("carries") or {}).get("real_sim") or {}
    shares = (block.get("shares") or {}).get("real_sim") or {}
    depth = block.get("chart_depth") or {}
    leak = block.get("leak") or {}
    out = {}
    for key in CARRY_METRICS:
        out[key] = (raw.get(key) or {}).get("median")
    out["hb_per_team_week_mean"] = depth.get("hb_per_team_week_mean")
    out["one_hb_team_weeks"] = depth.get("one_hb_team_weeks")
    for key in SHARE_METRICS:
        out[key] = (shares.get(key) or {}).get("median")
    out["qb_carries"] = leak.get("qb_carries_mean")
    out["wr_carries"] = leak.get("wr_carries_mean")
    return out


def point_medians(blocks):
    """(the point's medians, its per-repeat medians): the median of each metric's repeat medians.

    §2.6 compares a point's median with P0's and measures "moved" against P0's own per-repeat range (max − min of
    its three repeat medians), so both are kept: `medians` is the point's value and `repeat_medians` is the spread's
    input."""
    repeats = [block_medians(b) for b in blocks or ()]
    per_metric = {}
    for key in METRICS:
        values = [r[key] for r in repeats if r.get(key) is not None]
        per_metric[key] = rm.percentile(values, 0.5) if values else None
    return per_metric, repeats


def restored_medians(blocks):
    """The restored-variant carry medians across repeats (the raw variant is the point's `medians`)."""
    per = []
    for block in blocks or ():
        restored = (block.get("carries") or {}).get("restored") or {}
        per.append({key: (restored.get(key) or {}).get("median") for key in CARRY_METRICS})
    out = {}
    for key in CARRY_METRICS:
        values = [r[key] for r in per if r.get(key) is not None]
        out[key] = rm.percentile(values, 0.5) if values else None
    return out


def metric_spread(repeat_medians):
    """Per metric, max − min of the repeat medians: P0's only error bar (§2.6, plan R1).

    A single-repeat baseline has no error bar (0.0), so any difference reads as moved; the probe always runs three
    repeats, and the report prints this spread so a reader can see what the bar actually was."""
    out = {}
    for key in METRICS:
        values = [r.get(key) for r in repeat_medians or () if r.get(key) is not None]
        out[key] = round(max(values) - min(values), 6) if len(values) > 1 else 0.0
    return out


def decision(point, baseline):
    """The §2.6 probe decision rule for one point against P0 (unchanged; the label only is added).

    A metric "moved" when its median differs from P0's by more than P0's own per-repeat range. The point is *worth
    JR's consideration* when all of: gate A and gate B pass; the mean is not above P0's by more than 0.03 (gate C);
    RB2 or RB3+ carries **and** the team RB total each rose beyond the baseline spread; the RB1 median stays 190–230;
    and the WR1 receiving-yards share did not move. `redistribution_only` is a report label (audit-cp M-4847): RB2/
    RB3+ rose while the team RB total stayed flat. It changes no rule.

    `point` and `baseline` are the report's point records: `{"score", "gate": {"A", "B", ...}, "medians",
    "repeat_medians"}`. Returns the verdict, the moved metrics, every failed guard by name, and the label."""
    point = point or {}
    baseline = baseline or {}
    p_med = point.get("medians") or {}
    b_med = baseline.get("medians") or {}
    p_gate = point.get("gate") or {}
    spread = metric_spread(baseline.get("repeat_medians"))

    failed, failed_names = [], []

    def fail(key, name):
        failed.append(key)
        failed_names.append(name)

    if not p_gate.get("A"):
        fail("A", "gate A (the repeated mean score is above 0.210)")
    if not p_gate.get("B"):
        fail("B", "gate B (a stat is beyond 2.0 band widths in a repeat)")

    delta = None
    if point.get("score") is None or baseline.get("score") is None:
        fail("C", "gate C (no regression: a mean score is missing)")
    else:
        delta = round(float(point["score"]) - float(baseline["score"]), 6)
        if delta > NOISE_FLOOR:
            fail("C", f"gate C (the mean is {delta:+.3f} above P0, beyond the 0.03 noise floor)")

    def moved(key):
        value, base, band = p_med.get(key), b_med.get(key), spread.get(key)
        if value is None or base is None or band is None:
            return False
        return abs(value - base) > band

    def rose(key):
        value, base, band = p_med.get(key), b_med.get(key), spread.get(key)
        if value is None or base is None or band is None:
            return False
        return (value - base) > band

    moved_metrics = [key for key in METRICS if moved(key)]
    rb2_up, rb3_up, total_up = rose("rb2_rushes"), rose("rb3_rushes"), rose("rb_rushes")
    if not ((rb2_up or rb3_up) and total_up):
        # The team total must **rise** (plan §2.6 rule 3, "moved in the real direction"): an absolute
        # difference accepted a point whose total fell, because a redistribution into RB2/RB3+ that
        # takes carries off the team is not a rotation gain (audit-cp M-4854 F3).
        fail("3", "guard 3 (RB2 or RB3+ carries and the team RB total must each rise beyond P0's spread)")
    if not rb1_guard(p_med.get("rb1_rushes")):
        fail("4", "guard 4 (RB1's median carries must stay 190–230)")
    if moved("wr1_rec_yards_share"):
        fail("5", "guard 5 (the WR1 receiving-yards share moved: the control)")

    # `redistribution_only` is only the **flat** case: RB2/RB3+ rose while the team total did not move. A total
    # that fell is a failed guard 3 without the label (M-4854 F3).
    redistribution_only = bool((rb2_up or rb3_up) and not moved("rb_rushes"))
    worth = not failed
    if worth:
        verdict = "worth considering"
    elif moved_metrics:
        verdict = "moved, not worth considering"
    else:
        verdict = "not moved"
    return {
        "verdict": verdict,
        "worth_considering": worth,
        "moved": bool(moved_metrics),
        "moved_metrics": moved_metrics,
        "failed_guards": failed,
        "failed": failed_names,
        "redistribution_only": redistribution_only,
        "delta_vs_baseline": delta,
        "baseline_spread": spread,
    }


# ---------- report ----------

def _load_json(path, default=None):
    if not path or not os.path.exists(path):
        return default
    with open(path) as fh:
        return json.load(fh)


def _targets_for(config, run_dir):
    """The targets JSON a run was scored against (`config.json` names it as the loop received it)."""
    path = (config or {}).get("targets")
    candidates = [path, os.path.join(ROOT, path or ""), os.path.join(run_dir, os.path.basename(path or ""))]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return _load_json(candidate), candidate
    try:
        from engines.tuning import targets as T
        default = T.default_path()
    except Exception:                            # noqa: BLE001 - targets may need driver deps this box lacks
        default = None
    if default and os.path.exists(default):
        return _load_json(default), default
    raise RotationReportError(f"{run_dir}: no targets file (config.json names {path!r}, and the default "
                              f"{default!r} is not there): the snapshots cannot be re-scored")


def _iter_dirs(run_dir):
    return sorted(p for p in glob.glob(os.path.join(run_dir, "iter_*")) if os.path.isdir(p))


def _iter_dir_for(dirs, used, n):
    """The `iter_<N>` attempt directory for a scored log entry (retries are `iter_<N>-2`, `iter_<N>-3`).

    A retry leaves the failed attempt's directory beside the scored one, so the **latest** attempt carrying that
    iteration number is the one the scored entry belongs to (`fresh_iter_dir` numbers them in order)."""
    prefix = f"iter_{int(n):03d}"
    matches = []
    for path in dirs:
        if path in used:
            continue
        base = os.path.basename(path)
        if base == prefix:
            matches.append((0, path))
        elif base.startswith(prefix + "-"):
            try:
                matches.append((int(base.rsplit("-", 1)[1]), path))
            except ValueError:
                continue
    if not matches:
        return None
    path = sorted(matches)[-1][1]
    used.add(path)
    return path


def _rotation_for(entry, it_dir):
    """The repeat's rotation blocks: the entry's own list, or the `rotation_<k>.json` files beside the snapshot."""
    blocks = entry.get("rotation")
    if blocks:
        return list(blocks)
    blocks = []
    for path in sorted(glob.glob(os.path.join(it_dir, "rotation_*.json"))) if it_dir else []:
        try:
            blocks.append(_load_json(path))
        except (OSError, ValueError):
            blocks.append(None)
    return [b for b in blocks if b]


def point_from_run(run_dir, baseline=None):
    """One run folder -> one report point (the plan's row), in the log's order.

    Re-scores every snapshot with `compare` against the run's own targets: gate B is read per repeat, and the score
    the loop recorded is kept as the point's mean (the re-score is there for the per-repeat 2-band check). A missing
    snapshot or rotation block is recorded under `missing` and named in the report, never dropped. Raises
    `RotationReportError` when the folder is not a run at all (no log, no scored iteration)."""
    if not os.path.isdir(run_dir):
        raise RotationReportError(f"{run_dir}: not a run folder (no such directory)")
    log = _loop_log(run_dir)
    if not log:
        raise RotationReportError(f"{run_dir}: no log.jsonl — not a supersim_loop run folder")
    scored = [e for e in log if e.get("score") is not None]
    if not scored:
        raise RotationReportError(f"{run_dir}: log.jsonl holds no scored iteration (every entry is a void or a "
                                  f"baseline that never scored)")

    from engines.tuning import compare as C
    targets, targets_path = _targets_for(_load_json(os.path.join(run_dir, "config.json"), {}), run_dir)
    dirs, used = _iter_dirs(run_dir), set()
    missing, blocks, per_repeat = [], [], []
    score, repeat_scores = None, []
    for entry in scored:
        n = entry.get("iter", 0)
        it_dir = _iter_dir_for(dirs, used, n)
        if it_dir is None:
            missing.append(f"iter {n}: no iteration directory")
        snapshots = sorted(glob.glob(os.path.join(it_dir, "snapshot_*.json"))) if it_dir else []
        if not snapshots:
            missing.append(f"iter {n}: no snapshot_*.json")
        for snap_dir_path in snapshots:
            try:
                snap = _load_json(snap_dir_path)
                rep = C.compare(C.season_from_snapshot(snap), targets)
            except Exception as exc:             # noqa: BLE001 - a broken snapshot is named, not fatal
                missing.append(f"{snap_dir_path}: unreadable snapshot ({exc})")
                continue
            per_repeat.append({
                "iter": n,
                "snapshot": os.path.relpath(snap_dir_path, run_dir),
                "score": rep.score,
                "max_abs": max((abs(s.score) for s in rep.stats), default=None),
                "failing": [{"key": s.key, "score": s.score} for s in rep.stats if abs(s.score) > GATE_B_MAX],
            })
        rot = _rotation_for(entry, it_dir)
        if not rot:
            missing.append(f"iter {n}: no rotation block (was the run made with --rotation?)")
        blocks.extend(rot)
        score = entry.get("score") if score is None else score
        repeat_scores.extend(entry.get("scores") or [])

    medians, repeat_medians = point_medians(blocks)
    # Gate B is per repeat: one stat beyond 2.0 in any repeat fails it. The union of every repeat's failing stats is
    # what gate() sees, so its B is exactly that.
    failing = [s for rep in per_repeat for s in rep["failing"]]
    base_score = (baseline or {}).get("score")
    point_gate = gate(score, failing, baseline=base_score)
    point_gate["per_repeat"] = per_repeat
    point_gate["B"] = point_gate["B"] and bool(per_repeat)   # no snapshot to re-score -> B unproven, not passed
    if not per_repeat:
        point_gate["failed"] = sorted(set(point_gate["failed"] + ["B"]))
        missing.append("no snapshot to re-score: gate B is unproven")
    if score is None:
        point_gate["A"] = False
        point_gate["failed"] = sorted(set(point_gate["failed"] + ["A"]))

    point = {
        "name": os.path.basename(os.path.normpath(run_dir)),
        "run_dir": os.path.abspath(run_dir),
        "targets": targets_path,
        "score": score,
        "repeat_scores": repeat_scores or [r["score"] for r in per_repeat],
        "gate": point_gate,
        "median_score": rm.percentile([r["score"] for r in per_repeat if r["score"] is not None], 0.5),
        "medians": medians,
        "repeat_medians": repeat_medians,
        "restored_medians": restored_medians(blocks),
        "rotation": blocks,
        "missing": missing,
    }
    if baseline is None:
        point["decision"] = {"verdict": "baseline", "worth_considering": None, "moved": False,
                             "moved_metrics": [], "failed_guards": [], "failed": [],
                             "redistribution_only": False, "delta_vs_baseline": 0.0,
                             "baseline_spread": {}}
    elif not blocks:
        point["decision"] = {"verdict": "not assessable: rotation block missing", "worth_considering": False,
                             "moved": False, "moved_metrics": [], "failed_guards": ["rotation"],
                             "failed": ["rotation block missing (no decision can be made)"],
                             "redistribution_only": False, "delta_vs_baseline": None,
                             "baseline_spread": metric_spread(baseline.get("repeat_medians"))}
    else:
        point["decision"] = decision(point, baseline)
    return point


def _real_medians():
    """The real-NFL medians the report prints beside the points (nflverse's on-disk cache; offline).

    The probe's runs are measured against the same 2015–2025 release `engines/tuning/targets.py` uses. The cache is
    git-ignored, so a box without it gets a named absence rather than a failed report."""
    try:
        rows = rm.real_team_seasons()
    except Exception as exc:                     # noqa: BLE001 - a missing cache is reported, not fatal
        return {"error": f"{exc}"}
    out = {"n_team_seasons": len(rows), "seasons": sorted({r["season"] for r in rows})}
    for key in CARRY_METRICS + SHARE_METRICS:
        out[key] = _dist(rows, key)
    return out


def _num(value, digits=1):
    return "—" if value is None else f"{value:.{digits}f}"


def _pct(value, digits=1):
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _md_gate_table(points):
    lines = ["| point | mean score | A (≤ 0.210) | repeat scores | B per repeat (max abs) | C vs P0 |",
             "|---|---|---|---|---|---|"]
    for p in points:
        g = p["gate"]
        reps = ", ".join(_num(r.get("score"), 3) + (f" ({_num(r.get('max_abs'), 2)})" if r.get("max_abs") is not None
                                                    else "")
                         for r in g.get("per_repeat") or []) or "—"
        c = g["C"]
        c_txt = "—" if c.get("regression") is None else ("regression" if c["regression"] else "ok")
        if c.get("delta") is not None:
            c_txt += f" ({c['delta']:+.3f})"
        lines.append(f"| {p['name']} | {_num(p['score'], 3)} | {'pass' if g['A'] else 'FAIL'} | {reps} | "
                     f"{'pass' if g['B'] else 'FAIL'} | {c_txt} |")
    return lines


def _md_carry_table(points):
    lines = ["| point | RB1 | RB2 | RB3+ | team RB | RB2 (restored) | RB3+ (restored) | team (restored) | "
             "HBs a team-week | one-HB team-weeks |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for p in points:
        m = p["medians"]
        rmed = p.get("restored_medians") or {}
        lines.append(f"| {p['name']} | {_num(m.get('rb1_rushes'))} | {_num(m.get('rb2_rushes'))} | "
                     f"{_num(m.get('rb3_rushes'))} | {_num(m.get('rb_rushes'))} | "
                     f"{_num(rmed.get('rb2_rushes'))} | {_num(rmed.get('rb3_rushes'))} | "
                     f"{_num(rmed.get('rb_rushes'))} | {_num(m.get('hb_per_team_week_mean'), 2)} | "
                     f"{_num(m.get('one_hb_team_weeks'), 0)} |")
    return lines


def _md_share_table(points):
    lines = ["| point | RB1 rush share | RB2 rush share | top-2 rush | RB1 rec share | RB2 rec share | "
             "top-2 rec | RB1 downs | WR1 rec yards (control) | QB carries (leak) | WR carries (leak) |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in points:
        m = p["medians"]
        lines.append(f"| {p['name']} | {_pct(m.get('rb1_rush_share'))} | {_pct(m.get('rb2_rush_share'))} | "
                     f"{_pct(m.get('top2_rush_share'))} | {_pct(m.get('rb1_rec_share'))} | "
                     f"{_pct(m.get('rb2_rec_share'))} | {_pct(m.get('top2_rec_share'))} | "
                     f"{_pct(m.get('rb1_downs_share'))} | {_pct(m.get('wr1_rec_yards_share'))} | "
                     f"{_num(m.get('qb_carries'))} | {_num(m.get('wr_carries'))} |")
    return lines


def _md_spread_table(baseline_spread):
    keys = ("rb1_rushes", "rb2_rushes", "rb3_rushes", "rb_rushes", "rb1_rush_share", "top2_rush_share",
            "wr1_rec_yards_share", "hb_per_team_week_mean")
    places = {"rb1_rush_share": 3, "top2_rush_share": 3, "wr1_rec_yards_share": 3}
    lines = ["| metric | P0 per-repeat range (max − min) |", "|---|---|"]
    for key in keys:
        lines.append(f"| `{key}` | {_num(baseline_spread.get(key), places.get(key, 2))} |")
    return lines


def _md_decision_table(points):
    lines = ["| point | verdict | failed guards | redistribution only |", "|---|---|---|---|"]
    for p in points:
        d = p["decision"]
        failed = "; ".join(d.get("failed") or d.get("failed_guards") or []) or "—"
        lines.append(f"| {p['name']} | {d.get('verdict')} | {failed} | "
                     f"{'yes' if d.get('redistribution_only') else 'no'} |")
    return lines


def markdown(data):
    """The probe report: gate, rotation columns, baseline spread, decisions (§2.4)."""
    points = data["points"]
    lines = ["# Supersim fatigue rotation probe", "",
             f"- Baseline (P0): `{data['baseline']}`",
             f"- Points: {len(points)}; runs read: " + ", ".join(f"`{r}`" for r in data["runs"]),
             f"- Gate (unchanged): A mean score ≤ {data['gate']['A_max']:.3f}, B no stat beyond "
             f"{data['gate']['B_max']:.1f} band widths; C is report-only at the loop's {data['noise_floor']} noise "
             "floor",
             f"- RB1 guard: {data['gate']['rb1_guard'][0]:.0f}–{data['gate']['rb1_guard'][1]:.0f} median carries "
             f"(§2.6 guard 4)",
             f"- Rotation is measured, not gated: a point is worth JR's consideration only by §2.6, against P0's own "
             "per-repeat spread", ""]
    real = data.get("real") or {}
    if real.get("error"):
        lines += [f"Real-NFL medians unavailable ({real['error']}): the nflverse cache is not on this box.", ""]
    else:
        lines += ["Real-NFL medians (2015–2025, from the measurement's own cache): "
                  f"RB1 {_num((real.get('rb1_rushes') or {}).get('median'))} carries, "
                  f"RB2 {_num((real.get('rb2_rushes') or {}).get('median'))}, "
                  f"RB3+ {_num((real.get('rb3_rushes') or {}).get('median'))}, "
                  f"team {_num((real.get('rb_rushes') or {}).get('median'))}; "
                  f"RB1 share {_pct((real.get('rb1_rush_share') or {}).get('median'))}, "
                  f"top-2 {_pct((real.get('top2_rush_share') or {}).get('median'))}.", ""]
    lines += ["## Gate per point", ""] + _md_gate_table(points)
    lines += ["", "## Carries and HB depth (median per team-season; restored = the line-restore variant)", ""] + \
             _md_carry_table(points)
    lines += ["", "## Shares, the WR1 control and the QB/WR leak", ""] + _md_share_table(points)
    lines += ["", "## Baseline spread (P0's own per-repeat range: max − min of its repeat medians)", ""] + \
             _md_spread_table(data["baseline_spread"])
    lines += ["", "## Decisions (§2.6)", ""] + _md_decision_table(points)
    if data.get("redistribution_only"):
        lines += ["", "## Redistribution only (report label, audit-cp M-4847)", "",
                  "RB2 or RB3+ carries rose beyond the baseline spread while the team RB total stayed flat. The §2.6 "
                  "rule is unchanged and these points are rejected by guard 3; they are counted here so JR can judge "
                  "whether the redistribution itself is informative: " +
                  ", ".join(f"`{n}`" for n in data["redistribution_only"]) + "."]
    if data.get("missing"):
        lines += ["", "## Named gaps", ""]
        for item in data["missing"]:
            lines.append(f"- `{item['point']}`: " + "; ".join(item["missing"]))
    return "\n".join(lines) + "\n"


def report(runs, *, out_dir=None):
    """Assemble the probe matrix from run folders (the first is the baseline P0) and write it out.

    Reads each run's `config.json`, `log.jsonl` and `iter_*/snapshot_*.json`, re-scores every snapshot with
    `compare`, and writes `rotation_report.json` + `rotation_report.md` into the baseline run's folder or `out_dir`.
    Returns the report dict (with `paths`). Raises `RotationReportError` for a folder that is not a run or holds no
    scored point."""
    runs = [str(r) for r in runs or ()]
    if not runs:
        raise RotationReportError("no runs given: pass `--runs <dir> [<dir> ...]`, the baseline first")
    points = []
    for path in runs:
        points.append(point_from_run(path, baseline=points[0] if points else None))
    baseline = points[0]
    baseline_spread = metric_spread(baseline.get("repeat_medians"))
    redistribution = [p["name"] for p in points if (p.get("decision") or {}).get("redistribution_only")]
    data = {
        "baseline": baseline["name"],
        "runs": [p["name"] for p in points],
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "gate": {"A_max": GATE_A_MAX, "B_max": GATE_B_MAX, "rb1_guard": list(RB1_GUARD)},
        "noise_floor": NOISE_FLOOR,
        "real": _real_medians(),
        "baseline_spread": baseline_spread,
        "points": points,
        "redistribution_only": redistribution,
        "missing": [{"point": p["name"], "missing": p["missing"]} for p in points if p["missing"]],
    }
    where = out_dir or baseline["run_dir"]
    os.makedirs(where, exist_ok=True)
    json_path = os.path.join(where, "rotation_report.json")
    md_path = os.path.join(where, "rotation_report.md")
    with open(json_path, "w") as fh:
        json.dump(data, fh, indent=1)
    with open(md_path, "w") as fh:
        fh.write(markdown(data))
    data["paths"] = {"json": json_path, "md": md_path}
    return data


def _text_rows(data):
    """One line a point for the CLI's own output (U4 reads this instead of a file)."""
    out = []
    for p in data["points"]:
        m, g, d = p["medians"], p["gate"], p["decision"]
        out.append(
            f"{p['name']:<20} score {_num(p['score'], 3):<7} A {'pass' if g['A'] else 'FAIL':<4} "
            f"B {'pass' if g['B'] else 'FAIL':<4} "
            f"RB1 {_num(m.get('rb1_rushes')):<6} RB2 {_num(m.get('rb2_rushes')):<6} "
            f"RB3+ {_num(m.get('rb3_rushes')):<6} team {_num(m.get('rb_rushes')):<6} "
            f"HB/wk {_num(m.get('hb_per_team_week_mean'), 2):<5} "
            f"RB1sh {_pct(m.get('rb1_rush_share')):<7} top2 {_pct(m.get('top2_rush_share')):<7} "
            f"WR1 {_pct(m.get('wr1_rec_yards_share')):<7} QB {_num(m.get('qb_carries')):<5} "
            f"WR {_num(m.get('wr_carries')):<5} {d.get('verdict')}"
            + (" [redistribution only]" if d.get("redistribution_only") else ""))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="python3 -m engines.tuning.rotation_probe",
        description="Measure, gate and report the RB rotation for the supersim fatigue probe "
                    "(FATIGUE_ROTATION_PROBE_PLAN §2.4–§2.6). Offline: reads run folders only.")
    sub = ap.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("report", help="assemble the probe matrix from run folders and write JSON + markdown")
    rep.add_argument("--runs", nargs="+", required=True, metavar="DIR",
                     help="run folders in point order, the baseline (P0) first")
    rep.add_argument("--out-dir", metavar="DIR",
                     help="where to write rotation_report.json/.md (default: the baseline run's own folder)")
    args = ap.parse_args(argv)
    if args.command != "report":
        print(f"unknown command {args.command!r}", file=sys.stderr)
        return 2
    try:
        data = report(args.runs, out_dir=args.out_dir)
    except RotationReportError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    for line in _text_rows(data):
        print(line)
    print(f"wrote {data['paths']['json']} and {data['paths']['md']} ({len(data['points'])} points)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
