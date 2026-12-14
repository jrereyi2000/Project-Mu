"""Tests for tools/rotation_space.py (FATIGUE_ROTATION_PROBE_PLAN §4, unit U2).

Every test works on small synthetic read/recipe/frozen JSONs (the real files are only read, in the last test, when
they exist) so nothing writes into data/ and nothing touches the database or the PC. The synthetic values are the
plan's own §2.2 table and `data/p4/read22/sb22_supersim_read.json`'s Sabos values, written out here so the expected
numbers are visible in the test rather than read back from the thing under test.
"""
import copy
import json
import os

import pytest

from tools import rotation_space as rs

THR, MRB = rs.THR, rs.MRB

# Sabos value and vanilla for the asset's 13 scalar diffs (plan §2.1, §2.2; read22's `diffs`).
SABOS = {
    THR: (0.5, 0.6),
    MRB: (2.1, 1.9),
    "InsideRunFatigue": (0.05, 0.06),
    "MultiplierDefensiveCover": (3, 1),
    "MultiplierDefensiveRush": (3.3, 2),
    "MultiplierWr": (1, 1.1),
    "OLSubstitutionFatigueThreshold": (1, 0.6),
    "PlayRunFatiguePerYard": (0.0022, 0.003),
    "PlayerTackleFatigue": (0.05, 0.01),
    "QBSubstitutionFatigueThreshold": (1, 0.6),
    "RunBreakTackleFatigue": (0.04, 0.055),
    "TESubstitutionFatigueThreshold": (0.04, 0.6),
    "WRSubstitutionFatigueThreshold": (0.2, 0.6),
}
# The asset's 14th diff is a case-only `Name` string; it is never a base op (the shipped recipe excludes it too).
NAME_DIFF = {"sabos": "Football/Attribsys/data/supersim_fatigue/supersim_fatigue/supersim_fatigue",
             "vanilla": "football/Attribsys/data/supersim_fatigue/supersim_fatigue/supersim_fatigue"}
OTHER_ASSET = "football/attribsys/data/supersim_run_play/supersim_run_play/supersim_run_play"


def read_doc(sabos=None):
    """An applied-pack read with this one asset plus a decoy asset, like data/p4/read22."""
    values = SABOS if sabos is None else sabos
    diffs = {field: {"sabos": pair[0], "vanilla": pair[1]} for field, pair in values.items()}
    diffs["Name"] = dict(NAME_DIFF)
    return {"run_dir": "/tmp/read", "summary": {"assets": 2},
            "assets": [{"asset": OTHER_ASSET, "diffs": {"decoy": {"sabos": 1, "vanilla": 2}}},
                       {"asset": rs.ASSET, "field_count": 49, "diff_count": len(diffs), "diffs": diffs}]}


def recipe_doc(values=None):
    """The shipped recipe shape: many assets' ops, this asset's 13, no `Name`."""
    sabos = {field: SABOS[field][0] for field in SABOS}
    if values is not None:
        sabos.update(values)
    ops = [{"op": "ebx-set", "asset": OTHER_ASSET, "path": "decoy", "value": 1}]
    ops += [{"op": "ebx-set", "asset": rs.ASSET, "path": field, "value": value} for field, value in sabos.items()]
    return {"slug": "mu_supersim_p4_final", "title": "Mu Supersim P4 Final", "author": "JR (Project Mu)",
            "version": "p4-final", "category": "Gameplay", "route": "harness", "description": "x", "ops": ops}


def frozen_doc(values=None):
    """`frozen.json`'s p4-final rows for the asset, values as strings (the export's own shape)."""
    sabos = {field: SABOS[field][0] for field in SABOS}
    if values is not None:
        sabos.update(values)
    constants = [{"constant_name": f"supersim_fatigue.{field}", "value": str(value), "value_type": "float",
                  "unit": None, "version": "p4-final", "season": 2026, "scope": "supersim",
                  "report_path": "docs/reference/P4_06_SUPERSIM_TUNE.md", "run_label": "mu-base-verify",
                  "set_by": "builder-162", "note": "base_op"} for field, value in sabos.items()]
    constants.append({"constant_name": "supersim_pass_play.throwto_weight_playbook_odds", "value": "40",
                      "value_type": "int", "version": "p4-final"})
    constants.append({"constant_name": f"supersim_fatigue.{THR}", "value": "0.4", "value_type": "float",
                      "version": "p4-01"})                      # another version is not p4-final's business
    return {"schema": "mu-tuning-ledger-v1", "constant_count": len(constants),
            "constants": constants, "freezes": [{"version": "p4-final", "frozen_by": "JR"}]}


