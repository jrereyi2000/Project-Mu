"""
Read-only feature readers for the owner / scouting-director / media-voter family
(docs/done/P5_FEATURE_REPORTS_PLAN.md §2.2, §5 U6).

  python3 -c "from engines.tuning import feature_readers_owners as R; ..."
  R.read(cur, "owner_patience", ctx)

`engines/tuning/feature_compare.py` (U7) dispatches one switchboard feature at a time through this module, exactly as
`engines/tuning/decision_compare.py` does for the A1-A7 gates: read-only SQL, deterministic extractors, explicit
`PASS` / `FAIL` / `REPORT_ONLY` / `NOT_MEASURED` / `INCOMPLETE` verdicts and zero silent passes.

Shared interface (U4/U5/U7 use the same one):
  READERS                 {feature: reader}; a reader is `(cur, ctx) -> dict`
  read(cur, feature, ctx) READERS[feature](cur, ctx); `KeyError` for a feature this module does not own
  ctx                     {season: int, mode: 'off'|'shadow'|'active', version, shadow_since,
                           targets: dict (data/tuning/feature_targets.json, may be {}),
                           outputs_root: str (sidecar root, default verify_output)}
  section                 {feature, mode, version, shadow_since, status, metrics, reasons, sources}
  metric                  {key, label, value, target, status, note}

Rules this module keeps (plan §2.1 item 1, §5 U6):
  * Only `SELECT`s. No INSERT/UPDATE/DELETE, no COMMIT/ROLLBACK, no file writes (the `personality_owners` sidecar is
    read, never written).
  * No exception escapes `read`: a table that cannot be read becomes an `INCOMPLETE` section naming it. Failures are
    never a pass.
  * A section is `FAIL` when a metric fails a hard invariant, `INCOMPLETE` when required evidence is absent (each
    absence is stated as `not measured: <reason>`), `PASS` when a target/invariant check passed, else `REPORT_ONLY`.
  * D3 (hire quality) and D4 (cash-to-cap) are option A of the plan (§2.4, §8): both are `NOT_MEASURED` with
    `not scorable in P5 (D3)` / `(D4)`, and the counterfactual/style telemetry is still reported beside them.
  * A3 (`coach_changes`) is a league-health gate, never the owner feature measurement: owner_patience says so on its
    own metric note.
"""
from __future__ import annotations

import json
import os

PASS, FAIL = "PASS", "FAIL"
REPORT_ONLY, NOT_MEASURED, INCOMPLETE = "REPORT_ONLY", "NOT_MEASURED", "INCOMPLETE"

D3 = "not scorable in P5 (D3)"
D4 = "not scorable in P5 (D4)"

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_OUTPUTS_ROOT = os.path.join(ROOT, "verify_output")
OWNER_SIDECAR_DIR = "personality_owners"          # engines/coaching_carousel.OWNER_SIDECAR_DIR

FEATURES = ("owner_patience", "owner_hiring", "coaching_tree_hiring", "owner_spending", "owner_meddling",
            "scout_directors", "media_voters")


# ---------------------------------------------------------------------------- small pure helpers
def _json(value):
    """A JSONB column as a dict/list, or None: psycopg returns a parsed value; a text fixture may hand back a string."""
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8", "replace")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return None


def _obj(value):
    """A JSONB column as a dict ({} when it is not an object)."""
    got = _json(value)
    return got if isinstance(got, dict) else {}


def _num(value):
    """A finite number from a target file or a column, else None (bools are not numbers here)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mean(values):
    vals = [v for v in (_num(x) for x in values) if v is not None]
    return round(sum(vals) / len(vals), 3) if vals else None


def _quantiles(values):
    """min / p25 / median / p75 / max with linear interpolation, plus the count. None when there is nothing."""
    vals = sorted(v for v in (_num(x) for x in values) if v is not None)
    if not vals:
        return None

    def q(p):
        if len(vals) == 1:
            return vals[0]
        pos = (len(vals) - 1) * p
        lo = int(pos)
        hi = min(lo + 1, len(vals) - 1)
        return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)

    return {"n": len(vals), "min": round(vals[0], 3), "p25": round(q(0.25), 3), "median": round(q(0.50), 3),
            "p75": round(q(0.75), 3), "max": round(vals[-1], 3)}


def _count_by(items, key):
    out = {}
    for item in items:
        k = key(item) if callable(key) else (item.get(key) if isinstance(item, dict) else None)
        k = k if k is not None else "UNKNOWN"
        out[str(k)] = out.get(str(k), 0) + 1
    return out


def _share(part, whole):
    return round(part / whole, 3) if whole else None


def _metric(key, label, value, target=None, status=REPORT_ONLY, note=None):
    return {"key": key, "label": label, "value": value, "target": target, "status": status, "note": note}


def _section(feature, ctx, metrics=(), reasons=(), missing=(), sources=(), force=None):
    """The plain-dict section U7 wraps into a FeatureSection. `missing` entries become `not measured: <reason>`."""
    metrics = list(metrics)
    missing = [str(m) for m in missing if m]
    if force:
        status = force
    elif any(m["status"] == FAIL for m in metrics):
        status = FAIL
    elif missing:
        status = INCOMPLETE
    elif any(m["status"] == PASS for m in metrics):
        status = PASS
    elif metrics and all(m["status"] == NOT_MEASURED for m in metrics):
        status = INCOMPLETE
        missing = ["every metric is NOT_MEASURED (nothing in this section was checkable)"]
    else:
        status = REPORT_ONLY
    return {"feature": feature, "mode": ctx.get("mode"), "version": ctx.get("version"),
            "shadow_since": ctx.get("shadow_since"), "status": status, "metrics": metrics,
            "reasons": [f"not measured: {m}" for m in missing] + [str(r) for r in reasons if r],
            "sources": list(sources)}


def _cfg(ctx):
    """The caller's ctx normalised (missing keys defaulted, never invented as a pass)."""
    try:
        ctx = dict(ctx or {})
    except Exception:                                               # noqa: BLE001 - a bad ctx is not a crash
        ctx = {}
    season = _num(ctx.get("season"))
    return {"season": int(season) if season is not None else None,
            "mode": ctx.get("mode") or "off",
            "version": ctx.get("version"),
            "shadow_since": ctx.get("shadow_since"),
            "targets": ctx.get("targets") if isinstance(ctx.get("targets"), dict) else {},
            "outputs_root": ctx.get("outputs_root") or DEFAULT_OUTPUTS_ROOT}


def _not_enabled(feature, ctx):
    return _section(feature, ctx, missing=[f"feature mode is {ctx.get('mode')!r} in personality_feature_modes"],
                    sources=["personality_feature_modes"], force=INCOMPLETE)


def _targets_for(ctx, feature):
    got = (ctx.get("targets") or {}).get(feature)
    return got if isinstance(got, dict) else {}


def _bound_metric(key, label, value, ctx, feature, name, note=None):
    """A metric scored against `<name>_max` / `<name>_min` from the targets file; REPORT_ONLY without a target."""
    targets = _targets_for(ctx, feature)
    hi, lo = _num(targets.get(f"{name}_max")), _num(targets.get(f"{name}_min"))
    if value is None:
        return _metric(key, label, None, None, NOT_MEASURED, note or "not measured: no value to score")
    if hi is not None:
        return _metric(key, label, value, {"max": hi}, PASS if value <= hi else FAIL, note)
    if lo is not None:
        return _metric(key, label, value, {"min": lo}, PASS if value >= lo else FAIL, note)
    return _metric(key, label, value, None, REPORT_ONLY, note)


