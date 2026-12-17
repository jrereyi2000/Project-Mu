"""BodyProfile schema: blocks, enums, ranges, migrations, a fresh profile.

Fails closed: an unknown top-level block, an unknown enum value or an
out-of-range number is a validation error naming the field. Nothing here draws
random values; ``new_profile`` builds the skeleton the latents layer fills.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List

from . import constraints, stylize, tables

SCHEMA_VERSION = 1
SUPPORTED_VERSIONS = (1,)

#: top-level blocks, in prompt order. `sex`, `age` and `age_band` may also sit at
#: the top level as mirrors of `meta`, for callers that prefer them there.
BLOCKS = (
    "meta", "head_ref", "stature", "frame", "composition", "regions",
    "measurements", "surface", "body_hair", "posture", "asymmetry",
    "stylization", "presentation", "constraints",
)
MIRRORS = ("sex", "age", "age_band")
ALLOWED = set(BLOCKS) | set(MIRRORS)

META_REQUIRED = ("id", "slug", "index", "seed", "schema_version", "sex", "age",
                 "age_band", "curve", "renderer", "created")
META_ENUMS = {
    "sex": ("female", "male"),
    "curve": tuple(stylize.CURVES),
    "renderer": ("codex", "comfyui"),
}

COMPOSITION_ENUMS = {
    "fat_distribution": ("even", "gynoid", "gluteofemoral", "central", "trunk", "peripheral"),
    "muscle_mass": ("very_low", "low", "average", "above_average", "high", "very_high"),
    "muscle_definition": ("smooth", "slight", "moderate", "high", "extreme"),
    "fat_pct_band": ("very_lean", "lean", "average", "upper_average", "soft", "full", "heavy"),
}
REGION_ENUMS = {axis: tuple(dict.fromkeys(list(tables.AXIS_VALUES["female"].get(axis, ()))
                                          + list(tables.AXIS_VALUES["male"].get(axis, ()))))
                for axis in set(tables.AXIS_VALUES["female"]) | set(tables.AXIS_VALUES["male"])}
PRESENTATION_ENUMS = {
    "undergarment": ("female", "male", "nude"),
    "detail": ("core", "full", "clinical"),
}
CONSTRAINT_ENUMS = {
    "manifold": ("natural", "stylized"),
    "coverage": tuple(stylize.CURVES),
    "violations": tuple(),
    "repairs": tuple(),
    "coherence": tuple(),
}


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _enum(value, choices, field: str, out: List[str]) -> None:
    if value is None:
        return
    if value not in choices:
        out.append(f"{field} {value!r} is not one of {', '.join(map(str, choices))}")


def new_profile(sex: str, age: int, seed: str, index: int = 1) -> dict:
    """The empty profile skeleton, every block present, with the age cues set."""
    if sex not in META_ENUMS["sex"]:
        raise ValueError(f"sex must be female or male, got {sex!r}")
    if not 14 <= age <= 80:
        raise ValueError(f"age must be 14-80, got {age}")
    band = tables.age_band(age)
    return {
        "meta": {
            "id": f"{seed}_{index:02d}",
            "slug": seed,
            "index": index,
            "seed": seed,
            "schema_version": SCHEMA_VERSION,
            "sex": sex,
            "age": age,
            "age_band": band,
            "development": constraints.age_band_development(age),
            "menopause": constraints.age_band_menopause(age),
            "curve": "natural",
            "renderer": "codex",
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
        "head_ref": None,
        "stature": {"height_cm": None, "band": band, "sitting_height_ratio": None},
        "frame": {},
        "composition": {"fat_pct": None, "fat_pct_band": None, "fat_distribution": None,
                        "muscle_mass": None, "muscle_definition": None, "depots": {},
                        "vascularity": None},
        "regions": {},
        "measurements": {},
        "surface": {},
        "body_hair": None,
        "posture": {},
        "asymmetry": {},
        "stylization": {"profile": "natural", "distance": 0.0},
        "presentation": {"undergarment": sex, "detail": "full"},
        "constraints": {"manifold": "natural", "coverage": "natural",
                        "violations": [], "repairs": [], "coherence": 1.0},
    }


def _unknown(profile: dict, out: List[str]) -> None:
    for key in profile:
        if key not in ALLOWED:
            out.append(f"unknown top-level block {key!r}")
    for key in BLOCKS:
        if key not in profile:
            out.append(f"missing top-level block {key!r}")


def _meta(profile: dict, out: List[str]) -> None:
    meta = profile.get("meta")
    if not isinstance(meta, dict):
        out.append("meta is not an object")
        return
    for key in META_REQUIRED:
        if key not in meta:
            out.append(f"meta.{key} is required")
    for key, choices in META_ENUMS.items():
        if key in meta:
            _enum(meta.get(key), choices, f"meta.{key}", out)
    version = meta.get("schema_version")
    if version not in SUPPORTED_VERSIONS:
        out.append(f"meta.schema_version {version!r} is not supported (known: {SUPPORTED_VERSIONS})")
    age = meta.get("age")
    if not isinstance(age, int) or isinstance(age, bool):
        out.append("meta.age must be an integer")
    elif not 14 <= age <= 80:
        out.append(f"meta.age {age} outside 14-80")
    _enum(meta.get("development"), ("Tanner 3-4", "Tanner 4-5", "settled adult"), "meta.development", out)
    _enum(meta.get("menopause"), ("pre", "peri", "post"), "meta.menopause", out)
    # top-level mirrors must agree with meta
    for mirror in MIRRORS:
        if mirror in profile and profile[mirror] != meta.get(mirror):
            out.append(f"top-level {mirror} disagrees with meta.{mirror}")


def _blocks(profile: dict, out: List[str]) -> None:
    for key in ("stature", "frame", "composition", "regions", "measurements",
                "surface", "posture", "asymmetry", "stylization", "presentation",
                "constraints"):
        if key in profile and not isinstance(profile[key], dict):
            out.append(f"{key} is not an object")
    comp = profile.get("composition") or {}
    for key, choices in COMPOSITION_ENUMS.items():
        _enum(comp.get(key), choices, f"composition.{key}", out)
    regions = profile.get("regions") or {}
    for key, value in regions.items():
        choices = REGION_ENUMS.get(key)
        if choices:
            _enum(value, choices, f"regions.{key}", out)
        elif key != "silhouette":
            out.append(f"unknown region axis {key!r}")
    pres = profile.get("presentation") or {}
    for key, choices in PRESENTATION_ENUMS.items():
        if key in pres:
            _enum(pres[key], choices, f"presentation.{key}", out)
    cons = profile.get("constraints") or {}
    _enum(cons.get("manifold"), ("natural", "stylized"), "constraints.manifold", out)
    for key in ("violations", "repairs"):
        if key in cons and not isinstance(cons[key], list):
            out.append(f"constraints.{key} is not a list")
    coh = cons.get("coherence")
    if coh is not None and (not _is_number(coh) or not 0.0 <= float(coh) <= 1.0):
        out.append(f"constraints.coherence {coh!r} outside 0..1")
    styl = profile.get("stylization") or {}
    curve = styl.get("profile")
    if curve is not None:
        _enum(curve, CONSTRAINT_ENUMS["coverage"], "stylization.profile", out)
    distance = styl.get("distance")
    if distance is not None and (not _is_number(distance) or not 0.0 <= float(distance) <= 1.0):
        out.append(f"stylization.distance {distance!r} outside 0..1")
    hair = profile.get("body_hair")
    if hair is not None:
        _enum(hair, ("smooth", "fine", "natural", "hairy", "very_hairy"), "body_hair", out)
    height = (profile.get("stature") or {}).get("height_cm")
    if height is not None and (not _is_number(height) or not 140.0 <= float(height) <= 210.0):
        out.append(f"stature.height_cm {height!r} outside 140-210")
    head = profile.get("head_ref")
    if head is not None and not isinstance(head, dict):
        out.append("head_ref is neither null nor an object")


def validate(profile: dict) -> List[str]:
    """Every schema and anatomy violation, human-readable; empty means valid."""
    out: List[str] = []
    if not isinstance(profile, dict):
        return ["profile is not an object"]
    _unknown(profile, out)
    _meta(profile, out)
    _blocks(profile, out)
    if out:
        return out
    out.extend(constraints.validate(profile))
    return out


def _lift_v0(profile: dict) -> dict:
    """v0 kept sex/age/age_band only at the top level and lacked the newer blocks."""
    meta = profile.setdefault("meta", {})
    for mirror in MIRRORS:
        if mirror in profile and mirror not in meta:
            meta[mirror] = profile.pop(mirror)
    meta.setdefault("slug", meta.get("id", "body"))
    meta.setdefault("index", 1)
    meta.setdefault("seed", meta.get("slug"))
    meta.setdefault("renderer", "codex")
    meta.setdefault("curve", (profile.get("stylization") or {}).get("profile", "natural"))
    meta.setdefault("created", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    meta.setdefault("age_band", tables.age_band(int(meta.get("age", 20))))
    meta.setdefault("development", constraints.age_band_development(int(meta.get("age", 20))))
    meta.setdefault("menopause", constraints.age_band_menopause(int(meta.get("age", 20))))
    meta["schema_version"] = 1
    profile.setdefault("stature", {}).setdefault("band", tables.age_band(int(meta.get("age", 20))))
    profile.setdefault("composition", {})
    profile.setdefault("constraints", {"manifold": "natural", "coverage": "natural",
                                       "violations": [], "repairs": [], "coherence": 1.0})
    profile.setdefault("head_ref", None)
    profile.setdefault("body_hair", None)
    for key in ("presentation", "stylization", "posture", "asymmetry", "surface",
                "measurements", "regions", "frame"):
        profile.setdefault(key, {})
    return profile


def migrate(profile: dict) -> dict:
    """Bring a profile to the current version; a newer version is refused."""
    version = int((profile.get("meta") or {}).get("schema_version") or 0)
    if version == SCHEMA_VERSION:
        return profile
    if version > SCHEMA_VERSION:
        raise ValueError(f"schema_version {version} is newer than {SCHEMA_VERSION}")
    if version < 1:
        return _lift_v0(profile)
    raise ValueError(f"no migration from schema_version {version}")
