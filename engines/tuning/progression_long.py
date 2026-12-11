"""
Long-horizon progression scoring (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.3–§2.5, Wave 0, U2).

  python3 -m engines.tuning.progression_long <snapshot.json> --seasons 20 --seeds 0,1,2 --measure-only
                                          [--targets data/tuning/decision_targets.json]
                                          [--careers data/history/nfl_careers_through_2025.csv]
                                          [--no-combined]
                                          [--rply-dir data/tuning/seasons/RPLY]
                                          [--out data/tuning/progression_long_measure.json]
                                          [--no-spike] [--spike-seasons 5] [--spike-cap-s 1800]

MEASUREMENT ONLY. The module recommends nothing and writes no engine constant: it replays the engine over a long
horizon with retained per-player histories (progression_fit.replay(..., retain_players=True)), scores completed
careers directly against data/tuning/decision_targets.json, compares the first three replayed seasons with the
on-disk RPLY pilot, and (unless --no-spike) sizes the exit-fidelity gap through retirement_policy. The search
driver that uses this score is a later unit; this CLI refuses to run without --measure-only.

Why the long horizon: the 5-season shape fit cannot see A1 career length, A2 retirement age, A6 draft-by-round
survival or A7 rookie usage at all (plan S3/S4). Here they are read from the replay itself:

  A1  drafted career length, per decision group: completed careers of generated rookies with 1–7 draft round and
      >=12 seasons of runway (entry_season <= horizon_last - 11). Length = last recorded season - entry + 1.
      Median over completed careers (the primary); a Kaplan–Meier median that treats horizon-end survivors as
      censored is printed beside it, with the censored share (plan R4). Snapshot-origin drafted players are
      reported separately as A1.snapshot_origin / A2.snapshot_origin: their entry season is
      first_replay_season - years_pro, so their lengths are TRUNCATED (missed seasons are invisible) and they are
      report-only, never the primary cohort.
  A2  retirement age: age at the last recorded season of the same completed cohort, median per group.
  A6  draft by round: generated drafted rookies with >=4 seasons of runway, `started seasons` counted by the
      replay proxy, share with 2+ started seasons per round 1–7, plus the non-increasing check. Started proxy
      P1 (JR's Q2 answer, the default): starter at the season top AND >=8 assigned games that season. P2
      (starter alone) is printed beside it as a sensitivity line because the replay has no depth charts: slots
      are coarse (REC lumps WR+TE, FRONT lumps DL+LB), the starter rank is recomputed once a season, and a
      downgraded starter still counts if games >= 8 (plan S12/R6).
  A7  rookie usage: generated drafted rookies whose decision group is not OL, first-season assigned games;
      median, share 8+ and share 12+.

Group mapping is decision_compare.mu_group_of on the record's engine_position, so a replay group is the same
group the real targets use (QB/RB/WR/TE/OL/DL/LB/DB/K/P).

Scoring: per gate error = |observed - target| / tolerance, capped at 5.0 (A1 ±1, ±1.5 for QB/K/P; A2 ±1.5;
A6 shares ±0.10 with the monotonic check scored as one error unit per ascending adjacent pair; A7 median ±2 and
shares ±0.10). long_error is the mean of capped gate errors over measured gates. A gate with n < MIN_COHORT
(decision_targets.MIN_COHORT, 15) is NOT MEASURED and contributes a fixed 2.0 to the mean instead of passing
silently (plan §2.3, thresholds "no silent pass"); the report names every penalised gate. A horizon that cannot
measure a required cohort therefore degrades long_error through that penalty and never raises.

The §2.5 combined score lives here too: score_long(history, targets) -> {long_error, gates, penalised, cohorts}
and combined_score(history, careers, targets) -> one dict per evaluation with score, shape_error, long_error,
gates, penalised and detail. Weights default to (0.5, 0.5) = 0.5 * shape_error + 0.5 * long_error and are refused
unless they sum to 1.0 (never silently normalised). shape_error is the existing progression_fit.score() shape half
only (the mean of its `shape.*` entries); the survivor-biased cross-section career half (`career.*`, today's score)
is still computed and reported in detail but EXCLUDED from the objective — JR's Q4 answer: the career component is
a complement in reporting and is replaced in the objective, because A1/A2 now measure careers directly. The search
driver that minimises this objective is a later unit (plan §2.7, U6); its fork/batch search evaluates candidates
in parallel from one incumbent, so its acceptance order differs from the sequential progression_fit.fit() and its
results are not bit-comparable to it (plan R11). progression_fit.fit(long_scorer=...) takes this score as an
optional objective; with no scorer it keeps today's behaviour exactly.

Two caveats this module prints wherever A1/A2 are reported:
- **Who exits is tuned; how many is pinned.** The shared exit step scales every hazard by one factor so the
  expected exits equal the reference rookie class size each season (plan S8), so career-length LEVEL is largely
  set by the snapshot's inflow and not by the exit constants; only composition (and the forced retirement ages)
  can move A1/A2 medians.
- **The (B) spike only sizes the transfer gap.** The replay's exits are the calibration projection's hazards;
  live retirements run through retirement_policy with guards the replay lacks (plan S9). The (B) spike builds a
  RetirementContext per player-season from replay fields only through a stated OVR->employability and
  games->health mapping, so its numbers measure how far that stand-in gets, not what the policy would do live.

Fidelity: the first three replay seasons are compared report-only against the RPLY observables that the replay
can produce (exits/rookies vs newcomers, roster size, 90+/mean OVR/mean age, share of players with games) and
the snapshot-origin A1/A2 medians are set beside RPLY 2028's published drafted medians. It issues no pass/fail,
and it ALWAYS prints the explicitly-unchecked list: A3 head-coach changes, A4.in_season trades, A5 team
movement and completed_games as match outcomes, none of which the replay can produce (plan S14).
"""
import argparse
import datetime as dt
import json
import os
import re
import statistics
import sys
import time
from collections import defaultdict

from engines import retirement_policy as RP
from engines.tuning import decision_compare as DC
from engines.tuning import decision_targets as DT
from engines.tuning import progression_fit as PF

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_TARGETS = os.path.join(ROOT, "data", "tuning", "decision_targets.json")
DEFAULT_RPLY = os.path.join(ROOT, "data", "tuning", "seasons", "RPLY")
DEFAULT_OUT = os.path.join(ROOT, "data", "tuning", "progression_long_measure.json")

GROUP_ORDER = DT.GROUP_ORDER
MIN_COHORT = DT.MIN_COHORT                 # 15: below this a gate is NOT MEASURED, never a silent pass
LONG_MEDIAN_GROUPS = ("QB", "K", "P")      # A1 tolerance ±1.5 instead of ±1 (decision_compare's rule)
A1_TOL, A1_TOL_LONG = 1.0, 1.5
A2_TOL = 1.5
SHARE_TOL = 0.10
ROOKIE_MEDIAN_TOL = 2.0
GATE_ERROR_CAP = 5.0
NOT_MEASURED_PENALTY = 2.0
COMBINED_WEIGHTS = (0.5, 0.5)              # §2.5 search objective: 0.5 * shape_error + 0.5 * long_error (JR Q4)
MIN_RUNWAY_A1 = 12                         # entry_season <= horizon_last - 11
MIN_RUNWAY_A6 = 4                          # entry_season <= horizon_last - 3
STARTED_GAMES = 8                          # the real "started season" bar, reused by proxy P1
REPLAY_ORIGIN = "snapshot"
GENERATED = "generated"
NOT_MEASURED = "NOT MEASURED"
PASS, FAIL = "PASS", "FAIL"

SPIKE_UNIVERSE = "mu:progression-long-replay"
SPIKE_OVR_LOW, SPIKE_OVR_HIGH = 55.0, 95.0  # ability.employability = clamp((ovr - 55) / 40, 0, 1)

# Gates the replay cannot produce at all (plan S14). Printed by every fidelity report, never silently skipped.
UNCHECKED = (
    ("A3", "head-coach changes (RPLY mean 6, PASS) — the replay has no coaches, hirings or firings"),
    ("A4.in_season", "in-season trades (RPLY 19.6667, PASS; JR's week-6 caveat) — the replay has no trades"),
    ("A5", "established players changing teams (RPLY 21.8% -> 14.1%, FAIL) — teams are static in the replay"),
    ("completed_games", "272 match outcomes — the replay assigns games, it plays none"),
)


