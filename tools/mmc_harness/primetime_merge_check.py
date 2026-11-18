"""External dependency check for a merged presentation IBX (offline; no game, PC or pack).

A merged pregame chooser (`r5/primetime_pregame/merged_primetime_candidate.bin`) carries the TNF,
SNF and MNF selectors and branches in one resource, but packaging it also pulls in the resources
each branch names. Two branches that replace the *same* resource name with *different* payloads are
a real packaging conflict: one mod, one payload per name, so one of the three openings would play
the wrong clip. This tool lists the names, compares the payload SHA-1 each source mod declares in
its header, and separates:

* **direct references** — names the merged graph itself writes (its string table, plus any inline
  symbol tokens past the table), matched case-insensitively against the three headers;
* **shared slots** — every `(type, name)` replaced by two or more of the three source mods, which is
  the dependency closure the merged graph implies (generic logos, timeout packages, the chooser RES).

A name only one branch provides cannot conflict (there is nothing to choose between). A name two
branches provide with the same SHA-1 is *header-identical*, not "safe": for a texture that is the
`res` descriptor record only (dimensions, format, mip metadata, `ChunkId`), while the DDS pixels
live in a separate anonymous `chunk` record this check does not link (see `limits`). Anything
else is a `CONFLICT`.

    python3 -m tools.mmc_harness.primetime_merge_check MERGED.bin \
        --branch SNF=snf.bin:path/to/m27_SNF_presentation_mod_2.3.fbmod \
        --branch MNF=mnf.bin:path/to/m27_MNF_Presentation_mod_2.3.fbmod \
        --branch TNF=tnf.bin:path/to/m27_TNF_Presentation_mod_2.3.fbmod \
        [--json out.json] [--fail-on-conflict]

The branch file before the colon is that branch's decoded IBX (the string table and body tokens);
the path after it is the source `.fbmod` whose header carries the payload SHA-1s. Both are read
only. `--json` writes the machine-readable report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from tools.fbmod_inspect import parse_fbmod

MAGIC = b"IBX1"
TOKEN = re.compile(rb"[A-Za-z0-9_./\-]{6,}")
# Lengthened by the class/attribute vocabulary that shares the IBX body; kept only to keep the join
# honest (a header name is always a path-shaped or `_`-separated asset name).
MIN_TOKEN = 6


def _read_packed_uint(data: bytes, pos: int) -> tuple[int, int]:
    """One Frostbite packed big-endian uint, as IBX1 writes its counts and string lengths.

    The top two bits of the leading byte say how many bytes follow: `00xxxxxx` is `0..63` in one
    byte, `01xxxxxx yy` is `64..16,383` in two (`0x40 0x77` = 119, `0x40 0x79` = 121) and
    `10xxxxxx yyyy` is three (measured: `0x80 0x01 0x39` = 313 in `f51935bc….bin`). `11xxxxxx`
    appears in neither a count nor a length, so it is refused rather than guessed at.
    """
    if pos >= len(data):
        raise ValueError("truncated IBX1 packed uint")
    first = data[pos]
    extra = first >> 6
    value = first & 0x3F
    pos += 1
    if extra == 3:
        raise ValueError("invalid IBX1 packed uint")
    if pos + extra > len(data):
        raise ValueError("truncated IBX1 packed uint")
    for _ in range(extra):
        value = (value << 8) | data[pos]
        pos += 1
    return value, pos


def read_string_table(data: bytes) -> tuple[list[str], int]:
    """The IBX1 string table and the offset just past its last entry.

    Layout, measured across all 74 real `IBX1` assets under `verify_output/`: `IBX1`, one flags
    byte, a packed-uint count, then `count` entries of `<packed-uint length><bytes>\\x00` — each
    entry NUL-terminated. A file without the magic, a truncated table, or an entry without its
    terminator is refused rather than guessed at.

    The count is not `data[5]`: below 64 it is one byte at offset 4 and `data[5]` is the first
    entry's length, and at 64 and above it is two bytes — reading it as a byte is what made a
    table of 119 or 121 entries read as half a table of empty strings.
    """
    if data[:4] != MAGIC:
        raise ValueError("not an IBX1 asset (missing the IBX1 magic)")
    if len(data) < 5:
        raise ValueError("truncated IBX1 header")
    count, pos = _read_packed_uint(data, 4)
    names: list[str] = []
    for _ in range(count):
        length, pos = _read_packed_uint(data, pos)
        if pos + length + 1 > len(data):
            raise ValueError("truncated IBX1 string")
        if data[pos + length] != 0:
            raise ValueError("IBX1 string entry is not NUL-terminated")
        names.append(data[pos:pos + length].decode("latin-1"))
        pos += length + 1
    return names, pos


def read_names(data: bytes) -> list[str]:
    """The IBX1 string table's entries, in order."""
    return read_string_table(data)[0]


