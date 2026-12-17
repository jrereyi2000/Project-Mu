"""Year-keyed seasonal portrait storage layered over the base portrait tree
(SEASONAL_PORTRAIT_PLAN.md §2.2, §2.3, U1).

The base tree in `headshots.portraits.store` is unchanged: one folder per player key with the base
`manifest.json`, `normalized.png`, `portrait.png` and `source.*`. This module adds the year layer inside
each player folder and one global ledger per season:

    data/portraits/
    ├── <player_key>/
    │   ├── manifest.json                      # base identity, may gain optional appearance_state_v1
    │   ├── normalized.png / portrait.png / source.*
    │   └── seasons/<YYYY>/
    │       ├── manifest.json                  # approved season record (schema v1)
    │       ├── portrait.png                   # approved result for that season
    │       └── attempts/<NNN>/
    │           ├── portrait.png
    │           └── attempt.json               # provenance, qa, error; never deleted
    └── seasons/                               # reserved root (no manifest.json; ignored by store.iter_class)
        └── <YYYY>/
            ├── plan.json                      # immutable season plan (replan only with force)
            └── run_<UTC>.json                 # per-invocation run log

Everything is offline and atomic (temp file + `os.replace`). A season is a four-digit positive year
(`1000..9999`, int or numeric string); a portrait key is the base store's key (`store.portrait_dir` rules)
and may not be the reserved `seasons` folder. A later season never edits an earlier year's folder.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from headshots.portraits import store

#: Folder names inside the portrait root and inside each player folder.
SEASONS_DIRNAME = "seasons"
ATTEMPTS_DIRNAME = "attempts"
MANIFEST_NAME = store.MANIFEST_NAME
PORTRAIT_NAME = "portrait.png"
NORMALIZED_NAME = "normalized.png"
SOURCE_GLOB = "source.*"
PLAN_NAME = "plan.json"
RUN_LOG_PREFIX = "run_"
ATTEMPT_IMAGE_NAME = PORTRAIT_NAME
ATTEMPT_MANIFEST_NAME = "attempt.json"

#: Schema identifiers written into every seasonal manifest / attempt / state record.
SCHEMA_VERSION = 1
SEASON_MANIFEST_KIND = "season_portrait"
ATTEMPT_KIND = "season_attempt"

#: The four-digit season validator: an int in 1000..9999 or a plain numeric string of four digits.
_SEASON_RE = re.compile(r"^\d{4}$")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SAFE_STAMP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")

#: Approved season manifest fields (plan §2.2, schema v1). Mutable defaults are deep-copied per manifest.
SEASON_DEFAULTS: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "kind": SEASON_MANIFEST_KIND,
    "season": None,
    "player_key": None,
    "pgid": None,
    "name": "",
    "position": None,
    "person_kind": None,
    "release_eligible": None,
    "team": None,
    "age": None,
    "portrait_id": None,
    "base": None,
    "prior": None,
    "appearance_before": None,
    "appearance_after": None,
    "plan": None,
    "prompt_sha256": None,
    "passes": [],
    "route": None,
    "backend": None,
    "attempt": None,
    "approval": None,
    "portrait_sha256": None,
    "carry_forward": False,
    "updated_at": None,
}

#: Attempt manifest fields (plan §2.2/§2.7): provenance, output sha, qa and error never deleted.
ATTEMPT_DEFAULTS: dict[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "kind": ATTEMPT_KIND,
    "season": None,
    "player_key": None,
    "attempt": None,
    "route": None,
    "backend": None,
    "prompt": None,
    "prompt_sha256": None,
    "seed": None,
    "backend_config_sha256": None,
    "input_sha256": [],
    "passes": [],
    "portrait_sha256": None,
    "image": ATTEMPT_IMAGE_NAME,
    "qa": {"eyeball": None, "note": ""},
    "error": None,
    "created_at": None,
    "updated_at": None,
}

#: Fields an attempt may carry into the approved season manifest (unknown fields stay on the attempt).
_PROMOTE_FROM_ATTEMPT = (
    "pgid",
    "name",
    "position",
    "person_kind",
    "release_eligible",
    "team",
    "age",
    "portrait_id",
    "base",
    "prior",
    "appearance_before",
    "appearance_after",
    "plan",
    "prompt_sha256",
    "passes",
    "route",
    "backend",
    "carry_forward",
)

#: Person kinds and release eligibility (plan §2.1/§2.6, Q6).
RELEASE_ELIGIBLE_KINDS = frozenset({"canonical_cast", "generated", "cfb_fictional"})
RELEASE_INELIGIBLE_KINDS = frozenset({"real_photo", "real_veteran"})
ALL_PERSON_KINDS = RELEASE_ELIGIBLE_KINDS | RELEASE_INELIGIBLE_KINDS

#: Known appearance_state_v1 fields and their expected JSON types.
_APPEARANCE_STRING_FIELDS = (
    "hair_texture",
    "hair_length",
    "hair_style",
    "hair_color",
    "facial_hair",
    "hairline",
)
_APPEARANCE_BOOL_FIELDS = ("age_up_done",)


# --- time / atomic file helpers -------------------------------------------------------------------
def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _write_atomic(path: Path, data: bytes) -> None:
    """Write bytes next to `path` and `os.replace` it in one step; leave no `.tmp` on failure."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
        try:
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
        except OSError:
            dir_fd = None
        if dir_fd is not None:
            try:
                os.fsync(dir_fd)
            except OSError:
                pass
            finally:
                os.close(dir_fd)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def _json_bytes(payload: Any) -> bytes:
    return (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _write_json_atomic(path: Path, payload: Any) -> Path:
    _write_atomic(path, _json_bytes(payload))
    return Path(path)


def _read_json_object(path: Path, label: str) -> dict:
    """Read one JSON object; missing -> FileNotFoundError, corrupt/non-object -> ValueError."""
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except FileNotFoundError:
        raise FileNotFoundError(f"no {label} at {path}") from None
    except (OSError, ValueError) as exc:
        raise ValueError(f"{label} at {path} is not valid JSON: {exc}") from None
    if not isinstance(payload, dict):
        raise ValueError(f"{label} at {path} is not a JSON object")
    return payload


# --- validation: seasons, keys, numbers, PNG ------------------------------------------------------
def validate_season(season: Any) -> int:
    """A four-digit positive year (`int` or numeric string); refuse bool, negative, non-4-digit, escapes."""
    if isinstance(season, bool):
        raise ValueError(f"season {season!r} is not a four-digit year")
    if isinstance(season, int):
        number = season
    elif isinstance(season, str):
        text = season.strip()
        if not _SEASON_RE.match(text):
            raise ValueError(f"season {season!r} is not a four-digit year")
        number = int(text)
    else:
        raise ValueError(f"season {season!r} is not a four-digit year")
    if not (1000 <= number <= 9999):
        raise ValueError(f"season {season!r} is not a four-digit positive year")
    return number


def validate_key(key: Any) -> str:
    """A valid portrait key (the base store's rules) that is not the reserved `seasons` folder."""
    try:
        store.portrait_dir(key)
    except ValueError:
        raise ValueError(f"{key!r} is not a portrait key") from None
    text = str(key or "")
    if text == SEASONS_DIRNAME:
        raise ValueError(f"{key!r} is the reserved {SEASONS_DIRNAME!r} folder, not a portrait key")
    if "/" in text or "\\" in text or text in (".", ".."):
        raise ValueError(f"{key!r} is not a portrait key")
    return text


def validate_attempt_number(number: Any) -> int:
    """A positive attempt number (`int` or numeric string), never bool/negative/zero."""
    if isinstance(number, bool):
        raise ValueError(f"attempt number {number!r} is not a positive integer")
    if isinstance(number, int):
        value = number
    elif isinstance(number, str):
        text = number.strip()
        if not text.isdigit():
            raise ValueError(f"attempt number {number!r} is not a positive integer")
        value = int(text)
    else:
        raise ValueError(f"attempt number {number!r} is not a positive integer")
    if value < 1:
        raise ValueError(f"attempt number {number!r} must be positive")
    return value


def is_png_bytes(data: Any) -> bool:
    """Whether `data` is non-empty PNG bytes (the 8-byte PNG signature)."""
    return isinstance(data, (bytes, bytearray)) and len(data) >= len(_PNG_SIGNATURE) and \
        bytes(data[:len(_PNG_SIGNATURE)]) == _PNG_SIGNATURE


def _require_png(data: Any, where: str) -> bytes:
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError(f"{where}: image bytes must be bytes, not {type(data).__name__}")
    raw = bytes(data)
    if not is_png_bytes(raw):
        raise ValueError(f"{where}: image bytes are empty or not a PNG")
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as image:
            if image.format != "PNG":
                raise ValueError(f"{where}: image is {image.format!r}, not PNG")
            image.verify()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"{where}: image is not a valid PNG: {exc}") from None
    return raw


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _season_folder(number: int) -> str:
    return f"{number:04d}"


