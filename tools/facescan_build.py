"""Run the Tier T cyberface pipeline for a cohort (`docs/in_progress/CYBERFACE_TIER_T_PLAN.md` §2.6).

    python3 -m tools.facescan_build library [--limit N] [--refresh] [--out-dir D] [--pattern P...] [--roster FILE]
                                            [--spread [--per-tone N]] [--meshes]
    python3 -m tools.facescan_build views   [--library D] [--limit N] [--refresh] [--asset A...]
    python3 -m tools.facescan_build calibrate --photos MAP.json [--library D] [--out FILE]
    python3 -m tools.facescan_build calibrate --cohort FILE [--preview-dir D] [--out FILE]
    python3 -m tools.facescan_build match   --cohort FILE [--library D] [--json OUT] [--no-embed] [--allow-generic] [--roster FILE]
    python3 -m tools.facescan_build paint   --cohort FILE [--limit N] [--out-dir D] [--size N] [--painter project|uv]
    python3 -m tools.facescan_build build   --cohort FILE [--dry-run]
    python3 -m tools.facescan_build save    --cohort FILE --saves DIR --save CAREER-TUNE-X [--dry-run]
    python3 -m tools.facescan_build check   --cohort FILE [--in-game DIR]
    python3 -m tools.facescan_build install --mod PATH [--pack "Mu Test"] [--dry-run]
    python3 -m tools.facescan_build preview --cohort FILE [--out-dir D] [--views V] [--size N] [--dry-run]

`paint` is offline. Its default painter is `project` (`headshots.facescan.project.project_paint`):
the headshot is aligned to the base head's own front render and back-projected onto the texture
through the head's texture-coordinate pass, so the head needs its front views (`views`, Blender,
offline). `--painter uv` keeps the older UV-sheet warp (`compose.paint`) for comparison. `library
--spread` exports only duplicable, roster-owned heads, `--per-tone` per tone digit across the
alphabet, and `--meshes` adds each head's `mesh.fbx` (PC, harness). `calibrate` scores a head's front
render against a face (`headshots.facescan.calibrate`): `--photos` is the real-photo control, and
`--cohort` is Tier T's own AI-target calibration (D101). `build` is PC-side: one
`duplicate-face` per player, one `import-texture` over the duplicate's `_color` resource, then
one `export-mod` for the cohort; `--dry-run` prints those commands and touches no harness. `save`
writes `PLYR_ASSETNAME` through `pipeline/save_reader/save_writer.mjs` and refuses any save that
is not `CAREER-TUNE-*` (`docs/reference/TUNING_LEAGUE.md`). `check` crops the head out of each
in-game screenshot (`headshots.facescan.ingame`) before scoring it — a frame that is not an
`APPEARANCE -> HEAD` render is owed with the reason, never scored — turns those cosines and a
`qa.csv` cosine into the QA CSV against Tier T's own floor (`TIER_T_FLOOR` 0.32, D46), and lists the
players still owed a screenshot. `preview` is
offline and optional: it renders front/three-quarter/side per player through Blender (per-player
failure, never a crash, when Blender is missing) and writes the cohort's `review.html`.

Every command prints one JSON summary at the end, records per-player failures in the manifest
instead of stopping, and exits 2 on a bad cohort. Nothing here connects to a database, opens a
save by itself, or installs a mod (only `install` copies an already-built `.fbmod`, on request).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from headshots.facescan import base_heads
from headshots.facescan import cohort as cohort_lib
from headshots.facescan import ingame
from headshots.facescan import manifest as manifest_lib
from headshots.facescan.base_heads import FacescanError, FacescanHarnessMissing
from headshots.facescan.cohort import CohortError

ROOT = Path(__file__).resolve().parents[1]
SAVE_WRITER = ROOT / "pipeline" / "save_reader" / "save_writer.mjs"
#: The **real-photo control's** anchor (M-2466), not the Tier T pass line any more: 17 shipped scans'
#: front renders against real ESPN photos of their own players score a genuine mean of 0.49 and rank 1
#: of 17, but 5 of the 17 sit under 0.35. It stays because it is what proved render + ArcFace sees
#: identity at all (`calibrate --photos`); D101 retired real photos as the Tier T target and D46 gave
#: Tier T the floor below.
COSINE_FLOOR = 0.35
#: **Tier T's own likeness floor — 0.32** (D46, JR 2026-11-24: "It should take its own 0.32"). Tier T
#: scores a **generated** player's painted render against the **AI headshot** it was built from (D101),
#: not against a real man's photo, so the real-photo 0.35 does not carry over. On 28 AI-target pairs
#: the painted mean is 0.389 and the unpainted donor 0.126, and painting carries most of the identity;
#: **the Blender→in-game conversion is −11.4%**, so these are Blender numbers and the in-game floor is
#: still owed one measurement on the build that ships — this constant may be restated then. Used by
#: `check`/`check_cohort` and by `calibrate --cohort`; `calibrate --photos` keeps `COSINE_FLOOR`.
TIER_T_FLOOR = 0.32
DEFAULT_AUTHOR = "Mu"
DEFAULT_VERSION = "1.0"
BASE_MANIFEST_NAME = "manifest.json"
HEADSHOT_LANDMARKS_SUFFIX = ".landmarks.json"


# --- paths ----------------------------------------------------------------------------------------

def data_dir() -> Path:
    """`data/facescan` (git-ignored), or `MU_FACESCAN` when set."""
    return Path(os.environ.get("MU_FACESCAN") or ROOT / "data" / "facescan")


def cohort_work_dir(cohort_path: Path | str) -> Path:
    """`data/facescan/cohorts/<cohort stem>/`, where this cohort's PNGs, manifest and mod live."""
    return data_dir() / "cohorts" / Path(cohort_path).stem


def _resolve(value: Path | str | None, default: Path) -> Path:
    return Path(value) if value else default


def _looks_windows_path(value: str) -> bool:
    return len(value) >= 2 and ((value[1] == ":" and value[0].isalpha()) or value.startswith("\\\\"))


def _stable_path(path: Path) -> str:
    """Resolve POSIX paths without mangling Windows paths like `C:\\...` on WSL."""
    raw = str(path)
    return raw if _looks_windows_path(raw) else str(path.resolve())


def _git_commit() -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
    except OSError:
        return None
    sha = (proc.stdout or "").strip()
    return sha if proc.returncode == 0 and sha else None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _mod_file_name(stem: str) -> str:
    """`Mu_<CamelCase>.fbmod`, the name `tools.mod_builder.install` expects (plan Q4)."""
    from tools.mod_builder import mod_file_name  # noqa: PLC0415 - tiny, and keeps the import lazy

    return mod_file_name(stem)


# --- harness --------------------------------------------------------------------------------------

def _load_harness() -> tuple[Callable[[list[str]], dict], type | None]:
    """`(run, HarnessError)` from `tools.mod_builder.harness`, imported inside the call so the
    CLI imports offline and a test can monkeypatch `tools.mod_builder.harness.run`."""
    try:
        from tools.mod_builder import harness as harness_module  # noqa: PLC0415 - deliberately lazy
    except Exception as exc:  # ImportError, or a broken optional dependency of the wrapper
        raise FacescanHarnessMissing(
            f"MmcHarness is not available: cannot import tools.mod_builder.harness ({exc}). "
            "Build it with tools/mmc_harness/build.sh."
        ) from exc
    return harness_module.run, getattr(harness_module, "HarnessError", None)


def _is_harness_error(exc: BaseException, harness_error: type | None) -> bool:
    """A `HarnessError` by class, or by name when the caller injected a fake harness."""
    if harness_error is not None and isinstance(exc, harness_error):
        return True
    return type(exc).__name__ == "HarnessError"


def _harness_failure_message(exc: BaseException) -> str:
    return f"{exc} {getattr(exc, 'result', '') or ''}".lower()


def duplicate_face(
    project: Path | str,
    source_asset: str,
    new_name: str,
    *,
    harness: Callable[[list[str]], dict] | None = None,
) -> dict:
    """Duplicate one shipped head through the harness's `duplicate-face` (U1, plan §2.5).

    Returns the harness's JSON (validated by the caller through `_validate_duplicate`). When the
    harness answers that it does not know the command, this raises `FacescanHarnessMissing` with
    the U1 note: the build cannot continue, and the message says what is missing rather than
    looking like a bad player.
    """
    if harness is None:
        run, harness_error = _load_harness()
    else:
        run, harness_error = harness, None
    cmd = ["duplicate-face", str(project), str(source_asset), str(new_name)]
    try:
        result = run(cmd)
    except Exception as exc:
        if not _is_harness_error(exc, harness_error):
            raise
        text = _harness_failure_message(exc)
        if "unknown command" in text or "unrecognized command" in text or "not a command" in text:
            raise FacescanHarnessMissing(
                "MmcHarness cannot duplicate a face: U1 (\"duplicate-face\") is not built yet "
                f"({exc}). Build tools/mmc_harness with `bash tools/mmc_harness/build.sh` once U1 "
                "lands, or duplicate the faces from MMC Editor's window for this cohort."
            ) from exc
        if "mmcharness" in text and "not found" in text:
            raise FacescanHarnessMissing(f"MmcHarness is not available: {exc}") from exc
        raise FacescanError(f"duplicate-face {source_asset} -> {new_name} failed: {exc}") from exc
    return result


def _require_ok(result: Any, command: str) -> dict:
    if not isinstance(result, dict):
        raise FacescanError(f"{command} returned {type(result).__name__}, not a JSON object")
    if result.get("ok") is False:
        raise FacescanError(f"{command} reported failure: {result.get('error')}")
    return result


