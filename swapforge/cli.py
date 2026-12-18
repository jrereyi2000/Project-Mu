"""SwapForge CLI: ``python3 -m swapforge.cli pack-check|swap-image|qa``.

``pack-check`` validates an IdentityPack with the frozen ForgeCore gate and
names every failure. ``swap-image`` enforces that gate before resolving any
backend, swaps one target image, writes the output PNG and a SwapRun JSON
report, and exits 1 when the QA gate fails. ``qa`` re-scores an existing
output. Core imports only the standard library; the local backend's optional
dependencies are loaded lazily.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from forgecore.errors import BackendUnavailableError, IdentityPackError
from swapforge import body, identity, image
from swapforge.errors import DetectionError, ImageDecodeError


def _print_pack_result(result: dict) -> None:
    name = result.get("identity_id") or "pack"
    if result["valid"]:
        print(f"VALID IdentityPack {name} — {result['pack']}")
        return
    print(f"INVALID IdentityPack {name} — {len(result['reasons'])} reason(s):")
    for reason in result["reasons"]:
        print(f"  - {reason}")


def _print_run_summary(run: dict) -> None:
    qa_block = run["qa"]
    ident = qa_block.get("identity", {})
    seam = qa_block.get("seam", {})
    colour = qa_block.get("colour", {})
    occ = qa_block.get("occlusion", {})
    print(f"swap {'PASSED' if run['passed'] else 'FAILED'} — "
          f"identity {run['identity_id']} ({run['provenance']}) "
          f"backend {run['backend'].get('name')} run {run['run_id']}")
    output = run.get("outputs", {}).get("image") or run.get("output") or {}
    if output:
        print(f"  output: {output.get('path')} sha256={output.get('sha256')}")
    print(f"  identity cosine: {ident.get('cosine'):.4f} "
          f"(min {qa_block['thresholds']['identity_min_cosine']:.2f})")
    print(f"  seam: {seam.get('score'):.4f} "
          f"(max {qa_block['thresholds']['seam_max']:.4f})")
    print(f"  colour: face {colour.get('face_delta'):.4f} "
          f"(max {qa_block['thresholds']['colour_max']:.4f}), "
          f"boundary {colour.get('boundary_delta'):.4f} "
          f"(max {qa_block['thresholds']['colour_boundary_max']:.4f})")
    print(f"  occlusion: {occ.get('occluded')} "
          f"dark {occ.get('dark_fraction'):.4f}, contrast {occ.get('contrast'):.2f}")
    if "skin_de" in qa_block:
        print(f"  surface: skin_de {qa_block.get('skin_de'):.3f} "
              f"(max {qa_block['thresholds']['skin_de_max']:.1f}), "
              f"neck L/R {qa_block.get('neck_de_left', 0.0):.2f}/"
              f"{qa_block.get('neck_de_right', 0.0):.2f}, "
              f"chin {qa_block.get('chin_de', 0.0):.2f}, "
              f"jaw_seam {qa_block.get('jaw_seam', 0.0):.4f} "
              f"(max {qa_block['thresholds'].get('jaw_seam_max', 0.0):.4f}), "
              f"beard {qa_block.get('beard_coverage'):.3f} "
              f"(max {qa_block['thresholds']['beard_coverage_max_female']:.2f} "
              f"female), hair_seam {qa_block.get('hair_seam'):.4f} "
              f"(max {qa_block['thresholds']['hair_seam_max']:.2f}), "
              f"hair_transferred {qa_block.get('hair_transferred')}")
    for reason in qa_block.get("reasons", []):
        print(f"  - {reason}")


def _head_scale_arg(value: str) -> float:
    try:
        return body.head_scale_cap(float(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="swapforge",
        description="SwapForge W2 image swapping (IdentityPack gate, local "
                    "InsightFace inswapper_128 or deterministic mock backend, QA).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser(
        "pack-check", help="validate a generated or captured IdentityPack")
    p_check.add_argument("pack", help="pack directory containing identity.json")
    p_check.add_argument("--json", action="store_true", help="print JSON result")

    p_swap = sub.add_parser(
        "swap-image", help="gate a pack and swap one target image")
    p_swap.add_argument("--pack", required=True, help="IdentityPack directory")
    p_swap.add_argument("--target", required=True, help="target image (PNG)")
    p_swap.add_argument("--out", required=True, help="output PNG path")
    p_swap.add_argument("--backend", choices=("local", "mock"), default="mock",
                        help="swap backend (default: mock)")
    p_swap.add_argument("--report", help="SwapRun JSON path "
                        "(default: <out>.swaprun.json)")
    p_swap.add_argument("--feather", type=float, default=image.DEFAULT_SETTINGS["feather"],
                        help="composite feather fraction of the face ellipse")
    p_swap.add_argument("--colour-strength", type=float,
                        default=image.DEFAULT_SETTINGS["colour_strength"],
                        help="colour-match strength (0..1)")
    p_swap.add_argument("--restore-strength", type=float,
                        default=image.DEFAULT_SETTINGS["restore_strength"],
                        help="unsharp restore strength (0 disables)")
    p_swap.add_argument("--keep-hat", action="store_true",
                        help="retain target headwear instead of replacing it")
    p_swap.add_argument("--keep-jewellery", action="store_true",
                        help="retain target jewellery for a female pack")
    p_swap.add_argument("--keep-target-hair", action="store_true",
                        help="retain target hair instead of pasting pack hair")
    p_swap.add_argument("--head-scale", type=_head_scale_arg,
                        default=image.DEFAULT_SETTINGS["head_scale"],
                        help="maximum fitted head width in target face widths")
    p_swap.add_argument("--json", action="store_true", help="print JSON report")

    p_qa = sub.add_parser(
        "qa", help="score identity, seam, colour and occlusion of an output")
    p_qa.add_argument("--pack", required=True, help="IdentityPack directory")
    p_qa.add_argument("--target", required=True, help="target image (PNG)")
    p_qa.add_argument("--out", required=True, help="swapped output PNG")
    p_qa.add_argument("--backend", choices=("local", "mock"), default="mock",
                      help="backend used for detection/identity embeddings")
    p_qa.add_argument("--report", help="write QA JSON to this path")
    p_qa.add_argument("--keep-hat", action="store_true",
                      help="score with target headwear kept")
    p_qa.add_argument("--keep-jewellery", action="store_true",
                      help="score with target jewellery kept for a female pack")
    p_qa.add_argument("--keep-target-hair", action="store_true",
                      help="score with target hair kept instead of pack hair")
    p_qa.add_argument("--head-scale", type=_head_scale_arg,
                        default=image.DEFAULT_SETTINGS["head_scale"],
                        help="maximum fitted head width in target face widths")
    p_qa.add_argument("--json", action="store_true", help="print JSON result")
    return parser


def _settings_from_args(args: argparse.Namespace) -> dict:
    return {
        "feather": args.feather,
        "colour_strength": args.colour_strength,
        "restore_strength": args.restore_strength,
        "keep_hat": bool(getattr(args, "keep_hat", False)),
        "keep_jewellery": bool(getattr(args, "keep_jewellery", False)),
        "keep_target_hair": bool(getattr(args, "keep_target_hair", False)),
        "head_scale": args.head_scale,
    }


def main(argv: Optional[list[str]] = None, *,
         backend_factory=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "pack-check":
        result = identity.pack_check(args.pack)
        if args.json:
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            _print_pack_result(result)
        return 0 if result["valid"] else 1

    if args.command == "swap-image":
        settings = _settings_from_args(args)
        try:
            run = image.swap_image(
                args.pack, args.target, args.out,
                backend=args.backend, report_path=args.report,
                settings=settings, backend_factory=backend_factory)
        except IdentityPackError as exc:
            print(f"INVALID IdentityPack — {exc.pack or args.pack} "
                  f"({len(exc.reasons)} reason(s)):", file=sys.stderr)
            for reason in exc.reasons:
                print(f"  - {reason}", file=sys.stderr)
            return 1
        except BackendUnavailableError as exc:
            print(f"backend unavailable: {exc}", file=sys.stderr)
            return 2
        except (DetectionError, ImageDecodeError) as exc:
            print(f"swap failed: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(run, indent=2, sort_keys=True))
        else:
            _print_run_summary(run)
        return 0 if run["passed"] else 1

    if args.command == "qa":
        settings = _settings_from_args(
            argparse.Namespace(feather=image.DEFAULT_SETTINGS["feather"],
                               colour_strength=image.DEFAULT_SETTINGS["colour_strength"],
                               restore_strength=image.DEFAULT_SETTINGS["restore_strength"],
                               keep_hat=args.keep_hat,
                               keep_jewellery=args.keep_jewellery,
                               keep_target_hair=args.keep_target_hair,
                               head_scale=args.head_scale))
        try:
            result = image.qa_image(
                args.pack, args.target, args.out,
                backend=args.backend, settings=settings,
                backend_factory=backend_factory, report_path=args.report)
        except IdentityPackError as exc:
            print(f"INVALID IdentityPack — {exc.pack or args.pack} "
                  f"({len(exc.reasons)} reason(s)):", file=sys.stderr)
            for reason in exc.reasons:
                print(f"  - {reason}", file=sys.stderr)
            return 1
        except BackendUnavailableError as exc:
            print(f"backend unavailable: {exc}", file=sys.stderr)
            return 2
        except (DetectionError, ImageDecodeError) as exc:
            print(f"qa failed: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            _print_run_summary(result)
        return 0 if result["passed"] else 1

    parser.error(f"unknown command {args.command!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
