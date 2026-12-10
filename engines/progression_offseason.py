"""Reconcile full-year calibrated targets with verified in-season permanent awards.

No old progression fit is run here. The caller computes annual targets using
annual_start_ratings overrides and disables legacy dev/breakthrough lotteries.
Form is reset, never converted into permanent growth. This module prepares only.
"""
from __future__ import annotations
import copy
import math
from engines import progression_state as state
from engines import progression_policy as policy
from engines.personality_development import POLICY_SCHEMA


def applied_personality_effects(events):
    """Signed attributed personality effects recorded on APPLIED enabled receipts of one earned season."""
    totals = {}
    for event in events:
        if event.get("status", "APPLIED") != "APPLIED":
            continue
        block = (event.get("metadata") or {}).get(POLICY_SCHEMA) or {}
        if block.get("mode") != "enabled":
            continue
        for rating, value in (block.get("attributed_effect") or {}).items():
            totals[rating] = totals.get(rating, 0.0) + float(value)
    return {k: round(v, 10) for k, v in sorted(totals.items()) if round(v, 10)}


def include_personality_effects(annual_target, effects):
    """The neutral full-year target plus applied personality effects, once (0..99).

    reconcile_annual then subtracts the applied totals (which contain those effects), so the
    year ends at neutral + effect; carry is never added again. No effects -> target unchanged.
    """
    if not effects:
        return annual_target
    unknown = set(effects) - set(annual_target)
    if unknown:
        raise state.ProgressionStateError(f"personality effects name unknown ratings {sorted(unknown)}")
    return {k: max(0.0, min(99.0, float(v) + effects.get(k, 0.0))) if k in effects else v
            for k, v in annual_target.items()}


def reconcile_annual(base_start, current_base, annual_target, applied, carry):
    """Full-year absolute targets less earned permanent awards, per rating.

    Fractional in-season carry is part of the full-year entitlement, not an extra
    award on top. A reduced positive entitlement never claws back prior growth.
    An explicitly negative annual target can still reconcile aging/injury loss.
    """
    start, current = state._ratings(base_start), state._ratings(current_base)
    target = state._numbers(annual_target, "annual_target")
    spent = state._numbers(applied, "applied")
    state._numbers(carry, "carry")  # validate, but do not pay it a second time
    if start.keys() != current.keys() or start.keys() != target.keys():
        raise state.ProgressionStateError("annual start/current/target rating fields must match")
    if any(not 0 <= v <= 99 for v in target.values()):
        raise state.ProgressionStateError("annual targets must be in 0..99")
    if any(k not in start for k in spent):
        raise state.ProgressionStateError("applied annual accounting contains unknown rating")
    entitlement = {k: target[k] - start[k] for k in start}
    remaining = state.annual_remainder(entitlement, spent)
    candidate, deltas, fractions = {}, {}, {}
    for rating, current_value in current.items():
        residual = remaining[rating]
        # Avoid revoking already recognized development merely because a later
        # estimate shrank. Actual decline has an explicitly negative annual target.
        if entitlement[rating] >= 0:
            residual = max(0.0, residual)
        else:
            residual = min(0.0, residual)
        whole = math.trunc(residual)
        candidate[rating] = max(0, min(99, current_value + whole))
        actual = candidate[rating] - current_value
        if actual:
            deltas[rating] = actual
        fractions[rating] = round(residual - whole, 10) if actual == whole else 0.0
    return {"candidate_base": candidate, "annual_deltas": deltas,
            "fractions": fractions, "annual_entitlement": entitlement}


def annual_start_ratings(cur, player_id, earned_season):
    """Recover immutable start from earliest applied checkpoint, else explicit bootstrap state."""
    events = state.load_events(cur, player_id, earned_season)
    for event in events:
        start = event["metadata"].get("annual_start")
        if start is not None:
            return state._ratings(start)
    current = state.load_state(cur, player_id)
    if current is None:
        raise state.ProgressionStateError("explicit neutral bootstrap required")
    if current["application_season"] > earned_season:
        raise state.ProgressionStateError("year-start ratings unavailable after rollover")
    return dict(current["base_ratings"])


