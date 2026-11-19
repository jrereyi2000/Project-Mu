"""The chooser's boxed / meta-reference values, resolved from an `ebx-dump` export (offline).

`tools/mmc_harness/boxed_values.py` is the reader side of the dumper contract: every boxed value
keeps the old `$BoxedValueRef` display text and gains a `kind` / `name` the caller can use. The
fixture is a real slice of `banner_widget_chooser_expanded.json` (provenance SHA-256 inside it),
so the four score-widget interface defaults are pinned to the shipped asset, not to a mock.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.mmc_harness import boxed_values as bv

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "dynamic_presentation"
SLICE = FIXTURES / "chooser_boxed_slice.json"
TEXTURES = ROOT / "tests" / "fixtures" / "dynamic_presentation" / "score_widget_sn_texture_refs.json"
VERIFY = ROOT / "verify_output"


def load(path: Path):
    return json.loads(path.read_text())


def test_the_slice_is_a_real_export_slice():
    doc = load(SLICE)
    assert doc["asset"] == "Presentation/Banners/RimeBannerWidgetChooser"
    assert doc["source_sha256"] == "1a41f4f77e5f12a84e9b720b6f676f830109f585e9045c745246b110dd2a660f"
    assert len(doc["root"]["EventConnections"][0]["Target"]["Fields"]) == 157


def test_the_display_text_is_only_a_category_but_the_name_resolves():
    """What the dumper emitted before this batch: every pointer box reads `BoxedValueRef 'Pointer'`,
    so the name had to be fished out of a nested `value` node. The resolver returns it directly."""
    report = bv.resolve_export(load(SLICE))
    by_path = {entry["path"]: entry for entry in report["boxed"]}
    for field, name in ((39, "GameScoreSmallBannerWidget_MH"), (76, "GameScoreSmallBannerWidget_MN"),
                        (114, "GameScoreSmallBannerWidget_SN"), (152, "GameScoreSmallBannerWidget_TN")):
        path = f".root.EventConnections[0].Target.Fields[{field}].BoxedValue"
        entry = by_path[path]
        assert entry["display"] == "BoxedValueRef 'Pointer'"
        assert entry["category"] == "Pointer"
        assert entry["kind"] == "meta_reference"
        assert entry["name"] == name
        assert entry["asset_type"] == "FootballMetaReferenceAsset"


def test_the_interface_defaults_are_the_four_theme_score_widgets():
    """`EventConnections[0]`'s interface defaults (indices 39/76/114/152 of the underlying export's
    `EventConnections[26]`, spliced into the slice's slot 0) are the MH/MN/SN/TN pins."""
    report = bv.resolve_export(load(SLICE))
    names = {e["name"] for e in report["boxed"] if e["kind"] == "meta_reference"}
    assert {"GameScoreSmallBannerWidget_MH", "GameScoreSmallBannerWidget_MN",
            "GameScoreSmallBannerWidget_SN", "GameScoreSmallBannerWidget_TN"} <= names
    assert report["summary"]["meta_reference"] == 8


def test_a_boxed_string_resolves_to_its_text():
    report = bv.resolve_export(load(SLICE))
    strings = [e for e in report["boxed"] if e["kind"] == "string"]
    assert len(strings) == 2
    assert strings[0]["name"] == "[RimeBannerWidgetChooser] Unhandled Visual Type: "
    assert strings[1]["name"] == "[RimeBannerWidgetChooser] Unhandled Theme Type: "


def test_an_empty_box_is_null_not_a_missing_key():
    report = bv.resolve_export(load(SLICE))
    nulls = [e for e in report["boxed"] if e["kind"] == "null"]
    assert len(nulls) == 4
    assert all(e["name"] is None for e in nulls)
    assert report["summary"]["boxed"] == 14


def test_a_new_dump_resolved_block_is_used_verbatim():
    """The C# dumper now writes `resolved`; the reader must prefer it over re-deriving, so a future
    dumper change (a new asset kind) needs no reader change."""
    doc = {"asset": "x", "root": {"$type": "R", "V": {"$BoxedValueRef": "BoxedValueRef 'Pointer'",
                                                    "value": {"$type": "FootballMetaReferenceAsset",
                                                              "AssetName": "Ignored"},
                                                    "resolved": {"kind": "meta_reference", "name": "FromDumper",
                                                                 "asset_type": "FootballMetaReferenceAsset"}}}}
    entry = bv.resolve_export(doc)["boxed"][0]
    assert entry["name"] == "FromDumper"
    assert entry["kind"] == "meta_reference"


