"""The cohort file for the Tier T cyberface build (`docs/in_progress/CYBERFACE_TIER_T_PLAN.md` §2.6).

A cohort is the list of players one pilot or one release paints and points at their own
duplicated head::

    {
      "save": "CAREER-TUNE-P2A",
      "players": [
        {"player_id": 16233, "name": "Keith Abney II", "headshot": "headshots/16233.png",
         "base_asset": "gen_2_N_N_004", "asset_name": "AbneyIIKeith_16233"}
      ]
    }

`player_id` is the player's Madden `PresentationId` (the save writer's `pgid`), because the
asset name ends in it (`LastFirst_<pgid>`, `pipeline/teleport_appearance.py:105`) and the save
write is a `PLYR_ASSETNAME` `set` on that row. A `pgid` key overrides it when a cohort carries
both. The runner never reads a database, so it cannot resolve a Project Mu `players.id` to a
`pgid`; the cohort must already name the Madden player.

`headshot` is a path, resolved against the cohort file's own folder when it is relative.
`base_asset` and `asset_name` may be absent: `plan_matches` fills them (matching through
`match.choose_base`, then the asset-name convention). `load_cohort` validates the shape only —
a missing headshot file is a per-player paint failure, not a malformed cohort.

`asset_name` is always recomputed from the player's name and pgid, so it can never drift from
the duplicate's own folder name (plan §2.6). A hand-written value that disagrees with the
convention is replaced, not trusted.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping

from .base_heads import FacescanError

#: Only a tuning-league save may be written (`docs/reference/TUNING_LEAGUE.md`).
TUNE_PREFIX = "CAREER-TUNE-"
#: The fields every manifest row carries; the cohort's own contract is these plus `match`.
COHORT_PLAYER_FIELDS = ("player_id", "name", "headshot", "base_asset", "asset_name")


class CohortError(FacescanError, ValueError):
    """The cohort file is malformed: the message names the field and the player."""


def split_player_name(name: Any) -> tuple[str, str]:
    """`'Keith Abney II'` -> `('Keith', 'Abney II')`, the same split as
    `pipeline/madden_player_edit.split_name` (first token, the rest), without importing the
    pipeline (it pulls zstandard). A one-token name gives an empty surname."""
    text = " ".join(str(name or "").split())
    first, _, last = text.partition(" ")
    return first.rstrip("."), last.strip()


def teleport_asset_name(first: Any, last: Any, pgid: Any) -> str:
    """The local copy of `pipeline/teleport_appearance.asset_name` (`:105`), same format:

    `f"{LastLetters}{FirstLetters}"[:30] + f"_{pgid}"` -> `AbneyIIKeith_16233`.
    """
    letters = re.sub(r"[^A-Za-z]", "", f"{last}{first}")[:30]
    return f"{letters}_{pgid}"


def player_pgid(player: Mapping[str, Any]) -> int:
    """The player's Madden PresentationId: `pgid` when the cohort carries one, else `player_id`."""
    for key in ("pgid", "player_id"):
        value = player.get(key)
        if value in (None, "") or isinstance(value, bool):
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    raise CohortError(f"player has no integer pgid/player_id: {dict(player)!r}")


def player_asset_name(player: Mapping[str, Any]) -> str:
    """The player's `asset_name`: the cohort value when given, else built from name + pgid.

    Called after `plan_matches` it always agrees with the duplicate; called on a hand-written
    cohort it still yields the convention rather than an empty string.
    """
    given = player.get("asset_name")
    if given not in (None, ""):
        return str(given)
    first, last = split_player_name(player.get("name"))
    return teleport_asset_name(first, last, player_pgid(player))


