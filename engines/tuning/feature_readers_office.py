"""Read-only feature readers for the league office's personality features (P5_FEATURE_REPORTS_PLAN §2.2, U5).

Eight features are extracted from evidence the league office and the two agent loops already persist:

  contracts_ambition, contracts_relationships   league_office_runs.summary->'personality' (feature='contracts')
                                                roll-up: evaluations across resign / free_agency:<w> / udfa,
                                                counterfactual status flips, utility deltas; optional
                                                contract_policy_decisions / contract_offers UI receipts
  development_learning                          progression_events.metadata->'personality_development_v1'
                                                (the exact key, progression_checkpoint/personality_development
                                                POLICY_SCHEMA): effect shift distribution, cap_reasons split
                                                (SHADOW_CAPS_NOT_CONFIGURED vs active cap hits), mentor.status
  trade_requests                                personality_shadow_summaries (feature='trade_requests',
                                                summary->'ticks') or the per-tick shadow JSON files; in active
                                                player_trade_request_decisions / _requests / _actions
  retirement                                    league_office_runs.summary->'personality' (feature='retirement',
                                                what='player:<pgid>') diffed against player_retirements
  development_opportunity                       league_office_runs.summary->'personality'
                                                (feature='development_opportunity', what='chart:<team_id>')
                                                close-call SWAP flips + realized snap share by age cohort
  coach_loop                                    agent_loop_decisions (persona_type='coach')
  player_loop                                   agent_loop_decisions (persona_type='player') + the league
                                                office's player_loop counter-chooser receipts

  READERS = {feature: reader}; read(cur, feature, ctx) dispatches; an unknown feature is a KeyError.
  ctx = {season, mode, version, shadow_since, targets, outputs_root}

Every reader returns a plain dict (no dataclass, so feature_compare can wrap it):

  {"feature", "mode", "version", "shadow_since", "status", "metrics", "reasons", "sources"}

Statuses: section PASS / FAIL / REPORT_ONLY / NOT_MEASURED / INCOMPLETE; metric PASS / FAIL / REPORT_ONLY /
NOT_MEASURED. FAIL when any metric FAILs; INCOMPLETE when required evidence is absent (or nothing could be
measured at all); PASS when a target check passed; otherwise REPORT_ONLY.

Read-only and fail-soft. Only SELECTs run (plus to_regclass probes); nothing here inserts, updates, deletes,
commits or rolls back, and no exception escapes `read`: a read error becomes INCOMPLETE naming what could not be
read. A missing table, receipt, tick or target is never a pass — it is INCOMPLETE or NOT_MEASURED with an
explicit "not measured: <reason>".

D1 and D2 are option A (JR, 2026-11-12): the external FA band and the holdout/trade-request band are
"not scorable in P5". No numeric target for those features gives a NOT_MEASURED metric carrying that phrase,
with the counterfactual/cap telemetry still reported; `targets` is never used to invent a band. A2
(`retirement_age`) and A4/A5 stay league-health gates in decision_compare, never these features' signals.

`snap_shares` follows engines.compensatory_picks_run: downs_played / the largest downs_played on the player's
team and side of the ball that season, so a full-time starter is about 1.0.
"""
from __future__ import annotations

import glob
import json
import math
import os

from engines.agent_loops import base as loop_base

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUTPUTS_DEFAULT = os.path.join(ROOT, "verify_output")
TRADE_REQUEST_REPORTS = os.path.join(OUTPUTS_DEFAULT, "personality_trade_requests")

PASS, FAIL, REPORT_ONLY, NOT_MEASURED, INCOMPLETE = "PASS", "FAIL", "REPORT_ONLY", "NOT_MEASURED", "INCOMPLETE"
METRIC_STATUSES = (PASS, FAIL, REPORT_ONLY, NOT_MEASURED)

CONTRACTS, TRADE_REQUESTS, RETIREMENT = "contracts", "trade_requests", "retirement"
DEVELOPMENT_OPPORTUNITY, PLAYER_LOOP = "development_opportunity", "player_loop"
CONTRACT_FEATURES = ("contracts_ambition", "contracts_relationships")

# progression_checkpoint writes the development policy's receipt under this exact key
# (engines.personality_development.POLICY_SCHEMA); anything else is not this feature's evidence.
DEVELOPMENT_KEY = "personality_development_v1"
SHADOW_CAPS_NOT_CONFIGURED = "SHADOW_CAPS_NOT_CONFIGURED"

# cohort labels shared with pipeline.league_office_personality (the coaching plan's cohorts)
YOUTH_MAX_AGE, VETERAN_MIN_AGE = 24, 30
# agent_loops.base: model-backed CPU cases per league week, and which kinds spend that budget.
MARQUEE_PER_WEEK = loop_base.MARQUEE_PER_WEEK
MARQUEE_KINDS = tuple(loop_base.MARQUEE_KINDS)
# agent_loops.player: the leak caps the reader checks (the module owns the constants; re-stated here as the
# report's targets so a change there fails these metrics loudly rather than silently re-basing the report).
LEAK_MAX_PER_PLAYER_SEASON = 1
LEAK_MAX_PER_WEEK = 3
LEAK_KINDS = ("LEAK",)

# Snap-share sides of the ball (engines.compensatory_picks_run.side_of): K/P/LS have no side and no share.
OFFENSE_POS = {"QB", "HB", "RB", "FB", "WR", "TE", "LT", "LG", "C", "RG", "RT", "T", "G", "OT", "OG", "OL"}
DEFENSE_POS = {"LEDG", "REDG", "LE", "RE", "DE", "EDGE", "DT", "NT", "DL", "LOLB", "ROLB", "MLB", "MIKE", "WILL",
               "SAM", "LB", "OLB", "ILB", "CB", "DB", "FS", "SS", "S"}

Q_LO_RUNS = """/* q:lo-runs */ SELECT id, stage, week, summary FROM league_office_runs
               WHERE season = %s AND status = 'WRITTEN' ORDER BY id"""
Q_CONTRACT_POLICY = """/* q:contract-policy */ SELECT mode FROM contract_policy_decisions WHERE season = %s"""
Q_CONTRACT_OFFERS = """/* q:contract-offers */ SELECT status FROM contract_offers WHERE season = %s"""
Q_PROGRESSION = """/* q:progression */ SELECT event_id, player_id, status, metadata FROM progression_events
                   WHERE earned_season = %s AND metadata ? %s"""
Q_SHADOW_SUMMARY = """/* q:shadow-summary */ SELECT universe_id, mode, summary, report_path
                      FROM personality_shadow_summaries WHERE feature = %s AND season = %s"""
Q_TR_DECISIONS = """/* q:tr-decisions */ SELECT outcome FROM player_trade_request_decisions WHERE season = %s"""
Q_TR_REQUESTS = """/* q:tr-requests */ SELECT status, state FROM player_trade_requests WHERE opened_season = %s"""
Q_TR_ACTIONS = """/* q:tr-actions */ SELECT action_kind FROM player_trade_request_actions WHERE season = %s"""
Q_RETIREMENTS = """/* q:retirements */ SELECT player_id, player_name FROM player_retirements WHERE season = %s"""
Q_PGID_AGE = """/* q:pgid-age */ SELECT p.madden_pgid, ps.age FROM players p
                LEFT JOIN player_seasons ps ON ps.player_id = p.id AND ps.season = %s
                WHERE p.madden_pgid IS NOT NULL"""