def test_a_pointer_without_a_name_is_reported_not_invented():
    doc = {"root": {"$type": "R", "V": {"$BoxedValueRef": "BoxedValueRef 'Pointer'",
                                        "value": {"$type": "SomethingElse", "Foo": 1}}}}
    entry = bv.resolve_export(doc)["boxed"][0]
    assert entry["kind"] == "pointer"
    assert entry["name"] is None


# ---------------------------------------------------------------- the other real box shapes

EXTERNAL_POINTER = {"root": {"$type": "Root", "V": {"$BoxedValueRef": "BoxedValueRef 'Pointer'",
                                                    "value": {"$external": "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_MH",
                                                              "file_guid": "356cff80-4fcf-11ed-8289-bfca7f413c71",
                                                              "class_guid": "00000000-0000-0000-0000-000000000000"}}}}


def test_an_external_pointer_box_keeps_its_name_and_file_guid():
    """`EbxDumper.DumpPointer` writes an external `PointerRef` as `$external` + `file_guid`; the
    name it carries is the box's own asset (ScoreHud_MH), not a meta-reference."""
    entry = bv.resolve_export(EXTERNAL_POINTER)["boxed"][0]
    assert entry["category"] == "Pointer"
    assert entry["kind"] == "pointer"
    assert entry["name"] == "UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_MH"
    assert entry["value_guid"] == "356cff80-4fcf-11ed-8289-bfca7f413c71"


def test_an_external_pointer_whose_name_did_not_resolve_keeps_its_guid():
    doc = {"root": {"$type": "Root", "V": {"$BoxedValueRef": "BoxedValueRef 'Pointer'",
                                           "value": {"$external": None, "file_guid": "356cff80-4fcf-11ed-8289-bfca7f413c71",
                                                     "class_guid": "00000000-0000-0000-0000-000000000000"}}}}
    entry = bv.resolve_export(doc)["boxed"][0]
    assert entry["kind"] == "pointer"
    assert entry["name"] is None
    assert entry["value_guid"] == "356cff80-4fcf-11ed-8289-bfca7f413c71"


def test_an_enum_box_and_a_primitive_box_are_string_and_value():
    """The dumper serialises an Enum via `ToString()` and a leaf primitive as itself, so an Enum box
    reads `string` + its name and an Int32/Boolean box reads `value` with no name."""
    enum_doc = {"root": {"$type": "Root", "V": {"$BoxedValueRef": "BoxedValueRef 'ScoreHud'",
                                                "value": "ScoreHud_Standard"}}}
    entry = bv.resolve_export(enum_doc)["boxed"][0]
    assert (entry["category"], entry["kind"], entry["name"]) == ("ScoreHud", "string", "ScoreHud_Standard")
    for value in (1, 1.5, False):
        prim_doc = {"root": {"$type": "Root", "V": {"$BoxedValueRef": "BoxedValueRef 'Int32'",
                                                    "value": value}}}
        entry = bv.resolve_export(prim_doc)["boxed"][0]
        assert (entry["kind"], entry["name"], entry["value_guid"]) == ("value", None, None)


# ---------------------------------------------------------------- old and new encodings of each shape

SHAPES = FIXTURES / "boxed_shapes.json"
ENTRY_KEYS = ("category", "kind", "name", "asset_type", "value_guid")


def shapes():
    return load(SHAPES)["shapes"]


def shape_doc(shape, encoding):
    node = {"$BoxedValueRef": shape["display"], "value": shape["value"]}
    if encoding != "old":
        node["resolved"] = shape["resolved_new" if encoding == "new" else "resolved_legacy"]
    return {"root": {"$type": "Root", "V": node}}


def shape_entry(shape, encoding):
    return bv.resolve_export(shape_doc(shape, encoding))["boxed"][0]


def test_the_shape_fixture_covers_the_report_s_cases():
    assert {s["shape"] for s in shapes()} == {
        "external_pointer", "external_pointer_unnamed", "enum", "guid", "numeric_value",
        "bool_value", "null_pointer", "meta_reference", "boxed_string"}