def _attempt_folder(number: int) -> str:
    return f"{number:03d}"


# --- roots and paths ------------------------------------------------------------------------------
def seasons_root() -> Path:
    """The global ledger root, `<portrait_root>/seasons`."""
    return store.portrait_root() / SEASONS_DIRNAME


def season_dir(season: int | str) -> Path:
    """The global ledger folder for one season, `<portrait_root>/seasons/<YYYY>`."""
    number = validate_season(season)
    return seasons_root() / _season_folder(number)


def player_season_dir(key: str, season: int | str) -> Path:
    """The year folder for one player, `<portrait_root>/<key>/seasons/<YYYY>`."""
    valid_key = validate_key(key)
    number = validate_season(season)
    return store.portrait_dir(valid_key) / SEASONS_DIRNAME / _season_folder(number)


def season_manifest_path(key: str, season: int | str) -> Path:
    return player_season_dir(key, season) / MANIFEST_NAME


def season_portrait_path(key: str, season: int | str) -> Path:
    return player_season_dir(key, season) / PORTRAIT_NAME


def attempts_dir(key: str, season: int | str) -> Path:
    return player_season_dir(key, season) / ATTEMPTS_DIRNAME


def attempt_dir(key: str, season: int | str, number: int | str) -> Path:
    return attempts_dir(key, season) / _attempt_folder(validate_attempt_number(number))


def plan_path(season: int | str) -> Path:
    return season_dir(season) / PLAN_NAME


# --- approved season manifest ---------------------------------------------------------------------
def new_season_manifest(key: str, season: int | str, **fields: Any) -> dict:
    """A fresh schema-v1 season manifest for `(key, season)`, caller fields laid over the defaults.

    Unknown caller fields are kept. Mutable defaults are copied so two manifests never share state.
    """
    valid_key = validate_key(key)
    number = validate_season(season)
    payload = copy.deepcopy(SEASON_DEFAULTS)
    for name, value in fields.items():
        payload[name] = copy.deepcopy(value)
    payload["schema_version"] = SCHEMA_VERSION
    payload["kind"] = SEASON_MANIFEST_KIND
    payload["season"] = number
    payload["player_key"] = valid_key
    return payload


def _check_manifest_identity(manifest: Mapping[str, Any], key: str, season: int, path: Path) -> None:
    """Validate schema/kind and that the manifest belongs to `(key, season)`."""
    version = manifest.get("schema_version")
    if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA_VERSION:
        raise ValueError(f"{path}: schema_version must be {SCHEMA_VERSION}, not {version!r}")
    if manifest.get("kind") != SEASON_MANIFEST_KIND:
        raise ValueError(f"{path}: kind must be {SEASON_MANIFEST_KIND!r}, not {manifest.get('kind')!r}")
    raw_season = manifest.get("season")
    if isinstance(raw_season, bool):
        raise ValueError(f"{path}: season {raw_season!r} does not match {season}")
    if isinstance(raw_season, str) and raw_season.strip().isdigit():
        raw_season = int(raw_season.strip())
    if not isinstance(raw_season, int) or raw_season != season:
        raise ValueError(f"{path}: season {manifest.get('season')!r} does not match {season}")
    if manifest.get("player_key") != key:
        raise ValueError(f"{path}: player_key {manifest.get('player_key')!r} does not match {key!r}")


def load_manifest(key: str, season: int | str) -> dict:
    """Load the approved season manifest for `(key, season)`.

    Missing -> FileNotFoundError; corrupt JSON, non-object, wrong schema/kind, or a season/key mismatch ->
    ValueError.
    """
    valid_key = validate_key(key)
    number = validate_season(season)
    path = season_manifest_path(valid_key, number)
    manifest = _read_json_object(path, f"season manifest for {valid_key} {number}")
    _check_manifest_identity(manifest, valid_key, number, path)
    return manifest