@pytest.fixture
def sources(tmp_path, monkeypatch):
    """Writes synthetic sources and points the module's three paths at them; returns a writer for mutations."""
    state = {"read": read_doc(), "recipe": recipe_doc(), "frozen": frozen_doc()}

    def write(read=None, recipe=None, frozen=None):
        for key, doc in (("read", read), ("recipe", recipe), ("frozen", frozen)):
            if doc is not None:
                state[key] = doc
        paths = {}
        for key, name, attr in (("read", "read.json", "READ"), ("recipe", "recipe.json", "RECIPE"),
                                ("frozen", "frozen.json", "FROZEN")):
            paths[key] = tmp_path / name
            paths[key].write_text(json.dumps(state[key]))
            monkeypatch.setattr(rs, attr, str(paths[key]))
        return paths

    return write


def paths_of(space):
    return [op["path"] for op in space["base_ops"]] + [field["path"] for field in space["fields"]]


def values_of(space):
    return {op["path"]: op["value"] for op in space["base_ops"]} | \
           {field["path"]: field["start"] for field in space["fields"]}


# ---------- the two shapes, both 13 ops ----------

def test_default_point_is_eleven_base_ops_and_two_fields(sources):
    sources()
    space = rs.build_space()
    assert [field["path"] for field in space["fields"]] == [THR, MRB]
    assert [field["start"] for field in space["fields"]] == [0.5, 2.1]
    assert len(space["base_ops"]) == 11
    assert len(paths_of(space)) == 13


@pytest.mark.parametrize("kwargs, searched, unsearched", [
    ({"thr": 0.4}, THR, MRB),
    ({"mrb": 1.9}, MRB, THR),
])
def test_single_field_point_carries_the_other_lever_at_its_running_value(sources, kwargs, searched, unsearched):
    sources()
    space = rs.build_space(**kwargs)
    assert [field["path"] for field in space["fields"]] == [searched]
    assert len(space["base_ops"]) == 12
    assert len(paths_of(space)) == 13
    carried = {op["path"]: op["value"] for op in space["base_ops"]}
    assert carried[unsearched] == rs.INCUMBENT[unsearched]
    assert values_of(space)[searched] == list(kwargs.values())[0]


def test_no_overlap_and_thirteen_ops_in_every_shape(sources):
    sources()
    shapes = [rs.build_space(), rs.build_space(thr=0.4), rs.build_space(mrb=1.9),
              rs.build_space(thr=0.4, mrb=2.3)]
    for space in shapes:
        paths = paths_of(space)
        assert len(paths) == 13
        assert len(set(paths)) == 13, paths
        assert {f["path"] for f in space["fields"]}.isdisjoint({op["path"] for op in space["base_ops"]})


def test_ops_are_ebx_sets_of_this_one_asset(sources):
    sources()
    space = rs.build_space()
    for op in space["base_ops"]:
        assert op == {"op": "ebx-set", "asset": rs.ASSET, "path": op["path"], "value": op["value"]}
    for field in space["fields"]:
        assert field["asset"] == rs.ASSET
        assert set(field) == {"asset", "path", "start", "step", "min", "max", "vanilla", "moves", "why"}
        assert field["moves"] == "RB2/RB3+ carries"
        assert "RB_ROTATION_MEASURE.md §5" in field["why"]


# ---------- the base ops are the shipped recipe minus the searched fields ----------

def test_base_ops_are_the_recipe_minus_the_searched_fields(sources):
    sources()
    recipe = {op["path"]: op["value"] for op in recipe_doc()["ops"] if op["asset"] == rs.ASSET}
    assert len(recipe) == 13 and "Name" not in recipe

    space = rs.build_space()
    base = {op["path"]: op["value"] for op in space["base_ops"]}
    assert base == {field: value for field, value in recipe.items() if field not in (THR, MRB)}

    single = rs.build_space(thr=0.4)
    base = {op["path"]: op["value"] for op in single["base_ops"]}
    assert base == {field: value for field, value in recipe.items() if field != THR}
    assert base[MRB] == 2.1


def test_base_ops_are_the_read_value_and_differ_from_vanilla(sources):
    sources()
    space = rs.build_space()
    for op in space["base_ops"]:
        sabos, vanilla = SABOS[op["path"]]
        assert op["value"] == sabos
        assert op["value"] != vanilla
    assert "Name" not in paths_of(space)