def test_every_shape_answers_the_same_with_and_without_a_resolved_block():
    """One answer per shape, whichever encoding the export carries: a dump with the dumper's
    `resolved` block and a dump that predates it resolve to the same `kind`/`name`/`value_guid`."""
    for shape in shapes():
        for encoding in ("old", "new"):
            entry = shape_entry(shape, encoding)
            assert {k: entry[k] for k in ENTRY_KEYS} == shape["expected"], (shape["shape"], encoding)


def test_a_legacy_pointer_block_still_answers_the_name_and_file_guid():
    """2870c155 emitted only `category` + `kind: pointer` into `resolved` for a PointerRef, while
    `DumpPointer` already wrote `$external` + `file_guid` into `value`. The name and GUID must come
    back from there; an unnamed external target stays unnamed with its GUID, and a Null pointer
    stays the empty box."""
    legacy = [s for s in shapes() if "resolved_legacy" in s]
    pointer_shapes = [s for s in legacy
                      if s["shape"] in {"external_pointer", "external_pointer_unnamed", "null_pointer"}]
    assert len(pointer_shapes) == 3
    for shape in pointer_shapes:
        entry = shape_entry(shape, "legacy")
        assert {k: entry[k] for k in ENTRY_KEYS} == shape["expected"], shape["shape"]


def test_a_legacy_leaf_block_keeps_the_name_the_old_harness_dropped():
    """f9280e3b/2870c155's `ResolveBoxed` fell through to `kind: struct` for every box that was not
    a CString, a meta-reference or a pointer — so an Enum, a Guid, a raw string, a number and a bool
    all lost their name — and 1009c91b wrote `kind: value` (no name) for a raw CLR string/Guid. The
    raw JSON value is the truth, so each answers the no-block answer, name included."""
    legacy = {s["shape"]: s for s in shapes() if "resolved_legacy" in s}
    for name in ("enum", "guid", "numeric_value", "bool_value", "boxed_string"):
        shape = legacy[name]
        for encoding in ("legacy", "old", "new"):
            entry = shape_entry(shape, encoding)
            assert {k: entry[k] for k in ENTRY_KEYS} == shape["expected"], (name, encoding)


def test_a_legacy_block_that_agrees_with_a_dict_is_left_alone():
    """Only a kind the raw value cannot have is re-derived: a legacy `struct` beside a dict keeps
    the block's answer, and a populated meta-reference block is not rebuilt from `AssetName`."""
    doc = {"root": {"$type": "Root", "V": {
        "$BoxedValueRef": "BoxedValueRef 'Pointer'",
        "value": {"$type": "FootballMetaReferenceAsset", "AssetName": "FromValue"},
        "resolved": {"category": "Pointer", "kind": "struct"}}}}
    entry = bv.resolve_export(doc)["boxed"][0]
    assert (entry["kind"], entry["name"], entry["asset_type"]) == ("struct", None, None)


def test_a_populated_pointer_block_is_not_overwritten_from_the_raw_value():
    doc = {"root": {"$type": "Root", "V": {
        "$BoxedValueRef": "BoxedValueRef 'Pointer'",
        "value": {"$external": "FromValue", "file_guid": "11111111-1111-1111-1111-111111111111"},
        "resolved": {"category": "Pointer", "kind": "pointer", "name": "FromDumper",
                     "value_guid": "22222222-2222-2222-2222-222222222222"}}}}
    entry = bv.resolve_export(doc)["boxed"][0]
    assert (entry["name"], entry["value_guid"]) == ("FromDumper", "22222222-2222-2222-2222-222222222222")


def test_an_unrelated_emitted_kind_is_left_alone():
    """Only a `pointer` answer is filled from an external value: another emitted kind is final."""
    doc = {"root": {"$type": "Root", "V": {
        "$BoxedValueRef": "BoxedValueRef 'Pointer'",
        "value": {"$external": "Ignored", "file_guid": "11111111-1111-1111-1111-111111111111"},
        "resolved": {"category": "Pointer", "kind": "meta_reference", "name": "Kept"}}}}
    entry = bv.resolve_export(doc)["boxed"][0]
    assert (entry["kind"], entry["name"], entry["value_guid"]) == ("meta_reference", "Kept", None)