def _not_scorable(key, label, tag, note):
    """D3/D4 option A (plan §2.4, §8): an honest NOT_MEASURED, never a skipped metric."""
    return _metric(key, label, None, None, NOT_MEASURED, note if tag in (note or "") else f"{tag}: {note}")


class _Read:
    """One section's reads. A failed read is recorded and returned as None: the caller states it as missing."""

    def __init__(self):
        self.failed = []

    def q(self, cur, what, sql, params=()):
        try:
            cur.execute(sql, params)
            rows = cur.fetchall()
        except Exception as exc:                                    # noqa: BLE001 - fail soft, never fatal
            self.failed.append(f"could not read {what} ({type(exc).__name__}: {exc})")
            return None
        return list(rows or [])

    def reason(self):
        return list(self.failed)


def read(cur, feature, ctx):
    """Dispatch one feature's read-only extraction. `KeyError` for a feature this module does not own."""
    reader = READERS[feature]
    cfg = _cfg(ctx)
    try:
        if cfg["season"] is None:
            return _section(feature, cfg, missing=[f"ctx carries no season (got {ctx.get('season')!r})"],
                            force=INCOMPLETE)
        return reader(cur, cfg)
    except Exception as exc:                                        # noqa: BLE001 - nothing escapes read
        return _section(feature, cfg, missing=[f"the {feature} reader failed ({type(exc).__name__}: {exc})"],
                        sources=[], force=INCOMPLETE)


# ---------------------------------------------------------------------------- owner_patience
def read_owner_patience(cur, ctx):
    """HC and GM shadow firing flips from the persisted `owner_shadow` receipts, plus head-coach tenure lengths.

    Sources: `coach_hot_seat.inputs->'owner_shadow'` (U2), `gm_team_seasons.hot_seat_inputs->'owner_shadow'` (U2) and
    `coach_tenures`. A3 `coach_changes` is a league-health gate, never this feature's signal (plan §2.2, §2.5).
    """
    feature = "owner_patience"
    if ctx["mode"] == "off":
        return _not_enabled(feature, ctx)
    season = ctx["season"]
    rd = _Read()
    hc = rd.q(cur, "coach_hot_seat",
              "SELECT team_id, coach_id, fired, inputs FROM coach_hot_seat WHERE season = %s", (season,))
    gm = rd.q(cur, "gm_team_seasons",
              "SELECT team_id, hot_seat_inputs FROM gm_team_seasons WHERE season = %s", (season,))
    ten = rd.q(cur, "coach_tenures",
               "SELECT team_id, start_season, end_season FROM coach_tenures WHERE start_season <= %s", (season,))
    sources = ["coach_hot_seat", "gm_team_seasons", "coach_tenures"]
    metrics, reasons, missing = [], [], list(rd.reason())

    hc_flips = hc_marked = 0
    for _team_id, _coach_id, fired, inputs in hc or ():
        shadow = _obj(inputs).get("owner_shadow")
        if not isinstance(shadow, dict):
            continue
        hc_marked += 1
        if bool(fired) != bool(shadow.get("owner_fired")):
            hc_flips += 1
    gm_flips = gm_marked = gm_with_inputs = 0
    for _team_id, inputs in gm or ():
        row = _obj(inputs)
        if row:
            gm_with_inputs += 1
        shadow = row.get("owner_shadow")
        if not isinstance(shadow, dict):
            continue
        gm_marked += 1
        if bool(shadow.get("fired")) != bool(shadow.get("owner_fired")):
            gm_flips += 1

    metrics.append(_metric(
        "teams_evaluated", "Head coaches evaluated", len(hc or ()), None, REPORT_ONLY,
        "coach_hot_seat rows for the season. A3 coach_changes is a league-health gate and never the owner_patience "
        "measurement"))
    metrics.append(_metric(
        "hc_shadow_flips", "HC shadow firing flips", hc_flips, None, REPORT_ONLY,
        "coach_hot_seat rows whose owner terms would have fired (or kept) a different head coach "
        f"(fired != owner_fired); {hc_marked} row(s) carry an owner_shadow receipt"))
    metrics.append(_bound_metric(
        "hc_shadow_flip_rate", "HC shadow firing flip rate", _share(hc_flips, len(hc or ())), ctx, feature,
        "hc_flip_rate", "shadow firing flips / head coaches evaluated"))
    metrics.append(_metric(
        "gm_shadow_flips", "GM shadow firing flips", gm_flips, None, REPORT_ONLY,
        "gm_team_seasons rows whose owner terms would have fired a different GM (fired != owner_fired); "
        f"{gm_marked} row(s) carry an owner_shadow receipt"))
    metrics.append(_bound_metric(
        "gm_shadow_flip_rate", "GM shadow firing flip rate", _share(gm_flips, gm_with_inputs), ctx, feature,
        "gm_flip_rate", "shadow firing flips / gm_team_seasons rows with a hot-seat decision"))
    lengths = []
    for _team_id, start, end in ten or ():
        start = _num(start)
        if start is None:
            continue
        last = _num(end)
        lengths.append(max(1.0, (last if last is not None else float(season)) - start + 1.0))
    metrics.append(_metric(
        "tenure_lengths", "Head-coach tenure lengths (seasons)", _quantiles(lengths), None, REPORT_ONLY,
        "coach_tenures that had started by the season: a closed tenure length is end_season - start_season + 1, an "
        "open one counts to the report season"))

    if hc is not None and not hc:
        missing.append(f"no coach_hot_seat rows for season {season} (the head-coach hot seat has not run)")
    if gm is not None and not gm:
        missing.append(f"no gm_team_seasons rows for season {season} (the GM hot seat has not run)")
    elif gm and not gm_with_inputs:
        missing.append(f"no gm_team_seasons row carries hot_seat_inputs for season {season} "
                       "(the GM hot seat has not decided)")
    if ctx["mode"] == "shadow" and hc and not hc_marked:
        missing.append(f"no coach_hot_seat row carries an owner_shadow receipt for season {season}: the hot seat "
                       "ran with the owner terms off, so there is no counterfactual to read")
    if ctx["mode"] == "shadow" and gm_with_inputs and not gm_marked:
        missing.append(f"no gm_team_seasons hot_seat_inputs carries an owner_shadow receipt for season {season}: "
                       "the GM hot seat ran with the owner terms off, so there is no counterfactual to read")
    if ctx["mode"] == "active":
        reasons.append("active: the owner terms decided the hot seat; there is no counterfactual to diff (owner_shadow "
                       "is a shadow receipt)")
    return _section(feature, ctx, metrics, reasons, missing, sources)


# ---------------------------------------------------------------------------- owner_hiring
def _gm_tier_mix(contracts, sidecar_tiers=None):
    """{tier: count} for the coming season's GM contracts.

    The persisted sidecar's tier wins when it has one (the search knows the tier it hired at). Otherwise the tier
    comes from each annual salary's own band in `staff_contracts_engine.STAFF_SALARY_SCALES['GM']` (ELITE 8-12M,
    STANDARD 4-7.5M, PROMOTION 2-3.5M). A salary of 0 (the fallback hire no candidate accepted) or a salary outside
    every band is UNKNOWN: mapping 0 to the nearest band counted a STANDARD fallback as PROMOTION (audit F7)."""
    if not contracts and not sidecar_tiers:
        return None
    if sidecar_tiers:
        # The persisted hire receipt is authoritative: the search knows the tier it hired at.
        out = {}
        for tier in sidecar_tiers:
            key = str(tier or "UNKNOWN")
            out[key] = out.get(key, 0) + 1
        return out
    try:
        from engines.staff_contracts_engine import STAFF_SALARY_SCALES
        bands = dict(STAFF_SALARY_SCALES.get("GM") or {})
    except Exception:                                               # noqa: BLE001 - a report never fails on an import
        bands = {}
    out = {}
    for _person_id, salary, _signed in contracts or ():
        amount = _num(salary)
        tier = None
        if amount is not None and amount > 0 and bands:
            tier = next((name for name, (lo, hi) in bands.items() if lo <= amount <= hi), None)
        tier = tier or "UNKNOWN"
        out[tier] = out.get(tier, 0) + 1
    return out


