"""Offline unit tests for tools/presentation_builder/build.py and __main__.py (U4).

Uses synthetic format-9 .fbmod fixtures (via tests.test_fbmod_inspect.build_fbmod),
a mocked harness_runner, and tmp_path staged files; never invokes MmcHarness.exe,
never launches Madden, and never touches Mu Base / Mu Test / Mods / DB.
"""

from __future__ import annotations

from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import struct
from typing import Any, Callable

import pytest

from tests.test_fbmod_inspect import build_fbmod, chunk_fields, record
from tools.fbmod_inspect import ENCRYPTED_MAGIC, parse_fbmod
from tools.mod_builder import install as mod_install
from tools.presentation_builder import __main__ as cli_main
from tools.presentation_builder import build as pb_build
from tools.presentation_builder import manifest as manifest_mod
from tools.presentation_builder import preflight
from tools.presentation_builder.manifest import (
    CONFLICTING_SHARED_TEXTURES,
    CONFLICTING_TIMEOUT_FLOWS,
    FONT_CONFIG_BUNDLE,
    MADDENGAME_BUNDLE,
    ORIGINAL_IDENTITY_OVERWRITES,
    AssetSpec,
    generate_default_manifest,
    in_place_media_destinations,
    in_place_media_overwrites,
    save_manifest,
)

BUILD_3487906 = 3487906
FINGERPRINT_3487906 = "ea4ac90ba4ada460f8e9837e0b5d757a39e359a6"
BUILD_3468304 = 3468304
FINGERPRINT_3468304 = "f7fd7b7b82ebb659d33809e907f61fd38a3df855"

# The synthetic mini fixture below exercises the import-res/import-cas planning path with
# a synthetic movie owner path (`content/fmv/ig/high/bumper_intro`) added beside the real
# Build 1B 25-path D35 approval set; default-manifest tests keep all 25 approved paths.
_MINI_APPROVED_MEDIA = frozenset({
    "content/fmv/ig/high/bumper_intro",
})


@pytest.fixture(autouse=True)
def _approve_mini_in_place_media(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        manifest_mod,
        "APPROVED_IN_PLACE_MEDIA_PATHS",
        manifest_mod.APPROVED_IN_PLACE_MEDIA_PATHS | _MINI_APPROVED_MEDIA,
    )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _media_records(
    media_specs: list[AssetSpec],
    bundle_only_media: set[str] | None = None,
) -> list[bytes]:
    """Synthetic exported-fbmod records for a manifest's in-place media specs (F6)."""
    import struct

    requirements = manifest_mod.in_place_media_export_requirements(media_specs)
    bundle_only = {name.strip().lower() for name in (bundle_only_media or set())}

    def _index(name: str) -> int:
        return -1 if name.strip().lower() in bundle_only else 0

    records: list[bytes] = []
    for name in requirements["ebx"]:
        idx = _index(name)
        records.append(record(1, idx, name, size=32 if idx >= 0 else 0, bundles=(1513049150,)))
    for name in requirements["res"]:
        idx = _index(name)
        records.append(
            record(2, idx, name, size=32 if idx >= 0 else 0, bundles=())
            + struct.pack("<IQi", 3776173233, 0, 0)
        )
    for guid in requirements["chunks"]:
        idx = _index(guid)
        records.append(
            record(3, idx, guid, size=32 if idx >= 0 else 0, bundles=())
            + chunk_fields(0, 0, 0)
        )
    return records


def _make_synthetic_fbmod_bytes(
    *,
    game_version: int = BUILD_3487906,
    header_hash: str = FINGERPRINT_3487906,
    bundles_a: tuple[int, ...] = (1513049150,),
    bundles_b: tuple[int, ...] = (1904190826,),
    encrypted: bool = True,
    extra_records: list[bytes] | None = None,
    title: str = "Mu Presentation",
    media_specs: list[AssetSpec] | None = None,
    media_requirements: dict[str, list[str]] | None = None,
    bundle_only_media: set[str] | None = None,
) -> bytes:
    payload0 = (ENCRYPTED_MAGIC if encrypted else b"PLAINRAW") + b"\x11" * 40
    payload1 = (ENCRYPTED_MAGIC if encrypted else b"DDS \x00\x00\x00\x00") + b"\x22" * 40
    records = [
        record(1, 0, "ui/screen/ingame/scorehud/scorehudwrapper", size=128, bundles=bundles_a),
        record(1, 1, "mu/presentation/cbs/fonts/cbsbold", size=256, bundles=bundles_b),
    ]
    if media_specs is not None:
        records.extend(_media_records(media_specs, bundle_only_media))
    elif media_requirements is not None:
        requirements = media_requirements
        bundle_only = {name.strip().lower() for name in (bundle_only_media or set())}

        def _index(name: str) -> int:
            return -1 if name.strip().lower() in bundle_only else 0

        for name in requirements.get("ebx", []):
            idx = _index(name)
            records.append(record(1, idx, name, size=32 if idx >= 0 else 0, bundles=bundles_a))
        for name in requirements.get("res", []):
            idx = _index(name)
            records.append(
                record(2, idx, name, size=32 if idx >= 0 else 0, bundles=())
                + struct.pack("<IQi", 3776173233, 0, 0)
            )
        for guid in requirements.get("chunks", []):
            idx = _index(guid)
            records.append(
                record(3, idx, guid, size=32 if idx >= 0 else 0, bundles=())
                + chunk_fields(0, 0, 0)
            )
    if extra_records:
        records.extend(extra_records)
    raw = bytearray(
        build_fbmod(
            payloads=[payload0, payload1],
            records=records,
            title=title,
            game_version=game_version,
        )
    )
    hash_bytes = bytes.fromhex(header_hash)
    assert len(hash_bytes) == 20
    raw[37:57] = hash_bytes
    return bytes(raw)


def _make_info(
    *,
    game_build: int = BUILD_3487906,
    cache_build: int = BUILD_3487906,
    fingerprint: str = FINGERPRINT_3487906,
    ebx_readable: bool = True,
) -> dict[str, Any]:
    return {
        "ok": True,
        "profile": "Madden27",
        "game_build": game_build,
        "cache_build": cache_build,
        "fingerprint": fingerprint,
        "ebx_readable": ebx_readable,
        "key_source": "editor_builtin" if ebx_readable else "none",
        "editor_version": "1.1.0.7",
    }


def _make_mini_manifest_and_assets(tmp_path: Path) -> tuple[list[AssetSpec], Path, Path]:
    """Create a valid minimal manifest + matching asset files covering every build phase."""
    assets_root = tmp_path / "assets"
    assets_root.mkdir(parents=True, exist_ok=True)

    font_bytes = b"\x00\x01\x00\x00" + b"\x00" * 32
    tex_clone_bytes = b"DDS " + b"\xaa" * 64
    tex_import_bytes = b"DDS " + b"\xbb" * 64
    flow_bytes = b"IBX1" + b"\xcc" * 48
    movie_chunk_bytes = b"FMVC" + b"\xdd" * 48

    def _write_asset(rel: str, data: bytes) -> tuple[str, str]:
        dest = assets_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return rel, _sha256_bytes(data)

    font_rel, font_sha = _write_asset("fonts/cbsbold.bin", font_bytes)
    tex_clone_rel, tex_clone_sha = _write_asset("textures/cbs_plate.dds", tex_clone_bytes)
    tex_import_rel, tex_import_sha = _write_asset("textures/fox_wm.dds", tex_import_bytes)
    flow_rel, flow_sha = _write_asset("flows/prg_sizzle_flow_p.bin", flow_bytes)
    movie_rel, movie_sha = _write_asset("movies/bumper_intro.casrecord", movie_chunk_bytes)

    specs = [
        AssetSpec(
            key="shared.scorehud_wrapper",
            network="shared",
            asset_class="scorebug",
            kind="ebx_edit",
            source_vanilla="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
            dest_asset="UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
            bundles=[MADDENGAME_BUNDLE],
            payload_rel="",
            payload_sha256="",
            identity_mode="in_place",
        ),
        AssetSpec(
            key="shared.rimefontconfig",
            network="shared",
            asset_class="font_ttf",
            kind="ebx_edit",
            source_vanilla="global/rime/rimefontconfig",
            dest_asset="global/rime/rimefontconfig",
            bundles=[],
            payload_rel="",
            payload_sha256="",
            identity_mode="in_place",
        ),
        AssetSpec(
            key="cbs.font.cbsbold",
            network="cbs",
            asset_class="font_ttf",
            kind="res_clone",
            source_vanilla="content/ui/fonts/nordtmedium",
            dest_asset="mu/presentation/cbs/fonts/cbsbold",
            bundles=[FONT_CONFIG_BUNDLE],
            payload_rel=font_rel,
            payload_sha256=font_sha,
            res_name="mu/presentation/cbs/fonts/cbsbold",
            font_family="Mu_CBS_Bold",
            identity_mode="cloned",
        ),
        AssetSpec(
            key="cbs.fontstyle.cbsbold_mh",
            network="cbs",
            asset_class="font_style",
            kind="ebx_clone",
            source_vanilla="content/ui/artstyleguide/fontstyles/broadcastpackages/nordtbold_mh_fs",
            dest_asset="mu/presentation/cbs/fontstyles/cbsbold_mh_fs",
            bundles=[MADDENGAME_BUNDLE],
            payload_rel="",
            payload_sha256="",
            identity_mode="cloned",
        ),
        AssetSpec(
            key="cbs.scorebug.plate",
            network="cbs",
            asset_class="scorebug",
            kind="texture_clone",
            source_vanilla="ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh_plate",
            dest_asset="mu/presentation/cbs/textures/scorehud_mh_plate_cbs",
            bundles=[MADDENGAME_BUNDLE],
            payload_rel=tex_clone_rel,
            payload_sha256=tex_clone_sha,
            res_name="mu/presentation/cbs/textures/scorehud_mh_plate_cbs",
            identity_mode="cloned",
        ),
        AssetSpec(
            key="fox.watermark.logo",
            network="fox",
            asset_class="watermark",
            kind="texture_import",
            source_vanilla="presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1",
            dest_asset="mu/presentation/fox/watermark/easportslogo_fox",
            bundles=[MADDENGAME_BUNDLE],
            payload_rel=tex_import_rel,
            payload_sha256=tex_import_sha,
            res_name="mu/presentation/fox/watermark/easportslogo_fox",
            identity_mode="cloned",
        ),
        AssetSpec(
            key="cbs.scorebug.scorehud_mh_cbs",
            network="cbs",
            asset_class="scorebug",
            kind="ebx_clone",
            source_vanilla="ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh",
            dest_asset="mu/presentation/cbs/ScoreHud_MH_CBS",
            bundles=[MADDENGAME_BUNDLE],
            payload_rel="",
            payload_sha256="",
            identity_mode="cloned",
        ),
        AssetSpec(
            key="shared.prg_sizzle_flow_p",
            network="shared",
            asset_class="flow",
            kind="flow_res",
            source_vanilla="muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p",
            dest_asset="muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p",
            bundles=[],
            payload_rel=flow_rel,
            payload_sha256=flow_sha,
            res_name="muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p",
            identity_mode="in_place",
            metadata={"res_type": 3776173233},
        ),
        AssetSpec(
            key="mnf.movie_ebx.bumper_intro",
            network="mnf",
            asset_class="movie",
            kind="ebx_edit",
            source_vanilla="content/fmv/ig/high/bumper_intro",
            dest_asset="content/fmv/ig/high/bumper_intro",
            bundles=[],
            payload_rel=movie_rel,
            payload_sha256=movie_sha,
            identity_mode="in_place",
        ),
        AssetSpec(
            key="mnf.movie_chunk.bumper_intro",
            network="mnf",
            asset_class="movie",
            kind="movie_chunk",
            source_vanilla="1eab2fd6-c7d4-71eb-3903-54276e5973ec",
            dest_asset="content/fmv/ig/high/bumper_intro#chunk:1eab2fd6-c7d4-71eb-3903-54276e5973ec",
            bundles=[],
            payload_rel=movie_rel,
            payload_sha256=movie_sha,
            identity_mode="in_place",
            metadata={"chunk_guid": "1eab2fd6-c7d4-71eb-3903-54276e5973ec"},
        ),
    ]
    manifest_path = tmp_path / "mini_manifest.json"
    save_manifest(specs, manifest_path)
    return specs, manifest_path, assets_root