def _select_color_resource(resources: Sequence[Mapping[str, Any]], new_asset: str) -> str | None:
    """Pick `{new_asset}_color` (preferring Texture/TextureAsset), else a non-accessory `_color`."""
    exact_leaf = f"{new_asset.strip().lower()}_color"
    texture_types = {"Texture", "TextureAsset"}
    exact_non_tex: str | None = None
    fallback_tex: str | None = None
    fallback_non_tex: str | None = None
    for entry in resources:
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        leaf = name.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
        if not leaf.endswith("_color"):
            continue
        is_tex = str(entry.get("type") or "").strip() in texture_types
        if leaf == exact_leaf:
            if is_tex:
                return name
            if exact_non_tex is None:
                exact_non_tex = name
        elif not leaf.endswith(base_heads.ACCESSORY_COLOR_SUFFIXES):
            if is_tex and fallback_tex is None:
                fallback_tex = name
            elif not is_tex and fallback_non_tex is None:
                fallback_non_tex = name
    return exact_non_tex or fallback_tex or fallback_non_tex


def _extract_duplicate_meta(result: Mapping[str, Any]) -> dict[str, Any]:
    meta = {
        "brt_updated": result.get("brt_updated"),
        "sbd_updated": result.get("sbd_updated"),
        "sbd_note": result.get("sbd_note"),
        "references_rewritten": result.get("references_rewritten"),
    }
    if "pointers_rewritten" in result:
        meta["pointers_rewritten"] = result.get("pointers_rewritten")
    if "strings_rewritten" in result:
        meta["strings_rewritten"] = result.get("strings_rewritten")
    if "brt_head_added" in result:
        meta["brt_head_added"] = result.get("brt_head_added")
    if "brt_added_count" in result:
        meta["brt_added_count"] = result.get("brt_added_count")
    if "skipped_unwanted_count" in result:
        meta["skipped_unwanted_count"] = result.get("skipped_unwanted_count")
    return meta


def _validate_duplicate(result: Any, asset_name: str) -> dict:
    """Check U1's JSON contract: `{ok, source, new_asset, folder, resources, brt_updated, brt_head_added, sbd_updated, references_rewritten, pointers_rewritten}`.

    `new_asset` must be the requested name (case-insensitively: the folder is lowercased) and
    `folder` must end in it; the resource list must carry a `_color` texture, which is the res
    the painted PNG overwrites. Preserves `brt_updated`, `brt_head_added`, `brt_added_count`,
    `skipped_unwanted_count`, `sbd_updated`, `sbd_note`, `references_rewritten`,
    `pointers_rewritten`, and `strings_rewritten` and fails when any present resolution flag
    indicates an un-rewritten BRT (or missing head `ObjectBlueprint` in `playerhead_brt`),
    ShaderBlockDepot, reference graph, or external pointer graph (`pointers_rewritten` /
    `brt_head_added` missing/`None` rejects stale pre-fix harnesses; `pointers_rewritten <= 0`
    rejects string-only rewrites).
    """
    result = _require_ok(result, "duplicate-face")
    new_asset = result.get("new_asset")
    if not isinstance(new_asset, str) or not new_asset.strip():
        raise FacescanError(f"duplicate-face returned no new_asset for {asset_name!r}")
    if new_asset.strip().lower() != asset_name.lower():
        raise FacescanError(
            f"duplicate-face made {new_asset!r}, expected {asset_name!r}: "
            "the save's PLYR_ASSETNAME must equal the duplicated asset's name"
        )
    folder = result.get("folder")
    if not isinstance(folder, str) or not folder.strip():
        raise FacescanError(f"duplicate-face returned no folder for {new_asset}")
    folder_name = folder.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    if folder_name.lower() != asset_name.lower():
        raise FacescanError(
            f"duplicate-face put {new_asset} in folder {folder!r}, which is not {asset_name.lower()!r}"
        )
    raw_resources = result.get("resources")
    if not isinstance(raw_resources, list):
        raise FacescanError(f"duplicate-face returned no resources list for {new_asset}")
    resources = [
        {"type": entry.get("type"), "name": entry.get("name")}
        for entry in raw_resources
        if isinstance(entry, Mapping)
    ]
    colour = _select_color_resource(resources, new_asset)
    if not colour:
        names = ", ".join(str(entry.get("name")) for entry in resources) or "none"
        raise FacescanError(
            f"the duplicate {new_asset} carries no _color resource (resources: {names}); "
            "there is no texture to import the painted face over"
        )
    meta = _extract_duplicate_meta(result)
    if "brt_updated" in result and result["brt_updated"] is not True:
        raise FacescanError(
            f"duplicate-face for {new_asset} did not update playerhead_brt "
            f"(brt_updated={result.get('brt_updated')!r})"
        )
    if "brt_head_added" not in result or result["brt_head_added"] is None:
        raise FacescanError(
            f"duplicate-face for {new_asset} omitted brt_head_added "
            f"(brt_head_added={result.get('brt_head_added')!r}; "
            f"brt_updated={result.get('brt_updated')!r}); "
            "rebuild MmcHarness.exe (tools/mmc_harness/build.sh)"
        )
    if result["brt_head_added"] is not True:
        raise FacescanError(
            f"duplicate-face for {new_asset} did not add head ObjectBlueprint to playerhead_brt "
            f"(brt_head_added={result.get('brt_head_added')!r}; "
            f"brt_updated={result.get('brt_updated')!r})"
        )
    if "sbd_updated" in result and result["sbd_updated"] is not True:
        note = f": {result.get('sbd_note')}" if result.get("sbd_note") else ""
        raise FacescanError(
            f"duplicate-face for {new_asset} failed to update ShaderBlockDepot "
            f"(sbd_updated={result.get('sbd_updated')!r}{note})"
        )
    if "sbd_note" in result and result.get("sbd_note"):
        raise FacescanError(
            f"duplicate-face for {new_asset} reported ShaderBlockDepot note: {result.get('sbd_note')}"
        )
    if "references_rewritten" in result and result["references_rewritten"] is not None:
        try:
            rewritten = int(result["references_rewritten"])
        except (TypeError, ValueError) as exc:
            raise FacescanError(
                f"duplicate-face for {new_asset} returned non-numeric references_rewritten="
                f"{result.get('references_rewritten')!r}"
            ) from exc
        if rewritten <= 0:
            raise FacescanError(
                f"duplicate-face for {new_asset} rewrote 0 references (references_rewritten={rewritten}); "
                "duplicated blueprint/BRT still points at donor"
            )
    if "pointers_rewritten" not in result or result["pointers_rewritten"] is None:
        raise FacescanError(
            f"duplicate-face for {new_asset} omitted pointers_rewritten "
            f"(pointers_rewritten={result.get('pointers_rewritten')!r}; "
            f"references_rewritten={result.get('references_rewritten')!r}); "
            "rebuild MmcHarness.exe (tools/mmc_harness/build.sh)"
        )
    if isinstance(result["pointers_rewritten"], bool):
        raise FacescanError(
            f"duplicate-face for {new_asset} returned non-numeric pointers_rewritten="
            f"{result.get('pointers_rewritten')!r}"
        )
    if not isinstance(result["pointers_rewritten"], int):
        raise FacescanError(
            f"duplicate-face for {new_asset} returned non-numeric pointers_rewritten="
            f"{result.get('pointers_rewritten')!r}"
        )
    pointers = result["pointers_rewritten"]
    if pointers <= 0:
        raise FacescanError(
            f"duplicate-face for {new_asset} rewrote 0 external pointers "
            f"(pointers_rewritten={pointers}; references_rewritten={result.get('references_rewritten')!r}); "
            "duplicated blueprint/ObjectBlueprint.Object.Mesh still points at donor"
        )
    return {
        "new_asset": new_asset,
        "folder": folder,
        "resources": resources,
        "color_resource": colour,
        "duplicate": meta,
        **meta,
    }


# --- library & match ------------------------------------------------------------------------------

def library_heads(
    *,
    limit: int | None = None,
    refresh: bool = False,
    out_dir: Path | str | None = None,
    patterns: Sequence[str] | None = None,
    harness: Callable[[list[str]], dict] | None = None,
    roster_path: Path | str | None = None,
    spread: bool = False,
    per_tone: int | None = None,
    meshes: bool = False,
) -> dict:
    """Build or refresh the base-head library index and return a CLI summary."""
    target = _resolve(out_dir, data_dir() / "base_heads")
    search = tuple(str(p) for p in patterns) if patterns else base_heads.DEFAULT_PATTERNS
    result = base_heads.build_library(
        target,
        limit=limit,
        refresh=refresh,
        harness=harness,
        patterns=search,
        roster_path=roster_path,
        spread=spread,
        per_tone=per_tone,
        meshes=meshes,
    )
    return {"command": "library", "ok": True, **result}


def views_library(
    *,
    library: Path | str | None = None,
    limit: int | None = None,
    refresh: bool = False,
    assets: Sequence[str] | None = None,
    prepare: Callable[..., dict] | None = None,
) -> dict:
    """Render every library head's front views (`project.prepare_head`): offline, Blender only.

    A head with no `mesh.fbx` is skipped with that reason; a failed render is a row, never fatal.
    """
    root = _resolve(library, data_dir() / "base_heads")
    index = base_heads.load_index(root)
    if prepare is None:
        from headshots.facescan.project import prepare_head as prepare  # noqa: PLC0415 - cv2/Blender
    wanted = {a.lower() for a in assets} if assets else None
    rows = [row for row in index.get("heads") or [] if isinstance(row, dict)
            and (wanted is None or str(row.get("asset", "")).lower() in wanted)]
    if limit is not None:
        rows = rows[: max(0, int(limit))]
    results = []
    for row in rows:
        texture = base_heads.color_path(index, row)
        mesh = texture.parent / "mesh.fbx"
        if not mesh.is_file():
            results.append({"asset": row.get("asset"), "ok": False, "error": "no mesh.fbx (library --meshes)"})
            continue
        outcome = prepare(texture.parent, mesh, texture, refresh=refresh)
        results.append({"asset": row.get("asset"), "ok": bool(outcome.get("ok")), "error": outcome.get("error"),
                        "rendered": outcome.get("rendered")})
    return {
        "command": "views", "ok": True, "library": str(root), "count": len(results),
        "ready": sum(1 for r in results if r["ok"]), "failed": [r for r in results if not r["ok"]],
    }