def prepare_catch_up(cur, rows, *, application_season, source_fingerprint, rules_version,
                     pgid_by_player=None, week=24, config=None, replace_prepared=False):
    """Prepare zero-development catch-up receipts for in-save states 2 or more seasons behind.

    `prepare_offseason` can only reconcile a state whose application season is `application_season - 1`; a
    straggler further behind had no route forward, so it refused every weekly plan for the whole league once
    he was in the save (M-4344 NEW-1, player 1628). This receipt closes that gap without inventing
    development: the save is the authority (each target is the save's own rating, so the write is a no-op) and
    the receipt only moves his application season to `application_season`, marked `aligned: true` and
    `catch_up_from: <the season he was stuck at>`. Each row needs player_id, target_ratings, target_band,
    position and catch_up_from; the caller selects only players this save carries and has ratings for.
    """
    events = []
    with state._savepoint(cur):
        for row in rows:
            pid = row["player_id"]
            ordinal = f"catch-up:{int(row['catch_up_from'])}"
            existing = next((e for e in state.load_events(cur, pid, application_season, status=None)
                             if e["kind"] == "OFFSEASON" and e["ordinal"] == ordinal
                             and e["rules_version"] == rules_version), None)
            if existing:
                if existing["status"] == "APPLIED":
                    replay_state = state.load_state(cur, pid)
                    if (replay_state is None or replay_state["revision"] != existing["base_revision"] + 1
                            or replay_state["application_season"] != existing["application_season"]):
                        raise state.ProgressionStateError("historical catch-up replay cannot overwrite newer state")
                if existing["status"] != "APPLIED":
                    replay_state = state.load_state(cur, pid)
                    if replay_state is None or replay_state["revision"] != existing["base_revision"]:
                        raise state.ProgressionStateError("pending catch-up has a stale authoritative revision")
                    if existing["source_fingerprint"] != source_fingerprint:
                        if not replace_prepared:
                            raise state.ProgressionStateError("pending catch-up has a different source")
                        cur.execute("DELETE FROM progression_evidence_consumption WHERE event_id=%s",
                                    (existing["event_id"],))
                        cur.execute("DELETE FROM progression_events WHERE event_id=%s", (existing["event_id"],))
                        existing = None
                if existing is not None:
                    events.append(existing)
                    continue
            current = state.load_state(cur, pid)
            if current is None:
                raise state.ProgressionStateError("explicit neutral bootstrap required")
            if current["application_season"] >= application_season:
                raise state.ProgressionStateError(
                    f"player {pid}: a catch-up receipt only moves a state forward (his state is at "
                    f"{current['application_season']}, and this pass applies {application_season})")
            target = row.get("target_ratings")
            if not target:
                raise state.ProgressionStateError(f"player {pid}: catch-up target ratings missing")
            band = copy.deepcopy(row.get("target_band", current["band"]))
            pgid = (pgid_by_player or {}).get(pid, row.get("pgid"))
            if pgid is None:
                raise state.ProgressionStateError(f"player {pid}: save pgid missing")
            metadata = {"week": week, "application_week": 0, "pgid": pgid, "position": row.get("position"),
                        "form": 0.0, "fractions": {}, "annual_start": target, "annual_entitlement": {},
                        "annual_target": target, "decisions": [], "desired_label": policy.summarize_band(band, config),
                        "actual_dev_write": None, "aligned": True, "catch_up_from": int(row["catch_up_from"])}
            metadata["report_context"] = state.capture_report_context(
                cur, current, position=row.get("position"), actual_dev_before=row.get("actual_dev_before"))
            events.append(state.prepare_event(
                cur, player_id=pid, earned_season=application_season,
                application_season=application_season, kind="OFFSEASON", ordinal=ordinal,
                rules_version=rules_version, source_fingerprint=source_fingerprint,
                base_revision=current["revision"], candidate_base=target, candidate_band=band, overlay={},
                annual_deltas={}, evidence_ids=(), evidence_purpose="offseason-catch-up", metadata=metadata))
    return events


