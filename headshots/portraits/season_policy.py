"""Pure, deterministic, seeded seasonal portrait planner
(SEASONAL_PORTRAIT_PLAN.md §2.3, §2.4, §2.5, U2).

``plan_player(context, prior_state=None, *, season, config=None)`` returns the
plain-JSON ``SeasonPlan`` dict for one player-season:

    {
      "season", "player_key", "seed", "plan_version", "config_hash",
      "state_source", "appearance_before", "appearance_after",
      "plan": {"jersey", "hair", "facial_hair", "jewelry", "age_up"},
      "passes": [...], "prompts": [...], "route_order": ["comfyui","antigravity"],
      "unchanged", "carry_forward", "needs_base", "blocked", "needs_data",
      "canonical", "canonical_anchor", "reasons", "evidence",
      "person_kind", "release_eligible", "context_hash"
    }

Rules implemented here (all pure, no file/network/DB writes):

* **Determinism** — ``seed = int.from_bytes(sha256(
  f"portrait-season:{PLAN_VERSION}:{season}:{player_key}:{CONFIG_HASH}").digest()[:8], "big")``
  where ``CONFIG_HASH`` is the SHA-256 of canonical JSON of the normalised
  config. Every dimension (hair, facial_hair, jewelry, age_up, inference) draws
  from its own hashed sub-stream so one dimension changing never shifts another.
* **Hair** — texture is immutable; at most one length step per season with
  probability ``P_HAIR_CHANGE`` (default 0.06), hold default; a cooldown of
  ``HAIR_MIN_SEASONS_BETWEEN_CHANGES`` (default 3) seasons between hair changes;
  style changes in the same texture/length family; locs/twists/braids family
  lock (only within the family, or shave to buzz/cropped); age gates via
  ``HAIR_AGE_GATE``; canonical hair anchors -> ``CANONICAL_ANCHOR``; toggles
  ``no_hair_change`` / ``lock_canonical_anchors``; skill-position style gate
  (``style_gate_positions``, excluding OL C/G/T and K/P/LS by default).
* **Facial hair** — ``clean < stubble < mustache/goatee < short_beard <
  full_beard``; at most one step up/down with probability ``P_FACIAL_HAIR``
  (default 0.06), hold default; cooldown ``FACIAL_HAIR_MIN_SEASONS_BETWEEN_CHANGES``
  (default 2) seasons; clean under 18; grey flecks only in the age-up pass or
  age >= 33 slow fade; canonical bible anchors override; same position gate.
* **Jewelry** — metal-neutral tiers 0-3 by size/complexity/quality (silver and
  gold are the same tier; no brand names/logos in data). Personality is the
  PRIMARY gate: ``swagger < 0.40 -> cap 1``; ``0.40-0.74 -> cap 2``;
  ``>= 0.75 -> cap 3`` (tier 3 only exceptional high-personality stars).
  Position/overall/popularity are secondary multiplicative weights / soft
  ceiling caps recorded separately as ``secondary_*`` values. Reroll probability
  ``P_JEWELRY_REROLL`` (0.04), skip to none ``P_JEWELRY_SKIP`` (0.70), new tier
  <= current tier + 1, metal chosen by a free seeded draw, canonical principals
  only when recorded; the skill-position style gate blocks non-skill positions.
* **Per-player overrides** — ``player_overrides`` keyed by player_key or pgid may
  pin a deterministic ``seed`` and/or explicit style fields (hair/facial_hair/
  jewelry) for specified canonical/featured players.
* **Age-up** — one single transition at ``age >= age_up_age`` (default 32,
  configurable 30-32, refused outside), fired once only, generated from the
  immutable base with the total delta (never chained); canonical principals use
  their approved 30s sheet (``action: "canonical_sheet"``); players entering at
  or above the threshold get ``action: "none", reason: "entry_at_age"`` (first
  base at current age). D8 aging bands stay held.
* **Jersey** — changed on team/number change vs prior season or an entry base
  mismatch flag; same team/number -> no pass (prompt still locks current jersey).
* **Carry-forward** — when no pass fires the plan is ``unchanged`` /
  ``carry_forward`` true, appearance_after = appearance_before (age updated to
  the current season age) and no generation call is requested.
* **Q-Pop** — every population kind (``canonical_cast``, ``generated``,
  ``cfb_fictional``, ``real_photo``, ``real_veteran``) plans; ``real_*`` rows
  stay ``release_eligible = false`` and local-only.

Callers hand plain dicts matching §2.2/§2.4; U1's ``season_store`` is never
imported.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from headshots import likeness_hair
from headshots.portraits.season_context import (
    NEUTRAL_SWAGGER,
    canonical_json,
    compute_swagger,
    normalize_personality,
    normalize_status,
    sha256_canonical,
)

PLAN_VERSION = "season-portrait-policy-v3"

#: Probabilities (config data; set to 0 to freeze a dimension). JR late tuning
#: (M-5319): realistic NFL media-day rarity — most players have no jewelry, hair
#: changes are rare and cooldown-limited, and most repaints are jersey swaps.
P_HAIR_CHANGE = 0.06
P_FACIAL_HAIR = 0.06
P_JEWELRY_REROLL = 0.04
#: Default probability that the +1 tier step is allowed when a higher tier is allowed.
P_JEWELRY_JUMP = 1.0
#: Chance the jewelry reroll draws "no jewelry" (tier 0); most players stay bare.
P_JEWELRY_SKIP = 0.70
#: Minimum seasons between hair / facial-hair changes (JR M-5319: hair at most once
#: every 3 seasons; facial hair conservative, no yearly reroll).
HAIR_MIN_SEASONS_BETWEEN_CHANGES = 3
FACIAL_HAIR_MIN_SEASONS_BETWEEN_CHANGES = 2
#: Tier 3 jewelry is reserved for exceptional high-personality stars.
JEWELRY_TIER3_MIN_SWAGGER = 0.75

#: At most one tier step up per season (§2.4).
MAX_TIER_JUMP = 1

#: Single early-30s age-up threshold (§2.5), configurable between 30 and 32.
AGE_UP_AGE = 32
AGE_UP_AGE_MIN = 30
AGE_UP_AGE_MAX = 32

#: Default per-pass route policy (§2.6, Q-Comfy amendment): the Codex subscription image tool
#: (gpt-image-2.5-sunburst) is reserved for initial BASE headshot generation; every seasonal EDIT
#: pass defaults to local ComfyUI primary -> Antigravity subscription fallback, never Sunburst quota
#: and never a paid API.
BASE_PASS_KINDS: tuple[str, ...] = ("base",)
EDIT_PASS_KINDS: tuple[str, ...] = ("jersey", "hair", "facial_hair", "jewelry", "age_up")
BASE_ROUTE_ORDER: tuple[str, ...] = ("codex", "antigravity")
EDIT_ROUTE_ORDER: tuple[str, ...] = ("comfyui", "antigravity")
#: Backwards-compatible alias: the default order for seasonal edit passes.
ROUTE_ORDER: tuple[str, ...] = EDIT_ROUTE_ORDER
DEFAULT_ROUTE_POLICY: dict[str, tuple[str, ...]] = {
    "base": BASE_ROUTE_ORDER,
    **{kind: EDIT_ROUTE_ORDER for kind in EDIT_PASS_KINDS},
}
KNOWN_ROUTE_NAMES: tuple[str, ...] = ("codex", "antigravity", "comfyui")
PAID_ROUTE_NAMES: frozenset[str] = frozenset({"openai", "gemini", "gemini_api", "google", "paid"})

#: Q-Pop amendment eligibility-gate defaults (JR M-5292; M-5304 correction): only active-roster
#: Signed players meeting the overall floor are regenerated. The optional team/schedule filter is
#: OFF by default (Mu's web UI/static player pages show every player's headshot; no opponent filter).
ELIGIBLE_STATUSES: tuple[str, ...] = ("Signed",)
MIN_OVERALL: int = 75
OPPONENT_SCHEDULE_FILTER: bool = False

#: JR late tuning (M-5319): style edits (hair/facial_hair/jewelry) are gated to
#: these default skill positions; offensive line (C/G/T, OT/OG/IOL) and special
#: teamers (K/P/LS) never change from their default style. Jersey swaps still
#: apply to anyone whose team/jersey changed, and age-up stays per plan.
#: Includes the front-seven strings Madden 27 saves actually use (LE/RE/MLB/LOLB/ROLB;
#: audit-c5 M-5332 F-B) alongside the draft-vocabulary codes. Whether the front seven
#: should get style edits at all is JR question JQ-1 (pending, not guessed).
STYLE_GATE_POSITIONS: tuple[str, ...] = (
    "QB", "HB", "FB", "RB", "WR", "TE",
    "CB", "NB", "FS", "SS", "S", "LB", "MIKE", "WILL", "SAM",
    "MLB", "LOLB", "ROLB",
    "EDGE", "DE", "LE", "RE", "DT", "NT",
)
STYLE_GATE_EXCLUDED_POSITIONS: tuple[str, ...] = (
    "C", "G", "T", "OG", "OT", "LG", "RG", "LT", "RT", "IOL", "OL",
    "K", "P", "LS", "PK", "SPECIALISTS",
)

#: Age >= this gets the slow facial-hair grey flecks fade outside age-up (§2.4).
FACIAL_GREY_AGE = 33

DEFAULT_CONFIG: dict[str, Any] = {
    "no_hair_change": False,
    "no_facial_hair_change": False,
    "no_jewelry": False,
    "lock_canonical_anchors": True,
    "age_up_age": AGE_UP_AGE,
    "p_hair_change": P_HAIR_CHANGE,
    "p_facial_hair": P_FACIAL_HAIR,
    "p_jewelry_reroll": P_JEWELRY_REROLL,
    "p_jewelry_jump": P_JEWELRY_JUMP,
    "p_jewelry_skip": P_JEWELRY_SKIP,
    "hair_min_seasons_between_changes": HAIR_MIN_SEASONS_BETWEEN_CHANGES,
    "facial_hair_min_seasons_between_changes": FACIAL_HAIR_MIN_SEASONS_BETWEEN_CHANGES,
    "jewelry_tier3_min_swagger": JEWELRY_TIER3_MIN_SWAGGER,
    "secondary_caps_enabled": True,
    "secondary_soft_cap_threshold": 0.40,
    "style_gate_enabled": True,
    "style_gate_positions": list(STYLE_GATE_POSITIONS),
    "style_gate_excluded_positions": list(STYLE_GATE_EXCLUDED_POSITIONS),
    "player_overrides": {},
    "canonical_jewelry": {},
    "eligible_statuses": list(ELIGIBLE_STATUSES),
    "min_overall": MIN_OVERALL,
    "opponent_schedule_filter": OPPONENT_SCHEDULE_FILTER,
    "user_team": None,
    "opponent_teams": None,
    "eligible_teams": None,
    "donor_dir": None,
    "route_policy": {kind: list(routes) for kind, routes in DEFAULT_ROUTE_POLICY.items()},
}

_BOOL_CONFIG_KEYS = (
    "no_hair_change", "no_facial_hair_change", "no_jewelry",
    "lock_canonical_anchors", "secondary_caps_enabled", "opponent_schedule_filter",
    "style_gate_enabled",
)
_PROB_CONFIG_KEYS = (
    "p_hair_change", "p_facial_hair", "p_jewelry_reroll",
    "p_jewelry_jump", "p_jewelry_skip", "secondary_soft_cap_threshold",
    "jewelry_tier3_min_swagger",
)
_INT_CONFIG_KEYS = (
    "hair_min_seasons_between_changes", "facial_hair_min_seasons_between_changes",
)



def _normalize_position_list(raw: Any, *, key: str) -> list[str]:
    if isinstance(raw, str):
        raw = [part for part in raw.split(",")]
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"normalize_config: {key} must be a list of positions")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"normalize_config: {key} entries must be non-empty strings")
        pos = item.strip().upper()
        if pos not in out:
            out.append(pos)
    return out


def _normalize_player_override_spec(raw: Any, *, where: str) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"normalize_config: player_overrides[{where}] must be a mapping")
    out: dict[str, Any] = {}
    unknown = set(raw) - {"seed", "hair", "facial_hair", "jewelry", "style"}
    if unknown:
        raise ValueError(f"normalize_config: player_overrides[{where}] has unknown key(s) "
                         f"{sorted(unknown)}")
    if "seed" in raw and raw["seed"] is not None:
        seed_raw = raw["seed"]
        if isinstance(seed_raw, bool):
            raise ValueError(f"normalize_config: player_overrides[{where}].seed must be an integer")
        try:
            seed_int = int(seed_raw)
            if float(seed_raw) != seed_int:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError(f"normalize_config: player_overrides[{where}].seed must be an integer") from None
        if seed_int < 0:
            raise ValueError(f"normalize_config: player_overrides[{where}].seed must be >= 0")
        out["seed"] = seed_int
    style_sources: list[Mapping[str, Any]] = []
    if "style" in raw and raw["style"] is not None:
        style_raw = raw["style"]
        if not isinstance(style_raw, Mapping):
            raise ValueError(f"normalize_config: player_overrides[{where}].style must be a mapping")
        style_sources.append(style_raw)
    direct = {k: raw[k] for k in ("hair", "facial_hair", "jewelry") if k in raw and raw[k] is not None}
    if direct:
        style_sources.append(direct)
    merged_style: dict[str, Any] = {}
    for source in style_sources:
        for key, value in source.items():
            if key in ("hair_texture", "hair_length", "hair_style", "hair_color"):
                if not isinstance(merged_style.get("hair"), dict):
                    merged_style["hair"] = {}
                merged_style["hair"][key] = value
            elif key in ("hair", "facial_hair", "jewelry"):
                if key == "hair" and isinstance(merged_style.get("hair"), dict) and isinstance(value, Mapping):
                    merged_style["hair"].update(value)
                else:
                    merged_style[key] = value
            else:
                raise ValueError(f"normalize_config: player_overrides[{where}] style has unknown key {key!r}")
    if "hair" in merged_style:
        hair_raw = merged_style["hair"]
        if not isinstance(hair_raw, Mapping):
            raise ValueError(f"normalize_config: player_overrides[{where}].hair must be a mapping")
        hair_out: dict[str, str] = {}
        for field, value in hair_raw.items():
            if field not in ("hair_texture", "hair_length", "hair_style", "hair_color"):
                raise ValueError(f"normalize_config: player_overrides[{where}].hair unknown field {field!r}")
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"normalize_config: player_overrides[{where}].hair.{field} must be a non-empty string")
            text = value.strip()
            if field == "hair_texture":
                text = text.lower()
                if text not in HAIR_TEXTURES:
                    raise ValueError(f"normalize_config: player_overrides[{where}].hair.hair_texture invalid")
            elif field == "hair_length":
                text = text.lower()
                if text not in HAIR_LENGTHS:
                    raise ValueError(f"normalize_config: player_overrides[{where}].hair.hair_length invalid")
            elif field == "hair_color":
                text = text.lower()
            hair_out[field] = text
        out["hair"] = hair_out
    if "facial_hair" in merged_style:
        facial_raw = merged_style["facial_hair"]
        if not isinstance(facial_raw, str) or not facial_raw.strip():
            raise ValueError(f"normalize_config: player_overrides[{where}].facial_hair must be a string")
        facial_key = " ".join(facial_raw.strip().lower().replace("_", " ").split())
        if facial_key not in FACIAL_RANK and facial_key not in _FACIAL_ALIASES:
            raise ValueError(
                f"normalize_config: player_overrides[{where}].facial_hair {facial_raw!r} "
                "is not in the facial-hair vocabulary")
        out["facial_hair"] = normalize_facial_hair(facial_raw)
    if "jewelry" in merged_style:
        jewelry_raw = merged_style["jewelry"]
        if isinstance(jewelry_raw, str):
            jewelry_raw = [jewelry_raw]
        if not isinstance(jewelry_raw, (list, tuple)):
            raise ValueError(f"normalize_config: player_overrides[{where}].jewelry must be a list of strings")
        jewelry_out: list[str] = []
        for item in jewelry_raw:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(
                    f"normalize_config: player_overrides[{where}].jewelry items must be non-empty strings")
            text = item.strip()
            low = text.lower()
            if any(token in low for token in JEWELRY_BRAND_TOKENS):
                raise ValueError(
                    f"normalize_config: player_overrides[{where}].jewelry item {text!r} "
                    "names a brand/logo")
            if text not in JEWELRY_ITEM_TIER:
                raise ValueError(
                    f"normalize_config: player_overrides[{where}].jewelry item {text!r} "
                    "is not in the jewelry vocabulary")
            if text not in jewelry_out:
                jewelry_out.append(text)
        out["jewelry"] = jewelry_out
    return out


def normalize_player_overrides(raw: Any) -> dict[str, dict[str, Any]]:
    """Validate per-player seed/style overrides keyed by player_key or pgid."""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValueError("normalize_config: player_overrides must be a mapping keyed by player_key or pgid")
    out: dict[str, dict[str, Any]] = {}
    for key, spec in raw.items():
        if isinstance(key, bool) or not isinstance(key, (str, int)):
            raise ValueError("normalize_config: player_overrides keys must be player_key or pgid")
        key_text = str(key).strip()
        if not key_text:
            raise ValueError("normalize_config: player_overrides keys must not be blank")
        out[key_text] = _normalize_player_override_spec(spec, where=key_text)
    return out


def normalize_config(config: Any = None) -> dict[str, Any]:
    """Merge ``config`` over :data:`DEFAULT_CONFIG` and validate.

    ``age_up_age`` must be an integer in 30..32 (values outside are refused with
    ``ValueError``). Probabilities must be in 0..1. Unknown keys are ignored so
    the config hash stays stable. The result is a fresh JSON-serialisable dict.
    """
    out = copy.deepcopy(DEFAULT_CONFIG)
    if config is None:
        return out
    if not isinstance(config, Mapping):
        raise ValueError("normalize_config: config must be a mapping")
    for key in _BOOL_CONFIG_KEYS:
        if key in config and config[key] is not None:
            if not isinstance(config[key], bool):
                raise ValueError(f"normalize_config: {key} must be a bool")
            out[key] = config[key]
    for key in _PROB_CONFIG_KEYS:
        if key in config and config[key] is not None:
            try:
                value = float(config[key])
            except (TypeError, ValueError):
                raise ValueError(f"normalize_config: {key} must be a number") from None
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"normalize_config: {key} must be in 0..1, got {value!r}")
            out[key] = value
    if "age_up_age" in config and config["age_up_age"] is not None:
        raw = config["age_up_age"]
        if isinstance(raw, bool):
            raise ValueError("normalize_config: age_up_age must be an integer 30-32")
        try:
            value = int(raw)
            if float(raw) != value:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("normalize_config: age_up_age must be an integer 30-32") from None
        if not AGE_UP_AGE_MIN <= value <= AGE_UP_AGE_MAX:
            raise ValueError(
                f"normalize_config: age_up_age must be {AGE_UP_AGE_MIN}-{AGE_UP_AGE_MAX}, got {value}")
        out["age_up_age"] = value
    if "canonical_jewelry" in config and config["canonical_jewelry"] is not None:
        raw = config["canonical_jewelry"]
        if not isinstance(raw, Mapping):
            raise ValueError("normalize_config: canonical_jewelry must be a mapping slug -> list")
        jewelry: dict[str, list[str]] = {}
        for slug, items in raw.items():
            if not isinstance(items, (list, tuple)):
                raise ValueError("normalize_config: canonical_jewelry values must be lists")
            jewelry[str(slug).strip().lower()] = [str(item) for item in items if str(item).strip()]
        out["canonical_jewelry"] = jewelry
    if "eligible_statuses" in config and config["eligible_statuses"] is not None:
        raw = config["eligible_statuses"]
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, (list, tuple)):
            raise ValueError("normalize_config: eligible_statuses must be a list of status names")
        statuses: list[str] = []
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("normalize_config: eligible_statuses entries must be non-empty strings")
            status = normalize_status(item)
            if status and status not in statuses:
                statuses.append(status)
        out["eligible_statuses"] = statuses
    if "min_overall" in config:
        raw = config["min_overall"]
        if raw is None:
            out["min_overall"] = None
        else:
            if isinstance(raw, bool):
                raise ValueError("normalize_config: min_overall must be a number or null")
            try:
                value = float(raw)
            except (TypeError, ValueError):
                raise ValueError("normalize_config: min_overall must be a number or null") from None
            if not 0.0 <= value <= 100.0:
                raise ValueError(f"normalize_config: min_overall must be 0-100, got {value!r}")
            out["min_overall"] = int(value) if value.is_integer() else value
    if "user_team" in config and config["user_team"] is not None:
        raw = config["user_team"]
        if isinstance(raw, bool) or not isinstance(raw, (str, int)):
            raise ValueError("normalize_config: user_team must be a team abbr, index or null")
        if isinstance(raw, int):
            if raw < 0:
                raise ValueError("normalize_config: user_team index must be zero or more")
            out["user_team"] = raw
        else:
            text = raw.strip()
            if not text:
                raise ValueError("normalize_config: user_team must not be blank")
            out["user_team"] = text.upper()
    for list_key in ("opponent_teams", "eligible_teams"):
        if list_key in config and config[list_key] is not None:
            raw = config[list_key]
            if isinstance(raw, str):
                raw = [part for part in raw.split(",")]
            if not isinstance(raw, (list, tuple)):
                raise ValueError(f"normalize_config: {list_key} must be a list of team abbrs")
            teams: list[str] = []
            for item in raw:
                if not isinstance(item, str) or not item.strip():
                    raise ValueError(f"normalize_config: {list_key} entries must be non-empty strings")
                abbr = item.strip().upper()
                if abbr not in teams:
                    teams.append(abbr)
            out[list_key] = teams
    for key in _INT_CONFIG_KEYS:
        if key in config and config[key] is not None:
            raw = config[key]
            if isinstance(raw, bool):
                raise ValueError(f"normalize_config: {key} must be a non-negative integer")
            try:
                value = int(raw)
                if float(raw) != value:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError(f"normalize_config: {key} must be a non-negative integer") from None
            if value < 1:
                raise ValueError(f"normalize_config: {key} must be >= 1, got {value}")
            out[key] = value
    for key in ("style_gate_positions", "style_gate_excluded_positions"):
        if key in config and config[key] is not None:
            out[key] = _normalize_position_list(config[key], key=key)
    if "player_overrides" in config and config["player_overrides"] is not None:
        out["player_overrides"] = normalize_player_overrides(config["player_overrides"])
    if "route_policy" in config and config["route_policy"] is not None:
        out["route_policy"] = normalize_route_policy(config["route_policy"])
    if "donor_dir" in config and config["donor_dir"] is not None:
        raw = config["donor_dir"]
        if not isinstance(raw, (str, Path)) or not str(raw).strip():
            raise ValueError("normalize_config: donor_dir must be a path string or null")
        out["donor_dir"] = str(raw)
    return out


def config_hash(config: Any = None) -> str:
    """SHA-256 hex digest of canonical JSON of the normalised config."""
    return sha256_canonical(normalize_config(config))


# --- per-pass route policy (Q-Comfy amendment) ---------------------------------------------------
def _normalize_route_list(routes: Any, *, where: str) -> list[str]:
    if isinstance(routes, str):
        raw = [part for part in routes.split(",")]
    elif isinstance(routes, (list, tuple)):
        raw = list(routes)
    else:
        raise ValueError(f"route_policy: {where} routes must be a list or comma string")
    names: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            continue
        name = item.strip().lower()
        if name in PAID_ROUTE_NAMES:
            raise ValueError(f"route_policy: paid/unsupported route {name!r} is refused in {where}")
        if name not in KNOWN_ROUTE_NAMES:
            raise ValueError(f"route_policy: unknown route {name!r} in {where}; allowed {list(KNOWN_ROUTE_NAMES)}")
        if name not in names:
            names.append(name)
    if not names:
        raise ValueError(f"route_policy: {where} must name at least one backend route")
    return names


def normalize_route_policy(policy: Any = None) -> dict[str, list[str]]:
    """Merge a per-pass route policy over :data:`DEFAULT_ROUTE_POLICY` and validate.

    Accepted keys: ``base``, every seasonal edit pass kind (``jersey``, ``hair``,
    ``facial_hair``, ``jewelry``, ``age_up``), and the group aliases ``edit`` /
    ``edits`` (all edit passes). Paid/unknown route names are refused before any
    call. The result maps every pass kind to a non-empty list of route names.
    """
    merged: dict[str, list[str]] = {
        kind: list(routes) for kind, routes in DEFAULT_ROUTE_POLICY.items()
    }
    if policy is None:
        return merged
    if not isinstance(policy, Mapping):
        raise ValueError("normalize_route_policy: route_policy must be a mapping")
    for raw_key, raw_routes in policy.items():
        key = str(raw_key).strip().lower().replace("-", "_")
        if key in ("edit", "edits", "seasonal_edit", "seasonal_edits", "default"):
            targets = list(EDIT_PASS_KINDS)
        elif key == "base":
            targets = ["base"]
        elif key in EDIT_PASS_KINDS:
            targets = [key]
        else:
            raise ValueError(f"normalize_route_policy: unknown pass kind {raw_key!r}")
        routes = _normalize_route_list(raw_routes, where=str(raw_key))
        if any(target in EDIT_PASS_KINDS for target in targets) and "codex" in routes:
            raise ValueError(
                f"route_policy: 'codex' is reserved for initial base headshot generation and "
                f"cannot be used for edit passes ({raw_key!r})")
        for target in targets:
            merged[target] = list(routes)
    return {kind: list(merged[kind]) for kind in (*BASE_PASS_KINDS, *EDIT_PASS_KINDS)}


def route_order_for(kind: Any, route_policy: Any = None) -> list[str]:
    """The configured route order for one pass kind (base -> codex/antigravity; edits -> comfyui/antigravity)."""
    policy = normalize_route_policy(route_policy)
    key = str(kind or "").strip().lower().replace("-", "_")
    if key in ("edit", "edits", "seasonal_edit", "seasonal_edits"):
        key = "hair"
    if key in policy:
        return list(policy[key])
    # Unknown non-base pass kinds default to the edit policy (never Sunburst quota).
    return list(policy["hair"])


# --- eligibility gate (Q-Pop amendment, JR M-5292 / M-5304) --------------------------------------
def _context_team_abbr(context: Mapping[str, Any]) -> str | None:
    raw = context.get("team")
    if isinstance(raw, Mapping):
        raw = raw.get("abbr") or raw.get("team_abbr") or raw.get("short_name")
    if raw is None:
        return None
    text = str(raw).strip()
    return text.upper() or None


def _evaluate_eligibility(context: Mapping[str, Any], cfg: Mapping[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    status_raw = context.get("status")
    status = normalize_status(status_raw)
    eligible_statuses = [normalize_status(item) for item in (cfg.get("eligible_statuses") or []) if item]
    if eligible_statuses:
        status_ok = status in eligible_statuses if status else False
        if status is None:
            reasons.append("status_missing")
        elif not status_ok:
            reasons.append("status_not_eligible")
    else:
        status_ok = True

    overall_raw = context.get("overall")
    overall: float | None = None
    if overall_raw is not None and not isinstance(overall_raw, bool):
        try:
            overall = float(overall_raw)
        except (TypeError, ValueError):
            overall = None
    min_overall = cfg.get("min_overall")
    if min_overall is None:
        overall_ok = True
    elif overall is None:
        overall_ok = False
        reasons.append("overall_missing")
    elif overall < float(min_overall):
        overall_ok = False
        reasons.append("overall_below_min")
    else:
        overall_ok = True

    team = _context_team_abbr(context)
    team_ok = True
    allowed_teams: list[str] | None = None
    team_filter_source = "disabled"
    resolved_user_team: str | None = None
    if not cfg.get("opponent_schedule_filter"):
        team_filter_source = "disabled"
        ctx_user = context.get("season_user_team")
        resolved_user_team = str(ctx_user).upper() if isinstance(ctx_user, str) and ctx_user.strip() else None
    elif cfg.get("eligible_teams") is not None:
        allowed_teams = sorted({str(item).upper() for item in cfg["eligible_teams"]})
        team_filter_source = "config_eligible_teams"
        team_ok = team in allowed_teams if team else False
    elif cfg.get("opponent_teams") is not None:
        cfg_user = cfg.get("user_team")
        user = str(cfg_user).upper() if isinstance(cfg_user, str) and cfg_user.strip() else (
            context.get("season_user_team") or None)
        resolved_user_team = str(user).upper() if user else None
        allowed = {str(item).upper() for item in cfg["opponent_teams"]}
        if resolved_user_team:
            allowed.add(resolved_user_team)
        allowed_teams = sorted(allowed)
        team_filter_source = "config_opponents"
        team_ok = team in allowed_teams if team else False
    else:
        cfg_user = cfg.get("user_team")
        cfg_label = str(cfg_user).upper() if isinstance(cfg_user, str) and cfg_user.strip() else None
        ctx_user = context.get("season_user_team")
        ctx_label = str(ctx_user).upper() if isinstance(ctx_user, str) and ctx_user.strip() else None
        schedule_available = bool(context.get("season_schedule_available"))
        if cfg_user is not None and not cfg_label:
            # An integer team index can only match when the context carries that index.
            if context.get("team_index") == cfg_user and team:
                cfg_label = team
        if cfg_label is None:
            resolved_user_team = ctx_label
        elif ctx_label is not None and cfg_label != ctx_label:
            resolved_user_team = cfg_label
        else:
            resolved_user_team = cfg_label
        if resolved_user_team is None:
            team_filter_source = "all_teams_fallback_no_user_team"
        elif ctx_label is not None and cfg_label is not None and cfg_label != ctx_label:
            team_filter_source = "all_teams_fallback_schedule_mismatch"
        elif schedule_available:
            opponents = {str(item).upper() for item in (context.get("season_opponents") or []) if str(item).strip()}
            allowed_teams = sorted(opponents | {resolved_user_team})
            team_filter_source = "user_schedule"
            team_ok = team in allowed_teams if team else False
        else:
            team_filter_source = "all_teams_fallback_no_schedule"
    if not team_ok:
        reasons.append("team_not_in_scope")

    return {
        "eligible": bool(status_ok and overall_ok and team_ok),
        "status": status,
        "status_ok": bool(status_ok),
        "eligible_statuses": eligible_statuses,
        "overall": int(overall) if overall is not None and overall.is_integer() else overall,
        "overall_ok": bool(overall_ok),
        "min_overall": min_overall,
        "team": team,
        "team_ok": bool(team_ok),
        "opponent_schedule_filter": bool(cfg.get("opponent_schedule_filter")),
        "user_team": resolved_user_team,
        "allowed_teams": allowed_teams,
        "team_filter_source": team_filter_source,
        "reasons": reasons,
    }


def evaluate_eligibility(context: Mapping[str, Any], config: Any = None) -> dict[str, Any]:
    """Pure eligibility-gate decision for one player context (Q-Pop amendment defaults).

    Defaults: ``eligible_statuses = ["Signed"]`` (FreeAgent/PracticeSquad/Draft are skipped),
    ``min_overall = 75``, and ``opponent_schedule_filter = False`` (Mu's web UI/static player
    pages are a headshot surface for all players; no opponent filter by default). The optional
    team/schedule filter can be enabled per config (user team + opponents when a user team and
    that season's schedule exist, else all-teams fallback).
    """
    if not isinstance(context, Mapping):
        raise ValueError("evaluate_eligibility: context must be a mapping")
    return _evaluate_eligibility(context, normalize_config(config))


# --- deterministic draws -------------------------------------------------------------------------
def player_seed(season: Any, player_key: str, config: Any = None) -> int:
    """The exact §2.4 player seed for a season, player key and config."""
    cfg = normalize_config(config)
    cfg_hash = sha256_canonical(cfg)
    text = f"portrait-season:{PLAN_VERSION}:{int(season)}:{player_key}:{cfg_hash}"
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big")


def _stream_digest(seed: int, stream: str, index: int = 0) -> bytes:
    return hashlib.sha256(f"{seed}:{stream}:{index}".encode("utf-8")).digest()


def draw_u01(seed: int, stream: str, index: int = 0) -> float:
    """A deterministic uniform float in [0, 1) from an independent named sub-stream."""
    return int.from_bytes(_stream_digest(seed, stream, index)[:8], "big") / float(1 << 64)


def draw_index(seed: int, stream: str, n: int, index: int = 0) -> int:
    if n <= 0:
        return 0
    return int.from_bytes(_stream_digest(seed, stream, index)[:8], "big") % n


def sub_seed(seed: int, stream: str) -> int:
    return int.from_bytes(_stream_digest(seed, stream, 0)[:8], "big")


def _weighted_choice(options: Sequence[Any], weights: Sequence[float], u: float) -> Any:
    total = float(sum(weights))
    if total <= 0:
        return options[0]
    target = max(0.0, min(1.0, u)) * total
    acc = 0.0
    for option, weight in zip(options, weights):
        acc += float(weight)
        if target < acc:
            return option
    return options[-1]


# --- vocabulary: hair ----------------------------------------------------------------------------
HAIR_TEXTURES = ("straight", "wavy", "curly", "coily")
HAIR_LENGTHS = ("bald", "buzz", "cropped", "short", "medium", "long")
HAIR_LENGTH_ORDER = HAIR_LENGTHS

#: Explicit texture-neutral style vocabulary (from headshots/likeness_hair.py and
#: headshots/likeness_pools.json), plus a few missing age/length fillers so every
#: texture can progress through every length bucket without changing texture.
_STYLE_LENGTH_RAW: dict[str, str] = {
    # straight
    "a buzz cut": "buzz",
    "closely cropped hair": "cropped",
    "a short crew cut": "short",
    "a military high-and-tight": "cropped",
    "an ivy league cut": "short",
    "a short side part": "short",
    "a short textured crop": "cropped",
    "short slicked-back hair": "short",
    "medium-length swept-back hair": "medium",
    "an undercut with a longer top swept to the side": "medium",
    "a flat top": "short",
    "messy short hair with a forward fringe": "short",
    "short spiky hair": "short",
    "a shaved bald head": "bald",
    "a low fade": "short",
    "a taper fade": "short",
    "a comb-over": "medium",
    "a man bun": "long",
    # wavy
    "short wavy hair": "short",
    "tapered sides with a wavy top": "short",
    "a low fade with a wavy top": "short",
    "a short wavy side part": "short",
    "medium-length wavy hair swept back": "medium",
    "messy medium-length waves": "medium",
    "slicked-back waves": "medium",
    "wavy hair pushed off the forehead": "medium",
    "shoulder-length wavy hair": "long",
    "a textured taper fade": "short",
    "a side part with loose waves": "short",
    "a wavy undercut": "medium",
    "a wavy mullet": "medium",
    "a wavy man bun": "long",
    # curly
    "short tight curls": "short",
    "a low fade with defined curls on top": "short",
    "a curly undercut": "short",
    "a medium-length curly top with faded sides": "medium",
    "a curly mop": "medium",
    "loose curls swept back": "medium",
    "a short curly crop": "short",
    "a closely cropped curly cut": "cropped",
    "a clean-shaved bald head": "bald",
    "a curly high-top fade": "medium",
    "a taper fade with curls": "short",
    "a curly side part": "short",
    "shoulder-length curls": "long",
    "curly twists": "medium",
    "a curly man bun": "long",
    # coily
    "a low fade with short curls": "short",
    "a short natural afro": "short",
    "a high-top fade": "medium",
    "a tapered afro": "short",
    "low-cut waves": "short",
    "short twists": "short",
    "faded sides with a twisted top": "short",
    "short locs": "short",
    "locs pulled back": "medium",
    "freeform locs": "medium",
    "cornrows": "short",
    "a skin fade with a sponge-twist top": "short",
    "starter locs": "short",
    "braids into a bun": "medium",
    # pool extras (locs / twists / braids / natural)
    "box braids to the shoulder": "long",
    "long box braids": "long",
    "knotless braids": "long",
    "cornrows into a high ponytail": "long",
    "flat twists into a bun": "medium",
    "jumbo box braids": "long",
    "waist-length box braids": "long",
    "knotless braids into a bun": "long",
    "tribal braids": "long",
    "stitch braids": "long",
    "lemonade braids": "long",
    "goddess braids": "long",
    "fulani braids": "long",
    "twists worn long": "long",
    "two-strand twists": "medium",
    "passion twists": "medium",
    "chunky twists": "medium",
    "twists pulled back into a low bun": "medium",
    "flat twists into a high ponytail": "long",
    "a twist-out": "medium",
    "a defined twist-out": "medium",
    "a twist-out with a middle part": "medium",
    "a twist-out puff": "medium",
    "a bantu knot-out": "medium",
    "shoulder-length locs": "long",
    "locs pulled back into a bun": "medium",
    "locs into a high bun": "medium",
    "a medium afro": "medium",
    # fillers (supplements so every texture has every length family-neutral)
    "closely cropped wavy hair": "cropped",
    "long wavy hair tucked behind the ears": "long",
    "long loose curls": "long",
    "a long natural afro": "long",
    "shoulder-length straight hair": "long",
    "a shoulder-length straight cut": "long",
    "a baseline cropped cut": "cropped",
}


def _norm_style(style: Any) -> str:
    text = " ".join(str(style or "").strip().lower().split())
    if text.startswith("a "):
        text = text[2:]
    elif text.startswith("an "):
        text = text[3:]
    return text.strip()


STYLE_LENGTH: dict[str, str] = {_norm_style(k): v for k, v in _STYLE_LENGTH_RAW.items()}

_GATE_BY_STYLE: dict[str, tuple[int, int]] = {
    _norm_style(k): (int(v[0]), int(v[1])) for k, v in likeness_hair.HAIR_AGE_GATE.items()
}

_EXTRA_STYLES_BY_TEXTURE: dict[str, list[str]] = {
    "straight": ["shoulder-length straight hair"],
    "wavy": ["closely cropped wavy hair", "long wavy hair tucked behind the ears"],
    "curly": ["a closely cropped curly cut", "long loose curls"],
    "coily": [
        "a medium afro", "a long natural afro",
        "shoulder-length locs", "locs pulled back into a bun", "starter locs", "freeform locs",
        "twists worn long", "two-strand twists", "passion twists", "chunky twists",
        "box braids to the shoulder", "long box braids", "knotless braids",
        "braids into a bun", "cornrows into a high ponytail",
    ],
}


def _build_styles_by_texture() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for texture in HAIR_TEXTURES:
        base = list(likeness_hair.HAIR_STYLES[texture]["man"])
        for extra in _EXTRA_STYLES_BY_TEXTURE.get(texture, []):
            if extra not in base:
                base.append(extra)
        out[texture] = base
    return out


STYLES_BY_TEXTURE: dict[str, list[str]] = _build_styles_by_texture()

FACIAL_STATES = ("clean", "stubble", "mustache", "goatee", "short_beard", "full_beard")
FACIAL_RANK = {"clean": 0, "stubble": 1, "mustache": 2, "goatee": 2, "short_beard": 3, "full_beard": 4}
_FACIAL_ALIASES = {
    "clean": "clean",
    "clean shaven": "clean",
    "clean-shaven": "clean",
    "none": "clean",
    "stubble": "stubble",
    "light stubble": "stubble",
    "mustache": "mustache",
    "moustache": "mustache",
    "goatee": "goatee",
    "chin goatee": "goatee",
    "short trimmed goatee": "goatee",
    "goatee and mustache": "goatee",
    "goatee and moustache": "goatee",
    "short beard": "short_beard",
    "short trimmed beard": "short_beard",
    "short_beard": "short_beard",
    "beard": "short_beard",
    "full beard": "full_beard",
    "full_beard": "full_beard",
}

#: Adjacent length transitions (max one step per season). buzz->bald is a shave,
#: bald->buzz is a regrow (one edge in each direction), so buzz->long is 3+ steps.
LENGTH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "bald": ("buzz",),
    "buzz": ("cropped", "bald"),
    "cropped": ("buzz", "short"),
    "short": ("cropped", "medium"),
    "medium": ("short", "long"),
    "long": ("medium",),
}
_SHAVE_TARGETS = {"buzz", "cropped", "bald"}


def normalize_facial_hair(value: Any) -> str:
    key = " ".join(str(value or "").strip().lower().replace("_", " ").split())
    if key in FACIAL_RANK:
        return key
    return _FACIAL_ALIASES.get(key, "clean")


def hair_texture_of(texture: Any) -> str:
    text = str(texture or "").strip().lower()
    return text if text in HAIR_TEXTURES else "straight"


def hair_length_of(style: Any, default: str | None = None) -> str | None:
    key = _norm_style(style)
    if key in STYLE_LENGTH:
        return STYLE_LENGTH[key]
    if "bald" in key:
        return "bald"
    if "buzz" in key:
        return "buzz"
    if "closely cropped" in key or "crop" in key:
        return "cropped"
    if "shoulder" in key or "waist" in key or "long" in key:
        return "long"
    if "medium" in key:
        return "medium"
    if "short" in key:
        return "short"
    return default


def style_family(style: Any) -> str | None:
    key = _norm_style(style)
    if "locs" in key or "lock" in key:
        return "locs"
    if "braid" in key or "cornrow" in key:
        return "braids"
    if "twist" in key:
        return "twists"
    return None


def style_allowed_at_age(style: Any, age: Any) -> bool:
    if age is None:
        return True
    gate = _GATE_BY_STYLE.get(_norm_style(style))
    if gate is None:
        return True
    return int(gate[0]) <= int(age) <= int(gate[1])


def _styles_for_age(texture: str, age: Any) -> list[str]:
    styles = STYLES_BY_TEXTURE.get(texture, STYLES_BY_TEXTURE["straight"])
    allowed = [style for style in styles if style_allowed_at_age(style, age)]
    return allowed or list(styles)


# --- vocabulary: jewelry (metal-neutral tiers; NO brand names/logos in data) --------------------
#: Brand/logo tokens refused in override jewelry data (audit-c5 M-5332 F-D).
JEWELRY_BRAND_TOKENS: tuple[str, ...] = (
    "nike", "adidas", "gucci", "louis vuitton", "rolex", "cartier", "patek",
    "tiffany", "chanel", "hermes", "versace", "dior", "puma", "jordan", "gatorade",
    "johnny dang", "johnny", "dang",
)
#: Tier = size/complexity/quality (§2.4). Silver and gold are the SAME tier; the
#: metal is picked by a free seeded draw at render time. Plain descriptions only.
JEWELRY_TIERS: dict[int, list[dict[str, Any]]] = {
    0: [],
    1: [
        {"id": "thin_chain", "tier": 1,
         "templates": {"silver": "thin silver chain", "gold": "thin gold chain"}},
        {"id": "black_wristband", "tier": 1, "templates": {"none": "black wristband"}},
        {"id": "white_wrist_tape", "tier": 1, "templates": {"none": "white wrist tape"}},
    ],
    2: [
        {"id": "small_pendant_chain", "tier": 2,
         "templates": {"silver": "silver chain with small pendant", "gold": "gold chain with small pendant"}},
        {"id": "team_color_wristband", "tier": 2, "templates": {"none": "team-color wristband"}},
        {"id": "arm_sleeve", "tier": 2, "templates": {"none": "arm sleeve"}},
        {"id": "medium_chain", "tier": 2,
         "templates": {"silver": "medium silver chain", "gold": "medium gold chain"}},
    ],
    3: [
        {"id": "thick_chain", "tier": 3,
         "templates": {"silver": "thick silver chain", "gold": "thick gold chain"}},
        {"id": "layered_chains", "tier": 3, "templates": {"mixed": "layered silver and gold chains"}},
        {"id": "medallion_pendant", "tier": 3,
         "templates": {"silver": "silver medallion pendant", "gold": "gold medallion pendant"}},
        {"id": "statement_pendant", "tier": 3,
         "templates": {"silver": "silver statement custom pendant piece",
                       "gold": "gold statement custom pendant piece"}},
    ],
}

JEWELRY_ITEM_TIER: dict[str, int] = {}
for _tier, _entries in JEWELRY_TIERS.items():
    for _entry in _entries:
        for _rendered in _entry["templates"].values():
            JEWELRY_ITEM_TIER[_rendered] = _tier


def jewelry_tier_of(item: Any) -> int:
    """The tier of one rendered jewelry item (0 for empty/unknown)."""
    text = str(item or "").strip()
    if not text:
        return 0
    if text in JEWELRY_ITEM_TIER:
        return JEWELRY_ITEM_TIER[text]
    low = text.lower()
    if any(token in low for token in ("layered", "medallion", "statement", "thick")):
        return 3
    if any(token in low for token in ("pendant", "sleeve", "medium", "team-color")):
        return 2
    return 1


def jewelry_tier_of_items(items: Sequence[Any]) -> int:
    return max((jewelry_tier_of(item) for item in items), default=0)


# --- canonical anchors ---------------------------------------------------------------------------
CANONICAL_ANCHORS: dict[str, dict[str, Any]] = {
    "crawford": {
        "slug": "crawford",
        "display_name": "George Crawford",
        "locked_hair": {
            "hair_texture": "wavy",
            "hair_length": "cropped",
            "hair_style": "close-cropped brushed waves with a squared edge-up",
            "hair_color": "black",
        },
        "facial_hair_anchor": {
            "min_age": 20,
            "from_min_age": "goatee",
            "under_min_age": "clean",
            "note": "Clean-shaven in Book One; neat chin goatee and faint mustache from his twenties.",
        },
        "base_age": 22,
        "base_label": "20s",
        "base_sheet": "docs/canonical_profiles/appearances/characters/crawford/previews/crawford_base_20s.webp",
        "aged_sheet": "docs/canonical_profiles/appearances/characters/crawford/previews/crawford_base_30s.webp",
        "aged_sheet_label": "30s",
        "aged_sheet_age": 30,
    },
    "davis": {
        "slug": "davis",
        "display_name": "Trey'mane Davis",
        "locked_hair": None,
        "facial_hair_anchor": None,
        "base_age": 22,
        "base_label": "20s",
        "base_sheet": "docs/canonical_profiles/appearances/characters/davis/previews/davis_base_20s.webp",
        "aged_sheet": "docs/canonical_profiles/appearances/characters/davis/previews/davis_base_30s.webp",
        "aged_sheet_label": "30s",
        "aged_sheet_age": 30,
    },
    "franklin": {
        "slug": "franklin",
        "display_name": "Ka'Von Franklin",
        "locked_hair": None,
        "facial_hair_anchor": None,
        "base_age": 22,
        "base_label": "20s",
        "base_sheet": "docs/canonical_profiles/appearances/characters/franklin/previews/franklin_base_20s.webp",
        "aged_sheet": "docs/canonical_profiles/appearances/characters/franklin/previews/franklin_base_30s.webp",
        "aged_sheet_label": "30s",
        "aged_sheet_age": 30,
    },
    "whitfield": {
        "slug": "whitfield",
        "display_name": "Marcus Whitfield",
        "locked_hair": None,
        "facial_hair_anchor": None,
        "base_age": 22,
        "base_label": "20s",
        "base_sheet": None,
        "aged_sheet": None,
        "aged_sheet_label": "30s",
        "aged_sheet_age": 30,
    },
}


def canonical_anchor(context: Mapping[str, Any]) -> dict[str, Any] | None:
    """The canonical anchor record for a context, or None for non-canonical players."""
    slug = context.get("canonical_slug")
    if not isinstance(slug, str) or slug.lower() not in CANONICAL_ANCHORS:
        return None
    return CANONICAL_ANCHORS[slug.lower()]


def canonical_facial_target(anchor: Mapping[str, Any], age: Any) -> str | None:
    spec = anchor.get("facial_hair_anchor")
    if not isinstance(spec, Mapping):
        return None
    if age is None:
        return None
    return spec["from_min_age"] if int(age) >= int(spec["min_age"]) else spec["under_min_age"]


# --- appearance state ----------------------------------------------------------------------------
STATE_KEYS = ("hair_texture", "hair_length", "hair_style", "hair_color", "facial_hair",
              "jewelry", "age", "hairline", "age_up_done", "hair_grey", "facial_hair_grey",
              "base_age", "hair_last_change_season", "facial_hair_last_change_season")


def _clean_jewelry(items: Any) -> list[str]:
    if items is None:
        return []
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, (list, tuple)):
        return []
    out: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def normalize_state(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise an appearance state dict (missing fields get safe defaults)."""
    hair_style = str(raw.get("hair_style") or "").strip()
    hair_length_raw = str(raw.get("hair_length") or "").strip().lower()
    if hair_length_raw not in HAIR_LENGTHS:
        hair_length_raw = hair_length_of(hair_style, default="short") or "short"
    age_raw = raw.get("age")
    age: int | None = None
    if age_raw is not None and not isinstance(age_raw, bool):
        try:
            age = int(age_raw)
        except (TypeError, ValueError):
            age = None
    hairline = str(raw.get("hairline") or "normal").strip().lower()
    if hairline not in ("normal", "receding"):
        hairline = "receding" if "receding" in hairline else "normal"
    base_age_raw = raw.get("base_age")
    base_age: int | None = None
    if base_age_raw is not None and not isinstance(base_age_raw, bool):
        try:
            base_age = int(base_age_raw)
        except (TypeError, ValueError):
            base_age = None
    last_change: dict[str, int | None] = {}
    for field in ("hair_last_change_season", "facial_hair_last_change_season"):
        change_raw = raw.get(field)
        value: int | None = None
        if change_raw is not None and not isinstance(change_raw, bool):
            try:
                value = int(change_raw)
            except (TypeError, ValueError):
                value = None
        last_change[field] = value
    return {
        "hair_texture": hair_texture_of(raw.get("hair_texture")),
        "hair_length": hair_length_raw,
        "hair_style": hair_style,
        "hair_color": str(raw.get("hair_color") or "black").strip().lower(),
        "facial_hair": normalize_facial_hair(raw.get("facial_hair")),
        "jewelry": _clean_jewelry(raw.get("jewelry")),
        "age": age,
        "hairline": hairline,
        "age_up_done": bool(raw.get("age_up_done", False)),
        "hair_grey": bool(raw.get("hair_grey", False)),
        "facial_hair_grey": bool(raw.get("facial_hair_grey", False)),
        "base_age": base_age,
        "hair_last_change_season": last_change["hair_last_change_season"],
        "facial_hair_last_change_season": last_change["facial_hair_last_change_season"],
    }


def state_from_prior(prior_state: Any, config: Any = None) -> dict[str, Any] | None:
    """Adopt ``appearance_state_v1`` or a prior approved season's appearance.

    Returns a normalised state dict with ``state_source`` set to
    ``"appearance_state_v1"`` or ``"prior_season"``, or None when nothing usable
    is present. Accepts a bare state dict, a base manifest with
    ``appearance_state_v1``, or a season manifest with ``appearance_after``.
    """
    if not isinstance(prior_state, Mapping) or not prior_state:
        return None
    source = None
    raw: Any = None
    if isinstance(prior_state.get("appearance_state_v1"), Mapping):
        raw = prior_state["appearance_state_v1"]
        source = "appearance_state_v1"
    elif isinstance(prior_state.get("appearance_after"), Mapping):
        raw = prior_state["appearance_after"]
        source = "prior_season"
    elif isinstance(prior_state.get("appearance_before"), Mapping):
        raw = prior_state["appearance_before"]
        source = "prior_season"
    elif isinstance(prior_state.get("state"), Mapping) and any(
            key in prior_state["state"] for key in ("hair_texture", "hair_style", "facial_hair")):
        raw = prior_state["state"]
        source = "appearance_state_v1"
    elif any(key in prior_state for key in ("hair_texture", "hair_style", "facial_hair", "jewelry")):
        raw = prior_state
        source = "appearance_state_v1"
    if not isinstance(raw, Mapping):
        return None
    state = normalize_state(raw)
    if "age" not in raw or raw.get("age") is None:
        for fallback_key in ("age",):
            if prior_state.get(fallback_key) is not None:
                try:
                    state["age"] = int(prior_state[fallback_key])
                except (TypeError, ValueError):
                    pass
    if prior_state.get("age_up_done") is True:
        state["age_up_done"] = True
    if prior_state.get("aged_variant") is True or raw.get("aged_variant") is True:
        state["age_up_done"] = True
    plan = prior_state.get("plan")
    if isinstance(plan, Mapping) and isinstance(plan.get("age_up"), Mapping):
        if plan["age_up"].get("action") in ("full", "canonical_sheet"):
            state["age_up_done"] = True
    if prior_state.get("base_age") is not None and state.get("base_age") is None:
        try:
            state["base_age"] = int(prior_state["base_age"])
        except (TypeError, ValueError):
            pass
    state["state_source"] = source
    return state


def _tone_index(metadata: Mapping[str, Any]) -> int | None:
    raw = metadata.get("skin_tone") if metadata else None
    if raw is None:
        raw = metadata.get("tone") if metadata else None
    if raw is None:
        return None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        n = int(raw)
        if 1 <= n <= 7:
            return {1: 0, 2: 1, 3: 2, 4: 3, 5: 3, 6: 4, 7: 4}[n]
        if 0 <= n <= 4:
            return n
        return None
    text = str(raw).strip().lower()
    tones = ["light", "light-olive", "medium tan", "medium-deep brown", "deep brown"]
    if text in tones:
        return tones.index(text)
    if text.isdigit() and 1 <= int(text) <= 7:
        return {1: 0, 2: 1, 3: 2, 4: 3, 5: 3, 6: 4, 7: 4}[int(text)]
    return None


_TONE_WEIGHTS = [
    [55, 30, 13, 2],
    [45, 30, 22, 3],
    [30, 25, 30, 15],
    [8, 12, 25, 55],
    [3, 5, 12, 80],
]
_HAIR_COLORS = ["black", "dark brown", "medium brown", "light brown",
                "dirty blond", "blond", "auburn"]
_COLOR_WEIGHTS = [
    [6, 28, 28, 12, 13, 8, 5],
    [20, 40, 25, 8, 4, 1, 2],
    [40, 40, 15, 3, 1, 0, 1],
    [75, 22, 3, 0, 0, 0, 0],
    [92, 8, 0, 0, 0, 0, 0],
]
_FACIAL_DRAW_TABLE = {
    "youth": (("clean", 70), ("stubble", 25), ("short_beard", 5)),
    "young": (("clean", 45), ("stubble", 20), ("short_beard", 25), ("full_beard", 10)),
    "prime": (("clean", 35), ("stubble", 20), ("short_beard", 30), ("full_beard", 15)),
    "veteran": (("clean", 25), ("stubble", 15), ("short_beard", 35), ("full_beard", 25)),
}


def _inferred_state(context: Mapping[str, Any], seed: int, cfg: Mapping[str, Any]) -> dict[str, Any]:
    age = context.get("age")
    age_int = int(age) if isinstance(age, (int, float)) and not isinstance(age, bool) else None
    metadata = context.get("base_metadata") if isinstance(context.get("base_metadata"), Mapping) else {}
    tone = _tone_index(metadata)

    texture_raw = metadata.get("hair_texture")
    if texture_raw in HAIR_TEXTURES:
        texture = texture_raw
    else:
        weights = _TONE_WEIGHTS[tone] if tone is not None else [35, 25, 22, 18]
        texture = _weighted_choice(HAIR_TEXTURES, weights, draw_u01(seed, "infer_texture", 0))

    style = metadata.get("hair_style") if isinstance(metadata.get("hair_style"), str) else None
    if not style:
        candidates = _styles_for_age(texture, age_int)
        # Under 22 no hereditary balding is forced (still deterministic over age-appropriate styles).
        if age_int is not None and age_int < 22:
            non_bald = [s for s in candidates if hair_length_of(s, default="short") != "bald"]
            if non_bald:
                candidates = non_bald
        style = candidates[draw_index(seed, "infer_style", len(candidates), 0)]

    length_raw = metadata.get("hair_length")
    if length_raw in HAIR_LENGTHS:
        length = length_raw
    else:
        length = hair_length_of(style, default="short") or "short"

    color = metadata.get("hair_color")
    if not isinstance(color, str) or not color.strip():
        weights = _COLOR_WEIGHTS[tone] if tone is not None else [55, 30, 10, 3, 1, 0.5, 0.5]
        color = _weighted_choice(_HAIR_COLORS, weights, draw_u01(seed, "infer_color", 0))
    color = str(color).strip().lower()

    meta_facial = metadata.get("facial_hair")
    if meta_facial:
        facial = normalize_facial_hair(meta_facial)
        if age_int is not None and age_int < 18:
            facial = "clean"
    elif age_int is not None and age_int < 18:
        facial = "clean"
    else:
        if age_int is None:
            bucket = "young"
        elif age_int < 21:
            bucket = "youth"
        elif age_int < 30:
            bucket = "young"
        elif age_int < 40:
            bucket = "prime"
        else:
            bucket = "veteran"
        table = _FACIAL_DRAW_TABLE[bucket]
        picked = _weighted_choice([x[0] for x in table], [x[1] for x in table],
                                  draw_u01(seed, "infer_facial", 0))
        facial = normalize_facial_hair(picked)

    base_age = context.get("base_age")
    try:
        base_age = int(base_age) if base_age is not None else None
    except (TypeError, ValueError):
        base_age = None

    return {
        "hair_texture": texture,
        "hair_length": length,
        "hair_style": style,
        "hair_color": color,
        "facial_hair": facial,
        "jewelry": [],
        "age": age_int,
        "hairline": "normal",
        "age_up_done": False,
        "hair_grey": False,
        "facial_hair_grey": False,
        "base_age": base_age,
    }


def initial_state(context: Mapping[str, Any], prior_state: Any = None,
                  config: Any = None) -> dict[str, Any]:
    """Resolve the season's appearance_before.

    Adopts a prior ``appearance_state_v1`` / prior approved season's
    ``appearance_after`` when present; otherwise deterministically infers from
    base metadata and the likeness hair vocabulary. The returned dict carries
    the extra ``state_source`` key (``appearance_state_v1``, ``prior_season``
    or ``inferred_from_base``).
    """
    cfg = normalize_config(config)
    resolved = state_from_prior(prior_state, cfg)
    if resolved is not None:
        if resolved.get("age") is None and context.get("age") is not None:
            resolved["age"] = int(context["age"])
        return resolved

    seed = player_seed(context.get("season"), str(context.get("player_key") or ""), cfg)
    state = _inferred_state(context, seed, cfg)
    anchor = canonical_anchor(context)
    if anchor is not None and cfg["lock_canonical_anchors"]:
        locked = anchor.get("locked_hair")
        if isinstance(locked, Mapping):
            for key in ("hair_texture", "hair_length", "hair_style", "hair_color"):
                if locked.get(key) is not None:
                    state[key] = locked[key]
        target = canonical_facial_target(anchor, state.get("age"))
        if target is not None:
            state["facial_hair"] = target
    if anchor is not None and state.get("base_age") is None and anchor.get("base_age") is not None:
        state["base_age"] = int(anchor["base_age"])
    state["state_source"] = "inferred_from_base"
    return state


def _appearance_out(state: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "hair_texture": state["hair_texture"],
        "hair_length": state["hair_length"],
        "hair_style": state["hair_style"],
        "hair_color": state["hair_color"],
        "facial_hair": state["facial_hair"],
        "jewelry": list(state.get("jewelry") or []),
        "age": state.get("age"),
        "hairline": state.get("hairline") or "normal",
        "age_up_done": bool(state.get("age_up_done", False)),
    }
    if state.get("hair_grey"):
        out["hair_grey"] = True
    if state.get("facial_hair_grey"):
        out["facial_hair_grey"] = True
    if state.get("hair_last_change_season") is not None:
        out["hair_last_change_season"] = int(state["hair_last_change_season"])
    if state.get("facial_hair_last_change_season") is not None:
        out["facial_hair_last_change_season"] = int(state["facial_hair_last_change_season"])
    return out


# --- previous-season metadata for jersey and base age -------------------------------------------
def _prior_jersey(prior_state: Any) -> tuple[str | None, int | None]:
    if not isinstance(prior_state, Mapping):
        return None, None
    candidates = [prior_state]
    for nested_key in ("appearance_state_v1", "appearance_after", "state"):
        nested = prior_state.get(nested_key)
        if isinstance(nested, Mapping):
            candidates.append(nested)
    team: str | None = None
    number: int | None = None
    for candidate in candidates:
        raw_team = candidate.get("team")
        if isinstance(raw_team, Mapping) and team is None:
            abbr = raw_team.get("abbr") or raw_team.get("team_abbr")
            if abbr:
                team = str(abbr).strip().upper()
            if number is None:
                num = raw_team.get("jersey_number", raw_team.get("number"))
                if num is not None:
                    try:
                        number = int(num)
                    except (TypeError, ValueError):
                        pass
        elif isinstance(raw_team, str) and raw_team.strip() and team is None:
            team = raw_team.strip().upper()
        if team is None:
            abbr = candidate.get("team_abbr") or candidate.get("from_team")
            if isinstance(abbr, str) and abbr.strip():
                team = abbr.strip().upper()
        if number is None:
            for key in ("jersey_number", "number"):
                num = candidate.get(key)
                if num is not None:
                    try:
                        number = int(num)
                        break
                    except (TypeError, ValueError):
                        pass
    return team, number


def _prior_base_age(prior_state: Any, state: Mapping[str, Any]) -> int | None:
    if state.get("base_age") is not None:
        return int(state["base_age"])
    if isinstance(prior_state, Mapping) and prior_state.get("base_age") is not None:
        try:
            return int(prior_state["base_age"])
        except (TypeError, ValueError):
            pass
    return None


# --- style-position gate and per-player overrides (JR late tuning M-5319) ------------------------
def _style_gate_check(context: Mapping[str, Any], cfg: Mapping[str, Any]) -> tuple[bool, str]:
    """Whether hair / facial_hair / jewelry style edits are allowed for this player's position."""
    if not cfg.get("style_gate_enabled", True):
        return True, "disabled"
    raw_position = context.get("position")
    position = str(raw_position).strip().upper() if isinstance(raw_position, str) else ""
    if not position:
        return False, "position_missing"
    raw_group = context.get("position_group")
    if isinstance(raw_group, str) and raw_group.strip():
        group = raw_group.strip().upper()
    else:
        from headshots.portraits.season_context import POSITION_GROUP_MAP
        group = POSITION_GROUP_MAP.get(position)
    candidates = {position}
    if group:
        candidates.add(str(group).upper())
    excluded = {str(item).upper() for item in (cfg.get("style_gate_excluded_positions") or [])}
    if candidates & excluded:
        return False, "position_excluded"
    allowed = {str(item).upper() for item in (cfg.get("style_gate_positions") or [])}
    if allowed and not (candidates & allowed):
        return False, "position_not_skill"
    return True, "allowed"


def _player_override_for(context: Mapping[str, Any], cfg: Mapping[str, Any]) -> dict[str, Any] | None:
    overrides = cfg.get("player_overrides") or {}
    if not isinstance(overrides, Mapping) or not overrides:
        return None
    candidates: list[str] = []
    key = context.get("player_key")
    if key is not None and str(key).strip():
        candidates.append(str(key).strip())
    pgid = context.get("pgid")
    if pgid is not None and not isinstance(pgid, bool) and str(pgid).strip():
        candidates.append(str(pgid).strip())
    for candidate in candidates:
        spec = overrides.get(candidate)
        if isinstance(spec, Mapping):
            return spec
    return None


# --- hair pass -----------------------------------------------------------------------------------
def _style_change_candidates(texture: str, length: str, family: str | None,
                             age: Any, current_style: str) -> list[str]:
    out: list[str] = []
    styles = STYLES_BY_TEXTURE.get(texture, STYLES_BY_TEXTURE["straight"])
    for style in styles:
        if _norm_style(style) == _norm_style(current_style):
            continue
        if hair_length_of(style, default=length) != length:
            continue
        if not style_allowed_at_age(style, age):
            continue
        fam = style_family(style)
        if family is not None:
            if fam != family:
                continue
        else:
            if fam is not None:
                continue
        out.append(style)
    return out


def _length_step_options(texture: str, length: str, family: str | None,
                         age: Any, current_style: str) -> list[tuple[str, str, str]]:
    """Allowed one-step transitions: list of (new_length, style, rule)."""
    options: list[tuple[str, str, str]] = []
    for target in LENGTH_TRANSITIONS.get(length, ()):
        if family is not None and target not in _SHAVE_TARGETS:
            # family lock: only within the same family at the new length
            same = [style for style in STYLES_BY_TEXTURE.get(texture, [])
                    if hair_length_of(style, default=target) == target
                    and style_family(style) == family
                    and style_allowed_at_age(style, age)]
            if not same:
                continue
            rule = "HAIR_LENGTH_STEP"
            for style in same:
                options.append((target, style, rule))
            continue
        candidates = [style for style in STYLES_BY_TEXTURE.get(texture, [])
                      if hair_length_of(style, default=target) == target
                      and style_family(style) is None
                      and style_allowed_at_age(style, age)]
        if not candidates:
            continue
        if length == "bald" and target == "buzz":
            rule = "HAIR_REGROW"
        elif target in _SHAVE_TARGETS and (length in ("buzz", "cropped") and target == "bald"
                                           or family is not None or length == "buzz" and target == "cropped"):
            rule = "HAIR_SHAVE" if (target == "bald" or family is not None) else "HAIR_LENGTH_STEP"
        else:
            rule = "HAIR_LENGTH_STEP"
        for style in candidates:
            options.append((target, style, rule))
    return options


def _plan_hair(context: Mapping[str, Any], before: Mapping[str, Any], seed: int,
               cfg: Mapping[str, Any], *, canonical: Mapping[str, Any] | None,
               age_up_fires: bool, season: int,
               override: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any], bool, str]:
    """Return (after_hair_fields, plan_hair, fired, reason_token)."""
    from_fields = {key: before[key] for key in ("hair_texture", "hair_length", "hair_style", "hair_color")}
    age = before.get("age")
    texture = before["hair_texture"]
    length = before["hair_length"]
    style = before["hair_style"]
    family = style_family(style)

    if override and isinstance(override.get("hair"), Mapping):
        target_fields = dict(from_fields)
        for field in ("hair_texture", "hair_length", "hair_style", "hair_color"):
            value = override["hair"].get(field)
            if value:
                target_fields[field] = value
        if "hair_length" not in override["hair"] and override["hair"].get("hair_style"):
            derived = hair_length_of(target_fields["hair_style"], default=target_fields["hair_length"])
            if derived:
                target_fields["hair_length"] = derived
        fired = target_fields != from_fields
        plan = {"action": "override" if fired else "keep", "rule": "PLAYER_OVERRIDE",
                "reason": "explicit_player_override", "from": from_fields, "to": target_fields}
        return target_fields, plan, fired, ("hair_override" if fired else "hair_override_hold")

    if canonical is not None and cfg["lock_canonical_anchors"] and isinstance(canonical.get("locked_hair"), Mapping):
        locked = canonical["locked_hair"]
        to_fields = {
            "hair_texture": locked.get("hair_texture") or texture,
            "hair_length": locked.get("hair_length") or length,
            "hair_style": locked.get("hair_style") or style,
            "hair_color": locked.get("hair_color") or before["hair_color"],
        }
        fired = to_fields != from_fields
        reason = "canonical_age_sheet_stage" if age_up_fires else "canonical_hair_anchor"
        plan = {"action": "keep", "rule": "CANONICAL_ANCHOR", "reason": reason,
                "from": from_fields, "to": to_fields}
        return to_fields, plan, fired, "canonical_anchor"

    style_allowed, style_reason = _style_gate_check(context, cfg)
    if not style_allowed:
        plan = {"action": "keep", "rule": "POSITION_STYLE_GATE", "reason": style_reason,
                "from": from_fields, "to": from_fields}
        return dict(from_fields), plan, False, "position_style_gate"

    if cfg["no_hair_change"]:
        plan = {"action": "keep", "rule": "HOLD", "reason": "hair_change_disabled",
                "from": from_fields, "to": from_fields}
        return dict(from_fields), plan, False, "hair_change_disabled"

    last_change = before.get("hair_last_change_season")
    min_gap = int(cfg["hair_min_seasons_between_changes"])
    if last_change is not None and (int(season) - int(last_change)) < min_gap:
        plan = {"action": "keep", "rule": "HAIR_COOLDOWN_HOLD", "reason": "cooldown",
                "from": from_fields, "to": from_fields,
                "last_change_season": int(last_change),
                "min_seasons_between_changes": min_gap}
        return dict(from_fields), plan, False, "hair_cooldown_hold"

    u = draw_u01(seed, "hair", 0)
    p = float(cfg["p_hair_change"])
    if u >= p:
        plan = {"action": "keep", "rule": "HOLD", "reason": "probability_gate_hold",
                "from": from_fields, "to": from_fields}
        return dict(from_fields), plan, False, "hair_hold"

    style_options = _style_change_candidates(texture, length, family, age, style)
    length_options = _length_step_options(texture, length, family, age, style)
    if not style_options and not length_options:
        plan = {"action": "keep", "rule": "HOLD", "reason": "no_eligible_transition",
                "from": from_fields, "to": from_fields}
        return dict(from_fields), plan, False, "hair_no_transition"

    kind_u = draw_u01(seed, "hair", 1)
    do_length = bool(length_options) and (not style_options or kind_u < 0.5)
    if do_length:
        option_u = draw_u01(seed, "hair", 2)
        target_length, new_style, rule = length_options[min(
            len(length_options) - 1, int(option_u * len(length_options)))]
        to_fields = {
            "hair_texture": texture,
            "hair_length": target_length,
            "hair_style": new_style,
            "hair_color": before["hair_color"],
        }
        if rule == "HAIR_REGROW":
            action = "regrow"
        elif rule == "HAIR_SHAVE" or (target_length in _SHAVE_TARGETS and family is not None):
            action = "shave"
            rule = "HAIR_SHAVE"
        else:
            action = "length_step"
        plan = {"action": action, "rule": rule, "reason": "probability_gate_hit",
                "from": from_fields, "to": to_fields}
        return to_fields, plan, True, "hair_changed"

    option_u = draw_u01(seed, "hair", 2)
    new_style = style_options[min(len(style_options) - 1, int(option_u * len(style_options)))]
    to_fields = {
        "hair_texture": texture,
        "hair_length": length,
        "hair_style": new_style,
        "hair_color": before["hair_color"],
    }
    plan = {"action": "style_change", "rule": "HAIR_STYLE_CHANGE", "reason": "probability_gate_hit",
            "from": from_fields, "to": to_fields}
    return to_fields, plan, True, "hair_changed"


