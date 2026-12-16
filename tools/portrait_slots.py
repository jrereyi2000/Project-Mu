"""Existing-library portrait slot allocator and inventory for P8-15 (PORTRAIT_PIPELINE_PLAN U2).

The game can only render an existing ``assetlibrary_playerportraits_brt`` entry: a brand-new portrait ID
needs a new texture/blueprint/AssetMetaList entry (R4, deferred). This tool never invents an ID and never
writes packs, saves or the game. It reads a library JSON, a save snapshot (or a snapshot-shaped JSON with
``players`` and ``coaches``), the reserved IDs already claimed by portraits/packs, and hands each target
class portrait an **existing, unambiguously free** library slot.

CLI
---
::

    python3 -m tools.portrait_slots plan --season N --library FILE --snapshot SNAP
        [--reserve FILE ...] [--limit N] [--include-all] [--dds-root DIR] [--json]

``plan`` prints the assignments and writes nothing at all (no manifest, no receipt, no directory).

::

    python3 -m tools.portrait_slots apply --season N --library FILE --snapshot SNAP
        [--reserve FILE ...] [--limit N] [--include-all] [--dds-root DIR]
        [--out FILE] [--dry-run] [--json]

``apply`` plans with the same rules, then writes each newly allocated ``portrait_id`` back to
``data/portraits/<key>/manifest.json`` through ``headshots.portraits.store.save`` (the portrait tree is
``MU_PORTRAIT_DIR`` when set, else ``<repo>/data/portraits``) and writes the season receipt
``slots_<season>.json`` under the portrait root (or ``--out FILE``):

    {"season": 2030,
     "rows": [{"portrait_id": 6001, "asset_name": "plpo_AlphaOne",
               "asset_path": "content/ui/ImageAssetLibraries/global/Portraits/PlayerPortraits/assets/plpo_AlphaOne",
               "player_key": "pg1", "pgid": 1325}, ...]}

``rows`` hold both the freshly allocated and the already-assigned (kept) slots of the class, sorted by
``player_key``; every row has ``portrait_id``, ``asset_name``, ``asset_path`` and ``player_key``, plus
``pgid`` when the manifest carries one. ``previous_holder`` is optional and omitted unless a reuse
provenance is supplied; this conservative allocator never reassigns a reserved ID, so it does not reuse
an ID already held by another portrait/pack. ``--dry-run`` prints the same plan and writes nothing.
A second ``apply`` over the same inputs allocates nothing, leaves every manifest byte-identical and
leaves the receipt byte-identical.

::

    python3 -m tools.portrait_slots inventory --library FILE [--snapshot SNAP] [--reserve FILE ...]
        [--dds-root DIR] [--json]

``inventory`` reports the library map's size, blocked IDs, coach-block entries, generic/shared asset IDs,
live-referenced/shared-live IDs, reserved IDs and the eligible slot list (without writing anything).

Exit codes: 0 on success, 2 on a refused/invalid input (``PortraitSlotsError`` or a bad library file).

Inputs
------
- **Library** (read through ``tools.portrait_pack.load_library``): ``{"assets": {...}|[...],
  "blocked_ids": [...]}`` or a flat ``{"<id>": "<asset path>"}`` mapping; malformed files are refused.
- **Snapshot**: a JSON object with ``players`` (list), ``coaches`` (list) and ``meta.reader_version >= 8``
  (the reader version that exports live coaches; older saves have no Coach table export). All three are
  required fail-closed: a missing/None ``coaches`` list, a reader_version below 8, or a player without an
  ``appearance.portrait_id`` key would silently free live-held IDs. Only explicit fixtures pass
  ``allow_no_coaches=True`` to load a coaches-less snapshot. Player IDs come from
  ``players[].appearance.portrait_id``; coach IDs from ``coaches[].portrait``. ``0``/empty means no
  portrait; a non-integer value is refused. Every entry is a *live holder*, including duplicates (several
  live players may share one generic portrait ID).
- **Reserved IDs**: every stored portrait manifest in the portrait tree (``store.portrait_root()``), every
  earlier ``data/headshots/dds/players/pack_*/portrait_manifest.csv`` under ``--dds-root`` (default the repo
  root), and every ``--reserve FILE``. Accepted ``--reserve`` forms (repeatable):
    1. a ``slots_<season>.json`` receipt: object with a ``rows`` list of ``{"portrait_id": ...}`` rows
       (or a top-level list of such rows);
    2. a pack ``portrait_manifest.csv``: CSV with a ``portrait_id`` column;
    3. a plain JSON list of positive integer IDs (or numeric strings), or a JSON object mapping positive
       integer ID strings to any values.
  A malformed reserve file (unreadable, bad JSON/CSV, missing column, bad ID) is refused.
- **Coach block**: ``tools.portrait_pack.COACH_PORTRAIT_RANGE`` (5324-5484 inclusive) is never allocated.
- **``blocked_ids``** from the library are never allocated.

Eligibility rule (``candidate_ids``)
------------------------------------
A candidate slot is an existing library AssetId that is:

1. not referenced by any live player (``players[].appearance.portrait_id``) or live coach
   (``coaches[].portrait``) in the snapshot (so shared generic IDs, live slots and coach/player
   collisions are all excluded);
2. outside the coach block 5324-5484 and not in the library's ``blocked_ids``;
3. not reserved (stored portrait manifests, earlier pack manifests, ``--reserve`` files, ``exclude_ids``);
4. not a generic/shared asset by metadata: the asset path or file name carries a generic-family token
   (``generic``, ``morphed``, ``blank``, ``placeholder``, ``default``, case-insensitive, split on non
   alphanumerics), e.g. the spike's ``plpo_generic_1_001_morphed`` or a ``/generic/`` path segment.
   Q7 says reuse retired real-player slots only, never a shared generic slot, even when the current
   snapshot does not reference it; an ID referenced by more than one live holder is also excluded;
5. unambiguous: the asset path is mapped by exactly one library ID (a duplicated path is excluded).

A retired real player's slot (an existing named ``plpo_<Name>`` asset nobody live references any more)
becomes eligible as soon as no live player or coach points at it, and it is not reserved or generic.
The ordering is deterministic: candidate IDs ascending, targets by ``player_key``; the same inputs give
the same assignment, and one ID is handed out at most once per run.

Targets and existing IDs (``plan_allocations`` / ``apply_allocations``)
-----------------------------------------------------------------------
Targets are the manifests of ``store.iter_class(season)`` that have no ``portrait_id``, pass the approval
gate used by ``headshots.portraits.install.installable`` (``qa.eyeball == "ok"`` or ``approved is True``)
and have a reviewed ``portrait.png``. Unreviewed/rejected rows and approved rows without an image are
reported under ``skipped_unapproved`` / ``skipped_no_image`` and left untouched; ``--include-all`` (CLI) /
``include_all=True`` allocates to every manifest of the class lacking an ID regardless of approval/image.

Every class manifest that already has a ``portrait_id`` keeps it and its ID is reserved. Its existing ID
must be a positive integer naming a non-generic library asset, outside the coach block and
``blocked_ids``, not shared by another class manifest, and not held by a different live player/coach in
the snapshot (a live player with the same ``pgid`` as the manifest may keep the slot -- that is the
replace-in-slot route). Any invalid existing ID is collected and the run is refused with
``PortraitSlotsError`` before anything is written (``apply`` is fail-closed). Duplicate ``player_key``
entries in the class are refused too.

Public interface for U3
-----------------------
- ``load_snapshot(source)`` / ``snapshot_references(snapshot)`` / ``live_referenced_ids(snapshot)``
- ``is_generic_asset(asset)``
- ``stored_portrait_ids()`` / ``pack_manifest_ids(dds_root=None)`` / ``load_reserve(path)``
- ``candidate_ids(library, snapshot, reserve_ids=(), *, exclude_ids=()) -> list[int]``
- ``plan_allocations(season, library, snapshot, *, reserve_ids=(), reserve_paths=(), limit=None,
  include_all=False, dds_root=None) -> dict``
- ``apply_allocations(season, library, snapshot, *, reserve_ids=(), reserve_paths=(), limit=None,
  include_all=False, dds_root=None, out=None, dry_run=False) -> dict``
- ``inventory(library, snapshot=None, *, reserve_ids=(), reserve_paths=(), dds_root=None) -> dict``

All functions are offline and pure Python: no network, no database, no PC/Madden/harness, no pack write.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

from headshots.portraits import store
from tools import portrait_pack

REPO_ROOT = Path(__file__).resolve().parents[1]
#: Where earlier player packs live: data/headshots/dds/players/pack_<N>/portrait_manifest.csv.
PLAYERS_DDS_SUBPATH = portrait_pack.PLAYERS_DDS_SUBPATH
PACK_MANIFEST_NAME = portrait_pack.MANIFEST_NAME
#: Coaches and players share one portrait library; this block is never allocated.
COACH_PORTRAIT_RANGE = portrait_pack.COACH_PORTRAIT_RANGE
RECEIPT_PREFIX = "slots_"
PORTRAIT_NAME = "portrait.png"
#: Generic-family tokens in a library asset path/name (Q7: retired real-player slots only).
GENERIC_ASSET_TOKENS = frozenset({"generic", "morphed", "blank", "placeholder", "default"})
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class PortraitSlotsError(ValueError):
    """An invalid library, snapshot, reserve file, class manifest or allocation request; refused."""


# --- small value helpers ---------------------------------------------------------------------------
def _as_id(value: Any, where: str) -> int:
    """A positive integer portrait ID (``int`` or numeric string); refuse anything else."""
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


def _optional_id(value: Any, where: str, *, zero_is_none: bool = False) -> int | None:
    """An optional ID: ``None``/blank (and ``0`` when ``zero_is_none``) means absent; else positive int."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, bool):
        raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not a positive integer")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        sign = text[1:] if text.startswith("-") else text
        if not sign.isdigit():
            raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not a positive integer")
        number = int(text)
    else:
        raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not a positive integer")
    if number == 0 and zero_is_none:
        return None
    if number < 1:
        raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not a positive integer")
    return number


