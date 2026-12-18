"""Unified CLI for Project Mu's self-maintained presentation mod builder (U4).

Usage:
    python3 -m tools.presentation_builder manifest [--out PATH] [--assets-root DIR] [--json]
    python3 -m tools.presentation_builder stage [--manifest PATH] [--work-dir DIR] [--assets-root DIR] [--json]
    python3 -m tools.presentation_builder build [--dry-run] [--manifest PATH] [--build-dir DIR]
                                                [--assets-root DIR] [--afc-ids CSV]
                                                [--skip-preflight] [--json]
    python3 -m tools.presentation_builder check-stamp --mod PATH [...]
    python3 -m tools.presentation_builder install-brief [--mod PATH] [--pack NAME] [--apply] [--json]
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from typing import Any

from tools.mod_builder.harness import HarnessError
from tools.mod_builder.install import DEFAULT_PACK, InstallError

from . import preflight
from .build import (
    DEFAULT_AFC_IDS,
    DEFAULT_BUILD_DIR,
    BuildError,
    install_brief,
    run_build,
)
from .manifest import (
    MANIFEST_SCHEMA_VERSION,
    generate_default_manifest,
    hud_selective_summary,
    load_manifest,
    source_summary,
    template_mapping_summary,
)
from .stage import StagingError, stage_assets


def _emit_json(payload: dict[str, Any]) -> None:
    json.dump(payload, sys.stdout, indent=2)
    sys.stdout.write("\n")


def _emit_error(message: str, *, as_json: bool, code: int = 2) -> int:
    if as_json:
        _emit_json({"ok": False, "error": message})
    else:
        print(f"error: {message}", file=sys.stderr)
    return code


def _cmd_manifest(args: argparse.Namespace) -> int:
    try:
        specs = generate_default_manifest(out_path=args.out, assets_root=args.assets_root)
    except (OSError, ValueError) as exc:
        return _emit_error(str(exc), as_json=args.json)

    by_network = dict(sorted(Counter(s.network for s in specs).items()))
    by_class = dict(sorted(Counter(s.asset_class for s in specs).items()))
    by_kind = dict(sorted(Counter(s.kind for s in specs).items()))
    selective = hud_selective_summary(specs)
    sources = source_summary(specs)
    mapping = template_mapping_summary(specs)
    summary: dict[str, Any] = {
        "ok": True,
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "asset_count": len(specs),
        "out": str(Path(args.out)) if args.out else None,
        "hud_selective": selective,
        "source_summary": sources,
        "template_mapping": mapping,
        "by_network": by_network,
        "by_asset_class": by_class,
        "by_kind": by_kind,
    }
    if args.json:
        _emit_json(summary)
    else:
        print(f"Manifest generated: {len(specs)} Build-1 assets")
        print(f"  by network: {by_network}")
        print(f"  by kind: {by_kind}")
        print(
            "  sources: "
            f"{sources['vanilla']} vanilla, {sources['recovered_mod']} recovered_mod, "
            f"{sources.get('recovered_media', 0)} recovered_media "
            f"({sources.get('recovered_media_by_kind', {})}), "
            f"{sources.get('owned', 0)} owned ({sources.get('owned_by_kind', {})}); "
            f"deferred gaps: {sources['deferred']} ({sources['deferred_by_kind']})"
        )
        print(
            "  D51 template mapping: "
            f"{mapping['mapped']} mapped {mapping['mapped_by_group']} / "
            f"{mapping['unmapped']} unmapped {mapping['unmapped_by_group']}"
        )
        print(
            "  CBS hud_selective: "
            f"{selective['cloned_ebx']} cloned + {selective['original_identity_ebx']} original_identity EBX, "
            f"{selective['res']} RES, {selective['chunks']} chunks"
        )
        if args.out:
            print(f"  wrote: {args.out}")
    return 0


def _cmd_stage(args: argparse.Namespace) -> int:
    work_dir = Path(args.work_dir) if args.work_dir else DEFAULT_BUILD_DIR / "work"
    try:
        if args.manifest:
            specs = load_manifest(args.manifest)
        else:
            specs = generate_default_manifest(assets_root=args.assets_root)
        receipt = stage_assets(specs, work_dir, assets_root=args.assets_root)
    except (StagingError, OSError, ValueError) as exc:
        return _emit_error(str(exc), as_json=args.json)

    if args.json:
        _emit_json({"ok": True, **receipt})
    else:
        print(
            f"Staged {receipt['staged_files']}/{receipt['total_specs']} assets "
            f"(baseline={receipt['baseline_count']}, override={receipt['override_count']}, "
            f"structural={receipt['structural_count']}, converted={receipt.get('converted_count', 0)}, "
            f"deferred_gaps={receipt.get('deferred_count', 0)})"
        )
        print(f"  staged dir: {receipt['staged_dir']}")
        print(f"  receipt:    {receipt['receipt_path']}")
    return 0


def _cmd_build(args: argparse.Namespace) -> int:
    try:
        result = run_build(
            manifest_path=args.manifest,
            build_dir=args.build_dir,
            assets_root=args.assets_root,
            afc_ids=args.afc_ids,
            dry_run=args.dry_run,
            skip_preflight=args.skip_preflight,
        )
    except (BuildError, StagingError, HarnessError, OSError, ValueError) as exc:
        return _emit_error(str(exc), as_json=args.json)

    complete = bool(result.get("complete", result.get("ok")))
    if args.json:
        _emit_json(result)
    else:
        if result.get("dry_run"):
            mode = "DRY RUN" if complete else "DRY RUN — PARTIAL"
        else:
            mode = "BUILT" if complete else "BUILT — PARTIAL (not Build-1 acceptance)"
        print(
            f"[{mode}] Mu Presentation — {result['manifest_count']} specs, "
            f"{result['harness_step_count']} harness steps, "
            f"{result['deferred_step_count']} deferred steps"
        )
        print(f"  project: {result['project_path']}")
        print(f"  fbmod:   {result['fbmod_path']}")
        if result.get("dry_run"):
            verb_counts = Counter(
                s["verb"] for s in result["steps"] if s["kind"] == "harness"
            )
            print(f"  harness verbs: {dict(verb_counts)}")
            if result["deferred_steps"]:
                deferred_kinds = Counter(
                    s.get("spec_kind") for s in result["deferred_steps"]
                )
                print(f"  deferred kinds: {dict(deferred_kinds)}")
        else:
            pf = result.get("preflight") or {}
            print(f"  sha256:     {result['fbmod_sha256']}")
            print(f"  preflight:  {pf.get('verdict')} (exit {pf.get('exit_code')})")
            print(f"  receipt:    {result['receipt_path']}")
            print(f"  acceptance: {result['acceptance_path']}")
        if not complete:
            print(
                "  status:     partial — "
                f"{result.get('deferred_step_count', 0)} deferred spec(s) are not in this artifact"
            )
    return 0 if complete else 2


def _cmd_install_brief(args: argparse.Namespace) -> int:
    try:
        result = install_brief(
            mod_path=args.mod,
            pack=args.pack,
            apply=args.apply,
        )
    except (InstallError, OSError, ValueError) as exc:
        return _emit_error(str(exc), as_json=args.json)

    if args.json:
        _emit_json(result)
    else:
        status = "APPLIED" if result["applied"] else "DRY BRIEF (nothing modified)"
        print(f"[{status}] target={result['target_name']} pack={result['pack']}")
        print(f"  claim:     {result['claim_required']}")
        print(f"  preflight: {result['preflight_command']}")
        print(f"  install:   {result['install_command']}")
        for warning in result.get("warnings") or []:
            print(f"  WARNING:   {warning}")
        if result["applied"]:
            inst = result.get("install_result") or {}
            print(f"  installed: {inst.get('mod')} (backup: {inst.get('backup')})")
        print("")
        print(result["acceptance_summary"])
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.presentation_builder",
        description="Project Mu self-maintained presentation mod builder (Mu_Presentation.fbmod).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_manifest = sub.add_parser(
        "manifest",
        help="Generate and validate the Build-1 presentation asset manifest.",
    )
    p_manifest.add_argument("--out", default=None, help="Write manifest JSON to PATH.")
    p_manifest.add_argument(
        "--assets-root",
        default=None,
        help="Optional recovered assets root for hud_selective cross-check.",
    )
    p_manifest.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_manifest.set_defaults(handler=_cmd_manifest)

    p_stage = sub.add_parser(
        "stage",
        help="Verify SHA-256 digests (or swap overrides) and stage payloads into work/staged/.",
    )
    p_stage.add_argument("--manifest", default=None, help="Path to manifest JSON (default: Build-1 manifest).")
    p_stage.add_argument("--work-dir", default=None, help="Staging work directory.")
    p_stage.add_argument("--assets-root", default=None, help="Recovered assets root directory.")
    p_stage.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_stage.set_defaults(handler=_cmd_stage)

    p_build = sub.add_parser(
        "build",
        help="Assemble fresh .fbproject, export Mu_Presentation.fbmod, and verify headers + stamp.",
    )
    p_build.add_argument("--dry-run", action="store_true", help="Plan build steps without running MmcHarness.")
    p_build.add_argument("--manifest", default=None, help="Path to manifest JSON (default: Build-1 manifest).")
    p_build.add_argument("--build-dir", default=None, help=f"Build output directory (default: {DEFAULT_BUILD_DIR}).")
    p_build.add_argument("--assets-root", default=None, help="Recovered assets root directory.")
    p_build.add_argument("--afc-ids", default=DEFAULT_AFC_IDS, help="Comma-separated 16 AFC presentation IDs.")
    p_build.add_argument(
        "--skip-preflight",
        action="store_true",
        help="Skip ebx_readable / header-stamp mismatch gates (for offline debugging only).",
    )
    p_build.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_build.set_defaults(handler=_cmd_build)

    sub.add_parser(
        "check-stamp",
        add_help=False,
        help="Compare a built .fbmod against live Madden 27 build/fingerprint (delegates to preflight).",
    )

    p_install = sub.add_parser(
        "install-brief",
        help="Print Seat-1 PC install command + acceptance brief (or install into a test pack with --apply).",
    )
    p_install.add_argument("--mod", default=None, help="Path to built mu_presentation.fbmod.")
    p_install.add_argument("--pack", default=DEFAULT_PACK, help="Target test pack (never 'Mu Base').")
    p_install.add_argument(
        "--apply",
        action="store_true",
        help="Actually copy into Mods/Madden27 and update pack via tools.mod_builder.install.",
    )
    p_install.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_install.set_defaults(handler=_cmd_install_brief)

    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "check-stamp":
        return preflight.main(raw_argv[1:])

    parser = _build_parser()
    args = parser.parse_args(raw_argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
