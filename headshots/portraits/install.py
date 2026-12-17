"""The draft-class portrait install: approved portraits become a DDS pack, with portrait IDs
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.9, U8).

The install is the last offline step of the portrait chain (`store` → `passes` → `review`): it takes
the portraits `review.mark --ok` approved, converts each `portrait.png` through the real
`headshots.portrait_converter.to_portrait` to a 512x512 BC3 texture, and writes one pack folder that
`/build-mod` can consume:

    <dds_root>/data/headshots/dds/players/pack_<season>/
        <portrait_id>.dds
        portrait_manifest.csv        # portrait_id,dds_file,player_key,name

`dds_root` defaults to the repo root, so the pack lands in `data/headshots/dds/players/pack_<season>`
beside the coach packs, and the columns are the coach pack's first three
(`tools/coach_portrait_pack.py`) plus the player's `name`.

A verdict is the gate. `installable(manifest)` is true for `qa.eyeball == "ok"` or an explicit
`approved is True`, and false for a rejected or unreviewed row: an unapproved portrait is never
installed.

A portrait ID is never reused. A portrait that already carries one keeps it; a portrait without one
gets the lowest free integer of `--range LO-HI`, skipping every ID an earlier pack manifest under the
same DDS root already names and every ID in the coach block 5324-5484
(docs/reference/MADDEN_COACH_RECORDS.md §4.2: coaches and players share one portrait library, so a
coach's face must not be overwritten). With no `--range`, allocation is refused and the portrait is
reported under `needs_id`; nothing is written for it. An allocated ID is written back to the
portrait's `manifest.json` through `store`.

Production allocation uses the existing game portrait library (P8-15, `PORTRAIT_PIPELINE_PLAN.md` §2.5,
U3):

- `--library FILE` (with the required `--snapshot SNAP`, optional repeatable `--reserve FILE` and
  `--limit N`) plans with `tools.portrait_slots.plan_allocations`: only existing library AssetIds that
  are eligible for the snapshot (not live-referenced by a player/coach, outside the coach block, not
  `blocked_ids`, not generic/shared (Q7), not reserved by stored manifests/earlier packs/`--reserve`,
  not ambiguous) are handed out, candidate IDs ascending and targets by `player_key`. Existing IDs on
  class manifests are validated against the library/snapshot too (a live player with the same `pgid`
  may keep his slot = replace-in-slot); any invalid existing ID refuses the run before writing.
  `--range` cannot be combined with `--library` (no arbitrary integer fallback). On a successful real
  run it writes the allocated IDs back to the manifests and the `slots_<season>.json` receipt under
  the portrait root (same shape as `tools.portrait_slots apply`); `--dry-run` writes nothing.
- `--slots FILE` reads a precomputed slots receipt JSON (`{"rows": [...]}` or a list of rows) or a pack
  `portrait_manifest.csv` (columns include `portrait_id` and `player_key`), and installs each approved
  portrait with the slot assigned to its `player_key`; a portrait without a slot is reported under
  `needs_id`. `--library FILE --snapshot SNAP` is required too (audit-cp F1), and every slot gets the
  same fail-closed checks as library mode: library membership, not `blocked_ids`, outside the coach
  block, not generic/shared, not a live coach or another live player, and not an ID carried by another
  key, class manifest or earlier pack. A slot that differs from the ID the manifest already carries is
  refused unless `--reassign` is explicit; a reassignment drops the old pack-CSV row and old DDS so the
  pack carries one row per key. Malformed files, duplicate keys/IDs are refused before any write.
  `--slots` performs no allocation and cannot be combined with `--range`.

All modes are offline and pure Python/PIL/NumPy: no DB, PC, Madden or network.

Framing uses the converter's legacy 5% headroom / 3% side margin (`frame_profile`, CLI
`--frame-profile NAME`) by default: the `madden_portrait` profile is PROVISIONAL (derived from
`P8_15_ONE_PORTRAIT_SPIKE.md` §4 item 5: vanilla `plpo_CokerJalen` spans y=88..512 on 512x512, ~17%
headroom) and is refused while `measured` is False in `headshots/portrait_converter/framing.py`
(PORTRAIT_PIPELINE_PLAN §2.6, Q5/R6; audit-cp F3/M-5218). Once the Wave-0 vanilla export
measurement lands and flips `measured`, pass `frame_profile="madden_portrait"` explicitly.

The run is idempotent: a second run installs nothing new, allocates nothing, and leaves
`portrait_manifest.csv` byte-identical. `--dry-run` prints the plan and writes nothing (no DDS, no
CSV, no manifest change, no receipt).

    python3 -m headshots.portraits.install --class-season 2030 [--range 6000-6200] [--dry-run]
                                           [--dds-root DIR] [--frame-profile NAME]
    python3 -m headshots.portraits.install --class-season 2030 --library FILE --snapshot SNAP
                                           [--reserve FILE ...] [--limit N] [--dry-run]
    python3 -m headshots.portraits.install --class-season 2030 --library FILE --snapshot SNAP
                                           --slots FILE [--reassign] [--dry-run]
    python3 -m headshots.portraits.install --season-source --season 2035 --library FILE --snapshot SNAP
                                           [--reserve FILE ...] [--local-only] [--dry-run]
                                           [--dds-root DIR] [--frame-profile NAME]

The seasonal mode (`--season-source --season N`, SEASONAL_PORTRAIT_PLAN §2.8) reads the approved
year-keyed season manifests through `season_store.iter_season`, never allocates or changes a portrait
ID (Q7), refuses non-release-eligible rows unless `--local-only` is explicit, validates every slot
the same fail-closed way, and writes `pack_season_<N>/<portrait_id>.dds` plus a
`portrait_id,dds_file,player_key,name,season` CSV and a `season_install_<N>.json` receipt. It never
builds or installs an `.fbmod` (Q2 gate).

Env: MU_PORTRAIT_DIR (the portrait tree; default `<repo>/data/portraits`), read through `store`.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping

from headshots.portrait_converter.converter import to_portrait
from headshots.portrait_converter.framing import DEFAULT_FRAME_PROFILE, resolve_framing_profile
from headshots.portraits import season_store, store
from tools import portrait_pack, portrait_slots
from tools.portrait_slots import PortraitSlotsError

REPO_ROOT = Path(__file__).resolve().parents[2]
#: Where the player packs live, relative to the DDS root: data/headshots/dds/players.
PLAYERS_DDS_SUBPATH = Path("data") / "headshots" / "dds" / "players"
#: The DDS root by default is the repo root, so the pack lands beside the coach packs.
DEFAULT_DDS_ROOT = REPO_ROOT
#: The reviewed result (plan §2.6): the image the install converts.
PORTRAIT_NAME = "portrait.png"
MANIFEST_NAME = "portrait_manifest.csv"
#: The coach pack's first columns, then the player's name (§2.9).
MANIFEST_COLUMNS = ("portrait_id", "dds_file", "player_key", "name")
#: The seasonal pack adds the league season as a fifth column (SEASONAL_PORTRAIT_PLAN §2.8).
SEASON_MANIFEST_COLUMNS = ("portrait_id", "dds_file", "player_key", "name", "season")
#: Marker file written into `pack_season_<N>/` when an install is `--local-only` (Q6); the season
#: pack builder refuses it unless it is explicitly building a local-only pack (F4).
LOCAL_ONLY_MARKER = "LOCAL_ONLY"
#: Spike A §4.2: coaches and players share one portrait library, so this block is never allocated.
COACH_PORTRAIT_RANGE = (5324, 5484)
TEXTURE_SIZE = 512
TEXTURE_FORMAT = "DDS_BC3"


# --- paths and the gate ---------------------------------------------------------------------------
def players_root(dds_root: Path | str = DEFAULT_DDS_ROOT) -> Path:
    """The players' DDS tree under one root: `<root>/data/headshots/dds/players`."""
    return Path(dds_root) / PLAYERS_DDS_SUBPATH


