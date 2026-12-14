"""The portrait store: one folder per player under `data/portraits/`, keyed and manifest-backed
(DRAFT_CLASS_IMPORT_AND_PORTRAITS_PLAN.md §2.6).

A portrait folder holds four files, and this module reads and writes exactly one of them:

    data/portraits/<player_key>/source.<ext>     # the collected photo, or the generated base
    data/portraits/<player_key>/normalized.png   # the canonical 896x1152 crop
    data/portraits/<player_key>/portrait.png     # the reviewed result (after the passes)
    data/portraits/<player_key>/manifest.json    # the row this module owns

`key_for(player)` is the folder name, and it is stable across a rename whenever the player carries an
identifier: a save prospect's `pgid` (`pg<pgid>`), then Mu's own `player_id` (`mu<player_id>`), and only a
player with neither falls back to a name slug (`s<season>-<slug>-<position>`), which a rename changes.

The manifest is the plan's §2.6 row:

    {"player_key", "name", "position", "pgid", "class_season",
     "source_kind": "photo"|"generated", "photo_year": 2026, "source_url"|"source_note",
     "route": "browser"|"openai"|"agy", "passes": [2, 4], "prompt_sha256",
     "qa": {"eyeball": "ok"|"reject", "note": ""}, "portrait_id", "approved", "updated_at"}

`save` fills every known field that the caller did not set, stamps `updated_at` and replaces the file
atomically; any key it does not know (a later unit's own field) survives a load/save round trip untouched.

    from headshots.portraits import store
    key = store.key_for({"pgid": 12345, "name": "John Smith"})   # "pg12345"
    store.save(key, store.new_manifest(name="John Smith", position="QB", class_season=2030))

Env: MU_PORTRAIT_DIR (the portrait tree; default `<repo>/data/portraits`).
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = REPO_ROOT / "data" / "portraits"
#: The folder named by MU_PORTRAIT_DIR, else the repo's own tree. `portrait_root()` reads the environment
#: every call, so a test or a batch can point one process at a scratch tree without re-importing.
PORTRAIT_ROOT = DEFAULT_ROOT
ENV_ROOT = "MU_PORTRAIT_DIR"

MANIFEST_NAME = "manifest.json"
QA_VERDICTS = ("ok", "reject", None)

#: The manifest's known fields and their empty values (plan §2.6). A caller's value always wins.
DEFAULTS: dict[str, Any] = {
    "player_key": None,
    "name": "",
    "position": None,
    "pgid": None,
    "class_season": None,
    "source_kind": "generated",
    "photo_year": None,
    "source_url": None,
    "source_note": None,
    "route": None,
    "passes": [],
    "prompt_sha256": None,
    "qa": {"eyeball": None, "note": ""},
    "portrait_id": None,
    "approved": False,
    "updated_at": None,
}


# --- root and keys --------------------------------------------------------------------------------
def portrait_root() -> Path:
    """The portrait tree: MU_PORTRAIT_DIR when set, else `<repo>/data/portraits`."""
    override = os.environ.get(ENV_ROOT)
    if override:
        return Path(override).expanduser()
    return PORTRAIT_ROOT


def _field(player: Any, *names: str) -> Any:
    """One field of a player dict, a row mapping or an object; the first name that is present wins."""
    for name in names:
        if isinstance(player, Mapping):
            if name in player and player[name] not in (None, ""):
                return player[name]
        else:
            value = getattr(player, name, None)
            if value not in (None, ""):
                return value
    return None


def _identifier(value: Any, label: str) -> str:
    """`123`, `'123'` and `123.0` all render as `123`; anything else is a programming error."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"key_for: {label} {value!r} is not an integer id")
    if number < 0:
        raise ValueError(f"key_for: {label} {value!r} is negative")
    return str(number)


def _slug(name: str) -> str:
    from pipeline.load_save import normalize_player_name  # the repo's one name key

    slug = normalize_player_name(name).replace(" ", "-")
    if not slug:
        raise ValueError(f"key_for: {name!r} normalises to an empty name slug")
    return slug


def _position_token(position: Any) -> str:
    token = re.sub(r"[^a-z0-9]", "", str(position or "").lower())
    return token or "na"