# --- facial-hair pass ----------------------------------------------------------------------------
def _facial_up(state: str, seed: int) -> str | None:
    if state == "clean":
        return "stubble"
    if state == "stubble":
        choices = ["mustache", "goatee"]
        return choices[draw_index(seed, "facial_choice", len(choices), 0)]
    if state in ("mustache", "goatee"):
        return "short_beard"
    if state == "short_beard":
        return "full_beard"
    return None


def _facial_down(state: str, seed: int) -> str | None:
    if state == "full_beard":
        return "short_beard"
    if state == "short_beard":
        choices = ["mustache", "goatee"]
        return choices[draw_index(seed, "facial_choice", len(choices), 1)]
    if state in ("mustache", "goatee"):
        return "stubble"
    if state == "stubble":
        return "clean"
    return None


def _plan_facial(context: Mapping[str, Any], before: Mapping[str, Any], seed: int,
                 cfg: Mapping[str, Any], *, canonical: Mapping[str, Any] | None,
                 age_up_fires: bool, season: int,
                 override: Mapping[str, Any] | None = None) -> tuple[str, bool, dict[str, Any], dict[str, Any], str]:
    """Return (after_facial_state, grey_flag, plan_facial, effects, reason_token)."""
    current = before["facial_hair"]
    age = before.get("age")
    current_grey = bool(before.get("facial_hair_grey", False))
    effects: dict[str, Any] = {}
    state_after = current
    grey_after = current_grey
    fired = False

    if override and override.get("facial_hair") is not None:
        target = normalize_facial_hair(override["facial_hair"])
        fired = target != current
        plan = {"action": "override" if fired else "keep", "rule": "PLAYER_OVERRIDE",
                "reason": "explicit_player_override", "from": current, "to": target}
        return target, grey_after, plan, effects, ("facial_changed" if fired else "facial_hold")

    if canonical is not None and cfg["lock_canonical_anchors"]:
        target = canonical_facial_target(canonical, age)
        if target is not None:
            state_after = target
            fired = state_after != current
            plan = {"action": "keep", "rule": "CANONICAL_ANCHOR",
                    "reason": "canonical_age_sheet_stage" if age_up_fires else "canonical_facial_anchor",
                    "from": current, "to": state_after}
            return state_after, grey_after, plan, effects, (
                "facial_changed" if fired else "facial_hold")

    if age is not None and int(age) < 18:
        if current != "clean":
            plan = {"action": "step_down", "rule": "FACIAL_AGE_GATE", "reason": "under_18",
                    "from": current, "to": "clean"}
            return "clean", grey_after, plan, effects, "facial_changed"
        plan = {"action": "keep", "rule": "HOLD", "reason": "under_18_clean",
                "from": current, "to": current}
        return current, grey_after, plan, effects, "facial_hold"

    style_allowed, style_reason = _style_gate_check(context, cfg)
    if not style_allowed:
        plan = {"action": "keep", "rule": "POSITION_STYLE_GATE", "reason": style_reason,
                "from": current, "to": current}
        return current, grey_after, plan, effects, "position_style_gate"

    if cfg["no_facial_hair_change"]:
        plan = {"action": "keep", "rule": "HOLD", "reason": "facial_hair_change_disabled",
                "from": current, "to": current}
        return current, grey_after, plan, effects, "facial_hair_change_disabled"

    last_change = before.get("facial_hair_last_change_season")
    min_gap = int(cfg["facial_hair_min_seasons_between_changes"])
    if last_change is not None and (int(season) - int(last_change)) < min_gap:
        plan = {"action": "keep", "rule": "FACIAL_COOLDOWN_HOLD", "reason": "cooldown",
                "from": current, "to": current,
                "last_change_season": int(last_change),
                "min_seasons_between_changes": min_gap}
        return current, grey_after, plan, effects, "facial_cooldown_hold"

    u = draw_u01(seed, "facial_hair", 0)
    p = float(cfg["p_facial_hair"])
    action = "keep"
    rule = "HOLD"
    reason = "probability_gate_hold"
    if u < p:
        up = _facial_up(current, seed)
        down = _facial_down(current, seed)
        if up is not None and down is not None:
            direction_u = draw_u01(seed, "facial_hair", 1)
            if direction_u < 0.5:
                state_after, action = up, "step_up"
            else:
                state_after, action = down, "step_down"
        elif up is not None:
            state_after, action = up, "step_up"
        elif down is not None:
            state_after, action = down, "step_down"
        if action != "keep":
            rule = "FACIAL_STEP"
            reason = "probability_gate_hit"
            fired = True

    if not fired and age is not None and int(age) >= FACIAL_GREY_AGE and not grey_after \
            and state_after in ("mustache", "goatee", "short_beard", "full_beard"):
        if draw_u01(seed, "facial_grey", 0) < 0.15:
            grey_after = True
            effects["facial_hair_grey"] = True
            action = "grey"
            rule = "FACIAL_GREY_AGE"
            reason = "age_33_plus_grey_flecks"
            fired = True

    plan = {"action": action, "rule": rule, "reason": reason, "from": current, "to": state_after}
    if grey_after != current_grey:
        plan["grey"] = True
    token = "facial_changed" if fired else "facial_hold"
    return state_after, grey_after, plan, effects, token