def calibrate_cohort(
    cohort_path: Path | str,
    *,
    preview_dir: Path | str | None = None,
    out: Path | str | None = None,
    embed: Callable[[Path], Any] | None = None,
) -> dict:
    """The AI-target calibration (D101): each player's painted front render vs his own AI headshot
    (genuine) and every other player's headshot in the cohort (impostor).

    Renders come from `preview` (`<preview_dir>/<asset_name>/front.png`); the headshots are the
    cohort's. This is what a built head scores against the face it was built from, and what the Tier T
    floor is derived from now that the target is the AI face, not a real man (D101).
    """
    from headshots.facescan import calibrate as calibrate_lib  # noqa: PLC0415 - numpy/insightface
    from headshots.facescan import match as match_lib  # noqa: PLC0415

    cohort = cohort_lib.load_cohort(cohort_path)
    work = cohort_work_dir(cohort_path)
    renders = _resolve(preview_dir, work / "preview")
    rows = [{
        "asset": cohort_lib.player_asset_name(player),
        "render": renders / cohort_lib.player_asset_name(player) / "front.png",
        "photo": Path(str(player.get("headshot") or "")),
    } for player in cohort["players"]]
    out_path = _resolve(out, work / "calibration.json")
    provenance = {
        "embedder": "buffalo_l" if embed is None else getattr(embed, "__name__", type(embed).__name__),
        "target_set": f"ai_headshots:{Path(cohort_path).stem}",
        "commit": _git_commit(),
    }
    try:
        result = calibrate_lib.calibrate(rows, embed or match_lib.insightface_embedder(), out_path,
                                         floor=TIER_T_FLOOR, provenance=provenance)
    except calibrate_lib.CalibrationError as exc:
        raise FacescanError(str(exc)) from exc
    summary = {key: value for key, value in result.items() if key != "per_head"}
    return {"command": "calibrate", "ok": True, "mode": "cohort", "out": str(out_path), **summary}


def calibrate_library(
    photos_map: Path | str,
    *,
    library: Path | str | None = None,
    out: Path | str | None = None,
    embed: Callable[[Path], Any] | None = None,
) -> dict:
    """The calibration control (`headshots.facescan.calibrate`) over the library's front renders.

    `photos_map` is JSON `{asset: photo path}` (relative paths resolve against its folder): real photos
    of the players who own those shipped heads. Each head needs `front.png` (`views`).
    """
    from headshots.facescan import calibrate as calibrate_lib  # noqa: PLC0415 - numpy/insightface
    from headshots.facescan import match as match_lib  # noqa: PLC0415

    map_path = Path(photos_map)
    try:
        mapping = json.loads(map_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FacescanError(f"cannot read the photo map {map_path}: {exc}") from exc
    root = _resolve(library, data_dir() / "base_heads")
    index = base_heads.load_index(root)
    by_asset = {str(row.get("asset", "")).lower(): row for row in index.get("heads") or [] if isinstance(row, dict)}
    rows, missing = [], []
    for asset, photo in sorted(mapping.items()):
        row = by_asset.get(str(asset).lower())
        if row is None:
            missing.append({"asset": asset, "error": "not in the library index"})
            continue
        photo_path = Path(photo) if Path(photo).is_absolute() else map_path.parent / photo
        rows.append({"asset": row["asset"], "render": base_heads.color_path(index, row).parent / "front.png",
                     "photo": photo_path})
    out_path = _resolve(out, data_dir() / "calibration" / "calibration.json")
    provenance = {
        "embedder": "buffalo_l" if embed is None else getattr(embed, "__name__", type(embed).__name__),
        "target_set": "real_photos",
        "commit": _git_commit(),
    }
    try:
        result = calibrate_lib.calibrate(rows, embed or match_lib.insightface_embedder(), out_path,
                                         floor=COSINE_FLOOR, provenance=provenance)  # the real-photo anchor, not Tier T's (D46)
    except calibrate_lib.CalibrationError as exc:
        raise FacescanError(str(exc)) from exc
    summary = {key: value for key, value in result.items() if key != "per_head"}
    return {"command": "calibrate", "ok": True, "out": str(out_path), "missing": missing, **summary}


def _is_duplicable_head(asset: str | None) -> bool:
    """True when `asset` matches `MmcHarness duplicate-face`'s `LastFirst_<digits>` requirement."""
    return bool(re.match(r"^[A-Za-z]+_[0-9]+$", asset or ""))


def match_cohort(
    cohort_path: Path | str,
    *,
    library: Path | str | None = None,
    out: Path | str | None = None,
    no_embed: bool = False,
    allow_generic: bool = False,
    embed: Callable[[Path], Any] | None = None,
    roster_path: Path | str | None = None,
) -> dict:
    """Choose base heads for a cohort via `plan_matches` and write the updated cohort JSON.

    A generated (`gen_*`) base is a **fallback, and it is recorded** (D33 Q4/F6, option (b)): the
    matcher runs on duplicable `LastFirst_<digits>` heads whenever the library has any, and when it
    has none the generated heads are used with `gen_fallback` on each affected player's `match` and
    in this summary. `--allow-generic` chooses them on purpose and is recorded too. Nothing refuses.
    """
    from headshots.facescan import match as match_lib  # noqa: PLC0415 - keeps CLI startup light

    cohort_file = Path(cohort_path)
    cohort = cohort_lib.load_cohort(cohort_file)
    raw_cohort = json.loads(cohort_file.read_text(encoding="utf-8"))

    library_dir = _resolve(library, data_dir() / "base_heads")
    warnings: list[str] = []
    index = base_heads.load_index(library_dir)
    index, n_filled = base_heads.apply_roster_tones(index, roster_path, warnings=warnings)
    unowned = base_heads.unowned_tone_assets(index)
    match_index = index
    gen_fallback_reason: str | None = None
    if allow_generic:
        gen_fallback_reason = (
            "--allow-generic: generated (gen_*) bases are allowed for this run"
        )
    else:
        duplicable = [
            r for r in index.get("heads", [])
            if isinstance(r, Mapping) and _is_duplicable_head(r.get("asset"))
        ]
        if duplicable:
            match_index = {**index, "heads": duplicable}
        else:
            gen_fallback_reason = (
                f"no duplicable LastFirst_<digits> head in the library "
                f"({base_heads.count(index)} heads, all generic); generated (gen_*) bases used"
            )
    embed_fn = None if no_embed else embed
    if embed_fn is None and not no_embed:
        try:
            embed_fn = match_lib.insightface_embedder()
        except Exception as exc:  # optional heavy stack or missing model cache
            warnings.append(
                f"insightface embedder unavailable ({exc}); matching by tone + hair, with shape-only "
                f"likeness when landmarks exist (no render likeness, recorded as no_embedder)"
            )
            embed_fn = None

    def picker(player: dict, headshot: Path, lib_index: Any) -> dict:
        return match_lib.choose_base(player, headshot, lib_index, embed=embed_fn)

    planned = cohort_lib.plan_matches(cohort, match_index, choose=picker)

    # A face whose base is a generated head is marked on the player, so `check` records it in
    # qa.csv as `gen_fallback` with the reason (D33 Q4b) — a reviewed pick or an old plan included.
    gen_fallback_players: list[dict] = []
    for player in planned["players"]:
        base = player.get("base_asset")
        if not base or _is_duplicable_head(base):
            continue
        match = dict(player.get("match") or {})
        match["gen_fallback"] = gen_fallback_reason or (
            f"base {base} is a generated (gen_*) head, not a duplicable LastFirst_<digits> head"
        )
        player["match"] = match
        gen_fallback_players.append({"name": player.get("name"), "base_asset": base})
    if gen_fallback_players and gen_fallback_reason:
        print(f"WARNING: {gen_fallback_reason}", file=sys.stderr)

    target = Path(out) if out else cohort_file
    relocated = target.resolve().parent != cohort_file.resolve().parent
    for raw_player, planned_player in zip(raw_cohort["players"], planned["players"]):
        raw_player["base_asset"] = planned_player["base_asset"]
        raw_player["asset_name"] = planned_player["asset_name"]
        if "match" in planned_player:
            raw_player["match"] = planned_player["match"]
        if relocated and raw_player.get("headshot"):
            raw_hs = Path(str(raw_player["headshot"]))
            if not raw_hs.is_absolute() and not (target.parent / raw_hs).exists():
                raw_player["headshot"] = planned_player["headshot"]

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(raw_cohort, indent=2) + "\n", encoding="utf-8")

    return {
        "command": "match",
        "ok": True,
        "cohort": str(cohort_file),
        "out": str(target),
        "save": cohort["save"],
        "library": str(library_dir),
        "embed": embed_fn is not None,
        "roster_tones": n_filled,
        "unowned_tones": unowned,
        "gen_fallback": {
            "count": len(gen_fallback_players),
            "reason": gen_fallback_reason,
            "players": gen_fallback_players,
        },
        "count": len(planned["players"]),
        "matched": len(planned["players"]),
        "warnings": warnings,
        # M-2542 F1: a chosen head that was never measured is named here with its reason, so the
        # match report says which faces still have no judged likeness instead of a silent null.
        "likeness_unknown": [
            {
                "name": player.get("name"),
                "base_asset": player.get("base_asset"),
                "reason": (player.get("match") or {}).get("likeness_reason"),
            }
            for player in planned["players"]
            if (player.get("match") or {}).get("likeness") is None
            and (player.get("match") or {}).get("likeness_reason")
        ],
        "players": [
            {
                "player_id": player.get("player_id"),
                "name": player.get("name"),
                "asset_name": player.get("asset_name"),
                "base_asset": player.get("base_asset"),
                "score": (player.get("match") or {}).get("score"),
                "likeness": (player.get("match") or {}).get("likeness"),
                "likeness_reason": (player.get("match") or {}).get("likeness_reason"),
            }
            for player in planned["players"]
        ],
    }


# --- paint ----------------------------------------------------------------------------------------

def _paint_result(player: Mapping[str, Any], asset: str, png: Path | None, ok: bool, error: str | None,
                  *, sha: str | None = None) -> dict:
    return {
        "player_id": player.get("player_id"),
        "asset_name": asset,
        "base_asset": player.get("base_asset"),
        "color_png": str(png.resolve()) if png is not None and png.is_file() else None,
        "png_sha256": sha,
        "mod": None,
        "resources": None,
        "ok": ok,
        "error": error,
    }