def save_manifest_atomic(key: str, season: int | str, manifest: Mapping[str, Any]) -> Path:
    """Write one approved season manifest atomically, keeping unknown keys and stamping `updated_at`.

    Identity fields are filled from `(key, season)` when omitted; a mismatched identity is refused rather
    than silently relocated. Returns the manifest path.
    """
    valid_key = validate_key(key)
    number = validate_season(season)
    if not isinstance(manifest, Mapping):
        raise ValueError("season manifest must be a mapping")
    path = season_manifest_path(valid_key, number)

    version = manifest.get("schema_version")
    if version is not None and (isinstance(version, bool) or not isinstance(version, int)
                                or version != SCHEMA_VERSION):
        raise ValueError(f"{path}: schema_version must be {SCHEMA_VERSION}, not {version!r}")
    kind = manifest.get("kind")
    if kind is not None and kind != SEASON_MANIFEST_KIND:
        raise ValueError(f"season manifest kind must be {SEASON_MANIFEST_KIND!r}, not {kind!r}")
    raw_season = manifest.get("season")
    if raw_season is not None:
        check = raw_season
        if isinstance(check, str) and check.strip().isdigit():
            check = int(check.strip())
        if isinstance(check, bool) or not isinstance(check, int) or check != number:
            raise ValueError(f"season manifest season {raw_season!r} does not match {number}")
    raw_key = manifest.get("player_key")
    if raw_key is not None and str(raw_key) != valid_key:
        raise ValueError(f"season manifest player_key {raw_key!r} does not match {valid_key!r}")

    clean = {name: value for name, value in manifest.items() if name not in ("key", "season")}
    payload = new_season_manifest(valid_key, number, **clean)
    payload["updated_at"] = _utc_now()
    return _write_json_atomic(path, payload)


def iter_season(season: int | str) -> list[dict]:
    """Every readable approved season manifest of one season, sorted by `player_key`.

    The reserved `seasons/` root and player folders without `seasons/<YYYY>/manifest.json` are ignored;
    unreadable/corrupt/mismatched manifests are skipped so one damaged folder cannot hide the rest.
    """
    number = validate_season(season)
    root = store.portrait_root()
    try:
        if not root.is_dir():
            return []
        folders = sorted(root.iterdir())
    except OSError:
        return []
    rows: list[dict] = []
    for folder in folders:
        if folder.name == SEASONS_DIRNAME:
            continue
        try:
            if not folder.is_dir():
                continue
            path = folder / SEASONS_DIRNAME / _season_folder(number) / MANIFEST_NAME
            if not path.is_file():
                continue
            manifest = _read_json_object(path, f"season manifest for {folder.name} {number}")
            _check_manifest_identity(manifest, folder.name, number, path)
        except (OSError, ValueError):
            continue
        rows.append(manifest)
    rows.sort(key=lambda row: str(row.get("player_key")))
    return rows


def _approved_season_numbers(key: str) -> list[int]:
    """Descending 4-digit season folders that hold a manifest under one player folder."""
    folder = store.portrait_dir(key) / SEASONS_DIRNAME
    try:
        if not folder.is_dir():
            return []
        names = sorted((child.name for child in folder.iterdir() if child.is_dir()), reverse=True)
    except OSError:
        return []
    numbers: list[int] = []
    for name in names:
        if not _SEASON_RE.match(name):
            continue
        try:
            numbers.append(validate_season(name))
        except ValueError:
            continue
    return sorted(numbers, reverse=True)


def latest_approved(key: str, season: int | str) -> dict | None:
    """The approved season manifest for exactly `(key, season)`, or None when absent.

    A present but corrupt manifest raises ValueError (load_manifest's contract) rather than hiding damage.
    """
    valid_key = validate_key(key)
    number = validate_season(season)
    path = season_manifest_path(valid_key, number)
    if not path.is_file():
        return None
    return load_manifest(valid_key, number)


def _highest_approved(key: str, limit: int, *, inclusive: bool) -> dict | None:
    for candidate in _approved_season_numbers(key):
        if inclusive and candidate > limit:
            continue
        if not inclusive and candidate >= limit:
            continue
        try:
            return load_manifest(key, candidate)
        except (OSError, ValueError):
            continue
    return None


def approved_up_to(key: str, max_season: int | str) -> dict | None:
    """The highest approved season manifest for `key` at or before `max_season` (carry-forwards included)."""
    valid_key = validate_key(key)
    number = validate_season(max_season)
    return _highest_approved(valid_key, number, inclusive=True)


def prior_approved(key: str, before_season: int | str) -> dict | None:
    """The previous approved season manifest for `key` strictly before `before_season`.

    Carry-forward records count: they live in the same season ledger and are approved records.
    """
    valid_key = validate_key(key)
    number = validate_season(before_season)
    return _highest_approved(valid_key, number, inclusive=False)


def record_carry_forward(key: str, season: int | str, prior_manifest: Mapping[str, Any]) -> dict:
    """Record an unchanged season as an approved carry-forward of the prior approved year.

    Copies the prior approved portrait into the new season folder (the prior folder is never modified),
    writes a new approved manifest with `carry_forward: true`, a `prior` pointer and the carried fields
    (including unknown future fields). Refuses to overwrite an existing target season manifest.
    """
    valid_key = validate_key(key)
    number = validate_season(season)
    if not isinstance(prior_manifest, Mapping):
        raise ValueError("prior_manifest must be a mapping")
    prior_season = validate_season(prior_manifest.get("season"))
    if prior_season >= number:
        raise ValueError(f"carry-forward prior season {prior_season} must be earlier than {number}")
    prior_key = prior_manifest.get("player_key")
    if prior_key is not None and str(prior_key) != valid_key:
        raise ValueError(f"carry-forward prior manifest belongs to {prior_key!r}, not {valid_key!r}")

    target_manifest = season_manifest_path(valid_key, number)
    if target_manifest.is_file():
        raise FileExistsError(f"approved season manifest already exists at {target_manifest}")

    prior_image = season_portrait_path(valid_key, prior_season)
    if not prior_image.is_file():
        raise FileNotFoundError(f"prior approved portrait is missing at {prior_image}")
    image_bytes = prior_image.read_bytes()
    image_sha = _sha256_bytes(image_bytes)

    excluded = {
        "schema_version",
        "kind",
        "season",
        "player_key",
        "updated_at",
        "portrait_sha256",
        "approval",
        "prior",
        "carry_forward",
        "attempt",
    }
    fields = {name: copy.deepcopy(value) for name, value in prior_manifest.items()
              if name not in excluded}
    fields["prior"] = {
        "season": prior_season,
        "portrait_sha256": image_sha,
        "manifest": f"{SEASONS_DIRNAME}/{_season_folder(prior_season)}/{MANIFEST_NAME}",
    }
    fields["carry_forward"] = True
    fields["attempt"] = prior_manifest.get("attempt")
    fields["portrait_sha256"] = image_sha
    fields["approval"] = {
        "eyeball": "ok",
        "note": f"carry_forward from {prior_season}",
        "approved": True,
        "at": _utc_now(),
    }

    _write_atomic(season_portrait_path(valid_key, number), image_bytes)
    save_manifest_atomic(valid_key, number, new_season_manifest(valid_key, number, **fields))
    return load_manifest(valid_key, number)


