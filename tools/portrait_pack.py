"""Build a mod_builder recipe from an approved player-portrait DDS pack (P8-15, PORTRAIT_PIPELINE_PLAN).

The offline bridge between `headshots.portraits.install` (approved `portrait.png` -> 512x512 BC3 DDS pack
with a `portrait_manifest.csv`) and `tools.mod_builder` (recipe -> harness build -> `.fbmod` -> install):

    python3 -m tools.portrait_pack build --season 2030 --library docs/reference/player_portrait_library.json
                                           [--slug portrait_pack_2030] [--version 1.0] [--dry-run]

The pack's `portrait_id` is a Madden player-portrait ID (the value written to `PLYR_PORTRAIT`); it only
shows in game when it names an existing `<assetlibrary_playerportraits_brt>` entry, whose asset the mod
replaces (`P8_15_ONE_PORTRAIT_SPIKE.md` §2, §4; adding a brand-new ID is R4's deferred work). So the build
needs a library file, produced once on the PC from the library EBX and committed as reference data:

    {"source": "assetlibrary_playerportraits_brt, MmcHarness.exe ebx-dump, game build 3491796",
     "blocked_ids": [5355],
     "assets": {"10036": "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/plpo_CokerJalen",
                ...}}

`assets` may also be a list of `{"portrait_id": 10036, "asset": "..."}` objects, or the whole document may be
a flat `{"<portrait_id>": "<asset path>"}` mapping. `blocked_ids` is optional; IDs in it are refused (for
example an ID that is also a live coach's portrait, `MADDEN_COACH_RECORDS.md` §4.2).

Fail-closed checks before anything is written: every manifest row has a positive integer `portrait_id`, a
plain `.dds` filename that exists under `pack_<season>/`, a full 512x512 BC3/DXT5 DDS (header plus the
262,144-byte mip-0 payload; the harness re-encodes it to BC7_UNORM on import), an asset in the library, no ID
in the coach block 5324-5484 or `blocked_ids`, no duplicate ID and no duplicate asset path. On success it
writes only `<build_root>/<slug>/work/<portrait_id>.dds` (copies of the pack's DDS) and
`<build_root>/<slug>/recipe.json` (marked `"generator": "tools.portrait_pack"` and carrying `"season"`) with
one `texture-replace` op per portrait, sorted by `portrait_id`, validated through `tools.mod_builder.recipe`.
A `--slug` whose existing `recipe.json` was not written by this tool, or was built for a different season
(or records no season), is refused, never overwritten; a slug folder with digit-named `work/*.dds` but no
`recipe.json` is refused rather than adopted/cleaned. Stale integer-named `work/*.dds` files no longer in
the plan are reported in `stale_work` and removed on a live run only for this tool's own recipe. It never
invokes the harness, `mod_builder build` or `install`, and never writes an `.fbmod`. `--dry-run` prints the
plan and writes nothing; the run is idempotent.

    python3 -m tools.mod_builder build <slug>       # on the PC, needs the harness; then check, then install
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping

from headshots.portrait_converter.dds import decode_dds_header
from tools import mod_builder
from tools.mod_builder import recipe as recipe_mod

REPO_ROOT = Path(__file__).resolve().parents[1]
#: Where `headshots.portraits.install` writes a class's pack: data/headshots/dds/players/pack_<N>.
PLAYERS_DDS_SUBPATH = Path("data") / "headshots" / "dds" / "players"
MANIFEST_NAME = "portrait_manifest.csv"
#: Same block `headshots.portraits.install` refuses: coaches and players share one portrait library.
COACH_PORTRAIT_RANGE = (5324, 5484)
#: Marker `install_season(local_only=True)` writes into `pack_season_<N>/` (never a released `.fbmod`).
LOCAL_ONLY_MARKER = "LOCAL_ONLY"
#: The only texture the spike proved in game: 512x512 BC3 (DXT5), re-encoded to BC7_UNORM by the harness.
TEXTURE_SIZE = 512
TEXTURE_FORMAT = "BC3"


class PortraitPackError(ValueError):
    """A library or pack that cannot be turned into a recipe, refused before any write."""


def pack_dir(season: int, dds_root: Path | str = REPO_ROOT) -> Path:
    """`<dds_root>/data/headshots/dds/players/pack_<season>`."""
    return Path(dds_root) / PLAYERS_DDS_SUBPATH / f"pack_{int(season)}"


def seasonal_pack_dir(season: int, dds_root: Path | str = REPO_ROOT) -> Path:
    """`<dds_root>/data/headshots/dds/players/pack_season_<season>` (seasonal install source)."""
    return Path(dds_root) / PLAYERS_DDS_SUBPATH / f"pack_season_{int(season)}"


def _ascii_digits(text: str) -> bool:
    return bool(text) and text.isascii() and text.isdigit()


def _as_id(value: Any, where: str) -> int:
    text = str(value).strip() if value is not None else ""
    if not _ascii_digits(text):
        raise PortraitPackError(f"{where}: portrait_id {value!r} is not a positive integer")
    number = int(text)
    if number < 1:
        raise PortraitPackError(f"{where}: portrait_id {value!r} is not a positive integer")
    return number


def load_library(path: Path | str) -> dict[str, Any]:
    """Read a portrait library file: `{"assets": {...}}`, `{"assets": [...]}` or a flat id->asset mapping."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise PortraitPackError(f"cannot read library {path}: {exc}") from None
    except ValueError as exc:
        raise PortraitPackError(f"library {path} is not JSON: {exc}") from None
    if not isinstance(data, Mapping):
        raise PortraitPackError(f"library {path} must be a JSON object")
    blocked_raw = data.get("blocked_ids") or []
    if not isinstance(blocked_raw, list):
        raise PortraitPackError(f"library {path}: blocked_ids must be a list")
    blocked = {_as_id(value, f"library {path} blocked_ids") for value in blocked_raw}

    raw_assets = data.get("assets")
    if raw_assets is None:
        # Flat mapping: every key must be an ID (metadata keys like `source` are not allowed here).
        if any(not _ascii_digits(str(key).strip()) for key in data if key != "blocked_ids"):
            raise PortraitPackError(
                f"library {path} has no 'assets' object (and is not a flat {{portrait_id: asset}} mapping)")
        raw_assets = {key: value for key, value in data.items() if key != "blocked_ids"}

    assets: dict[int, str] = {}
    if isinstance(raw_assets, Mapping):
        items = list(raw_assets.items())
    elif isinstance(raw_assets, list):
        items = []
        for index, entry in enumerate(raw_assets):
            if not isinstance(entry, Mapping):
                raise PortraitPackError(f"library {path}: assets[{index}] must be an object")
            items.append((entry.get("portrait_id"), entry.get("asset") or entry.get("path")))
    else:
        raise PortraitPackError(f"library {path}: 'assets' must be an object or a list")

    for key, value in items:
        if isinstance(value, Mapping):
            value = value.get("asset") or value.get("path")
        portrait_id = _as_id(key, f"library {path}")
        if not isinstance(value, str) or not value.strip():
            raise PortraitPackError(f"library {path}: portrait_id {portrait_id} has no asset path")
        if portrait_id in assets:
            raise PortraitPackError(f"library {path}: portrait_id {portrait_id} appears twice")
        assets[portrait_id] = value.strip()
    if not assets:
        raise PortraitPackError(f"library {path} names no portrait assets")
    return {"assets": assets, "blocked_ids": blocked, "source": data.get("source")}


