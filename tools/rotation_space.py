#!/usr/bin/env python3
"""Build the `supersim_fatigue` probe space for the fatigue rotation probe.

Plan: docs/in_progress/FATIGUE_ROTATION_PROBE_PLAN.md §2.1 (the levers and points), §2.2 (the space and how it is
rebuilt), §2.3 (recipe mechanics), §5 U2. The measurement it serves is docs/reference/RB_ROTATION_MEASURE.md §5.

    python3 -m tools.rotation_space [--thr F] [--mrb F] [--out PATH] [--check]

The space is exactly what `engines/tuning/supersim_loop.py` reads (`{"fields": [...], "base_ops": [...]}`):

  fields    the searched lever(s), `HBSubstitutionFatigueThreshold` and/or `MultiplierRb`, each with `start`, `step`,
            `min`, `max`, `vanilla`, `moves` and `why` (the shape of data/tuning/runs/d48-supersim-rb-probe/space.json).
  base_ops  the asset's other 11 Sabos diffs as fixed `ebx-set` ops, plus — on a single-field point — the lever not
            being searched, carried at its running value, so the whole asset is always written (13 ops).

**CLI semantics (one-field and two-field points).** The lever(s) named on the command line are the searched `fields`;
a lever not named rides as a fixed base op at its incumbent value (0.5 / 2.1). With neither flag both levers are
searched. So `--thr 0.4` is a single-field point (12 base ops + 1 field = 13), `--thr 0.4 --mrb 2.3` a two-field one
(11 + 2 = 13), and no flags is the incumbent point (11 + 2). A point is ALWAYS 13 ops (plan §2.2): leaving the second
lever out would revert it to vanilla (0.6 / 1.9).

`--check` proves the space and prints one line — `13 ops, 0 overlap, matches mu_supersim_p4_final` at the incumbent
(the plan's §5 U2 Verify wording); a moved point names the value that moved. With `--check` and no `--out` the line is
the only output.

Sources, all read-only: `data/p4/read22/sb22_supersim_read.json` (the applied pack's Sabos values and vanillas),
`data/mod_builds/mu_supersim_p4_final/recipe.json` (the shipped 13 fatigue ops) and `data/tuning/frozen.json`
(`p4-final`'s 13 fatigue rows). The space is generated, never committed: `data/p4/` is git-ignored (plan survey S6).

Fail-closed (a `Refused`, exit 2, nothing written): the asset is missing from the read or the recipe, the read or the
recipe does not carry exactly the expected 13 diff fields, a base op overlaps a field, a base op equals its vanilla,
the total is not 13 ops, a field value is outside its probe range, or the incumbent values are not 0.5 / 2.1 in any of
the three sources. If the sources disagree, the space is rebuilt from the applied pack by the P4-04 flow (plan §2.2);
this tool never guesses a value.

Offline and read-only: stdlib only, no database, no PC, no network. The default writes nothing; `--out` writes where
the caller names (the plan's own points land in `data/p4/`, which is git-ignored).
"""
import argparse
import json
import os
import sys

# The asset and its one family of Sabos diffs (plan §2.1).
ASSET = "football/attribsys/data/supersim_fatigue/supersim_fatigue/supersim_fatigue"

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
READ = os.path.join(REPO, "data", "p4", "read22", "sb22_supersim_read.json")
RECIPE = os.path.join(REPO, "data", "mod_builds", "mu_supersim_p4_final", "recipe.json")
FROZEN = os.path.join(REPO, "data", "tuning", "frozen.json")

FROZEN_VERSION = "p4-final"
FROZEN_PREFIX = ASSET.rsplit("/", 1)[-1] + "."          # "supersim_fatigue."
OPS = 13                                                # a point is always 13 ops (plan §2.2)

THR = "HBSubstitutionFatigueThreshold"
MRB = "MultiplierRb"

MOVES = "RB2/RB3+ carries"

