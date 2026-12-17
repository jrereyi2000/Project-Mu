"""Curve stylization: push a feasible body toward pornified-anime proportions.

The transform runs after the natural draw. It raises regional volume and
reduces the waist with compensating anatomy and explicit ceilings, so the result
reads as one photographed body rather than pasted-on parts.
"""
from __future__ import annotations

from typing import Dict, List

from . import tables

CURVES: Dict[str, dict] = {
    "natural": {"distance": 0.0, "steps": {}},
    "fitness": {"distance": 0.20, "steps": {
        "waist_width": -1, "muscle_definition": 1, "glute_size": 1,
        "glute_projection": 0, "thigh_muscle": 1, "abdomen": 1,
    }},
    "glam": {"distance": 0.40, "steps": {
        "bust_size": 1, "bust_projection": 1, "waist_width": -2,
        "waist_depth": -1, "hip_width": 1, "glute_size": 1,
        "glute_projection": 1, "glute_lift": 1, "thigh_outer": 1,
        "ribcage_depth": 1, "posture_lordosis": 1, "abdomen": 1,
    }},
    "human_max": {"distance": 0.50, "steps": {
        "bust_size": 3, "bust_projection": 2,
        "abdomen": 1, "flanks": -1, "hip_width": 3, "hip_shape": 2,
        "hip_dips": -1, "saddlebags": 3, "glute_size": 3,
        "glute_projection": 3, "glute_lift": 1, "glute_fold": -1,
        "thigh_outer": 4, "thigh_inner": 3, "thigh_depth": 2,
        "thigh_muscle": 1, "ribcage_depth": 1, "posture_lordosis": 2,
        "leg_ratio": 1,
    }, "gains_override": {"bust": 1.9, "waist": 0.65, "hip": 1.60,
                          "glute": 3.0, "thigh": 2.0, "calf": 1.4,
                          "arm": 1.1, "shoulder": 0.90, "leg_sigma": 2.0,
                          "lordosis_sigma": 1.5}},
    "bbl": {"distance": 0.65, "steps": {
        "bust_size": 1, "bust_projection": 1, "waist_width": -3,
        "waist_depth": -1, "waist_shape": 1, "abdomen": 2, "flanks": -1,
        "hip_width": 2, "hip_shape": 0, "hip_dips": -1, "saddlebags": 2,
        "glute_size": 2, "glute_projection": 2, "glute_lift": 1,
        "glute_fold": -1, "thigh_outer": 2, "thigh_inner": 1,
        "ribcage_depth": 1, "pelvis_width": 0, "posture_lordosis": 2,
        "thigh_muscle": 1,
    }},
    "anime": {"distance": 0.85, "steps": {
        "bust_size": 4, "bust_projection": 2, "bust_fullness": 0,
        "waist_width": -4, "waist_depth": -2, "waist_shape": 1,
        "abdomen": 3, "flanks": -2, "hip_width": 3, "hip_shape": 0,
        "hip_dips": -2, "saddlebags": 2, "glute_size": 3,
        "glute_projection": 3, "glute_lift": 2, "glute_fold": -2,
        "thigh_outer": 3, "thigh_inner": 2, "thigh_depth": 1,
        "ribcage_width": -1, "ribcage_depth": 2, "shoulder_width": -1,
        "shoulder_shape": 0, "neck_length": 0, "posture_lordosis": 3,
        "leg_ratio": 2, "calf_size": 0, "upper_arm": 0,
        "thigh_muscle": 1,
    }},
    "anime_max": {"distance": 1.0, "steps": {
        "bust_size": 6, "bust_projection": 3, "bust_fullness": 0,
        "waist_width": -5, "waist_depth": -2, "waist_shape": 1,
        "abdomen": 4, "flanks": -2, "hip_width": 4, "hip_shape": 0,
        "hip_dips": -2, "saddlebags": 3, "glute_size": 4,
        "glute_projection": 4, "glute_lift": 2, "glute_fold": -2,
        "thigh_outer": 4, "thigh_inner": 3, "thigh_depth": 2,
        "ribcage_width": -1, "ribcage_depth": 2, "shoulder_width": -2,
        "neck_length": 0, "posture_lordosis": 3, "leg_ratio": 2,
        "calf_size": 0, "upper_arm": 0, "thigh_muscle": 1,
    }},
}