class TestPlanBuild:
    def test_deterministic_step_ordering_and_zero_deferred_entries(self, tmp_path: Path):
        specs, _, _ = _make_mini_manifest_and_assets(tmp_path)
        build_dir = tmp_path / "build"
        allow = str(pb_build.allow_list_path(build_dir))

        plan_a = pb_build.plan_build(specs, build_dir)
        plan_b = pb_build.plan_build(specs, build_dir)
        assert plan_a == plan_b

        harness_steps = [s for s in plan_a if s["kind"] == "harness"]
        deferred_steps = [s for s in plan_a if s["kind"] == "manual_or_deferred_step"]
        assert deferred_steps == []
        assert all(s["kind"] == "harness" for s in plan_a)
        assert [s["verb"] for s in harness_steps] == [s["verb"] for s in plan_a]
        assert len([s for s in harness_steps if s["kind"] == "harness"]) == len(plan_a)

        verbs = [s["verb"] for s in harness_steps]
        # Verify exact first-occurrence ordering across all build phases.
        expected_order = [
            "res-clone",
            "ebx-clone",
            "ebx-set",
            "texture-clone",
            "import-texture",
            "ebx-rewire",
            "import-res",
            "import-cas",
            "presentation-network-route",
            "ebx-dump",
            "export-mod",
        ]
        first_indices = [verbs.index(v) for v in expected_order]
        assert first_indices == sorted(first_indices), f"unexpected verb order: {verbs}"
        assert verbs[-1] == "export-mod"
        # New phases come after rewire and before conference_route/readback/export.
        phases = [s["phase"] for s in plan_a]
        assert phases.index("flow_import") > phases.index("rewire")
        assert phases.index("media_import") > phases.index("flow_import")
        assert phases.index("network_route") > phases.index("media_import")

        # Verify key command flags & arguments.
        res_step = next(s for s in harness_steps if s["verb"] == "res-clone")
        assert "--zero-meta" in res_step["command"]
        assert "--register-font" in res_step["command"]
        assert "--bundle" in res_step["command"]
        assert "--in" in res_step["command"]
        assert res_step["command"][res_step["command"].index("--in") + 1].endswith(".bin")
        assert "--in-sha256" in res_step["command"]
        assert res_step["command"][res_step["command"].index("--in-sha256") + 1] == (
            specs[2].payload_sha256)

        set_step = next(s for s in harness_steps if s["verb"] == "ebx-set")
        assert set_step["command"][3] == "FontLookup[0].FontAssetPath"
        assert set_step["command"][4] == "mu/presentation/cbs/fonts/cbsbold"

        # flow_res maps to import-res with staged .bin and manifest res_type metadata.
        flow_step = next(
            s for s in harness_steps if s.get("asset_key") == "shared.prg_sizzle_flow_p"
        )
        assert flow_step["verb"] == "import-res"
        assert flow_step["phase"] == "flow_import"
        assert flow_step["command"][2] == (
            "muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p"
        )
        assert flow_step["command"][flow_step["command"].index("--res-type") + 1] == "0xE113D4B1"
        assert "--bundle" not in flow_step["command"]
        flow_in = flow_step["command"][flow_step["command"].index("--in") + 1]
        assert flow_in.endswith(".bin")
        assert str(build_dir / "work" / "staged") in flow_in
        assert flow_step["payload_sha256"] == specs[7].payload_sha256
        assert flow_step["command"][-2:] == ["--allow-original-file", allow]

        # Raw movie ebx_edit maps to import-cas --kind ebx; movie_chunk maps to --kind chunk.
        ebx_step = next(
            s for s in harness_steps if s.get("asset_key") == "mnf.movie_ebx.bumper_intro"
        )
        assert ebx_step["verb"] == "import-cas"
        assert ebx_step["phase"] == "media_import"
        assert ebx_step["command"][2] == "content/fmv/ig/high/bumper_intro"
        assert ebx_step["command"][ebx_step["command"].index("--kind") + 1] == "ebx"
        ebx_in = ebx_step["command"][ebx_step["command"].index("--in") + 1]
        assert ebx_in.endswith(".casrecord")
        assert ebx_step["command"][-2:] == ["--allow-original-file", allow]
        assert ebx_step["payload_sha256"] == specs[8].payload_sha256

        chunk_step = next(
            s for s in harness_steps if s.get("asset_key") == "mnf.movie_chunk.bumper_intro"
        )
        assert chunk_step["verb"] == "import-cas"
        assert chunk_step["phase"] == "media_import"
        assert chunk_step["command"][2] == (
            "content/fmv/ig/high/bumper_intro#chunk:1eab2fd6-c7d4-71eb-3903-54276e5973ec"
        )
        assert chunk_step["command"][chunk_step["command"].index("--kind") + 1] == "chunk"
        assert "--chunk-guid" not in chunk_step["command"]  # dest carries #chunk:<guid>
        chunk_in = chunk_step["command"][chunk_step["command"].index("--in") + 1]
        assert chunk_in.endswith(".casrecord")
        assert chunk_step["chunk_guid"] == "1eab2fd6-c7d4-71eb-3903-54276e5973ec"
        assert chunk_step["command"][-2:] == ["--allow-original-file", allow]
        assert chunk_step["payload_sha256"] == specs[9].payload_sha256

        route_step = next(s for s in harness_steps if s["verb"] == "presentation-network-route")
        assert route_step["command"][2] == pb_build.NETWORK_CHANNEL_ASSET
        assert route_step["command"][3] == "mu/presentation/cbs/ScoreHud_MH_CBS"
        assert route_step["command"][10] == pb_build.DEFAULT_AFC_IDS

        dump_steps = [s for s in harness_steps if s["verb"] == "ebx-dump"]
        assert any(
            s["command"][1] == pb_build.SCOREHUD_WRAPPER_ASSET and "--project" in s["command"]
            for s in dump_steps
        )
        assert any(
            s["command"][1] == "mu/presentation/cbs/ScoreHud_MH_CBS" and "--project" in s["command"]
            for s in dump_steps
        )

        export_step = harness_steps[-1]
        assert export_step["command"][0] == "export-mod"
        assert export_step["command"][2] == str(build_dir / "mu_presentation.fbmod")
        assert "--title" in export_step["command"]
        assert "Mu Presentation" in export_step["command"]
        assert "JR (Project Mu)" in export_step["command"]
        assert "Presentation" in export_step["command"]

    def test_plan_build_requires_afc_hud_in_specs(self, tmp_path: Path):
        specs, _, _ = _make_mini_manifest_and_assets(tmp_path)
        without_afc = [s for s in specs if s.key != "cbs.scorebug.scorehud_mh_cbs"]
        with pytest.raises(pb_build.BuildError, match="ScoreHud_MH"):
            pb_build.plan_build(without_afc, tmp_path / "build")

    def test_plan_build_on_default_manifest(self, tmp_path: Path):
        from tools.presentation_builder.manifest import (
            VANILLA_FONT_TEMPLATE,
            source_summary,
            spec_deferred_reason,
        )

        specs = generate_default_manifest()
        build_dir = tmp_path / "build"
        allow = str(pb_build.allow_list_path(build_dir))
        plan = pb_build.plan_build(specs, build_dir)
        assert plan == pb_build.plan_build(specs, build_dir)  # deterministic
        assert len(specs) == 280
        deferred = [s for s in plan if s["kind"] == "manual_or_deferred_step"]
        harness_steps = [s for s in plan if s["kind"] == "harness"]
        assert len(plan) == 448
        assert len(harness_steps) == 448
        assert len(deferred) == 0
        assert plan[-1]["verb"] == "export-mod"
        assert plan[-1]["kind"] == "harness"

        # Complete plan: 176 vanilla + 49 recovered-media + 50 owned replacements
        # (15 EBX + 35 textures), zero deferred gaps; every owned spec has a real
        # harness clone/import step and every in-place media spec is classified recovered_media.
        assert source_summary(specs)["deferred"] == 0
        assert source_summary(specs)["owned"] == 50
        assert source_summary(specs)["recovered_mod"] == 0
        assert source_summary(specs)["recovered_media"] == 49
        assert source_summary(specs)["template_mapped"] == 72

        # Build 1B (M-6135): the 49 approved in-place media specs are planned — 1 flow RES
        # import-res + 24 movie EBX imports + 24 movie chunk imports via import-cas.
        import_res = [s for s in harness_steps if s["verb"] == "import-res"]
        import_cas = [s for s in harness_steps if s["verb"] == "import-cas"]
        assert [s["asset_key"] for s in import_res] == ["shared.prg_sizzle_flow_p"]
        assert len(import_cas) == 48
        assert sum("ebx" in s["command"] for s in import_cas) == 24
        assert sum("chunk" in s["command"] for s in import_cas) == 24
        for step in (*import_res, *import_cas):
            assert step["phase"] in ("flow_import", "media_import")
            assert step["command"][-2:] == ["--allow-original-file", allow]
            staged_in = step["command"][step["command"].index("--in") + 1]
            assert staged_in == step["staged_path"]
            assert staged_in.endswith((".casrecord", ".bin"))
            assert step["payload_sha256"] and len(step["payload_sha256"]) == 64
        assert sum(1 for s in harness_steps if s["verb"] == "res-clone") == 50
        assert sum("--register-font" in s["command"] for s in harness_steps) == 50
        assert sum(1 for s in harness_steps if s["verb"] == "hud-conference-route") == 0
        assert sum(1 for s in harness_steps if s["verb"] == "presentation-network-route") == 1
        assert sum(1 for s in harness_steps if s["verb"] == "banner-route") == 1
        assert sum(1 for s in harness_steps if s["verb"] == "ebx-clone") == 109  # 94 vanilla + 15 owned
        assert sum(1 for s in harness_steps if s["verb"] == "texture-clone") == 69  # 68 specs + 1 texture_import template
        assert sum(1 for s in harness_steps if s["verb"] == "import-texture") == 69
        # 72 D51-mapped ebx_clone specs: 60 font_style clones + 53 ebx-set font repoints
        # (7 vanilla-Nordt styles keep their template FontAssetPath), plus 8 scorebug / 4 ticker;
        # U1R adds 8 CBS banner offset ebx-set steps (4 widgets x OffsetStart/OffsetEnd).
        assert sum(1 for s in harness_steps if s["verb"] == "ebx-set") == 61
        assert sum(1 for s in harness_steps if s["verb"] == "ebx-rewire") == 20
        assert sum(1 for s in harness_steps if s["verb"] == "ebx-dump") == 18
        assert all("--allow-none" not in s["command"] for s in harness_steps if s["verb"] == "ebx-rewire")

        # Audit-cp F1: all 50 fonts keep the full res-clone chain (--register-font + RimeTtfAsset
        # EBX) and carry the staged TTF bytes with the pinned SHA-256, including the 5 D35
        # original-identity fonts at their original paths. Every font template is the real
        # vanilla Nordt-Medium asset (never the non-existent baseline 'nordtmedium' name).
        font_res = [s for s in harness_steps if s["verb"] == "res-clone"]
        assert len(font_res) == 50
        spec_by_key = {s.key: s for s in specs}
        for step in font_res:
            spec = spec_by_key[step["asset_key"]]
            assert spec.kind == "res_clone"
            assert spec.source_origin == "vanilla"
            assert spec.source_vanilla == VANILLA_FONT_TEMPLATE
            assert step["command"][2] == VANILLA_FONT_TEMPLATE
            assert "--zero-meta" in step["command"]
            assert "--register-font" in step["command"]
            assert step["command"][step["command"].index("--in") + 1].endswith(".bin")
            assert step["command"][step["command"].index("--in-sha256") + 1] == spec.payload_sha256
            assert step["command"][-2:] == ["--allow-original-file", allow]
            assert step["payload_sha256"] == spec.payload_sha256
        font_dest_expected = {
            p for p in ORIGINAL_IDENTITY_OVERWRITES if p.startswith("content/ui/fonts/")
        }
        original_fonts = [
            s for s in font_res if s["dest_asset"] in font_dest_expected
        ]
        assert len(original_fonts) == 5
        assert {s["dest_asset"] for s in original_fonts} == font_dest_expected

        # No active harness step references a recovered baseline source name as if it were
        # vanilla game Data; owned specs name real vanilla templates only; the 49 Build 1B
        # in-place media specs are recovered third-party payloads, never vanilla assets.
        active_specs = [s for s in specs if spec_deferred_reason(s) is None]
        assert len(active_specs) == 280
        assert all(
            (
                s.source_origin in ("vanilla", "owned")
                and bool(s.source_vanilla)
            )
            or (
                s.source_origin == "recovered_media"
                and not s.source_vanilla
                and bool(s.source_recovered)
            )
            for s in active_specs
        )
        active_sources = {
            s.source_vanilla.lower() for s in active_specs if s.source_vanilla
        }
        assert "content/ui/fonts/nordtmedium" not in active_sources
        active_commands = " ".join(" ".join(s["command"]) for s in harness_steps).lower()
        assert "content/ui/fonts/nordtmedium" not in active_commands
        # No recovered baseline payload is staged or referenced by an active command.
        for spec in active_specs:
            if spec.source_origin != "recovered_media":
                assert spec.source_vanilla.lower() != (spec.source_recovered or "").lower()
            if spec.source_origin == "owned":
                assert spec.payload_rel == "" and spec.payload_sha256 == ""
                assert spec.source_recovered.lower() not in active_sources
                assert spec.metadata["owned_replacement"]["recovered_payload_rel"].lower() not in active_commands

        # D52 owned placements: every owned EBX gets one ebx-clone step from its vanilla
        # structural template; every owned texture gets texture-clone + import-texture of a
        # generated .dds path; owned replacements are not auto-rewired into vanilla roots.
        owned_specs = [s for s in specs if s.source_origin == "owned"]
        assert len(owned_specs) == 50
        ebx_clone_by_key = {s["asset_key"]: s for s in harness_steps if s["verb"] == "ebx-clone"}
        texture_clone_by_key = {s["asset_key"]: s for s in harness_steps if s["verb"] == "texture-clone"}
        import_by_key = {s["asset_key"]: s for s in harness_steps if s["verb"] == "import-texture"}
        for spec in owned_specs:
            if spec.kind == "ebx_clone":
                step = ebx_clone_by_key[spec.key]
                assert step["command"][2] == spec.source_vanilla
                assert step["command"][3] == spec.dest_asset
                assert spec.payload_rel == "" and spec.payload_sha256 == ""
            else:
                clone_step = texture_clone_by_key[spec.key]
                import_step = import_by_key[spec.key]
                assert clone_step["command"][2] == spec.source_vanilla
                assert clone_step["command"][3] == spec.dest_asset
                assert import_step["command"][2] == spec.dest_asset
                assert import_step["command"][3].endswith(".dds")
                assert import_step["command"][3].endswith(f"{spec.key}.dds")
        rewire_keys = {s["asset_key"] for s in harness_steps if s["verb"] == "ebx-rewire"}
        assert not (rewire_keys & {s.key for s in owned_specs})

        # D51 Option 2: every mapped spec clones a real vanilla template, never the recovered
        # baseline name or payload; all 72 mapped specs are active build steps.
        mapping_fixture = json.loads(
            (
                Path(__file__).resolve().parent
                / "fixtures"
                / "dynamic_presentation"
                / "vanilla_template_mapping_3495249.json"
            ).read_text(encoding="utf-8")
        )
        mapped_keys = set(mapping_fixture["mapped"])
        assert len(mapped_keys) == 72
        mapped_specs = [s for s in specs if s.key in mapped_keys]
        assert len(mapped_specs) == 72
        clone_steps_by_key = {
            s["asset_key"]: s for s in harness_steps if s["verb"] == "ebx-clone"
        }
        for spec in mapped_specs:
            assert spec.source_origin == "vanilla"
            assert spec.payload_rel == "" and spec.payload_sha256 == ""
            assert spec_deferred_reason(spec) is None
            step = clone_steps_by_key.get(spec.key)
            assert step is not None, spec.key
            assert step["command"][2] == spec.source_vanilla
            assert step["command"][2].lower() != spec.source_recovered.lower()
            assert spec.source_vanilla == mapping_fixture["mapped"][spec.key]["template"]
        # Mapped scorebug/ticker clones are rewired into their network roots where applicable.
        rewired_sources = {s["command"][3].lower() for s in harness_steps if s["verb"] == "ebx-rewire"}
        assert "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_quarterandclock_mh" in rewired_sources
        assert "ui/screen/ingame/scorehud/eatheme/customhud/mondaynight/scorehud_quarterandclock_mn" in rewired_sources

    def test_plan_build_fox_watermark_has_clone_before_import_and_rewire(self, tmp_path: Path):
        specs = generate_default_manifest()
        build_dir = tmp_path / "build"
        allow = str(pb_build.allow_list_path(build_dir))
        plan = pb_build.plan_build(specs, build_dir)
        fox_key = "fox.watermark.logo"
        clone_steps = [
            s
            for s in plan
            if s["kind"] == "harness"
            and s["verb"] == "texture-clone"
            and s.get("asset_key") == fox_key
        ]
        import_steps = [
            s
            for s in plan
            if s["kind"] == "harness"
            and s["verb"] == "import-texture"
            and s.get("asset_key") == fox_key
        ]
        assert len(clone_steps) == 1 and len(import_steps) == 1
        clone_cmd = clone_steps[0]["command"]
        assert clone_cmd[:5] == [
            "texture-clone",
            str(build_dir / "mu_presentation.fbproject"),
            "presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1",
            "mu/presentation/fox/watermark/easportslogo_fox",
            "--res",
        ]
        assert clone_cmd[clone_cmd.index("--res") + 1] == "mu/presentation/fox/watermark/easportslogo_fox"
        assert clone_cmd[-2:] == ["--allow-original-file", allow]
        import_cmd = import_steps[0]["command"]
        assert import_cmd[0] == "import-texture"
        assert import_cmd[2] == "mu/presentation/fox/watermark/easportslogo_fox"
        assert import_cmd[3].endswith("fox.watermark.logo.dds")
        assert import_cmd[-2:] == ["--allow-original-file", allow]
        clone_index = plan.index(clone_steps[0])
        import_index = plan.index(import_steps[0])
        assert clone_index < import_index
        rewire_steps = [
            s
            for s in plan
            if s["kind"] == "harness"
            and s["verb"] == "ebx-rewire"
            and s.get("dest_asset") == "mu/presentation/fox/watermark/networkbugwatermarkbannerwidget_fox"
        ]
        assert rewire_steps, "fox watermark widget must be rewired to the isolated fox logo"
        assert any(
            "presentation/banners/screens/maddenhero/textures/watermark/easportslogo-white1"
            in s["command"]
            and "mu/presentation/fox/watermark/easportslogo_fox" in s["command"]
            for s in rewire_steps
        )

    def test_plan_build_default_raw_chunk_texture_uses_converted_dds(self, tmp_path: Path):
        specs = generate_default_manifest()
        build_dir = tmp_path / "build"
        plan = pb_build.plan_build(specs, build_dir)
        cbs_import = [
            s
            for s in plan
            if s["kind"] == "harness"
            and s["verb"] == "import-texture"
            and s.get("asset_key") == "cbs.watermark.logo"
        ]
        assert len(cbs_import) == 1
        cmd = cbs_import[0]["command"]
        assert cmd[2] == "mu/presentation/cbs/watermark/easportslogo_cbs"
        assert cmd[3].endswith("cbs.watermark.logo.dds")
        assert "--allow-original-file" in cmd
        # Its raw chunk payload is pinned in the manifest and staged as an importable DX10 DDS.
        spec = next(s for s in specs if s.key == "cbs.watermark.logo")
        assert spec.payload_rel.endswith(".bin")
        assert spec.metadata["res_payload_rel"].endswith(".bin")

    def test_dry_run_default_manifest_is_complete_with_owned_replacements(self, tmp_path: Path):
        calls: list[list[str]] = []

        def _forbid_harness(cmd: list[str]) -> dict[str, Any]:
            calls.append(cmd)
            raise AssertionError("dry_run must not invoke harness_runner")

        build_dir = tmp_path / "default_dry"
        res = pb_build.run_build(
            build_dir=build_dir,
            dry_run=True,
            harness_runner=_forbid_harness,
        )
        assert res["ok"] is True
        assert res["complete"] is True
        assert res["status"] == "complete"
        assert res["dry_run"] is True
        assert res["manifest_count"] == 280
        assert res["step_count"] == 448
        assert res["harness_step_count"] == 448
        assert res["deferred_step_count"] == 0
        assert res["deferred_spec_kinds"] == {}
        assert res["source_summary"] == {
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
        assert res["template_mapping"]["mapped"] == 72
        assert res["template_mapping"]["unmapped"] == 0
        assert res["known_media_gap_count"] == 0
        assert {row["file"] for row in res["known_media_gaps"]} == set(manifest_mod.known_media_gap_paths())
        assert len(res["original_identity_overwrites"]) == 17
        assert len(res["in_place_media_overwrites"]) == 25
        assert len(res["exact_path_overwrites"]) == 3
        assert res["routing"]["channel"] == pb_build.NETWORK_CHANNEL_ASSET
        assert {row["file"] for row in res["in_place_media_overwrites"]} == set(
            in_place_media_destinations(generate_default_manifest())
        )
        assert res["out_of_scope_media_gap_count"] == 7
        assert {row["id"] for row in res["out_of_scope_media_gaps"]} == {
            "low_quality_movie_lookup",
            "day_dusk_movie_variants",
            "postgame_flows",
            "tnf_halftime_flows",
            "shared_generic_replay_wipe",
            "afternoon_cbs_fox_media",
            "mnf_matchup_background",
        }
        assert calls == []
        assert not build_dir.exists()

    def test_dry_run_never_invokes_harness_or_writes_files(self, tmp_path: Path):
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        build_dir = tmp_path / "dry_build"
        calls: list[list[str]] = []

        def _forbid_harness(cmd: list[str]) -> dict[str, Any]:
            calls.append(cmd)
            raise AssertionError("dry_run must not invoke harness_runner")

        res = pb_build.run_build(
            manifest_path=manifest_path,
            build_dir=build_dir,
            assets_root=assets_root,
            dry_run=True,
            harness_runner=_forbid_harness,
        )
        assert res["ok"] is True
        assert res["complete"] is True
        assert res["status"] == "complete"
        assert res["dry_run"] is True
        assert res["manifest_count"] == 10
        assert res["deferred_step_count"] == 0
        assert res["deferred_spec_kinds"] == {}
        assert res["original_identity_overwrites"] == []
        assert {row["file"] for row in res["in_place_media_overwrites"]} == set(
            in_place_media_destinations(specs)
        )
        assert calls == []
        assert not build_dir.exists()

    def test_reintroduced_deferred_step_still_yields_partial_dry_run_and_cli_exit_2(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ):
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        real_plan = pb_build.plan_build

        def _plan_with_deferred(*args, **kwargs):
            steps = real_plan(*args, **kwargs)
            steps.append(
                pb_build._step(
                    phase="deferred",
                    kind="manual_or_deferred_step",
                    verb="deferred",
                    command=[],
                    asset_key="injected.deferred_media",
                    dest_asset="content/fmv/ig/high/injected",
                    network="mnf",
                    reason="injected re-introduced deferred spec",
                    extra={"spec_kind": "flow_res"},
                )
            )
            return steps

        monkeypatch.setattr(pb_build, "plan_build", _plan_with_deferred)
        res = pb_build.run_build(
            manifest_path=manifest_path,
            build_dir=tmp_path / "partial_dry",
            assets_root=assets_root,
            dry_run=True,
        )
        assert res["ok"] is False
        assert res["complete"] is False
        assert res["status"] == "partial"
        assert res["deferred_step_count"] == 1
        assert res["deferred_spec_kinds"] == {"flow_res": 1}

        rc = cli_main.main(
            [
                "build",
                "--dry-run",
                "--manifest",
                str(manifest_path),
                "--assets-root",
                str(assets_root),
                "--build-dir",
                str(tmp_path / "cli_partial"),
                "--json",
            ]
        )
        assert rc == 2
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is False
        assert payload["complete"] is False
        assert payload["status"] == "partial"
        assert payload["deferred_step_count"] == 1


class TestRunBuildMocked:
    def test_full_mocked_run_build_emits_fbmod_receipt_and_acceptance(self, tmp_path: Path):
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        build_dir = tmp_path / "full_build"
        build_dir.mkdir(parents=True, exist_ok=True)

        # Plant a stale .fbproject and verify run_build deletes it before harness runs.
        stale_project = build_dir / "mu_presentation.fbproject"
        stale_project.write_bytes(b"STALE_OLD_PROJECT")
        stale_removed_before_first_call = {"checked": False}

        recorded_cmds: list[list[str]] = []
        synthetic_mod_bytes = _make_synthetic_fbmod_bytes(media_specs=specs)

        def _fake_harness(cmd: list[str]) -> dict[str, Any]:
            recorded_cmds.append(list(cmd))
            verb = cmd[0]
            if verb == "info":
                return _make_info()
            if not stale_removed_before_first_call["checked"]:
                assert not stale_project.exists(), "stale .fbproject was not deleted before build"
                stale_removed_before_first_call["checked"] = True
            if verb == "ebx-dump":
                out_path = Path(cmd[2])
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(json.dumps({"asset": cmd[1], "ok": True}), encoding="utf-8")
                return {"ok": True, "asset": cmd[1], "out": str(out_path)}
            if verb == "export-mod":
                Path(cmd[1]).write_bytes(b"FRESH_FBPROJECT")
                Path(cmd[2]).write_bytes(synthetic_mod_bytes)
                return {"ok": True, "out": cmd[2], "bytes": len(synthetic_mod_bytes)}
            return {"ok": True, "verb": verb}

        receipt = pb_build.run_build(
            manifest_path=manifest_path,
            build_dir=build_dir,
            assets_root=assets_root,
            harness_runner=_fake_harness,
        )

        assert stale_removed_before_first_call["checked"] is True
        assert receipt["ok"] is True
        assert receipt["complete"] is True
        assert receipt["status"] == "complete"
        assert receipt["dry_run"] is False
        assert (build_dir / "qa.csv").is_file()
        assert (build_dir / "work" / "original_identity_allow_list.txt").is_file()
        assert receipt["preflight"]["verdict"] == preflight.VERDICT_MATCH
        assert receipt["inspect"]["ok"] is True
        assert receipt["fbmod_sha256"] == _sha256_bytes(synthetic_mod_bytes)
        assert receipt["deferred_step_count"] == 0
        assert all(c[0] != "deferred" for c in recorded_cmds)
        assert {"import-res", "import-cas"} <= {c[0] for c in recorded_cmds}

        # Staged bytes consumed by the new import verbs match the manifest-pinned SHA-256.
        for key in (
            "shared.prg_sizzle_flow_p",
            "mnf.movie_ebx.bumper_intro",
            "mnf.movie_chunk.bumper_intro",
        ):
            step = next(s for s in receipt["steps"] if s.get("asset_key") == key)
            assert step["status"] == "ok"
            in_path = Path(step["command"][step["command"].index("--in") + 1])
            assert in_path.is_file()
            assert _sha256_bytes(in_path.read_bytes()) == step["payload_sha256"]
            assert step["staged_sha256"] == step["payload_sha256"]

        fbmod_file = build_dir / "mu_presentation.fbmod"
        receipt_file = build_dir / "build_receipt.json"
        acceptance_file = build_dir / "ACCEPTANCE.md"
        assert fbmod_file.is_file()
        assert receipt_file.is_file()
        assert acceptance_file.is_file()

        disk_receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        assert disk_receipt["ok"] is True
        assert disk_receipt["complete"] is True
        assert disk_receipt["status"] == "complete"
        assert disk_receipt["fbmod_sha256"] == receipt["fbmod_sha256"]
        assert disk_receipt["preflight"]["verdict"] == "MATCH"

        acceptance_text = acceptance_file.read_text(encoding="utf-8")
        for expected_fragment in (
            "Mu_Presentation.fbmod",
            "FRANCHISE_LANDING",
            ">90 s",
            "Mu Test",
            "2 consecutive",
            "DEN at CAR",
            "CAR at NO",
            "BAL at CAR",
            "CBS",
            "FOX",
            "TNF",
            "SNF",
            "MNF",
            "AFC-away night precedence",
            "Halloween",
            "Thanksgiving",
            "Texans at Browns",
            "Panthers at Saints",
            "First Choice = Receive",
        ):
            assert expected_fragment in acceptance_text, f"missing §2.5 fragment: {expected_fragment!r}"
        # F6: the receipt records the expected media resources and none are missing.
        assert set(receipt["inspect"]["expected_media"]) == {"ebx", "res", "chunks"}
        assert receipt["inspect"]["missing_media"] == []
        assert receipt["inspect"]["expected_media"]["ebx"] == ["content/fmv/ig/high/bumper_intro"]
        assert receipt["inspect"]["expected_media"]["res"] == [
            "muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p"
        ]
        assert receipt["inspect"]["expected_media"]["chunks"] == [
            "1eab2fd6-c7d4-71eb-3903-54276e5973ec"
        ]


    def test_injected_deferred_step_marks_receipt_partial_even_when_harness_succeeds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        real_plan = pb_build.plan_build

        def _plan_with_deferred(*args, **kwargs):
            steps = real_plan(*args, **kwargs)
            steps.append(
                pb_build._step(
                    phase="deferred",
                    kind="manual_or_deferred_step",
                    verb="deferred",
                    command=[],
                    asset_key="injected.deferred_media",
                    dest_asset="content/fmv/ig/high/injected",
                    network="mnf",
                    reason="injected re-introduced deferred spec",
                    extra={"spec_kind": "movie_chunk"},
                )
            )
            return steps

        monkeypatch.setattr(pb_build, "plan_build", _plan_with_deferred)
        build_dir = tmp_path / "partial_full"

        def _fake_harness(cmd: list[str]) -> dict[str, Any]:
            if cmd[0] == "ebx-dump":
                out = Path(cmd[2])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("{}", encoding="utf-8")
            elif cmd[0] == "export-mod":
                Path(cmd[2]).write_bytes(_make_synthetic_fbmod_bytes(media_specs=specs))
            return {"ok": True}

        receipt = pb_build.run_build(
            manifest_path=manifest_path,
            build_dir=build_dir,
            assets_root=assets_root,
            harness_runner=_fake_harness,
            info_data=_make_info(),
        )
        assert receipt["ok"] is False
        assert receipt["complete"] is False
        assert receipt["status"] == "partial"
        assert receipt["deferred_step_count"] == 1
        assert receipt["deferred_spec_kinds"] == {"movie_chunk": 1}
        disk_receipt = json.loads((build_dir / "build_receipt.json").read_text(encoding="utf-8"))
        assert disk_receipt["ok"] is False
        assert disk_receipt["status"] == "partial"
        assert disk_receipt["deferred_step_count"] == 1


class TestVerificationFailures:
    def test_unencrypted_payload_rejected(self, tmp_path: Path):
        mod_path = tmp_path / "plain.fbmod"
        mod_path.write_bytes(_make_synthetic_fbmod_bytes(encrypted=False))
        with pytest.raises(pb_build.BuildVerificationError, match="FMENC001"):
            pb_build.verify_exported_fbmod(mod_path)

    def test_missing_required_bundle_rejected(self, tmp_path: Path):
        mod_path = tmp_path / "missing_bundle.fbmod"
        mod_path.write_bytes(
            _make_synthetic_fbmod_bytes(
                bundles_a=(1513049150,),
                bundles_b=(1513049150,),  # missing 1904190826
            )
        )
        with pytest.raises(pb_build.BuildVerificationError, match="1904190826"):
            pb_build.verify_exported_fbmod(mod_path)

    def test_conflicting_shared_texture_and_timeout_flow_rejected(self, tmp_path: Path):
        mod_tex = tmp_path / "conflict_tex.fbmod"
        mod_tex.write_bytes(
            _make_synthetic_fbmod_bytes(
                extra_records=[
                    record(1, 0, CONFLICTING_SHARED_TEXTURES[0], size=64, bundles=(1513049150,))
                ]
            )
        )
        with pytest.raises(pb_build.BuildVerificationError, match="conflicting shared"):
            pb_build.verify_exported_fbmod(mod_tex)

        mod_flow = tmp_path / "conflict_flow.fbmod"
        mod_flow.write_bytes(
            _make_synthetic_fbmod_bytes(
                extra_records=[
                    record(1, 0, CONFLICTING_TIMEOUT_FLOWS[0], size=64, bundles=(1513049150,))
                ]
            )
        )
        with pytest.raises(pb_build.BuildVerificationError, match="conflicting shared"):
            pb_build.verify_exported_fbmod(mod_flow)

    def test_ebx_readable_false_rejected(self, tmp_path: Path):
        _, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)

        def _blocked_harness(cmd: list[str]) -> dict[str, Any]:
            assert cmd == ["info"]
            return _make_info(ebx_readable=False)

        with pytest.raises(pb_build.BuildVerificationError, match="ebx_readable"):
            pb_build.run_build(
                manifest_path=manifest_path,
                build_dir=tmp_path / "blocked",
                assets_root=assets_root,
                harness_runner=_blocked_harness,
            )

    def test_preflight_mismatch_rejected(self, tmp_path: Path):
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        stale_bytes = _make_synthetic_fbmod_bytes(
            game_version=BUILD_3468304,
            header_hash=FINGERPRINT_3468304,
            media_specs=specs,
        )

        def _stale_export_harness(cmd: list[str]) -> dict[str, Any]:
            if cmd[0] == "info":
                return _make_info(game_build=BUILD_3487906, fingerprint=FINGERPRINT_3487906)
            if cmd[0] == "export-mod":
                Path(cmd[2]).write_bytes(stale_bytes)
                return {"ok": True}
            return {"ok": True}

        with pytest.raises(pb_build.BuildVerificationError, match="3468304|3487906|header_hash"):
            pb_build.run_build(
                manifest_path=manifest_path,
                build_dir=tmp_path / "stale_export",
                assets_root=assets_root,
                harness_runner=_stale_export_harness,
            )

    def test_preflight_cache_stale_rejected_after_header_match(self, tmp_path: Path):
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        mod_bytes = _make_synthetic_fbmod_bytes(
            game_version=BUILD_3487906,
            header_hash=FINGERPRINT_3487906,
            media_specs=specs,
        )

        def _cache_stale_harness(cmd: list[str]) -> dict[str, Any]:
            if cmd[0] == "info":
                return _make_info(
                    game_build=BUILD_3487906,
                    cache_build=BUILD_3468304,
                    fingerprint=FINGERPRINT_3487906,
                )
            if cmd[0] == "export-mod":
                Path(cmd[2]).write_bytes(mod_bytes)
                return {"ok": True}
            return {"ok": True}

        with pytest.raises(pb_build.BuildVerificationError, match="CACHE_STALE"):
            pb_build.run_build(
                manifest_path=manifest_path,
                build_dir=tmp_path / "cache_stale",
                assets_root=assets_root,
                harness_runner=_cache_stale_harness,
            )