# The two levers (plan §2.1): probe range and step, the vanilla it is measured against, and why it is a lever
# (RB_ROTATION_MEASURE.md §5 — the only asset family that governs in-sim substitution; neither field was probed).
LEVERS = {
    THR: {
        "step": 0.1, "min": 0.2, "max": 1.0, "vanilla": 0.6,
        "why": "RB_ROTATION_MEASURE.md §5: supersim_fatigue is the only asset family that governs in-sim "
               "substitution, and HBSubstitutionFatigueThreshold (Sabos 0.5, vanilla 0.6) was declared and never "
               "tuned; the direction of the threshold is not established, so both directions are real points and "
               "RB1's normal workload is the invariant",
    },
    MRB: {
        "step": 0.2, "min": 1.5, "max": 3.3, "vanilla": 1.9,
        "why": "RB_ROTATION_MEASURE.md §5: the second untried fatigue field (Sabos 2.1, vanilla 1.9); a ×1.5–3.3 "
               "fatigue rate around the running value targets RB2 (78 vs 93) and RB3+ (14.5 vs 49) carries without "
               "taking carries off a normal RB1 (214.5)",
    },
}

# The asset's other 11 Sabos diffs, fixed (plan §2.2). `Name` is excluded: it is a string and the shipped recipe
# excludes it too (plan survey S7).
BASE_FIELDS = (
    "InsideRunFatigue",
    "MultiplierDefensiveCover",
    "MultiplierDefensiveRush",
    "MultiplierWr",
    "OLSubstitutionFatigueThreshold",
    "PlayRunFatiguePerYard",
    "PlayerTackleFatigue",
    "QBSubstitutionFatigueThreshold",
    "RunBreakTackleFatigue",
    "TESubstitutionFatigueThreshold",
    "WRSubstitutionFatigueThreshold",
)
EXCLUDED = ("Name",)

# The running values, and the one point all three sources must agree on (plan §2.2's fail-closed list).
INCUMBENT = {THR: 0.5, MRB: 2.1}


class Refused(Exception):
    """The space cannot be built from these sources; nothing is emitted."""


# ---------- source loading ----------

def _load_json(path, what):
    try:
        with open(path) as fh:
            return json.load(fh)
    except OSError as exc:
        raise Refused(f"cannot read the {what} at {path}: {exc.strerror or exc}")
    except ValueError as exc:
        raise Refused(f"the {what} at {path} is not JSON: {exc}")


def _number(value, what):
    """A numeric source value (the read gives numbers, frozen.json gives strings), as a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        try:
            return float(value)
        except (TypeError, ValueError):
            raise Refused(f"{what} is not a number: {value!r}")
    return value


def _read_diffs(path):
    """The asset's Sabos diffs from the applied-pack read: field -> {"sabos", "vanilla"}; `Name` excluded."""
    doc = _load_json(path, "applied-pack read")
    assets = doc.get("assets")
    if not isinstance(assets, list):
        raise Refused(f"the applied-pack read at {path} has no assets list")
    entry = next((a for a in assets if isinstance(a, dict) and a.get("asset") == ASSET), None)
    if entry is None:
        raise Refused(f"{ASSET} is missing from the applied-pack read at {path}")
    diffs = entry.get("diffs")
    if not isinstance(diffs, dict):
        raise Refused(f"the read's entry for {ASSET} has no diffs object ({path})")
    out = {}
    for name, pair in diffs.items():
        if name in EXCLUDED:
            continue
        if not isinstance(pair, dict) or "sabos" not in pair or "vanilla" not in pair:
            raise Refused(f"the read's diff {name} of {ASSET} is not a {{sabos, vanilla}} pair ({path})")
        out[name] = {"sabos": _number(pair["sabos"], f"the read's {name} Sabos value"),
                     "vanilla": _number(pair["vanilla"], f"the read's {name} vanilla value")}
    return out


def _recipe_values(path):
    """The asset's ops in the shipped recipe: field -> value. The recipe carries thousands of ops; only ours count."""
    doc = _load_json(path, "shipped recipe")
    ops = doc.get("ops")
    if not isinstance(ops, list):
        raise Refused(f"the shipped recipe at {path} has no ops list")
    out = {}
    for i, op in enumerate(ops):
        if not isinstance(op, dict) or op.get("asset") != ASSET:
            continue
        if op.get("op") != "ebx-set":
            raise Refused(f"the shipped recipe's op {i} for {ASSET} is not an ebx-set: {op!r}")
        field = op.get("path")
        if field in out:
            raise Refused(f"the shipped recipe sets {field} of {ASSET} twice ({path})")
        out[field] = _number(op.get("value"), f"the shipped recipe's {field}")
    if not out:
        raise Refused(f"{ASSET} is missing from the shipped recipe at {path}")
    return out