Q_SNAP_ROWS = """/* q:snap-rows */ SELECT g.player_id, COALESCE(g.position, ps.position),
                       COALESCE(g.team_id, ps.team_id), g.downs_played, ps.age
                FROM season_stat_general g
                LEFT JOIN player_seasons ps ON ps.player_id = g.player_id AND ps.season = g.season
                WHERE g.season = %s"""
Q_STARTERS = """/* q:starters */ SELECT DISTINCT player_id FROM depth_charts
               WHERE season = %s AND depth = 1 AND player_id IS NOT NULL"""
Q_LOOP_ROWS = """/* q:loop-rows */ SELECT season, tick, kind, subject_key, persona_type, policy_key, chosen_key,
                   choice_source, visibility, options, facts
                FROM agent_loop_decisions WHERE season = %s AND persona_type = %s"""
LOOP_FIELDS = ("season", "tick", "kind", "subject_key", "persona_type", "policy_key", "chosen_key",
               "choice_source", "visibility", "options", "facts")


# ----------------------------------------------------------------------------------------------- helpers ---

def _json(value):
    """A JSONB column as Python data (psycopg returns dicts/lists; a scripted cursor may return text)."""
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def _table(cur, name):
    """True when `name` resolves in this database (a read-only to_regclass probe)."""
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (name,))
    row = cur.fetchone()
    return bool(row and row[0])


def _has_table(cur, name):
    """_table with a missing/failing probe counting as absent (an optional evidence table)."""
    try:
        return _table(cur, name)
    except Exception:      # noqa: BLE001 - an optional table must never fail the section
        return False


def _rows(cur, sql, params):
    cur.execute(sql, params)
    return cur.fetchall() or []


def _season(ctx):
    season = (ctx or {}).get("season")
    if season is None:
        raise ValueError("ctx has no season")
    return int(season)


def _outputs_root(ctx):
    return (ctx or {}).get("outputs_root") or OUTPUTS_DEFAULT


def _metric(key, label, value, target=None, status=REPORT_ONLY, note=None):
    return {"key": key, "label": label, "value": value, "target": target, "status": status, "note": note}


def _distribution(values):
    """{min, med, p90, max, n} over the finite values (nearest-rank; None when there are none)."""
    vals = sorted(float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)
                  and math.isfinite(float(v)))
    if not vals:
        return None

    def pick(q):
        return vals[min(len(vals) - 1, max(0, int(math.ceil(q * (len(vals) - 1)))))]

    return {"min": round(vals[0], 4), "med": round(pick(0.5), 4), "p90": round(pick(0.9), 4),
            "max": round(vals[-1], 4), "n": len(vals)}


def _mix(counts, limit=None):
    """'KEY=n, KEY=n' for a count map, largest first (ties by key), or 'none'."""
    items = sorted(((str(k), int(v)) for k, v in (counts or {}).items() if v), key=lambda kv: (-kv[1], kv[0]))
    if limit:
        items = items[:limit]
    return ", ".join(f"{k}={v}" for k, v in items) or "none"


def _count(mapping, key, step=1):
    mapping[key] = mapping.get(key, 0) + step
    return mapping


def _value(row, *names):
    for name in names:
        if isinstance(row, dict) and row.get(name) is not None:
            return row[name]
    return None


def _section(feature, ctx, metrics, reasons=(), sources=(), incomplete=None):
    """The plain-dict section (module docstring's status rules)."""
    metrics = [m for m in metrics if m is not None]
    reasons = list(reasons)
    sources = list(sources)
    if incomplete:
        status = INCOMPLETE
        reasons.insert(0, f"not measured: {incomplete}")
    elif any(m["status"] == FAIL for m in metrics):
        status = FAIL
    elif any(m["status"] == PASS for m in metrics):
        status = PASS
    elif not metrics or all(m["status"] == NOT_MEASURED for m in metrics):
        status = INCOMPLETE
        reasons.insert(0, "not measured: every metric is NOT_MEASURED (nothing in this section was checkable)")
    else:
        status = REPORT_ONLY
    return {"feature": feature, "mode": (ctx or {}).get("mode"), "version": (ctx or {}).get("version"),
            "shadow_since": (ctx or {}).get("shadow_since"), "status": status, "metrics": metrics,
            "reasons": reasons, "sources": sources}


def _error_section(feature, ctx, error):
    return _section(feature, ctx, [], reasons=[f"{type(error).__name__}: {error}"],
                    incomplete=f"could not read the {feature} evidence ({type(error).__name__}: {error})")


def _numeric_target(ctx, feature):
    """The numeric band the caller loaded for `feature` from data/tuning/feature_targets.json, or None.

    Accepted shapes: a number anywhere in the feature's entry (nested dicts scanned to depth 3), with the usual
    keys (`target` / `band` / `value` / `max` / `min`) checked first. An unrecognised shape — including a D1/D2
    "not_scorable_p5" string — is no band: the reader never invents one.
    """
    entry = ((ctx or {}).get("targets") or {}).get(feature)

    def find(value, depth=0):
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, dict) and depth < 3:
            for key in ("target", "band", "value", "max", "min"):
                found = find(value.get(key), depth + 1)
                if found is not None:
                    return found
            for nested in value.values():
                found = find(nested, depth + 1)
                if found is not None:
                    return found
        return None

    return find(entry)


def _decision_band_metric(ctx, feature, decision, what):
    """The D1/D2 external band: 'not scorable in P5' (option A) unless the caller supplied a numeric band."""
    if _numeric_target(ctx, feature) is None:
        return _metric(f"{decision.lower()}_band", f"external {what} band ({decision})",
                       f"not scorable in P5 ({decision})", None, NOT_MEASURED,
                       f"not scorable in P5 ({decision}): no external dataset measures this, and P5 option A "
                       f"records the band rather than guessing one; the counterfactual/cap telemetry below is "
                       f"still reported")
    return _metric(f"{decision.lower()}_band", f"external {what} band ({decision})",
                   f"band {_numeric_target(ctx, feature)} configured, not measured", None, NOT_MEASURED,
                   f"not measured: a numeric band is configured but no external {what} source is wired into P5 "
                   f"(D1/D2 option A); a curated source is a later unit")


# ------------------------------------------------------------------------ league office personality runs ---

def _league_office_runs(cur, season):
    """[(run_id, stage, week, personality report)] for the season's WRITTEN league-office runs, or None when the
    table is not migrated."""
    if not _table(cur, "league_office_runs"):
        return None
    runs = []
    for run_id, stage, week, summary in _rows(cur, Q_LO_RUNS, (season,)):
        report = (_json(summary) or {}).get("personality") if isinstance(_json(summary), dict) else None
        if isinstance(report, dict):
            runs.append({"run_id": run_id, "stage": stage, "week": week, "report": report})
    return runs


def _receipts(runs, feature):
    """Every personality receipt of one feature across the season's runs (the run's stage as a fallback)."""
    out = []
    for run in runs or []:
        for receipt in run["report"].get("receipts") or []:
            if isinstance(receipt, dict) and receipt.get("feature") == feature:
                row = dict(receipt)
                row.setdefault("stage", run["stage"])
                row["run_id"] = run["run_id"]
                out.append(row)
    return out


def _reported_modes(runs):
    """{feature: {mode: runs}} from each run's personality.modes (the switchboard snapshot the run froze)."""
    out = {}
    for run in runs or []:
        for feature, mode in (run["report"].get("modes") or {}).items():
            out.setdefault(feature, {})
            _count(out[feature], str(mode))
    return out


# ---------------------------------------------------------------------------------------------- contracts ---

def _receipt_rows(receipt):
    """(baseline, adjusted) as lists of decision rows (a receipt without dual evidence is empty)."""
    base, adj = receipt.get("baseline"), receipt.get("adjusted")
    return (base if isinstance(base, list) else []), (adj if isinstance(adj, list) else [])


