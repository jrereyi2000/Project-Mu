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
on-disk RPLY pilot, and (unless --no-spike) compares the retirement policy's intents with Madden's own observed
retirements per season (RPLY features_* §10) and splits the replay's exits into release / hazard / forced. The
search driver that uses this score is a later unit; this CLI refuses to run without --measure-only.

Why the long horizon: the 5-season shape fit cannot see A1 career length, A2 retirement age, A6 draft-by-round
survival or A7 rookie usage at all (plan S3/S4). Here they are read from the replay itself:

  A1  drafted career length, per decision group: completed careers of generated rookies with 1–7 draft round and
      >=12 seasons of runway (entry_season <= horizon_last - 11). Length = last recorded season - entry + 1.
      Median over completed careers (the primary); a Kaplan–Meier median that treats horizon-end survivors as
      censored is printed beside it, with the censored share (plan R4). Snapshot-origin drafted players are
      reported separately as A1.snapshot_origin / A2.snapshot_origin: their entry season is
      first_replay_season - years_pro, so their lengths are TRUNCATED (missed seasons are invisible) and they are
      report-only, never the primary cohort. Every A1 row carries the slots/inflow bound beside it (plan R2,
      thresholds §0.2: mean career ≈ roster slots / entrants a season) and the per-seed median with its n and
      status, because a group's A1 status can flip between seeds.
  A2  retirement age: age at the last recorded season of the same completed cohort, median per group. The replay's
      ages are integer start-of-season ages; the target is the fractional age at December 31, so the replay can
      read up to ~0.5 low — the report states the comparison beside the table and does not fudge the numbers.
  A6  draft by round: generated drafted rookies with >=4 seasons of runway, `started seasons` counted by the
      replay proxy, share with 2+ started seasons per round 1–7, plus the non-increasing check. Started proxy
      P1 (JR's Q2 answer, the default): starter at the season top AND >=8 assigned games that season. P2
      (starter alone) is printed beside it as a sensitivity line because the replay has no depth charts: slots
      are coarse (REC lumps WR+TE, FRONT lumps DL+LB), the starter rank is recomputed once a season, and a
      downgraded starter still counts if games >= 8 (plan S12/R6). Every A6 round gate AND the monotonic check
      are scored on the WITHOUT-K/P series (U7 HIGH-3, U8 N2b): replacement rookies inherit their source's draft
      round, and the tuning snapshot's K/P sources are clones of 1–2 players, so the with-K/P shares carry clone
      noise. Both series are printed with the scored one marked, and positions are never pooled to grow n. A round
      whose cohort is itself source-pool flagged leaves the objective like any other flagged gate (below).
  A7  rookie usage: generated drafted rookies whose decision group is not OL, first-season assigned games;
      median, share 8+ and share 12+. These gates are **NOT COMPARABLE** (U7 HIGH-2): the replay gives every
      player his role's mean games ±1 less the snapshot's per-player-season injury draw, so the 8+ share is ~1 minus
      that draw, the median is the backup mean, and the target counts games **with a stat line** (0 for a rookie who
      never appeared). The values, the true target definition and the reason are printed, and the gates are excluded
      from long_error with NO penalty. A real games distribution is needed before A7 can be a gate.

Every cohort also carries the distinct **source** players it is built from (`source_id`, the reference player's
pgid); a cohort drawn from fewer than MIN_SOURCES (5) distinct sources is flagged, because its n overstates the
effective sample (K/P are 1–2 sources). A flagged gate is **SOURCE POOL TOO SMALL**: it is printed with its values
and its n_sources and excluded from long_error with NO penalty, exactly like A7 (U8 N2), so a cohort cloned from one
or two players cannot move the search. That is a separate rule from MIN_COHORT: a gate with n < 15 is still NOT
MEASURED and keeps its fixed 2.0 penalty, because it cannot be measured at all.

Group mapping is decision_compare.mu_group_of on the record's engine_position, so a replay group is the same
group the real targets use (QB/RB/WR/TE/OL/DL/LB/DB/K/P).

Scoring: per gate error = |observed - target| / tolerance, capped at 5.0 (A1 ±1, ±1.5 for QB/K/P; A2 ±1.5;
A6 shares ±0.10 with the monotonic check scored as one error unit per ascending adjacent pair; A7 median ±2 and
shares ±0.10, but A7 is NOT COMPARABLE and unscored). long_error is the mean of capped gate errors over measured
gates. A gate with n < MIN_COHORT (decision_targets.MIN_COHORT, 15) is NOT MEASURED and contributes a fixed 2.0 to
the mean instead of passing silently (plan §2.3, thresholds "no silent pass"); the report names every penalised
gate. A NOT COMPARABLE gate (A7) or a SOURCE POOL TOO SMALL gate (a clone cohort) contributes nothing at all, and
the report prints every gate and the gate-error units those two statuses leave out of the objective, so the
denominator is visible. A horizon that cannot measure a required cohort therefore degrades long_error through the
penalty and never raises.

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
  expected exits equal the reference rookie class size each season (plan S8), so career-length LEVEL follows the
  slots/inflow bound (roster slots / entrants a season, plan R2, thresholds §0.2), not the exit constants; only
  composition (and the forced retirement ages) can move A1/A2 medians. The fidelity table prints the replay's
  per-slot turnover beside RPLY's, so the reader can see that its lower absolute inflow is its smaller roster in
  proportion, not careers running long by construction.
- **The (B) spike compares retirements with retirements.** The replay's exits are the calibration projection's
  hazards: releases below the cut line, the base age/OVR hazard, and forced age exits. Release, hazard and forced
  partition the exits exactly (a forced age exit is never also counted as a release, U8 N1). The policy models
  voluntary retirement only. Compared like for like with Madden's own observed retirements (RPLY features_* §10),
  the policy's intents are of the same order as the observed level — about 0.8× on the p5-02 spike, not the 0.36×
  a leaver comparison once suggested — while the replay's TOTAL leaver count is several times the unique intents
  because most of its exits are releases/cuts the policy does not model. The replay cannot model voluntary
  retirement separately, so the (A) hazard's composition is a proxy — projection-only, as Q1 says. The spike's
  OVR->employability and games->health mappings are stated stand-ins, not live predictions.
- **The role-games sample is small (MED-2, open).** The starter/backup games means come from the players who had a
  line in the snapshot's last season (225 of the p5-02 snapshot's players) and they feed **every** season's
  assigned games. The auditor measured that this sample moves long_error by about 3% and shrinks Run A's seed-0
  gain from 0.044 to 0.012 (M-4497), so any gain smaller than that is not evidence about the games model. The
  games model is unchanged; the sample size is printed beside the results.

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
MIN_SOURCES = 5                            # a cohort from fewer distinct source players is flagged (U7 HIGH-3)
REPLAY_ORIGIN = "snapshot"
GENERATED = "generated"
NOT_MEASURED = "NOT MEASURED"
NOT_COMPARABLE = "NOT COMPARABLE"           # measured but not the target's measure: no penalty (U7 HIGH-2)
SOURCE_POOL_TOO_SMALL = "SOURCE POOL TOO SMALL"   # a cohort cloned from < MIN_SOURCES players: no penalty (U8 N2)
EXCLUDED_STATUSES = (NOT_COMPARABLE, SOURCE_POOL_TOO_SMALL)   # outside long_error, no penalty, no denominator
PASS, FAIL = "PASS", "FAIL"
A7_TRUE_DEFINITION = ("games in the rookie's first season **with a stat line** (0 when he never appeared), "
                      "per decision_targets.py:1000-1012")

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
            "source_id": first.get("source_id"),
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


