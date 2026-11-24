"""Base-head library for the Tier T cyberface pipeline (docs/in_progress/CYBERFACE_TIER_T_PLAN.md §2.1-2.2).

A *base head* is a head folder shipped with the game that carries both a `_color` texture res and a
`_mesh` MeshSet res (plan survey S2/S3, the community's own `FolesNick_11214` / `foley…_color`
layout). `build_library` finds them through the MMC harness, exports each `_color` texture as a PNG
into `data/facescan/base_heads/<asset>/color.png`, and writes `index.json` — one row per head. It is a
one-time PC-side job (15-45 s per export, plan §2.1), cached: an existing PNG is only re-exported
with `refresh=True`.

`canonical_landmarks` compares the UV layout of 3-5 heads. If every head's `_color` texture carries
its features at the same UV positions — the expected case, because EA ships one head template — one
68-point set at 2048² serves every base and is written into each head's `landmarks.json`. If the
layouts disagree, each head keeps its own set (plan §2.2, risk R2).

Offline by construction: nothing is imported from the harness wrapper and no subprocess runs at
import time. The harness is resolved inside the call, an injected `harness(cmd) -> dict` is used as
given, and when neither is available the module raises `FacescanHarnessMissing` — never a bare
`ImportError` or a silent shell-out. The same holds for the landmark detector: it is injected, and
its absence is an explicit `FacescanLandmarkError`.
"""
from __future__ import annotations

import json
import re
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np

# --- naming ---------------------------------------------------------------------------------------

# Generic head assets read `<tone>_<hair>_<facial hair>_<n>`, shown as `gen_7_B_G_005` in
# pipeline/teleport_appearance.py:33 (HEAD_RX) and `7_B_G_005` in PLYR_GENERICHEAD. A real player's
# scanned head is `FolesNick_11214` (plan S2) and carries no codes, so tone/hair stay null.
HEAD_NAME_RX = re.compile(r"^(?:gen[_-])?(\d)_([A-Za-z]+)_([A-Za-z]+)_(\d+)$")
# Not all folder names are `playerhead*`; the plan's own mods live under
# `content/characters/player/players/<letter>/<asset>/` (S2), so both patterns are searched.
DEFAULT_PATTERNS: tuple[str, ...] = ("playerhead", "content/characters/player/players/")
# The harness defaults `find` to 200 matches; live `content/characters/player/players/` exceeds 30k res.
FIND_LIMIT = 100000
# Secondary/accessory texture suffixes inside a head folder that must never replace the face `_color`.
ACCESSORY_COLOR_SUFFIXES: tuple[str, ...] = (
    "_hair_color",
    "_earrings_color",
    "_eyelashes_color",
    "_teeth_color",
    "_tongue_color",
    "_eyes_color",
    "_beard_color",
    "_brow_color",
    "_eyebrow_color",
    "_rootcolor",
    "_tipcolor",
    "_root_color",
    "_tip_color",
)
# The UV sheet the painter writes: one 2048² PNG per face (CYBERFACE_TUTORIAL_REVIEW.md §1).
UV_SIZE = 2048
EXPECTED_LANDMARKS = 68
# Two heads' feature positions are "the same layout" when no point is further than this from the
# mean across heads (2048 px sheet; 40 px is 2%, roughly an eyelid).
LANDMARK_TOLERANCE_PX = 40.0

# A head folder's resources are named for the head: `abanikandaIsrael_22741_color`,
# `abanikandaIsrael_22741_mesh`. Some heads also hold an accessory whose own name carries a
# DIFFERENT number — `abanikandaIsrael_22742_earrings_normal` sits in `abanikandaIsrael_22741/` —
# so the rule keys on the head's letters plus an optional `_<digits>`, never on the exact head name
# (M-1838: the exact-name rule refused 2 of 12 faces on the live build). A resource named for other
# letters is foreign and still refused. The harness mirrors this rule in
# `tools/mmc_harness/MmcHarness.cs` (`FaceDuplicate.Suffix`).
HEAD_LETTERS_RX = re.compile(r"^([A-Za-z]+)")
HEAD_NUMBER_RX = re.compile(r"^_[0-9]+")