def scan_tokens(data: bytes, start: int = 0) -> list[str]:
    """Inline printable tokens from `start` to the end of the file, deduped in order.

    Called on the bytes past the string table (`read_string_table`'s offset) it is a diagnostic:
    a graph symbol no table entry names would show up here. Measured on the r5 assets it is
    empty — every `L3_PreGame_MatchUp_*` symbol is a string-table entry — so a table-only name
    set is the whole name set.
    """
    out: list[str] = []
    seen = set()
    for match in TOKEN.finditer(data[start:]):
        token = match.group().decode("latin-1")
        if len(token) < MIN_TOKEN or token in seen:
            continue
        seen.add(token)
        out.append(token)
    return out


def header_index(path: str | Path) -> dict[tuple[str, str], tuple[str, ...]]:
    """One mod header as `(type, casefolded name) -> payload SHA-1s`, embedded records skipped."""
    mod = parse_fbmod(path)
    index: dict[tuple[str, str], set[str]] = {}
    for res in mod["resources"]:
        if res["type"] == "embedded":
            continue
        sha1 = res.get("sha1")
        if not sha1:
            continue
        index.setdefault((res["type"], res["name"].casefold()), set()).add(sha1)
    return {key: tuple(sorted(value)) for key, value in index.items()}


def _payloads(matches: dict[str, tuple[str, ...]]) -> dict[str, list[str]]:
    return {branch: list(sha1s) for branch, sha1s in matches.items()}


def _verdict(payloads: dict[str, list[str]]) -> str:
    if len(payloads) < 2:
        return "single-provider"
    distinct = {sha1 for sha1s in payloads.values() for sha1 in sha1s}
    # "header_identical" is exactly what is measured: the two headers declare the same payload
    # signature for this (type, name). For a texture that is the `res` descriptor record only; its
    # pixels are a separate anonymous `chunk` (see `limits`), so this is never "safe to layer".
    return "header_identical" if len(distinct) == 1 else "CONFLICT"


def compare_shared(indexes: dict[str, dict[tuple[str, str], tuple[str, ...]]]) -> list[dict]:
    """Every `(type, name)` carried by two or more branches, with its per-branch payloads."""
    keys = set()
    for index in indexes.values():
        keys |= set(index)
    slots = []
    for key in sorted(keys):
        payloads = _payloads({branch: index[key] for branch, index in indexes.items() if key in index})
        if len(payloads) < 2:
            continue
        slots.append({"key": list(key), "payloads": payloads, "branches": sorted(payloads), "verdict": _verdict(payloads)})
    return slots


def _looks_like_asset(name: str) -> bool:
    """A graph token worth joining: an asset-ish name, not a class/attribute word.

    The IBX body carries both (`PRG_Sizzle_Flow_p`, `L3_PreGame_MatchUp_TN` beside `package`,
    `pregame`, `name`); joining the short class words matches half the header by substring and
    says nothing about the graph.
    """
    return len(name) >= 8 and ("/" in name or "_" in name)


def graph_references(names: list[str], indexes: dict[str, dict[tuple[str, str], tuple[str, ...]]]) -> list[dict]:
    """The merged graph's own names, each matched case-insensitively into the branch headers."""
    references = []
    for name in names:
        needle = name.casefold()
        if not _looks_like_asset(name):
            continue
        matched: dict[tuple[str, str], dict[str, tuple[str, ...]]] = {}
        for branch, index in indexes.items():
            for key, sha1s in index.items():
                if needle in key[1]:
                    matched.setdefault(key, {})[branch] = sha1s
        if not matched:
            continue
        refs = []
        for key, payloads in sorted(matched.items()):
            refs.append({"key": list(key), "payloads": _payloads(payloads), "verdict": _verdict(_payloads(payloads))})
        references.append({"name": name, "matches": refs})
    return references


