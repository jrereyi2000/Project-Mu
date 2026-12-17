"""Pure, read-only season context builder for the seasonal portrait planner
(SEASONAL_PORTRAIT_PLAN.md §2.1, §2.2, §2.4, U2).

This module turns one season's roster snapshot (plus optional persona rows and
base-image references) into plain JSON-serializable context dicts for
``headshots.portraits.season_policy.plan_player``.

It is deliberately **pure and read-only**: no database connection, no network,
no writes of any kind. Live DB reads are out of scope; the CLI (U4) passes a
snapshot JSON file and, optionally, a persona JSON file (or rows mapping).
``load_personality_rows`` reads that synthetic JSON shape:

    [{"player_key": "pg1325", "sliders": {"sociability": 7, "confidence": 8, ...},
      "traits": ["SPOTLIGHT_SEEKER", "HYPE_MAN"]}, ...]

or a keyed mapping ``{"pg1325": {...}, "pg2001": {...}}`` (a row may also use
flat ``sociability``/``confidence`` keys or ``pgid``/``persona_id`` rather
than ``player_key``). A row with the DB column names
``{"persona_sliders": {...}, "persona_traits": [...]}`` is accepted too, so a
dump from ``db/migrations/2027_01_09_personas.sql`` can be fed in offline.

Swagger (q-Jewelry, §2.4)::

    swagger = clamp(((sociability + confidence) / 12) + trait_bonus, 0, 1)

with a bonus for the flashy/spotlight traits named by the personality catalog
(``SPOTLIGHT_SEEKER``, ``DIVA``, ``HYPE_MAN``, ``FLAMBOYANT``). Missing persona
rows fall back to the neutral ``swagger = 0.35`` and record the reason
``persona_missing``. Persona data is never invented or written.

Context record shape (JSON)::

    {
      "player_key": "pg1325",
      "name": "Jalen Coker",
      "pgid": 1325,
      "player_id": null,
      "position": "WR",
      "position_group": "WR",
      "team": "CAR",
      "jersey_number": 18,
      "age": 27,
      "overall": 84,
      "popularity": 58,
      "personality": {"sliders": {...}, "traits": [...], "swagger": 0.55,
                      "source": "persona" | "neutral_missing"},
      "person_kind": "generated",
      "release_eligible": true,
      "base": "data/portraits/pg1325/normalized.png" | null,
      "base_source_kind": "generated" | null,
      "base_metadata": {...},
      "portrait_id": 6001,
      "canonical": false,
      "canonical_slug": null,
      "season": 2035,
      "needs_base": false,
      "blocked": false,
      "needs_data": false,
      "reasons": ["persona_missing", ...],
      "context_hash": "<sha256 of canonical JSON of the record without context_hash>"
    }
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

#: Neutral swagger used when a player has no persona row (§2.4).
NEUTRAL_SWAGGER = 0.35

#: Trait bonuses for flashy/spotlight traits (persona_traits.json catalogue names).
SWAGGER_TRAIT_BONUS: dict[str, float] = {
    "SPOTLIGHT_SEEKER": 0.10,
    "DIVA": 0.10,
    "HYPE_MAN": 0.08,
    "FLAMBOYANT": 0.10,
}

#: The six persona slider columns (db/migrations/2027_01_09_personas.sql).
SWAGGER_SLIDER_KEYS = ("temperament", "sociability", "confidence", "openness", "warmth", "drive")

#: Accepted ``person_kind`` values (§2.1).
PERSON_KINDS = ("canonical_cast", "generated", "cfb_fictional", "real_photo", "real_veteran")

#: Populations that are local-only and never release-eligible (§2.1, Q6).
REAL_PERSON_KINDS = ("real_photo", "real_veteran")

#: Canonical Madden ContractStatus values used by the seasonal eligibility gate (Q-Pop amendment).
STATUS_ALIASES: dict[str, str] = {
    "signed": "Signed",
    "practice_squad": "PracticeSquad",
    "practicesquad": "PracticeSquad",
    "practice squad": "PracticeSquad",
    "practice-squad": "PracticeSquad",
    "free_agent": "FreeAgent",
    "freeagent": "FreeAgent",
    "free agent": "FreeAgent",
    "free-agent": "FreeAgent",
    "draft": "Draft",
    "drafted": "Draft",
}


def normalize_status(value: Any) -> str | None:
    """Normalize a Madden ContractStatus to its canonical token (``Signed``, ``PracticeSquad``, ...).

    Unknown non-empty values are kept stripped (case preserved) so the gate can still compare them
    against an explicit ``eligible_statuses`` list. Missing values return ``None``.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    return STATUS_ALIASES.get(text.lower(), text)

