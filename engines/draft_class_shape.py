"""Rookie-class shape gate (DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.5; PROJECT_SPEC §3.3c).

An imported draft class has a shape: how good each pick band is, how wide that quality spreads, how the
positions sit against each other, how many prospects carry a dev trait, how big they are, and whether each
stored OVR agrees with Madden's own rating weights. `compare(rows)` reports all six gates against the
expected shape held here as data, so one class can be checked as soon as it is imported.

The gate reports; it never corrects (plan D8). A failing gate is JR's signal to re-tune the external class
writer, not a reason for Project Mu to move a rating.

`rows` is a list of plain dicts, so the comparison is pure and testable:

  {"name", "position", "pick", "ovr", "dev_trait", "height", "weight", "age", "ratings"}

`pick` is the overall pick (None, 0 or above 256 = undrafted); `height` is inches and `weight` is pounds;
`ratings` is the save's native rating dict (the same one `ovr_weights` reads). Any field may be missing.

The expected shape is derived from what a pick has been worth in Project Mu's own draft model rather than
copied by hand: the level of each band is the mean of `engines.trade_value.PRIOR_PICK_OVR` interpolated onto
the band's picks (module load time), so a re-fit of the pick curve moves the gate with it. The spread, the
position multipliers and the dev-trait shares are tunable data JR sets; they are the judgement part of the
gate, not a fit.

  python3 -m engines.draft_class_shape            # no CLI: the gate is reached through tools/draft_class_fit
"""
import math
import re
from statistics import mean, pstdev

from engines.trade_value import PRIOR_PICK_OVR

# ---------------------------------------------------------------- expected shape ----
# (label, first overall pick, last overall pick); the last band is everything undrafted. The 256 picks are
# Madden's own draft size (engines.trade_value.DRAFT_PICKS).
BANDS = (
    ("1-8", 1, 8),
    ("9-32", 9, 32),
    ("33-64", 33, 64),
    ("65-128", 65, 128),
    ("129-256", 129, 256),
    ("undrafted", None, None),
)
BAND_LABELS = tuple(label for label, _, _ in BANDS)
DRAFT_PICKS = BANDS[-2][2]                      # 256: the last pick a band covers
# The undrafted band sits below the last drafted pick: the prior curve has no undrafted anchor, so it is the
# weakest drafted slot's expectation less this gap. Tunable with the rest of EXPECTED (JR tunes it).
UNDRAFTED_GAP = 1.0

# Expected spread (population sd of OVR) inside each band. A real class is widest where the board is thinnest:
# the top ten are a handful of known players, the undrafted group a long tail. Tunable (JR tunes them).
BAND_SD = {
    "1-8": 3.2,
    "9-32": 3.6,
    "33-64": 3.8,
    "65-128": 3.9,
    "129-256": 4.0,
    "undrafted": 4.2,
}

# Position-group multipliers on the class level: 1.0 everywhere by default, so the gate asks whether a class's
# positional shape matches the aggregate as it stands. JR tunes them — a real class has its quarterbacks above
# and its running backs below the class mean — and the fit CLI is what shows where a class actually sits.
POSITION_SCALE = {
    "QB": 1.0,
    "RB": 1.0,
    "WR": 1.0,
    "TE": 1.0,
    "OT": 1.0,
    "IOL": 1.0,
    "EDGE": 1.0,
    "DT": 1.0,
    "LB": 1.0,
    "CB": 1.0,
    "S": 1.0,
    "K": 1.0,
    "P": 1.0,
    "LS": 1.0,
}

# Share of the class carrying each dev trait. "Normal" is the remainder, so the four sum to 1.0. Tunable (JR
# tunes them); a class whose Star share is too high inflates the dev premium everywhere (trade_value.DEV_PREMIUM).
DEV_SHARES = {
    "Normal": 0.845,
    "Star": 0.120,
    "Superstar": 0.030,
    "X-Factor": 0.005,
}
DEV_TRAIT_ORDER = ("Normal", "Star", "Superstar", "X-Factor")

