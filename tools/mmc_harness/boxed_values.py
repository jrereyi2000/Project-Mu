"""Resolve the boxed / meta-reference values in an `ebx-dump` export.

The dumper's display field for a boxed value is only the box's category — `BoxedValueRef 'Pointer'`
for every reference, including the chooser's four score-widget interface defaults — so a reader had
to know that `value.$type == FootballMetaReferenceAsset` means `value.AssetName`. `tools/mmc_harness/
MmcHarness.cs` now writes a `resolved` block beside the old field, and this module is the reader side
of that contract: it resolves a dump that has the block, and derives the same answer from a dump that
predates it. Older harnesses wrote blocks that are incomplete or wrong about the kind — the harness
before 1009c91b wrote only `category` + `kind: pointer` for a reference, and left the target's name
and file GUID in `value`; f9280e3b/2870c155 wrote a bare `kind: struct` for every box that was not a
CString, a meta-reference or a pointer; 1009c91b wrote `kind: value` for a raw CLR string or Guid. A
block whose kind the raw JSON value cannot have is re-derived from that value, so every export answers
one shape per box: the current block's answer when the block is right, the no-block answer otherwise.

What it does **not** resolve is a meta-reference's bundle: the name a box holds lives in the EBX, but
the name→bundle table lives in the `BundleRefTable`'s **res** payload (`broadcast_banner_bundles.bin`, a
non-IBX1 binary this dumper does not decode; the BRT asset itself only carries a `$ResourceRef` and
empty `AssetLookups`/`Assets`). `variant_dependencies` therefore reports the one bundle the payload
names and says plainly that a per-name map is not decoded. See
`docs/in_progress/DYNAMIC_PRESENTATION_RESEARCH.md`, "Boxed / meta-reference values".

    python3 -m tools.mmc_harness.boxed_values <dump.json> [--out resolved.json]
    python3 -m tools.mmc_harness.boxed_values variant <widget.json> <textures.json> \
        [--symbol NAME] [--brt-names FILE] [--out variant.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

DISPLAY_PREFIX = "BoxedValueRef '"


def category_of(display: object) -> str | None:
    """`"BoxedValueRef 'Pointer'"` -> `"Pointer"`; anything else -> None."""
    if not isinstance(display, str) or not display.startswith(DISPLAY_PREFIX) or not display.endswith("'"):
        return None
    return display[len(DISPLAY_PREFIX):-1]


def resolve_node(node: dict) -> dict:
    """One `{"$BoxedValueRef": ..., "value": ...}` node -> its resolved entry (no path)."""
    display = node.get("$BoxedValueRef")
    category = category_of(display)
    resolved = node.get("resolved")
    value = node.get("value")
    if isinstance(resolved, dict) and isinstance(resolved.get("kind"), str):
        # The dumper already resolved it; trust it and fill only what it omitted.
        entry = {
            "display": display,
            "category": resolved.get("category") or category,
            "kind": resolved["kind"],
            "name": resolved.get("name"),
            "asset_type": resolved.get("asset_type") or resolved.get("type"),
            "value_guid": resolved.get("value_guid") or resolved.get("guid"),
        }
        if entry["kind"] == "pointer" and isinstance(value, dict) and (
                "$external" in value or "file_guid" in value):
            # The harness before this contract wrote only `category` + `kind: pointer` into
            # `resolved` for a PointerRef, while `DumpPointer` already carried the target's name
            # and file GUID in `value`; a dump from that harness must answer what it answers
            # without the block. Fill the two fields only when the block omitted them.
            if entry["name"] is None:
                entry["name"] = value.get("$external")
            if entry["value_guid"] is None:
                entry["value_guid"] = value.get("file_guid")
        elif entry["kind"] == "pointer" and value is None:
            # `DumpPointer` writes a Null PointerRef as null, so a box whose value is null is the
            # empty box the old exports report as `kind: null`; an emitted `pointer` beside a null
            # value is the older classifier, not a reference.
            entry["kind"] = "null"
        elif _kind_contradicts_value(entry["kind"], value):
            # A kind the raw JSON value cannot have is an older harness's fallthrough, not an
            # answer: f9280e3b/2870c155 wrote `kind: struct` (no name) for every box that was not
            # a CString, a meta-reference or a pointer, so an Enum, Guid, raw string, number and
            # bool lost their name, and 1009c91b wrote `kind: value` for a raw string/Guid. The
            # raw value is the truth, so answer it as a dump without the block does.
            entry = _resolve_value(display, entry["category"], value)
        return entry
    return _resolve_value(display, category, value)


def _kind_contradicts_value(kind: str, value: object) -> bool:
    """True when a `resolved` block's `kind` cannot describe its raw JSON `value`."""
    if value is None:
        return kind not in ("null", "pointer")
    if isinstance(value, str):
        return kind != "string"
    if isinstance(value, (bool, int, float)):
        return kind != "value"
    if isinstance(value, dict):
        return kind not in ("struct", "pointer", "meta_reference")
    return False