def pack_dir(season: int | str, dds_root: Path | str = DEFAULT_DDS_ROOT) -> Path:
    """The pack folder for a season: `<dds_root>/data/headshots/dds/players/pack_<N>`."""
    return players_root(dds_root) / f"pack_{int(season)}"


def season_pack_dir(season: int | str, dds_root: Path | str = DEFAULT_DDS_ROOT) -> Path:
    """The seasonal pack folder: `<dds_root>/data/headshots/dds/players/pack_season_<N>`.

    Starts with `pack_` on purpose so `tools.portrait_slots.pack_manifest_owners` (scanning
    `pack_*/portrait_manifest.csv`) and `_pack_manifest_ids` see it automatically.
    """
    number = season_store.validate_season(season)
    return players_root(dds_root) / f"pack_season_{number}"


def installable(manifest: Mapping[str, Any]) -> bool:
    """Whether a portrait may be installed: `qa.eyeball == "ok"`, or an explicit `approved is True`.

    A rejected portrait, and one nobody has reviewed, is never installed. `approved is True` is
    strict on purpose: a truthy string is not an approval.
    """
    if not isinstance(manifest, Mapping):
        return False
    qa = manifest.get("qa") if isinstance(manifest.get("qa"), Mapping) else {}
    return qa.get("eyeball") == "ok" or manifest.get("approved") is True


def season_installable(manifest: Mapping[str, Any]) -> bool:
    """Whether a season manifest may be installed: an approved schema-v1 `season_portrait`.

    Strict on purpose (plan §0 S3, §2.2, §2.8): the manifest must be a season manifest
    (`kind == "season_portrait"`, `schema_version == 1`) whose `approval` mapping carries
    `eyeball == "ok"` and an explicit `approved is True`. A rejected or unreviewed row, a class/base
    manifest, and a truthy string are all refused.
    """
    if not isinstance(manifest, Mapping):
        return False
    if manifest.get("kind") != season_store.SEASON_MANIFEST_KIND:
        return False
    version = manifest.get("schema_version")
    if isinstance(version, bool) or version != season_store.SCHEMA_VERSION:
        return False
    approval = manifest.get("approval")
    if not isinstance(approval, Mapping):
        return False
    return approval.get("eyeball") == "ok" and approval.get("approved") is True


# --- ids ------------------------------------------------------------------------------------------
def _as_id(value: Any) -> int | None:
    """A stored portrait ID as a positive integer, or `None` when there is effectively none."""
    if value is None or value == "":
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _in_coach_range(portrait_id: int) -> bool:
    start, end = COACH_PORTRAIT_RANGE
    return start <= int(portrait_id) <= end


def _check_range(id_range: Any) -> tuple[int, int] | None:
    """`id_range` as an inclusive `(lo, hi)` pair, refusing a range that is inside the coach block."""
    if id_range is None:
        return None
    try:
        lo, hi = (int(id_range[0]), int(id_range[1]))
    except (TypeError, ValueError, IndexError):
        raise ValueError(f"install: id_range {id_range!r} is not a (lo, hi) pair") from None
    if lo < 1 or hi < 1:
        raise ValueError(f"install: id_range {lo}-{hi} must name positive portrait IDs")
    if lo > hi:
        raise ValueError(f"install: id_range {lo}-{hi} is empty")
    start, end = COACH_PORTRAIT_RANGE
    if lo >= start and hi <= end:
        raise ValueError(f"install: id_range {lo}-{hi} lies inside the coach portrait range "
                         f"{start}-{end}, which is never allocated (MADDEN_COACH_RECORDS.md §4.2)")
    return lo, hi


def _stored_ids() -> set[int]:
    """Every portrait ID the portrait tree already carries, across every class.

    Read straight from each `manifest.json` so a class not being installed still protects its IDs;
    a folder without a manifest, or a manifest that will not parse, is skipped rather than fatal.
    """
    root = store.portrait_root()
    if not root.is_dir():
        return set()
    used: set[int] = set()
    for folder in sorted(root.iterdir()):
        path = folder / store.MANIFEST_NAME
        if not folder.is_dir() or not path.is_file():
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                manifest = json.load(handle)
        except (OSError, ValueError) as exc:
            raise PortraitSlotsError(f"cannot read portrait manifest {path}: {exc}") from None
        if not isinstance(manifest, Mapping):
            raise PortraitSlotsError(f"portrait manifest {path} is not an object")
        raw = manifest.get("portrait_id")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        stored = _as_id(raw)
        if stored is None:
            raise PortraitSlotsError(
                f"portrait manifest {path}: portrait_id {raw!r} is not a positive integer")
        used.add(stored)
    return used


def _pack_manifest_ids(dds_root: Path | str) -> set[int]:
    """Every portrait ID named by an earlier `pack_*/portrait_manifest.csv` under the same DDS root."""
    base = Path(dds_root) / "data" / "headshots" / "dds"
    if not base.is_dir():
        return set()
    used: set[int] = set()
    for path in sorted(base.rglob(MANIFEST_NAME)):
        if not path.parent.name.startswith("pack_"):
            continue
        for row in _read_manifest(path):
            named = _as_id(row.get("portrait_id"))
            if named is not None:
                used.add(named)
    return used


def _used_ids(dds_root: Path | str) -> set[int]:
    """Every ID the allocator may not hand out: stored portraits, earlier packs and the coach block."""
    used = _stored_ids() | _pack_manifest_ids(dds_root)
    start, end = COACH_PORTRAIT_RANGE
    used.update(range(start, end + 1))
    return used


# --- the pack manifest ----------------------------------------------------------------------------
def _read_manifest(path: Path) -> list[dict]:
    """The rows of one pack manifest, or `[]` when there is no file yet."""
    if not path.is_file():
        return []
    with open(path, newline="", encoding="utf-8") as handle:
        return [row for row in csv.DictReader(handle)]


def _csv_text(rows: list[dict], columns: tuple[str, ...] = MANIFEST_COLUMNS) -> str:
    """The pack manifest as CSV text, in the coach pack's dialect (a `DictWriter`, `\\r\\n` rows)."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(columns), extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _merge_rows(existing: list[dict], new_rows: list[dict],
                columns: tuple[str, ...] = MANIFEST_COLUMNS) -> list[dict]:
    """The pack's rows: what was there before plus the new ones, one per ID, sorted by ID."""
    rows: dict[int, dict] = {}
    for row in existing:
        portrait_id = _as_id(row.get("portrait_id"))
        if portrait_id is not None:
            rows[portrait_id] = {name: row.get(name, "") for name in columns}
    for row in new_rows:
        rows[int(row["portrait_id"])] = {name: row.get(name, "") for name in columns}
    return [rows[key] for key in sorted(rows)]


def _write_manifest(path: Path, rows: list[dict],
                    columns: tuple[str, ...] = MANIFEST_COLUMNS) -> bool:
    """Write the pack manifest when its text changed; returns whether anything was written."""
    text = _csv_text(rows, columns)
    if path.is_file():
        try:
            if path.read_bytes().decode("utf-8") == text:
                return False
        except (OSError, UnicodeDecodeError):
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        handle.write(text)
    return True


# --- install --------------------------------------------------------------------------------------
def _season(season: Any) -> int:
    try:
        return int(season)
    except (TypeError, ValueError):
        raise ValueError(f"install: class season {season!r} is not a number") from None


# --- library and slots modes (P8-15, §2.5, U3) -----------------------------------------------------
def _reserve_paths(reserve: Any) -> tuple[Path, ...]:
    """Normalize `--reserve` (one path or an iterable of paths) to a tuple of paths."""
    if reserve is None:
        return ()
    if isinstance(reserve, (str, os.PathLike)):
        return (Path(reserve),)
    return tuple(Path(item) for item in reserve)