def ensure_save_is_tuning(save: Any) -> str:
    """Return the save's file name after checking it starts with `CAREER-TUNE-`.

    Raises `CohortError` otherwise: the only save the facescan pipeline may write is a
    disposable tuning clone (`docs/reference/TUNING_LEAGUE.md`), never `CAREER-MU*`.
    """
    name = Path(str(save or "")).name
    if not name.startswith(TUNE_PREFIX):
        raise CohortError(
            f"refusing save {name or '(none)'!r}: only a {TUNE_PREFIX}* save may be written "
            "(docs/reference/TUNING_LEAGUE.md)"
        )
    return name


def _optional_text(entry: Mapping[str, Any], key: str, where: str) -> str | None:
    value = entry.get(key)
    if value in (None, ""):
        return None
    if not isinstance(value, str) or not value.strip():
        raise CohortError(f"{where}: '{key}' must be a non-empty string when present")
    return value.strip()


def load_cohort(path: Path | str) -> dict:
    """Read and validate a cohort file, returning `{save, players, path}`.

    Every player must carry `player_id` (an integer Madden PresentationId), `name` and
    `headshot`; `base_asset` and `asset_name` may be filled later by `plan_matches`. Player ids
    and their effective pgids must be unique (the manifest, the asset names and the save edits
    key on them). A relative `headshot` is resolved against the cohort file's folder. Raises
    `CohortError` with the field and index.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CohortError(f"cannot read cohort {path}: {exc}") from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CohortError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise CohortError(f"{path} must hold a JSON object with 'save' and 'players'")

    save = raw.get("save")
    if not isinstance(save, str) or not save.strip():
        raise CohortError(f"{path}: 'save' must be a non-empty string (e.g. 'CAREER-TUNE-P2A')")

    players = raw.get("players")
    if not isinstance(players, list):
        raise CohortError(f"{path}: 'players' must be a list")
    if not players:
        raise CohortError(f"{path}: the cohort has no players")

    base = path.parent
    seen: dict[int, str] = {}
    seen_pgid: dict[int, str] = {}
    out: list[dict] = []
    for index, entry in enumerate(players):
        where = f"players[{index}]"
        if not isinstance(entry, dict):
            raise CohortError(f"{where} must be an object with player_id, name and headshot")

        player_id = entry.get("player_id")
        if player_id in (None, "") or isinstance(player_id, bool):
            raise CohortError(f"{where}: 'player_id' is required (the Madden PresentationId)")
        if isinstance(player_id, float) and not player_id.is_integer():
            raise CohortError(f"{where}: 'player_id' must be a whole number, got {player_id!r}")
        try:
            player_id = int(player_id)
        except (TypeError, ValueError) as exc:
            raise CohortError(
                f"{where}: 'player_id' must be an integer Madden PresentationId, got {player_id!r}"
            ) from exc
        if player_id in seen:
            raise CohortError(
                f"{where}: player_id {player_id} appears twice (also {seen[player_id]}); "
                "the manifest and the save edits key on it"
            )

        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise CohortError(f"{where}: 'name' is required (the player's full name)")

        headshot = entry.get("headshot")
        if not isinstance(headshot, str) or not headshot.strip():
            raise CohortError(f"{where}: 'headshot' is required (a path to the player's image)")
        headshot_path = Path(headshot.strip())
        if not headshot_path.is_absolute():
            headshot_path = base / headshot_path

        pgid = entry.get("pgid")
        if pgid not in (None, "") and not isinstance(pgid, bool):
            if isinstance(pgid, float) and not pgid.is_integer():
                raise CohortError(f"{where}: 'pgid' must be a whole number, got {pgid!r}")
            try:
                pgid = int(pgid)
            except (TypeError, ValueError) as exc:
                raise CohortError(f"{where}: 'pgid' must be an integer when present") from exc
        else:
            pgid = None

        row = dict(entry)
        row.update({
            "player_id": player_id,
            "name": name.strip(),
            "headshot": str(headshot_path),
            "base_asset": _optional_text(entry, "base_asset", where),
            "asset_name": _optional_text(entry, "asset_name", where),
        })
        if pgid is not None:
            row["pgid"] = pgid
        else:
            row.pop("pgid", None)
        effective_pgid = player_pgid(row)
        if effective_pgid in seen_pgid:
            raise CohortError(
                f"{where}: pgid {effective_pgid} appears twice (also {seen_pgid[effective_pgid]}); "
                "the save write is one PLYR_ASSETNAME set per Madden player"
            )
        seen_pgid[effective_pgid] = where
        seen[player_id] = where
        out.append(row)

    return {"save": save.strip(), "players": out, "path": str(path)}


def _choice_asset(choice: Any, where: str) -> str:
    """`match.choose_base`'s `{asset, score, reasons}` (or a bare asset name) -> asset name."""
    if isinstance(choice, str) and choice.strip():
        return choice.strip()
    if isinstance(choice, Mapping):
        asset = choice.get("asset")
        if isinstance(asset, str) and asset.strip():
            return asset.strip()
    raise CohortError(f"{where}: the matcher returned no asset name ({choice!r})")