def _owner_sidecar(ctx, name):
    """A JSON object from `<outputs_root>/personality_owners/<name>`, or None when it is absent or unreadable."""
    path = os.path.join(ctx.get("outputs_root") or DEFAULT_OUTPUTS_ROOT, OWNER_SIDECAR_DIR, name)
    try:
        with open(path) as fh:
            got = json.load(fh)
    except Exception:                                               # noqa: BLE001 - a report never fails on a file
        return None
    return got if isinstance(got, dict) else None


def read_owner_hiring(cur, ctx):
    """Hires by role and source, retread/first-timer mix, and the `owner_shadow` pick/order flip rate (D3 telemetry).

    Sources: `staff_moves` (HIRED rows: role, source, `inputs->'owner_shadow'`), `gm_profiles` (a GM hire's start
    season). GM tier and the GM search's owner_shadow are not persisted anywhere, stated rather than guessed.
    """
    feature = "owner_hiring"
    if ctx["mode"] == "off":
        return _not_enabled(feature, ctx)
    season = ctx["season"]
    rd = _Read()
    moves = rd.q(cur, "staff_moves",
                 "SELECT team_id, role, action, source, person, inputs FROM staff_moves WHERE season = %s", (season,))
    gms = rd.q(cur, "gm_profiles",
               "SELECT gm_name, team_id, start_season FROM gm_profiles WHERE start_season = %s", (season + 1,))
    contracts = rd.q(cur, "staff_contracts",
                     "SELECT person_id, annual_salary, signed_season FROM staff_contracts "
                     "WHERE person_kind = 'GM' AND signed_season = %s", (season + 1,))
    sources = ["staff_moves", "gm_profiles", "staff_contracts"]
    metrics, reasons, missing = [], [], list(rd.reason())

    rows = [{"team_id": r[0], "role": r[1], "action": r[2], "source": r[3], "person": r[4],
             "inputs": _obj(r[5])} for r in moves or ()]
    hires = [r for r in rows if r["action"] == "HIRED"]
    by_role = _count_by(hires, "role")
    hc = [r for r in hires if r["role"] == "HC"]
    retreads = [r for r in hc if r["source"] == "RETREAD"]
    first_timers = [r for r in hc if r["source"] in ("POACHED", "PROMOTED", "OUTSIDE")]
    hiring_entries, meddling_entries, marked = [], [], 0
    for r in hires:
        found = r["inputs"].get("owner_shadow")
        if not isinstance(found, list) or not found:
            continue
        got = [e for e in found if isinstance(e, dict)]
        if got:
            marked += 1
        for entry in got:
            if entry.get("feature") == "owner_meddling":
                meddling_entries.append(entry)
            else:
                hiring_entries.append(entry)
    # U2's positive marker (audit F4): every entry carries `evaluated`, and `flip` says whether the owner terms
    # would have changed the pick. Legacy entries written before the marker are flips by construction.
    def is_flip(entry):
        return bool(entry.get("flip")) if "flip" in entry else bool(entry.get("owner_pick") or entry.get("what"))
    order_flips = [e for e in hiring_entries if e.get("what") == "opening order" and is_flip(e)]
    pick_flips = [e for e in hiring_entries if e.get("owner_pick") and not e.get("what") and is_flip(e)]
    flips = [e for e in hiring_entries if is_flip(e)]
    evaluated_hires = sum(1 for r in hires if any(
        isinstance(e, dict) and e.get("feature") != "owner_meddling"
        for e in (r["inputs"].get("owner_shadow") or [])))

    sidecar = _owner_sidecar(ctx, f"hiring_{season + 1}.json")
    gm_sidecar = {abbr: rec for abbr, rec in ((sidecar or {}).get("hires") or {}).items()
                  if isinstance(rec, dict) and str(rec.get("role") or "GM").upper() == "GM"}
    gm_evaluated = [rec for rec in gm_sidecar.values() if (rec.get("owner_shadow") or {}).get("evaluated")]
    gm_flips = [rec for rec in gm_evaluated if (rec.get("owner_shadow") or {}).get("flip")]

    metrics.append(_metric("hires", "Hires by role", by_role, None, REPORT_ONLY,
                           f"{len(hires)} HIRED staff_moves row(s) for the season; GM hires are `gm_profiles` rows, "
                           "not staff_moves"))
    metrics.append(_metric("gm_hires", "GM hires starting next season", len(gms or ()), None, REPORT_ONLY,
                           "gm_profiles rows whose tenure starts after the season (the carousel's GM fills)"))
    metrics.append(_metric("retread_share", "Head-coach retread share", _share(len(retreads), len(hc)), None,
                           REPORT_ONLY, "source RETREAD / all head-coach hires (never a hire-quality score, D3)"))
    metrics.append(_metric("first_timer_share", "Head-coach first-timer share", _share(len(first_timers), len(hc)),
                           None, REPORT_ONLY,
                           "source POACHED/PROMOTED/OUTSIDE / all head-coach hires; OUTSIDE is the invented outsider"))
    metrics.append(_metric("owner_shadow_entries", "owner_shadow entries on hires", {
        "evaluated_hires": evaluated_hires, "flips": len(flips), "pick": len(pick_flips),
        "opening_order": len(order_flips), "owner_meddling": len(meddling_entries)}, None,
        REPORT_ONLY, "staff_moves.inputs->'owner_shadow' entries by kind; a hire is evaluated even when the owner "
                     "terms agreed (`flip: false`), so 0 flips is told apart from never ran (audit F4). The meddling "
                     "entries are reported under owner_meddling"))
    metrics.append(_bound_metric(
        "owner_shadow_flip_rate", "Owner shadow hire flip rate", _share(len(flips), len(hires)), ctx, feature,
        "shadow_flip_rate", f"{len(flips)} flip(s) over {len(hires)} hire(s); {marked} hire(s) carry owner_shadow"))
    metrics.append(_metric("gm_tier_mix", "GM tier mix",
                           _gm_tier_mix(contracts, [rec.get("tier") for rec in gm_sidecar.values()]),
                           None, REPORT_ONLY if (contracts or gm_sidecar) else NOT_MEASURED,
                           "the tier of each GM hired for the coming season: gm_rollover's hiring_<season>.json "
                           "sidecar when present, else the filed contract's annual salary in "
                           "staff_contracts_engine.STAFF_SALARY_SCALES['GM'] (a 0 or out-of-band salary is UNKNOWN)"
                           if (contracts or gm_sidecar) else
                           "not measured: no GM staff_contracts row and no hiring_<season>.json sidecar for the "
                           "coming league year"))
    metrics.append(_metric("gm_owner_shadow", "GM search owner_shadow (tier/appeal flip)",
                           {"hires": len(gm_sidecar), "evaluated": len(gm_evaluated), "flips": len(gm_flips)}
                           if gm_evaluated else None, None,
                           REPORT_ONLY if gm_evaluated else NOT_MEASURED,
                           "gm_rollover's hiring_<next season>.json sidecar: every evaluated GM search carries "
                           "{evaluated, flip}, so a season the owner terms agreed with reads 0 flips, not missing"
                           if gm_evaluated else
                           "not measured: no hiring_<season>.json sidecar records an evaluated GM search for the "
                           "coming league year"))
    metrics.append(_not_scorable("hire_quality", "Hire quality", D3,
                                 "nflverse has no GM/OC/DC tenures or hire-quality data; A3 coach_changes stays a "
                                 "league-health gate only"))

    if moves is not None and not rows:
        missing.append(f"no staff_moves rows for season {season} (the hiring cycle has not run)")
    if rows and not hires:
        reasons.append(f"0 HIRED staff_moves rows for season {season}: the cycle ran and made no hire")
    if ctx["mode"] == "shadow" and hires and not hiring_entries:
        missing.append(f"no staff_moves.inputs owner_shadow entry for season {season}: the hiring cycle ran "
                       f"{len(hires)} hire(s) with no owner-term evaluation recorded (audit F4)")
    if ctx["mode"] == "shadow" and (gms or contracts) and not gm_evaluated:
        missing.append(f"no evaluated GM search recorded for season {season + 1} (the hiring_<season>.json sidecar "
                       f"is absent or carries no GM hire's owner_shadow)")
    if ctx["mode"] == "active":
        reasons.append("active: the owner's hiring terms decided the picks; owner_shadow is a shadow receipt")
    return _section(feature, ctx, metrics, reasons, missing, sources)