def _row_player(row):
    if not isinstance(row, dict):
        return None
    pid = _value(row, "player_id", "id")
    return pid if pid is not None else None


def _row_status(row):
    """A decision's status: free agency / UDFA rows carry `status` (ACCEPT/COUNTER/REJECT); a re-sign move
    carries `kind` (CONTRACT/TAG/LET_GO/...). Never guessed from anything else."""
    if not isinstance(row, dict):
        return None
    value = _value(row, "status", "kind")
    return None if value is None else str(value)


def _contract_rollup(cur, season):
    """The contracts roll-up shared by both contract families: (metrics, counters, sources, incomplete)."""
    runs = _league_office_runs(cur, season)
    if runs is None:
        return [], {}, [], "league_office_runs is not migrated in this database"
    receipts = _receipts(runs, CONTRACTS)
    modes = _reported_modes(runs)
    contract_modes = {f: modes.get(f, {}) for f in CONTRACT_FEATURES}
    sources = ["league_office_runs.summary->'personality' (feature='contracts')"]

    counts = {"receipts": len(receipts), "evaluations": 0, "paired": 0, "flips": 0,
              "baseline": {}, "adjusted": {}, "paired_mix": {}, "flip_mix": {}, "utilities": [],
              "stages": {}}
    for receipt in receipts:
        base, adj = _receipt_rows(receipt)
        counts["evaluations"] += len(adj) if adj else len(base)
        _count(counts["stages"], str(receipt.get("what") or receipt.get("stage")),
               len(adj) if adj else len(base))
        base_by = {_row_player(r): r for r in base if _row_player(r) is not None}
        for row in adj:
            pid = _row_player(row)
            if pid is None:
                continue
            _count(counts["adjusted"], _row_status(row))
            if pid not in base_by:
                continue
            counts["paired"] += 1
            before = base_by[pid]
            _count(counts["baseline"], _row_status(before))
            _count(counts["paired_mix"], _row_status(row))
            after, prior = _row_status(row), _row_status(before)
            if after != prior:
                counts["flips"] += 1
                _count(counts["flip_mix"], f"{prior}->{after}")
            b_util, a_util = _value(before, "utility"), _value(row, "utility")
            if isinstance(b_util, (int, float)) and isinstance(a_util, (int, float)):
                counts["utilities"].append(float(a_util) - float(b_util))

    metrics = [
        _metric("receipts", "league office personality receipts", len(receipts),
                note="one per _dual contract call across the season's WRITTEN runs"),
        _metric("evaluations", "contract decisions evaluated", counts["evaluations"],
                note="decisions in each receipt's adjusted path (re-sign and every free-agency wave and UDFA)"),
        _metric("stages", "evaluations by stage", _mix(counts["stages"]),
                note="resign / free_agency:<wave> / udfa"),
        _metric("paired", "decisions paired with their baseline", counts["paired"],
                note="same player in the receipt's baseline and adjusted decision list; active-mode receipts "
                     "carry only the applied decision, so they pair with nothing"),
        _metric("status_mix", "counterfactual status mix",
                f"baseline: {_mix(counts['baseline'])}; adjusted: {_mix(counts['adjusted'])}"),
        _metric("flips", "counterfactual status flips", counts["flips"],
                note="baseline status/kind differs from adjusted (ACCEPT/COUNTER/REJECT, or a re-sign kind)"),
        _metric("flip_rate", "counterfactual flip rate",
                round(counts["flips"] / counts["paired"], 4) if counts["paired"] else None,
                status=REPORT_ONLY if counts["paired"] else NOT_MEASURED,
                note=None if counts["paired"] else "not measured: no paired baseline/adjusted decisions"),
        _metric("flip_mix", "flip directions", _mix(counts["flip_mix"]),
                note="before->after, largest first"),
        _metric("utility_delta", "utility delta (adjusted - baseline)", _distribution(counts["utilities"]),
                status=REPORT_ONLY if counts["utilities"] else NOT_MEASURED,
                note=None if counts["utilities"] else "not measured: no decision carries both utilities"),
        _metric("run_modes", "switchboard mode per family",
                "; ".join(f"{f}: {_mix(contract_modes[f])}" for f in CONTRACT_FEATURES),
                note="frozen in the run's personality.modes; in shadow the engine's baseline was written and "
                     "only the adjusted path was recorded"),
    ]
    if _has_table(cur, "contract_policy_decisions"):
        rows = _rows(cur, Q_CONTRACT_POLICY, (season,))
        mix = {}
        for (mode,) in rows:
            _count(mix, str(mode))
        metrics.append(_metric("ui_receipts", "contract_policy_decisions receipts", len(rows),
                               note=f"UI-only policy receipts; mode mix {_mix(mix)}. A CPU season has none and "
                                    f"does not need one"))
        sources.append("contract_policy_decisions")
    else:
        metrics.append(_metric("ui_receipts", "contract_policy_decisions receipts", None, status=NOT_MEASURED,
                               note="not measured: contract_policy_decisions is not migrated (UI-only)"))
    if _has_table(cur, "contract_offers"):
        rows = _rows(cur, Q_CONTRACT_OFFERS, (season,))
        mix = {}
        for (status,) in rows:
            _count(mix, str(status))
        metrics.append(_metric("offers", "stored contract offers", len(rows), note=f"status mix {_mix(mix)}"))
        sources.append("contract_offers")
    else:
        metrics.append(_metric("offers", "stored contract offers", None, status=NOT_MEASURED,
                               note="not measured: contract_offers is not migrated"))

    if receipts and not counts["evaluations"]:
        return metrics, counts, sources, (f"every feature='contracts' receipt this season carries no decision "
                                          f"(they are error receipts)")
    if not receipts:
        return metrics, counts, sources, f"no feature='contracts' personality receipts in the season's " \
                                         f"WRITTEN league_office_runs (season {season})"
    return metrics, counts, sources, None


def read_contracts_ambition(cur, ctx):
    """contracts_ambition: the season's contract counterfactual, tagged with D1 (module docstring)."""
    season = _season(ctx)
    metrics, counts, sources, incomplete = _contract_rollup(cur, season)
    metrics.append(_shared_receipt_metric("contracts_ambition", "ambition_share"))
    metrics.append(_decision_band_metric(ctx, "contracts_ambition", "D1", "FA"))
    metrics.append(_metric("ambition_share", "adjusted offers above the baseline bar",
                           _ambition_share(counts),
                           status=REPORT_ONLY if counts.get("paired") else NOT_MEASURED,
                           note="share of paired decisions whose adjusted status is a deal (ACCEPT or a "
                                "re-sign kind) rather than a reject/let-go"
                           if counts.get("paired") else "not measured: no paired baseline/adjusted decisions"))
    return _section("contracts_ambition", ctx, metrics, reasons=_contract_reasons(), sources=sources,
                    incomplete=incomplete)


def read_contracts_relationships(cur, ctx):
    """contracts_relationships: the same counterfactual read as the relationship family, tagged with D1."""
    season = _season(ctx)
    metrics, counts, sources, incomplete = _contract_rollup(cur, season)
    metrics.append(_shared_receipt_metric("contracts_relationships", "counter_share"))
    metrics.append(_decision_band_metric(ctx, "contracts_relationships", "D1", "FA"))
    metrics.append(_metric("counter_share", "adjusted counters and rejects",
                           _counter_share(counts),
                           status=REPORT_ONLY if counts.get("paired") else NOT_MEASURED,
                           note="share of paired decisions whose adjusted status is COUNTER/REJECT/LET_GO "
                                "(the relationship family's push-back, beside the ambition family's deals)"
                           if counts.get("paired") else "not measured: no paired baseline/adjusted decisions"))
    return _section("contracts_relationships", ctx, metrics, reasons=_contract_reasons(), sources=sources,
                    incomplete=incomplete)