# --- jewelry -------------------------------------------------------------------------------------
POSITION_CATEGORY: dict[str, str] = {
    "QB": "showoff", "WR": "showoff", "RB": "showoff", "CB": "showoff",
    "TE": "modest", "EDGE": "modest", "LB": "modest", "S": "modest",
    "OT": "conservative", "IOL": "conservative", "DT": "conservative",
    "SPECIALISTS": "conservative", "K": "conservative", "P": "conservative",
    "LS": "conservative",
}
SECONDARY_POSITION_WEIGHT = {"showoff": 1.0, "modest": 0.85, "conservative": 0.65}


def _context_swagger(context: Mapping[str, Any]) -> tuple[float, str]:
    personality = context.get("personality")
    if isinstance(personality, Mapping):
        if personality.get("source") == "neutral_missing":
            return NEUTRAL_SWAGGER, "neutral_missing"
        normalized = normalize_personality(personality)
        if normalized["source"] == "persona":
            return normalized["swagger"], "persona"
        raw = personality.get("swagger")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return round(max(0.0, min(1.0, float(raw))), 6), "persona"
    return NEUTRAL_SWAGGER, "neutral_missing"


def _personality_cap(swagger: float, tier3_min: float = JEWELRY_TIER3_MIN_SWAGGER) -> int:
    if swagger >= float(tier3_min):
        return 3
    if swagger >= 0.40:
        return 2
    return 1