def _positive_id(value: Any, where: str) -> int:
    """A positive integer portrait ID (int or numeric string); refuse anything else."""
    if isinstance(value, bool):
        raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not a positive integer")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        if not text.isdigit():
            raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not a positive integer")
        number = int(text)
    else:
        raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not a positive integer")
    if number < 1:
        raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not a positive integer")
    return number


def _load_slots(path: Path | str) -> dict[str, int]:
    """Read a slots receipt JSON or pack `portrait_manifest.csv`; return `{player_key: portrait_id}`.

    Fail-closed: unreadable/malformed files, missing required fields, duplicate player keys, the same
    portrait ID assigned to two keys and any slot inside the coach block raise `PortraitSlotsError`.
    """
    target = Path(path)
    entries: list[tuple[str, Any]] = []
    label = f"slots {target}"
    if target.suffix.lower() == ".csv":
        try:
            with open(target, newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                fields = set(reader.fieldnames or [])
                missing = {"portrait_id", "player_key"} - fields
                if missing:
                    raise PortraitSlotsError(
                        f"{label}: CSV is missing column(s): {', '.join(sorted(missing))}")
                for index, row in enumerate(reader, start=2):
                    raw_key = row.get("player_key")
                    if raw_key is None or not str(raw_key).strip():
                        raise PortraitSlotsError(f"{label}: row {index} has no player_key")
                    raw_id = row.get("portrait_id")
                    if raw_id is None or not str(raw_id).strip():
                        raise PortraitSlotsError(f"{label}: row {index} has no portrait_id")
                    entries.append((str(raw_key).strip(), raw_id))
        except OSError as exc:
            raise PortraitSlotsError(f"cannot read {label}: {exc}") from None
    else:
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except OSError as exc:
            raise PortraitSlotsError(f"cannot read {label}: {exc}") from None
        except ValueError as exc:
            raise PortraitSlotsError(f"{label} is not JSON: {exc}") from None
        if isinstance(data, Mapping):
            rows = data.get("rows")
            if not isinstance(rows, list):
                raise PortraitSlotsError(f"{label}: 'rows' must be a list")
        elif isinstance(data, list):
            rows = data
        else:
            raise PortraitSlotsError(
                f"{label} must be a JSON object with 'rows' or a list of rows")
        for index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                raise PortraitSlotsError(f"{label}: row {index} must be an object")
            raw_key = row.get("player_key")
            if raw_key is None or not str(raw_key).strip():
                raise PortraitSlotsError(f"{label}: row {index} has no player_key")
            raw_id = row.get("portrait_id")
            if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()):
                raise PortraitSlotsError(f"{label}: row {index} has no portrait_id")
            entries.append((str(raw_key).strip(), raw_id))

    slots: dict[str, int] = {}
    id_owner: dict[int, str] = {}
    start, end = COACH_PORTRAIT_RANGE
    for key, raw_id in entries:
        portrait_id = _positive_id(raw_id, f"{label} ({key})")
        if key in slots:
            raise PortraitSlotsError(f"{label}: player_key {key!r} appears twice; a slot must be unique")
        if start <= portrait_id <= end:
            raise PortraitSlotsError(
                f"{label}: {key} is assigned portrait ID {portrait_id}, inside the coach portrait range "
                f"{start}-{end}; coaches and players share one portrait library (MADDEN_COACH_RECORDS.md §4.2)")
        if portrait_id in id_owner and id_owner[portrait_id] != key:
            raise PortraitSlotsError(
                f"{label}: portrait ID {portrait_id} is assigned to both {id_owner[portrait_id]} and "
                f"{key}; two portraits cannot share a face")
        slots[key] = portrait_id
        id_owner[portrait_id] = key
    return slots


def _load_library_mapping(library: Any) -> tuple[dict[int, str], set[int]]:
    """The library's `assets` and `blocked_ids` for per-slot validation (path or loaded mapping)."""
    if isinstance(library, Mapping):
        raw_assets = library.get("assets")
        if not isinstance(raw_assets, Mapping):
            raise PortraitSlotsError("library must be a path or the mapping returned by load_library")
        assets: dict[int, str] = {}
        for key, value in raw_assets.items():
            portrait_id = _positive_id(key, "library assets")
            if not isinstance(value, str) or not value.strip():
                raise PortraitSlotsError(
                    f"library assets: portrait_id {portrait_id} has no asset path")
            assets[portrait_id] = value.strip()
        blocked_raw = library.get("blocked_ids") or []
        if not isinstance(blocked_raw, (list, tuple, set, frozenset)):
            raise PortraitSlotsError("library blocked_ids must be a list")
        blocked = {_positive_id(value, "library blocked_ids") for value in blocked_raw}
        return assets, blocked
    try:
        loaded = portrait_pack.load_library(library)
    except portrait_pack.PortraitPackError as exc:
        raise PortraitSlotsError(str(exc)) from None
    return dict(loaded["assets"]), set(loaded["blocked_ids"])


def _pgid_text(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return value.strip() or None
    return str(value)


def _validate_slots_against_library(slot_map: Mapping[str, int], library: Any, snapshot: Any,
                                    manifests: Mapping[str, Mapping[str, Any]], *, dds_root: Path | str,
                                    reassign: bool = False,
                                    reserve_paths: tuple[Path, ...] = ()) -> None:
    """Fail-closed per-slot validation against the library, snapshot and stored/pack owners."""
    if library is None:
        raise PortraitSlotsError(
            "slots: --slots requires --library FILE and --snapshot SNAP so every slot is validated")
    assets, blocked = _load_library_mapping(library)
    snap = portrait_slots.load_snapshot(snapshot)
    player_refs, coach_refs = portrait_slots.snapshot_references(snap)
    owners: dict[int, set[str]] = {}
    for portrait_id, keys in portrait_slots.stored_portrait_owners().items():
        owners.setdefault(portrait_id, set()).update(keys)
    for portrait_id, keys in portrait_slots.pack_manifest_owners(dds_root).items():
        owners.setdefault(portrait_id, set()).update(
            key if key is not None else "<unknown pack row>" for key in keys)
    reserve = portrait_slots._collect_reserve_ids(dds_root=dds_root, reserve_paths=reserve_paths)
    start, end = COACH_PORTRAIT_RANGE
    for key in sorted(slot_map):
        portrait_id = int(slot_map[key])
        if start <= portrait_id <= end:
            raise PortraitSlotsError(
                f"slots: {key} is assigned portrait ID {portrait_id}, inside the coach portrait range "
                f"{start}-{end}")
        if portrait_id in blocked:
            raise PortraitSlotsError(
                f"slots: {key} is assigned portrait ID {portrait_id}, blocked by the library (blocked_ids)")
        asset = assets.get(portrait_id)
        if not asset:
            raise PortraitSlotsError(
                f"slots: {key} is assigned portrait ID {portrait_id}, which is not in the library")
        if portrait_slots.is_generic_asset(asset):
            raise PortraitSlotsError(
                f"slots: {key} is assigned portrait ID {portrait_id}, a generic/shared library asset; "
                "never overwritten")
        if portrait_id in coach_refs:
            raise PortraitSlotsError(
                f"slots: {key} is assigned portrait ID {portrait_id}, used by a live coach portrait; "
                "a player portrait cannot share a coach slot")
        holders = player_refs.get(portrait_id) or []
        if holders:
            manifest = manifests.get(key) or {}
            own_pgid = _pgid_text(manifest.get("pgid"))
            holder_pgids = [_pgid_text(holder.get("pgid")) for holder in holders]
            matches_own = (len(holders) == 1 and own_pgid is not None
                           and holder_pgids[0] == own_pgid)
            if not matches_own:
                shown = ", ".join(sorted({str(pgid) for pgid in holder_pgids if pgid is not None}))
                raise PortraitSlotsError(
                    f"slots: {key} is assigned portrait ID {portrait_id}, referenced by live player(s) "
                    f"(pgid {shown}) that are not this portrait's player")
        others = sorted(owner for owner in owners.get(portrait_id, set()) if owner != key)
        if others:
            raise PortraitSlotsError(
                f"slots: {key} is assigned portrait ID {portrait_id}, already carried by "
                f"{', '.join(others)}; two portraits cannot share a face")
        manifest = manifests.get(key) or {}
        current = _as_id(manifest.get("portrait_id"))
        if portrait_id in reserve and current != portrait_id:
            raise PortraitSlotsError(
                f"slots: {key} is assigned portrait ID {portrait_id}, which is reserved by another "
                "portrait, class or pack")
        if current is not None and current != portrait_id and not reassign:
            raise PortraitSlotsError(
                f"slots: {key} already carries portrait ID {current}; refusing to change it to "
                f"{portrait_id} without --reassign")
def _write_receipt(path: Path, payload: Mapping[str, Any]) -> bool:
    """Write a slots receipt deterministically when its text changed; returns whether it wrote."""
    text = json.dumps(payload, indent=2) + "\n"
    if path.is_file():
        try:
            if path.read_text(encoding="utf-8") == text:
                return False
        except (OSError, UnicodeDecodeError):
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)
    return True