class TestAuditCp6160Fixes:
    def _fake_default_build_harness(self, specs: list[AssetSpec], synthetic_bytes: bytes):
        allowed_by_cmd: dict[int, set[str]] = {}

        def _harness(cmd: list[str]) -> dict[str, Any]:
            verb = cmd[0]
            if verb == "ebx-dump":
                out_path = Path(cmd[2])
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text("{}", encoding="utf-8")
                return {"ok": True, "out": str(out_path)}
            if verb == "export-mod":
                Path(cmd[1]).write_bytes(b"FRESH_FBPROJECT")
                Path(cmd[2]).write_bytes(synthetic_bytes)
                return {"ok": True, "out": cmd[2], "bytes": len(synthetic_bytes)}
            result: dict[str, Any] = {"ok": True}
            if "--allow-original-file" in cmd:
                allow_path = cmd[cmd.index("--allow-original-file") + 1]
                allowed = {
                    line.strip().lower()
                    for line in Path(allow_path).read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.startswith("#")
                }
                if verb in ("res-clone", "ebx-clone", "texture-clone"):
                    dest = cmd[3]
                elif verb in ("import-res", "import-cas"):
                    dest = cmd[2].split("#", 1)[0]
                elif verb == "import-texture":
                    dest = cmd[2]
                elif verb == "presentation-network-route":
                    dest = "UI/Screen/InGame/ScoreHud/ScoreHudWrapper"
                elif verb == "banner-route":
                    dest = "Presentation/Banners/RimeBannerWidgetChooser"
                else:
                    dest = ""
                result["destination"] = dest
                result["original_identity_overwrite"] = dest.strip().lower() in allowed
                if verb == "presentation-network-route":
                    result["exact_path_overwrites"] = ["UI/Screen/InGame/ScoreHud/ScoreHudWrapper"]
                elif verb == "banner-route":
                    result["exact_path_overwrites"] = ["Presentation/Banners/RimeBannerWidgetChooser"]
                elif verb == "res-clone" and "--register-font" in cmd:
                    result["exact_path_overwrites"] = ["global/rime/rimefontconfig"]
            return result

        return _harness

    def _run_default_mocked(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        omit_media_path: str | None = None,
        unflag_command: Callable[[list[str]], bool] | None = None,
        build_name: str = "build",
    ) -> dict[str, Any]:
        specs = generate_default_manifest()
        synthetic = _make_synthetic_fbmod_bytes(media_specs=specs)

        def _fake_stage(specs_arg, work_dir, assets_root=None, validate=True):
            return {
                "receipt_path": str(Path(work_dir) / "staging_receipt.json"),
                "total_specs": len(specs_arg),
                "staged_files": 183,
                "baseline_count": 148,
                "override_count": 0,
                "structural_count": 92,
                "converted_count": 33,
                "owned_generated_count": 35,
            }

        monkeypatch.setattr(pb_build, "stage_assets", _fake_stage)
        base_harness = self._fake_default_build_harness(specs, synthetic)
        if omit_media_path is not None or unflag_command is not None:
            omit_norm = omit_media_path.strip().lower() if omit_media_path else None

            def harness(cmd: list[str]) -> dict[str, Any]:
                res = base_harness(cmd)
                destination = str(res.get("destination") or "").strip().lower()
                should_unflag = False
                if (
                    cmd[0] in ("import-res", "import-cas")
                    and omit_norm is not None
                    and destination == omit_norm
                ):
                    should_unflag = True
                if unflag_command is not None and unflag_command(cmd):
                    should_unflag = True
                if should_unflag:
                    res["original_identity_overwrite"] = False
                return res
        else:
            harness = base_harness
        build_dir = tmp_path / build_name
        return pb_build.run_build(
            build_dir=build_dir,
            harness_runner=harness,
            info_data=_make_info(),
        )

    def test_default_mocked_run_build_writes_45_qa_rows_all_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6160 F3 + F6 + U1R: default build qa.csv has 45 rows and export carries media."""
        receipt = self._run_default_mocked(tmp_path, monkeypatch)
        assert receipt["ok"] is True and receipt["status"] == "complete"
        qa_path = Path(receipt["qa_csv_path"])
        with qa_path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert len(rows) == 45
        assert len({row["file"] for row in rows}) == 45
        assert {row["file"] for row in rows} == (
            set(ORIGINAL_IDENTITY_OVERWRITES)
            | set(manifest_mod.IN_PLACE_MEDIA_OWNER_PATHS)
            | set(manifest_mod.U1R_EXACT_PATH_OVERWRITES)
        )
        assert all(row["status"] == "written" for row in rows)
        assert sum(1 for row in rows if row["file"] in manifest_mod.IN_PLACE_MEDIA_OWNER_PATHS) == 25
        assert sum(1 for row in rows if row["file"] in manifest_mod.U1R_EXACT_PATH_OVERWRITES) == 3
        # F6 covered the actual 49 media resources in the exported mod.
        expected = receipt["inspect"]["expected_media"]
        assert len(expected["ebx"]) == 24
        assert expected["res"] == [
            "muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p"
        ]
        assert len(expected["chunks"]) == 24
        assert receipt["inspect"]["missing_media"] == []
        # F7: ACCEPTANCE.md records the explicit out-of-scope residuals.
        acceptance = Path(receipt["acceptance_path"]).read_text(encoding="utf-8")
        assert "Out-of-Scope Media Residuals" in acceptance
        assert "out_of_scope_media_gaps" in acceptance
        assert "halftime_p" in acceptance
        assert "afternoon_cbs_fox_media" in acceptance
        assert "mnf_matchup_background" in acceptance

    def test_qa_csv_marks_an_unflagged_original_identity_row_deferred(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6188 N3: the 17 original-identity rows honour the overwrite flag too."""
        original = (
            "ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/"
            "scorehud_mh_darktab_cbs"
        )
        assert original in ORIGINAL_IDENTITY_OVERWRITES
        receipt = self._run_default_mocked(
            tmp_path,
            monkeypatch,
            unflag_command=lambda c: (
                c[0] in ("texture-clone", "import-texture")
                and any(str(part).strip().lower() == original for part in c)
            ),
            build_name="orig_unflag",
        )
        with Path(receipt["qa_csv_path"]).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        by_file = {row["file"].strip().lower(): row for row in rows}
        assert len(rows) == 45
        assert by_file[original]["status"] == pb_build.DEFERRED_STATUS
        assert sum(1 for row in rows if row["status"] == "written") == 44

    def test_qa_csv_marks_an_unreported_media_path_not_written(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6160 F3: omitting original_identity_overwrite leaves that row deferred."""
        omitted = "content/fmv/ig/high/bumper_nfl_tn_high"
        assert omitted in manifest_mod.IN_PLACE_MEDIA_OWNER_PATHS
        receipt = self._run_default_mocked(
            tmp_path, monkeypatch, omit_media_path=omitted
        )
        with Path(receipt["qa_csv_path"]).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        by_file = {row["file"]: row for row in rows}
        assert len(rows) == 45
        assert by_file[omitted]["status"] != "written"
        assert sum(1 for row in rows if row["status"] == "written") == 44

    def test_qa_csv_requires_both_movie_ebx_and_chunk_steps(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6179 F3: one movie half unflagged leaves its qa row not written."""
        owner = "content/fmv/ig/high/bumper_nfl_tn_high"
        assert owner in manifest_mod.IN_PLACE_MEDIA_OWNER_PATHS

        def _run(label: str, unflag: Callable[[list[str]], bool], expected_written: int):
            receipt = self._run_default_mocked(
                tmp_path,
                monkeypatch,
                unflag_command=unflag,
                build_name=label,
            )
            with Path(receipt["qa_csv_path"]).open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            by_file = {row["file"].strip().lower(): row for row in rows}
            written = sum(1 for row in rows if row["status"] == "written")
            assert len(rows) == 45
            assert written == expected_written, (label, written)
            return by_file

        by_file = _run(
            "chunk_only_unflagged",
            lambda c: c[0] == "import-cas" and c[2].strip().lower().startswith(owner + "#chunk:"),
            44,
        )
        assert by_file[owner]["status"] != "written"
        by_file = _run(
            "ebx_only_unflagged",
            lambda c: c[0] == "import-cas" and c[2].strip().lower() == owner,
            44,
        )
        assert by_file[owner]["status"] != "written"
        by_file = _run(
            "every_chunk_unflagged",
            lambda c: c[0] == "import-cas" and "#chunk:" in c[2].lower(),
            21,
        )
        for row in by_file.values():
            if row["kind"] == "ebx_edit" and row["file"] in manifest_mod.IN_PLACE_MEDIA_OWNER_PATHS:
                assert row["status"] != "written"
            else:
                assert row["status"] == "written"

    def test_default_manifest_guard_refuses_a_second_chunk_with_another_guid(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6179 N3: owner chunk count must be exactly one, not merely >= 1."""
        import copy

        specs = generate_default_manifest()
        chunk = next(spec for spec in specs if spec.kind == "movie_chunk")
        extra = copy.deepcopy(chunk)
        extra.key = chunk.key + ".second"
        owner = chunk.dest_asset.split("#chunk:", 1)[0]
        extra.dest_asset = owner + "#chunk:00000000-0000-0000-0000-000000000001"
        extra.metadata = {**chunk.metadata, "chunk_guid": "00000000-0000-0000-0000-000000000001"}
        monkeypatch.setattr(
            pb_build, "generate_default_manifest", lambda **_k: [*specs, extra]
        )
        with pytest.raises(pb_build.BuildError, match="exactly 1 movie_chunk"):
            pb_build.run_build(build_dir=tmp_path / "second_chunk", dry_run=True)

    @pytest.mark.parametrize(
        "drop_label,match_text",
        [
            ("one_movie_chunk", "movie_chunk"),
            ("all_movie_chunks", "movie_chunk"),
            ("one_movie_ebx", "movie ebx_edit"),
            ("flow_res", r"25 approved|flow_res"),
        ],
    )
    def test_default_manifest_guard_fails_closed_on_dropped_media_specs(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        drop_label: str,
        match_text: str,
    ):
        """Audit-cp M-6160 F4: dropping any media spec shape must raise BuildError."""
        specs = generate_default_manifest()
        one_chunk = next(spec for spec in specs if spec.kind == "movie_chunk")
        one_ebx = next(
            spec for spec in specs
            if spec.kind == "ebx_edit" and spec.asset_class == "movie"
        )
        flow = next(spec for spec in specs if spec.kind == "flow_res")
        if drop_label == "one_movie_chunk":
            filtered = [spec for spec in specs if spec is not one_chunk]
        elif drop_label == "all_movie_chunks":
            filtered = [spec for spec in specs if spec.kind != "movie_chunk"]
        elif drop_label == "one_movie_ebx":
            filtered = [spec for spec in specs if spec is not one_ebx]
        else:
            filtered = [spec for spec in specs if spec is not flow]
        monkeypatch.setattr(pb_build, "generate_default_manifest", lambda **_k: filtered)
        with pytest.raises(pb_build.BuildError, match=match_text):
            pb_build.run_build(build_dir=tmp_path / drop_label, dry_run=True)

    def test_custom_manifest_with_unpinned_media_refused_by_dry_run(
        self, tmp_path: Path
    ):
        """Audit-cp M-6160 F5: no-SHA / no-payload media specs fail validation in run_build."""
        import copy

        base_specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path / "f5")
        movie = next(spec for spec in base_specs if spec.kind == "ebx_edit" and spec.asset_class == "movie")
        for label, mutations in (
            ("no_sha", {"payload_sha256": ""}),
            ("no_payload", {"payload_rel": "", "payload_sha256": ""}),
        ):
            bad = copy.deepcopy(movie)
            for key, value in mutations.items():
                setattr(bad, key, value)
            bad_specs = [spec for spec in base_specs if spec.key != movie.key] + [bad]
            bad_manifest = tmp_path / f"{label}.json"
            save_manifest(bad_specs, bad_manifest)
            with pytest.raises(pb_build.BuildError, match="in-place media spec requires"):
                pb_build.run_build(
                    manifest_path=bad_manifest,
                    build_dir=tmp_path / f"bad_{label}",
                    assets_root=assets_root,
                    dry_run=True,
                )

    def test_verify_exported_fbmod_refuses_missing_owner_name_or_chunk_guid(
        self, tmp_path: Path
    ):
        """Audit-cp M-6160 F6: a missing movie owner or chunk GUID raises BuildVerificationError."""
        requirements = manifest_mod.in_place_media_export_requirements(
            generate_default_manifest()
        )
        missing_owner = dict(
            requirements,
            ebx=requirements["ebx"][1:],
        )
        mod_missing_owner = tmp_path / "missing_owner.fbmod"
        mod_missing_owner.write_bytes(
            _make_synthetic_fbmod_bytes(media_requirements=missing_owner)
        )
        with pytest.raises(pb_build.BuildVerificationError, match="missing expected in-place media"):
            pb_build.verify_exported_fbmod(
                mod_missing_owner, expected_media=requirements
            )
        missing_chunk = dict(
            requirements,
            chunks=requirements["chunks"][1:],
        )
        mod_missing_chunk = tmp_path / "missing_chunk.fbmod"
        mod_missing_chunk.write_bytes(
            _make_synthetic_fbmod_bytes(media_requirements=missing_chunk)
        )
        with pytest.raises(pb_build.BuildVerificationError, match="missing expected in-place media"):
            pb_build.verify_exported_fbmod(
                mod_missing_chunk, expected_media=requirements
            )
        missing_flow = dict(requirements, res=[])
        mod_missing_flow = tmp_path / "missing_flow.fbmod"
        mod_missing_flow.write_bytes(
            _make_synthetic_fbmod_bytes(media_requirements=missing_flow)
        )
        with pytest.raises(pb_build.BuildVerificationError, match="missing expected in-place media"):
            pb_build.verify_exported_fbmod(
                mod_missing_flow, expected_media=requirements
            )
        # Wrong resource type: a required EBX name present only as a chunk does not count.
        wrong_type = dict(
            requirements,
            ebx=requirements["ebx"][1:],
            chunks=[*requirements["chunks"], requirements["ebx"][0]],
        )
        mod_wrong_type = tmp_path / "wrong_type.fbmod"
        mod_wrong_type.write_bytes(
            _make_synthetic_fbmod_bytes(media_requirements=wrong_type)
        )
        with pytest.raises(pb_build.BuildVerificationError, match="missing expected in-place media"):
            pb_build.verify_exported_fbmod(
                mod_wrong_type, expected_media=requirements
            )
        complete = tmp_path / "complete.fbmod"
        complete.write_bytes(
            _make_synthetic_fbmod_bytes(media_requirements=requirements)
        )
        summary = pb_build.verify_exported_fbmod(complete, expected_media=requirements)
        assert summary["missing_media"] == []
        assert len(summary["expected_media"]["ebx"]) == 24
        assert len(summary["expected_media"]["res"]) == 1
        assert len(summary["expected_media"]["chunks"]) == 24

    @pytest.mark.parametrize("kind", ["ebx", "res", "chunks"])
    def test_verify_exported_fbmod_refuses_bundle_only_media_record(
        self, tmp_path: Path, kind: str
    ):
        """Audit-cp M-6179 N2: a required media record with index -1 is not a payload."""
        requirements = manifest_mod.in_place_media_export_requirements(
            generate_default_manifest()
        )
        target = requirements[kind][0]
        mod_path = tmp_path / f"bundle_only_{kind}.fbmod"
        mod_path.write_bytes(
            _make_synthetic_fbmod_bytes(
                media_requirements=requirements,
                bundle_only_media={target},
            )
        )
        with pytest.raises(pb_build.BuildVerificationError, match="missing expected in-place media"):
            pb_build.verify_exported_fbmod(mod_path, expected_media=requirements)


class TestInstallBrief:
    def test_dry_mode_never_calls_install(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        called = []

        def _forbid_install(*args, **kwargs):
            called.append((args, kwargs))
            raise AssertionError("install_brief(apply=False) must never call install.install")

        monkeypatch.setattr(mod_install, "install", _forbid_install)
        mod_path = tmp_path / "mu_presentation.fbmod"
        res = pb_build.install_brief(mod_path=mod_path, pack="Mu Test", apply=False)
        assert res["ok"] is True
        assert res["applied"] is False
        assert res["target_name"] == "Mu_Presentation.fbmod"
        assert res["pack"] == "Mu Test"
        assert res["claim_required"] == "CLAIM · Madden PC (Seat 1)"
        assert "--apply" in res["install_command"]
        assert "DEN at CAR" in res["acceptance_summary"]
        assert called == []

    def test_install_brief_warns_when_sibling_receipt_manifest_count_differs(
        self, tmp_path: Path
    ):
        """Audit-cp M-6160 F6: install-brief warns when the sibling receipt is a stale manifest."""
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_path.write_bytes(b"presentation-mod-bytes")
        receipt_path = tmp_path / "build_receipt.json"
        sha = _sha256_bytes(b"presentation-mod-bytes")
        receipt_path.write_text(
            json.dumps(
                {"manifest_count": 226, "status": "complete", "fbmod_sha256": sha}
            ),
            encoding="utf-8",
        )
        res = pb_build.install_brief(mod_path=mod_path, pack="Mu Test", apply=False)
        assert res["warnings"]
        assert any("226" in warning and "280" in warning for warning in res["warnings"])
        assert not any("does not match" in warning for warning in res["warnings"])
        receipt_path.write_text(
            json.dumps(
                {"manifest_count": 280, "status": "complete", "fbmod_sha256": sha}
            ),
            encoding="utf-8",
        )
        res_ok = pb_build.install_brief(mod_path=mod_path, pack="Mu Test", apply=False)
        assert res_ok["warnings"] == []

    def test_apply_refuses_after_refused_rebuild_over_existing_mod(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6179 N1 Case A: a refused rebuild must not leave the old mod installable."""
        from tools.mod_builder import harness as mod_harness

        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path / "n1a")
        build_dir = tmp_path / "build_a"
        build_dir.mkdir()
        mod_path = build_dir / "mu_presentation.fbmod"
        old_bytes = _make_synthetic_fbmod_bytes(media_specs=specs)
        mod_path.write_bytes(old_bytes)
        (build_dir / "build_receipt.json").write_text(
            json.dumps(
                {
                    "manifest_count": len(specs),
                    "status": "complete",
                    "fbmod_sha256": _sha256_bytes(old_bytes),
                }
            ),
            encoding="utf-8",
        )

        def _refuse_import(cmd: list[str]) -> dict[str, Any]:
            if cmd[0] == "import-cas":
                raise mod_harness.HarnessError("simulated import-cas refusal")
            if cmd[0] == "ebx-dump":
                out = Path(cmd[2])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("{}", encoding="utf-8")
            return {"ok": True}

        with pytest.raises(pb_build.BuildError, match="import-cas"):
            pb_build.run_build(
                manifest_path=manifest_path,
                build_dir=build_dir,
                assets_root=assets_root,
                harness_runner=_refuse_import,
                info_data=_make_info(),
            )
        assert not mod_path.exists()
        assert (build_dir / "mu_presentation.previous.fbmod").is_file()
        receipt = json.loads((build_dir / "build_receipt.json").read_text(encoding="utf-8"))
        assert receipt["status"] == "refused"
        assert receipt["manifest_count"] == len(specs)
        called = []
        monkeypatch.setattr(
            mod_install,
            "install",
            lambda *a, **k: called.append((a, k)) or {"mod": "FAKE"},
        )
        with pytest.raises(mod_install.InstallError, match="refusing --apply"):
            pb_build.install_brief(
                mod_path=mod_path, pack="Mu Test", apply=True, info=_make_info()
            )
        assert called == []

    def test_apply_refuses_after_export_verification_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6179 N1 Case B: a rejected export must not stay installable."""
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path / "n1b")
        build_dir = tmp_path / "build_b"
        build_dir.mkdir()
        mod_path = build_dir / "mu_presentation.fbmod"
        old_bytes = _make_synthetic_fbmod_bytes(media_specs=specs)
        mod_path.write_bytes(old_bytes)
        (build_dir / "build_receipt.json").write_text(
            json.dumps(
                {
                    "manifest_count": len(specs),
                    "status": "complete",
                    "fbmod_sha256": _sha256_bytes(old_bytes),
                }
            ),
            encoding="utf-8",
        )

        def _bad_export(cmd: list[str]) -> dict[str, Any]:
            if cmd[0] == "ebx-dump":
                out = Path(cmd[2])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("{}", encoding="utf-8")
            elif cmd[0] == "export-mod":
                # No media resources: verify_exported_fbmod must reject this export.
                Path(cmd[2]).write_bytes(_make_synthetic_fbmod_bytes())
            return {"ok": True}

        with pytest.raises(pb_build.BuildVerificationError, match="missing expected in-place media"):
            pb_build.run_build(
                manifest_path=manifest_path,
                build_dir=build_dir,
                assets_root=assets_root,
                harness_runner=_bad_export,
                info_data=_make_info(),
            )
        assert not mod_path.exists()
        assert (build_dir / "mu_presentation.rejected.fbmod").is_file()
        receipt = json.loads((build_dir / "build_receipt.json").read_text(encoding="utf-8"))
        assert receipt["status"] == "refused"
        assert receipt["manifest_count"] == len(specs)
        called = []
        monkeypatch.setattr(
            mod_install,
            "install",
            lambda *a, **k: called.append((a, k)) or {"mod": "FAKE"},
        )
        with pytest.raises(mod_install.InstallError, match="refusing --apply"):
            pb_build.install_brief(
                mod_path=mod_path, pack="Mu Test", apply=True, info=_make_info()
            )
        assert called == []

    def test_apply_refuses_receipt_sha_mismatch_and_accepts_matching_sha(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6179 N1: receipt fbmod_sha256 must match the file before --apply."""
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_bytes = b"presentation-installable-bytes"
        mod_path.write_bytes(mod_bytes)
        receipt_path = tmp_path / "build_receipt.json"
        receipt_path.write_text(
            json.dumps(
                {
                    "manifest_count": 280,
                    "status": "complete",
                    "fbmod_sha256": "0" * 64,
                }
            ),
            encoding="utf-8",
        )
        called = []
        monkeypatch.setattr(
            mod_install,
            "install",
            lambda *a, **k: called.append((a, k)) or {"mod": "FAKE"},
        )
        with pytest.raises(mod_install.InstallError, match="does not match"):
            pb_build.install_brief(
                mod_path=mod_path,
                pack="Mu Test",
                apply=True,
                preflight_result={"verdict": preflight.VERDICT_MATCH, "reasons": []},
            )
        assert called == []
        receipt_path.write_text(
            json.dumps(
                {
                    "manifest_count": 280,
                    "status": "complete",
                    "fbmod_sha256": _sha256_bytes(mod_bytes),
                }
            ),
            encoding="utf-8",
        )
        res = pb_build.install_brief(
            mod_path=mod_path,
            pack="Mu Test",
            apply=True,
            preflight_result={"verdict": preflight.VERDICT_MATCH, "reasons": []},
        )
        assert res["applied"] is True
        assert len(called) == 1

    @pytest.mark.parametrize("pack_name", ["Mu Base", "mu base", "  Mu Base  ", ""])
    @pytest.mark.parametrize("apply_flag", [False, True])
    def test_mu_base_always_refused(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        pack_name: str,
        apply_flag: bool,
    ):
        def _forbid_install(*args, **kwargs):
            raise AssertionError("Mu Base refusal must happen before install.install")

        monkeypatch.setattr(mod_install, "install", _forbid_install)
        with pytest.raises(mod_install.InstallError, match="Mu Base"):
            pb_build.install_brief(
                mod_path=tmp_path / "mu_presentation.fbmod",
                pack=pack_name,
                apply=apply_flag,
            )

    def test_apply_delegates_to_mod_builder_install(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        captured: dict[str, Any] = {}

        def _fake_install(fbmod_path, pack=mod_install.DEFAULT_PACK, name=None, **_kwargs):
            captured["fbmod_path"] = fbmod_path
            captured["pack"] = pack
            captured["name"] = name
            return {"mod": f"/Mods/{name}", "pack": pack, "backup": "/backup.json"}

        monkeypatch.setattr(mod_install, "install", _fake_install)
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_bytes = b"presentation-installable-bytes"
        mod_path.write_bytes(mod_bytes)
        (tmp_path / "build_receipt.json").write_text(
            json.dumps(
                {
                    "manifest_count": 280,
                    "status": "complete",
                    "fbmod_sha256": _sha256_bytes(mod_bytes),
                }
            ),
            encoding="utf-8",
        )
        res = pb_build.install_brief(
            mod_path=mod_path,
            pack="Mu Test",
            apply=True,
            preflight_result={"verdict": preflight.VERDICT_MATCH, "reasons": []},
        )
        assert res["ok"] is True
        assert res["applied"] is True
        assert res["preflight"]["verdict"] == preflight.VERDICT_MATCH
        assert captured == {
            "fbmod_path": str(mod_path),
            "pack": "Mu Test",
            "name": "Mu_Presentation.fbmod",
        }
        assert res["install_result"]["mod"] == "/Mods/Mu_Presentation.fbmod"

    @pytest.mark.parametrize("verdict", ["STALE_MOD", "CACHE_STALE", "NO_GAME_DATA"])
    def test_apply_refuses_unless_preflight_is_match(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verdict: str
    ):
        """L1: --apply used to skip check_stamp and install regardless of the stamp."""
        called = []

        def _forbid_install(*args, **kwargs):
            called.append(args)
            raise AssertionError("install must not run when preflight is not MATCH")

        monkeypatch.setattr(mod_install, "install", _forbid_install)
        mod_bytes = b"presentation-preflight-bytes"
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_path.write_bytes(mod_bytes)
        (tmp_path / "build_receipt.json").write_text(
            json.dumps(
                {
                    "manifest_count": 280,
                    "status": "complete",
                    "fbmod_sha256": _sha256_bytes(mod_bytes),
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(mod_install.InstallError, match="refusing --apply"):
            pb_build.install_brief(
                mod_path=mod_path,
                pack="Mu Test",
                apply=True,
                preflight_result={"verdict": verdict, "reasons": ["x"]},
            )
        assert called == []

    def test_apply_with_no_stamp_refuses_without_a_game(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        def _forbid_install(*args, **kwargs):
            raise AssertionError("install must not run without a MATCH preflight")

        monkeypatch.setattr(mod_install, "install", _forbid_install)
        mod_bytes = b"presentation-no-stamp-bytes"
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_path.write_bytes(mod_bytes)
        (tmp_path / "build_receipt.json").write_text(
            json.dumps(
                {
                    "manifest_count": 280,
                    "status": "complete",
                    "fbmod_sha256": _sha256_bytes(mod_bytes),
                }
            ),
            encoding="utf-8",
        )
        stamp_calls = []

        def _no_game_data(path, info=None):
            stamp_calls.append((path, info))
            return {
                "verdict": preflight.VERDICT_NO_GAME_DATA,
                "reasons": ["no game data"],
            }

        monkeypatch.setattr(preflight, "check_stamp", _no_game_data)
        with pytest.raises(mod_install.InstallError, match="refusing --apply"):
            pb_build.install_brief(mod_path=mod_path, pack="Mu Test", apply=True)
        assert len(stamp_calls) == 1


class TestRunBuildD35:
    """D35 through the real `run_build` path (M-2153 H2.1-H2.4)."""

    def test_allow_list_is_exactly_the_17_plus_25_d35_approved_paths(self, tmp_path: Path):
        specs = generate_default_manifest()
        path, rows = pb_build.write_original_identity_allow_list(specs, tmp_path / "b")
        lines = [
            ln
            for ln in path.read_text(encoding="utf-8").splitlines()
            if ln and not ln.startswith("#")
        ]
        expected_original = set(ORIGINAL_IDENTITY_OVERWRITES)
        expected_media = set(manifest_mod.IN_PLACE_MEDIA_OWNER_PATHS)
        expected_exact = {p.lower() for p in manifest_mod.U1R_EXACT_PATH_OVERWRITES}
        expected_all = expected_original | expected_media | expected_exact
        assert len(expected_media) == 25
        assert len(expected_exact) == 3
        # The autouse mini fixture adds one synthetic owner path beside the 25 real ones.
        assert manifest_mod.APPROVED_IN_PLACE_MEDIA_PATHS == frozenset(expected_media | _MINI_APPROVED_MEDIA)
        assert len(in_place_media_destinations(specs)) == 25
        assert set(in_place_media_destinations(specs)) == expected_media
        assert len(lines) == len(expected_all) == 45
        assert set(lines) == expected_all
        assert lines == sorted(expected_all)
        assert all("*" not in line and "?" not in line for line in lines)
        assert not any(line.startswith("mu/presentation/") or line.startswith("mu/research/") for line in lines)
        # Build 1B approves all 25 baseline media owner paths, so no baseline gap remains.
        gaps = manifest_mod.known_media_gap_paths()
        assert gaps == []
        assert not (set(gaps) & set(lines))
        # write_original_identity_allow_list returns the 17 original-identity rows;
        # run_build combines them with the 25 in_place_media_overwrites rows and the 3
        # M-6194 exact_path_overwrites rows for 45 qa.csv rows, while the receipt lists
        # them separately.
        assert len(rows) == 17
        assert {row["file"] for row in rows} == expected_original
        assert all(row["spec"] for row in rows)
        media_rows = in_place_media_overwrites(specs)
        assert len(media_rows) == 25
        assert {row["file"] for row in media_rows} == expected_media
        assert all(row["kind"] in ("ebx_edit", "flow_res") for row in media_rows)

    def test_plan_build_default_manifest_dests_satisfy_harness_prefix(self, tmp_path: Path):
        """The audit's repro, ported: every write target is owned or allow-listed exactly."""
        from tools.presentation_builder.manifest import (
            ORIGINAL_IDENTITY_OVERWRITES_SET,
            is_owned_write_path,
        )

        specs = generate_default_manifest()
        build_dir = tmp_path / "plan"
        steps = pb_build.plan_build(specs, build_dir)
        media_set = set(in_place_media_destinations(specs))
        exact_set = {p.lower() for p in manifest_mod.U1R_EXACT_PATH_OVERWRITES}

        def allowed(path: str) -> bool:
            norm = path.strip().lower()
            return (
                is_owned_write_path(path)
                or norm in ORIGINAL_IDENTITY_OVERWRITES_SET
                or norm in media_set
                or norm in exact_set
            )

        violations: list[tuple[int, str, str, str]] = []
        for index, step in enumerate(steps):
            cmd = step["command"]
            verb = step["verb"]
            if verb in ("res-clone", "texture-clone", "ebx-clone"):
                if not allowed(cmd[3]):
                    violations.append((index, verb, "dest", cmd[3]))
                if "--res" in cmd and not allowed(cmd[cmd.index("--res") + 1]):
                    violations.append((index, verb, "res", cmd[cmd.index("--res") + 1]))
            if verb == "hud-conference-route" and not allowed(cmd[2]):
                violations.append((index, verb, "hud", cmd[2]))
            if verb == "banner-route" and not allowed(cmd[3]):
                violations.append((index, verb, "chooser", cmd[3]))
            if verb == "presentation-network-route" and not allowed(
                "UI/Screen/InGame/ScoreHud/ScoreHudWrapper"
            ):
                violations.append((index, verb, "wrapper", "UI/Screen/InGame/ScoreHud/ScoreHudWrapper"))
            if verb == "import-res" and not allowed(cmd[2]):
                violations.append((index, verb, "import-res", cmd[2]))
            if verb == "import-cas":
                dest_path = cmd[2].split("#chunk:", 1)[0]
                if not allowed(dest_path):
                    violations.append((index, verb, "import-cas", dest_path))
            if verb == "ebx-set" and cmd[4].startswith("asset:") and not allowed(cmd[4][6:]):
                violations.append((index, verb, "asset:", cmd[4][6:]))
        assert violations == [], f"{len(violations)} write targets are not writable: {violations[:5]}"

    def test_plan_build_flags_every_write_step_with_the_allow_list(self, tmp_path: Path):
        specs = generate_default_manifest()
        build_dir = tmp_path / "plan"
        allow = pb_build.allow_list_path(build_dir)
        steps = pb_build.plan_build(specs, build_dir)
        write_steps = [
            s
            for s in steps
            if s["kind"] == "harness"
            and s["verb"]
            in (
                "res-clone",
                "texture-clone",
                "ebx-clone",
                "presentation-network-route",
                "banner-route",
                "import-texture",
                "import-res",
                "import-cas",
            )
        ]
        verbs = {s["verb"] for s in write_steps}
        assert verbs == {
            "res-clone",
            "texture-clone",
            "ebx-clone",
            "presentation-network-route",
            "banner-route",
            "import-texture",
            "import-res",
            "import-cas",
        }
        assert len(write_steps) == 348  # 50 fonts + 109 ebx clones + 69 texture templates + 69 imports + 2 routing verbs + 1 flow import + 48 movie imports
        for step in write_steps:
            cmd = step["command"]
            assert "--allow-original-file" in cmd, step
            assert cmd[cmd.index("--allow-original-file") + 1] == str(allow)
        # D52: zero deferred gap steps in the complete plan.
        deferred = [s for s in steps if s["kind"] == "manual_or_deferred_step"]
        assert deferred == []

    def test_run_build_writes_the_allow_list_and_qa_csv(self, tmp_path: Path):
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        build_dir = tmp_path / "build"
        build_dir.mkdir()
        recorded: list[list[str]] = []

        expected_allow_lines = sorted(
            set(in_place_media_destinations(specs))
            | {p.lower() for p in pb_build.U1R_EXACT_PATH_OVERWRITES}
            if False
            else set(in_place_media_destinations(specs))
            | {"ui/screen/ingame/scorehud/scorehudwrapper", "global/rime/rimefontconfig"}
        )

        def _fake_harness(cmd: list[str]) -> dict[str, Any]:
            recorded.append(list(cmd))
            if cmd[0] == "ebx-dump":
                out = Path(cmd[2])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text("{}", encoding="utf-8")
            elif cmd[0] == "export-mod":
                Path(cmd[2]).write_bytes(_make_synthetic_fbmod_bytes(media_specs=specs))
            if cmd[0] in ("import-res", "import-cas"):
                dest = cmd[2].split("#", 1)[0].strip().lower()
                return {
                    "ok": True,
                    "destination": dest,
                    "original_identity_overwrite": dest in expected_allow_lines,
                }
            if cmd[0] == "presentation-network-route":
                return {
                    "ok": True,
                    "destination": "UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
                    "original_identity_overwrite": True,
                    "exact_path_overwrites": ["UI/Screen/InGame/ScoreHud/ScoreHudWrapper"],
                }
            if cmd[0] == "res-clone" and "--register-font" in cmd:
                return {
                    "ok": True,
                    "destination": cmd[3],
                    "original_identity_overwrite": False,
                    "exact_path_overwrites": ["global/rime/rimefontconfig"],
                }
            return {"ok": True}
        receipt = pb_build.run_build(
            manifest_path=manifest_path,
            build_dir=build_dir,
            assets_root=assets_root,
            harness_runner=_fake_harness,
            info_data=_make_info(),
        )
        allow = build_dir / "work" / "original_identity_allow_list.txt"
        assert allow.is_file()
        assert receipt["allow_list_path"] == str(allow)
        allow_lines = [
            ln
            for ln in allow.read_text(encoding="utf-8").splitlines()
            if ln and not ln.startswith("#")
        ]
        # The mini manifest declares no original-identity overwrite but writes its flow RES
        # and movie EBX/chunk owner in place plus the two M-6194 exact edits it declares
        # (wrapper + rimefontconfig), so all four exact media/M-6194 paths are listed.
        assert allow_lines == expected_allow_lines
        assert "muse/broadcastpresentation/assets/packages/pregame/prg_sizzle_flow_p" in allow_lines
        assert "content/fmv/ig/high/bumper_intro" in allow_lines
        assert receipt["original_identity_overwrites"] == []
        assert {row["file"] for row in receipt["in_place_media_overwrites"]} == set(
            in_place_media_destinations(specs)
        )
        assert {row["file"] for row in receipt["exact_path_overwrites"]} == {
            "UI/Screen/InGame/ScoreHud/ScoreHudWrapper",
            "global/rime/rimefontconfig",
        }
        qa = Path(receipt["qa_csv_path"])
        assert qa.is_file()
        qa_lines = qa.read_text(encoding="utf-8").splitlines()
        assert qa_lines[0] == "spec,kind,file,original_path,status"
        # the mini manifest has 0 original-identity + 2 media owner rows + 2 exact-path rows.
        assert len(qa_lines) == 5
        assert all(line.endswith(",written") for line in qa_lines[1:])
        assert {line.split(",", 3)[2].lower() for line in qa_lines[1:]} == set(expected_allow_lines)

    def test_validate_staged_receipt_checks_converted_dds_and_rejects_tampering(
        self, tmp_path: Path
    ):
        import struct as _struct

        from tools.presentation_builder.stage import stage_assets

        assets_root = tmp_path / "assets"
        width, height = 4, 4
        chunk = bytes(range(16))
        res = bytearray(184)
        _struct.pack_into("<i", res, 0x0C, 66)
        _struct.pack_into("<H", res, 0x16, width)
        _struct.pack_into("<H", res, 0x18, height)
        res[0x1E] = 1
        _struct.pack_into("<I", res, 0x38, 16)
        _struct.pack_into("<I", res, 0x74, 16)
        (assets_root / "r5").mkdir(parents=True)
        (assets_root / "r5/tex.bin").write_bytes(chunk)
        (assets_root / "r5/res.bin").write_bytes(bytes(res))
        spec = AssetSpec(
            key="cbs.scorebug.converted_tex",
            network="cbs",
            asset_class="scorebug",
            kind="texture_clone",
            source_vanilla="ui/screen/ingame/scorehud/eatheme/customhud/maddenhero/scorehud_mh",
            dest_asset="mu/presentation/cbs/scorebug/converted_tex",
            bundles=[MADDENGAME_BUNDLE],
            payload_rel="r5/tex.bin",
            payload_sha256=_sha256_bytes(chunk),
            res_name="mu/presentation/cbs/scorebug/converted_tex",
            identity_mode="cloned",
            metadata={"res_payload_rel": "r5/res.bin"},
        )
        receipt = stage_assets([spec], tmp_path / "work", assets_root=assets_root)
        entries = {e["key"]: e for e in receipt["entries"]}
        assert Path(entries[spec.key]["staged_path"]).read_bytes().startswith(b"DDS ")
        pb_build._validate_staged_receipt([spec], entries)  # accepts converted DDS
        Path(entries[spec.key]["staged_path"]).write_bytes(b"tampered dds")
        with pytest.raises(pb_build.BuildError, match="SHA-256|does not match"):
            pb_build._validate_staged_receipt([spec], entries)

    def test_run_build_reports_harness_refusal_with_the_offending_spec(self, tmp_path: Path):
        from tools.mod_builder import harness as mod_harness

        _, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        build_dir = tmp_path / "build"

        def _refusing_harness(cmd: list[str]) -> dict[str, Any]:
            raise mod_harness.HarnessError(
                "MmcHarness res-clone failed: clone destination must be a new asset",
                result={"ok": False, "error": "refused"},
            )

        with pytest.raises(pb_build.BuildError) as excinfo:
            pb_build.run_build(
                manifest_path=manifest_path,
                build_dir=build_dir,
                assets_root=assets_root,
                harness_runner=_refusing_harness,
                info_data=_make_info(),
            )
        message = str(excinfo.value)
        assert "res-clone" in message
        assert "cbs.font.cbsbold" in message

        refusal = json.loads((build_dir / "build_receipt.json").read_text(encoding="utf-8"))
        assert refusal["refused"] is True
        assert refusal["ok"] is False
        assert refusal["complete"] is False
        assert refusal["asset_key"] == "cbs.font.cbsbold"
        assert refusal["verb"] == "res-clone"
        assert refusal["error"].startswith("MmcHarness res-clone failed")

    @pytest.mark.parametrize(
        "target_verb,target_key,target_phase",
        [
            ("import-res", "shared.prg_sizzle_flow_p", "flow_import"),
            ("import-cas", "mnf.movie_chunk.bumper_intro", "media_import"),
        ],
    )
    def test_run_build_reports_harness_refusal_of_new_import_verbs(
        self,
        tmp_path: Path,
        target_verb: str,
        target_key: str,
        target_phase: str,
    ):
        from tools.mod_builder import harness as mod_harness

        _, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        build_dir = tmp_path / f"refuse_{target_key}"
        seen_target = {"hit": False}

        def _refusing_harness(cmd: list[str]) -> dict[str, Any]:
            verb = cmd[0]
            if verb == "export-mod":
                Path(cmd[2]).write_bytes(_make_synthetic_fbmod_bytes())
            if verb == target_verb and not seen_target["hit"]:
                # Refuse the requested import step (the flow import-res is the first import-res).
                if target_verb == "import-cas" and "chunk" not in cmd:
                    return {"ok": True}
                seen_target["hit"] = True
                raise mod_harness.HarnessError(
                    f"MmcHarness {verb} failed: destination is not allow-listed",
                    result={"ok": False, "error": "refused"},
                )
            return {"ok": True}

        with pytest.raises(pb_build.BuildError) as excinfo:
            pb_build.run_build(
                manifest_path=manifest_path,
                build_dir=build_dir,
                assets_root=assets_root,
                harness_runner=_refusing_harness,
                info_data=_make_info(),
            )
        assert target_verb in str(excinfo.value)
        refusal = json.loads((build_dir / "build_receipt.json").read_text(encoding="utf-8"))
        assert refusal["refused"] is True
        assert refusal["ok"] is False
        assert refusal["complete"] is False
        assert refusal["asset_key"] == target_key
        assert refusal["verb"] == target_verb
        assert refusal["step"]["phase"] == target_phase
        assert "--allow-original-file" in refusal["command"]
        assert refusal["error"].startswith(f"MmcHarness {target_verb} failed")

    def test_five_hud_selective_font_steps_keep_register_font_chain_with_staged_ttf(
        self, tmp_path: Path
    ):
        """Audit-cp F1: the 5 original-identity fonts use res-clone --register-font with staged TTF."""
        assets_root = tmp_path / "assets"
        specs, manifest_path, _ = _make_mini_manifest_and_assets(tmp_path / "mini")
        # Rebuild a focused manifest: the two shared placeholders + AFC HUD clone + 5 fonts.
        specs = [s for s in specs if s.key in (
            "shared.scorehud_wrapper",
            "shared.rimefontconfig",
            "cbs.scorebug.scorehud_mh_cbs",
        )]
        font_dests = [p for p in ORIGINAL_IDENTITY_OVERWRITES if p.startswith("content/ui/fonts/")]
        assert len(font_dests) == 5
        expected_sha: dict[str, str] = {}
        for idx, dest in enumerate(font_dests):
            stem = dest.rsplit("/", 1)[-1]
            family = f"Mu_CBS_{stem}"
            encoded = family.encode("utf-16-be")
            name_header = b"\x00\x00\x00\x01\x00\x12"
            import struct as _struct

            name_record = _struct.pack(">HHHHHH", 3, 1, 0x0409, 1, len(encoded), 0)
            name_table = name_header + name_record + encoded
            sfnt_header = _struct.pack(">4sHHHH", b"\x00\x01\x00\x00", 1, 16, 0, 0)
            table_rec = _struct.pack(">4sIII", b"name", 0, 28, len(name_table))
            payload = sfnt_header + table_rec + name_table + bytes([idx])
            rel = f"r5/cbs/decoded/{stem}.bin"
            dest_file = assets_root / rel
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            dest_file.write_bytes(payload)
            sha = _sha256_bytes(payload)
            expected_sha[dest] = sha
            specs.append(
                AssetSpec(
                    key=f"cbs.hud_selective.font.{stem}",
                    network="cbs",
                    asset_class="font_ttf",
                    kind="res_clone",
                    source_vanilla="content/ui/fonts/nordtmedium",
                    dest_asset=dest,
                    bundles=[FONT_CONFIG_BUNDLE],
                    payload_rel=rel,
                    payload_sha256=sha,
                    res_name=dest,
                    font_family=family,
                    identity_mode="original_identity",
                    metadata={"closure": "hud_selective", "has_res": True, "res_type": 104436933},
                )
            )
        manifest_path = tmp_path / "fonts_manifest.json"
        save_manifest(specs, manifest_path)
        build_dir = tmp_path / "font_build"
        allow = str(pb_build.allow_list_path(build_dir))

        from tools.presentation_builder.stage import stage_assets

        receipt = stage_assets(specs, build_dir / "work", assets_root=assets_root)
        by_key = {e["key"]: e for e in receipt["entries"]}
        for spec in specs:
            if spec.asset_class != "font_ttf" or spec.identity_mode != "original_identity":
                continue
            entry = by_key[spec.key]
            assert entry["sha256"] == expected_sha[spec.dest_asset] == spec.payload_sha256
            assert Path(entry["staged_path"]).read_bytes()[:4] == b"\x00\x01\x00\x00"

        plan = pb_build.plan_build(specs, build_dir, staged_receipt=receipt)
        font_steps = [
            s for s in plan if s["verb"] == "res-clone" and s["phase"] == "font_ttf"
        ]
        assert len(font_steps) == 5
        assert not any(s["verb"] == "import-res" for s in plan)
        for step in font_steps:
            spec = next(s for s in specs if s.key == step["asset_key"])
            assert step["command"][2] == spec.source_vanilla
            assert step["command"][3] == spec.dest_asset
            assert "--zero-meta" in step["command"]
            assert "--register-font" in step["command"]
            staged_in = step["command"][step["command"].index("--in") + 1]
            assert staged_in == by_key[spec.key]["staged_path"]
            assert _sha256_bytes(Path(staged_in).read_bytes()) == spec.payload_sha256
            assert step["command"][step["command"].index("--in-sha256") + 1] == spec.payload_sha256
            assert step["command"][-2:] == ["--allow-original-file", allow]
            assert step["payload_sha256"] == spec.payload_sha256
            assert step["staged_sha256"] == spec.payload_sha256

        # Tampered staged bytes are refused before any harness step runs.
        font_entry = next(
            e
            for e in receipt["entries"]
            if e["asset_class"] == "font_ttf" and e["source"] == "baseline"
        )
        Path(font_entry["staged_path"]).write_bytes(b"\x00\x01\x00\x00TAMPERED")
        with pytest.raises(pb_build.BuildError, match="SHA-256|does not match"):
            pb_build.plan_build(specs, build_dir, staged_receipt=receipt)



def test_validate_staged_receipt_checks_owned_generated_dds_tampering(tmp_path: Path):
    from tools.presentation_builder.stage import stage_assets

    spec = next(
        s for s in generate_default_manifest()
        if s.key == "cbs.omission.wildcard_corner_cbs" and s.source_origin == "owned"
    )
    receipt = stage_assets([spec], tmp_path / "work")
    entry = receipt["entries"][0]
    # The authentic staging receipt and DDS pass build planning validation.
    pb_build._validate_staged_receipt([spec], {spec.key: entry})
    staged_file = Path(entry["staged_path"])
    original = staged_file.read_bytes()
    tampered = bytearray(original)
    tampered[-1] ^= 0xFF
    staged_file.write_bytes(bytes(tampered))
    with pytest.raises(pb_build.BuildError, match="does not match its staging receipt"):
        pb_build._validate_staged_receipt([spec], {spec.key: entry})
    # A receipt matching the disk still fails when the manifest's owned pin disagrees.
    staged_file.write_bytes(original)
    pb_build._validate_staged_receipt([spec], {spec.key: entry})
    bad_meta = json.loads(json.dumps(spec.metadata))
    bad_meta["owned_replacement"]["asset_sha256"] = "0" * 64
    bad_spec = manifest_mod.AssetSpec(**{**spec.__dict__, "metadata": bad_meta})
    with pytest.raises(pb_build.BuildError, match="owned generated texture SHA-256 mismatch"):
        pb_build._validate_staged_receipt([bad_spec], {spec.key: entry})

class TestAuditCp6188Followups:
    """Offline regressions for audit-cp M-6188 (N3 tests, N4, N5 and report nits)."""

    @staticmethod
    def _write_ebx_dump(cmd: list[str]) -> None:
        out = Path(cmd[2])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("{}", encoding="utf-8")

    @classmethod
    def _success_harness(cls, payload: bytes):
        def _harness(cmd: list[str]) -> dict[str, Any]:
            if cmd[0] == "ebx-dump":
                cls._write_ebx_dump(cmd)
            elif cmd[0] == "export-mod":
                Path(cmd[2]).write_bytes(payload)
            return {"ok": True}

        return _harness

    @classmethod
    def _refusing_harness(cls):
        from tools.mod_builder import harness as mod_harness

        def _harness(cmd: list[str]) -> dict[str, Any]:
            if cmd[0] == "import-cas":
                raise mod_harness.HarnessError("simulated import-cas refusal")
            if cmd[0] == "ebx-dump":
                cls._write_ebx_dump(cmd)
            return {"ok": True}

        return _harness

    @staticmethod
    def _plant_mod_and_receipt(
        build_dir: Path, mod_bytes: bytes, receipt: dict[str, Any]
    ) -> tuple[Path, Path]:
        build_dir.mkdir(parents=True, exist_ok=True)
        mod_path = build_dir / "mu_presentation.fbmod"
        mod_path.write_bytes(mod_bytes)
        receipt_path = build_dir / "build_receipt.json"
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        return mod_path, receipt_path

    def test_dry_run_leaves_existing_mod_in_place_without_previous(
        self, tmp_path: Path
    ):
        """Audit-cp M-6188 N3: a dry run never sidelines an existing .fbmod."""
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path / "mini")
        build_dir = tmp_path / "dry_previous"
        old_bytes = b"EXISTING_MOD_BYTES"
        old_receipt = {
            "manifest_count": len(specs),
            "status": "complete",
            "fbmod_sha256": _sha256_bytes(old_bytes),
        }
        mod_path, receipt_path = self._plant_mod_and_receipt(
            build_dir, old_bytes, old_receipt
        )
        old_receipt_text = receipt_path.read_text(encoding="utf-8")
        pb_build.run_build(
            manifest_path=manifest_path,
            build_dir=build_dir,
            assets_root=assets_root,
            dry_run=True,
        )
        assert mod_path.read_bytes() == old_bytes
        assert receipt_path.read_text(encoding="utf-8") == old_receipt_text
        assert not (build_dir / "mu_presentation.previous.fbmod").exists()
        assert not list(build_dir.glob("*.previous*"))

    @pytest.mark.parametrize(
        "failure", ["missing_manifest", "invalid_manifest", "ebx_readable_false"]
    )
    def test_early_build_failures_leave_existing_mod_and_receipt_untouched(
        self, tmp_path: Path, failure: str
    ):
        """Audit-cp M-6188 N4: nothing moves before validation, info and staging pass."""
        import copy

        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path / "mini")
        build_dir = tmp_path / failure
        old_bytes = b"OLD_GOOD_MOD_BYTES"
        old_receipt = {
            "marker": "OLD_RECEIPT",
            "manifest_count": len(specs),
            "status": "complete",
            "fbmod_sha256": _sha256_bytes(old_bytes),
        }
        mod_path, receipt_path = self._plant_mod_and_receipt(
            build_dir, old_bytes, old_receipt
        )
        old_receipt_text = receipt_path.read_text(encoding="utf-8")
        if failure == "missing_manifest":
            with pytest.raises(FileNotFoundError):
                pb_build.run_build(
                    manifest_path=tmp_path / "does_not_exist_manifest.json",
                    build_dir=build_dir,
                    assets_root=assets_root,
                    info_data=_make_info(),
                )
        elif failure == "invalid_manifest":
            movie = next(
                spec
                for spec in specs
                if spec.kind == "ebx_edit" and spec.asset_class == "movie"
            )
            bad_movie = copy.deepcopy(movie)
            bad_movie.payload_sha256 = "not-a-sha"
            bad_manifest = tmp_path / "invalid_manifest.json"
            save_manifest([bad_movie], bad_manifest)
            with pytest.raises(pb_build.BuildError, match="Manifest validation failed"):
                pb_build.run_build(
                    manifest_path=bad_manifest,
                    build_dir=build_dir,
                    assets_root=assets_root,
                    info_data=_make_info(),
                )
        else:
            with pytest.raises(pb_build.BuildVerificationError, match="ebx_readable"):
                pb_build.run_build(
                    manifest_path=manifest_path,
                    build_dir=build_dir,
                    assets_root=assets_root,
                    info_data=_make_info(ebx_readable=False),
                )
        assert mod_path.read_bytes() == old_bytes
        assert receipt_path.read_text(encoding="utf-8") == old_receipt_text
        assert not list(build_dir.glob("*.previous*"))

    def test_refused_rebuild_keeps_old_receipt_beside_previous_mod(
        self, tmp_path: Path
    ):
        """Audit-cp M-6188 N4: the old mod and its receipt move as a pair to `.previous`."""
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path / "mini")
        build_dir = tmp_path / "refused_pair"
        old_bytes = b"OLD_MOD_WITH_RECEIPT"
        old_receipt = {
            "marker": "OLD_RECEIPT",
            "manifest_count": len(specs),
            "status": "complete",
            "fbmod_sha256": _sha256_bytes(old_bytes),
        }
        mod_path, receipt_path = self._plant_mod_and_receipt(
            build_dir, old_bytes, old_receipt
        )
        with pytest.raises(pb_build.BuildError, match="import-cas"):
            pb_build.run_build(
                manifest_path=manifest_path,
                build_dir=build_dir,
                assets_root=assets_root,
                harness_runner=self._refusing_harness(),
                info_data=_make_info(),
            )
        assert not mod_path.exists()
        assert (build_dir / "mu_presentation.previous.fbmod").read_bytes() == old_bytes
        previous_receipt = build_dir / "build_receipt.previous.json"
        assert previous_receipt.is_file()
        assert json.loads(previous_receipt.read_text(encoding="utf-8"))["marker"] == "OLD_RECEIPT"
        refused = json.loads(receipt_path.read_text(encoding="utf-8"))
        assert refused["status"] == "refused"

    def test_repeated_builds_rotate_previous_pair_without_dropping_a_mod(
        self, tmp_path: Path
    ):
        """Audit-cp M-6188 N4: GOOD then two more builds preserves every earlier mod."""
        specs, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path / "mini")
        build_dir = tmp_path / "rotate"
        old_bytes = b"OLD_MOD_BYTES"
        old_receipt = {
            "marker": "OLD_RECEIPT",
            "manifest_count": len(specs),
            "status": "complete",
            "fbmod_sha256": _sha256_bytes(old_bytes),
        }
        self._plant_mod_and_receipt(build_dir, old_bytes, old_receipt)
        good_a = _make_synthetic_fbmod_bytes(media_specs=specs, title="GOOD_A")
        good_b = _make_synthetic_fbmod_bytes(media_specs=specs, title="GOOD_B")
        assert good_a != good_b

        receipt_a = pb_build.run_build(
            manifest_path=manifest_path,
            build_dir=build_dir,
            assets_root=assets_root,
            harness_runner=self._success_harness(good_a),
            info_data=_make_info(),
        )
        assert receipt_a["status"] == "complete"
        assert (build_dir / "mu_presentation.fbmod").read_bytes() == good_a
        assert (build_dir / "mu_presentation.previous.fbmod").read_bytes() == old_bytes
        assert (
            json.loads((build_dir / "build_receipt.previous.json").read_text(encoding="utf-8"))[
                "marker"
            ]
            == "OLD_RECEIPT"
        )

        receipt_b = pb_build.run_build(
            manifest_path=manifest_path,
            build_dir=build_dir,
            assets_root=assets_root,
            harness_runner=self._success_harness(good_b),
            info_data=_make_info(),
        )
        assert receipt_b["status"] == "complete"
        assert (build_dir / "mu_presentation.fbmod").read_bytes() == good_b
        assert (build_dir / "mu_presentation.previous.fbmod").read_bytes() == good_a
        assert (build_dir / "mu_presentation.previous.1.fbmod").read_bytes() == old_bytes
        assert (
            json.loads(
                (build_dir / "build_receipt.previous.1.json").read_text(encoding="utf-8")
            )["marker"]
            == "OLD_RECEIPT"
        )

        with pytest.raises(pb_build.BuildError, match="import-cas"):
            pb_build.run_build(
                manifest_path=manifest_path,
                build_dir=build_dir,
                assets_root=assets_root,
                harness_runner=self._refusing_harness(),
                info_data=_make_info(),
            )
        assert not (build_dir / "mu_presentation.fbmod").exists()
        assert (build_dir / "mu_presentation.previous.fbmod").read_bytes() == good_b
        assert (build_dir / "mu_presentation.previous.1.fbmod").read_bytes() == old_bytes
        assert (build_dir / "mu_presentation.previous.2.fbmod").read_bytes() == good_a
        assert (
            json.loads(
                (build_dir / "build_receipt.previous.2.json").read_text(encoding="utf-8")
            )["status"]
            == "complete"
        )
        preserved = {path.read_bytes() for path in build_dir.glob("*.fbmod")}
        assert {old_bytes, good_a, good_b} <= preserved

    def test_write_qa_csv_movie_with_only_ebx_step_is_deferred(self, tmp_path: Path):
        """Audit-cp M-6188 N3: a movie with no chunk step is never counted written."""
        owner = "content/fmv/ig/high/bumper_nfl_tn_high"
        rows = [
            {
                "spec": "mnf.movie_ebx.bumper_nfl_tn_high",
                "kind": "ebx_edit",
                "file": owner,
                "original_path": owner,
            }
        ]
        ebx_step = {
            "verb": "import-cas",
            "status": "ok",
            "dest_asset": owner,
            "command": ["import-cas", "--kind", "ebx"],
            "result": {"original_identity_overwrite": True, "destination": owner},
        }
        split_by_owner = Path(pb_build.write_qa_csv(rows, [ebx_step], tmp_path / "only_ebx"))
        with split_by_owner.open(encoding="utf-8", newline="") as handle:
            assert list(csv.DictReader(handle))[0]["status"] == pb_build.DEFERRED_STATUS
        chunk_step = {
            "verb": "import-cas",
            "status": "ok",
            "dest_asset": owner + "#chunk:1eab2fd6-c7d4-71eb-3903-54276e5973ec",
            "command": ["import-cas", "--kind", "chunk"],
            "result": {"original_identity_overwrite": True, "destination": owner},
        }
        both = Path(
            pb_build.write_qa_csv(rows, [ebx_step, chunk_step], tmp_path / "both_steps")
        )
        with both.open(encoding="utf-8", newline="") as handle:
            assert list(csv.DictReader(handle))[0]["status"] == pb_build.OVERWRITE_WRITTEN

    def test_custom_manifest_chunk_before_ebx_still_requires_both_halves(
        self, tmp_path: Path
    ):
        """Audit-cp M-6188 nit: owner row kind stays ebx_edit even when chunk lists first."""
        specs = generate_default_manifest()
        owner = "content/fmv/ig/high/bumper_nfl_tn_high"
        chunk = next(
            spec
            for spec in specs
            if spec.kind == "movie_chunk"
            and spec.dest_asset.strip().lower().startswith(owner + "#chunk:")
        )
        ebx = next(
            spec
            for spec in specs
            if spec.kind == "ebx_edit" and spec.dest_asset.strip().lower() == owner
        )
        ordered = [chunk, ebx] + [
            spec for spec in specs if spec is not chunk and spec is not ebx
        ]
        rows = in_place_media_overwrites(ordered)
        row = next(
            item for item in rows if item["file"].strip().lower() == owner
        )
        assert row["kind"] == "ebx_edit"
        ebx_step = {
            "verb": "import-cas",
            "status": "ok",
            "dest_asset": owner,
            "command": ["import-cas", "--kind", "ebx"],
            "result": {"original_identity_overwrite": False, "destination": owner},
        }
        chunk_step = {
            "verb": "import-cas",
            "status": "ok",
            "dest_asset": chunk.dest_asset,
            "command": ["import-cas", "--kind", "chunk"],
            "result": {"original_identity_overwrite": True, "destination": owner},
        }
        path = Path(pb_build.write_qa_csv([row], [ebx_step, chunk_step], tmp_path))
        with path.open(encoding="utf-8", newline="") as handle:
            assert list(csv.DictReader(handle))[0]["status"] == pb_build.DEFERRED_STATUS

    def test_apply_refuses_partial_receipt_with_matching_sha(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6188 N3: a non-complete receipt is refused even when its SHA matches."""
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_bytes = b"presentation-partial-bytes"
        mod_path.write_bytes(mod_bytes)
        (tmp_path / "build_receipt.json").write_text(
            json.dumps(
                {
                    "manifest_count": 280,
                    "status": "partial",
                    "fbmod_sha256": _sha256_bytes(mod_bytes),
                }
            ),
            encoding="utf-8",
        )
        called = []
        monkeypatch.setattr(
            mod_install,
            "install",
            lambda *a, **k: called.append((a, k)) or {"mod": "FAKE"},
        )
        with pytest.raises(mod_install.InstallError, match="refusing --apply"):
            pb_build.install_brief(
                mod_path=mod_path,
                pack="Mu Test",
                apply=True,
                preflight_result={"verdict": preflight.VERDICT_MATCH, "reasons": []},
            )
        assert called == []

    @pytest.mark.parametrize("receipt_bytes", [b"{not-json", b"not-utf8:\xff\xfe"])
    def test_apply_refuses_corrupt_or_unreadable_receipt(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        receipt_bytes: bytes,
    ):
        """Audit-cp M-6188 N3 + nit: corrupt and non-UTF-8 receipts are clean refusals."""
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_path.write_bytes(b"presentation-bytes")
        (tmp_path / "build_receipt.json").write_bytes(receipt_bytes)
        called = []
        monkeypatch.setattr(
            mod_install,
            "install",
            lambda *a, **k: called.append((a, k)) or {"mod": "FAKE"},
        )
        dry = pb_build.install_brief(mod_path=mod_path, pack="Mu Test", apply=False)
        assert any("could not be read" in warning for warning in dry["warnings"])
        with pytest.raises(mod_install.InstallError, match="refusing --apply"):
            pb_build.install_brief(
                mod_path=mod_path,
                pack="Mu Test",
                apply=True,
                preflight_result={"verdict": preflight.VERDICT_MATCH, "reasons": []},
            )
        assert called == []

    def test_install_brief_no_sibling_receipt_warns_then_refuses_apply(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6188 N5: a missing sibling receipt warns in dry mode and refuses --apply."""
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_path.write_bytes(b"presentation-no-receipt-bytes")
        dry = pb_build.install_brief(mod_path=mod_path, pack="Mu Test", apply=False)
        assert any(
            "no sibling build_receipt.json" in warning for warning in dry["warnings"]
        )
        called = []
        monkeypatch.setattr(
            mod_install,
            "install",
            lambda *a, **k: called.append((a, k)) or {"mod": "FAKE"},
        )
        with pytest.raises(mod_install.InstallError, match="no sibling build_receipt.json"):
            pb_build.install_brief(
                mod_path=mod_path,
                pack="Mu Test",
                apply=True,
                preflight_result={"verdict": preflight.VERDICT_MATCH, "reasons": []},
            )
        assert called == []

    def test_apply_refuses_build_killed_after_export_in_fresh_folder(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        """Audit-cp M-6188 N5: a fresh folder left with only a .fbmod is refused by --apply."""
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_path.write_bytes(_make_synthetic_fbmod_bytes())
        called = []
        monkeypatch.setattr(
            mod_install,
            "install",
            lambda *a, **k: called.append((a, k)) or {"mod": "FAKE"},
        )
        with pytest.raises(mod_install.InstallError, match="refusing --apply"):
            pb_build.install_brief(
                mod_path=mod_path,
                pack="Mu Test",
                apply=True,
                preflight_result={"verdict": preflight.VERDICT_MATCH, "reasons": []},
            )
        assert called == []


class TestCliMain:
    def test_cli_manifest_json_and_out(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        out_path = tmp_path / "manifest.json"
        rc = cli_main.main(["manifest", "--out", str(out_path), "--json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is True
        assert payload["asset_count"] == 280
        assert payload["by_asset_class"]["movie"] == 48
        assert payload["by_asset_class"]["flow"] == 1
        assert payload["by_kind"]["flow_res"] == 1
        assert payload["by_kind"]["movie_chunk"] == 24
        assert payload["by_kind"]["ebx_edit"] == 27  # 3 handled shared edits + 24 movie EBX
        assert out_path.is_file()

    def test_cli_stage_json(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        _, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        work_dir = tmp_path / "stage_work"
        rc = cli_main.main(
            [
                "stage",
                "--manifest",
                str(manifest_path),
                "--work-dir",
                str(work_dir),
                "--assets-root",
                str(assets_root),
                "--json",
            ]
        )
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is True
        assert payload["staged_files"] == 6
        assert (work_dir / "staging_receipt.json").is_file()

    def test_cli_build_dry_run_json(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        build_dir = tmp_path / "cli_dry"
        rc = cli_main.main(["build", "--dry-run", "--build-dir", str(build_dir), "--json"])
        assert rc == 0  # D52 complete offline plan: 0 deferred steps
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is True
        assert payload["complete"] is True
        assert payload["status"] == "complete"
        assert payload["dry_run"] is True
        assert payload["manifest_count"] == 280
        assert payload["step_count"] == 448
        assert payload["harness_step_count"] == 448
        assert payload["deferred_step_count"] == 0
        assert payload["deferred_spec_kinds"] == {}
        assert payload["source_summary"]["vanilla"] == 181
        assert payload["source_summary"]["recovered_mod"] == 0
        assert payload["source_summary"]["recovered_media"] == 49
        assert payload["source_summary"]["owned"] == 50
        assert payload["source_summary"]["template_mapped"] == 72
        assert payload["known_media_gap_count"] == 0
        assert len(payload["original_identity_overwrites"]) == 17
        assert len(payload["in_place_media_overwrites"]) == 25
        assert len(payload["exact_path_overwrites"]) == 3
        assert payload["out_of_scope_media_gap_count"] == 7
        assert not build_dir.exists()

    def test_cli_install_brief_prints_stale_receipt_warning(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        """Audit-cp M-6179 N3: the CLI prints WARNING for a stale sibling receipt."""
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_path.write_bytes(b"presentation-mod")
        (tmp_path / "build_receipt.json").write_text(
            json.dumps(
                {
                    "manifest_count": 226,
                    "status": "complete",
                    "fbmod_sha256": _sha256_bytes(b"presentation-mod"),
                }
            ),
            encoding="utf-8",
        )
        rc = cli_main.main(["install-brief", "--mod", str(mod_path), "--pack", "Mu Test"])
        assert rc == 0
        out = capsys.readouterr().out
        assert "WARNING:" in out
        assert "226" in out and "280" in out

    def test_cli_check_stamp_delegates_to_preflight(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        mod_path = tmp_path / "mu_presentation.fbmod"
        mod_path.write_bytes(_make_synthetic_fbmod_bytes())
        assert parse_fbmod(mod_path)["game_version"] == BUILD_3487906

        info_match = tmp_path / "info_match.json"
        info_match.write_text(json.dumps(_make_info()), encoding="utf-8")
        rc_ok = cli_main.main(
            ["check-stamp", "--mod", str(mod_path), "--info-json", str(info_match), "--json"]
        )
        assert rc_ok == 0
        data_ok = json.loads(capsys.readouterr().out)
        assert data_ok["verdict"] == "MATCH"

        info_stale = tmp_path / "info_stale.json"
        info_stale.write_text(
            json.dumps(_make_info(game_build=3499999, cache_build=3499999)),
            encoding="utf-8",
        )
        rc_stale = cli_main.main(
            ["check-stamp", "--mod", str(mod_path), "--info-json", str(info_stale), "--json"]
        )
        assert rc_stale == 2
        data_stale = json.loads(capsys.readouterr().out)
        assert data_stale["verdict"] == "STALE_MOD"

    def test_cli_install_brief_and_mu_base_refusal(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ):
        mod_path = tmp_path / "mu_presentation.fbmod"
        rc_ok = cli_main.main(["install-brief", "--mod", str(mod_path), "--json"])
        assert rc_ok == 0
        data = json.loads(capsys.readouterr().out)
        assert data["ok"] is True
        assert data["applied"] is False
        assert data["pack"] == "Mu Test"

        rc_refuse = cli_main.main(
            ["install-brief", "--mod", str(mod_path), "--pack", "Mu Base", "--json"]
        )
        assert rc_refuse == 2
        err = json.loads(capsys.readouterr().out)
        assert err["ok"] is False
        assert "Mu Base" in err["error"]