class FacescanError(RuntimeError):
    """A facescan step cannot proceed; the message names the missing input."""


class FacescanHarnessMissing(FacescanError):
    """No MMC harness: nothing to enumerate or export with. Offline, an injected harness is required."""


class FacescanLandmarkError(FacescanError):
    """No landmark detector: pass `detector=` (or set `DEFAULT_DETECTOR`) to `canonical_landmarks`."""


def parse_head_name(asset: str) -> dict[str, Any]:
    """`{tone, hair, facial_hair}` parsed from a head asset name, or all None when it carries none.

    `gen_3_BM_G_005` -> tone 3, hair 'BM', facial hair 'G'. `FolesNick_11214` -> all None: this only
    reports codes the name actually has and never guesses (plan §2.1)."""
    match = HEAD_NAME_RX.match(str(asset or "").strip())
    if not match:
        return {"tone": None, "hair": None, "facial_hair": None}
    return {
        "tone": int(match.group(1)),
        "hair": match.group(2).upper(),
        "facial_hair": match.group(3).upper(),
    }


def _letter(folder: str, asset: str) -> str:
    """The single-letter folder Madden files heads under (`…/players/f/folesnick_11214`), else the
    asset's first letter — the index always has a letter, and it is never invented."""
    parent = folder.rsplit("/", 1)[0].rsplit("/", 1)[-1] if "/" in folder else ""
    if len(parent) == 1 and parent.isalpha():
        return parent.lower()
    return asset[:1].lower()


def head_leaf_parts(leaf: str, head: str) -> tuple[str, str] | None:
    """`(prefix, suffix)` when `leaf` is named for the head's folder, else None.

    `head` is the folder's own name (`abanikandaIsrael_22741`, or a new name like
    `corbettaustin_13177`). A leaf belongs to the folder when it starts with the head's LETTERS and
    then an optional `_<digits>` and an optional `_…` suffix, so
    `abanikandaIsrael_22742_earrings_normal` belongs to `abanikandaIsrael_22741` (its own number
    differs — the live refusal in M-1838) while `folesnick_11214_color` does not. The prefix is what
    the leaf actually starts with, so a caller renaming a folder can rewrite that string too.
    """
    text = str(leaf or "").strip()
    name = str(head or "").strip()
    if not text or not name:
        return None
    letters = name.rsplit("_", 1)[0] if re.search(r"_[0-9]+$", name) else name
    if not letters.isalpha():
        return None
    match = HEAD_LETTERS_RX.match(text)
    if not match or match.group(1).lower() != letters.lower():
        return None
    prefix = match.group(1)
    suffix = text[match.end():]
    number = HEAD_NUMBER_RX.match(suffix)
    if number:
        prefix += number.group(0)
        suffix = suffix[number.end():]
    if suffix and (not suffix.startswith("_") or suffix[1:2].isdigit()):
        return None
    return prefix, suffix


def is_head_own_resource(leaf: str, head: str) -> bool:
    """True when a resource leaf may live in `head`'s folder (see `head_leaf_parts`)."""
    return head_leaf_parts(leaf, head) is not None


# --- harness --------------------------------------------------------------------------------------

def _resolve_harness(harness: Callable[[list[str]], dict] | None) -> Callable[[list[str]], dict]:
    """The injected harness, else the repo's wrapper imported *inside* the call. Importing it is
    offline-safe; a missing module is reported as `FacescanHarnessMissing`."""
    if harness is not None:
        return harness
    try:
        from tools.mod_builder.harness import run  # noqa: PLC0415 - deliberately lazy
    except Exception as exc:  # ImportError, or a broken optional dependency of the wrapper
        raise FacescanHarnessMissing(
            "MmcHarness is not available: cannot import tools.mod_builder.harness. "
            "Build it with tools/mmc_harness/build.sh, or pass harness=<callable>."
        ) from exc
    return run


