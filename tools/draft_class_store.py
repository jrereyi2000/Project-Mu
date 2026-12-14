"""tools/draft_class_store.py: the committed draft class files and atomic staging into Madden's saves folder
(docs/in_progress/DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.1, §2.2).

Each draft season has exactly one class file in `data/draft/classes/`. Two stems are recognised, because the game's
own files carry a `CAREERDRAFT-` prefix and no extension while a writer may prefer the short form:

    data/draft/classes/CAREERDRAFT-CFB2030          # the game's name: CAREERDRAFT-CFB<season>, no extension
    data/draft/classes/cfb_2030.<ext>               # the short form, any extension the writer emits
    <either>.manifest.json                          # draft_season, file, sha256, bytes, writer, ...

`source_path(season)` resolves the one file and refuses zero or two candidates (ambiguous is never guessed). `stage`
copies it into the saves folder as `CAREERDRAFT-DRAFTCLASS` — a fixed name with no season in it, so the game's list
holds exactly one entry and no year is there for a screen reader to misread (JR, 2026-12-14) — through `<name>.tmp`
and `os.replace`, so the game never sees a half-written class. A class file already in the folder that this run did
not write is left alone and reported. The staged name is asserted outside `pipeline/watch_save.py`'s `CAREER-*` watch
pattern, or the save watcher would snapshot a class as a save (`assert_unwatched`); `CAREERDRAFT-DRAFTCLASS` does not
match that pattern.

`verify(season, snapshot)` is the read-back after the import and an in-game save: it compares the snapshot's
`draft_class` (DraftPlayer rows whose Player is a Draft prospect — names come from the snapshot's `players` by pgid)
against the manifest, through `pipeline.load_save.normalize_player_name`, and reports missing, extra and count
mismatches.

    python3 -m tools.draft_class_store stage --season 2030 [--saves DIR] [--src PATH] [--dry-run]
    python3 -m tools.draft_class_store verify --season 2030 --snapshot SNAP.json

`--dry-run` copies nothing and writes nothing. `--help` exits 0 without reading a database.

Env: MU_DRAFT_CLASS_DIR (the class folder; default `<repo>/data/draft/classes`), MADDEN_SAVES_DIR (the default for
`stage --saves`).
"""
import argparse
import fnmatch
import hashlib
import json
import os
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CLASS_SUBDIR = Path("data") / "draft" / "classes"
MANIFEST_SUFFIX = ".manifest.json"
# The stems a season's class file may carry: the game's own (CAREERDRAFT-CFB<season>, as PC-2 syncs them) and a short
# form a writer may prefer. Either may carry an extension; the game's own files carry none.
CLASS_STEMS = ("CAREERDRAFT-CFB{season}", "cfb_{season}")
# The staged name is fixed and carries no season: the game lists a class by its filename, and a year in that filename
# is the one thing a screen reader can misread and silently import the wrong class (JR, 2026-12-14). The season is
# known from the pipeline, never read off the screen.
STAGED_NAME = "CAREERDRAFT-DRAFTCLASS"
# pipeline.watch_save.find_save_files' default pattern: anything matching it is snapshotted as a save.
WATCH_PATTERN = "CAREER-*"
ENV_CLASS_DIR = "MU_DRAFT_CLASS_DIR"
ENV_SAVES_DIR = "MADDEN_SAVES_DIR"
CHUNK = 1 << 20


def class_dir():
    """The folder holding the committed class files: MU_DRAFT_CLASS_DIR, else <repo>/data/draft/classes."""
    override = os.environ.get(ENV_CLASS_DIR)
    if override:
        return Path(override).expanduser()
    return REPO_ROOT / CLASS_SUBDIR


def manifest_path(season):
    """The default manifest path for a season, used when writing one (`source_path` reads the file's own stem)."""
    return class_dir() / f"cfb_{int(season)}{MANIFEST_SUFFIX}"


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_beside(path):
    """The sibling manifest of a class file (`cfb_2030.fbmod` -> `cfb_2030.manifest.json`)."""
    name = path.name
    stem = name.split(".", 1)[0] if "." in name else name
    return path.with_name(stem + MANIFEST_SUFFIX)


