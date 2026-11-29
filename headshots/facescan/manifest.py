"""The per-cohort manifest: the only record of what the facescan build did (Tier T, §2.6).

One JSON file per cohort records every player, the base head, the painted PNG and its SHA-256,
the built mod and the resource list read back from the duplicate. A player whose paint or build
failed keeps his row, with `ok: false` and the error text — the manifest never drops a player,
because a silently missing row would read as "not in this cohort" and a dead `PLYR_ASSETNAME`
would go unnoticed.

`write_manifest(path, cohort, results)` validates and writes; `read_manifest(path)` returns the
same shape (filling the optional fields and recomputing the counts) so a build can resume from a
paint run. `merge_results` combines a new stage's rows with an earlier manifest, which is how
`paint --limit` can repaint a few players without losing the rest.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

VERSION = 1
#: The nine fields every result row carries (plan §2.6). `ok`/`error` are mandatory;
#: `resources` is the duplicate's resource list as `[{type, name}]` once a build ran.
RESULT_FIELDS = (
    "player_id",
    "asset_name",
    "base_asset",
    "color_png",
    "png_sha256",
    "mod",
    "resources",
    "duplicate",
    "ok",
    "error",
)
_TEXT_FIELDS = ("asset_name", "base_asset", "color_png", "png_sha256", "mod")


class ManifestError(ValueError):
    """The manifest (or a result row) is malformed or was written for another cohort."""


def _player_id(value: Any, where: str) -> Any:
    if value in (None, ""):
        raise ManifestError(f"{where}: every result needs a 'player_id'")
    return value


def _normalise_resources(resources: Any, where: str) -> list[dict] | None:
    if resources is None:
        return None
    if not isinstance(resources, list):
        raise ManifestError(f"{where}: 'resources' must be a list of {{type, name}} objects")
    clean: list[dict] = []
    for index, resource in enumerate(resources):
        if not isinstance(resource, Mapping):
            raise ManifestError(f"{where}: resources[{index}] must be an object")
        clean.append({"type": resource.get("type"), "name": resource.get("name")})
    return clean


def _normalise_duplicate(duplicate: Any, where: str) -> dict | None:
    if duplicate is None:
        return None
    if not isinstance(duplicate, Mapping):
        raise ManifestError(f"{where}: 'duplicate' must be an object")
    out = {
        "brt_updated": duplicate.get("brt_updated"),
        "sbd_updated": duplicate.get("sbd_updated"),
        "sbd_note": duplicate.get("sbd_note"),
        "references_rewritten": duplicate.get("references_rewritten"),
    }
    if "pointers_rewritten" in duplicate:
        out["pointers_rewritten"] = duplicate.get("pointers_rewritten")
    if "strings_rewritten" in duplicate:
        out["strings_rewritten"] = duplicate.get("strings_rewritten")
    if "brt_head_added" in duplicate:
        out["brt_head_added"] = duplicate.get("brt_head_added")
    if "brt_added_count" in duplicate:
        out["brt_added_count"] = duplicate.get("brt_added_count")
    if "skipped_unwanted_count" in duplicate:
        out["skipped_unwanted_count"] = duplicate.get("skipped_unwanted_count")
    return out


def normalise_result(row: Any, where: str = "results") -> dict:
    """One result row with exactly `RESULT_FIELDS`, validated. Raises `ManifestError`."""
    if not isinstance(row, Mapping):
        raise ManifestError(f"{where} must be an object, got {type(row).__name__}")
    player_id = _player_id(row.get("player_id"), where)
    ok = row.get("ok")
    if not isinstance(ok, bool):
        raise ManifestError(f"{where}: 'ok' must be true or false, got {ok!r}")
    out = {key: row.get(key) for key in RESULT_FIELDS}
    out["player_id"] = player_id
    out["ok"] = ok
    for key in _TEXT_FIELDS:
        if out[key] is not None:
            out[key] = str(out[key])
    error = row.get("error")
    out["error"] = None if error in (None, "") else str(error)
    out["resources"] = _normalise_resources(row.get("resources"), where)
    out["duplicate"] = _normalise_duplicate(row.get("duplicate"), where)
    return out


def _cohort_players(cohort: Mapping[str, Any]) -> list[dict]:
    players = cohort.get("players")
    if not isinstance(players, list):
        raise ManifestError("cohort has no 'players' list")
    for index, player in enumerate(players):
        if not isinstance(player, Mapping):
            raise ManifestError(f"cohort players[{index}] must be an object")
    return [dict(player) for player in players]


def write_manifest(path: Path | str, cohort: Mapping[str, Any], results: Sequence[Mapping[str, Any]]) -> dict:
    """Validate and write the manifest, returning the payload that landed on disk.

    `cohort` is `load_cohort`'s dict; `results` is one row per player the stage touched.
    Player ids must be unique. A failed row is written with its error, never filtered out.
    """
    if not isinstance(cohort, Mapping):
        raise ManifestError("write_manifest needs a cohort dict")
    save = cohort.get("save")
    if not isinstance(save, str) or not save.strip():
        raise ManifestError("cohort has no 'save' name")
    rows: list[dict] = []
    seen: set[Any] = set()
    for index, row in enumerate(results or []):
        clean = normalise_result(row, f"results[{index}]")
        if clean["player_id"] in seen:
            raise ManifestError(f"results[{index}]: player_id {clean['player_id']} appears twice")
        seen.add(clean["player_id"])
        rows.append(clean)

    payload = {
        "version": VERSION,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "save": save.strip(),
        "players": _cohort_players(cohort),
        "count": len(rows),
        "built": sum(1 for row in rows if row["ok"]),
        "failed": sum(1 for row in rows if not row["ok"]),
        "results": rows,
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def read_manifest(path: Path | str) -> dict:
    """Read a manifest, filling absent optional fields and recomputing the counts.

    The result round-trips `write_manifest`'s payload. Raises `ManifestError` for an unreadable
    file, a non-object, or a `results` entry without a player id.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(f"cannot read manifest {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ManifestError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError(f"{path} must hold a JSON object")
    raw_results = data.get("results")
    if not isinstance(raw_results, list):
        raise ManifestError(f"{path} has no 'results' list")

    rows: list[dict] = []
    for index, row in enumerate(raw_results):
        if not isinstance(row, dict):
            raise ManifestError(f"{path}: results[{index}] must be an object")
        player_id = _player_id(row.get("player_id"), f"{path}: results[{index}]")
        clean = {key: row.get(key) for key in RESULT_FIELDS}
        clean["player_id"] = player_id
        clean["ok"] = bool(row.get("ok"))
        for key in _TEXT_FIELDS:
            if clean[key] is not None:
                clean[key] = str(clean[key])
        error = row.get("error")
        clean["error"] = None if error in (None, "") else str(error)
        clean["resources"] = _normalise_resources(row.get("resources"), f"{path}: results[{index}]")
        clean["duplicate"] = _normalise_duplicate(row.get("duplicate"), f"{path}: results[{index}]")
        rows.append(clean)

    players = data.get("players")
    data["players"] = [dict(player) for player in players if isinstance(player, dict)] if isinstance(players, list) else []
    data["results"] = rows
    data["count"] = len(rows)
    data["built"] = sum(1 for row in rows if row["ok"])
    data["failed"] = sum(1 for row in rows if not row["ok"])
    return data


def merge_results(
    previous: Sequence[Mapping[str, Any]] | None,
    current: Sequence[Mapping[str, Any]],
    *,
    keep: Sequence[str] = ("mod", "resources", "duplicate"),
) -> list[dict]:
    """Earlier manifest rows overlaid with this run's rows, one per player.

    A player repainted to a *different* PNG loses the build fields in `keep` (the mod no longer
    contains that texture); a player whose PNG is byte-identical keeps them, so `paint --limit`
    on an unchanged face does not forget its mod. Rows the run did not touch are kept, in their
    earlier order, which is what lets a limited paint or a resumed build leave the rest alone.
    """
    old: dict[Any, Mapping[str, Any]] = {}
    order: list[Any] = []
    for row in previous or []:
        if not isinstance(row, Mapping):
            continue
        player_id = row.get("player_id")
        if player_id in (None, "") or player_id in old:
            continue
        old[player_id] = row
        order.append(player_id)

    merged_current: dict[Any, dict] = {}
    for row in current or []:
        if not isinstance(row, Mapping):
            raise ManifestError("merge_results needs result objects")
        player_id = _player_id(row.get("player_id"), "merge_results")
        merged = dict(row)
        earlier = old.get(player_id)
        same_texture = (
            earlier is not None
            and bool(row.get("ok"))
            and bool(earlier.get("ok"))
            and row.get("png_sha256")
            and row.get("png_sha256") == earlier.get("png_sha256")
        )
        if same_texture:
            for key in keep:
                if merged.get(key) in (None, [], "") and earlier.get(key) not in (None, []):
                    merged[key] = earlier.get(key)
        merged_current[player_id] = merged

    out: list[dict] = []
    for player_id in order:
        out.append(merged_current.pop(player_id, None) or dict(old[player_id]))
    out.extend(merged_current.values())
    return out
