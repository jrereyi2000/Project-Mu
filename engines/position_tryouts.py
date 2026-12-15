"""Combine position tryouts (docs/done/POSITION_TRYOUTS_PLAN.md §2.1; PROJECT_SPEC §3.3c).

Pure and offline: the rule that finds corners whose measurable profile belongs at safety. A corner is a candidate
when he is outside the class's own corner profile on speed or weight (at or below the 10th percentile speed, or
at/above the 60th percentile weight; `<=` matches the plan's 13 candidates on the real 2027 class, F7) AND his OVR
is below the class's 75th percentile at corner AND both coverage ratings are present and his zone coverage is not
materially worse than his man coverage (`zone >= man - 2`, F14). Thresholds are always read from the rows passed
in, never hardcoded, and `thresholds()` returns the values and the counts they came from.

`rows` are the same dicts `engines.draft_class_shape.compare` takes:

  {"name", "position", "pick", "ovr", "dev_trait", "height", "weight", "age", "ratings"}

A row may also carry `prospect_key`, `pgid` (or `madden_pgid`) and `draft_season`: the candidate carries the first
two through when present, and derives `prospect_key` from `draft_season` when it is given and the key is absent.

`grade_at(weights, position, ratings)` grades a safety at both `SS` and `FS` (the save's slot names; `S` is not a
slot key) and keeps the higher grade; any other position is graded with `ovr_weights.predict_ovr`. It returns None
when the position is not in `weights["slots"]`.

The module imports with no side effects and does no I/O.
"""
import math
from statistics import pstdev

PROFILE = {"speed_floor_pct": 0.10, "weight_floor_pct": 0.60, "ovr_cap_pct": 0.75}
MAX_MOVES = 20

# Family map: only CB -> S ships to start (D1); the shape is here for later families.
FAMILIES = {"cb_s": {"from_position": "CB", "to_position": "S"}}
SAFETY_SLOTS = ("SS", "FS")
ZONE_MAN_SLACK = 2


class CandidateList(list):
    """The candidates list, with how many qualified before the cap (`total`) and how many the cap dropped (`capped`)."""

    def __init__(self, items=(), *, total=None, capped=0, cap=None):
        super().__init__(items)
        self.total = len(self) if total is None else total
        self.capped = capped
        self.cap = cap


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fmt(value):
    if value is None:
        return "-"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def _round(value, digits=4):
    if isinstance(value, float):
        return round(value, digits)
    return value


def _percentile(values, pct):
    """Linear-interpolated percentile (the same reading numpy's default `percentile` gives)."""
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return vals[0]
    k = pct * (len(vals) - 1)
    lo = int(math.floor(k))
    hi = int(math.ceil(k))
    if lo == hi:
        return vals[lo]
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def _speed(row):
    ratings = row.get("ratings")
    if isinstance(ratings, dict) and "Speed" in ratings:
        return _num(ratings.get("Speed"))
    return _num(row.get("speed"))


def _rows_at(rows, position):
    pos = str(position or "").upper()
    return [r for r in (rows or ()) if isinstance(r, dict)
            and str(r.get("position") or "").upper() == pos]


def _thresholds(rows, position="CB"):
    pos = str(position or "").upper()
    pos_rows = _rows_at(rows, pos)
    speeds = [v for r in pos_rows if (v := _speed(r)) is not None]
    weights = [v for r in pos_rows if (v := _num(r.get("weight"))) is not None]
    ovrs = [v for r in pos_rows if (v := _num(r.get("ovr"))) is not None]
    return {
        "position": pos,
        "n": len(pos_rows),
        "n_speed": len(speeds),
        "n_weight": len(weights),
        "n_ovr": len(ovrs),
        "speed_floor": _round(_percentile(speeds, PROFILE["speed_floor_pct"])),
        "weight_floor": _round(_percentile(weights, PROFILE["weight_floor_pct"])),
        "ovr_cap": _round(_percentile(ovrs, PROFILE["ovr_cap_pct"])),
        "percentiles": {
            "speed_floor_pct": PROFILE["speed_floor_pct"],
            "weight_floor_pct": PROFILE["weight_floor_pct"],
            "ovr_cap_pct": PROFILE["ovr_cap_pct"],
        },
    }