def prepare_offseason(cur, rows, *, earned_season, application_season, source_fingerprint,
                      rules_version, pgid_by_player=None, week=24, config=None, replace_prepared=False):
    """Prepare full-year remainder events; caller supplies targets calculated from year start.

    Each row needs player_id and absolute target_ratings; optional band changes are
    accepted only as explicit target_band, never reconstructed from legacy dev labels.
    Existing applied final events are returned unchanged for safe replay handling.
    """
    if application_season <= earned_season:
        raise state.ProgressionStateError("offseason must apply after the earned season")
    events = []
    with state._savepoint(cur):
        for row in rows:
            pid = row["player_id"]
            existing = next((e for e in state.load_events(cur, pid, earned_season, status=None)
                             if e["kind"] == "OFFSEASON" and e["ordinal"] == "final"
                             and e["rules_version"] == rules_version), None)
            if existing:
                if existing["status"] == "APPLIED":
                    replay_state = state.load_state(cur, pid)
                    if (replay_state is None or replay_state["revision"] != existing["base_revision"] + 1
                            or replay_state["application_season"] != existing["application_season"]):
                        raise state.ProgressionStateError("historical offseason replay cannot overwrite newer state")
                if existing["status"] != "APPLIED":
                    replay_state = state.load_state(cur, pid)
                    if replay_state is None or replay_state["revision"] != existing["base_revision"]:
                        raise state.ProgressionStateError("pending offseason has a stale authoritative revision")
                    if existing["source_fingerprint"] != source_fingerprint:
                        if not replace_prepared:
                            raise state.ProgressionStateError("pending offseason has a different source")
                        cur.execute("DELETE FROM progression_evidence_consumption WHERE event_id=%s",
                                    (existing["event_id"],))
                        cur.execute("DELETE FROM progression_events WHERE event_id=%s", (existing["event_id"],))
                        existing = None
                if existing is not None:
                    events.append(existing)
                    continue
            current = state.load_state(cur, pid)
            if current is None:
                raise state.ProgressionStateError("explicit neutral bootstrap required")
            if current["application_season"] != earned_season:
                raise state.ProgressionStateError(
                    f"player {pid}: offseason earned season must match authoritative state (his state is reconciled "
                    f"at {current['application_season']}, and this offseason earns {earned_season}; "
                    f"python3 -m tools.progression_state_check lists every player behind)")
            target = row.get("target_ratings")
            if not target:
                raise state.ProgressionStateError(f"player {pid}: authoritative annual target missing")
            prior = state.load_events(cur, pid, earned_season)
            latest = max(prior, key=lambda e: e["base_revision"], default=None)
            carry = latest["metadata"].get("fractions", {}) if latest else {}
            start = annual_start_ratings(cur, pid, earned_season)
            effects = applied_personality_effects(prior)
            neutral_target = target
            target = include_personality_effects(target, effects)
            reconciled = reconcile_annual(start, current["base_ratings"], target,
                                         state.load_annual_applied(cur, pid, earned_season), carry)
            band = copy.deepcopy(row.get("target_band", current["band"]))
            desired = policy.summarize_band(band, config)
            pgid = (pgid_by_player or {}).get(pid, row.get("pgid"))
            if pgid is None:
                raise state.ProgressionStateError(f"player {pid}: save pgid missing")
            metadata = {"week": week, "application_week": 0, "pgid": pgid, "position": row.get("position"),
                        "form": 0.0, "fractions": reconciled["fractions"], "annual_start": start,
                        "annual_entitlement": reconciled["annual_entitlement"],
                        "annual_target": target, "decisions": [], "desired_label": desired,
                        "actual_dev_write": None}
            if row.get("aligned"):
                # A zero-development alignment: the receipt only moves his authoritative season forward (M-4306 F2).
                metadata["aligned"] = True
            if effects:
                metadata[POLICY_SCHEMA] = {"annual_effect_included": effects,
                                           "neutral_annual_target": neutral_target}
            metadata["report_context"] = state.capture_report_context(
                cur, current, position=row.get("position"), actual_dev_before=row.get("actual_dev_before"))
            # Full calibrated results remain private receipt metadata. The root
            # coordinator persists legacy annual/C2 state only after verified ack.
            # Pure reconciliation callers may provide minimal rows instead.
            if "checkpoint" in row or "durability" in row or "mileage" in row:
                metadata["annual_result"] = copy.deepcopy(row)
            events.append(state.prepare_event(
                cur, player_id=pid, earned_season=earned_season, application_season=application_season,
                kind="OFFSEASON", ordinal="final", rules_version=rules_version,
                source_fingerprint=source_fingerprint, base_revision=current["revision"],
                candidate_base=reconciled["candidate_base"], candidate_band=band, overlay={},
                annual_deltas=reconciled["annual_deltas"], evidence_ids=(),
                evidence_purpose="offseason-reconciliation", metadata=metadata))
    return events