def _load_manifest_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"draft_class_store: cannot read manifest {path}: {exc}")
    if not isinstance(manifest, dict):
        raise SystemExit(f"draft_class_store: manifest {path} is not a JSON object")
    return manifest


def _validate_class(path, manifest, season=None):
    """Refuse a class whose manifest has no sha256, or whose sha256 is not the file's."""
    label = f"the {season} class" if season is not None else "the class"
    want = str(manifest.get("sha256") or "").strip().lower()
    if not want:
        raise SystemExit(f"draft_class_store: {_manifest_beside(path)} has no sha256; refusing {path}")
    got = _sha256(path)
    if want != got:
        raise SystemExit(
            f"draft_class_store: {path.name} sha256 is {got}, but its manifest says {want}: "
            f"the class file and its manifest disagree, so {label} is refused"
        )
    declared = manifest.get("file")
    if declared and Path(str(declared)).name != path.name:
        print(
            f"draft_class_store: warning: {_manifest_beside(path).name} names file {declared!r}, "
            f"but the class file is {path.name}",
            file=sys.stderr,
        )
    return manifest


def _candidates_in(directory, season):
    """Every class file for a season in `directory`, under either stem, with or without an extension."""
    directory = Path(directory)
    if not directory.is_dir():
        return []
    season = int(season)
    found = []
    for stem in CLASS_STEMS:
        prefix = stem.format(season=season)
        for path in directory.iterdir():
            if not path.is_file() or path.name.endswith(MANIFEST_SUFFIX):
                continue
            if not path.name.startswith(prefix):
                continue
            rest = path.name[len(prefix):]
            if rest == "" or rest.startswith("."):
                found.append(path)
    return sorted(set(found))


def _candidates(season):
    """The season's class files in the class folder."""
    return _candidates_in(class_dir(), season)


def _class_files_in(directory):
    """Every class file in a folder, whatever its season: either stem plus the fixed staged name."""
    directory = Path(directory)
    if not directory.is_dir():
        return []
    found = []
    for path in directory.iterdir():
        name = path.name
        if not path.is_file() or name.endswith(MANIFEST_SUFFIX):
            continue
        if name == STAGED_NAME or re.match(r"^(?:CAREERDRAFT-CFB|cfb_)\d+(?:\.|$)", name):
            found.append(path)
    return sorted(found)


def source_path(season):
    """The season's one class file, as a Path. Zero or more than one candidate is refused, never guessed, and a
    manifest whose sha256 does not match its file is refused too."""
    season = int(season)
    directory = class_dir()
    candidates = _candidates(season)
    if not candidates:
        raise SystemExit(
            f"draft_class_store: no class file for season {season} in {directory} "
            f"(expected exactly one cfb_{season}.<ext>)"
        )
    if len(candidates) > 1:
        names = ", ".join(p.name for p in candidates)
        raise SystemExit(
            f"draft_class_store: {len(candidates)} class files for season {season} in {directory} "
            f"({names}): exactly one is allowed, and an ambiguous season is never guessed"
        )
    path = candidates[0]
    manifest_file = _manifest_beside(path)
    if not manifest_file.is_file():
        raise SystemExit(
            f"draft_class_store: {path.name} has no manifest {manifest_file.name}; "
            f"the writer must emit sha256 and bytes beside the class, so the class is refused"
        )
    _validate_class(path, _load_manifest_file(manifest_file), season)
    return path


def assert_unwatched(name):
    """Refuse a staged name that pipeline/watch_save.py's default `CAREER-*` pattern would snapshot as a save."""
    leaf = Path(str(name)).name
    if fnmatch.fnmatch(leaf, WATCH_PATTERN):
        raise SystemExit(
            f"draft_class_store: refusing {leaf!r}: it matches pipeline/watch_save.py's {WATCH_PATTERN} pattern, "
            f"so the save watcher would snapshot the staged class as a save"
        )