#: Position -> position group (mirrors engines/mock_draft_engine.POSITION_GROUP_MAP and
#: engines/gm_direction.py's group names; kept local so the context builder has no engine import).
#: Also maps the position strings Madden 27 franchise saves actually use for the front seven
#: (LE/RE/MLB/LOLB/ROLB; audit-c5 M-5332 F-B).
POSITION_GROUP_MAP: dict[str, str] = {
    "QB": "QB",
    "HB": "RB", "RB": "RB", "FB": "RB",
    "WR": "WR",
    "TE": "TE",
    "LT": "OT", "RT": "OT", "OT": "OT",
    "LG": "IOL", "C": "IOL", "RG": "IOL", "IOL": "IOL", "OG": "IOL",
    "LEDG": "EDGE", "REDG": "EDGE", "EDGE": "EDGE", "DE": "EDGE",
    "LE": "EDGE", "RE": "EDGE",
    "DT": "DT", "NT": "DT",
    "MIKE": "LB", "WILL": "LB", "SAM": "LB", "LB": "LB", "ILB": "LB", "OLB": "LB",
    "MLB": "LB", "LOLB": "LB", "ROLB": "LB",
    "CB": "CB", "NB": "CB", "DB": "CB",
    "FS": "S", "SS": "S", "S": "S",
    "K": "SPECIALISTS", "P": "SPECIALISTS", "PK": "SPECIALISTS",
    "LS": "SPECIALISTS",
}

#: Canonical cast names (normalised) -> slug. Matches docs/canonical_profiles/appearances.
CANONICAL_CAST_NAMES: dict[str, tuple[str, ...]] = {
    "crawford": ("georgecrawford", "crawford"),
    "davis": ("treymanedavis", "davis"),
    "franklin": ("kavonfranklin", "franklin"),
    "whitfield": ("marcuswhitfield", "whitfield"),
}


def canonical_json(value: Any) -> str:
    """Canonical JSON text used for hashes: sorted keys, compact separators, UTF-8 kept."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_canonical(value: Any) -> str:
    """SHA-256 hex digest of :func:`canonical_json`."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


# --- personality ---------------------------------------------------------------------------------
def _mapping_value(source: Any, *names: str) -> Any:
    if isinstance(source, Mapping):
        for name in names:
            if name in source and source[name] not in (None, ""):
                return source[name]
    return None


def _extract_sliders(personality: Any) -> dict[str, Any]:
    if not isinstance(personality, Mapping):
        return {}
    nested = personality.get("sliders")
    if not isinstance(nested, Mapping):
        nested = personality.get("persona_sliders")
    source = nested if isinstance(nested, Mapping) else personality
    sliders: dict[str, Any] = {}
    for key in SWAGGER_SLIDER_KEYS:
        value = source.get(key)
        if value is not None:
            sliders[key] = value
    return sliders


def _extract_traits(personality: Any) -> list[str]:
    if not isinstance(personality, Mapping):
        return []
    raw = personality.get("traits")
    if raw is None:
        raw = personality.get("persona_traits")
    if not isinstance(raw, (list, tuple)):
        return []
    traits: list[str] = []
    for entry in raw:
        if isinstance(entry, str):
            traits.append(entry.strip().upper())
        elif isinstance(entry, Mapping):
            if entry.get("active") is False:
                continue
            trait = entry.get("trait_id") or entry.get("trait") or entry.get("id")
            if trait:
                traits.append(str(trait).strip().upper())
    return sorted({t for t in traits if t})


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def compute_swagger(personality: Any) -> float:
    """Personality swagger: ``((sociability + confidence) / 12) + trait bonus``, clamped 0..1.

    Missing persona/sliders returns :data:`NEUTRAL_SWAGGER` (0.35).
    """
    sliders = _extract_sliders(personality)
    sociability = _number(sliders.get("sociability"))
    confidence = _number(sliders.get("confidence"))
    if sociability is None or confidence is None:
        return NEUTRAL_SWAGGER
    traits = _extract_traits(personality)
    bonus = sum(SWAGGER_TRAIT_BONUS.get(trait, 0.0) for trait in traits)
    value = ((sociability + confidence) / 12.0) + bonus
    return round(_clamp(value, 0.0, 1.0), 6)