def paint_cohort(
    cohort_path: Path | str,
    *,
    out_dir: Path | str | None = None,
    library: Path | str | None = None,
    manifest_path: Path | str | None = None,
    limit: int | None = None,
    out_size: int = 2048,
    paint: Callable[..., dict] | None = None,
    painter: str = "project",
) -> dict:
    """Paint one PNG per player with a `base_asset`; record failures and keep going.

    `painter="project"` (the default since M-2466) projects the headshot through the base head's
    front views (`project.project_paint`, at the texture's own size; the head needs `views`);
    `painter="uv"` is the older UV-sheet warp (`compose.paint`, `out_size`, base `landmarks.json`).

    The base texture and its `landmarks.json` come from the library index; the headshot's
    landmarks are read from `<headshot stem>.landmarks.json` beside it (the painter runs no
    detector). A player with no base, a missing base texture, a missing headshot or a missing
    landmark file is a failed row with the reason, and the other players still paint. Any stale
    PNG at that player's output path is removed first, so a failed repaint cannot be built from
    the previous run's texture.
    """
    cohort = cohort_lib.load_cohort(cohort_path)
    work = cohort_work_dir(cohort_path)
    out_dir = _resolve(out_dir, work / "painted")
    manifest_path = _resolve(manifest_path, work / BASE_MANIFEST_NAME)
    library = _resolve(library, data_dir() / "base_heads")
    index = base_heads.load_index(library)
    rows = {str(row.get("asset")): row for row in index.get("heads") or [] if isinstance(row, dict)}

    if painter not in ("project", "uv"):
        raise FacescanError(f"unknown painter {painter!r}: choose project or uv")
    if paint is None and painter == "uv":
        from headshots.facescan.compose import paint as compose_paint  # noqa: PLC0415 - cv2 is heavy

        paint = compose_paint
    elif paint is None:
        from headshots.facescan.project import project_paint  # noqa: PLC0415 - cv2 is heavy

        paint = project_paint

    players = cohort["players"][: max(0, int(limit))] if limit is not None else cohort["players"]
    results: list[dict] = []
    summary_rows: list[dict] = []
    for player in players:
        asset = cohort_lib.player_asset_name(player)
        out_png = out_dir / f"{asset}.png"
        warnings: list[str] = []
        try:
            base = player.get("base_asset")
            if not base:
                raise FacescanError("no base_asset: run the match step (plan_matches) first")
            base_row = rows.get(str(base))
            if base_row is None:
                raise FacescanError(f"base {base!r} is not in the library index at {library / 'index.json'}")
            base_png = base_heads.color_path(index, base_row)
            if not base_png.is_file():
                raise FacescanError(f"base texture missing: {base_png}")
            base_landmarks = base_png.with_name("landmarks.json")
            if painter == "uv" and not base_landmarks.is_file():
                raise FacescanError(
                    f"no base landmarks at {base_landmarks}; run canonical_landmarks on the library first"
                )
            headshot = Path(str(player.get("headshot") or ""))
            if not headshot.is_file():
                raise FacescanError(f"headshot not found: {headshot}")
            src_landmarks = headshot.with_name(headshot.stem + HEADSHOT_LANDMARKS_SUFFIX)
            if not src_landmarks.is_file():
                raise FacescanError(
                    f"no headshot landmarks at {src_landmarks}; detect the face landmarks beside the "
                    "headshot first (the painter runs no detector)"
                )
            if painter == "project":
                painted = paint(base_png, headshot, src_landmarks, base_png.parent, out_png)
            else:
                painted = paint(
                    base_png,
                    headshot,
                    base_landmarks,
                    out_png,
                    src_landmarks=src_landmarks,
                    out_size=int(out_size),
                )
            if not out_png.is_file():
                raise FacescanError(f"paint reported success but wrote no {out_png}")
            warnings = list((painted or {}).get("warnings") or [])
            results.append(_paint_result(player, asset, out_png, True, None, sha=_sha256(out_png)))
        except Exception as exc:  # a failed player is recorded, never fatal (plan §2.6)
            if out_png.is_file():
                out_png.unlink()
            results.append(_paint_result(player, asset, None, False, str(exc)))
        summary_rows.append({
            "player_id": player.get("player_id"),
            "name": player.get("name"),
            "asset_name": asset,
            "ok": results[-1]["ok"],
            "error": results[-1]["error"],
            "warnings": warnings,
        })

    previous = manifest_lib.read_manifest(manifest_path) if manifest_path.is_file() else None
    merged = manifest_lib.merge_results(previous["results"] if previous else [], results)
    manifest = manifest_lib.write_manifest(manifest_path, cohort, merged)

    return {
        "command": "paint",
        "ok": manifest["failed"] == 0,
        "cohort": str(cohort_path),
        "save": cohort["save"],
        "out_dir": str(out_dir),
        "manifest": str(manifest_path),
        "count": len(results),
        "painted": sum(1 for row in results if row["ok"]),
        "failed": sum(1 for row in results if not row["ok"]),
        "manifest_count": manifest["count"],
        "manifest_failed": manifest["failed"],
        "players": summary_rows,
    }


# --- build ----------------------------------------------------------------------------------------

def _build_row(player: Mapping[str, Any], asset: str, base: str | None, png: Path,
               png_sha: str | None) -> dict:
    return {
        "player_id": player.get("player_id"),
        "asset_name": asset,
        "base_asset": base,
        "color_png": _stable_path(png) if png.is_file() else str(png),
        "png_sha256": png_sha,
        "mod": None,
        "resources": None,
        "duplicate": None,
        "ok": False,
        "error": None,
    }


def build_cohort(
    cohort_path: Path | str,
    *,
    dry_run: bool = False,
    project: Path | str | None = None,
    mod: Path | str | None = None,
    title: str | None = None,
    author: str = DEFAULT_AUTHOR,
    version: str = DEFAULT_VERSION,
    painted_dir: Path | str | None = None,
    manifest_path: Path | str | None = None,
    harness: Callable[[list[str]], dict] | None = None,
) -> dict:
    """Duplicate, import and export one cohort's faces (PC-side; `--dry-run` is offline).

    One `.fbproject` for the cohort: per player `duplicate-face` -> contract check ->
    `import-texture` over the duplicate's `_color` res, then one `export-mod` at the end. A
    player with no base or no painted texture, or whose duplicate/import fails, is a failed
    manifest row and the run continues. A harness that does not know `duplicate-face` stops the
    run (`FacescanHarnessMissing`: U1 is not built). Because `duplicate-face` saves the
    duplicated entries into `<project>` before `_validate_duplicate` runs, a failed gate leaves
    that destination folder in the project; any retry must use a fresh `.fbproject` path rather
    than reusing the failed one. The manifest is written after the loop, so even a failed export
    is recorded.
    """
    cohort = cohort_lib.load_cohort(cohort_path)
    work = cohort_work_dir(cohort_path)
    painted_dir = _resolve(painted_dir, work / "painted")
    manifest_path = _resolve(manifest_path, work / BASE_MANIFEST_NAME)
    project = _resolve(project, work / f"{Path(cohort_path).stem}.fbproject")
    mod_path = _resolve(mod, work / _mod_file_name(Path(cohort_path).stem))
    title = title or f"Mu Cyberfaces {Path(cohort_path).stem}"

    previous = manifest_lib.read_manifest(manifest_path) if manifest_path.is_file() else None
    prior = {row["player_id"]: row for row in (previous or {}).get("results", [])}

    run = None
    if not dry_run:
        run = harness or _load_harness()[0]

    results: list[dict] = []
    plan: list[dict] = []
    for player in cohort["players"]:
        player_id = player.get("player_id")
        earlier = prior.get(player_id) or {}
        asset = cohort_lib.player_asset_name(player)
        base = player.get("base_asset") or earlier.get("base_asset")
        png = Path(str(earlier["color_png"])) if earlier.get("color_png") else painted_dir / f"{asset}.png"
        if not png.is_file():  # a moved work dir: fall back to this cohort's painted folder
            png = painted_dir / f"{asset}.png"
        row = _build_row(player, asset, base, png, earlier.get("png_sha256"))
        step = {
            "player_id": player_id,
            "name": player.get("name"),
            "asset_name": asset,
            "base_asset": base,
            "color_png": row["color_png"],
            "ok": False,
            "error": None,
            "commands": [],
        }

        error = None
        if not base:
            error = "no base_asset: run the match step (plan_matches) first"
        elif not png.is_file():
            error = f"no painted texture at {png}: run paint first"
        if error:
            row["error"] = error
            step["error"] = error
            results.append(row)
            plan.append(step)
            continue
        row["color_png"] = _stable_path(png)
        row["png_sha256"] = _sha256(png)

        step["commands"] = [
            ["duplicate-face", str(project), str(base), asset],
            ["import-texture", str(project), "<duplicate's _color resource>", str(png)],
        ]
        try:
            if dry_run:
                step["ok"] = True
                plan.append(step)
                continue
            duplicate = duplicate_face(project, base, asset, harness=run)
            if isinstance(duplicate, Mapping):
                dup_meta = _extract_duplicate_meta(duplicate)
                row["duplicate"] = dup_meta
                step["duplicate"] = dup_meta
            contract = _validate_duplicate(duplicate, asset)
            row["resources"] = contract["resources"]
            row["duplicate"] = contract["duplicate"]
            step["duplicate"] = contract["duplicate"]
            step["commands"][1][2] = contract["color_resource"]
            _require_ok(run(["import-texture", str(project), contract["color_resource"], str(png)]),
                        "import-texture")
            row["ok"] = True
            step["ok"] = True
        except FacescanHarnessMissing:
            raise
        except Exception as exc:  # one bad player is reported and skipped (plan §2.6)
            row["ok"] = False
            row["error"] = str(exc)
            step["error"] = str(exc)
        results.append(row)
        plan.append(step)

    built = [row for row in results if row["ok"]]
    export_error = None
    exported = False
    if not dry_run and built:
        try:
            _require_ok(run(["export-mod", str(project), str(mod_path), "--title", title,
                             "--author", author, "--version", version]), "export-mod")
            exported = True
            mod_display = _stable_path(mod_path)
            for row in built:
                row["mod"] = mod_display
        except Exception as exc:
            export_error = str(exc)
            for row in built:
                row["ok"] = False
                row["mod"] = None
                row["error"] = f"export-mod failed: {exc}"
    elif not dry_run and not built:
        export_error = "nothing was imported, so no mod was exported"

    manifest = None
    if not dry_run:
        merged = manifest_lib.merge_results(previous["results"] if previous else [], results)
        manifest = manifest_lib.write_manifest(manifest_path, cohort, merged)

    plan.append({
        "player_id": None,
        "name": None,
        "ok": bool(dry_run or exported),
        "error": export_error,
        "commands": [["export-mod", str(project), str(mod_path), "--title", title,
                      "--author", author, "--version", version]],
    })
    if dry_run:
        planned = [step for step in plan if step.get("player_id") is not None]
        count = len(planned)
        built_count = sum(1 for step in planned if step["ok"])
        failed_count = count - built_count
    else:
        count = len(results)
        built_count = sum(1 for row in results if row["ok"])
        failed_count = sum(1 for row in results if not row["ok"])
    return {
        "command": "build",
        "ok": export_error is None and (failed_count == 0),
        "dry_run": bool(dry_run),
        "cohort": str(cohort_path),
        "save": cohort["save"],
        "project": str(project),
        "mod": _stable_path(mod_path) if exported else None,
        "mod_target": str(mod_path),
        "title": title,
        "author": author,
        "version": version,
        "manifest": None if dry_run else str(manifest_path),
        "count": count,
        "built": built_count,
        "failed": failed_count,
        "export_error": export_error,
        "players": plan,
    }