def _render_jewelry_entry(entry: Mapping[str, Any], seed: int, index: int) -> str:
    templates = entry["templates"]
    keys = sorted(templates.keys())
    key = keys[draw_index(seed, "jewelry_metal", len(keys), index)]
    return templates[key]


def _pick_jewelry_items(target_tier: int, allowed_max: int, seed: int,
                        count_u: float, base_index: int = 0) -> list[str]:
    if target_tier <= 0:
        return []
    pool = JEWELRY_TIERS.get(target_tier) or []
    if not pool:
        return []
    primary_entry = pool[draw_index(seed, "jewelry_item", len(pool), base_index)]
    items = [_render_jewelry_entry(primary_entry, seed, base_index)]
    if target_tier >= 2 and count_u < 0.5:
        lower_pool: list[dict[str, Any]] = []
        for tier in range(1, min(target_tier, allowed_max) + 1):
            lower_pool.extend(JEWELRY_TIERS.get(tier, []))
        if lower_pool:
            for attempt in range(len(lower_pool)):
                entry = lower_pool[draw_index(seed, "jewelry_item", len(lower_pool),
                                              base_index + 1 + attempt)]
                rendered = _render_jewelry_entry(entry, seed, base_index + 1 + attempt)
                if rendered not in items:
                    items.append(rendered)
                    break
    return items