def _contract_reasons():
    return ["both contract families are recorded in one feature='contracts' personality receipt, so this section "
            "reports the combined counterfactual (P5 §2.2)",
            "the two contract sections are told apart by their own framing metric and share (ambition_share vs "
            "counter_share); the shared receipt is not duplicated evidence",
            "A5 (team_movement) stays the league-health gate; the external FA-dollar band is D1 option A "
            "('not scorable in P5')"]


def _shared_receipt_metric(feature, share_key):
    """Names the single `feature='contracts'` receipt and this section's framing, so the two contract sections can
    be told apart even though they read the same rows (audit Q5; declared deviation 2)."""
    return _metric("shared_receipt", "shared contract receipt", {
        "receipt": "contracts", "feature": feature, "framing": share_key.split("_")[0]},
        note="contracts_ambition and contracts_relationships are two readings of the one feature='contracts' "
             "league-office receipt: this section's own number is " + share_key)


def _ambition_share(counts):
    total = counts.get("paired") or 0
    deals = sum(n for status, n in (counts.get("paired_mix") or {}).items() if _is_deal(status))
    return round(deals / total, 4) if total else None


def _counter_share(counts):
    total = counts.get("paired") or 0
    pushed = sum(n for status, n in (counts.get("paired_mix") or {}).items() if not _is_deal(status))
    return round(pushed / total, 4) if total else None


DEAL_STATUSES = ("ACCEPT", "CONTRACT", "TAG", "EXTENSION", "OPTION", "TENDER")


def _is_deal(status):
    """True when a decision keeps the player on the team: an acceptance or a re-sign kind (never a guess)."""
    text = str(status or "")
    return text in DEAL_STATUSES or text.startswith(("ERFA", "RFA"))


# ----------------------------------------------------------------------------------- development learning ---