# ---------------------------------------------------------------- cohort extraction

def _career_records(history):
    """One dict per player seen in a retained history, with the facts the cohorts need. Retained records already
    define entry (first top-of-roster season, or the snapshot approximation) and last (the season he was last
    recorded at the top, which for a leaver is the season he was assigned games and then exited, plan §2.1)."""
    by_pid = defaultdict(list)
    for season in history.get("seasons") or []:
        for r in season.get("player_seasons") or []:
            by_pid[r["pid"]].append(r)
    exits = {}
    for season in history.get("seasons") or []:
        for e in season.get("exits_detail") or []:
            exits.setdefault(e["pid"], e)
    out = []
    for pid, records in by_pid.items():
        records.sort(key=lambda r: r["season"])
        first, last = records[0], records[-1]
        origin = GENERATED if any(r.get("origin") == GENERATED for r in records) \
            else (first.get("origin") or REPLAY_ORIGIN)
        entry = first.get("entry_season")
        if entry is None:
            entry = first["season"]
        out.append({
            "pid": pid, "origin": origin, "entry": entry, "last": last["season"],
            "length": last["season"] - entry + 1, "completed": pid in exits, "exit": exits.get(pid),
            "age_last": last["age"], "group": DC.mu_group_of(first.get("engine_position")),
            "draft_round": first.get("draft_round"), "first_games": first["games"],
            "started_P1": sum(1 for r in records if r["starter"] and r["games"] >= STARTED_GAMES),
            "started_P2": sum(1 for r in records if r["starter"]),
            "records": records,
        })
    return out


def _horizon(history):
    seasons = [s["season"] for s in history.get("seasons") or []]
    return (min(seasons), max(seasons), len(seasons)) if seasons else (None, None, 0)


def km_median(durations, observed):
    """Kaplan–Meier median of `durations` with `observed` True for a completed career and False for a
    horizon-end survivor (censored). None when survival never reaches 0.5 inside the observed window."""
    pairs = sorted((int(d), bool(o)) for d, o in zip(durations, observed))
    n, survival, median = len(pairs), 1.0, None
    i = 0
    while i < len(pairs) and n > 0:
        t = pairs[i][0]
        events = censored = 0
        while i < len(pairs) and pairs[i][0] == t:
            if pairs[i][1]:
                events += 1
            else:
                censored += 1
            i += 1
        survival *= 1.0 - events / n
        if median is None and survival <= 0.5:
            median = t
        n -= events + censored
    return median


def _median(values):
    return round(float(statistics.median(values)), 2) if values else None


def _mean(values):
    return round(sum(values) / len(values), 2) if values else None


def cohorts_from_careers(careers, first_season, last_season):
    """The §2.3 cohorts from per-player career records (poolable across seeds: records are a list, never a dict
    keyed by pid, because the replay mints the same pid range for every seed)."""
    population = {
        "players": len(careers),
        "generated": sum(1 for c in careers if c["origin"] == GENERATED),
        "snapshot": sum(1 for c in careers if c["origin"] == REPLAY_ORIGIN),
    }
    generated = [c for c in careers if c["origin"] == GENERATED and c["draft_round"] in range(1, 8)]
    population["generated_drafted"] = len(generated)
    population["generated_undrafted"] = sum(1 for c in careers if c["origin"] == GENERATED) - len(generated)
    population["snapshot_drafted"] = sum(1 for c in careers
                                         if c["origin"] == REPLAY_ORIGIN and c["draft_round"] in range(1, 8))
    horizon = {"first_season": first_season, "last_season": last_season,
               "seasons": (last_season - first_season + 1) if first_season is not None else 0}
    if last_season is None:
        return {"horizon": horizon, "population": population,
                "A1": {"groups": {}, "pooled": {"n_completed": 0, "n_censored": 0, "median": None, "mean": None,
                                                "km_median": None, "censored_share": None}, "snapshot_origin": {}},
                "A2": {"groups": {}, "snapshot_origin": {}}, "A6": {"P1": {}, "P2": {}},
                "A7": {"n": 0, "median_games": None, "mean_games": None, "share_8plus": None,
                       "share_12plus": None}}

    a1, a2 = {}, {}
    pooled = {"completed": [], "censored": [], "durations": [], "events": []}
    for c in generated:
        if c["entry"] is None or c["last"] is None or c["entry"] > last_season - (MIN_RUNWAY_A1 - 1):
            continue
        grp = c["group"]
        if grp is None:
            continue
        row = a1.setdefault(grp, {"completed": [], "censored": [], "durations": [], "events": []})
        row["durations"].append(c["length"])
        row["events"].append(c["completed"])
        pooled["durations"].append(c["length"])
        pooled["events"].append(c["completed"])
        if c["completed"]:
            row["completed"].append(c["length"])
            pooled["completed"].append(c["length"])
            ages = a2.setdefault(grp, [])
            ages.append(c["age_last"])
        else:
            row["censored"].append(c["length"])
            pooled["censored"].append(c["length"])

    a1_groups = {}
    for grp, row in sorted(a1.items()):
        n_c = len(row["completed"])
        n_x = len(row["censored"])
        a1_groups[grp] = {
            "n_completed": n_c, "n_censored": n_x,
            "median": _median(row["completed"]), "mean": _mean(row["completed"]),
            "km_median": km_median(row["durations"], row["events"]),
            "censored_share": round(n_x / (n_c + n_x), 4) if (n_c + n_x) else None,
        }
    a1_pooled = {
        "n_completed": len(pooled["completed"]), "n_censored": len(pooled["censored"]),
        "median": _median(pooled["completed"]), "mean": _mean(pooled["completed"]),
        "km_median": km_median(pooled["durations"], pooled["events"]),
        "censored_share": round(len(pooled["censored"]) / (len(pooled["completed"]) + len(pooled["censored"])), 4)
        if (pooled["completed"] or pooled["censored"]) else None,
    }
    # snapshot-origin drafted players: report-only, TRUNCATED (entry is first replay season - years_pro)
    snap_a1, snap_a2 = {}, {}
    for c in careers:
        if c["origin"] != REPLAY_ORIGIN or c["draft_round"] not in range(1, 8) or c["group"] is None:
            continue
        row = snap_a1.setdefault(c["group"], {"lengths": [], "n": 0, "n_completed": 0})
        row["n"] += 1
        row["lengths"].append(c["length"])
        if c["completed"]:
            row["n_completed"] += 1
            snap_a2.setdefault(c["group"], []).append(c["age_last"])
    a1_snap = {g: {"n": v["n"], "n_completed": v["n_completed"], "median": _median(v["lengths"]),
                   "mean": _mean(v["lengths"])} for g, v in sorted(snap_a1.items())}
    a2_snap = {g: {"n": len(v), "median": _median(v), "mean": _mean(v)} for g, v in sorted(snap_a2.items())}
    a2_groups = {g: {"n": len(v), "median": _median(v), "mean": _mean(v)} for g, v in sorted(a2.items())}

    # A6: 4+ seasons of runway, started seasons by both proxies
    a6 = {"P1": {}, "P2": {}}
    for c in generated:
        if c["entry"] is None or c["last"] is None or c["entry"] > last_season - (MIN_RUNWAY_A6 - 1):
            continue
        rnd = c["draft_round"]
        for proxy, key in (("P1", "started_P1"), ("P2", "started_P2")):
            row = a6[proxy].setdefault(rnd, {"n": 0, "n_started_2plus": 0})
            row["n"] += 1
            row["n_started_2plus"] += c[key] >= 2
    for proxy in a6:
        for rnd, row in a6[proxy].items():
            row["share_started_2plus"] = round(row["n_started_2plus"] / row["n"], 4) if row["n"] else None

    # A7: rookie usage, drafted skill players (all groups except OL, mirroring decision_targets.py:1000-1005)
    games = [c["first_games"] for c in generated if c["group"] not in (None, "OL")]
    a7 = {
        "n": len(games),
        "median_games": _median(games),
        "mean_games": _mean(games),
        "share_8plus": round(sum(1 for g in games if g >= 8) / len(games), 4) if games else None,
        "share_12plus": round(sum(1 for g in games if g >= 12) / len(games), 4) if games else None,
    }
    return {"horizon": horizon, "population": population,
            "A1": {"groups": a1_groups, "pooled": a1_pooled, "snapshot_origin": a1_snap},
            "A2": {"groups": a2_groups, "snapshot_origin": a2_snap},
            "A6": a6, "A7": a7}