# ---------------------------------------------------------------------------- coaching_tree_hiring
def _staff_tree_columns(cur):
    """True when the 2027_03_10 explicit staff_moves tree columns are present (fail-soft false)."""
    try:
        cur.execute("SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'staff_moves' AND column_name = ANY(%s)",
                    (["tree_edge", "tree_shadow"],))
        rows = cur.fetchall() or []
        names = {r[0] for r in rows if r and r[0]}
        return {"tree_edge", "tree_shadow"} <= names
    except Exception:                                               # noqa: BLE001 - legacy schema fallback
        return False


def read_coaching_tree_hiring(cur, ctx):
    """Tree-connected hires, mentor-edge breakdown, REHIRED protégés and the `tree_shadow` pick flip rate (D3).

    Sources: the explicit `staff_moves.tree_edge`/`tree_shadow` columns (2027_03_10) with the legacy
    `staff_moves.inputs->'tree_provenance'`/`->'tree_shadow'` keys as fallback, plus the
    `<outputs_root>/personality_owners/tree_<season>.json` sidecar. No provenance and no tree_shadow at all is an
    explicit INCOMPLETE, never a pass (plan §2.2, §4 U6).
    """
    feature = "coaching_tree_hiring"
    if ctx["mode"] == "off":
        return _not_enabled(feature, ctx)
    season = ctx["season"]
    rd = _Read()
    has_columns = _staff_tree_columns(cur)
    if has_columns:
        moves = rd.q(cur, "staff_moves",
                     "SELECT team_id, role, action, source, person, inputs, tree_edge, tree_shadow, mentor_coach, "
                     "mentor_id, edge_kind, tree_bonus FROM staff_moves WHERE season = %s", (season,))
        sources = ["staff_moves (tree_edge/tree_shadow columns; inputs fallback)"]
    else:
        moves = rd.q(cur, "staff_moves",
                     "SELECT team_id, role, action, source, person, inputs FROM staff_moves WHERE season = %s",
                     (season,))
        sources = ["staff_moves"]
    metrics, reasons, missing = [], [], list(rd.reason())

    rows, column_prov, column_shadow, legacy_prov_rows, legacy_shadow_rows = [], 0, 0, 0, 0
    for r in moves or ():
        inputs = _obj(r[5])
        edge_col = _obj(r[6]) if len(r) > 6 else {}
        shadow_col = _obj(r[7]) if len(r) > 7 else {}
        scalar_edge = bool(len(r) > 6 and any(r[i] is not None for i in (8, 9, 10, 11)))
        legacy_edge_raw = inputs.get("tree_provenance")
        legacy_ed = legacy_edge_raw if isinstance(legacy_edge_raw, dict) else None
        if edge_col or scalar_edge:
            prov = dict(edge_col) if edge_col else {}
            if len(r) > 6:
                if r[8] is not None:
                    prov.setdefault("mentor_coach", r[8])
                if r[9] is not None:
                    prov.setdefault("mentor_id", r[9])
                if r[10] is not None:
                    prov.setdefault("edge_kind", r[10])
                if r[11] is not None:
                    prov.setdefault("tree_bonus", _num(r[11]))
            column_prov += 1
        elif legacy_ed:
            prov = dict(legacy_ed)
            legacy_prov_rows += 1
        else:
            prov = None
        legacy_shadow_raw = inputs.get("tree_shadow")
        legacy_sh = legacy_shadow_raw if isinstance(legacy_shadow_raw, dict) else None
        if shadow_col:
            sh = dict(shadow_col)
            column_shadow += 1
        elif legacy_sh:
            sh = dict(legacy_sh)
            legacy_shadow_rows += 1
        else:
            sh = None
        rows.append({"role": r[1], "action": r[2], "source": r[3], "person": r[4], "inputs": inputs,
                     "tree_provenance": prov, "tree_shadow": sh})
    hires = [r for r in rows if r["action"] == "HIRED"]
    provenance = [dict(r["tree_provenance"], role=r["role"], source=r["source"])
                  for r in hires if isinstance(r["tree_provenance"], dict)]
    shadows = []
    for r in hires:
        found = r["tree_shadow"]
        if isinstance(found, dict):
            shadows.append(dict(found, role=r["role"]))
    evaluated = [s for s in shadows if s.get("evaluated", True)]
    tree_flips = [s for s in shadows if s.get("flip", bool(s.get("tree_pick")))]
    sidecar_path = os.path.join(ctx["outputs_root"], OWNER_SIDECAR_DIR, f"tree_{season}.json")
    sidecar = None
    try:
        with open(sidecar_path) as fh:
            sidecar = json.load(fh)
        if not isinstance(sidecar, dict):
            sidecar = None
    except FileNotFoundError:
        sidecar = None
    except Exception as exc:                                        # noqa: BLE001 - a report never fails on a file
        reasons.append(f"personality_owners/tree_{season}.json could not be read ({type(exc).__name__}: {exc})")
        sidecar = None
    if sidecar is not None:
        sources.append(f"personality_owners/tree_{season}.json")

    edges = _count_by(provenance, "edge_kind")
    followed = [p for p in provenance if p.get("followed_from_hc")]
    rehired = [r for r in hires if r["source"] == "REHIRED"]
    metrics.append(_metric("hires", "Hires by role", _count_by(hires, "role"), None, REPORT_ONLY,
                           f"{len(hires)} HIRED staff_moves row(s) for the season"))
    if ctx["mode"] == "shadow":
        metrics.append(_metric("tree_connected_share", "Tree-connected hire share", None, None, NOT_MEASURED,
                               "not measured: tree_provenance is written in active only (this run is shadow); the "
                               "tree_shadow flips below are the shadow evidence"))
    else:
        metrics.append(_metric("tree_connected_share", "Tree-connected hire share",
                               _share(len(provenance), len(hires)), None, REPORT_ONLY,
                               "hires carrying tree_provenance / all hires (HC, OC, DC)"))
    metrics.append(_metric("mentor_edges", "Mentor edges behind hires", edges, None, REPORT_ONLY,
                           "tree_provenance.edge_kind: HC->COORD (a head coach's protégé) or SHARED_STAFF"))
    metrics.append(_metric("rehired_proteges", "REHIRED protégés", {
        "rehired_hires": len(rehired), "followed_from_hc": len(followed)}, None, REPORT_ONLY,
        "REHIRED hires and those whose provenance records followed_from_hc (the new head coach's own protégé)"))
    metrics.append(_metric("tree_bonus_total", "Tree bonus total", round(sum(_num(p.get("tree_bonus")) or 0.0
                                                                       for p in provenance), 4) if provenance
                           else None, None, REPORT_ONLY, "sum of tree_provenance.tree_bonus across hires"))
    metrics.append(_metric("tree_shadow_flips", "tree_shadow pick flips", len(tree_flips), None, REPORT_ONLY,
                           f"hires whose persisted tree_shadow says the tree terms would have picked someone else "
                           f"({len(evaluated)} hire(s) evaluated, so 0 flips is evidence the terms agreed)"))
    metrics.append(_bound_metric(
        "tree_shadow_flip_rate", "tree_shadow pick flip rate", _share(len(tree_flips), len(hires)), ctx, feature,
        "shadow_flip_rate", f"{len(tree_flips)} flip(s) over {len(evaluated)} evaluated hire(s) of {len(hires)}"))
    metrics.append(_metric("tree_storage", "Tree evidence storage", {
        "tree_edge_columns": column_prov, "tree_shadow_columns": column_shadow,
        "legacy_inputs": legacy_prov_rows + legacy_shadow_rows}, None, REPORT_ONLY,
        "rows read from the explicit staff_moves columns vs legacy inputs JSONB (the reader prefers columns)"))
    metrics.append(_metric("tree_sidecar", "tree_<season>.json sidecar",
                           None if sidecar is None else {"tree_connected": sidecar.get("tree_connected"),
                                                         "edge_kinds": sidecar.get("edge_kinds"),
                                                         "tree_bonus_total": sidecar.get("tree_bonus_total")},
                           None, REPORT_ONLY if sidecar is not None else NOT_MEASURED,
                           None if sidecar is not None else
                           f"not measured: no {OWNER_SIDECAR_DIR}/tree_{season}.json under the outputs root"))
    metrics.append(_not_scorable("hire_quality", "Hire quality", D3,
                                 "nflverse has no coaching-tree or hire-quality data; the tree share and flip rate "
                                 "above are review-only telemetry"))

    if moves is not None and not rows:
        missing.append(f"no staff_moves rows for season {season} (the hiring cycle has not run)")
    if not provenance and not shadows:
        missing.append(f"no staff_moves.inputs tree_provenance or tree_shadow (and no tree_edge/tree_shadow "
                       f"columns) for season {season} (U2 persists the first in active and the second in shadow)")
    elif ctx["mode"] == "shadow" and not shadows:
        reasons.append("0 tree_shadow flips recorded: the tree terms would have picked the same candidate everywhere")
    if sidecar is None and (provenance or shadows):
        reasons.append(f"no {OWNER_SIDECAR_DIR}/tree_{season}.json sidecar; the per-hire staff_moves evidence "
                       "is the only evidence")
    return _section(feature, ctx, metrics, reasons, missing, sources)