def test_single_field_base_ops_are_the_read_value_and_differ_from_vanilla(sources):
    sources()
    space = rs.build_space(thr=0.4)
    for op in space["base_ops"]:
        sabos, vanilla = SABOS[op["path"]]
        assert op["value"] == sabos
        assert op["value"] != vanilla


# ---------- --thr / --mrb move the start and nothing else ----------

def test_thr_and_mrb_set_only_the_start(sources):
    sources()
    base = rs.build_space()
    moved = rs.build_space(thr=0.3, mrb=2.3)
    assert [f["start"] for f in moved["fields"]] == [0.3, 2.3]
    stripped = lambda space: [{k: v for k, v in f.items() if k != "start"} for f in space["fields"]]
    assert stripped(moved) == stripped(base)
    assert moved["base_ops"] == base["base_ops"]


def test_a_single_field_point_leaves_the_base_ops_alone(sources):
    sources()
    base = rs.build_space()
    moved = rs.build_space(mrb=1.7)
    assert [f["start"] for f in moved["fields"]] == [1.7]
    # The 11 fixed ops are unchanged; the unsearched lever joins them at its running value.
    assert {op["path"]: op["value"] for op in moved["base_ops"]} == \
           {op["path"]: op["value"] for op in base["base_ops"]} | {THR: 0.5}


# ---------- --check ----------

def test_check_line_at_the_incumbent(sources):
    sources()
    assert rs.check_space() == "13 ops, 0 overlap, matches mu_supersim_p4_final"


def test_check_line_names_a_moved_value(sources):
    sources()
    line = rs.check_space(thr=0.4)
    assert line.startswith("13 ops, 0 overlap, matches mu_supersim_p4_final")
    assert "HBSubstitutionFatigueThreshold 0.5 -> 0.4" in line
    line = rs.check_space(thr=0.4, mrb=2.3)
    assert "MultiplierRb 2.1 -> 2.3" in line


def test_check_refuses_a_point_at_the_running_value_in_only_one_sense(sources):
    """`--thr 0.5` alone is a legitimate single-field point at the incumbent; it is 13 ops, not a refusal."""
    sources()
    space = rs.build_space(thr=0.5)
    assert len(paths_of(space)) == 13
    assert space["fields"][0]["start"] == 0.5
    assert rs.check_space(thr=0.5) == "13 ops, 0 overlap, matches mu_supersim_p4_final"


# ---------- fail closed on a disagreement ----------

def _mut(name):
    """A deep copy of the canonical doc, so a mutation never leaks into another test."""
    return copy.deepcopy({"read": read_doc(), "recipe": recipe_doc(), "frozen": frozen_doc()}[name])