CURVES = dict(sorted(CURVES.items(), key=lambda item: item[1]["distance"]))

#: target multipliers for the allometric solver at full distance
MAX_GAINS = {
    "bust": 2.5, "waist": 0.50, "hip": 1.45, "glute": 3.0, "thigh": 1.6,
    "calf": 1.3, "arm": 1.1, "shoulder": 0.80, "leg_sigma": 2.5,
    "lordosis_sigma": 2.0,
}

#: important ordering; shifts cannot climb past the ends
ORDER = {
    "bust_size": ["AA", "A", "B", "C", "D", "DD", "E", "F", "G", "H", "I",
                  "J", "K", "L", "M", "N", "O", "P", "Q", "R", "S", "T", "U",
                  "V", "W", "X", "Y", "Z", "ZZ", "ZZZ"],
    "bust_projection": ["low", "moderate", "high", "very_high"],
    "waist_width": ["nano", "micro", "tiny", "very_narrow", "narrow", "average", "wide", "very_wide"],
    "waist_depth": ["flat", "average", "deep", "very_deep"],
    "hip_width": ["very_narrow", "narrow", "average", "wide", "very_wide", "huge", "colossal"],
    "hip_dips": ["none", "slight", "moderate", "pronounced"],
    "saddlebags": ["none", "slight", "moderate", "pronounced"],
    "glute_size": ["very_small", "small", "moderate", "full", "large",
                   "very_large", "massive", "colossal"],
    "glute_projection": ["flat", "slight", "moderate", "strong", "shelf",
                         "extreme", "colossal"],
    "glute_lift": ["very_low", "low", "natural", "high"],
    "glute_fold": ["shallow", "low", "mid", "high", "deep"],
    "thigh_outer": ["slender", "average", "full", "thick", "very_heavy", "colossal"],
    "thigh_inner": ["gap", "just_touching", "touching", "overlapping",
                    "very_full", "colossal"],
    "thigh_depth": ["slim", "average", "deep", "heavy"],
    "thigh_muscle": ["soft", "light", "athletic", "muscular", "very_muscular"],
    "calf_size": ["very_slim", "slim", "average", "full", "thick", "very_thick"],
    "upper_arm": ["very_slim", "slender", "average", "full", "heavy",
                  "very_heavy", "muscular"],
    "shoulder_width": ["very_narrow", "narrow", "average", "broad", "very_broad"],
    "posture_lordosis": ["flat", "neutral", "deep", "extreme"],
    "leg_ratio": ["compact", "long_torso", "balanced", "long", "very_long", "extreme"],
    "abdomen": ["protruding", "apron", "rounded", "pooch", "soft_lower",
                "faint_abs", "flat", "sixpack"],
    "flanks": ["none", "slight", "moderate", "pronounced"],
    "ribcage_depth": ["shallow", "average", "deep"],
    "ribcage_width": ["narrow", "average", "broad"],
    "muscle_definition": ["smooth", "slight", "moderate", "high", "extreme"],
    "muscle_mass": ["very_low", "low", "average", "above_average", "high", "very_high"],
    "bust_placement": ["very_low", "settled", "natural", "high"],
    "bust_fullness": ["wide_set", "even", "close_set", "upper", "lower"],
    "waist_shape": ["thick", "soft", "straight", "defined", "cinched", "high"],
    "hip_shape": ["v", "square", "diamond", "rounded", "heart", "shelf",
                  "saddlebag"],
}

#: curve names that are stylized enough to raise the body-fat ceiling
CURVE_MIN_BUST = {"human_max": "O", "anime": "J", "anime_max": "L"}


def shift(value: str, axis: str, steps: int) -> str:
    if axis not in ORDER or not steps:
        return value
    seq = ORDER[axis]
    if value not in seq:
        return value
    index = max(0, min(len(seq) - 1, seq.index(value) + steps))
    return seq[index]