def cohorts(history):
    """§2.3 cohorts from one retained history (see cohorts_from_careers for the pooled form)."""
    first, last, _ = _horizon(history)
    return cohorts_from_careers(_career_records(history), first, last)


# ---------------------------------------------------------------- gate scoring

def _gate(gate, n, observed, target, tolerance, group=None, round_=None, note=""):
    row = {"gate": gate, "group": group, "round": round_, "n": n, "observed": observed, "target": target,
           "tolerance": tolerance, "error": None, "status": NOT_MEASURED, "note": note}
    if n < MIN_COHORT or observed is None:
        row["note"] = note or f"n={n} below MIN_COHORT {MIN_COHORT}: not measured"
        return row
    raw = abs(observed - target) / tolerance
    row["error"] = round(min(raw, GATE_ERROR_CAP), 4)
    row["status"] = PASS if raw <= 1.0 else FAIL
    return row


def gate_detail(cohorts_, targets, proxy="P1"):
    """One entry per gate: {gate, group, round, n, observed, target, tolerance, error, status}. Measured gates
    use the §2.3 tolerances; n < MIN_COHORT is NOT MEASURED (never a silent pass). The A6 monotonic check is
    scored as one error unit per ascending adjacent pair among measured rounds (0 = non-increasing)."""
    gates = []
    drafted_cl = (targets.get("career_length") or {}).get("drafted") or {}
    for grp in GROUP_ORDER:
        tgt = (drafted_cl.get(grp) or {}).get("median")
        if tgt is None:
            continue
        row = cohorts_["A1"]["groups"].get(grp) or {}
        tol = A1_TOL_LONG if grp in LONG_MEDIAN_GROUPS else A1_TOL
        gates.append(_gate(f"A1.{grp}", row.get("n_completed", 0), row.get("median"), tgt, tol, group=grp))
    drafted_ra = (targets.get("retirement_age") or {}).get("drafted") or {}
    for grp in GROUP_ORDER:
        tgt = (drafted_ra.get(grp) or {}).get("median")
        if tgt is None:
            continue
        row = cohorts_["A2"]["groups"].get(grp) or {}
        gates.append(_gate(f"A2.{grp}", row.get("n", 0), row.get("median"), tgt, A2_TOL, group=grp))

    prefix = "A6." if proxy == "P1" else f"A6.{proxy}."
    by_round = (targets.get("draft_by_round") or {})
    measured = []
    for rnd in range(1, 8):
        tgt = (by_round.get(str(rnd)) or {}).get("share_started_2plus")
        if tgt is None:
            continue
        row = (cohorts_["A6"].get(proxy) or {}).get(rnd) or {}
        gate = _gate(f"{prefix}round{rnd}", row.get("n", 0), row.get("share_started_2plus"), tgt, SHARE_TOL,
                     round_=rnd)
        gates.append(gate)
        if gate["status"] != NOT_MEASURED:
            measured.append((rnd, gate["observed"]))
    if len(measured) >= 2:
        violations = sum(1 for i in range(len(measured) - 1) if measured[i][1] < measured[i + 1][1] - 1e-9)
        gates.append({"gate": f"{prefix}monotonic", "group": None, "round": None,
                      "n": sum(1 for _ in measured), "observed": " → ".join(f"R{r} {v:.0%}" for r, v in measured),
                      "target": "non-increasing", "tolerance": 1.0,
                      "error": float(min(violations, GATE_ERROR_CAP)),
                      "status": PASS if violations == 0 else FAIL,
                      "note": "" if violations == 0 else f"{violations} ascending pair(s)"})
    else:
        gates.append({"gate": f"{prefix}monotonic", "group": None, "round": None, "n": len(measured),
                      "observed": None, "target": "non-increasing", "tolerance": 1.0, "error": None,
                      "status": NOT_MEASURED, "note": "fewer than two measured rounds"})

    tru = targets.get("rookie_usage") or {}
    a7 = cohorts_["A7"] or {}
    if tru.get("median_games") is not None:
        gates.append(_gate("A7.median_games", a7.get("n", 0), a7.get("median_games"), tru["median_games"],
                           ROOKIE_MEDIAN_TOL))
    for key in ("share_8plus", "share_12plus"):
        if tru.get(key) is not None:
            gates.append(_gate(f"A7.{key}", a7.get("n", 0), a7.get(key), tru[key], SHARE_TOL))
    return gates


def long_error(detail):
    """§2.5: (mean of capped gate errors over measured gates with a fixed 2.0 per NOT MEASURED gate,
    penalised gate names). None when there is no gate at all."""
    values, penalised = [], []
    for gate in detail:
        if gate.get("status") == NOT_MEASURED:
            penalised.append(gate["gate"])
        elif gate.get("error") is not None:
            values.append(min(gate["error"], GATE_ERROR_CAP))
    total = values + [NOT_MEASURED_PENALTY] * len(penalised)
    return (round(sum(total) / len(total), 4) if total else None), penalised


# ---------------------------------------------------------------- combined score (§2.5)

def score_long(history, targets, proxy="P1"):
    """The long half of the §2.5 objective for one retained history: {long_error, gates, penalised, cohorts}.
    Built entirely on U2's cohorts()/gate_detail()/long_error(), so an unmeasurable cohort degrades through the
    2.0 NOT MEASURED penalty and never raises; `penalised` names the gates that were charged it."""
    co = cohorts(history)
    gates = gate_detail(co, targets, proxy=proxy)
    value, penalised = long_error(gates)
    return {"long_error": value, "gates": gates, "penalised": penalised, "cohorts": co}


def _weights(weights):
    """Validate the §2.5 weight pair: two non-negative numbers that sum to 1.0. A pair that does not is refused,
    never silently normalised."""
    try:
        w_shape, w_long = (float(w) for w in weights)
    except (TypeError, ValueError):
        raise ValueError(f"combined weights must be a pair of numbers, got {weights!r}")
    if w_shape < 0 or w_long < 0:
        raise ValueError(f"combined weights must be non-negative, got {weights!r}")
    if abs((w_shape + w_long) - 1.0) > 1e-9:
        raise ValueError(f"combined weights must sum to 1.0, got {w_shape + w_long:g}")
    return w_shape, w_long


def combine(shape_error, long_error, weights=COMBINED_WEIGHTS):
    """0.5 * shape_error + 0.5 * long_error (or the given weights). A component with nothing to measure on its own
    degrades to the other one rather than raising; only two empty halves give None."""
    w_shape, w_long = _weights(weights)
    if shape_error is None and long_error is None:
        return None
    if long_error is None:
        return round(shape_error, 4)
    if shape_error is None:
        return round(long_error, 4)
    return round(w_shape * shape_error + w_long * long_error, 4)


def _mean_prefix(rows, prefix):
    values = [r["error"] for r in rows if str(r.get("key", "")).startswith(prefix)]
    return round(sum(values) / len(values), 4) if values else None