def _plan_jewelry(context: Mapping[str, Any], before: Mapping[str, Any], seed: int,
                  cfg: Mapping[str, Any], *, canonical: Mapping[str, Any] | None,
                  override: Mapping[str, Any] | None = None
                  ) -> tuple[list[str], dict[str, Any], bool, str]:
    current = list(before.get("jewelry") or [])
    current_tier = jewelry_tier_of_items(current)
    swagger, swagger_source = _context_swagger(context)

    position = context.get("position")
    position_group = context.get("position_group")
    if not position_group and isinstance(position, str):
        from headshots.portraits.season_context import POSITION_GROUP_MAP
        position_group = POSITION_GROUP_MAP.get(position.upper())
    category = POSITION_CATEGORY.get(str(position_group or "").upper(), "conservative")
    position_weight = SECONDARY_POSITION_WEIGHT.get(category, 0.65)

    overall = context.get("overall")
    if isinstance(overall, (int, float)) and not isinstance(overall, bool):
        if overall < 70:
            overall_weight = 0.75
        elif overall < 80:
            overall_weight = 0.9
        else:
            overall_weight = 1.0
    else:
        overall_weight = 0.9

    popularity = context.get("popularity")
    if isinstance(popularity, (int, float)) and not isinstance(popularity, bool):
        if popularity < 40:
            popularity_weight = 0.75
        elif popularity < 60:
            popularity_weight = 0.9
        else:
            popularity_weight = 1.0
    else:
        popularity_weight = 0.9

    secondary_score = round(position_weight * overall_weight * popularity_weight, 6)
    personality_cap = _personality_cap(swagger, float(cfg.get("jewelry_tier3_min_swagger",
                                                              JEWELRY_TIER3_MIN_SWAGGER)))
    style_allowed, style_reason = _style_gate_check(context, cfg)
    drop = 0
    # Personality stays primary: a high-personality player (cap 3) can always reach
    # tier 3 even with low secondary weights; only a mid-cap player can have the
    # ceiling softened by one tier when the secondary score is very low.
    if (cfg["secondary_caps_enabled"] and personality_cap == 2
            and secondary_score < float(cfg["secondary_soft_cap_threshold"])):
        drop = 1
    secondary_ceil_cap = max(0, personality_cap - drop)
    allowed_max = secondary_ceil_cap
    canonical_override = False

    if cfg["no_jewelry"]:
        allowed_max = 0
    canonical_configured: list[str] | None = None
    if canonical is not None:
        slug = str(canonical.get("slug") or "").lower()
        configured = cfg.get("canonical_jewelry", {})
        if isinstance(configured, Mapping) and slug in configured:
            canonical_configured = _clean_jewelry(configured[slug])
        else:
            allowed_max = 0
            canonical_override = True

    override_items: list[str] | None = None
    if override and override.get("jewelry") is not None:
        override_items = _clean_jewelry(override["jewelry"])
    if override_items is None and not style_allowed:
        allowed_max = 0

    u_reroll = draw_u01(seed, "jewelry", 0)
    u_jump = draw_u01(seed, "jewelry", 1)
    u_tier = draw_u01(seed, "jewelry", 2)
    u_count = draw_u01(seed, "jewelry", 3)
    u_skip = draw_u01(seed, "jewelry", 4)

    rule_ids: list[str] = []
    reason = "allowed_max_zero"
    action = "keep"
    to_items = list(current)
    fired = False
    target_tier = current_tier

    if override_items is not None:
        to_items = list(override_items)
        fired = to_items != current
        action = "clear" if (not to_items and current) else ("reroll" if fired else "keep")
        rule_ids = ["PLAYER_OVERRIDE"]
        reason = "explicit_player_override"
        target_tier = jewelry_tier_of_items(to_items)
    elif canonical_override:
        to_items = []
        action = "clear" if current else "keep"
        rule_ids = ["CANONICAL_ANCHOR_JEWELRY"]
        reason = "canonical_principal_no_recorded_jewelry"
        fired = bool(current)
        target_tier = 0
    elif not style_allowed:
        # Non-skill positions never receive a style/jewelry edit: hold their current state.
        to_items = list(current)
        fired = False
        action = "keep"
        rule_ids = ["POSITION_STYLE_GATE"]
        reason = f"position_style_gate:{style_reason}"
        target_tier = current_tier
    elif canonical_configured is not None:
        to_items = list(canonical_configured)
        fired = to_items != current
        action = "reroll" if fired else "keep"
        rule_ids = ["CANONICAL_JEWELRY_CONFIGURED"]
        reason = "canonical_bible_jewelry"
        target_tier = jewelry_tier_of_items(to_items)
    elif cfg["no_jewelry"]:
        to_items = []
        fired = bool(current)
        action = "clear" if fired else "keep"
        rule_ids = ["JEWELRY_DISABLED"]
        reason = "no_jewelry_config"
        target_tier = 0
    elif allowed_max == 0:
        to_items = []
        fired = bool(current)
        action = "clear" if fired else "keep"
        rule_ids = ["JEWELRY_CAP_ZERO"]
        reason = "allowed_max_zero"
        target_tier = 0
    else:
        if u_reroll >= float(cfg["p_jewelry_reroll"]):
            rule_ids = ["JEWELRY_KEEP"]
            if current_tier <= allowed_max:
                to_items = list(current)
                target_tier = current_tier
                action = "keep"
                reason = "reroll_not_drawn"
                fired = False
            else:
                target_tier = allowed_max
                to_items = _pick_jewelry_items(target_tier, allowed_max, seed, u_count)
                action = "step_down" if to_items != current else "keep"
                rule_ids = ["JEWELRY_STEP_DOWN"]
                reason = "over_cap"
                fired = to_items != current
        else:
            rule_ids = ["JEWELRY_REROLL"]
            if u_skip < float(cfg["p_jewelry_skip"]):
                target_tier = 0
                to_items = []
                action = "clear" if current else "keep"
                reason = "reroll_none"
                fired = to_items != current
            else:
                jump_ok = u_jump < float(cfg["p_jewelry_jump"])
                max_this_season = min(allowed_max, current_tier + MAX_TIER_JUMP) if jump_ok \
                    else min(allowed_max, current_tier)
                if max_this_season <= 0:
                    target_tier = 0
                    to_items = []
                    action = "clear" if current else "keep"
                    reason = "tier_jump_gate"
                    fired = to_items != current
                else:
                    target_tier = min(max_this_season, int(u_tier * max_this_season) + 1)
                    to_items = _pick_jewelry_items(target_tier, allowed_max, seed, u_count)
                    target_tier = jewelry_tier_of_items(to_items) or target_tier
                    if to_items != current:
                        action = "reroll"
                        reason = "reroll_drawn"
                        fired = True
                    else:
                        action = "keep"
                        reason = "reroll_same"
                        fired = False

    gate: dict[str, Any] = {
        "position": position,
        "position_group": position_group,
        "position_category": category,
        "overall": overall,
        "popularity": popularity,
        "swagger": swagger,
        "swagger_source": swagger_source,
        "personality_cap": personality_cap,
        "secondary_position_weight": position_weight,
        "secondary_overall_weight": overall_weight,
        "secondary_popularity_weight": popularity_weight,
        "secondary_score": secondary_score,
        "secondary_ceil_cap": secondary_ceil_cap,
        "secondary_caps_enabled": bool(cfg["secondary_caps_enabled"]),
        "allowed_max_tier": allowed_max,
        "current_tier": current_tier,
        "style_gate_allowed": bool(style_allowed),
        "style_gate_reason": style_reason,
        "player_override": override_items is not None,
        "canonical_override": canonical_override,
        "draws": {
            "reroll": round(u_reroll, 6),
            "jump": round(u_jump, 6),
            "tier": round(u_tier, 6),
            "count": round(u_count, 6),
            "skip": round(u_skip, 6),
        },
        "rule_ids": list(rule_ids),
    }
    if canonical_configured is not None:
        gate["canonical_configured_jewelry"] = list(canonical_configured)

    plan = {
        "action": action,
        "tier": jewelry_tier_of_items(to_items),
        "gate": gate,
        "from": list(current),
        "to": list(to_items),
        "rule": rule_ids[0] if rule_ids else "JEWELRY_KEEP",
        "reason": reason,
    }
    return to_items, plan, fired, reason


