"""Synthetic offline unit tests for tools.presentation_builder manifest & stager (U2).

Zero dependency on verify_output/ or live Madden game data.
"""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import pytest

from tools.presentation_builder import (
    CONFLICTING_SHARED_TEXTURES,
    CONFLICTING_TIMEOUT_FLOWS,
    DEFERRED_D2_PREFIXES,
    FONT_CONFIG_BUNDLE,
    MADDENGAME_BUNDLE,
    ORIGINAL_IDENTITY_OVERWRITES,
    ORIGINAL_IDENTITY_OVERWRITES_SET,
    WATERMARK_BRT_BUNDLE,
    AssetSpec,
    StagingError,
    default_assets_root,
    generate_default_manifest,
    hud_selective_summary,
    is_allowed_bundle,
    is_declared_original_identity,
    is_owned_write_path,
    load_manifest,
    original_identity_overwrites,
    read_sfnt_family_name,
    save_manifest,
    stage_assets,
    validate_manifest,
)
from tools.presentation_builder.manifest import (
    APPROVED_IN_PLACE_MEDIA_PATHS,
    IN_PLACE_MEDIA_OWNER_PATHS,
    allow_list_paths,
    in_place_media_destinations,
    in_place_media_overwrites,
    known_media_gap_paths,
    known_media_gaps,
    out_of_scope_media_gaps,
)
from tools.presentation_builder.stage import sha256_file
from tools.presentation_builder.texture import texture_mip_chain_bytes


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_spec(**overrides) -> AssetSpec:
    base = dict(
        key="cbs.scorebug.sample_tex",
        network="cbs",
        asset_class="scorebug",
        kind="texture_clone",
        source_vanilla="ui/screen/ingame/scorehud/sample_tex",
        dest_asset="mu/presentation/cbs/scorebug/sample_tex",
        bundles=[MADDENGAME_BUNDLE],
        payload_rel="r5/cbs/decoded/sample.bin",
        payload_sha256=_sha256_bytes(b"sample-dds-bytes"),
        swap_override=None,
        res_name="mu/presentation/cbs/scorebug/sample_tex",
    )
    base.update(overrides)
    return AssetSpec(**base)


def _build_minimal_sfnt(family_name: str) -> bytes:
    """Construct minimal valid TrueType SFNT bytes containing a `name` table (nameID 1)."""
    encoded = family_name.encode("utf-16-be")
    # name table: format(2)=0, count(2)=1, stringOffset(2)=18, 1 NameRecord(12), then string bytes
    name_header = struct.pack(">HHH", 0, 1, 18)
    name_record = struct.pack(">HHHHHH", 3, 1, 0x0409, 1, len(encoded), 0)
    name_table = name_header + name_record + encoded
    # SFNT offset table (12 bytes) + 1 table record (16 bytes) -> table starts at offset 28
    sfnt_header = struct.pack(">4sHHHH", b"\x00\x01\x00\x00", 1, 16, 0, 0)
    table_rec = struct.pack(">4sIII", b"name", 0, 28, len(name_table))
    return sfnt_header + table_rec + name_table


# ---------------------------------------------------------------------------
# AssetSpec & validate_manifest
# ---------------------------------------------------------------------------


def test_d35_original_identity_overwrites_are_pinned_by_name():
    """D35's allow-list is exactly these 17 named paths — a change must be deliberate."""
    assert ORIGINAL_IDENTITY_OVERWRITES == (
        "content/ui/fonts/cbsbold_cbs",
        "content/ui/fonts/cbsboldcaps_cbs",
        "content/ui/fonts/cbsclock_cbs",
        "content/ui/fonts/cbsmedium_cbs",
        "content/ui/fonts/cbssemibold_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_darktab_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagbargloss_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flaggloweraser_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flagglowhexagon_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_flatwhiteplate_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyenegative_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_kickoffentryeyepositive_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_nodowndistancewordmark_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playclockbox_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_playerstatspanel_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_scorebargloss_cbs",
        "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_teamtab_cbs",
    )
    assert len(ORIGINAL_IDENTITY_OVERWRITES) == len(set(ORIGINAL_IDENTITY_OVERWRITES)) == 17
    assert ORIGINAL_IDENTITY_OVERWRITES_SET == frozenset(ORIGINAL_IDENTITY_OVERWRITES)
    assert sum(1 for p in ORIGINAL_IDENTITY_OVERWRITES if p.startswith("content/ui/fonts/")) == 5
    assert sum(1 for p in ORIGINAL_IDENTITY_OVERWRITES if p.startswith("ui/screen/ingame/")) == 12
    assert not any(is_owned_write_path(p) for p in ORIGINAL_IDENTITY_OVERWRITES)


def test_default_manifest_declares_exactly_the_17_original_identity_destinations():
    specs = generate_default_manifest()
    rows = original_identity_overwrites(specs)
    declared = {row["file"] for row in rows}
    assert declared == set(ORIGINAL_IDENTITY_OVERWRITES)
    assert len(rows) == 17
    for spec in specs:
        if spec.identity_mode == "original_identity":
            assert is_declared_original_identity(spec.dest_asset)
            assert is_declared_original_identity(spec.res_name or spec.dest_asset)
    assert validate_manifest(specs) == []


def test_validate_manifest_rejects_an_unlisted_clone_destination():
    """The H2 rule offline: a prefix violation is caught before a live build step 0."""
    spec = _make_spec(
        key="cbs.font.not_listed",
        asset_class="font_ttf",
        kind="res_clone",
        source_vanilla="content/ui/fonts/nordtmedium",
        dest_asset="content/ui/fonts/x",
        bundles=[FONT_CONFIG_BUNDLE],
        payload_rel="fonts/x.bin",
        payload_sha256=_sha256_bytes(b"\x00\x01\x00\x00" + b"\x00" * 8),
        res_name="content/ui/fonts/x",
        font_family="Mu_CBS_X",
        identity_mode="original_identity",
    )
    errors = validate_manifest([spec])
    assert any("outside mu/presentation/ or mu/research/" in e for e in errors), errors
    assert not is_owned_write_path("content/ui/fonts/x")


def test_validate_manifest_rejects_original_identity_marked_at_an_owned_path():
    """The exception must name one of the 17, not merely be labelled original_identity."""
    spec = _make_spec(
        key="cbs.font.mislabelled",
        asset_class="font_ttf",
        kind="res_clone",
        source_vanilla="content/ui/fonts/nordtmedium",
        dest_asset="mu/presentation/cbs/fonts/cbsbold",
        bundles=[FONT_CONFIG_BUNDLE],
        payload_rel="fonts/cbsbold.bin",
        payload_sha256=_sha256_bytes(b"\x00\x01\x00\x00" + b"\x00" * 8),
        res_name="mu/presentation/cbs/fonts/cbsbold",
        font_family="Mu_CBS_Bold",
        identity_mode="original_identity",
    )
    errors = validate_manifest([spec])
    assert any("not one of D35's 17" in e for e in errors), errors


def test_validate_manifest_rejects_unapproved_in_place_media_paths():
    """Audit-cp F4: in-place EA media writes outside the 17 D35 paths are refused and not allow-listed."""
    new_path = "content/fmv/ig/high/unapproved_intro"
    ebx = _make_spec(
        key="mnf.movie_ebx.unapproved",
        network="mnf",
        asset_class="movie",
        kind="ebx_edit",
        source_vanilla=new_path,
        dest_asset=new_path,
        bundles=[],
        payload_rel="movies/unapproved.casrecord",
        payload_sha256=_sha256_bytes(b"cas"),
        res_name=None,
        identity_mode="in_place",
    )
    chunk = _make_spec(
        key="mnf.movie_chunk.unapproved",
        network="mnf",
        asset_class="movie",
        kind="movie_chunk",
        source_vanilla="1eab2fd6-c7d4-71eb-3903-54276e5973ec",
        dest_asset=new_path + "#chunk:1eab2fd6-c7d4-71eb-3903-54276e5973ec",
        bundles=[],
        payload_rel="movies/unapproved.casrecord",
        payload_sha256=_sha256_bytes(b"cas"),
        res_name=None,
        identity_mode="in_place",
    )
    flow = _make_spec(
        key="shared.flow.unapproved",
        network="shared",
        asset_class="flow",
        kind="flow_res",
        source_vanilla="muse/flow/unapproved_p",
        dest_asset="muse/flow/unapproved_p",
        bundles=[],
        payload_rel="flows/unapproved.bin",
        payload_sha256=_sha256_bytes(b"IBX1"),
        res_name="muse/flow/unapproved_p",
        identity_mode="in_place",
    )
    for spec in (ebx, chunk, flow):
        errors = validate_manifest([spec])
        assert any("in-place media write" in e and "not approved" in e for e in errors), errors
        assert new_path not in allow_list_paths([spec])
        assert "muse/flow/unapproved_p" not in allow_list_paths([spec])
    # Build 1B (M-6135): the exact 25 baseline owner paths are approved in place, so a
    # baseline flow spec validates and is enumerated in the allow-list; unapproved names
    # (above) are still refused.
    assert len(IN_PLACE_MEDIA_OWNER_PATHS) == len(set(IN_PLACE_MEDIA_OWNER_PATHS)) == 25
    assert APPROVED_IN_PLACE_MEDIA_PATHS == frozenset(IN_PLACE_MEDIA_OWNER_PATHS)
    baseline_path = "muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p"
    baseline = _make_spec(
        key="shared.baseline_flow",
        network="shared",
        asset_class="flow",
        kind="flow_res",
        source_vanilla=baseline_path,
        dest_asset=baseline_path,
        bundles=[],
        payload_rel="flows/flow.bin",
        payload_sha256=_sha256_bytes(b"IBX1"),
        res_name=baseline_path,
        identity_mode="in_place",
    )
    assert validate_manifest([baseline]) == []
    assert in_place_media_destinations([baseline]) == [baseline_path]
    assert allow_list_paths([baseline]) == [baseline_path]


def test_validate_manifest_allows_in_place_edits_of_existing_ea_assets():
    """In-place edits (movie chunks, flow RES, rimefontconfig) are not clone writes."""
    spec = _make_spec(
        key="shared.rimefontconfig",
        asset_class="font_ttf",
        kind="ebx_edit",
        source_vanilla="global/rime/rimefontconfig",
        dest_asset="global/rime/rimefontconfig",
        bundles=[],
        payload_rel="",
        payload_sha256="",
        res_name=None,
        identity_mode="in_place",
    )
    assert validate_manifest([spec]) == []


def test_validate_manifest_accepts_valid_spec():
    assert validate_manifest([_make_spec()]) == []