def read_development_learning(cur, ctx):
    """development_learning: progression_events.metadata->'personality_development_v1' (exact key)."""
    season = _season(ctx)
    sources = [f"progression_events.metadata->'{DEVELOPMENT_KEY}' (earned_season={season})"]
    if not _table(cur, "progression_events"):
        return _section("development_learning", ctx, [], sources=sources,
                        incomplete="progression_events is not migrated in this database")
    rows = _rows(cur, Q_PROGRESSION, (season, DEVELOPMENT_KEY))
    events, applied, with_effect = 0, 0, 0
    modes, cap_reasons, mentor = {}, {}, {}
    shifts, caps_unconfigured, cap_hits = [], 0, 0
    for _event_id, _player_id, status, metadata in rows:
        block = (_json(metadata) or {}).get(DEVELOPMENT_KEY)
        if not isinstance(block, dict):
            continue
        events += 1
        if str(status) == "APPLIED":
            applied += 1
        _count(modes, str(block.get("mode")))
        effect = block.get("attributed_effect") if block.get("mode") == "enabled" else block.get("shadow_effect")
        effect = effect if isinstance(effect, dict) else {}
        values = [v for v in effect.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if any(float(v) for v in values):
            with_effect += 1
        shifts.extend(float(v) for v in values if float(v))
        reasons = [str(r) for r in (block.get("cap_reasons") or [])]
        hug = block.get("mentor") if isinstance(block.get("mentor"), dict) else {}
        _count(mentor, str(hug.get("status")))
        for reason in reasons:
            _count(cap_reasons, reason)
        if SHADOW_CAPS_NOT_CONFIGURED in reasons:
            caps_unconfigured += 1
        if any(r != SHADOW_CAPS_NOT_CONFIGURED for r in reasons):
            cap_hits += 1
    metrics = [
        _metric("events", "checkpoints with a development receipt", events,
                note=f"the {DEVELOPMENT_KEY} block on an event's metadata"),
        _metric("applied", "APPLIED checkpoints", applied, note="PREPARED proposals never spend"),
        _metric("events_with_effect", "receipts with a nonzero effect", with_effect,
                note="shadow_effect in shadow, attributed_effect in active"),
        _metric("modes", "receipt mode mix", _mix(modes)),
        _metric("shift", "per-rating shift distribution", _distribution(shifts),
                status=REPORT_ONLY if shifts else NOT_MEASURED,
                note=None if shifts else "not measured: no receipt carries a nonzero rating shift"),
        _metric("shadow_caps_not_configured", "receipts where the caps were not configured", caps_unconfigured,
                note="SHADOW_CAPS_NOT_CONFIGURED: the shadow effect was recorded UNCAPPED, so the shift "
                     "distribution above is a pre-cap bound, not the active policy's output"),
        _metric("cap_hits", "receipts with an active cap hit", cap_hits,
                note="cap_reasons other than SHADOW_CAPS_NOT_CONFIGURED"),
        _metric("cap_reasons", "cap_reasons mix", _mix(cap_reasons)),
        _metric("mentor", "mentor.status mix", _mix(mentor)),
    ]
    reasons = []
    if caps_unconfigured:
        reasons.append(f"{caps_unconfigured} receipt(s) recorded {SHADOW_CAPS_NOT_CONFIGURED}: caps were unset, "
                       f"so those shifts were recorded uncapped")
    sources.append("engines/personality_development.POLICY_SCHEMA ('personality_development_v1')")
    return _section("development_learning", ctx, metrics, reasons=reasons, sources=sources,
                    incomplete=None if events else
                    f"no progression_events row for season {season} carries metadata->'{DEVELOPMENT_KEY}'")


# ---------------------------------------------------------------------------------------- trade requests ---

def _shadow_ticks(cur, season):
    """{tick: counts} merged across the season's personality_shadow_summaries rows, plus their report paths."""
    if not _has_table(cur, "personality_shadow_summaries"):
        return None, []
    ticks, paths = {}, []
    for _universe, _mode, summary, report_path in _rows(cur, Q_SHADOW_SUMMARY, (TRADE_REQUESTS, season)):
        data = _json(summary) or {}
        for tick, counts in (data.get("ticks") or {}).items():
            bucket = ticks.setdefault(str(tick), {})
            for outcome, n in (counts or {}).items():
                _count(bucket, str(outcome), int(n))
        if report_path:
            paths.append(report_path)
    return ticks, paths


def _shadow_files(season, outputs_root):
    """The season's per-tick shadow JSON files, newest tick last: [(tick, path)]."""
    root = os.path.join(outputs_root, "personality_trade_requests")
    found = []
    for path in glob.glob(os.path.join(root, f"shadow_*_{int(season)}_*.json")):
        name = os.path.basename(path)
        parts = name.rsplit("_", 2)
        try:
            tick = int(parts[-1].split(".")[0])
        except (IndexError, ValueError):
            continue
        found.append((tick, path))
    return sorted(found)


def _shadow_decisions(season, outputs_root):
    """Latest shadow decision per player-season from the per-tick JSON files: (rows, paths)."""
    latest, paths = {}, []
    for tick, path in _shadow_files(season, outputs_root):
        try:
            with open(path) as fh:
                payload = json.load(fh)
        except (OSError, ValueError):
            continue
        paths.append(path)
        for row in payload.get("decisions") or []:
            if isinstance(row, dict) and row.get("persona_id") is not None:
                latest[row["persona_id"]] = row
    return list(latest.values()), paths


def _shadow_causes(rows):
    """Cause codes among the latest shadow decisions (qualification.reasons carries :lost_role etc.)."""
    causes = {}
    for row in rows:
        decision = row.get("decision") if isinstance(row.get("decision"), dict) else {}
        qualification = decision.get("qualification") if isinstance(decision.get("qualification"), dict) else {}
        for reason in qualification.get("reasons") or []:
            text = str(reason)
            for code in ("LOST_ROLE", "BROKEN_PROMISE", "TREATMENT"):
                if text.endswith(":" + code.lower()) or f":{code.lower()}" in text:
                    _count(causes, code)
    return causes


def read_trade_requests(cur, ctx):
    """trade_requests: the shadow summary row (or per-tick JSON) in shadow, the ledgers in active. D2."""
    season = _season(ctx)
    sources = []
    metrics = []
    ticks, report_paths = _shadow_ticks(cur, season)
    active = {}
    if _has_table(cur, "player_trade_request_decisions"):
        rows = _rows(cur, Q_TR_DECISIONS, (season,))
        for (outcome,) in rows:
            _count(active, str(outcome))
        sources.append("player_trade_request_decisions")
    requests = []
    if _has_table(cur, "player_trade_requests"):
        requests = _rows(cur, Q_TR_REQUESTS, (season,))
        sources.append("player_trade_requests")
    actions = []
    if _has_table(cur, "player_trade_request_actions"):
        actions = _rows(cur, Q_TR_ACTIONS, (season,))
        sources.append("player_trade_request_actions")

    shadow_rows, json_paths = _shadow_decisions(season, _outputs_root(ctx))
    if ticks:
        sources.insert(0, "personality_shadow_summaries (feature='trade_requests', summary->'ticks')")
        per_tick = {tick: sum(counts.values()) for tick, counts in ticks.items()}
        mix = {}
        for counts in ticks.values():
            for outcome, n in counts.items():
                _count(mix, outcome, n)
        metrics += [
            _metric("ticks", "shadow ticks recorded", len(ticks), note=f"ticks {min(per_tick)}..{max(per_tick)}"),
            _metric("evaluated", "players evaluated (largest tick)", max(per_tick.values()) if per_tick else 0,
                    note="the summary row keeps counts only, so this is the largest single tick, not a deduped "
                         "season count; the per-tick JSON gives the latest decision per player"),
            _metric("outcome_mix", "outcome mix (all ticks)", _mix(mix)),
        ]
        if report_paths:
            sources.append(f"report_path={report_paths[0]}")
    elif shadow_rows:
        if json_paths:
            sources.insert(0, f"verify_output/personality_trade_requests ({len(json_paths)} file(s))")
        files_mix, causes = {}, _shadow_causes(shadow_rows)
        for row in shadow_rows:
            _count(files_mix, str(row.get("outcome")))
        metrics += [
            _metric("evaluated", "players evaluated (latest tick per player)", len(shadow_rows)),
            _metric("outcome_mix", "outcome mix (latest tick per player)", _mix(files_mix)),
            _metric("causes", "qualified causes", _mix(causes),
                    note="LOST_ROLE / BROKEN_PROMISE / TREATMENT from each decision's qualification"),
        ]
    elif active:
        sources.insert(0, "player_trade_request_decisions")
        metrics += [
            _metric("evaluated", "annual decisions", sum(active.values())),
            _metric("outcome_mix", "annual outcome mix", _mix(active)),
            _metric("request_share", "share of decisions that became a request",
                    round(active.get("REQUEST", 0) / sum(active.values()), 4) if active else None),
        ]
    if requests:
        statuses, public = {}, 0
        for status, state in requests:
            _count(statuses, str(status))
            data = _json(state) if isinstance(_json(state), dict) else {}
            if str(data.get("visibility")) == "PUBLIC":
                public += 1
        metrics += [
            _metric("episodes", "trade-request episodes", len(requests), note=f"status mix {_mix(statuses)}"),
            _metric("public_share", "public episodes", round(public / len(requests), 4) if requests else None,
                    status=REPORT_ONLY if requests else NOT_MEASURED,
                    note=None if requests else "not measured: no request episodes this season"),
        ]
        if report_paths:
            sources.append(f"report_path={report_paths[0]}")
    else:
        metrics += [
            _metric("episodes", "trade-request episodes", None, status=NOT_MEASURED,
                    note="not measured: no stored player_trade_requests row (shadow persists no episodes)"),
            _metric("public_share", "public episodes", None, status=NOT_MEASURED,
                    note="not measured: no stored episode; a shadow leak stays private and is never public"),
        ]
    if actions:
        kinds = {}
        for (kind,) in actions:
            _count(kinds, str(kind))
        metrics.append(_metric("actions", "lifecycle actions", len(actions), note=f"kind mix {_mix(kinds)}"))
    metrics.append(_decision_band_metric(ctx, "trade_requests", "D2", "holdout / trade-request"))
    reasons = ["the external holdout/trade-request band is D2 option A ('not scorable in P5'); A4 executed "
               "trades stays the league-health gate, never this feature's signal"]
    if ticks or json_paths:
        reasons.append("shadow records the season's decisions only in personality_shadow_summaries and the "
                       "per-tick JSON (the trade-request ledgers stay empty)")
    if ticks:
        reasons.append("the season summary row keeps counts only, so per-player causes and episodes come from the "
                       "per-tick JSON files, not from the row")
    incomplete = None
    if not (ticks or json_paths or active or requests or actions):
        incomplete = (f"no trade-request evidence for season {season}: no personality_shadow_summaries ticks, "
                      f"no per-tick shadow JSON, and no player_trade_request rows")
    return _section("trade_requests", ctx, metrics, reasons=reasons, sources=sources, incomplete=incomplete)


# --------------------------------------------------------------------------------------------- retirement ---

def _pgid_of(what):
    text = str(what or "")
    if ":" not in text:
        return None
    try:
        return int(text.rsplit(":", 1)[1])
    except ValueError:
        return None


def _age_cohort(age):
    if isinstance(age, bool) or not isinstance(age, (int, float)):
        return "unknown"
    age = int(age)
    if age <= YOUTH_MAX_AGE:
        return "youth"
    if age >= VETERAN_MIN_AGE:
        return "veteran"
    return "mid"


def read_retirement(cur, ctx):
    """retirement: the league office's keep/retire counterfactual beside player_retirements. Never A2."""
    season = _season(ctx)
    sources = ["league_office_runs.summary->'personality' (feature='retirement', what='player:<pgid>')"]
    runs = _league_office_runs(cur, season)
    if runs is None:
        return _section("retirement", ctx, [], sources=sources,
                        incomplete="league_office_runs is not migrated in this database")
    receipts = _receipts(runs, RETIREMENT)
    observed = _rows(cur, Q_RETIREMENTS, (season,)) if _has_table(cur, "player_retirements") else []
    if _has_table(cur, "player_retirements"):
        sources.append("player_retirements")

    ages = {}
    if receipts:
        rows = _rows(cur, Q_PGID_AGE, (season,)) if _has_table(cur, "players") else []
        ages = {int(pgid): age for pgid, age in rows if pgid is not None}
        sources.append("players.madden_pgid + player_seasons.age")

    flips, blocked, mixed, cohorts, directions, ages_flipped = 0, 0, {}, {}, {}, []
    with_baseline = 0
    for receipt in receipts:
        base = receipt.get("baseline")
        adj = receipt.get("adjusted")
        baseline_keep = bool(base[0]) if isinstance(base, (list, tuple)) and len(base) >= 1 else None
        if not isinstance(adj, dict):
            _count(mixed, "no adjusted path")
            continue
        _count(mixed, "adjusted" if adj.get("keep") else "retire")
        if adj.get("blocked"):
            blocked += 1
        keep = bool(adj.get("keep"))
        if baseline_keep is None:
            continue
        with_baseline += 1
        if baseline_keep != keep:
            flips += 1
            _count(directions, "keep->retire" if baseline_keep else "retire->keep")
            age = ages.get(_pgid_of(receipt.get("what")))
            cohorts[_age_cohort(age)] = cohorts.get(_age_cohort(age), 0) + 1
            if isinstance(age, (int, float)) and not isinstance(age, bool):
                ages_flipped.append(age)

    metrics = [
        _metric("evaluated", "retirees evaluated by the policy", len(receipts),
                note="one receipt per player Madden retired (the policy never retires an active player)"),
        _metric("observed", "player_retirements rows", len(observed),
                note="Madden's own observed retirements for the season"),
        _metric("counterfactual", "receipts carrying a baseline", with_baseline,
                note="only a shadow receipt records the baseline beside the adjusted decision; active records "
                     "the applied decision alone, so an active season has no flip to show"),
        _metric("flips", "keep/retire flips vs the baseline", flips if with_baseline else None,
                status=REPORT_ONLY if with_baseline else NOT_MEASURED,
                note="baseline[0] != adjusted['keep']: the feature's own counterfactual, never a retirement-age "
                     "measurement" if with_baseline else
                     "not measured: no receipt carries a baseline (active mode, or no retiree evaluated)"),
        _metric("flip_rate", "flip rate", round(flips / with_baseline, 4) if with_baseline else None,
                status=REPORT_ONLY if with_baseline else NOT_MEASURED,
                note=None if with_baseline else "not measured: no receipt carries a baseline"),
        _metric("flip_directions", "flip directions", _mix(directions)),
        _metric("flip_ages", "flipped retirees by age cohort", _mix(cohorts),
                note=f"youth <= {YOUTH_MAX_AGE}, mid {YOUTH_MAX_AGE + 1}..{VETERAN_MIN_AGE - 1}, "
                     f"veteran >= {VETERAN_MIN_AGE}; age from player_seasons for the season"),
        _metric("flip_age_median", "median age of a flipped retiree", _distribution(ages_flipped),
                status=REPORT_ONLY if ages_flipped else NOT_MEASURED,
                note=None if ages_flipped else "not measured: no flipped retiree has a known age"),
        _metric("blocked", "receipts the policy blocked", blocked,
                note="adjusted carries blocked=True (blocked data or an unknown identity: today's rule decided)"),
        _metric("outcomes", "adjusted outcome mix", _mix(mixed)),
        _metric("a2_retirement_age", "A2 retirement age", None, status=REPORT_ONLY,
                note="A2 retirement_age is a league-health gate in decision_compare, never the retirement "
                     "feature signal (P5 §2.2); this section reads the counterfactual receipts only"),
    ]
    reasons = ["A2 (retirement_age) is deliberately not read as this feature's measurement: it stays the "
               "league-health gate in decision_compare (D1-D4 framing, P5 §2.2)"]
    if receipts and not with_baseline:
        reasons.append("the receipts carry no baseline: there is no keep/retire flip to report this season")
    incomplete = None
    if not receipts:
        # A zero-receipt season has no counterfactual evidence at all: INCOMPLETE, never a telemetry-only
        # REPORT_ONLY that the overall verdict can read as complete (audit F3). `player_retirements` rows are the
        # league's own outcome, not the feature's evidence, so they do not clear the gap.
        incomplete = (f"no retirement evidence for season {season}: no feature='retirement' personality receipt in "
                      f"the season's WRITTEN league_office_runs ({len(observed)} player_retirements row(s) are the "
                      f"league's own outcome, not the counterfactual)")
    return _section("retirement", ctx, metrics, reasons=reasons, sources=sources, incomplete=incomplete)


# ------------------------------------------------------------------------------- development opportunity ---

def _side_of(position):
    pos = str(position or "").upper()
    return "OFF" if pos in OFFENSE_POS else "DEF" if pos in DEFENSE_POS else None


def _snap_shares(cur, season):
    """(share rows, complete, starters_known) from season_stat_general.downs_played.

    Each row is {player_id, age, share, starter}, share over the largest downs_played on the player's team and
    side of the ball that season (compensatory_picks_run.snap_shares). `complete` is False when the stat table is
    absent; `starters_known` is False when no depth-1 chart row exists, so starter/backup cannot be told apart.
    """
    if not _has_table(cur, "season_stat_general"):
        return [], False, False
    stat_rows = _rows(cur, Q_SNAP_ROWS, (season,))
    starters = set()
    if _has_table(cur, "depth_charts"):
        starters = {pid for (pid,) in _rows(cur, Q_STARTERS, (season,)) if pid is not None}
    unit_max = {}
    for _pid, position, team_id, downs, _age in stat_rows:
        side = _side_of(position)
        if side is None or team_id is None or not downs:
            continue
        key = (team_id, side)
        unit_max[key] = max(unit_max.get(key, 0), int(downs))
    out = []
    for pid, position, team_id, downs, age in stat_rows:
        side = _side_of(position)
        top = unit_max.get((team_id, side), 0) if side is not None else 0
        share = round(min(1.0, int(downs or 0) / top), 3) if top and downs else 0.0
        out.append({"player_id": pid, "age": age, "share": share, "starter": pid in starters})
    return out, True, bool(starters)


def _flip_pairs(adjusted):
    """(slots, deltas, pairs) for one chart's score adjustments: nonzero moves and promote/demote pairs."""
    slots, deltas, pairs = 0, 0, 0
    if not isinstance(adjusted, dict):
        return slots, deltas, pairs
    for deltas_at_slot in adjusted.values():
        if not isinstance(deltas_at_slot, dict):
            continue
        slots += 1
        moves = [float(v) for v in deltas_at_slot.values()
                 if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v)]
        deltas += len(moves)
        if any(v > 0 for v in moves) and any(v < 0 for v in moves):
            pairs += 1
    return slots, deltas, pairs