# --- plan_player ---------------------------------------------------------------------------------
def _prompt_spec(pass_entry: Mapping[str, Any], *, seed: int, context: Mapping[str, Any],
                 cfg: Mapping[str, Any], canonical: Mapping[str, Any] | None,
                 age_up: Mapping[str, Any], base_reference: str | None) -> dict[str, Any]:
    kind = pass_entry["kind"]
    pass_seed = sub_seed(seed, f"pass:{kind}")
    lock_jersey = {"team": context.get("team"), "number": context.get("jersey_number")}
    spec: dict[str, Any] = {
        "kind": kind,
        "rule": pass_entry["rule"],
        "reason": pass_entry.get("reason"),
        "pass_seed": pass_seed,
        "route_order": route_order_for(kind, cfg.get("route_policy")),
        "lock_jersey": lock_jersey,
        "preserve": ["face", "skin_tone", "expression", "background_or_alpha"],
        "negative": ["no logos or brand names", "no face change unless requested",
                     "no skin tone change", "no extra jewelry unless requested",
                     "no hair change unless requested"],
    }
    if kind == "jersey":
        spec["template"] = "jersey_splice"
        spec["mode"] = "head_only_donor_plate_splice"
        spec["from_team"] = pass_entry.get("from_team")
        spec["to_team"] = pass_entry.get("to_team")
        spec["from_number"] = pass_entry.get("from_number")
        spec["to_number"] = pass_entry.get("number")
        spec["preserve"].append("donor_plate_pixels_bit_exact")
    elif kind == "hair":
        spec["template"] = "hair_edit"
        spec["from"] = pass_entry.get("from")
        spec["to"] = pass_entry.get("to")
        spec["preserve"].append("hair_texture")
    elif kind == "facial_hair":
        spec["template"] = "facial_hair_edit"
        spec["from"] = pass_entry.get("from")
        spec["to"] = pass_entry.get("to")
        if pass_entry.get("rule") == "FACIAL_GREY_AGE":
            spec["grey_flecks"] = True
    elif kind == "jewelry":
        spec["template"] = "jewelry_edit"
        spec["tier"] = pass_entry.get("tier")
        spec["from"] = pass_entry.get("from")
        spec["to"] = pass_entry.get("to")
        spec["preserve"].extend(["collar", "NFL shield", "plate_pixels"])
    elif kind == "age_up":
        if pass_entry.get("rule") == "AGE_UP_CANONICAL_SHEET":
            spec["template"] = "canonical_sheet_stage"
            spec["sheet"] = age_up.get("sheet")
            spec["sheet_label"] = age_up.get("sheet_label")
        else:
            spec["template"] = "03_age_face.txt"
            spec["from_base"] = True
            spec["base_reference"] = base_reference
            spec["target_age"] = age_up.get("target_age")
            spec["total_delta"] = age_up.get("total_delta")
            spec["base_age"] = age_up.get("base_age")
            spec["negative"] = ["no chained incremental aging", "no face replacement"] + spec["negative"]
    return spec