def check(merged: bytes, indexes: dict[str, dict[tuple[str, str], tuple[str, ...]]],
          graph_names: list[str] | None = None) -> dict:
    """The whole report: merged name set, direct references, shared slots, verdict."""
    table, table_end = read_string_table(merged)
    tokens = scan_tokens(merged, table_end)
    referenced = sorted(set(table) | set(tokens))
    if graph_names is not None:
        referenced = sorted(set(referenced) | set(graph_names))

    direct = graph_references(referenced, indexes)
    shared = compare_shared(indexes)
    conflicts = [slot for slot in shared if slot["verdict"] == "CONFLICT"]
    by_folder: dict[str, int] = {}
    for slot in conflicts:
        name = slot["key"][1]
        folder = name.split("/", 1)[0] if "/" in name else "(chunk guid / unnamed)"
        by_folder[folder] = by_folder.get(folder, 0) + 1
    direct_conflicts = [
        {"name": ref["name"], "match": match}
        for ref in direct for match in ref["matches"] if match["verdict"] == "CONFLICT"
    ]
    return {
        "scope": "Merged primetime pregame IBX against the TNF/SNF/MNF v2.3 source headers: direct graph "
                 "references plus the shared-name dependency closure; payload SHA-1s are the headers' declared "
                 "record signatures.",
        "merged": {
            "sha256": hashlib.sha256(merged).hexdigest(),
            "bytes": len(merged),
            "string_table_names": len(table),
            "string_table_end": table_end,
            "inline_tokens": len(tokens),
            "referenced_names": len(referenced),
        },
        "branches": {
            branch: {"keys": len(index)} for branch, index in sorted(indexes.items())
        },
        "direct_references": direct,
        "shared_slots": shared,
        "summary": {
            "shared_names": len(shared),
            "header_identical_names": sum(1 for slot in shared if slot["verdict"] == "header_identical"),
            "conflict_names": len(conflicts),
            "direct_conflicts": len(direct_conflicts),
            "conflicts_by_top_folder": dict(sorted(by_folder.items())),
            "conflicts": [{"key": slot["key"], "payloads": slot["payloads"]} for slot in conflicts],
        },
        "verdict": "CONFLICT" if conflicts or direct_conflicts else "PASS",
        "limits": [
            "Header SHA-1 equality is declared payload identity, not decoded equivalence or per-scene activation.",
            "A `header_identical` `res` (texture) match is the descriptor record only — dimensions, format, mip "
            "metadata and `ChunkId` — and the DDS pixels are a separate anonymous `chunk` record, so no shared "
            "texture is safe to layer on this check alone; cross-check a chunk-owners sidecar (e.g. a "
            "`*_source_graphics/coverage.json`) before treating one as reusable.",
            "Chunk payloads are compared under their chunk names; an anonymous chunk owned by two media "
            "records is not linked here.",
            "A name only one branch provides cannot conflict in this check, even when that branch's payload "
            "differs from vanilla.",
        ],
    }


def _parse_branch(spec: str) -> tuple[str, Path, Path]:
    if "=" not in spec:
        raise argparse.ArgumentTypeError("branch must be NAME=<ibx.bin>:<mod.fbmod>")
    name, rest = spec.split("=", 1)
    if ":" not in rest:
        raise argparse.ArgumentTypeError("branch must be NAME=<ibx.bin>:<mod.fbmod>")
    ibx, mod = rest.split(":", 1)
    return name.upper(), Path(ibx), Path(mod)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("merged", help="the merged IBX1 candidate (merged_primetime_candidate.bin)")
    ap.add_argument("--branch", action="append", default=[], type=_parse_branch,
                    help="SNF=<ibx.bin>:<mod.fbmod>; repeat for each branch")
    ap.add_argument("--json", help="write the machine-readable report here")
    ap.add_argument("--fail-on-conflict", action="store_true", help="exit 1 when the verdict is CONFLICT")
    args = ap.parse_args(argv)
    if not args.branch:
        ap.error("at least one --branch is needed")

    indexes = {}
    for name, ibx_path, mod_path in args.branch:
        if not ibx_path.exists():
            ap.error(f"branch IBX not found: {ibx_path}")
        read_names(ibx_path.read_bytes())  # a branch must itself be a decodable IBX
        indexes[name] = header_index(mod_path)
    report = check(Path(args.merged).read_bytes(), indexes)
    report["merged"]["file"] = str(args.merged)
    report["branches"] = {
        name: {**report["branches"][name], "ibx": str(ibx), "mod": str(mod)}
        for name, ibx, mod in args.branch
    }

    text = json.dumps(report, indent=1) + "\n"
    if args.json:
        Path(args.json).write_text(text)
    summary = report["summary"]
    print(f"verdict: {report['verdict']} — {summary['shared_names']} shared names "
          f"({summary['conflict_names']} conflicting, {summary['header_identical_names']} header-identical), "
          f"{summary['direct_conflicts']} direct reference conflict(s)")
    for conflict in summary["conflicts"][:10]:
        print("  CONFLICT " + conflict["key"][0] + " " + conflict["key"][1])
    if not args.json:
        sys.stdout.write(text)
    return 1 if args.fail_on_conflict and report["verdict"] == "CONFLICT" else 0


if __name__ == "__main__":
    raise SystemExit(main())