# Height (inches) and weight (pounds) per position group: the share of a group's rows inside the band is the
# gate. Tunable ranges, not fitted: they say "this group looks like football players", which is all the gate
# is for.
HEIGHT_BANDS = {
    "QB": (72, 78), "RB": (66, 73), "WR": (67, 76), "TE": (74, 80), "OT": (75, 81), "IOL": (73, 80),
    "EDGE": (73, 80), "DT": (73, 79), "LB": (70, 77), "CB": (68, 75), "S": (69, 76), "K": (68, 76),
    "P": (70, 77), "LS": (72, 78),
}
WEIGHT_BANDS = {
    "QB": (210, 255), "RB": (190, 240), "WR": (165, 230), "TE": (230, 275), "OT": (300, 350), "IOL": (295, 345),
    "EDGE": (235, 290), "DT": (285, 340), "LB": (220, 260), "CB": (175, 210), "S": (190, 225), "K": (165, 215),
    "P": (175, 235), "LS": (220, 265),
}

# Gate tolerances.
LEVEL_TOLERANCE = 1.5           # OVR: a band's mean inside this of the prior's expectation
SPREAD_TOLERANCE = 1.0          # OVR: the class's own sd against the expected sd
POSITION_TOLERANCE = 2.0        # OVR: a group's mean against the class level x its scale (the floor)
POSITION_Z = 2.0                # and the tolerance widens to this many standard errors for a small group, or a
                                # 4-row group fails on sampling noise alone (measured 2026-12-14: a fixture K group
                                # at 71.5 against a 66.9 level, n=4)
DEV_TOLERANCE = {"Normal": 0.05, "Star": 0.04, "Superstar": 0.02, "X-Factor": 0.01}
PHYSICAL_MIN_SHARE = 0.75       # share of a group inside its height / weight band
SELF_CONSISTENCY_TOLERANCE = 1  # OVR between ovr_weights.predict_ovr and the stored OVR
MIN_GROUP_ROWS = 4              # a group smaller than this is reported, never judged


def _prior_at(pick):
    """PRIOR_PICK_OVR linearly interpolated at an overall pick, flat before the first and after the last anchor
    (the same reading `trade_value._steps` takes, without its whole-pick array)."""
    anchors = PRIOR_PICK_OVR
    lo = anchors[0]
    for a in anchors:
        if a[0] <= pick:
            lo = a
        else:
            break
    hi = next((a for a in anchors if a[0] >= pick), anchors[-1])
    t = 0.0 if hi[0] == lo[0] else (pick - lo[0]) / (hi[0] - lo[0])
    return lo[1] + (hi[1] - lo[1]) * t


def _band_level(lo, hi):
    """The expected mean OVR of a band: the mean of the prior's expectation over its picks."""
    return mean(_prior_at(p) for p in range(lo, hi + 1))


def _expected_levels():
    out = {}
    for label, lo, hi in BANDS:
        if lo is None:
            out[label] = round(_prior_at(DRAFT_PICKS) - UNDRAFTED_GAP, 3)
        else:
            out[label] = round(_band_level(lo, hi), 3)
    return out


EXPECTED = {
    "level": _expected_levels(),
    "sd": dict(BAND_SD),
    "position_scale": dict(POSITION_SCALE),
    "dev_shares": dict(DEV_SHARES),
    "height": dict(HEIGHT_BANDS),
    "weight": dict(WEIGHT_BANDS),
}

# Expected composition (§2.5): each position group's share of a draft class, from **real NFL drafts** —
# `data/history/.cache/nflverse_draft_picks.csv`, seasons 2015–2026, shares averaged per class (mean 256.5 picks a
# class), Madden positions mapped onto the project's groups. Madden's own generated class was tried first and is a
# worse reference: it averages 2.1 share points from reality against this class's 1.8 (measured 2026-12-14), and it
# carries 3.1% long snappers against a real 0.4%. `COMPOSITION_TOLERANCE` is an absolute share. Both are judgement
# calls JR tunes; a group the table does not name is reported and never fails.
EXPECTED_COMPOSITION = {
    "WR": 0.128, "IOL": 0.117, "LB": 0.115, "S": 0.109, "DT": 0.097, "CB": 0.094, "RB": 0.084,
    "EDGE": 0.081, "TE": 0.059, "OT": 0.054, "QB": 0.045, "P": 0.008, "K": 0.008, "LS": 0.004,
}
COMPOSITION_TOLERANCE = 0.02

SECTION_NAMES = ("level", "spread", "position", "composition", "dev", "physicals", "self_consistency")