def test_validate_manifest_rejects_empty_and_missing_fields():
    assert validate_manifest([])
    bad = _make_spec(key="", source_vanilla="", dest_asset="")
    errors = validate_manifest([bad])
    assert any("key" in e for e in errors)
    assert any("source_vanilla" in e for e in errors)
    assert any("dest_asset" in e for e in errors)


def test_validate_manifest_rejects_invalid_enums_sha_and_relpath():
    bad = _make_spec(
        network="espn_invalid",
        asset_class="music_invalid",
        kind="legacy_invalid",
        payload_rel="../escape/file.bin",
        payload_sha256="not-a-sha",
    )
    errors = validate_manifest([bad])
    assert any("invalid network" in e for e in errors)
    assert any("invalid asset_class" in e for e in errors)
    assert any("invalid kind" in e for e in errors)
    assert any("payload_rel" in e for e in errors)
    assert any("payload_sha256" in e for e in errors)


def test_validate_manifest_bundle_rules():
    assert is_allowed_bundle(MADDENGAME_BUNDLE)
    assert is_allowed_bundle(FONT_CONFIG_BUNDLE)
    assert is_allowed_bundle(WATERMARK_BRT_BUNDLE)
    assert is_allowed_bundle(
        "win32/content/ui/imageassetlibraries/global/icons/assets/logos/"
        "logos_icon_logos_eas_madden_nfl_logo_color_assetlibrary_icons_brt"
    )
    assert is_allowed_bundle("win32/content/fmv/ig/high/bumper_nfl_mn_high_movies_brt")
    assert not is_allowed_bundle("win32/unknown/not_a_brt")
    assert not is_allowed_bundle("win32/_broadcast_banners_brt")
    assert not is_allowed_bundle("maddengame")

    bad_bundle = _make_spec(bundles=["win32/levels/bogus/not_allowed"])
    assert any("disallowed bundle" in e for e in validate_manifest([bad_bundle]))

    empty_clone_bundle = _make_spec(kind="ebx_clone", bundles=[])
    assert any("must specify at least one bundle" in e for e in validate_manifest([empty_clone_bundle]))

    # global/rime/rimefontconfig MUST use bundles=[]
    rime_ok = _make_spec(
        key="shared.rimefontconfig",
        network="shared",
        asset_class="font_ttf",
        kind="ebx_edit",
        source_vanilla="global/rime/rimefontconfig",
        dest_asset="global/rime/rimefontconfig",
        bundles=[],
        payload_rel="",
        payload_sha256="",
        res_name=None,
        identity_mode="in_place",
    )
    assert validate_manifest([rime_ok]) == []

    rime_bad = _make_spec(
        key="shared.rimefontconfig",
        network="shared",
        asset_class="font_ttf",
        kind="ebx_edit",
        source_vanilla="global/rime/rimefontconfig",
        dest_asset="global/rime/rimefontconfig",
        bundles=[MADDENGAME_BUNDLE],
        payload_rel="",
        payload_sha256="",
        res_name=None,
        identity_mode="in_place",
    )
    assert any("bundles=[]" in e for e in validate_manifest([rime_bad]))


def test_validate_manifest_rejects_duplicate_and_colliding_dest_asset_and_res_name():
    s1 = _make_spec(
        key="cbs.hud.root",
        network="cbs",
        dest_asset="mu/presentation/shared_collision/scorehud_mh",
        res_name="mu/presentation/cbs/res_a",
    )
    s2 = _make_spec(
        key="fox.hud.root",
        network="fox",
        dest_asset="MU/Presentation/Shared_Collision/ScoreHud_MH",
        res_name="mu/presentation/fox/res_b",
    )
    errors = validate_manifest([s1, s2])
    assert any("colliding dest_asset" in e for e in errors)

    # Distinct dest_asset but colliding res_name across networks
    r1 = _make_spec(
        key="snf.logo.a",
        network="snf",
        dest_asset="mu/presentation/snf/logo_a",
        res_name="mu/presentation/collision/shared_res",
    )
    r2 = _make_spec(
        key="tnf.logo.b",
        network="tnf",
        dest_asset="mu/presentation/tnf/logo_b",
        res_name="mu/presentation/collision/shared_res",
    )
    res_errors = validate_manifest([r1, r2])
    assert any("colliding res_name" in e for e in res_errors)

    # Intentional shared targets are allowed across distinct networks
    w1 = _make_spec(
        key="cbs.wrapper.route",
        network="cbs",
        asset_class="scorebug",
        kind="ebx_edit",
        source_vanilla="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        dest_asset="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        bundles=[MADDENGAME_BUNDLE],
        payload_rel="",
        payload_sha256="",
        res_name=None,
        identity_mode="in_place",
    )
    w2 = _make_spec(
        key="fox.wrapper.route",
        network="fox",
        asset_class="scorebug",
        kind="ebx_edit",
        source_vanilla="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        dest_asset="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        bundles=[MADDENGAME_BUNDLE],
        payload_rel="",
        payload_sha256="",
        res_name=None,
        identity_mode="in_place",
    )
    assert validate_manifest([w1, w2]) == []


def test_validate_manifest_rejects_unnamespaced_conflicting_logos_and_timeout_flows():
    assert len(CONFLICTING_SHARED_TEXTURES) == 10
    assert len(CONFLICTING_TIMEOUT_FLOWS) == 3

    for idx, tex in enumerate(CONFLICTING_SHARED_TEXTURES):
        bad = _make_spec(
            key=f"mnf.bad_logo.{idx}",
            network="mnf",
            asset_class="banner",
            kind="texture_import",
            source_vanilla=tex,
            dest_asset=tex,
            res_name=tex,
        )
        errors = validate_manifest([bad])
        assert any("conflicting shared primetime texture" in e for e in errors), tex

        # Sneaking the conflicting path via res_name while namespacing dest_asset must also fail
        sneaky = _make_spec(
            key=f"snf.sneaky_logo.{idx}",
            network="snf",
            asset_class="banner",
            kind="texture_clone",
            source_vanilla=tex,
            dest_asset=f"mu/presentation/snf/logos/isolated_{idx}",
            res_name=tex,
        )
        sneaky_errors = validate_manifest([sneaky])
        assert any("conflicting shared primetime texture" in e for e in sneaky_errors), tex

        # Properly namespaced clone from the conflicting vanilla source is allowed
        good = _make_spec(
            key=f"snf.good_logo.{idx}",
            network="snf",
            asset_class="banner",
            kind="texture_clone",
            source_vanilla=tex,
            dest_asset=f"mu/presentation/snf/logos/isolated_{idx}",
            res_name=f"mu/presentation/snf/logos/isolated_{idx}",
        )
        assert validate_manifest([good]) == []

    for idx, flow in enumerate(CONFLICTING_TIMEOUT_FLOWS):
        bad_flow = _make_spec(
            key=f"tnf.bad_timeout.{idx}",
            network="tnf",
            asset_class="flow",
            kind="flow_res",
            source_vanilla=flow,
            dest_asset=flow,
            bundles=[],
            res_name=flow,
        )
        errors = validate_manifest([bad_flow])
        assert any("conflicting timeout flow" in e for e in errors), flow


def test_validate_manifest_enforces_distinct_cloned_font_identity():
    # Missing font_family -> rejected (M-2118 C1)
    no_fam = _make_spec(
        key="cbs.font.missing_fam",
        network="cbs",
        asset_class="font_ttf",
        kind="res_clone",
        source_vanilla="content/ui/fonts/nordtmedium",
        dest_asset="mu/presentation/cbs/fonts/cbsclock",
        bundles=[FONT_CONFIG_BUNDLE],
        res_name="mu/presentation/cbs/fonts/cbsclock",
        font_family=None,
    )
    assert any("font_family" in e for e in validate_manifest([no_fam]))

    # Vanilla family collision -> rejected
    vanilla_fam = _make_spec(
        key="cbs.font.vanilla_fam",
        network="cbs",
        asset_class="font_ttf",
        kind="res_clone",
        source_vanilla="content/ui/fonts/nordtmedium",
        dest_asset="mu/presentation/cbs/fonts/cbsclock",
        bundles=[FONT_CONFIG_BUNDLE],
        res_name="mu/presentation/cbs/fonts/cbsclock",
        font_family="NordtMedium",
    )
    assert any("collides with vanilla font family" in e for e in validate_manifest([vanilla_fam]))

    # Wrong bundle for cloned font_ttf -> rejected
    wrong_bundle = _make_spec(
        key="cbs.font.wrong_bundle",
        network="cbs",
        asset_class="font_ttf",
        kind="res_clone",
        source_vanilla="content/ui/fonts/nordtmedium",
        dest_asset="mu/presentation/cbs/fonts/cbsclock",
        bundles=[MADDENGAME_BUNDLE],
        res_name="mu/presentation/cbs/fonts/cbsclock",
        font_family="Mu_CBS_Clock",
    )
    assert any(FONT_CONFIG_BUNDLE in e for e in validate_manifest([wrong_bundle]))

    # Duplicate font_family across two cloned fonts -> rejected
    f1 = _make_spec(
        key="cbs.font.one",
        network="cbs",
        asset_class="font_ttf",
        kind="res_clone",
        source_vanilla="content/ui/fonts/nordtmedium",
        dest_asset="mu/presentation/cbs/fonts/clock_one",
        bundles=[FONT_CONFIG_BUNDLE],
        res_name="mu/presentation/cbs/fonts/clock_one",
        font_family="Mu_Shared_Clock",
    )
    f2 = _make_spec(
        key="fox.font.two",
        network="fox",
        asset_class="font_ttf",
        kind="res_clone",
        source_vanilla="content/ui/fonts/nordtmedium",
        dest_asset="mu/presentation/fox/fonts/clock_two",
        bundles=[FONT_CONFIG_BUNDLE],
        res_name="mu/presentation/fox/fonts/clock_two",
        font_family="mu_shared_clock",
    )
    assert any("duplicate cloned font_family" in e for e in validate_manifest([f1, f2]))

    # Distinct cloned font identity -> valid
    f2_ok = _make_spec(
        key="fox.font.two",
        network="fox",
        asset_class="font_ttf",
        kind="res_clone",
        source_vanilla="content/ui/fonts/nordtmedium",
        dest_asset="mu/presentation/fox/fonts/clock_two",
        bundles=[FONT_CONFIG_BUNDLE],
        res_name="mu/presentation/fox/fonts/clock_two",
        font_family="Mu_FOX_Clock",
    )
    assert validate_manifest([f1, f2_ok]) == []


# ---------------------------------------------------------------------------
# generate_default_manifest & JSON round-trip (100% offline)
# ---------------------------------------------------------------------------


