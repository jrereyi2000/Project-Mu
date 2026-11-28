"""Offline payload inventory for a Frosty .fbmod against our supersim build and asset index.

Reads only the .fbmod header via `tools.fbmod_inspect.parse_fbmod` (never decrypts payloads)
and groups every resource record by kind (EBX, legacy XML/FTC/Lua/collectors, RES, bundle,
fsfile, non-legacy chunk, embedded) with counts, names, supersim-build coverage, asset-index
presence, and whether `MmcHarness.exe` / `tools.mod_builder` can write each kind today.

    python3 -m tools.franchise_mod_inventory --help
    python3 -m tools.franchise_mod_inventory "PC_MODS/MMC SABOS M27 Franchise Mod/FranchiseMod2.2.fbmod" --json
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from tools import fbmod_inspect

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FBMOD = ROOT / "PC_MODS" / "MMC SABOS M27 Franchise Mod" / "FranchiseMod2.2.fbmod"
DEFAULT_READ22 = ROOT / "data" / "p4" / "read22" / "sb22_supersim_read.json"
DEFAULT_RECIPE = ROOT / "data" / "mod_builds" / "franchise_supersim_b3487916" / "recipe.json"
DEFAULT_INDEX = ROOT / "data" / "mod_builds" / "_index" / "madden27_assets.sqlite"

GROUP_ORDER = (
    "ebx",
    "legacy_xml",
    "legacy_ftc",
    "legacy_lua",
    "legacy_collector",
    "res",
    "bundle",
    "fsfile",
    "chunk_other",
    "embedded",
    "other",
)

GROUP_CAPABILITY = {
    "ebx": {
        "harness_writable_today": True,
        "mechanism": "ebx-set / ebx-set-batch + export-mod (supersim* EBX not blocked by EbxWriterRiff.GetClass)",
    },
    "legacy_xml": {
        "harness_writable_today": True,
        "mechanism": "import-legacy (AssetManager.ModifyCustomAsset) + export-mod --legacy",
    },
    "legacy_ftc": {
        "harness_writable_today": True,
        "mechanism": "import-legacy (AssetManager.ModifyCustomAsset) + export-mod --legacy",
    },
    "legacy_lua": {
        "harness_writable_today": True,
        "mechanism": "import-legacy (AssetManager.ModifyCustomAsset) + export-mod --legacy",
    },
    "legacy_collector": {
        "harness_writable_today": True,
        "mechanism": "auto-generated per game build by export-mod --legacy (not a source payload)",
    },
    "res": {
        "harness_writable_today": False,
        "mechanism": "no general RES writer (only texture-clone / res-clone helpers)",
    },
    "bundle": {
        "harness_writable_today": False,
        "mechanism": "no standalone bundle writer",
    },
    "fsfile": {
        "harness_writable_today": False,
        "mechanism": "no initfs fsfile writer in MmcHarness",
    },
    "chunk_other": {
        "harness_writable_today": False,
        "mechanism": "only texture-clone / legacy chunks supported",
    },
    "embedded": {
        "harness_writable_today": False,
        "mechanism": "UI icon/screenshot slots (not game payloads)",
    },
    "other": {
        "harness_writable_today": False,
        "mechanism": "unsupported resource type",
    },
}


def classify_resource(res: dict[str, Any]) -> str:
    """Group one parsed fbmod_inspect resource into an inventory kind."""
    rtype = res.get("type")
    ud = res.get("user_data") or ""
    if rtype in ("embedded", "ebx", "res", "bundle", "fsfile"):
        return str(rtype)
    if rtype == "chunk":
        if ud.startswith("legacy;Collector"):
            return "legacy_collector"
        if ud.startswith("legacy;"):
            path = ud[len("legacy;"):]
            tail = path.rsplit("/", 1)[-1]
            ext = tail.rsplit(".", 1)[-1].lower() if "." in tail else ""
            if ext in ("xml", "ftc", "lua"):
                return f"legacy_{ext}"
            return "legacy_other"
        return "chunk_other"
    return "other"


def _load_read22(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    if not path.is_file():
        raise SystemExit(f"read22 file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    return {a["asset"].lower(): a for a in data.get("assets", [])}


def _load_recipe(path: Path | None) -> dict[str, int]:
    if path is None:
        return {}
    if not path.is_file():
        raise SystemExit(f"recipe file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        data = json.load(fh)
    counts: dict[str, int] = defaultdict(int)
    for op in data.get("ops", []):
        asset = op.get("asset")
        if asset:
            counts[asset.lower()] += 1
    return dict(counts)


def _load_asset_index(path: Path | None) -> tuple[set[str], set[str]]:
    if path is None:
        return set(), set()
    if not path.is_file():
        raise SystemExit(f"asset index not found: {path}")
    conn = sqlite3.connect(str(path))
    try:
        ebx = {row[0].lower() for row in conn.execute("SELECT name FROM assets WHERE kind='ebx'")}
        legacy = {row[0].lower() for row in conn.execute("SELECT name FROM assets WHERE kind='legacy'")}
    finally:
        conn.close()
    return ebx, legacy


def _entry_logical_bytes(res: dict[str, Any], kind: str) -> int:
    if kind == "ebx":
        return int(res.get("size") or 0)
    if kind.startswith("legacy_") and kind != "legacy_collector":
        return int(res.get("logical_size") or res.get("size") or 0)
    return int(res.get("logical_size") or res.get("size") or 0)


def _target_name(res: dict[str, Any]) -> str:
    ud = res.get("user_data") or ""
    if ud.startswith("legacy;") and not ud.startswith("legacy;Collector"):
        return ud[len("legacy;"):]
    if ud.startswith("legacy;Collector"):
        return ud[len("legacy;"):]
    return str(res.get("name") or "")


def build_inventory(
    fbmod_path: str | os.PathLike[str],
    read22_path: str | os.PathLike[str] | None = None,
    recipe_path: str | os.PathLike[str] | None = None,
    index_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Return a complete payload inventory dictionary for `fbmod_path`."""
    fb_path = Path(fbmod_path)
    if not fb_path.is_file():
        raise SystemExit(f"fbmod file not found: {fb_path}")

    read22 = _load_read22(Path(read22_path) if read22_path else None)
    recipe_ops = _load_recipe(Path(recipe_path) if recipe_path else None)
    idx_ebx, idx_legacy = _load_asset_index(Path(index_path) if index_path else None)

    parsed = fbmod_inspect.parse_fbmod(str(fb_path))
    resources = parsed["resources"]

    encrypted_magic = fbmod_inspect.ENCRYPTED_MAGIC
    encrypted_count = sum(1 for r in resources if r.get("payload_magic") == encrypted_magic)
    empty_count = sum(1 for r in resources if r.get("index", -1) == -1)
    unencrypted_count = sum(
        1 for r in resources
        if r.get("index", -1) != -1 and r.get("payload_magic") != encrypted_magic
    )

    entries_by_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in resources:
        kind = classify_resource(r)
        target = _target_name(r)
        tkey = target.lower()
        lbytes = _entry_logical_bytes(r, kind)

        in_index: bool | None = None
        if kind == "ebx" and idx_ebx:
            in_index = tkey in idx_ebx
        elif kind.startswith("legacy_") and kind != "legacy_collector" and idx_legacy:
            in_index = tkey in idx_legacy

        covered = tkey in recipe_ops if recipe_ops else None
        ops_count = recipe_ops.get(tkey, 0) if recipe_ops else None
        r22 = read22.get(tkey)
        diff_count = r22.get("diff_count") if r22 is not None else None
        root_type = r22.get("sabos_root_type") if r22 is not None else None

        entries_by_kind[kind].append({
            "name": target,
            "resource_name": r.get("name"),
            "type": r.get("type"),
            "index": r.get("index"),
            "sha1": r.get("sha1"),
            "logical_bytes": lbytes,
            "flags": r.get("flags", 0),
            "handler": r.get("handler", 0),
            "payload_magic": (r["payload_magic"].hex() if isinstance(r.get("payload_magic"), (bytes, bytearray))
                              else r.get("payload_magic")),
            "in_asset_index": in_index,
            "covered_by_supersim_build": covered,
            "supersim_ops": ops_count,
            "read22_diff_count": diff_count,
            "root_type": root_type,
        })

    groups: dict[str, dict[str, Any]] = {}
    all_kinds = list(GROUP_ORDER) + sorted(k for k in entries_by_kind if k not in GROUP_ORDER)
    for kind in all_kinds:
        rows = entries_by_kind.get(kind, [])
        distinct_idx = {row["index"] for row in rows if row["index"] != -1}
        cap = GROUP_CAPABILITY.get(kind, GROUP_CAPABILITY["other"])
        covered_n = sum(1 for row in rows if row["covered_by_supersim_build"] is True)
        zero_diff_n = sum(1 for row in rows if row["read22_diff_count"] == 0)
        indexed_n = sum(1 for row in rows if row["in_asset_index"] is True)
        groups[kind] = {
            "records": len(rows),
            "distinct_payloads": len(distinct_idx),
            "logical_bytes": sum(row["logical_bytes"] for row in rows),
            "covered_by_supersim_build": covered_n if recipe_ops else None,
            "zero_diff_at_vanilla": zero_diff_n if read22 else None,
            "in_asset_index": indexed_n if (idx_ebx or idx_legacy) else None,
            "harness_writable_today": cap["harness_writable_today"],
            "write_mechanism": cap["mechanism"],
        }

    return {
        "mod": {
            "path": str(fb_path),
            "file_size": parsed["file_size"],
            "format": parsed["format"],
            "profile": parsed["profile"],
            "game_version": parsed["game_version"],
            "header_hash": parsed["header_hash"],
            "title": parsed["title"],
            "author": parsed["author"],
            "version": parsed["version"],
            "category": parsed["category"],
            "data_count": parsed["data_count"],
            "resource_count": len(resources),
            "encrypted_count": encrypted_count,
            "empty_count": empty_count,
            "unencrypted_count": unencrypted_count,
        },
        "groups": groups,
        "entries": {k: entries_by_kind.get(k, []) for k in all_kinds if entries_by_kind.get(k)},
    }