def normalize_personality(personality: Any) -> dict[str, Any]:
    """A plain ``{sliders, traits, swagger, source}`` record; neutral when missing."""
    sliders = _extract_sliders(personality)
    traits = _extract_traits(personality)
    has_sliders = _number(sliders.get("sociability")) is not None and _number(sliders.get("confidence")) is not None
    # Keep slider values JSON-friendly (int/float as given, never booleans).
    clean_sliders: dict[str, Any] = {}
    if has_sliders:
        for key in SWAGGER_SLIDER_KEYS:
            if key in sliders and sliders[key] is not None:
                value = _number(sliders[key])
                if value is not None:
                    clean_sliders[key] = int(value) if value.is_integer() else value
    return {
        "sliders": clean_sliders,
        "traits": traits if has_sliders else [],
        "swagger": compute_swagger({"sliders": sliders, "traits": traits}) if has_sliders else NEUTRAL_SWAGGER,
        "source": "persona" if has_sliders else "neutral_missing",
    }


def _looks_like_personality_row(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    if "sliders" in value or "persona_sliders" in value:
        return True
    return any(key in value for key in ("sociability", "confidence", "traits", "persona_traits"))


def load_personality_rows(source: Any) -> dict[Any, dict[str, Any]]:
    """Load synthetic persona rows from a JSON file, a keyed mapping or an iterable of rows.

    Returns a dict keyed by every identifier the row carries (``player_key``,
    ``pg<pgid>``, ``str(pgid)``, ``player_id``, ``name``), each value the
    normalised personality dict ``{sliders, traits, swagger, source}``.

    Live database reads are intentionally out of scope; the CLI passes a
    snapshot/persona JSON file instead.
    """
    if isinstance(source, (str, Path)):
        data = json.loads(Path(source).read_text(encoding="utf-8"))
    else:
        data = source

    rows: dict[Any, dict[str, Any]] = {}

    def _add_row(row: Any, key_hint: Any = None) -> None:
        if not isinstance(row, Mapping):
            return
        person = normalize_personality(row)
        if person["source"] != "persona":
            return
        aliases: list[Any] = []
        if key_hint not in (None, ""):
            aliases.append(key_hint)
        for field in ("player_key", "persona_key", "key"):
            if row.get(field) not in (None, ""):
                aliases.append(str(row[field]))
        pgid = _mapping_value(row, "pgid", "madden_pgid")
        if pgid is not None:
            aliases.extend([f"pg{pgid}", str(pgid)])
            try:
                aliases.append(int(pgid))
            except (TypeError, ValueError):
                pass
        player_id = _mapping_value(row, "player_id", "mu_player_id")
        if player_id is not None:
            aliases.extend([f"mu{player_id}", str(player_id)])
        persona_id = _mapping_value(row, "persona_id")
        if persona_id not in (None, ""):
            aliases.append(str(persona_id))
        name = _mapping_value(row, "name", "full_name")
        if isinstance(name, str) and name.strip():
            aliases.append(name.strip())
            aliases.append(_name_slug(name))
        seen: set[Any] = set()
        for alias in aliases:
            if alias in seen:
                continue
            seen.add(alias)
            rows[alias] = person

    if isinstance(data, Mapping):
        nested = None
        for key in ("rows", "personas", "player_personas", "personality"):
            if isinstance(data.get(key), (list, tuple, Mapping)):
                nested = data[key]
                break
        if nested is not None:
            data = nested
        elif "players" in data and isinstance(data["players"], (list, tuple)):
            data = data["players"]
    if isinstance(data, Mapping):
        for key, row in data.items():
            if isinstance(row, Mapping):
                _add_row(row, key)
    elif isinstance(data, (list, tuple)):
        for row in data:
            _add_row(row)
    else:
        raise ValueError("load_personality_rows: expected a JSON file, mapping or iterable of rows")
    return rows


# --- snapshot / context --------------------------------------------------------------------------
def _field(obj: Any, *names: str) -> Any:
    for name in names:
        if isinstance(obj, Mapping):
            if name in obj and obj[name] not in (None, ""):
                return obj[name]
        else:
            value = getattr(obj, name, None)
            if value not in (None, ""):
                return value
    return None


def _name_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")


def load_snapshot(path: Any) -> Any:
    """Read a snapshot JSON file (read-only). Returns the parsed dict or list."""
    if isinstance(path, (str, Path)):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    else:
        data = path
    if not isinstance(data, (dict, list)):
        raise ValueError("load_snapshot: snapshot must be a JSON object or list of players")
    return data


def _snapshot_players(snapshot: Any) -> tuple[list[Any], Any]:
    data = snapshot
    if isinstance(snapshot, (str, Path)):
        data = load_snapshot(snapshot)
    if isinstance(data, dict):
        if isinstance(data.get("players"), (list, tuple)):
            return list(data["players"]), data.get("teams")
        if any(key in data for key in ("name", "full_name", "pgid", "player_id", "first_name")):
            return [data], data.get("teams")
        raise ValueError("snapshot: expected a 'players' list or a player object")
    if isinstance(data, (list, tuple)):
        return list(data), None
    raise ValueError("snapshot: expected a dict, list or JSON file path")


def _team_map(teams: Any) -> dict[Any, str]:
    mapping: dict[Any, str] = {}
    if isinstance(teams, Mapping):
        for key, value in teams.items():
            if isinstance(value, Mapping):
                abbr = _field(value, "abbr", "short_name", "abbreviation", "code")
                if abbr:
                    mapping[key] = str(abbr).upper()
            elif isinstance(value, str) and value.strip():
                mapping[key] = value.strip().upper()
        return mapping
    if isinstance(teams, (list, tuple)):
        for index, entry in enumerate(teams):
            if not isinstance(entry, Mapping):
                continue
            idx = entry.get("team_index", entry.get("index", index))
            abbr = _field(entry, "abbr", "short_name", "abbreviation", "code")
            if abbr:
                for key in (idx, str(idx)):
                    mapping[key] = str(abbr).upper()
                if isinstance(idx, int):
                    mapping[str(idx)] = str(abbr).upper()
    return mapping


def _canonical_slug(player: Any, player_key: str | None, name: str | None) -> str | None:
    explicit = _field(player, "canonical_slug", "character_slug")
    if isinstance(explicit, str) and explicit.strip():
        slug = explicit.strip().lower()
        if slug in CANONICAL_CAST_NAMES:
            return slug
    if _field(player, "canonical") is True:
        pass
    if name:
        normalized = re.sub(r"[^a-z]", "", str(name).lower())
        for slug, names in CANONICAL_CAST_NAMES.items():
            if normalized in names:
                return slug
    if player_key:
        key_text = str(player_key).lower()
        for slug in CANONICAL_CAST_NAMES:
            if key_text == slug or key_text.endswith(slug):
                return slug
    return None


def _resolve_team(player: Any, teams: dict[Any, str]) -> tuple[str | None, Any]:
    raw = _field(player, "team", "team_abbr", "team_code", "team_name")
    if isinstance(raw, Mapping):
        abbr = _field(raw, "abbr", "short_name", "abbreviation", "code")
        if abbr:
            return str(abbr).upper(), player.get("team_index") if isinstance(player, Mapping) else None
    elif isinstance(raw, str) and raw.strip():
        return raw.strip().upper(), player.get("team_index") if isinstance(player, Mapping) else None
    team_index = player.get("team_index") if isinstance(player, Mapping) else getattr(player, "team_index", None)
    if team_index is not None and team_index != 32:
        abbr = teams.get(team_index, teams.get(str(team_index)))
        if abbr:
            return abbr, team_index
    return None, team_index


def _resolve_base(player: Any, base_lookup: Any, player_key: str | None,
                  pgid: Any, aliases: list[Any]) -> tuple[str | None, str | None, dict[str, Any]]:
    raw: Any = None
    if base_lookup is not None:
        if callable(base_lookup):
            for args in ((player_key, player), (player_key,), (player,)):
                try:
                    raw = base_lookup(*args)
                    break
                except TypeError:
                    continue
        elif isinstance(base_lookup, Mapping):
            for key in aliases:
                if key in base_lookup and base_lookup[key] not in (None, ""):
                    raw = base_lookup[key]
                    break
            else:
                if player_key in base_lookup:
                    raw = base_lookup[player_key]
    if raw in (None, "") and _field(player, "base", "base_image", "base_path", "base_file") is not None:
        raw = _field(player, "base", "base_image", "base_path", "base_file")
    path: str | None = None
    source_kind: str | None = None
    metadata: dict[str, Any] = {}
    if isinstance(raw, Mapping):
        path = _field(raw, "path", "base_path", "file", "image")
        source_kind = _field(raw, "source_kind", "kind")
        meta = raw.get("metadata")
        if isinstance(meta, Mapping):
            metadata.update(dict(meta))
        for key in ("skin_tone", "tone", "hair", "facial_hair"):
            if key in raw and raw[key] is not None:
                metadata.setdefault(key, raw[key])
    elif isinstance(raw, (str, Path)):
        path = str(raw)
    if path is not None:
        path = str(path)
    if not metadata:
        meta = _field(player, "base_metadata")
        if isinstance(meta, Mapping):
            metadata.update(dict(meta))
    if not metadata and isinstance(player, Mapping):
        for key in ("skin_tone", "tone", "hair", "facial_hair"):
            if player.get(key) is not None:
                metadata[key] = player[key]
    return path, source_kind, metadata


def _infer_person_kind(player: Any, reasons: list[str]) -> str:
    explicit = _field(player, "person_kind", "population")
    if isinstance(explicit, str):
        kind = explicit.strip().lower()
        if kind in PERSON_KINDS:
            return kind
        reasons.append("person_kind_unknown_default_generated")
        return "generated"
    source = " ".join(str(x).lower() for x in (
        _field(player, "source_kind", "source", "base_source_kind", "photo_source"),
        _field(player, "population", "league", "source_type"),
    ) if x is not None)
    if _field(player, "is_real") is True or "real" in source or "espn" in source or "photo" == source.strip():
        class_marker = _field(player, "class_season", "draft_season", "draft_round") is not None or \
            str(_field(player, "status") or "").lower() in ("draft", "prospect")
        reasons.append("person_kind_inferred")
        return "real_photo" if class_marker else "real_veteran"
    if "cfb" in source or _field(player, "cfb") is True:
        reasons.append("person_kind_inferred")
        return "cfb_fictional"
    reasons.append("person_kind_inferred")
    return "generated"


def _resolve_personality(personality_source: Any, aliases: list[Any], player: Any) -> Any:
    direct = None
    if isinstance(player, Mapping):
        direct = player.get("personality")
        if direct is None:
            direct = player.get("persona")
        if direct is None:
            direct = player.get("persona_row")
    if personality_source is None:
        return direct
    # A keyed rows mapping: look up this player's aliases first.
    if isinstance(personality_source, Mapping):
        for key in aliases:
            if key in personality_source and isinstance(personality_source[key], Mapping):
                candidate = personality_source[key]
                if _looks_like_personality_row(candidate):
                    return candidate
        nested = None
        for key in ("rows", "personas", "player_personas", "personality"):
            if isinstance(personality_source.get(key), (Mapping, list, tuple)):
                nested = personality_source[key]
                break
        if nested is not None:
            rows = load_personality_rows(nested)
            for key in aliases:
                if key in rows:
                    return rows[key]
        if _looks_like_personality_row(personality_source):
            return personality_source
    if isinstance(personality_source, (list, tuple)):
        rows = load_personality_rows(personality_source)
        for key in aliases:
            if key in rows:
                return rows[key]
    if isinstance(personality_source, Mapping) and _looks_like_personality_row(personality_source):
        return personality_source
    return direct


def _team_identifier(value: Any, team_map: Mapping[Any, str] | None = None) -> str | None:
    """Resolve a team reference (abbr string, 0-based index or mapping) to an upper-case abbr."""
    mapping = team_map or {}
    if isinstance(value, Mapping):
        abbr = _field(value, "abbr", "short_name", "abbreviation", "code", "team_abbr")
        if abbr not in (None, ""):
            return str(abbr).strip().upper()
        index = value.get("team_index", value.get("index"))
        if index is not None:
            return _team_identifier(index, mapping)
        return None
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        abbr = mapping.get(value, mapping.get(str(value)))
        return str(abbr).strip().upper() if abbr not in (None, "") else None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        index = int(text)
        abbr = mapping.get(index, mapping.get(str(index)))
        if abbr not in (None, ""):
            return str(abbr).strip().upper()
    return text.upper()


def resolve_user_team(snapshot: Any, *, season: int | None = None,
                      explicit: Any = None, team_map: Mapping[Any, str] | None = None) -> str | None:
    """Resolve the season's user team abbr from config/snapshot metadata (read-only, fail-soft).

    Order: an explicit ``user_team``/``user_teams`` value, snapshot top-level/meta/season/franchise
    fields, a ``teams[]`` entry flagged user-controlled, or a ``coaches[]`` entry with
    ``is_user_controlled`` true. Returns ``None`` for a CPU-only season (no user team).
    """
    data = snapshot
    if isinstance(snapshot, (str, Path)):
        try:
            data = load_snapshot(snapshot)
        except (OSError, ValueError):
            return None
    mapping = team_map
    if mapping is None:
        teams_raw = data.get("teams") if isinstance(data, Mapping) else None
        mapping = _team_map(teams_raw) if teams_raw is not None else {}
    value = _team_identifier(explicit, mapping) if explicit not in (None, "") else None
    if value:
        return value
    if not isinstance(data, Mapping):
        return None
    containers: list[Mapping[str, Any]] = [data]
    for key in ("meta", "season", "franchise"):
        if isinstance(data.get(key), Mapping):
            containers.append(data[key])
    for container in containers:
        for key in ("user_team", "user_team_abbr", "user_team_index", "user_team_id"):
            if container.get(key) not in (None, ""):
                resolved = _team_identifier(container.get(key), mapping)
                if resolved:
                    return resolved
        teams_value = container.get("user_teams")
        if isinstance(teams_value, (list, tuple)):
            for item in teams_value:
                resolved = _team_identifier(item, mapping)
                if resolved:
                    return resolved
        elif teams_value not in (None, ""):
            resolved = _team_identifier(teams_value, mapping)
            if resolved:
                return resolved
    teams_entries = data.get("teams")
    if isinstance(teams_entries, (list, tuple)):
        for entry in teams_entries:
            if not isinstance(entry, Mapping):
                continue
            flagged = any(entry.get(flag) is True for flag in (
                "is_user_controlled", "user_controlled", "controlled_by_user", "is_user_team", "user_team"))
            if flagged:
                resolved = _team_identifier(entry, mapping)
                if resolved:
                    return resolved
    for key in ("coaches", "staff"):
        entries = data.get(key)
        if not isinstance(entries, (list, tuple)):
            continue
        for entry in entries:
            if isinstance(entry, Mapping) and entry.get("is_user_controlled") is True:
                resolved = _team_identifier(entry.get("team_index", entry.get("team_abbr")), mapping)
                if resolved:
                    return resolved
    return None


def _game_team(game: Mapping[str, Any], side: str, team_map: Mapping[Any, str]) -> str | None:
    index_key = f"{side}_team_index"
    if game.get(index_key) not in (None, ""):
        resolved = _team_identifier(game.get(index_key), team_map)
        if resolved:
            return resolved
    for key in (f"{side}_team", f"{side}", f"{side}_abbr"):
        if game.get(key) not in (None, ""):
            resolved = _team_identifier(game.get(key), team_map)
            if resolved:
                return resolved
    return None


def _game_in_season(game: Mapping[str, Any], season: int) -> bool:
    for key in ("calendar_year", "season", "year", "game_year"):
        raw = game.get(key)
        if raw is None or isinstance(raw, bool):
            continue
        try:
            return int(raw) == int(season)
        except (TypeError, ValueError):
            continue
    return True


def season_schedule_opponents(snapshot: Any, *, season: int, user_team: Any,
                              team_map: Mapping[Any, str] | None = None) -> dict[str, Any]:
    """Opponents the user team faces in ``season`` from the snapshot's ``games``/``schedule`` list."""
    data = snapshot
    if isinstance(snapshot, (str, Path)):
        try:
            data = load_snapshot(snapshot)
        except (OSError, ValueError):
            return {"available": False, "opponents": []}
    if not isinstance(data, Mapping):
        return {"available": False, "opponents": []}
    mapping = team_map
    if mapping is None:
        teams_raw = data.get("teams")
        mapping = _team_map(teams_raw) if teams_raw is not None else {}
    user = _team_identifier(user_team, mapping)
    if not user:
        return {"available": False, "opponents": []}
    raw_games = data.get("games")
    if raw_games is None:
        raw_games = data.get("schedule")
    if isinstance(raw_games, Mapping):
        raw_games = raw_games.get("games", raw_games.get("schedule"))
    if not isinstance(raw_games, (list, tuple)):
        return {"available": False, "opponents": []}
    opponents: set[str] = set()
    matched = False
    for game in raw_games:
        if not isinstance(game, Mapping) or not _game_in_season(game, season):
            continue
        home = _game_team(game, "home", mapping)
        away = _game_team(game, "away", mapping)
        if not home or not away:
            continue
        if user == home:
            opponents.add(away)
            matched = True
        elif user == away:
            opponents.add(home)
            matched = True
    return {"available": matched, "opponents": sorted(opponents)}


def build_season_scope(snapshot: Any, *, season: int, user_team: Any = None,
                       team_map: Mapping[Any, str] | None = None) -> dict[str, Any]:
    """Season-level optional schedule filter metadata: user team, opponents and schedule availability."""
    data = snapshot
    if isinstance(snapshot, (str, Path)):
        try:
            data = load_snapshot(snapshot)
        except (OSError, ValueError):
            return {"user_team": None, "opponents": [], "schedule_available": False}
    mapping = team_map
    if mapping is None:
        teams_raw = data.get("teams") if isinstance(data, Mapping) else None
        mapping = _team_map(teams_raw) if teams_raw is not None else {}
    resolved = resolve_user_team(data, season=season, explicit=user_team, team_map=mapping)
    if not resolved:
        return {"user_team": None, "opponents": [], "schedule_available": False}
    info = season_schedule_opponents(data, season=season, user_team=resolved, team_map=mapping)
    return {
        "user_team": resolved,
        "opponents": list(info.get("opponents") or []),
        "schedule_available": bool(info.get("available")),
    }


def build_context(player: Any, *, season: int, personality: Any = None,
                  base_lookup: Any = None, teams: Any = None,
                  season_user_team: str | None = None,
                  season_opponents: Iterable[str] | None = None,
                  season_schedule_available: bool = False) -> dict[str, Any]:
    """Build one JSON-serializable context record for one player (fail-soft, read-only)."""
    if season is None:
        raise ValueError("build_context: season is required")
    try:
        season_int = int(season)
    except (TypeError, ValueError):
        raise ValueError(f"build_context: season {season!r} is not a year") from None

    reasons: list[str] = []
    name = _field(player, "name", "full_name", "player_name")
    if not name:
        first = _field(player, "first_name", "first")
        last = _field(player, "last_name", "last")
        if first or last:
            name = " ".join(part for part in (first, last) if part).strip()
    name = str(name).strip() if name else None
    if not name:
        reasons.append("name_missing")

    pgid_raw = _field(player, "pgid", "madden_pgid")
    pgid: Any = pgid_raw
    if pgid_raw is not None:
        try:
            pgid = int(pgid_raw)
        except (TypeError, ValueError):
            pgid = pgid_raw
    player_id_raw = _field(player, "player_id", "mu_player_id")
    if player_id_raw is None and pgid_raw is None:
        player_id_raw = _field(player, "id")
    player_id: Any = player_id_raw
    if player_id_raw is not None:
        try:
            player_id = int(player_id_raw)
        except (TypeError, ValueError):
            player_id = player_id_raw

    player_key: str | None = None
    if pgid is not None:
        player_key = f"pg{pgid}"
    elif player_id is not None:
        player_key = f"mu{player_id}"
    elif name:
        slug = _name_slug(name)
        player_key = slug or None
    if not player_key:
        reasons.append("player_key_missing")

    position_raw = _field(player, "position", "pos")
    position = str(position_raw).strip().upper() if position_raw not in (None, "") else None
    if position is None:
        reasons.append("position_missing")
    position_group = POSITION_GROUP_MAP.get(position) if position else None

    team_lookup = _team_map(teams) if teams is not None else {}
    team, team_index = _resolve_team(player, team_lookup)
    if not team:
        reasons.append("team_missing")

    jersey_raw = _field(player, "jersey_number", "jersey", "jersey_num")
    jersey_number: int | None = None
    if jersey_raw is not None:
        try:
            jersey_number = int(jersey_raw)
        except (TypeError, ValueError):
            jersey_number = None
    if jersey_number is None:
        reasons.append("jersey_missing")

    age_raw = _field(player, "age")
    age: int | None = None
    if age_raw is not None:
        try:
            age = int(age_raw)
        except (TypeError, ValueError):
            age = None
    if age is None:
        reasons.append("age_missing")

    overall_raw = _field(player, "overall", "overall_rating", "ovr", "OVR")
    overall: Any = None
    if overall_raw is not None:
        value = _number(overall_raw)
        if value is not None:
            overall = int(value) if value.is_integer() else value
    if overall is None:
        reasons.append("overall_missing")

    popularity_raw = _field(player, "popularity", "popularity_index", "pop")
    popularity: Any = None
    if popularity_raw is not None:
        value = _number(popularity_raw)
        if value is not None:
            popularity = int(value) if value.is_integer() else value
    if popularity is None:
        reasons.append("popularity_missing")

    status = normalize_status(_field(player, "status", "contract_status", "roster_status"))
    weight_raw = _field(player, "weight_lbs", "weight")
    weight_lbs: int | None = None
    if weight_raw is not None and not isinstance(weight_raw, bool):
        weight_value = _number(weight_raw)
        if weight_value is not None:
            weight_lbs = int(weight_value)

    canonical_slug = _canonical_slug(player, player_key, name)
    explicit_kind = _field(player, "person_kind", "population")
    if canonical_slug is not None or (isinstance(explicit_kind, str) and explicit_kind.strip().lower() == "canonical_cast"):
        person_kind = "canonical_cast"
        if canonical_slug is None and name:
            canonical_slug = _name_slug(name) or None
    else:
        person_kind = _infer_person_kind(player, reasons)
    release_explicit = _field(player, "release_eligible")
    if isinstance(release_explicit, bool):
        release_eligible = release_explicit
    else:
        release_eligible = person_kind not in REAL_PERSON_KINDS

    appearance = _field(player, "appearance")
    portrait_id = None
    if isinstance(appearance, Mapping):
        portrait_id = appearance.get("portrait_id")
    if portrait_id is None:
        portrait_id = _field(player, "portrait_id")

    aliases: list[Any] = [k for k in (player_key, str(pgid) if pgid is not None else None,
                                      pgid, str(player_id) if player_id is not None else None,
                                      player_id, name, canonical_slug) if k not in (None, "")]
    base_path, base_source_kind, base_metadata = _resolve_base(player, base_lookup, player_key, pgid, aliases)
    if base_path is None:
        reasons.append("base_missing")

    raw_personality = _resolve_personality(personality, aliases, player)
    personality_record = normalize_personality(raw_personality)
    if personality_record["source"] != "persona":
        reasons.append("persona_missing")

    blocked = (not player_key) or (team is None) or (jersey_number is None) or (age is None)
    if any(reason in reasons for reason in ("team_missing", "jersey_missing", "age_missing",
                                            "player_key_missing")):
        blocked = True

    record: dict[str, Any] = {
        "player_key": player_key,
        "name": name,
        "pgid": pgid,
        "player_id": player_id,
        "position": position,
        "position_group": position_group,
        "team": team,
        "jersey_number": jersey_number,
        "age": age,
        "overall": overall,
        "popularity": popularity,
        "status": status,
        "weight_lbs": weight_lbs,
        "personality": personality_record,
        "person_kind": person_kind,
        "release_eligible": release_eligible,
        "base": base_path,
        "base_source_kind": base_source_kind,
        "base_metadata": base_metadata,
        "portrait_id": portrait_id,
        "team_index": team_index,
        "season_user_team": season_user_team,
        "season_opponents": sorted({str(item).upper() for item in (season_opponents or []) if str(item).strip()}),
        "season_schedule_available": bool(season_schedule_available),
        "canonical": canonical_slug is not None or person_kind == "canonical_cast",
        "canonical_slug": canonical_slug,
        "season": season_int,
        "needs_base": base_path is None,
        "blocked": blocked,
        "needs_data": blocked,
        "reasons": reasons,
    }
    for optional in ("base_age", "base_team", "base_jersey_number", "base_jersey_differs"):
        if isinstance(player, Mapping) and player.get(optional) is not None:
            record[optional] = player[optional]
    record["context_hash"] = sha256_canonical(record)
    return record


def build_contexts(snapshot: Any, *, season: int, personality: Any = None,
                   base_lookup: Any = None, user_team: Any = None) -> list[dict[str, Any]]:
    """Build one context record per player of a snapshot (dict, list or JSON file path)."""
    data = load_snapshot(snapshot) if isinstance(snapshot, (str, Path)) else snapshot
    players, teams = _snapshot_players(data)
    team_lookup = _team_map(teams) if teams is not None else None
    scope = build_season_scope(data, season=season, user_team=user_team,
                               team_map=team_lookup or {}) if isinstance(data, (Mapping, list)) else {}
    personality_rows = personality
    if isinstance(personality, (str, Path)):
        personality_rows = load_personality_rows(personality)
    contexts: list[dict[str, Any]] = []
    for player in players:
        contexts.append(build_context(
            player, season=season, personality=personality_rows,
            base_lookup=base_lookup, teams=team_lookup,
            season_user_team=scope.get("user_team"),
            season_opponents=scope.get("opponents"),
            season_schedule_available=bool(scope.get("schedule_available")),
        ))
    return contexts