# --- attempts -------------------------------------------------------------------------------------
def next_attempt_number(key: str, season: int | str) -> int:
    """The next free attempt number for `(key, season)`; 1 when there are no attempts yet."""
    folder = attempts_dir(key, season)
    if not folder.is_dir():
        return 1
    highest = 0
    try:
        children = list(folder.iterdir())
    except OSError:
        return 1
    for child in children:
        if not child.is_dir() or not child.name.isdigit():
            continue
        value = int(child.name)
        if value > highest:
            highest = value
    return highest + 1


def _new_attempt_manifest(key: str, season: int, number: int, attempt_manifest: Mapping[str, Any],
                          image_sha: str) -> dict:
    payload = copy.deepcopy(ATTEMPT_DEFAULTS)
    for name, value in attempt_manifest.items():
        payload[name] = copy.deepcopy(value)
    payload["schema_version"] = SCHEMA_VERSION
    payload["kind"] = ATTEMPT_KIND
    payload["season"] = season
    payload["player_key"] = key
    payload["attempt"] = number
    payload["image"] = ATTEMPT_IMAGE_NAME
    payload["portrait_sha256"] = image_sha
    now = _utc_now()
    if not payload.get("created_at"):
        payload["created_at"] = now
    payload["updated_at"] = now
    return payload


def save_attempt(key: str, season: int | str, attempt_manifest: Mapping[str, Any], image_bytes: bytes,
                 *, number: int | str | None = None) -> dict:
    """Atomically write one attempt folder (`portrait.png` + `attempt.json`) and return its manifest.

    `number=None` takes `next_attempt_number`; an explicit number that already has an attempt is refused
    (prior attempts are never overwritten or deleted). `image_bytes` must be non-empty PNG bytes.
    """
    valid_key = validate_key(key)
    season_number = validate_season(season)
    if not isinstance(attempt_manifest, Mapping):
        raise ValueError("attempt_manifest must be a mapping")
    raw_image = _require_png(image_bytes, f"{valid_key} {season_number} attempt")
    attempt_number = next_attempt_number(valid_key, season_number) if number is None \
        else validate_attempt_number(number)

    # A mismatched identity in the attempt payload is refused rather than silently rewritten.
    raw_key = attempt_manifest.get("player_key")
    if raw_key is not None and str(raw_key) != valid_key:
        raise ValueError(f"attempt manifest player_key {raw_key!r} does not match {valid_key!r}")
    raw_season = attempt_manifest.get("season")
    if raw_season is not None:
        check = int(raw_season) if isinstance(raw_season, str) and raw_season.strip().isdigit() \
            else raw_season
        if isinstance(check, bool) or not isinstance(check, int) or check != season_number:
            raise ValueError(f"attempt manifest season {raw_season!r} does not match {season_number}")
    raw_attempt = attempt_manifest.get("attempt")
    if raw_attempt is not None and validate_attempt_number(raw_attempt) != attempt_number:
        raise ValueError(f"attempt manifest attempt {raw_attempt!r} does not match {attempt_number}")

    folder = attempt_dir(valid_key, season_number, attempt_number)
    image_path = folder / ATTEMPT_IMAGE_NAME
    manifest_path = folder / ATTEMPT_MANIFEST_NAME
    if image_path.exists() or manifest_path.exists():
        raise FileExistsError(f"attempt {attempt_number} already exists for {valid_key} {season_number}")

    image_sha = _sha256_bytes(raw_image)
    payload = _new_attempt_manifest(valid_key, season_number, attempt_number, attempt_manifest, image_sha)
    _write_atomic(image_path, raw_image)
    _write_json_atomic(manifest_path, payload)
    return payload


def list_attempts(key: str, season: int | str) -> list[dict]:
    """Readable attempt manifests of one player-season, sorted by attempt number; bad folders skipped."""
    valid_key = validate_key(key)
    season_number = validate_season(season)
    folder = attempts_dir(valid_key, season_number)
    if not folder.is_dir():
        return []
    attempts: list[dict] = []
    try:
        children = sorted(folder.iterdir(), key=lambda path: path.name)
    except OSError:
        return []
    for child in children:
        if not child.is_dir() or not child.name.isdigit():
            continue
        try:
            attempts.append(load_attempt(valid_key, season_number, int(child.name)))
        except (OSError, ValueError):
            continue
    attempts.sort(key=lambda row: int(row.get("attempt") or 0))
    return attempts


def load_attempt(key: str, season: int | str, number: int | str) -> dict:
    """Load one attempt manifest; missing -> FileNotFoundError, corrupt/mismatched -> ValueError."""
    valid_key = validate_key(key)
    season_number = validate_season(season)
    attempt_number = validate_attempt_number(number)
    path = attempt_dir(valid_key, season_number, attempt_number) / ATTEMPT_MANIFEST_NAME
    manifest = _read_json_object(path, f"attempt manifest for {valid_key} {season_number} #{attempt_number}")
    version = manifest.get("schema_version")
    if version is not None and (isinstance(version, bool) or not isinstance(version, int)
                                or version != SCHEMA_VERSION):
        raise ValueError(f"{path}: schema_version must be {SCHEMA_VERSION}, not {version!r}")
    kind = manifest.get("kind")
    if kind is not None and kind != ATTEMPT_KIND:
        raise ValueError(f"{path}: kind must be {ATTEMPT_KIND!r}, not {kind!r}")
    raw_season = manifest.get("season")
    if raw_season is not None:
        check = int(raw_season) if isinstance(raw_season, str) and raw_season.strip().isdigit() \
            else raw_season
        if isinstance(check, bool) or not isinstance(check, int) or check != season_number:
            raise ValueError(f"{path}: season {raw_season!r} does not match {season_number}")
    raw_key = manifest.get("player_key")
    if raw_key is not None and str(raw_key) != valid_key:
        raise ValueError(f"{path}: player_key {raw_key!r} does not match {valid_key!r}")
    raw_attempt = manifest.get("attempt")
    if raw_attempt is not None:
        if isinstance(raw_attempt, bool) or not isinstance(raw_attempt, int) or raw_attempt != attempt_number:
            raise ValueError(f"{path}: attempt {raw_attempt!r} does not match {attempt_number}")
    return manifest


def latest_successful_attempt(key: str, season: int | str) -> dict | None:
    """The highest-numbered attempt with no `error`, an existing image, and not rejected by qa."""
    for attempt in reversed(list_attempts(key, season)):
        if attempt.get("error"):
            continue
        number = attempt.get("attempt")
        try:
            image_path = attempt_dir(key, season, number) / ATTEMPT_IMAGE_NAME
        except ValueError:
            continue
        if not image_path.is_file():
            continue
        qa = attempt.get("qa") if isinstance(attempt.get("qa"), Mapping) else {}
        if qa.get("eyeball") == "reject":
            continue
        return attempt
    return None