def print_plan(summary: Mapping[str, Any]) -> None:
    """The human-readable plan `build --dry-run` prints before its JSON summary."""
    print(f"facescan build: {summary['count']} players from {Path(summary['cohort']).name} "
          f"(save {summary['save']})")
    print(f"  project: {summary['project']}")
    print(f"  mod:     {summary.get('mod_target') or summary.get('mod') or 'not exported'}")
    print(f"  title:   {summary['title']!r} by {summary['author']}, version {summary['version']}")
    index = 0
    for step in summary["players"]:
        if step.get("player_id") is None:
            for command in step.get("commands") or []:
                print("    harness: " + " ".join(str(part) for part in command))
            continue
        index += 1
        label = f"[{index}] {step.get('name')} ({step['player_id']}) -> {step['asset_name']}"
        if step.get("base_asset"):
            label += f" on base {step['base_asset']}"
        if step.get("error"):
            print(f"{label}\n    skipped: {step['error']}")
            continue
        print(label)
        for command in step.get("commands") or []:
            print("    harness: " + " ".join(str(part) for part in command))


# --- save -----------------------------------------------------------------------------------------

def _edits_for(cohort: Mapping[str, Any], prior: Mapping[Any, Mapping[str, Any]]) -> tuple[list[dict], list[dict]]:
    """One `{"pgid", "set": {"PLYR_ASSETNAME": …}}` per built player, plus the skipped ones."""
    entries: list[dict] = []
    skipped: list[dict] = []
    for player in cohort["players"]:
        player_id = player.get("player_id")
        earlier = prior.get(player_id) or {}
        if "ok" in earlier and not earlier.get("ok"):
            skipped.append({
                "player_id": player_id,
                "name": player.get("name"),
                "reason": f"build failed: {earlier.get('error') or 'unknown error'}",
            })
            continue
        asset = cohort_lib.player_asset_name(player)
        entries.append({"pgid": cohort_lib.player_pgid(player), "set": {"PLYR_ASSETNAME": asset}})
    return entries, skipped


def save_cohort(
    cohort_path: Path | str,
    *,
    saves_dir: Path | str,
    save: str,
    out: str | None = None,
    edits_path: Path | str | None = None,
    manifest_path: Path | str | None = None,
    dry_run: bool = False,
    overwrite_out: bool = False,
    node: str = "node",
    writer: Path | str = SAVE_WRITER,
) -> dict:
    """Write `PLYR_ASSETNAME` per player into a `CAREER-TUNE-*` save through the save writer.

    The edits file is `{"players": [{"pgid", "set": {"PLYR_ASSETNAME": …}}]}` — exactly one set
    per player, the shape `pipeline/save_reader/save_writer.mjs` consumes. The input save is
    never written: the writer copies it to `--out` (default `<save>-FACES`, which also has to be
    a `CAREER-TUNE-*` name). `--dry-run` writes only the edits JSON. Players whose manifest row
    failed are skipped and reported, so the save never points at a face that was not built.
    """
    cohort = cohort_lib.load_cohort(cohort_path)
    save_name = cohort_lib.ensure_save_is_tuning(save)
    out_name = cohort_lib.ensure_save_is_tuning(out or f"{save_name}-FACES")
    if out_name == save_name:
        raise FacescanError("--out must differ from --save: the save writer never writes its input")
    saves = Path(saves_dir)
    source = saves / save_name
    if not source.exists():
        raise FacescanError(f"save not found: {source}")
    out_path = saves / out_name
    if out_path.exists() and not overwrite_out:
        raise FacescanError(f"{out_path} already exists; pass --overwrite-out to replace it")

    work = cohort_work_dir(cohort_path)
    edits_path = _resolve(edits_path, work / "save_edits.json")
    manifest_path = _resolve(manifest_path, work / BASE_MANIFEST_NAME)
    prior: dict[Any, Mapping[str, Any]] = {}
    if manifest_path.is_file():
        prior = {row["player_id"]: row for row in manifest_lib.read_manifest(manifest_path)["results"]}

    entries, skipped = _edits_for(cohort, prior)
    if not entries:
        reasons = "; ".join(f"{item['name']}: {item['reason']}" for item in skipped) or "no players"
        raise FacescanError(f"no player has a built asset to point at ({reasons})")
    edits_path.parent.mkdir(parents=True, exist_ok=True)
    edits_path.write_text(json.dumps({"players": entries}, indent=2) + "\n", encoding="utf-8")

    summary = {
        "command": "save",
        "ok": True,
        "dry_run": bool(dry_run),
        "cohort": str(cohort_path),
        "save": save_name,
        "out": None if dry_run else str(out_path),
        "edits": str(edits_path),
        "players": len(entries),
        "skipped": skipped,
        "applied": False,
    }
    if dry_run:
        return summary

    argv = [node, str(writer), str(source), str(edits_path), "--out", str(out_path)]
    if overwrite_out:
        argv.append("--overwrite-out")
    try:
        proc = subprocess.run(argv, capture_output=True, text=True)
    except OSError as exc:
        raise FacescanError(f"could not run {node}: {exc}") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise FacescanError(f"save_writer failed (exit {proc.returncode}): {tail}")
    summary["applied"] = True
    summary["writer_output"] = (proc.stdout or "").strip()[-2000:]
    # The written file is a CAREER-TUNE-* clone, so the pilot's sha guard follows it (JR D36,
    # M-2160 F1): the next pilot job on it reads `unchanged` instead of refusing this write. A
    # registry that cannot be read is reported, never a reason to fail a write that happened.
    try:
        from tools.madden_pilot import jobs as pilot_jobs
        sha = pilot_jobs.record_save_sha(out_name, out_path, status="ok", job="facescan-save")
    except Exception as e:          # noqa: BLE001 - the save is written; the record is not
        summary["save_sha_error"] = str(e)
    else:
        if sha:
            summary["save_sha256"] = sha
    return summary


# --- check ----------------------------------------------------------------------------------------

QA_COLUMNS = (
    "player_id", "name", "asset_name", "base_asset", "base_tone", "base_source", "match_score",
    "likeness", "likeness_reason",
    "headshot", "screenshot", "crop_box", "cosine", "score_kind", "status", "failed", "note",
)
#: `base_source` values: a duplicable shipped head, or a generated one (D33 Q4/F6, option (b)).
BASE_SOURCE_MATCHED = "matched"
BASE_SOURCE_GEN_FALLBACK = "gen_fallback"