def read_development_opportunity(cur, ctx):
    """development_opportunity: close-call SWAP flips beside realized snap share by cohort."""
    season = _season(ctx)
    sources = ["league_office_runs.summary->'personality' (feature='development_opportunity', "
               "what='chart:<team_id>')"]
    runs = _league_office_runs(cur, season)
    if runs is None:
        return _section("development_opportunity", ctx, [], sources=sources,
                        incomplete="league_office_runs is not migrated in this database")
    receipts = _receipts(runs, DEVELOPMENT_OPPORTUNITY)
    charts, slots, deltas, pairs = 0, 0, 0, 0
    for receipt in receipts:
        adjusted = receipt.get("adjusted")
        if not isinstance(adjusted, dict):
            continue
        charts += 1
        s, d, p = _flip_pairs(adjusted)
        slots, deltas, pairs = slots + s, deltas + d, pairs + p

    metrics = [
        _metric("charts", "charts with a counterfactual result", charts,
                note="one receipt per CPU chart (what='chart:<team_id>')"),
        _metric("swap_flips", "close-call SWAP flips", deltas,
                note="nonzero score adjustments the counterfactual would make (each is one promote/demote)"),
        _metric("swap_pairs", "promote/demote pairs", pairs,
                note="slots where a man is promoted and another demoted together"),
        _metric("swap_slots", "slots touched", slots, note="slots carrying any nonzero adjustment"),
    ]
    shares, complete, starters_known = _snap_shares(cur, season)
    if complete:
        sources += ["season_stat_general.downs_played", "player_seasons.age", "depth_charts (depth = 1)"]
        buckets = {}
        for row in shares:
            key = (_age_cohort(row["age"]), "starter" if row["starter"] else "backup")
            buckets.setdefault(key, []).append(row["share"])
        for cohort in ("youth", "mid", "veteran", "unknown"):
            for role in ("starter", "backup"):
                values = buckets.get((cohort, role)) or []
                if starters_known:
                    note = (f"n={len(values)}; downs_played / the largest downs_played on the player's team and "
                            f"side of the ball (compensatory_picks_run.snap_shares)") if values else \
                        "not measured: no players in cohort"
                else:
                    note = "not measured: no depth-1 chart row for the season, so starter/backup is unknown"
                metrics.append(_metric(f"snap:{cohort}:{role}", f"snap share, {cohort} {role}",
                                       round(sum(values) / len(values), 3) if values and starters_known else None,
                                       status=REPORT_ONLY if values and starters_known else NOT_MEASURED,
                                       note=note))
        metrics.append(_metric("snap_all", "snap share, all players",
                               round(sum(r['share'] for r in shares) / len(shares), 3) if shares else None,
                               status=REPORT_ONLY if shares else NOT_MEASURED))
    else:
        metrics.append(_metric("snap_all", "snap share, all players", None, status=NOT_MEASURED,
                               note=f"not measured: season_stat_general is not migrated (season {season})"))
    role_note = ("starter = depth 1 in a stored chart, so without a chart row the role split is not measured"
                 if complete and not starters_known else
                 "starter = depth 1 in a stored chart")
    reasons = [f"cohorts follow the coaching plan: youth <= {YOUTH_MAX_AGE}, mid {YOUTH_MAX_AGE + 1}.."
               f"{VETERAN_MIN_AGE - 1}, veteran >= {VETERAN_MIN_AGE}; {role_note}"]
    if receipts and not complete:
        reasons.append("the counterfactual exists but the realized snap share could not be read")
    incomplete = None
    if not receipts or not charts:
        # No chart receipt means no counterfactual to compare the realized snaps against: INCOMPLETE (audit F3).
        incomplete = (f"no development_opportunity evidence for season {season}: "
                      f"{len(receipts)} feature='development_opportunity' chart receipt(s) in the season's WRITTEN "
                      f"league_office_runs (what='chart:<team_id>')")
    return _section("development_opportunity", ctx, metrics, reasons=reasons, sources=sources,
                    incomplete=incomplete)