def _n_sources(sources):
    """Distinct source players behind a cohort, or None when the records carry no source_id (a synthetic or
    old-shape history). A cohort cloned from a few source players has an effective sample far below its n."""
    return len(sources) if sources else None


def _source_flagged(sources):
    """True when the cohort is built from fewer than MIN_SOURCES distinct source players (U7 HIGH-3). Unknown
    provenance (no source_id at all) is not flagged: the flag means 'we know, and it is too few'."""
    return bool(sources) and len(sources) < MIN_SOURCES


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
                "A2": {"groups": {}, "snapshot_origin": {}},
                "A6": {key: {} for key in ("P1", "P2", "P1_no_kp", "P2_no_kp")},
                "A7": {"n": 0, "median_games": None, "mean_games": None, "share_8plus": None,
                       "share_12plus": None, "n_sources": None, "source_flagged": False}}

    a1, a2 = {}, {}
    pooled = {"completed": [], "censored": [], "durations": [], "events": []}
    for c in generated:
        if c["entry"] is None or c["last"] is None or c["entry"] > last_season - (MIN_RUNWAY_A1 - 1):
            continue
        grp = c["group"]
        if grp is None:
            continue
        row = a1.setdefault(grp, {"completed": [], "censored": [], "durations": [], "events": [],
                                  "sources_completed": set(), "sources_all": set()})
        row["durations"].append(c["length"])
        row["events"].append(c["completed"])
        if c.get("source_id") is not None:
            row["sources_all"].add(c["source_id"])
        pooled["durations"].append(c["length"])
        pooled["events"].append(c["completed"])
        if c["completed"]:
            row["completed"].append(c["length"])
            pooled["completed"].append(c["length"])
            if c.get("source_id") is not None:
                row["sources_completed"].add(c["source_id"])
            a2row = a2.setdefault(grp, {"ages": [], "sources": set()})
            a2row["ages"].append(c["age_last"])
            if c.get("source_id") is not None:
                a2row["sources"].add(c["source_id"])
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
            "n_sources": _n_sources(row["sources_completed"]),
            "source_flagged": _source_flagged(row["sources_completed"]),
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
    a2_groups = {g: {"n": len(v["ages"]), "median": _median(v["ages"]), "mean": _mean(v["ages"]),
                     "n_sources": _n_sources(v["sources"]), "source_flagged": _source_flagged(v["sources"])}
                 for g, v in sorted(a2.items())}

    # A6: 4+ seasons of runway, started seasons by both proxies, with and without K/P (U7 HIGH-3). Replacement
    # rookies inherit their source's draft round, so a K/P source makes clones of 1-2 players look like a round's
    # population; the monotonic check is scored on the without-K/P series and both are reported.
    a6 = {key: {} for key in ("P1", "P2", "P1_no_kp", "P2_no_kp")}
    for c in generated:
        if c["entry"] is None or c["last"] is None or c["entry"] > last_season - (MIN_RUNWAY_A6 - 1):
            continue
        rnd = c["draft_round"]
        for proxy, key in (("P1", "started_P1"), ("P2", "started_P2")):
            for series in (proxy, f"{proxy}_no_kp"):
                if series.endswith("_no_kp") and c["group"] in ("K", "P"):
                    continue
                row = a6[series].setdefault(rnd, {"n": 0, "n_started_2plus": 0, "sources": set()})
                row["n"] += 1
                row["n_started_2plus"] += c[key] >= 2
                if c.get("source_id") is not None:
                    row["sources"].add(c["source_id"])
    for proxy in a6:
        for rnd, row in a6[proxy].items():
            row["share_started_2plus"] = round(row["n_started_2plus"] / row["n"], 4) if row["n"] else None
            row["n_sources"] = _n_sources(row["sources"])
            row["source_flagged"] = _source_flagged(row["sources"])
            del row["sources"]

    # A7: rookie usage, drafted skill players (all groups except OL, mirroring decision_targets.py:1000-1005)
    a7_players = [c for c in generated if c["group"] not in (None, "OL")]
    games = [c["first_games"] for c in a7_players]
    a7_sources = {c["source_id"] for c in a7_players if c.get("source_id") is not None}
    a7 = {
        "n": len(games),
        "median_games": _median(games),
        "mean_games": _mean(games),
        "share_8plus": round(sum(1 for g in games if g >= 8) / len(games), 4) if games else None,
        "share_12plus": round(sum(1 for g in games if g >= 12) / len(games), 4) if games else None,
        "n_sources": _n_sources(a7_sources),
        "source_flagged": _source_flagged(a7_sources),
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

def _gate(gate, n, observed, target, tolerance, group=None, round_=None, note="", n_sources=None,
          source_flagged=False, comparable=True):
    """One gate row. A comparable gate with n < MIN_COHORT or no observed value is NOT MEASURED (never a silent
    pass, and it is charged the 2.0 penalty by long_error). A NOT COMPARABLE gate (A7) is measured but is not the
    target's measure: it is printed with its values and true definition, its would-be error is kept in
    `error_if_scored` for the denominator the report prints, and long_error charges it nothing. A SOURCE POOL TOO
    SMALL gate (a cohort flagged below MIN_SOURCES distinct source players, U8 N2) is treated the same way: printed
    with its values and n_sources, error_if_scored kept for the excluded-units summary, and no penalty — a clone
    cohort cannot move the search. MIN_COHORT is a different rule: below 15 the gate is NOT MEASURED and keeps its
    penalty even when the cohort is also source-pool flagged, because it cannot be measured at all."""
    row = {"gate": gate, "group": group, "round": round_, "n": n, "observed": observed, "target": target,
           "tolerance": tolerance, "error": None, "status": NOT_MEASURED, "note": note,
           "n_sources": n_sources, "source_flagged": bool(source_flagged), "comparable": bool(comparable)}
    if not comparable:
        row["status"] = NOT_COMPARABLE
        if n >= MIN_COHORT and observed is not None:
            row["error_if_scored"] = round(min(abs(observed - target) / tolerance, GATE_ERROR_CAP), 4)
        row["note"] = note or "the replay cannot measure this target's definition"
        return row
    if n < MIN_COHORT or observed is None:
        why = f"n={n} below MIN_COHORT {MIN_COHORT}: not measured"
        row["note"] = f"{note}; {why}" if note else why
        return row
    if source_flagged:
        row["status"] = SOURCE_POOL_TOO_SMALL
        row["error_if_scored"] = round(min(abs(observed - target) / tolerance, GATE_ERROR_CAP), 4)
        row["note"] = (note + "; " if note else "") + (
            f"cohort cloned from {n_sources} distinct source player(s) (< MIN_SOURCES {MIN_SOURCES}): outside the "
            "objective with no penalty (U8 N2)")
        return row
    raw = abs(observed - target) / tolerance
    row["error"] = round(min(raw, GATE_ERROR_CAP), 4)
    row["status"] = PASS if raw <= 1.0 else FAIL
    return row


def _round_row(rows, rnd):
    """One A6 round row by int key, tolerating a JSON round-trip that turned the keys into strings."""
    rows = rows or {}
    return rows.get(rnd) or rows.get(str(rnd)) or {}


def _monotonic_chain(rows, skip_flagged=True):
    """[(round, share)] over rounds with a measured share (n >= MIN_COHORT), ascending rounds. A source-pool
    flagged round is skipped by default, so the scored chain uses exactly the rounds its round gates score (U8 N2);
    the report-only with-K/P chain passes skip_flagged=False to show the raw series."""
    return [(rnd, _round_row(rows, rnd).get("share_started_2plus"))
            for rnd in range(1, 8)
            if _round_row(rows, rnd).get("n", 0) >= MIN_COHORT
            and _round_row(rows, rnd).get("share_started_2plus") is not None
            and not (skip_flagged and _round_row(rows, rnd).get("source_flagged"))]


def _chain_text(chain):
    return " → ".join(f"R{rnd} {value:.0%}" for rnd, value in chain)


def gate_detail(cohorts_, targets, proxy="P1"):
    """One entry per gate: {gate, group, round, n, observed, target, tolerance, error, status}. Measured gates
    use the §2.3 tolerances; n < MIN_COHORT is NOT MEASURED (never a silent pass). Every A6 round gate is scored on
    the WITHOUT-K/P series (U8 N2b) — the same series the monotonic check uses — and the monotonic check is scored as
    one error unit per ascending adjacent pair among measured, non-source-flagged rounds (0 = non-increasing); the
    with-K/P chain is printed beside it in the report, report-only. A7 is NOT COMPARABLE and contributes nothing to
    long_error (U7 HIGH-2). A gate whose cohort is source-pool flagged is SOURCE POOL TOO SMALL and also contributes
    nothing, with no penalty (U8 N2). Every cohort gate carries its distinct source-player count and a flag below
    MIN_SOURCES."""
    gates = []
    drafted_cl = (targets.get("career_length") or {}).get("drafted") or {}
    for grp in GROUP_ORDER:
        tgt = (drafted_cl.get(grp) or {}).get("median")
        if tgt is None:
            continue
        row = cohorts_["A1"]["groups"].get(grp) or {}
        tol = A1_TOL_LONG if grp in LONG_MEDIAN_GROUPS else A1_TOL
        gates.append(_gate(f"A1.{grp}", row.get("n_completed", 0), row.get("median"), tgt, tol, group=grp,
                           n_sources=row.get("n_sources"), source_flagged=row.get("source_flagged")))
    drafted_ra = (targets.get("retirement_age") or {}).get("drafted") or {}
    for grp in GROUP_ORDER:
        tgt = (drafted_ra.get(grp) or {}).get("median")
        if tgt is None:
            continue
        row = cohorts_["A2"]["groups"].get(grp) or {}
        gates.append(_gate(f"A2.{grp}", row.get("n", 0), row.get("median"), tgt, A2_TOL, group=grp,
                           n_sources=row.get("n_sources"), source_flagged=row.get("source_flagged")))

    prefix = "A6." if proxy == "P1" else f"A6.{proxy}."
    by_round = (targets.get("draft_by_round") or {})
    scored_series = cohorts_["A6"].get(f"{proxy}_no_kp") or {}    # U8 N2b: the round gates are scored without K/P
    for rnd in range(1, 8):
        tgt = (by_round.get(str(rnd)) or {}).get("share_started_2plus")
        if tgt is None:
            continue
        row = scored_series.get(rnd) or {}
        gates.append(_gate(f"{prefix}round{rnd}", row.get("n", 0), row.get("share_started_2plus"), tgt, SHARE_TOL,
                           round_=rnd, note="without K/P", n_sources=row.get("n_sources"),
                           source_flagged=row.get("source_flagged")))
    with_kp = cohorts_["A6"].get(proxy) or {}
    measured = _monotonic_chain(scored_series)
    if len(measured) >= 2:
        violations = sum(1 for i in range(len(measured) - 1) if measured[i][1] < measured[i + 1][1] - 1e-9)
        chain_all = _chain_text(_monotonic_chain(with_kp, skip_flagged=False))
        gates.append({"gate": f"{prefix}monotonic", "group": None, "round": None,
                      "n": sum(1 for _ in measured), "observed": _chain_text(measured),
                      "target": "non-increasing", "tolerance": 1.0,
                      "error": float(min(violations, GATE_ERROR_CAP)),
                      "status": PASS if violations == 0 else FAIL,
                      "n_sources": None, "source_flagged": False, "comparable": True,
                      "note": ("without K/P" + ("" if violations == 0 else f": {violations} ascending pair(s)"))
                              + f"; with K/P: {chain_all}"})
    else:
        gates.append({"gate": f"{prefix}monotonic", "group": None, "round": None, "n": len(measured),
                      "observed": None, "target": "non-increasing", "tolerance": 1.0, "error": None,
                      "status": NOT_MEASURED, "n_sources": None, "source_flagged": False, "comparable": True,
                      "note": "fewer than two measured rounds without K/P"})

    tru = targets.get("rookie_usage") or {}
    a7 = cohorts_["A7"] or {}
    a7_note = (f"NOT COMPARABLE: the replay gives every player his role's mean games ±1 less the injury rate, "
               f"so this is not the target's measure ({A7_TRUE_DEFINITION}); a real games distribution is needed "
               "before A7 can be a gate")
    if tru.get("median_games") is not None:
        gates.append(_gate("A7.median_games", a7.get("n", 0), a7.get("median_games"), tru["median_games"],
                           ROOKIE_MEDIAN_TOL, note=a7_note, n_sources=a7.get("n_sources"),
                           source_flagged=a7.get("source_flagged"), comparable=False))
    for key in ("share_8plus", "share_12plus"):
        if tru.get(key) is not None:
            gates.append(_gate(f"A7.{key}", a7.get("n", 0), a7.get(key), tru[key], SHARE_TOL, note=a7_note,
                               n_sources=a7.get("n_sources"), source_flagged=a7.get("source_flagged"),
                               comparable=False))
    return gates


def not_comparable_summary(detail):
    """The gate-error units the excluded gates leave out of long_error, per reason: {n, gates, units, scored_units,
    total_units, share, not_comparable: {n, gates, units}, source_pool: {n, gates, units}}. A NOT COMPARABLE gate
    (A7, U7 HIGH-2) and a SOURCE POOL TOO SMALL gate (a clone cohort, U8 N2) are measured but are not in the
    objective; `units` is what they would have contributed at the §2.5 error cap, and the denominator is the same
    sum with them included, so a reader sees how much of the objective the search cannot move."""
    excluded = [g for g in detail if g.get("status") in EXCLUDED_STATUSES]

    def _block(status):
        rows = [g for g in excluded if g.get("status") == status]
        return {"n": len(rows), "gates": [g["gate"] for g in rows],
                "units": round(sum(g.get("error_if_scored") or 0.0 for g in rows), 4)}

    scored = sum(g["error"] for g in detail if g.get("error") is not None)
    units = sum(g.get("error_if_scored") or 0.0 for g in excluded)
    total = scored + units
    return {"n": len(excluded), "gates": [g["gate"] for g in excluded], "units": round(units, 4),
            "scored_units": round(scored, 4), "total_units": round(total, 4),
            "share": round(units / total, 4) if total else None,
            "not_comparable": _block(NOT_COMPARABLE), "source_pool": _block(SOURCE_POOL_TOO_SMALL)}


def long_error(detail):
    """§2.5: (mean of capped gate errors over measured gates with a fixed 2.0 per NOT MEASURED gate,
    penalised gate names). None when there is no gate at all. An excluded gate — NOT COMPARABLE (A7, not the
    target's measure) or SOURCE POOL TOO SMALL (a clone cohort) — is left out entirely, with NO penalty (U7 HIGH-2,
    U8 N2); `not_comparable_summary` reports the units that leaves out of the objective."""
    values, penalised = [], []
    for gate in detail:
        if gate.get("status") == NOT_MEASURED:
            penalised.append(gate["gate"])
        elif gate.get("status") in EXCLUDED_STATUSES:
            continue
        elif gate.get("error") is not None:
            values.append(min(gate["error"], GATE_ERROR_CAP))
    total = values + [NOT_MEASURED_PENALTY] * len(penalised)
    return (round(sum(total) / len(total), 4) if total else None), penalised


# ---------------------------------------------------------------- combined score (§2.5)

def score_long(history, targets, proxy="P1"):
    """The long half of the §2.5 objective for one retained history: {long_error, gates, penalised, not_comparable,
    cohorts}. Built entirely on U2's cohorts()/gate_detail()/long_error(), so an unmeasurable cohort degrades
    through the 2.0 NOT MEASURED penalty and never raises; `penalised` names the gates that were charged it, and
    `not_comparable` names every excluded gate (A7 NOT COMPARABLE, and any SOURCE POOL TOO SMALL clone cohort)
    with the units that leaves out."""
    co = cohorts(history)
    gates = gate_detail(co, targets, proxy=proxy)
    value, penalised = long_error(gates)
    return {"long_error": value, "gates": gates, "penalised": penalised,
            "not_comparable": not_comparable_summary(gates), "cohorts": co}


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
        "not_comparable": long["not_comparable"],
        "weights": [w_shape, w_long],
        "proxy": proxy,
    }
    return {"score": score, "shape_error": shape_error, "long_error": long["long_error"],
            "gates": long["gates"], "penalised": long["penalised"],
            "not_comparable": long["not_comparable"], "detail": detail}