def reject_attempt(key: str, season: int | str, number: int | str, note: str = "") -> dict:
    """Record `qa.eyeball = "reject"` on one attempt only; approved season files are never touched."""
    valid_key = validate_key(key)
    season_number = validate_season(season)
    attempt_number = validate_attempt_number(number)
    manifest = load_attempt(valid_key, season_number, attempt_number)
    qa = dict(manifest.get("qa")) if isinstance(manifest.get("qa"), Mapping) else {}
    qa["eyeball"] = "reject"
    qa["note"] = str(note or "")
    manifest["qa"] = qa
    manifest["updated_at"] = _utc_now()
    path = attempt_dir(valid_key, season_number, attempt_number) / ATTEMPT_MANIFEST_NAME
    _write_json_atomic(path, manifest)
    return manifest


# --- promotion ------------------------------------------------------------------------------------
def _infer_person_kind(base: Mapping[str, Any]) -> str | None:
    kind = base.get("person_kind")
    if isinstance(kind, str) and kind.strip():
        return kind.strip()
    if base.get("cast_stage") or "canonical_profiles/appearances" in str(base.get("source_note") or ""):
        return "canonical_cast"
    source_kind = str(base.get("source_kind") or "").strip().lower()
    if source_kind == "photo":
        return "real_photo"
    if source_kind == "generated":
        return "generated"
    return None


def _normalize_approval(approval: Mapping[str, Any] | None) -> dict:
    now = _utc_now()
    result: dict[str, Any] = {"eyeball": "ok", "note": "", "approved": True, "at": now}
    if approval is not None:
        if not isinstance(approval, Mapping):
            raise ValueError("approval must be a mapping")
        for name, value in approval.items():
            result[name] = copy.deepcopy(value)
    if result.get("eyeball") != "ok":
        raise ValueError(f"promotion approval eyeball must be 'ok', not {result.get('eyeball')!r}")
    if result.get("approved") is not True:
        raise ValueError("promotion approval must carry approved=True")
    if not result.get("at"):
        result["at"] = now
    result["note"] = str(result.get("note") or "")
    return result


def _dependent_later_seasons(key: str, season_number: int) -> list[int]:
    """Later approved seasons of `key` whose `prior.season` points at `season_number`."""
    dependent: list[int] = []
    for candidate in sorted(_approved_season_numbers(key)):
        if candidate <= season_number:
            continue
        try:
            manifest = load_manifest(key, candidate)
        except (OSError, ValueError):
            continue
        prior = manifest.get("prior")
        if isinstance(prior, Mapping):
            try:
                if int(prior.get("season")) == int(season_number):
                    dependent.append(candidate)
                    continue
            except (TypeError, ValueError):
                pass
        if manifest.get("carry_forward") is True and isinstance(prior, Mapping):
            try:
                if int(prior.get("season")) == int(season_number):
                    dependent.append(candidate)
            except (TypeError, ValueError):
                pass
    return dependent


def promote_approved(key: str, season: int | str, attempt_number: int | str, *,
                     approval: Mapping[str, Any] | None = None,
                     replace_approved: bool = False) -> dict:
    """Promote one successful attempt to the season's approved image and manifest (atomic writes).

    Requires an existing attempt with no `error` and an existing `portrait.png`; a qa-rejected attempt is
    refused unless the caller passes an explicit approval with `eyeball="ok"` and `approved=True`
    (a deliberate re-review). Approved years are immutable: an existing approved manifest for this season
    raises `FileExistsError` unless the caller passes `replace_approved=True`, which archives the prior
    manifest/image under `seasons/<YYYY>/superseded/<NNN>/` and records `supersedes` on the new manifest
    (a retry after a crashed replace records the old manifest sha and `recovered_partial_replace: true`
    instead of archiving the mismatched half-written image). Replacement is refused when a later
    approved season's `prior.season` points at this season (that later record would carry a stale sha). Only this season's folder is written; earlier years stay
    byte-identical. Returns the saved approved season manifest.
    """
    valid_key = validate_key(key)
    season_number = validate_season(season)
    number = validate_attempt_number(attempt_number)
    existing_manifest = latest_approved(valid_key, season_number)
    if existing_manifest is not None:
        if not replace_approved:
            raise FileExistsError(
                f"approved season manifest already exists for {valid_key} {season_number}; "
                "approved years are immutable (pass replace_approved=True to supersede it)")
        dependents = _dependent_later_seasons(valid_key, season_number)
        if dependents:
            years = ", ".join(str(year) for year in dependents)
            raise ValueError(
                f"cannot replace approved {valid_key} {season_number}: later season(s) {years} depend "
                "on it with prior.season pointing at this season")
    attempt = load_attempt(valid_key, season_number, number)
    if attempt.get("error"):
        raise ValueError(f"cannot promote failed attempt {number} for {valid_key} {season_number}: "
                         f"{attempt.get('error')}")
    qa = attempt.get("qa") if isinstance(attempt.get("qa"), Mapping) else {}
    if qa.get("eyeball") == "reject":
        explicit_ok = isinstance(approval, Mapping) and approval.get("eyeball") == "ok" \
            and approval.get("approved") is True
        if not explicit_ok:
            raise ValueError(f"cannot promote rejected attempt {number} for {valid_key} {season_number} "
                             "without an explicit ok approval")

    source_image = attempt_dir(valid_key, season_number, number) / ATTEMPT_IMAGE_NAME
    if not source_image.is_file():
        raise FileNotFoundError(f"attempt image is missing at {source_image}")
    image_bytes = source_image.read_bytes()
    image_sha = _sha256_bytes(image_bytes)
    recorded_sha = attempt.get("portrait_sha256")
    if recorded_sha and recorded_sha != image_sha:
        raise ValueError(f"attempt image sha256 {image_sha} does not match attempt manifest {recorded_sha}")

    base = base_manifest(valid_key)
    fields: dict[str, Any] = {}
    for name in _PROMOTE_FROM_ATTEMPT:
        if name in attempt:
            fields[name] = copy.deepcopy(attempt[name])
    # Identity/metadata fall back to the base manifest when the attempt did not carry them.
    for name in ("pgid", "name", "position", "person_kind", "release_eligible", "portrait_id"):
        if fields.get(name) in (None, "") and base.get(name) not in (None, ""):
            fields[name] = copy.deepcopy(base.get(name))
    if not fields.get("name"):
        fields["name"] = str(base.get("name") or "")
    if not fields.get("person_kind"):
        inferred = _infer_person_kind(base)
        if inferred is not None:
            fields["person_kind"] = inferred
    if fields.get("release_eligible") is None and fields.get("person_kind") is not None:
        fields["release_eligible"] = release_eligibility(fields["person_kind"])
    if fields.get("base") is None:
        reference = base_reference(valid_key)
        if reference.get("available"):
            fields["base"] = {
                "path": reference["path"],
                "sha256": reference["sha256"],
                "source_kind": reference["source_kind"],
            }
    if fields.get("appearance_before") is None:
        state = base.get("appearance_state_v1")
        if isinstance(state, Mapping):
            fields["appearance_before"] = copy.deepcopy(dict(state))
    if "prior" not in fields:
        prior = prior_approved(valid_key, season_number)
        if prior is not None:
            fields["prior"] = {
                "season": prior.get("season"),
                "portrait_sha256": prior.get("portrait_sha256"),
                "manifest": f"{SEASONS_DIRNAME}/{_season_folder(int(prior.get('season')))}/{MANIFEST_NAME}",
            }

    supersedes: dict[str, Any] | None = None
    if existing_manifest is not None:
        old_manifest = copy.deepcopy(existing_manifest)
        old_image_path = season_portrait_path(valid_key, season_number)
        old_image_bytes: bytes | None = None
        try:
            if old_image_path.is_file():
                old_image_bytes = old_image_path.read_bytes()
        except OSError:
            old_image_bytes = None
        expected_old_sha = old_manifest.get("portrait_sha256")
        old_image_sha = _sha256_bytes(old_image_bytes) if old_image_bytes is not None else None
        # N-6: if a prior replace crashed between the image and manifest writes, the old image on
        # disk no longer matches the old manifest. Record the manifest sha and do not archive the
        # mismatched half-written image (the true old pair, if any, is already in an earlier archive).
        recovered_partial_replace = bool(
            old_image_bytes is not None and isinstance(expected_old_sha, str)
            and expected_old_sha and old_image_sha != expected_old_sha)
        old_sha = expected_old_sha if recovered_partial_replace else (
            old_image_sha if old_image_sha is not None else expected_old_sha)
        superseded_root = player_season_dir(valid_key, season_number) / "superseded"
        counter = 1
        if superseded_root.is_dir():
            existing_numbers = []
            for child in superseded_root.iterdir():
                if child.is_dir() and str(child.name).isdigit():
                    existing_numbers.append(int(child.name))
            if existing_numbers:
                counter = max(existing_numbers) + 1
        archive_dir = superseded_root / f"{counter:03d}"
        _write_atomic(archive_dir / MANIFEST_NAME, _json_bytes(old_manifest))
        if old_image_bytes is not None and not recovered_partial_replace:
            _write_atomic(archive_dir / PORTRAIT_NAME, old_image_bytes)
        supersedes = {
            "attempt": old_manifest.get("attempt"),
            "portrait_sha256": old_sha,
            "superseded": f"{SEASONS_DIRNAME}/{_season_folder(season_number)}/superseded/{counter:03d}",
        }
        if recovered_partial_replace:
            supersedes["recovered_partial_replace"] = True

    approved_fields = {
        **fields,
        "attempt": number,
        "approval": _normalize_approval(approval),
        "portrait_sha256": image_sha,
        "carry_forward": bool(attempt.get("carry_forward", False)),
    }
    if supersedes is not None:
        approved_fields["supersedes"] = supersedes
    manifest = new_season_manifest(valid_key, season_number, **approved_fields)
    # Write the image atomically first, then the approved manifest (both under this season only).
    _write_atomic(season_portrait_path(valid_key, season_number), image_bytes)
    save_manifest_atomic(valid_key, season_number, manifest)
    return load_manifest(valid_key, season_number)