def test_generate_default_manifest_offline_closure_and_scope(tmp_path):
    # Must succeed offline even when assets_root is an empty directory
    specs = generate_default_manifest(assets_root=tmp_path)
    assert validate_manifest(specs) == []

    # Exact CBS hud_selective closure counts (OWNED_PRESENTATION_MOD_PLAN §0 S8)
    summary = hud_selective_summary(specs)
    assert summary["cloned_ebx"] == 28
    assert summary["original_identity_ebx"] == 17
    assert summary["added_ebx"] == 45
    assert summary["res"] == 17
    assert summary["chunks"] == 12
    assert summary["reused"] == 5

    # All 5 networks + shared present
    networks = {s.network for s in specs}
    assert networks == {"cbs", "fox", "tnf", "snf", "mnf", "shared"}

    # Build 1B (M-6135) adds the 49 in-place movie/flow specs across 25 approved owner paths;
    # U1R adds the banner-chooser exact edit and four cloned consumers: 226 + 49 + 5 = 280 specs.
    classes = {s.asset_class for s in specs}
    assert classes == {
        "scorebug",
        "font_ttf",
        "font_style",
        "watermark",
        "quarter_card",
        "banner",
        "ticker",
        "movie",
        "flow",
    }

    by_key = {s.key: s for s in specs}
    assert len(specs) == 280
    assert "shared.scorehud_wrapper" in by_key
    assert "shared.rimefontconfig" in by_key
    assert "shared.rimebannerwidgetchooser" in by_key
    for consumer_key in (
        "snf.consumer.scorehud_gameinfo_sn",
        "snf.consumer.endofquarterbanner_sn",
        "mnf.consumer.scorehud_mn_mnp",
        "mnf.consumer.scorehud_mn_mnp_glow",
    ):
        assert consumer_key in by_key
    assert by_key["shared.rimefontconfig"].bundles == []
    flow = by_key["shared.prg_sizzle_flow_p"]
    assert flow.kind == "flow_res"
    assert flow.identity_mode == "in_place"
    assert flow.payload_rel == "r5/primetime_pregame/merged_primetime_candidate.bin"
    assert flow.payload_sha256 == (
        "161d7c03b1bed52b9409428452e0b235fea6d183d8420834f58bd94a71905e8d"
    )
    assert flow.metadata["res_type"] == 3776173233  # 0xE113D4B1
    assert flow.res_name == flow.dest_asset

    # 24 movie EBX `ebx_edit` rows + 24 `movie_chunk` rows across the 24 movie owner paths.
    movie_ebx = [s for s in specs if s.asset_class == "movie" and s.kind == "ebx_edit"]
    movie_chunks = [s for s in specs if s.kind == "movie_chunk"]
    assert len(movie_ebx) == 24
    assert len(movie_chunks) == 24
    assert all(s.network in ("mnf", "snf", "tnf") for s in (*movie_ebx, *movie_chunks))
    assert all(s.identity_mode == "in_place" for s in (*movie_ebx, *movie_chunks))
    assert all(s.payload_rel.startswith("r5/primetime_pregame/") for s in (*movie_ebx, *movie_chunks))
    assert all(s.payload_rel.endswith(".casrecord") for s in (*movie_ebx, *movie_chunks))
    assert all(len(s.payload_sha256) == 64 for s in (*movie_ebx, *movie_chunks))
    assert all(
        s.dest_asset.endswith(f"#chunk:{s.metadata['chunk_guid']}")
        and s.metadata["owner_ebx"] == s.dest_asset.split("#chunk:", 1)[0]
        for s in movie_chunks
    )

    # All 25 approved baseline owner paths are now in-place media overwrites (no baseline gaps);
    # explicit out-of-scope retained-source residuals are documented separately.
    gaps = known_media_gaps()
    gap_paths = known_media_gap_paths()
    assert gaps == [] and gap_paths == []
    residuals = out_of_scope_media_gaps()
    assert {row["id"] for row in residuals} == {
        "low_quality_movie_lookup",
        "day_dusk_movie_variants",
        "postgame_flows",
        "tnf_halftime_flows",
        "shared_generic_replay_wipe",
        "afternoon_cbs_fox_media",
        "mnf_matchup_background",
    }
    assert all(row["category"] and row["reason"] for row in residuals)

    assert sum(1 for s in specs if s.kind == "flow_res") == 1
    assert sum(1 for s in specs if s.kind == "movie_chunk") == 24
    assert sum(1 for s in specs if s.kind == "ebx_edit" and s.asset_class == "movie") == 24
    media_dests = in_place_media_destinations(specs)
    assert media_dests == sorted(
        IN_PLACE_MEDIA_OWNER_PATHS, key=lambda p: (p.lower(), p)
    )
    media_rows = in_place_media_overwrites(specs)
    assert len(media_rows) == 25
    assert {row["file"] for row in media_rows} == set(IN_PLACE_MEDIA_OWNER_PATHS)
    assert all(row["original_path"] == row["file"] for row in media_rows)
    # The allow-list unions the three exact sets: 17 original-identity + 25 in-place media
    # owner paths + the 3 M-6194 exact paths Build 1/U1R actually uses = 45 exact paths
    # (no wildcard/prefix); qa.csv records all 45 rows (17 + 25 + 3).
    from tools.presentation_builder.manifest import exact_path_overwrites, U1R_EXACT_PATH_OVERWRITES
    assert len(original_identity_overwrites(specs)) == 17
    assert len(exact_path_overwrites(specs)) == 3
    allow_paths = allow_list_paths(specs)
    assert len(allow_paths) == 45
    assert allow_paths == sorted(
        set(ORIGINAL_IDENTITY_OVERWRITES)
        | set(IN_PLACE_MEDIA_OWNER_PATHS)
        | {p.lower() for p in U1R_EXACT_PATH_OVERWRITES}
    )
    assert all("*" not in p and "?" not in p for p in allow_paths)

    # The 5 original-identity font rows carry pinned TTF payloads and Font RES type metadata.
    font_orig = [
        s
        for s in specs
        if s.asset_class == "font_ttf"
        and s.kind == "res_clone"
        and s.identity_mode == "original_identity"
    ]
    assert len(font_orig) == 5
    assert {s.dest_asset for s in font_orig} == {
        p for p in ORIGINAL_IDENTITY_OVERWRITES if p.startswith("content/ui/fonts/")
    }
    for spec in font_orig:
        assert spec.payload_rel
        assert len(spec.payload_sha256) == 64
        assert spec.metadata.get("res_type") == 104436933  # 0x063994C5 Font RES
        assert spec.res_name == spec.dest_asset

    # D2 exclusion: zero Team Logos and zero Broadcast Music / Audio
    for spec in specs:
        dest_l = spec.dest_asset.lower()
        src_l = spec.source_vanilla.lower()
        rec_l = (spec.source_recovered or "").lower()
        for prefix in DEFERRED_D2_PREFIXES:
            assert not dest_l.startswith(prefix), f"D2 excluded dest in Build 1: {spec.key}"
            assert not src_l.startswith(prefix), f"D2 excluded source in Build 1: {spec.key}"
            assert not rec_l.startswith(prefix), f"D2 excluded recovered source in Build 1: {spec.key}"