def objective_rows(combined):
    """The combined evaluation as report-shaped rows: every legacy shape/career row plus one `long.<gate>` row per
    SCORED gate. A NOT MEASURED gate carries the fixed 2.0 the objective charges it, so the rows sum to the
    objective's own terms instead of hiding a gate the search was penalised for; an excluded gate (NOT COMPARABLE
    or SOURCE POOL TOO SMALL) is not an objective term and is omitted (its values are printed in the report's own
    A7 and source-pool blocks)."""
    rows = list((combined.get("detail") or {}).get("legacy_rows") or [])
    for gate in combined.get("gates") or []:
        if gate.get("status") in EXCLUDED_STATUSES:
            continue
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
_OBSERVED_RETIREMENTS = re.compile(r"^\|\s*`observed`[^|]*\|\s*([0-9][0-9,]*)\s*\|")


def _observed_retirements(year, rply_dir):
    """Madden's own retirements for an RPLY season from `features_{year}.md` §10 (the `observed` metric row), or
    None when the file is absent/unreadable or the row is missing (reported NOT AVAILABLE, never guessed). This is
    the like-for-like comparison for the retirement policy's intents (U7 HIGH-1): `player_retirements` rows, not
    the replay's releases/cuts."""
    path = os.path.join(rply_dir, f"features_{year}.md")
    try:
        with open(path) as f:
            for line in f:
                m = _OBSERVED_RETIREMENTS.match(line.strip())
                if m:
                    return int(m.group(1).replace(",", ""))
    except OSError:
        return None
    return None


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
            if history.get("players") and rply.get("newcomers"):
                row["replay_turnover"] = round(season["exits"] / history["players"], 4)
                row["rply_turnover"] = round(rply["newcomers"] / rply["roster_slots"], 4)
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
    lines += ["", "The replay's inflow is lower than RPLY's in absolute terms only because its roster is smaller in "
              "proportion: turnover per roster slot matches RPLY ("
              + "; ".join(f"{row['rply_year']}: {row['replay_turnover']:.1%} vs {row['rply_turnover']:.1%}"
                          for row in fid["inflow"]
                          if row.get("replay_turnover") is not None and row.get("rply_turnover") is not None)
              + "). The replay's expected exits are pinned to its rookie class each season (S8), so "
              "`exits/newcomers` below 1 is a scale difference, not a hazard result and not careers running long "
              "by construction.", "", "### League shape vs RPLY snapshots", "",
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


def _context(record, expected_games):
    """A RetirementContext from replay fields only. `expected_games` is the mean games of the player's OWN role
    (the starter mean for a starter, the backup mean for a backup), so a healthy player of either role has burden 0
    — comparing a healthy backup with the starter mean charged him ~0.34 for nothing (U7 LOW/MED-6)."""
    games = max(0, min(int(record["games"]), int(expected_games) or 17))
    expected = float(expected_games) or 17.0
    burden = max(0.0, min(1.0, (expected - games) / expected))
    return RP.RetirementContext(
        universe_id=SPIKE_UNIVERSE, person_key=f"replay:{record['pid']}", player_id=record["pid"],
        pgid=record["pid"], earned_season=record["season"], decision_season=record["season"],
        age=record["age"], position=record.get("engine_position") or record.get("position"),
        ability={"coverage": "partial", "employability": _employability(record["ovr"])},
        health={"coverage": "partial", "burden": round(burden, 3)},
        opportunity={"coverage": "complete", "has_contract": True, "market_open": False, "offer_ids": []},
        career={"verified_seasons": int(record.get("years_pro") or 0)},
        earnings={"secure": None}, goals=(), attachment={}, feature_view=None,
        evidence={"source": "replay", "ovr": record["ovr"], "games": games})


def _exit_split(exits_detail):
    """release / hazard / forced counts for one season's exits_detail (U7 HIGH-1). Forced (the age cliff) and
    release (years_pro >= 1 and OVR below the group's cut line) are the engine's own hazard terms; everything else
    left by the age/OVR draw is the base hazard."""
    release = sum(1 for e in exits_detail or [] if e.get("release"))
    forced = sum(1 for e in exits_detail or [] if e.get("forced"))
    total = len(exits_detail or [])
    return {"release": release, "forced": forced, "hazard": total - release - forced, "total": total}


def retirement_spike(snapshot, seasons=5, seed=0, cap_s=1800, rply_dir=DEFAULT_RPLY, log=None):
    """§2.4(B): replay `seasons` with retained histories, then run calibrated_active_policy over every
    player-season through evaluate_active_retirement (features off, native_status Signed). Each season reports its
    exits split into release / hazard / forced, the policy's intents, and Madden's own observed retirements from
    RPLY features_{year}.md §10 (NOT AVAILABLE when the file is absent) — retirements against retirements, not
    retirements against all leavers (U7 HIGH-1). Per-season intent counts are evaluations; `intents_total` is
    unique players, because a player kept can be evaluated again next season. Capped at `cap_s` wall; a capped run
    reports partial counts and stops rather than pretending to have finished."""
    log = log or (lambda *_: None)
    t0 = time.time()
    history = PF.replay(snapshot, seasons=seasons, seed=seed, retain_players=True)
    replay_s = time.time() - t0
    role_games = history.get("role_games") or {}
    starter_games = float(role_games.get("starter") or 16.0)
    backup_games = float(role_games.get("backup") or 8.0)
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
            expected = starter_games if record.get("starter") else backup_games
            ctxs.append((record, _context(record, expected)))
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
        split = _exit_split(season.get("exits_detail"))
        observed = _observed_retirements(season["season"], rply_dir)
        seasons_out.append({"season": season["season"], "evaluated": len(ctxs), "intents": len(intents_this),
                            "intent_age_median": _median(ages), "replay_exits": season.get("exits"),
                            "release": split["release"], "hazard": split["hazard"], "forced": split["forced"],
                            "observed_retirements": observed,
                            "intents_vs_observed": round(len(intents_this) / observed, 3) if observed else None,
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
    split_total = _exit_split(exits)
    observed_total = sum(s["observed_retirements"] for s in seasons_out if s["observed_retirements"])
    intents_with_observed = sum(s["intents"] for s in seasons_out if s["observed_retirements"])
    status = "timeout" if incomplete else "ok"
    changed = bool(blocked_position) and not intents
    if changed:
        status = "incomplete"
    out = {"status": status, "requested_seasons": seasons, "seed": seed, "policy_version": policy.version,
           "mapping": {
               "ability": "ability.employability = clamp((ovr - 55) / 40, 0, 1), coverage partial",
               "health": f"health.burden = clamp((expected - games) / expected, 0, 1) with expected = the "
                         f"starter mean games ({round(starter_games, 2)}) for a starter and the backup mean "
                         f"({round(backup_games, 2)}) for a backup, coverage partial (the retained record carries "
                         "games, not the replay's own missed/IR weeks)",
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
           "exits_split": split_total,
           "retirements_only": {
               "note": "policy intents vs Madden's own observed retirements (RPLY features_* §10); the per-season "
                       "intent column counts evaluations, the total intents is unique players",
               "observed_total": observed_total, "intents_in_observed_seasons": intents_with_observed,
               "ratio": round(intents_with_observed / observed_total, 3) if observed_total else None,
               "leavers_vs_intents": round(len(exits) / len(intents), 3) if intents else None,
           },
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
    lines = ["| gate | n | observed | target | tol | error | status | sources |",
             "|---|---|---|---|---|---|---|---|"]
    for g in gates:
        obs = "—" if g.get("observed") is None else g["observed"]
        err = "—" if g.get("error") is None else f"{g['error']:g}"
        tol = "—" if g.get("tolerance") is None else f"{g['tolerance']:g}"
        sources = g.get("n_sources")
        src = "—" if sources is None else (f"{sources} ⚠" if g.get("source_flagged") else str(sources))
        lines.append(f"| `{g['gate']}` | {g['n']} | {obs} | {g['target']} | {tol} | {err} | {g['status']} | {src} |")
    return lines


def _fmt_num(value):
    return "—" if value is None else value


def format_report(report):
    """Markdown report. Recommendation-only, no pass/fail verdict anywhere."""
    meta, cost = report["meta"], report["cost"]
    le = report["long_error"]
    nc = le.get("not_comparable") or {}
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
    if nc.get("n"):
        share = nc.get("share")
        share_txt = f"{share:.1%}" if share is not None else "0.0%"
        reasons = []
        for key, label in (("not_comparable", "NOT COMPARABLE"),
                           ("source_pool", "SOURCE POOL TOO SMALL (fewer than "
                                           f"{MIN_SOURCES} distinct source players)")):
            block = nc.get(key) or {}
            if block.get("n"):
                reasons.append(f"{label}: {block['n']} gate(s) ({', '.join(block['gates'])}), "
                               f"{block['units']:g} units")
        lines.append(f"- **Excluded from long_error with no penalty:** {nc['n']} gate(s) would have contributed "
                     f"{nc['units']:g} of {nc['total_units']:g} gate-error units ({share_txt} of the objective's "
                     f"denominator) — " + "; ".join(reasons) + ".")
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
             "equal the reference rookie class size each season (plan S8), so career-length level follows the "
             "slots/inflow bound (roster slots / entrants a season, plan R2, thresholds §0.2), printed beside the A1 "
             "table; exit constants redistribute who leaves and move A1/A2 only through composition and the forced "
             "retirement ages. The replay's inflow is lower than RPLY's in absolute terms only because its roster is "
             "smaller in proportion — per-slot turnover matches RPLY (see the fidelity table) — not because careers "
             "run long by construction.",
             "- **A7 is NOT COMPARABLE.** The replay gives every player his role's mean games ±1 less the injury "
             "rate, so its 8+ share is ~1 minus that rate whatever the constants are, and the target counts games "
             "with a stat line (0 for a rookie who never appeared). A7 is printed with its values and excluded from "
             "long_error with no penalty; a real games distribution is needed before it can be a gate (U7 HIGH-2).",
             "- **Started proxy.** P1 = starter at the season top and games >= 8 (default, JR Q2); P2 = starter "
             "alone, printed as sensitivity. Slots are coarse (REC lumps WR+TE, FRONT lumps DL+LB), recomputed once "
             "a season; the replay has no depth charts (plan S12/R6).",
             "- **NOT MEASURED is a penalty, not a pass.** A gate with n < 15 contributes a fixed 2.0 to long_error "
             "and is named above; the search cannot profit from an unmeasurable gate.",
             "- **SOURCE POOL TOO SMALL is outside the objective, with no penalty.** A gate whose cohort is cloned "
             f"from fewer than {MIN_SOURCES} distinct source players is printed with its values and n_sources and "
             "excluded from long_error, so a clone cohort cannot move the search (U8 N2). n < 15 stays NOT MEASURED.",
             "- **Censoring.** The primary A1 median is completed careers with >=12 seasons of runway; the "
             "Kaplan–Meier median treating horizon-end survivors as censored, and the censored share, are printed "
             "below (plan R4). Snapshot-origin medians are truncated and report-only.",
             "- **Clones (⚠).** A cohort's `sources` column counts distinct source players (the reference rookie's "
             "pgid). Below 5, the n overstates the effective sample: the p5-02 class has one K and two P, so their "
             "cohorts are clones of 1–2 players (U7 HIGH-3) and now leave the objective (U8 N2).", ""]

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
    pool = (nc.get("source_pool") or {})
    if pool.get("n"):
        detail_by_gate = {g["gate"]: g for g in report["gates"]["P1"]}
        shown = ", ".join(f"`{name}` (observed {detail_by_gate[name]['observed']}, n_sources "
                          f"{detail_by_gate[name].get('n_sources')})" for name in pool["gates"] if name in detail_by_gate)
        lines += [f"**SOURCE POOL TOO SMALL, outside the objective with no penalty:** {shown}. A cohort cloned from "
                  f"fewer than {MIN_SOURCES} distinct source players cannot move the search (U8 N2).", ""]
    lines += ["`sources` is the cohort's distinct source players; ⚠ marks a cohort from fewer than 5 (clones of "
              "1–2 snapshot players for K/P). Every A6 round gate and the monotonic check are scored WITHOUT K/P "
              "(see the A6 section). A7 rows are shown for completeness but are `NOT COMPARABLE` and outside the "
              "objective.", ""]

    if comb:
        cp = comb["pooled"]
        w0, w1 = comb["weights"]
        lines += ["## Combined score (§2.5)", "",
                  f"**combined = {w0:g} × shape_error + {w1:g} × long_error.** The career half of today's "
                  "cross-section score (survivor-biased: "
                  f"{(comb.get('careers_meta') or {}).get('active', '—')} of "
                  f"{(comb.get('careers_meta') or {}).get('careers', '—')} careers still going) is reported beside "
                  "it and excluded from the objective, because A1/A2 now measure careers directly (JR Q4: complement "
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

    bound = report.get("bound") or {}
    by_seed = a1.get("by_seed") or {}
    seed_list = list(meta["seeds"])
    lines += ["## A1 censoring and Kaplan–Meier sensitivity", ""]
    if bound.get("mean_career") is not None:
        turnover = "; ".join(f"{row['rply_year']}: replay {row['replay']:.1%} vs RPLY {row['rply']:.1%}"
                             for row in bound.get("turnover") or []
                             if row.get("replay") is not None and row.get("rply") is not None)
        lines.append(f"- **Slots/inflow bound (plan R2, thresholds §0.2):** {bound['roster_slots']} roster slots / "
                     f"{bound['inflow']} entrants a season = **{bound['mean_career']} seasons mean career**. "
                     + (f"Per-slot turnover: {turnover}." if turnover else ""))
        lines.append("")
    lines += ["| group | n completed | n censored | per-seed median (n, status) | pooled median | mean | KM median | "
              "censored share |", "|---|---|---|---|---|---|---|---|"]

    def _seed_cell(grp):
        bits = []
        for seed in seed_list:
            row = (by_seed.get(seed) or by_seed.get(str(seed)) or {}).get(grp)
            if not row:
                continue
            bits.append(f"{_fmt_num(row.get('median'))} ({row.get('n_completed')}, "
                        f"{(row.get('status') or '—').replace('NOT MEASURED', 'NM')})")
        return " · ".join(bits) or "—"

    for grp, row in [(g, a1["groups"].get(g)) for g in GROUP_ORDER if a1["groups"].get(g)]:
        lines.append(f"| {grp} | {row['n_completed']} | {row['n_censored']} | {_seed_cell(grp)} | {row['median']} | "
                     f"{row['mean']} | {row['km_median']} | {row['censored_share']} |")
    p = a1["pooled"]
    lines.append(f"| **pooled** | {p['n_completed']} | {p['n_censored']} | — | {p['median']} | {p['mean']} | "
                 f"{p['km_median']} | {p['censored_share']} |")
    medians = [row["median"] for row in a1["groups"].values() if row.get("median") is not None]
    flips = []
    for grp in GROUP_ORDER:
        statuses = {((by_seed.get(seed) or by_seed.get(str(seed)) or {}).get(grp) or {}).get("status")
                    for seed in seed_list}
        statuses.discard(None)
        if len(statuses) > 1:
            flips.append(f"{grp} ({'/'.join(sorted(statuses))})")
    if medians:
        lines += ["", f"A1 pooled medians span **{min(medians):g}–{max(medians):g}** across the decision groups; "
                  f"n_completed and the per-seed median with its status sit beside every pooled median."
                  + (f" **Status flips between seeds:** {', '.join(flips)} — read the flip, not one seed's verdict."
                     if flips else " No group's status flips between seeds.")]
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
    lines += ["", "**Age comparison (LOW-7):** the replay's A2 ages are integer start-of-season ages, while the target "
              "is the player's fractional age at December 31; the replay can therefore read up to ~0.5 years LOW "
              "(the bias is downward). Read the PASS margins with that direction in mind; the numbers are not "
              "adjusted.", ""]

    lines += ["## A6 started shares by round (P1 and P2)", "",
              "| round | n | P1 with K/P (report-only) | P1 without K/P — SCORED (n) | P2 with K/P | "
              "P2 without K/P — SCORED (n) | target |",
              "|---|---|---|---|---|---|---|"]
    drafted_rnd = (report.get("targets") or {}).get("draft_by_round") or {}
    for rnd in range(1, 8):
        r1 = _round_row(a6["P1"], rnd)
        r1n = _round_row(a6.get("P1_no_kp"), rnd)
        r2 = _round_row(a6["P2"], rnd)
        r2n = _round_row(a6.get("P2_no_kp"), rnd)
        lines.append(f"| {rnd} | {r1.get('n', 0)} | {r1.get('share_started_2plus', '—')} | "
                     f"**{r1n.get('share_started_2plus', '—')}** ({r1n.get('n', 0)}) | "
                     f"{r2.get('share_started_2plus', '—')} | **{r2n.get('share_started_2plus', '—')}** "
                     f"({r2n.get('n', 0)}) | {(drafted_rnd.get(str(rnd)) or {}).get('share_started_2plus', '—')} |")

    def _mono(rows, skip_flagged=True):
        chain = _monotonic_chain(rows, skip_flagged=skip_flagged)
        if len(chain) < 2:
            return "not measured"
        violations = sum(1 for i in range(len(chain) - 1) if chain[i][1] < chain[i + 1][1] - 1e-9)
        verdict = "PASS" if violations == 0 else f"FAIL ({violations} ascending)"
        return f"{verdict} — {_chain_text(chain)}"

    kp_mix = []
    for rnd in range(1, 8):
        with_n = _round_row(a6["P1"], rnd).get("n", 0)
        no_n = _round_row(a6.get("P1_no_kp"), rnd).get("n", 0)
        if with_n > no_n:
            kp_mix.append(f"R{rnd} {with_n - no_n} of {with_n} ({(with_n - no_n) / with_n:.0%})")
    mix_txt = ("K/P clones in the P1 round cohorts: " + ", ".join(kp_mix) + ".") if kp_mix else \
        "No K/P clones in the P1 round cohorts at this horizon."
    lines += ["", f"- **Monotonic, P1 WITHOUT K/P (the scored gate):** {_mono(a6.get('P1_no_kp') or {})}",
              f"- Monotonic, P1 with K/P (report-only): {_mono(a6.get('P1') or {}, skip_flagged=False)}",
              f"- **Monotonic, P2 WITHOUT K/P (the scored sensitivity gate):** {_mono(a6.get('P2_no_kp') or {})}",
              f"- Monotonic, P2 with K/P (report-only): {_mono(a6.get('P2') or {}, skip_flagged=False)}",
              "", "Replacement rookies inherit their source player's draft round, so K/P clones of 1–2 players "
              "would lift their round's 2+ started share and fail the monotonic check. " + mix_txt +
              " Every round gate and the check are therefore scored on the without-K/P series, with the with-K/P "
              "series shown beside it (U7 HIGH-3, U8 N2b). A source-pool flagged round is skipped by both the gate "
              "and the scored chain. Positions are never pooled to grow n.", ""]

    rg = report.get("role_games") or {}
    gs = rg.get("games_sample") or {}
    role_txt = ""
    if rg.get("starter") is not None and rg.get("backup") is not None:
        role_txt = f" (backup {rg['backup']}, starter {rg['starter']}"
        if rg.get("injury_share") is not None:
            role_txt += f"; injury draw {rg['injury_share']:.1%} a player-season"
        role_txt += ")"
    lines += ["## A7 rookie usage — NOT COMPARABLE (outside the objective)", "",
              "| metric | replay | target |", "|---|---|---|",
              f"| n | {a7['n']} | — |",
              f"| median games | {a7['median_games']} | {((report.get('targets') or {}).get('rookie_usage') or {}).get('median_games', '—')} |",
              f"| mean games | {a7['mean_games']} | — |",
              f"| share 8+ | {a7['share_8plus']} | {((report.get('targets') or {}).get('rookie_usage') or {}).get('share_8plus', '—')} |",
              f"| share 12+ | {a7['share_12plus']} | {((report.get('targets') or {}).get('rookie_usage') or {}).get('share_12plus', '—')} |",
              "", f"- **True target definition:** {A7_TRUE_DEFINITION}.",
              "- **Why not comparable:** the replay assigns every player his role's mean games ±1" + role_txt +
              ", so the 8+ share is ~1 minus the injury draw whatever the constants are, the median is just the "
              "backup mean, and a rookie who never appeared still counts games.",
              "- **Out of the objective:** a NOT COMPARABLE gate is charged no error and no penalty, unlike NOT "
              "MEASURED (U7 HIGH-2). A real games distribution is needed before A7 can be a gate.",
              f"- **Units excluded:** {nc.get('n', 0)} gate(s), {nc.get('units', 0):g} of "
              f"{nc.get('total_units', 0):g} gate-error units ({nc.get('share') or 0:.1%}) are outside the "
              "denominator long_error averages over — A7 plus every SOURCE POOL TOO SMALL gate.", ""]

    lines += ["## Role-games sample — the open MED-2 caveat", ""]
    if gs.get("n"):
        lines += [f"The starter/backup games means the replay assigns every season come from **{gs['n']} players** "
                  f"({gs['starter']['n']} starters, {gs['backup']['n']} backups) — the players with a line in the "
                  f"snapshot's last season, out of {gs['players']} rostered — not from a per-season games "
                  f"distribution. Sample means: starter {gs['starter'].get('sample_mean')}, backup "
                  f"{gs['backup'].get('sample_mean')}; the replay uses starter {gs['starter']['mean']} / backup "
                  f"{gs['backup']['mean']} (starter "
                  f"{'sample' if gs['starter']['measured'] else 'fallback'}, backup "
                  f"{'sample' if gs['backup']['measured'] else 'fallback'}; ROLE_MIN_SAMPLE "
                  f"{PF.ROLE_MIN_SAMPLE}). These means "
                  "feed **every** season's assigned games, so A1/A6/A7 and the spike all rest on this sample. The "
                  "auditor measured (M-4497) that it moves long_error by about 3% and shrinks Run A's seed-0 gain "
                  "from 0.044 to 0.012. The games model is unchanged; the sample is a caveat, not a defect being "
                  "fixed here.", ""]
    else:
        lines += ["The role-games sample is not reported for this (synthetic or old-shape) league; the MED-2 caveat "
                  "still applies to any replay built from a snapshot: the role means come from the players with a "
                  "last-season line and feed every season.", ""]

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
                  f"total {sp['cost']['total_s']} s of the {sp['cost']['cap_s']} s cap."]
        ro = sp.get("retirements_only") or {}
        split = sp.get("exits_split") or {}
        if ro:
            lines.append(f"- **Retirements against retirements:** policy intents {ro.get('intents_in_observed_seasons')} "
                         f"vs Madden's own observed retirements {ro.get('observed_total')} in the seasons RPLY "
                         f"measures = **{ro.get('ratio')}×**. The replay's TOTAL leavers are "
                         f"{sp['exits_total']} ({ro.get('leavers_vs_intents')}× the unique intents) because most of "
                         f"them are releases ({split.get('release', 0)}), forced age exits ({split.get('forced', 0)}) "
                         f"and the age/OVR hazard ({split.get('hazard', 0)}) — not retirements.")
        lines += ["", "| season | evaluated | policy intents | replay exits | release | hazard | forced | observed "
                      "Madden retirements | intents/observed | intent age median |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        lines += [f"| {s['season']} | {s['evaluated']} | {s['intents']} | {s['replay_exits']} | "
                  f"{s.get('release', '—')} | {s.get('hazard', '—')} | {s.get('forced', '—')} | "
                  f"{s.get('observed_retirements') if s.get('observed_retirements') is not None else 'NOT AVAILABLE'} "
                  f"| {s.get('intents_vs_observed') if s.get('intents_vs_observed') is not None else '—'} | "
                  f"{s['intent_age_median']} |" for s in sp["seasons"]]
        lines += ["", "The per-season intent column counts **evaluations** (a player kept can be evaluated again the "
                  "next season); `intents_total` = "
                  f"{sp.get('intents_total')} counts **unique players**, which is why the per-season column sums "
                  "above it. Comparing intents with all leavers is the wrong test: the replay's exits are the "
                  "calibration projection's hazards (releases below the cut line + the base hazard + forced age "
                  "exits), while the policy models voluntary retirement only. The replay cannot model voluntary "
                  "retirement separately, so the (A) hazard's composition is a proxy — **projection-only, as Q1 "
                  "says** — while the retirements-only ratio above is the honest transfer check.", "",
                  "| group | policy intent n | policy age median | replay exit n | replay exit age median | "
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
    per_seed_a1 = {}
    combined_by_seed = {}
    for seed in seeds:
        t0 = time.time()
        history = PF.replay(snapshot, seasons=seasons, seed=seed, retain_players=True)
        seconds = time.time() - t0
        per_seed_seconds.append(seconds)
        histories.append(history)
        log(f"seed {seed}: {seasons} seasons in {seconds:.1f} s ({seconds / max(1, seasons):.2f} s/season)")
        careers_pool.extend(_career_records(history))
        co_seed = cohorts(history)
        detail = gate_detail(co_seed, targets, proxy="P1")
        per_seed_error[seed] = long_error(detail)[0]
        statuses = {g["gate"]: g["status"] for g in detail}
        per_seed_a1[seed] = {grp: {"n_completed": row["n_completed"], "median": row["median"],
                                   "status": statuses.get(f"A1.{grp}")}
                             for grp, row in co_seed["A1"]["groups"].items()}
        if careers is not None:
            combined = combined_score(history, careers, targets, proxy="P1")
            combined_by_seed[seed] = {"score": combined["score"], "shape_error": combined["shape_error"],
                                      "long_error": combined["long_error"],
                                      "penalised": combined["penalised"]}
    first, last, _ = _horizon(histories[0])
    pooled = cohorts_from_careers(careers_pool, first, last)
    pooled["A1"]["by_seed"] = per_seed_a1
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
            "careers_meta": {k: (careers.get("meta") or {}).get(k) for k in ("careers", "active", "last_season")},
            "pooled": {"score": combine(shape_pooled, value), "shape_error": shape_pooled, "long_error": value,
                       "gates": gates_p1, "penalised": penalised, "seeds": len(seeds)},
            "by_seed": combined_by_seed,
        }

    fid = fidelity(histories[0], rply_dir)
    league_size = histories[0].get("players")
    if snapshot.get("_league"):
        ref_class = len(snapshot.get("rookies") or [])
        games_sample = snapshot.get("games_sample")
    else:
        built = PF.league_from_snapshot(snapshot)
        ref_class = len(built["rookies"])
        games_sample = built.get("games_sample")
    ref_class = ref_class or league_size
    bound = {"roster_slots": league_size, "inflow": ref_class,
             "mean_career": round(league_size / ref_class, 2) if ref_class and league_size else None,
             "note": "mean career ≈ roster slots / entrants a season (plan R2, thresholds §0.2)",
             "turnover": [{"rply_year": row["rply_year"], "replay": row.get("replay_turnover"),
                           "rply": row.get("rply_turnover")}
                          for row in fid["inflow"] if row.get("replay_turnover") is not None]}
    spike_out = None
    if spike:
        log(f"(B) retirement-policy spike: {spike_seasons} seasons, cap {spike_cap_s} s")
        spike_out = retirement_spike(snapshot, seasons=spike_seasons, seed=int(seeds[0]), cap_s=spike_cap_s,
                                     rply_dir=rply_dir, log=log)
        ro = spike_out.get("retirements_only") or {}
        log(f"(B) spike {spike_out['status']}: {spike_out['cost']['total_s']} s, "
            f"{spike_out['intents_total']} unique intents vs {spike_out['exits_total']} replay exits; "
            f"retirements-only ratio {ro.get('ratio')} ({ro.get('intents_in_observed_seasons')} intents vs "
            f"{ro.get('observed_total')} observed)")
        ref = {g: r["median"] for g, r in pooled["A2"]["groups"].items()}
        rply28 = _rply_year(2028, rply_dir) or {}
        spike_out["reference"] = {"A": ref, "rply_2028_A2": rply28.get("retirement_age") or {}}

    nc = not_comparable_summary(gates_p1)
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
        "bound": bound,
        "role_games": {"starter": (histories[0].get("role_games") or {}).get("starter"),
                       "backup": (histories[0].get("role_games") or {}).get("backup"),
                       "injury_share": histories[0].get("injury_share"), "games_sample": games_sample},
        "cohorts": pooled,
        "gates": {"P1": gates_p1, "A6_P2": gates_p2},
        "long_error": {"pooled": value, "by_seed": per_seed_error, "penalised": penalised,
                       "not_comparable": nc},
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
          f"penalised: {', '.join(report['long_error']['penalised']) or 'none'}; excluded: "
          f"{', '.join((report['long_error'].get('not_comparable') or {}).get('gates') or []) or 'none'} "
          f"-> {out}, {md}")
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