# --- season ledger: plan and run logs -------------------------------------------------------------
def _plan_content_hash(payload: Mapping[str, Any]) -> str:
    material = {key: value for key, value in payload.items()
                if key not in {"plan_id", "replan", "replan_reason", "created_at", "updated_at"}}
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")) \
        .hexdigest()


def save_plan(season: int | str, plan: Mapping[str, Any], *, force: bool = False) -> dict:
    """Write the immutable season plan; an existing plan is refused unless `force=True`.

    A forced replan records a new `plan_id` (never equal to the previous one) and a `replan` marker with
    the previous plan id and sha256. Returns the saved plan object.
    """
    number = validate_season(season)
    if not isinstance(plan, Mapping):
        raise ValueError("plan must be a mapping")
    path = plan_path(number)
    existing: dict | None = None
    previous_sha: str | None = None
    had_existing = path.is_file()
    if had_existing:
        if not force:
            raise FileExistsError(f"season plan already exists at {path}; pass force=True to replan")
        try:
            previous_sha = _sha256_bytes(path.read_bytes())
        except OSError:
            previous_sha = None
        try:
            existing = _read_json_object(path, f"season plan for {number}")
        except (OSError, ValueError):
            existing = None

    payload = copy.deepcopy(dict(plan))
    raw_season = payload.get("season")
    if raw_season is not None:
        check = int(raw_season) if isinstance(raw_season, str) and raw_season.strip().isdigit() \
            else raw_season
        if isinstance(check, bool) or not isinstance(check, int) or check != number:
            raise ValueError(f"plan season {raw_season!r} does not match {number}")
    payload["season"] = number
    now = _utc_now()
    previous_id = existing.get("plan_id") if isinstance(existing, Mapping) else None
    provided_id = payload.get("plan_id")
    provided_id = provided_id.strip() if isinstance(provided_id, str) and provided_id.strip() else None

    replan_count = 1
    if had_existing and isinstance(existing, Mapping):
        old_replan = existing.get("replan") if isinstance(existing.get("replan"), Mapping) else {}
        try:
            replan_count = int(old_replan.get("count") or 1) + 1
        except (TypeError, ValueError):
            replan_count = 2

    if provided_id and (not had_existing or provided_id != previous_id):
        plan_id = provided_id
    else:
        digest = _plan_content_hash(payload)
        candidate = f"plan-{number}-{digest[:12]}"
        if had_existing:
            candidate = f"{candidate}-r{replan_count}"
            if candidate == previous_id:
                candidate = f"{candidate}-{now.replace(':', '').replace('-', '')}"
        plan_id = candidate
    payload["plan_id"] = plan_id
    if not payload.get("created_at"):
        payload["created_at"] = now
    payload["updated_at"] = now
    if had_existing:
        reason = payload.get("replan_reason")
        if not reason and isinstance(payload.get("replan"), Mapping):
            reason = payload["replan"].get("reason")
        payload["replan"] = {
            "at": now,
            "count": replan_count,
            "previous_plan_id": previous_id,
            "previous_plan_sha256": previous_sha,
            "reason": str(reason or ""),
        }
    _write_json_atomic(path, payload)
    return payload