def test_default_manifest_models_vanilla_vs_recovered_baseline_sources():
    """M-5581 + D51 + D52: recovered baseline names are never claimed as vanilla assets;
    72 D51-mapped specs use proven vanilla templates and the last 50 specs are D52
    Mu-owned replacements (15 EBX + 35 textures, no deferred gaps)."""
    from tools.presentation_builder.manifest import (
        RECOVERED_FONT_SOURCE,
        VANILLA_EBX_CLONE_KEYS,
        VANILLA_FONT_TEMPLATE,
        deferred_specs,
        source_summary,
        spec_deferred_reason,
        template_mapping_summary,
    )

    specs = generate_default_manifest()
    assert len(VANILLA_EBX_CLONE_KEYS) == 22
    summary = source_summary(specs)
    assert summary == {
        "vanilla": 181,
        "recovered_mod": 0,
        "recovered_mod_by_kind": {},
        "recovered_media": 49,
        "recovered_media_by_kind": {"ebx_edit": 24, "flow_res": 1, "movie_chunk": 24},
        "owned": 50,
        "owned_by_kind": {"ebx_clone": 15, "texture_clone": 35},
        "owned_by_group": {
            "quarter_card_texture": 13,
            "scorebug_ebx": 13,
            "scorebug_texture_cbs": 12,
            "scorebug_texture_fox": 9,
            "ticker_ebx": 2,
            "ticker_texture": 1,
        },
        "owned_by_asset_class": {"quarter_card": 13, "scorebug": 34, "ticker": 3},
        "template_mapped": 72,
        "template_mapped_by_kind": {"ebx_clone": 72},
        "template_mapped_by_group": {"font_style": 60, "scorebug_ebx": 8, "ticker_ebx": 4},
        "unmapped_by_group": {},
        "deferred": 0,
        "deferred_by_kind": {},
    }
    assert template_mapping_summary(specs)["mapped"] == 72
    assert template_mapping_summary(specs)["unmapped"] == 0
    assert deferred_specs(specs) == []

    by_kind_origin = {}
    for spec in specs:
        by_kind_origin[(spec.kind, spec.source_origin)] = (
            by_kind_origin.get((spec.kind, spec.source_origin), 0) + 1
        )
        if spec.source_origin == "recovered_mod":
            # An unmapped recovered mod-added asset must not claim a vanilla source.
            assert spec.source_vanilla == ""
            assert spec.source_recovered and spec.source_recovered.strip()
            assert spec.payload_rel and spec.payload_sha256
            assert spec_deferred_reason(spec)
        elif spec.source_origin == "recovered_media":
            # Audit-cp M-6160 F2: the 49 Build 1B in-place media specs are third-party recovered
            # payloads, never reported as vanilla. Each records its source mod provenance.
            assert spec.source_vanilla == ""
            assert spec.source_recovered and spec.source_recovered.strip()
            assert spec.payload_rel and len(spec.payload_sha256) == 64
            source = spec.metadata["recovered_media_source"]
            assert source["title"] and source["version"] == "2.3"
            assert source["author"] == "Icicle22" and source["game_build"] == 3468304
            assert spec_deferred_reason(spec) is None
        elif spec.source_origin == "owned":
            owned = spec.metadata["owned_replacement"]
            assert spec.payload_rel == "" and spec.payload_sha256 == ""
            assert spec.source_vanilla.strip()
            assert spec.source_vanilla.strip().lower() != spec.source_recovered.strip().lower()
            assert owned["template"] == spec.source_vanilla
            assert owned["recipe"] in (
                "owned_vanilla_template_clone_v1",
                "procedural_bc7_v1",
            )
            assert owned["recovered_payload_rel"] and len(owned["recovered_payload_sha256"]) == 64
            assert spec_deferred_reason(spec) is None
        else:
            assert spec.source_vanilla.strip()
            assert spec.source_vanilla.strip().lower() != (spec.source_recovered or "").strip().lower()
    assert by_kind_origin.get(("ebx_clone", "recovered_mod"), 0) == 0
    assert by_kind_origin.get(("texture_clone", "recovered_mod"), 0) == 0
    assert by_kind_origin[("ebx_clone", "vanilla")] == 94  # 22 original + 72 D51 mapped
    assert by_kind_origin[("ebx_clone", "owned")] == 15
    assert by_kind_origin[("texture_clone", "owned")] == 35
    assert by_kind_origin[("texture_clone", "vanilla")] == 33
    # Build 1B: 49 approved in-place media specs are recovered third-party payloads.
    assert by_kind_origin[("flow_res", "recovered_media")] == 1
    assert by_kind_origin[("movie_chunk", "recovered_media")] == 24
    assert by_kind_origin[("ebx_edit", "recovered_media")] == 24
    assert by_kind_origin[("ebx_edit", "vanilla")] == 3  # handled ScoreHudWrapper/rimefontconfig/banner-chooser edits
    assert ("flow_res", "vanilla") not in by_kind_origin

    # The 50 font rows use the real vanilla Nordt-Medium template + staged recovered TTF bytes.
    font_res = [s for s in specs if s.kind == "res_clone"]
    assert len(font_res) == 50
    for spec in font_res:
        assert spec.source_origin == "vanilla"
        assert spec.source_vanilla == VANILLA_FONT_TEMPLATE == "content/ui/Fonts/Nordt-Medium"
        assert spec.source_recovered == RECOVERED_FONT_SOURCE == "content/ui/fonts/nordtmedium"
        assert spec.metadata.get("vanilla_template") == VANILLA_FONT_TEMPLATE
        assert spec.payload_rel.endswith(".bin")
        assert len(spec.payload_sha256) == 64

    # The 18 original vanilla ebx_clone keys plus exactly the 72 D51 template-mapped keys.
    mapped_ebx = {
        s.key for s in specs if s.kind == "ebx_clone" and s.metadata.get("vanilla_template_mapping")
    }
    vanilla_ebx = {s.key for s in specs if s.kind == "ebx_clone" and s.source_origin == "vanilla"}
    assert len(mapped_ebx) == 72
    assert vanilla_ebx == set(VANILLA_EBX_CLONE_KEYS) | mapped_ebx
    assert set(VANILLA_EBX_CLONE_KEYS).isdisjoint(mapped_ebx)
    owned_ebx = {s.key for s in specs if s.kind == "ebx_clone" and s.source_origin == "owned"}
    owned_tex = {s.key for s in specs if s.kind == "texture_clone" and s.source_origin == "owned"}
    assert len(owned_ebx) == 15
    assert len(owned_tex) == 35
    assert "cbs.hud_selective.tex.scorehud_mh_darktab_cbs" in owned_tex
    assert "fox.scorebug.scorehud_mh_bottomfade_fox" in owned_tex
    assert "fox.quarter_card.championship_corner_fox" in owned_tex
    assert "cbs.watermark.logo" not in owned_tex

    # M-5590: the 32 vanilla texture payload gaps are closed: 27 Oodle .casrecord
    # chunks + 5 isolated shared-logo rows use the MNF chunk/RES .casrecord pair and a
    # pinned decoded fixture.
    deferred = deferred_specs(specs)
    assert deferred == []
    vanilla_tex = [
        s for s in specs if s.kind == "texture_clone" and s.source_origin == "vanilla"
    ]
    assert len(vanilla_tex) == 33  # 27 CAS chunks + 5 isolated logos + cbs.watermark.logo
    casrecord_tex = [s for s in vanilla_tex if s.payload_rel.endswith(".casrecord")]
    isolated_tex = [s for s in vanilla_tex if s.key.startswith("mnf.isolated_logo.")]
    assert len(casrecord_tex) == 32
    assert len(isolated_tex) == 5
    for spec in casrecord_tex:
        assert spec_deferred_reason(spec) is None
        assert spec.metadata["res_payload_rel"].endswith(".casrecord")
        assert spec.metadata["decoded_payload_rel"].endswith(".bin")
        assert len(spec.metadata["decoded_payload_sha256"]) == 64
    for spec in isolated_tex:
        assert spec.metadata.get("payload_kind") == "texture_chunk_casrecord"
        assert spec.payload_rel == spec.metadata["mnf_chunk_casrecord"]
        assert spec.payload_sha256 == spec.metadata["mnf_chunk_sha256"]
        assert spec.metadata["res_payload_rel"] == spec.metadata["mnf_res_casrecord"]
        assert spec.metadata.get("legacy_res_descriptor_rel", "").endswith(".mnf.bin")
        assert spec.metadata["mnf_chunk_casrecord"].endswith(".casrecord")
        assert spec.metadata["mnf_res_casrecord"].endswith(".casrecord")
        assert spec_deferred_reason(spec) is None


def test_default_manifest_d51_vanilla_template_mapping_matches_pinned_fixture():
    """D51 Option 2: 72 mapped specs use proven vanilla 3495249 templates (no recovered
    payload); D52 later resolved the 50 former unmapped specs as owned replacements."""
    from tools.presentation_builder.manifest import (
        deferred_specs,
        spec_deferred_reason,
        template_mapping_group,
        template_mapping_summary,
    )

    fixture_path = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "dynamic_presentation"
        / "vanilla_template_mapping_3495249.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert fixture["build"] == 3495249
    assert fixture["summary"] == template_mapping_summary(generate_default_manifest())
    assert fixture["summary"]["mapped"] == 72
    assert fixture["summary"]["mapped_by_group"] == {
        "font_style": 60,
        "scorebug_ebx": 8,
        "ticker_ebx": 4,
    }
    assert fixture["summary"]["unmapped"] == 0
    assert fixture["summary"]["unmapped_by_group"] == {}
    assert len(fixture["mapped"]) == 72
    assert fixture["unmapped"] == {}
    template_sources = fixture["vanilla_template_sources"]
    assert template_sources and all(v["kind"] == "ebx" for v in template_sources.values())
    specs = generate_default_manifest()
    spec_by_key = {s.key: s for s in specs}
    mapped_specs = [s for s in specs if s.metadata.get("vanilla_template_mapping")]
    assert {s.key for s in mapped_specs} == set(fixture["mapped"])
    for key, entry in fixture["mapped"].items():
        spec = spec_by_key[key]
        mapping = spec.metadata["vanilla_template_mapping"]
        assert spec.source_origin == "vanilla"
        assert spec.source_vanilla == entry["template"]
        assert spec.source_vanilla in template_sources
        assert template_sources[spec.source_vanilla]["type"] == entry["template_type"]
        assert mapping["template_type"] == entry["template_type"]
        assert mapping["group"] == entry["group"] == template_mapping_group(spec)
        assert mapping["rule"] == entry["rule"]
        assert spec.source_recovered == entry["source_recovered"]
        assert spec.source_vanilla.strip().lower() != spec.source_recovered.strip().lower()
        # No recovered payload remains active or staged for a mapped spec.
        assert spec.payload_rel == "" and spec.payload_sha256 == ""
        assert mapping["recovered_payload_rel"] == entry["recovered_payload_rel"]
        assert len(mapping["recovered_payload_sha256"]) == 64
        assert spec_deferred_reason(spec) is None
    assert deferred_specs(specs) == []
    assert len(fixture["mapped"]) + len(fixture.get("unmapped", {})) == 72


def test_default_manifest_d52_owned_replacements_match_pinned_fixture():
    """D52: all 50 residual P8-13 specs are Mu-owned replacements with a real vanilla
    structural template, authored/generated recipe metadata and pinned generated DDS SHAs."""
    from tools.presentation_builder.manifest import source_summary
    from tools.presentation_builder.owned import generate_owned_texture_dds

    fixture_path = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "dynamic_presentation"
        / "owned_replacements_3495249.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert fixture["build"] == 3495249
    specs = generate_default_manifest()
    owned_specs = [s for s in specs if s.source_origin == "owned"]
    assert len(owned_specs) == 50
    assert {s.key for s in owned_specs} == set(fixture["owned"])
    sources = fixture["vanilla_template_sources"]
    assert len(sources) >= 20
    assert all(v["kind"] == "ebx" for v in sources.values())
    summary = source_summary(specs)
    assert fixture["summary"]["total"] == 50
    assert fixture["summary"]["owned_by_kind"] == summary["owned_by_kind"]
    assert fixture["summary"]["owned_by_group"] == summary["owned_by_group"]
    assert fixture["summary"]["owned_by_asset_class"] == summary["owned_by_asset_class"]
    assert fixture["summary"]["reclassified_texture_assets"] == 11
    assert fixture["summary"]["pc_readback_required"] == 15
    assert fixture["summary"]["owned_by_kind"] == {"ebx_clone": 15, "texture_clone": 35}

    reclassified = 0
    for key, entry in fixture["owned"].items():
        spec = next(s for s in owned_specs if s.key == key)
        owned = spec.metadata["owned_replacement"]
        assert spec.source_origin == "owned"
        assert spec.kind == entry["kind"]
        assert spec.network == entry["network"]
        assert spec.asset_class == entry["asset_class"]
        assert spec.dest_asset == entry["dest_asset"]
        assert spec.source_vanilla == entry["template"]
        assert spec.source_vanilla in sources
        assert sources[spec.source_vanilla]["type"] == entry["template_type"]
        assert spec.source_recovered == entry["source_recovered"]
        assert spec.source_vanilla.strip().lower() != spec.source_recovered.strip().lower()
        # No recovered payload is staged or imported for an owned spec.
        assert spec.payload_rel == "" and spec.payload_sha256 == ""
        assert owned["template"] == entry["template"]
        assert owned["template_type"] == entry["template_type"]
        assert owned["group"] == entry["group"]
        assert owned["recipe"] == entry["recipe"]
        assert owned["rule"] == entry["rule"]
        assert owned["recovered_payload_rel"] == entry["recovered_payload_rel"]
        assert owned["recovered_payload_sha256"] == entry["recovered_payload_sha256"]
        assert owned["pc_readback_required"] == entry["pc_readback_required"]
        assert owned["pc_evidence"] == entry["pc_evidence"]
        assert owned["notes"] == entry["notes"]
        if spec.kind == "texture_clone":
            assert owned["width"] == entry["width"]
            assert owned["height"] == entry["height"]
            assert owned["pixel_format"] == entry["pixel_format"] == 66
            assert owned["pixel_format_name"] == entry["pixel_format_name"] == "BC7_UNORM"
            assert owned["dxgi_format"] == entry["dxgi_format"] == 98
            assert owned["mip_count"] == entry["mip_count"] == 1
            assert owned["art"] == entry["art"]
            assert owned["asset_sha256"] == entry["asset_sha256"]
            assert entry["asset_bytes"] == len(generate_owned_texture_dds(key))
            assert hashlib.sha256(generate_owned_texture_dds(key)).hexdigest() == entry["asset_sha256"]
            if entry.get("reclassified_from_kind") == "ebx_clone":
                reclassified += 1
                assert entry["recovered_payload_rel"].endswith(".ebx")
                assert owned["recovered_asset_type"] == "TextureAsset"
                assert owned["width"] in (960, 276)
                assert owned["height"] in (220, 224)
        else:
            assert spec.kind == "ebx_clone"
            assert owned["recipe"] == "owned_vanilla_template_clone_v1"
    assert reclassified == 11


