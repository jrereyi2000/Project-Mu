"""The chooser's boxed / meta-reference values, resolved from an `ebx-dump` export (offline).

`tools/mmc_harness/boxed_values.py` is the reader side of the dumper contract: every boxed value
keeps the old `$BoxedValueRef` display text and gains a `kind` / `name` the caller can use. The
fixture is a real slice of `banner_widget_chooser_expanded.json` (provenance SHA-256 inside it),
so the four score-widget interface defaults are pinned to the shipped asset, not to a mock.
"""
from __future__ import annotations

import json
from pathlib import Path

from tools.mmc_harness import boxed_values as bv

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "dynamic_presentation"
SLICE = FIXTURES / "chooser_boxed_slice.json"
TEXTURES = ROOT / "tests" / "fixtures" / "dynamic_presentation" / "score_widget_sn_texture_refs.json"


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
    """Events[26]'s interface defaults 39/76/114/152 are the MH/MN/SN/TN pins the research traced."""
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