def load_plan(season: int | str) -> dict:
    """Load the season plan; missing -> FileNotFoundError, corrupt/non-object/mismatched -> ValueError."""
    number = validate_season(season)
    path = plan_path(number)
    plan = _read_json_object(path, f"season plan for {number}")
    raw_season = plan.get("season")
    if raw_season is not None:
        check = int(raw_season) if isinstance(raw_season, str) and raw_season.strip().isdigit() \
            else raw_season
        if isinstance(check, bool) or not isinstance(check, int) or check != number:
            raise ValueError(f"{path}: season {raw_season!r} does not match {number}")
    return plan


def _stamp_token(utc_stamp: Any) -> str:
    if isinstance(utc_stamp, datetime):
        moment = utc_stamp if utc_stamp.tzinfo is not None else utc_stamp.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if isinstance(utc_stamp, str):
        text = utc_stamp.strip()
        if not text or ".." in text or "/" in text or "\\" in text or not _SAFE_STAMP_RE.match(text):
            raise ValueError(f"utc_stamp {utc_stamp!r} is not a safe UTC filename token")
        return text
    raise ValueError(f"utc_stamp {utc_stamp!r} must be a UTC timestamp string or datetime")


def write_run_log(season: int | str, payload: Mapping[str, Any], *, utc_stamp: Any) -> Path:
    """Write `seasons/<YYYY>/run_<UTC>.json` atomically and return its path.

    `utc_stamp` may be a UTC datetime or a safe filename token string (required by the caller).
    """
    number = validate_season(season)
    if not isinstance(payload, Mapping):
        raise ValueError("run log payload must be a mapping")
    raw_season = payload.get("season")
    if raw_season is not None:
        check = int(raw_season) if isinstance(raw_season, str) and raw_season.strip().isdigit() \
            else raw_season
        if isinstance(check, bool) or not isinstance(check, int) or check != number:
            raise ValueError(f"run log season {raw_season!r} does not match {number}")
    token = _stamp_token(utc_stamp)
    path = season_dir(number) / f"{RUN_LOG_PREFIX}{token}.json"
    _write_json_atomic(path, dict(payload))
    return path


BACKLOG_NAME = "backlog.json"


def backlog_path(season: int | str) -> Path:
    """The persistent per-season backlog queue state file `seasons/<YYYY>/backlog.json`."""
    return season_dir(season) / BACKLOG_NAME


def load_backlog(season: int | str) -> dict | None:
    """Load the persisted backlog state for one season, or None when absent."""
    number = validate_season(season)
    path = backlog_path(number)
    if not path.is_file():
        return None
    return _read_json_object(path, f"season backlog for {number}")


def write_backlog(season: int | str, payload: Mapping[str, Any]) -> Path:
    """Atomically write the persistent per-season backlog state."""
    number = validate_season(season)
    if not isinstance(payload, Mapping):
        raise ValueError("backlog payload must be a mapping")
    data = copy.deepcopy(dict(payload))
    data["season"] = number
    return _write_json_atomic(backlog_path(number), data)


def list_run_logs(season: int | str) -> list[Path]:
    """Every `run_*.json` run log of one season, sorted by filename; empty when none exist."""
    number = validate_season(season)
    folder = season_dir(number)
    if not folder.is_dir():
        return []
    try:
        return sorted(path for path in folder.glob(f"{RUN_LOG_PREFIX}*.json") if path.is_file())
    except OSError:
        return []


# --- base image reference and metadata ------------------------------------------------------------
def base_sha256(path: Path | str) -> str:
    """The sha256 hex digest of one file (the immutable base or approved image)."""
    target = Path(path)
    digest = hashlib.sha256()
    with open(target, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def base_manifest(key: str) -> dict:
    """The base manifest of `key`, or `{}` when it is missing or unreadable (context metadata helper)."""
    valid_key = validate_key(key)
    try:
        return store.load(valid_key)
    except (OSError, ValueError):
        return {}


def _entry_approved(manifest: Mapping[str, Any]) -> bool:
    qa = manifest.get("qa") if isinstance(manifest.get("qa"), Mapping) else {}
    return qa.get("eyeball") == "ok" or manifest.get("approved") is True


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(store.REPO_ROOT.resolve()).as_posix()
    except (OSError, ValueError):
        try:
            return str(path.resolve())
        except OSError:
            return str(path)


def base_reference(key: str) -> dict:
    """The immutable base image a seasonal edit starts from (plan §2.2/§2.3), never modifying `source.*`.

    Selection order: `normalized.png`, else the entry-approved `portrait.png`, else `source.*`, else
    `{"available": False, "reason": "needs_base"}`. A selected image record carries `player_key`,
    `path`, `sha256`, `source_kind` and `image_kind`.
    """
    valid_key = validate_key(key)
    folder = store.portrait_dir(valid_key)
    manifest = base_manifest(valid_key)
    path_kind: tuple[Path, str] | None = None

    normalized = folder / NORMALIZED_NAME
    if normalized.is_file():
        path_kind = (normalized, "normalized")
    elif _entry_approved(manifest):
        portrait = folder / PORTRAIT_NAME
        if portrait.is_file():
            path_kind = (portrait, "entry_portrait")
    if path_kind is None:
        try:
            sources = sorted(path for path in folder.glob(SOURCE_GLOB) if path.is_file())
        except OSError:
            sources = []
        if sources:
            path_kind = (sources[0], "source")

    if path_kind is None:
        return {
            "player_key": valid_key,
            "path": None,
            "sha256": None,
            "source_kind": None,
            "available": False,
            "reason": "needs_base",
        }
    path, image_kind = path_kind
    manifest_source = manifest.get("source_kind")
    if isinstance(manifest_source, str) and manifest_source.strip():
        source_kind = manifest_source.strip()
    elif image_kind == "source":
        source_kind = "photo"
    else:
        source_kind = "generated"
    return {
        "player_key": valid_key,
        "path": _display_path(path),
        "sha256": base_sha256(path),
        "source_kind": source_kind,
        "image_kind": image_kind,
        "available": True,
    }


# --- appearance_state_v1 migration and release eligibility ---------------------------------------
def validate_appearance_state(state: Any) -> dict:
    """Validate and copy one `appearance_state_v1` object; unknown keys survive unchanged."""
    if not isinstance(state, Mapping):
        raise ValueError("appearance_state_v1 must be a JSON object")
    out = copy.deepcopy(dict(state))
    if not out:
        raise ValueError("appearance_state_v1 must not be empty")
    if "schema_version" in out:
        version = out["schema_version"]
        if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA_VERSION:
            raise ValueError(f"appearance_state_v1 schema_version must be {SCHEMA_VERSION}, "
                             f"not {version!r}")
    for name in _APPEARANCE_STRING_FIELDS:
        if name in out:
            value = out[name]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"appearance_state_v1.{name} must be a non-empty string, not {value!r}")
    if "jewelry" in out:
        jewelry = out["jewelry"]
        if not isinstance(jewelry, (list, tuple)):
            raise ValueError(f"appearance_state_v1.jewelry must be a list of strings, not {jewelry!r}")
        if any(not isinstance(item, str) or not item.strip() for item in jewelry):
            raise ValueError("appearance_state_v1.jewelry entries must be non-empty strings")
        out["jewelry"] = list(jewelry)
    if "age" in out:
        age = out["age"]
        if isinstance(age, bool) or not isinstance(age, int) or age < 0 or age > 150:
            raise ValueError(f"appearance_state_v1.age must be an integer 0..150, not {age!r}")
    for name in _APPEARANCE_BOOL_FIELDS:
        if name in out and not isinstance(out[name], bool):
            raise ValueError(f"appearance_state_v1.{name} must be a bool, not {out[name]!r}")
    for name in ("hair_last_change_season", "facial_hair_last_change_season"):
        if name in out and out[name] is not None:
            value = out[name]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 9999:
                raise ValueError(f"appearance_state_v1.{name} must be an integer season or null, "
                                 f"not {value!r}")
    return out