def _frozen_values(path):
    """`p4-final`'s rows for the asset: field -> value (frozen.json stores them as strings)."""
    doc = _load_json(path, "tuning ledger export")
    rows = doc.get("constants")
    if not isinstance(rows, list):
        raise Refused(f"the tuning ledger export at {path} has no constants list")
    out = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("version") != FROZEN_VERSION:
            continue
        name = row.get("constant_name") or ""
        if not name.startswith(FROZEN_PREFIX):
            continue
        field = name[len(FROZEN_PREFIX):]
        if field in out:
            raise Refused(f"{path} has two {FROZEN_VERSION} rows for {name}")
        out[field] = _number(row.get("value"), f"the {FROZEN_VERSION} row for {name}")
    if not out:
        raise Refused(f"{path} has no {FROZEN_VERSION} {FROZEN_PREFIX[:-1]} rows")
    return out


def _same(a, b):
    """Numeric equality across the three sources (the read says 3, frozen.json says "3")."""
    return a == b


def _expected(fields):
    return f"{len(fields)} field(s) ({', '.join(fields)})"


def load_sources(read=None, recipe=None, frozen=None):
    """Loads and cross-checks the three sources; every disagreement is a `Refused` naming the source.

    Returns {"read": {field: {"sabos", "vanilla"}}, "recipe": {field: value}, "frozen": {field: value}} with the
    asset's 13 scalar fields in the read, and both levers at the incumbent values everywhere."""
    read_path, recipe_path, frozen_path = read or READ, recipe or RECIPE, frozen or FROZEN
    read_diffs = _read_diffs(read_path)
    recipe_values = _recipe_values(recipe_path)
    frozen_values = _frozen_values(frozen_path)
    expected = set(BASE_FIELDS) | set(LEVERS)

    # The read must carry exactly the expected diffs: a 12th base op or a dropped lever is a disagreement, not a
    # smaller space (plan §2.2, survey S7 — a missed base op silently reverts a Sabos diff).
    extra = sorted(set(read_diffs) - expected)
    missing = sorted(expected - set(read_diffs))
    if extra:
        raise Refused(f"the read has {len(extra)} unexpected diff(s) in {ASSET}: {', '.join(extra)} "
                      f"(expected exactly the 13 known fields; {read_path})")
    if missing:
        raise Refused(f"the read is missing {len(missing)} expected diff(s) of {ASSET}: {', '.join(missing)} "
                      f"({read_path})")
    for lever, want in INCUMBENT.items():
        if not _same(read_diffs[lever]["sabos"], want):
            raise Refused(f"the read's incumbent {lever} is {read_diffs[lever]['sabos']}, expected {want} "
                          f"({read_path})")

    # A base op at its vanilla would be no diff at all: the whole-asset rewrite would then revert it.
    for field in BASE_FIELDS:
        if _same(read_diffs[field]["sabos"], read_diffs[field]["vanilla"]):
            raise Refused(f"the base field {field} equals its vanilla value {read_diffs[field]['vanilla']} in the "
                          f"read: there would be nothing to carry ({read_path})")

    # The shipped recipe must carry all 13. Its op set is the read's, which is the cross-check.
    extra = sorted(set(recipe_values) - expected)
    missing = sorted(expected - set(recipe_values))
    if extra:
        raise Refused(f"the shipped recipe has {len(extra)} unexpected op(s) for {ASSET}: {', '.join(extra)} "
                      f"({recipe_path})")
    if missing:
        raise Refused(f"the shipped recipe is missing {len(missing)} op(s) for {ASSET}: {', '.join(missing)} "
                      f"({recipe_path})")
    for lever, want in INCUMBENT.items():
        if not _same(recipe_values[lever], want):
            raise Refused(f"the shipped recipe's incumbent {lever} is {recipe_values[lever]}, expected {want} "
                          f"({recipe_path})")
    for field in BASE_FIELDS:                       # the levers are already pinned in both sources
        if not _same(recipe_values[field], read_diffs[field]["sabos"]):
            raise Refused(f"the read and the shipped recipe disagree on {field}: read {read_diffs[field]['sabos']}, "
                          f"recipe {recipe_values[field]} ({read_path}, {recipe_path})")

    # The freeze must carry the same 13 values (`p4-final` is never edited; a change needs a new version).
    extra = sorted(set(frozen_values) - expected)
    missing = sorted(expected - set(frozen_values))
    if extra:
        raise Refused(f"{frozen_path}'s {FROZEN_VERSION} rows have {len(extra)} unexpected constant(s): "
                      f"{', '.join(FROZEN_PREFIX + f for f in extra)}")
    if missing:
        raise Refused(f"{frozen_path} has no {FROZEN_VERSION} row for "
                      f"{', '.join(FROZEN_PREFIX + f for f in missing)}")
    for lever, want in INCUMBENT.items():
        if not _same(frozen_values[lever], want):
            raise Refused(f"{frozen_path}'s {FROZEN_VERSION} incumbent {lever} is {frozen_values[lever]}, "
                          f"expected {want}")
    for field in sorted(expected):                  # every p4-final row is the read's Sabos value
        if not _same(frozen_values[field], read_diffs[field]["sabos"]):
            raise Refused(f"{frozen_path}'s {FROZEN_VERSION} row for {FROZEN_PREFIX + field} is "
                          f"{frozen_values[field]}, the read says {read_diffs[field]['sabos']}")

    return {"read": read_diffs, "recipe": recipe_values, "frozen": frozen_values}


