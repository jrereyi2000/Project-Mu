"""Deterministic body draw: one seeded stream per axis, then solve and repair."""
from __future__ import annotations

import hashlib
import random
from datetime import datetime, timezone
from typing import Dict, Iterable, Optional, Sequence, Tuple

from . import allometry, constraints, schema, stylize, tables


def make_rng(slug: str, stream: str, version: int = 1) -> random.Random:
    digest = hashlib.sha256(f"{slug}:{stream}:{version}".encode()).hexdigest()
    return random.Random(int(digest[:16], 16))


def _pooled(rng: random.Random, axis: str, sex: str,
            pools: Dict[str, Sequence[Tuple[str, float]]]) -> str:
    pairs = pools.get(axis)
    if pairs:
        names = [name for name, _ in pairs]
        weights = [max(0.0, weight) for _, weight in pairs]
        return rng.choices(names, weights=weights, k=1)[0]
    return tables.draw(axis, sex, rng)


def _age_cue(age: int) -> str:
    band = tables.age_band(age)
    return tables.text("age_band")[band]


def _clean_pins(pins: Dict[str, object]) -> Dict[str, str]:
    return {str(key).strip().lower().replace("-", "_"): str(value).strip()
            for key, value in (pins or {}).items() if str(value).strip()}


def draw(slug: str, sex: str = "female", age: int = 20, curve: str = "natural",
         pins: Optional[Dict[str, object]] = None, only: Optional[Dict[str, Sequence[Tuple[str, float]]]] = None,
         version: int = 1, index: int = 1) -> dict:
    if sex not in ("female", "male"):
        raise ValueError(f"sex must be female or male, got {sex!r}")
    if not 14 <= age <= 80:
        raise ValueError(f"age must be 14-80, got {age}")
    pins = _clean_pins(pins or {})
    only = only or {}
    band = tables.age_band(age)
    rng = make_rng(slug, "profile", version)

    mean, _ = tables.HEIGHT_MEAN[band]
    height = rng.gauss(mean, tables.HEIGHT_SD)
    height = max(tables.HEIGHT_BOUNDS[0], min(tables.HEIGHT_BOUNDS[1], height))
    if "height" in pins:
        height = float(pins["height"])

    fat_mean, _ = tables.BODY_FAT_MEAN[band]
    fat = rng.gauss(fat_mean, tables.BODY_FAT_SD)
    fat = max(tables.BODY_FAT_BOUNDS[0], min(tables.BODY_FAT_BOUNDS[1], fat))
    if "body_fat" in pins:
        fat = float(pins["body_fat"])

    profile: dict = {
        "meta": {
            "id": f"{slug}_{index:02d}",
            "slug": slug,
            "index": index,
            "seed": f"{slug}:{version}",
            "schema_version": 1,
            "sex": sex,
            "age": age,
            "age_band": band,
            "development": constraints.age_band_development(age),
            "menopause": constraints.age_band_menopause(age),
            "curve": curve,
            "renderer": "codex",
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        },
        "head_ref": None,
        "stature": {"height_cm": round(height, 1), "band": band,
                    "sitting_height_ratio": round(rng.gauss(0.52, 0.015), 3)},
        "frame": {},
        "composition": {"fat_pct": round(fat, 1), "fat_distribution": None,
                        "muscle_mass": None, "muscle_definition": None,
                        "depots": {}, "vascularity": None},
        "regions": {},
        "measurements": {},
        "surface": {},
        "body_hair": None,
        "posture": {},
        "asymmetry": {},
        "stylization": {},
        "presentation": {"undergarment": sex, "detail": "full"},
        "constraints": {"manifold": "natural", "coverage": "natural",
                        "violations": [], "repairs": [], "coherence": 1.0},
    }

    axis_values: Dict[str, str] = {}
    for axis in tables.ORDER_AXES:
        if sex == "male" and axis.startswith("bust_"):
            continue
        stream = make_rng(slug, f"axis:{axis}", version)
        axis_values[axis] = _pooled(stream, axis, sex, only)

    # frame and composition basics
    profile["frame"].update({
        "robusticity": axis_values.get("frame", "medium"),
        "shoulder_width": axis_values.get("shoulder_width", "average"),
        "shoulder_shape": axis_values.get("shoulder_shape", "squared"),
        "ribcage_width": axis_values.get("ribcage_width", "average"),
        "ribcage_depth": axis_values.get("ribcage_depth", "average"),
        "rib_flare": axis_values.get("rib_flare", "none"),
        "waist_height": axis_values.get("waist_height", "average"),
        "hand": axis_values.get("hands", "average"),
        "feet": axis_values.get("feet", "average"),
    })
    profile["composition"]["fat_distribution"] = axis_values.get("fat_distribution", "even")
    profile["composition"]["fat_pct_band"] = _fat_band(fat, sex)
    profile["composition"]["muscle_mass"] = axis_values.get("muscle_mass", "average")
    profile["composition"]["muscle_definition"] = axis_values.get("muscle_definition", "slight")
    profile["body_hair"] = axis_values.get("body_hair", "natural")

    region_axes = (
        "waist_width", "waist_depth", "waist_shape", "abdomen", "flanks",
        "hip_width", "hip_shape", "hip_dips", "saddlebags", "iliac_crest",
        "glute_size", "glute_projection", "glute_shape", "glute_lift",
        "glute_fold", "thigh_outer", "thigh_inner", "thigh_depth",
        "thigh_muscle", "knee", "calf_size", "calf_shape", "ankle",
        "upper_arm", "arm_softness", "deltoid", "forearm", "wrist",
        "neck_length", "neck_thickness", "trapezius", "bust_size", "bust_shape",
        "bust_projection", "bust_fullness", "bust_placement", "leg_ratio",
        "arm_length", "posture_lordosis", "shoulder_posture", "asymmetry",
        "skin_laxity", "cellulite", "striae", "veins", "scars", "nevi",
        "freckles",
    )
    for axis in region_axes:
        if sex == "male" and axis.startswith("bust_"):
            continue
        value = axis_values.get(axis)
        if value is None:
            continue
        if axis in ("posture_lordosis", "shoulder_posture"):
            profile["posture"][axis] = value
        elif axis in ("asymmetry",):
            profile["asymmetry"]["level"] = value
        elif axis in ("skin_laxity", "cellulite", "striae", "veins", "scars",
                      "nevi", "freckles"):
            profile["surface"][axis] = value
        else:
            profile["regions"][axis] = value

    # simple correlations before styling
    robust = axis_values.get("frame", "medium")
    if robust in ("large", "xlarge"):
        profile["regions"]["shoulder_width"] = _nudge(
            profile["regions"].get("shoulder_width", "average"), "shoulder_width", 1)
        profile["composition"]["muscle_mass"] = _nudge(
            profile["composition"]["muscle_mass"], "muscle_mass", 1)
    if profile["composition"]["fat_distribution"] == "gynoid":
        profile["regions"]["hip_width"] = _nudge(profile["regions"]["hip_width"], "hip_width", 1)
        profile["regions"]["thigh_outer"] = _nudge(profile["regions"]["thigh_outer"], "thigh_outer", 1)
    if profile["composition"]["muscle_mass"] in ("high", "very_high"):
        profile["regions"]["thigh_muscle"] = _nudge(profile["regions"]["thigh_muscle"], "thigh_muscle", 1)
        profile["composition"]["muscle_definition"] = _nudge(profile["composition"]["muscle_definition"], "muscle_definition", 1)
    if age <= 17:
        profile["regions"]["bust_size"] = _nudge(profile["regions"].get("bust_size", "B"), "bust_size", -1)
        profile["regions"]["hip_width"] = _nudge(profile["regions"]["hip_width"], "hip_width", -1)
    if age >= 55:
        profile["regions"]["bust_placement"] = _nudge(
            profile["regions"].get("bust_placement", "natural"), "bust_placement", -1)

    stylize.apply(profile, curve)
    profile["constraints"]["manifold"] = "stylized" if curve != "natural" else "natural"
    profile["constraints"]["coverage"] = curve

    for axis, value in pins.items():
        if axis in ("height", "body_fat"):
            continue
        if axis in ("posture_lordosis", "shoulder_posture"):
            profile["posture"][axis] = value
        elif axis == "asymmetry":
            profile["asymmetry"]["level"] = value
        elif axis in ("skin_laxity", "cellulite", "striae", "veins", "scars",
                      "nevi", "freckles"):
            profile["surface"][axis] = value
        elif axis == "body_hair":
            profile["body_hair"] = value
        elif axis == "muscle_mass":
            profile["composition"]["muscle_mass"] = value
        elif axis == "muscle_definition":
            profile["composition"]["muscle_definition"] = value
        else:
            profile["regions"][axis] = value
    profile["stature"]["height_cm"] = round(height, 1)
    profile["composition"]["fat_pct"] = round(fat, 1)
    profile["composition"]["fat_pct_band"] = _fat_band(fat, sex)

    profile = allometry.derive(profile)
    profile, repairs = constraints.repair(profile)
    profile["constraints"]["repairs"] = repairs
    profile["constraints"]["violations"] = constraints.validate(profile)
    profile["constraints"]["coherence"] = constraints.coherence(profile)
    for problem in stylize.continuity(profile):
        if problem not in profile["constraints"]["violations"]:
            profile["constraints"]["violations"].append(problem)
    problems = schema.validate(profile)
    if problems:
        profile["constraints"]["violations"].extend(f"schema: {p}" for p in problems)
    return profile


def _fat_band(fat: float, sex: str) -> str:
    edges = ((14, 18), (19, 22), (23, 28), (29, 33), (34, 40), (41, 48)) if sex == "female" else ((8, 11), (12, 15), (16, 20), (21, 25), (26, 31), (32, 38))
    keys = ("very_lean", "lean", "average", "upper_average", "soft", "full")
    for (low, high), key in zip(edges, keys):
        if low <= fat <= high:
            return key
    if fat > (60 if sex == "female" else 45):
        return "extreme"
    return "heavy" if fat > (48 if sex == "female" else 38) else "very_lean"


def _nudge(value: str, axis: str, steps: int) -> str:
    return stylize.shift(value, axis, steps) if axis in stylize.ORDER else value