# ---------------------------------------------------------------------------- owner_spending
def read_owner_spending(cur, ctx):
    """Owner cash utilisation, reserve ratio, facility CapEx by wealth band and the FA bid nudges (D4 telemetry).

    Sources: `owner_cash_ledgers`, `facility_upgrades`, `team_cap_seasons`,
    `league_office_runs.summary->'personality'` (`owner_spending` receipts). Cash-to-cap is D4 option A: NOT_MEASURED.
    """
    feature = "owner_spending"
    if ctx["mode"] == "off":
        return _not_enabled(feature, ctx)
    season = ctx["season"]
    rd = _Read()
    ledgers = rd.q(cur, "owner_cash_ledgers",
                   "SELECT season, team_id, wealth_band, total_cash_budget, staff_payroll, opex_committed, "
                   "capex_spent, dead_buyouts, accumulated_reserve FROM owner_cash_ledgers WHERE season = %s",
                   (season,))
    upgrades = rd.q(cur, "facility_upgrades",
                    "SELECT team_id, season_ordered, category, cost_dollars, target_grade, status "
                    "FROM facility_upgrades WHERE season_ordered = %s", (season,))
    caps = rd.q(cur, "team_cap_seasons",
                "SELECT team_id, cap, adjusted_cap, cap_space, total_spend FROM team_cap_seasons WHERE season = %s",
                (season,))
    runs = rd.q(cur, "league_office_runs", "SELECT summary FROM league_office_runs WHERE season = %s", (season,))
    sources = ["owner_cash_ledgers", "facility_upgrades", "team_cap_seasons", "league_office_runs"]
    metrics, reasons, missing = [], [], list(rd.reason())

    bands, ratios, reserves, insolvent = {}, [], [], []
    for _s, team_id, band, budget, payroll, opex, capex, dead, reserve in ledgers or ():
        budget, buckets = _num(budget), [_num(x) or 0.0 for x in (payroll, opex, capex, dead)]
        bands[team_id] = band
        if budget is None or budget <= 0 or any(v < 0 for v in buckets) or (_num(reserve) or 0) < 0:
            insolvent.append(team_id)
            continue
        ratios.append(sum(buckets) / budget)
        reserves.append((_num(reserve) or 0.0) / budget)
    receipts = _personality_receipts(runs)
    spending = [r for r in receipts if r.get("feature") == "owner_spending"]
    nudged_teams, base_offers, adj_offers, waves, applied_only, errors = set(), 0, 0, 0, 0, []
    for receipt in spending:
        if receipt.get("status") == "error":
            errors.append(receipt)
            continue
        base, adj = receipt.get("baseline"), receipt.get("adjusted")
        if isinstance(base, dict) and isinstance(adj, dict):
            waves += 1
            base_offers += sum(int(v or 0) for v in base.values())
            adj_offers += sum(int(v or 0) for v in adj.values())
            for team in set(base) | set(adj):
                if int(base.get(team) or 0) != int(adj.get(team) or 0):
                    nudged_teams.add(str(team))
        elif isinstance(receipt.get("offers"), dict):
            applied_only += 1                          # active: the receipt carries the applied counts only
            adj_offers += sum(int(v or 0) for v in receipt["offers"].values())

    orders_by_band = {}
    for team_id, _ordered, category, cost, _grade, status in upgrades or ():
        band = bands.get(team_id) or "UNKNOWN"
        entry = orders_by_band.setdefault(band, {"orders": 0, "cost": 0, "categories": {}})
        entry["orders"] += 1
        entry["cost"] += int(_num(cost) or 0)
        entry["categories"][str(category)] = entry["categories"].get(str(category), 0) + 1

    metrics.append(_metric("teams_with_ledger", "Teams with an owner cash ledger", len(ledgers or ()), None,
                           REPORT_ONLY, "owner_cash_ledgers rows for the season (report_card_run.annual files them)"))
    metrics.append(_metric("cash_utilisation", "Cash utilisation", _quantiles(ratios), None, REPORT_ONLY,
                           "(staff_payroll + opex_committed + capex_spent + dead_buyouts) / total_cash_budget per "
                           "team; a ratio above 1 is an overspend out of the reserve, not a failure by itself"))
    metrics.append(_metric("reserve_ratio", "Reserve ratio", _quantiles(reserves), None, REPORT_ONLY,
                           "accumulated_reserve / total_cash_budget per team"))
    metrics.append(_metric("ledger_solvency", "Ledger solvency",
                           {"teams": len(ledgers or ()), "impossible": sorted(insolvent)}, None,
                           FAIL if insolvent else (PASS if ledgers else NOT_MEASURED),
                           f"{len(insolvent)} impossible ledger row(s) (team ids {sorted(insolvent)[:8]}): a negative "
                           "spend bucket, a non-positive cash budget or a negative reserve"
                           if insolvent else "every ledger row has a positive cash budget, non-negative spend "
                                             "buckets and a non-negative reserve"))
    metrics.append(_metric("facility_capex_orders", "Facility CapEx orders by wealth band", orders_by_band, None,
                           REPORT_ONLY, "facility_upgrades ordered this season, grouped by the owner's wealth band "
                           "(AGGRESSIVE/BALANCED/FRUGAL style differentiation is review-only, D4)"))
    metrics.append(_metric("fa_bid_nudges", "owner_spending FA bid nudges",
                           {"waves": waves, "applied_only_waves": applied_only,
                            "teams_nudged": len(nudged_teams), "offers_baseline": base_offers,
                            "offers_adjusted": adj_offers}, None, REPORT_ONLY,
                           "per-wave baseline vs adjusted CPU offer counts from the league-office receipts; an "
                           "active wave carries the applied counts only. teams_nudged is a distinct-team count over "
                           "the season"))
    metrics.append(_metric("cap_context", "Cap space (team_cap_seasons)",
                           {"teams": len(caps or ()),
                            "median_cap_space": (_quantiles([r[3] for r in caps or ()]) or {}).get("median")},
                           None, REPORT_ONLY, "cap context only: cash-to-cap is D4 and not scorable in P5"))
    metrics.append(_metric("receipt_errors", "owner_spending receipt errors", len(errors), None,
                           FAIL if errors else REPORT_ONLY,
                           "league_office_runs receipts with status 'error'" if errors
                           else "no owner_spending receipt failed"))
    metrics.append(_not_scorable("cash_to_cap", "Cash-to-cap", D4,
                                 "NFL clubs publish no off-cap cash budgets, staff payrolls or facility CapEx; "
                                 "ledger solvency and style differentiation are the option A checks"))

    if ledgers is not None and not ledgers:
        missing.append(f"no owner_cash_ledgers rows for season {season} (report_card_run.annual files them at "
                       "FREE_AGENCY wave 1)")
    if runs is not None and not spending:
        # Zero owner_spending receipts is absent feature evidence, not a pass: `ledger_solvency` alone used to
        # make this section PASS while its own reason said the feature was off (audit F3).
        missing.append(f"no owner_spending receipts in league_office_runs.summary->'personality' for season "
                       f"{season} (the league office ran {len(runs)} time(s); the free-agency waves have not run "
                       f"with the feature on)")
    elif runs is None:
        missing.append(f"league_office_runs is not migrated in this database (season {season})")
    for receipt in errors:
        missing.append(f"owner_spending receipt {receipt.get('what')!r} raised "
                       f"{receipt.get('error') or 'an error'}")
    if upgrades is not None and not upgrades:
        reasons.append(f"no facility_upgrades ordered in season {season}")
    return _section(feature, ctx, metrics, reasons, missing, sources)