def _read_manifest_table(pack: Path) -> tuple[list[str], list[dict[str, str]]]:
    """The pack manifest's header fields and rows (fail-closed on missing file/columns/rows)."""
    path = pack / MANIFEST_NAME
    if not path.is_file():
        raise PortraitPackError(f"no portrait pack manifest at {path}")
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        fieldnames = list(reader.fieldnames or [])
        fields = set(fieldnames)
        missing = {"portrait_id", "dds_file"} - fields
        if missing:
            raise PortraitPackError(f"{path} is missing column(s): {', '.join(sorted(missing))}")
        rows = list(reader)
    if not rows:
        raise PortraitPackError(f"{path} has no portrait rows")
    return fieldnames, rows


def _read_manifest(pack: Path) -> list[dict[str, str]]:
    return _read_manifest_table(pack)[1]


def _plain_dds_name(name: Any, where: str) -> str:
    text = str(name or "").strip()
    if (not text or "/" in text or "\\" in text or text in (".", "..") or ".." in text
            or Path(text).name != text or not text.lower().endswith(".dds")):
        raise PortraitPackError(f"{where}: dds_file {name!r} must be a plain .dds file name")
    return text


def _check_dds(path: Path, where: str) -> None:
    if not path.is_file():
        raise PortraitPackError(f"{where}: {path.name} does not exist in the pack")
    data = path.read_bytes()
    try:
        header = decode_dds_header(data[:128])
    except ValueError as exc:
        raise PortraitPackError(f"{where}: {path.name} is not a readable DDS ({exc})") from None
    if (header["width"], header["height"]) != (TEXTURE_SIZE, TEXTURE_SIZE):
        raise PortraitPackError(
            f"{where}: {path.name} is {header['width']}x{header['height']}, expected {TEXTURE_SIZE}x{TEXTURE_SIZE}")
    if header["format"] != TEXTURE_FORMAT or header["fourcc"] != "DXT5":
        raise PortraitPackError(
            f"{where}: {path.name} is {header['format']}/{header['fourcc']}, expected {TEXTURE_FORMAT}/DXT5")
    expected_bytes = 128 + (TEXTURE_SIZE // 4) ** 2 * 16     # 128-byte header + 128x128 BC3 blocks
    if len(data) < expected_bytes:
        raise PortraitPackError(
            f"{where}: {path.name} is truncated/too short ({len(data)} bytes, expected at least "
            f"{expected_bytes} for a 512x512 BC3 DDS)")


def _season_local_only_evidence(number: int, rows: list[dict[str, str]]) -> list[str]:
    """N-4: extra proof that a season pack is local-only, beyond the deletable LOCAL_ONLY marker.

    Reads the install receipt `<portrait_root>/season_install_<N>.json` and every CSV row's approved
    season manifest (`release_eligible is not True`). Missing manifests are tolerated for synthetic
    packs that never came through `install_season`; an existing non-eligible manifest fails closed.
    """
    from headshots.portraits import season_store, store

    evidence: list[str] = []
    receipt_path = Path(store.portrait_root()) / f"season_install_{number}.json"
    if receipt_path.is_file():
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            receipt = None
        if isinstance(receipt, Mapping) and receipt.get("local_only") is True:
            evidence.append("install receipt local_only=true")
    for row in rows:
        key = str(row.get("player_key") or "").strip()
        if not key:
            continue
        try:
            manifest = season_store.load_manifest(key, number)
        except (OSError, ValueError):
            continue
        if manifest.get("release_eligible") is not True:
            evidence.append(
                f"{key} season manifest release_eligible={manifest.get('release_eligible')!r}")
    return evidence


def build_pack(season: int, library_path: Path | str, *, slug: str | None = None, version: str = "1.0",
               title: str | None = None, description: str | None = None,
               dds_root: Path | str | None = None, build_root: Path | str | None = None,
               dry_run: bool = False, source: str = "class", local_only: bool = False) -> dict[str, Any]:
    """Turn `pack_<season>/portrait_manifest.csv` into a validated mod_builder recipe plus its work DDS files.

    `source` selects the pack folder and recipe marker: `"class"` (default) reads
    `pack_<season>` and keeps the `portrait_pack_<season>` slug/recipe unchanged; `"season"` reads
    `pack_season_<season>` (from `headshots.portraits.install --season-source`), validates a present
    `season` column against `season`, records `"season_source": "season"` in the recipe and defaults
    to the distinct `portrait_pack_season_<season>` slug so it can never overwrite a class recipe.
    A season recipe never overwrites a class recipe (or vice versa) even with an explicit slug.
    A local-only season install is refused unless `local_only=True`: the `LOCAL_ONLY` marker, the
    install receipt's `local_only: true`, or a CSV row's season manifest with
    `release_eligible is not True` all count (audit-c5 N-4: deleting the marker alone is not a bypass).

    Raises `PortraitPackError` on any bad row, unreadable DDS, missing library asset, blocked/coach ID or
    duplicate, before writing anything. Writes nothing at all on `dry_run=True`.
    """
    if source not in ("class", "season"):
        raise PortraitPackError(f"unknown pack source {source!r}; expected 'class' or 'season'")
    try:
        number = int(season)
    except (TypeError, ValueError):
        raise PortraitPackError(f"season {season!r} is not a number") from None
    if number < 1:
        raise PortraitPackError(f"season {number} must be positive")

    library = load_library(library_path)
    root_dds = dds_root if dds_root is not None else REPO_ROOT
    source_pack = (seasonal_pack_dir(number, root_dds) if source == "season"
                   else pack_dir(number, root_dds))
    fieldnames, rows = _read_manifest_table(source_pack)
    if source == "season":
        evidence: list[str] = []
        marker = source_pack / LOCAL_ONLY_MARKER
        if marker.is_file():
            evidence.append(f"{LOCAL_ONLY_MARKER} marker")
        if not local_only:
            evidence.extend(_season_local_only_evidence(number, rows))
        if evidence and not local_only:
            raise PortraitPackError(
                f"season pack {source_pack} is a --local-only install ("
                f"{'; '.join(evidence)}); it is never a released .fbmod — pass local_only=True "
                "(--local-only) to build a local-only recipe")
    has_season_column = "season" in {name.strip() for name in fieldnames}

    errors: list[str] = []
    if source == "season" and not has_season_column:
        errors.append(
            "season pack manifest has no 'season' column (expected portrait_id,dds_file,player_key,"
            "name,season from --season-source install)")
    plan: list[dict[str, Any]] = []
    seen_ids: dict[int, str] = {}
    seen_assets: dict[str, int] = {}
    start, end = COACH_PORTRAIT_RANGE
    for index, row in enumerate(rows, start=2):
        where = f"row {index}"
        if source == "season" and has_season_column:
            raw_season = row.get("season")
            text = str(raw_season).strip() if raw_season is not None else ""
            if not _ascii_digits(text):
                errors.append(
                    f"{where}: season {raw_season!r} is not a positive integer (expected {number})")
                continue
            if int(text) != number:
                errors.append(
                    f"{where}: season {text} does not match season {number} of the seasonal pack")
                continue
        try:
            portrait_id = _as_id(row.get("portrait_id"), where)
        except PortraitPackError as exc:
            errors.append(str(exc))
            continue
        where = f"portrait {portrait_id}"
        if portrait_id in seen_ids:
            errors.append(f"{where}: duplicate portrait_id (also row {seen_ids[portrait_id]})")
            continue
        seen_ids[portrait_id] = str(index)
        if start <= portrait_id <= end:
            errors.append(f"{where}: inside the coach portrait range {start}-{end}; never replaced")
            continue
        if portrait_id in library["blocked_ids"]:
            errors.append(f"{where}: blocked by the library (blocked_ids)")
            continue
        asset = library["assets"].get(portrait_id)
        if not asset:
            errors.append(f"{where}: no asset in the library for portrait_id {portrait_id}")
            continue
        asset_key = asset.lower()
        if asset_key in seen_assets:
            errors.append(f"{where}: asset {asset} is also mapped by portrait {seen_assets[asset_key]}")
            continue
        seen_assets[asset_key] = portrait_id
        try:
            dds_name = _plain_dds_name(row.get("dds_file"), where)
            _check_dds(source_pack / dds_name, where)
        except PortraitPackError as exc:
            errors.append(str(exc))
            continue
        plan.append({"portrait_id": portrait_id, "asset": asset, "dds_name": dds_name,
                     "name": str(row.get("name") or ""), "player_key": str(row.get("player_key") or "")})

    if errors:
        raise PortraitPackError("portrait_pack: " + "; ".join(errors))

    plan.sort(key=lambda item: item["portrait_id"])
    if slug:
        slug_value = slug
    elif source == "season":
        slug_value = f"portrait_pack_season_{number}"
    else:
        slug_value = f"portrait_pack_{number}"
    if not recipe_mod.SLUG_RE.match(slug_value):
        raise PortraitPackError(f"slug {slug_value!r} must be lower-case letters, digits and underscores")
    if source == "season":
        default_title = f"Mu Season Portraits {number}"
        default_description = (
            f"Project Mu in-game player portraits, season {number} ({len(plan)} portrait(s))")
    else:
        default_title = f"Mu Portraits {number}"
        default_description = (
            f"Project Mu in-game player portraits, class {number} ({len(plan)} portrait(s))")
    recipe_dict = {
        "slug": slug_value,
        "generator": "tools.portrait_pack",
        "season": number,
        "title": title or default_title,
        "author": "JR (Project Mu)",
        "version": version,
        "category": "Cosmetic",
        "description": description or default_description,
        "route": "harness",
        "ops": [
            {"op": "texture-replace", "asset": item["asset"], "file": f"work/{item['portrait_id']}.dds"}
            for item in plan
        ],
    }
    if source == "season":
        recipe_dict["season_source"] = "season"
    if local_only:
        recipe_dict["local_only"] = True
        current_title = str(recipe_dict.get("title") or "")
        if "local only" not in current_title.lower():
            recipe_dict["title"] = f"{current_title} (local only)" if current_title else "Local Only (local only)"
    problems = recipe_mod.validate(recipe_mod.from_dict(recipe_dict))
    if problems:
        raise PortraitPackError("invalid recipe: " + "; ".join(problems))

    root = Path(build_root) if build_root is not None else Path(mod_builder.builds_dir())
    target = root / slug_value
    work = target / "work"
    recipe_path = target / "recipe.json"
    recipe_text = json.dumps(recipe_dict, indent=2) + "\n"
    if recipe_path.is_file():
        try:
            existing_recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PortraitPackError(
                f"slug {slug_value!r} would overwrite existing recipe {recipe_path}, which is not "
                f"readable as ours ({exc}); choose another slug") from None
        if not isinstance(existing_recipe, Mapping) or existing_recipe.get("generator") != "tools.portrait_pack":
            raise PortraitPackError(
                f"slug {slug_value!r} would overwrite existing recipe {recipe_path}, which was not "
                "written by tools.portrait_pack; choose another slug (or remove the old build)")
        existing_season = existing_recipe.get("season")
        if isinstance(existing_season, bool) or not isinstance(existing_season, int):
            raise PortraitPackError(
                f"slug {slug_value!r} already has a recipe {recipe_path} with no recorded season; "
                f"refusing to overwrite it for season {number} (choose another slug or remove it)")
        if existing_season != number:
            raise PortraitPackError(
                f"slug {slug_value!r} already holds the season {existing_season} recipe at "
                f"{recipe_path}; refusing to overwrite it with season {number} (choose another slug)")
        existing_source = existing_recipe.get("season_source", "class")
        if existing_source not in ("class", "season"):
            raise PortraitPackError(
                f"slug {slug_value!r} already has a recipe {recipe_path} with unknown season_source "
                f"{existing_source!r}; refusing to overwrite it (choose another slug)")
        if existing_source != source:
            raise PortraitPackError(
                f"slug {slug_value!r} already holds a {existing_source} pack recipe at "
                f"{recipe_path}; refusing to overwrite it with a {source} pack (choose another slug)")
        if bool(existing_recipe.get("local_only", False)) != bool(local_only):
            raise PortraitPackError(
                f"slug {slug_value!r} already holds a recipe at {recipe_path} with local_only="
                f"{bool(existing_recipe.get('local_only', False))}; refusing to change it to "
                f"local_only={bool(local_only)} (choose another slug)")

    report = {
        "slug": slug_value,
        "source": source,
        "season": number,
        "pack_dir": str(source_pack),
        "build_dir": str(target),
        "recipe": str(recipe_path),
        "ops": len(plan),
        "portraits": [
            {"portrait_id": item["portrait_id"], "asset": item["asset"], "file": f"work/{item['portrait_id']}.dds",
             "name": item["name"], "player_key": item["player_key"]}
            for item in plan
        ],
        "local_only": bool(local_only),
        "dry_run": bool(dry_run),
        "changed": False,
    }

    # What would be written, compared before touching anything so dry-run reports the same truth.
    writes: list[tuple[Path, bytes]] = []
    for item in plan:
        data = (source_pack / item["dds_name"]).read_bytes()
        destination = work / f"{item['portrait_id']}.dds"
        if not (destination.is_file() and destination.read_bytes() == data):
            writes.append((destination, data))
    if not (recipe_path.is_file() and recipe_path.read_text(encoding="utf-8") == recipe_text):
        writes.append((recipe_path, recipe_text.encode("utf-8")))
    planned_names = {f"{item['portrait_id']}.dds" for item in plan}
    stale_work: list[str] = []
    if work.is_dir():
        for path in sorted(work.iterdir()):
            if (path.is_file() and path.name.endswith(".dds")
                    and _ascii_digits(path.stem) and path.name not in planned_names):
                stale_work.append(path.name)
    if not recipe_path.is_file() and work.is_dir():
        foreign_dds = sorted(
            path.name for path in work.iterdir()
            if path.is_file() and path.name.endswith(".dds") and _ascii_digits(path.stem))
        if foreign_dds:
            raise PortraitPackError(
                f"slug {slug_value!r} has work DDS file(s) ({', '.join(foreign_dds)}) but no "
                f"recipe.json at {recipe_path}; refusing to adopt or clean a folder not written by "
                "tools.portrait_pack (choose another slug or remove it)")
    report["stale_work"] = stale_work
    report["changed"] = bool(writes or stale_work)
    if dry_run or not (writes or stale_work):
        return report

    work.mkdir(parents=True, exist_ok=True)
    for destination, data in writes:
        temp = destination.with_name(destination.name + ".tmp")
        temp.write_bytes(data)
        os.replace(temp, destination)
    for name in stale_work:
        (work / name).unlink(missing_ok=True)
    return report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.portrait_pack",
        description="Turn an approved player-portrait DDS pack into a mod_builder recipe (never builds or installs).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build", help="write data/mod_builds/<slug>/recipe.json + work/<id>.dds from a pack")
    build.add_argument("--season", type=int, required=True, metavar="N", help="the draft class season, e.g. 2030")
    build.add_argument("--source", choices=("class", "season"), default="class",
                       help="pack folder source: class reads pack_<N> (default), season reads "
                            "pack_season_<N> and writes a season recipe")
    build.add_argument("--library", type=Path, required=True, metavar="FILE",
                       help="player-portrait library JSON (portrait_id -> game asset path)")
    build.add_argument("--slug", default=None,
                       help="mod_builder slug (default: portrait_pack_<N>, or portrait_pack_season_<N> "
                            "for --source season)")
    build.add_argument("--version", default="1.0", help="recipe version (default: 1.0)")
    build.add_argument("--title", default=None, help="mod title (default: Mu Portraits <N>)")
    build.add_argument("--description", default=None, help="mod description")
    build.add_argument("--dds-root", type=Path, default=None, metavar="DIR",
                       help="root of data/headshots/dds/players/pack_<N> or pack_season_<N> "
                            "(default: repo root)")
    build.add_argument("--build-root", type=Path, default=None, metavar="DIR",
                       help="root of data/mod_builds/<slug> (default: MU_MOD_BUILDS or repo data/mod_builds)")
    build.add_argument("--local-only", action="store_true",
                       help="explicitly build a local-only recipe (required for a --local-only seasonal "
                            "install; stamps local_only: true; never a released .fbmod)")
    build.add_argument("--dry-run", action="store_true", help="print the plan; write no recipe or work DDS")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        report = build_pack(
            args.season, args.library, slug=args.slug, version=args.version, title=args.title,
            description=args.description, dds_root=args.dds_root, build_root=args.build_root,
            dry_run=args.dry_run, source=args.source, local_only=args.local_only,
        )
    except PortraitPackError as exc:
        print(f"[portrait_pack] {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "COACH_PORTRAIT_RANGE",
    "LOCAL_ONLY_MARKER",
    "MANIFEST_NAME",
    "PLAYERS_DDS_SUBPATH",
    "PortraitPackError",
    "TEXTURE_FORMAT",
    "TEXTURE_SIZE",
    "build_pack",
    "load_library",
    "pack_dir",
    "seasonal_pack_dir",
]