def _copy_hashing(source, target):
    """Copy source to target, returning (sha256 of the bytes written, byte count)."""
    digest = hashlib.sha256()
    size = 0
    with open(source, "rb") as src, open(target, "wb") as dst:
        for chunk in iter(lambda: src.read(CHUNK), b""):
            digest.update(chunk)
            dst.write(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def stage(season, saves_dir, src=None, dry_run=False, name=None):
    """Copy the season's class into the saves folder under the fixed staged name, atomically.

    The copy is written under the fixed `STAGED_NAME` (`CAREERDRAFT-DRAFTCLASS`), never the season's own filename: the
    game lists a class by its filename, so a fixed name gives the list exactly one entry and leaves no year for a
    screen reader to misread. A class file already in the folder that this run did not write is left alone and
    reported on stderr, so the list's other entries are always visible. The copy goes to `<saves_dir>/.<name>.tmp`
    and is `os.replace`d into place, so the game never sees a partial class. Returns
    `{source, target, sha256, bytes, dry_run}`; with dry_run nothing is copied or written.

    `src` overrides the season's class file (its manifest, when present, is checked the same way). `name` overrides
    the staged filename and should only be used when the game is known to accept another one.
    """
    season = int(season)
    if src:
        source = Path(src).expanduser()
        if not source.is_file():
            raise SystemExit(f"draft_class_store: no class file at {source}")
        manifest_file = _manifest_beside(source)
        if manifest_file.is_file():
            _validate_class(source, _load_manifest_file(manifest_file), season)
    else:
        source = source_path(season)

    saves = Path(saves_dir).expanduser()
    target = saves / (name or STAGED_NAME)
    assert_unwatched(target.name)

    result = {
        "source": str(source),
        "target": str(target),
        "sha256": _sha256(source),
        "bytes": source.stat().st_size,
        "dry_run": bool(dry_run),
    }
    if dry_run:
        return result

    saves.mkdir(parents=True, exist_ok=True)
    tmp = saves / f".{target.name}.tmp"
    try:
        result["sha256"], result["bytes"] = _copy_hashing(source, tmp)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()

    # Never delete a class file this run did not write (JR's synced seasons live here too). Say what else the list
    # will show, so an unexpected entry is visible rather than silent.
    others = [p.name for p in _class_files_in(saves) if p != target]
    if others:
        print(
            f"draft_class_store: {len(others)} other class file(s) are in {saves} and will also be listed: "
            + ", ".join(sorted(others)),
            file=sys.stderr,
        )
    return result


def _manifest_names(manifest):
    """The expected prospect names the manifest carries, if it carries any.

    `prospects` is a count in the plan's manifest, but a writer that knows the rows may store the list instead (a
    list of 'First Last' strings, or of dicts with first_name/last_name, full_name or name). `names` is accepted as
    the explicit form. A count-only manifest has no names, and verify then checks the count alone.
    """
    items = manifest.get("names")
    if not isinstance(items, list):
        items = manifest.get("prospects")
    if not isinstance(items, list):
        return []
    names = []
    for item in items:
        if isinstance(item, str):
            full = item.strip()
        elif isinstance(item, dict):
            first = str(item.get("first_name") or "").strip()
            last = str(item.get("last_name") or "").strip()
            full = f"{first} {last}".strip() if (first or last) else str(
                item.get("full_name") or item.get("name") or ""
            ).strip()
        else:
            full = str(item or "").strip()
        if full:
            names.append(full)
    return names


def _manifest_count(manifest, expected_names):
    """The manifest's prospect count: `prospects` as an int, else `prospect_count`, else the known names' length."""
    for key in ("prospects", "prospect_count"):
        value = manifest.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return len(expected_names) if expected_names else None


def _snapshot_names(snapshot):
    """The names of the class in a save-reader snapshot, in the snapshot's `draft_class` order.

    `draft_class` entries are DraftPlayer rows ({pgid, draft_position, initial_draft_rank, true_overall_ranking,
    visible}); the name lives on the Draft-status player that pgid points at in `players`. A hand-made snapshot that
    carries names on the entry itself is read directly.
    """
    players = {}
    for player in snapshot.get("players") or []:
        pgid = player.get("pgid")
        if pgid is not None:
            players[str(pgid)] = player
    names = []
    for entry in snapshot.get("draft_class") or []:
        first = str(entry.get("first_name") or "").strip()
        last = str(entry.get("last_name") or "").strip()
        if not (first or last) and entry.get("pgid") is not None:
            player = players.get(str(entry["pgid"])) or {}
            first = str(player.get("first_name") or "").strip()
            last = str(player.get("last_name") or "").strip()
        if first or last:
            full = f"{first} {last}".strip()
        else:
            full = str(entry.get("full_name") or entry.get("name") or "").strip()
        names.append(full)
    return names


def verify(season, snapshot):
    """Compare a snapshot's `draft_class` with the season's manifest through normalize_player_name.

    Returns `{ok, expected_count, actual_count, missing_names, extra_names}`. A name in the manifest and not in the
    save is missing; a name in the save and not in the manifest is extra; the counts are the manifest's `prospects`
    and the snapshot's `draft_class` length. Names compare case- and punctuation-insensitively and without suffixes
    (Jr/Sr/II-V) through `pipeline.load_save.normalize_player_name`.
    """
    season = int(season)
    if isinstance(snapshot, (str, os.PathLike)):
        path = Path(snapshot).expanduser()
        try:
            with open(path, encoding="utf-8") as fh:
                snapshot = json.load(fh)
        except (OSError, ValueError) as exc:
            raise SystemExit(f"draft_class_store: cannot read snapshot {path}: {exc}")
    if not isinstance(snapshot, dict):
        raise SystemExit("draft_class_store: verify needs a snapshot dict or a snapshot JSON file")

    source = source_path(season)
    manifest = _load_manifest_file(_manifest_beside(source))
    expected_names = _manifest_names(manifest)
    expected_count = _manifest_count(manifest, expected_names)
    if expected_count is None:
        raise SystemExit(
            f"draft_class_store: the manifest for {season} has no prospects count and no names, "
            f"so the imported class cannot be verified against it"
        )

    actual_names = _snapshot_names(snapshot)
    from pipeline.load_save import normalize_player_name

    missing, extra = [], []
    if expected_names:
        # A count-only manifest has no names to compare, so verify checks the count alone.
        expected = {}
        for name in expected_names:
            expected.setdefault(normalize_player_name(name), name)
        actual = {}
        for name in actual_names:
            actual.setdefault(normalize_player_name(name), name)
        missing = sorted(expected[key] for key in expected.keys() - actual.keys())
        extra = sorted(actual[key] for key in actual.keys() - expected.keys())
    return {
        "ok": expected_count == len(actual_names) and not missing and not extra,
        "expected_count": expected_count,
        "actual_count": len(actual_names),
        "missing_names": missing,
        "extra_names": extra,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.draft_class_store",
        description="The committed draft class files: atomic staging into Madden's saves folder and read-back "
        "verification against the class manifest (DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN §2.1, §2.2).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    stage_parser = sub.add_parser("stage", help=f"copy the season's class to <saves>/{STAGED_NAME}")
    stage_parser.add_argument("--season", type=int, required=True, help="draft season (the class year)")
    stage_parser.add_argument(
        "--saves",
        default=None,
        help="Madden's saves folder (default: MADDEN_SAVES_DIR, else the current directory)",
    )
    stage_parser.add_argument("--src", default=None, help="an explicit class file instead of the season's")
    stage_parser.add_argument(
        "--name", default=None, help="the staged filename (default: the source's own name, e.g. CAREERDRAFT-CFB2030)"
    )
    stage_parser.add_argument("--dry-run", action="store_true", help="print the plan and copy nothing")

    verify_parser = sub.add_parser("verify", help="compare a snapshot's draft_class with the season's manifest")
    verify_parser.add_argument("--season", type=int, required=True, help="draft season (the class year)")
    verify_parser.add_argument("--snapshot", required=True, help="the save-reader snapshot JSON to compare")

    args = parser.parse_args(argv)

    if args.command == "stage":
        saves_dir = args.saves or os.environ.get(ENV_SAVES_DIR) or "."
        result = stage(args.season, saves_dir, src=args.src, dry_run=args.dry_run, name=args.name)
        for key in ("source", "target", "sha256", "bytes"):
            print(f"{key}: {result[key]}")
        if result["dry_run"]:
            print("dry_run: true (nothing copied)")
        return 0

    result = verify(args.season, args.snapshot)
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["ok"]:
        print(f"verify: OK, {result['actual_count']} prospects match the {args.season} class")
        return 0
    print(
        f"verify: FAILED, expected {result['expected_count']} got {result['actual_count']}; "
        f"{len(result['missing_names'])} missing, {len(result['extra_names'])} extra",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
