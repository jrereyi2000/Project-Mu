"""Bring approved canonical-cast appearance portraits into the portrait tree
(P8-15, PORTRAIT_PIPELINE_PLAN §2.8, U6).

CLI
---
::

    python3 -m tools.portrait_cast stage --character <slug> --stage <stage-key> --key <portrait-key>
        --class-season <N> [--canonical-root DIR] [--dry-run]

``stage`` reads ``<canonical-root>/<character>/status.json`` (default canonical root:
``<repo>/docs/canonical_profiles/appearances/characters``). The requested ``<stage-key>`` (e.g.
``nfl_portrait_20s``, ``nfl_portrait_30s``) must be an entry of that status object, and its ``output``
must name the master sheet PNG ``<character>/sheet/<slug>_<stage-key>.png``. When the master PNG exists
on disk it is copied; when it is absent the committed preview
``<character>/previews/<slug>_<stage-key>.webp`` is copied instead. If neither exists, the command is
refused. Both the source path and the character slug are validated: the slug is a safe single folder
name and the resolved source (including symlinks) must stay inside the canonical character folder.

A master sheet PNG is copied **verbatim** into ``store.portrait_dir(key) / "portrait.png"``; a preview
fallback (``previews/*.webp``) is decoded and re-encoded as a real PNG, so the file named
``portrait.png`` is always PNG bytes (audit-cp F4). It is written atomically through a temp file in
that folder. The portrait tree is ``MU_PORTRAIT_DIR`` when set, else ``<repo>/data/portraits``.

``--class-season N`` puts the staged portrait in a draft class; it is required when the portrait
(manifest or new key) has no ``class_season`` yet, so a staged cast portrait always reaches
``store.iter_class``, ``portrait_slots``, ``install`` and ``portrait_batch`` (audit-cp F4). The
manifest is written through ``store.save(key, manifest)`` with at least:

- ``source_kind: "generated"`` - canonical cast faces are fictional generated faces, never real photos
  (Q6);
- ``source_note`` - the canonical repo-relative path of the copied sheet/preview;
- ``cast_stage`` - ``"<character>/<stage>"`` marking a staged canonical cast portrait; the batch
  runner treats it as done (skipped_done) instead of running generative passes over the canonical
  face;
- ``class_season`` - the draft class season (given or preserved);
- ``name`` - the character's ``display_name`` from its canonical ``manifest.json`` when present;
- ``approved: False`` and ``qa: {"eyeball": None, "note": ""}`` - staging a new image must be
  re-reviewed; JR records the verdict on the review sheet (``headshots.portraits.review mark``);
- ``pgid`` - an int derived from a ``pg<digits>`` key only when the manifest has none (an existing
  value is preserved);
- ``player_key`` - set to the key by ``store.save``.

When a manifest already exists for ``key`` it is loaded and those fields are updated in place: other
existing fields (``portrait_id``, ``passes``, ``pgid``, ``class_season`` unless ``--class-season``
overrides it, ``position``, unknown keys, ...) are preserved, while ``approved`` and ``qa`` are reset
because the image is newly staged and the previous review verdict applied to a different image.
``name`` is updated when the canonical manifest carries a ``display_name``; ``position`` is filled
only when the existing manifest has none and the canonical profile markdown/frontmatter reliably names
one.

``--dry-run`` prints the plan (source -> destination and the manifest fields) and writes nothing at all:
no folder, no ``portrait.png``, no ``manifest.json``.

``list [--character <slug>] [--canonical-root DIR] [--json]`` is a small read-only helper that prints
each character's stages and which source (master sheet, preview or missing) is available.

The canonical appearance tree is strictly read-only: this tool never edits ``status.json``,
``manifest.json``, a preview, a sheet, or any other file under it. No network, database, PC/Madden/
harness, pack or save writes.

Exit codes: 0 on success, 2 on a refused/invalid input (unknown character/stage, missing source,
malformed JSON, escaping path, unsafe key/slug, or a ``dry_run``-independent validation error); nothing
is written on any error.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image

from headshots.portraits import store

REPO_ROOT = Path(__file__).resolve().parents[1]
#: Default canonical characters root (each child folder is one character with status.json/manifest.json).
DEFAULT_CANONICAL_ROOT = REPO_ROOT / "docs" / "canonical_profiles" / "appearances" / "characters"
PORTRAIT_NAME = "portrait.png"
SHEET_DIR = "sheet"
PREVIEW_DIR = "previews"
#: A character slug / stage key is one safe path component, never a separator or traversal.
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_PG_KEY = re.compile(r"^pg(\d+)$")
#: Profile heading position token, e.g. `# Trey'mane Davis — WR`.
_POSITION_HEADING = re.compile(r"^#\s+.*?[—–-]\s*([A-Z]{1,4})\b")


class PortraitCastError(ValueError):
    """A refused/invalid cast-ingest request; raised before anything is written."""


# --- validation helpers ----------------------------------------------------------------------------
def _token(value: Any, label: str) -> str:
    """A safe single path component (character slug or stage key)."""
    text = "" if value is None else str(value)
    if not text or text in (".", "..") or "/" in text or "\\" in text or not _SAFE_TOKEN.match(text):
        raise PortraitCastError(f"{label} {value!r} is not a safe folder/file name")
    return text


def _class_season(value: Any) -> int | None:
    """`--class-season N` as a positive int; None when not given; refuse bool/non-number/non-positive."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise PortraitCastError(f"class_season {value!r} is not a number")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise PortraitCastError(f"class_season {value!r} is not a number") from None
    if isinstance(value, str) and str(value).strip() != str(number):
        raise PortraitCastError(f"class_season {value!r} is not a number")
    if number < 1:
        raise PortraitCastError(f"class_season {number} must be positive")
    return number