# ---------------------------------------------------------------------------- owner_meddling
def read_owner_meddling(cur, ctx):
    """Shadow vs active APPROVE/VETO/PUSH counts and the two hard invariants: 0 `owner_decisions` rows in shadow, and
    at most 1 veto per team per season in active.

    Sources: `league_office_runs.summary->'personality'` (`owner_meddling` receipts),
    `staff_moves.inputs->'owner_shadow'` (HC-hire meddling, U2) and `owner_decisions`.
    """
    feature = "owner_meddling"
    if ctx["mode"] == "off":
        return _not_enabled(feature, ctx)
    season = ctx["season"]
    rd = _Read()
    runs = rd.q(cur, "league_office_runs", "SELECT summary FROM league_office_runs WHERE season = %s", (season,))
    moves = rd.q(cur, "staff_moves",
                 "SELECT team_id, role, action, source, person, inputs FROM staff_moves WHERE season = %s", (season,))
    decisions = rd.q(cur, "owner_decisions",
                     "SELECT team_id, move_kind, decision FROM owner_decisions WHERE season = %s", (season,))
    sources = ["league_office_runs", "staff_moves", "owner_decisions"]
    metrics, reasons, missing = [], [], list(rd.reason())

    receipts = _personality_receipts(runs)
    meddling = [r for r in receipts if r.get("feature") == "owner_meddling"]
    errors = [r for r in meddling if r.get("status") == "error"]
    signings, hire_entries = [], []
    for receipt in meddling:
        for entry in receipt.get("decisions") or ():
            if isinstance(entry, dict):
                signings.append(dict(entry, what=receipt.get("what") or "signings", mode=receipt.get("mode")))
    for _team_id, role, action, _source, _person, inputs in moves or ():
        if action != "HIRED":
            continue
        found = _obj(inputs).get("owner_shadow")
        for entry in found or ():
            if isinstance(entry, dict) and entry.get("feature") == "owner_meddling":
                hire_entries.append(dict(entry, role=role))
    rows = [{"team_id": r[0], "move_kind": r[1], "decision": r[2]} for r in decisions or ()]
    vetoes_by_team = _count_by([r for r in rows if r["decision"] == "VETO"], "team_id")
    worst = max(vetoes_by_team.values()) if vetoes_by_team else 0

    counts = {"signings": _count_by(signings, "decision"), "hc_hires": _count_by(hire_entries, "decision")}
    metrics.append(_metric("shadow_vs_active", "Shadow vs active decisions", counts, None, REPORT_ONLY,
                           "APPROVE/VETO/PUSH by source: league-office signings (receipts) and head-coach hires "
                           f"(staff_moves owner_shadow). This run's mode: {ctx['mode']}"))
    metrics.append(_metric("owner_decisions_rows", "owner_decisions rows", {
        "total": len(rows), "by_kind": _count_by(rows, "move_kind"), "by_decision": _count_by(rows, "decision")},
        None, REPORT_ONLY, "rows the active meddling wrote; a shadow run must write none"))
    if ctx["mode"] == "shadow":
        metrics.append(_metric("shadow_writes", "owner_decisions rows in shadow", len(rows),
                               {"max": 0}, PASS if not rows else FAIL,
                               "hard invariant: shadow never burns a veto, so it writes 0 owner_decisions rows"
                               if not rows else "INVARIANT BROKEN: a shadow run wrote owner_decisions rows"))
    else:
        metrics.append(_metric("veto_cap", "Maximum vetoes per team", worst, {"max": 1},
                               PASS if worst <= 1 else FAIL,
                               "hard invariant: at most 1 veto per team per season (owner_policy.VETO_CAP=1); a "
                               "team above it broke the cap"))
    metrics.append(_metric("receipt_errors", "owner_meddling receipt errors", len(errors), None,
                           FAIL if errors else REPORT_ONLY,
                           "league_office_runs receipts with status 'error'" if errors
                           else "no owner_meddling receipt failed"))
    metrics.append(_metric("vetoes_used", "Vetoes by team", vetoes_by_team or {}, None, REPORT_ONLY,
                           "owner_decisions VETO rows per team for the season"))

    if (not meddling and not hire_entries and not rows and runs is not None and moves is not None
            and decisions is not None):
        missing.append(f"no owner_meddling receipts, staff_moves owner_shadow entries or owner_decisions rows for "
                       f"season {season} (no big signing or head-coach hire was reviewed)")
    for receipt in errors:
        missing.append(f"owner_meddling receipt {receipt.get('what')!r} raised {receipt.get('error') or 'an error'}")
    if ctx["mode"] == "shadow" and (signings or hire_entries):
        reasons.append("shadow: the recorded decisions are counterfactual; the hires and signings actually made are "
                       "the baseline's")
    return _section(feature, ctx, metrics, reasons, missing, sources)