def _write_plan_new(number: int, target: Path, manifest_path: Path, plan: list[dict],
                    report: dict, dry_run: bool, log_fn: Any, needs_id: list[str],
                    skipped_no_image: list[str], allocated: list[dict], needs_reason: str,
                    receipt: tuple[Path, Mapping[str, Any]] | None = None,
                    frame_profile: Any = DEFAULT_FRAME_PROFILE) -> dict:
    """Write a library/slots install plan: manifests, DDS, CSV and (library mode) the receipt."""
    if dry_run:
        if log_fn:
            for item in plan:
                log_fn(f"[portrait_install] would install {item['player_key']} as portrait "
                       f"{item['portrait_id']} -> {target / (str(item['portrait_id']) + '.dds')}")
            for key in needs_id:
                log_fn(f"[portrait_install] {key} has no portrait ID and {needs_reason}: nothing written for it")
            for key in skipped_no_image:
                log_fn(f"[portrait_install] no {PORTRAIT_NAME} for {key} yet: skipped")
        return report

    if not plan:
        if log_fn:
            log_fn(f"[portrait_install] season {number}: no approved portrait to install")
        return report

    existing = _read_manifest(manifest_path)
    new_rows: list[dict] = []
    written_ids: set[int] = set()
    for item in plan:
        portrait_id = int(item["portrait_id"])
        dds_file = f"{portrait_id}.dds"
        source = store.portrait_dir(str(item["player_key"])) / PORTRAIT_NAME
        try:
            data = source.read_bytes()
        except OSError:
            skipped_no_image.append(str(item["player_key"]))
            continue
        texture = to_portrait(data, width=TEXTURE_SIZE, height=TEXTURE_SIZE, fmt=TEXTURE_FORMAT,
                              frame_profile=frame_profile)
        destination = target / dds_file
        written = not (destination.is_file() and destination.read_bytes() == texture)
        if written:
            target.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(texture)
        if item.get("write_manifest"):
            manifest = store.load(str(item["player_key"]))
            manifest["portrait_id"] = portrait_id
            store.save(str(item["player_key"]), manifest)
        existing_row = any(_as_id(row.get("portrait_id")) == portrait_id for row in existing)
        if written or not existing_row:
            written_ids.add(portrait_id)
        new_rows.append({"portrait_id": str(portrait_id), "dds_file": dds_file,
                         "player_key": item["player_key"], "name": item["name"]})

    # A reassigned key keeps one CSV row: drop its old row(s) and any old DDS no row still names.
    new_id_by_key = {str(row["player_key"]): _as_id(row.get("portrait_id")) for row in new_rows}
    rekeyed_ids: set[int] = set()
    kept_existing: list[dict] = []
    for row in existing:
        row_key = str(row.get("player_key") or "")
        row_id = _as_id(row.get("portrait_id"))
        new_id = new_id_by_key.get(row_key)
        if new_id is not None and row_id != new_id:
            if row_id is not None:
                rekeyed_ids.add(row_id)
            continue
        kept_existing.append(row)
    merged = _merge_rows(kept_existing, new_rows)
    merged_ids = {_as_id(row.get("portrait_id")) for row in merged}
    for old_id in rekeyed_ids:
        if old_id is not None and old_id not in merged_ids:
            old_dds = target / f"{old_id}.dds"
            if old_dds.is_file():
                old_dds.unlink()
    _write_manifest(manifest_path, merged)
    if receipt is not None:
        _write_receipt(receipt[0], receipt[1])
    installed = len(written_ids)
    report["installed"] = installed
    report["manifest"] = str(manifest_path) if manifest_path.is_file() else None
    if log_fn:
        log_fn(f"[portrait_install] season {number}: installed {installed} portrait(s) -> {manifest_path}")
        if needs_id:
            log_fn(f"[portrait_install] no ID and {needs_reason}: {', '.join(needs_id)}")
        for entry in allocated:
            log_fn(f"[portrait_install] allocated portrait {entry['portrait_id']} to {entry['player_key']}")
    return report


def _install_library(number: int, root: Path, dry_run: bool, log_fn: Any, *, library: Any,
                     snapshot: Any, reserve_paths: tuple[Path, ...], limit: Any,
                     frame_profile: Any = DEFAULT_FRAME_PROFILE) -> dict:
    """Install a class using U2's existing-library allocator (`--library`, `--snapshot`)."""
    allocation = portrait_slots.plan_allocations(
        number, library, snapshot, reserve_paths=reserve_paths, limit=limit, dds_root=root,
    )
    allocated_by_key = {str(row["player_key"]): int(row["portrait_id"])
                        for row in allocation["allocated"]}
    kept_by_key = {str(row["player_key"]): int(row["portrait_id"])
                   for row in allocation["kept"]}

    target = pack_dir(number, root)
    manifest_path = target / MANIFEST_NAME
    rows = store.iter_class(number)
    skipped_unapproved = 0
    skipped_no_image: list[str] = []
    needs_id: list[str] = []
    allocated: list[dict] = []
    plan: list[dict] = []
    for manifest in rows:
        key = str(manifest.get("player_key") or "")
        if not installable(manifest):
            skipped_unapproved += 1
            continue
        if not (store.portrait_dir(key) / PORTRAIT_NAME).is_file():
            skipped_no_image.append(key)
            continue
        name = str(manifest.get("name") or "")
        if key in allocated_by_key:
            portrait_id = allocated_by_key[key]
            allocated.append({"player_key": key, "portrait_id": portrait_id})
            plan.append({"manifest": manifest, "player_key": key, "portrait_id": portrait_id,
                         "name": name, "write_manifest": True})
        elif key in kept_by_key:
            plan.append({"manifest": manifest, "player_key": key,
                         "portrait_id": kept_by_key[key], "name": name, "write_manifest": False})
        else:
            needs_id.append(key)

    report = {
        "season": number,
        "installed": len(plan) if dry_run else 0,
        "skipped_unapproved": skipped_unapproved,
        "needs_id": needs_id,
        "allocated": allocated,
        "pack_dir": str(target),
        "manifest": str(manifest_path) if manifest_path.is_file() else None,
        "dry_run": bool(dry_run),
        "skipped_no_image": skipped_no_image,
    }
    receipt = None
    if not dry_run:
        receipt_path = Path(store.portrait_root()) / f"{portrait_slots.RECEIPT_PREFIX}{number}.json"
        receipt = (receipt_path, {"season": number, "rows": allocation["rows"]})
    return _write_plan_new(number, target, manifest_path, plan, report, dry_run, log_fn, needs_id,
                           skipped_no_image, allocated, "no eligible library slot", receipt=receipt,
                           frame_profile=frame_profile)