def _live_id(value: Any, where: str) -> int | None:
    """A live portrait reference: ``None``/blank/``0`` means no portrait; negatives/non-ints are refused."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, bool):
        raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not an integer")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        sign = text[1:] if text.startswith("-") else text
        if not sign.isdigit():
            raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not an integer")
        number = int(text)
    else:
        raise PortraitSlotsError(f"{where}: portrait_id {value!r} is not an integer")
    if number == 0:
        return None
    if number < 0:
        raise PortraitSlotsError(f"{where}: portrait_id {value!r} is negative")
    return number


def _season_number(season: Any) -> int:
    try:
        number = int(season)
    except (TypeError, ValueError):
        raise PortraitSlotsError(f"season {season!r} is not a number") from None
    if isinstance(season, bool) or str(season).strip() != str(number):
        # Accept ints and plain numeric strings ("2030"); refuse "2030.0" / bool / other types.
        if not (isinstance(season, int) and not isinstance(season, bool)):
            if not (isinstance(season, str) and season.strip().isdigit()):
                raise PortraitSlotsError(f"season {season!r} is not a number")
    if number < 1:
        raise PortraitSlotsError(f"season {number} must be positive")
    return number


def _limit_value(limit: Any) -> int | None:
    if limit is None:
        return None
    if isinstance(limit, bool):
        raise PortraitSlotsError(f"limit {limit!r} is not a non-negative integer")
    try:
        number = int(limit)
    except (TypeError, ValueError):
        raise PortraitSlotsError(f"limit {limit!r} is not a non-negative integer") from None
    if number < 0:
        raise PortraitSlotsError(f"limit {number} must be zero or greater")
    return number


def _asset_name(asset: str) -> str:
    """The leaf asset name of a library asset path (``plpo_CokerJalen``)."""
    text = str(asset or "").strip().replace("\\", "/").rstrip("/")
    return text.rsplit("/", 1)[-1] if text else ""


def is_generic_asset(asset: Any) -> bool:
    """Whether a library asset path/name belongs to a generic/shared family (Q7: never allocate).

    The spike's generic texture is ``plpo_generic_1_001_morphed`` and generic textures live under a
    ``generic`` library family (S5: 792 generic entries; §2.1: ~600 shared generic IDs). The rule is
    conservative and metadata-only: any path segment or base-name token equal to one of
    ``generic``/``morphed``/``blank``/``placeholder``/``default`` (case-insensitive), or the substring
    ``generic`` anywhere in the path/name, marks the asset generic. A real named player asset such as
    ``plpo_CokerJalen`` is not generic.
    """
    text = str(asset or "").replace("\\", "/").lower()
    if not text:
        return False
    if "generic" in text:
        return True
    tokens = set(_TOKEN_RE.findall(text))
    return bool(tokens & GENERIC_ASSET_TOKENS)


# --- library --------------------------------------------------------------------------------------
def _coerce_library(library: Any) -> dict[str, Any]:
    """Normalize a path (read through ``tools.portrait_pack.load_library``) or an already-loaded library."""
    if isinstance(library, (str, os.PathLike)):
        try:
            return portrait_pack.load_library(library)
        except portrait_pack.PortraitPackError as exc:
            raise PortraitSlotsError(str(exc)) from None
    if not isinstance(library, Mapping):
        raise PortraitSlotsError("library must be a path or the mapping returned by load_library")
    raw_assets = library.get("assets")
    if not isinstance(raw_assets, Mapping):
        raise PortraitSlotsError("library must be a path or the mapping returned by load_library")
    assets: dict[int, str] = {}
    for key, value in raw_assets.items():
        portrait_id = _as_id(key, "library assets")
        if not isinstance(value, str) or not value.strip():
            raise PortraitSlotsError(f"library assets: portrait_id {portrait_id} has no asset path")
        if portrait_id in assets:
            raise PortraitSlotsError(f"library assets: portrait_id {portrait_id} appears twice")
        assets[portrait_id] = value.strip()
    blocked_raw = library.get("blocked_ids") or []
    if not isinstance(blocked_raw, (list, tuple, set, frozenset)):
        raise PortraitSlotsError("library blocked_ids must be a list")
    blocked = {_as_id(value, "library blocked_ids") for value in blocked_raw}
    return {"assets": assets, "blocked_ids": blocked, "source": library.get("source")}


# --- snapshot -------------------------------------------------------------------------------------
def load_snapshot(source: Any, *, allow_no_coaches: bool = False,
                  require_reader_version: bool = True) -> dict[str, Any]:
    """Read and validate a snapshot JSON (``players``, ``coaches``, ``meta.reader_version``) or mapping.

    Fail-closed (audit-cp F2): a production snapshot must carry a ``coaches`` list and
    ``meta.reader_version >= 8`` (reader version 8 is the first that exports live coaches), and every
    player must carry an ``appearance.portrait_id`` key. Missing coaches or appearance blocks would
    silently free live-held IDs. The old coaches-less tolerance is only behind the explicit
    ``allow_no_coaches=True`` fixture flag. Every ``portrait_id``/``portrait`` that is present must be an
    integer (or numeric string), with 0/blank meaning no portrait.
    """
    if isinstance(source, Mapping):
        data: Any = source
        label = "snapshot"
    elif isinstance(source, (str, os.PathLike)):
        path = Path(source)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:
            raise PortraitSlotsError(f"cannot read snapshot {path}: {exc}") from None
        except ValueError as exc:
            raise PortraitSlotsError(f"snapshot {path} is not JSON: {exc}") from None
        label = f"snapshot {path}"
    else:
        raise PortraitSlotsError("snapshot must be a path or a mapping")
    if not isinstance(data, Mapping):
        raise PortraitSlotsError(f"{label} must be a JSON object")
    players = data.get("players")
    if not isinstance(players, list):
        raise PortraitSlotsError(f"{label}: 'players' must be a list")
    coaches_raw = data.get("coaches")
    if coaches_raw is None:
        if allow_no_coaches:
            coaches: list[Any] = []
        else:
            raise PortraitSlotsError(
                f"{label}: 'coaches' list is required (a snapshot without live coaches, e.g. "
                "reader_version < 8, would free coach-only portrait IDs; pass allow_no_coaches=True "
                "only for fixtures)")
    elif isinstance(coaches_raw, list):
        coaches = coaches_raw
    else:
        raise PortraitSlotsError(f"{label}: 'coaches' must be a list")
    if not allow_no_coaches and require_reader_version:
        meta = data.get("meta")
        reader_version: Any = meta.get("reader_version") if isinstance(meta, Mapping) else None
        try:
            version = int(reader_version)
        except (TypeError, ValueError):
            version = None
        if isinstance(reader_version, bool) or version is None or version < 8:
            raise PortraitSlotsError(
                f"{label}: meta.reader_version must be >= 8 (the first reader that exports live "
                f"coaches); got {reader_version!r}")

    for index, player in enumerate(players):
        where = f"{label}: players[{index}]"
        if not isinstance(player, Mapping):
            raise PortraitSlotsError(f"{where} must be an object")
        appearance = player.get("appearance")
        if not isinstance(appearance, Mapping) or "portrait_id" not in appearance:
            raise PortraitSlotsError(
                f"{where}: missing appearance.portrait_id (live players must list their portrait so "
                "live-held IDs stay protected; a players-only or drifted export is refused)")
        _live_id(appearance.get("portrait_id"), f"{where}.appearance.portrait_id")
    for index, coach in enumerate(coaches):
        where = f"{label}: coaches[{index}]"
        if not isinstance(coach, Mapping):
            raise PortraitSlotsError(f"{where} must be an object")
        _live_id(coach.get("portrait"), f"{where}.portrait")

    normalized: dict[str, Any] = {"players": list(players), "coaches": list(coaches)}
    if "meta" in data:
        normalized["meta"] = data.get("meta")
    return normalized


def snapshot_references(snapshot: Any, *, allow_no_coaches: bool = False,
                        require_reader_version: bool = True) -> tuple[dict[int, list[dict[str, Any]]],
                                                                     dict[int, list[dict[str, Any]]]]:
    """Map each live player ID and coach ID to the holders that reference it in the snapshot.

    Returns ``(players, coaches)`` where each is ``{portrait_id: [holder, ...]}`` and a holder is
    ``{"kind": "player"|"coach", "pgid": <value or None>}``. A shared generic ID appears under one ID
    with several holders.
    """
    data = load_snapshot(snapshot, allow_no_coaches=allow_no_coaches,
                         require_reader_version=require_reader_version)
    players: dict[int, list[dict[str, Any]]] = {}
    coaches: dict[int, list[dict[str, Any]]] = {}
    for index, player in enumerate(data["players"]):
        appearance = player.get("appearance")
        if not isinstance(appearance, Mapping):
            continue
        portrait_id = _live_id(appearance.get("portrait_id"),
                               f"snapshot players[{index}].appearance.portrait_id")
        if portrait_id is None:
            continue
        players.setdefault(portrait_id, []).append({"kind": "player", "pgid": player.get("pgid")})
    for index, coach in enumerate(data["coaches"]):
        portrait_id = _live_id(coach.get("portrait"), f"snapshot coaches[{index}].portrait")
        if portrait_id is None:
            continue
        coaches.setdefault(portrait_id, []).append({"kind": "coach", "pgid": coach.get("pgid")})
    return players, coaches


def live_referenced_ids(snapshot: Any, *, allow_no_coaches: bool = False,
                        require_reader_version: bool = True) -> set[int]:
    """Every portrait ID referenced by a live player or coach in the snapshot."""
    players, coaches = snapshot_references(snapshot, allow_no_coaches=allow_no_coaches,
                                           require_reader_version=require_reader_version)
    return set(players) | set(coaches)


# --- reserved IDs ---------------------------------------------------------------------------------
def _reserve_value(value: Any, where: str) -> int:
    """One ID in a reserve list/mapping: a positive int or numeric string (refuse bool/blank/negative)."""
    return _as_id(value, where)


def load_reserve(path: Path | str) -> set[int]:
    """Read one ``--reserve`` file and return its reserved IDs.

    Accepted forms: a ``.csv`` pack manifest with a ``portrait_id`` column; a slots receipt JSON
    (``{"rows": [{"portrait_id": ...}, ...]}`` or a top-level list of rows); a plain JSON list of positive
    integer IDs; or a flat JSON object mapping positive-integer ID keys to any values. Refuses malformed
    files rather than silently dropping a reservation.
    """
    target = Path(path)
    if target.suffix.lower() == ".csv":
        try:
            with open(target, newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                fields = set(reader.fieldnames or [])
                if "portrait_id" not in fields:
                    raise PortraitSlotsError(f"reserve {target}: CSV has no portrait_id column")
                found: set[int] = set()
                for index, row in enumerate(reader, start=2):
                    raw = row.get("portrait_id")
                    if raw is None or not str(raw).strip():
                        raise PortraitSlotsError(f"reserve {target}: row {index} has no portrait_id")
                    found.add(_as_id(raw, f"reserve {target} row {index}"))
                return found
        except OSError as exc:
            raise PortraitSlotsError(f"cannot read reserve {target}: {exc}") from None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except OSError as exc:
        raise PortraitSlotsError(f"cannot read reserve {target}: {exc}") from None
    except ValueError as exc:
        raise PortraitSlotsError(f"reserve {target} is not JSON: {exc}") from None

    def _row_id(item: Any, where: str) -> int:
        if isinstance(item, Mapping):
            if "portrait_id" not in item:
                raise PortraitSlotsError(f"reserve {target}: {where} has no portrait_id")
            return _as_id(item.get("portrait_id"), where)
        return _reserve_value(item, where)

    if isinstance(data, list):
        return {_row_id(item, f"reserve {target} entry {index}") for index, item in enumerate(data)}
    if isinstance(data, Mapping):
        if "rows" in data:
            rows = data.get("rows")
            if not isinstance(rows, list):
                raise PortraitSlotsError(f"reserve {target}: 'rows' must be a list")
            return {_row_id(item, f"reserve {target} row {index}") for index, item in enumerate(rows)}
        found = set()
        for key in data:
            found.add(_reserve_value(key, f"reserve {target} key"))
        return found
    raise PortraitSlotsError(f"reserve {target} must be a JSON list or object")


def stored_portrait_owners() -> dict[int, set[str]]:
    """``{portrait_id: {player_key, ...}}`` for every manifest in the portrait tree.

    Fail-closed (audit-cp NIT): a manifest file that exists but cannot be read or parsed is refused
    rather than silently dropping its ID reservation.
    """
    root = store.portrait_root()
    if not root.is_dir():
        return {}
    owners: dict[int, set[str]] = {}
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        manifest_path = folder / store.MANIFEST_NAME
        if not manifest_path.is_file():
            continue
        try:
            with open(manifest_path, encoding="utf-8") as handle:
                manifest = json.load(handle)
        except (OSError, ValueError) as exc:
            raise PortraitSlotsError(f"cannot read portrait manifest {manifest_path}: {exc}") from None
        if not isinstance(manifest, Mapping):
            raise PortraitSlotsError(f"portrait manifest {manifest_path} is not an object")
        raw = manifest.get("portrait_id")
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        portrait_id = _as_id(raw, str(manifest_path))
        raw_key = manifest.get("player_key")
        key = str(raw_key).strip() if isinstance(raw_key, str) and raw_key.strip() else folder.name
        owners.setdefault(portrait_id, set()).add(key)
    return owners


def stored_portrait_ids() -> set[int]:
    """Every portrait ID already carried by a manifest in the portrait tree (``store.portrait_root()``)."""
    return set(stored_portrait_owners())


def pack_manifest_owners(dds_root: Path | str | None = None) -> dict[int, set[str | None]]:
    """``{portrait_id: {player_key, ...}}`` for every earlier ``pack_*/portrait_manifest.csv``.

    A row without a ``player_key`` value is recorded under ``None`` so a slot validator can treat it as
    an unknown foreign holder (fail-closed).
    """
    root = Path(dds_root) if dds_root is not None else REPO_ROOT
    base = root / PLAYERS_DDS_SUBPATH
    if not base.is_dir():
        return {}
    owners: dict[int, set[str | None]] = {}
    for path in sorted(base.glob("pack_*/portrait_manifest.csv")):
        try:
            with open(path, newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                fields = set(reader.fieldnames or [])
                if "portrait_id" not in fields:
                    raise PortraitSlotsError(f"pack manifest {path}: CSV has no portrait_id column")
                for index, row in enumerate(reader, start=2):
                    raw = row.get("portrait_id")
                    if raw is None or not str(raw).strip():
                        raise PortraitSlotsError(f"pack manifest {path}: row {index} has no portrait_id")
                    portrait_id = _as_id(raw, f"pack manifest {path} row {index}")
                    raw_key = row.get("player_key")
                    key = str(raw_key).strip() if raw_key is not None and str(raw_key).strip() else None
                    owners.setdefault(portrait_id, set()).add(key)
        except OSError as exc:
            raise PortraitSlotsError(f"cannot read pack manifest {path}: {exc}") from None
    return owners


def pack_manifest_ids(dds_root: Path | str | None = None) -> set[int]:
    """Every ID named by an earlier ``pack_*/portrait_manifest.csv`` under ``<dds_root>``."""
    return set(pack_manifest_owners(dds_root))


def _collect_reserve_ids(reserve_ids: Iterable[int] = (), reserve_paths: Iterable[Path | str] = (), *,
                         dds_root: Path | str | None = None) -> set[int]:
    reserve = set(stored_portrait_ids()) | pack_manifest_ids(dds_root)
    for value in reserve_ids or ():
        reserve.add(_reserve_value(value, "reserve_ids"))
    for path in reserve_paths or ():
        reserve.update(load_reserve(path))
    return reserve


def _id_set(values: Iterable[Any], where: str) -> set[int]:
    out: set[int] = set()
    for value in values or ():
        out.add(_as_id(value, where))
    return out


# --- eligibility ----------------------------------------------------------------------------------
def _classify_slots(library: Mapping[str, Any], snapshot: Any, reserve_ids: set[int],
                    exclude_ids: set[int], *, allow_no_coaches: bool = False,
                    require_reader_version: bool = True) -> dict[str, Any]:
    """Compute every exclusion class and the sorted eligible library IDs."""
    assets: Mapping[int, str] = library["assets"]
    blocked = set(library["blocked_ids"])
    player_refs, coach_refs = snapshot_references(snapshot, allow_no_coaches=allow_no_coaches,
                                                  require_reader_version=require_reader_version)
    live = set(player_refs) | set(coach_refs)
    shared_live = {pid for pid in live if len(player_refs.get(pid, [])) + len(coach_refs.get(pid, [])) > 1}
    start, end = COACH_PORTRAIT_RANGE
    coach_block = {pid for pid in assets if start <= pid <= end}
    generic = {pid for pid, asset in assets.items() if is_generic_asset(asset)}
    paths: dict[str, list[int]] = {}
    for pid, asset in assets.items():
        paths.setdefault(str(asset).replace("\\", "/").lower(), []).append(pid)
    ambiguous = {pid for ids in paths.values() if len(ids) > 1 for pid in ids}
    eligible: list[int] = []
    for pid in sorted(assets):
        if (pid in live or pid in blocked or pid in coach_block or pid in reserve_ids
                or pid in exclude_ids or pid in generic or pid in ambiguous):
            continue
        eligible.append(pid)
    return {
        "eligible": eligible,
        "live": live,
        "shared_live": shared_live,
        "player_refs": player_refs,
        "coach_refs": coach_refs,
        "blocked": blocked,
        "coach_block": coach_block,
        "generic": generic,
        "ambiguous": ambiguous,
    }


def candidate_ids(library: Any, snapshot: Any, reserve_ids: Iterable[int] = (), *,
                  exclude_ids: Iterable[int] = (), allow_no_coaches: bool = False) -> list[int]:
    """The sorted existing-library portrait IDs eligible for a new allocation (see the module docstring).

    ``library`` may be a path or the mapping from ``tools.portrait_pack.load_library``; ``snapshot`` may be
    a path or an in-memory snapshot mapping. ``reserve_ids`` are additional IDs already claimed;
    ``exclude_ids`` lets a caller (U3) protect IDs from the current run. ``allow_no_coaches=True`` is only
    for fixtures. Live coaches and every player's ``appearance.portrait_id`` are required; the
    ``meta.reader_version >= 8`` gate is enforced by the allocation paths (``plan``/``apply``/install). Nothing
    is written.
    """
    lib = _coerce_library(library)
    snap = load_snapshot(snapshot, allow_no_coaches=allow_no_coaches, require_reader_version=False)
    reserve = _id_set(reserve_ids, "reserve_ids")
    exclude = _id_set(exclude_ids, "exclude_ids")
    return _classify_slots(lib, snap, reserve, exclude, allow_no_coaches=allow_no_coaches,
                           require_reader_version=False)["eligible"]


# --- targets, planning and applying ---------------------------------------------------------------
def _installable(manifest: Mapping[str, Any]) -> bool:
    """Same approval gate as ``headshots.portraits.install.installable`` (kept local to avoid a cycle)."""
    if not isinstance(manifest, Mapping):
        return False
    qa = manifest.get("qa") if isinstance(manifest.get("qa"), Mapping) else {}
    return qa.get("eyeball") == "ok" or manifest.get("approved") is True


def _pgid_value(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return value


def _pgid_key(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, int):
        return str(value)
    return str(value)


def _make_row(player_key: str, manifest: Mapping[str, Any], portrait_id: int, asset: str,
              previous_holder: str | None = None) -> dict[str, Any]:
    row: dict[str, Any] = {
        "portrait_id": int(portrait_id),
        "asset_name": _asset_name(asset),
        "asset_path": asset,
        "player_key": player_key,
    }
    pgid = manifest.get("pgid")
    if pgid is not None and pgid != "":
        row["pgid"] = _pgid_value(pgid)
    if previous_holder:
        row["previous_holder"] = str(previous_holder)
    return row


def _existing_id_problem(portrait_id: int, key: str, manifest: Mapping[str, Any],
                         library: Mapping[str, Any], player_refs: Mapping[int, list[dict[str, Any]]],
                         coach_refs: Mapping[int, list[dict[str, Any]]],
                         claimed: Mapping[int, str],
                         owners: Mapping[int, set[str]] | None = None) -> str | None:
    start, end = COACH_PORTRAIT_RANGE
    if start <= portrait_id <= end:
        return (f"already carries portrait ID {portrait_id}, inside the coach portrait range {start}-{end}; "
                "never replaced")
    if portrait_id in library["blocked_ids"]:
        return f"already carries portrait ID {portrait_id}, blocked by the library (blocked_ids)"
    asset = library["assets"].get(portrait_id)
    if not asset:
        return f"already carries portrait ID {portrait_id}, which is not in the library"
    if is_generic_asset(asset):
        return (f"already carries portrait ID {portrait_id} ({_asset_name(asset)}), a generic/shared library "
                "asset; never overwritten")
    if portrait_id in claimed:
        return f"portrait ID {portrait_id} is also carried by {claimed[portrait_id]}; two portraits cannot share a face"
    if owners:
        others = sorted(str(owner) for owner in owners.get(portrait_id, set()) if owner != key)
        if others:
            return (f"portrait ID {portrait_id} is also carried by {', '.join(others)}; "
                    "two portraits cannot share a face")
    if portrait_id in coach_refs:
        coach_pgids = sorted({str(h.get("pgid")) for h in coach_refs[portrait_id]})
        return (f"already carries portrait ID {portrait_id}, used by a live coach portrait "
                f"(pgid {', '.join(coach_pgids)}); a player portrait cannot share a coach slot")
    holders = player_refs.get(portrait_id) or []
    if holders:
        own_pgid = _pgid_key(manifest.get("pgid"))
        holder_pgids = [h.get("pgid") for h in holders]
        matches_own = (len(holders) == 1 and own_pgid is not None
                       and _pgid_key(holder_pgids[0]) == own_pgid)
        if not matches_own:
            shown = ", ".join(sorted({str(p) for p in holder_pgids}))
            return (f"already carries portrait ID {portrait_id}, referenced by live player(s) "
                    f"(pgid {shown}) that are not this portrait's player")
    return None


def plan_allocations(season: Any, library: Any, snapshot: Any, *, reserve_ids: Iterable[int] = (),
                     reserve_paths: Iterable[Path | str] = (), limit: Any = None,
                     include_all: bool = False, dds_root: Path | str | None = None,
                     allow_no_coaches: bool = False) -> dict[str, Any]:
    """Plan a season's existing-library portrait assignments; never writes anything.

    Returns a report with ``eligible_ids`` (all eligible candidates), ``kept`` (existing valid class
    assignments), ``allocated`` (new rows this plan), ``rows`` (kept + allocated sorted by player_key),
    ``needs_id`` (targets still without an ID), ``skipped_unapproved``, ``skipped_no_image``,
    ``receipt_path`` (where ``apply`` would write the receipt), ``dry_run`` True and ``changed`` False.
    Raises ``PortraitSlotsError`` on any invalid input/existing ID before allocating.
    """
    number = _season_number(season)
    cap = _limit_value(limit)
    lib = _coerce_library(library)
    snap = load_snapshot(snapshot, allow_no_coaches=allow_no_coaches)
    reserve = _collect_reserve_ids(reserve_ids, reserve_paths, dds_root=dds_root)
    player_refs, coach_refs = snapshot_references(snap, allow_no_coaches=allow_no_coaches)
    owners: dict[int, set[str]] = {}
    for portrait_id, keys in stored_portrait_owners().items():
        owners.setdefault(portrait_id, set()).update(keys)
    for portrait_id, keys in pack_manifest_owners(dds_root).items():
        owners.setdefault(portrait_id, set()).update(
            key if key is not None else "<unknown pack row>" for key in keys)

    try:
        rows = store.iter_class(number)
    except ValueError as exc:
        raise PortraitSlotsError(f"season {number}: {exc}") from None

    errors: list[str] = []
    seen_keys: set[str] = set()
    claimed_existing: dict[int, str] = {}
    kept_rows: list[dict[str, Any]] = []
    targets: list[tuple[str, dict[str, Any]]] = []
    skipped_unapproved: list[str] = []
    skipped_no_image: list[str] = []

    for manifest in rows:
        key = str(manifest.get("player_key") or "")
        if not key:
            errors.append("class manifest has no player_key")
            continue
        if key in seen_keys:
            errors.append(f"{key}: duplicate player_key in class")
            continue
        seen_keys.add(key)
        try:
            folder = store.portrait_dir(key)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        raw_id = manifest.get("portrait_id")
        has_id = raw_id is not None and not (isinstance(raw_id, str) and not raw_id.strip())
        if has_id:
            try:
                portrait_id = _optional_id(raw_id, f"{key} portrait_id")
            except PortraitSlotsError as exc:
                errors.append(str(exc))
                continue
            assert portrait_id is not None
            problem = _existing_id_problem(portrait_id, key, manifest, lib, player_refs, coach_refs,
                                           claimed_existing, owners)
            if problem:
                errors.append(f"{key}: {problem}")
                continue
            claimed_existing[portrait_id] = key
            kept_rows.append(_make_row(key, manifest, portrait_id, lib["assets"][portrait_id]))
            continue
        if include_all:
            targets.append((key, manifest))
            continue
        if not _installable(manifest):
            skipped_unapproved.append(key)
            continue
        if not (folder / PORTRAIT_NAME).is_file():
            skipped_no_image.append(key)
            continue
        targets.append((key, manifest))

    if errors:
        raise PortraitSlotsError("portrait_slots: " + "; ".join(errors))

    exclude = set(claimed_existing)
    classification = _classify_slots(lib, snap, reserve, exclude, allow_no_coaches=allow_no_coaches)
    candidates: list[int] = classification["eligible"]

    allocated_rows: list[dict[str, Any]] = []
    needs_id: list[str] = []
    targets.sort(key=lambda item: item[0])
    iterator = iter(candidates)
    for key, manifest in targets:
        if cap is not None and len(allocated_rows) >= cap:
            needs_id.append(key)
            continue
        portrait_id = next(iterator, None)
        if portrait_id is None:
            needs_id.append(key)
            continue
        asset = lib["assets"][portrait_id]
        allocated_rows.append(_make_row(key, manifest, portrait_id, asset))

    all_rows = sorted(kept_rows + allocated_rows, key=lambda row: str(row["player_key"]))
    root = Path(dds_root) if dds_root is not None else REPO_ROOT
    return {
        "season": number,
        "dry_run": True,
        "applied": False,
        "changed": False,
        "library_source": lib.get("source"),
        "portrait_root": str(store.portrait_root()),
        "dds_root": str(root),
        "limit": cap,
        "include_all": bool(include_all),
        "eligible_ids": list(candidates),
        "eligible_count": len(candidates),
        "kept": kept_rows,
        "allocated": allocated_rows,
        "rows": all_rows,
        "needs_id": sorted(needs_id),
        "skipped_unapproved": sorted(skipped_unapproved),
        "skipped_no_image": sorted(skipped_no_image),
        "receipt_path": str(_receipt_path(number, store.portrait_root(), None)),
    }


def _receipt_path(season: int, portrait_root: Path, out: Path | str | None) -> Path:
    if out is not None:
        return Path(out)
    return Path(portrait_root) / f"{RECEIPT_PREFIX}{int(season)}.json"


def apply_allocations(season: Any, library: Any, snapshot: Any, *, reserve_ids: Iterable[int] = (),
                      reserve_paths: Iterable[Path | str] = (), limit: Any = None,
                      include_all: bool = False, dds_root: Path | str | None = None,
                      out: Path | str | None = None, dry_run: bool = False,
                      allow_no_coaches: bool = False) -> dict[str, Any]:
    """Apply a season's existing-library allocation: save manifests and the receipt.

    Writes each newly allocated ``portrait_id`` into ``data/portraits/<key>/manifest.json`` via
    ``store.save``, then writes ``slots_<season>.json`` under the portrait root (or ``out``) with
    ``{"season": N, "rows": [...]}``. ``dry_run=True`` (or ``dry_run`` on the CLI) writes nothing.
    Fail-closed: the full plan (including every existing-ID check) is validated before any write.
    Idempotent: a second run allocates nothing, rewrites no manifest and leaves the receipt byte-identical.
    """
    number = _season_number(season)
    report = plan_allocations(
        number, library, snapshot, reserve_ids=reserve_ids, reserve_paths=reserve_paths, limit=limit,
        include_all=include_all, dds_root=dds_root, allow_no_coaches=allow_no_coaches,
    )
    target_path = _receipt_path(number, store.portrait_root(), out)
    report["receipt_path"] = str(target_path)
    if dry_run:
        report.update({"dry_run": True, "applied": False, "changed": False,
                       "written_manifests": [], "receipt_written": False})
        return report

    updates: list[tuple[str, dict[str, Any]]] = []
    for row in report["allocated"]:
        key = str(row["player_key"])
        try:
            manifest = store.load(key)
        except (OSError, ValueError) as exc:
            raise PortraitSlotsError(f"{key}: cannot reload manifest before writing: {exc}") from None
        current = manifest.get("portrait_id")
        if current is not None and not (isinstance(current, str) and not current.strip()):
            raise PortraitSlotsError(
                f"{key}: manifest gained portrait_id {current!r} after planning; refusing to overwrite")
        manifest["portrait_id"] = int(row["portrait_id"])
        updates.append((key, manifest))

    written_manifests: list[str] = []
    for key, manifest in updates:
        try:
            store.save(key, manifest)
        except (OSError, ValueError) as exc:
            raise PortraitSlotsError(f"{key}: cannot save manifest: {exc}") from None
        written_manifests.append(key)

    receipt = {"season": number, "rows": report["rows"]}
    receipt_text = json.dumps(receipt, indent=2) + "\n"
    receipt_written = False
    existing_text: str | None = None
    if target_path.is_file():
        try:
            existing_text = target_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            existing_text = None
    if existing_text != receipt_text:
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            temp = target_path.with_name(target_path.name + ".tmp")
            temp.write_text(receipt_text, encoding="utf-8")
            os.replace(temp, target_path)
        except OSError as exc:
            raise PortraitSlotsError(f"cannot write receipt {target_path}: {exc}") from None
        receipt_written = True

    report.update({
        "dry_run": False,
        "applied": True,
        "changed": bool(written_manifests) or receipt_written,
        "written_manifests": written_manifests,
        "receipt_written": receipt_written,
    })
    return report


# --- inventory ------------------------------------------------------------------------------------
def inventory(library: Any, snapshot: Any = None, *, reserve_ids: Iterable[int] = (),
              reserve_paths: Iterable[Path | str] = (), dds_root: Path | str | None = None,
              allow_no_coaches: bool = False) -> dict[str, Any]:
    """Report the library map and slot eligibility summary (never writes anything).

    When ``snapshot`` is omitted the live-reference exclusions are computed against an empty snapshot
    (so only library/coach-block/blocked/generic/reserve exclusions apply); pass a snapshot for the real
    eligibility view used by ``plan``.
    """
    lib = _coerce_library(library)
    snapshot_provided = snapshot is not None
    snap = (load_snapshot(snapshot, allow_no_coaches=allow_no_coaches) if snapshot is not None
            else load_snapshot({"players": [], "coaches": [], "meta": {"reader_version": 9}},
                               allow_no_coaches=True))
    reserve = _collect_reserve_ids(reserve_ids, reserve_paths, dds_root=dds_root)
    classification = _classify_slots(lib, snap, reserve, set(), allow_no_coaches=allow_no_coaches)
    assets: Mapping[int, str] = lib["assets"]
    eligible = classification["eligible"]
    return {
        "library_entries": len(assets),
        "library_source": lib.get("source"),
        "snapshot_provided": snapshot_provided,
        "blocked_ids": sorted(classification["blocked"]),
        "blocked_library_ids": sorted(classification["blocked"] & set(assets)),
        "coach_block_ids": sorted(classification["coach_block"]),
        "generic_asset_ids": sorted(classification["generic"]),
        "live_referenced_ids": sorted(classification["live"]),
        "shared_live_ids": sorted(classification["shared_live"]),
        "reserved_ids": sorted(reserve),
        "reserved_library_ids": sorted(reserve & set(assets)),
        "ambiguous_asset_ids": sorted(classification["ambiguous"]),
        "eligible_count": len(eligible),
        "eligible": [
            {"portrait_id": pid, "asset_name": _asset_name(assets[pid]), "asset_path": assets[pid]}
            for pid in eligible
        ],
    }


# --- CLI ------------------------------------------------------------------------------------------
def _add_common_inputs(parser: argparse.ArgumentParser, *, season: bool) -> None:
    if season:
        parser.add_argument("--season", type=int, required=True, metavar="N",
                            help="the draft class season, e.g. 2030")
    parser.add_argument("--library", type=Path, required=True, metavar="FILE",
                        help="player-portrait library JSON (portrait_id -> game asset path)")
    parser.add_argument("--snapshot", type=Path, required=True, metavar="SNAP",
                        help="save snapshot JSON with players[].appearance.portrait_id and coaches[].portrait")
    parser.add_argument("--reserve", action="append", type=Path, default=[], metavar="FILE",
                        help="extra reserved IDs: slots receipt JSON, pack portrait_manifest.csv, JSON list/map "
                             "(repeatable)")
    parser.add_argument("--dds-root", type=Path, default=None, metavar="DIR",
                        help="root for earlier data/headshots/dds/players/pack_*/portrait_manifest.csv "
                             "(default: repo root)")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.portrait_slots",
        description="Existing-library portrait slot allocator and inventory (P8-15): never invents a new ID, "
                    "never allocates a live player/coach slot, the coach block 5324-5484, a blocked ID, a "
                    "generic/shared slot or a reserved ID.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser(
        "plan", help="print eligible existing-library slot assignments without writing anything",
        description="Plan a class's portrait slot assignments (writes nothing: no manifest, no receipt).",
    )
    _add_common_inputs(plan, season=True)
    plan.add_argument("--limit", type=int, default=None, metavar="N",
                      help="cap how many new IDs are allocated (0 = assign none)")
    plan.add_argument("--include-all", dest="include_all", action="store_true",
                      help="target every class manifest lacking an ID, even unreviewed/rejected or imageless rows")

    apply_p = sub.add_parser(
        "apply", help="write allocated portrait IDs to class manifests + slots_<season>.json receipt",
        description="Apply a class's portrait slot assignments to its manifests and write the slots receipt.",
    )
    _add_common_inputs(apply_p, season=True)
    apply_p.add_argument("--limit", type=int, default=None, metavar="N",
                         help="cap how many new IDs are allocated (0 = assign none)")
    apply_p.add_argument("--include-all", dest="include_all", action="store_true",
                         help="target every class manifest lacking an ID, even unreviewed/rejected or imageless rows")
    apply_p.add_argument("--out", type=Path, default=None, metavar="FILE",
                         help="receipt path (default: <portrait root>/slots_<season>.json)")
    apply_p.add_argument("--dry-run", action="store_true",
                         help="print the plan; write no manifest and no receipt")

    inv = sub.add_parser(
        "inventory", help="report library/generic/live/reserved counts and eligible slots (writes nothing)",
        description="Inventory the portrait library map and which existing IDs are eligible for allocation.",
    )
    inv.add_argument("--library", type=Path, required=True, metavar="FILE",
                     help="player-portrait library JSON (portrait_id -> game asset path)")
    inv.add_argument("--snapshot", type=Path, default=None, metavar="SNAP",
                     help="optional save snapshot JSON; omit to inventory library/reserve exclusions only")
    inv.add_argument("--reserve", action="append", type=Path, default=[], metavar="FILE",
                     help="extra reserved IDs file (repeatable)")
    inv.add_argument("--dds-root", type=Path, default=None, metavar="DIR",
                     help="root for earlier pack manifests (default: repo root)")
    inv.add_argument("--json", action="store_true", help="print the full report as JSON")
    return parser


def _print_plan_text(report: Mapping[str, Any], label: str = "plan") -> None:
    print(f"[portrait_slots] season {report.get('season')}: {label} — "
          f"{len(report.get('allocated', []))} new, {len(report.get('kept', []))} kept, "
          f"{len(report.get('needs_id', []))} need an ID, "
          f"{report.get('eligible_count', 0)} eligible slot(s)")
    allocated_keys = {row["player_key"] for row in report.get("allocated", [])}
    for row in report.get("rows", []):
        tag = "new" if row["player_key"] in allocated_keys else "kept"
        print(f"[portrait_slots] {row['player_key']} <- {row['portrait_id']} "
              f"{row['asset_name']} ({tag})")
    for key in report.get("needs_id", []):
        print(f"[portrait_slots] {key}: no ID allocated (limit reached or no eligible library slot)")
    if report.get("dry_run") is False and report.get("receipt_path"):
        state = "wrote" if report.get("receipt_written") else "unchanged"
        print(f"[portrait_slots] receipt {state}: {report.get('receipt_path')}")


def _print_inventory_text(report: Mapping[str, Any]) -> None:
    print(f"[portrait_slots] library: {report['library_entries']} entries"
          + (f" ({report['library_source']})" if report.get("library_source") else ""))
    print(f"[portrait_slots] blocked: {len(report['blocked_library_ids'])} in library; "
          f"coach-block: {len(report['coach_block_ids'])}; generic: {len(report['generic_asset_ids'])}")
    print(f"[portrait_slots] live referenced: {len(report['live_referenced_ids'])} "
          f"(shared live: {len(report['shared_live_ids'])}); reserved in library: "
          f"{len(report['reserved_library_ids'])}; ambiguous assets: {len(report['ambiguous_asset_ids'])}")
    print(f"[portrait_slots] eligible: {report['eligible_count']}")
    for row in report["eligible"]:
        print(f"[portrait_slots] {row['portrait_id']} {row['asset_name']} {row['asset_path']}")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "plan":
            report = plan_allocations(
                args.season, args.library, args.snapshot, reserve_paths=args.reserve, limit=args.limit,
                include_all=args.include_all, dds_root=args.dds_root,
            )
            if args.json:
                print(json.dumps(report, indent=1))
            else:
                _print_plan_text(report, "plan")
        elif args.command == "apply":
            report = apply_allocations(
                args.season, args.library, args.snapshot, reserve_paths=args.reserve, limit=args.limit,
                include_all=args.include_all, dds_root=args.dds_root, out=args.out, dry_run=args.dry_run,
            )
            if args.json:
                print(json.dumps(report, indent=1))
            else:
                _print_plan_text(report, "apply (dry-run)" if args.dry_run else "apply")
        elif args.command == "inventory":
            report = inventory(
                args.library, args.snapshot, reserve_paths=args.reserve, dds_root=args.dds_root,
            )
            if args.json:
                print(json.dumps(report, indent=1))
            else:
                _print_inventory_text(report)
        else:  # pragma: no cover - argparse enforces the subcommand
            raise PortraitSlotsError(f"unknown command {args.command!r}")
    except (PortraitSlotsError, portrait_pack.PortraitPackError) as exc:
        print(f"[portrait_slots] {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "COACH_PORTRAIT_RANGE",
    "GENERIC_ASSET_TOKENS",
    "PORTRAIT_NAME",
    "PortraitSlotsError",
    "apply_allocations",
    "candidate_ids",
    "inventory",
    "is_generic_asset",
    "live_referenced_ids",
    "load_reserve",
    "load_snapshot",
    "main",
    "pack_manifest_ids",
    "pack_manifest_owners",
    "plan_allocations",
    "snapshot_references",
    "stored_portrait_ids",
    "stored_portrait_owners",
]