def _resolve_value(display: object, category: str | None, value: object) -> dict:
    """The entry a dump without a `resolved` block gets, derived from the raw `value` alone."""
    entry = {"display": display, "category": category, "kind": "null", "name": None,
             "asset_type": None, "value_guid": None}
    if value is None:
        return entry
    if isinstance(value, str):
        entry.update(kind="string", name=value)
        return entry
    if isinstance(value, dict):
        if "$external" in value or "file_guid" in value:
            # An external PointerRef, as `EbxDumper.DumpPointer` writes it: the asset it points at
            # (`$external`, null when the file GUID's name is not in the asset manager) and that
            # file GUID. `MmcHarness.ResolveBoxed` emits the same `kind`/`name`/`value_guid`.
            entry.update(kind="pointer", name=value.get("$external"),
                         value_guid=value.get("file_guid"))
            return entry
        entry["asset_type"] = value.get("$type")
        entry["value_guid"] = value.get("$guid")
        if isinstance(value.get("AssetName"), str):
            entry.update(kind="meta_reference", name=value["AssetName"])
        elif category == "Pointer":
            entry["kind"] = "pointer"
        else:
            entry["kind"] = "struct" if value.get("$type") else "value"
        return entry
    # A leaf (number/bool) boxed value carries no name.
    entry.update(kind="value", name=None)
    return entry


def resolve_export(document: dict) -> dict:
    """Every boxed value in an `ebx-dump` document, in document order, with its path."""
    boxed: list[dict] = []

    def walk(node: object, path: str) -> None:
        if isinstance(node, dict):
            if "$BoxedValueRef" in node:
                entry = resolve_node(node)
                entry["path"] = path
                boxed.append(entry)
                return
            for key, value in node.items():
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for i, value in enumerate(node):
                walk(value, f"{path}[{i}]")

    walk(document, "")
    return {
        "asset": document.get("asset"),
        "source": document.get("source"),
        "boxed": boxed,
        "summary": {
            "boxed": len(boxed),
            **dict(Counter(entry["kind"] for entry in boxed)),
            "named": sum(1 for entry in boxed if entry["name"] is not None),
        },
    }


def brt_summary(brt_dump: dict, payload_names: tuple[str, ...] | list[str] = ()) -> dict:
    """What the BRT asset dump + its exported resource payload say about bundles.

    `payload_names` is the name table read out of the exported resource (`broadcast_banner_bundles.bin`);
    this module does not decode the payload's entry records, so it can name the bundles the table
    mentions but not map one asset name to one bundle.
    """
    root = brt_dump.get("root") or {}
    res = root.get("BundleRefTableResource") or {}
    names = [n for n in payload_names if n]
    return {
        "asset": brt_dump.get("asset"),
        "resource_ref": res.get("$ResourceRef"),
        "asset_lookups": len(root.get("AssetLookups") or []),
        "assets": len(root.get("Assets") or []),
        "bundle_ref_tables": [brt_dump["asset"]] if brt_dump.get("asset") else [],
        "payload_names": names,
        "payload_bundles": sorted({n for n in names if n.casefold().endswith("_brt")}),
    }


