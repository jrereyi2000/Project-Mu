"""Offline unit tests for tools/presentation_builder/build.py and __main__.py (U4).

Uses synthetic format-9 .fbmod fixtures (via tests.test_fbmod_inspect.build_fbmod),
a mocked harness_runner, and tmp_path staged files; never invokes MmcHarness.exe,
never launches Madden, and never touches Mu Base / Mu Test / Mods / DB.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from tests.test_fbmod_inspect import build_fbmod, record
from tools.fbmod_inspect import ENCRYPTED_MAGIC, parse_fbmod
from tools.mod_builder import install as mod_install
from tools.presentation_builder import __main__ as cli_main
from tools.presentation_builder import build as pb_build
from tools.presentation_builder import preflight
from tools.presentation_builder.manifest import (
    CONFLICTING_SHARED_TEXTURES,
    CONFLICTING_TIMEOUT_FLOWS,
    FONT_CONFIG_BUNDLE,
    MADDENGAME_BUNDLE,
    AssetSpec,
    generate_default_manifest,
    save_manifest,
)

BUILD_3487906 = 3487906
FINGERPRINT_3487906 = "ea4ac90ba4ada460f8e9837e0b5d757a39e359a6"
BUILD_3468304 = 3468304
FINGERPRINT_3468304 = "f7fd7b7b82ebb659d33809e907f61fd38a3df855"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_synthetic_fbmod_bytes(
    *,
    game_version: int = BUILD_3487906,
    header_hash: str = FINGERPRINT_3487906,
    bundles_a: tuple[int, ...] = (1513049150,),
    bundles_b: tuple[int, ...] = (1904190826,),
    encrypted: bool = True,
    extra_records: list[bytes] | None = None,
    title: str = "Mu Presentation",
) -> bytes:
    payload0 = (ENCRYPTED_MAGIC if encrypted else b"PLAINRAW") + b"\x11" * 40
    payload1 = (ENCRYPTED_MAGIC if encrypted else b"DDS \x00\x00\x00\x00") + b"\x22" * 40
    records = [
        record(1, 0, "ui/screen/ingame/scorehud/scorehudwrapper", size=128, bundles=bundles_a),
        record(1, 1, "mu/presentation/cbs/fonts/cbsbold", size=256, bundles=bundles_b),
    ]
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
        ),
    ]
    manifest_path = tmp_path / "mini_manifest.json"
    save_manifest(specs, manifest_path)
    return specs, manifest_path, assets_root


class TestPlanBuild:
    def test_deterministic_step_ordering_and_deferred_entries(self, tmp_path: Path):
        specs, _, _ = _make_mini_manifest_and_assets(tmp_path)
        build_dir = tmp_path / "build"

        plan_a = pb_build.plan_build(specs, build_dir)
        plan_b = pb_build.plan_build(specs, build_dir)
        assert plan_a == plan_b

        harness_steps = [s for s in plan_a if s["kind"] == "harness"]
        deferred_steps = [s for s in plan_a if s["kind"] == "manual_or_deferred_step"]

        verbs = [s["verb"] for s in harness_steps]
        # Verify exact first-occurrence ordering across all build phases.
        expected_order = [
            "res-clone",
            "ebx-clone",
            "ebx-set",
            "texture-clone",
            "import-texture",
            "ebx-rewire",
            "hud-conference-route",
            "ebx-dump",
            "export-mod",
        ]
        first_indices = [verbs.index(v) for v in expected_order]
        assert first_indices == sorted(first_indices), f"unexpected verb order: {verbs}"
        assert verbs[-1] == "export-mod"

        # Verify key command flags & arguments.
        res_step = next(s for s in harness_steps if s["verb"] == "res-clone")
        assert "--zero-meta" in res_step["command"]
        assert "--register-font" in res_step["command"]
        assert "--bundle" in res_step["command"]

        set_step = next(s for s in harness_steps if s["verb"] == "ebx-set")
        assert set_step["command"][3] == "FontLookup[0].FontAssetPath"
        assert set_step["command"][4] == "mu/presentation/cbs/fonts/cbsbold"

        route_step = next(s for s in harness_steps if s["verb"] == "hud-conference-route")
        assert route_step["command"][2] == "mu/presentation/cbs/ScoreHud_MH_CBS"
        assert route_step["command"][3] == pb_build.DEFAULT_AFC_IDS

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

        # Verify flow_res and movie_chunk are explicitly deferred, never dropped or faked.
        deferred_keys = {s["asset_key"] for s in deferred_steps}
        assert deferred_keys == {"shared.prg_sizzle_flow_p", "mnf.movie_chunk.bumper_intro"}
        assert all(s["command"] == [] for s in deferred_steps)

    def test_plan_build_requires_afc_hud_in_specs(self, tmp_path: Path):
        specs, _, _ = _make_mini_manifest_and_assets(tmp_path)
        without_afc = [s for s in specs if s.key != "cbs.scorebug.scorehud_mh_cbs"]
        with pytest.raises(pb_build.BuildError, match="ScoreHud_MH"):
            pb_build.plan_build(without_afc, tmp_path / "build")

    def test_plan_build_on_default_275_manifest(self, tmp_path: Path):
        specs = generate_default_manifest()
        plan = pb_build.plan_build(specs, tmp_path / "build")
        deferred = [s for s in plan if s["kind"] == "manual_or_deferred_step"]
        assert any(s["asset_key"] == "shared.prg_sizzle_flow_p" for s in deferred)
        assert sum(1 for s in deferred if s["spec_kind"] == "movie_chunk") == 24
        route_steps = [s for s in plan if s["verb"] == "hud-conference-route"]
        assert len(route_steps) == 1
        assert route_steps[0]["command"][2].lower().startswith("mu/presentation/cbs/")

    def test_dry_run_never_invokes_harness_or_writes_files(self, tmp_path: Path):
        _, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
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
        assert res["dry_run"] is True
        assert res["manifest_count"] == 9
        assert res["deferred_step_count"] == 2
        assert calls == []
        assert not build_dir.exists()


class TestRunBuildMocked:
    def test_full_mocked_run_build_emits_fbmod_receipt_and_acceptance(self, tmp_path: Path):
        _, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        build_dir = tmp_path / "full_build"
        build_dir.mkdir(parents=True, exist_ok=True)

        # Plant a stale .fbproject and verify run_build deletes it before harness runs.
        stale_project = build_dir / "mu_presentation.fbproject"
        stale_project.write_bytes(b"STALE_OLD_PROJECT")
        stale_removed_before_first_call = {"checked": False}

        recorded_cmds: list[list[str]] = []
        synthetic_mod_bytes = _make_synthetic_fbmod_bytes()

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
        assert receipt["dry_run"] is False
        assert receipt["preflight"]["verdict"] == preflight.VERDICT_MATCH
        assert receipt["inspect"]["ok"] is True
        assert receipt["fbmod_sha256"] == _sha256_bytes(synthetic_mod_bytes)
        assert receipt["deferred_step_count"] == 2
        assert all(c[0] != "deferred" for c in recorded_cmds)

        fbmod_file = build_dir / "mu_presentation.fbmod"
        receipt_file = build_dir / "build_receipt.json"
        acceptance_file = build_dir / "ACCEPTANCE.md"
        assert fbmod_file.is_file()
        assert receipt_file.is_file()
        assert acceptance_file.is_file()

        disk_receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        assert disk_receipt["ok"] is True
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
        _, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        stale_bytes = _make_synthetic_fbmod_bytes(
            game_version=BUILD_3468304,
            header_hash=FINGERPRINT_3468304,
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
        _, manifest_path, assets_root = _make_mini_manifest_and_assets(tmp_path)
        mod_bytes = _make_synthetic_fbmod_bytes(
            game_version=BUILD_3487906,
            header_hash=FINGERPRINT_3487906,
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
        res = pb_build.install_brief(mod_path=mod_path, pack="Mu Test", apply=True)
        assert res["ok"] is True
        assert res["applied"] is True
        assert captured == {
            "fbmod_path": str(mod_path),
            "pack": "Mu Test",
            "name": "Mu_Presentation.fbmod",
        }
        assert res["install_result"]["mod"] == "/Mods/Mu_Presentation.fbmod"


class TestCliMain:
    def test_cli_manifest_json_and_out(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        out_path = tmp_path / "manifest.json"
        rc = cli_main.main(["manifest", "--out", str(out_path), "--json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is True
        assert payload["asset_count"] == 275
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
        assert payload["staged_files"] == 5
        assert (work_dir / "staging_receipt.json").is_file()

    def test_cli_build_dry_run_json(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
        build_dir = tmp_path / "cli_dry"
        rc = cli_main.main(["build", "--dry-run", "--build-dir", str(build_dir), "--json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is True
        assert payload["dry_run"] is True
        assert payload["manifest_count"] == 275
        assert payload["deferred_step_count"] > 0
        assert not build_dir.exists()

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