def _install_slots(number: int, root: Path, dry_run: bool, log_fn: Any, *, slots: Any,
                   library: Any, snapshot: Any, reassign: bool = False,
                   frame_profile: Any = DEFAULT_FRAME_PROFILE) -> dict:
    """Install a class from a precomputed slots file (`--slots` receipt JSON or pack CSV)."""
    slot_map = _load_slots(slots)
    rows = store.iter_class(number)
    class_by_key = {str(manifest.get("player_key") or ""): manifest for manifest in rows}
    _validate_slots_against_library(slot_map, library, snapshot, class_by_key, dds_root=root,
                                    reassign=reassign)

    target = pack_dir(number, root)
    manifest_path = target / MANIFEST_NAME
    skipped_unapproved = 0
    skipped_no_image: list[str] = []
    needs_id: list[str] = []
    allocated: list[dict] = []
    plan: list[dict] = []
    for manifest in rows:
        key = str(manifest.get("player_key") or "")
        if not installable(manifest):
            skipped_unapproved += 1
            continue
        if not (store.portrait_dir(key) / PORTRAIT_NAME).is_file():
            skipped_no_image.append(key)
            continue
        if key not in slot_map:
            needs_id.append(key)
            continue
        portrait_id = int(slot_map[key])
        current = _as_id(manifest.get("portrait_id"))
        write_manifest = current != portrait_id
        if write_manifest:
            allocated.append({"player_key": key, "portrait_id": portrait_id})
        plan.append({"manifest": manifest, "player_key": key, "portrait_id": portrait_id,
                     "name": str(manifest.get("name") or ""), "write_manifest": write_manifest,
                     "previous_id": current})

    report = {
        "season": number,
        "installed": len(plan) if dry_run else 0,
        "skipped_unapproved": skipped_unapproved,
        "needs_id": needs_id,
        "allocated": allocated,
        "pack_dir": str(target),
        "manifest": str(manifest_path) if manifest_path.is_file() else None,
        "dry_run": bool(dry_run),
        "skipped_no_image": skipped_no_image,
    }
    return _write_plan_new(number, target, manifest_path, plan, report, dry_run, log_fn, needs_id,
                           skipped_no_image, allocated, "no slot in --slots",
                           frame_profile=frame_profile)