def plan_matches(
    cohort: Mapping[str, Any],
    index: Any,
    choose: Callable[[dict, Path, Any], Any] | None = None,
) -> dict:
    """Fill `base_asset` for players missing one and set every player's `asset_name`.

    `choose(player, headshot, index)` defaults to `match.choose_base`; the return may be its
    `{asset, score, likeness, likeness_measure, likeness_reason, reasons}` dict or a bare asset
    name. The choice is recorded on the player under `match: {score, likeness, likeness_measure,
    likeness_reason, reasons}` so a bad match — including a head that was never measured — is
    visible in the manifest, the cohort and the QA CSV.
    A player that already has a `base_asset` is not re-chosen (a reviewed pick stays), but its
    `asset_name` is always recomputed from the convention.

    Returns a new cohort dict; the input is not mutated. Raises `CohortError` for a malformed
    cohort and `FacescanError` when no base can be chosen for a player.
    """
    if not isinstance(cohort, Mapping) or not isinstance(cohort.get("players"), list):
        raise CohortError("plan_matches needs a cohort dict with a 'players' list")
    picker = choose
    if picker is None:
        from . import match as match_module  # noqa: PLC0415 - keeps the import graph flat

        picker = match_module.choose_base

    players: list[dict] = []
    for index_in_cohort, player in enumerate(cohort["players"]):
        if not isinstance(player, Mapping):
            raise CohortError(f"players[{index_in_cohort}] must be an object")
        row = dict(player)
        where = f"players[{index_in_cohort}] ({row.get('name') or row.get('player_id')})"
        headshot = row.get("headshot")
        if not headshot:
            raise CohortError(f"{where}: 'headshot' is required to choose a base")

        if not row.get("base_asset"):
            try:
                choice = picker(row, Path(str(headshot)), index)
            except FacescanError:
                raise
            except Exception as exc:
                raise FacescanError(f"{where}: no base head chosen: {exc}") from exc
            asset = _choice_asset(choice, where)
            row["base_asset"] = asset
            if isinstance(choice, Mapping):
                # The likeness record rides along (M-2542 F1): `likeness` is None when the head was
                # never measured, and `likeness_reason` says why, so qa.csv and the cohort say which
                # faces were never judged instead of carrying a silent null.
                row["match"] = {
                    "score": choice.get("score"),
                    "likeness": choice.get("likeness"),
                    "likeness_measure": choice.get("likeness_measure"),
                    "likeness_reason": choice.get("likeness_reason"),
                    "reasons": [str(reason) for reason in (choice.get("reasons") or [])],
                }
            else:
                row["match"] = {"score": None, "reasons": [f"chosen by {getattr(picker, '__name__', picker)}"]}

        first, last = split_player_name(row.get("name"))
        row["asset_name"] = teleport_asset_name(first, last, player_pgid(row))
        players.append(row)

    planned = {key: value for key, value in cohort.items() if key != "players"}
    planned["players"] = players
    return planned