def variant_dependencies(widget: dict, texture_refs, symbol: str | None = None, brt: dict | None = None) -> dict:
    """One banner variant's dependency list: the widget asset, its textures, and its bundle table.

    `texture_refs` is the widget dump's `[path, asset-name]` list (`*_texture_refs.json`). `brt` is
    `brt_summary(...)` for the bundle ref table the widget resolves through.
    """
    asset = widget.get("asset")
    if not asset:
        raise ValueError("variant needs the widget dump's 'asset' name")
    textures = sorted({name for _path, name in texture_refs if name})
    names = [n for n in (brt or {}).get("payload_names", []) if n]
    lowered = {n.casefold() for n in names}
    bundles = sorted({n for n in names if n.casefold().endswith("_brt")})
    bundle = bundles[0] if len(bundles) == 1 else None
    return {
        "symbol": symbol,
        "asset": asset,
        "type": widget.get("type"),
        "file_guid": widget.get("file_guid"),
        "textures": textures,
        "texture_refs": [[path, name] for path, name in texture_refs],
        "bundle_ref_tables": list((brt or {}).get("bundle_ref_tables", [])),
        "bundles_named_by_payload": bundles,
        "bundle": bundle,
        "bundle_resolution": "payload-names-one-bundle" if bundle else "unresolved",
        "per_name_bundle_map": False,
        "symbol_in_bundle_ref_table": bool(symbol) and symbol.casefold() in lowered,
        "bundle_ref_table_textures": sorted(n for n in textures if n.casefold() in lowered),
        "limits": [
            "The bundle is the one the BundleRefTable payload names; a per-name bundle index needs the "
            "payload's entry records decoded, which neither the dumper nor this reader does.",
            "Textures are the widget graph's named references; they resolve through their own bundles.",
        ],
    }


def read_names(path: Path) -> list[str]:
    """The printable name runs of a binary payload (diagnostic only, order preserved, deduped)."""
    data = Path(path).read_bytes()
    names: list[str] = []
    seen = set()
    run = bytearray()
    for byte in data + b"\x00":
        if 0x20 < byte < 0x7F:
            run.append(byte)
            continue
        if len(run) >= 4:
            name = run.decode("latin-1")
            if name not in seen:
                seen.add(name)
                names.append(name)
        run.clear()
    return names


def _load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", default="dump",
                    help="dump (the default) or variant; a dump path here means `dump`")
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--out")
    ap.add_argument("--symbol")
    ap.add_argument("--brt-dump", help="the BundleRefTable asset dump (banner_bundles-style JSON)")
    ap.add_argument("--brt-names", help="a text file of resource-payload names, one per line")
    args = ap.parse_args(argv)
    # The documented one-argument form is `boxed_values <dump.json>` (module docstring, spec row),
    # so a first argument that is not a verb is the dump path, not a bad command (builder-76's LOW).
    if args.command not in ("dump", "variant"):
        args.paths.insert(0, args.command)
        args.command = "dump"

    if args.command == "dump":
        if len(args.paths) != 1:
            ap.error("dump needs exactly one <dump.json>")
        document = _load(args.paths[0])
        report = resolve_export(document)
        report["source"] = report.get("source") or args.paths[0]
    else:
        if len(args.paths) != 2:
            ap.error("variant needs <widget.json> <textures.json>")
        widget = _load(args.paths[0])
        refs = _load(args.paths[1])
        payload = []
        if args.brt_names:
            payload = [line.strip() for line in Path(args.brt_names).read_text().splitlines() if line.strip()]
        if args.brt_dump:
            brt = brt_summary(_load(args.brt_dump), payload)
        elif payload:
            brt = {"bundle_ref_tables": [], "payload_names": payload}
        else:
            brt = None
        report = variant_dependencies(widget, refs, symbol=args.symbol, brt=brt)

    text = json.dumps(report, indent=1) + "\n"
    if args.out:
        Path(args.out).write_text(text)
        print(f"wrote {args.out}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