# ---------- the space ----------

def _point(thr=None, mrb=None):
    """The CLI's two values -> (searched lever names, {lever: start}).

    A lever named on the command line is searched; a lever not named rides as a base op at its incumbent value.
    Neither named: both are searched at the incumbent (the baseline point)."""
    searched, values = [], {}
    for lever, name_value in ((THR, thr), (MRB, mrb)):
        if name_value is None:
            continue
        searched.append(lever)
        values[lever] = name_value
    if not searched:
        searched = list(LEVERS)
    for lever in LEVERS:
        values.setdefault(lever, INCUMBENT[lever])
    return searched, values


def _check_range(lever, value):
    meta = LEVERS[lever]
    if not (meta["min"] <= value <= meta["max"]):
        raise Refused(f"{lever} {value} is outside its probe range {meta['min']}–{meta['max']} (plan §2.1)")


def _assemble(searched, values, src):
    """The space for one point: the searched levers as `fields`, everything else as fixed `base_ops`. Always 13 ops."""
    fields = []
    for lever in LEVERS:
        if lever not in searched:
            continue
        meta = LEVERS[lever]
        _check_range(lever, values[lever])
        fields.append({"asset": ASSET, "path": lever, "start": values[lever], "step": meta["step"],
                       "min": meta["min"], "max": meta["max"], "vanilla": meta["vanilla"],
                       "moves": MOVES, "why": meta["why"]})

    fixed = sorted(set(BASE_FIELDS) | (set(LEVERS) - set(searched)))
    base_ops = [{"op": "ebx-set", "asset": ASSET, "path": field, "value": src["read"][field]["sabos"]}
                for field in fixed]

    overlap = sorted({f["path"] for f in fields} & {op["path"] for op in base_ops})
    if overlap:
        raise Refused(f"a searched field and a base op both write {', '.join(overlap)}")
    for op in base_ops:
        if _same(op["value"], src["read"][op["path"]]["vanilla"]):
            raise Refused(f"the base op {op['path']} equals its vanilla value {op['value']}: carry nothing rather "
                          f"than a revert")
        if op["path"] not in src["recipe"]:
            raise Refused(f"the base op {op['path']} is not in the shipped recipe's {ASSET} ops")
        if not _same(op["value"], src["recipe"][op["path"]]):
            raise Refused(f"the base op {op['path']} is {op['value']}, the shipped recipe has "
                          f"{src['recipe'][op['path']]}")
    total = len(fields) + len(base_ops)
    if total != OPS:
        raise Refused(f"{total} ops, expected {OPS}: {len(base_ops)} base op(s) + {len(fields)} field(s) "
                      f"({_expected(searched)})")
    return {"fields": fields, "base_ops": base_ops}