def test_validate_manifest_gates_owned_provenance_and_metadata():
    from tools.presentation_builder.manifest import AssetSpec

    specs = generate_default_manifest()
    owned_ebx = next(s for s in specs if s.source_origin == "owned" and s.kind == "ebx_clone")
    owned_tex = next(s for s in specs if s.source_origin == "owned" and s.kind == "texture_clone")
    assert validate_manifest([owned_ebx]) == []
    assert validate_manifest([owned_tex]) == []

    def copy(spec: AssetSpec, **overrides) -> AssetSpec:
        data = {**spec.__dict__}
        data["metadata"] = json.loads(json.dumps(spec.metadata))
        data.update(overrides)
        return AssetSpec(**data)

    errors = validate_manifest([copy(owned_ebx, metadata={})])
    assert any("requires metadata['owned_replacement']" in e for e in errors), errors

    bad_ebx_meta = json.loads(json.dumps(owned_ebx.metadata))
    bad_ebx_meta["owned_replacement"]["template"] = "UI/Screen/InGame/OtherTemplate"
    errors = validate_manifest([copy(owned_ebx, metadata=bad_ebx_meta)])
    assert any("must match source_vanilla" in e for e in errors), errors

    pinned = copy(owned_ebx, payload_rel="r5/cbs/decoded/x.ebx", payload_sha256=_sha256_bytes(b"x"))
    errors = validate_manifest([pinned])
    assert any("must not pin a recovered payload" in e for e in errors), errors

    repeated = copy(owned_ebx, source_vanilla=owned_ebx.source_recovered)
    errors = validate_manifest([repeated])
    assert any("must not repeat the recovered baseline name" in e for e in errors), errors

    bad_tex_meta = json.loads(json.dumps(owned_tex.metadata))
    bad_tex_meta["owned_replacement"]["asset_sha256"] = "not-a-sha"
    errors = validate_manifest([copy(owned_tex, metadata=bad_tex_meta)])
    assert any("64-hex 'asset_sha256'" in e for e in errors), errors

    bad_tex_pixel = json.loads(json.dumps(owned_tex.metadata))
    bad_tex_pixel["owned_replacement"]["pixel_format"] = 999
    errors = validate_manifest([copy(owned_tex, metadata=bad_tex_pixel)])
    assert any("not a known RenderFormat" in e for e in errors), errors

    bad_group = json.loads(json.dumps(owned_ebx.metadata))
    bad_group["owned_replacement"]["group"] = "mystery"
    errors = validate_manifest([copy(owned_ebx, metadata=bad_group)])
    assert any("'owned_replacement.group'" in e for e in errors), errors