def thresholds(rows, position="CB"):
    """The class's own thresholds for a position: 10th-percentile speed floor, 60th-percentile weight floor and
    75th-percentile OVR cap, with the counts they came from."""
    return _thresholds(rows, position)


def _slot_prediction(weights, position, ratings):
    """(grade, archetype) from `predict_ovr` at a single slot, or None when the weights have no usable slot there."""
    slots = (weights or {}).get("slots") or {}
    if position not in slots:
        return None
    archetypes = (weights or {}).get("archetypes") or {}
    if not any(a and a in archetypes for a in (slots.get(position) or ())):
        return None
    from engines.ovr_weights import predict_ovr
    try:
        return predict_ovr(weights, position, ratings or {})
    except (KeyError, ValueError):
        return None


def _slot_grade(weights, position, ratings):
    """`predict_ovr`'s grade at a single slot, or None when the weights have no usable slot there."""
    got = _slot_prediction(weights, position, ratings)
    return got[0] if got is not None else None


def grade_at(weights, position, ratings):
    """The player's grade at `position`: for a safety (`S`) try both `SS` and `FS` and keep the higher; otherwise
    `ovr_weights.predict_ovr`. None when the position is not in the weights document's slots."""
    pos = str(position or "").upper()
    if pos == "S":
        grades = [g for slot in SAFETY_SLOTS if (g := _slot_grade(weights, slot, ratings)) is not None]
        return max(grades) if grades else None
    return _slot_grade(weights, pos, ratings)


def _safety_destination(weights, ratings):
    """(slot, grade, archetype) for the better of SS and FS; (None, None, None) when neither can be graded. Ties keep SS."""
    best_slot, best_grade, best_arch = None, None, None
    for slot in SAFETY_SLOTS:
        got = _slot_prediction(weights, slot, ratings)
        if got is None:
            continue
        grade, arch = got
        if best_grade is None or grade > best_grade:
            best_slot, best_grade, best_arch = slot, grade, arch
    return best_slot, best_grade, best_arch


def _derive_prospect_key(row, position):
    key = row.get("prospect_key")
    if key:
        return key
    season = row.get("draft_season")
    name = row.get("name") or row.get("full_name")
    if season is not None and name:
        from engines.scouting_value import prospect_key
        return prospect_key(season, name, position)
    return None


def _pgid(row):
    if "pgid" in row:
        return row.get("pgid")
    return row.get("madden_pgid")


def candidates(rows, weights, family="cb_s", thresholds=None, max_moves=MAX_MOVES):
    """The tryout candidates for a family, sorted by `ovr_before` ascending and capped at `max_moves`.

    `thresholds` may be a dict from `thresholds(rows, from_position)`; left out, it is computed from `rows`.
    Returns a `CandidateList` (a list subclass) whose `total` is how many qualified and `capped` how many the
    cap dropped.
    """
    spec = FAMILIES.get(family)
    if spec is None:
        raise ValueError(f"unknown tryout family: {family!r}")
    from_position = spec["from_position"]
    to_position = spec["to_position"]
    if thresholds is None:
        thresholds = _thresholds(rows, from_position)
    speed_floor = _num(thresholds.get("speed_floor"))
    weight_floor = _num(thresholds.get("weight_floor"))
    ovr_cap = _num(thresholds.get("ovr_cap"))
    if speed_floor is None or weight_floor is None or ovr_cap is None:
        return CandidateList((), total=0, capped=0, cap=max_moves)

    pos_rows = _rows_at(rows, from_position)
    speed_vals = [v for r in pos_rows if (v := _speed(r)) is not None]
    weight_vals = [v for r in pos_rows if (v := _num(r.get("weight"))) is not None]
    speed_sd = pstdev(speed_vals) if len(speed_vals) > 1 else 0.0
    weight_sd = pstdev(weight_vals) if len(weight_vals) > 1 else 0.0

    found = []
    for row in pos_rows:
        ratings = row.get("ratings")
        if not isinstance(ratings, dict) or not ratings:
            continue
        speed = _speed(row)
        weight = _num(row.get("weight"))
        ovr = _num(row.get("ovr"))
        if speed is None or weight is None or ovr is None:
            continue
        slow = speed <= speed_floor
        heavy = weight >= weight_floor
        if not (slow or heavy):
            continue
        if not (ovr < ovr_cap):
            continue
        zone = _num(ratings.get("ZoneCoverage"))
        man = _num(ratings.get("ManCoverage"))
        if zone is None or man is None:            # both coverage ratings are required (F14)
            continue
        if zone < man - ZONE_MAN_SLACK:
            continue
        if to_position == "S":
            dest, after, arch = _safety_destination(weights, ratings)
        else:
            got = _slot_prediction(weights, to_position, ratings)
            dest, after, arch = (to_position, got[0], got[1]) if got is not None else (None, None, None)
        if dest is None or after is None:
            continue

        parts = []
        score = 0.0
        if slow:
            parts.append(f"speed {_fmt(speed)} at or below {_fmt(speed_floor)} floor")
            score += (speed_floor - speed) / (speed_sd if speed_sd > 0 else 1.0)
        if heavy:
            parts.append(f"weight {_fmt(weight)} at/above {_fmt(weight_floor)} floor")
            score += (weight - weight_floor) / (weight_sd if weight_sd > 0 else 1.0)

        found.append({
            "name": row.get("name") or row.get("full_name"),
            "prospect_key": _derive_prospect_key(row, from_position),
            "pgid": _pgid(row),
            "from_position": from_position,
            "to_position": dest,
            "player_type": arch,
            "ovr_before": ovr,
            "ovr_after": after,
            "reason": "; ".join(parts),
            "score": round(score, 3),
        })

    found.sort(key=lambda c: (c["ovr_before"], c["prospect_key"] or "", c["name"] or "",
                              "" if c["pgid"] is None else str(c["pgid"])))
    total = len(found)
    if max_moves is None:
        kept = found
    else:
        kept = found[:max(0, int(max_moves))]
    return CandidateList(kept, total=total, capped=total - len(kept), cap=max_moves)