def _read_qa_rows(path: Path) -> dict[str, dict]:
    """`qa.csv` rows keyed by player id and by name, with a lowercase `cosine` if present."""
    rows: dict[str, dict] = {}
    try:
        with open(path, newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            for raw in reader:
                row = {str(key).strip().lower(): value for key, value in raw.items() if key}
                keys = []
                for key in ("player_id", "pgid", "id"):
                    if row.get(key):
                        keys.append(str(row[key]).strip())
                        break
                if row.get("player") or row.get("name"):
                    keys.append(str(row.get("player") or row.get("name")).strip().lower())
                for key in keys:
                    rows.setdefault(key, row)
    except OSError:
        return {}
    return rows


SCREENSHOT_EXTS = (".png", ".jpg", ".webp")


def _arcface_cosine(headshot: Path, screenshot: Path) -> float | None:
    """Lazy InsightFace `buffalo_l` ArcFace cosine between `headshot` and `screenshot`."""
    from headshots.facescan import match as match_lib  # noqa: PLC0415 - heavy optional stack

    return match_lib.arcface_cosine(headshot, screenshot)


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _find_screenshot(
    player: Mapping[str, Any],
    asset: str,
    in_game: Path | None,
    cohort_dir: Path,
) -> str:
    """Locate an in-game screenshot from `player['screenshot']` or `in_game/<asset|id>.{png,jpg,webp}`."""
    if not in_game:
        return ""
    headshot_raw = str(player.get("headshot") or "").strip()
    headshot_path = Path(headshot_raw) if headshot_raw else None
    explicit = player.get("screenshot")
    if isinstance(explicit, str) and explicit.strip():
        raw = Path(explicit.strip())
        candidates = [raw] if raw.is_absolute() else [in_game / raw, cohort_dir / raw]
        for candidate in candidates:
            if candidate.is_file() and (headshot_path is None or not _same_file(candidate, headshot_path)):
                return str(candidate)
    pgid = cohort_lib.player_pgid(player)
    player_id = player.get("player_id")
    stems: list[str] = []
    for stem in (asset, str(pgid), str(player_id)):
        if stem and stem not in stems:
            stems.append(stem)
    for stem in stems:
        for ext in SCREENSHOT_EXTS:
            candidate = in_game / f"{stem}{ext}"
            if candidate.is_file() and (headshot_path is None or not _same_file(candidate, headshot_path)):
                return str(candidate)
    return ""


def check_cohort(
    cohort_path: Path | str,
    *,
    in_game: Path | str | None = None,
    qa_path: Path | str | None = None,
    manifest_path: Path | str | None = None,
    out: Path | str | None = None,
    library: Path | str | None = None,
    roster_path: Path | str | None = None,
    threshold: float = TIER_T_FLOOR,
    scorer: Callable[[Path, Path], float | None] | None = None,
) -> dict:
    """Score the pilot's screenshots into `qa.csv` and list who is still owed one.

    `threshold` is the Tier T likeness floor, `TIER_T_FLOOR` = 0.32 (D46); 0.35 was calibrated on
    real-photo scans and does not carry over to Tier T's AI targets (D101). A player is `OK` when an
    in-game screenshot exists and a `qa.csv` or live-scored ArcFace cosine is at or above `threshold`,
    `FAILED` when the cosine collapsed (or his build failed),
    and `OWED` when the screenshot or the cosine is still missing (including when no face is
    detected). With no `--in-game` directory every player is `OWED` with an empty screenshot
    cell: that CSV *is* the list of screenshots still owed. The `failed` column is `yes` only
    for a measured failure, so "not checked yet" never reads as "looked bad".

    A live score is a **head-to-headshot** cosine: the capture is the whole 1080p screen, so
    `headshots.facescan.ingame.head_crop` crops the head out of the `APPEARANCE -> HEAD` page
    first and a frame that is not one (a menu, a list, a modal) is `OWED` with the refusal in
    `note` — never scored. `crop_box` records the box in the frame's pixels, the `screenshot`
    column the source frame, and `score_kind` what the number is (`head_to_headshot`, `qa_csv`
    for a supplied row, `no_score`). The crops are kept beside the CSV in `crops/`.

    Three columns are the D33 record, filled from the cohort and the base-head library: `base_tone`
    is the base's skin-tone digit, left **empty** when no roster player owns the head and the tone is
    therefore unknown (Q1a: it is flagged, never inferred); `base_source` is `gen_fallback` for a
    generated base with the reason in `note` (Q4b); `match_score` is the matcher's recorded composite
    (Q2c: identity is a tie-break, the score is kept for measurement).

    Two more are the likeness record (M-2542 F1): `likeness` is the matcher's measured likeness and
    is **empty** when the base head could not be measured, with `likeness_reason` naming why
    (`no_face_detected`, `no_front_views`, `no_embedder`). A null is never silent: the reason is in
    the cell, in `note`, and in this command's `likeness_unknown` summary, so every face that was
    never judged can be named.
    """
    cohort = cohort_lib.load_cohort(cohort_path)
    cohort_dir = Path(cohort_path).parent
    work = cohort_work_dir(cohort_path)
    manifest_path = _resolve(manifest_path, work / BASE_MANIFEST_NAME)
    out = _resolve(out, work / "qa.csv")
    prior: dict[Any, Mapping[str, Any]] = {}
    if manifest_path.is_file():
        prior = {row["player_id"]: row for row in manifest_lib.read_manifest(manifest_path)["results"]}

    library_dir = _resolve(library, data_dir() / "base_heads")
    heads: dict[str, Mapping[str, Any]] = {}
    try:
        index = base_heads.load_index(library_dir)
        index, _ = base_heads.apply_roster_tones(index, roster_path)
        heads = {
            str(row.get("asset")).lower(): row
            for row in index.get("heads") or []
            if isinstance(row, Mapping)
        }
    except Exception as exc:  # no library yet: the tone columns stay empty, the run continues
        print(f"WARNING: no base-head index at {library_dir}: {exc}", file=sys.stderr)

    in_game = Path(in_game) if in_game else None
    qa_source = Path(qa_path) if qa_path else (in_game / "qa.csv" if in_game else None)
    qa_rows = _read_qa_rows(qa_source) if qa_source and qa_source.is_file() else {}

    rows: list[dict] = []
    for player in cohort["players"]:
        player_id = player.get("player_id")
        earlier = prior.get(player_id) or {}
        asset = cohort_lib.player_asset_name(player)
        base = player.get("base_asset") or earlier.get("base_asset") or ""
        screenshot = _find_screenshot(player, asset, in_game, cohort_dir)

        head = heads.get(str(base).lower()) if base else None
        base_tone = ""
        if head is not None and head.get("tone") not in (None, ""):
            try:
                base_tone = str(int(head["tone"]))
            except (TypeError, ValueError):
                base_tone = ""
        base_source = (
            BASE_SOURCE_GEN_FALLBACK
            if base and not _is_duplicable_head(base)
            else BASE_SOURCE_MATCHED
        )
        player_match = player.get("match") if isinstance(player.get("match"), Mapping) else {}
        match_score = ""
        try:
            if player_match.get("score") is not None:
                match_score = f"{float(player_match['score']):.4f}"
        except (TypeError, ValueError):
            match_score = ""
        # M-2542 F1: an unmeasured base head carries `likeness: null` **and** its reason, so the CSV
        # says which faces were never judged instead of leaving a silent blank.
        likeness = ""
        try:
            if player_match.get("likeness") is not None:
                likeness = f"{float(player_match['likeness']):.4f}"
        except (TypeError, ValueError):
            likeness = ""
        likeness_reason = str(player_match.get("likeness_reason") or "")

        cosine: float | None = None
        status = ""
        note = ""
        crop_box = ""
        score_kind = ingame.SCORE_NONE
        if "ok" in earlier and not earlier.get("ok"):
            status = "FAILED"
            note = f"build failed: {earlier.get('error') or 'unknown error'}"
        elif not screenshot:
            status = "OWED"
            note = "owed: no in-game screenshot"
        else:
            pgid = cohort_lib.player_pgid(player)
            qa = (
                qa_rows.get(str(player_id))
                or qa_rows.get(str(pgid))
                or qa_rows.get(str(player.get("name") or "").lower())
            )
            if qa is not None:
                raw_cosine = qa.get("cosine") or qa.get("arcface_cosine") or qa.get("score")
                try:
                    cosine = float(raw_cosine)
                except (TypeError, ValueError):
                    cosine = None
                if cosine is not None:
                    score_kind = ingame.SCORE_QA_CSV

            if cosine is None and in_game is not None:
                headshot_path = Path(str(player.get("headshot") or ""))
                screenshot_path = Path(screenshot)
                if headshot_path.is_file() and screenshot_path.is_file():
                    # The capture is the whole screen: crop the head before anything is scored, and
                    # refuse a frame that is not a head render. No score is better than a wrong one.
                    crop_path = out.parent / "crops" / f"{player_id or pgid}.png"
                    crop = ingame.head_crop(screenshot_path, out_png=crop_path)
                    if not crop.ok:
                        status = "OWED"
                        note = f"owed: no head crop — {crop.reason}"
                    else:
                        crop_box = crop.box_csv
                        score_fn = scorer or _arcface_cosine
                        try:
                            scored = score_fn(headshot_path, Path(crop.out or crop_path))
                        except (ImportError, ModuleNotFoundError) as exc:
                            if not locals().get("_warned_no_insightface"):
                                print(f"WARNING: insightface unavailable ({exc}); marking remaining rows OWED", file=sys.stderr)
                                _warned_no_insightface = True
                            status = "OWED"
                            score_kind = ingame.SCORE_NONE
                            note = "owed: insightface unavailable"
                        else:
                            if scored is not None:
                                cosine = float(scored)
                                score_kind = ingame.SCORE_HEAD_TO_HEADSHOT
                            else:
                                status = "OWED"
                                score_kind = ingame.SCORE_NONE
                                note = "owed: no face detected in the head crop"

            if cosine is not None:
                if cosine < float(threshold):
                    status = "FAILED"
                    note = f"cosine {cosine:.3f} below the {float(threshold):.2f} floor"
                else:
                    status = "OK"
                    note = f"cosine {cosine:.3f}"
            elif not status:
                status = "OWED"
                score_kind = ingame.SCORE_NONE
                note = "owed: no qa.csv row for this player" if qa is None else "owed: qa.csv row has no cosine"

        # The D33 flags, kept in the same row: a base with no roster tone is named, never guessed
        # (Q1a), and a generated base says so with its reason (Q4/F6b).
        notes = [note] if note else []
        if head is not None and not base_tone:
            notes.append(f"tone: base head {base} has no roster tone (null), unknown and not inferred")
        if base_source == BASE_SOURCE_GEN_FALLBACK:
            reason = player_match.get("gen_fallback") or (
                f"base {base} is a generated (gen_*) head, not a duplicable LastFirst_<digits> head"
            )
            notes.append(f"gen_fallback: {reason}")
        if likeness_reason and not likeness:
            notes.append(
                f"likeness: unknown ({likeness_reason}), the base head {base} was never judged"
            )
        note = "; ".join(notes)

        rows.append({
            "player_id": player_id,
            "name": player.get("name") or "",
            "asset_name": asset,
            "base_asset": base,
            "base_tone": base_tone,
            "base_source": base_source,
            "match_score": match_score,
            "likeness": likeness,
            "likeness_reason": likeness_reason,
            "headshot": player.get("headshot") or "",
            "screenshot": screenshot,
            "crop_box": crop_box,
            "cosine": "" if cosine is None else f"{cosine:.4f}",
            "score_kind": score_kind,
            "status": status,
            "failed": "yes" if status == "FAILED" else "no",
            "note": note,
        })

    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=QA_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    return {
        "command": "check",
        "ok": all(row["status"] == "OK" for row in rows),
        "cohort": str(cohort_path),
        "in_game": str(in_game) if in_game else None,
        "qa_source": str(qa_source) if qa_source else None,
        "csv": str(out),
        "library": str(library_dir),
        "count": len(rows),
        "passed": sum(1 for row in rows if row["status"] == "OK"),
        "failed": sum(1 for row in rows if row["status"] == "FAILED"),
        "owed": [row["name"] for row in rows if row["status"] == "OWED"],
        "gen_fallback": [
            row["name"] for row in rows if row["base_source"] == BASE_SOURCE_GEN_FALLBACK
        ],
        "tone_unknown": [row["name"] for row in rows if not row["base_tone"] and row["base_asset"]],
        # Faces whose base head was never measured (M-2542 F1): the likeness is null and the reason
        # names why, so a face with no judged likeness is listed rather than inferred from a blank.
        "likeness_unknown": [
            {"name": row["name"], "reason": row["likeness_reason"]}
            for row in rows
            if not row["likeness"] and row["likeness_reason"]
        ],
        "no_score": [row["name"] for row in rows if row["score_kind"] == ingame.SCORE_NONE],
        "players": rows,
    }


# --- install --------------------------------------------------------------------------------------

def install_mod(mod: Path | str, *, pack: str = "Mu Test", dry_run: bool = False) -> dict:
    """Copy an already-built `.fbmod` into the Mod Manager and put it on top of `pack`.

    Thin wrapper over `tools.mod_builder.install.install`; it never builds anything and never
    touches a game or a save. `--dry-run` only reports the target.
    """
    if dry_run:
        return {"command": "install", "ok": True, "dry_run": True, "mod": str(mod), "pack": pack}
    from tools.mod_builder import install as installer  # noqa: PLC0415 - PC-side only

    try:
        result = installer.install(str(mod), pack=pack)
    except installer.InstallError as exc:
        raise FacescanError(f"not installed: {exc}") from exc
    return {"command": "install", "ok": True, "dry_run": False, "pack": pack, **result}


# --- preview --------------------------------------------------------------------------------------

PREVIEW_VIEWS = ("front", "three_quarter", "side")


def _parse_views(value: Any) -> tuple[str, ...]:
    """`--views front,three_quarter,side` (or a sequence) -> the validated view tuple."""
    if value is None:
        return PREVIEW_VIEWS
    parts = value.split(",") if isinstance(value, str) else list(value)
    views = tuple(dict.fromkeys(part.strip() for part in parts if str(part).strip()))
    if not views:
        raise FacescanError("preview needs at least one view")
    unknown = [view for view in views if view not in PREVIEW_VIEWS]
    if unknown:
        raise FacescanError(
            f"unknown preview view(s) {', '.join(unknown)}: choose from {', '.join(PREVIEW_VIEWS)}"
        )
    return views


def _preview_summary(cohort: Mapping[str, Any], cohort_path: Path | str, players: Sequence[Mapping[str, Any]],
                     rows: Sequence[Mapping[str, Any]], out_dir: Path, review: Path,
                     views: Sequence[str], size: int, *, dry_run: bool,
                     warnings: Sequence[str]) -> dict:
    """The one JSON object `preview` prints, grouped per player."""
    grouped: list[dict] = []
    by_id: dict[str, dict] = {}
    for player in players:
        entry = {
            "player_id": player.get("player_id"),
            "name": player.get("name"),
            "asset_name": player.get("asset_name"),
            "base_asset": player.get("base_asset"),
            "headshot": player.get("headshot"),
            "painted": player.get("color_png"),
            "mesh_fbx": player.get("mesh_fbx"),
            "renders": [],
        }
        by_id[str(player.get("player_id"))] = entry
        grouped.append(entry)
    for row in rows:
        entry = by_id.get(str(row.get("player_id")))
        if entry is None:  # a row the cohort does not carry: keep it visible rather than drop it
            entry = {"player_id": row.get("player_id"), "name": row.get("name"),
                     "asset_name": row.get("asset_name"), "renders": []}
            by_id[str(row.get("player_id"))] = entry
            grouped.append(entry)
        entry["renders"].append({
            "view": row.get("view"),
            "out": row.get("out"),
            "ok": bool(row.get("ok")),
            "error": row.get("error"),
        })

    rendered = sum(1 for row in rows if row.get("ok"))
    failed = len(rows) - rendered
    return {
        "command": "preview",
        "ok": failed == 0,
        "dry_run": bool(dry_run),
        "cohort": str(cohort_path),
        "save": cohort["save"],
        "out_dir": str(out_dir),
        "review": str(review),
        "views": list(views),
        "size": int(size),
        "count": len(players),
        "renders": len(rows),
        "rendered": rendered,
        "planned": rendered,
        "failed": failed,
        "missing_mesh": [player.get("name") for player in players if not player.get("mesh_fbx")],
        "missing_painted": [
            player.get("name") for player in players
            if not Path(str(player.get("color_png") or "")).is_file()
        ],
        "warnings": list(warnings),
        "players": grouped,
    }


def preview_cohort(
    cohort_path: Path | str,
    *,
    out_dir: Path | str | None = None,
    views: Sequence[str] | str = PREVIEW_VIEWS,
    size: int = 1024,
    dry_run: bool = False,
    manifest_path: Path | str | None = None,
    painted_dir: Path | str | None = None,
    library: Path | str | None = None,
    qa_path: Path | str | None = None,
    review_path: Path | str | None = None,
    renderer: Any = None,
) -> dict:
    """Render front/three-quarter/side per player and write `review.html` (plan §2.8).

    Offline: reads the cohort, the manifest and the base-head library index, then hands the players
    to `preview.render_cohort`. The base head's `mesh_fbx` comes from the library index and stays
    `null` until the spike exports a base mesh (plan R10): those players are failed rows with that
    reason, never a stopped run. A missing Blender is the same per-player failure ("blender not
    installed"). `--dry-run` plans the identical paths through `preview.plan_cohort` and writes
    nothing. No database, no save, no harness, no network.
    """
    from headshots.facescan import preview as preview_lib  # noqa: PLC0415 - keeps the CLI import light

    cohort = cohort_lib.load_cohort(cohort_path)
    work = cohort_work_dir(cohort_path)
    out = _resolve(out_dir, work / "preview")
    review = _resolve(review_path, work / "review.html")
    manifest_path = _resolve(manifest_path, work / BASE_MANIFEST_NAME)
    painted_dir = _resolve(painted_dir, work / "painted")
    library = _resolve(library, data_dir() / "base_heads")
    qa_source = _resolve(qa_path, work / "qa.csv")
    views = _parse_views(views)
    size = int(size)
    if size <= 0:
        raise FacescanError(f"--size must be positive, got {size}")

    prior: dict[Any, Mapping[str, Any]] = {}
    if manifest_path.is_file():
        prior = {row["player_id"]: row for row in manifest_lib.read_manifest(manifest_path)["results"]}

    warnings: list[str] = []
    heads: dict[str, Mapping[str, Any]] = {}
    index_root = library
    try:
        index = base_heads.load_index(library)
        index_root = Path(str(index.get("root") or library))
        heads = {str(row.get("asset")): row for row in index.get("heads") or [] if isinstance(row, Mapping)}
    except Exception as exc:  # no library yet is normal before the spike: every mesh is null
        warnings.append(f"no base-head index at {library}: {exc}")

    qa_rows = _read_qa_rows(qa_source) if qa_source.is_file() else {}

    players: list[dict] = []
    for player in cohort["players"]:
        player_id = player.get("player_id")
        earlier = prior.get(player_id) or {}
        asset = cohort_lib.player_asset_name(player)
        base = player.get("base_asset") or earlier.get("base_asset")
        painted = Path(str(earlier["color_png"])) if earlier.get("color_png") else painted_dir / f"{asset}.png"
        if not painted.is_file():  # a moved work dir: fall back to this cohort's painted folder
            painted = painted_dir / f"{asset}.png"
        mesh: Path | None = None
        head = heads.get(str(base)) if base else None
        if head and head.get("mesh_fbx"):
            mesh = Path(str(head["mesh_fbx"]))
            if not mesh.is_absolute():
                mesh = index_root / mesh
        qa = qa_rows.get(str(player_id)) or qa_rows.get(str(player.get("name") or "").lower()) or {}
        screenshot = str(qa.get("screenshot") or "")
        if screenshot and Path(screenshot).is_file():
            screenshot = str(Path(screenshot).resolve())
        players.append({
            **player,
            "asset_name": asset,
            "base_asset": base,
            "color_png": str(painted),
            "mesh_fbx": str(mesh) if mesh else None,
            "screenshot": screenshot,
            "cosine": qa.get("cosine"),
        })

    if dry_run:
        rows = preview_lib.plan_cohort(players, out, views=views, size=size)
    else:
        rows = preview_lib.render_cohort(players, out, views=views, size=size, renderer=renderer)
        preview_lib.write_review(rows, review, Path(cohort_path).stem, views=views)

    summary = _preview_summary(cohort, cohort_path, players, rows, out, review, views, size,
                               dry_run=dry_run, warnings=warnings)
    summary["blender"] = preview_lib.blender_executable()
    summary["review_written"] = not dry_run
    return summary


def print_preview_plan(summary: Mapping[str, Any]) -> None:
    """The human-readable plan `preview --dry-run` prints before its JSON summary."""
    print(f"facescan preview: {summary['count']} players from {Path(summary['cohort']).name} "
          f"(save {summary['save']}), views {', '.join(summary['views'])} at {summary['size']} px")
    print(f"  out:     {summary['out_dir']}")
    print(f"  review:  {summary['review']}")
    print(f"  blender: {summary.get('blender') or 'not installed (each render fails per player, no crash)'}")
    index = 0
    for player in summary["players"]:
        index += 1
        label = f"[{index}] {player.get('name')} ({player.get('player_id')}) -> {player.get('asset_name')}"
        print(label)
        for render in player.get("renders") or []:
            if render.get("error"):
                print(f"    {render['view']}: skipped: {render['error']}")
            else:
                print(f"    {render['view']}: {render['out']}")


# --- CLI ------------------------------------------------------------------------------------------

def _print_summary(summary: Mapping[str, Any]) -> None:
    print(json.dumps(summary, indent=2, default=str))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.facescan_build",
        description="Tier T cyberfaces: paint, build, save and check a cohort (plan §2.6).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    library_p = sub.add_parser("library", help="export base heads into the local library (PC)")
    library_p.add_argument("--limit", type=int, help="limit the number of heads exported")
    library_p.add_argument("--refresh", action="store_true", help="re-export existing PNGs")
    library_p.add_argument("--out-dir", help="base-head library folder (default data/facescan/base_heads)")
    library_p.add_argument("--pattern", action="extend", nargs="+", dest="patterns",
                           help="res search pattern(s) (default playerhead, content/characters/player/players/)")
    library_p.add_argument("--roster", dest="roster_path",
                           help="roster snapshot JSON for LastFirst_* skin tones (default data/tuning/seasons/p2e/snapshot.json)")
    library_p.add_argument("--spread", action="store_true",
                           help="only duplicable roster-owned heads, spread across tones and the alphabet")
    library_p.add_argument("--per-tone", type=int, help="with --spread: at most N heads per tone digit")
    library_p.add_argument("--meshes", action="store_true", help="also export each selected head's mesh.fbx")

    views_p = sub.add_parser("views", help="render each library head's front views for the projection painter (offline)")
    views_p.add_argument("--library", help="base-head library folder (default data/facescan/base_heads)")
    views_p.add_argument("--limit", type=int)
    views_p.add_argument("--refresh", action="store_true")
    views_p.add_argument("--asset", action="extend", nargs="+", dest="assets")

    calibrate_p = sub.add_parser("calibrate", help="score renders against a face: --photos (real-photo control, 0.35) "
                                                   "or --cohort (Tier T AI targets, 0.32, D46); offline")
    calibrate_source = calibrate_p.add_mutually_exclusive_group(required=True)
    calibrate_source.add_argument("--photos", help="JSON {asset: photo path}: shipped scans vs real photos")
    calibrate_source.add_argument("--cohort", help="a painted, previewed cohort: renders vs its AI headshots (D101)")
    calibrate_p.add_argument("--preview-dir", help="with --cohort: render folder (default <cohort>/preview)")
    calibrate_p.add_argument("--library", help="base-head library folder (default data/facescan/base_heads)")
    calibrate_p.add_argument("--out", help="calibration JSON (default data/facescan/calibration/calibration.json)")

    match_p = sub.add_parser("match", help="choose base_asset per player and update cohort JSON (offline)")
    match_p.add_argument("--cohort", required=True)
    match_p.add_argument("--library", help="base-head library folder (default data/facescan/base_heads)")
    match_p.add_argument("--json", dest="out", help="write updated cohort JSON here instead of overwriting --cohort")
    match_p.add_argument("--no-embed", action="store_true", help="match by tone + hair only (skip ArcFace)")
    match_p.add_argument("--allow-generic", action="store_true",
                         help="keep gen_* heads when duplicable LastFirst_<digits> heads exist")
    match_p.add_argument("--roster", dest="roster_path",
                         help="roster snapshot JSON for LastFirst_* skin tones (default data/tuning/seasons/p2e/snapshot.json)")

    paint = sub.add_parser("paint", help="paint the cohort's textures (offline)")
    paint.add_argument("--cohort", required=True)
    paint.add_argument("--limit", type=int, help="paint only the first N players")
    paint.add_argument("--out-dir", help="painted PNG folder (default data/facescan/cohorts/<stem>/painted)")
    paint.add_argument("--library", help="base-head library folder (default data/facescan/base_heads)")
    paint.add_argument("--manifest", help="manifest path (default data/facescan/cohorts/<stem>/manifest.json)")
    paint.add_argument("--size", type=int, default=2048, help="output texture size for --painter uv (default 2048)")
    paint.add_argument("--painter", choices=("project", "uv"), default="project",
                       help="project (front-view projection, default) or uv (the older UV-sheet warp)")

    build = sub.add_parser("build", help="duplicate, import and export one cohort (PC)")
    build.add_argument("--cohort", required=True)
    build.add_argument("--dry-run", action="store_true", help="print the harness commands and stop")
    build.add_argument("--project", help="the .fbproject to build in")
    build.add_argument("--mod", help="the .fbmod to write")
    build.add_argument("--title")
    build.add_argument("--author", default=DEFAULT_AUTHOR)
    build.add_argument("--version", default=DEFAULT_VERSION)
    build.add_argument("--painted-dir", help="painted PNG folder (default from the manifest or the work dir)")
    build.add_argument("--manifest")

    save = sub.add_parser("save", help="write PLYR_ASSETNAME into a CAREER-TUNE-* save")
    save.add_argument("--cohort", required=True)
    save.add_argument("--saves", required=True, help="the Madden saves folder")
    save.add_argument("--save", required=True, help="the input save, CAREER-TUNE-*")
    save.add_argument("--out", help="the copy to write (default <save>-FACES)")
    save.add_argument("--edits", help="edits JSON to write")
    save.add_argument("--manifest")
    save.add_argument("--dry-run", action="store_true", help="write the edits JSON only")
    save.add_argument("--overwrite-out", action="store_true")

    check = sub.add_parser("check", help="write the QA CSV and list the screenshots owed")
    check.add_argument("--cohort", required=True)
    check.add_argument("--in-game", help="folder of in-game roster screenshots (<player_id>.png)")
    check.add_argument("--qa", help="qa.csv with a cosine column (default <in-game>/qa.csv)")
    check.add_argument("--manifest")
    check.add_argument("--out", help="QA CSV path (default data/facescan/cohorts/<stem>/qa.csv)")
    check.add_argument("--library", help="base-head library folder for base_tone/base_source "
                                        "(default data/facescan/base_heads)")
    check.add_argument("--roster", dest="roster_path",
                       help="roster snapshot JSON for base-head tones (default data/tuning/seasons/p2e/snapshot.json)")
    check.add_argument("--threshold", type=float, default=TIER_T_FLOOR,
                       help="likeness floor for a pass (default TIER_T_FLOOR 0.32, D46)")

    install = sub.add_parser("install", help="copy a built mod into the Mod Manager's pack")
    install.add_argument("--mod", required=True)
    install.add_argument("--pack", default="Mu Test")
    install.add_argument("--dry-run", action="store_true")

    preview = sub.add_parser("preview", help="render front/three-quarter/side previews and review.html")
    preview.add_argument("--cohort", required=True)
    preview.add_argument("--out-dir", help="render folder (default data/facescan/cohorts/<stem>/preview)")
    preview.add_argument("--views", default=",".join(PREVIEW_VIEWS),
                         help="comma-separated views (default front,three_quarter,side)")
    preview.add_argument("--size", type=int, default=1024, help="square render size in pixels (default 1024)")
    preview.add_argument("--dry-run", action="store_true", help="print the planned renders and write nothing")
    preview.add_argument("--manifest")
    preview.add_argument("--painted-dir", help="painted PNG folder (default from the manifest or the work dir)")
    preview.add_argument("--library", help="base-head library folder (default data/facescan/base_heads)")
    preview.add_argument("--qa", help="qa.csv with a cosine column (default data/facescan/cohorts/<stem>/qa.csv)")
    preview.add_argument("--review", help="review HTML (default data/facescan/cohorts/<stem>/review.html)")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "library":
            summary = library_heads(limit=args.limit, refresh=args.refresh, out_dir=args.out_dir,
                                    patterns=args.patterns, roster_path=args.roster_path,
                                    spread=args.spread, per_tone=args.per_tone, meshes=args.meshes)
        elif args.cmd == "views":
            summary = views_library(library=args.library, limit=args.limit, refresh=args.refresh,
                                    assets=args.assets)
        elif args.cmd == "calibrate":
            if args.cohort:
                summary = calibrate_cohort(args.cohort, preview_dir=args.preview_dir, out=args.out)
            else:
                summary = calibrate_library(args.photos, library=args.library, out=args.out)
        elif args.cmd == "match":
            summary = match_cohort(args.cohort, library=args.library, out=args.out,
                                   no_embed=args.no_embed, allow_generic=args.allow_generic,
                                   roster_path=args.roster_path)
        elif args.cmd == "paint":
            summary = paint_cohort(args.cohort, out_dir=args.out_dir, library=args.library,
                                   manifest_path=args.manifest, limit=args.limit, out_size=args.size,
                                   painter=args.painter)
        elif args.cmd == "build":
            summary = build_cohort(args.cohort, dry_run=args.dry_run, project=args.project,
                                   mod=args.mod, title=args.title, author=args.author,
                                   version=args.version, painted_dir=args.painted_dir,
                                   manifest_path=args.manifest)
            if args.dry_run:
                print_plan(summary)
        elif args.cmd == "save":
            summary = save_cohort(args.cohort, saves_dir=args.saves, save=args.save, out=args.out,
                                  edits_path=args.edits, manifest_path=args.manifest,
                                  dry_run=args.dry_run, overwrite_out=args.overwrite_out)
        elif args.cmd == "check":
            summary = check_cohort(args.cohort, in_game=args.in_game, qa_path=args.qa,
                                   manifest_path=args.manifest, out=args.out,
                                   library=args.library, roster_path=args.roster_path,
                                   threshold=args.threshold)
        elif args.cmd == "preview":
            summary = preview_cohort(args.cohort, out_dir=args.out_dir, views=args.views,
                                     size=args.size, dry_run=args.dry_run,
                                     manifest_path=args.manifest, painted_dir=args.painted_dir,
                                     library=args.library, qa_path=args.qa,
                                     review_path=args.review)
            if args.dry_run:
                print_preview_plan(summary)
        else:
            summary = install_mod(args.mod, pack=args.pack, dry_run=args.dry_run)

    except CohortError as exc:
        _print_summary({"command": args.cmd, "ok": False, "error": str(exc), "bad_cohort": True})
        return 2
    except FacescanError as exc:
        _print_summary({"command": args.cmd, "ok": False, "error": str(exc)})
        return 1
    _print_summary(summary)
    if args.cmd == "build" and summary.get("export_error"):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