def get_appearance_state(key: str) -> dict | None:
    """The base manifest's optional `appearance_state_v1`, or None when absent; unknown keys survive."""
    valid_key = validate_key(key)
    manifest = base_manifest(valid_key)
    if not manifest:
        return None
    state = manifest.get("appearance_state_v1")
    if state is None:
        return None
    return validate_appearance_state(state)


def migrate_appearance_state(key: str, state: Mapping[str, Any], *, write: bool = False) -> dict:
    """Preview (default) or write `appearance_state_v1` into the base manifest only.

    `write=False` is a read-only no-op that returns a preview. With `write=True` the base manifest is
    loaded and saved through `store.load`/`store.save`, changing only `appearance_state_v1` (plus the
    store's stamped `updated_at`) and never touching `portrait_id` or any other base field. The base
    image and any season folders are untouched.
    """
    valid_key = validate_key(key)
    validated = validate_appearance_state(state)
    manifest = store.load(valid_key)
    current = manifest.get("appearance_state_v1")
    changed = current != validated
    preview = {
        "player_key": valid_key,
        "appearance_state_v1": copy.deepcopy(validated),
        "previous": copy.deepcopy(current) if isinstance(current, Mapping) else None,
        "changed": changed,
        "write": bool(write),
        "written": False,
        "manifest": str(store.manifest_path(valid_key)),
    }
    if write and changed:
        manifest["appearance_state_v1"] = copy.deepcopy(validated)
        store.save(valid_key, manifest)
        preview["written"] = True
    return preview


def iter_manifest_keys() -> list[str]:
    """Keys of base portrait folders that have a root `manifest.json`, sorted; skips `seasons/`."""
    root = store.portrait_root()
    try:
        if not root.is_dir():
            return []
        folders = sorted(root.iterdir())
    except OSError:
        return []
    keys: list[str] = []
    for folder in folders:
        if folder.name == SEASONS_DIRNAME:
            continue
        try:
            if folder.is_dir() and (folder / MANIFEST_NAME).is_file():
                keys.append(folder.name)
        except OSError:
            continue
    return keys


def migrate_all(states: Mapping[str, Any] | Callable[[str], Any] | None = None, *, write: bool = False,
                keys: Iterable[str] | None = None) -> dict:
    """Migrate `appearance_state_v1` for every base manifest (or `keys`), returning a summary.

    `states` may be a mapping key -> state, a callable key -> state, or None to re-validate/adopt states
    already present in the base manifests. Keys without a state are reported under `missing_state`.
    """
    selected = [validate_key(key) for key in keys] if keys is not None else iter_manifest_keys()
    results: dict[str, dict] = {}
    migrated: list[str] = []
    missing: list[str] = []
    written: list[str] = []
    for key in selected:
        source = "existing"
        if states is None:
            state = get_appearance_state(key)
        elif callable(states):
            source = "provided"
            state = states(key)
        else:
            source = "provided"
            state = states.get(key) if isinstance(states, Mapping) else None
        if state is None:
            missing.append(key)
            continue
        preview = migrate_appearance_state(key, state, write=write)
        preview["source"] = source
        results[key] = preview
        migrated.append(key)
        if preview["written"]:
            written.append(key)
    return {
        "write": bool(write),
        "keys": selected,
        "migrated": migrated,
        "missing_state": missing,
        "written": written,
        "results": results,
    }


def release_eligibility(person_kind: Any) -> bool:
    """Whether a person kind may enter a released pack (plan §2.1/§2.6, Q6); unknown kinds refused."""
    if not isinstance(person_kind, str) or not person_kind.strip():
        raise ValueError(f"release_eligibility: person_kind {person_kind!r} must be a non-empty string")
    kind = person_kind.strip()
    if kind in RELEASE_ELIGIBLE_KINDS:
        return True
    if kind in RELEASE_INELIGIBLE_KINDS:
        return False
    raise ValueError(f"release_eligibility: unknown person_kind {person_kind!r}; "
                     f"known kinds: {', '.join(sorted(ALL_PERSON_KINDS))}")


__all__ = [
    "SEASONS_DIRNAME",
    "ATTEMPTS_DIRNAME",
    "MANIFEST_NAME",
    "PORTRAIT_NAME",
    "NORMALIZED_NAME",
    "PLAN_NAME",
    "RUN_LOG_PREFIX",
    "ATTEMPT_IMAGE_NAME",
    "ATTEMPT_MANIFEST_NAME",
    "SCHEMA_VERSION",
    "SEASON_MANIFEST_KIND",
    "ATTEMPT_KIND",
    "SEASON_DEFAULTS",
    "ATTEMPT_DEFAULTS",
    "RELEASE_ELIGIBLE_KINDS",
    "RELEASE_INELIGIBLE_KINDS",
    "ALL_PERSON_KINDS",
    "validate_season",
    "validate_key",
    "validate_attempt_number",
    "is_png_bytes",
    "seasons_root",
    "season_dir",
    "player_season_dir",
    "season_manifest_path",
    "season_portrait_path",
    "attempts_dir",
    "attempt_dir",
    "plan_path",
    "new_season_manifest",
    "load_manifest",
    "save_manifest_atomic",
    "iter_season",
    "latest_approved",
    "approved_up_to",
    "prior_approved",
    "record_carry_forward",
    "next_attempt_number",
    "save_attempt",
    "list_attempts",
    "load_attempt",
    "latest_successful_attempt",
    "reject_attempt",
    "promote_approved",
    "save_plan",
    "load_plan",
    "write_run_log",
    "list_run_logs",
    "base_sha256",
    "base_manifest",
    "base_reference",
    "validate_appearance_state",
    "get_appearance_state",
    "migrate_appearance_state",
    "iter_manifest_keys",
    "migrate_all",
    "release_eligibility",
]