# --- seasonal install (SEASONAL_PORTRAIT_PLAN §2.8) ----------------------------------------------
def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_receipt(path: Path) -> dict:
    """The previous seasonal install receipt, or `{}` when absent/unreadable (only a cache)."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def install_season(season: Any, *, dds_root: Path | str | None = None, library: Any = None,
                   snapshot: Any = None, reserve: Any = None, dry_run: bool = False,
                   local_only: bool = False, frame_profile: Any = DEFAULT_FRAME_PROFILE,
                   log_fn: Any = print) -> dict:
    """Install one season's approved year-keyed portraits as `pack_season_<season>` (plan §2.8).

    Reads every readable season manifest of `season` through `season_store.iter_season(season)` and
    keeps only `season_installable` rows (schema-v1 `season_portrait`, `approval.eyeball == "ok"`,
    `approval.approved is True`); unapproved/rejected rows are counted under `skipped_unapproved`.

    A portrait ID is never allocated and never changed here (Q7): each row must already carry the
    positive `portrait_id` the base slot allocator gave its player; a missing/zero ID is reported
    under `needs_id` and nothing is written for it. `library` and `snapshot` are required and every
    slot is validated with `_validate_slots_against_library` (library membership, coach block,
    `blocked_ids`, generic/shared refused, live coach/other live player refused, duplicate/owner and
    fixed-slot refused) before any write; duplicate `player_key`/`portrait_id` are refused too.

    `release_eligible` must be `True` (Q6): a row whose flag is explicitly `False` is refused and
    counted under `refused_not_release_eligible` unless `local_only=True` is passed explicitly, in
    which case it is installed and the report/receipt carries `local_only: true` (the `LOCAL_ONLY`
    marker is written before the first DDS/CSV file, and cleared by a later non-local-only install). An unknown/missing
    eligibility flag is always refused. A local-only pack is never a released `.fbmod`; this function
    never builds or installs a pack (Q2 gate).

    The approved `seasons/<YYYY>/portrait.png` bytes are converted with the real
    `to_portrait(..., width=512, height=512, fmt="DDS_BC3", frame_profile=frame_profile)` into
    `<pack_season_<season>>/<portrait_id>.dds`; `portrait_manifest.csv` has the columns
    `portrait_id,dds_file,player_key,name,season`, sorted by `portrait_id`. Framing defaults to
    `legacy`; explicit `madden_portrait` is refused while `framing.measured` is False (Q5). The base
    manifest/tree is never modified, no save/DB is touched, and the run is idempotent (a second run
    reconverts no unchanged DDS and leaves the CSV and receipt byte-identical). `dry_run` prints the
    plan and writes nothing.
    """
    number = season_store.validate_season(season)
    # Fail-closed framing profile check before any write or conversion (Q5 default legacy).
    resolve_framing_profile(frame_profile)
    root = Path(dds_root) if dds_root is not None else DEFAULT_DDS_ROOT
    if library is None:
        raise ValueError("install: --season-source requires --library FILE and --snapshot SNAP so "
                         "every season slot is validated against the library and live holders")
    if snapshot is None:
        raise ValueError("install: --library requires --snapshot SNAP")
    reserve_paths = _reserve_paths(reserve)

    target = season_pack_dir(number, root)
    manifest_path = target / MANIFEST_NAME
    receipt_path = Path(store.portrait_root()) / f"season_install_{number}.json"

    skipped_unapproved = 0
    skipped_no_image: list[str] = []
    sha_mismatch: list[str] = []
    needs_id: list[str] = []
    refused_not_release_eligible: list[str] = []
    candidates: list[dict] = []
    seen_keys: set[str] = set()
    seen_ids: dict[int, str] = {}

    for manifest in season_store.iter_season(number):
        key = str(manifest.get("player_key") or "")
        if not season_installable(manifest):
            skipped_unapproved += 1
            continue
        if key in seen_keys:
            raise ValueError(f"install: season {number}: duplicate player_key {key!r}")
        seen_keys.add(key)
        eligible = manifest.get("release_eligible")
        if eligible is not True:
            if not local_only or eligible is not False:
                refused_not_release_eligible.append(key)
                continue
        raw_id = manifest.get("portrait_id")
        if isinstance(raw_id, bool):
            raise PortraitSlotsError(
                f"install: season {number}: {key} portrait_id {raw_id!r} is not a positive integer")
        portrait_id = _as_id(raw_id)
        if portrait_id is None:
            if raw_id not in (None, "", 0, "0"):
                raise PortraitSlotsError(
                    f"install: season {number}: {key} portrait_id {raw_id!r} is not a positive integer")
            needs_id.append(key)
            continue
        if _in_coach_range(portrait_id):
            raise PortraitSlotsError(
                f"install: season {number}: {key} already carries portrait ID {portrait_id}, inside the "
                f"coach portrait range {COACH_PORTRAIT_RANGE[0]}-{COACH_PORTRAIT_RANGE[1]}")
        if portrait_id in seen_ids:
            raise ValueError(
                f"install: season {number}: {key} and {seen_ids[portrait_id]} both carry portrait ID "
                f"{portrait_id}; two portraits cannot share a face")
        seen_ids[portrait_id] = key
        candidates.append({"manifest": manifest, "player_key": key, "portrait_id": portrait_id,
                           "name": str(manifest.get("name") or "")})

    # Validate every slot against the library/snapshot/owners before any conversion or write.
    if candidates:
        slot_map = {item["player_key"]: item["portrait_id"] for item in candidates}
        manifests_by_key = {item["player_key"]: item["manifest"] for item in candidates}
        _validate_slots_against_library(slot_map, library, snapshot, manifests_by_key,
                                        dds_root=root, reassign=False, reserve_paths=reserve_paths)

    plan: list[dict] = []
    for item in candidates:
        portrait_path = season_store.season_portrait_path(item["player_key"], number)
        if not portrait_path.is_file():
            skipped_no_image.append(item["player_key"])
            continue
        expected_sha = item["manifest"].get("portrait_sha256")
        try:
            actual_sha = _sha256_bytes(portrait_path.read_bytes())
        except OSError:
            skipped_no_image.append(item["player_key"])
            continue
        if not isinstance(expected_sha, str) or not expected_sha or actual_sha != expected_sha:
            sha_mismatch.append(item["player_key"])
            continue
        item["portrait_sha256"] = actual_sha
        plan.append(item)

    report = {
        "season": number,
        "installed": len(plan) if dry_run else 0,
        "skipped_unapproved": skipped_unapproved,
        "needs_id": needs_id,
        "refused_not_release_eligible": refused_not_release_eligible,
        "local_only": bool(local_only),
        "pack_dir": str(target),
        "manifest": str(manifest_path) if manifest_path.is_file() else None,
        "dry_run": bool(dry_run),
        "skipped_no_image": skipped_no_image,
        "sha_mismatch": sha_mismatch,
        "receipt": str(receipt_path) if receipt_path.is_file() else None,
    }
    if dry_run:
        if log_fn:
            for item in plan:
                log_fn(f"[portrait_install] would install {item['player_key']} as portrait "
                       f"{item['portrait_id']} -> {target / (str(item['portrait_id']) + '.dds')}")
            for key in needs_id:
                log_fn(f"[portrait_install] {key} has no portrait ID; nothing written for it")
            for key in refused_not_release_eligible:
                log_fn(f"[portrait_install] {key} is not release-eligible and --local-only was not "
                       "passed: nothing written for it")
            for key in skipped_no_image:
                log_fn(f"[portrait_install] no {PORTRAIT_NAME} for {key} yet: skipped")
            for key in sha_mismatch:
                log_fn(f"[portrait_install] {key} approved portrait sha256 does not match its "
                       "manifest: skipped")
        return report

    existing = _read_manifest(manifest_path)
    if not plan and not existing:
        if log_fn:
            log_fn(f"[portrait_install] season {number}: no approved portrait to install")
            if needs_id:
                log_fn(f"[portrait_install] no ID: {', '.join(needs_id)}")
        report["installed"] = 0
        report["manifest"] = str(manifest_path) if manifest_path.is_file() else None
        report["receipt"] = str(receipt_path) if receipt_path.is_file() else None
        return report

    # N-4: write the LOCAL_ONLY marker before any DDS or CSV file so a crash mid-install never
    # leaves an unmarked local-only pack. A later non-local-only reinstall removes it below.
    marker_path = target / LOCAL_ONLY_MARKER
    if local_only:
        target.mkdir(parents=True, exist_ok=True)
        marker_path.write_text("local_only=%d\nseason=%d\n" % (1, number), encoding="utf-8")

    previous_receipt = _read_receipt(receipt_path)
    previous_rows: dict[tuple[str, int], Mapping[str, Any]] = {}
    for row in previous_receipt.get("rows") or []:
        if not isinstance(row, Mapping):
            continue
        prev_key = str(row.get("player_key") or "")
        prev_id = _as_id(row.get("portrait_id"))
        if prev_key and prev_id is not None:
            previous_rows[(prev_key, prev_id)] = row

    new_rows: list[dict] = []
    written_ids: set[int] = set()
    receipt_rows: list[dict] = []
    for item in plan:
        portrait_id = int(item["portrait_id"])
        key = str(item["player_key"])
        source = season_store.season_portrait_path(key, number)
        try:
            data = source.read_bytes()
        except OSError:
            skipped_no_image.append(key)
            continue
        source_sha = _sha256_bytes(data)
        if item.get("portrait_sha256") and source_sha != item["portrait_sha256"]:
            sha_mismatch.append(key)
            continue
        destination = target / f"{portrait_id}.dds"
        texture: bytes | None = None
        prev = previous_rows.get((key, portrait_id))
        if prev and prev.get("source_sha256") == source_sha and destination.is_file():
            try:
                current_bytes = destination.read_bytes()
            except OSError:
                current_bytes = None
            if current_bytes is not None and prev.get("dds_sha256") == _sha256_bytes(current_bytes):
                texture = current_bytes
        if texture is None:
            texture = to_portrait(data, width=TEXTURE_SIZE, height=TEXTURE_SIZE, fmt=TEXTURE_FORMAT,
                                  frame_profile=frame_profile)
        written = not (destination.is_file() and destination.read_bytes() == texture)
        if written:
            target.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(texture)
        existing_row = any(_as_id(row.get("portrait_id")) == portrait_id
                           and str(row.get("player_key") or "") == key for row in existing)
        if written or not existing_row:
            written_ids.add(portrait_id)
        new_rows.append({"portrait_id": str(portrait_id), "dds_file": f"{portrait_id}.dds",
                         "player_key": key, "name": item["name"], "season": str(number)})
        receipt_rows.append({"portrait_id": portrait_id, "player_key": key, "name": item["name"],
                             "season": number, "source_sha256": source_sha,
                             "dds_sha256": _sha256_bytes(texture)})

    # Rows for a key no longer in this run (or a changed ID) are stale: drop the row and its DDS.
    new_id_by_key = {str(row["player_key"]): int(row["portrait_id"]) for row in new_rows}
    kept_existing: list[dict] = []
    stale_ids: set[int] = set()
    for row in existing:
        row_key = str(row.get("player_key") or "")
        row_id = _as_id(row.get("portrait_id"))
        new_id = new_id_by_key.get(row_key)
        if new_id is not None and row_id == new_id:
            kept_existing.append(row)
            continue
        if row_id is not None:
            stale_ids.add(row_id)
    merged = _merge_rows(kept_existing, new_rows, SEASON_MANIFEST_COLUMNS)
    merged_ids = {_as_id(row.get("portrait_id")) for row in merged}
    for old_id in stale_ids:
        if old_id is not None and old_id not in merged_ids:
            old_dds = target / f"{old_id}.dds"
            if old_dds.is_file():
                old_dds.unlink()

    _write_manifest(manifest_path, merged, SEASON_MANIFEST_COLUMNS)
    if not local_only and marker_path.is_file():
        marker_path.unlink()
    receipt_payload = {
        "season": number,
        "local_only": bool(local_only),
        "pack_dir": str(target),
        "rows": sorted(receipt_rows, key=lambda row: row["portrait_id"]),
    }
    _write_receipt(receipt_path, receipt_payload)
    installed = len(written_ids)
    report["installed"] = installed
    report["manifest"] = str(manifest_path) if manifest_path.is_file() else None
    report["receipt"] = str(receipt_path) if receipt_path.is_file() else None
    if log_fn:
        log_fn(f"[portrait_install] season {number}: installed {installed} portrait(s) -> {manifest_path}")
        if local_only:
            log_fn(f"[portrait_install] season {number}: local-only pack (never a released .fbmod)")
        if needs_id:
            log_fn(f"[portrait_install] no ID: {', '.join(needs_id)}")
        if refused_not_release_eligible:
            log_fn(f"[portrait_install] not release-eligible: "
                   f"{', '.join(refused_not_release_eligible)}")
        if sha_mismatch:
            log_fn(f"[portrait_install] sha mismatch: {', '.join(sha_mismatch)}")
    return report


def install(season: Any, *, id_range: tuple[int, int] | None = None, dry_run: bool = False,
            dds_root: Path | str | None = None, log_fn: Any = print, library: Any = None,
            snapshot: Any = None, reserve: Any = None, slots: Any = None,
            limit: Any = None, frame_profile: Any = DEFAULT_FRAME_PROFILE,
            reassign: bool = False) -> dict:
    """Install the class's approved portraits as a DDS pack; return the report (plan §2.9).

    For every portrait of `store.iter_class(season)` that `installable` accepts: convert
    `portrait.png` to a 512x512 BC3 texture, write `<pack_dir>/<portrait_id>.dds`, and add a row to the
    pack's `portrait_manifest.csv`. A portrait without an ID is given the lowest free integer of
    `id_range` (inclusive, never an ID an earlier pack manifest names and never one in the coach
    block), and that ID is written back to the portrait's manifest; with no `id_range` it is reported
    under `needs_id` and nothing is written for it.

    `library` (with `snapshot`, optional `reserve` paths and `limit`) switches to the existing-library
    allocator (`tools.portrait_slots.plan_allocations`), validates every existing ID against the
    library/snapshot, writes the allocated IDs back to the manifests and the `slots_<season>.json`
    receipt, and refuses `id_range`. `slots` reads a precomputed slots receipt JSON or pack
    `portrait_manifest.csv` and installs the slot assigned to each `player_key`; it requires `library`
    and `snapshot`, applies the same library/live/owner safety checks as library mode, refuses a
    changed slot for a key that already has an ID unless `reassign=True` (`--reassign`), and refuses
    `id_range`, `reserve` and `limit`.

    `frame_profile` selects the 512x512 framing profile passed to `to_portrait`: the converter's
    legacy 5% headroom / 3% side margin framing by default (`"legacy"`/`"default"`/`"none"`/`None`),
    or `"madden_portrait"` explicitly once measured (PROVISIONAL constants pending the Wave-0
    vanilla export measurement, plan §2.6; refused while `framing.measured` is False); an unknown
    name raises `ValueError` before any write.

    The report is `{season, installed, skipped_unapproved, needs_id, allocated, pack_dir, manifest,
    dry_run, skipped_no_image}`: `installed` counts the portraits this run added or refreshed in the
    pack (the number it would install, on a dry run), `skipped_unapproved` the class's rejected and
    unreviewed rows, `needs_id` the installable keys left without an ID, `allocated` the
    `{player_key, portrait_id}` pairs handed out now, and `skipped_no_image` the approved keys with no
    `portrait.png` to convert yet.

    Idempotent: a second run converts nothing that is already current, allocates nothing and leaves
    the pack manifest byte-identical. `dry_run` prints the plan and writes nothing.
    """
    number = _season(season)
    # Validate the framing profile before any allocation or write (fail-closed, unknown -> ValueError).
    resolve_framing_profile(frame_profile)
    root = Path(dds_root) if dds_root is not None else DEFAULT_DDS_ROOT
    target = pack_dir(number, root)
    manifest_path = target / MANIFEST_NAME
    limits = _check_range(id_range)
    reserve_paths = _reserve_paths(reserve)
    if library is not None and snapshot is None:
        raise ValueError("install: --library requires --snapshot SNAP")
    if library is None:
        if snapshot is not None:
            raise ValueError("install: --snapshot requires --library")
        if reserve_paths:
            raise ValueError("install: --reserve requires --library")
        if limit is not None:
            raise ValueError("install: --limit requires --library")
    if slots is not None:
        if limits is not None:
            raise ValueError("install: --range cannot be combined with --slots; a slots file assigns "
                             "the portrait IDs explicitly")
        if limit is not None:
            raise ValueError("install: --limit cannot be combined with --slots")
        if reserve_paths:
            raise ValueError("install: --reserve cannot be combined with --slots")
        if library is None:
            raise ValueError("install: --slots requires --library FILE and --snapshot SNAP so every "
                             "slot is validated against the library and live holders")
        return _install_slots(number, root, dry_run, log_fn, slots=slots, library=library,
                              snapshot=snapshot, reassign=reassign, frame_profile=frame_profile)
    if reassign:
        raise ValueError("install: --reassign requires --slots")
    if library is not None:
        if limits is not None:
            raise ValueError("install: --range cannot be combined with --library; library allocation "
                             "uses only existing eligible library IDs")
        return _install_library(number, root, dry_run, log_fn, library=library, snapshot=snapshot,
                                reserve_paths=reserve_paths, limit=limit, frame_profile=frame_profile)

    rows = store.iter_class(number)
    used = _used_ids(root)

    # Pre-flight: an existing ID must be usable and unique before anything is written.
    claimed: dict[int, str] = {}
    for manifest in rows:
        if not installable(manifest):
            continue
        key = str(manifest.get("player_key") or "")
        portrait_id = _as_id(manifest.get("portrait_id"))
        if portrait_id is None:
            continue
        if _in_coach_range(portrait_id):
            raise ValueError(f"install: {key} already carries portrait ID {portrait_id}, inside the "
                             f"coach portrait range {COACH_PORTRAIT_RANGE[0]}-{COACH_PORTRAIT_RANGE[1]}; "
                             "give it an ID from the player range")
        if portrait_id in claimed:
            raise ValueError(f"install: {key} and {claimed[portrait_id]} both carry portrait ID "
                             f"{portrait_id}; two portraits cannot share a face")
        claimed[portrait_id] = key
        used.add(portrait_id)

    allocator = iter(range(limits[0], limits[1] + 1)) if limits is not None else iter(())

    def take_id() -> int | None:
        """The lowest free ID of the requested range, skipping used IDs and the coach block."""
        if limits is None:
            return None
        for candidate in allocator:
            if candidate not in used:
                used.add(candidate)
                return candidate
        return None

    skipped_unapproved = 0
    skipped_no_image: list[str] = []
    needs_id: list[str] = []
    allocated: list[dict] = []
    plan: list[dict] = []
    for manifest in rows:
        key = str(manifest.get("player_key") or "")
        if not installable(manifest):
            skipped_unapproved += 1
            continue
        if not (store.portrait_dir(key) / PORTRAIT_NAME).is_file():
            skipped_no_image.append(key)
            continue
        portrait_id = _as_id(manifest.get("portrait_id"))
        is_new = portrait_id is None
        if is_new:
            portrait_id = take_id()
            if portrait_id is None:
                needs_id.append(key)
                continue
            allocated.append({"player_key": key, "portrait_id": portrait_id})
        plan.append({"manifest": manifest, "player_key": key, "portrait_id": portrait_id,
                     "name": str(manifest.get("name") or ""), "new_id": is_new})

    report = {
        "season": number,
        "installed": len(plan) if dry_run else 0,
        "skipped_unapproved": skipped_unapproved,
        "needs_id": needs_id,
        "allocated": allocated,
        "pack_dir": str(target),
        "manifest": str(manifest_path) if manifest_path.is_file() else None,
        "dry_run": bool(dry_run),
        "skipped_no_image": skipped_no_image,
    }
    if dry_run:
        if log_fn:
            for item in plan:
                log_fn(f"[portrait_install] would install {item['player_key']} as portrait "
                       f"{item['portrait_id']} -> {target / (str(item['portrait_id']) + '.dds')}")
            for key in needs_id:
                log_fn(f"[portrait_install] {key} has no portrait ID and no --range: nothing written for it")
            for key in skipped_no_image:
                log_fn(f"[portrait_install] no {PORTRAIT_NAME} for {key} yet: skipped")
        return report

    if not plan:
        if log_fn:
            log_fn(f"[portrait_install] season {number}: no approved portrait to install")
        return report

    existing = _read_manifest(manifest_path)
    new_rows: list[dict] = []
    written_ids: set[int] = set()
    for item in plan:
        portrait_id = int(item["portrait_id"])
        dds_file = f"{portrait_id}.dds"
        source = store.portrait_dir(str(item["player_key"])) / PORTRAIT_NAME
        try:
            data = source.read_bytes()
        except OSError:
            skipped_no_image.append(str(item["player_key"]))
            continue
        texture = to_portrait(data, width=TEXTURE_SIZE, height=TEXTURE_SIZE, fmt=TEXTURE_FORMAT,
                              frame_profile=frame_profile)
        destination = target / dds_file
        written = not (destination.is_file() and destination.read_bytes() == texture)
        if written:
            target.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(texture)
        if item["new_id"]:
            manifest = store.load(str(item["player_key"]))
            manifest["portrait_id"] = portrait_id
            store.save(str(item["player_key"]), manifest)
        existing_row = any(_as_id(row.get("portrait_id")) == portrait_id for row in existing)
        if written or not existing_row:
            written_ids.add(portrait_id)
        new_rows.append({"portrait_id": str(portrait_id), "dds_file": dds_file,
                         "player_key": item["player_key"], "name": item["name"]})

    merged = _merge_rows(existing, new_rows)
    _write_manifest(manifest_path, merged)
    # `installed` counts the portraits this run added or refreshed in the pack: a new row, or a
    # rewritten (stale or missing) DDS. A second run over a current pack counts zero.
    installed = len(written_ids)
    report["installed"] = installed
    report["manifest"] = str(manifest_path) if manifest_path.is_file() else None
    if log_fn:
        log_fn(f"[portrait_install] season {number}: installed {installed} portrait(s) -> {manifest_path}")
        if needs_id:
            log_fn(f"[portrait_install] no ID and no --range: {', '.join(needs_id)}")
        for entry in allocated:
            log_fn(f"[portrait_install] allocated portrait {entry['portrait_id']} to {entry['player_key']}")
    return report


# --- CLI ------------------------------------------------------------------------------------------
def _range_argument(text: str) -> tuple[int, int]:
    """`LO-HI` (also `LO:HI` or `LO,HI`) as an inclusive pair, for `argparse`."""
    cleaned = str(text).strip().replace(" ", "")
    for separator in ("-", ":", ","):
        if separator in cleaned:
            low, _, high = cleaned.partition(separator)
            break
    else:
        raise argparse.ArgumentTypeError(f"--range needs LO-HI, not {text!r}")
    try:
        return int(low), int(high)
    except ValueError:
        raise argparse.ArgumentTypeError(f"--range needs two integers, not {text!r}") from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m headshots.portraits.install",
        description="Install a draft class's reviewed portraits as a 512x512 BC3 DDS pack with a "
                    "portrait_manifest.csv, allocating a portrait ID to each portrait without one. "
                    "Framing defaults to the legacy 5% headroom / 3% side margin framing; "
                    "--frame-profile madden_portrait selects the PROVISIONAL profile once the "
                    "Wave-0 vanilla export measurement sets measured=True.",
    )
    parser.add_argument("--class-season", type=int, default=None, metavar="N",
                        help="the draft class season, e.g. 2030 (class pack pack_<N>)")
    parser.add_argument("--season-source", action="store_true",
                        help="install one season's approved year-keyed season portraits into "
                             "pack_season_<N> (requires --season, --library and --snapshot)")
    parser.add_argument("--season", type=int, default=None, metavar="N",
                        help="the league season for --season-source, e.g. 2035")
    parser.add_argument("--local-only", action="store_true",
                        help="with --season-source, also install release_eligible=false rows into a "
                             "local-only pack (never a released .fbmod)")
    parser.add_argument("--range", dest="id_range", type=_range_argument, default=None, metavar="LO-HI",
                        help="the inclusive portrait-ID block to allocate from, e.g. 6000-6200 "
                             "(outside the coach block 5324-5484); omit to install only portraits that "
                             "already carry an ID")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the plan; write no DDS, no CSV, no manifest change and no receipt")
    parser.add_argument("--dds-root", type=Path, default=None, metavar="DIR",
                        help="the root the pack goes under (default: the repo root, so "
                             "data/headshots/dds/players/pack_<N>)")
    parser.add_argument("--library", type=Path, default=None, metavar="FILE",
                        help="player-portrait library JSON (portrait_id -> game asset path); allocate "
                             "only existing eligible library IDs (requires --snapshot; cannot be combined "
                             "with --range)")
    parser.add_argument("--snapshot", type=Path, default=None, metavar="SNAP",
                        help="save snapshot JSON with players[].appearance.portrait_id and "
                             "coaches[].portrait; required with --library")
    parser.add_argument("--reserve", action="append", type=Path, default=[], metavar="FILE",
                        help="extra reserved IDs for --library: slots receipt JSON, pack "
                             "portrait_manifest.csv or JSON ID list/map (repeatable)")
    parser.add_argument("--limit", type=int, default=None, metavar="N",
                        help="with --library, cap how many new IDs are allocated (0 = assign none)")
    parser.add_argument("--slots", type=Path, default=None, metavar="FILE",
                        help="precomputed slots receipt JSON or pack portrait_manifest.csv assigning a "
                             "portrait ID to each player_key (requires --library and --snapshot); no "
                             "allocation is performed")
    parser.add_argument("--reassign", action="store_true",
                        help="with --slots, allow a slot that changes a key's existing portrait ID "
                             "(drops its old pack row and DDS)")
    parser.add_argument("--frame-profile", default=DEFAULT_FRAME_PROFILE, metavar="NAME",
                        help="512x512 framing profile: legacy (default; old 5%% headroom / 3%% side "
                             "margin framing) or madden_portrait (PROVISIONAL constants from the "
                             "one-portrait spike, refused while measured is False pending the "
                             "Wave-0 vanilla export measurement)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.season_source:
        seasonal_conflict = None
        if args.class_season is not None:
            seasonal_conflict = "--season-source cannot be combined with --class-season"
        elif args.season is None:
            seasonal_conflict = "--season-source requires --season N"
        elif args.id_range is not None:
            seasonal_conflict = "--range cannot be used with --season-source; seasonal install never allocates IDs"
        elif args.slots is not None:
            seasonal_conflict = "--slots cannot be used with --season-source"
        elif args.reassign:
            seasonal_conflict = "--reassign cannot be used with --season-source"
        elif args.limit is not None:
            seasonal_conflict = "--limit cannot be used with --season-source"
        if seasonal_conflict:
            print(f"[portrait_install] {seasonal_conflict}", file=sys.stderr)
            return 2
        try:
            report = install_season(args.season, dds_root=args.dds_root, library=args.library,
                                    snapshot=args.snapshot, reserve=args.reserve,
                                    dry_run=args.dry_run, local_only=args.local_only,
                                    frame_profile=args.frame_profile)
        except ValueError as exc:
            print(f"[portrait_install] {exc}", file=sys.stderr)
            return 2
        print(json.dumps(report, indent=1))
        return 0
    if args.season is not None:
        print("[portrait_install] --season requires --season-source", file=sys.stderr)
        return 2
    if args.local_only:
        print("[portrait_install] --local-only requires --season-source", file=sys.stderr)
        return 2
    try:
        if args.class_season is None:
            raise ValueError("install: --class-season N is required (or --season-source --season N)")
        report = install(args.class_season, id_range=args.id_range, dry_run=args.dry_run,
                         dds_root=args.dds_root, library=args.library, snapshot=args.snapshot,
                         reserve=args.reserve, slots=args.slots, limit=args.limit,
                         frame_profile=args.frame_profile, reassign=args.reassign)
    except ValueError as exc:
        print(f"[portrait_install] {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_DDS_ROOT",
    "DEFAULT_FRAME_PROFILE",
    "PLAYERS_DDS_SUBPATH",
    "MANIFEST_NAME",
    "MANIFEST_COLUMNS",
    "SEASON_MANIFEST_COLUMNS",
    "LOCAL_ONLY_MARKER",
    "COACH_PORTRAIT_RANGE",
    "TEXTURE_SIZE",
    "TEXTURE_FORMAT",
    "players_root",
    "pack_dir",
    "season_pack_dir",
    "installable",
    "season_installable",
    "install_season",
    "install",
    "main",
]