def composition_after(rows, moves):
    """The class's position-group shares before and after `moves`, grouped by
    `engines.draft_class_shape.position_group`. Each move matches one row by `prospect_key`, else `pgid`, else
    `name` + `from_position`; rows are not mutated."""
    from engines.draft_class_shape import position_group
    row_list = [r for r in (rows or ()) if isinstance(r, dict)]
    before_positions = [r.get("position") for r in row_list]
    after_positions = list(before_positions)

    by_key, by_pgid, by_name_pos = {}, {}, {}
    for i, r in enumerate(row_list):
        key = r.get("prospect_key")
        if key:
            by_key.setdefault(key, []).append(i)
        pgid = _pgid(r)
        if pgid is not None:
            by_pgid.setdefault(str(pgid), []).append(i)
        name = r.get("name") or r.get("full_name")
        if name:
            by_name_pos.setdefault((name, str(r.get("position") or "").upper()), []).append(i)

    used = set()
    moved = 0
    for move in moves or ():
        if not isinstance(move, dict) or not move.get("to_position"):
            continue
        idx = None
        key = move.get("prospect_key")
        if key:
            idx = next((i for i in by_key.get(key, ()) if i not in used), None)
        if idx is None and move.get("pgid") is not None:
            idx = next((i for i in by_pgid.get(str(move.get("pgid")), ()) if i not in used), None)
        if idx is None:
            name = move.get("name")
            from_pos = str(move.get("from_position") or "").upper()
            idx = next((i for i in by_name_pos.get((name, from_pos), ()) if i not in used), None)
        if idx is None:
            continue
        after_positions[idx] = move["to_position"]
        used.add(idx)
        moved += 1

    n = len(row_list)

    def counts_and_shares(positions):
        counts = {}
        for p in positions:
            group = position_group(p)
            counts[group] = counts.get(group, 0) + 1
        return counts

    before_counts = counts_and_shares(before_positions)
    after_counts = counts_and_shares(after_positions)
    groups = sorted(set(before_counts) | set(after_counts))
    return {
        "class_size": n,
        "moved": moved,
        "before": {g: (before_counts.get(g, 0) / n if n else 0.0) for g in groups},
        "after": {g: (after_counts.get(g, 0) / n if n else 0.0) for g in groups},
        "counts_before": {g: before_counts.get(g, 0) for g in groups},
        "counts_after": {g: after_counts.get(g, 0) for g in groups},
    }