# ---------------------------------------------------------------------------- scout_directors
def read_scout_directors(cur, ctx):
    """Counterfactual scouting-director board/report diffs from `scout_director_shadows`, or the active boards.

    The table is written in shadow only (U3). In shadow with no rows the section is an explicit INCOMPLETE naming the
    `staff:scout` lifecycle receipt (§3 risk "Missing staff:scout lifecycle batch"), never a pass.
    """
    feature = "scout_directors"
    if ctx["mode"] == "off":
        return _not_enabled(feature, ctx)
    season = ctx["season"]
    draft_lo, draft_hi = season, season + 1          # the class being scouted in this league season
    rd = _Read()
    shadows = rd.q(cur, "scout_director_shadows",
                   "SELECT draft_season, step, team_id, max_abs_rank_shift, mean_abs_rank_shift, top_32_turnover, "
                   "top_100_turnover, report_grade_shifts, max_abs_bias, mean_abs_bias, lens "
                   "FROM scout_director_shadows WHERE draft_season BETWEEN %s AND %s", (draft_lo, draft_hi))
    runs = rd.q(cur, "scout_runs",
                "SELECT draft_season, step, params FROM scout_runs WHERE draft_season BETWEEN %s AND %s",
                (draft_lo, draft_hi))
    sources = ["scout_director_shadows", "scout_runs"]
    metrics, reasons, missing = [], [], list(rd.reason())

    director_steps, director_modes = 0, {}
    for _draft, _step, params in runs or ():
        got = _obj(params).get("scout_directors")
        if not isinstance(got, dict):
            continue
        mode = str(got.get("mode") or "off")
        director_modes[mode] = director_modes.get(mode, 0) + 1
        if int(_num(got.get("directors")) or 0) > 0:
            director_steps += 1
    rows = list(shadows or ())
    metrics.append(_metric("shadow_rows", "scout_director_shadows rows", len(rows), None, REPORT_ONLY,
                           f"counterfactual per-team, per-step diffs for draft classes {draft_lo}-{draft_hi}"))
    metrics.append(_metric("director_steps", "Scouting steps with directors", {
        "steps": director_steps, "modes": director_modes}, None, REPORT_ONLY,
        "scout_runs.params->'scout_directors' (U3): the steps that created directors"))
    if rows:
        max_shift = [r[3] for r in rows]
        metrics.append(_metric("rank_shift", "Board rank shift", {
            "max": max((_num(v) or 0) for v in max_shift) if max_shift else None,
            "mean_of_max": _mean(max_shift), "mean": _mean([r[4] for r in rows])}, None, REPORT_ONLY,
            "max_abs_rank_shift and mean_abs_rank_shift: how far the director-leaned board moves the neutral one"))
        metrics.append(_metric("turnover", "Board turnover", {
            "top_32_mean": _mean([r[5] for r in rows]), "top_100_mean": _mean([r[6] for r in rows])}, None,
            REPORT_ONLY, "players entering plus leaving the top 32 / top-100 window (a swap counts 2)"))
        moves = [_num(r[7]) for r in rows if _num(r[7]) is not None]
        metrics.append(_metric("report_grade_shifts", "Report grade shifts", {
            "steps_with_reports": len(moves), "total": int(sum(moves)) if moves else 0}, None, REPORT_ONLY,
            "report grades the director bias would have moved (None = the step stored no report edition)"))
        metrics.append(_metric("bias", "Director board bias", {
            "max_abs": max((_num(r[8]) or 0) for r in rows) if rows else None,
            "mean_abs": _mean([_num(r[9]) for r in rows if _num(r[9]) is not None])}, None, REPORT_ONLY,
            "the absolute board bias the counterfactual applied"))
        metrics.append(_metric("by_lens", "Director lenses", _count_by(rows, lambda r: r[10]), None, REPORT_ONLY,
                               "one lens per director voice"))
    else:
        metrics.append(_metric("rank_shift", "Board rank shift", None, None, NOT_MEASURED,
                               "not measured: no scout_director_shadows rows"))
    if ctx["mode"] == "shadow":
        if shadows is not None and not rows:
            missing.append("0 scout_director_shadows rows (check persona_lifecycle_batches staff:scout receipt)")
    else:
        boards = rd.q(cur, "scout_team_boards",
                      "SELECT count(*) FROM scout_team_boards WHERE draft_season = %s", (draft_hi,))
        reports = rd.q(cur, "scout_reports",
                       "SELECT count(*) FROM scout_reports WHERE draft_season = %s AND team_id IS NOT NULL",
                       (draft_hi,))
        sources += ["scout_team_boards", "scout_reports"]
        metrics.append(_metric("active_boards", "Live team boards", {
            "boards": (boards or [[0]])[0][0], "private_reports": (reports or [[0]])[0][0]}, None, REPORT_ONLY,
            "active: the directors lean the live boards and reports; there is no counterfactual diff to read "
            "(scout_director_shadows is written in shadow only)"))
        if boards is not None and not (boards or [[0]])[0][0]:
            missing.append(f"no scout_team_boards rows for draft class {draft_hi}")
    if rows and not director_steps:
        reasons.append("scout_director_shadows rows exist but no scout_runs step recorded directors; the two were "
                       "written by different runs")
    return _section(feature, ctx, metrics, reasons, missing, sources)


# ---------------------------------------------------------------------------- media_voters
def _int_or_round(val):
    if val is None:
        return None
    f = float(val)
    return int(f) if f.is_integer() else round(f, 3)


def _awards_vote_distribution(rows, ballots):
    """Per-AWARDS vote distribution and All-Pro vote spread from `award_ballot_shadows` + `award_ballots`."""
    awards_dist = {}
    unanimous_awards = []
    voters_by_award = {}
    for b in ballots or ():
        if len(b) >= 2 and b[0] is not None and b[1] is not None:
            voters_by_award.setdefault(str(b[0]), set()).add(str(b[1]))
    all_pro_voters = len({v for k, vs in voters_by_award.items() if k.startswith("ALL_PRO:") for v in vs})

    for r in rows:
        if r["scope"] != "AWARDS":
            continue
        pts, votes, tally = r["points"], r["votes"], r["tally"]
        if pts is None and votes is None and not (isinstance(tally, list) and tally):
            continue
        entry = {}
        if pts is not None:
            entry["points"] = _int_or_round(pts)
        if votes is not None:
            entry["votes"] = votes
        if isinstance(tally, list) and tally:
            tally_pts = [_num(t.get("points")) for t in tally
                         if isinstance(t, dict) and _num(t.get("points")) is not None]
            total_pts = sum(tally_pts)
            win_pts = pts if pts is not None else (tally_pts[0] if tally_pts else None)
            if win_pts is not None and total_pts > 0:
                entry["points_share"] = round(win_pts / total_pts, 3)
            if len(tally_pts) >= 2 and win_pts is not None:
                entry["runner_up_margin"] = _int_or_round(win_pts - tally_pts[1])
            fp_votes = [int(_num(t.get("first_place"))) for t in tally
                        if isinstance(t, dict) and _num(t.get("first_place")) is not None]
            total_fp = sum(fp_votes)
            if votes is not None and total_fp > 0:
                entry["first_place_share"] = round(votes / total_fp, 3)
                unanimous_awards.append(votes == total_fp)
        elif votes is not None:
            award_voters = len(voters_by_award.get(str(r["award_key"]), ()))
            if award_voters > 0 and votes <= award_voters:
                entry["first_place_share"] = round(votes / award_voters, 3)
                unanimous_awards.append(votes == award_voters)
        awards_dist[str(r["award_key"])] = entry

    all_pro_votes = [r["votes"] for r in rows if r["scope"] == "ALL_PRO" and r["votes"] is not None]
    out = {}
    if awards_dist:
        out["awards"] = awards_dist
    if unanimous_awards:
        out["unanimous_awards_share"] = _share(sum(1 for u in unanimous_awards if u), len(unanimous_awards))
    if all_pro_votes:
        ap_summary = _quantiles(all_pro_votes)
        if all_pro_voters > 0 and max(all_pro_votes) <= all_pro_voters:
            unam = sum(1 for v in all_pro_votes if v == all_pro_voters)
            ap_summary["unanimous"] = unam
            ap_summary["unanimous_share"] = _share(unam, len(all_pro_votes))
        out["all_pro_votes"] = ap_summary
    return out