# --------------------------------------------------------------------- rows ----
DEV_ALIASES = {"normal": "Normal", "star": "Star", "superstar": "Superstar", "xfactor": "X-Factor",
               "superstarxfactor": "X-Factor", "collegeimpact": "Star", "collegestar": "Superstar",
               "collegeelite": "X-Factor"}
# Madden's raw front-seven positions (pipeline.load_save.POSITIONS maps them on ingest, so a board row already
# holds the Mu names; this keeps a hand-written --rows file readable).
POSITION_ALIASES = {"LE": "LEDG", "RE": "REDG", "MLB": "MIKE", "LOLB": "SAM", "ROLB": "WILL"}


def dev_trait(value):
    """The row's dev trait on this module's four names, or None when it carries none (blank, Hidden or an
    unknown word). A prospect unlinked to a players row has no trait yet; it is counted unknown, not Normal."""
    key = re.sub(r"[^a-z]", "", str(value or "").lower())
    return DEV_ALIASES.get(key)


def position_group(position):
    """The project's position group for a position (QB, RB, OT, EDGE, K, …), or the position itself when it is
    not one the group map knows."""
    from engines.gm_direction import position_group as group      # lazy: keeps this module's import light
    pos = (position or "").upper()
    return group(POSITION_ALIASES.get(pos, pos)) or pos or "UNKNOWN"


def band_of(pick):
    """The band label for an overall pick; None, 0 and anything past the last pick are undrafted."""
    try:
        p = int(pick)
    except (TypeError, ValueError):
        return "undrafted"
    for label, lo, hi in BANDS:
        if lo is None:
            return label
        if lo <= p <= hi:
            return label
    return "undrafted"


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _entry(gate, n, actual, expected, tolerance, passed, **extra):
    """One gate row: the actual value, the expected value, the tolerance and the verdict, plus its detail."""
    row = {"gate": gate, "n": n, "actual": _round(actual), "expected": _round(expected),
           "tolerance": _round(tolerance), "pass": bool(passed)}
    row.update(extra)
    return row


def _round(value):
    if isinstance(value, float):
        return round(value, 3)
    return value


def _section(entries, skipped=False, **extra):
    out = {"pass": all(e["pass"] for e in entries), "skipped": bool(skipped), "entries": entries}
    out.update(extra)
    return out


# -------------------------------------------------------------------- gates ----
def _records(rows):
    """The rows read into plain records: the fields the gates use, with a band and a group."""
    out = []
    for r in rows or ():
        if not isinstance(r, dict):
            continue
        out.append({
            "name": r.get("name"),
            "position": (r.get("position") or "").upper() or None,
            "group": position_group(r.get("position")),
            "pick": r.get("pick"),
            "band": band_of(r.get("pick")),
            "ovr": _num(r.get("ovr")),
            "dev": dev_trait(r.get("dev_trait")),
            "height": _num(r.get("height")),
            "weight": _num(r.get("weight")),
            "age": _num(r.get("age")),
            "ratings": r.get("ratings") or None,
        })
    return out


def _band_composition(records):
    """{band: share of the class} over the rows that carry an OVR (the shape the class actually has)."""
    rated = [r for r in records if r["ovr"] is not None]
    if not rated:
        return {}
    counts = {}
    for r in rated:
        counts[r["band"]] = counts.get(r["band"], 0) + 1
    return {band: n / len(rated) for band, n in counts.items()}


def _class_expectation(composition):
    """(expected mean OVR, expected sd) of a class with this band composition, from EXPECTED: the within-band
    spread plus the between-band spread. Undrafted rows are the widest part of a class, so a class without them
    is judged on the shape it has."""
    if not composition:
        return None, None
    mu = sum(share * EXPECTED["level"][band] for band, share in composition.items())
    var = sum(share * (EXPECTED["sd"][band] ** 2 + (EXPECTED["level"][band] - mu) ** 2)
              for band, share in composition.items())
    return mu, math.sqrt(var)


def level_gate(records):
    entries = []
    for label, _, _ in BANDS:
        vals = [r["ovr"] for r in records if r["band"] == label and r["ovr"] is not None]
        exp = EXPECTED["level"][label]
        actual = mean(vals) if vals else None
        actual_sd = pstdev(vals) if vals else None
        passed = True if not vals else abs(actual - exp) <= LEVEL_TOLERANCE
        entries.append(_entry(label, len(vals), actual, exp, LEVEL_TOLERANCE, passed,
                              actual_sd=actual_sd, expected_sd=EXPECTED["sd"][label]))
    return _section(entries)