# ---------------------------------------------------------------------------------------------- agent loops ---

def _loop_rows(cur, season, persona_type):
    if not _has_table(cur, "agent_loop_decisions"):
        return None
    return [dict(zip(LOOP_FIELDS, row)) for row in _rows(cur, Q_LOOP_ROWS, (season, persona_type))]


def _option_keys(row):
    options = _json(row.get("options"))
    keys = []
    for option in options if isinstance(options, list) else []:
        if isinstance(option, dict) and option.get("key") is not None:
            keys.append(str(option["key"]))
    return keys


def _option_actions(row):
    options = _json(row.get("options"))
    out = []
    for option in options if isinstance(options, list) else []:
        if isinstance(option, dict) and option.get("action") is not None:
            out.append(str(option["action"]))
    return out


def _loops_metrics(rows):
    """Shared counters for one persona's decisions: kinds, sources, override, per-week marquee."""
    counts = {"kinds": {}, "sources": {}, "overridden": 0, "decisions": len(rows), "marquee": {},
              "visibility": {}}
    for row in rows:
        kind, source = str(row.get("kind")), str(row.get("choice_source"))
        _count(counts["kinds"], kind)
        _count(counts["sources"], source)
        _count(counts["visibility"], str(row.get("visibility")))
        if source != "POLICY" and kind in MARQUEE_KINDS:
            _count(counts["marquee"], (row.get("season"), row.get("tick")))
        if row.get("policy_key") != row.get("chosen_key"):
            counts["overridden"] += 1
    return counts


def _llm_half_metrics(counts):
    """Explicit model-half observability: zero model-backed decisions is NOT_MEASURED, never a silent zero.

    Tuning ingests force MU_NO_LLM=1, so every decision records choice_source=POLICY; a season that wants the
    model half observed needs a deliberate MU_NO_LLM=0 week with a model backend (and spends API budget). This
    helper only reads the recorded sources and the env switch; it never calls a model.
    """
    decisions = counts.get("decisions", 0)
    sources = counts.get("sources") or {}
    model_chosen = int(sources.get("MODEL", 0))
    rejected = int(sources.get("MODEL_REJECTED", 0))
    model_backed = model_chosen + rejected
    disabled = loop_base.llm_disabled()
    note = (f"{model_backed} model-backed decision(s): MODEL={model_chosen}, MODEL_REJECTED={rejected} "
            f"(MU_NO_LLM={'on' if disabled else 'off'})")
    if not model_backed:
        note = ("not measured: 0 model-backed decisions (MU_NO_LLM=1 or no model backend; a tuning ingest forces "
                "MU_NO_LLM=1, so the model half needs a deliberate MU_NO_LLM=0 week with a model backend)")
        share_note = "not measured: 0 model-backed decisions; covers choice_source MODEL and MODEL_REJECTED"
    else:
        share_note = "covers choice_source MODEL and MODEL_REJECTED over every loop decision"
    status = REPORT_ONLY if model_backed else NOT_MEASURED
    return [
        _metric("model_decisions", "model-backed decisions", model_backed if decisions else None,
                status=status, note=note),
        _metric("model_share", "model-backed decision share",
                round(model_backed / decisions, 4) if decisions else None,
                status=status, note=share_note),
        _metric("llm_half", "LLM half observed",
                {"model_backed": model_backed, "model": model_chosen, "rejected": rejected,
                 "mu_no_llm": disabled},
                status=status, note=note),
    ]


def read_coach_loop(cur, ctx):
    """coach_loop: agent_loop_decisions (persona_type='coach') and the weekly MARQUEE_PER_WEEK cap."""
    season = _season(ctx)
    sources = ["agent_loop_decisions (persona_type='coach')"]
    rows = _loop_rows(cur, season, "coach")
    if rows is None:
        return _section("coach_loop", ctx, [], sources=sources,
                        incomplete="agent_loop_decisions is not migrated in this database")
    counts = _loops_metrics(rows)
    swaps, close_calls = 0, 0
    for row in rows:
        if str(row.get("kind")) != "CHART":
            continue
        actions = _option_actions(row)
        if "SWAP" in actions:
            close_calls += 1
            if str(row.get("chosen_key", "")).startswith("SWAP"):
                swaps += 1
    max_marquee = max(counts["marquee"].values(), default=0)
    marquee_cases = sum(counts["marquee"].values())
    metrics = [
        _metric("decisions", "coach loop decisions", counts["decisions"]),
        _metric("kind:CHART", "CHART decisions", counts["kinds"].get("CHART", 0)),
        _metric("kind:PROMISE", "PROMISE decisions", counts["kinds"].get("PROMISE", 0)),
        _metric("kind:PROMISE_REVIEW", "PROMISE_REVIEW decisions", counts["kinds"].get("PROMISE_REVIEW", 0)),
        _metric("kind:INBOX_REPLY", "INBOX_REPLY decisions", counts["kinds"].get("INBOX_REPLY", 0)),
        _metric("source_mix", "choice_source mix", _mix(counts["sources"])),
        _metric("override_rate", "policy override rate", round(counts["overridden"] / counts["decisions"], 4)
                if counts["decisions"] else None,
                status=REPORT_ONLY if counts["decisions"] else NOT_MEASURED,
                note="chosen_key != policy_key; the policy always ran, the model only where a case was seen"),
        _metric("swap_rate", "SWAP rate on close calls", round(swaps / close_calls, 4) if close_calls else None,
                status=REPORT_ONLY if close_calls else NOT_MEASURED,
                note=f"{swaps} SWAP choice(s) of {close_calls} chart(s) that offered one"
                if close_calls else "not measured: no chart offered a close-call SWAP"),
        _metric("marquee_per_week", "model-backed CPU cases, busiest week",
                max_marquee if marquee_cases else None,
                target=f"<= {MARQUEE_PER_WEEK}",
                status=(PASS if max_marquee <= MARQUEE_PER_WEEK else FAIL) if marquee_cases else NOT_MEASURED,
                note=f"MARQUEE_PER_WEEK hard invariant ({MARQUEE_PER_WEEK}); kinds "
                     f"{', '.join(MARQUEE_KINDS)} with choice_source != POLICY" if marquee_cases else
                     "not measured: the season recorded no model-backed CHART/PROMISE case, so the weekly "
                     "budget was never spent"),
    ] + _llm_half_metrics(counts)
    return _section("coach_loop", ctx, metrics, sources=sources,
                    incomplete=None if rows else f"no coach-loop decisions for season {season}")