def _external_pointer_nodes(node, path=""):
    if isinstance(node, dict):
        if "$BoxedValueRef" in node:
            value = node.get("value")
            if isinstance(value, dict) and "file_guid" in value:
                yield path, node
            return
        for key, value in node.items():
            yield from _external_pointer_nodes(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _external_pointer_nodes(value, f"{path}[{i}]")


@pytest.mark.skipif(not VERIFY.is_dir(), reason="verify_output/ is a git-ignored capture tree")
def test_a_real_capture_pointer_with_the_prior_harness_stub_keeps_its_name_and_guid():
    """A real old dump read with the prior harness's `resolved` stub added answers what it answers
    without one: `network_watermark_widget.json`'s 12 external pointers keep their names and GUIDs."""
    doc = load(VERIFY / "dynamic_presentation" / "2026-11-01" / "network_watermark_widget.json")
    pointers = list(_external_pointer_nodes(doc))
    assert len(pointers) == 12
    for path, node in pointers:
        stub = dict(node)
        stub["resolved"] = {"category": "Pointer", "kind": "pointer"}
        entry = bv.resolve_export({"root": {"V": stub}})["boxed"][0]
        assert entry["kind"] == "pointer", path
        assert entry["name"] == node["value"]["$external"], path
        assert entry["value_guid"] == node["value"]["file_guid"], path


def test_the_csharp_resolver_emits_the_same_kinds():
    """The C# cannot compile here, so pin the `ResolveBoxed` branch per kind. Both sides must agree:
    pointer (external, with name + value_guid), string (CString and Enum), value (a leaf), null,
    meta_reference and struct."""
    src = (ROOT / "tools" / "mmc_harness" / "MmcHarness.cs").read_text()
    block = src[src.index("static JObj ResolveBoxed(object boxed)"):]
    block = block[:block.index("\n        object DumpPointer")]
    assert 'rt.Name == "CString"' in block
    assert 'o.Set("kind", "string").Set("name", raw.ToString())' in block  # the CString branch
    assert "rt.IsEnum" in block and 'o.Set("kind", "string").Set("name", raw.ToString())' in block
    assert "EbxReflect.IsLeaf(rt)" in block and 'o.Set("kind", "value")' in block
    # The external PointerRef branch: pointer, its name resolved from the file GUID, the GUID kept.
    assert 'rt.Name == "PointerRef"' in block
    assert 'Boot.Member(raw, "Type").ToString()' in block and '== "External"' in block
    assert 'GetEbxEntry(fileGuid)' in block
    assert 'o.Set("value_guid", fileGuid.ToString())' in block
    assert 'o.Set("kind", "struct")' in block
    assert 'o.Set("kind", "null")' in block


def test_the_csharp_resolver_follows_the_serialised_types():
    """`Dump` writes a CLR string and a Guid as JSON strings and a Null `PointerRef` as null, so
    `ResolveBoxed` must answer `string`/`string`/`null` there, which is what the reader answers for
    the same value. **This C# change is unbuilt**: there is no csc/Windows route in this Linux
    sandbox, so the branches are pinned by source, not compiled."""
    src = (ROOT / "tools" / "mmc_harness" / "MmcHarness.cs").read_text()
    block = src[src.index("static JObj ResolveBoxed(object boxed)"):]
    block = block[:block.index("\n        object DumpPointer")]
    assert block.index("rt == typeof(string) || rt == typeof(Guid)") < block.index("EbxReflect.IsLeaf(rt)")
    assert 'o.Set("kind", "string").Set("name", raw.ToString())' in block
    assert 'pointerType == "Null"' in block
    assert 'return o.Set("kind", "null")' in block
    # The external pointer branch keeps its order: the kind is pointer before the External test.
    assert block.index('o.Set("kind", "pointer")') < block.index('pointerType == "External"')


@pytest.mark.skipif(not VERIFY.is_dir(), reason="verify_output/ is a git-ignored capture tree")
def test_every_external_pointer_box_in_the_real_dumps_gets_its_name():
    """`network_watermark_widget.json` carries 12 external PointerRef boxes and
    `scorehud_wrapper.json` 10; before this fix every one read `kind: pointer, name: None`."""
    expected = {"network_watermark_widget.json": 12, "scorehud_wrapper.json": 10,
                "scorehud_teamscore_sn.json": 2}
    base = VERIFY / "dynamic_presentation" / "2026-11-01"
    for name, count in expected.items():
        report = bv.resolve_export(load(base / name))
        pointers = [e for e in report["boxed"] if e["kind"] == "pointer"]
        assert len(pointers) == count, name
        assert all(p["name"] for p in pointers), name
        assert all(p["value_guid"] for p in pointers), name
        assert report["summary"]["named"] >= count, name


@pytest.mark.skipif(not VERIFY.is_dir(), reason="verify_output/ is a git-ignored capture tree")
def test_the_chooser_resolution_is_unchanged_by_the_pointer_fix():
    base = VERIFY / "dynamic_presentation" / "2026-11-01"
    report = bv.resolve_export(load(base / "banner_widget_chooser_expanded.json"))
    assert report["summary"] == {"boxed": 157, "null": 4, "meta_reference": 151, "string": 2, "named": 153}


def test_the_variant_dependency_list_is_the_widget_plus_its_one_bundle():
    widget = {"asset": "Presentation/Banners/Screens/SundayNight/GameScoreSmallBannerWidget_SN",
              "type": "RimeWidgetBlueprint",
              "file_guid": "bdf27a32-57ab-404e-bf0e-579635621a3c"}
    refs = load(TEXTURES)
    brt = {"bundle_ref_tables": ["Presentation/Banners/Bundling/broadcast_banners_brt"],
           "payload_names": ["_broadcast_banners_brt", "content/common/configs/bundles/worlds_sba",
                             "gamescoresmallbannerwidget_sn", "gamescoresmallbannerwidget_tn"]}
    dep = bv.variant_dependencies(widget, refs, symbol="GameScoreSmallBannerWidget_SN", brt=brt)
    assert dep["symbol"] == "GameScoreSmallBannerWidget_SN"
    assert dep["asset"].endswith("GameScoreSmallBannerWidget_SN")
    assert dep["bundle"] == "_broadcast_banners_brt"
    assert dep["bundle_resolution"] == "payload-names-one-bundle"
    assert not dep["per_name_bundle_map"]
    assert len(dep["textures"]) == 15
    assert "content/ui/Texture/Presentation/Banners/SundayNight/Textures/GameScore/Main_panelGameScore" in dep["textures"]
    assert dep["textures"] == sorted(dep["textures"])
    # The widget's own name is in the table's payload; the textures are not (they have their own bundles).
    assert dep["symbol_in_bundle_ref_table"] is True
    assert all(t not in dep["bundle_ref_table_textures"] for t in dep["textures"])


def test_the_documented_one_argument_form_reads_a_dump(tmp_path):
    """The module docstring's form is `boxed_values <dump.json>`, with no verb.

    The optional positional used to carry `choices=["dump", "variant"]`, so the documented path
    landed in it and argparse rejected it (builder-76's LOW, M-2095). Red on the parent: SystemExit
    status 2. The explicit `dump` verb must keep working and answer the same file."""
    documented = tmp_path / "resolved.json"
    assert bv.main([str(SLICE), "--out", str(documented)]) == 0
    report = json.loads(documented.read_text())
    assert report["summary"]["boxed"] == 14
    assert report["source"] == str(SLICE)
    verbed = tmp_path / "resolved-with-verb.json"
    assert bv.main(["dump", str(SLICE), "--out", str(verbed)]) == 0
    assert verbed.read_text() == documented.read_text()


def test_the_variant_needs_a_real_widget_asset():
    try:
        bv.variant_dependencies({"asset": "", "type": "RimeWidgetBlueprint"}, [])
    except ValueError as exc:
        assert "asset" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("an empty asset must be refused")


def test_the_csharp_dumper_writes_the_same_shape():
    """The C# cannot run here; pin the fields it must emit, beside the old display field."""
    src = (ROOT / "tools" / "mmc_harness" / "MmcHarness.cs").read_text()
    assert 'Set("$BoxedValueRef"' in src
    assert 'Set("resolved", ResolveBoxed(' in src
    for member in ('Set("kind"', 'Set("category"', 'Set("name"', 'Set("asset_type"'):
        assert member in src, member
    assert "BoxedValueRef 'Pointer'" in src  # the display text the doc quotes, documented in the comment
    assert "ResolveBoxed" in src