def _call(harness: Callable[[list[str]], dict], cmd: list[str]) -> dict:
    """One harness call, with the wrapper's failures turned into `FacescanHarnessMissing`."""
    try:
        result = harness(cmd)
    except Exception as exc:
        if exc.__class__.__name__ == "HarnessError" or isinstance(exc, OSError):
            raise FacescanHarnessMissing(f"harness failed on `{' '.join(cmd[:2])}`: {exc}") from exc
        raise
    if not isinstance(result, dict):
        raise FacescanError(f"harness `{' '.join(cmd[:2])}` returned {type(result).__name__}, not a JSON object")
    if result.get("ok") is False:
        raise FacescanError(f"harness `{' '.join(cmd[:2])}` reported failure: {result.get('error')}")
    return result


# --- library --------------------------------------------------------------------------------------

def _prefer_exact(current: str | None, candidate: str, res_l: str, exact_res_l: str) -> str:
    """Keep an exact `{asset}_*` match over any secondary match, regardless of `find` order."""
    if res_l == exact_res_l:
        return candidate
    if current is not None and current.rsplit("/", 1)[-1].lower() == exact_res_l:
        return current
    return candidate if current is None else current


def _collect_candidates(matches: Iterable[dict]) -> list[dict[str, Any]]:
    """Group `find --kind res` matches into head folders: one `_color` Texture and one `_mesh`
    MeshSet in the same folder, plus whether a `_normal` is there.

    Every resource leaf in the folder is checked against `is_head_own_resource`; the ones named for
    other letters are returned as `foreign_resources`, because the harness's `duplicate-face`
    refuses such a folder and a head the build cannot duplicate should be visible before a 17-minute
    run rather than after it (M-1838).
    """
    folders: dict[str, dict[str, Any]] = {}
    for match in matches:
        name = str(match.get("name") or "").strip().strip("/")
        if not name or "/" not in name:
            continue
        folder, res = name.rsplit("/", 1)
        asset_l = folder.rsplit("/", 1)[-1].lower()
        res_l = res.lower()
        kind = str(match.get("type") or "").strip()
        entry = folders.setdefault(
            folder, {"color": None, "mesh": None, "normal": None, "leaves": set()}
        )
        entry["leaves"].add(res)
        if res_l.endswith("_color") and kind in ("", "Texture"):
            if not res_l.endswith(ACCESSORY_COLOR_SUFFIXES):
                entry["color"] = _prefer_exact(entry["color"], name, res_l, f"{asset_l}_color")
        elif res_l.endswith("_mesh") and kind in ("", "MeshSet"):
            entry["mesh"] = _prefer_exact(entry["mesh"], name, res_l, f"{asset_l}_mesh")
        elif res_l.endswith("_normal") and kind in ("", "Texture"):
            entry["normal"] = _prefer_exact(entry["normal"], name, res_l, f"{asset_l}_normal")

    heads = []
    for folder, entry in folders.items():
        if not entry["color"] or not entry["mesh"]:
            continue
        asset = folder.rsplit("/", 1)[-1]
        if not asset:
            continue
        heads.append({
            "asset": asset,
            "folder": folder,
            "letter": _letter(folder, asset),
            "color_res": entry["color"],
            "mesh_res": entry["mesh"],
            "has_normal": entry["normal"] is not None,
            "foreign_resources": sorted(
                leaf for leaf in entry["leaves"] if not is_head_own_resource(leaf, asset)
            ),
        })
    # Deterministic order: the index, a `--limit` run and a re-run all see the same heads.
    return sorted(heads, key=lambda head: (head["asset"].lower(), head["folder"].lower()))