def spread_gate(records):
    vals = [r["ovr"] for r in records if r["ovr"] is not None]
    composition = _band_composition(records)
    mu, exp_sd = _class_expectation(composition)
    actual = pstdev(vals) if len(vals) > 1 else None
    if actual is None or exp_sd is None:
        return _section([_entry("class sd", len(vals), actual, exp_sd, SPREAD_TOLERANCE, True,
                                direction=None)], skipped=True, reason="too few rated rows")
    diff = actual - exp_sd
    direction = "flat" if diff < -SPREAD_TOLERANCE else ("top-heavy" if diff > SPREAD_TOLERANCE else None)
    entry = _entry("class sd", len(vals), actual, exp_sd, SPREAD_TOLERANCE, abs(diff) <= SPREAD_TOLERANCE,
                   direction=direction, expected_mean=mu, composition=composition)
    return _section([entry])


def position_gate(records):
    composition = _band_composition(records)
    mu, _ = _class_expectation(composition)
    by_group = {}
    for r in records:
        if r["ovr"] is None:
            continue
        by_group.setdefault(r["group"], []).append(r["ovr"])
    class_sd = pstdev([r["ovr"] for r in records if r["ovr"] is not None]) if len(records) > 1 else None
    entries = []
    for group in sorted(by_group):
        vals = by_group[group]
        scale = POSITION_SCALE.get(group, 1.0)
        exp = None if mu is None else mu * scale
        actual = mean(vals)
        # A small group is judged against its own sampling error, never a fixed ±2: with n=4 and a class sd of 5
        # the standard error alone is 2.5, so a fixed tolerance fails a healthy class at random.
        tolerance = POSITION_TOLERANCE
        if class_sd and len(vals):
            tolerance = max(POSITION_TOLERANCE, POSITION_Z * class_sd / (len(vals) ** 0.5))
        if len(vals) < MIN_GROUP_ROWS:
            entries.append(_entry(group, len(vals), actual, exp, tolerance, True, scale=scale,
                                  skipped=True, reason=f"fewer than {MIN_GROUP_ROWS} rows"))
            continue
        passed = exp is None or abs(actual - exp) <= tolerance
        entries.append(_entry(group, len(vals), actual, exp, tolerance, passed, scale=scale))
    return _section(entries, class_level=mu, class_sd=class_sd)


def composition_gate(records):
    """Each position group's share of the class against `EXPECTED_COMPOSITION` (§2.5).

    Composition is what accumulates: a class can be level-correct and still shift the league's positional mix
    year after year, which the progression engine's league-shape term answers by damping everyone. A group the
    table does not name is reported (`expected` empty) and never fails; a named group with no rows fails.
    """
    groups = [r["group"] for r in records if r.get("group")]
    n = len(groups)
    if not n:
        return _section([_entry("class size", 0, None, None, None, True)], skipped=True, reason="no rows")
    counts = {}
    for group in groups:
        counts[group] = counts.get(group, 0) + 1
    entries = []
    for group in sorted(set(EXPECTED_COMPOSITION) | set(counts)):
        count = counts.get(group, 0)
        share = count / n
        expected = EXPECTED_COMPOSITION.get(group)
        if expected is None:
            entries.append(_entry(group, count, share, None, None, True, note="no expected share"))
            continue
        passed = abs(share - expected) <= COMPOSITION_TOLERANCE
        entries.append(_entry(group, count, share, expected, COMPOSITION_TOLERANCE, passed))
    return _section(entries, class_size=n)


def dev_gate(records):
    known = [r["dev"] for r in records if r["dev"]]
    unknown = len(records) - len(known)
    counts = {trait: sum(1 for t in known if t == trait) for trait in DEV_TRAIT_ORDER}
    entries = []
    for trait in DEV_TRAIT_ORDER:
        target = DEV_SHARES[trait]
        share = counts[trait] / len(known) if known else None
        passed = True if not known else abs(share - target) <= DEV_TOLERANCE[trait]
        entries.append(_entry(trait, counts[trait], share, target, DEV_TOLERANCE[trait], passed))
    return _section(entries, skipped=not known, unknown=unknown, rated_rows=len(known))