def plan_player(context: Mapping[str, Any], prior_state: Any = None, *,
                season: Any, config: Any = None,
                has_prior_season: bool | None = None) -> dict[str, Any]:
    """Plan one player's season portrait (pure, deterministic, no writes).

    ``has_prior_season`` tells the planner whether an approved prior season exists (the runner passes
    it from ``season_store.prior_approved``). When explicitly ``False`` the season is an entry season
    even if the base manifest carries ``appearance_state_v1`` (F5): entrants at/above the age-up
    threshold get ``entry_at_age`` (or the approved canonical 30s sheet for a canonical principal),
    never a 0-year ``full`` age-up. When omitted the legacy inference (a prior state counts as a
    prior) is kept for direct callers.
    """
    if not isinstance(context, Mapping):
        raise ValueError("plan_player: context must be a mapping")
    cfg = normalize_config(config)
    cfg_hash = sha256_canonical(cfg)
    ctx = copy.deepcopy(dict(context))
    season_int = int(season)
    ctx["season"] = season_int
    player_key = ctx.get("player_key")
    if not player_key:
        player_key = "unknown"
    ctx.setdefault("player_key", player_key)
    ctx.setdefault("pgid", context.get("pgid"))
    override = _player_override_for(ctx, cfg)
    seed = player_seed(season_int, str(player_key), cfg)
    seed_source = "formula"
    if override and override.get("seed") is not None:
        seed = int(override["seed"])
        seed_source = "player_override"
    eligibility = _evaluate_eligibility(ctx, cfg)
    threshold = int(cfg["age_up_age"])
    age = ctx.get("age")
    age_int = int(age) if isinstance(age, (int, float)) and not isinstance(age, bool) else None
    team = ctx.get("team")
    jersey_number = ctx.get("jersey_number")
    base_reference = ctx.get("base")
    needs_base = bool(ctx.get("needs_base") or not base_reference)
    context_reasons = list(ctx.get("reasons") or [])
    anchor = canonical_anchor(ctx)

    # Health check: the planner cannot run without a key, team, jersey number or age.
    blocked_here = bool(ctx.get("blocked")) or not ctx.get("player_key") or team is None \
        or jersey_number is None or age_int is None
    missing_reasons = [r for r in context_reasons
                       if r in ("player_key_missing", "team_missing", "jersey_missing", "age_missing")]
    if not blocked_here and any(missing_reasons):
        blocked_here = True

    if blocked_here:
        blocked_prior = state_from_prior(prior_state, cfg)
        blocked_source = (blocked_prior or {}).get("state_source", "inferred_from_base")
        before_state = blocked_prior or {
            "hair_texture": "straight", "hair_length": "short", "hair_style": "",
            "hair_color": "black", "facial_hair": "clean", "jewelry": [], "age": age_int,
            "hairline": "normal", "age_up_done": False, "hair_grey": False,
            "facial_hair_grey": False, "base_age": age_int,
        }
        before_state = normalize_state(before_state)
        before_state["state_source"] = blocked_source
        if before_state.get("age") is None:
            before_state["age"] = age_int
        before_out = _appearance_out(before_state)
        jersey_plan = {"changed": False, "from_team": None, "to_team": team,
                       "number": jersey_number, "from_number": None, "rule": "BLOCKED",
                       "reason": "needs_data"}
        hair_plan = {"action": "keep", "rule": "BLOCKED", "reason": "needs_data"}
        facial_plan = {"action": "keep", "rule": "BLOCKED", "reason": "needs_data",
                       "from": before_state["facial_hair"], "to": before_state["facial_hair"]}
        jewelry_plan = {"action": "keep", "tier": jewelry_tier_of_items(before_state["jewelry"]),
                        "gate": {"position": ctx.get("position"),
                                 "position_group": ctx.get("position_group"),
                                 "overall": ctx.get("overall"),
                                 "popularity": ctx.get("popularity"),
                                 "swagger": NEUTRAL_SWAGGER,
                                 "allowed_max_tier": 0, "rule_ids": ["BLOCKED"]},
                        "from": list(before_state["jewelry"]), "to": list(before_state["jewelry"]),
                        "rule": "BLOCKED", "reason": "needs_data"}
        age_plan = {"action": "none", "rule": "BLOCKED", "reason": "needs_data",
                    "from_age": before_state.get("age"), "to_age": age_int,
                    "threshold_age": threshold}
        reasons = context_reasons + ["blocked_needs_data"]
        return {
            "season": season_int,
            "player_key": player_key,
            "seed": seed,
            "seed_source": seed_source,
            "player_override": bool(override),
            "plan_version": PLAN_VERSION,
            "config_hash": cfg_hash,
            "state_source": before_state.get("state_source", "inferred_from_base"),
            "context_hash": ctx.get("context_hash"),
            "appearance_before": before_out,
            "appearance_after": copy.deepcopy(before_out),
            "plan": {"jersey": jersey_plan, "hair": hair_plan, "facial_hair": facial_plan,
                     "jewelry": jewelry_plan, "age_up": age_plan},
            "passes": [],
            "prompts": [],
            "route_order": list(cfg["route_policy"]["hair"]),
            "route_policy": copy.deepcopy(cfg["route_policy"]),
            "unchanged": True,
            "carry_forward": False,
            "needs_base": needs_base,
            "blocked": True,
            "needs_data": True,
            "eligibility": eligibility,
            "eligible": bool(eligibility["eligible"] and not blocked_here),
            "reasons": reasons,
            "evidence": [{"kind": "blocked", "rule": "BLOCKED", "reason": "needs_data"}],
            "canonical": anchor is not None,
            "canonical_anchor": _anchor_out(anchor),
            "person_kind": ctx.get("person_kind"),
            "release_eligible": (ctx.get("release_eligible")
                                 if isinstance(ctx.get("release_eligible"), bool)
                                 else str(ctx.get("person_kind") or "generated")
                                 not in ("real_photo", "real_veteran")),
        }

    # Resolve appearance_before.
    prior_resolved = state_from_prior(prior_state, cfg)
    if prior_resolved is not None:
        before_state = prior_resolved
        if before_state.get("age") is None:
            before_state["age"] = age_int
        state_source = prior_resolved.get("state_source") or "prior_season"
    else:
        inferred = initial_state(ctx, None, cfg)
        inferred = normalize_state(inferred)
        if inferred.get("age") is None:
            inferred["age"] = age_int
        inferred["state_source"] = "inferred_from_base"
        before_state = inferred
        state_source = "inferred_from_base"
    before_state = normalize_state(before_state)
    if before_state.get("age") is None:
        before_state["age"] = age_int
    # Base portrait age: context base_age > prior state base_age > canonical anchor > entry/prior age.
    resolved_base_age: int | None = None
    if ctx.get("base_age") is not None and not isinstance(ctx.get("base_age"), bool):
        try:
            resolved_base_age = int(ctx["base_age"])
        except (TypeError, ValueError):
            resolved_base_age = None
    if resolved_base_age is None:
        resolved_base_age = _prior_base_age(prior_state, before_state)
    if resolved_base_age is None and anchor is not None and anchor.get("base_age") is not None:
        resolved_base_age = int(anchor["base_age"])
    if resolved_base_age is None:
        prior_age = before_state.get("age")
        resolved_base_age = int(prior_age) if prior_resolved is not None and prior_age is not None \
            else int(age_int)
    before_state["base_age"] = resolved_base_age
    after_state = copy.deepcopy(before_state)

    # --- jersey ---------------------------------------------------------------------------------
    prior_team, prior_number = _prior_jersey(prior_state)
    if prior_team is not None or prior_number is not None:
        team_changed = prior_team is not None and prior_team != team
        number_changed = prior_number is not None and int(prior_number) != int(jersey_number)
        jersey_changed = team_changed or number_changed
        if team_changed and number_changed:
            jersey_reason = "team_and_number_changed"
        elif team_changed:
            jersey_reason = "team_changed"
        elif number_changed:
            jersey_reason = "number_changed"
        else:
            jersey_reason = "no_change"
        from_team = prior_team if prior_team is not None else team
        from_number = prior_number if prior_number is not None else int(jersey_number)
    else:
        base_team = ctx.get("base_team")
        base_number = ctx.get("base_jersey_number")
        base_team = str(base_team).strip().upper() if isinstance(base_team, str) and base_team.strip() else None
        base_number_int: int | None = None
        if base_number is not None and not isinstance(base_number, bool):
            try:
                base_number_int = int(base_number)
            except (TypeError, ValueError):
                base_number_int = None
        flag = bool(ctx.get("base_jersey_differs"))
        base_team_differs = bool(base_team is not None and base_team != team)
        base_number_differs = bool(base_number_int is not None and base_number_int != int(jersey_number))
        jersey_changed = flag or base_team_differs or base_number_differs
        jersey_reason = "entry_base_differs" if jersey_changed else "entry_same"
        from_team = base_team if base_team is not None else team
        from_number = base_number_int if base_number_int is not None else int(jersey_number)
    jersey_rule = "JERSEY_CHANGE" if jersey_changed else "JERSEY_LOCK"
    jersey_plan = {
        "changed": bool(jersey_changed),
        "from_team": from_team,
        "to_team": team,
        "number": int(jersey_number),
        "from_number": from_number,
        "rule": jersey_rule,
        "reason": jersey_reason,
        "mode": "head_only_donor_plate_splice" if jersey_changed else "lock_current_jersey",
    }

    # --- age-up decision (evaluated first so hair knows the canonical sheet stage) ---------------
    has_prior = (bool(has_prior_season) if has_prior_season is not None
                 else prior_resolved is not None)
    from_age = before_state.get("age")
    if from_age is None:
        from_age = age_int
    base_age = before_state.get("base_age")
    if base_age is None:
        base_age = age_int
    prior_done = bool(before_state.get("age_up_done", False))
    age_action = "none"
    age_rule = "AGE_UP_BELOW_THRESHOLD"
    age_reason = "below_threshold"
    age_up_fires = False
    sheet: str | None = None
    sheet_label = None
    sheet_age = None
    target_total_delta = max(0, int(age_int) - int(base_age))
    if not has_prior:
        if int(age_int) >= threshold:
            if anchor is not None and anchor.get("aged_sheet"):
                # A canonical principal entering past the threshold stages his approved 30s sheet
                # (never entry_at_age, which would leave him on his 20s sheet).
                age_up_fires = True
                age_action = "canonical_sheet"
                age_rule = "AGE_UP_CANONICAL_SHEET"
                age_reason = "threshold_crossed"
                sheet = anchor.get("aged_sheet")
                sheet_label = anchor.get("aged_sheet_label")
                sheet_age = anchor.get("aged_sheet_age")
                after_state["age_up_done"] = True
            else:
                age_action = "none"
                age_rule = "AGE_UP_ENTRY"
                age_reason = "entry_at_age"
                after_state["age_up_done"] = True
        else:
            age_action = "none"
            age_rule = "AGE_UP_BELOW_THRESHOLD"
            age_reason = "below_threshold"
    elif prior_done:
        age_action = "none"
        age_rule = "AGE_UP_DONE"
        age_reason = "already_aged"
    elif int(age_int) < threshold:
        age_action = "none"
        age_rule = "AGE_UP_BELOW_THRESHOLD"
        age_reason = "below_threshold"
    else:
        if anchor is not None:
            age_action = "canonical_sheet"
            age_rule = "AGE_UP_CANONICAL_SHEET"
            age_reason = "threshold_crossed" if anchor.get("aged_sheet") else "threshold_crossed_sheet_missing"
            sheet = anchor.get("aged_sheet")
            sheet_label = anchor.get("aged_sheet_label")
            sheet_age = anchor.get("aged_sheet_age")
            age_up_fires = True
        elif target_total_delta <= 0:
            # Refuse a meaningless 0-year full age-up (base age at/above current age): treat it as
            # entry at age, no generation pass (F5).
            age_action = "none"
            age_rule = "AGE_UP_ENTRY"
            age_reason = "entry_at_age"
        else:
            age_action = "full"
            age_rule = "AGE_UP_FULL"
            age_reason = "threshold_crossed"
            age_up_fires = True
        after_state["age_up_done"] = True

    # --- hair -----------------------------------------------------------------------------------
    hair_fields, hair_plan, hair_fired, hair_token = _plan_hair(
        ctx, before_state, seed, cfg, canonical=anchor, age_up_fires=age_up_fires,
        season=season_int, override=override)
    hair_after_fields = dict(hair_fields)

    # --- facial hair ----------------------------------------------------------------------------
    facial_after, facial_grey, facial_plan, facial_effects, facial_token = _plan_facial(
        ctx, before_state, seed, cfg, canonical=anchor, age_up_fires=age_up_fires,
        season=season_int, override=override)
    facial_fired = facial_token == "facial_changed"
    facial_before = before_state["facial_hair"]
    facial_changed_to_clean = facial_after != facial_before

    # --- jewelry --------------------------------------------------------------------------------
    jewelry_after, jewelry_plan, jewelry_fired, jewelry_reason = _plan_jewelry(
        ctx, before_state, seed, cfg, canonical=anchor, override=override)
    jewelry_fired = jewelry_after != list(before_state["jewelry"])

    # --- age-up effects (hairline/greying) ------------------------------------------------------
    age_effects: dict[str, Any] = {}
    if age_up_fires:
        hairline_after = before_state.get("hairline") or "normal"
        if hair_after_fields["hair_length"] not in ("bald", "buzz") \
                and draw_u01(seed, "age_up", 0) < 0.35:
            hairline_after = "receding"
        hair_grey_after = bool(before_state.get("hair_grey", False))
        if hair_after_fields["hair_length"] != "bald" and draw_u01(seed, "age_up", 1) < 0.35:
            hair_grey_after = True
        facial_grey_after = bool(facial_grey or before_state.get("facial_hair_grey", False))
        if facial_after in ("mustache", "goatee", "short_beard", "full_beard") \
                and draw_u01(seed, "age_up", 2) < 0.30:
            facial_grey_after = True
        age_effects = {
            "hairline": hairline_after,
            "hair_grey": hair_grey_after,
            "facial_hair_grey": facial_grey_after,
        }
        after_state["hairline"] = hairline_after
        if hair_grey_after:
            after_state["hair_grey"] = True
        if facial_grey_after:
            after_state["facial_hair_grey"] = True
    else:
        after_state["hairline"] = before_state.get("hairline") or "normal"

    # --- assemble appearance_after --------------------------------------------------------------
    for key in ("hair_texture", "hair_length", "hair_style", "hair_color"):
        after_state[key] = hair_after_fields[key]
    after_state["facial_hair"] = facial_after
    if facial_grey:
        after_state["facial_hair_grey"] = True
    after_state["jewelry"] = list(jewelry_after)
    hair_changed = after_state["hair_style"] != before_state["hair_style"] or \
        after_state["hair_length"] != before_state["hair_length"] or \
        after_state["hair_texture"] != before_state["hair_texture"] or \
        after_state["hair_color"] != before_state["hair_color"]
    if hair_changed:
        after_state["hair_last_change_season"] = season_int
    if facial_after != facial_before:
        after_state["facial_hair_last_change_season"] = season_int
    after_state["age"] = age_int
    after_state["base_age"] = base_age

    # --- passes (ordered: jersey, hair, facial_hair, jewelry, age_up) ---------------------------
    passes: list[dict[str, Any]] = []
    if jersey_changed:
        passes.append({
            "kind": "jersey",
            "rule": jersey_rule,
            "reason": jersey_reason,
            "from_team": from_team,
            "to_team": team,
            "from_number": from_number,
            "number": int(jersey_number),
            "mode": "head_only_donor_plate_splice",
        })
    if hair_fired:
        passes.append({
            "kind": "hair",
            "rule": hair_plan["rule"],
            "reason": hair_plan["reason"],
            "from": copy.deepcopy(hair_plan["from"]),
            "to": copy.deepcopy(hair_plan["to"]),
        })
    if facial_fired:
        facet_pass: dict[str, Any] = {
            "kind": "facial_hair",
            "rule": facial_plan["rule"],
            "reason": facial_plan["reason"],
            "from": facial_plan["from"],
            "to": facial_plan["to"],
        }
        if facial_grey and facial_plan["from"] == facial_plan["to"]:
            facet_pass["grey_flecks"] = True
        passes.append(facet_pass)
    if jewelry_fired:
        passes.append({
            "kind": "jewelry",
            "rule": jewelry_plan["rule"],
            "reason": jewelry_reason,
            "from": list(jewelry_plan["from"]),
            "to": list(jewelry_plan["to"]),
            "tier": jewelry_plan["tier"],
        })
    age_plan: dict[str, Any] = {
        "action": age_action,
        "rule": age_rule,
        "from_age": int(from_age),
        "to_age": int(age_int),
        "threshold_age": threshold,
        "reason": age_reason,
    }
    if age_up_fires:
        age_plan.update({
            "from_base": True,
            "base_age": int(base_age),
            "target_age": int(age_int),
            "total_delta": int(target_total_delta),
            "base_reference": base_reference,
            "effects": age_effects,
        })
        if age_action == "canonical_sheet":
            age_plan.update({
                "sheet": sheet,
                "sheet_label": sheet_label,
                "sheet_age": sheet_age,
            })
        else:
            age_plan["prompt_template"] = "03_age_face.txt"
        passes.append({
            "kind": "age_up",
            "rule": age_rule,
            "reason": age_reason,
            "action": age_action,
            "from_age": int(from_age),
            "to_age": int(age_int),
            "target_age": int(age_int),
            "total_delta": int(target_total_delta),
            "base_reference": base_reference,
            "from_base": True,
        })
    for order, entry in enumerate(passes, start=1):
        entry["order"] = order

    # --- prompts --------------------------------------------------------------------------------
    prompts: list[dict[str, Any]] = []
    for entry in passes:
        prompts.append(_prompt_spec(entry, seed=seed, context=ctx, cfg=cfg, canonical=anchor,
                                    age_up=age_plan, base_reference=base_reference))

    unchanged = not passes
    carry_forward = unchanged
    if unchanged:
        after_state["age_up_done"] = bool(after_state.get("age_up_done", before_state.get("age_up_done", False)))

    before_out = _appearance_out(before_state)
    after_out = _appearance_out(after_state)
    release_eligible = ctx.get("release_eligible")
    if not isinstance(release_eligible, bool):
        release_eligible = str(ctx.get("person_kind") or "generated") not in ("real_photo", "real_veteran")

    reasons = list(context_reasons)
    reasons.extend([
        f"jersey_{'changed' if jersey_changed else 'same'}",
        hair_token,
        facial_token,
        "jewelry_" + ("changed" if jewelry_fired else jewelry_reason),
        f"age_up_{age_reason}",
    ])
    if unchanged:
        reasons.append("carry_forward")
    if needs_base:
        reasons.append("needs_base")

    evidence: list[dict[str, Any]] = []
    for entry in passes:
        item = {key: copy.deepcopy(value) for key, value in entry.items() if key != "gate"}
        evidence.append(item)
    evidence.append({"kind": "jewelry_gate", "gate": copy.deepcopy(jewelry_plan["gate"])})
    if anchor is not None:
        evidence.append({"kind": "canonical_anchor", "slug": anchor.get("slug"),
                         "locked": bool(cfg["lock_canonical_anchors"] and anchor.get("locked_hair"))})

    after_out = _appearance_out(after_state)
    anchor_out = _anchor_out(anchor)
    return {
        "season": season_int,
        "player_key": player_key,
        "seed": seed,
        "seed_source": seed_source,
        "player_override": bool(override),
        "plan_version": PLAN_VERSION,
        "config_hash": cfg_hash,
        "state_source": state_source,
        "context_hash": ctx.get("context_hash"),
        "appearance_before": before_out,
        "appearance_after": after_out,
        "plan": {
            "jersey": jersey_plan,
            "hair": hair_plan,
            "facial_hair": facial_plan,
            "jewelry": jewelry_plan,
            "age_up": age_plan,
        },
        "passes": passes,
        "prompts": prompts,
        "route_order": list(cfg["route_policy"]["hair"]),
        "route_policy": copy.deepcopy(cfg["route_policy"]),
        "unchanged": unchanged,
        "carry_forward": carry_forward,
        "needs_base": needs_base,
        "blocked": False,
        "needs_data": False,
        "eligibility": eligibility,
        "eligible": bool(eligibility["eligible"]),
        "reasons": reasons,
        "evidence": evidence,
        "canonical": anchor is not None,
        "canonical_anchor": anchor_out,
        "person_kind": ctx.get("person_kind"),
        "release_eligible": release_eligible,
    }