def _canonical_root(canonical_root: Path | str | None) -> Path:
    root = Path(canonical_root).expanduser() if canonical_root is not None else DEFAULT_CANONICAL_ROOT
    try:
        root = root.resolve()
    except OSError as exc:
        raise PortraitCastError(f"canonical root {root} cannot be resolved: {exc}") from None
    if not root.is_dir():
        raise PortraitCastError(f"canonical root {root} is not a directory")
    return root


def _read_json_object(path: Path, label: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        raise PortraitCastError(f"{label} not found at {path}") from None
    except (OSError, ValueError) as exc:
        raise PortraitCastError(f"{label} at {path} is not valid JSON: {exc}") from None
    if not isinstance(payload, dict):
        raise PortraitCastError(f"{label} at {path} is not a JSON object")
    return payload


def _inside(base: Path, candidate: Path, what: str) -> Path:
    """Resolve `candidate` and refuse it unless it stays inside `base`."""
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise PortraitCastError(f"{what} {candidate} cannot be resolved: {exc}") from None
    if not resolved.is_relative_to(base):
        raise PortraitCastError(f"{what} {resolved} escapes the canonical character folder {base}")
    return resolved


def _master_path(char_dir: Path, slug: str, stage: str, output: Any) -> Path:
    """Resolve status[stage].output to `<char_dir>/sheet/<slug>_<stage>.png`, refusing escapes."""
    if not isinstance(output, str) or not output.strip():
        raise PortraitCastError(f"status.json stage {stage!r} has no output path")
    base = char_dir.resolve()
    out = Path(output)
    if out.is_absolute():
        candidate = out
    else:
        parts = out.parts
        # The canonical status file carries repo-relative outputs
        # (docs/canonical_profiles/appearances/characters/<slug>/sheet/...); rebase any path that
        # passes through the character folder name onto the actual (possibly fixture) character dir.
        matches = [index for index, part in enumerate(parts) if part == slug]
        if matches and ".." not in parts:
            candidate = char_dir.joinpath(*parts[matches[-1] + 1:])
        else:
            candidate = char_dir / out
    resolved = _inside(base, candidate, f"stage {stage!r} output path")
    expected = (base / SHEET_DIR / f"{slug}_{stage}.png").resolve()
    if resolved != expected:
        raise PortraitCastError(
            f"status.json stage {stage!r} output {resolved} is not the expected master sheet {expected}")
    return resolved


def _preview_path(char_dir: Path, slug: str, stage: str) -> Path:
    base = char_dir.resolve()
    candidate = char_dir / PREVIEW_DIR / f"{slug}_{stage}.webp"
    resolved = _inside(base, candidate, f"stage {stage!r} preview path")
    return resolved


def _source_note(path: Path, canonical_root: Path) -> str:
    """A canonical repo-relative source path when inside the repo, else relative to canonical root."""
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        pass
    try:
        return path.relative_to(canonical_root.parent.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _canonical_position(char_dir: Path, manifest: dict, canonical_root: Path) -> str | None:
    """Position from the canonical profile markdown/frontmatter only when reliably present."""
    profile = manifest.get("profile")
    if not isinstance(profile, str) or not profile.strip():
        return None
    bound = canonical_root.resolve().parent.parent
    try:
        path = (char_dir / profile).resolve()
    except OSError:
        return None
    if not path.is_relative_to(bound) or not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    lines = text.splitlines()
    # YAML frontmatter `position: QB`, only when the file opens with `---` and closes with `---`.
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            match = re.match(r"^position:\s*[\"']?([A-Za-z0-9/]{1,4})[\"']?\s*$", line.strip())
            if match:
                return match.group(1).upper()
    for line in lines:
        if line.startswith("# "):
            match = _POSITION_HEADING.match(line)
            if match:
                return match.group(1)
            break
    return None


def _resolve(character: Any, stage: Any, canonical_root: Path | str | None) -> dict:
    """Validate the character/stage and resolve the source file, canonical metadata and name."""
    slug = _token(character, "character")
    stage_key = _token(stage, "stage")
    root = _canonical_root(canonical_root)
    char_dir = root / slug
    if not char_dir.is_dir():
        raise PortraitCastError(f"unknown character {slug!r}: no folder at {char_dir}")
    status_path = char_dir / "status.json"
    status = _read_json_object(status_path, f"canonical status for {slug!r}")
    if stage_key not in status:
        known = ", ".join(sorted(str(key) for key in status)) or "none"
        raise PortraitCastError(
            f"unknown stage {stage_key!r} for character {slug!r} (known stages: {known})")
    entry = status[stage_key]
    if not isinstance(entry, dict):
        raise PortraitCastError(f"status.json stage {stage_key!r} for {slug!r} is not an object")

    master = _master_path(char_dir, slug, stage_key, entry.get("output"))
    if master.is_file():
        source, origin = master, "sheet"
    else:
        preview = _preview_path(char_dir, slug, stage_key)
        if preview.is_file():
            source, origin = preview, "preview"
        else:
            raise PortraitCastError(
                f"no source for {slug}/{stage_key}: neither master sheet {master} nor preview "
                f"{preview} exists")

    canonical_manifest_path = char_dir / "manifest.json"
    canonical_manifest: dict = {}
    if canonical_manifest_path.is_file():
        canonical_manifest = _read_json_object(canonical_manifest_path,
                                               f"canonical manifest for {slug!r}")
    display_name = canonical_manifest.get("display_name")
    display_name = display_name.strip() if isinstance(display_name, str) else ""
    position = _canonical_position(char_dir, canonical_manifest, root)

    return {
        "slug": slug,
        "stage": stage_key,
        "root": root,
        "char_dir": char_dir,
        "source": source,
        "origin": origin,
        "source_note": _source_note(source, root),
        "display_name": display_name,
        "position": position,
    }


def _planned_manifest(key: str, resolved: dict, class_season: Any = None) -> dict:
    """Build the manifest to save for `key`, preserving existing fields and resetting approval."""
    try:
        existing = store.load(key)
    except FileNotFoundError:
        existing = None
    except (OSError, ValueError) as exc:
        raise PortraitCastError(f"existing manifest for key {key!r} is unreadable: {exc}") from None

    season = _class_season(class_season)
    if season is not None:
        season_to_set: int | None = season
    else:
        existing_season = None if existing is None else existing.get("class_season")
        if existing_season in (None, ""):
            raise PortraitCastError(
                f"stage: key {key!r} has no class_season; pass --class-season N so the portrait "
                "belongs to a class and can reach slots, install and the batch runner")
        season_to_set = _class_season(existing_season)

    if existing is None:
        manifest = store.new_manifest()
    else:
        manifest = dict(existing)

    manifest["source_kind"] = "generated"
    manifest["source_note"] = resolved["source_note"]
    manifest["cast_stage"] = f"{resolved['slug']}/{resolved['stage']}"
    manifest["class_season"] = season_to_set
    if resolved["display_name"]:
        manifest["name"] = resolved["display_name"]
    elif "name" not in manifest:
        manifest["name"] = ""
    manifest["approved"] = False
    manifest["qa"] = {"eyeball": None, "note": ""}
    match = _PG_KEY.match(key)
    if match and manifest.get("pgid") in (None, ""):
        manifest["pgid"] = int(match.group(1))
    if resolved["position"] and not manifest.get("position"):
        manifest["position"] = resolved["position"]
    # Round-trip through the store's defaults so the dry-run report shows the full row `save` writes.
    return store.new_manifest(**manifest)


# --- public operations -----------------------------------------------------------------------------
def stage(character: str, stage: str, key: str, *, canonical_root: Path | str | None = None,
          class_season: Any = None, dry_run: bool = False) -> dict:
    """Stage one canonical-cast appearance portrait into the portrait tree as an ordinary portrait.

    Returns a report dict {character, stage, key, dry_run, wrote, source, source_path, source_origin,
    destination, manifest}. With `dry_run=True` validates and plans everything but writes nothing at
    all; any invalid request raises `PortraitCastError` before a write would happen.
    """
    try:
        folder = store.portrait_dir(key)
    except ValueError as exc:
        raise PortraitCastError(str(exc)) from None
    resolved = _resolve(character, stage, canonical_root)
    manifest = _planned_manifest(key, resolved, class_season)
    destination = folder / PORTRAIT_NAME
    report = {
        "character": resolved["slug"],
        "stage": resolved["stage"],
        "key": str(key),
        "dry_run": bool(dry_run),
        "wrote": not dry_run,
        "source": resolved["source_note"],
        "source_path": str(resolved["source"]),
        "source_origin": resolved["origin"],
        "destination": str(destination),
        "manifest": manifest,
    }
    if dry_run:
        return report

    try:
        data = resolved["source"].read_bytes()
    except OSError as exc:
        raise PortraitCastError(f"cannot read source {resolved['source']}: {exc}") from None
    if resolved["origin"] == "preview":
        # The preview is WebP; `portrait.png` must be real PNG bytes (audit-cp F4).
        try:
            with Image.open(io.BytesIO(data)) as image:
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                data = buffer.getvalue()
        except Exception as exc:
            raise PortraitCastError(
                f"cannot convert preview {resolved['source']} to PNG: {exc}") from None
    folder.mkdir(parents=True, exist_ok=True)
    temp = destination.with_name(PORTRAIT_NAME + ".tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, destination)
    except OSError as exc:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise PortraitCastError(f"cannot write portrait {destination}: {exc}") from None
    try:
        store.save(key, manifest)
    except (OSError, ValueError) as exc:
        raise PortraitCastError(f"cannot save manifest for key {key!r}: {exc}") from None
    return report


def list_cast(*, character: str | None = None, canonical_root: Path | str | None = None) -> list[dict]:
    """Read-only listing of canonical cast characters and their stages/source availability."""
    root = _canonical_root(canonical_root)
    if character is not None:
        slug = _token(character, "character")
        folders = [root / slug]
        if not folders[0].is_dir():
            raise PortraitCastError(f"unknown character {slug!r}: no folder at {folders[0]}")
    else:
        folders = [path for path in sorted(root.iterdir()) if path.is_dir() and (path / "status.json").is_file()]
    rows: list[dict] = []
    for char_dir in folders:
        slug = _token(char_dir.name, "character")
        status = _read_json_object(char_dir / "status.json", f"canonical status for {slug!r}")
        for stage_key in status:
            stage_token = _token(stage_key, "stage")
            entry = status[stage_key]
            if not isinstance(entry, dict):
                raise PortraitCastError(f"status.json stage {stage_key!r} for {slug!r} is not an object")
            master = _master_path(char_dir, slug, stage_token, entry.get("output"))
            if master.is_file():
                origin, source = "sheet", master
            else:
                preview = _preview_path(char_dir, slug, stage_token)
                origin, source = ("preview", preview) if preview.is_file() else ("missing", None)
            rows.append({
                "character": slug,
                "stage": stage_token,
                "source_origin": origin,
                "source": _source_note(source, root) if source is not None else None,
            })
    return rows


# --- CLI -------------------------------------------------------------------------------------------
def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.portrait_cast",
        description="Canonical cast portrait ingest: copy an approved canonical appearance sheet (or "
                    "its committed preview) into the portrait tree as an ordinary portrait.",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="{stage,list}")

    stage_cmd = commands.add_parser(
        "stage", help="copy a canonical cast stage into <portrait root>/<key>/portrait.png + manifest")
    stage_cmd.add_argument("--character", required=True, metavar="SLUG",
                           help="canonical character folder name, e.g. davis")
    stage_cmd.add_argument("--stage", required=True, metavar="STAGE-KEY",
                           help="status.json stage key, e.g. nfl_portrait_20s")
    stage_cmd.add_argument("--key", required=True, metavar="KEY",
                           help="portrait key, e.g. pg12345")
    stage_cmd.add_argument("--class-season", type=int, default=None, metavar="N",
                           help="draft class season, e.g. 2032 (required when the portrait has no "
                                "class_season yet)")
    stage_cmd.add_argument("--canonical-root", type=Path, default=None, metavar="DIR",
                           help="canonical characters root (default: "
                                "<repo>/docs/canonical_profiles/appearances/characters)")
    stage_cmd.add_argument("--dry-run", action="store_true",
                           help="print the source -> destination plan and manifest; write nothing")

    list_cmd = commands.add_parser("list", help="list canonical cast characters, stages and sources")
    list_cmd.add_argument("--character", default=None, metavar="SLUG",
                          help="only one character folder")
    list_cmd.add_argument("--canonical-root", type=Path, default=None, metavar="DIR",
                          help="canonical characters root (default: the repo appearances characters)")
    list_cmd.add_argument("--json", action="store_true", help="print the rows as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "list":
            rows = list_cast(character=args.character, canonical_root=args.canonical_root)
            if args.json:
                print(json.dumps(rows, indent=2, sort_keys=True))
            else:
                for row in rows:
                    print(f"{row['character']}/{row['stage']}: {row['source_origin']}"
                          + (f" ({row['source']})" if row["source"] else ""))
            return 0
        report = stage(args.character, args.stage, args.key,
                       canonical_root=args.canonical_root, class_season=args.class_season,
                       dry_run=args.dry_run)
    except PortraitCastError as exc:
        print(f"portrait_cast: {exc}", file=sys.stderr)
        return 2

    prefix = "dry-run: would stage" if report["dry_run"] else "staged"
    print(f"{prefix} {report['character']}/{report['stage']} -> {report['key']}")
    print(f"source -> destination: {report['source']} -> {report['destination']}")
    print(json.dumps(report["manifest"], indent=2, sort_keys=True))
    return 0


__all__ = [
    "DEFAULT_CANONICAL_ROOT",
    "PORTRAIT_NAME",
    "PortraitCastError",
    "stage",
    "list_cast",
    "main",
]

if __name__ == "__main__":
    raise SystemExit(main())