def test_refuses_a_changed_incumbent_in_the_read(sources):
    doc = _mut("read")
    doc["assets"][1]["diffs"][THR]["sabos"] = 0.55
    sources(read=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert "incumbent HBSubstitutionFatigueThreshold" in str(e.value)
    assert "0.55" in str(e.value)


def test_refuses_a_changed_incumbent_in_the_recipe(sources):
    doc = _mut("recipe")
    for op in doc["ops"]:
        if op["path"] == MRB:
            op["value"] = 1.9
    sources(recipe=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert "Incumbent" in str(e.value) or "incumbent" in str(e.value)
    assert MRB in str(e.value)


def test_refuses_a_changed_incumbent_in_the_freeze(sources):
    doc = _mut("frozen")
    for row in doc["constants"]:
        if row["constant_name"] == f"supersim_fatigue.{THR}" and row["version"] == "p4-final":
            row["value"] = "0.6"
    sources(frozen=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert f"supersim_fatigue.{THR}" in str(e.value) or f"incumbent {THR}" in str(e.value)
    assert "0.6" in str(e.value)


def test_refuses_a_missing_frozen_row(sources):
    doc = _mut("frozen")
    doc["constants"] = [row for row in doc["constants"]
                        if not (row["constant_name"] == f"supersim_fatigue.{MRB}" and row["version"] == "p4-final")]
    sources(frozen=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert f"supersim_fatigue.{MRB}" in str(e.value)


def test_refuses_the_asset_missing_from_the_read(sources):
    doc = _mut("read")
    doc["assets"] = [asset for asset in doc["assets"] if asset["asset"] != rs.ASSET]
    sources(read=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert "missing from the applied-pack read" in str(e.value)


def test_refuses_the_asset_missing_from_the_recipe(sources):
    doc = _mut("recipe")
    doc["ops"] = [op for op in doc["ops"] if op["asset"] != rs.ASSET]
    sources(recipe=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert "missing from the shipped recipe" in str(e.value)


def test_refuses_a_twelfth_base_op_in_the_read(sources):
    doc = _mut("read")
    doc["assets"][1]["diffs"]["ExtraFatigue"] = {"sabos": 0.1, "vanilla": 0.2}
    sources(read=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert "ExtraFatigue" in str(e.value)
    assert "unexpected diff" in str(e.value)


def test_refuses_a_fourteenth_op_in_the_recipe(sources):
    doc = _mut("recipe")
    doc["ops"].append({"op": "ebx-set", "asset": rs.ASSET, "path": "ExtraFatigue", "value": 0.1})
    sources(recipe=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert "ExtraFatigue" in str(e.value)
    assert "unexpected op" in str(e.value)


def test_refuses_the_unsearched_lever_missing_from_the_recipe(sources):
    doc = _mut("recipe")
    doc["ops"] = [op for op in doc["ops"] if not (op["asset"] == rs.ASSET and op["path"] == MRB)]
    sources(recipe=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space(thr=0.4)
    assert MRB in str(e.value)
    assert "missing" in str(e.value)


def test_refuses_the_unsearched_lever_missing_from_the_read(sources):
    doc = _mut("read")
    del doc["assets"][1]["diffs"][MRB]
    sources(read=doc)
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert MRB in str(e.value)
    assert "missing" in str(e.value)


def test_refuses_a_base_op_at_its_vanilla(sources):
    doc = _mut("read")
    doc["assets"][1]["diffs"]["InsideRunFatigue"]["sabos"] = 0.06        # == vanilla
    sources(read=doc, recipe=recipe_doc(values={"InsideRunFatigue": 0.06}),
            frozen=frozen_doc(values={"InsideRunFatigue": 0.06}))
    with pytest.raises(rs.Refused) as e:
        rs.build_space()
    assert "InsideRunFatigue" in str(e.value)
    assert "vanilla" in str(e.value)


def test_refuses_a_value_outside_the_probe_range(sources):
    sources()
    with pytest.raises(rs.Refused) as e:
        rs.build_space(thr=1.2)
    assert "outside its probe range" in str(e.value)


# ---------- the CLI ----------

def test_main_writes_the_space(sources, tmp_path):
    sources()
    out = tmp_path / "out" / "space.json"
    assert rs.main(["--thr", "0.4", "--mrb", "2.3", "--out", str(out), "--check"]) == 0
    space = json.loads(out.read_text())
    assert set(space) == {"fields", "base_ops"}
    assert [field["start"] for field in space["fields"]] == [0.4, 2.3]
    assert len(paths_of(space)) == 13


def test_main_refuses_and_emits_no_space(sources, tmp_path, capsys):
    doc = _mut("read")
    doc["assets"][1]["diffs"][THR]["sabos"] = 0.55
    sources(read=doc)
    out = tmp_path / "space.json"
    assert rs.main(["--out", str(out), "--check"]) == 2
    assert not out.exists()
    assert "refused" in capsys.readouterr().err


def test_main_prints_the_space_without_out(sources, capsys):
    sources()
    assert rs.main([]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["fields"][0]["start"] == 0.5


def test_main_check_prints_one_line(sources, capsys):
    sources()
    assert rs.main(["--check"]) == 0
    out = capsys.readouterr().out
    assert out.strip() == "13 ops, 0 overlap, matches mu_supersim_p4_final"


# ---------- the real sources (read-only; skipped when the git-ignored read is absent) ----------

@pytest.mark.skipif(not (os.path.exists(rs.READ) and os.path.exists(rs.RECIPE) and os.path.exists(rs.FROZEN)),
                    reason="data/p4 read or the shipped recipe is not on this box")
def test_real_sources_at_the_incumbent():
    space = rs.build_space()
    assert len(paths_of(space)) == 13
    assert len(space["base_ops"]) == 11
    assert rs.check_space() == "13 ops, 0 overlap, matches mu_supersim_p4_final"
    single = rs.build_space(thr=0.4)
    assert len(paths_of(single)) == 13
    assert len(single["base_ops"]) == 12
    with open(rs.RECIPE) as fh:
        recipe = {op["path"]: op["value"] for op in json.load(fh)["ops"] if op["asset"] == rs.ASSET}
    assert len(recipe) == 13
    assert {op["path"]: op["value"] for op in single["base_ops"]} == \
           {field: value for field, value in recipe.items() if field != THR}