def _png_size(path: Path) -> tuple[int, int] | None:
    """(width, height) from a PNG's IHDR, without Pillow: the index only needs the header."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(24)
    except OSError:
        return None
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", head[16:24])
    return int(width), int(height)


def _texture_info(result: dict) -> dict[str, Any]:
    texture = result.get("texture") if isinstance(result, dict) else None
    return texture if isinstance(texture, dict) else {}


DEFAULT_ROSTER_PATH = Path(__file__).resolve().parents[2] / "data" / "tuning" / "seasons" / "p2e" / "snapshot.json"


def _warn(message: str, warnings: list[str] | None = None) -> None:
    text = message if message.startswith("WARNING:") else f"WARNING: {message}"
    print(text, file=sys.stderr)
    if warnings is not None:
        warnings.append(text)


def _load_roster_tones_checked(
    roster_path: Path | str | None = None,
    warnings: list[str] | None = None,
) -> tuple[dict[str, dict], bool]:
    """Load lowercased `asset_name` -> parsed `generic_head` codes, warning on missing/invalid input."""
    path = Path(roster_path) if roster_path is not None else DEFAULT_ROSTER_PATH
    if not path.is_file():
        _warn(f"WARNING: roster snapshot not found at {path}; null head tones will stay null", warnings)
        return {}, True
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _warn(f"WARNING: failed to read roster snapshot {path} ({exc}); null head tones will stay null", warnings)
        return {}, True
    players = payload.get("players") if isinstance(payload, dict) else payload
    if not isinstance(players, list):
        _warn(
            f"WARNING: roster snapshot {path} has invalid shape ('players' is not a list); null head tones will stay null",
            warnings,
        )
        return {}, True
    mapping: dict[str, dict] = {}
    for player in players:
        if not isinstance(player, dict):
            continue
        appearance = player.get("appearance") or {}
        if not isinstance(appearance, dict):
            continue
        asset = str(appearance.get("asset_name") or "").strip()
        gen = str(appearance.get("generic_head") or "").strip()
        if not asset or not gen:
            continue
        codes = parse_head_name(gen)
        if codes.get("tone") is not None:
            mapping[asset.lower()] = codes
    if not mapping:
        _warn(f"WARNING: roster snapshot {path} yielded 0 valid head tone mappings", warnings)
        return {}, True
    return mapping, False


def _load_roster_head_tones(roster_path: Path | str | None = None) -> dict[str, dict]:
    """Map lowercased player `asset_name` -> parsed `generic_head` codes from a roster snapshot."""
    mapping, _ = _load_roster_tones_checked(roster_path)
    return mapping


def apply_roster_tones(
    index: dict | list,
    roster_path: Path | str | None = None,
    *,
    warnings: list[str] | None = None,
) -> tuple[dict, int]:
    """Fill null-tone rows in `index` from a roster snapshot's `generic_head` codes.

    Returns `(updated_index, n_filled)` without mutating caller rows in place. Emits a `WARNING:`
    to `sys.stderr` (and appends to `warnings` when provided) if the roster is missing, unreadable,
    malformed, yields no valid mappings, or fills 0 null-tone rows.
    """
    if isinstance(index, list):
        rows_key = "heads"
        raw_rows = index
        out_index: dict[str, Any] = {"heads": []}
    elif isinstance(index, dict):
        out_index = dict(index)
        if "heads" in index and index["heads"] is not None:
            rows_key = "heads"
            raw_rows = index["heads"]
        elif index.get("library") is not None:
            rows_key = "library"
            raw_rows = index["library"]
        elif index.get("rows") is not None:
            rows_key = "rows"
            raw_rows = index["rows"]
        else:
            rows_key = "heads"
            raw_rows = []
    else:
        raise FacescanError(f"library index must be a dict or list, got {type(index).__name__}")

    roster_tones, load_warned = _load_roster_tones_checked(roster_path, warnings)

    updated_rows: list[Any] = []
    n_filled = 0
    null_tone_rows = 0
    has_existing_roster_tones = False
    for row in raw_rows:
        if not isinstance(row, dict):
            updated_rows.append(row)
            continue
        updated = dict(row)
        if updated.get("tone_source") == "roster":
            has_existing_roster_tones = True
        if updated.get("tone") is None:
            null_tone_rows += 1
            asset_key = str(updated.get("asset") or "").strip().lower()
            roster_codes = roster_tones.get(asset_key) if asset_key else None
            if roster_codes is not None and roster_codes.get("tone") is not None:
                updated["tone"] = roster_codes.get("tone")
                updated["tone_source"] = "roster"
                if updated.get("hair") is None:
                    updated["hair"] = roster_codes.get("hair")
                if updated.get("facial_hair") is None:
                    updated["facial_hair"] = roster_codes.get("facial_hair")
                n_filled += 1
        updated_rows.append(updated)

    if n_filled == 0 and null_tone_rows > 0 and not load_warned and not has_existing_roster_tones:
        path = Path(roster_path) if roster_path is not None else DEFAULT_ROSTER_PATH
        _warn(
            f"WARNING: roster snapshot {path} matched 0 of {null_tone_rows} null-tone head(s)",
            warnings,
        )

    out_index[rows_key] = updated_rows
    return out_index, n_filled


#: A donor `duplicate-face` accepts: `LastFirst_<digits>` (the plugin refuses `gen_*`, 2026-11-14).
DUPLICABLE_RX = re.compile(r"^[A-Za-z]+_[0-9]+$")


def spread_candidates(
    candidates: Sequence[Mapping[str, Any]],
    roster_codes: Mapping[str, Mapping[str, Any]],
    *,
    per_tone: int | None = None,
    limit: int | None = None,
) -> list[dict]:
    """The heads worth exporting, spread across tones and the alphabet (M-2466).

    Plain `--limit` takes the first N folders by name, which is how the library became 25 heads
    nearly all A-B with no tone. This keeps only heads a build can use — duplicable
    (`LastFirst_<digits>`), no foreign resources, and owned by a roster player whose `generic_head`
    gives the tone — then takes up to `per_tone` per tone digit, round-robin over first letters
    inside each tone so every letter is drawn before any letter twice, and interleaves the tones.
    Deterministic: the same inputs give the same list.
    """
    by_tone: dict[int, dict[str, list[dict]]] = {}
    for candidate in candidates:
        asset = str(candidate.get("asset") or "")
        if not DUPLICABLE_RX.match(asset) or candidate.get("foreign_resources"):
            continue
        codes = roster_codes.get(asset.lower())
        tone = (codes or {}).get("tone")
        if tone is None:
            continue
        letter = str(candidate.get("letter") or asset[:1]).lower()
        by_tone.setdefault(int(tone), {}).setdefault(letter, []).append(dict(candidate))

    per_tone_lists: dict[int, list[dict]] = {}
    for tone, letters in by_tone.items():
        queues = {letter: sorted(rows, key=lambda row: str(row["asset"]).lower())
                  for letter, rows in sorted(letters.items())}
        picked: list[dict] = []
        while any(queues.values()) and (per_tone is None or len(picked) < per_tone):
            for letter in list(queues):
                if queues[letter] and (per_tone is None or len(picked) < per_tone):
                    picked.append(queues[letter].pop(0))
        per_tone_lists[tone] = picked

    out: list[dict] = []
    tones = sorted(per_tone_lists)
    depth = max((len(rows) for rows in per_tone_lists.values()), default=0)
    for position in range(depth):
        for tone in tones:
            if position < len(per_tone_lists[tone]):
                out.append(per_tone_lists[tone][position])
    return out[: max(0, int(limit))] if limit is not None else out


def build_library(
    out_dir: Path | str,
    limit: int | None = None,
    refresh: bool = False,
    *,
    harness: Callable[[list[str]], dict] | None = None,
    patterns: Sequence[str] = DEFAULT_PATTERNS,
    roster_path: Path | str | None = None,
    spread: bool = False,
    per_tone: int | None = None,
    meshes: bool = False,
    keep_existing: bool = True,
) -> dict:
    """Build (or refresh) the base-head library under `out_dir` and return its index.

    Each head folder with a `_color` Texture and a `_mesh` MeshSet is exported once to
    `<out_dir>/<asset>/color.png`; `index.json` carries one row per head:
    `{"asset", "folder", "letter", "tone", "hair", "facial_hair", "color_png", "width", "height",
    "has_normal", "mesh_fbx"}`. `color_png` is relative to `out_dir` (the index records `root`), so
    the library survives a move. Idempotent: an existing PNG is reused unless `refresh=True`.

    `harness` is `MmcHarness.run`-shaped, `harness(cmd) -> dict`. When it is omitted the wrapper is
    imported lazily; with no harness at all this raises `FacescanHarnessMissing`.

    `spread=True` selects through `spread_candidates` (duplicable, roster-owned, `per_tone` per tone
    digit, round-robin over letters) before `limit`. `meshes=True` also runs `export-mesh` for every
    selected head with no `mesh.fbx` yet (one harness call each, 15-45 s). `keep_existing` (default)
    keeps the rows of heads already in the index that this run did not select, so a sampled rebuild
    grows the library instead of dropping what was exported before.
    """
    run = _resolve_harness(harness)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    matches: list[dict] = []
    truncated = False
    for pattern in patterns:
        result = _call(run, ["find", str(pattern), "--kind", "res", "--limit", str(FIND_LIMIT)])
        matches.extend(result.get("matches") or [])
        truncated = truncated or bool(result.get("truncated"))

    candidates = _collect_candidates(matches)
    if spread:
        roster_codes, _ = _load_roster_tones_checked(roster_path)
        candidates = spread_candidates(candidates, roster_codes, per_tone=per_tone, limit=limit)
    elif limit is not None:
        candidates = candidates[: max(0, int(limit))]

    rows: list[dict] = []
    exported = reused = meshes_exported = 0
    mesh_errors: list[dict] = []
    for candidate in candidates:
        asset = candidate["asset"]
        png = out / asset / "color.png"
        harness_size = None
        if png.is_file() and not refresh:
            reused += 1
        else:
            png.parent.mkdir(parents=True, exist_ok=True)
            result = _call(run, ["export-texture", candidate["color_res"], png])
            exported += 1
            harness_size = _texture_info(result)
            if not png.is_file():
                raise FacescanError(
                    f"export-texture {candidate['color_res']} reported success but wrote no {png}"
                )

        mesh = out / asset / "mesh.fbx"
        if meshes and candidate.get("mesh_res") and (refresh or not mesh.is_file()):
            try:
                _call(run, ["export-mesh", candidate["mesh_res"], mesh])
                meshes_exported += 1
            except FacescanHarnessMissing:
                raise
            except FacescanError as exc:  # one head's mesh is a row, not a failed library
                mesh_errors.append({"asset": asset, "error": str(exc)})

        size = _png_size(png)
        if size is None and harness_size:
            size = (harness_size.get("width"), harness_size.get("height"))
        codes = parse_head_name(asset)
        tone_source: str | None = "asset_name" if codes["tone"] is not None else None
        rows.append({
            "asset": asset,
            "folder": candidate["folder"],
            "letter": candidate["letter"],
            "tone": codes["tone"],
            "tone_source": tone_source,
            "hair": codes["hair"],
            "facial_hair": codes["facial_hair"],
            "color_png": f"{asset}/color.png",
            "width": int(size[0]) if size and size[0] else None,
            "height": int(size[1]) if size and size[1] else None,
            "has_normal": candidate["has_normal"],
            "foreign_resources": candidate["foreign_resources"],
            "mesh_fbx": f"{asset}/mesh.fbx" if (out / asset / "mesh.fbx").is_file() else None,
        })

    if keep_existing and (out / "index.json").is_file():
        try:
            previous = json.loads((out / "index.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = {}
        chosen = {row["asset"] for row in rows}
        for row in (previous.get("heads") if isinstance(previous, dict) else previous) or []:
            if isinstance(row, dict) and row.get("asset") not in chosen and (out / str(row.get("color_png") or "")).is_file():
                kept = dict(row)
                kept["mesh_fbx"] = f"{row['asset']}/mesh.fbx" if (out / row["asset"] / "mesh.fbx").is_file() else None
                rows.append(kept)
        rows.sort(key=lambda row: str(row["asset"]).lower())

    index = {
        "version": 1,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(out.resolve()),
        "patterns": [str(pattern) for pattern in patterns],
        "truncated": truncated,
        "count": len(rows),
        "heads": rows,
    }
    warnings: list[str] = []
    index, n_filled = apply_roster_tones(index, roster_path, warnings=warnings)
    rows = index["heads"]
    index_path = out / "index.json"
    index_path.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")

    return {
        "out_dir": str(out),
        "index_path": str(index_path),
        "count": len(rows),
        "exported": exported,
        "reused": reused,
        "meshes_exported": meshes_exported,
        "mesh_errors": mesh_errors,
        "truncated": truncated,
        "roster_tones": n_filled,
        "warnings": warnings,
        "heads": rows,
    }


def load_index(path: Path | str) -> dict:
    """The library index from `index.json` or from the library folder."""
    path = Path(path)
    if path.is_dir():
        path = path / "index.json"
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FacescanError(f"no base-head index at {path}; run `build_library` first") from exc
    if isinstance(index, list):  # tolerate a bare list of rows
        index = {"heads": index}
    if not isinstance(index, dict):
        raise FacescanError(f"{path} is not a base-head index (expected a JSON object)")
    index.setdefault("root", str(path.parent.resolve()))
    return index


def count(index: dict | list) -> int:
    """Pool size — the number that decides Tier T's quality ceiling (plan §2.1)."""
    return len(index if isinstance(index, list) else index.get("heads") or [])