def read_media_voters(cur, ctx):
    """Ballot-only shadow consensus from `award_ballot_shadows` (differs vs `awards`) and the ballots cast, or the
    active `awards`/`award_ballots` rows. Shadow with no shadow rows is an explicit INCOMPLETE, never a pass.
    """
    feature = "media_voters"
    if ctx["mode"] == "off":
        return _not_enabled(feature, ctx)
    season = ctx["season"]
    rd = _Read()
    shadows = rd.q(cur, "award_ballot_shadows",
                   "SELECT award_key, scope, winner_id, winner_name, baseline_winner_id, differs, points, votes, "
                   "tally FROM award_ballot_shadows WHERE season = %s", (season,))
    ballots = rd.q(cur, "award_ballots", "SELECT award, voter FROM award_ballots WHERE season = %s", (season,))
    awards = rd.q(cur, "awards", "SELECT award_type, player_name FROM awards WHERE season = %s", (season,))
    sources = ["award_ballot_shadows", "award_ballots", "awards"]
    metrics, reasons, missing = [], [], list(rd.reason())

    rows = [{"award_key": r[0], "scope": r[1], "winner_id": r[2], "winner_name": r[3], "baseline": r[4],
             "differs": r[5], "points": _num(r[6]),
             "votes": int(_num(r[7])) if _num(r[7]) is not None else None,
             "tally": _json(r[8]) if len(r) > 8 else None}
            for r in shadows or ()]
    decided = [r for r in rows if r["differs"] is not None]
    differ = [r for r in decided if r["differs"]]
    major = [r for r in rows if r["scope"] == "AWARDS"]
    detail = {str(r["award_key"]): {"winner": r["winner_name"], "baseline": r["baseline"], "differs": r["differs"]}
              for r in major}
    all_pro = [r for r in rows if r["scope"] == "ALL_PRO"]
    vote_dist = _awards_vote_distribution(rows, ballots)
    metrics.append(_metric("shadow_rows", "award_ballot_shadows rows", len(rows), None, REPORT_ONLY,
                           f"consensus winners the shadow ballot produced for season {season} "
                           f"({len(all_pro)} All-Pro slot(s), {len(major)} award(s))"))
    metrics.append(_metric("ballots", "Ballots cast", len(ballots or ()), None, REPORT_ONLY,
                           "award_ballots rows for the season (one per voter and award/slot)"))
    metrics.append(_bound_metric("differs_share", "Shadow winners differing from awards",
                                 _share(len(differ), len(decided)), ctx, feature, "differs_share",
                                 f"{len(differ)} of {len(decided)} decided row(s) differ; a row with no baseline "
                                 "`awards` winner has differs NULL and is excluded"))
    metrics.append(_metric("rows_without_baseline", "Rows with no awards baseline",
                           len(rows) - len(decided), None, REPORT_ONLY,
                           "differs is NULL when `awards` had no winner for that key"))
    metrics.append(_metric("awards_detail", "Award-by-award shadow winners", detail or None, None,
                           REPORT_ONLY if detail else NOT_MEASURED,
                           None if detail else "not measured: no award_ballot_shadows row with scope AWARDS"))
    metrics.append(_metric("vote_distribution", "Shadow ballot vote distribution", vote_dist or None, None,
                           REPORT_ONLY if vote_dist else NOT_MEASURED,
                           "winner points/first-place votes (plus share and runner-up margin when tally is recorded) "
                           "and All-Pro vote spread" if vote_dist
                           else "not measured: no points or votes recorded in award_ballot_shadows"))
    metrics.append(_metric("awards_rows", "Stored awards rows", len(awards or ()), None, REPORT_ONLY,
                           "the live `awards` table for the season: the baseline the shadow diff is taken against, "
                           "never written by a shadow run"))

    if ctx["mode"] == "shadow":
        if shadows is not None and not rows:
            missing.append(f"0 award_ballot_shadows rows for season {season} (run_ballot_shadow records them at Week "
                           "19 ALL_PRO and Week 22 AWARDS; a season without those postgame ingests has none)")
        elif rows and ballots is not None and not ballots:
            missing.append(f"0 award_ballots rows for season {season} (the shadow winners have no ballots behind them)")
        elif rows and awards and not decided:
            # Rows with an `awards` baseline present yet 0 diffed rows mean the baseline diff failed (audit F3/F5).
            missing.append(f"0 of {len(rows)} award_ballot_shadows row(s) for season {season} carry an `awards` "
                           "baseline, so `differs` is not measurable yet")
    else:
        if awards is not None and not awards:
            missing.append(f"no awards rows for season {season} (the active ballot path stores them)")
        if ballots is not None and not ballots:
            reasons.append(f"no award_ballots rows for season {season} (the active path stores one per voter, or the "
                           "article path decided the winners)")
    if rows and not decided:
        if awards is not None and not awards:
            # M-1096 P5 Q2 (JR, 2026-11-13): in a tuning / --no-articles season `awards` has 0 rows, so
            # winners + ballots without a baseline diff is complete evidence (differs_share stays NOT_MEASURED).
            reasons.append(f"no stored `awards` baseline for season {season} (tuning / no-articles season): "
                           "shadow winners + ballots recorded; differs_share stays NOT_MEASURED (M-1096 P5 Q2)")
        else:
            reasons.append("no shadow winner has an awards baseline, so the diff share is not measurable yet")
    return _section(feature, ctx, metrics, reasons, missing, sources)


READERS = {
    "owner_patience": read_owner_patience,
    "owner_hiring": read_owner_hiring,
    "coaching_tree_hiring": read_coaching_tree_hiring,
    "owner_spending": read_owner_spending,
    "owner_meddling": read_owner_meddling,
    "scout_directors": read_scout_directors,
    "media_voters": read_media_voters,
}


def _personality_receipts(runs):
    """Every receipt in `league_office_runs.summary->'personality'`, across the season's runs."""
    out = []
    for row in runs or ():
        summary = _obj(row[0] if isinstance(row, (tuple, list)) else row)
        report = summary.get("personality")
        if not isinstance(report, dict):
            continue
        for receipt in report.get("receipts") or ():
            if isinstance(receipt, dict):
                out.append(receipt)
    return out


__all__ = ["READERS", "read", "FEATURES", "PASS", "FAIL", "REPORT_ONLY", "NOT_MEASURED", "INCOMPLETE"]