def build_space(thr=None, mrb=None, *, src=None, read=None, recipe=None, frozen=None):
    """The probe space for a point. Loads and cross-checks the sources unless `src` is given."""
    src = src or load_sources(read=read, recipe=recipe, frozen=frozen)
    searched, values = _point(thr, mrb)
    return _assemble(searched, values, src)


def _ops(space):
    """Every op of a space as (path, value): the base ops first, then the fields (supersim_loop's order)."""
    return ([(op["path"], op["value"]) for op in space["base_ops"]] +
            [(field["path"], field["start"]) for field in space["fields"]])


def check_space(thr=None, mrb=None, *, src=None, read=None, recipe=None, frozen=None):
    """Proves the point's space and returns its one-line verdict; a disagreement is a `Refused`.

    Verified: 13 ops and no overlap in both shapes (two-field and each single-field point), every base op at the
    read's Sabos value and away from vanilla, and the 13 values at the shipped recipe's for the incumbent point."""
    src = src or load_sources(read=read, recipe=recipe, frozen=frozen)
    searched, values = _point(thr, mrb)
    point = _assemble(searched, values, src)

    shapes = {f"two-field ({', '.join(LEVERS)})": _assemble(list(LEVERS), values, src)}
    for lever in LEVERS:
        shapes[f"single-field ({lever})"] = _assemble([lever], values, src)
    for shape, space in shapes.items():
        ops = _ops(space)
        if len(ops) != OPS:
            raise Refused(f"the {shape} shape is {len(ops)} ops, expected {OPS}")
        paths = [path for path, _ in ops]
        if len(set(paths)) != len(paths):
            raise Refused(f"the {shape} shape writes a path twice")
        if {f["path"] for f in space["fields"]} & {op["path"] for op in space["base_ops"]}:
            raise Refused(f"the {shape} shape has a field and a base op on the same path")

    moved = []
    for path, value in _ops(point):
        want = src["recipe"][path]
        if _same(value, want):
            continue
        if path not in LEVERS:
            raise Refused(f"the base op {path} is {value}, the shipped recipe has {want}")
        moved.append(f"{path} {want} -> {value}")
    if not moved:
        return f"{OPS} ops, 0 overlap, matches mu_supersim_p4_final"
    return (f"{OPS} ops, 0 overlap, matches mu_supersim_p4_final on {OPS - len(moved)} of {OPS} values "
            f"({'; '.join(moved)} moved)")


# ---------- CLI ----------

def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="The lever(s) named on the command line are the searched fields; a lever not named rides as a fixed "
               "base op at its incumbent value (0.5 / 2.1). With neither flag both are searched. A point is always "
               "13 ops: --thr 0.4 is 12 base ops + 1 field, --thr 0.4 --mrb 2.3 is 11 + 2.")
    ap.add_argument("--thr", type=float, metavar="F",
                    help=f"{THR} start value (search 0.2–1.0, vanilla 0.6, incumbent 0.5)")
    ap.add_argument("--mrb", type=float, metavar="F",
                    help=f"{MRB} start value (search 1.5–3.3, vanilla 1.9, incumbent 2.1)")
    ap.add_argument("--out", metavar="PATH", help="write the space JSON here (default: print it to stdout)")
    ap.add_argument("--check", action="store_true",
                    help="prove the space (13 ops in both shapes, 0 overlap, base ops at the Sabos values, all 13 "
                         "values matching the shipped recipe at the incumbent) and print one line")
    args = ap.parse_args(argv)

    try:
        src = load_sources()
        space = build_space(args.thr, args.mrb, src=src)
        line = check_space(args.thr, args.mrb, src=src) if args.check else None
        if args.out:
            parent = os.path.dirname(os.path.abspath(args.out))
            os.makedirs(parent, exist_ok=True)
            with open(args.out, "w") as fh:
                json.dump(space, fh, indent=1)
                fh.write("\n")
    except Refused as exc:
        print(f"rotation_space: refused: {exc}", file=sys.stderr)
        return 2

    if line is not None:
        print(line)
    elif not args.out:
        print(json.dumps(space, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