def test_stage_assets_generates_deterministic_owned_bc7_dds(tmp_path):
    """Owned texture specs stage as deterministic BC7_UNORM mip-1 DX10 DDS from recipes."""
    from tools.presentation_builder.texture import texture_res_info

    specs = generate_default_manifest()
    owned_tex = next(
        s for s in specs
        if s.key == "fox.scorebug.scorehud_mh_bottomfade_fox"
    )
    assert owned_tex.source_origin == "owned"
    assert owned_tex.kind == "texture_clone"
    receipt_a = stage_assets([owned_tex], tmp_path / "a")
    receipt_b = stage_assets([owned_tex], tmp_path / "b")
    assert receipt_a["owned_generated_count"] == 1
    assert receipt_a["converted_count"] == 0
    assert receipt_a["baseline_count"] == 0
    assert receipt_a["deferred_count"] == 0
    entry = receipt_a["entries"][0]
    assert entry["source"] == "owned_generated"
    assert entry["owned_generated"] is True
    assert entry["source_path"] is None
    assert entry["staged_path"].endswith("fox.scorebug.scorehud_mh_bottomfade_fox.dds")
    assert entry["staged_sha256"] == owned_tex.metadata["owned_replacement"]["asset_sha256"]
    assert entry["conversion"]["format"] == "dds"
    assert entry["conversion"]["pixel_format"] == "BC7_UNORM"
    assert entry["conversion"]["width"] == 512
    assert entry["conversion"]["height"] == 128
    assert entry["conversion"]["mips"] == 1
    assert entry["conversion"]["decoder"] == "owned-procedural-bc7-v1"
    # deterministic bytes across runs
    entry_b = receipt_b["entries"][0]
    assert entry_b["staged_sha256"] == entry["staged_sha256"]
    assert Path(entry["staged_path"]).read_bytes() == Path(entry_b["staged_path"]).read_bytes()
    # valid DX10 DDS header (DDS magic + width/height/dxgi 98) and BC7 block payload size
    data = Path(entry["staged_path"]).read_bytes()
    assert data[:4] == b"DDS "
    assert struct.unpack_from("<II", data, 12) == (128, 512)  # height, width
    assert struct.unpack_from("<I", data, 28)[0] == 1  # mip count
    assert data[84:88] == b"DX10"
    assert struct.unpack_from("<I", data, 128)[0] == 98  # DXGI_FORMAT_BC7_UNORM
    assert len(data) == 148 + (512 // 4) * (128 // 4) * 16

    # A mismatched generated-DDS pin is refused before any staged file is trusted.
    bad_meta = json.loads(json.dumps(owned_tex.metadata))
    bad_meta["owned_replacement"]["asset_sha256"] = "0" * 64
    bad_spec = AssetSpec(**{**owned_tex.__dict__, "metadata": bad_meta})
    with pytest.raises(StagingError, match="SHA-256 mismatch"):
        stage_assets([bad_spec], tmp_path / "bad")


def test_bc7_mode6_solid_block_layout_and_palette_parity():
    """The owned BC7 mode-6 encoder sets the 7-bit mode prefix, paired endpoints, p-bits,
    and leaves the 63 index bits zero; mixed-parity channels are refused."""
    from tools.presentation_builder.owned import encode_bc7_mode6_solid_block

    block = encode_bc7_mode6_solid_block((10, 22, 46, 254))
    assert len(block) == 16
    # LSB-first 7-bit mode 6 is 0b1000000 = 0x40 in the first byte (bit 6 set)
    assert block[0] & 0x7F == 0x40
    with pytest.raises(ValueError):
        encode_bc7_mode6_solid_block((11, 22, 46, 254))


def test_validate_manifest_gates_d51_mapping_provenance_and_metadata():
    from tools.presentation_builder.manifest import AssetSpec

    mapped = AssetSpec(
        key="cbs.d51.example",
        network="cbs",
        asset_class="scorebug",
        kind="ebx_clone",
        source_vanilla="UI/Screen/InGame/ScoreHud/EATheme/CustomHud/MaddenHero/ScoreHud_Flag_MH",
        dest_asset="mu/presentation/cbs/example_flag",
        bundles=[MADDENGAME_BUNDLE],
        payload_rel="",
        payload_sha256="",
        identity_mode="cloned",
        source_origin="vanilla",
        source_recovered="ui/screen/ingame/scorehud/example_flag_cbs",
        metadata={
            "vanilla_template_mapping": {
                "group": "scorebug_ebx",
                "rule": "vanilla counterpart",
                "template_type": "RimeWidgetBlueprint",
                "recovered_payload_rel": "r5/cbs/decoded/example.ebx",
                "recovered_payload_sha256": "0" * 64,
            }
        },
    )
    assert validate_manifest([mapped]) == []

    same_name = AssetSpec(
        **{**mapped.__dict__, "source_vanilla": mapped.source_recovered}
    )
    errors = validate_manifest([same_name])
    assert any("must not repeat the recovered baseline name" in e for e in errors), errors

    bad_mapping = AssetSpec(
        **{
            **mapped.__dict__,
            "metadata": {"vanilla_template_mapping": {"group": "scorebug_ebx"}},
        }
    )
    errors = validate_manifest([bad_mapping])
    assert any("'rule'" in e for e in errors)
    assert any("'template_type'" in e for e in errors)
    assert any("'recovered_payload_rel'" in e for e in errors)


def test_validate_manifest_enforces_source_origin_fields():
    from tools.presentation_builder.manifest import AssetSpec

    valid_recovered = AssetSpec(
        key="cbs.recovered.example",
        network="cbs",
        asset_class="font_style",
        kind="ebx_clone",
        source_vanilla="",
        dest_asset="mu/presentation/cbs/fontstyles/example",
        bundles=[MADDENGAME_BUNDLE],
        payload_rel="r5/cbs/decoded/example.ebx",
        payload_sha256=_sha256_bytes(b"recovered-ebx"),
        identity_mode="cloned",
        source_origin="recovered_mod",
        source_recovered="content/ui/artstyleguide/fontstyles/broadcastpackages/example",
    )
    assert validate_manifest([valid_recovered]) == []

    bad_vanilla_claim = AssetSpec(
        **{
            **valid_recovered.__dict__,
            "source_vanilla": "content/ui/artstyleguide/fontstyles/broadcastpackages/example",
        }
    )
    errors = validate_manifest([bad_vanilla_claim])
    assert any("must not claim a vanilla asset" in e for e in errors), errors

    missing_recovered = AssetSpec(**{**valid_recovered.__dict__, "source_recovered": None})
    assert any("requires a non-empty 'source_recovered'" in e for e in validate_manifest([missing_recovered]))

    missing_payload = AssetSpec(
        **{**valid_recovered.__dict__, "payload_rel": "", "payload_sha256": ""}
    )
    errors = validate_manifest([missing_payload])
    assert any("requires a pinned recovered 'payload_rel'" in e for e in errors)

    bad_origin = AssetSpec(**{**valid_recovered.__dict__, "source_origin": "mystery"})
    assert any("invalid source_origin" in e for e in validate_manifest([bad_origin]))


def test_validate_manifest_gates_texture_import_owned_prefix():
    from tools.presentation_builder.manifest import AssetSpec

    good = AssetSpec(
        key="fox.watermark.logo",
        network="fox",
        asset_class="watermark",
        kind="texture_import",
        source_vanilla="presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1",
        dest_asset="mu/presentation/fox/watermark/easportslogo_fox",
        bundles=[MADDENGAME_BUNDLE],
        payload_rel="r4/applied_assets/applied_fox_watermark.dds",
        payload_sha256=_sha256_bytes(b"DDS "),
        res_name="mu/presentation/fox/watermark/easportslogo_fox",
    )
    assert validate_manifest([good]) == []
    bad = AssetSpec(
        **{**good.__dict__, "dest_asset": "presentation/banners/screens/maddenhero/textures/watermark/easportslogo_fox"}
    )
    errors = validate_manifest([bad])
    assert any("texture_import dest_asset" in e and "mu/presentation/" in e for e in errors), errors
    bad_res = AssetSpec(**{**good.__dict__, "res_name": "presentation/other/res"})
    assert any("texture_import res_name" in e for e in validate_manifest([bad_res]))


def test_generate_default_manifest_json_roundtrip(tmp_path):
    manifest_file = tmp_path / "mu_presentation_manifest.json"
    specs = generate_default_manifest(out_path=manifest_file)
    assert manifest_file.is_file()

    reloaded = load_manifest(manifest_file)
    assert reloaded == specs
    assert validate_manifest(reloaded) == []

    # Determinism: re-saving produces byte-identical JSON
    second_file = tmp_path / "mu_presentation_manifest_2.json"
    save_manifest(reloaded, second_file)
    assert manifest_file.read_text(encoding="utf-8") == second_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# stage_assets (100% synthetic with tmp_path)
# ---------------------------------------------------------------------------


def test_stage_assets_baseline_override_and_structural(tmp_path):
    assets_root = tmp_path / "assets"
    baseline_bytes = b"DDS-BASELINE-PAYLOAD-001"
    baseline_rel = "r5/cbs/decoded/tex_001.bin"
    baseline_file = assets_root / baseline_rel
    baseline_file.parent.mkdir(parents=True, exist_ok=True)
    baseline_file.write_bytes(baseline_bytes)

    sfnt_bytes = _build_minimal_sfnt("MuCustomClock")
    font_rel = "r5/cbs/decoded/font_clock.bin"
    font_file = assets_root / font_rel
    font_file.write_bytes(sfnt_bytes)

    override_bytes = b"CUSTOM-ARTWORK-OVERRIDE-DDS"
    override_file = tmp_path / "custom_watermark.dds"
    override_file.write_bytes(override_bytes)

    specs = [
        _make_spec(
            key="cbs.scorebug.tex_001",
            payload_rel=baseline_rel,
            payload_sha256=_sha256_bytes(baseline_bytes),
        ),
        _make_spec(
            key="cbs.font.clock",
            network="cbs",
            asset_class="font_ttf",
            kind="res_clone",
            source_vanilla="content/ui/fonts/nordtmedium",
            dest_asset="mu/presentation/cbs/fonts/clock",
            bundles=[FONT_CONFIG_BUNDLE],
            payload_rel=font_rel,
            payload_sha256=_sha256_bytes(sfnt_bytes),
            res_name="mu/presentation/cbs/fonts/clock",
            font_family="Mu_CBS_Clock",
        ),
        _make_spec(
            key="fox.watermark.logo",
            network="fox",
            asset_class="watermark",
            kind="texture_import",
            source_vanilla="presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1",
            dest_asset="mu/presentation/fox/watermark/easportslogo_fox",
            bundles=[MADDENGAME_BUNDLE, WATERMARK_BRT_BUNDLE],
            payload_rel="r4/applied_assets/missing_if_not_overridden.dds",
            payload_sha256=_sha256_bytes(b"original-baseline-bytes"),
            swap_override=str(override_file),
            res_name="mu/presentation/fox/watermark/easportslogo_fox",
        ),
        _make_spec(
            key="shared.rimefontconfig",
            network="shared",
            asset_class="font_ttf",
            kind="ebx_edit",
            source_vanilla="global/rime/rimefontconfig",
            dest_asset="global/rime/rimefontconfig",
            bundles=[],
            payload_rel="",
            payload_sha256="",
            res_name=None,
            identity_mode="in_place",
        ),
    ]

    work_dir = tmp_path / "work"
    receipt = stage_assets(specs, work_dir, assets_root=assets_root)

    assert receipt["total_specs"] == 4
    assert receipt["staged_files"] == 3
    assert receipt["baseline_count"] == 2
    assert receipt["override_count"] == 1
    assert receipt["structural_count"] == 1

    receipt_path = work_dir / "staging_receipt.json"
    assert receipt_path.is_file()
    saved = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert saved["staged_files"] == 3

    by_key = {entry["key"]: entry for entry in saved["entries"]}
    assert by_key["cbs.scorebug.tex_001"]["source"] == "baseline"
    assert Path(by_key["cbs.scorebug.tex_001"]["staged_path"]).read_bytes() == baseline_bytes

    assert by_key["cbs.font.clock"]["source"] == "baseline"
    assert by_key["cbs.font.clock"]["sfnt_embedded_family"] == "MuCustomClock"
    assert read_sfnt_family_name(sfnt_bytes) == "MuCustomClock"

    assert by_key["fox.watermark.logo"]["source"] == "override"
    assert by_key["fox.watermark.logo"]["sha256"] == _sha256_bytes(override_bytes)
    assert Path(by_key["fox.watermark.logo"]["staged_path"]).read_bytes() == override_bytes

    assert by_key["shared.rimefontconfig"]["source"] == "vanilla_structural"
    assert by_key["shared.rimefontconfig"]["staged_path"] is None


def test_stage_assets_copies_and_verifies_the_five_original_identity_font_payloads(tmp_path):
    """The 5 hud_selective Font RES rows stage their TTF bytes with the manifest SHA-256."""
    assets_root = tmp_path / "assets"
    font_dests = [p for p in ORIGINAL_IDENTITY_OVERWRITES if p.startswith("content/ui/fonts/")]
    assert len(font_dests) == 5
    specs: list[AssetSpec] = []
    expected_bytes: dict[str, bytes] = {}
    for dest in font_dests:
        stem = dest.rsplit("/", 1)[-1]
        payload = _build_minimal_sfnt(f"Mu_CBS_{stem}")
        rel = f"r5/cbs/decoded/{stem}.bin"
        payload_file = assets_root / rel
        payload_file.parent.mkdir(parents=True, exist_ok=True)
        payload_file.write_bytes(payload)
        expected_bytes[dest] = payload
        specs.append(
            _make_spec(
                key=f"cbs.hud_selective.font.{stem}",
                network="cbs",
                asset_class="font_ttf",
                kind="res_clone",
                source_vanilla="content/ui/fonts/nordtmedium",
                dest_asset=dest,
                bundles=[FONT_CONFIG_BUNDLE],
                payload_rel=rel,
                payload_sha256=_sha256_bytes(payload),
                res_name=dest,
                font_family=f"Mu_CBS_{stem}",
                identity_mode="original_identity",
                metadata={"closure": "hud_selective", "has_res": True, "res_type": 104436933},
            )
        )
    assert validate_manifest(specs) == []
    work_dir = tmp_path / "work"
    receipt = stage_assets(specs, work_dir, assets_root=assets_root)
    assert receipt["total_specs"] == 5
    assert receipt["staged_files"] == 5
    assert receipt["structural_count"] == 0
    by_key = {entry["key"]: entry for entry in receipt["entries"]}
    for spec in specs:
        entry = by_key[spec.key]
        staged_path = Path(entry["staged_path"])
        assert staged_path.is_file()
        assert staged_path.read_bytes() == expected_bytes[spec.dest_asset]
        assert entry["sha256"] == spec.payload_sha256
        assert sha256_file(staged_path) == spec.payload_sha256
        assert entry["sfnt_embedded_family"] == f"Mu_CBS_{spec.dest_asset.rsplit('/', 1)[-1]}"
        assert entry["staged_rel"].startswith("staged/cbs/font_ttf/")


@pytest.mark.skipif(
    not (
        Path(__file__).resolve().parents[1]
        / "verify_output/dynamic_presentation/2026-11-01/r5/primetime_pregame"
    ).is_dir(),
    reason="retained primetime research payloads are git-ignored",
)
def test_stage_default_manifest_media_payloads_verify_and_copy_research_files(tmp_path):
    """Build 1B stages all 49 approved movie/flow specs from the retained r5 research payloads."""
    specs = generate_default_manifest()
    media_specs = [
        s
        for s in specs
        if s.kind in ("flow_res", "movie_chunk")
        or (s.kind == "ebx_edit" and s.asset_class == "movie")
    ]
    assert len(media_specs) == 49
    receipt = stage_assets(media_specs, tmp_path / "work")
    assert receipt["total_specs"] == 49
    assert receipt["staged_files"] == 49
    assert receipt["baseline_count"] == 49
    assert receipt["override_count"] == 0
    assert receipt["structural_count"] == 0
    assert receipt["converted_count"] == 0
    assert receipt["owned_generated_count"] == 0
    assert receipt["deferred_count"] == 0
    entries = {entry["key"]: entry for entry in receipt["entries"]}
    assert len(entries) == 49
    for spec in media_specs:
        entry = entries[spec.key]
        assert entry["source"] == "baseline"
        assert entry["sha256"] == spec.payload_sha256
        staged_path = Path(entry["staged_path"])
        assert staged_path.is_file()
        assert sha256_file(staged_path) == spec.payload_sha256
        assert entry["dest_asset"] == spec.dest_asset
    flow_entry = entries["shared.prg_sizzle_flow_p"]
    assert flow_entry["staged_path"].endswith(".bin")
    assert flow_entry["bytes"] == 17948
    for spec in media_specs:
        if spec.kind == "movie_chunk" or (
            spec.kind == "ebx_edit" and spec.asset_class == "movie"
        ):
            assert entries[spec.key]["staged_path"].endswith(".casrecord")


def test_stage_assets_raises_on_sha256_mismatch(tmp_path):
    assets_root = tmp_path / "assets"
    payload_rel = "r5/cbs/decoded/corrupt.bin"
    payload_file = assets_root / payload_rel
    payload_file.parent.mkdir(parents=True, exist_ok=True)
    payload_file.write_bytes(b"corrupted-bytes")

    spec = _make_spec(
        key="cbs.scorebug.corrupt",
        payload_rel=payload_rel,
        payload_sha256=_sha256_bytes(b"expected-good-bytes"),
    )

    work_dir = tmp_path / "work"
    with pytest.raises(StagingError) as exc_info:
        stage_assets([spec], work_dir, assets_root=assets_root)

    assert "SHA-256 mismatch" in str(exc_info.value)
    assert len(exc_info.value.mismatches) == 1
    assert exc_info.value.mismatches[0]["key"] == "cbs.scorebug.corrupt"
    assert not (work_dir / "staging_receipt.json").exists()


def test_stage_assets_raises_on_missing_payload_and_missing_override(tmp_path):
    assets_root = tmp_path / "empty_assets"
    assets_root.mkdir()

    specs = [
        _make_spec(
            key="cbs.scorebug.missing_baseline",
            dest_asset="mu/presentation/cbs/missing_a",
            res_name="mu/presentation/cbs/missing_a",
            payload_rel="r5/cbs/decoded/does_not_exist.bin",
        ),
        _make_spec(
            key="fox.watermark.missing_override",
            network="fox",
            dest_asset="mu/presentation/fox/missing_b",
            res_name="mu/presentation/fox/missing_b",
            swap_override=str(tmp_path / "nonexistent_override.dds"),
        ),
    ]

    with pytest.raises(StagingError) as exc_info:
        stage_assets(specs, tmp_path / "work", assets_root=assets_root)

    assert len(exc_info.value.missing) == 2
    assert any("cbs.scorebug.missing_baseline" in m for m in exc_info.value.missing)
    assert any("fox.watermark.missing_override" in m for m in exc_info.value.missing)


def test_default_assets_root_respects_env_var(monkeypatch, tmp_path):
    custom = tmp_path / "custom_assets"
    monkeypatch.setenv("MU_PRESENTATION_ASSETS", str(custom))
    assert default_assets_root() == custom

    monkeypatch.delenv("MU_PRESENTATION_ASSETS", raising=False)
    assert default_assets_root(repo_root=tmp_path) == (
        tmp_path / "verify_output" / "dynamic_presentation" / "2026-11-01"
    )


def test_stage_assets_rejects_invalid_manifest_and_duplicate_shared_pair(tmp_path):
    bad = _make_spec(network="not_a_network")
    with pytest.raises(StagingError) as exc_info:
        stage_assets([bad], tmp_path / "work", assets_root=tmp_path)
    assert exc_info.value.validation_errors

    # Intentional shared target: distinct networks allowed, but third spec duplicating
    # second spec's (network, kind) must be rejected.
    w1 = _make_spec(
        key="cbs.wrapper.1",
        network="cbs",
        kind="ebx_edit",
        source_vanilla="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        dest_asset="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        payload_rel="",
        payload_sha256="",
        res_name=None,
        identity_mode="in_place",
    )
    w2 = _make_spec(
        key="fox.wrapper.1",
        network="fox",
        kind="ebx_edit",
        source_vanilla="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        dest_asset="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        payload_rel="",
        payload_sha256="",
        res_name=None,
    )
    w3 = _make_spec(
        key="fox.wrapper.dup",
        network="fox",
        kind="ebx_edit",
        source_vanilla="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        dest_asset="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
        payload_rel="",
        payload_sha256="",
        res_name=None,
    )
    assert any("duplicate shared dest_asset" in e for e in validate_manifest([w1, w2, w3]))


def _texture_res_descriptor(
    width: int,
    height: int,
    *,
    mip_count: int = 1,
    pixel_format: int = 66,
    chunk_size: int | None = None,
) -> bytes:
    data = bytearray(184)
    struct.pack_into("<i", data, 0x0C, pixel_format)  # RenderFormat id (66 = BC7_UNORM)
    struct.pack_into("<H", data, 0x16, width)
    struct.pack_into("<H", data, 0x18, height)
    struct.pack_into("<H", data, 0x1A, 1)
    struct.pack_into("<H", data, 0x1C, 1)
    data[0x1E] = mip_count
    data[0x1F] = 0
    data[0x28:0x38] = bytes.fromhex("2a6f1303cbb931f6d4b50b0f30693059")
    expected = texture_mip_chain_bytes(width, height, mip_count, pixel_format)
    struct.pack_into("<I", data, 0x38, expected)
    struct.pack_into("<I", data, 0x74, expected if chunk_size is None else chunk_size)
    return bytes(data)


def test_stage_assets_converts_raw_texture_chunk_bin_to_deterministic_dds(tmp_path):
    from tools.presentation_builder.stage import (
        should_convert_raw_chunk_texture,
        should_convert_texture_chunk,
        staged_payload_suffix,
        texture_res_dimensions,
    )
    from tools.presentation_builder.texture import build_dds_data

    assets_root = tmp_path / "assets"
    width, height = 4, 4
    chunk = bytes(range(16))  # one 4x4 BC7 block
    chunk_rel = "r5/cbs/decoded/texture_chunk.bin"
    res_rel = "r5/cbs/decoded/texture_res.bin"
    (assets_root / chunk_rel).parent.mkdir(parents=True, exist_ok=True)
    (assets_root / chunk_rel).write_bytes(chunk)
    (assets_root / res_rel).write_bytes(_texture_res_descriptor(width, height))
    spec = _make_spec(
        key="cbs.scorebug.raw_chunk_tex",
        payload_rel=chunk_rel,
        payload_sha256=_sha256_bytes(chunk),
        metadata={"res_payload_rel": res_rel},
    )
    assert should_convert_raw_chunk_texture(spec) is True
    assert should_convert_texture_chunk(spec) is True
    assert staged_payload_suffix(spec) == ".dds"
    assert texture_res_dimensions(_texture_res_descriptor(width, height)) == (width, height)

    expected_dds = build_dds_data(width, height, 1, 66, chunk)
    assert expected_dds.startswith(b"DDS ")
    assert struct.unpack_from("<II", expected_dds, 12) == (height, width)
    assert struct.unpack_from("<II", expected_dds, 128) == (98, 3)  # BC7_UNORM, TEXTURE2D
    assert expected_dds[148:] == chunk

    work_dir = tmp_path / "work"
    receipt = stage_assets([spec], work_dir, assets_root=assets_root)
    assert receipt["converted_count"] == 1
    entry = receipt["entries"][0]
    assert entry["key"] == spec.key
    assert entry["staged_path"].endswith(".dds")
    assert entry["staged_rel"].endswith(".dds")
    assert Path(entry["staged_path"]).read_bytes() == expected_dds
    assert entry["sha256"] == _sha256_bytes(chunk) == spec.payload_sha256
    assert entry["staged_sha256"] == _sha256_bytes(expected_dds)
    assert entry["converted"] is True
    assert entry["conversion"] == {
        "format": "dds",
        "pixel_format": "BC7_UNORM",
        "dxgi_format": 98,
        "width": width,
        "height": height,
        "mips": 1,
        "source_bytes": len(chunk),
        "source_sha256": _sha256_bytes(chunk),
        "decoded_bytes": len(chunk),
        "decoded_sha256": _sha256_bytes(chunk),
        "res_payload_rel": res_rel,
        "res_sha256": _sha256_bytes(_texture_res_descriptor(width, height)),
        "staged_bytes": len(expected_dds),
        "staged_sha256": _sha256_bytes(expected_dds),
        "decoder": "raw-chunk",
    }
    assert sha256_file(entry["staged_path"]) == entry["staged_sha256"]
    # Deterministic across a second stage into another directory.
    receipt2 = stage_assets([spec], tmp_path / "work2", assets_root=assets_root)
    assert Path(receipt2["entries"][0]["staged_path"]).read_bytes() == expected_dds


def test_stage_assets_rejects_raw_texture_chunk_size_mismatch(tmp_path):
    assets_root = tmp_path / "assets"
    chunk_rel = "r5/cbs/decoded/short.bin"
    res_rel = "r5/cbs/decoded/res.bin"
    (assets_root / chunk_rel).parent.mkdir(parents=True, exist_ok=True)
    (assets_root / chunk_rel).write_bytes(b"\x00\x01\x02")
    (assets_root / res_rel).write_bytes(_texture_res_descriptor(4, 4))
    spec = _make_spec(
        key="cbs.scorebug.short_chunk",
        payload_rel=chunk_rel,
        payload_sha256=_sha256_bytes(b"\x00\x01\x02"),
        metadata={"res_payload_rel": res_rel},
    )
    with pytest.raises(StagingError, match="texture chunk"):
        stage_assets([spec], tmp_path / "work", assets_root=assets_root)
    assert not (tmp_path / "work" / "staging_receipt.json").exists()


def test_stage_assets_converts_oodle_casrecord_with_pinned_decoded_fixture(tmp_path):
    from tools.presentation_builder.stage import (
        should_convert_texture_chunk,
        staged_payload_suffix,
    )

    assets_root = tmp_path / "assets"
    decoded = bytes(range(16))
    # Synthetic Oodle-style CAS record: one block (codec 0x11) declaring 16 decoded bytes.
    oodle_body = b"\xde\xad\xbe\xef"
    cas_chunk = (
        struct.pack(">IHH", 16, 0x1100, len(oodle_body)) + oodle_body
    )
    res_desc = _texture_res_descriptor(4, 4)
    cas_res = struct.pack(">IHH", 184, 0x0000, 184) + res_desc
    chunk_rel = "r5/primetime_pregame/mnf_source_graphics/example.casrecord"
    res_rel = "r5/primetime_pregame/mnf_source_graphics/example_res.casrecord"
    decoded_rel = "r5/primetime_pregame/mnf_source_graphics/decoded/example.bin"
    (assets_root / chunk_rel).parent.mkdir(parents=True, exist_ok=True)
    (assets_root / decoded_rel).parent.mkdir(parents=True, exist_ok=True)
    (assets_root / chunk_rel).write_bytes(cas_chunk)
    (assets_root / res_rel).write_bytes(cas_res)
    (assets_root / decoded_rel).write_bytes(decoded)
    spec = _make_spec(
        key="mnf.branding.example_cas",
        network="mnf",
        payload_rel=chunk_rel,
        payload_sha256=_sha256_bytes(cas_chunk),
        metadata={
            "res_payload_rel": res_rel,
            "decoded_payload_rel": decoded_rel,
            "decoded_payload_sha256": _sha256_bytes(decoded),
        },
    )
    assert should_convert_texture_chunk(spec) is True
    assert staged_payload_suffix(spec) == ".dds"
    receipt = stage_assets([spec], tmp_path / "work", assets_root=assets_root)
    entry = receipt["entries"][0]
    assert receipt["converted_count"] == 1
    assert entry["staged_path"].endswith(".dds")
    conversion = entry["conversion"]
    assert conversion["format"] == "dds"
    assert conversion["pixel_format"] == "BC7_UNORM"
    assert conversion["dxgi_format"] == 98
    assert conversion["decoder"] == "casrecord+oo2core-fixture"
    assert conversion["cas_blocks"] == 1
    assert conversion["cas_codecs"] == ["0x11"]
    assert conversion["decoded_sha256"] == _sha256_bytes(decoded)
    assert conversion["source_sha256"] == _sha256_bytes(cas_chunk)
    assert Path(entry["staged_path"]).read_bytes().startswith(b"DDS ")
    assert Path(entry["staged_path"]).read_bytes()[148:] == decoded

    # Missing or tampered decoded fixtures fail closed instead of writing raw bytes.
    bad_sha = _make_spec(
        key="mnf.branding.example_bad_sha",
        network="mnf",
        payload_rel=chunk_rel,
        payload_sha256=_sha256_bytes(cas_chunk),
        metadata={
            **spec.metadata,
            "decoded_payload_sha256": "0" * 64,
        },
    )
    with pytest.raises(StagingError, match="decoded CAS fixture SHA-256 mismatch"):
        stage_assets([bad_sha], tmp_path / "work_bad_sha", assets_root=assets_root)
    (assets_root / decoded_rel).unlink()
    with pytest.raises(StagingError, match="decoded CAS fixture missing"):
        stage_assets([spec], tmp_path / "work_missing", assets_root=assets_root)


def test_stage_assets_records_payload_gaps_without_converting(tmp_path):
    from tools.presentation_builder.manifest import spec_deferred_reason

    assets_root = tmp_path / "assets"
    cas_rel = "r5/primetime_pregame/mnf_source_graphics/example.casrecord"
    payload = b"\x00\x01\x00\x00\x11\x70\x00\x08stored"
    (assets_root / cas_rel).parent.mkdir(parents=True, exist_ok=True)
    (assets_root / cas_rel).write_bytes(payload)
    spec = _make_spec(
        key="mnf.branding.example",
        network="mnf",
        payload_rel=cas_rel,
        payload_sha256=_sha256_bytes(payload),
        metadata={"res_payload_rel": "r5/primetime_pregame/mnf_source_graphics/res.casrecord"},
    )
    assert "Oodle-compressed .casrecord" in spec_deferred_reason(spec)
    receipt = stage_assets([spec], tmp_path / "work", assets_root=assets_root)
    entry = receipt["entries"][0]
    assert entry["staged_path"].endswith(".casrecord")
    assert Path(entry["staged_path"]).read_bytes() == payload
    assert "deferred_reason" in entry
    assert entry.get("converted") is None
    assert receipt["converted_count"] == 0
    assert receipt["deferred_count"] == 1


def test_texture_raw_chunk_fixture_pins_deterministic_dds(tmp_path):
    from tools.presentation_builder.texture import build_dds_data

    fixture = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "dynamic_presentation"
        / "texture_raw_chunk_sample.json"
    )
    data = json.loads(fixture.read_text(encoding="utf-8"))
    chunk = bytes.fromhex(data["chunk_hex"])
    res_payload = bytes.fromhex(data["res_payload_hex"])
    assert len(res_payload) == 184
    assert hashlib.sha256(chunk).hexdigest() == data["chunk_sha256"]
    dds = build_dds_data(
        data["width"],
        data["height"],
        data["mip_count"],
        data["pixel_format"],
        chunk,
    )
    assert len(dds) == data["dds_bytes"]
    assert hashlib.sha256(dds).hexdigest() == data["dds_sha256"]

    assets_root = tmp_path / "assets"
    (assets_root / "r5/sample").mkdir(parents=True)
    (assets_root / "r5/sample/chunk.bin").write_bytes(chunk)
    (assets_root / "r5/sample/res.bin").write_bytes(res_payload)
    spec = _make_spec(
        key="cbs.fixture.raw_chunk",
        payload_rel="r5/sample/chunk.bin",
        payload_sha256=data["chunk_sha256"],
        metadata={"res_payload_rel": "r5/sample/res.bin"},
    )
    receipt = stage_assets([spec], tmp_path / "work", assets_root=assets_root)
    entry = receipt["entries"][0]
    assert entry["staged_sha256"] == data["dds_sha256"]
    assert Path(entry["staged_path"]).read_bytes() == dds
    assert receipt["converted_count"] == 1
    assert entry["staged_path"].endswith(".dds")