def combined_score(history, careers, targets, proxy="P1", weights=COMBINED_WEIGHTS):
    """§2.5: one dict per evaluation: {score, shape_error, long_error, gates, penalised, detail}.

    score = weights[0] * shape_error + weights[1] * long_error (default 0.5/0.5; a pair that does not sum to 1.0
    is refused). shape_error is progression_fit.score()'s SHAPE half only — the mean of its `shape.*` errors —
    because that is the part of the 5-season score the long horizon does not already measure. The survivor-biased
    cross-section career half (`career.*`) is still computed and reported in `detail` (it is today's score,
    `detail["legacy_score"]`) but is excluded from the combined objective: JR's Q4 answer, complement in
    reporting and replace in the objective, because A1/A2 now measure careers directly.

    `detail` is a plain dict: the shape and career rows, the legacy rows and score, the weights, the proxy and the
    per-gate detail. The short row list a report prints is `objective_rows()`, the legacy rows plus one `long.<gate>`
    row per gate whose error is the one the objective charges (2.0 for a NOT MEASURED gate).
    """
    w_shape, w_long = _weights(weights)
    legacy_score, rows = PF.score(history, careers)
    shape_error = _mean_prefix(rows, "shape.")
    career_error = _mean_prefix(rows, "career.")
    long = score_long(history, targets, proxy=proxy)
    score = combine(shape_error, long["long_error"], (w_shape, w_long))
    detail = {
        "shape_error": shape_error,
        "career_error": career_error,
        "shape_rows": [r for r in rows if str(r.get("key", "")).startswith("shape.")],
        "career_rows": [r for r in rows if str(r.get("key", "")).startswith("career.")],
        "legacy_rows": rows,
        "legacy_score": legacy_score,
        "long_error": long["long_error"],
        "gates": long["gates"],
        "penalised": long["penalised"],
        "weights": [w_shape, w_long],
        "proxy": proxy,
    }
    return {"score": score, "shape_error": shape_error, "long_error": long["long_error"],
            "gates": long["gates"], "penalised": long["penalised"], "detail": detail}


def objective_rows(combined):
    """The combined evaluation as report-shaped rows: every legacy shape/career row plus one `long.<gate>` row per
    gate. A NOT MEASURED gate carries the fixed 2.0 the objective charges it, so the rows sum to the objective's
    own terms instead of hiding a gate the search was penalised for."""
    rows = list((combined.get("detail") or {}).get("legacy_rows") or [])
    for gate in combined.get("gates") or []:
        rows.append({"key": f"long.{gate['gate']}", "sim": gate.get("observed"), "target": gate.get("target"),
                     "tol": gate.get("tolerance"),
                     "error": gate["error"] if gate.get("error") is not None else NOT_MEASURED_PENALTY,
                     "n": gate.get("n"), "status": gate.get("status")})
    return rows


# ---------------------------------------------------------------- RPLY fidelity

def _load_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


_PLAYERS_WITH_LINES = re.compile(r"players with lines:\s*([0-9,]+)")


def _players_with_lines(path):
    try:
        with open(path) as f:
            for line in f:
                m = _PLAYERS_WITH_LINES.search(line)
                if m:
                    return int(m.group(1).replace(",", ""))
    except OSError:
        return None
    return None


def _rply_year(year, rply_dir):
    """{inflow, career_length medians, retirement_age medians} for one RPLY decision report, or None."""
    data = _load_json(os.path.join(rply_dir, f"decisions_{year}.json"))
    if not data:
        return None
    observed = data.get("observed") or {}
    inflow = ((observed.get("player_inflow") or {}).get("seasons") or {}).get(str(year)) or {}
    if inflow.get("newcomers") is None:
        return None
    return {
        "newcomers": inflow.get("newcomers"), "drafted": inflow.get("drafted"),
        "undrafted": inflow.get("undrafted"), "veteran_newcomers": inflow.get("veteran_newcomers"),
        "roster_slots": inflow.get("roster_slots"),
        "career_length": {g: (r or {}).get("median")
                          for g, r in ((observed.get("career_length") or {}).get("drafted") or {}).items()},
        "retirement_age": {g: (r or {}).get("median")
                           for g, r in ((observed.get("retirement_age") or {}).get("drafted") or {}).items()},
    }


def fidelity(history, rply_dir=DEFAULT_RPLY):
    """§2.3 RPLY fidelity report. Report-only, no pass/fail; tolerates every missing file as NOT AVAILABLE and
    always carries the explicitly-unchecked gate list."""
    years = {}
    for year in (2027, 2028):
        years[year] = _rply_year(year, rply_dir)
    lines = {}
    for year in (2027, 2028):
        lines[year] = _players_with_lines(os.path.join(rply_dir, f"season_{year}.md"))
    out = {"rply_dir": rply_dir, "available": any(years.values()), "inflow": [], "roster": {},
           "shape": [], "with_lines": [], "snapshot_origin": {}, "unchecked": [{"gate": g, "why": w}
                                                                              for g, w in UNCHECKED],
           "missing": []}
    seasons = history.get("seasons") or []
    out["roster"]["replay_size"] = history.get("players")
    for i, season in enumerate(seasons[:3]):
        year = 2027 + i
        rply = years.get(2027 + i)
        row = {"replay_season": season["season"], "exits": season.get("exits"), "rookies": season.get("rookies"),
               "rply_year": year}
        if rply is None:
            row["status"] = "NOT AVAILABLE"
            row["reason"] = f"decisions_{year}.json missing or unreadable"
            out["missing"].append(os.path.join(rply_dir, f"decisions_{year}.json"))
        else:
            row.update({"rply_newcomers": rply["newcomers"], "rply_drafted": rply["drafted"],
                        "rply_undrafted": rply["undrafted"],
                        "ratio_exits": round(season["exits"] / rply["newcomers"], 3) if rply["newcomers"] else None,
                        "ratio_rookies": round(season["rookies"] / rply["newcomers"], 3)
                        if rply["newcomers"] else None, "status": "OK"})
        out["inflow"].append(row)
        if rply and rply.get("roster_slots"):
            out["roster"][str(year)] = {"rply_roster_slots": rply["roster_slots"],
                                        "ratio": round(history["players"] / rply["roster_slots"], 3)
                                        if history.get("players") else None}
        sh = season.get("shape") or {}
        shape_row = {"replay_season": season["season"], "rply_year": year,
                     "replay": {k: sh.get(k) for k in ("count_90_plus", "avg_ovr", "avg_age")}}
        if rply is None:
            shape_row["status"] = "NOT AVAILABLE"
        else:
            snap_path = os.path.join(rply_dir, f"snapshot_{year}.json")
            snap = _load_json(snap_path)
            if not snap:
                shape_row["status"] = "NOT AVAILABLE"
                shape_row["reason"] = f"snapshot_{year}.json missing or unreadable"
                out["missing"].append(snap_path)
            else:
                rsh = PF.league_from_snapshot(snap)["shape"]
                shape_row["rply"] = {k: rsh.get(k) for k in ("count_90_plus", "avg_ovr", "avg_age", "players")}
                shape_row["delta"] = {k: round((sh.get(k) or 0) - (rsh.get(k) or 0), 2)
                                      for k in ("count_90_plus", "avg_ovr", "avg_age")}
                shape_row["status"] = "OK"
        out["shape"].append(shape_row)

        recs = season.get("player_seasons") or []
        games_share = round(sum(1 for r in recs if r["games"] > 0) / len(recs), 4) if recs else None
        wl = {"replay_season": season["season"], "replay_share_games_gt0": games_share, "replay_n": len(recs),
              "rply_year": year, "rply_players_with_lines": lines.get(year)}
        if rply and lines.get(year) is not None:
            slots = rply.get("roster_slots")
            wl["rply_share_of_slots"] = round(lines[year] / slots, 4) if slots else None
            snap_path = os.path.join(rply_dir, f"snapshot_{year}.json")
            snap = _load_json(snap_path)
            rostered = len(PF.league_from_snapshot(snap)["players"]) if snap else None
            wl["rply_rostered"] = rostered
            wl["rply_share_of_rostered"] = round(lines[year] / rostered, 4) if rostered else None
            wl["status"] = "OK"
        else:
            wl["status"] = "NOT AVAILABLE"
        out["with_lines"].append(wl)

    # snapshot-origin A1/A2 medians (truncated) against RPLY 2028's published drafted medians (full years pro)
    co = cohorts_from_careers(_career_records(history), *_horizon(history)[:2])
    rply28 = years.get(2028) or {}
    snap = {"note": "snapshot-origin lengths are truncated (entry = first replay season - years_pro; missed "
                    "seasons are invisible) against RPLY full years-pro medians: report-only, never a gate",
            "A1": {}, "A2": {}, "available": bool(rply28)}
    for grp, row in co["A1"]["snapshot_origin"].items():
        target = (rply28.get("career_length") or {}).get(grp)
        snap["A1"][grp] = {"n": row["n"], "median": row["median"], "rply_2028_median": target,
                           "delta": round(row["median"] - target, 2)
                           if row["median"] is not None and target is not None else None}
    for grp, row in co["A2"]["snapshot_origin"].items():
        target = (rply28.get("retirement_age") or {}).get(grp)
        snap["A2"][grp] = {"n": row["n"], "median": row["median"], "rply_2028_median": target,
                           "delta": round(row["median"] - target, 2)
                           if row["median"] is not None and target is not None else None}
    out["snapshot_origin"] = snap
    return out