def gains(distance: float, override: dict | None = None) -> dict:
    if override:
        return {key: float(value) for key, value in override.items()}
    return {
        "bust": 1.0 + (MAX_GAINS["bust"] - 1.0) * distance,
        "waist": 1.0 - (1.0 - MAX_GAINS["waist"]) * distance,
        "hip": 1.0 + (MAX_GAINS["hip"] - 1.0) * distance,
        "glute": 1.0 + (MAX_GAINS["glute"] - 1.0) * distance,
        "thigh": 1.0 + (MAX_GAINS["thigh"] - 1.0) * distance,
        "calf": 1.0 + (MAX_GAINS["calf"] - 1.0) * distance,
        "arm": 1.0 + (MAX_GAINS["arm"] - 1.0) * distance,
        "shoulder": 1.0 - (1.0 - MAX_GAINS["shoulder"]) * distance,
        "leg_sigma": MAX_GAINS["leg_sigma"] * distance,
        "lordosis_sigma": MAX_GAINS["lordosis_sigma"] * distance,
    }


def apply(profile: dict, curve: str) -> dict:
    """Apply a curve profile in place and return the profile."""
    spec = CURVES.get(curve)
    if spec is None:
        raise ValueError(f"unknown curve {curve!r}; use {sorted(CURVES)}")
    regions = profile.setdefault("regions", {})
    frame = profile.setdefault("frame", {})
    for axis, steps in spec["steps"].items():
        if axis in regions:
            regions[axis] = shift(str(regions[axis]), axis, steps)
        elif axis in frame:
            frame[axis] = shift(str(frame[axis]), axis, steps)
    profile.setdefault("stylization", {})["profile"] = curve
    profile["stylization"]["distance"] = spec["distance"]
    profile["stylization"]["gains"] = gains(spec["distance"], spec.get("gains_override"))
    hits: List[str] = []
    floor = CURVE_MIN_BUST.get(curve)
    if floor:
        floor_index = ORDER["bust_size"].index(floor)
        if ORDER["bust_size"].index(regions.get("bust_size", "A")) < floor_index:
            regions["bust_size"] = floor
            hits.append("bust_size_floor")
    if curve == "human_max":
        if ORDER["waist_width"].index(regions.get("waist_width", "average")) < \
                ORDER["waist_width"].index("very_narrow"):
            regions["waist_width"] = "very_narrow"
            hits.append("waist_floor")
        if ORDER["hip_width"].index(regions.get("hip_width", "average")) < \
                ORDER["hip_width"].index("very_wide"):
            regions["hip_width"] = "very_wide"
            hits.append("hip_ceiling")
        if ORDER["glute_size"].index(regions.get("glute_size", "moderate")) < \
                ORDER["glute_size"].index("very_large"):
            regions["glute_size"] = "very_large"
            hits.append("glute_ceiling")
        if ORDER["thigh_outer"].index(regions.get("thigh_outer", "average")) < \
                ORDER["thigh_outer"].index("very_heavy"):
            regions["thigh_outer"] = "very_heavy"
            hits.append("thigh_ceiling")
    if spec["distance"] >= 0.65:
        if ORDER["hip_width"].index(regions.get("hip_width", "average")) < \
                ORDER["hip_width"].index("very_wide"):
            regions["hip_width"] = "very_wide"
            hits.append("hip_ceiling")
        if ORDER["glute_size"].index(regions.get("glute_size", "moderate")) < \
                ORDER["glute_size"].index("very_large"):
            regions["glute_size"] = "very_large"
            hits.append("glute_ceiling")
    profile["stylization"]["ceiling_hits"] = sorted(set(hits))
    return profile


def continuity(profile: dict) -> List[str]:
    """Cheap continuity checks that do not need the solver."""
    regions = profile.get("regions", {})
    problems: List[str] = []
    bust = ORDER["bust_size"].index(regions.get("bust_size", "B"))
    waist = ORDER["waist_width"].index(regions.get("waist_width", "average"))
    hip = ORDER["hip_width"].index(regions.get("hip_width", "average"))
    glute = ORDER["glute_size"].index(regions.get("glute_size", "moderate"))
    distance = profile.get("stylization", {}).get("distance", 0.0)
    if distance >= 0.6 and bust >= 8 and waist < 2:
        pass
    if distance >= 0.6 and hip >= 3 and glute < 3:
        problems.append("wide hips without glute mass")
    if distance >= 0.8 and waist < 2 and hip < 3:
        problems.append("tiny waist without hip width")
    if regions.get("abdomen") == "apron" and distance >= 0.8:
        problems.append("apron belly under anime curve")
    return problems


def profile_names() -> List[str]:
    return list(CURVES)