def test_texture_res_info_and_cas_decoders_cover_stored_zlib_oodle_and_errors():
    from tools.presentation_builder.texture import (
        TextureCodecError,
        decode_cas_record,
        parse_cas_record,
        texture_res_info,
    )

    payload = bytes(range(32))
    stored = struct.pack(">IHH", len(payload), 0x0000, len(payload)) + payload
    decoded, info = decode_cas_record(stored)
    assert decoded == payload
    assert info["blocks"] == 1 and info["codecs"] == ["0x00"]

    import zlib as _zlib

    z = _zlib.compress(payload)
    zlib_record = struct.pack(">IHH", len(payload), 0x0200, len(z)) + z
    decoded_z, info_z = decode_cas_record(zlib_record)
    assert decoded_z == payload and info_z["codecs"] == ["0x02"]

    # Oodle blocks require the game DLL or a pinned pre-decoded fixture.
    body = b"\x01\x02\x03"
    oodle_record = struct.pack(">IHH", len(payload), 0x1100, len(body)) + body
    parsed = parse_cas_record(oodle_record)
    assert parsed["codecs"] == ["0x11"] and parsed["decoded_bytes"] == len(payload)
    with pytest.raises(TextureCodecError, match="Oodle CAS block"):
        decode_cas_record(oodle_record)
    decoded_o, info_o = decode_cas_record(oodle_record, oodle_payload=payload)
    assert decoded_o == payload and info_o["codecs"] == ["0x11"]
    with pytest.raises(TextureCodecError, match="decoded CAS fixture is"):
        decode_cas_record(oodle_record, oodle_payload=payload[:-1])
    decoded_hook, _ = decode_cas_record(
        oodle_record, oodle_decoder=lambda b, size, codec: payload
    )
    assert decoded_hook == payload
    bad_codec = struct.pack(">IHH", len(payload), 0x0F00, len(body)) + body
    with pytest.raises(TextureCodecError, match="0x0F"):
        decode_cas_record(bad_codec)
    with pytest.raises(TextureCodecError, match="truncated CAS block header"):
        parse_cas_record(b"\x00\x01")

    res = _texture_res_descriptor(4, 4, mip_count=1, pixel_format=61)
    meta = texture_res_info(res)
    assert (meta["width"], meta["height"], meta["mip_count"]) == (4, 4, 1)
    assert meta["pixel_format"] == 61
    assert meta["chunk_guid"] == "03136f2a-b9cb-f631-d4b5-0b0f30693059"
    with pytest.raises(TextureCodecError, match="184 B"):
        texture_res_info(b"x" * 183)