def key_for(player: Any) -> str:
    """The portrait folder name for one player (plan §2.6).

    `pg<pgid>` when the player carries a save/game id, else `mu<player_id>`, else
    `s<season>-<slug of the normalised name>-<position>`. The first two are stable across a rename; the
    slug is not, which is why it is the last resort.
    """
    pgid = _field(player, "pgid", "madden_pgid")
    if pgid is not None:
        return f"pg{_identifier(pgid, 'pgid')}"
    player_id = _field(player, "player_id", "id")
    if player_id is not None:
        return f"mu{_identifier(player_id, 'player_id')}"
    name = _field(player, "name", "full_name", "player_name")
    if not name:
        raise ValueError("key_for: a player with no pgid, no player_id and no name has no key")
    season = _field(player, "season", "class_season", "draft_season")
    if season is None:
        raise ValueError(f"key_for: {name!r} has no pgid and no player_id, so the key needs a season "
                         "(class_season) to be stable")
    return f"s{_identifier(season, 'class_season')}-{_slug(str(name))}-{_position_token(_field(player, 'position', 'pos'))}"


def portrait_dir(key: str) -> Path:
    """The folder for one key, refusing a key that could escape the portrait tree."""
    text = str(key or "")
    if not text or text in (".", "..") or "/" in text or "\\" in text:
        raise ValueError(f"portrait_dir: {key!r} is not a portrait key")
    return portrait_root() / text


def manifest_path(key: str) -> Path:
    return portrait_dir(key) / MANIFEST_NAME


# --- manifest -------------------------------------------------------------------------------------
def new_manifest(**fields: Any) -> dict:
    """Every field of plan §2.6 set to its empty value, then the caller's fields on top.

    `passes` and `qa` are built fresh, so two manifests never share a list or a dict.
    """
    manifest = {name: (list(value) if isinstance(value, list) else dict(value) if isinstance(value, dict) else value)
                for name, value in DEFAULTS.items()}
    manifest.update({name: value for name, value in fields.items()})
    return manifest


def load(key: str) -> dict:
    """The manifest of one portrait, exactly as stored. A missing folder or file raises FileNotFoundError."""
    path = manifest_path(key)
    try:
        with open(path, encoding="utf-8") as handle:
            manifest = json.load(handle)
    except FileNotFoundError:
        raise FileNotFoundError(f"no portrait manifest at {path}") from None
    if not isinstance(manifest, dict):
        raise ValueError(f"{path} is not a manifest object")
    return manifest


def save(key: str, manifest: Mapping[str, Any]) -> Path:
    """Write one manifest atomically (temp file in the folder, then `os.replace`).

    Known fields the caller omitted are filled from `DEFAULTS`, `player_key` is the key and `updated_at`
    is stamped; unknown keys are kept. Returns the manifest path.
    """
    target = manifest_path(key)
    payload = new_manifest(**dict(manifest))
    payload["player_key"] = str(key)
    payload["updated_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(MANIFEST_NAME + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, target)
    return target


def set_qa(key: str, verdict: str | None, note: str | None = "") -> dict:
    """Record one review verdict in the manifest: `eyeball` `ok` or `reject`, with its note."""
    if verdict not in QA_VERDICTS:
        raise ValueError(f"set_qa: verdict must be one of {QA_VERDICTS}, not {verdict!r}")
    manifest = load(key)
    manifest["qa"] = {"eyeball": verdict, "note": str(note or "")}
    save(key, manifest)
    return load(key)


def iter_class(season: int | str) -> list[dict]:
    """Every readable manifest of one draft class, sorted by `player_key`.

    A folder without a manifest, a manifest that will not parse, and a manifest whose `class_season` is
    another class are skipped, so one damaged row cannot hide the rest of the class.
    """
    root = portrait_root()
    if not root.is_dir():
        return []
    try:
        wanted = int(season)
    except (TypeError, ValueError):
        raise ValueError(f"iter_class: season {season!r} is not a number")
    rows: list[dict] = []
    for folder in sorted(root.iterdir()):
        path = folder / MANIFEST_NAME
        if not folder.is_dir() or not path.is_file():
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                manifest = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(manifest, dict):
            continue
        try:
            if int(manifest.get("class_season")) != wanted:
                continue
        except (TypeError, ValueError):
            continue
        manifest["player_key"] = manifest.get("player_key") or folder.name
        rows.append(manifest)
    rows.sort(key=lambda row: str(row["player_key"]))
    return rows


def keys(season: int | str) -> list[str]:
    """The keys of one class, in `iter_class` order."""
    return [str(row["player_key"]) for row in iter_class(season)]


__all__ = [
    "PORTRAIT_ROOT",
    "DEFAULT_ROOT",
    "ENV_ROOT",
    "MANIFEST_NAME",
    "QA_VERDICTS",
    "DEFAULTS",
    "portrait_root",
    "key_for",
    "portrait_dir",
    "manifest_path",
    "new_manifest",
    "load",
    "save",
    "set_qa",
    "iter_class",
    "keys",
]