def physicals_gate(records):
    entries = []
    by_group = {}
    for r in records:
        by_group.setdefault(r["group"], []).append(r)
    for group in sorted(by_group):
        group_rows = by_group[group]
        for dimension, bands in (("height", HEIGHT_BANDS), ("weight", WEIGHT_BANDS)):
            band = bands.get(group)
            vals = [r[dimension] for r in group_rows if r[dimension] is not None]
            if band is None or not vals:
                continue
            share = sum(1 for v in vals if band[0] <= v <= band[1]) / len(vals)
            gate = f"{group} {dimension}"
            if len(vals) < MIN_GROUP_ROWS:
                entries.append(_entry(gate, len(vals), share, PHYSICAL_MIN_SHARE, 0.0, True, band=band,
                                      actual_mean=mean(vals), skipped=True,
                                      reason=f"fewer than {MIN_GROUP_ROWS} rows"))
                continue
            entries.append(_entry(gate, len(vals), share, PHYSICAL_MIN_SHARE, 0.0, share >= PHYSICAL_MIN_SHARE,
                                  band=band, actual_mean=mean(vals)))
    return _section(entries)


def _load_default_weights():
    try:
        from engines import ovr_weights
        return ovr_weights.load_weights()
    except Exception:                      # no stored weights in this checkout: self-consistency is skipped
        return None


def self_consistency_gate(records, weights=None):
    """Every rated row whose `ovr_weights.predict_ovr` differs from the stored OVR by more than the tolerance.
    Rows without ratings (a scanned class has none) and positions the weights don't know are skipped and
    counted, never failed."""
    if weights is None:
        weights = _load_default_weights()
    slots = (weights or {}).get("slots") or {}
    from engines.ovr_weights import predict_ovr
    checked = no_ratings = no_position = no_ovr = 0
    deltas = []
    failures = []
    for r in records:
        if not r["ratings"]:
            no_ratings += 1
            continue
        if not r["position"] or r["position"] not in slots:
            no_position += 1
            continue
        if r["ovr"] is None:
            no_ovr += 1
            continue
        predicted, _archetype = predict_ovr(weights, r["position"], r["ratings"])
        delta = abs(predicted - r["ovr"])
        checked += 1
        deltas.append(delta)
        if delta > SELF_CONSISTENCY_TOLERANCE:
            failures.append({"name": r["name"], "position": r["position"], "ovr": r["ovr"],
                             "predicted": predicted, "delta": delta})
    if not weights:
        return _section([_entry("predict_ovr", 0, None, 0, SELF_CONSISTENCY_TOLERANCE, True)], skipped=True,
                        reason="no ovr_weights document", skipped_no_ratings=no_ratings,
                        skipped_no_position=no_position, skipped_no_ovr=no_ovr)
    if not checked:
        return _section([_entry("predict_ovr", 0, None, 0, SELF_CONSISTENCY_TOLERANCE, True)], skipped=True,
                        reason="no row carries ratings", skipped_no_ratings=no_ratings,
                        skipped_no_position=no_position, skipped_no_ovr=no_ovr)
    entry = _entry("predict_ovr", checked, sum(1 for d in deltas if d <= SELF_CONSISTENCY_TOLERANCE) / checked,
                   1.0, 0.0, max(deltas) <= SELF_CONSISTENCY_TOLERANCE, mean_abs_delta=mean(deltas),
                   max_abs_delta=max(deltas),
                   within_tolerance=sum(1 for d in deltas if d <= SELF_CONSISTENCY_TOLERANCE), failures=failures)
    return _section([entry], skipped_no_ratings=no_ratings, skipped_no_position=no_position,
                    skipped_no_ovr=no_ovr)


def compare(rows, weights=None):
    """The six gates of §2.5 over `rows`: {level, spread, position, dev, physicals, self_consistency}. Each
    section is {"pass", "skipped", "entries"}, and each entry carries the actual value, the expected value, the
    tolerance and its own verdict. `weights` is an `ovr_weights` document for self-consistency; left out, the
    stored one is loaded (and the gate is skipped when there is none)."""
    records = _records(rows)
    return {
        "level": level_gate(records),
        "spread": spread_gate(records),
        "position": position_gate(records),
        "composition": composition_gate(records),
        "dev": dev_gate(records),
        "physicals": physicals_gate(records),
        "self_consistency": self_consistency_gate(records, weights),
    }


def verdict(sections):
    """PASS when every section passes (a skipped section passes: it has nothing to judge)."""
    return all(s["pass"] for s in sections.values())