def unowned_tone_assets(index: dict | list) -> list[str]:
    """The heads no roster player owns: `tone` still null after `apply_roster_tones` (D33 Q1a).

    The match keeps them at `tone: null`, never picks one for a player who has a tone, and flags the
    missing tone in `qa.csv` when one is picked for a player who has none. Nothing infers a tone for
    them — not the texture's brightness and not a name that carries no code.
    """
    rows = index if isinstance(index, list) else (index.get("heads") or [])
    assets: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("tone") in (None, ""):
            assets.append(str(row.get("asset") or ""))
    return sorted(asset for asset in assets if asset)


def color_path(index: dict, row: dict) -> Path:
    """Absolute path of a row's `_color` PNG: relative paths resolve against the index `root`."""
    path = Path(str(row.get("color_png") or ""))
    if path.is_absolute():
        return path
    root = index.get("root") or index.get("_path")
    return Path(root) / path if root else path


# --- landmarks ------------------------------------------------------------------------------------

# Set this to a `detector(png_path) -> (N, 2) array` to give the whole pipeline an offline default;
# `canonical_landmarks(detector=…)` remains the explicit route.
DEFAULT_DETECTOR: Callable[[Path], Any] | None = None


def _as_points(value: Any) -> np.ndarray:
    """A detector result as an (N, 2) float array; anything else is a hard error, not a guess."""
    points = np.asarray(value, dtype=float)
    if points.ndim != 2 or points.shape[1] != 2 or points.shape[0] < 3:
        raise FacescanLandmarkError(f"landmark detector returned shape {points.shape}, expected (N, 2)")
    return points