def format_fidelity(fid):
    """Markdown block for the fidelity report; always ends with the NOT CHECKED list."""
    lines = ["## RPLY first-3-seasons fidelity (report-only, no pass/fail)", "",
             f"- Source: `{fid['rply_dir']}`; available: {fid['available']}", ""]
    if fid.get("roster", {}).get("replay_size") is not None:
        lines.append(f"- Replay roster size **{fid['roster']['replay_size']}** (constant by construction).")
        for year, row in sorted((k, v) for k, v in fid["roster"].items() if k != "replay_size"):
            lines.append(f"  - vs RPLY {year} signed-or-played roster slots {row['rply_roster_slots']}: "
                         f"ratio {row['ratio']}")
        lines.append("")
    lines += ["### Inflow: exits and rookies vs RPLY newcomers", "",
              "| replay season | exits | rookies | RPLY year | newcomers | drafted | undrafted | exits/newcomers | "
              "rookies/newcomers |", "|---|---|---|---|---|---|---|---|---|"]
    for row in fid["inflow"]:
        if row.get("status") != "OK":
            lines.append(f"| {row['replay_season']} | {row['exits']} | {row['rookies']} | {row['rply_year']} | "
                         f"NOT AVAILABLE | — | — | — | — |")
            continue
        lines.append(f"| {row['replay_season']} | {row['exits']} | {row['rookies']} | {row['rply_year']} | "
                     f"{row['rply_newcomers']} | {row['rply_drafted']} | {row['rply_undrafted']} | "
                     f"{row['ratio_exits']} | {row['ratio_rookies']} |")
    lines += ["", "The scale gap is reference-class size vs true inflow: the replay's expected exits are pinned to "
              "its rookie class each season (S8), so `exits/newcomers` below 1 is the inflow shortfall, not a "
              "hazard result.", "", "### League shape vs RPLY snapshots", "",
              "| replay season | RPLY year | count 90+ (replay / RPLY) | mean OVR | mean age |", "|---|---|---|---|---|"]
    for row in fid["shape"]:
        if row.get("status") != "OK":
            lines.append(f"| {row['replay_season']} | {row['rply_year']} | NOT AVAILABLE | — | — |")
            continue
        r, t = row["replay"], row["rply"]
        lines.append(f"| {row['replay_season']} | {row['rply_year']} | {r['count_90_plus']} / {t['count_90_plus']} "
                     f"| {r['avg_ovr']} / {t['avg_ovr']} | {r['avg_age']} / {t['avg_age']} |")
    lines += ["", "### Players with games", "",
              "| replay season | RPLY year | replay share games>0 (n) | RPLY players with lines | share of slots | "
              "share of rostered |", "|---|---|---|---|---|---|"]
    for row in fid["with_lines"]:
        if row.get("status") != "OK":
            lines.append(f"| {row['replay_season']} | {row['rply_year']} | {row['replay_share_games_gt0']} "
                         f"({row['replay_n']}) | NOT AVAILABLE | — | — |")
            continue
        lines.append(f"| {row['replay_season']} | {row['rply_year']} | {row['replay_share_games_gt0']} "
                     f"({row['replay_n']}) | {row['rply_players_with_lines']} | {row['rply_share_of_slots']} | "
                     f"{row['rply_share_of_rostered']} |")
    so = fid["snapshot_origin"]
    lines += ["", "### Snapshot-origin A1/A2 medians vs RPLY 2028 (truncated vs full years pro)", "",
              f"{so['note']}", ""]
    if not so["available"]:
        lines.append("RPLY 2028 medians NOT AVAILABLE (decisions_2028.json missing or unreadable).")
    else:
        lines += ["| group | A1 n | A1 median | RPLY 2028 A1 | delta | A2 n | A2 median | RPLY 2028 A2 | delta |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for grp in GROUP_ORDER:
            a1 = (so["A1"].get(grp) or {})
            a2 = (so["A2"].get(grp) or {})
            if not a1 and not a2:
                continue
            lines.append(f"| {grp} | {a1.get('n', '—')} | {a1.get('median', '—')} | {a1.get('rply_2028_median', '—')} "
                         f"| {a1.get('delta', '—')} | {a2.get('n', '—')} | {a2.get('median', '—')} "
                         f"| {a2.get('rply_2028_median', '—')} | {a2.get('delta', '—')} |")
    lines += ["", "### NOT CHECKED (the replay cannot produce these — plan S14)", ""]
    for item in fid["unchecked"]:
        lines.append(f"- **{item['gate']}** — {item['why']}")
    if fid.get("missing"):
        lines += ["", "Missing files: " + ", ".join(f"`{m}`" for m in fid["missing"])]
    lines.append("")
    return lines


# ---------------------------------------------------------------- retirement-policy spike (B)

def _employability(ovr):
    """The stated OVR -> ability.employability stand-in: linear clamp, 55 -> 0.0 and 95 -> 1.0 (unverified as a
    faithful input; measuring that is part of what the spike is for)."""
    return max(0.0, min(1.0, (float(ovr) - SPIKE_OVR_LOW) / (SPIKE_OVR_HIGH - SPIKE_OVR_LOW)))


def _context(record, starter_games):
    games = max(0, min(int(record["games"]), int(starter_games) or 17))
    return RP.RetirementContext(
        universe_id=SPIKE_UNIVERSE, person_key=f"replay:{record['pid']}", player_id=record["pid"],
        pgid=record["pid"], earned_season=record["season"], decision_season=record["season"],
        age=record["age"], position=record.get("engine_position") or record.get("position"),
        ability={"coverage": "partial", "employability": _employability(record["ovr"])},
        health={"coverage": "partial", "burden": round(max(0.0, min(1.0, (starter_games - games) / starter_games)), 3)},
        opportunity={"coverage": "complete", "has_contract": True, "market_open": False, "offer_ids": []},
        career={"verified_seasons": int(record.get("years_pro") or 0)},
        earnings={"secure": None}, goals=(), attachment={}, feature_view=None,
        evidence={"source": "replay", "ovr": record["ovr"], "games": games})


def retirement_spike(snapshot, seasons=5, seed=0, cap_s=1800, log=None):
    """§2.4(B): replay `seasons` with retained histories, then run calibrated_active_policy over every
    player-season through evaluate_active_retirement (features off, native_status Signed). Capped at `cap_s`
    wall; a capped run reports partial counts and stops rather than pretending to have finished."""
    log = log or (lambda *_: None)
    t0 = time.time()
    history = PF.replay(snapshot, seasons=seasons, seed=seed, retain_players=True)
    replay_s = time.time() - t0
    starter_games = float((history.get("role_games") or {}).get("starter") or 16.0)
    policy = RP.calibrated_active_policy()
    seasons_out, intents, blocked_position, incomplete = [], {}, 0, False
    build_s = eval_s = 0.0
    for season in history.get("seasons") or []:
        if time.time() - t0 > cap_s:
            incomplete = True
            break
        b0 = time.time()
        ctxs = []
        for record in season.get("player_seasons") or []:
            if record.get("engine_position") not in policy.position_groups:
                blocked_position += 1
                continue
            ctxs.append((record, _context(record, starter_games)))
        build_s += time.time() - b0
        e0 = time.time()
        intents_this = []
        for record, ctx in ctxs:
            decision = RP.evaluate_active_retirement(ctx, policy, features_enabled=False, checkpoint="OPEN",
                                                     production=False, native_status="Signed")
            if decision.intent == "RETIRE_INTENT":
                intents_this.append(record)
                intents.setdefault(record["pid"], record)
        eval_s += time.time() - e0
        ages = [r["age"] for r in intents_this]
        seasons_out.append({"season": season["season"], "evaluated": len(ctxs), "intents": len(intents_this),
                            "intent_age_median": _median(ages), "replay_exits": season.get("exits"),
                            "intent_share_of_evaluated": round(len(intents_this) / len(ctxs), 4) if ctxs else None})
    total_s = time.time() - t0
    by_group = defaultdict(list)
    for record in intents.values():
        grp = DC.mu_group_of(record.get("engine_position"))
        if grp:
            by_group[grp].append(record["age"])
    exits = [e for season in history.get("seasons") or [] for e in season.get("exits_detail") or []]
    exit_ages = [e["age"] for e in exits]
    exit_by_group = defaultdict(list)
    for e in exits:
        grp = DC.mu_group_of(e.get("engine_position"))
        if grp:
            exit_by_group[grp].append(e["age"])
    status = "timeout" if incomplete else "ok"
    changed = bool(blocked_position) and not intents
    if changed:
        status = "incomplete"
    out = {"status": status, "requested_seasons": seasons, "seed": seed, "policy_version": policy.version,
           "mapping": {
               "ability": "ability.employability = clamp((ovr - 55) / 40, 0, 1), coverage partial",
               "health": f"health.burden = clamp((starter_games - games) / starter_games, 0, 1) with "
                         f"starter_games={starter_games}, coverage partial (the retained record carries games, "
                         "not the replay's own missed/IR weeks)",
               "opportunity": "coverage complete, has_contract=True, market_open=False, offer_ids=[]",
               "career": "verified_seasons = years_pro; earnings secure=None; goals (); attachment {}; features off",
               "status": "native_status=Signed, checkpoint=OPEN, production=False",
           },
           "cost": {"replay_s": round(replay_s, 1), "context_build_s": round(build_s, 2),
                    "evaluate_s": round(eval_s, 2), "total_s": round(total_s, 1), "cap_s": cap_s,
                    "us_per_decision": round(eval_s / max(1, sum(s["evaluated"] for s in seasons_out)) * 1e6, 1)},
           "seasons": seasons_out,
           "exit_age_median": _median(exit_ages), "intent_age_median": _median([r["age"] for r in intents.values()]),
           "intents_total": len(intents), "exits_total": len(exits),
           "per_group": {grp: {"intent_n": len(by_group.get(grp, [])),
                               "intent_age_median": _median(by_group.get(grp, [])),
                               "exit_n": len(exit_by_group.get(grp, [])),
                               "exit_age_median": _median(exit_by_group.get(grp, []))}
                         for grp in GROUP_ORDER if by_group.get(grp) or exit_by_group.get(grp)},
           "blocked_position": blocked_position, "partial": incomplete,
           "note": ("capped at the wall clock; partial counts above are not science" if incomplete else "")}
    if changed:
        out["note"] = "no intents and every evaluated position was blocked; policy mapping is unusable"
    return out


# ---------------------------------------------------------------- report

def _gate_table(gates):
    lines = ["| gate | n | observed | target | tol | error | status |", "|---|---|---|---|---|---|---|"]
    for g in gates:
        obs = "—" if g.get("observed") is None else g["observed"]
        err = "—" if g.get("error") is None else f"{g['error']:g}"
        tol = "—" if g.get("tolerance") is None else f"{g['tolerance']:g}"
        lines.append(f"| `{g['gate']}` | {g['n']} | {obs} | {g['target']} | {tol} | {err} | {g['status']} |")
    return lines


def format_report(report):
    """Markdown report. Recommendation-only, no pass/fail verdict anywhere."""
    meta, cost = report["meta"], report["cost"]
    le = report["long_error"]
    lines = ["# Long-horizon progression measurement (recommendation only)", "",
             f"- Snapshot: `{meta['snapshot']}`",
             f"- Replay: {meta['seasons']} seasons x seeds {meta['seeds']}, retained per-player histories, "
             f"current constants, league term on",
             f"- Measured cost: **{cost['mean_seconds_per_season']:.2f} s/season** "
             f"(per seed: {', '.join(f'{s:.2f}' for s in cost['seconds_per_season'])}) — "
             f"{cost['wall_s']:.0f} s wall for the measurement replays",
             f"- **Long error (P1): {le['pooled']}** (per seed: "
             f"{', '.join(f'{s:.3f}' for s in le['by_seed'].values())}); "
             f"penalised NOT MEASURED gates: {', '.join(le['penalised']) or 'none'}"]
    comb = report.get("combined")
    if comb:
        cp = comb["pooled"]
        w0, w1 = comb["weights"]
        lines.append(f"- **Combined score (P1): {cp['score']}** = {w0:g} × shape error {cp['shape_error']} + "
                     f"{w1:g} × long error {cp['long_error']}; the career.* cross-section half of today's score is "
                     f"reported below and excluded from the objective (JR Q4)")
    lines += ["- **`applied: false`** — nothing was written to `engines/progression.py`; these numbers recommend "
              "nothing on their own. The search driver is a later unit.", "",
              "## Caveats carried with every A1/A2 number", "",
             "- **Who exits is tuned; how many is pinned.** The shared exit step scales hazards so expected exits "
             "equal the reference rookie class size each season (plan S8), so career-length level follows snapshot "
             "inflow; exit constants redistribute who leaves and move A1/A2 only through composition and the forced "
             "retirement ages. The inflow ratio is in the fidelity table below.",
             "- **Started proxy.** P1 = starter at the season top and games >= 8 (default, JR Q2); P2 = starter "
             "alone, printed as sensitivity. Slots are coarse (REC lumps WR+TE, FRONT lumps DL+LB), recomputed once "
             "a season; the replay has no depth charts (plan S12/R6).",
             "- **NOT MEASURED is a penalty, not a pass.** A gate with n < 15 contributes a fixed 2.0 to long_error "
             "and is named above; the search cannot profit from an unmeasurable gate.",
             "- **Censoring.** The primary A1 median is completed careers with >=12 seasons of runway; the "
             "Kaplan–Meier median treating horizon-end survivors as censored, and the censored share, are printed "
             "below (plan R4). Snapshot-origin medians are truncated and report-only.", ""]

    a1, a2, a6, a7 = report["cohorts"]["A1"], report["cohorts"]["A2"], report["cohorts"]["A6"], report["cohorts"]["A7"]
    pop = report["cohorts"]["population"]
    lines += ["## Population", "",
              f"- Replay horizon {report['cohorts']['horizon']['first_season']}–"
              f"{report['cohorts']['horizon']['last_season']} "
              f"({report['cohorts']['horizon']['seasons']} seasons), pooled over {len(meta['seeds'])} seed(s).",
              f"- {pop['players']} player-careers: {pop['generated']} generated rookies "
              f"({pop['generated_drafted']} drafted 1–7, {pop['generated_undrafted']} undrafted/unset), "
              f"{pop['snapshot']} snapshot-origin ({pop['snapshot_drafted']} drafted 1–7).", ""]

    lines += ["## Gates (P1 started proxy, pooled over seeds)", ""] + _gate_table(report["gates"]["P1"]) + [""]
    p2 = report["gates"].get("A6_P2") or []
    if p2:
        lines += ["### A6 sensitivity: P2 (starter alone)", ""] + _gate_table(p2) + [""]

    if comb:
        cp = comb["pooled"]
        w0, w1 = comb["weights"]
        lines += ["## Combined score (§2.5)", "",
                  f"**combined = {w0:g} × shape_error + {w1:g} × long_error.** The career half of today's "
                  "cross-section score (survivor-biased: 1,713 of 1,886 careers still going) is reported beside it "
                  "and excluded from the objective, because A1/A2 now measure careers directly (JR Q4: complement "
                  "in reporting, replace in objective). The search driver that minimises this is a later unit; its "
                  "batch acceptance order differs from the sequential fit (plan R11).",
                  "", "| seed | shape error | long error | combined | penalised gates |", "|---|---|---|---|---|"]
        for seed, row in comb["by_seed"].items():
            lines.append(f"| {seed} | {row['shape_error']} | {row['long_error']} | {row['score']} | "
                         f"{', '.join(row['penalised']) or 'none'} |")
        lines += [f"| **pooled** | {cp['shape_error']} | {cp['long_error']} | **{cp['score']}** | "
                  f"{', '.join(cp['penalised']) or 'none'} |",
                  "", f"Career targets from `{comb.get('careers') or 'careers CSV'}`; the pooled shape error is the "
                  "mean of the per-seed shape halves, the pooled long error is scored over the pooled cohorts.", ""]

    lines += ["## A1 censoring and Kaplan–Meier sensitivity", "",
              "| group | n completed | n censored | completed median | mean | KM median | censored share |",
              "|---|---|---|---|---|---|---|"]
    for grp, row in [(g, a1["groups"].get(g)) for g in GROUP_ORDER if a1["groups"].get(g)]:
        lines.append(f"| {grp} | {row['n_completed']} | {row['n_censored']} | {row['median']} | {row['mean']} | "
                     f"{row['km_median']} | {row['censored_share']} |")
    p = a1["pooled"]
    lines.append(f"| **pooled** | {p['n_completed']} | {p['n_censored']} | {p['median']} | {p['mean']} | "
                 f"{p['km_median']} | {p['censored_share']} |")
    lines += ["", "A1 completed-only median vs KM median is the censoring sensitivity (harness R4): a material gap "
              "means completed-only is biased short for the long-career groups.", ""]

    lines += ["## A2 retirement age (completed drafted careers)", "",
              "| group | n | median | mean | target |", "|---|---|---|---|---|"]
    drafted_ra = ((report.get("targets") or {}).get("retirement_age") or {}).get("drafted") or {}
    for grp in GROUP_ORDER:
        row = a2["groups"].get(grp)
        if row:
            lines.append(f"| {grp} | {row['n']} | {row['median']} | {row['mean']} | "
                         f"{(drafted_ra.get(grp) or {}).get('median', '—')} |")
    lines += ["", "## A6 started shares by round (P1 and P2)", "",
              "| round | n | P1 share 2+ | P2 share 2+ | target |", "|---|---|---|---|---|"]
    drafted_rnd = (report.get("targets") or {}).get("draft_by_round") or {}
    for rnd in range(1, 8):
        r1 = a6["P1"].get(rnd) or {}
        r2 = a6["P2"].get(rnd) or {}
        lines.append(f"| {rnd} | {r1.get('n', 0)} | {r1.get('share_started_2plus', '—')} | "
                     f"{r2.get('share_started_2plus', '—')} | "
                     f"{(drafted_rnd.get(str(rnd)) or {}).get('share_started_2plus', '—')} |")
    lines += ["", "## A7 rookie usage (generated drafted, all groups except OL)", "",
              f"- n = {a7['n']}, median games = {a7['median_games']}, mean = {a7['mean_games']}, "
              f"share 8+ = {a7['share_8plus']}, share 12+ = {a7['share_12plus']}", ""]

    sp = report.get("spike") or {}
    lines += ["## (B) retirement-policy spike (§2.4B)", ""]
    if not sp:
        lines.append("Spike not run (`--no-spike`).")
    elif sp.get("status") == "timeout":
        lines += [f"**Timed out at the {sp['cost']['cap_s']} s cap** after {len(sp['seasons'])} season(s); the "
                  f"partial counts below are not science. Cost: replay {sp['cost']['replay_s']} s, context build "
                  f"{sp['cost']['context_build_s']} s, evaluate {sp['cost']['evaluate_s']} s.", ""]
    else:
        lines += [f"- Policy `{sp['policy_version']}` over {sp['seasons'][0]['season'] if sp['seasons'] else '—'}–"
                  f"{sp['seasons'][-1]['season'] if sp['seasons'] else '—'} ({sp['seasons'][0]['evaluated'] if sp['seasons'] else 0} "
                  "player-seasons a season), features off, native_status Signed.",
                  f"- Cost: replay {sp['cost']['replay_s']} s, context build {sp['cost']['context_build_s']} s, "
                  f"evaluate {sp['cost']['evaluate_s']} s ({sp['cost']['us_per_decision']} µs a decision), "
                  f"total {sp['cost']['total_s']} s of the {sp['cost']['cap_s']} s cap.",
                  f"- Exit counts: policy intents {sp['intents_total']} vs replay exits {sp['exits_total']} "
                  f"(median exit age: policy {sp['intent_age_median']} vs replay {sp['exit_age_median']}).", "",
                  "| season | evaluated | policy intents | replay exits | intent age median |", "|---|---|---|---|---|"]
        lines += [f"| {s['season']} | {s['evaluated']} | {s['intents']} | {s['replay_exits']} | "
                  f"{s['intent_age_median']} |" for s in sp["seasons"]]
        lines += ["", "| group | policy intent n | policy age median | replay exit n | replay exit age median | "
                      "RPLY 2028 A2 median | (A) long-run A2 median |",
                  "|---|---|---|---|---|---|---|"]
        ref = sp.get("reference") or {}
        rply_a2 = ref.get("rply_2028_A2") or {}
        long_a2 = ref.get("A") or {}
        for grp, row in sp["per_group"].items():
            lines.append(f"| {grp} | {row['intent_n']} | {row['intent_age_median']} | {row['exit_n']} | "
                         f"{row['exit_age_median']} | {rply_a2.get(grp, '—')} | {long_a2.get(grp, '—')} |")
        lines += ["", "**Mapping (stated, unverified):** " + "; ".join(f"{k}: {v}" for k, v in sp["mapping"].items()),
                  "", "A1 cannot be compared inside a 5-season spike (no player has 12 seasons of runway); the "
                  "long-run A1/A2 reference is the table above. A2 per group here is censored at 5 seasons.", ""]
        if sp.get("note"):
            lines += [sp["note"], ""]

    lines += format_fidelity(report["fidelity"])

    lines += ["## Reading this report", "",
              "No pass/fail verdict is issued. The gate statuses use the real-NFL tolerances so a builder and an "
              "auditor can read the same rows, and long_error is the objective a later search would minimise — it "
              "is not a quality verdict on the engine. The fidelity section is report-only; its unchecked list is "
              "the honest boundary of what a replay can compare.", ""]
    return "\n".join(lines)


def write_measure(report, out=DEFAULT_OUT):
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        json.dump(report, f, indent=1, default=str)
    md = os.path.splitext(out)[0] + ".md"
    with open(md, "w") as f:
        f.write(format_report(report))
    return out, md


# ---------------------------------------------------------------- CLI

def _target_subset(targets):
    """The gate-relevant slice of decision_targets.json, so the measurement JSON stays a measurement."""
    drafted_cl = (targets.get("career_length") or {}).get("drafted") or {}
    drafted_ra = (targets.get("retirement_age") or {}).get("drafted") or {}
    return {
        "career_length": {"drafted": {g: {"median": (r or {}).get("median")} for g, r in drafted_cl.items()}},
        "retirement_age": {"drafted": {g: {"median": (r or {}).get("median")} for g, r in drafted_ra.items()}},
        "draft_by_round": {r: {"share_started_2plus": (v or {}).get("share_started_2plus")}
                           for r, v in (targets.get("draft_by_round") or {}).items()},
        "rookie_usage": targets.get("rookie_usage") or {},
        "meta": {"seasons": ((targets.get("meta") or {}).get("seasons"))},
    }


def measure(snapshot, seasons=20, seeds=(0,), targets=None, careers=None, rply_dir=DEFAULT_RPLY, spike=True,
            spike_seasons=5, spike_cap_s=1800, snapshot_path=None, log=None):
    """Run the retained replay per seed, pool the careers, score, and build the report payload. No search.

    `careers` (progression_fit.career_targets()) is optional: when supplied, every seed's replay is also scored
    through combined_score() and the report prints the §2.5 combined score beside the long error (shape half from
    the same replay, career half reported in detail and excluded from the objective). The existing report keys
    (gates, long_error, cohorts, fidelity, ...) are unchanged when it is None, so the Wave-0 report shape holds."""
    log = log or (lambda *_: None)
    targets = targets or _load_json(DEFAULT_TARGETS) or {}
    seeds = tuple(seeds) or (0,)
    t_start = time.time()
    careers_pool, per_seed_seconds, per_seed_error, histories = [], [], {}, []
    combined_by_seed = {}
    for seed in seeds:
        t0 = time.time()
        history = PF.replay(snapshot, seasons=seasons, seed=seed, retain_players=True)
        seconds = time.time() - t0
        per_seed_seconds.append(seconds)
        histories.append(history)
        log(f"seed {seed}: {seasons} seasons in {seconds:.1f} s ({seconds / max(1, seasons):.2f} s/season)")
        careers_pool.extend(_career_records(history))
        detail = gate_detail(cohorts(history), targets, proxy="P1")
        per_seed_error[seed] = long_error(detail)[0]
        if careers is not None:
            combined = combined_score(history, careers, targets, proxy="P1")
            combined_by_seed[seed] = {"score": combined["score"], "shape_error": combined["shape_error"],
                                      "long_error": combined["long_error"],
                                      "penalised": combined["penalised"]}
    first, last, _ = _horizon(histories[0])
    pooled = cohorts_from_careers(careers_pool, first, last)
    gates_p1 = gate_detail(pooled, targets, proxy="P1")
    gates_p2 = gate_detail(pooled, targets, proxy="P2")
    gates_p2 = [g for g in gates_p2 if g["gate"].startswith("A6.")]
    value, penalised = long_error(gates_p1)
    measure_wall = time.time() - t_start

    combined_block = None
    if careers is not None:
        shape_values = [c["shape_error"] for c in combined_by_seed.values() if c["shape_error"] is not None]
        shape_pooled = round(statistics.mean(shape_values), 4) if shape_values else None
        combined_block = {
            "weights": list(COMBINED_WEIGHTS),
            "proxy": "P1",
            "note": "0.5 * shape_error + 0.5 * long_error (plan §2.5); the career.* cross-section half of today's "
                    "score is reported in detail and excluded from this objective (JR Q4)",
            "careers": ((careers.get("meta") or {}).get("source")),
            "pooled": {"score": combine(shape_pooled, value), "shape_error": shape_pooled, "long_error": value,
                       "gates": gates_p1, "penalised": penalised, "seeds": len(seeds)},
            "by_seed": combined_by_seed,
        }

    fid = fidelity(histories[0], rply_dir)
    spike_out = None
    if spike:
        log(f"(B) retirement-policy spike: {spike_seasons} seasons, cap {spike_cap_s} s")
        spike_out = retirement_spike(snapshot, seasons=spike_seasons, seed=int(seeds[0]), cap_s=spike_cap_s, log=log)
        log(f"(B) spike {spike_out['status']}: {spike_out['cost']['total_s']} s, "
            f"{spike_out['intents_total']} intents vs {spike_out['exits_total']} replay exits")
        ref = {g: r["median"] for g, r in pooled["A2"]["groups"].items()}
        rply28 = _rply_year(2028, rply_dir) or {}
        spike_out["reference"] = {"A": ref, "rply_2028_A2": rply28.get("retirement_age") or {}}

    wall = time.time() - t_start
    report = {
        "meta": {"built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                 "snapshot": snapshot_path, "applied": False, "seasons": seasons, "seeds": list(seeds),
                 "proxy": "P1 (starter and games >= 8) primary; P2 (starter alone) sensitivity",
                 "note": "measurement only: no search, no constant applied; engines/progression.py untouched"},
        "cost": {"seconds_per_season": [round(s / max(1, seasons), 3) for s in per_seed_seconds],
                 "mean_seconds_per_season": round(sum(per_seed_seconds) / max(1, len(per_seed_seconds) * seasons), 3),
                 "mean_replay_s": round(sum(per_seed_seconds) / max(1, len(per_seed_seconds)), 1),
                 "measure_wall_s": round(measure_wall, 1), "wall_s": round(wall, 1)},
        "targets": _target_subset(targets),
        "cohorts": pooled,
        "gates": {"P1": gates_p1, "A6_P2": gates_p2},
        "long_error": {"pooled": value, "by_seed": per_seed_error, "penalised": penalised},
        "combined": combined_block,
        "fidelity": fid,
        "spike": spike_out,
        "applied": False,
    }
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description="Measure long-horizon progression gates (A1/A2/A6/A7) from retained "
                                             "replays, compare RPLY fidelity, spike the retirement policy. "
                                             "Measurement only; recommends and applies nothing.")
    ap.add_argument("snapshot", help="pc_save_reader.mjs output JSON")
    ap.add_argument("--seasons", type=int, default=20)
    ap.add_argument("--seeds", default="0", help="comma-separated replay seeds (e.g. 0,1,2)")
    ap.add_argument("--measure-only", action="store_true",
                    help="required: this unit measures; the search driver is a later unit")
    ap.add_argument("--targets", default=DEFAULT_TARGETS, help="decision_targets.json")
    ap.add_argument("--careers", default=PF.CAREERS_CSV,
                    help="career-totals CSV for the combined score (default: the fit's own careers CSV)")
    ap.add_argument("--no-combined", action="store_true",
                    help="report the long error only (no §2.5 combined score, no careers CSV read)")
    ap.add_argument("--rply-dir", default=DEFAULT_RPLY, help="RPLY season reports directory")
    ap.add_argument("--out", default=DEFAULT_OUT, help="measurement JSON (the markdown report goes next to it)")
    ap.add_argument("--no-spike", action="store_true", help="skip the (B) retirement-policy spike")
    ap.add_argument("--spike-seasons", type=int, default=5)
    ap.add_argument("--spike-cap-s", type=float, default=1800.0, help="wall cap for the (B) spike")
    args = ap.parse_args(argv)
    if not args.measure_only:
        print("refusing to run without --measure-only: progression_long measures, it does not search. The search "
              "driver is a later unit (LONG_HORIZON_PROGRESSION_FIT_PLAN §2.7).", file=sys.stderr)
        return 2
    try:
        seeds = tuple(int(s) for s in str(args.seeds).split(",") if s.strip())
    except ValueError:
        print(f"--seeds must be comma-separated integers, got {args.seeds!r}", file=sys.stderr)
        return 2
    with open(args.snapshot) as f:
        snapshot = json.load(f)
    targets = _load_json(args.targets)
    if targets is None:
        print(f"targets file missing or unreadable: {args.targets}", file=sys.stderr)
        return 2
    careers = None
    if not args.no_combined:
        try:
            careers = PF.career_targets(args.careers)
        except OSError as exc:
            print(f"careers file unreadable ({exc}); reporting the long error without a combined score",
                  file=sys.stderr)
    report = measure(snapshot, seasons=args.seasons, seeds=seeds, targets=targets, careers=careers,
                     rply_dir=args.rply_dir,
                     spike=not args.no_spike, spike_seasons=args.spike_seasons, spike_cap_s=args.spike_cap_s,
                     snapshot_path=os.path.abspath(args.snapshot),
                     log=lambda m: print(m, file=sys.stderr, flush=True))
    out, md = write_measure(report, args.out)
    print(f"measured {report['cost']['mean_seconds_per_season']:.2f} s/season "
          f"(wall {report['cost']['wall_s']:.0f} s); long error {report['long_error']['pooled']}; "
          f"penalised: {', '.join(report['long_error']['penalised']) or 'none'} -> {out}, {md}")
    comb = report.get("combined")
    if comb:
        cp = comb["pooled"]
        print(f"combined score {cp['score']} (shape {cp['shape_error']}, long {cp['long_error']}; "
              f"weights {comb['weights'][0]:g}/{comb['weights'][1]:g})")
    for g in report["gates"]["P1"]:
        if g["gate"].startswith(("A1.", "A2.")) or g["gate"] in ("A7.median_games", "A6.monotonic"):
            print(f"  {g['gate']}: n={g['n']} observed={g['observed']} target={g['target']} "
                  f"error={g['error']} {g['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