def test_in_place_media_specs_are_classified_recovered_media_not_vanilla():
    """Audit-cp M-6160 F2: all 49 Build 1B media specs carry third-party provenance."""
    from tools.presentation_builder.manifest import is_in_place_media_spec, source_summary

    specs = generate_default_manifest()
    media = [spec for spec in specs if is_in_place_media_spec(spec)]
    assert len(media) == 49
    assert all(spec.source_origin == "recovered_media" for spec in media)
    assert all(spec.source_origin != "vanilla" for spec in media)
    assert all(spec.source_vanilla == "" for spec in media)
    assert all(spec.source_recovered and spec.source_recovered.strip() for spec in media)
    assert all(spec.payload_rel and len(spec.payload_sha256) == 64 for spec in media)
    assert all(spec.metadata["recovered_media_source"]["author"] == "Icicle22" for spec in media)
    # N3 (audit-cp M-6179): exact source-mod titles per network and the three-mod flow provenance.
    expected_titles = {
        "mnf": "M27  ESPN MNF Presentation Mod",
        "snf": "M27 NBC Sunday Night Football Presentation Mod",
        "tnf": "M27 Prime TNF Presentation Mod",
    }
    for network, title in expected_titles.items():
        network_media = [spec for spec in media if spec.network == network]
        assert network_media
        assert {
            spec.metadata["recovered_media_source"]["title"] for spec in network_media
        } == {title}
    flow = next(spec for spec in media if spec.kind == "flow_res")
    flow_source = flow.metadata["recovered_media_source"]
    assert [row["title"] for row in flow_source["source_mods"]] == [
        expected_titles["mnf"],
        expected_titles["snf"],
        expected_titles["tnf"],
    ]
    assert all(row["version"] == "2.3" and row["author"] == "Icicle22" for row in flow_source["source_mods"])
    summary = source_summary(specs)
    assert summary["vanilla"] == 181
    assert summary["recovered_media"] == 49
    assert summary["recovered_media_by_kind"] == {
        "ebx_edit": 24,
        "flow_res": 1,
        "movie_chunk": 24,
    }
    assert summary["owned"] == 50
    assert summary["recovered_mod"] == 0
    assert summary["deferred"] == 0


@pytest.mark.parametrize(
    "mutations",
    [
        {"payload_sha256": ""},
        {"payload_rel": "", "payload_sha256": ""},
        {"payload_sha256": "not-a-sha"},
    ],
)
def test_validate_manifest_rejects_unpinned_in_place_media_specs(mutations):
    """Audit-cp M-6160 F5: an approved media spec without payload/SHA must be refused."""
    import copy

    from tools.presentation_builder.manifest import is_in_place_media_spec

    specs = generate_default_manifest()
    targets = [
        next(
            spec
            for spec in specs
            if is_in_place_media_spec(spec) and spec.kind == "ebx_edit"
        ),
        next(spec for spec in specs if spec.kind == "flow_res"),
        next(spec for spec in specs if spec.kind == "movie_chunk"),
    ]
    for target in targets:
        bad = copy.deepcopy(target)
        for key, value in mutations.items():
            setattr(bad, key, value)
        errors = validate_manifest([bad])
        assert any("in-place media spec requires" in error for error in errors), errors


def test_validate_manifest_recovered_media_provenance_and_override_rules():
    """Audit-cp M-6179 N3: recovered_media provenance is required, vanilla claims refused,
    and a swap_override bypasses the payload-SHA pin requirement."""
    import copy

    from tools.presentation_builder.manifest import is_in_place_media_spec

    base = copy.deepcopy(
        next(
            spec
            for spec in generate_default_manifest()
            if is_in_place_media_spec(spec) and spec.kind == "ebx_edit"
        )
    )
    assert validate_manifest([base]) == []

    no_provenance = copy.deepcopy(base)
    no_provenance.metadata = {
        key: value
        for key, value in base.metadata.items()
        if key != "recovered_media_source"
    }
    errors = validate_manifest([no_provenance])
    assert any("requires metadata['recovered_media_source']" in error for error in errors), errors

    vanilla_claim = copy.deepcopy(base)
    vanilla_claim.source_vanilla = base.dest_asset
    errors = validate_manifest([vanilla_claim])
    assert any("must not claim a vanilla asset" in error for error in errors), errors

    missing_recovered = copy.deepcopy(base)
    missing_recovered.source_recovered = ""
    errors = validate_manifest([missing_recovered])
    assert any("requires a non-empty 'source_recovered'" in error for error in errors), errors

    override = copy.deepcopy(base)
    override.swap_override = "/tmp/override-media.bin"
    override.payload_sha256 = ""
    assert validate_manifest([override]) == []