def _write_landmarks(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def canonical_landmarks(
    out_dir: Path | str,
    assets: Sequence[str],
    *,
    detector: Callable[[Path], Any] | None = None,
    tolerance_px: float = LANDMARK_TOLERANCE_PX,
    max_compare: int = 5,
) -> dict:
    """Feature positions in UV space for the base heads' `_color` textures.

    Detects landmarks on each head's `<out_dir>/<asset>/color.png`, scales them to `UV_SIZE`² and
    compares the first `max_compare` heads. When no point sits further than `tolerance_px` from the
    mean across heads, the layouts agree and *one* canonical set (the mean, in UV pixels at 2048²)
    is returned and written to every head's `landmarks.json`; otherwise each head keeps its own set.

    `detector(png_path)` is injected — the pipeline's detector, or a test's stub. With none, this
    raises `FacescanLandmarkError` instead of pretending to have found features.
    """
    out = Path(out_dir)
    asset_list = [str(a) for a in assets if str(a).strip()]
    if not asset_list:
        raise FacescanError("canonical_landmarks needs at least one asset")

    detect = detector or DEFAULT_DETECTOR
    if detect is None:
        raise FacescanLandmarkError(
            "no landmark detector: pass detector=<callable>(png_path) -> (N, 2) "
            "or set headshots.facescan.base_heads.DEFAULT_DETECTOR"
        )

    detected: dict[str, np.ndarray] = {}
    sizes: dict[str, tuple[int, int] | None] = {}
    unresolved: list[str] = []
    for asset in asset_list:
        png = out / asset / "color.png"
        if not png.is_file():
            unresolved.append(asset)
            continue
        raw = detect(png)
        if raw is None:
            unresolved.append(asset)
            continue
        points = _as_points(raw)
        size = _png_size(png)
        sizes[asset] = size
        if size and size[0] and size[1] and (size[0], size[1]) != (UV_SIZE, UV_SIZE):
            points = points * np.array([UV_SIZE / size[0], UV_SIZE / size[1]], dtype=float)
        detected[asset] = points

    compare = [a for a in asset_list if a in detected][: max(1, int(max_compare))]
    counts = {int(detected[a].shape[0]) for a in compare}
    max_spread = 0.0
    if compare and len(counts) == 1:
        stack = np.stack([detected[a] for a in compare])
        mean = stack.mean(axis=0)
        max_spread = float(np.linalg.norm(stack - mean, axis=2).max())
    shared = bool(compare) and len(counts) == 1 and max_spread <= float(tolerance_px)
    if len(compare) == 1:
        layout = "single"
        canonical = detected[compare[0]]
    elif shared:
        layout = "shared"
        canonical = np.stack([detected[a] for a in compare]).mean(axis=0)
    else:
        layout = "per-head"
        canonical = None
    if not compare:
        layout = "unresolved"

    def points_json(points: np.ndarray) -> list[list[float]]:
        return [[round(float(x), 3), round(float(y), 3)] for x, y in points]

    per_asset: dict[str, dict] = {}
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for asset in asset_list:
        if asset not in detected:
            per_asset[asset] = {"points": None, "path": None, "resolved": False, "layout": "unresolved"}
            continue
        own = detected[asset]
        written = canonical if canonical is not None else own
        payload = {
            "asset": asset,
            "size": [UV_SIZE, UV_SIZE],
            "source_size": list(sizes.get(asset) or (UV_SIZE, UV_SIZE)),
            "count": int(written.shape[0]),
            "layout": layout if asset in compare else "per-head",
            "points": points_json(written),
            "detected_points": points_json(own),
            "assets_compared": compare,
            "max_spread_px": round(max_spread, 3),
            "tolerance_px": float(tolerance_px),
            "detector": getattr(detect, "__name__", type(detect).__name__),
            "generated": generated,
        }
        path = out / asset / "landmarks.json"
        _write_landmarks(path, payload)
        per_asset[asset] = {
            "points": payload["points"],
            "path": str(path),
            "resolved": True,
            "layout": payload["layout"],
        }

    return {
        "layout": layout,
        "size": [UV_SIZE, UV_SIZE],
        "count": int(canonical.shape[0]) if canonical is not None else None,
        "points": points_json(canonical) if canonical is not None else None,
        "per_asset": per_asset,
        "assets": asset_list,
        "assets_compared": compare,
        "max_spread_px": round(max_spread, 3),
        "tolerance_px": float(tolerance_px),
        "unresolved": unresolved,
        "generated": generated,
    }