def _anchor_out(anchor: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if anchor is None:
        return None
    return {
        "slug": anchor.get("slug"),
        "display_name": anchor.get("display_name"),
        "locked_hair": copy.deepcopy(anchor.get("locked_hair")),
        "facial_hair_anchor": copy.deepcopy(anchor.get("facial_hair_anchor")),
        "base_label": anchor.get("base_label"),
        "base_age": anchor.get("base_age"),
        "base_sheet": anchor.get("base_sheet"),
        "aged_sheet": anchor.get("aged_sheet"),
        "aged_sheet_label": anchor.get("aged_sheet_label"),
        "aged_sheet_age": anchor.get("aged_sheet_age"),
    }


# --- convenience ---------------------------------------------------------------------------------
def plan_season(contexts: Sequence[Mapping[str, Any]], *, season: Any,
                prior_states: Mapping[str, Any] | None = None,
                config: Any = None) -> list[dict[str, Any]]:
    """Plan a whole season from plain context dicts (pure; no writes)."""
    cfg = normalize_config(config)
    out: list[dict[str, Any]] = []
    for context in contexts:
        key = context.get("player_key")
        prior = (prior_states or {}).get(key) if isinstance(prior_states, Mapping) else None
        out.append(plan_player(context, prior, season=season, config=cfg))
    return out
