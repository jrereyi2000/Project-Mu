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

The run is idempotent: a second run installs nothing new, allocates nothing, and leaves
`portrait_manifest.csv` byte-identical. `--dry-run` prints the plan and writes nothing (no DDS, no
CSV, no manifest change).

    python3 -m headshots.portraits.install --class-season 2030 [--range 6000-6200] [--dry-run]
                                           [--dds-root DIR]

Env: MU_PORTRAIT_DIR (the portrait tree; default `<repo>/data/portraits`), read through `store`.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path
from typing import Any, Mapping

from headshots.portrait_converter.converter import to_portrait
from headshots.portraits import store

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


def installable(manifest: Mapping[str, Any]) -> bool:
    """Whether a portrait may be installed: `qa.eyeball == "ok"`, or an explicit `approved is True`.

    A rejected portrait, and one nobody has reviewed, is never installed. `approved is True` is
    strict on purpose: a truthy string is not an approval.
    """
    if not isinstance(manifest, Mapping):
        return False
    qa = manifest.get("qa") if isinstance(manifest.get("qa"), Mapping) else {}
    return qa.get("eyeball") == "ok" or manifest.get("approved") is True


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
        except (OSError, ValueError):
            continue
        if isinstance(manifest, Mapping):
            stored = _as_id(manifest.get("portrait_id"))
            if stored is not None:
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


def _csv_text(rows: list[dict]) -> str:
    """The pack manifest as CSV text, in the coach pack's dialect (a `DictWriter`, `\\r\\n` rows)."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(MANIFEST_COLUMNS), extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def _merge_rows(existing: list[dict], new_rows: list[dict]) -> list[dict]:
    """The pack's rows: what was there before plus the new ones, one per ID, sorted by ID."""
    rows: dict[int, dict] = {}
    for row in existing:
        portrait_id = _as_id(row.get("portrait_id"))
        if portrait_id is not None:
            rows[portrait_id] = {name: row.get(name, "") for name in MANIFEST_COLUMNS}
    for row in new_rows:
        rows[int(row["portrait_id"])] = {name: row.get(name, "") for name in MANIFEST_COLUMNS}
    return [rows[key] for key in sorted(rows)]


def _write_manifest(path: Path, rows: list[dict]) -> bool:
    """Write the pack manifest when its text changed; returns whether anything was written."""
    text = _csv_text(rows)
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


def install(season: Any, *, id_range: tuple[int, int] | None = None, dry_run: bool = False,
            dds_root: Path | str | None = None, log_fn: Any = print) -> dict:
    """Install the class's approved portraits as a DDS pack; return the report (plan §2.9).

    For every portrait of `store.iter_class(season)` that `installable` accepts: convert
    `portrait.png` to a 512x512 BC3 texture, write `<pack_dir>/<portrait_id>.dds`, and add a row to the
    pack's `portrait_manifest.csv`. A portrait without an ID is given the lowest free integer of
    `id_range` (inclusive, never an ID an earlier pack manifest names and never one in the coach
    block), and that ID is written back to the portrait's manifest; with no `id_range` it is reported
    under `needs_id` and nothing is written for it.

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
    root = Path(dds_root) if dds_root is not None else DEFAULT_DDS_ROOT
    target = pack_dir(number, root)
    manifest_path = target / MANIFEST_NAME
    limits = _check_range(id_range)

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
        texture = to_portrait(data, width=TEXTURE_SIZE, height=TEXTURE_SIZE, fmt=TEXTURE_FORMAT)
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
                    "portrait_manifest.csv, allocating a portrait ID to each portrait without one.",
    )
    parser.add_argument("--class-season", type=int, required=True, metavar="N",
                        help="the draft class season, e.g. 2030")
    parser.add_argument("--range", dest="id_range", type=_range_argument, default=None, metavar="LO-HI",
                        help="the inclusive portrait-ID block to allocate from, e.g. 6000-6200 "
                             "(outside the coach block 5324-5484); omit to install only portraits that "
                             "already carry an ID")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the plan; write no DDS, no CSV and no manifest change")
    parser.add_argument("--dds-root", type=Path, default=None, metavar="DIR",
                        help="the root the pack goes under (default: the repo root, so "
                             "data/headshots/dds/players/pack_<N>)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        report = install(args.class_season, id_range=args.id_range, dry_run=args.dry_run,
                         dds_root=args.dds_root)
    except ValueError as exc:
        print(f"[portrait_install] {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_DDS_ROOT",
    "PLAYERS_DDS_SUBPATH",
    "MANIFEST_NAME",
    "MANIFEST_COLUMNS",
    "COACH_PORTRAIT_RANGE",
    "TEXTURE_SIZE",
    "TEXTURE_FORMAT",
    "players_root",
    "pack_dir",
    "installable",
    "install",
    "main",
]