def render_summary(inv: dict[str, Any]) -> str:
    """Render a compact Markdown summary table from `build_inventory` output."""
    m = inv["mod"]
    lines = [
        f"# {m['title']} v{m['version']} ({m['author']})",
        "",
        f"- File: `{m['path']}` ({m['file_size']:,} B), build `{m['game_version']}`, "
        f"resources `{m['resource_count']}`, data entries `{m['data_count']}`, "
        f"encrypted `{m['encrypted_count']}`, empty `{m['empty_count']}`, unencrypted `{m['unencrypted_count']}`",
        "",
        "| Kind | Records | Distinct | Logical B | Covered | Writable today | Mechanism |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for kind, g in inv["groups"].items():
        if g["records"] == 0 and kind not in ("res", "ebx", "legacy_xml", "legacy_ftc", "legacy_lua"):
            continue
        cov = "-" if g["covered_by_supersim_build"] is None else str(g["covered_by_supersim_build"])
        lines.append(
            f"| `{kind}` | {g['records']} | {g['distinct_payloads']} | {g['logical_bytes']:,} | "
            f"{cov} | {'yes' if g['harness_writable_today'] else 'no'} | {g['write_mechanism']} |"
        )
    return "\n".join(lines) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Inventory every payload in a Frosty .fbmod by kind.")
    p.add_argument("fbmod", nargs="?", default=str(DEFAULT_FBMOD), help="Path to .fbmod file")
    p.add_argument("--read22", default=None, help="Optional sb22_supersim_read.json path")
    p.add_argument("--recipe", default=None, help="Optional supersim recipe.json path")
    p.add_argument("--index", default=None, help="Optional madden27_assets.sqlite path")
    p.add_argument("--with-defaults", action="store_true",
                   help="Use default repo read22/recipe/index paths if they exist")
    p.add_argument("--json", action="store_true", help="Print full JSON inventory")
    p.add_argument("--out", default=None, help="Write output to PATH instead of stdout")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    read22 = args.read22 or (str(DEFAULT_READ22) if args.with_defaults and DEFAULT_READ22.is_file() else None)
    recipe = args.recipe or (str(DEFAULT_RECIPE) if args.with_defaults and DEFAULT_RECIPE.is_file() else None)
    index = args.index or (str(DEFAULT_INDEX) if args.with_defaults and DEFAULT_INDEX.is_file() else None)

    inv = build_inventory(args.fbmod, read22_path=read22, recipe_path=recipe, index_path=index)
    text = json.dumps(inv, indent=2) + "\n" if args.json else render_summary(inv)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