def read_player_loop(cur, ctx):
    """player_loop: agent_loop_decisions (persona_type='player'), the LEAK caps, the acceptance bar. D2."""
    season = _season(ctx)
    sources = ["agent_loop_decisions (persona_type='player')"]
    rows = _loop_rows(cur, season, "player")
    if rows is None:
        return _section("player_loop", ctx, [], sources=sources,
                        incomplete="agent_loop_decisions is not migrated in this database")
    counts = _loops_metrics(rows)
    actions, leaks_by_player, leaks_by_tick = {}, {}, {}
    contracts, accepts_offered, accepts_chosen, outside_bar = 0, 0, 0, 0
    for row in rows:
        kind, chosen = str(row.get("kind")), str(row.get("chosen_key"))
        _count(actions, chosen)
        if kind == "CONTRACT":
            contracts += 1
            keys = _option_keys(row)
            offered = "ACCEPT" in keys
            accepts_offered += 1 if offered else 0
            accepts_chosen += 1 if chosen == "ACCEPT" else 0
            if chosen == "ACCEPT" and not offered:
                outside_bar += 1
        if kind in LEAK_KINDS:
            facts = _json(row.get("facts")) if isinstance(_json(row.get("facts")), dict) else {}
            player = facts.get("player_id")
            if player is None:
                player = row.get("subject_key")
            leaks_by_player[str(player)] = leaks_by_player.get(str(player), 0) + 1
            leaks_by_tick[str(row.get("tick"))] = leaks_by_tick.get(str(row.get("tick")), 0) + 1
    max_player = max(leaks_by_player.values(), default=0)
    max_week = max(leaks_by_tick.values(), default=0)

    runs = _league_office_runs(cur, season)
    lo_rows = _receipts(runs or [], PLAYER_LOOP)
    lo_mix, lo_counters = {}, 0
    for receipt in lo_rows:
        _count(lo_mix, str(receipt.get("outcome")))
        if isinstance(receipt.get("counter"), dict):
            lo_counters += 1
    if runs is not None:
        sources.append("league_office_runs.summary->'personality' (feature='player_loop', _counter_chooser)")

    leak_count = counts["kinds"].get("LEAK", 0)
    metrics = [
        _metric("decisions", "player loop decisions", counts["decisions"]),
        _metric("kind:CONTRACT", "CONTRACT decisions", counts["kinds"].get("CONTRACT", 0)),
        _metric("kind:LEAK", "LEAK decisions", counts["kinds"].get("LEAK", 0)),
        _metric("kind:INBOX_REPLY", "INBOX_REPLY decisions", counts["kinds"].get("INBOX_REPLY", 0)),
        _metric("action_mix", "chosen action mix", _mix(actions),
                note="ACCEPT / COUNTER_MIN / COUNTER_ASK / COUNTER_HARD / REJECT / LEAK_AND_COUNTER"),
        _metric("accepts_offered", "contract cases where the engine accepted", accepts_offered,
                note=f"of {contracts} CONTRACT decision(s); ACCEPT is an option only when the engine's bar "
                     f"accepts"),
        _metric("accepts_chosen", "contract cases the loop accepted", accepts_chosen),
        _metric("accept_bar_moved", "acceptances outside the engine's bar", outside_bar if contracts else None,
                target="== 0", status=(PASS if outside_bar == 0 else FAIL) if contracts else NOT_MEASURED,
                note="a chosen ACCEPT without an ACCEPT option would mean the loop moved the acceptance bar"
                if contracts else "not measured: the season recorded no CONTRACT decision"),
        _metric("leak_per_player_season", "most leaks by one player", max_player if leak_count else None,
                target=f"<= {LEAK_MAX_PER_PLAYER_SEASON}",
                status=(PASS if max_player <= LEAK_MAX_PER_PLAYER_SEASON else FAIL)
                if leak_count else NOT_MEASURED,
                note="LEAK hard cap per player per season" if leak_count else
                     "not measured: the season recorded no LEAK decision"),
        _metric("leak_per_week", "most leaks in one week", max_week if leak_count else None,
                target=f"<= {LEAK_MAX_PER_WEEK}",
                status=(PASS if max_week <= LEAK_MAX_PER_WEEK else FAIL) if leak_count else NOT_MEASURED,
                note="LEAK hard cap league-wide per week" if leak_count else
                     "not measured: the season recorded no LEAK decision"),
        _metric("public_share", "public decisions", round(counts["visibility"].get("public", 0)
                                                          / counts["decisions"], 4)
                if counts["decisions"] else None, status=REPORT_ONLY if counts["decisions"] else NOT_MEASURED,
                note="shadow leaks are recorded private (nothing is published)"),
        _metric("lo_contract_responses", "league office counter-chooser responses", len(lo_rows),
                note=f"outcome mix {_mix(lo_mix)}; {lo_counters} carried a counter"),
        _decision_band_metric(ctx, "player_loop", "D2", "holdout / leak-rate"),
    ] + _llm_half_metrics(counts)
    reasons = ["the LEAK caps and the unchanged acceptance bar are the D2 option A checks: the external "
               "holdout/leak band is 'not scorable in P5'"]
    if lo_rows:
        reasons.append("the league office receipts record what the loop would have said in shadow and the "
                       "counter it used in active")
    return _section("player_loop", ctx, metrics, sources=sources,
                    incomplete=None if rows else f"no player-loop decisions for season {season}")


# ------------------------------------------------------------------------------------------------- dispatch ---

READERS = {
    "contracts_ambition": read_contracts_ambition,
    "contracts_relationships": read_contracts_relationships,
    "development_learning": read_development_learning,
    "trade_requests": read_trade_requests,
    "retirement": read_retirement,
    "development_opportunity": read_development_opportunity,
    "coach_loop": read_coach_loop,
    "player_loop": read_player_loop,
}
FEATURES = tuple(READERS)


def read(cur, feature, ctx=None):
    """The section for one feature (module docstring). KeyError for an unknown feature; never raises otherwise."""
    reader = READERS[feature]
    ctx = dict(ctx or {})
    try:
        return reader(cur, ctx)
    except Exception as e:      # noqa: BLE001 - a reader never raises out of the report
        return _error_section(feature, ctx, e)
